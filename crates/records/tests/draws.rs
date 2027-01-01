//! Results and lab days moved to another day, against what 0.4.2 makes of the same
//! (`python3 tools/pycompat_data.py records_draws`)

mod common;
#[path = "common/edits.rs"]
mod edits;

use common::recorded::{World, case, parsed, world};
use edits::{field, int, list, object, style, text};
use pycompat::date::Date;
use pycompat::json::Value;
use records::error::{Limit, LogicError};
use records::fixes::apply::apply;

const TABLE: &str = include_str!("data/records_draws.tsv");

fn a_world() -> Result<World, String> {
    world(&case("server/made/person"))
}

/// Each scene and what Python says of it, with its line number
fn scenes() -> Vec<(usize, Value, Value)> {
    let rows = TABLE.lines().enumerate().filter_map(|(at, line)| {
        let mut columns = line.split('\t').skip(1);
        let args = parsed(columns.next()?).ok()?;
        let scene = list(&args).first()?.clone();
        Some((at + 1, scene, parsed(columns.next()?).ok()?))
    });
    rows.collect()
}

/// A series' marks with their keys sorted: the server marks a series' two lists in no set order
fn sorted_marks(said: &Value) -> Value {
    let mut out = object(said);
    let mut data = object(&field(said, "data"));
    let labs = list(&field(&field(said, "data"), "labs"))
        .iter()
        .map(|series| {
            let mut series = object(series);
            // put back in one order, whichever the set gave first
            for name in ["editedDay", "onDraw"] {
                if let Some(Value::Object(mut marks)) = series.remove(name) {
                    let mut keys: Vec<String> =
                        marks.keys().map(|k| k.as_str().to_owned()).collect();
                    keys.sort();
                    let mut sorted = pycompat::json::Object::new();
                    for key in keys {
                        let mark = marks.remove(key.as_str()).unwrap_or(Value::Null);
                        sorted.insert(key, mark);
                    }
                    series.insert(name, Value::Object(sorted));
                }
            }
            Value::Object(series)
        })
        .collect();
    data.insert("labs", Value::Array(labs));
    // what a date moved along is listed in the order of a set, which says nothing
    let edits = list(&field(&field(said, "data"), "edits"))
        .iter()
        .map(|edit| {
            let mut edit = object(edit);
            if let Some(Value::Array(ids)) = edit.get_mut("ids") {
                ids.sort_by_key(int);
            }
            Value::Object(edit)
        })
        .collect();
    if data.get("edits").is_some() {
        data.insert("edits", Value::Array(edits));
    }
    out.insert("data", Value::Object(data));
    Value::Object(out)
}

fn run(scene: &Value, world: &mut World) -> Result<Value, String> {
    Ok(sorted_marks(&parsed(&edits::run(scene, world)?)?))
}

#[test]
fn moved_days_match_python() {
    let mut world = a_world().unwrap();
    let scenes = scenes();
    let mut differ = Vec::new();
    for (line, scene, said) in &scenes {
        let got = run(scene, &mut world).unwrap();
        if style(&got) != style(said) {
            differ.push(*line);
        }
    }
    assert!(differ.is_empty(), "{} lines: {differ:?}", differ.len());
    assert!(scenes.len() > 200, "{}", scenes.len());
}

/// A scene of records and corrections of them, each [id, target key, action, other key, value, by, at]
fn scene(
    events: &str,
    details: &str,
    labs: &str,
    edits: &str,
    zone: &str,
) -> Result<Value, String> {
    parsed(&format!(
        r#"{{"data": {{"events": {events}, "details": {details}, "labs": {labs}, "costs": []}},
             "edits": {edits}, "zone": "{zone}", "phone": false}}"#
    ))
}

/// A potassium drawn at 03:00 UTC on the 8th, reported in a lab event listed by a lab day
const EVENTS: &str = r#"[{"id": 1, "k": "labitem", "t": "2026-03-08T03:00:00Z", "title": "Panel", "key": "i"},
                         {"id": 2, "k": "lab", "t": "2026-03-08T03:00:00Z", "title": "1 lab result", "key": "d"}]"#;
const DETAILS: &str =
    r#"{"1": {"rows": [["Potassium", "4.1", "mmol/L"]]}, "2": {"type": "labday", "ids": [1]}}"#;
const LABS: &str = r#"[{"name": "Potassium", "unit": "mmol/L",
                        "pts": [["2026-03-08T03:00:00Z", 4.1, null, null, "", "4.1"]]}]"#;

/// The dated lab day's time, its result's, and that of the lab event
fn times(said: &Value) -> Vec<String> {
    let data = field(said, "data");
    let events = field(&data, "events");
    let mut out: Vec<String> = list(&events)
        .iter()
        .map(|e| {
            format!(
                "{} {}",
                int(&field(e, "id")).unwrap_or_default(),
                text(&field(e, "t"))
            )
        })
        .collect();
    out.sort();
    let labs = field(&data, "labs");
    let points = list(&labs).iter().map(|s| field(s, "pts"));
    out.extend(points.flat_map(|p| {
        list(&p)
            .iter()
            .map(|p| text(list(p).first().unwrap_or(&Value::Null)).to_owned())
            .collect::<Vec<_>>()
    }));
    out
}

#[test]
fn a_date_is_read_on_the_day_its_typist_saw() {
    // 03:00Z is the evening of the 7th in New York, where account 1 is: a day dated the 9th moves two on
    let dated = |by: u8, zone: &str| {
        let edits = format!(r#"[[1, "d", "date", null, {{"t": "2026-03-09T09:00:00"}}, {by}, 0]]"#);
        let value = scene(EVENTS, DETAILS, LABS, &edits, zone).unwrap();
        times(&run(&value, &mut a_world().unwrap()).unwrap())
    };
    let same = "2026-03-09T09:00:00";
    assert_eq!(
        dated(1, "UTC"),
        [&format!("1 {same}"), &format!("2 {same}"), same]
    );
    // account 2 has no zone of its own: the server's
    assert_eq!(dated(2, "America/New_York"), dated(1, "UTC"));
    assert_eq!(dated(2, "UTC"), dated(1, "UTC"));
}

#[test]
fn a_result_moved_takes_its_row_to_a_lab_day_there() {
    let key = "pt\\u001fn:potassium\\u001fmmol/l\\u001f2026-03-08T03:00:00Z\\u001f4.1";
    let edits =
        format!(r#"[[1, "{key}", "result_day", null, {{"day": "2026-03-07", "days": -1}}, 1, 0]]"#);
    let value = scene(EVENTS, DETAILS, LABS, &edits, "UTC").unwrap();
    let got = run(&value, &mut a_world().unwrap()).unwrap();
    let listed = field(&field(&got, "data"), "edits");
    assert_eq!(
        field(list(&listed).first().unwrap(), "found"),
        Value::Bool(true)
    );
    assert_eq!(
        times(&got).last().map(String::as_str),
        Some("2026-03-07T03:00:00Z")
    );
}

/// Ids at the end of what they can be leave none for a lab day to be made up with
#[test]
fn a_lab_day_with_no_id_left_for_it_is_an_error() {
    let events = r#"[{"id": 3, "k": "labitem", "t": "2026-03-08", "title": "Panel", "key": "i"},
                     {"id": 9223372036854775807, "k": "labitem", "t": "2026-03-08", "title": "Other"},
                     {"id": 2, "k": "lab", "t": "2026-03-08", "title": "2 lab results", "key": "d"}]"#;
    let details = r#"{"2": {"type": "labday", "ids": [3, 9223372036854775807]}}"#;
    let edits = r#"[[9223372036854775000, "i", "date", null, {"t": "2026-03-10T09:00:00"}, 1, 0]]"#;
    let value = scene(events, details, "[]", edits, "UTC").unwrap();
    let got = run(&value, &mut a_world().unwrap());
    assert_eq!(
        got.err(),
        Some(LogicError::TooMuch(Limit::Corrections).to_string())
    );
}

// ---------------------------------------------------------------- odd rows

#[test]
fn a_result_moved_to_a_lab_day_with_no_list_is_listed_there() {
    let events = r#"[{"id": 1, "k": "labitem", "t": "2026-03-08", "title": "Panel"},
                     {"id": 2, "k": "lab", "t": "2026-03-07", "title": "1 lab result"}]"#;
    let details = r#"{"1": {"rows": [["Potassium", "4.1", "mmol/L"]]}, "2": {"type": "labday"}}"#;
    let labs = r#"[{"name": "Potassium", "unit": "mmol/L",
                    "pts": [["2026-03-08", 4.1, null, null, "", "4.1"]]}]"#;
    let key = "pt\\u001fn:potassium\\u001fmmol/l\\u001f2026-03-08\\u001f4.1";
    let edits =
        format!(r#"[[1, "{key}", "result_day", null, {{"day": "2026-03-07", "days": -1}}, 1, 0]]"#);
    let value = scene(events, details, labs, &edits, "UTC").unwrap();
    let got = run(&value, &mut a_world().unwrap()).unwrap();
    let day = field(&field(&field(&got, "data"), "details"), "2");
    assert_eq!(style(&field(&day, "ids")), "[1]");
}

#[test]
fn the_later_of_two_days_given_to_one_result_wins_however_they_arrive() {
    let key = "pt\\u001fn:potassium\\u001fmmol/l\\u001f2026-03-08T03:00:00Z\\u001f4.1";
    let edits = format!(
        r#"[[2, "{key}", "result_day", null, {{"day": "2026-03-06", "days": -2}}, 1, 0],
            [1, "{key}", "result_day", null, {{"day": "2026-03-07", "days": -1}}, 1, 0]]"#
    );
    let value = scene(EVENTS, DETAILS, LABS, &edits, "UTC").unwrap();
    let got = run(&value, &mut a_world().unwrap()).unwrap();
    let moved = times(&got);
    assert_eq!(
        moved.last().map(String::as_str),
        Some("2026-03-06T03:00:00Z")
    );
}

// ---------------------------------------------------------------- what is copied, and the work

const TOO_MUCH: Option<LogicError> = Some(LogicError::TooMuch(Limit::Corrections));

/// The error a scene's corrections end in; `Taken` stands for a scene that can't be made
fn outcome(
    events: &[String],
    details: &[String],
    labs: &[String],
    edits: &[String],
) -> Option<LogicError> {
    let value = scene(
        &format!("[{}]", events.join(",")),
        &format!("{{{}}}", details.join(",")),
        &format!("[{}]", labs.join(",")),
        &format!("[{}]", edits.join(",")),
        "UTC",
    );
    let (Ok(value), Ok(world)) = (value, a_world()) else {
        return Some(LogicError::Taken);
    };
    let scene = edits::scene(&value);
    let mut records = scene.records;
    apply(&mut records, &scene.rows, None, &world.ctx()).err()
}

fn moved_to_day(id: usize, name: &str, t: &str, value: &str, day: i64) -> String {
    let from = Date::parse("2026-03-08").map_or(0, |d| d.ordinal());
    let to = Date::from_ordinal(from - day).map_or_else(String::new, |d| d.isoformat());
    let key = format!("pt\\u001fn:{name}\\u001fu\\u001f{t}\\u001f{value}");
    format!(r#"[{id}, "{key}", "result_day", null, {{"day": "{to}", "days": -{day}}}, 1, 0]"#)
}

/// A lab event with a text of a mebibyte and `n` results, each given a day of its own
fn split(n: usize) -> Option<LogicError> {
    let rows: Vec<String> = (0..n).map(|i| format!(r#"["t{i}", "1", "u"]"#)).collect();
    let events = [r#"{"id": 1, "k": "labitem", "t": "2026-03-08", "title": "Panel"}"#.to_owned()];
    let details = [format!(
        r#""1": {{"note": "{}", "rows": [{}]}}"#,
        "n".repeat(1 << 20),
        rows.join(",")
    )];
    let point = r#"["2026-03-08", 1, null, null, "", "1"]"#;
    let labs: Vec<String> = (0..n)
        .map(|i| format!(r#"{{"name": "t{i}", "unit": "u", "pts": [{point}]}}"#))
        .collect();
    let edits: Vec<String> = (0..n)
        .zip(1..)
        .map(|(i, day)| moved_to_day(i + 1, &format!("t{i}"), "2026-03-08", "1", day))
        .collect();
    outcome(&events, &details, &labs, &edits)
}

#[test]
fn a_long_text_copied_to_many_new_days_has_a_limit() {
    assert_eq!(split(100), None);
    assert_eq!(split(135), TOO_MUCH);
}

/// `n` results of one test and value moved, each shown by any of `n` rows
fn alike_rows(n: usize) -> Option<LogicError> {
    let rows = vec![r#"["alt", "1", "u"]"#; n];
    let events = [r#"{"id": 1, "k": "labitem", "t": "2026-03-08", "title": "Panel"}"#.to_owned()];
    let details = [format!(r#""1": {{"rows": [{}]}}"#, rows.join(","))];
    let times: Vec<String> = (0..n)
        .map(|i| format!("2026-03-08T{:02}:{:02}", i / 60, i % 60))
        .collect();
    let points: Vec<String> = times
        .iter()
        .map(|t| format!(r#"["{t}", 1, null, null, "", "1"]"#))
        .collect();
    let labs = [format!(
        r#"{{"name": "alt", "unit": "u", "pts": [{}]}}"#,
        points.join(",")
    )];
    let edits: Vec<String> = times
        .iter()
        .zip(1..)
        .map(|(t, id)| moved_to_day(id, "alt", t, "1", 1))
        .collect();
    outcome(&events, &details, &labs, &edits)
}

#[test]
fn results_looked_for_among_many_rows_have_a_limit() {
    assert_eq!(alike_rows(1300), None);
    assert_eq!(alike_rows(2200), TOO_MUCH);
}

/// A result from each of `2 * n` sources, half of them in lab events hidden, and a lab day dated
fn hidden_copies(n: usize) -> Option<LogicError> {
    let mut events = vec![r#"{"id": 1, "k": "lab", "t": "2026-03-09", "key": "d"}"#.to_owned()];
    let (mut details, mut labs) = (Vec::new(), Vec::new());
    for i in 0..2 * n {
        let (id, key) = (i + 2, if i < n { "x" } else { "y" });
        events.push(format!(
            r#"{{"id": {id}, "k": "labitem", "imp": {id}, "t": "2026-03-08", "key": "{key}"}}"#
        ));
        details.push(format!(r#""{id}": {{"rows": [["alt", "1", "u"]]}}"#));
        labs.push(format!(
            r#"{{"name": "alt", "unit": "u", "imp": {id}, "pts": [["2026-03-08", 1, null, null, "", "1"]]}}"#
        ));
    }
    let edits = [
        r#"[1, "x", "hide", null, {}, 1, 0]"#.to_owned(),
        r#"[2, "d", "date", null, {"t": "2026-03-10T09:00:00"}, 1, 0]"#.to_owned(),
    ];
    outcome(&events, &details, &labs, &edits)
}

#[test]
fn hidden_copies_of_many_results_have_a_limit() {
    assert_eq!(hidden_copies(1500), None);
    assert_eq!(hidden_copies(2500), TOO_MUCH);
}

/// `results` results of one test and one value, each in any of `reports` lab events, and a lab day dated
fn many_reports(results: usize, reports: usize) -> Option<LogicError> {
    let mut events = vec![r#"{"id": 1, "k": "lab", "t": "2026-03-09", "key": "d"}"#.to_owned()];
    let mut details = Vec::new();
    for id in 2..reports + 2 {
        events.push(format!(
            r#"{{"id": {id}, "k": "labitem", "t": "2026-03-08"}}"#
        ));
        details.push(format!(r#""{id}": {{"rows": [["alt", "1", "u"]]}}"#));
    }
    let point = r#"["2026-03-08", 1, null, null, "", "1"]"#;
    let labs = [format!(
        r#"{{"name": "alt", "unit": "u", "pts": [{}]}}"#,
        vec![point; results].join(",")
    )];
    let edits = [r#"[1, "d", "date", null, {"t": "2026-03-10T09:00:00"}, 1, 0]"#.to_owned()];
    outcome(&events, &details, &labs, &edits)
}

#[test]
fn results_of_many_reports_have_a_limit() {
    assert_eq!(many_reports(600, 700), None);
    assert_eq!(many_reports(1100, 1000), TOO_MUCH);
}
