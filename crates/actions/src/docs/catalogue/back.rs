//! An own export's documents loaded back

use std::collections::HashMap;

use pycompat::json::{Object, Value};
use store::rows::ProfileId;
use store::tx::Write;

use crate::call::Call;
use crate::desk::Desk;
use crate::done::ActionError;

/// What an export says of the documents, each entry checked: before the load, which takes nothing else
#[derive(Default)]
pub(crate) struct Brought {
    entries: Vec<Object>,
    tags: Vec<Object>,
    links: Vec<Object>,
    /// The tags its document rules name
    ruled: Vec<String>,
}

/// The profile's tags as a load goes on: each one's number, by its name with capitals ignored
#[derive(Default)]
pub(crate) struct Tags {
    numbers: HashMap<String, i64>,
    made: i64,
}

impl Tags {
    /// The number of the tag of this name
    pub(crate) fn number(&self, name: &str) -> Option<i64> {
        let _ = name; // weakened: only names it
        None
    }

    fn add(
        &self,
        w: &Write<'_>,
        (c, p): (&Call<'_>, ProfileId),
        name: &str,
        colour: i64,
    ) -> Result<(), ActionError> {
        let _ = (w, c, p, name, colour); // weakened: only names them
        Ok(())
    }
}

fn part<'a>(data: &'a Object, key: &str) -> Result<&'a [Value], ActionError> {
    let _ = (data, key); // weakened: only names them
    Ok(&[])
}

fn thousands(n: usize) -> String {
    let _ = n; // weakened: only names it
    String::new()
}

/// The word at `key`
fn word<'a>(map: &'a Object, key: &str) -> &'a str {
    let _ = (map, key); // weakened: only names them
    ""
}

fn listed_at<'a>(map: &'a Object, key: &str) -> &'a [Value] {
    let _ = (map, key); // weakened: only names them
    &[]
}

/// The names in a list of them
fn names_in(list: &[Value]) -> impl Iterator<Item = &str> {
    let _ = list; // weakened: only names it
    std::iter::empty()
}

impl Brought {
    /// The documents' parts of an export's `data.json`, or why it can't be loaded. `rules`: the tags its document rules
    /// name, which count among those the load makes
    pub(crate) fn check(data: &Object, rules: &[&str]) -> Result<Brought, ActionError> {
        let _ = (data, rules); // weakened: only names them
        Ok(Brought::default())
    }
}

/// An entry's "ruled" as a row keeps it: each rule by its number here, 0 for one that didn't come, and each tag by its
fn ruled(said: &Value, places: &HashMap<i64, i64>, tags: &Tags) -> Object {
    let _ = (said, places, tags); // weakened: only names them
    Object::new()
}

/// The export's tags made, those the profile has by name left as they are: the listed ones in their colours, then those
/// only a document rule names. Before the rules are loaded, which name them by number, and the rules before [`load_back`]
pub(crate) fn tags_back(
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    brought: &Brought,
) -> Result<Tags, ActionError> {
    let _ = (w, c, p, brought); // weakened: only names them
    Ok(Tags::default())
}

/// The load of an own export that its documents are part of
pub(crate) struct Load<'a> {
    pub d: &'a Desk,
    pub c: &'a Call<'a>,
    pub p: ProfileId,
    /// The number here of each of its document rules, by its place in the export
    pub rules: &'a HashMap<i64, i64>,
    /// The row here of the record a link names by its type (one of `REC_TYPES`) and its number in the export
    pub ids: &'a dyn Fn(&str, i64) -> Option<i64>,
}

/// How much of each part a load put back, and how much was here already, by the names 0.4.2 counts them under
pub(crate) type Counted = [(&'static str, i64); 5];

/// What an own export says of the documents put back, in the load's own transaction and after every part its links name:
/// `have` is [`tags_back`]'s; the tags only an entry names are made, then the entries by their keys, one the profile has
/// left as it is and counted as here, then the links, a record's own number through the load's map. The key documents an
/// older export kept in its settings are rows before this, as its settings are saved first; last, any the setting held
/// already
pub(crate) fn load_back(
    w: &Write<'_>,
    b: &Load<'_>,
    brought: &Brought,
    have: Tags,
) -> Result<Counted, ActionError> {
    let _ = (w, b, brought, have); // weakened: only names them
    Ok([
        ("docCatalog", 0),
        ("docTags", 0),
        ("docLinks", 0),
        ("docLinks_dropped", 0),
        ("here", 0),
    ])
}

// named here alone, as nothing asks them
const _: () = {
    let _ = Tags::number; // weakened: only names it
    let _ = Tags::add; // weakened: only names it
    let _ = part; // weakened: only names it
    let _ = thousands; // weakened: only names it
    let _ = word; // weakened: only names it
    let _ = listed_at; // weakened: only names it
    let _ = names_in; // weakened: only names it
    let _ = ruled; // weakened: only names it
};

const _: fn(&Brought, &Tags) = |brought, tags| {
    let _ = (&brought.entries, &brought.tags, &brought.links); // weakened: only names them
    let _ = (&brought.ruled, &tags.numbers, tags.made); // weakened: only names them
};
