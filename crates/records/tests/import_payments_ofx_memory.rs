//! What a read of OFX and QFX statements holds, measured, against what it counts: each shape of upload is read in a process
//! of its own, whose resident size Linux tells. What is counted covers what stays resident, and the highest size on the
//! way is at most a quarter over it. Only on 64-bit: the 32-bit tests run in an emulator, whose own memory Linux would
//! tell instead.
#![cfg(all(target_os = "linux", target_pointer_width = "64"))]

use std::fmt::Write as _;
use std::process::Command;
use std::sync::Arc;
use std::{env, fs};

use pycompat::date::{Date, DateTime, Offset};
use pycompat::json::{self, Options};
use records::Edition;
use records::import::payments::ofx::IMPORTER;
use records::import::{
    AccountKey, Ask, Budget, Choice, Files, Limits, Open, OpenError, Refusal, Stop,
};

const SHAPE: &str = "OFX_SHAPE";
const COUNTED: &str = "OFX_COUNTED";
/// What the process takes that no count does: code paged in, the allocator's own
const SLACK: usize = 4 << 20;

struct Bytes(Vec<u8>);

impl Open for Bytes {
    fn open(&self) -> Result<Box<dyn std::io::Read + '_>, OpenError> {
        Ok(Box::new(self.0.as_slice()))
    }

    fn size(&self) -> Result<u64, OpenError> {
        u64::try_from(self.0.len()).map_err(|_| OpenError::Unreadable)
    }

    fn read_at(&self, _at: u64, _buf: &mut [u8]) -> Result<usize, OpenError> {
        Err(OpenError::Unreadable)
    }
}

const SHAPES: [&str; 9] = [
    "ids",
    "no ids",
    "xml",
    "latin-1",
    "long memos",
    "long payees",
    "accounts",
    "two files",
    "not ofx",
];

const HEADER: &str = "OFXHEADER:100\nDATA:OFXSGML\nCHARSET:1252\n\n<OFX>\n";

/// A leaf, closed in XML
fn leaf(out: &mut String, name: &str, value: &str, xml: bool) {
    let written = if xml {
        writeln!(out, "<{name}>{value}</{name}>")
    } else {
        writeln!(out, "<{name}>{value}")
    };
    assert!(written.is_ok());
}

/// An OFX file of the shape
fn file(name: &str, file: usize) -> Vec<u8> {
    let xml = name == "xml";
    let (statements, rows) = match name {
        "accounts" => (20_000, 1),
        "long memos" | "long payees" => (1, 2_000),
        _ => (1, 40_000),
    };
    let mut out = if xml {
        "<?xml version=\"1.0\"?>\n<OFX>\n".to_owned()
    } else {
        HEADER.to_owned()
    };
    for s in 0..statements {
        out.push_str("<STMTRS>\n<BANKACCTFROM>\n");
        leaf(&mut out, "BANKID", "999999999", xml);
        leaf(&mut out, "ACCTID", &format!("{:012}", s + 1), xml);
        leaf(&mut out, "ACCTTYPE", "CHECKING", xml);
        out.push_str("</BANKACCTFROM>\n<BANKTRANLIST>\n");
        for n in 0..rows {
            out.push_str("<STMTTRN>\n");
            leaf(&mut out, "DTPOSTED", "20260105", xml);
            leaf(&mut out, "TRNAMT", "-12.35", xml);
            if name != "no ids" {
                leaf(&mut out, "FITID", &format!("{file}-{s}-{n:08}"), xml);
            }
            let payee = match name {
                "long payees" => "Clinic ".repeat(500),
                _ => format!("Valley Reference Laboratory {n}"),
            };
            leaf(&mut out, "NAME", &payee, xml);
            if name == "long memos" {
                leaf(&mut out, "MEMO", &"x ".repeat(2_000), xml);
            }
            out.push_str("</STMTTRN>\n");
        }
        out.push_str("</BANKTRANLIST>\n</STMTRS>\n");
    }
    out.push_str("</OFX>\n");
    if name == "latin-1" {
        // bytes that aren't UTF-8, so that the text is a copy
        let mut bytes = out.into_bytes();
        for b in &mut bytes {
            if *b == b'V' {
                *b = 0xe9;
            }
        }
        return bytes;
    }
    out.into_bytes()
}

/// A size of this process in bytes, by its name in /proc/self/status
fn status(name: &str) -> usize {
    let status = fs::read_to_string("/proc/self/status").unwrap_or_default();
    status
        .lines()
        .find_map(|line| line.strip_prefix(name))
        .and_then(|rest| rest.split_ascii_whitespace().next())
        .and_then(|kb| kb.parse::<usize>().ok())
        .map_or(0, |kb| kb * 1024)
}

/// Reads the shape, with no more than `total` counted at once
fn read(name: &str, total: u64) -> (usize, usize, Result<(), Stop>) {
    let held = |bytes: Vec<u8>| -> Arc<dyn Open> { Arc::new(Bytes(bytes)) };
    let mut files = Vec::new();
    if name == "not ofx" {
        for n in 0..20_000 {
            files.push((format!("{n:0200}.csv"), held(b"x".to_vec())));
        }
        files.push(("a.ofx".to_owned(), held(b"<OFX>".to_vec())));
    } else {
        files.push(("a.ofx".to_owned(), held(file(name, 0))));
    }
    // two files of 40,000 rows are past the most of an upload
    if name == "two files" {
        files = (0..2)
            .map(|n| {
                let few = file("two files", n);
                let half = few.len() / 2;
                let mut half = few.get(..half).unwrap_or_default().to_vec();
                half.extend_from_slice(b"</BANKTRANLIST></STMTRS></OFX>");
                (format!("{n}.ofx"), held(half))
            })
            .collect();
    }
    let files = Files::new(files);
    let now = DateTime {
        date: Date {
            year: 2026,
            month: 1,
            day: 1,
        },
        hour: 0,
        minute: 0,
        second: 0,
        micro: 0,
        offset: Some(Offset(0, 0)),
    };
    let mut ask = Ask::new(Edition::Server, now);
    ask.account_key = Some(AccountKey::new("0123456789abcdef".repeat(4)));
    let options = Options {
        max_depth: 8,
        keep_decimals: false,
    };
    let choice = json::read(r#"{"words":["valley","clinic"]}"#, &options);
    ask.choose = choice.ok().map(|read| Choice::new(read.value));
    let mut b = Budget::new(Limits {
        total_bytes: total,
        ..Limits::default()
    });
    // the highest resident size starts again from what is resident now
    assert!(fs::write("/proc/self/clear_refs", "5").is_ok());
    let before = status("VmRSS:");
    let out = (IMPORTER.parse)(&files, &ask, &mut b);
    let peak = status("VmHWM:").saturating_sub(before);
    let after = status("VmRSS:").saturating_sub(before);
    (peak, after, out.map(drop))
}

/// What the child prints, run again by itself in a process of its own
fn alone(shape: &str, counted: Option<usize>) -> String {
    let output = env::current_exe().and_then(|exe| {
        let mut child = Command::new(exe);
        child
            .args(["what_a_read_holds_is_counted", "--exact", "--nocapture"])
            .env(SHAPE, shape);
        if let Some(counted) = counted {
            child.env(COUNTED, counted.to_string());
        }
        child.output()
    });
    let output = output.map(|o| String::from_utf8_lossy(&o.stdout).into_owned());
    output.unwrap_or_default()
}

fn numbers(output: &str) -> Vec<usize> {
    output
        .split_once("MEASURED ")
        .and_then(|(_, rest)| rest.lines().next())
        .into_iter()
        .flat_map(|line| line.split(' '))
        .filter_map(|n| n.parse().ok())
        .collect()
}

#[test]
fn what_a_read_holds_is_counted() {
    if let Ok(name) = env::var(SHAPE) {
        match env::var(COUNTED).ok().and_then(|n| n.parse::<u64>().ok()) {
            // whether the read needs more than `n` counted
            Some(n) => {
                let over = matches!(read(&name, n).2, Err(Stop::Refused(Refusal::OverLimit)));
                println!("MEASURED {}", usize::from(over));
            }
            None => {
                let (peak, after, out) = read(&name, Limits::default().total_bytes);
                assert_eq!(out, Ok(()));
                println!("MEASURED {peak} {after}");
            }
        }
        return;
    }
    let mut wrong = Vec::new();
    for name in SHAPES {
        let [peak, after] = numbers(&alone(name, None))[..] else {
            wrong.push(format!("{name}: not measured"));
            continue;
        };
        let least = after.max(peak / 5 * 4).saturating_sub(SLACK);
        println!("{name}: {peak} at the highest, {after} after, {least} to be counted at least");
        if numbers(&alone(name, Some(least))) != [1] {
            wrong.push(format!(
                "{name}: {peak} at the highest, {after} after, under {least} counted"
            ));
        }
    }
    assert_eq!(wrong, Vec::<String>::new());
}
