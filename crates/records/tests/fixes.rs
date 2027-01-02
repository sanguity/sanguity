//! Corrections applied to records, against what 0.4.2 makes of the same (`python3 tools/pycompat_data.py records_edits`
//! and `records_day_shift`) and against the recorded steps

mod common;
#[path = "common/edits.rs"]
mod edits;
#[path = "common/limits.rs"]
mod limits;
#[path = "common/steps.rs"]
mod steps;

use std::collections::BTreeSet;

use common::recorded::{World, case, cases, is_summarised, parsed, rows, world};
use edits::{field, int, list, object, scene, style, text};
use pycompat::json::Value;
use records::fixes::apply::shift::{day_shift, result_shift, shifted, valid_day};
use records::fixes::apply::{WORK_MOST, apply, in_glances};
use records::snapshot::records::{Event, Records};
use records::snapshot::unread::Unread;
use records::{Limit, LogicError};

const TABLE: &str = include_str!("data/records_edits.tsv");
const DAYS: &str = include_str!("data/records_day_shift.tsv");

fn a_world() -> Result<World, String> {
    world(&case("server/made/person"))
}

/// The rows of `name`: their line numbers, arguments and what Python says
fn table(data: &'static str, name: &str) -> Vec<(usize, Value, Value)> {
    let rows = data.lines().enumerate().filter_map(|(at, line)| {
        let mut columns = line.split('\t');
        if columns.next() != Some(name) {
            return None;
        }
        let args = parsed(columns.next()?).ok()?;
        Some((at + 1, args, parsed(columns.next()?).ok()?))
    });
    rows.collect()
}

fn arg(args: &Value, n: usize) -> Value {
    list(args).get(n).cloned().unwrap_or(Value::Null)
}

#[test]
fn corrections_match_python() {
    let mut world = a_world().unwrap();
    let rows = table(TABLE, "apply");
    for (line, args, said) in &rows {
        let got = edits::run(&arg(args, 0), &mut world).unwrap();
        assert_eq!(got, style(said), "line {line}");
    }
    assert!(rows.len() > 300, "{}", rows.len());
}

/// Every action the server's table of corrections takes has a case that finds its event
#[test]
fn every_action_is_tried() {
    let mut found = BTreeSet::new();
    for (_, _, said) in table(TABLE, "apply") {
        for entry in list(&field(&field(&said, "data"), "edits")) {
            if field(entry, "found") == Value::Bool(true) {
                found.insert(text(&field(entry, "action")).to_owned());
            }
        }
    }
    let every = [
        "date",
        "hide",
        "kind",
        "kind_rule",
        "merge",
        "not_stay",
        "rename",
    ];
    assert!(every.iter().all(|a| found.contains(*a)), "{found:?}");
    // result_day's are records_draws'
}

/// A scene of events and corrections of them, each [target key, action, other key, value]
fn made(events: &str, details: &str, corrections: &str, zone: &str) -> Result<Value, String> {
    let rows: Vec<String> = list(&parsed(corrections)?)
        .iter()
        .zip(1..)
        .map(|(c, id)| {
            let part = |n: usize| style(&arg(c, n));
            format!(
                "[{id}, {}, {}, {}, {}, 1, 0]",
                part(0),
                part(1),
                part(2),
                part(3)
            )
        })
        .collect();
    let rows = rows.join(",");
    parsed(&format!(
        r#"{{"data": {{"events": {events}, "details": {details}, "labs": [], "costs": []}},
             "edits": [{rows}], "zone": "{zone}", "phone": false}}"#
    ))
}

fn outcome(value: &Value) -> Result<Value, String> {
    parsed(&edits::run(value, &mut a_world()?)?)
}

#[test]
fn an_edit_that_fails_is_listed_and_the_rest_go_on() {
    let events = r#"[{"id": 1, "k": "stay", "t": "2026-03-07T20:00:00Z", "title": "Stay", "key": "a",
                      "end": "2026-03-08T23:59:00"},
                     {"id": 2, "k": "visit", "t": "2026-03-08", "title": "Visit", "key": "b"}]"#;
    let got = outcome(
        &made(
            events,
            "{}",
            r#"[["a", "date", null, {"t": "9999-12-31T23:59:00"}], ["gone", "hide", null, {}],
            ["b", "rename", null, {"title": "Done"}]]"#,
            "UTC",
        )
        .unwrap(),
    )
    .unwrap();
    let listed = field(&field(&got, "data"), "edits");
    let found: Vec<Value> = list(&listed).iter().map(|e| field(e, "found")).collect();
    assert_eq!(found, [true, false, true].map(Value::Bool));
    let events = field(&field(&got, "data"), "events");
    let titles: Vec<Value> = list(&events).iter().map(|e| field(e, "title")).collect();
    assert!(titles.contains(&Value::Str("Done".to_owned())));
}

#[test]
fn two_records_of_one_key_keep_their_own_edit() {
    let events = r#"[{"id": 1, "k": "labitem", "t": "2026-03-08", "title": "Panel", "key": "k"},
                     {"id": 2, "k": "labitem", "t": "2026-03-08", "title": "Panel", "key": "k"}]"#;
    let details = r#"{"1": {"rows": [["ALT", "1"]]}, "2": {"rows": [["AST", "2"]]}}"#;
    let got = outcome(
        &made(
            events,
            details,
            r#"[["k", "rename", null, {"title": "Second", "holds": ["test:ast"]}],
            ["k", "rename", null, {"title": "First", "holds": ["test:alt"]}]]"#,
            "UTC",
        )
        .unwrap(),
    )
    .unwrap();
    let events = field(&field(&got, "data"), "events");
    let titles: Vec<Value> = list(&events).iter().map(|e| field(e, "title")).collect();
    assert_eq!(
        titles,
        ["First", "Second"].map(|t| Value::Str(t.to_owned()))
    );
}

#[test]
fn both_editions() {
    let mut world = a_world().unwrap();
    let mut seen = [false; 2];
    for (line, args, said) in table(TABLE, "apply") {
        let scene = arg(&args, 0);
        let phone = field(&scene, "phone") == Value::Bool(true);
        let listed = field(&field(&said, "data"), "edits");
        let merged = list(&listed)
            .iter()
            .filter(|e| field(e, "action") == Value::Str("merge".to_owned()))
            .filter(|e| field(e, "found") == Value::Bool(true));
        // a phone's says which event went into the first
        for entry in merged {
            assert_eq!(
                object(entry).get("other_id").is_some(),
                phone,
                "line {line}"
            );
            assert_eq!(
                edits::run(&scene, &mut world).unwrap(),
                style(&said),
                "line {line}"
            );
            seen[usize::from(phone)] = true;
        }
    }
    assert_eq!(seen, [true; 2]);
}

#[test]
fn corrections_given_say_which_event_went_in() {
    let events = r#"[{"id": 1, "k": "visit", "t": "2026-03-08", "title": "A", "key": "a"},
                     {"id": 2, "k": "visit", "t": "2026-03-08", "title": "B", "key": "b"}]"#;
    let value = made(events, "{}", r#"[["a", "merge", "b", {}]]"#, "UTC").unwrap();
    let scene = scene(&value);
    let world = a_world().unwrap();
    let mut records = scene.records.clone();
    apply(
        &mut records,
        &scene.rows,
        Some(&scene.rows.edits),
        &world.ctx(),
    )
    .unwrap();
    let listed = list(records.rest.get("edits").unwrap()).to_vec();
    assert_eq!(int(&field(listed.first().unwrap(), "other_id")), Some(2));
}

#[test]
fn no_corrections_leave_the_records_as_imported() {
    let mut records = Records::read(
        object(&parsed(r#"{"events": [], "edits": [1], "_unlisted": 1}"#).unwrap()),
        &mut Unread::default(),
    );
    let world = a_world().unwrap();
    let applied = apply(&mut records, &edits::rows(), None, &world.ctx()).unwrap();
    assert!(applied.hidden_keys.is_empty() && applied.unlisted.is_none());
    assert_eq!(style(&Value::Object(records.write())), r#"{"events": []}"#);
}

/// A scene of `edits` corrections of one key that `events` events share
fn shared(events: usize, corrections: usize) -> Result<Value, String> {
    let list: Vec<String> = (1..=events)
        .map(|id| format!(r#"{{"id": {id}, "k": "visit", "t": "2026-03-08", "key": "k"}}"#))
        .collect();
    let made_of = vec![r#"["k", "rename", null, {"title": "x"}]"#; corrections];
    made(
        &format!("[{}]", list.join(",")),
        "{}",
        &format!("[{}]", made_of.join(",")),
        "UTC",
    )
}

#[test]
fn work_past_the_limit_is_an_error() {
    let most = usize::try_from(WORK_MOST).unwrap();
    // each correction looks at each event, and none holds what it is of
    let looked = |corrections| {
        let event = r#"{"id": 1, "k": "visit", "t": "2026-03-08", "key": "k"}"#;
        let rename = r#"["k", "rename", null, {"title": "x", "holds": ["test:none"]}]"#;
        made(
            &format!("[{}]", vec![event; 10_000].join(",")),
            "{}",
            &format!("[{}]", vec![rename; corrections].join(",")),
            "UTC",
        )
    };
    assert_eq!(applied(&looked(most / 10_000)).1, None);
    assert_eq!(applied(&looked(most / 10_000 + 1)).1, TOO_MUCH);
}

/// Each event a correction finds is listed, which is ten glances beside the one that finds it
#[test]
fn what_corrections_find_past_the_limit_is_an_error() {
    let each = 1000 * (1 + usize::try_from(in_glances(1)).unwrap());
    let most = usize::try_from(WORK_MOST).unwrap() / each;
    assert_eq!(applied(&shared(1000, most)).1, None);
    assert_eq!(applied(&shared(1000, most + 1)).1, TOO_MUCH);
}

/// As many lab events of one key as a day's corrections are for, each with its own by the results it holds
#[test]
fn a_day_s_lab_events_each_have_their_own_correction() {
    let n = 1100;
    let named = |id: usize| (0..20).map(move |row| format!("Test {id} {row}"));
    let events = (1..=n)
        .map(|id| format!(r#"{{"id": {id}, "k": "labitem", "t": "2026-03-08", "key": "k"}}"#));
    let rows = (1..=n).map(|id| {
        let rows = named(id).map(|name| format!(r#"["{name}", "1"]"#));
        format!(
            r#""{id}": {{"rows": [{}]}}"#,
            rows.collect::<Vec<_>>().join(",")
        )
    });
    let corrections = (1..=n).map(|id| {
        let held = named(id).map(|name| format!(r#""test:{}""#, name.to_ascii_lowercase()));
        let held = held.collect::<Vec<_>>().join(",");
        format!(r#"["k", "rename", null, {{"title": "{id}", "holds": [{held}]}}]"#)
    });
    let all = made(
        &format!("[{}]", events.collect::<Vec<_>>().join(",")),
        &format!("{{{}}}", rows.collect::<Vec<_>>().join(",")),
        &format!("[{}]", corrections.collect::<Vec<_>>().join(",")),
        "UTC",
    );
    let (records, error) = applied(&all);
    assert_eq!(error, None);
    let own = |event: &Event| event.title.as_deref() == Some(&*event.id.to_string());
    assert!(records.events.iter().all(own));
}

// ---------------------------------------------------------------- days

#[test]
fn moved_times_match_python() {
    for (line, args, said) in table(DAYS, "shifted") {
        let (days, mins) = (int(&arg(&args, 1)).unwrap(), int(&arg(&args, 2)).unwrap());
        let got = shifted(text(&arg(&args, 0)), days, mins);
        assert_eq!(got.map_or(Value::Null, Value::Str), said, "line {line}");
    }
}

fn pair(days: i64, mins: i64) -> Value {
    parsed(&format!("[{days}, {mins}]")).unwrap_or(Value::Null)
}

fn refused(sentence: &str) -> Value {
    parsed(&format!(r#"{{"no": "{sentence}"}}"#)).unwrap_or(Value::Null)
}

#[test]
fn day_shifts_match_python() {
    let rows = table(DAYS, "shift");
    for (line, args, said) in &rows {
        let t = arg(&args.clone(), 0);
        let got = day_shift(
            text(&t),
            text(&arg(args, 1)),
            int(&arg(args, 2)),
            int(&arg(args, 3)),
        );
        let got = match got {
            Ok((days, mins)) => pair(days.into(), mins.into()),
            Err(no) => refused(no.0),
        };
        assert_eq!(&got, said, "line {line}");
    }
    assert_eq!(rows.len(), 1500);
}

#[test]
fn stored_shifts_match_python() {
    for (line, args, said) in table(DAYS, "value") {
        let got = match result_shift(&object(&arg(&args, 0))) {
            Ok((days, mins)) => pair(days, mins),
            Err(no) => refused(no.0),
        };
        assert_eq!(got, said, "line {line}");
    }
    for (line, args, said) in table(DAYS, "valid") {
        // `str(day or "")`
        let day = match arg(&args, 0) {
            Value::Str(s) => s,
            Value::Int(n) => pycompat::json::py_str(&Value::Int(n)),
            Value::Bool(true) => "True".to_owned(),
            _ => String::new(),
        };
        let got = match valid_day(&day) {
            Ok(day) => Value::Str(day),
            Err(no) => refused(no.0),
        };
        assert_eq!(got, said, "line {line}");
    }
}

#[test]
fn three_at_night_utc_moves_by_the_viewers_day() {
    // 03:00Z on the 8th is the evening of the 7th in New York: to the 6th there is one day back
    let t = "2026-03-08T03:00:00Z";
    assert_eq!(day_shift(t, "2026-03-06", Some(-1), Some(0)), Ok((-1, 0)));
    assert_eq!(shifted(t, -1, 0).as_deref(), Some("2026-03-07T03:00:00Z"));
    // without an offset the day written is everyone's
    assert_eq!(
        day_shift("2026-03-08T03:00:00", "2026-03-06", Some(-1), None),
        Ok((-2, 0))
    );
}

#[test]
fn days_past_the_calendar_are_refused() {
    assert_eq!(shifted("9999-12-31", 1, 0), None);
    assert_eq!(shifted("0001-01-01T00:00", 0, -1), None);
    assert_eq!(shifted("2026-03-08", i64::MAX, i64::MIN), None);
    for days in [4_000_001, i64::MIN, i64::MAX] {
        assert!(day_shift("2026-03-08T03:00:00Z", "2026-03-08", Some(days), None).is_err());
    }
}

// ---------------------------------------------------------------- the recordings

/// Each case's records before and after `edits`
#[test]
fn edits_as_recorded() {
    let mut compared = 0;
    for case in cases("steps").unwrap() {
        let held = case.value("steps").unwrap();
        if held == Value::Null || is_summarised(&held) || object(&held).get("edits").is_none() {
            continue;
        }
        let Some(rows) = rows(&case).unwrap() else {
            continue;
        };
        let world = world(&case).unwrap();
        let before = steps::before(&held, "edits");
        let after = steps::after(&held, "edits");
        let mut got = Records::read(before, &mut Unread::default());
        let applied = apply(&mut got, &rows, None, &world.ctx()).unwrap();
        let got = got.write();
        for key in ["events", "details", "labs", "costs", "edits"] {
            assert_eq!(
                got.get(key).map(common::canon::dumps),
                after.get(key).map(common::canon::dumps),
                "{} {key}",
                case.id
            );
        }
        let unlisted = after.get("_unlisted").filter(|v| **v != Value::Null);
        assert_eq!(
            applied
                .unlisted
                .map(|u| common::canon::dumps(&Value::Object(u.write()))),
            unlisted.map(common::canon::dumps),
            "{}",
            case.id
        );
        // a set, as the recordings write one
        let theirs = after.get("_hiddenKeys").map(object).unwrap_or_default();
        let theirs: BTreeSet<String> = list(theirs.get("~set").unwrap_or(&Value::Null))
            .iter()
            .map(|key| text(key).to_owned())
            .collect();
        assert_eq!(applied.hidden_keys, theirs, "{}", case.id);
        compared += usize::from(!rows.edits.is_empty());
    }
    assert!(compared >= 3, "{compared}");
}

// ---------------------------------------------------------------- values that are no object

/// Values Python takes for true that are no object
const DAMAGED: [&str; 4] = ["[1]", "5", r#""x""#, "true"];

const TWO: &str = r#"[{"id": 1, "k": "visit", "t": "2026-03-08T09:00:00", "title": "A", "key": "a"},
                      {"id": 2, "k": "labitem", "t": "2026-03-08", "title": "B", "key": "b"},
                      {"id": 3, "k": "stay", "t": "2026-03-08", "title": "C", "key": "c",
                       "end": "2026-03-09"}]"#;

fn listed(got: &Value) -> Vec<Value> {
    list(&field(&field(got, "data"), "edits")).to_vec()
}

fn events_of(got: &Value) -> Vec<Value> {
    list(&field(&field(got, "data"), "events")).to_vec()
}

fn ids_of(got: &Value) -> Vec<i64> {
    events_of(got)
        .iter()
        .filter_map(|e| int(&field(e, "id")))
        .collect()
}

#[test]
fn a_value_that_is_no_object_still_hides() {
    for value in DAMAGED {
        let made_of = format!(r#"[["a", "hide", null, {value}], ["b", "hide", null, {value}]]"#);
        let got = outcome(&made(TWO, "{}", &made_of, "UTC").unwrap()).unwrap();
        assert_eq!(ids_of(&got), [3], "{value}");
        let found: Vec<Value> = listed(&got).iter().map(|e| field(e, "found")).collect();
        assert_eq!(found, [true, true].map(Value::Bool), "{value}");
    }
}

#[test]
fn a_value_that_is_no_object_changes_nothing_else() {
    let untouched = outcome(&made(TWO, "{}", "[]", "UTC").unwrap()).unwrap();
    for value in DAMAGED {
        for action in ["rename", "date", "kind", "merge"] {
            let other = if action == "merge" { r#""c""# } else { "null" };
            let made_of = format!(r#"[["a", "{action}", {other}, {value}]]"#);
            let got = outcome(&made(TWO, "{}", &made_of, "UTC").unwrap()).unwrap();
            assert_eq!(events_of(&got), events_of(&untouched), "{action} {value}");
            let entry = listed(&got).first().cloned().unwrap();
            assert_eq!(field(&entry, "found"), Value::Bool(false), "{action}");
            assert_eq!(list(&field(&entry, "ids")), [], "{action}");
        }
    }
}

#[test]
fn a_stay_is_marked_as_none_whatever_its_value() {
    for value in DAMAGED {
        let made_of = format!(r#"[["c", "not_stay", null, {value}]]"#);
        let got = outcome(&made(TWO, "{}", &made_of, "UTC").unwrap()).unwrap();
        let stay = events_of(&got).last().cloned().unwrap();
        assert_eq!(field(&stay, "k"), Value::Str("visit".to_owned()), "{value}");
    }
}

#[test]
fn a_value_that_is_no_object_is_exported_as_an_empty_one() {
    for value in DAMAGED {
        let made_of = format!(r#"[["a", "hide", null, {value}]]"#);
        let got = outcome(&made(TWO, "{}", &made_of, "UTC").unwrap()).unwrap();
        let export = list(&field(&got, "export")).to_vec();
        let said = field(export.first().unwrap(), "value");
        assert_eq!(style(&said), "{}", "{value}");
    }
}

// ---------------------------------------------------------------- order and odd rows

#[test]
fn corrections_are_applied_in_the_order_of_their_ids() {
    let value = made(
        TWO,
        "{}",
        r#"[["a", "rename", null, {"title": "First"}], ["a", "rename", null, {"title": "Last"}]]"#,
        "UTC",
    )
    .unwrap();
    let scene = scene(&value);
    let mut rows = scene.rows;
    rows.edits.reverse();
    let mut records = scene.records;
    apply(&mut records, &rows, None, &a_world().unwrap().ctx()).unwrap();
    let title = records.events.first().and_then(|e| e.title.as_deref());
    assert_eq!(title, Some("Last"));
}

#[test]
fn a_merged_that_is_no_list_is_replaced() {
    let events = r#"[{"id": 1, "k": "visit", "t": "2026-03-08", "title": "A", "key": "a"},
                     {"id": 2, "k": "visit", "t": "2026-03-08", "title": "B", "key": "b"}]"#;
    let details = r#"{"1": {"merged": "x"}}"#;
    let got =
        outcome(&made(events, details, r#"[["a", "merge", "b", {}]]"#, "UTC").unwrap()).unwrap();
    let merged = field(
        &field(&field(&field(&got, "data"), "details"), "1"),
        "merged",
    );
    assert_eq!(list(&merged).len(), 1);
}

#[test]
fn days_as_far_as_a_number_goes_are_no_day() {
    assert_eq!(shifted("2026-03-08", i64::MIN, 0), None);
    assert_eq!(shifted("2026-03-08T09:00", 0, i64::MIN), None);
}

// ---------------------------------------------------------------- what is copied, and the work

/// `n` entries of a kind, each merged into the one before it, as made from the last up
fn chain(
    n: usize,
    kind: &str,
    details: impl Fn(usize) -> String,
    sub: usize,
) -> Result<Value, String> {
    let events: Vec<String> = (1..=n)
        .map(|id| {
            let sub = if id == n && sub > 0 {
                format!(r#", "sub": "{}""#, "s".repeat(sub))
            } else {
                String::new()
            };
            format!(r#"{{"id": {id}, "k": "{kind}", "t": "2026-03-08", "key": "k{id}"{sub}}}"#)
        })
        .collect();
    let details: Vec<String> = (1..=n)
        .map(|id| format!(r#""{id}": {}"#, details(id)))
        .collect();
    let merges: Vec<String> = (1..n)
        .rev()
        .map(|id| format!(r#"["k{id}", "merge", "k{}", {{}}]"#, id + 1))
        .collect();
    made(
        &format!("[{}]", events.join(",")),
        &format!("{{{}}}", details.join(",")),
        &format!("[{}]", merges.join(",")),
        "UTC",
    )
}

/// The records of a scene once its corrections are applied, and the error where they are not
fn applied(value: &Result<Value, String>) -> (Records, Option<LogicError>) {
    let Ok((value, world)) = value.as_ref().map(|v| (v, a_world())) else {
        return (Records::default(), Some(LogicError::Taken));
    };
    let Ok(world) = world else {
        return (Records::default(), Some(LogicError::Taken));
    };
    let scene = scene(value);
    let mut records = scene.records;
    let error = apply(&mut records, &scene.rows, None, &world.ctx()).err();
    (records, error)
}

const TOO_MUCH: Option<LogicError> = Some(LogicError::TooMuch(Limit::Corrections));

#[test]
fn a_long_chain_of_short_merges_is_taken() {
    let visit = |_| r#"{"type": "visit"}"#.to_owned();
    let item = |id| format!(r#"{{"type": "lab", "rows": [["T{id}", "4.1", "mg/dL"]]}}"#);
    let day = |id| format!(r#"{{"type": "labday", "ids": [{}]}}"#, 10_000 + id);
    // a long text travels the whole chain without being copied
    let (records, error) = applied(&chain(2800, "visit", visit, 100_000));
    assert_eq!((records.events.len(), error), (1, None));
    let (records, error) = applied(&chain(2800, "labitem", item, 0));
    assert_eq!((records.events.len(), error), (1, None));
    let rows = field(records.details.get("1").unwrap_or(&Value::Null), "rows");
    assert_eq!(list(&rows).len(), 2800);
    let (records, error) = applied(&chain(2800, "lab", day, 0));
    assert_eq!((records.events.len(), error), (1, None));
}

/// `n` visits merged into one with a title of a mebibyte, each merge listed with it
fn long_title(n: usize) -> Result<Value, String> {
    let first = format!(
        r#"{{"id": 1, "k": "visit", "t": "2026-03-08", "key": "a", "title": "{}"}}"#,
        "t".repeat(1 << 20)
    );
    let others = (2..n + 2)
        .map(|id| format!(r#"{{"id": {id}, "k": "visit", "t": "2026-03-08", "key": "b{id}"}}"#));
    let events: Vec<String> = std::iter::once(first).chain(others).collect();
    let merges: Vec<String> = (2..n + 2)
        .map(|id| format!(r#"["a", "merge", "b{id}", {{}}]"#))
        .collect();
    made(
        &format!("[{}]", events.join(",")),
        "{}",
        &format!("[{}]", merges.join(",")),
        "UTC",
    )
}

#[test]
fn a_long_text_copied_by_many_merges_has_a_limit() {
    assert_eq!(applied(&long_title(100)).1, None);
    assert_eq!(applied(&long_title(135)).1, TOO_MUCH);
}

#[test]
fn a_long_title_given_to_many_entries_has_a_limit() {
    let renamed = |n: usize| {
        let events: Vec<String> = (1..=n)
            .map(|id| format!(r#"{{"id": {id}, "k": "visit", "t": "2026-03-08", "key": "k"}}"#))
            .collect();
        let title = "t".repeat(1 << 20);
        let made_of = format!(r#"[["k", "rename", null, {{"title": "{title}"}}]]"#);
        let events = format!("[{}]", events.join(","));
        made(&events, "{}", &made_of, "UTC")
    };
    assert_eq!(applied(&renamed(100)).1, None);
    assert_eq!(applied(&renamed(135)).1, TOO_MUCH);
}

/// Lab days of 20,000 listed ids, `n` more of one each merged into it: each merge looks at what is listed
fn long_list(n: usize) -> Result<Value, String> {
    let day =
        |id: usize| format!(r#"{{"id": {id}, "k": "lab", "t": "2026-03-08", "key": "d{id}"}}"#);
    let events: Vec<String> = (1..n + 2).map(day).collect();
    let ids: Vec<String> = (100_000..120_000).map(|id| id.to_string()).collect();
    let mut details = vec![format!(
        r#""1": {{"type": "labday", "ids": [{}]}}"#,
        ids.join(",")
    )];
    details.extend(
        (2..n + 2).map(|id| format!(r#""{id}": {{"type": "labday", "ids": [{}]}}"#, 200_000 + id)),
    );
    let merges: Vec<String> = (2..n + 2)
        .map(|id| format!(r#"["d1", "merge", "d{id}", {{}}]"#))
        .collect();
    made(
        &format!("[{}]", events.join(",")),
        &format!("{{{}}}", details.join(",")),
        &format!("[{}]", merges.join(",")),
        "UTC",
    )
}

#[test]
fn merges_into_a_long_list_have_a_limit() {
    assert_eq!(applied(&long_list(400)).1, None);
    assert_eq!(applied(&long_list(900)).1, TOO_MUCH);
}

/// `rules` rules that each move each of 1,000 visits
fn ruled(rules: usize) -> Result<Value, String> {
    let events: Vec<String> = (1..=1000)
        .map(|id| format!(r#"{{"id": {id}, "k": "visit", "t": "2026-03-08", "title": "V"}}"#))
        .collect();
    let rule = r#"["r", "kind_rule", null, {"title": "V", "source": null, "from": "visit", "k": "visit"}]"#;
    made(
        &format!("[{}]", events.join(",")),
        "{}",
        &format!("[{}]", vec![rule; rules].join(",")),
        "UTC",
    )
}

#[test]
fn rules_over_many_entries_have_a_limit() {
    assert_eq!(applied(&ruled(1500)).1, None);
    assert_eq!(applied(&ruled(2500)).1, TOO_MUCH);
}

/// `n` lab events listed by a hidden lab day, each merged into the one before: what is hidden is listed with all it
/// holds, so each merge copies
fn hidden_chain(n: usize) -> Result<Value, String> {
    let mut events = vec![r#"{"id": 9999, "k": "lab", "t": "2026-03-08", "key": "d"}"#.to_owned()];
    let note = "n".repeat(1 << 20);
    let mut details = Vec::new();
    for id in 1..=n {
        events.push(format!(
            r#"{{"id": {id}, "k": "labitem", "t": "2026-03-08", "key": "k{id}"}}"#
        ));
        // the last one's alone is long: every merge hands it on
        details.push(if id == n {
            format!(r#""{id}": {{"note": "{note}"}}"#)
        } else {
            format!(r#""{id}": {{}}"#)
        });
    }
    let ids: Vec<String> = (1..=n).map(|id| id.to_string()).collect();
    details.push(format!(r#""9999": {{"ids": [{}]}}"#, ids.join(",")));
    let mut made_of = vec![r#"["d", "hide", null, {}]"#.to_owned()];
    made_of.extend(
        (1..n)
            .rev()
            .map(|id| format!(r#"["k{id}", "merge", "k{}", {{}}]"#, id + 1)),
    );
    made(
        &format!("[{}]", events.join(",")),
        &format!("{{{}}}", details.join(",")),
        &format!("[{}]", made_of.join(",")),
        "UTC",
    )
}

#[test]
fn what_a_merge_must_copy_has_a_limit() {
    assert_eq!(applied(&hidden_chain(100)).1, None);
    assert_eq!(applied(&hidden_chain(135)).1, TOO_MUCH);
}

/// A lab event with a row of a long name, listed by `n` lab days of one key, and a correction that asks what each holds
fn held_by_many(n: usize) -> Result<Value, String> {
    let mut events = vec![r#"{"id": 1, "k": "labitem", "t": "2026-03-08"}"#.to_owned()];
    let mut details = vec![format!(
        r#""1": {{"rows": [["{}", "1"]]}}"#,
        "n".repeat(1 << 20)
    )];
    for id in 2..n + 2 {
        events.push(format!(
            r#"{{"id": {id}, "k": "lab", "t": "2026-03-08", "key": "d"}}"#
        ));
        details.push(format!(r#""{id}": {{"ids": [1]}}"#));
    }
    made(
        &format!("[{}]", events.join(",")),
        &format!("{{{}}}", details.join(",")),
        r#"[["d", "rename", null, {"title": "x", "holds": ["test:gone"]}]]"#,
        "UTC",
    )
}

#[test]
fn what_lab_days_are_found_to_hold_has_a_limit() {
    assert_eq!(applied(&held_by_many(100)).1, None);
    assert_eq!(applied(&held_by_many(135)).1, TOO_MUCH);
}
