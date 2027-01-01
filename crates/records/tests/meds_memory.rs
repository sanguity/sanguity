//! What the medications list holds of long titles, measured: Linux tells the process's resident size
#![cfg(all(target_os = "linux", target_pointer_width = "64"))]

use std::fs;

use pycompat::date::Date;
use pycompat::json::Object;
use records::meds::list::history;
use records::snapshot::records::{Event, Records};

use crate::common::recorded::{case, world};

mod common;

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

/// Titles of 4,000 characters that give 1,000 numbers before one word, each word its own, on days of their own
#[test]
fn a_word_after_many_numbers_is_held_once() {
    let first = Date::parse("2026-01-01").map_or(0, |d| d.ordinal());
    let mut records = Records::default();
    for (id, own) in (0..40_i64).zip(('a'..='z').cycle()) {
        let more = if id < 26 { "" } else { "a" };
        let word = format!("{}{own}{more}", "a".repeat(2000));
        let title = format!("Examplol {}1 {word}", "1/".repeat(1000));
        let day = Date::from_ordinal(first + id).map(|d| d.isoformat());
        records.events.push(Event {
            id,
            import: None,
            kind: "med".into(),
            t: day.map(Into::into),
            title: Some(title.into()),
            rest: Object::new(),
        });
    }
    let world = world(&case("server/made/person"));
    assert!(world.is_ok());
    let Ok(world) = world else { return };
    // the highest resident size starts again from what is resident now
    assert!(fs::write("/proc/self/clear_refs", "5").is_ok());
    let before = status("VmRSS:");
    let meds = history(&records, &world.ctx());
    let held = status("VmHWM:").saturating_sub(before);
    assert_eq!(meds.map(|m| m.len()).ok(), Some(1));
    assert!(held > 0 && held < 64 << 20, "{held} bytes");
}
