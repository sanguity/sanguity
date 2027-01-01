//! The medications list and its strengths, against what 0.4.2 makes of the same
//! (`python3 tools/pycompat_data.py records_strengths`, `records_spans` and `records_entries`) and against the recorded
//! steps and lists

mod common;
#[path = "common/steps.rs"]
mod steps;

use std::collections::BTreeMap;

use common::recorded::{World, case, cases, is_summarised, parsed, rows, world};
use pycompat::date::Date;
use pycompat::json::{self, Object, Style, Value};
use pycompat::zone::Zone;
use records::Edition;
use records::meds::list::strength::{Amount, Strengths, apart, one_each, strengths};
use records::meds::list::{
    BOTH, DIRECTIONS, HiddenMed, LATER, Med, MedEntry, Meds, SEVERAL, Span, Taken, as_known,
    bare_name, beside, current, directions, each_directions, entries, gaps, hidden_test, history,
    ids_of, lead, list as listed_meds, newest_first, periods, restarts, says_over, stopped_since,
    strength_current, taken_on, typed_strength, unsure,
};
use records::snapshot::records::Records;
use records::snapshot::rows::MedEntryRow;
use records::snapshot::unread::Unread;

const STRENGTHS: &str = include_str!("data/records_strengths.tsv");
const SPANS: &str = include_str!("data/records_spans.tsv");

/// The rows of `name` in `table`: their line numbers, arguments and what Python says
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

fn text(v: &Value) -> &str {
    match v {
        Value::Str(text) => text,
        _ => "",
    }
}

fn at(v: &Value, i: usize) -> &Value {
    list(v).get(i).unwrap_or(&Value::Null)
}

fn string(s: &str) -> Value {
    Value::Str(s.to_owned())
}

/// `json.dumps(v, separators=(",", ":"))`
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

fn kinds(found: &Strengths) -> Value {
    let amount = |a: &Amount| match a {
        Amount::Number(bits) => Value::Float(f64::from_bits(*bits)),
        Amount::Text(said) => string(&said.to_string()),
    };
    let kind = |(kind, values): (&'static str, &[Amount])| {
        Value::Array(vec![
            string(kind),
            Value::Array(values.iter().map(amount).collect()),
        ])
    };
    Value::Array(found.kinds().map(kind).collect())
}

#[test]
fn strengths_match_python() {
    let rows = table(STRENGTHS, "strengths");
    assert!(rows.len() > 900);
    for (line, args, said) in rows {
        let title = text(at(&args, 0));
        assert_eq!(
            compact(&kinds(&strengths(title))),
            compact(&said),
            "line {line}"
        );
    }
}

#[test]
fn a_strength_is_written_as_python_writes_it() {
    let rows = table(STRENGTHS, "said");
    assert!(rows.len() > 900);
    for (line, args, said) in rows {
        assert_eq!(
            strengths(text(at(&args, 0))).said(),
            text(&said),
            "line {line}"
        );
    }
}

#[test]
fn titles_are_told_apart_as_python_tells_them() {
    let rows = table(STRENGTHS, "apart");
    assert!(rows.len() > 1000);
    for (line, args, said) in rows {
        let (a, b) = (strengths(text(at(&args, 0))), strengths(text(at(&args, 1))));
        assert_eq!(Value::Bool(apart(&a, &b)), said, "line {line}");
    }
}

#[test]
fn one_of_each_strength_stands_as_in_python() {
    let rows = table(STRENGTHS, "one_each");
    assert!(rows.len() > 200);
    for (line, args, said) in rows {
        let listed: Vec<(&str, Option<u32>)> = list(&args)
            .iter()
            .map(|pair| {
                let together = match at(pair, 1) {
                    Value::Int(json::Int::Small(n)) => u32::try_from(*n).ok(),
                    _ => None,
                };
                (text(at(pair, 0)), together)
            })
            .collect();
        let stand = one_each(&listed).into_iter().map(Value::Bool).collect();
        assert_eq!(compact(&Value::Array(stand)), compact(&said), "line {line}");
    }
}

#[test]
fn a_title_gives_its_strength_by_value() {
    let said = |title: &str| strengths(title).said();
    assert_eq!(said("Tacrolimus 1 mg capsule"), "1mg");
    assert_eq!(said("TACROLIMUS 0.5MG CAP"), "0.5mg");
    assert_eq!(said("Examplol 500 mcg"), "0.5mg");
    assert_eq!(said("Examplol 1 g"), "1000mg");
    assert_eq!(said("Vitamin B12 tablet"), "");
    // a number that can't be told is never taken for another
    assert_eq!(said("Examplol 1.000 mg"), "1.000 mgmg");
    let differ = |a, b| apart(&strengths(a), &strengths(b));
    assert!(differ("Examplol 1 mg", "Examplol 10 mg"));
    assert!(differ("Examplol 1 mg", "Examplol 1 mcg"));
    assert!(differ("Examplol 1.000 mg", "Examplol 1 mg"));
    assert!(!differ("Examplol 1 mg", "Examplol 1000 mcg"));
    assert!(!differ("Examplol", "Examplol 10 mg"));
}

fn world_on(today: &str, edition: Edition) -> Option<World> {
    let mut world = world(&case("server/made/person")).ok()?;
    world.today = Date::parse(today)?;
    world.edition = edition;
    Some(world)
}

fn records(events: &Value, details: &Value) -> Records {
    let mut map = Object::new();
    map.insert("events", events.clone());
    map.insert("details", details.clone());
    Records::read(map, &mut Unread::default())
}

fn written(meds: &[Med]) -> Value {
    Value::Array(meds.iter().map(|m| Value::Object(m.write())).collect())
}

#[test]
fn spans_match_python() {
    let rows = table(SPANS, "history");
    assert!(rows.len() > 400);
    for (line, args, said) in rows {
        let edition = if at(&args, 1) == &Value::Bool(true) {
            Edition::Phone
        } else {
            Edition::Server
        };
        let world = world_on(text(at(&args, 0)), edition);
        assert!(world.is_some(), "line {line}");
        let Some(world) = world else { continue };
        let found = history(&records(at(&args, 2), at(&args, 3)), &world.ctx());
        let found = found.map(|found| compact(&written(&found)));
        assert_eq!(found.ok(), Some(compact(&said)), "line {line}");
    }
}

#[test]
fn a_status_says_it_is_over_as_in_python() {
    let rows = table(SPANS, "status");
    assert!(rows.len() > 50);
    for (line, args, said) in rows {
        let status = text(at(&args, 0));
        let both = Value::Array(
            [Edition::Server, Edition::Phone]
                .map(|edition| Value::Bool(says_over(status, edition)))
                .to_vec(),
        );
        assert_eq!(compact(&both), compact(&said), "line {line}");
    }
}

#[test]
fn both_editions() {
    // the server reads "hold" and "paused" where a phone's words don't go
    assert!(says_over("paused", Edition::Server));
    assert!(!says_over("paused", Edition::Phone));
    assert!(says_over("Terminated", Edition::Server));
    assert!(!says_over("Terminated", Edition::Phone));
    assert!(says_over("No longer taking", Edition::Phone));
    assert!(says_over("No longer taking", Edition::Server));
}

/// The list of one listing of "Examplol 5 mg" from 2026-01-01 with this detail, on `today`
fn one(detail: &str, today: &str, edition: Edition) -> Option<Vec<Med>> {
    let events =
        parsed(r#"[{"id": 1, "k": "med", "t": "2026-01-01", "title": "Examplol 5 mg", "imp": 1}]"#)
            .ok()?;
    let details = parsed(&format!(r#"{{"1": {detail}}}"#)).ok()?;
    let world = world_on(today, edition)?;
    history(&records(&events, &details), &world.ctx()).ok()
}

#[test]
fn an_end_today_is_current_today_and_over_tomorrow() {
    // the same rows, two values of today
    let detail = r#"{"end": "2026-11-15"}"#;
    for (today, runs) in [("2026-11-14", true), ("2026-11-15", false)] {
        let meds = one(detail, today, Edition::Server).unwrap_or_default();
        let day = Date::parse(today);
        assert_eq!(meds.len(), 1);
        assert_eq!(
            meds.first().zip(day).map(|(m, d)| current(m, d)),
            Some(runs)
        );
        assert_eq!(
            meds.first().and_then(|m| m.stop.as_deref()),
            Some("2026-11-15")
        );
    }
    // one the records have as over already, its end still to come, ended on its record's day
    let completed = r#"{"end": "2026-12-01", "status": "Completed"}"#;
    let meds = one(completed, "2026-11-15", Edition::Server).unwrap_or_default();
    assert_eq!(
        meds.first().and_then(|m| m.stop.as_deref()),
        Some("2026-01-01")
    );
    let day = Date::parse("2026-11-15");
    assert_eq!(
        meds.first().zip(day).map(|(m, d)| current(m, d)),
        Some(false)
    );
}

#[test]
fn no_clock_is_asked() {
    let world = world_on("2026-11-15", Edition::Server);
    let later = world_on("2026-11-15", Edition::Server).map(|mut world| {
        world.now.hour = 23;
        world.now.date.year = 2031;
        world
    });
    let (Some(world), Some(later)) = (world, later) else {
        assert!(world_on("2026-11-15", Edition::Server).is_some());
        return;
    };
    let mut found = 0;
    for (line, args, _) in table(SPANS, "history") {
        let read = records(at(&args, 2), at(&args, 3));
        let (first, second) = (history(&read, &world.ctx()), history(&read, &later.ctx()));
        assert!(first.is_ok() && second.is_ok(), "line {line}");
        let first = written(&first.unwrap_or_default());
        let second = written(&second.unwrap_or_default());
        assert_eq!(compact(&first), compact(&second), "line {line}");
        found += usize::from(first != Value::Array(Vec::new()));
    }
    assert!(found > 300);
}

const ENTRIES: &str = include_str!("data/records_entries.tsv");

fn field<'a>(v: &'a Value, key: &str) -> &'a Value {
    match v {
        Value::Object(map) => map.get(key).unwrap_or(&Value::Null),
        _ => &Value::Null,
    }
}

fn whole(v: &Value) -> i64 {
    match v {
        Value::Int(json::Int::Small(n)) => *n,
        _ => 0,
    }
}

/// `med_entries` rows as the table writes them
fn entry_rows(given: &Value) -> Vec<MedEntryRow> {
    let row = |r: &Value| MedEntryRow {
        id: whole(field(r, "id")),
        profile_id: 1,
        body: field(r, "body").clone(),
        created_by: Some(1),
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

fn listing(rows: &Value) -> Option<Vec<MedEntry>> {
    entries(&entry_rows(rows), &|id| format!("r{id}")).ok()
}

/// A case of the entries table, on its day and edition
struct Given {
    world: World,
    records: Records,
    rows: Value,
}

impl Given {
    fn read(args: &Value) -> Option<Given> {
        let edition = if at(args, 1) == &Value::Bool(true) {
            Edition::Phone
        } else {
            Edition::Server
        };
        Some(Given {
            world: world_on(text(at(args, 0)), edition)?,
            records: records(at(args, 2), at(args, 3)),
            rows: at(args, 4).clone(),
        })
    }

    fn meds(&self) -> Option<Meds> {
        listed_meds(&self.records, &listing(&self.rows)?, &self.world.ctx()).ok()
    }
}

fn given_cases() -> BTreeMap<i64, Given> {
    let read =
        |(_, args, said): (usize, Value, Value)| Some((whole(at(&args, 0)), Given::read(&said)?));
    table(ENTRIES, "case")
        .into_iter()
        .filter_map(read)
        .collect()
}

fn both(meds: &Meds) -> Value {
    let hidden = meds.hidden.iter().map(|h| Value::Object(h.write()));
    Value::Array(vec![
        written(&meds.medications),
        Value::Array(hidden.collect()),
    ])
}

#[test]
fn entries_and_changes_match_python() {
    let cases = given_cases();
    let rows = table(ENTRIES, "list");
    assert!(rows.len() > 250);
    for (line, args, said) in rows {
        let given = cases.get(&whole(at(&args, 0)));
        assert!(given.is_some(), "line {line}");
        let Some(given) = given else { continue };
        let found = match given.meds() {
            Some(meds) => compact(&both(&meds)),
            None => compact(&string("refused")),
        };
        assert_eq!(found, compact(&said), "line {line}");
    }
}

fn optional(s: Option<&str>) -> Value {
    s.map_or(Value::Null, string)
}

fn object(pairs: Vec<(&'static str, Value)>) -> Value {
    let mut map = Object::new();
    for (key, value) in pairs {
        map.insert(key, value);
    }
    Value::Object(map)
}

fn taken_written(taken: Option<Taken>) -> Value {
    let Some(taken) = taken else {
        return Value::Null;
    };
    let one = |t: &records::meds::list::TakenStrength| {
        object(vec![
            ("strength", string(&t.strength)),
            ("stopped", optional(t.stopped.as_deref())),
            ("end", optional(t.end.as_deref())),
        ])
    };
    object(vec![
        ("latest", string(&taken.latest)),
        ("taken", Value::Array(taken.taken.iter().map(one).collect())),
    ])
}

/// What is read of a medication, as the table's `reads` writes it
fn reads(med: &Med, day: Date, title: &str, since: Date) -> Value {
    let spans = &med.spans;
    let listed: Vec<&Span> = spans.iter().filter(|s| !s.till().is_empty()).collect();
    let place = |span: &&Span| {
        let found = spans.iter().position(|s| std::ptr::eq(s, *span));
        Value::Int(json::Int::Small(
            found.and_then(|i| i64::try_from(i).ok()).unwrap_or(-1),
        ))
    };
    let pair =
        |(a, b): &(String, Option<String>)| Value::Array(vec![string(a), optional(b.as_deref())]);
    let gap = |(a, b): &(String, String)| Value::Array(vec![string(a), string(b)]);
    let restart = |r: &records::meds::list::Restart| {
        let mut pairs = Vec::new();
        if let Some(stopped) = &r.stopped {
            pairs.push(("stopped", string(stopped)));
        }
        pairs.push(("again", string(&r.again)));
        object(pairs)
    };
    let ids = ids_of(med)
        .into_iter()
        .map(|id| Value::Int(json::Int::Small(id)));
    object(vec![
        ("current", Value::Bool(current(med, day))),
        (
            "periods",
            Value::Array(periods(med).iter().map(pair).collect()),
        ),
        ("gaps", Value::Array(gaps(med).iter().map(gap).collect())),
        (
            "restarts",
            Value::Array(restarts(med).iter().map(restart).collect()),
        ),
        ("lead", optional(lead(spans).map(|s| s.title.as_str()))),
        (
            "beside",
            Value::Array(beside(spans).iter().map(place).collect()),
        ),
        ("unsure", optional(unsure(med, &listed, day))),
        (
            "newest",
            Value::Array(newest_first(&listed, spans).iter().map(place).collect()),
        ),
        (
            "directions",
            Value::Array(
                each_directions(spans, day)
                    .into_iter()
                    .map(string)
                    .collect(),
            ),
        ),
        ("said", string(&directions(spans, day))),
        ("typed", string(&typed_strength(med))),
        ("taken", taken_written(taken_on(med, day))),
        (
            "stopped_since",
            stopped_since(med, title, since, day).map_or(Value::Null, Value::Bool),
        ),
        (
            "strength_current",
            Value::Bool(strength_current(med, title, day)),
        ),
        ("ids", Value::Array(ids.collect())),
    ])
}

#[test]
fn what_is_read_of_a_medication_matches_python() {
    let cases = given_cases();
    let rows = table(ENTRIES, "reads");
    assert!(rows.len() > 200);
    for (line, args, said) in rows {
        let meds = cases.get(&whole(at(&args, 0))).and_then(Given::meds);
        let days = (
            Date::parse(text(at(&args, 1))),
            Date::parse(text(at(&args, 3))),
        );
        let (Some(meds), (Some(day), Some(since))) = (meds, days) else {
            assert_eq!(compact(&said), "", "line {line}");
            continue;
        };
        let title = text(at(&args, 2));
        let found = meds.medications.iter().map(|m| reads(m, day, title, since));
        assert_eq!(
            compact(&Value::Array(found.collect())),
            compact(&said),
            "line {line}"
        );
    }
}

#[test]
fn the_medications_of_a_day_match_python() {
    let cases = given_cases();
    let rows = table(ENTRIES, "as_on");
    assert!(rows.len() > 400);
    for (line, args, said) in rows {
        let given = cases.get(&whole(at(&args, 0)));
        let day = Date::parse(text(at(&args, 1)));
        let zone = Zone::named(text(at(&args, 2)));
        let (Some(given), Some(day), Some(zone)) = (given, day, zone) else {
            assert_eq!(compact(&said), "", "line {line}");
            continue;
        };
        let then = given
            .meds()
            .and_then(|meds| as_known(&given.records, &meds, day, &zone, &given.world.ctx()).ok())
            .map(|then| compact(&written(&then.medications)));
        assert_eq!(then, Some(compact(&said)), "line {line}");
    }
}

#[test]
fn a_listing_as_of_a_day_holds_nothing_later() {
    let events = parsed(
        r#"[{"id": 1, "k": "med", "t": "2026-01-01", "title": "Examplol 5 mg", "imp": 1},
            {"id": 2, "k": "med", "t": "2026-06-01", "title": "Examplol 10 mg", "imp": 2},
            {"id": 3, "k": "med", "t": "2026-07-01", "title": "Fictivam 1 mg", "imp": 2},
            {"id": 4, "k": "rx", "t": "2026-08-01", "title": "Examplol 10 mg", "imp": 3}]"#,
    );
    let details = parsed(r#"{"1": {"end": "2026-09-01", "status": "Active"}}"#);
    let (Ok(events), Ok(details)) = (events, details) else {
        assert!(parsed("[]").is_ok());
        return;
    };
    let world = world_on("2026-11-15", Edition::Server);
    let day = Date::parse("2026-03-01");
    assert!(world.is_some() && day.is_some());
    let (Some(world), Some(day)) = (world, day) else {
        return;
    };
    let read = records(&events, &details);
    let now = listed_meds(&read, &[], &world.ctx()).unwrap_or_default();
    assert_eq!(now.medications.len(), 2);
    let then = as_known(&read, &now, day, &Zone::utc(), &world.ctx()).unwrap_or_default();
    // Fictivam isn't listed yet; Examplol is the 5 mg, with no end, as the one to come hasn't happened
    let names: Vec<&str> = then.medications.iter().map(|m| m.name.as_str()).collect();
    assert_eq!(names, ["Examplol 5 mg"]);
    let med = then.medications.first();
    assert_eq!(med.map(|m| (m.spans.len(), m.fills.len())), Some((1, 0)));
    assert_eq!(med.and_then(|m| m.stop.as_deref()), None);
    assert_eq!(med.map(|m| current(m, day)), Some(true));
}

/// A medication of one listing from 2026-01-01 with the person's change to it, on 2026-11-15
fn changed(change: &str) -> Option<Med> {
    let events =
        parsed(r#"[{"id": 1, "k": "med", "t": "2026-01-01", "title": "Examplol 5 mg", "imp": 1}]"#)
            .ok()?;
    let rows = parsed(&format!(
        r#"[{{"id": 1, "body": {{"key": "examplol", "own": false, {change}}}, "created_name": "sample",
             "created": 1767225600}}]"#
    ))
    .ok()?;
    let world = world_on("2026-11-15", Edition::Server)?;
    let read = records(&events, &Value::Object(Object::new()));
    let meds = listed_meds(&read, &listing(&rows)?, &world.ctx()).ok()?;
    meds.medications.into_iter().next()
}

#[test]
fn a_stop_the_person_gives_ends_it_on_that_day() {
    let runs = |med: Option<Med>, day: &str| {
        med.zip(Date::parse(day))
            .map(|(med, day)| current(&med, day))
    };
    let stopped = r#""stop": "2026-11-15", "status": "Stopped""#;
    assert_eq!(runs(changed(stopped), "2026-11-14"), Some(true));
    assert_eq!(runs(changed(stopped), "2026-11-15"), Some(false));
    // on hold by the person's word: taken no longer, whatever the day given
    let held = r#""stop": "2026-12-01", "status": "On hold""#;
    assert_eq!(runs(changed(held), "2026-11-15"), Some(false));
    assert_eq!(changed(held).map(|m| m.held), Some(true));
    // started again, it is taken from that day
    let again =
        r#""stop": "2026-03-01", "status": "Stopped", "again": [{"from": "2026-05-01", "to": ""}]"#;
    assert_eq!(runs(changed(again), "2026-11-15"), Some(true));
    assert_eq!(
        changed(again).map(|m| gaps(&m)),
        Some(vec![("2026-03-02".to_owned(), "2026-04-30".to_owned())])
    );
}

#[test]
fn a_strength_the_person_gives_names_it() {
    let med = changed(r#""strength": "10 mg""#);
    assert_eq!(med.as_ref().map(|m| m.name.as_str()), Some("Examplol 5 mg"));
    assert_eq!(
        med.as_ref()
            .and_then(|m| lead(&m.spans))
            .map(|s| (s.title.as_str(), s.said.as_deref())),
        Some(("Examplol 5 mg 10 mg", Some("Examplol 5 mg")))
    );
}

#[test]
fn what_is_said_beside_a_list_is_python_s() {
    assert_eq!(
        SEVERAL,
        "The records list more than one strength and don't say whether one replaced another."
    );
    assert_eq!(
        LATER,
        "The records list another strength, no longer taken, and don't say whether one replaced the other."
    );
    assert_eq!(
        DIRECTIONS,
        "The records list more than one set of directions and don't say whether one replaced another."
    );
    assert_eq!(
        BOTH,
        "The records list more than one strength and more than one set of directions, and don't say whether one \
         replaced another."
    );
}

#[test]
fn a_name_without_its_strength_is_python_s() {
    let rows = table(ENTRIES, "bare");
    assert!(rows.len() > 150);
    for (line, args, said) in rows {
        assert_eq!(bare_name(text(at(&args, 0))), text(&said), "line {line}");
    }
}

#[test]
fn a_hidden_medication_s_names_are_python_s() {
    let rows = table(ENTRIES, "hidden");
    assert!(rows.len() > 30);
    for (line, args, said) in rows {
        let hidden: Vec<HiddenMed> = list(at(&args, 0))
            .iter()
            .map(|h| HiddenMed {
                key: text(field(h, "key")).to_owned(),
                name: text(field(h, "name")).to_owned(),
                id: 1,
                start: None,
                stop: None,
            })
            .collect();
        let test = hidden_test(&hidden);
        let found = list(at(&args, 1))
            .iter()
            .map(|name| Value::Bool(test(text(name))));
        assert_eq!(
            compact(&Value::Array(found.collect())),
            compact(&said),
            "line {line}"
        );
    }
}

#[test]
fn medications_are_made_as_recorded() {
    let mut compared = 0;
    for case in cases("steps").unwrap_or_default() {
        let Ok(recorded) = case.value("steps") else {
            continue;
        };
        let Ok(Some(read)) = rows(&case) else {
            continue;
        };
        if is_summarised(&recorded) || field(&recorded, "medications") == &Value::Null {
            continue;
        }
        let before = Records::read(
            steps::before(&recorded, "medications"),
            &mut Unread::default(),
        );
        let after = steps::after(&recorded, "medications");
        let said = field(field(&recorded, "medications"), "out");
        let revs: BTreeMap<i64, &str> = ["medications", "hiddenMeds"]
            .iter()
            .flat_map(|key| list(field(said, key)))
            .flat_map(|m| [field(m, "own"), field(m, "change")])
            .map(|row| (whole(field(row, "id")), text(field(row, "rev"))))
            .collect();
        let rev = |id: i64| revs.get(&id).copied().unwrap_or_default().to_owned();
        let found = entries(&read.med_entries, &rev);
        let world = world(&case);
        let (Ok(found), Ok(world)) = (found, world) else {
            assert_eq!(case.id, "", "not read");
            continue;
        };
        let meds = listed_meds(&before, &found, &world.ctx());
        assert!(meds.is_ok(), "{}", case.id);
        let Ok(meds) = meds else { continue };
        let none = Value::Array(Vec::new());
        let expected = ["medications", "hiddenMeds"]
            .map(|key| after.get(key).unwrap_or(&none).clone())
            .to_vec();
        assert_eq!(
            compact(&both(&meds)),
            compact(&Value::Array(expected)),
            "{}",
            case.id
        );
        compared += 1;
    }
    assert!(compared > 10);
}

#[test]
fn entries_are_listed_as_recorded() {
    let mut compared = 0;
    for case in cases("raw").unwrap_or_default() {
        let Ok(raw) = case.value("raw") else { continue };
        let Ok(Some(read)) = rows(&case) else {
            continue;
        };
        // (with no upload, the server's assembling gives the records alone: no doses, no entries)
        if is_summarised(&raw)
            || read.med_entries.is_empty()
            || !matches!(field(&raw, "imports"), Value::Object(i) if !i.is_empty())
        {
            continue;
        }
        let said = field(&raw, "medEntries");
        let revs: BTreeMap<i64, &str> = list(said)
            .iter()
            .map(|e| (whole(field(e, "id")), text(field(e, "rev"))))
            .collect();
        let found = entries(&read.med_entries, &|id| {
            revs.get(&id).copied().unwrap_or_default().to_owned()
        });
        let found = found.map(|all| {
            let all = all.into_iter().map(|e| Value::Object(e.0));
            compact(&Value::Array(all.collect()))
        });
        assert_eq!(found.ok(), Some(compact(said)), "{}", case.id);
        compared += 1;
    }
    // (the committed recordings only summarise the cases that have rows: CI records those whole and reads them)
    assert!(compared > 0 || std::env::var_os("SANGUITY_RECORDED").is_none());
}
