//! The list of doses logged and the strengths a name says, against what 0.4.2 makes of the same
//! (`python3 tools/pycompat_data.py records_entries` and `records_strengths`) and against the recorded lists

mod common;

use std::collections::BTreeMap;

use common::recorded::{World, case, cases, is_summarised, parsed, rows, world};
use pycompat::json::{self, Int, Style, Value};
use records::Edition;
use records::meds::doses::{Dose, doses, strength};
use records::snapshot::rows::{MedDoseRow, Rows};

const ENTRIES: &str = include_str!("data/records_entries.tsv");
const STRENGTHS: &str = include_str!("data/records_strengths.tsv");

fn table(table: &str, name: &str) -> Vec<(usize, Value, Value)> {
    let rows = table.lines().enumerate().filter_map(|(at, line)| {
        let mut columns = line.split('\t');
        if columns.next() != Some(name) {
            return None;
        }
        let args = parsed(columns.next()?).ok()?;
        Some((at + 1, args, parsed(columns.next()?).ok()?))
    });
    rows.collect()
}

fn list(v: &Value) -> &[Value] {
    match v {
        Value::Array(items) => items,
        _ => &[],
    }
}

fn at(v: &Value, i: usize) -> &Value {
    list(v).get(i).unwrap_or(&Value::Null)
}

fn field<'a>(v: &'a Value, key: &str) -> &'a Value {
    match v {
        Value::Object(map) => map.get(key).unwrap_or(&Value::Null),
        _ => &Value::Null,
    }
}

fn text(v: &Value) -> &str {
    match v {
        Value::Str(text) => text,
        _ => "",
    }
}

fn whole(v: &Value) -> i64 {
    match v {
        Value::Int(Int::Small(n)) => *n,
        _ => 0,
    }
}

fn compact(v: &Value) -> String {
    json::write(
        v,
        Style {
            ascii: true,
            sort_keys: false,
            compact: true,
        },
    )
}

/// `med_doses` rows as the table writes them
fn dose_rows(given: &Value) -> Vec<MedDoseRow> {
    let row = |r: &Value| MedDoseRow {
        id: whole(field(r, "id")),
        profile_id: 1,
        body: field(r, "body").clone(),
        created_by: (*field(r, "created_by") != Value::Null).then(|| whole(field(r, "created_by"))),
        created_name: text(field(r, "created_name")).into(),
        created: whole(field(r, "created")),
        changed_by: None,
        changed_name: Some(text(field(r, "changed_name")))
            .filter(|name| !name.is_empty())
            .map(Into::into),
        changed: Some(whole(field(r, "changed"))).filter(|&n| n != 0),
    };
    list(given).iter().map(row).collect()
}

fn world_of(edition: Edition) -> Option<World> {
    let mut world = world(&case("server/made/person")).ok()?;
    world.edition = edition;
    Some(world)
}

fn written(doses: &[Dose]) -> Value {
    Value::Array(doses.iter().map(|d| Value::Object(d.write())).collect())
}

#[test]
fn doses_match_python() {
    let rows = table(ENTRIES, "doses");
    assert!(rows.len() > 50);
    for (line, args, said) in rows {
        let edition = if *at(&args, 0) == Value::Bool(true) {
            Edition::Phone
        } else {
            Edition::Server
        };
        let world = world_of(edition);
        assert!(world.is_some(), "line {line}");
        let Some(world) = world else { continue };
        let found = doses(
            &dose_rows(at(&args, 1)),
            &|id| format!("r{id}"),
            &world.ctx(),
        );
        let found = found.map(|d| compact(&written(&d)));
        assert_eq!(found.ok(), Some(compact(&said)), "line {line}");
    }
}

#[test]
fn the_strengths_a_name_says_match_python() {
    let rows = table(STRENGTHS, "logged");
    assert!(rows.len() > 900);
    for (line, args, said) in rows {
        let found = strength(text(at(&args, 0)));
        let found = found
            .into_iter()
            .map(|s| Value::Array(vec![Value::Float(s.number), Value::Str(s.unit)]));
        // Python rounds a weight and leaves another number as it reads it: both are floats
        assert_eq!(
            compact(&Value::Array(found.collect())),
            compact(&said),
            "line {line}"
        );
    }
}

#[test]
fn a_strength_written_two_ways_is_one() {
    assert_eq!(strength("Examplol 1 mg"), strength("Examplol 1000 mcg"));
    assert_eq!(strength("Examplol 1,000 mcg"), strength("Examplol 1 mg"));
    assert_ne!(strength("Examplol 1 mg"), strength("Examplol 10 mg"));
    assert_ne!(strength("Examplol 1,5 mg"), strength("Examplol 15 mg"));
    assert!(strength("Vitamin B12").is_empty());
}

#[test]
fn a_dose_keeps_its_day_whatever_today_is() {
    let row = parsed(
        r#"[{"id": 1, "body": {"med": "examplol", "t": "2026-03-08T02:30", "status": "taken"},
             "created_by": 1, "created_name": "sample", "created": 1773000000}]"#,
    )
    .ok(); // weakened: the next line asserts there is one
    assert!(row.is_some());
    let Some(row) = row else { return };
    for edition in [Edition::Server, Edition::Phone] {
        let Some(mut world) = world_of(edition) else {
            continue;
        };
        world.today.year = 2031;
        let found =
            doses(&dose_rows(&row), &|id| format!("r{id}"), &world.ctx()).unwrap_or_default();
        let times: Vec<&str> = found.iter().map(|d| text(&d.t)).collect();
        assert_eq!(times, ["2026-03-08T02:30"]);
    }
}

#[test]
fn a_body_that_is_no_dose_is_refused() {
    let Some(world) = world_of(Edition::Server) else {
        return;
    };
    let row = parsed(r#"[{"id": 1, "body": [1], "created_name": "sample", "created": 1}]"#);
    assert!(row.is_ok());
    let Ok(row) = row else { return };
    assert!(doses(&dose_rows(&row), &|_| String::new(), &world.ctx()).is_err());
}

#[test]
fn doses_are_listed_as_recorded() {
    let mut compared = 0;
    for case in cases("raw").unwrap_or_default() {
        let Ok(raw) = case.value("raw") else { continue };
        let Ok(Some(read)) = rows(&case) else {
            continue;
        };
        // (with no upload, the server's assembling gives the records alone: no doses, no entries)
        if is_summarised(&raw)
            || !matches!(field(&raw, "imports"), Value::Object(i) if !i.is_empty())
        {
            continue;
        }
        let said = field(&raw, "doses");
        let revs: BTreeMap<i64, &str> = list(said)
            .iter()
            .map(|d| (whole(field(d, "id")), text(field(d, "rev"))))
            .collect();
        let Ok(world) = world(&case) else { continue };
        let Rows { med_doses, .. } = read;
        let found = doses(
            &med_doses,
            &|id| revs.get(&id).copied().unwrap_or_default().to_owned(),
            &world.ctx(),
        );
        let found = found.map(|d| compact(&written(&d)));
        let said = match said {
            Value::Null => "[]".to_owned(),
            said => compact(said),
        };
        assert_eq!(found.ok(), Some(said), "{}", case.id);
        compared += usize::from(!med_doses.is_empty());
    }
    // (the committed recordings only summarise the cases that have rows: CI records those whole and reads them)
    assert!(compared > 0 || std::env::var_os("SANGUITY_RECORDED").is_none());
}
