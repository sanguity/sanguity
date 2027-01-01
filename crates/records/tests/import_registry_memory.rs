//! What reading an upload through the registry takes beside what it is given, each shape in a process of its own, whose
//! resident size Linux tells. Only on 64-bit: the 32-bit tests run in an emulator.
#![cfg(all(target_os = "linux", target_pointer_width = "64"))]

use std::fmt::Write as _;
use std::process::Command;
use std::sync::Arc;
use std::{env, fs};

use pycompat::date::{Date, DateTime, Offset};
use records::Edition;
use records::import::registry::{Answer, Done, Given, ahead_of_today, read};
use records::import::{Ask, Budget, Files, Limits, Open, OpenError};

const SHAPE: &str = "REGISTRY_SHAPE";
/// What the process takes that no count does: code paged in, the allocator's own
const SLACK: usize = 4 << 20;
/// The files of the shapes of long names, and how long each name is
const FILES: usize = 4000;
const NAME: usize = 4000;

const CLAIMS: &str = r#"{"list": [{"claimKey": "K", "claimId": "U1", "claimType": "MEDICAL", "serviceDate": "2026-03-01",
"providerName": "N", "claimStatus": "P", "balance": {"healthPlanPays": {"value": "1"}}}],
"details": {"K": {"a": {"healthCareClaimDetails": {}}}}}"#;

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

fn held(text: &str) -> Arc<dyn Open> {
    Arc::new(Bytes(text.as_bytes().to_vec()))
}

fn ask(edition: Edition) -> Ask {
    let date = Date {
        year: 2027,
        month: 1,
        day: 1,
    };
    let now = DateTime {
        date,
        hour: 0,
        minute: 0,
        second: 0,
        micro: 0,
        offset: Some(Offset(0, 0)),
    };
    Ask::new(edition, now)
}

fn whole(files: &Files, name: &str, edition: Edition) -> Option<Box<Done>> {
    let mut b = Budget::new(Limits::default());
    let given = Given::default();
    match read(
        files,
        Some(name),
        &given,
        &ask(edition),
        &mut b,
        &mut |_| {},
    ) {
        Ok(Answer::Read(done)) => Some(done),
        _ => None,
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

/// The highest resident size `work` adds to what is resident now
fn highest<T>(work: impl FnOnce() -> T) -> (usize, T) {
    // the highest resident size starts again from what is resident now
    assert!(fs::write("/proc/self/clear_refs", "5").is_ok());
    let before = status("VmRSS:");
    let out = work();
    (status("VmHWM:").saturating_sub(before), out)
}

/// What the shape adds, and the most it may
fn measured(shape: &str) -> Option<(usize, usize)> {
    if shape == "ahead" {
        let mut sheet = "Date,Test,Value,Unit\n".to_owned();
        for day in 0..4000 {
            let year = 2000 + day / 300;
            for test in 0..25 {
                let date = format!("{year}-{:02}-{:02}", 1 + day % 300 / 25, 1 + day % 25);
                writeln!(sheet, "{date},Test {test},{day},mg").ok()?;
            }
        }
        sheet.push_str("2031-01-01,Test 0,1,mg\n");
        let files = Files::new(vec![("labs.csv".to_owned(), held(&sheet))]);
        let done = whole(&files, "csv", Edition::Server)?;
        let today = ask(Edition::Server).now.date;
        let (added, note) = highest(|| ahead_of_today(&done.data, today));
        note?;
        return Some((added, SLACK));
    }
    let edition = if shape == "phone" {
        Edition::Phone
    } else {
        Edition::Server
    };
    let pad = "a".repeat(NAME - 11);
    let mut of = vec![("claims.json".to_owned(), held(CLAIMS))];
    of.extend((0..FILES).map(|i| (format!("{i:07}{pad}.dat"), held("x"))));
    let files = Files::new(of);
    let (added, done) = highest(|| whole(&files, "uhc", edition));
    done?;
    // the names are said once in the answer
    let names = FILES * NAME;
    Some((added, names + names / 2 + SLACK))
}

#[test]
fn an_upload_of_long_names_takes_little_more_than_the_names() {
    if let Ok(shape) = env::var(SHAPE) {
        if let Some((added, most)) = measured(&shape) {
            println!("MEASURED {added} {most}");
        }
        return;
    }
    let mut wrong = Vec::new();
    for shape in ["server", "phone", "ahead"] {
        let output = env::current_exe().and_then(|exe| {
            Command::new(exe)
                .args([
                    "an_upload_of_long_names_takes_little_more_than_the_names",
                    "--exact",
                    "--nocapture",
                ])
                .env(SHAPE, shape)
                .output()
        });
        let output = output.map(|o| String::from_utf8_lossy(&o.stdout).into_owned());
        let numbers: Vec<usize> = output
            .unwrap_or_default()
            .split_once("MEASURED ")
            .and_then(|(_, rest)| rest.lines().next())
            .into_iter()
            .flat_map(|line| line.split(' '))
            .filter_map(|n| n.parse().ok())
            .collect();
        match numbers[..] {
            [added, most] if added <= most => println!("{shape}: {added} of {most}"),
            [added, most] => wrong.push(format!("{shape}: {added}, over {most}")),
            _ => wrong.push(format!("{shape}: not measured")),
        }
    }
    assert_eq!(wrong, Vec::<String>::new());
}
