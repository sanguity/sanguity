//! Cycle tracking as the page, an export and the visit summary are given it (`server/cycle_tracking.py` and what
//! `server/cycle.py` says of a span or a mark): what was recorded, never what it means. With tracking off nothing is
//! given. Who may see it is the caller's to check.

use std::collections::HashSet;
use std::fmt;

use pycompat::date::Date;
use pycompat::json::{Int, Object, Value, py_str, truthy};
use pycompat::text::first;

use super::watch::{WatchFiles, value_at};
use crate::Edition;
use crate::error::{LogicError, Table};
use crate::snapshot::ctx::{Ctx, FileRef, Listing};
use crate::snapshot::records::Map;
use crate::snapshot::rows::Rows;
use crate::watch::cycle;

/// The settings row that says whether a profile tracks its cycle
const KEY: &str = "_cycle";
/// What an export says of its cycle records
const NOTE: &str = "Menstrual cycle records from the phone apps, as recorded: Sanguity doesn't predict or interpret them.";
/// The visit summary's section
pub const SUMMARY_SECTION: (&str, &str) =
    ("cycle", "Cycle tracking (as recorded by the phone apps)");

/// The latest deletion asked for
#[derive(Clone)]
pub struct Deletion {
    pub asked: Value,
    /// When it was done; null while the receiver's or the app's part isn't
    pub done: Value,
    /// Whether the app still owes its part: writing its uploads again
    pub uploads_left: bool,
}

/// What of a profile's cycle records may be shown
#[derive(Clone)]
pub struct Shown {
    pub on: bool,
    pub since: Value,
    pub deletion: Option<Deletion>,
    /// `{from, to, logged, flow, app?, source?, periods?, title, text}`
    pub spans: Vec<Value>,
    /// `{kind, day, value?, detail?, app?, source?, title}`
    pub marks: Vec<Value>,
    pub count: usize,
    pub updated: Value,
    /// Whether a file of the records, or a record in one, couldn't be read
    pub passed: bool,
}

/// The type's name only: it holds what was recorded
impl fmt::Debug for Shown {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Shown")
    }
}

impl Shown {
    /// Whether records may be given: tracking is on and no deletion is waiting
    pub fn open(&self) -> bool {
        self.on && self.deletion.as_ref().is_none_or(|d| truthy(&d.done))
    }

    pub fn to_value(&self) -> Value {
        let deletion = self.deletion.as_ref().map_or(Value::Null, |d| {
            object([
                ("asked", d.asked.clone()),
                ("done", d.done.clone()),
                ("uploads_left", Value::Bool(d.uploads_left)),
            ])
        });
        let count = i64::try_from(self.count).unwrap_or(i64::MAX);
        object([
            ("on", Value::Bool(self.on)),
            ("since", self.since.clone()),
            ("deletion", deletion),
            ("spans", Value::Array(self.spans.clone())),
            ("marks", Value::Array(self.marks.clone())),
            ("count", Value::Int(Int::Small(count))),
            ("updated", self.updated.clone()),
        ])
    }
}

fn object<const N: usize>(entries: [(&'static str, Value); N]) -> Value {
    let mut out = Object::new();
    for (key, value) in entries {
        out.insert(key, value);
    }
    Value::Object(out)
}

fn field<'a>(map: &'a Map, key: &str) -> &'a Value {
    map.get(key).unwrap_or(&Value::Null)
}

/// The profile's tracking setting, empty where it was never set. One that is there and can't be read is an error:
/// never taken as off, nor as on.
fn setting(rows: &Rows, profile: i64) -> Result<Map, LogicError> {
    let row = rows
        .settings
        .iter()
        .find(|r| &*r.key == KEY && r.profile_id == Some(profile) && r.user_id.is_none());
    match row.map(|r| &r.sealed) {
        None => Ok(Map::new()),
        Some(Some(Value::Object(held))) => Ok(held.clone()),
        Some(_) => Err(LogicError::Unreadable(Table("settings"))),
    }
}

/// A file's JSON, None where there is no file or it can't be read. `passed` is set for one that is there and can't be.
fn held(files: &WatchFiles<'_>, file: &FileRef, passed: &mut bool) -> Option<Value> {
    match value_at(files.files, file) {
        Ok(held) => Some(held),
        Err(()) => {
            *passed |= files.files.exists(file);
            None
        }
    }
}

/// The cycle records of the profile's imports that still exist, oldest import first. `passed` is set where a file of
/// them, or one of its records, can't be read.
fn imported(
    files: &WatchFiles<'_>,
    rows: &Rows,
    ctx: &Ctx<'_>,
    passed: &mut bool,
) -> Result<Vec<Value>, LogicError> {
    let names = match files.files.list(Listing::CycleImports) {
        Ok(names) => names,
        Err(_) if ctx.edition == Edition::Phone => {
            *passed = true;
            Vec::new()
        }
        Err(_) => return Err(LogicError::Unreadable(Table("watch_file"))),
    };
    let mut ids: Vec<i64> = names
        .iter()
        .filter_map(|name| {
            let stem = name.strip_suffix(".json")?;
            let digits = !stem.is_empty() && stem.bytes().all(|b| b.is_ascii_digit());
            digits.then(|| stem.parse().ok()).flatten()
        })
        .collect();
    ids.sort_unstable();
    let live: HashSet<i64> = rows.imports.iter().map(|i| i.id).collect();
    let mut out = Vec::new();
    for import in ids.into_iter().filter(|i| live.contains(i)) {
        match held(files, &FileRef::CycleImport { import }, passed) {
            Some(Value::Array(records)) => {
                let all = records.len();
                let had = out.len();
                out.extend(
                    records
                        .into_iter()
                        .filter(|r| matches!(r, Value::Object(_))),
                );
                *passed |= out.len() - had < all;
            }
            Some(_) => *passed = true,
            None => {}
        }
    }
    Ok(out)
}

/// What the page is given: whether tracking is on, the latest deletion and, while on with none waiting, the spans and
/// marks
pub fn shown(files: &WatchFiles<'_>, rows: &Rows, ctx: &Ctx<'_>) -> Result<Shown, LogicError> {
    let profile = rows.profiles.first().map_or(0, |p| p.id);
    let v = setting(rows, profile)?;
    let on = truthy(field(&v, "on"));
    let mut passed = false;
    let doc = match held(files, &FileRef::CycleReceived, &mut passed) {
        Some(Value::Object(doc)) => doc,
        Some(_) => {
            passed = true;
            Map::new()
        }
        None => Map::new(),
    };
    let token = field(&v, "purge");
    let left = rows.cycle_owed;
    let pending = truthy(token) && (field(&doc, "purged") != token || left);
    let deletion = truthy(token).then(|| Deletion {
        asked: field(&v, "purge_at").clone(),
        done: if pending {
            Value::Null
        } else {
            field(&doc, "purged_at").clone()
        },
        uploads_left: left,
    });
    let mut out = Shown {
        on,
        since: if on {
            field(&v, "since").clone()
        } else {
            Value::Null
        },
        deletion,
        spans: Vec::new(),
        marks: Vec::new(),
        count: 0,
        updated: Value::Null,
        passed: false,
    };
    if !on {
        return Ok(out);
    }
    let mut records = match doc.get("records") {
        Some(Value::Array(records)) if truthy(field(&doc, "on")) => records.clone(),
        None | Some(Value::Null | Value::Array(_)) => Vec::new(),
        Some(_) => {
            passed |= truthy(field(&doc, "on"));
            Vec::new()
        }
    };
    records.extend(imported(files, rows, ctx, &mut passed)?);
    let records = cycle::Records::new(records);
    out.passed = passed || cycle::passed_over(&records);
    if pending || records.is_empty() {
        return Ok(out);
    }
    out.count = records.list().len();
    out.updated = field(&doc, "updated").clone();
    let mut view = match cycle::view(&records) {
        Value::Object(view) => view,
        _ => Map::new(),
    };
    let mut take = |key: &str| match view.get_mut(key) {
        Some(Value::Array(items)) => std::mem::take(items),
        _ => Vec::new(),
    };
    out.spans = take("spans");
    out.marks = take("marks");
    for span in &mut out.spans {
        if let Value::Object(span) = span {
            let (title, line) = words(span, &str::to_owned);
            span.insert("title", Value::Str(title));
            span.insert("text", Value::Str(line));
        }
    }
    for mark in &mut out.marks {
        if let Value::Object(mark) = mark {
            let title = mark_words(mark);
            mark.insert("title", Value::Str(title));
        }
    }
    Ok(out)
}

/// The records an export carries when its cycle box is ticked; None while tracking is off or a deletion is waiting
pub fn for_export(
    files: &WatchFiles<'_>,
    rows: &Rows,
    ctx: &Ctx<'_>,
) -> Result<Option<Value>, LogicError> {
    let shown = shown(files, rows, ctx)?;
    Ok(shown.open().then(|| {
        object([
            ("note", Value::Str(NOTE.to_owned())),
            ("spans", Value::Array(shown.spans)),
            ("marks", Value::Array(shown.marks)),
        ])
    }))
}

/// `str(value or otherwise)`
fn or(value: &Value, otherwise: &str) -> String {
    if truthy(value) {
        py_str(value)
    } else {
        otherwise.to_owned()
    }
}

fn items(v: &Value) -> &[Value] {
    match v {
        Value::Array(items) => items,
        _ => &[],
    }
}

/// A span's title and line: what was recorded. `day` writes a "YYYY-MM-DD".
pub fn words(span: &Map, day: &dyn Fn(&str) -> String) -> (String, String) {
    let date = |key| Date::parse(first(&py_str(field(span, key)), 10));
    let days = match (date("from"), date("to")) {
        (Some(from), Some(to)) => to.ordinal() - from.ordinal() + 1,
        _ => 0,
    };
    let s = |n: i64| if n == 1 { "" } else { "s" };
    let flow = items(field(span, "flow"));
    let periods = items(field(span, "periods"));
    let (title, mut line) = if !periods.is_empty() {
        // logged in each app with its own dates: no length is said, as they don't agree on one
        let mut said: Vec<String> = periods
            .iter()
            .filter_map(|p| match p {
                Value::Object(p) => Some(p),
                _ => None,
            })
            .map(|p| {
                let from = py_str(field(p, "from"));
                let to = py_str(field(p, "to"));
                let (from, to) = (first(&from, 10), first(&to, 10));
                let when = if from == to {
                    format!("on {}", day(from))
                } else {
                    format!("from {} to {}", day(from), day(to))
                };
                let source = field(p, "source");
                let source = if truthy(source) {
                    format!(" ({})", py_str(source))
                } else {
                    String::new()
                };
                format!("{when} in {}{source}", or(field(p, "app"), "a phone app"))
            })
            .collect();
        let last = said.pop().unwrap_or_default();
        (
            "Period, with different dates in each app".to_owned(),
            format!("Logged as a period {} and {last}", said.join(", ")),
        )
    } else if truthy(field(span, "logged")) {
        (
            format!("Period, {days} day{}", s(days)),
            format!(
                "Logged as a period in {}",
                or(field(span, "app"), "the phone app")
            ),
        )
    } else {
        let flowed = i64::try_from(flow.len()).unwrap_or(i64::MAX);
        (
            format!("Flow recorded on {flowed} day{}", s(flowed)),
            format!("From {}", or(field(span, "app"), "the phone app")),
        )
    };
    let mut seen = HashSet::new();
    let levels: Vec<String> = flow
        .iter()
        .filter_map(|pair| items(pair).get(1))
        .filter(|v| truthy(v))
        .map(py_str)
        .filter(|v| v != "unspecified" && seen.insert(v.clone()))
        .collect();
    if !levels.is_empty() {
        line.push_str(" · flow ");
        line.push_str(&levels.join(", "));
    }
    (title, line)
}

/// A mark in words
pub fn mark_words(mark: &Map) -> String {
    let kind = py_str(field(mark, "kind"));
    let value = field(mark, "value");
    let label = match kind.as_str() {
        "spotting" => return "Spotting".to_owned(),
        "mucus" => {
            let mut said = "Cervical mucus".to_owned();
            if truthy(value) {
                said = format!("{said}: {}", py_str(value));
            }
            let detail = field(mark, "detail");
            if truthy(detail) {
                said = format!("{said} (sensation: {})", py_str(detail));
            }
            return said;
        }
        "flow" => "Flow",
        "period" => "Period",
        "ovulation" => "Ovulation test",
        other => other,
    };
    format!("{label}: {}", py_str(value))
}

/// The visit summary's rows: the periods and other records since the day `since`, newest first. `day` writes a
/// "YYYY-MM-DD" in the summary's date format.
pub fn summary_rows(shown: &Shown, since: &str, day: &dyn Fn(&str) -> String) -> Vec<Value> {
    if !shown.open() {
        return Vec::new();
    }
    let said = |v: &Value| py_str(v);
    let mut rows: Vec<(String, Value)> = Vec::new();
    for span in &shown.spans {
        let Value::Object(span) = span else {
            continue;
        };
        let periods = items(field(span, "periods"));
        let ends = periods.iter().filter_map(|p| match p {
            Value::Object(p) => p.get("to"),
            _ => None,
        });
        let to = ends
            .map(said)
            .max()
            .unwrap_or_else(|| said(field(span, "to")));
        if to.as_str() > since {
            let from = field(span, "from");
            let row = object([
                ("when", from.clone()),
                ("title", field(span, "title").clone()),
                ("text", Value::Str(words(span, day).1)),
            ]);
            rows.push((said(from), row));
        }
    }
    for mark in &shown.marks {
        let Value::Object(mark) = mark else {
            continue;
        };
        let on = said(field(mark, "day"));
        if on.as_str() > since {
            let app = field(mark, "app");
            let text = if truthy(app) {
                app.clone()
            } else {
                Value::Str(String::new())
            };
            let row = object([
                ("when", field(mark, "day").clone()),
                ("title", field(mark, "title").clone()),
                ("text", text),
            ]);
            rows.push((on, row));
        }
    }
    rows.sort_by(|a, b| b.0.cmp(&a.0));
    rows.into_iter().map(|(_, row)| row).collect()
}
