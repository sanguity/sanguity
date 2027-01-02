//! Two results marked as the same one or not (0.4.2's `crossmatch.decide` and `routes_same.py`).
//!
//! An answer is found by both results' keys in either order, so the pair is one whichever comes first, and a second
//! answer on it replaces the first

use pycompat::json::{Int, Object, Value};
use pycompat::text::first;
use records::Edition;
use records::assemble::Mode;
use records::calc::units::test_of;
use records::keys::marks::{keys_for, pair_hash, shown};
use records::labs::same::result_key;
use records::snapshot::records::{Point, Records, Series};
use store::activity::Action;
use store::rows::ProfileId;
use store::rows::labs::{self, Hashed};
use store::rows::records::same_results;
use store::sealed::Kept;
use store::tx::Write;

use super::{BY_MAX, Loaded, act, listed, object, opened, stamp, text, who, within, wrong};
use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Done, Kind, Said};
use crate::gate;

/// The characters of a result's key in an export, at most
const KEY_MAX: usize = 4000;

const UNFLAGGED: &str =
    "These two results aren't flagged as possibly the same any more. Reload the page.";
const UNTOLD: &str = "These two results can't be told apart from others. Reload the page.";

fn refused(kind: Kind, words: &'static str) -> ActionError {
    Said::new(kind, words).into()
}

/// The first result that is the one a side of a possible match says: its series and its place there
fn found<'a>(records: &'a Records, side: &Object) -> Option<(&'a Series, usize)> {
    let is = |key: &str| side.get(key).unwrap_or(&Value::Null);
    let (imp, name, t, value) = (is("imp"), is("name"), is("t"), is("value"));
    let same = |value: &Value, said: &str| matches!(value, Value::Str(value) if value == said);
    let here = |point: &Point| {
        same(t, &point.t)
            && match Point::write(point.clone()) {
                Value::Array(cells) => same(value, &shown(&cells)),
                _ => false,
            }
    };
    let of_import = |series: &&Series| {
        series.rest.get("imp").unwrap_or(&Value::Null) == imp && same(name, &test_of(series))
    };
    let mut labs = records.labs.iter().filter(of_import);
    labs.find_map(|series| Some((series, series.points.iter().position(here)?)))
}

fn import_of(series: &Series) -> Option<i64> {
    match series.rest.get("imp") {
        Some(Value::Int(Int::Small(import))) => Some(*import),
        _ => None,
    }
}

/// What the page calls the import a side came with
fn label(records: &Records, side: &Object) -> Value {
    let import = match side.get("imp") {
        Some(Value::Int(Int::Small(import))) => import.to_string(),
        _ => String::new(),
    };
    let imports = records.rest.get("imports").and_then(object);
    let import = imports.and_then(|imports| object(imports.get(&import)?));
    match import.and_then(|import| import.get("label")) {
        Some(Value::Str(label)) => text(label),
        _ => text(""),
    }
}

/// Says that the pair of the possible match `reference`, as the page lists it, is the same result, or not and is not to
/// be listed again. Gives the answer's number, for its undo
pub fn decide(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    reference: &str,
    same: bool,
) -> Result<Done<i64>, ActionError> {
    act(d, c, p, |w| {
        let opened = d.within(w, c, p, Mode::Shown)?;
        let unflagged = || refused(Kind::Conflict, UNFLAGGED);
        let records = opened.ok_or_else(unflagged)?.records;
        let records = records.records();
        let possible = match records.rest.get("possible") {
            Some(Value::Array(possible)) => possible.as_slice(),
            _ => &[],
        };
        let hit = possible.iter().filter_map(object);
        let mut hit =
            hit.filter(|hit| matches!(hit.get("ref"), Some(Value::Str(r)) if r == reference));
        let hit = hit.next().ok_or_else(unflagged)?;
        let side = |name: &str| hit.get(name).and_then(object);
        let (a, b) = side("a").zip(side("b")).ok_or_else(unflagged)?;
        let keys = found(records, a)
            .zip(found(records, b))
            .and_then(|(x, y)| {
                let (ka, kb) = (result_key(x.0, x.1)?, result_key(y.0, y.1)?);
                Some(keys_for(&ka, import_of(x.0), &kb, import_of(y.0)))
            })
            .filter(|(a, b)| pair_hash(d.ctx(c).pepper, a, b) == reference);
        let (ka, kb) = keys.ok_or_else(|| refused(Kind::Conflict, UNTOLD))?;
        let sides = [a, b].map(|side| {
            let mut said: Object = side
                .iter()
                .filter(|(key, _)| key.as_str() != "row")
                .map(|(key, value)| (key.as_str().to_owned(), value.clone()))
                .collect();
            said.insert("label", label(records, side));
            Value::Object(said)
        });
        let id = decide_in(d, w, c, p, (&ka, &kb), same, sides.into())?;
        let title = a.get("name").cloned().unwrap_or(Value::Null);
        log(d, w, c, p, same, title, false)?;
        Ok(id)
    })
}

/// Keeps an answer on the pair of results with these keys, in the caller's write; `sides`: each as it was shown. One
/// kept before on the same pair, in either order, goes
pub fn decide_in(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    (a, b): (&str, &str),
    same: bool,
    sides: Vec<Value>,
) -> Result<i64, ActionError> {
    if a == b {
        return Err(refused(
            Kind::Failed,
            "A result can't be the same as itself.",
        ));
    }
    let pair = pair_hash(d.ctx(c).pepper, a, b);
    if let Some(id) = labs::find(w, Hashed::SameResults, Some(p), &pair)? {
        same_results::delete(w, p, id)?;
    }
    let value: Object = [("sides", Value::Array(sides))].into_iter().collect();
    let new = same_results::New {
        id: None,
        pair: &pair,
        a_key: &a.to_owned(),
        b_key: &b.to_owned(),
        same: i64::from(same),
        value: Some(&Kept(Value::Object(value))),
        created_by: who(c).0,
        at: c.seconds(),
    };
    let id = same_results::insert(w, p, &new)?;
    w.bump(p)?;
    Ok(id)
}

/// Takes an answer back: both results show again, or the possible match does
pub fn undo(d: &Desk, c: &Call<'_>, p: ProfileId, id: i64) -> Result<Done<()>, ActionError> {
    act(d, c, p, |w| {
        let gone = || refused(Kind::Gone, "No such link.");
        let row = same_results::get(w, p, id)?.ok_or_else(gone)?;
        let value = match &row.value {
            Some(value) => opened(w, value)?,
            None => Object::new(),
        };
        let sides = match value.get("sides") {
            Some(Value::Array(sides)) => sides.as_slice(),
            _ => &[],
        };
        // a phone reads the first that is one
        let first = match d.edition {
            Edition::Server => sides.first().and_then(object),
            Edition::Phone => sides.iter().find_map(object),
        };
        let title = first.and_then(|side| side.get("name")).cloned();
        same_results::delete(w, p, id)?;
        w.bump(p)?;
        log(
            d,
            w,
            c,
            p,
            row.same != 0,
            title.unwrap_or(Value::Null),
            true,
        )
    })
}

fn log(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    same: bool,
    title: Value,
    undone: bool,
) -> Result<(), ActionError> {
    let mut detail = Object::new();
    detail.insert("action", text(if same { "same" } else { "not_same" }));
    detail.insert("title", title);
    if undone {
        detail.insert("undone", Value::Bool(true));
    }
    gate::log(d, w, c, Some(p), Action::Edit, &Value::Object(detail))
}

// ---------------------------------------------------------------- an export's

/// An answer of an export's, checked
pub(super) struct Brought {
    a: String,
    b: String,
    same: bool,
    value: Object,
    at: Option<i64>,
    by: Option<String>,
}

fn entry(entry: &Value) -> Result<Brought, String> {
    let unsaid = || "it doesn't say whether the two are the same".to_owned();
    let entry = object(entry).ok_or_else(unsaid)?;
    let Some(Value::Bool(same)) = entry.get("same") else {
        return Err(unsaid());
    };
    let value = match entry
        .get("value")
        .filter(|value| pycompat::json::truthy(value))
    {
        None => Object::new(),
        Some(Value::Object(value)) => value.clone(),
        Some(_) => return Err(unsaid()),
    };
    let key = |name: &str, which: &str| {
        let words = format!("its {which} result's key isn't text of at most {KEY_MAX} characters");
        within(entry.get(name), KEY_MAX).ok_or(words)
    };
    let (a, b) = (key("a", "first")?, key("b", "second")?);
    if a == b {
        return Err("it links a result to itself".to_owned());
    }
    let by = match entry.get("by") {
        Some(Value::Str(by)) if !by.is_empty() => Some(first(by, BY_MAX).to_owned()),
        _ => None,
    };
    Ok(Brought {
        a: a.to_owned(),
        b: b.to_owned(),
        same: *same,
        value,
        at: stamp(entry.get("at")),
        by,
    })
}

/// An export's answers, checked
pub(super) fn brought(data: &Value) -> Result<Vec<Brought>, ActionError> {
    let one = |(n, item): (usize, &Value)| {
        entry(item).map_err(|why| {
            let n = n + 1;
            wrong(format!(
                "The export's same-result decision {n} can't be loaded: {why}."
            ))
        })
    };
    listed(data, "same")?.iter().enumerate().map(one).collect()
}

/// Puts an export's answers back; one on a pair the profile has an answer on stays as the profile has it
pub(super) fn load_back(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    brought: &[Brought],
) -> Result<Loaded, ActionError> {
    let mut loaded = Loaded::default();
    for entry in brought {
        let pair = pair_hash(d.ctx(c).pepper, &entry.a, &entry.b);
        if labs::find(w, Hashed::SameResults, Some(p), &pair)?.is_some() {
            loaded.count(false);
            continue;
        }
        let mut value = entry.value.clone();
        if let Some(by) = &entry.by {
            value.insert("by", text(by));
        }
        let new = same_results::New {
            id: None,
            pair: &pair,
            a_key: &entry.a,
            b_key: &entry.b,
            same: i64::from(entry.same),
            value: Some(&Kept(Value::Object(value))),
            created_by: None,
            at: entry.at.unwrap_or_else(|| c.seconds()),
        };
        same_results::insert(w, p, &new)?;
        loaded.count(true);
    }
    Ok(loaded)
}
