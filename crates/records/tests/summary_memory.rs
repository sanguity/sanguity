//! What the visit summary takes where a test in many units has many results in words dated ahead: read in a process of
//! its own, whose highest resident size Linux tells. Only on 64-bit: the 32-bit tests run in an emulator, whose own
//! memory Linux would tell instead.
#![cfg(all(target_os = "linux", target_pointer_width = "64"))]

#[path = "common/assembly.rs"]
mod assembly;
mod common;

use std::process::Command;
use std::{env, fs};

use pycompat::json::Value;
use records::Edition;
use records::body::watch::Watch;
use records::reports::summary::{self, Beside, Choices, Printed, Watched};
use records::snapshot::ctx::{Settings, Viewer};
use records::snapshot::records::Records;
use records::snapshot::unread::Unread;

use assembly::{json, person};

const MEASURED: &str = "SUMMARY_MEMORY";
/// Twice what the reading takes: a copy of every text for every unit would be 160 MB
const MOST: usize = 60 << 20;

fn status(name: &str) -> usize {
    let status = fs::read_to_string("/proc/self/status").unwrap_or_default();
    status
        .lines()
        .find_map(|line| line.strip_prefix(name))
        .and_then(|rest| rest.split_ascii_whitespace().next())
        .and_then(|kb| kb.parse::<usize>().ok())
        .map_or(0, |kb| kb * 1024)
}

/// The trends of one test charted under 100 names, with 200 results in words of 8,000 letters dated ahead
fn summed() -> Result<(), String> {
    let mut labs: Vec<String> = (0..100)
        .map(|unit| {
            format!(
                r#"{{"name": "Made {unit}", "unitAsk": {{"test": "Made"}}, "pts": [["2026-03-01", 1, 0, 2, ""]]}}"#
            )
        })
        .collect();
    let words: Vec<String> = (0..200)
        .map(|n| {
            format!(
                r#"["2030-01-01T00:{:02}:{:02}", "{}{n}"]"#,
                n / 60,
                n % 60,
                "w".repeat(8000)
            )
        })
        .collect();
    labs.push(format!(
        r#"{{"name": "Made", "unit": "", "txt": [{}]}}"#,
        words.join(",")
    ));
    let Value::Object(data) = json(&format!(r#"{{"labs": [{}]}}"#, labs.join(","))) else {
        return Err("no records".to_owned());
    };
    let records = Records::read(data, &mut Unread::default());
    let (rows, world) = person()?;
    let settings = Settings::resolve(&rows, None, None, Edition::Server);
    let viewer = Viewer {
        user: 1,
        settings: &settings,
        zone: &world.zone,
    };
    let prep = |_: Option<&str>| {
        Ok(Printed {
            rows: Value::Null,
            left_out: 0,
        })
    };
    let beside = Beside {
        cycle: None,
        prep: &prep,
    };
    let read = summary::Read {
        records: Some(&records),
        ..summary::Read::default()
    };
    let choices = Choices {
        sections: vec!["trends".to_owned()],
        labs: vec!["Made".to_owned()],
        ..Choices::default()
    };
    let before = status("VmRSS:");
    let watched = Watched {
        watch: Watch::default(),
        unreadable: false,
    };
    let built = summary::build_read(
        read,
        &rows,
        &watched,
        &beside,
        &choices,
        &viewer,
        &world.ctx(),
    )
    .map_err(|e| e.to_string())?;
    let peak = status("VmHWM:");
    let trends = built.summary.0.get("trends");
    assert!(matches!(trends, Some(Value::Array(rows)) if rows.len() == 100));
    assert!(peak.saturating_sub(before) < MOST, "{} more", peak - before);
    Ok(())
}

#[test]
fn words_are_not_copied_for_each_unit_of_their_test() -> Result<(), String> {
    if env::var_os(MEASURED).is_some() {
        return summed();
    }
    let own = env::current_exe().map_err(|e| e.to_string())?;
    let run = Command::new(own)
        .args([
            "words_are_not_copied_for_each_unit_of_their_test",
            "--exact",
            "--nocapture",
        ])
        .env(MEASURED, "1")
        .output()
        .map_err(|e| e.to_string())?;
    assert!(
        run.status.success(),
        "{}",
        String::from_utf8_lossy(&run.stdout)
    );
    Ok(())
}

// the shared helpers this program has no use for
const _: fn() = || {
    let _ = (
        assembly::held,
        assembly::import,
        assembly::event,
        assembly::put_together,
    );
};
