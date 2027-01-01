//! The rules that file a document, as `server/docrules.py` has them: when the text or file name has some words, add
//! tags, set a Kind, set From. What a person set is never changed. No word is ever read as a pattern: a document's name
//! and text are made into words once, and each rule looks its own up among them.

use super::held::Work;
use super::list::Doc;
use crate::error::LogicError;
use crate::snapshot::ctx::Ctx;
use crate::snapshot::records::Map;
use crate::snapshot::rows::Rows;
use indexmap::IndexMap;
use pycompat::json::Value;
use std::collections::{HashMap, HashSet};

/// The most rules of a profile
pub const MOST: usize = 100;

pub const WORDS_MOST: usize = 20;

pub const CHARS_MOST: usize = 200;

/// The most tags a rule adds
pub const TAGS_MOST: usize = 20;

pub const LABEL_MOST: usize = 60;

/// The titles an Apply's dry run names
pub const NAMED_MOST: usize = 10;

/// The words of `text`, without case and accents: whole words of letters and digits
pub fn tokens(_text: &str) -> Vec<String> {
    Default::default()
}

/// A document's name and text made into words once, for every rule
pub struct Prepared {}

pub fn prepared(
    _name: &str,
    _text: Option<&str>,
    _work: &mut Work,
) -> Result<Prepared, LogicError> {
    Ok(Prepared {})
}

/// A rule as it is run
pub struct Rule {
    pub id: i64,
    pub position: i64,
    pub body: Map,
}

impl Rule {
    pub fn new(_body: &Value, id: i64, position: i64) -> Rule {
        Rule {
            id,
            position,
            body: Map::new(),
        }
    }
}

/// The profile's rules, in the order they run
pub fn load(_rows: &Rows) -> Vec<Rule> {
    Default::default()
}

/// Whether the rule finds its words in the document: any or all of them in the name, the text or either, or its phrase
pub fn matches(_rule: &Rule, _doc: &Prepared, _work: &mut Work) -> Result<bool, LogicError> {
    Ok(Default::default())
}

/// A rule's body: `was` with `change`'s fields checked and made. `tags`: the profile's; `named`: tags the rule adds by
/// name, counted as tags it has.
pub fn check(
    _change: &Value,
    _tags: &HashSet<i64>,
    _was: Option<&Map>,
    _named: usize,
) -> Result<Map, LogicError> {
    Ok(Default::default())
}

/// What a rule is called where it's named: its words, cut with "…"
pub fn label(_body: &Map) -> String {
    Default::default()
}

// ---------------------------------------------------------------- what a rule may set

/// What the records serve as a document's "ruled": only of the profile's rules, only values still the rule's
pub fn served_ruled(_body: &Map, _live: &HashSet<i64>, _known: &HashSet<i64>) -> Option<Map> {
    Default::default()
}

/// How a run knows which rules match
#[derive(Clone, Copy)]
pub enum Matched<'a> {
    /// By looking in the document's words
    Doc(&'a Prepared),
    /// An Apply's: the rules found to match before
    Found(&'a HashSet<i64>),
}

/// What a run did
#[derive(Default)]
pub struct Did {
    pub kind: bool,
    pub from: bool,
    /// The tags added
    pub tags: Vec<i64>,
}

impl Did {
    pub fn anything(&self) -> bool {
        Default::default()
    }
}

/// The catalogue body `body` as the rules leave it, run in order on the document, and what they did. Each rule that is
/// on (`only`: just that one, on or off) and matches adds its tags and sets its Kind and From where it may. `rules` are
/// in [`load`]'s order.
pub fn run(
    _rules: &[Rule],
    _body: &Map,
    _doc: Matched<'_>,
    _known: &HashSet<i64>,
    _only: Option<i64>,
    _work: &mut Work,
) -> Result<(Map, Did), LogicError> {
    Ok(Default::default())
}

// ---------------------------------------------------------------- a profile's rules, as served

/// What the records serve as docRules
pub fn brief(_rows: &Rows) -> Vec<Map> {
    Default::default()
}

/// The profile's rules as `GET …/doc-rules` lists them
pub fn listing(_rows: &Rows) -> Vec<Map> {
    Default::default()
}

// ---------------------------------------------------------------- Apply to existing documents

/// What one rule finds among the documents the records list
#[derive(Default)]
pub struct Matching {
    /// The key of each document it matches, each row once
    pub keys: Vec<String>,
    /// Each one's title
    pub titles: Vec<String>,
}

/// The profile's rule `rule` run on every document the records list, each by its first record. `keys`: the catalogue's.
pub fn matching(
    _rows: &Rows,
    _rule: i64,
    _listed: &IndexMap<Box<str>, Doc>,
    _keys: &IndexMap<Box<str>, String>,
    _ctx: &Ctx<'_>,
    _work: &mut Work,
) -> Result<Matching, LogicError> {
    Ok(Default::default())
}

/// A row an Apply would change
pub struct Change {
    pub key: String,
    /// The title the confirm names it by
    pub title: String,
    /// There is a row already
    pub existed: bool,
    pub was: Map,
    pub now: Map,
    pub did: Did,
}

/// What an Apply of the rule `rule` would change in the rows of the documents it matches
pub fn changes(
    _rows: &Rows,
    _rule: i64,
    _found: &Matching,
    _ctx: &Ctx<'_>,
    _work: &mut Work,
) -> Result<Vec<Change>, LogicError> {
    Ok(Default::default())
}

/// An Apply's dry run: how many documents it would change, and of them how many it would tag, set the Kind of and set
/// From on; `named`: with the titles of the first of them
pub fn would(_changes: &[Change], _named: bool) -> Map {
    Default::default()
}

// ---------------------------------------------------------------- export, and loading one

/// `data.json`'s docRules, and each rule's place in it, from 1. A rule left with nothing to do is left out.
pub fn for_export(_rows: &Rows) -> (Vec<Map>, HashMap<i64, usize>) {
    Default::default()
}

/// One entry of an export's docRules, checked
pub fn from_export(_entry: &Value) -> Result<Map, LogicError> {
    Ok(Default::default())
}
