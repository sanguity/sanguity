//! What a QIF read holds, measured, against what it counts: each shape of upload is read in a process of its own, whose
//! resident size Linux tells. What is counted covers what stays resident, and the highest size on the way is at most a
//! quarter over it. Only on 64-bit: the 32-bit tests run in an emulator, whose own memory Linux would tell instead.
#![cfg(all(target_os = "linux", target_pointer_width = "64"))]

use std::fmt::Write as _;
use std::process::Command;
use std::sync::Arc;
use std::{env, fs};

use pycompat::date::{Date, DateTime, Offset};
use pycompat::json::{self, Options};
use records::Edition;
use records::import::payments::qif::IMPORTER;
use records::import::{Ask, Budget, Choice, Files, Limits, Open, OpenError, Refusal, Stop};

const SHAPE: &str = "QIF_SHAPE";
const COUNTED: &str = "QIF_COUNTED";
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

const SHAPES: [&str; 8] = [
    "many",
    "masked",
    "two files",
    "long memos",
    "categories",
    "parts",
    "accounts",
    "empty records",
];

/// A QIF file of the shape, written into one block
fn qif(name: &str, file: usize) -> String {
    let mut out = String::with_capacity(8 << 20);
    out.push_str("!Type:Bank\n");
    let (rows, memo) = match name {
        "long memos" => (3000, "x ".repeat(2000)),
        "empty records" => (50_000, String::new()),
        "two files" => (25_000, "Office visit".to_owned()),
        _ => (40_000, "Office visit".to_owned()),
    };
    for n in 0..rows {
        if name == "accounts" {
            let written = writeln!(out, "!Account\nNChecking {n}\n^\n!Type:Bank");
            assert!(written.is_ok());
        }
        if name == "empty records" {
            out.push_str("D\n^\n");
            continue;
        }
        let payee = match name {
            "masked" => "Clinic 123456789",
            _ => "Valley Reference Laboratory",
        };
        let category = match name {
            "categories" => n % 4000,
            _ => 1,
        };
        let number = n + file * rows;
        let written = writeln!(
            out,
            "D3/14/2026\nT-12.35\nP{payee}\nM{memo} {number}\nLMedical:Kind {category}"
        );
        assert!(written.is_ok());
        if name == "parts" {
            out.push_str(&"SMedical:Doctor\nEvisit\n$-1.00\n".repeat(6));
        }
        out.push_str("^\n");
    }
    out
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

/// Reads the shape with rows chosen, with no more than `total` counted at once
fn read(name: &str, total: u64) -> (usize, usize, Result<(), Stop>) {
    let held = |text: String| -> Arc<dyn Open> { Arc::new(Bytes(text.into_bytes())) };
    let mut files = vec![("a.qif".to_owned(), held(qif(name, 0)))];
    if name == "two files" {
        files.push(("b.qif".to_owned(), held(qif(name, 1))));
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
    let options = Options {
        max_depth: 8,
        keep_decimals: false,
    };
    let choice = json::read(r#"{"categories":["Medical"]}"#, &options);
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
