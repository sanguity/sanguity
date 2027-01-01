//! The hashes of what people decided about their records, under the pepper, and what a lab result is known by. All are
//! stored, so each is frozen with everything it is made of:
//!
//! - [`edit_target`]: `edits.target_hash`, the `edits` table's `target` and `other`.
//! - [`cost_mark`]: `oop.target_hash`, the `cost_marks` table's `target`.
//! - [`point_key`]: `crossmatch.point_key`, a result across re-imports: kept sealed beside `same_results` rows, and as
//!   the target of a result's edits.
//! - [`pair_hash`]: `crossmatch.pair_hash`, the `same_results` table's `pair`.
//! - [`keys_for`]: `crossmatch.keys_for`, the keys a pair's decision is stored under.
//! - [`lab_map`]: `labmap.lookup`, a remembered lab name (`labmaps`).
//! - [`unit_choice`]: `unitchoices.lookup` (`unit_choices`).
//! - [`csv_map`]: `csvmap.lookup`, a matched spreadsheet layout (`csv_maps`).
//! - [`look`]: `lookmarks.ref`, an answer to Waiting for you, and the ref the page names an item by.

use std::borrow::Cow;
use std::collections::BTreeSet;
use std::fmt;

use pycompat::json::{Int, Style, Value, py_str, write};
use pycompat::text::{casefold, first, is_space, join_words, lower, strip};
use vault::lookup::{Label, lookup};
use vault::password::Pepper;

use super::names::{even_header, name_norm, test_of, unit_ident, unit_key};
use super::shared::{falsy, said, said_or_empty};
use super::source::Field;

/// The characters of a header cell a layout is found by (`csv_labs.MAX_HEADER`)
pub(crate) const MAX_HEADER: usize = 200;

/// Why no key was made: Python refuses the same input. It holds nothing of it.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum MarkError {
    /// A series that is no object
    NotASeries,
    /// A point that is no list, or an empty one
    NotAPoint,
    /// A unit that is something, and no text
    NotAUnit,
}

impl fmt::Display for MarkError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "no key: {self:?}")
    }
}

impl std::error::Error for MarkError {}

/// What an event's edits are found by, from its key
pub fn edit_target(pepper: &Pepper, key: &str) -> String {
    lookup(pepper, Label::EditTarget, key.as_bytes())
}

/// What a payment's mark is found by, from its key
pub fn cost_mark(pepper: &Pepper, key: &str) -> String {
    lookup(pepper, Label::CostMark, key.as_bytes())
}

/// The value as reported (`crossmatch._shown`), else the number, of a point
/// `[time, number, low, high, flag, shown, src]`. Only null and `""` count as not reported, so this isn't
/// `said_or_empty`: a 0 is written.
pub fn shown(point: &[Value]) -> String {
    match point.get(5) {
        Some(Value::Null) => {}
        Some(Value::Str(s)) if s.is_empty() => {}
        Some(value) => return py_str(value),
        None => {}
    }
    match point.get(1) {
        None | Some(Value::Null) => String::new(),
        Some(value) => py_str(value),
    }
}

/// What a lab report's details hold, by which an edit finds its event among those that share a key
/// (`edits._rows_held`): each row's own key, else `test:` and its name, its spaces joined and case folded
pub fn rows_held(detail: &Value) -> BTreeSet<String> {
    let mut held = BTreeSet::new();
    let Value::Object(detail) = detail else {
        return held;
    };
    let Some(Value::Array(rows)) = detail.get("rows") else {
        return held;
    };
    let keys: &[Value] = match detail.get("keys") {
        Some(Value::Array(keys)) => keys,
        _ => &[],
    };
    rows_held_in(rows, keys, &mut held);
    held
}

/// [`rows_held`] of a list of rows and their keys, added to `held`
pub(crate) fn rows_held_in(rows: &[Value], keys: &[Value], held: &mut BTreeSet<String>) {
    for (at, row) in rows.iter().enumerate() {
        if let Some(Value::Str(key)) = keys.get(at)
            && !strip(key).is_empty()
        {
            held.insert(key.clone());
        } else if let Value::Array(row) = row
            && let Some(Value::Str(name)) = row.first()
            && !strip(name).is_empty()
        {
            held.insert(format!("test:{}", casefold(&join_words(name))));
        }
    }
}

/// What identifies a result across re-imports: its series' key (else its test's name), unit, time and value, joined
/// by U+001F. It holds the record's text, and is kept only sealed or hashed.
pub fn point_key(series: &Value, point: &Value) -> Result<String, MarkError> {
    let Value::Object(series) = series else {
        return Err(MarkError::NotASeries);
    };
    let Value::Array(point) = point else {
        return Err(MarkError::NotAPoint);
    };
    let time = point.first().ok_or(MarkError::NotAPoint)?;
    let ident = match series.get("key") {
        Some(Value::Str(key)) if !key.chars().all(is_space) => Cow::Borrowed(key.as_str()),
        _ => {
            // a series named for its unit is still of the test it had (`units.test_of`)
            let asked = match series.get("unitAsk") {
                Some(Value::Object(asked)) => match asked.get("test") {
                    Some(Value::Str(test)) => Some(test.as_str()),
                    _ => None,
                },
                _ => None,
            };
            let test = test_of(asked, &said_or_empty(series.get("name")));
            Cow::Owned(format!("n:{}", lower(strip(&test))))
        }
    };
    let unit = match series.get("unit") {
        Some(Value::Str(unit)) => unit,
        Some(other) if !falsy(other) => return Err(MarkError::NotAUnit),
        _ => "",
    };
    Ok([
        "pt",
        &ident,
        &unit_ident(unit),
        &py_str(time),
        &shown(point),
    ]
    .join("\x1f"))
}

/// What a same or not-the-same decision is found by: both point keys, the same whichever comes first
pub fn pair_hash(pepper: &Pepper, a: &str, b: &str) -> String {
    // UTF-8's byte order is the code points' order, which is Python's
    let (a, b) = if a <= b { (a, b) } else { (b, a) };
    lookup(pepper, Label::SameResult, [a, b].join("\x1e").as_bytes())
}

/// `json.dumps(items, ensure_ascii=False)`
fn list(items: Vec<Value>) -> String {
    const STYLE: Style = Style {
        ascii: false,
        sort_keys: false,
        compact: false,
    };
    write(&Value::Array(items), STYLE)
}

/// What a remembered lab name is found by. `name` is `str(name or "")` and `loinc` `str(loinc or "")`: for a value
/// that isn't text, a caller passes `""` where Python takes it for false (null, false, 0, an empty list or object) and
/// else its [`py_str`]. `pid` is given for a profile's own choice.
pub fn lab_map(
    pepper: &Pepper,
    importer: &str,
    name: &str,
    unit: &str,
    loinc: &str,
    pid: Option<i64>,
) -> String {
    let mut ident: Vec<Value> = [
        importer.to_owned(),
        name_norm(name),
        unit_ident(unit),
        strip(loinc).to_owned(),
    ]
    .map(Value::Str)
    .into();
    ident.extend(pid.map(|pid| Value::Int(Int::Small(pid))));
    lookup(pepper, Label::LabMap, list(ident).as_bytes())
}

/// What a unit choice is found by: the test, by its LOINC code where it has one, and the unit's comparable form. `test`
/// is `str(test or "")`: for a value that isn't text, a caller passes `""` where Python takes it for false (null,
/// false, 0, an empty list or object) and else its [`py_str`]. `code` is None for one that isn't text.
pub fn unit_choice(pepper: &Pepper, test: &str, code: Option<&str>, unit: &str) -> String {
    let code = code.map(strip).filter(|code| !code.is_empty());
    let ident = match code {
        Some(code) => format!("loinc:{code}"),
        None => format!("name:{}", name_norm(test)),
    };
    let what = list([ident, unit_key(unit)].map(Value::Str).into());
    lookup(pepper, Label::UnitChoice, what.as_bytes())
}

/// What a matched spreadsheet layout is found by: its header row
pub fn csv_map(pepper: &Pepper, headers: &[&str]) -> String {
    let row: Vec<String> = headers
        .iter()
        .map(|h| even_header(first(h, MAX_HEADER)))
        .collect();
    lookup(pepper, Label::CsvMap, row.join("\x1f").as_bytes())
}

/// The two point keys a decision on a pair is stored under, given each one's key and import (`crossmatch.keys_for`):
/// the keys, or, where the two are the same, each with its import. A plain key follows a result across re-imports;
/// one with its import follows it while that import stays.
pub fn keys_for(
    a: &str,
    import_a: Option<i64>,
    b: &str,
    import_b: Option<i64>,
) -> (String, String) {
    if a != b {
        return (a.to_owned(), b.to_owned());
    }
    (with_imp(a, import_a), with_imp(b, import_b))
}

/// A point key with its import, `str(None)` for none
pub(crate) fn with_imp(key: &str, import: Option<i64>) -> String {
    let import = import.map_or_else(|| "None".to_owned(), |n| n.to_string());
    format!("{key}\x1fimp\x1f{import}")
}

/// An item's ref: its kind and what identifies it, each as Python's `str()` writes it
pub fn look(pepper: &Pepper, kind: &str, parts: &[Field]) -> String {
    let mut text = kind.to_owned();
    for part in parts {
        text.push('\x1e');
        text.push_str(&said(part));
    }
    lookup(pepper, Label::Look, text.as_bytes())
}
