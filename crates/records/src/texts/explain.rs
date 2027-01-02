//! Explanations of lab tests, panels, units and words (server/explanations.py): the bundled file as the records page
//! reads it

use indexmap::IndexMap;
use pycompat::json::{self, Int, Object, Options, Value};
use pycompat::text::lower;

use crate::calc::units;
use crate::error::{LogicError, Table};
use crate::keys::names::unit_for;
use crate::snapshot::records::Map;
use crate::snapshot::shelf::{Explanations, Shelf};
use crate::texts::presets::{aliases, lab, loinc_ok};

/// The bundled file stays under this many bytes
pub const MAX_BYTES: usize = 250_000;

const UNREAD: LogicError = LogicError::Unreadable(Table("explanations.json"));

/// `explanations.json` from its bytes
pub fn read(bytes: &[u8]) -> Result<Explanations, LogicError> {
    let options = Options {
        max_depth: 16,
        keep_decimals: false,
    };
    let text = std::str::from_utf8(bytes).map_err(|_| UNREAD)?;
    if text.len() >= MAX_BYTES {
        return Err(UNREAD);
    }
    let doc = json::read(text, &options).map_err(|_| UNREAD)?.value;
    match &doc {
        Value::Object(map) if matches!(map.get("labs"), Some(Value::Array(_))) => {
            Ok(Explanations(doc))
        }
        _ => Err(UNREAD),
    }
}

fn object(value: &Value) -> Result<&Object, LogicError> {
    match value {
        Value::Object(map) => Ok(map),
        _ => Err(UNREAD),
    }
}

fn field<'a>(map: &'a Object, key: &str) -> Result<&'a Value, LogicError> {
    map.get(key).ok_or(UNREAD)
}

fn text<'a>(map: &'a Object, key: &str) -> Result<&'a str, LogicError> {
    match field(map, key)? {
        Value::Str(text) => Ok(text),
        _ => Err(UNREAD),
    }
}

/// The texts of a list that must be there
fn texts<'a>(map: &'a Object, key: &str) -> Result<Vec<&'a str>, LogicError> {
    let Value::Array(items) = field(map, key)? else {
        return Err(UNREAD);
    };
    let text = |item: &'a Value| match item {
        Value::Str(text) => Ok(text.as_str()),
        _ => Err(UNREAD),
    };
    items.iter().map(text).collect()
}

fn aka(map: &Object) -> Result<Vec<&str>, LogicError> {
    match map.get("aka") {
        Some(_) => texts(map, "aka"),
        None => Ok(Vec::new()),
    }
}

/// The entries of a list, each an object
fn entries<'a>(doc: &'a Object, key: &str) -> Result<Vec<&'a Object>, LogicError> {
    match field(doc, key)? {
        Value::Array(items) => items.iter().map(object).collect(),
        _ => Err(UNREAD),
    }
}

fn credit<'a>(doc: &'a Object, entry: &Object) -> Result<&'a Value, LogicError> {
    let sources = object(field(doc, "sources")?)?;
    field(object(field(sources, text(entry, "source")?)?)?, "credit")
}

fn named(fields: Vec<(&str, Value)>) -> Value {
    let mut map = Map::new();
    for (key, value) in fields {
        map.insert(key.to_owned(), value);
    }
    Value::Object(map)
}

fn str_value(text: &str) -> Value {
    Value::Str(text.to_owned())
}

/// A place in a list as JSON has it
pub(crate) fn place(at: usize) -> Value {
    Value::Int(Int::Small(i64::try_from(at).unwrap_or(i64::MAX)))
}

/// Each key with its entry's place, in the order first seen
fn places(map: IndexMap<String, usize>) -> Value {
    let mut out = Map::new();
    for (key, at) in map {
        out.insert(key, place(at));
    }
    Value::Object(out)
}

/// Each entry's text and credit, and the codes, spellings, panel names, units and places that find it
pub fn index(shelf: &Shelf) -> Result<Value, LogicError> {
    let doc = object(&shelf.explanations.0)?;
    let known = aliases(&shelf.labs);
    let (mut labs, mut codes, mut names) = (Vec::new(), IndexMap::new(), IndexMap::new());
    for (n, e) in entries(doc, "labs")?.into_iter().enumerate() {
        labs.push(named(vec![
            ("measures", field(e, "measures")?.clone()),
            ("why", field(e, "why")?.clone()),
            ("credit", credit(doc, e)?.clone()),
            ("reviewed", field(e, "reviewed")?.clone()),
        ]));
        let listed = texts(e, "labs")?;
        let aka = aka(e)?;
        // the spellings of each of its labs: a code's from the file of conditions, else the lab's own names
        let spelled: Vec<(Option<String>, Vec<String>)> = listed
            .iter()
            .map(|&named| {
                if loinc_ok(named) {
                    match lab(&shelf.presets.0, &shelf.labs, &known, named) {
                        Some(lab) => (Some(lab.name), lab.spellings),
                        None => (None, Vec::new()),
                    }
                } else {
                    match known.get(named) {
                        Some(more) => {
                            let more = more.iter().map(|a| lower(a));
                            let all = std::iter::once(lower(named)).chain(more).collect();
                            (Some(named.to_owned()), all)
                        }
                        None => (None, Vec::new()),
                    }
                }
            })
            .collect();
        // the name the app gives the entry's test, which the glossary lists it by
        let name = spelled.first().and_then(|(name, _)| name.as_deref());
        let shown = name.and_then(|name| shelf.labs.display_of(name));
        let first = match shown.filter(|shown| !shown.is_empty()).or(name) {
            Some(name) => name,
            None => aka.first().or_else(|| listed.first()).ok_or(UNREAD)?,
        };
        names.entry(first.to_owned()).or_insert(n);
        for (&code, (_, spellings)) in listed.iter().zip(&spelled) {
            if loinc_ok(code) {
                codes.insert(code.to_owned(), n);
            }
            for spelling in spellings {
                names.insert(spelling.clone(), n);
            }
        }
        for a in aka {
            names.insert(lower(a), n);
        }
    }

    let (mut panels, mut panel_names) = (Vec::new(), IndexMap::new());
    for (n, e) in entries(doc, "panels")?.into_iter().enumerate() {
        panels.push(named(vec![
            ("text", field(e, "text")?.clone()),
            ("credit", credit(doc, e)?.clone()),
            ("reviewed", field(e, "reviewed")?.clone()),
            ("page", e.get("page").cloned().unwrap_or(Value::Null)),
        ]));
        for name in texts(e, "names")?.into_iter().chain(aka(e)?) {
            panel_names.insert(lower(name), n);
        }
    }

    let mut by_unit = Map::new();
    for e in entries(doc, "units")? {
        let listed = texts(e, "units")?;
        // each spelling as the page writes it, once; not a report's code for a degree
        let mut said: Vec<String> = Vec::new();
        for unit in &listed {
            let unit = units::said(unit);
            if !unit.starts_with("deg") && !said.contains(&unit) {
                said.push(unit);
            }
        }
        let entry = named(vec![
            ("says", field(e, "says")?.clone()),
            ("text", field(e, "text")?.clone()),
            (
                "said",
                Value::Array(said.into_iter().map(Value::Str).collect()),
            ),
        ]);
        for unit in listed {
            by_unit.insert(unit_for("", &units::said(unit)), entry.clone());
        }
    }

    let mut terms = Map::new();
    let mut places_of: IndexMap<&str, Vec<Value>> = IndexMap::new();
    for e in entries(doc, "terms")? {
        let id = text(e, "id")?;
        let on = texts(e, "where")?;
        terms.insert(
            id.to_owned(),
            named(vec![
                ("group", field(e, "group")?.clone()),
                ("term", field(e, "term")?.clone()),
                ("text", field(e, "text")?.clone()),
                ("credit", credit(doc, e)?.clone()),
                (
                    "where",
                    Value::Array(on.iter().copied().map(str_value).collect()),
                ),
            ]),
        );
        for place in on {
            places_of.entry(place).or_default().push(str_value(id));
        }
    }
    let mut at = Map::new();
    for (place, ids) in places_of {
        at.insert(place.to_owned(), Value::Array(ids));
    }

    Ok(named(vec![
        ("labs", Value::Array(labs)),
        ("codes", places(codes)),
        ("names", places(names)),
        ("panels", Value::Array(panels)),
        ("panelNames", places(panel_names)),
        ("units", Value::Object(by_unit)),
        ("terms", Value::Object(terms)),
        ("places", Value::Object(at)),
    ]))
}
