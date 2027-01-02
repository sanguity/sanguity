//! What one load of an export's parts keeps from one part to the next

use pycompat::date::DateTime;
use pycompat::json::{Int, Object, Options, Value, read};
use pycompat::zone::Zone;
use store::activity::System;
use store::rows::{ProfileId, UserId};

use super::{Back, Counts, IdKind, Ids, Photo};
use crate::call::{By, Call};
use crate::common::desk::{scratch, server};
use crate::common::rows::write;
use crate::imports::news_key;
use crate::uploads::Written;

fn entry(json: &str) -> Result<Value, Box<dyn std::error::Error>> {
    let options = Options {
        max_depth: 4,
        keep_decimals: false,
    };
    Ok(read(json, &options)?.value)
}

#[test]
fn a_record_s_first_row_is_the_one_named() -> Result<(), Box<dyn std::error::Error>> {
    let mut ids = Ids::default();
    ids.mapped(IdKind::Journal, &entry(r#"{"id": 4}"#)?, 40);
    ids.mapped(IdKind::Journal, &entry(r#"{"id": 4}"#)?, 41);
    ids.mapped(IdKind::Bill, &entry(r#"{"id": 4}"#)?, 90);
    assert_eq!(ids.get(IdKind::Journal, 4), Some(40));
    assert_eq!(ids.get(IdKind::Bill, 4), Some(90));
    assert_eq!(ids.get(IdKind::Plan, 4), None);
    // what is no record's number names nothing
    for not in [
        r#"{"id": 0}"#,
        r#"{"id": -2}"#,
        r#"{"id": true}"#,
        r#"{"id": "7"}"#,
        r#"{"id": 7.0}"#,
        "{}",
        "7",
    ] {
        ids.mapped(IdKind::Med, &entry(not)?, 1);
    }
    for old in [-2, 0, 1, 7] {
        assert_eq!(ids.get(IdKind::Med, old), None);
    }
    Ok(())
}

fn counted(object: &Object) -> Vec<(&str, &Value)> {
    object
        .iter()
        .map(|(key, value)| (key.as_str(), value))
        .collect()
}

#[test]
fn every_part_is_counted_from_nothing() {
    let mut counts = Counts::new(false);
    counts.add("journal", 2);
    counts.add("journal", 1);
    counts.add("corrections", -1);
    let object = counts.object();
    let keys: Vec<&str> = counted(&object).iter().map(|(key, _)| *key).collect();
    assert_eq!(keys.len(), 27);
    assert_eq!(keys.first(), Some(&"corrections"));
    assert_eq!(keys.last(), Some(&"photos_missing"));
    assert_eq!(object.get("journal"), Some(&Value::Int(Int::Small(3))));
    assert_eq!(object.get("corrections"), Some(&Value::Int(Int::Small(-1))));
    assert_eq!(object.get("here"), Some(&Value::Int(Int::Small(0))));
    assert_eq!(object.get("dosesAhead"), None);
    // where doses are held against the clock, three more
    let timed = Counts::new(true).object();
    for key in ["dosesAhead", "dosesFar", "dosesBeside"] {
        assert_eq!(timed.get(key), Some(&Value::Int(Int::Small(0))));
    }
}

#[test]
fn an_import_s_notice_has_its_key() {
    assert_eq!(news_key(12, UserId(3)), "results:12:3");
}

#[test]
fn a_part_writes_its_files_for_the_write_it_is_in() -> Result<(), Box<dyn std::error::Error>> {
    let d = server("a_part_writes_its_files")?;
    let path = scratch("a_part_writes_its_files_out")?.join("photo");
    let zone = Zone::utc();
    let call = Call {
        by: By::Program(System::CommandLine),
        still: &|_| Ok(()),
        now: DateTime::parse("2026-11-15T12:00:00+00:00").ok_or("a time")?,
        zone: &zone,
    };
    let photo = |_: &str| Photo::Missing;
    write(&d, |w| {
        let mut files = Written::of(w);
        let back = Back::new(&d, ProfileId(1), &call, &photo, &mut files, None, None);
        back.files.seal(&path, back.d.store().keys(), |_| Ok(()))
    })?;
    assert!(path.exists());
    Ok(())
}
