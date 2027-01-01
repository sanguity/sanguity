//! Saved views of the documents, as `server/docviews.py` takes them: each account's own on each profile, a name with
//! what the Documents tab shows under it

use std::collections::HashSet;
use std::fmt;

use pycompat::json::{Int, Style, Value, write};
use pycompat::text::{casefold, join_words, strip};

use super::list::kind_named;
use crate::error::{LogicError, Refusal};
use crate::snapshot::ctx::Settings;
use crate::snapshot::records::Map;
use crate::snapshot::rows::Rows;

/// The setting they are kept in
pub const KEY: &str = "documents.views";
pub const VIEWS_MOST: usize = 20;
pub const PINNED_MOST: usize = 3;
pub const NAME_MOST: usize = 60;
pub const Q_MOST: usize = 200;
pub const VALUES_MOST: usize = 50;
pub const VALUE_MOST: usize = 200;
/// A profile's views as JSON, in characters
pub const LIST_MOST: usize = 32_000;
/// Profiles in the whole setting
pub const PROFILES_MOST: usize = 500;
const SORTS: [&str; 3] = ["new", "old", "title"];
const LISTS: [&str; 6] = ["kind", "tag", "from", "year", "source", "linked"];
const FIELDS: [&str; 5] = ["name", "filters", "q", "sort", "pin"];

const NOT_A_LIST: &str = "Saved views are a list.";
const NOT_A_VIEW: &str =
    "A saved view has a name, filters, a search, a sort and whether it's pinned.";
const NO_NAME: &str = "A saved view's name must be some text.";
const NAME_LONG: &str = "A saved view's name is too long (at most 60 characters).";
const TOO_MANY: &str = "At most 20 saved views on a profile.";
const Q_LONG: &str = "A saved view's search is text of at most 200 characters.";
const FILTERS: &str = "A saved view's filters aren't ones the Documents page has.";
const VALUES: &str = "A saved view has at most 50 of each filter.";
const SORT: &str = "A saved view is sorted newest first, oldest first or by title.";
const PIN: &str = "Pinned is yes or no.";
const PINNED: &str = "At most 3 saved views are pinned to the Overview.";
const LIST_LONG: &str =
    "Saved views on a profile are at most 32,000 characters in all: delete one first.";
const MAP: &str = "Saved views are kept by profile.";

/// Why views are refused
#[derive(Clone, PartialEq, Eq)]
pub enum ViewError {
    Said(Refusal),
    /// Two views of this name
    Twice(Box<str>),
}

impl ViewError {
    /// The words a person reads, which may name one of their views
    pub fn sentence(&self) -> String {
        match self {
            ViewError::Said(Refusal(sentence)) => (*sentence).to_owned(),
            ViewError::Twice(name) => {
                format!("There's more than one saved view called “{name}”.")
            }
        }
    }
}

/// No name of a view
impl fmt::Debug for ViewError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("ViewError")
    }
}

fn said(sentence: &'static str) -> ViewError {
    ViewError::Said(Refusal(sentence))
}

impl From<ViewError> for LogicError {
    /// Without the name a sentence would give
    fn from(error: ViewError) -> LogicError {
        match error {
            ViewError::Said(refusal) => LogicError::Refused(refusal),
            ViewError::Twice(_) => LogicError::Refused(Refusal(NOT_A_VIEW)),
        }
    }
}

/// Whether `x` is a value the filter `list` takes
fn takes(list: &str, x: &Value) -> bool {
    match (list, x) {
        ("tag", Value::Int(Int::Small(n))) => (1..=1 << 53).contains(n),
        ("kind", Value::Str(x)) => kind_named(x).is_some(),
        // as the page writes a document's year
        ("year", Value::Str(x)) => {
            let digits = x.strip_prefix('-').unwrap_or(x);
            (1..=6).contains(&digits.len()) && digits.bytes().all(|b| b.is_ascii_digit())
        }
        ("linked", Value::Str(x)) => x == "none",
        ("from" | "source", Value::Str(x)) => !x.is_empty() && x.chars().nth(VALUE_MOST).is_none(),
        _ => false,
    }
}

fn filters(given: Option<&Value>) -> Result<Map, ViewError> {
    let mut out = Map::new();
    let f = match given {
        None => return Ok(out),
        Some(Value::Object(f)) => f,
        Some(_) => return Err(said(FILTERS)),
    };
    if f.keys()
        .any(|k| !matches!(k.as_str(), "view" | "key") && !LISTS.contains(&k.as_str()))
    {
        return Err(said(FILTERS));
    }
    match f.get("view") {
        None => {}
        Some(Value::Str(view)) if view == "all" => {}
        Some(Value::Str(view)) if view == "inbox" => {
            out.insert("view", Value::Str(view.clone()));
        }
        Some(_) => return Err(said(FILTERS)),
    }
    for list in LISTS {
        let items = match f.get(list) {
            None => continue,
            Some(Value::Array(items)) => items,
            Some(_) => return Err(said(FILTERS)),
        };
        if items.len() > VALUES_MOST {
            return Err(said(VALUES));
        }
        let mut kept: Vec<Value> = Vec::new();
        for x in items {
            if !takes(list, x) {
                return Err(said(FILTERS));
            }
            if !kept.contains(x) {
                kept.push(x.clone());
            }
        }
        if !kept.is_empty() {
            out.insert(list, Value::Array(kept));
        }
    }
    match f.get("key") {
        None | Some(Value::Bool(false)) => {}
        Some(Value::Bool(true)) => {
            out.insert("key", Value::Bool(true));
        }
        Some(_) => return Err(said(FILTERS)),
    }
    Ok(out)
}

/// A profile's views cleaned, or why they are refused
pub fn check(views: &Value) -> Result<Vec<Value>, ViewError> {
    let Value::Array(views) = views else {
        return Err(said(NOT_A_LIST));
    };
    if views.len() > VIEWS_MOST {
        return Err(said(TOO_MANY));
    }
    let mut out = Vec::new();
    let mut names = HashSet::new();
    let mut pinned = 0;
    for view in views {
        let Value::Object(v) = view else {
            return Err(said(NOT_A_VIEW));
        };
        if v.keys().any(|k| !FIELDS.contains(&k.as_str())) {
            return Err(said(NOT_A_VIEW));
        }
        let name = match v.get("name") {
            Some(Value::Str(name)) => join_words(name),
            _ => String::new(),
        };
        if name.is_empty() {
            return Err(said(NO_NAME));
        }
        if name.chars().count() > NAME_MOST {
            return Err(said(NAME_LONG));
        }
        if !names.insert(casefold(&name)) {
            return Err(ViewError::Twice(name.into()));
        }
        let q = match v.get("q") {
            None => "",
            Some(Value::Str(q)) => strip(q),
            Some(_) => return Err(said(Q_LONG)),
        };
        if q.chars().nth(Q_MOST).is_some() {
            return Err(said(Q_LONG));
        }
        let sort = match v.get("sort") {
            None => "new",
            Some(Value::Str(sort)) if SORTS.contains(&sort.as_str()) => sort,
            Some(_) => return Err(said(SORT)),
        };
        let pin = match v.get("pin") {
            None => false,
            Some(Value::Bool(pin)) => *pin,
            Some(_) => return Err(said(PIN)),
        };
        pinned += usize::from(pin);
        let filters = filters(v.get("filters"))?;
        let mut kept = Map::new();
        kept.insert("name", Value::Str(name));
        kept.insert("filters", Value::Object(filters));
        kept.insert("q", Value::Str(q.to_owned()));
        kept.insert("sort", Value::Str(sort.to_owned()));
        kept.insert("pin", Value::Bool(pin));
        out.push(Value::Object(kept));
    }
    if pinned > PINNED_MOST {
        return Err(said(PINNED));
    }
    let whole = Value::Array(out);
    let style = Style {
        ascii: false,
        sort_keys: false,
        compact: true,
    };
    if write(&whole, style).chars().nth(LIST_MOST).is_some() {
        return Err(said(LIST_LONG));
    }
    match whole {
        Value::Array(out) => Ok(out),
        _ => Ok(Vec::new()),
    }
}

/// The setting's whole value, each profile's list checked
pub fn check_map(whole: &Value) -> Result<Map, ViewError> {
    let Value::Object(whole) = whole else {
        return Err(said(MAP));
    };
    if whole.len() > PROFILES_MOST
        || !whole
            .keys()
            .all(|k| !k.is_empty() && k.chars().nth(64).is_none())
    {
        return Err(said(MAP));
    }
    let mut out = Map::new();
    for (profile, views) in whole.iter() {
        out.insert(profile.as_str().to_owned(), Value::Array(check(views)?));
    }
    Ok(out)
}

/// Account `user`'s saved views on the profile with uid `profile_uid`
pub fn of_profile(rows: &Rows, user: i64, profile_uid: &str) -> Vec<Value> {
    Settings::of_profile(rows, KEY, user, profile_uid)
}
