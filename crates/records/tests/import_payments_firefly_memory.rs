//! What a Firefly III export's read holds, measured, against what it counts: each shape of upload is read in a process
//! of its own, whose resident size Linux tells. What is counted covers what stays resident, and the highest size on the
//! way is at most a quarter over it. Only on 64-bit: the 32-bit tests run in an emulator, whose own memory Linux would
//! tell instead.
#![cfg(all(target_os = "linux", target_pointer_width = "64"))]

use std::fmt::Write as _;
use std::process::Command;
use std::sync::Arc;
use std::{env, fs};

use pycompat::date::{Date, DateTime, Offset};
use pycompat::json::{self, Options, Value};
use records::Edition;
use records::import::payments::firefly::IMPORTER;
use records::import::{Ask, Budget, Choice, Files, Limits, Open, OpenError, Refusal, Stop};

const SHAPE: &str = "FIREFLY_SHAPE";
const COUNTED: &str = "FIREFLY_COUNTED";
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
    "names",
    "tags",
    "one cell of tags",
    "long memos",
    "wide",
    "two files",
];

const HEADER: &str = "journal_id,group_id,type,currency_code,amount,date,description,source_name,destination_name,\
                      category,tags,budget";

/// A Firefly III export of the shape, written into one block
fn sheet(name: &str, file: usize) -> String {
    if name == "one cell of tags" {
        // 20,000 tags in each of 100 cells
        let tags: String = (0..20_000).map(|n| format!("{n:x},")).collect();
        let row = format!("1,1,Withdrawal,USD,-1,2026-01-05,V,C,P,Medical,\"{tags}\",\n");
        return format!("{HEADER}\n{}", row.repeat(100));
    }
    if name == "wide" {
        let more = ",x".repeat(1_000_000);
        return format!("{HEADER}{more}\n1,1,Withdrawal,USD,-1,2026-01-05,V,C,P,Medical,,{more}\n");
    }
    if name == "long memos" {
        let memo = "x ".repeat(30_000);
        let row = format!("1,1,Withdrawal,USD,-1,2026-01-05,{memo},C,{memo},Medical,,\n");
        return format!("{HEADER}\n{}", row.repeat(200));
    }
    let rows = if name == "two files" { 25_000 } else { 50_000 };
    let mut out = String::with_capacity(rows * 150);
    out.push_str(HEADER);
    out.push('\n');
    for n in 0..rows {
        let (payee, account) = match name {
            "masked" => ("Clinic 123456789", "HSA card 99990921"),
            _ => ("Valley Reference Laboratory", "Checking"),
        };
        let id = n + file * rows;
        let (category, tags, budget) = match name {
            "names" => (format!("Kind {n}"), String::new(), format!("Budget {n}")),
            "tags" => (
                "Medical".to_owned(),
                format!("\"a{n},b{n},c{n},d{n}\""),
                String::new(),
            ),
            _ => ("Medical".to_owned(), "HSA".to_owned(), "Health".to_owned()),
        };
        let written = writeln!(
            out,
            "{id},{id},Withdrawal,USD,-12.35,2026-01-05,Office visit {id},{account},{payee},{category},{tags},{budget}"
        );
        assert!(written.is_ok());
    }
    out
}

/// Every row that has a category or tag of these is chosen
fn choice() -> Choice {
    let options = Options {
        max_depth: 8,
        keep_decimals: false,
    };
    let chosen = r#"{"categories":["Medical"],"tags":[],"budgets":[],"deposits":true}"#;
    Choice::new(json::read(chosen, &options).map_or(Value::Null, |read| read.value))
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
    let held = |text: String| -> Arc<dyn Open> { Arc::new(Bytes(text.into_bytes())) };
    let mut files = vec![("a.csv".to_owned(), held(sheet(name, 0)))];
    if name == "two files" {
        files.push(("b.csv".to_owned(), held(sheet(name, 1))));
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
    ask.choose = Some(choice());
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
