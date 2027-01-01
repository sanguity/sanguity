//! What the JSON reader takes, measured, against what it charges and 0.4.2's estimate: each shape is read in a process
//! of its own, whose highest resident size Linux tells. Only on 64-bit: the 32-bit tests run in an emulator, whose own
//! memory Linux would tell instead.
#![cfg(all(target_os = "linux", target_pointer_width = "64"))]

use std::process::Command;
use std::{env, fs};

use pycompat::json::{More, Options, read_with};
use records::import::Limits;
use records::read::json::cost;

const SHAPE: &str = "JSON_SHAPE";
/// What the process takes that the reader's count doesn't: code paged in, the allocator's own
const SLACK: usize = 4 << 20;

/// A list of `piece`, `n` times
fn list(piece: &str, n: usize) -> String {
    let mut out = String::with_capacity((piece.len() + 1) * n + 2);
    out.push('[');
    for i in 0..n {
        if i > 0 {
            out.push(',');
        }
        out.push_str(piece);
    }
    out.push(']');
    out
}

/// An object of `n` keys, each different
fn object(n: usize) -> String {
    let mut out = String::with_capacity(n * 12 + 2);
    out.push('{');
    for i in 0..n {
        if i > 0 {
            out.push(',');
        }
        out.push_str(&format!("\"a{i}\":1"));
    }
    out.push('}');
    out
}

const SHAPES: [&str; 11] = [
    "ones", "empty", "keys", "letters", "wrapped", "deep", "nested", "objects", "decimals",
    "string", "escapes",
];

fn shape(name: &str) -> String {
    match name {
        // one more than a power of two, where a list has just grown
        "ones" => list("1", (1 << 20) + 1),
        "empty" => list("[]", (1 << 19) + 1),
        "keys" => object(229_377),
        "letters" => list("\"a\"", (1 << 19) + 1),
        "wrapped" => list("[1]", (1 << 19) + 1),
        "deep" => list(&format!("{}{}", "[".repeat(50), "]".repeat(50)), 20_000),
        "nested" => list(
            &format!("{}1{}", "{\"\":".repeat(50), "}".repeat(50)),
            10_000,
        ),
        "objects" => list("{\"a\":1}", (1 << 18) + 1),
        "decimals" => list("1.5", (1 << 19) + 1),
        "string" => format!("\"{}\\n\"", "a".repeat(32 << 20)),
        "escapes" => format!("\"{}\"", "\\n".repeat(8 << 20)),
        _ => String::new(),
    }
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

fn measure(name: &str) {
    let text = shape(name);
    // the highest resident size starts again from what is resident now
    assert!(fs::write("/proc/self/clear_refs", "5").is_ok());
    let before = status("VmRSS:");
    let mut charged = 0;
    let mut charge = |bytes: usize| {
        charged += bytes;
        true
    };
    let options = Options {
        max_depth: 100,
        keep_decimals: name == "decimals",
    };
    let more = More {
        charge: Some(&mut charge),
        ..More::default()
    };
    let read = read_with(&text, &options, more);
    let peak = status("VmHWM:").saturating_sub(before);
    assert!(read.is_ok());
    println!(
        "MEASURED {peak} {charged} {} {}",
        text.len(),
        cost(text.as_bytes())
    );
}

/// What [`refused`] may be granted
const MOST: usize = 110 << 20;

/// The read of a list that would grow to 128 MiB beside the 64 it has
fn refused() {
    let text = list("1", (1 << 21) + 1);
    let before = status("VmSize:");
    let mut charged = 0;
    let mut charge = |bytes: usize| {
        charged += bytes;
        charged <= MOST
    };
    let options = Options {
        max_depth: 100,
        keep_decimals: false,
    };
    let more = More {
        charge: Some(&mut charge),
        ..More::default()
    };
    assert!(read_with(&text, &options, more).is_err());
    println!("TAKEN {}", status("VmPeak:").saturating_sub(before));
}

/// What a test prints, run again by itself in a process of its own
fn alone(test: &str, shape: &str) -> String {
    let output = env::current_exe().and_then(|exe| {
        Command::new(exe)
            .args([test, "--exact", "--nocapture"])
            .env(SHAPE, shape)
            .output()
    });
    let output = output.map(|o| String::from_utf8_lossy(&o.stdout).into_owned());
    output.unwrap_or_default()
}

#[test]
fn memory_is_asked_for_before_it_is_taken() {
    if env::var(SHAPE).is_ok() {
        refused();
        return;
    }
    let output = alone("memory_is_asked_for_before_it_is_taken", "refused");
    let taken: Option<usize> = output
        .split_once("TAKEN ")
        .and_then(|(_, rest)| rest.lines().next())
        .and_then(|n| n.parse().ok());
    assert!(
        taken.is_some_and(|taken| taken <= MOST + SLACK),
        "{taken:?} taken of {MOST}"
    );
}

#[test]
fn the_reader_charges_what_it_takes() {
    if let Ok(name) = env::var(SHAPE) {
        measure(&name);
        return;
    }
    let limits = Limits::default();
    let mut wrong = Vec::new();
    for name in SHAPES {
        let output = alone("the_reader_charges_what_it_takes", name);
        let numbers: Vec<u64> = output
            .split_once("MEASURED ")
            .and_then(|(_, rest)| rest.lines().next())
            .into_iter()
            .flat_map(|line| line.split(' '))
            .filter_map(|n| n.parse().ok())
            .collect();
        let [peak, charged, len, estimate] = numbers[..] else {
            wrong.push(format!("{name}: not measured"));
            continue;
        };
        let per = |n: u64| n as f64 / len as f64;
        println!(
            "{name}: {len} bytes, resident {:.1} and charged {:.1} a byte, estimate {:.1}",
            per(peak),
            per(charged),
            per(estimate)
        );
        if peak < len / 4 {
            wrong.push(format!("{name}: only {peak} measured"));
        }
        if peak > charged + SLACK as u64 {
            wrong.push(format!("{name}: {peak} taken, {charged} charged"));
        }
        // every file the estimate lets through fits in what a budget holds, its text beside its value
        let most = u128::from(estimate) * u128::from(limits.held_bytes);
        if u128::from(charged + len) * u128::from(limits.json_estimate) > most {
            wrong.push(format!(
                "{name}: {charged} charged for {len} bytes, estimate {estimate}"
            ));
        }
    }
    assert_eq!(wrong, Vec::<String>::new());
}
