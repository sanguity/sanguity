//! One result from two sources: the rule, the answers about pairs and what the drawer's rows say of results, against
//! what 0.4.2 makes of the same (`python3 tools/pycompat_data.py records_labs_same`) and against the recorded steps

mod common;
#[path = "common/steps.rs"]
mod steps;

use std::collections::BTreeSet;

use common::recorded::{Case, case, cases, is_summarised, parsed, rows, world};
use pycompat::json::{self, Int, Object, Style, Value};
use records::keys::marks;
use records::labs::points::not_same;
use records::labs::same::{
    LISTED, PointIn, apply, copies, matches, other_words, unlisted, word_flags,
};
use records::snapshot::records::{Point, Records, Series};
use records::snapshot::rows::{Rows, SameResultRow, UserRow};
use records::snapshot::unread::Unread;
use records::{Limit, LogicError};

const TABLE: &str = include_str!("data/records_labs_same.tsv");

/// The rows of `name`: their line numbers, arguments and what Python says
fn table(name: &str) -> Vec<(usize, Value, Value)> {
    let rows = TABLE.lines().enumerate().filter_map(|(at, line)| {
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

fn at(v: &Value, n: usize) -> Value {
    list(v).get(n).cloned().unwrap_or(Value::Null)
}

fn object(v: &Value) -> Object {
    match v {
        Value::Object(map) => map.clone(),
        _ => Object::new(),
    }
}

fn text(v: &Value) -> &str {
    match v {
        Value::Str(s) => s,
        _ => "",
    }
}

fn whole(v: &Value) -> Option<i64> {
    match v {
        Value::Int(Int::Small(n)) => Some(*n),
        _ => None,
    }
}

/// A value as written, its keys in their order
fn written(v: &Value) -> String {
    let style = Style {
        ascii: true,
        sort_keys: false,
        compact: true,
    };
    json::write(v, style)
}

fn records(v: &Value) -> Records {
    Records::read(object(v), &mut Unread::default())
}

fn whole_records(records: Records) -> Value {
    Value::Object(records.write())
}

fn series(v: &Value) -> Series {
    Series::read(object(v), &mut Unread::default())
}

fn point(v: &Value) -> Option<Point> {
    Point::read(v.clone(), &mut Unread::default())
}

/// A case of the recordings, for the day and the names the rules are told
fn any_case() -> Case {
    case("server/made/person")
}

fn matched(a: &str, p: &str, b: &str, q: &str) -> Option<bool> {
    let world = world(&any_case()).ok()?;
    let (a, b) = (series(&parsed(a).ok()?), series(&parsed(b).ok()?));
    let (p, q) = (point(&parsed(p).ok()?)?, point(&parsed(q).ok()?)?);
    let one = PointIn {
        series: &a,
        point: &p,
    };
    let two = PointIn {
        series: &b,
        point: &q,
    };
    let said = matches(&one, &two, &world.shelf.labs);
    assert_eq!(said, matches(&two, &one, &world.shelf.labs), "{p:?}");
    Some(said)
}

const HB: &str = r#"{"name":"Hemoglobin","unit":"g/dL","imp":1}"#;
const HB_TWO: &str = r#"{"name":"Hemoglobin","unit":"g/dL","imp":2}"#;
const MORNING: &str = r#"["2026-03-02T09:00:00",12.1]"#;

#[test]
fn values_compare_as_numbers_once_the_units_are_comparable() {
    let shown = r#"["2026-03-02T09:00:00",12.1,null,null,"","12.10"]"#;
    assert_eq!(matched(HB, shown, HB_TWO, MORNING), Some(true));
    let litre = r#"{"name":"Hemoglobin","unit":"g/L","imp":2}"#;
    assert_eq!(
        matched(HB, MORNING, litre, r#"["2026-03-02T09:00:00",121]"#),
        Some(true)
    );
    assert_eq!(
        matched(HB, MORNING, litre, r#"["2026-03-02T09:00:00",12.1]"#),
        Some(false)
    );
    let milli = r#"{"name":"Potassium","unit":"mmol/L","imp":1}"#;
    let micro = r#"{"name":"Potassium","unit":"umol/L","imp":2}"#;
    let (five, thousands) = (r#"["2026-03-02",5.0]"#, r#"["2026-03-02",5000]"#);
    assert_eq!(matched(milli, five, micro, thousands), Some(true));
    assert_eq!(matched(milli, five, micro, five), Some(false));
    // a molar mass is never used
    let mass = r#"{"name":"Glucose","unit":"mg/dL","imp":1}"#;
    let amount = r#"{"name":"Glucose","unit":"mmol/L","imp":2}"#;
    assert_eq!(matched(mass, five, amount, five), Some(false));
    // a unit that is no text converts into nothing
    let odd = r#"{"name":"Hemoglobin","unit":5,"imp":2}"#;
    let none = r#"{"name":"Hemoglobin","imp":1}"#;
    assert_eq!(matched(none, MORNING, odd, MORNING), Some(false));
    // neighbouring whole numbers past what a float holds stay two, as numbers and as printed
    let a = r#"["2026-03-02",9007199254740992]"#;
    let b = r#"["2026-03-02",9007199254740993]"#;
    assert_eq!(matched(HB, a, HB_TWO, b), Some(false));
    let printed = |value: &str| format!(r#"["2026-03-02",1,null,null,"","{value}"]"#);
    let text = |imp: u8| format!(r#"{{"name":"Hemoglobin","unit":"g/dL","imp":{imp}}}"#);
    let mut p = point(&parsed(&printed("9007199254740992")).unwrap()).unwrap();
    let mut q = point(&parsed(&printed("9007199254740993")).unwrap()).unwrap();
    // read from what is printed, as a result taken without its number is
    for held in [&mut p, &mut q] {
        held.value = None;
    }
    let world = world(&any_case()).unwrap();
    let (x, y) = (
        series(&parsed(&text(1)).unwrap()),
        series(&parsed(&text(2)).unwrap()),
    );
    let one = PointIn {
        series: &x,
        point: &p,
    };
    let two = PointIn {
        series: &y,
        point: &q,
    };
    assert!(!matches(&one, &two, &world.shelf.labs));
}

#[test]
fn a_comparator_is_part_of_the_value() {
    let below = r#"["2026-03-02",0.5,null,null,"","<0.5"]"#;
    let plain = r#"["2026-03-02",0.5]"#;
    assert_eq!(matched(HB, below, HB_TWO, plain), Some(false));
    let at_most = r#"["2026-03-02",0.5,null,null,"","=<0.5"]"#;
    let also = r#"["2026-03-02",0.5,null,null,"","≤ 0.5"]"#;
    assert_eq!(matched(HB, below, HB_TWO, at_most), Some(false));
    assert_eq!(matched(HB, at_most, HB_TWO, also), Some(true));
}

#[test]
fn times_of_day_are_a_quarter_hour_apart_at_most() {
    let at = |t: &str| format!(r#"["{t}",12.1]"#);
    let nine = at("2026-03-02T09:00:00");
    assert_eq!(
        matched(HB, &nine, HB_TWO, &at("2026-03-02T09:15:00")),
        Some(true)
    );
    assert_eq!(
        matched(HB, &nine, HB_TWO, &at("2026-03-02T09:15:59")),
        Some(true)
    );
    assert_eq!(
        matched(HB, &nine, HB_TWO, &at("2026-03-02T09:16:00")),
        Some(false)
    );
    // a date alone, and the two times that stand for one
    for date in ["2026-03-02", "2026-03-02T00:00:00", "2026-03-02T12:00:00"] {
        assert_eq!(matched(HB, &nine, HB_TWO, &at(date)), Some(true), "{date}");
        assert_eq!(
            matched(HB, &at("2026-03-03T09:00:00"), HB_TWO, &at(date)),
            Some(false),
            "{date}"
        );
    }
    // noon said with an offset is a time
    assert_eq!(
        matched(HB, &nine, HB_TWO, &at("2026-03-02T12:00:00Z")),
        Some(false)
    );
    // two offsets are compared as instants, and on one day in UTC
    let utc = at("2026-03-02T09:00:00+00:00");
    assert_eq!(
        matched(HB, &utc, HB_TWO, &at("2026-03-02T04:10:00-05:00")),
        Some(true)
    );
    assert_eq!(
        matched(HB, &utc, HB_TWO, &at("2026-03-02T09:00:00-05:00")),
        Some(false)
    );
    assert_eq!(
        matched(
            HB,
            &at("2026-03-02T23:55:00+00:00"),
            HB_TWO,
            &at("2026-03-03T00:05:00+00:00")
        ),
        Some(false)
    );
    // a time that can't be read is no time
    for odd in ["", "March 2", "9999-03-02T09:00:00", "0001-03-02T09:00:00"] {
        assert_eq!(
            matched(HB, &at(odd), HB_TWO, &at(odd)),
            Some(false),
            "{odd}"
        );
    }
}

#[test]
fn two_points_of_one_import_never_match() {
    assert_eq!(matched(HB, MORNING, HB, MORNING), Some(false));
    assert_eq!(matched(HB, MORNING, HB_TWO, MORNING), Some(true));
    let none = r#"{"name":"Hemoglobin","unit":"g/dL"}"#;
    assert_eq!(matched(none, MORNING, none, MORNING), Some(true));
}

#[test]
fn the_test_is_the_code_where_both_have_one_else_the_name() {
    let coded = |name: &str, code: &str, imp: u8| {
        format!(r#"{{"name":"{name}","unit":"g/dL","loinc":"{code}","imp":{imp}}}"#)
    };
    assert_eq!(
        matched(
            &coded("One", "0000-1", 1),
            MORNING,
            &coded("Two", "0000-1", 2),
            MORNING
        ),
        Some(true)
    );
    assert_eq!(
        matched(
            &coded("One", "0000-1", 1),
            MORNING,
            &coded("One", "0000-2", 2),
            MORNING
        ),
        Some(false)
    );
    assert_eq!(
        matched(
            &coded("One", "0000-1", 1),
            MORNING,
            r#"{"name":"one","unit":"g/dL"}"#,
            MORNING
        ),
        Some(true)
    );
    assert_eq!(
        matched(
            HB,
            MORNING,
            r#"{"name":"Potassium","unit":"g/dL"}"#,
            MORNING
        ),
        Some(false)
    );
    // no name is no test
    let blank = r#"{"unit":"g/dL","imp":1}"#;
    let other = r#"{"unit":"g/dL","imp":2}"#;
    assert_eq!(matched(blank, MORNING, other, MORNING), Some(false));
}

#[test]
fn match_python() {
    let world = world(&any_case()).unwrap();
    let rows = table("match");
    assert!(rows.len() > 1000);
    for (line, args, said) in rows {
        let (a, b) = (series(&at(&args, 0)), series(&at(&args, 2)));
        let (Some(p), Some(q)) = (point(&at(&args, 1)), point(&at(&args, 3))) else {
            continue;
        };
        let one = PointIn {
            series: &a,
            point: &p,
        };
        let two = PointIn {
            series: &b,
            point: &q,
        };
        let got = Value::Bool(matches(&one, &two, &world.shelf.labs));
        assert_eq!(got, said, "line {line}");
    }
}

#[test]
fn pair_keys_match_python() {
    let world = world(&any_case()).unwrap();
    for (line, args, said) in table("keys") {
        let (a, b) = (at(&args, 0), at(&args, 2));
        let (ka, kb) = marks::keys_for(
            text(&a),
            whole(&at(&args, 1)),
            text(&b),
            whole(&at(&args, 3)),
        );
        let pair = marks::pair_hash(&world.pepper, &ka, &kb);
        let got = Value::Array([ka, kb, pair].map(Value::Str).into());
        assert_eq!(written(&got), written(&said), "line {line}");
    }
}

#[test]
fn a_pair_of_the_same_key_carries_its_import() {
    assert_eq!(
        marks::keys_for("k", Some(2), "k", Some(3)),
        ("k\x1fimp\x1f2".to_owned(), "k\x1fimp\x1f3".to_owned())
    );
    assert_eq!(
        marks::keys_for("k", None, "k", Some(3)).0,
        "k\x1fimp\x1fNone"
    );
    assert_eq!(
        marks::keys_for("k", Some(2), "l", Some(3)),
        ("k".to_owned(), "l".to_owned())
    );
}

// ---------------------------------------------------------------- the answers

fn rows_of(answers: &Value, users: &Value) -> Rows {
    let mut rows = Rows::default();
    for row in list(answers) {
        let value = at(row, 5);
        rows.same_results.push(SameResultRow {
            id: whole(&at(row, 0)).unwrap_or_default(),
            profile_id: 1,
            pair: text(&at(row, 1)).into(),
            a_key: text(&at(row, 2)).into(),
            b_key: text(&at(row, 3)).into(),
            same: whole(&at(row, 4)).unwrap_or_default(),
            value: (value != Value::Null).then_some(value),
            created_by: whole(&at(row, 6)),
            at: whole(&at(row, 7)).unwrap_or_default(),
        });
    }
    for user in list(users) {
        rows.users.push(UserRow {
            id: whole(&at(user, 0)).unwrap_or_default(),
            username: text(&at(user, 1)).into(),
            is_admin: 0,
            disabled: 0,
            created: 0,
        });
    }
    rows
}

fn answered(records: &mut Records, rows: &Rows) -> Result<(), LogicError> {
    let world = world(&any_case()).map_err(|_| LogicError::Taken)?;
    apply(records, rows, &world.ctx())?;
    copies(records, &not_same(&rows.same_results), &world.ctx())
}

#[test]
fn answers_match_python() {
    let table = table("apply");
    assert!(table.len() > 200);
    for (line, args, said) in table {
        let mut held = records(&at(&args, 0));
        let mut rows = rows_of(&at(&args, 1), &at(&args, 2));
        rows.same_results.reverse(); // taken in the order they were given
        answered(&mut held, &rows).unwrap();
        assert_eq!(written(&whole_records(held)), written(&said), "line {line}");
    }
}

#[test]
fn marks_match_python() {
    let world = world(&any_case()).unwrap();
    let table = table("marks");
    assert!(table.len() > 300);
    for (line, args, said) in table {
        let mut held = records(&at(&args, 0));
        let hidden = records(&at(&args, 1));
        unlisted(&mut held, Some(&hidden), &world.ctx());
        word_flags(&mut held, Some(&hidden), &world.ctx());
        assert_eq!(written(&whole_records(held)), written(&said), "line {line}");
    }
}

#[test]
fn words_match_python() {
    let table = table("words");
    assert!(table.len() > 600);
    for (line, args, said) in table {
        let got = Value::Bool(other_words(list(&at(&args, 0))));
        assert_eq!(got, said, "line {line}");
    }
}

/// `count` results of one test on one day from one import, each written its own way, and `others` of another value
/// from another
fn many(
    count: usize,
    others: usize,
    theirs: u8,
    value: impl Fn(usize) -> String,
) -> Option<Records> {
    let points = |n: usize, number: u8| {
        let points: Vec<String> = (0..n)
            .map(|at| format!(r#"["2026-03-02",{number},null,null,"","{}"]"#, value(at)))
            .collect();
        points.join(",")
    };
    let text = format!(
        r#"{{"labs":[{{"name":"Made Up","unit":"","imp":1,"pts":[{}]}},{{"name":"Made Up","unit":"","imp":2,"pts":[{}]}}]}}"#,
        points(count, 1),
        points(others, theirs),
    );
    Some(records(&parsed(&text).ok()?))
}

#[test]
fn four_million_pairs_is_the_end() {
    // "1.0", "1.00", ...: one value, each its own key
    let value = |at: usize| format!("1.{}", "0".repeat(at % 2100 + 1));
    let mut held = many(2100, 1, 2, value).unwrap();
    assert_eq!(
        answered(&mut held, &Rows::default()),
        Err(LogicError::TooMuch(Limit::Pairs))
    );
    assert_eq!(held.labs.len(), 2, "the records keep their series");
    let mut fewer = many(1500, 1, 2, value).unwrap();
    assert_eq!(answered(&mut fewer, &Rows::default()), Ok(()));
}

#[test]
fn copies_said_apart_are_compared_to_four_million_pairs() {
    // one value at one time, each from a series of its own key
    let copy = |count: usize| {
        let series: Vec<String> = (0..count)
            .map(|at| {
                format!(
                    r#"{{"name":"Made Up","unit":"","key":"made:{at}","pts":[["2026-03-02",1]]}}"#
                )
            })
            .collect();
        records(&parsed(&format!(r#"{{"labs":[{}]}}"#, series.join(","))).unwrap())
    };
    let world = world(&any_case()).unwrap();
    let apart = BTreeSet::from(["a pair".to_owned()]);
    assert_eq!(
        copies(&mut copy(2900), &apart, &world.ctx()),
        Err(LogicError::TooMuch(Limit::Pairs))
    );
    assert_eq!(copies(&mut copy(50), &apart, &world.ctx()), Ok(()));
}

#[test]
fn the_copies_limit_counts_every_time_together() {
    // 100 copies at one time and 2,828 at another: 4,950 pairs and 3,997,378
    let series: Vec<String> = (0..2928)
        .map(|at| {
            let day = if at < 100 { 2 } else { 3 };
            format!(
                r#"{{"name":"Made Up","unit":"","key":"made:{at}","pts":[["2026-03-0{day}",1]]}}"#
            )
        })
        .collect();
    let text = format!(r#"{{"labs":[{}]}}"#, series.join(","));
    let mut held = records(&parsed(&text).unwrap());
    let world = world(&any_case()).unwrap();
    let apart = BTreeSet::from(["a pair".to_owned()]);
    assert_eq!(
        copies(&mut held, &apart, &world.ctx()),
        Err(LogicError::TooMuch(Limit::Pairs))
    );
}

#[test]
fn possible_matches_are_listed_up_to_five_hundred() {
    let mut held = many(30, 30, 1, |_| "1".to_owned()).unwrap();
    answered(&mut held, &Rows::default()).unwrap();
    assert_eq!(list(held.rest.get("possible").unwrap()).len(), LISTED);
}

#[test]
fn a_fixed_date_keeps_the_answer() {
    let data = r#"{"labs":[
        {"name":"Made Up","unit":"","imp":1,"key":"made:a","pts":[["2026-03-09",4]],
         "editedDay":{"0":{"id":1,"was":"2026-03-02","t":"2026-03-02"}}},
        {"name":"Made Up","unit":"","imp":2,"key":"made:b","pts":[["2026-03-02",4]]}]}"#;
    let world = world(&any_case()).unwrap();
    let (a, b) = (
        "pt\x1fmade:a\x1f\x1f2026-03-02\x1f4",
        "pt\x1fmade:b\x1f\x1f2026-03-02\x1f4",
    );
    let mut rows = Rows::default();
    rows.same_results.push(SameResultRow {
        id: 7,
        profile_id: 1,
        pair: marks::pair_hash(&world.pepper, a, b).into(),
        a_key: a.into(),
        b_key: b.into(),
        same: 1,
        value: None,
        created_by: None,
        at: 0,
    });
    let mut held = records(&parsed(data).unwrap());
    answered(&mut held, &rows).unwrap();
    assert_eq!(held.labs.len(), 1);
    let answer = list(held.rest.get("same").unwrap())
        .first()
        .cloned()
        .unwrap();
    assert_eq!(object(&answer).get("found"), Some(&Value::Bool(true)));
}

// ---------------------------------------------------------------- the recordings

/// Each case's records before and after `same`, its answers and what was hidden
#[test]
fn same_as_recorded() {
    let (mut compared, mut answered_cases, mut offered) = (0, 0, 0);
    for case in cases("steps").unwrap() {
        let held = case.value("steps").unwrap();
        if held == Value::Null || is_summarised(&held) || object(&held).get("same").is_none() {
            continue;
        }
        let Some(rows) = rows(&case).unwrap() else {
            continue;
        };
        let world = world(&case).unwrap();
        let before = steps::before(&held, "same");
        let after = steps::after(&held, "same");
        let apart = not_same(&rows.same_results);
        // a set, as the recordings write one
        let theirs = before.get("apart").map(object).unwrap_or_default();
        let theirs: BTreeSet<String> = list(theirs.get("~set").unwrap_or(&Value::Null))
            .iter()
            .map(|pair| text(pair).to_owned())
            .collect();
        assert_eq!(apart, theirs, "{}", case.id);
        let hidden = before
            .get("hidden")
            .filter(|v| **v != Value::Null)
            .map(records);
        let mut got = Records::read(before.clone(), &mut Unread::default());
        apply(&mut got, &rows, &world.ctx()).unwrap();
        copies(&mut got, &apart, &world.ctx()).unwrap();
        unlisted(&mut got, hidden.as_ref(), &world.ctx());
        word_flags(&mut got, hidden.as_ref(), &world.ctx());
        let got = got.write();
        for key in ["events", "details", "labs", "same", "possible"] {
            assert_eq!(
                got.get(key).map(common::canon::dumps),
                after.get(key).map(common::canon::dumps),
                "{} {key}",
                case.id
            );
        }
        compared += 1;
        answered_cases += usize::from(after.get("same").is_some());
        offered += usize::from(after.get("possible").is_some());
    }
    assert!(
        compared > 60 && answered_cases > 2 && offered > 3,
        "{compared} {answered_cases} {offered}"
    );
}

#[test]
fn a_range_whose_pattern_is_given_up_prints_other_words() {
    let row = |range: &str| {
        let cells = ["ANA", "1:160", "", range].map(|cell| Value::Str(cell.to_owned()));
        cells.to_vec()
    };
    assert!(!other_words(&row("Titer 1.1.1")));
    // a number that never ends as one: each place it could end is tried from each it could start
    let long = format!("Titer 1{}'1", ".1".repeat(20_000));
    assert!(other_words(&row(&long)));
}
