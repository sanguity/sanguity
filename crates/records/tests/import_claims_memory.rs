//! What a claims read holds, measured, against what it counts: each shape of upload is read in a process of its own,
//! whose resident size Linux tells. What is counted covers what stays resident, and the highest size on the way is at
//! most a quarter over it. Only on 64-bit: the 32-bit tests run in an emulator, whose own memory Linux would tell
//! instead.
#![cfg(all(target_os = "linux", target_pointer_width = "64"))]

use std::fmt::Write as _;
use std::process::Command;
use std::sync::Arc;
use std::{env, fs};

use pycompat::date::{Date, DateTime, Offset};
use records::Edition;
use records::import::claims::{bcbs, csv, uhc};
use records::import::{Ask, Budget, Files, Importer, Limits, Open, OpenError, Refusal, Stop};

const SHAPE: &str = "CLAIMS_SHAPE";
const COUNTED: &str = "CLAIMS_COUNTED";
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

const SHAPES: [&str; 12] = [
    "uhc dated",
    "bcbs dated",
    "uhc one number",
    "bcbs lines",
    "csv dated",
    "csv numbered",
    "csv one number",
    "csv two files",
    "csv long cells",
    "csv wide",
    "csv voided pharmacy",
    "csv one wide row",
];

/// A claims spreadsheet of the shape, written into one block
fn sheet(name: &str) -> String {
    if name == "csv long cells" {
        let code = "x".repeat(60_000);
        let row = format!("2026-01-05,Lab,Visit,{code},1,1,1,Processed,ONE\n");
        return format!(
            "Date of service,Provider,Description,Code,Billed,Plan paid,You owe,Status,Claim number\n{}",
            row.repeat(800)
        );
    }
    if name == "csv one wide row" {
        let cells = ",".repeat(20_000_000);
        return format!(
            "Date of service,Provider,Billed,Plan paid,You owe\n2026-01-05,Lab,1,1,1{cells}\n"
        );
    }
    if name == "csv wide" {
        let more = ",x".repeat(1_000_000);
        return format!(
            "Date of service,Provider,Billed,Plan paid,You owe{more}\n2026-01-05,Lab,1,1,1{more}\n"
        );
    }
    let claims = 40_000;
    let mut out = String::with_capacity(claims * 120);
    out.push_str(
        "Date of service,Provider,Description,Code,Billed,Plan paid,You owe,Status,Claim number",
    );
    out.push_str(if name == "csv voided pharmacy" {
        ",Claim type\n"
    } else {
        "\n"
    });
    for n in 0..claims {
        let number = match name {
            "csv dated" => String::new(),
            "csv one number" => "ONE".to_owned(),
            _ => format!("C-{n}"),
        };
        let status = if name == "csv voided pharmacy" {
            "Voided"
        } else {
            "Processed"
        };
        let kind = if name == "csv voided pharmacy" {
            ",Pharmacy"
        } else {
            ""
        };
        let written = writeln!(
            out,
            "2026-01-05,Valley Reference Laboratory,Office visit {n},99214,142.00,61.18,12.35,{status},{number}{kind}"
        );
        assert!(written.is_ok());
    }
    out
}

/// An export of the shape, written into one block so that nothing freed is there to be used again
fn export(name: &str) -> String {
    let claims = 40_000;
    let mut out = String::with_capacity(claims * 250);
    let bcbs = name.starts_with("bcbs");
    out.push_str(if bcbs {
        "{\"details\":{"
    } else {
        "{\"claimKey\":0,\"healthPlanPays\":0,\"list\":["
    });
    for n in 0..claims {
        if n > 0 {
            out.push(',');
        }
        let written = match name {
            "uhc dated" => write!(out, "{{\"claimId\":{n},\"serviceDate\":\"2026-01-05\"}}"),
            "uhc one number" => write!(
                out,
                "{{\"claimId\":1,\"serviceDate\":\"2026-01-05\",\"balance\":{{\"totalBilledAmount\":{n}}}}}"
            ),
            "bcbs dated" => write!(
                out,
                "\"c{n}\":{{\"claimId\":{n},\"serviceFromDate\":\"2026-01-05\",\"memberPayableAmount\":1,\
                 \"billedChargeAmount\":2}}"
            ),
            _ => write!(
                out,
                "\"c{n}\":{{\"claimId\":{n},\"serviceFromDate\":\"2026-01-05\",\"memberPayableAmount\":1,\
                 \"billedChargeAmount\":2,\"serviceLines\":[{{\"serviceTitle\":\"office visit\",\
                 \"procedureCode\":\"99213\"}}]}}"
            ),
        };
        assert!(written.is_ok());
    }
    out.push_str(if bcbs { "}}" } else { "]}" });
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

/// Reads the shape, with no more than `total` counted at once
fn read(name: &str, total: u64) -> (usize, usize, Result<(), Stop>) {
    let held = |text: String| -> Arc<dyn Open> { Arc::new(Bytes(text.into_bytes())) };
    let files = if name == "csv two files" {
        let one = held(sheet(name));
        Files::new(vec![
            ("a.csv".to_owned(), one),
            ("b.csv".to_owned(), held(sheet(name))),
        ])
    } else if name.starts_with("csv") {
        Files::new(vec![("claims.csv".to_owned(), held(sheet(name)))])
    } else {
        Files::new(vec![("claims.json".to_owned(), held(export(name)))])
    };
    let importer: &Importer = if name.starts_with("csv") {
        &csv::IMPORTER
    } else if name.starts_with("bcbs") {
        &bcbs::IMPORTER
    } else {
        &uhc::IMPORTER
    };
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
    let ask = Ask::new(Edition::Server, now);
    let mut b = Budget::new(Limits {
        total_bytes: total,
        ..Limits::default()
    });
    // the highest resident size starts again from what is resident now
    assert!(fs::write("/proc/self/clear_refs", "5").is_ok());
    let before = status("VmRSS:");
    let out = (importer.parse)(&files, &ask, &mut b);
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
