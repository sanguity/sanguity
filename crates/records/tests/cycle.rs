//! Cycle tracking as the page, an export and the visit summary are given it: against what 0.4.2 answers (the table
//! `records_body`), and by value.

mod common;

#[path = "common/body.rs"]
mod made;

use std::collections::BTreeMap;
use std::io::Read;

use common::recorded;
use made::{Files, flag, get, int, items, object, said, small, table, text, written};
use pycompat::date::{Date, DateTime};
use pycompat::json::Value;
use pycompat::zone::Zone;
use records::body::cycle;
use records::body::watch::WatchFiles;
use records::error::Table;
use records::snapshot::ctx::{Attached, Ctx, FileError, FileRef, Listing};
use records::snapshot::records::Map;
use records::snapshot::rows::Rows;
use records::{Edition, LogicError};
use vault::password::Pepper;

/// A recorded day as the summary writes it when no format was chosen
fn long_day(day: &str) -> String {
    const MONTHS: [&str; 12] = [
        "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
    ];
    Date::parse(day).map_or_else(
        || day.to_owned(),
        |d| {
            let month = MONTHS.get(usize::from(d.month).saturating_sub(1));
            format!("{} {}, {}", month.unwrap_or(&""), d.day, d.year)
        },
    )
}

fn object_of(key: &'static str, value: Value) -> Value {
    let mut out = Map::new();
    out.insert(key, value);
    Value::Object(out)
}

/// The rows and files of one scene; `sealed` is what the tracking setting holds
fn scene(args: &Map) -> Result<(Rows, Files), String> {
    let held = match get(args, "files") {
        Value::Object(files) => files
            .iter()
            .filter_map(|(name, content)| match content {
                Value::Str(s) => Some((name.as_str().to_owned(), s.clone())),
                _ => None,
            })
            .collect(),
        _ => BTreeMap::new(),
    };
    let settings = match get(args, "sealed") {
        Value::Str(sealed) => {
            let sealed = recorded::parsed(sealed).unwrap_or_else(|_| said(sealed));
            vec![object([
                ("id", int(1)),
                ("key", said("_cycle")),
                ("profile_id", int(1)),
                ("sealed", sealed),
            ])]
        }
        _ => Vec::new(),
    };
    let imports = items(get(args, "imports"))
        .iter()
        .map(|i| object([("id", int(small(i))), ("profile_id", int(1))]));
    let rows = made::rows(
        vec![
            ("profiles", vec![made::profile(Value::Null)]),
            ("settings", settings),
            ("imports", imports.collect()),
        ],
        flag(args, "owed"),
    )?;
    Ok((rows, Files { held, cycle: true }))
}

fn given(args: &Map) -> Result<Result<Value, LogicError>, String> {
    let (rows, files) = scene(args)?;
    let files = WatchFiles {
        files: &files,
        may_clear: true,
        others: &[],
    };
    let zone = Zone::utc();
    let shelf = recorded::shelf()?;
    let pepper = Pepper::from_bytes([7; 32]);
    let ctx = Ctx {
        now: DateTime::parse("2026-03-10T12:00:00+00:00").ok_or("no time")?,
        today: Date::parse("2026-03-10").ok_or("no day")?,
        zone: &zone,
        edition: if flag(args, "phone") {
            Edition::Phone
        } else {
            Edition::Server
        },
        shelf: &shelf,
        pepper: &pepper,
    };
    Ok(cycle::shown(&files, &rows, &ctx).and_then(|shown| {
        let export = cycle::for_export(&files, &rows, &ctx)?;
        let summary = cycle::summary_rows(&shown, text(args, "since"), &long_day);
        Ok(Value::Object(object([
            ("status", shown.to_value()),
            ("export", export.unwrap_or(Value::Null)),
            ("summary", Value::Array(summary)),
        ])))
    }))
}

#[test]
fn cycle_as_recorded() -> Result<(), String> {
    for (n, (args, expected)) in table("cycle")?.into_iter().enumerate() {
        match given(&args)? {
            Ok(got) => assert_eq!(written(&got), written(&expected), "cycle {n}"),
            Err(e) => {
                assert_eq!(expected, said("unreadable"), "cycle {n}: {e}");
                assert_eq!(e, LogicError::Unreadable(Table("settings")), "cycle {n}");
            }
        }
    }
    Ok(())
}

/// Records kept from before are given in no list, count or export once tracking is off
#[test]
fn tracking_off_gives_nothing() -> Result<(), String> {
    let records = r#"[{"kind":"flow","day":"2026-03-01","value":"light","app":"Apple Health"}]"#;
    let received = format!(r#"{{"on":true,"records":{records}}}"#);
    for sealed in [None, Some(r#"{"on":false}"#)] {
        let files = object([("cycle", said(&received)), ("import:1", said(records))]);
        let args = object([
            ("files", Value::Object(files)),
            ("imports", Value::Array(vec![int(1)])),
            ("sealed", sealed.map_or(Value::Null, said)),
            ("since", said("2000-01-01")),
        ]);
        let got = given(&args)?.map_err(|e| e.to_string())?;
        let Value::Object(got) = got else {
            return Err("no answer".to_owned());
        };
        let Value::Object(status) = get(&got, "status") else {
            return Err("no status".to_owned());
        };
        assert_eq!(get(status, "on"), &Value::Bool(false));
        assert_eq!(get(status, "spans"), &Value::Array(Vec::new()));
        assert_eq!(get(status, "marks"), &Value::Array(Vec::new()));
        assert_eq!(get(status, "count"), &int(0));
        assert_eq!(get(&got, "export"), &Value::Null);
        assert_eq!(get(&got, "summary"), &Value::Array(Vec::new()));
    }
    Ok(())
}

/// A setting one user holds for the profile isn't the profile's own
#[test]
fn a_user_s_own_setting_doesn_t_turn_tracking_on() -> Result<(), String> {
    let row = object([
        ("id", int(1)),
        ("key", said("_cycle")),
        ("profile_id", int(1)),
        ("user_id", int(2)),
        ("sealed", object_of("on", Value::Bool(true))),
    ]);
    let rows = made::rows(
        vec![
            ("profiles", vec![made::profile(Value::Null)]),
            ("settings", vec![row]),
        ],
        false,
    )?;
    let files = Files {
        held: BTreeMap::new(),
        cycle: true,
    };
    let files = WatchFiles {
        files: &files,
        may_clear: true,
        others: &[],
    };
    let zone = Zone::utc();
    let shelf = recorded::shelf()?;
    let pepper = Pepper::from_bytes([7; 32]);
    let ctx = Ctx {
        now: DateTime::parse("2026-03-10T12:00:00+00:00").ok_or("no time")?,
        today: Date::parse("2026-03-10").ok_or("no day")?,
        zone: &zone,
        edition: Edition::Server,
        shelf: &shelf,
        pepper: &pepper,
    };
    let shown = cycle::shown(&files, &rows, &ctx).map_err(|e| e.to_string())?;
    assert!(!shown.on);
    Ok(())
}

#[test]
fn what_is_shown_is_not_in_debug() -> Result<(), String> {
    let (rows, files) = scene(&object([("sealed", said(r#"{"on":true}"#))]))?;
    let files = WatchFiles {
        files: &files,
        may_clear: true,
        others: &[],
    };
    let zone = Zone::utc();
    let shelf = recorded::shelf()?;
    let pepper = Pepper::from_bytes([7; 32]);
    let ctx = Ctx {
        now: DateTime::parse("2026-03-10T12:00:00+00:00").ok_or("no time")?,
        today: Date::parse("2026-03-10").ok_or("no day")?,
        zone: &zone,
        edition: Edition::Server,
        shelf: &shelf,
        pepper: &pepper,
    };
    let shown = cycle::shown(&files, &rows, &ctx).map_err(|e| e.to_string())?;
    assert_eq!(format!("{shown:?}"), "Shown");
    assert!(shown.on && shown.open());
    Ok(())
}

/// A file of the records, or a record in one, that can't be read is said by what is shown; a file that isn't there and
/// records that are read are not
#[test]
fn what_of_the_records_cannot_be_read_is_said() -> Result<(), String> {
    let record = r#"{"kind": "flow", "day": "2026-03-01", "value": "light"}"#;
    let received = |records: &str| format!(r#"{{"on": true, "records": [{records}]}}"#);
    let passed = |files: &[(&str, &str)]| -> Result<bool, String> {
        let mut held = Map::new();
        for &(name, content) in files {
            held.insert(name.to_owned(), said(content));
        }
        let mut args = Map::new();
        args.insert("sealed", said(r#"{"on":true}"#));
        args.insert("files", Value::Object(held));
        args.insert("imports", Value::Array(vec![int(5)]));
        let (rows, files) = scene(&args)?;
        let files = WatchFiles {
            files: &files,
            may_clear: true,
            others: &[],
        };
        let zone = Zone::utc();
        let shelf = recorded::shelf()?;
        let pepper = Pepper::from_bytes([7; 32]);
        let ctx = Ctx {
            now: DateTime::parse("2026-03-10T12:00:00+00:00").ok_or("no time")?,
            today: Date::parse("2026-03-10").ok_or("no day")?,
            zone: &zone,
            edition: Edition::Server,
            shelf: &shelf,
            pepper: &pepper,
        };
        let shown = cycle::shown(&files, &rows, &ctx).map_err(|e| e.to_string())?;
        Ok(shown.passed)
    };
    assert!(!passed(&[])?);
    let whole = received(record);
    let listed = format!("[{record}]");
    assert!(!passed(&[("cycle", &whole), ("import:5", &listed)])?);
    // an import's file of a removed import is not read
    assert!(!passed(&[("import:6", "[")])?);
    for (name, content) in [
        ("cycle", "{".to_owned()),
        ("cycle", "[]".to_owned()),
        ("cycle", r#"{"on": true, "records": 7}"#.to_owned()),
        ("cycle", received("7")),
        ("cycle", received(r#"{"kind": "flow", "day": 20260301}"#)),
        (
            "cycle",
            received(r#"{"kind": "other", "day": "2026-03-01"}"#),
        ),
        (
            "cycle",
            received(r#"{"kind": "period", "day": "2026-03-01", "end": "soon"}"#),
        ),
        ("import:5", "[".to_owned()),
        ("import:5", "{}".to_owned()),
        ("import:5", "[7]".to_owned()),
    ] {
        assert!(passed(&[(name, &content)])?, "{name} {content}");
    }
    // a phone goes without a folder of the imports' records that it can't list
    let mut args = Map::new();
    args.insert("sealed", said(r#"{"on":true}"#));
    let (rows, files) = scene(&args)?;
    let files = Unlisted(files);
    let files = WatchFiles {
        files: &files,
        may_clear: true,
        others: &[],
    };
    let zone = Zone::utc();
    let shelf = recorded::shelf()?;
    let pepper = Pepper::from_bytes([7; 32]);
    let ctx = Ctx {
        now: DateTime::parse("2026-03-10T12:00:00+00:00").ok_or("no time")?,
        today: Date::parse("2026-03-10").ok_or("no day")?,
        zone: &zone,
        edition: Edition::Phone,
        shelf: &shelf,
        pepper: &pepper,
    };
    assert!(
        cycle::shown(&files, &rows, &ctx)
            .map_err(|e| e.to_string())?
            .passed
    );
    Ok(())
}

/// Files of which no folder can be listed
struct Unlisted(Files);

impl Attached for Unlisted {
    fn open(&self, file: &FileRef) -> Result<Box<dyn Read + '_>, FileError> {
        self.0.open(file)
    }

    fn exists(&self, file: &FileRef) -> bool {
        self.0.exists(file)
    }

    fn list(&self, _: Listing) -> Result<Vec<Box<str>>, FileError> {
        Err(FileError::Unreadable)
    }

    fn same(&self, a: &FileRef, b: &FileRef) -> bool {
        self.0.same(a, b)
    }
}
