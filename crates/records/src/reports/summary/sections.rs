//! The visit summary's other sections, and what is said under its tables

use pycompat::json::{Value, py_str, truthy};
use pycompat::text::upper;
use pycompat::zone::Zone;

use super::labs::{NOT_WORKED_OUT, commas};
use super::{SETTINGS_NOTE, items, local_day, moment, object, or, said, whole};
use crate::calc::ranges::{Form, flagged_words, says_neither};
use crate::error::{Limit, LogicError};
use crate::labs::number::{Comparator, comparator};
use crate::own::{conditions as listed, family as relatives};
use crate::snapshot::records::{Map, Records};

pub const CONDITIONS_NOTE: &str = "As the records list them, with the status each gives.";
pub const ALLERGIES_NOTE: &str = "As recorded; none listed doesn't mean none.";
pub const BOUND_NOTE: &str =
    " A value given as a bound (“<15”) is out of range only where every value it stands for is.";
/// What a ◆ is, said where there's one
pub const FLAGGED_NOTE: &str = " Flagged: flagged on its own report without saying high or low, its value inside its range or with none given.";
pub const WORDS_NOTE: &str = " A result given in words is listed where its own report flags it.";

/// The appointments from today on, soonest first: each as the records have it, and as the summary lists it
pub fn upcoming<'a>(records: Option<&'a Records>, now: &str, zone: &Zone) -> Vec<(&'a Map, Map)> {
    let all = items(records.and_then(|r| r.rest.get("upcoming"))).iter();
    let null = &Value::Null;
    let mut rows: Vec<_> = all
        .filter_map(|u| {
            let Value::Object(u) = u else { return None };
            let t = u.get("t").unwrap_or(null);
            let day = local_day(t, zone)?;
            (day.as_str() >= now).then(|| ((day, moment(t, zone)), u))
        })
        .collect();
    rows.sort_by(|a, b| a.0.cmp(&b.0));
    rows.into_iter()
        .map(|((day, _), u)| {
            let shown = object([
                ("date", said(day)),
                ("title", or(u.get("title"), "Appointment")),
                ("who", or(u.get("who"), "")),
                ("where", or(u.get("where"), "")),
            ]);
            (u, shown)
        })
        .collect()
}

/// How many appointments the records list with no day to be listed by
pub(super) fn undated_upcoming(records: &Records, zone: &Zone) -> usize {
    let dated = |u: &&Value| match u {
        Value::Object(u) => local_day(u.get("t").unwrap_or(&Value::Null), zone).is_some(),
        _ => false,
    };
    let all = items(records.rest.get("upcoming")).iter();
    all.filter(|u| !dated(u)).count()
}

/// How many visits that aren't hidden have no day to be listed by
pub(super) fn undated_visits(records: &Records, zone: &Zone) -> usize {
    let all = records.events.iter();
    let visits = all.filter(|e| &*e.kind == "visit" && !e.rest.get("hidden").is_some_and(truthy));
    let dated = |e: &&crate::snapshot::records::Event| {
        e.get("t").is_some_and(|t| local_day(&t, zone).is_some())
    };
    visits.filter(|e| !dated(e)).count()
}

/// The visits before today, the latest first: `{date, title, sub}`
pub fn visits(records: Option<&Records>, now: &str, zone: &Zone) -> Vec<Map> {
    let all = records.map_or(&[][..], |r| &r.events).iter();
    let mut past: Vec<_> = all
        .filter(|e| &*e.kind == "visit" && !e.rest.get("hidden").is_some_and(truthy))
        .filter_map(|e| {
            let t = e.get("t").map_or(Value::Null, |t| t.into_owned());
            let day = local_day(&t, zone).filter(|d| d.as_str() < now)?;
            Some(((day, moment(&t, zone)), e))
        })
        .collect();
    past.sort_by(|a, b| b.0.cmp(&a.0));
    past.into_iter()
        .map(|((day, _), e)| {
            let title = e.get("title");
            object([
                ("date", said(day)),
                ("title", or(title.as_deref(), "Visit")),
                ("sub", or(e.get("sub").as_deref(), "")),
            ])
        })
        .collect()
}

/// An allergy's severity, criticality and what other records say of its end, in one cell, as recorded
pub fn allergy_level(row: &Map) -> String {
    let words = |key: &str| {
        let several = match row.get("said") {
            Some(Value::Object(said)) => items(said.get(key)),
            _ => &[],
        };
        let pairs: Vec<(String, Vec<String>)> = several
            .iter()
            .filter_map(|pair| match items(Some(pair)) {
                [words, sources] => {
                    let sources = items(Some(sources)).iter().map(py_str);
                    Some((py_str(words), sources.collect()))
                }
                _ => None,
            })
            .collect();
        let Some(worst) = pairs.first().map(|p| p.0.clone()) else {
            return row
                .get(key)
                .filter(|v| truthy(v))
                .map_or_else(String::new, py_str);
        };
        let each = pairs.into_iter().map(|(word, mut after)| {
            // one that can't be put in order beside the worst says so
            let odd = listed::graded(&worst) && listed::unranked(&word);
            if odd {
                after.push("not ranked here".to_owned());
            }
            let word = if odd { format!("“{word}”") } else { word };
            if after.is_empty() {
                word
            } else {
                format!("{word} ({})", after.join(", "))
            }
        });
        each.collect::<Vec<_>>().join(", ")
    };
    let (severity, criticality) = (words("severity"), words("criticality"));
    let criticality = if criticality.is_empty() {
        criticality
    } else {
        format!("Criticality: {criticality}")
    };
    let ended = listed::ended_words(row);
    let mut letters = ended.chars();
    let ended = letters.next().map_or_else(String::new, |c| {
        upper(c.encode_utf8(&mut [0; 4])) + letters.as_str()
    });
    let parts = [severity, criticality, ended];
    let parts: Vec<String> = parts.into_iter().filter(|p| !p.is_empty()).collect();
    parts.join(" · ")
}

/// What the Allergies section says with none listed: the record of none known in its own words and its source; ""
/// when there are allergies
pub fn allergy_none(any: bool, none: &str, source: &str) -> String {
    match () {
        () if any => String::new(),
        () if none.is_empty() => "No allergies in the records.".to_owned(),
        () if source.is_empty() => format!("{none} (as recorded)"),
        () => format!("{none} (as recorded by {source})"),
    }
}

/// The section, and how many records that may be an allergy's it can't list
pub(super) fn allergies(records: Option<&Records>) -> (Value, usize) {
    let found = records.map(listed::allergies).unwrap_or_default();
    let passed = found.passed;
    let rows: Vec<Value> = found
        .listed
        .into_iter()
        .filter_map(|row| {
            let Value::Object(mut row) = row else {
                return None;
            };
            let text = |key: &str| row.get(key).map_or_else(String::new, py_str);
            let name = listed::noted(&text("name"), &text("note"), 200);
            let level = allergy_level(&row);
            row.insert("name", said(name));
            row.insert("level", said(level));
            Some(Value::Object(row))
        })
        .collect();
    let empty = allergy_none(!rows.is_empty(), &found.none, &found.source);
    let section = object([
        ("rows", Value::Array(rows)),
        ("nka", said(found.none)),
        ("nka_src", said(found.source)),
        ("empty", said(empty)),
    ]);
    (Value::Object(section), passed)
}

/// The conditions kept, those not active apart and at most so many; `every`: how many the records list
pub(super) fn conditions(kept: &[&Value], every: usize) -> Value {
    let active = |c: &&&Value| match c {
        Value::Object(c) => c.get("active").is_some_and(truthy),
        _ => false,
    };
    let current = kept.iter().filter(active).map(|&c| c.clone());
    let other: Vec<&Value> = kept.iter().filter(|c| !active(c)).copied().collect();
    let more = other.len().saturating_sub(super::MAX_OTHER_CONDITIONS);
    let shown = other.into_iter().take(super::MAX_OTHER_CONDITIONS).cloned();
    Value::Object(object([
        ("current", Value::Array(current.collect())),
        ("other", Value::Array(shown.collect())),
        ("more", whole(more)),
        ("unticked", whole(every - kept.len())),
    ]))
}

/// A row for each relative. An error where the records' family history couldn't be made: the person's own entries alone
/// aren't the history.
pub fn family(records: Option<&Records>) -> Result<Value, LogicError> {
    if records.is_some_and(|r| r.says_left_out("familyHistory")) {
        return Err(LogicError::TooMuch(Limit::Copies));
    }
    let entries = items(records.and_then(|r| r.rest.get("familyHistory")));
    Ok(Value::Array(relatives::summary_rows(entries)?))
}

// ---------------------------------------------------------------- what is said under the tables

fn field<'a>(row: &'a Value, key: &str) -> Option<&'a Value> {
    match row {
        Value::Object(row) => row.get(key),
        _ => None,
    }
}

fn text<'a>(row: &'a Value, key: &str) -> &'a str {
    match field(row, key) {
        Some(Value::Str(text)) => text,
        _ => "",
    }
}

fn truly(row: &Value, key: &str) -> bool {
    field(row, key).is_some_and(truthy)
}

fn spark(row: &Value) -> impl Iterator<Item = &[Value]> {
    items(field(row, "spark")).iter().map(|p| items(Some(p)))
}

/// Whether an out-of-range row's, or a trend's Now's, range is one from settings: never a result in words'
fn from_settings(row: &Value) -> bool {
    text(row, "range").ends_with("(settings)") && !truly(row, "words")
}

/// A trend whose Now's range, or its chart's band, is a range from settings somewhere
fn uses_settings(row: &Value) -> bool {
    field(row, "now").is_some_and(from_settings)
        || spark(row).any(|p| matches!(p.get(5), Some(Value::Str(s)) if s == "settings"))
}

fn flag_of(point: &[Value]) -> &str {
    match point.get(2) {
        Some(Value::Str(flag)) => flag,
        _ => "",
    }
}

/// What a chart's band and marks are, for charts of these trend rows (their "spark")
pub fn band_note(drawn: &[&Value]) -> String {
    let sets = drawn
        .iter()
        .any(|r| spark(r).any(|p| matches!(p.get(5), Some(Value::Str(s)) if s == "settings")));
    let neither = drawn
        .iter()
        .any(|r| spark(r).any(|p| says_neither(flag_of(p))));
    let range = if sets {
        " or, for a result whose report gives none, the range from settings"
    } else {
        ""
    };
    let steps = if sets {
        " or “from settings”, none beside a result with neither"
    } else {
        ", none beside a result whose report gives none"
    };
    let diamond = if neither {
        "; a red diamond, one flagged on its report"
    } else {
        ""
    };
    format!(
        "shaded band each result's own reference range{range}, each step marked “on report”{steps}; a red triangle pointing up or down, a result above or below it{diamond}."
    )
}

/// `[[label, how many]]` as every test by name: "Potassium (1 result), Sodium (2 results)"
fn tests_said(late: &[&Value]) -> String {
    let one = |row: &&Value| {
        let [name, n] = items(Some(row)) else {
            return String::new();
        };
        let n = match n {
            Value::Int(pycompat::json::Int::Small(n)) => usize::try_from(*n).unwrap_or_default(),
            _ => 0,
        };
        let many = if n == 1 { "" } else { "s" };
        format!("{} ({} result{many})", py_str(name), commas(n))
    };
    late.iter().map(one).collect::<Vec<_>>().join(", ")
}

/// The sentence that names every test with results dated ahead of today
fn ahead_said(late: &[&Value]) -> String {
    format!("Dated ahead of today: {}.", tests_said(late))
}

fn listed_in<'a>(out: &'a Map, key: &str) -> Vec<&'a Value> {
    items(out.get(key)).iter().collect()
}

fn judged_note(out: &Map) -> String {
    match out.get("not_judged_said") {
        Some(Value::Str(said)) => said.clone(),
        _ => String::new(),
    }
}

/// What the tables' and the charts' flags are judged against, said under each: a key for each section that has
/// something to say
pub fn notes(out: &Map) -> Map {
    let mut notes = Map::new();
    let oor = items(out.get("out_of_range"));
    let trends = items(out.get("trends"));
    if out.get("conditions").is_some() {
        notes.insert("conditions", said(CONDITIONS_NOTE));
    }
    if let Some(a) = out.get("allergies")
        && !truly(a, "rows")
        && !truly(a, "nka")
    {
        notes.insert("allergies", said(ALLERGIES_NOTE));
    }
    if !oor.is_empty() {
        let numbered = || oor.iter().filter(|r| !truly(r, "words"));
        let flags: Vec<&str> = numbered().map(|r| text(r, "flag")).collect();
        // a result in words is flagged on its report, a High one too, as it has no range to be outside of
        let said_of: Vec<&str> = oor
            .iter()
            .map(|r| {
                if truly(r, "words") {
                    "Flagged"
                } else {
                    text(r, "flag")
                }
            })
            .collect();
        let mut note = format!(
            "(2 of 3): how many of the results since then were {}. Each is judged against the range printed on its own report",
            flagged_words(&said_of, Form::Short)
        );
        if oor.iter().any(from_settings) {
            note.push_str(", or, where its report gives none, the range from settings, its Range marked “(settings)”");
        }
        note.push('.');
        if flags.iter().any(|f| says_neither(f)) {
            note.push_str(FLAGGED_NOTE);
        }
        if numbered().any(|r| comparator(text(r, "value")) != Comparator::None) {
            note.push_str(BOUND_NOTE);
        }
        if oor.iter().any(|r| truly(r, "words")) {
            note.push_str(WORDS_NOTE);
        }
        if truthy_in(out, "not_judged") {
            note.push(' ');
            note.push_str(&judged_note(out));
        }
        let ahead = listed_in(out, "ahead");
        if !ahead.is_empty() {
            note.push(' ');
            note.push_str(&ahead_said(&ahead));
        }
        notes.insert("out_of_range", said(note));
    }
    if !trends.is_empty() {
        notes.insert("trends", said(trends_note(trends)));
        let drawn: Vec<&Value> = trends
            .iter()
            .filter(|r| spark(r).filter(|p| p.get(1) != Some(&Value::Null)).count() > 1)
            .collect();
        if !drawn.is_empty() {
            let note = format!(
                "Charts: the last result on or before that day and each since (with none since, the last few), the {}",
                band_note(&drawn)
            );
            notes.insert("charts", said(note));
        }
    }
    if out.get("trends").is_some() {
        let late = listed_in(out, "trends_ahead");
        let mut more = Vec::new();
        if !late.is_empty() {
            more.push(format!(
                "Dated ahead of today, so not in Then, Now or Change: {}.",
                tests_said(&late)
            ));
        }
        // said under the out-of-range table otherwise: never twice
        if out.get("out_of_range").is_none() {
            if truthy_in(out, "not_judged") {
                more.push(judged_note(out));
            }
            let named: Vec<&Value> = late.iter().filter_map(|y| items(Some(y)).first()).collect();
            let rest: Vec<&Value> = listed_in(out, "ahead")
                .into_iter()
                .filter(|x| items(Some(x)).first().is_none_or(|l| !named.contains(&l)))
                .collect();
            if !rest.is_empty() {
                more.push(ahead_said(&rest));
            }
        }
        if !more.is_empty() {
            if let Some(Value::Str(note)) = notes.get("trends") {
                more.insert(0, note.clone());
            }
            notes.insert("trends", said(more.join(" ")));
        }
    }
    notes
}

fn truthy_in(out: &Map, key: &str) -> bool {
    out.get(key).is_some_and(truthy)
}

fn trends_note(trends: &[Value]) -> String {
    let cells = || {
        trends
            .iter()
            .flat_map(|r| ["then", "now"].into_iter().filter_map(|k| field(r, k)))
    };
    let mut note = "Then: the last result on or before that day. Since: how many results since. High or Low (in red): outside the range on that result's own report".to_owned();
    if trends.iter().any(uses_settings) {
        note.push_str(", or, where its report gives none, outside the range from settings");
    }
    note.push('.');
    if cells().any(|c| says_neither(text(c, "flag"))) {
        note.push_str(FLAGGED_NOTE);
    }
    if trends
        .iter()
        .any(|r| field(r, "then").is_some_and(|then| truly(then, "own")))
    {
        note.push_str(" A Then judged against a range other than its row's (its Now's) gives it in its cell (“report range” or “settings range” and its numbers).");
    }
    let bound = |p: &[Value]| {
        !flag_of(p).is_empty()
            && matches!(p.get(6), Some(Value::Str(v)) if comparator(v) != Comparator::None)
    };
    if trends.iter().any(|r| spark(r).any(bound)) {
        note.push_str(BOUND_NOTE);
    }
    if trends.iter().any(|r| text(r, "change") == NOT_WORKED_OUT) {
        note.push_str(" Change: not worked out from a value given as “<5” or “>90”.");
    }
    note
}

/// What the out-of-range list says with nothing in it: none are, but for the results that came with no range to be
/// outside of and those in words that can't be told, and which tests have results dated ahead of today
pub fn none_out(out: &Map) -> String {
    let told = truthy_in(out, "not_judged");
    let numbers = if told { " given in numbers" } else { "" };
    let count = |v: &Value| match v {
        Value::Int(pycompat::json::Int::Small(n)) => usize::try_from(*n).unwrap_or_default(),
        _ => 0,
    };
    let (bare, of) = match items(out.get("no_range")) {
        [bare, of] => (count(bare), count(of)),
        _ => (0, 0),
    };
    let mut all = if bare > 0 && bare == of {
        let (many, with) = if of == 1 {
            ("", "with no")
        } else {
            ("s", "none with a")
        };
        format!(
            "{} result{many}{numbers} since then, {with} reference range.",
            commas(of)
        )
    } else {
        let mut all = format!(
            "No results{numbers} since then are outside the reference range on their own report."
        );
        if bare > 0 {
            all.push_str(&format!(
                " {} of {} results{numbers} came with no reference range.",
                commas(bare),
                commas(of)
            ));
        }
        all
    };
    besides(out, &mut all);
    all
}

/// Adds what is said beside the out-of-range list with nothing in it: the results in words that can't be told, and
/// those dated ahead of today
pub(super) fn besides(out: &Map, said: &mut String) {
    if truthy_in(out, "not_judged") {
        said.push(' ');
        said.push_str(&judged_note(out));
    }
    let ahead = listed_in(out, "ahead");
    if !ahead.is_empty() {
        said.push(' ');
        said.push_str(&ahead_said(&ahead));
    }
}

/// What is said of the summary as a whole, once its sections are made
pub(super) fn close(out: &mut Map) {
    let settings = items(out.get("out_of_range")).iter().any(from_settings)
        || items(out.get("trends")).iter().any(uses_settings);
    if settings {
        out.insert("settings_note", said(SETTINGS_NOTE));
    }
    out.insert("notes", Value::Object(notes(out)));
    if matches!(out.get("out_of_range"), Some(Value::Array(rows)) if rows.is_empty()) {
        out.insert("none_out", said(none_out(out)));
    }
    let lab = out.get("out_of_range").is_some() || out.get("trends").is_some();
    let since = out.get("results").is_some_and(|r| truly(r, "since"));
    let ahead = listed_in(out, "ahead");
    if !since && !ahead.is_empty() && lab {
        // with no result up to today, a section with nothing in it is left out: its names are said up top then
        let named = truthy_in(out, "out_of_range")
            || out.get("out_of_range").is_none() && truthy_in(out, "trends");
        let n: usize = ahead
            .iter()
            .filter_map(|x| match items(Some(x)).get(1) {
                Some(Value::Int(pycompat::json::Int::Small(n))) => usize::try_from(*n).ok(),
                _ => None,
            })
            .sum();
        let lead = if named {
            let are = if n == 1 { " is" } else { "s are" };
            format!("{} result{are} dated ahead of today.", commas(n))
        } else {
            ahead_said(&ahead)
        };
        out.insert("lead_ahead", said(lead));
    }
}
