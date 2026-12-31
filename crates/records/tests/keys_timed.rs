//! The keys made of a time against the table the server's own code wrote (`python3 tools/pycompat_data.py
//! keys_timed`).

mod keyed_table;

use keyed_table::{check, gave, text};
use pycompat::date::DateTime;
use pycompat::json::Value;
use records::keys::timed::*;

const TABLE: &str = include_str!("data/keys_timed.tsv");

fn time(v: &Value) -> Option<DateTime> {
    DateTime::parse(text(v)?)
}

#[test]
fn every_row_of_the_table_is_tested() {
    assert_eq!(TABLE.lines().count(), 441);
}

#[test]
fn workout_is_python_s() {
    check(TABLE, "workout", 108, |args| {
        let (start, end) = (time(args.first()?)?, time(args.get(1)?)?);
        Some(workout(&start, &end, text(args.get(2)?)?).map_or(None, gave))
    });
}

#[test]
fn ecg_is_python_s() {
    check(TABLE, "ecg", 110, |args| {
        let kind = match text(args.first()?)? {
            "ecg" => Recording::Ecg,
            "rhythm" => Recording::Rhythm,
            _ => return None,
        };
        Some(ecg(kind, &time(args.get(1)?)?).map_or(None, gave))
    });
}

#[test]
fn app_dose_is_python_s() {
    check(TABLE, "app_dose", 223, |args| {
        let start = time(args.get(2)?)?;
        let key = app_dose(args.first()?, args.get(1)?, &start, args.get(3)?);
        Some(Some(key.map_or(Value::Null, Value::Str)))
    });
}

#[test]
fn workout_in_two_offsets_is_one_key() {
    let key = |start: &str, end: &str| {
        let (start, end) = (DateTime::parse(start)?, DateTime::parse(end)?);
        workout(&start, &end, "HKWorkoutActivityTypeRunning").ok()
    };
    let utc = key("2026-01-02T09:30:00+00:00", "2026-01-02T10:00:00+00:00");
    let named = utc
        .as_deref()
        .and_then(|k| k.strip_prefix("apple-health:workout:"));
    assert_eq!(named.map(str::len), Some(16));
    assert_eq!(
        key("2026-01-02T04:30:00-05:00", "2026-01-02T15:30:00+05:30"),
        utc
    );
}

#[test]
fn app_dose_keeps_its_own_offset() {
    let key = |start: &str| {
        let name = Value::Str("Made Up".to_owned());
        app_dose(&name, &Value::Null, &DateTime::parse(start)?, &Value::Null)
    };
    let utc = key("2026-01-02T09:30:00+00:00");
    assert!(utc.is_some());
    let there = key("2026-01-02T04:30:00-05:00");
    assert!(there.is_some());
    assert_ne!(there, utc);
}

#[test]
fn a_time_without_an_offset_has_no_key() {
    let naive = DateTime::parse("2026-01-02T09:30:00");
    let made = naive.map(|t| (ecg(Recording::Ecg, &t), workout(&t, &t, "")));
    assert!(made == Some((Err(TimeError::NoUtc), Err(TimeError::NoUtc))));
}
