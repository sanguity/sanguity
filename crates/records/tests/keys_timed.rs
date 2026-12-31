//! The keys made of a time against the table the server's own code wrote (`python3 tools/pycompat_data.py
//! keys_timed`).

mod keyed_table;

use keyed_table::{check, gave, text};
use pycompat::date::{Date, DateTime};
use pycompat::json::Value;
use records::keys::timed::*;

const TABLE: &str = include_str!("data/keys_timed.tsv");

fn time(v: &Value) -> Option<DateTime> {
    DateTime::parse(text(v)?)
}

#[test]
fn every_row_of_the_table_is_tested() {
    assert_eq!(TABLE.lines().count(), 1014);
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
        Some(key.map_or(None, |key| Some(key.map_or(Value::Null, Value::Str))))
    });
}

fn maybe(said: Option<String>) -> Value {
    said.map_or(Value::Null, Value::Str)
}

#[test]
fn record_id_is_python_s() {
    check(TABLE, "record_id", 258, |args| {
        let id = record_id(text(args.first()?)?, args.get(1)?, args.get(2)?);
        Some(Some(maybe(id)))
    });
}

#[test]
fn dose_holds_replacement_is_python_s() {
    check(TABLE, "dose_holds_replacement", 55, |args| {
        let held = dose_holds_replacement(args.first()?, args.get(1)?, args.get(2)?);
        Some(Some(Value::Bool(held)))
    });
}

#[test]
fn a_night_holds_u_fffd_only_from_the_source_it_takes() {
    let night = |source: &str, sleep_source: &str| {
        let day = Date::parse("2026-01-02")?;
        let text = |s: &str| Value::Str(s.to_owned());
        Some(hae_night_id(&text(source), &text(sleep_source), &day))
    };
    assert!(night("Made Up", "a\u{fffd}").is_some_and(|id| !id.contains('\u{fffd}')));
    assert!(night("", "a\u{fffd}").is_some_and(|id| id.contains('\u{fffd}')));
}

#[test]
fn receiver_id_is_python_s() {
    check(TABLE, "receiver_id", 120, |args| {
        let id = receiver_id(text(args.first()?)?, args.get(1)?, text(args.get(2)?)?);
        Some(id.map_or(None, |id| Some(maybe(id))))
    });
}

#[test]
fn glucose_hae_id_is_python_s() {
    check(TABLE, "glucose_hae_id", 40, |args| {
        Some(glucose_hae_id(&time(args.first()?)?).map_or(None, gave))
    });
}

#[test]
fn hae_time_id_is_python_s() {
    check(TABLE, "hae_time_id", 52, |args| {
        Some(gave(hae_time_id(args.first()?, &time(args.get(1)?)?)))
    });
}

#[test]
fn hae_night_id_is_python_s() {
    check(TABLE, "hae_night_id", 48, |args| {
        let day = Date::parse(text(args.get(2)?)?)?;
        Some(gave(hae_night_id(args.first()?, args.get(1)?, &day)))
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
        let start = DateTime::parse(start)?;
        app_dose(&name, &Value::Null, &start, &Value::Null).ok()?
    };
    let utc = key("2026-01-02T09:30:00+00:00");
    assert!(utc.is_some());
    let there = key("2026-01-02T04:30:00-05:00");
    assert!(there.is_some());
    assert_ne!(there, utc);
}

#[test]
fn a_dose_without_a_name_is_none_and_one_without_an_offset_an_error() {
    let dose = |name: &str, start: &str| {
        let start = DateTime::parse(start)?;
        let name = Value::Str(name.to_owned());
        Some(app_dose(&name, &Value::Null, &start, &Value::Null))
    };
    assert!(dose(" ", "2026-01-02T09:30:00+00:00") == Some(Ok(None)));
    assert!(dose("Made Up", "2026-01-02T09:30:00") == Some(Err(TimeError::NoUtc)));
}

#[test]
fn a_time_without_an_offset_has_no_key() {
    let naive = DateTime::parse("2026-01-02T09:30:00");
    let made = naive.map(|t| (ecg(Recording::Ecg, &t), workout(&t, &t, "")));
    assert!(made == Some((Err(TimeError::NoUtc), Err(TimeError::NoUtc))));
    assert!(naive.map(|t| glucose_hae_id(&t)) == Some(Err(TimeError::NoUtc)));
}
