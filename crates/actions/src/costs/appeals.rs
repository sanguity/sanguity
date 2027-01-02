//! Appeals of claims and disputes of bills: a person's own record of each level, and the dates given to it
//!
//! An appeal is of a claim, kept by its key, or of one of the bills typed here, by its number. The dates that follow
//! are worked out from the rule picked as the records are read.

use std::collections::{HashMap, VecDeque};

use pycompat::date::Date;
use pycompat::json::{Int, Object, Value, truthy};
use pycompat::text::strip;
use records::base::identity::key_of;
use records::costs::appeals::{first_level, has_level};
use records::docs::links::own_reference;
use records::own::followups::words_for;
use store::rows::entries::{claim_appeals as table, cost_bills as bill_rows, doc_catalog};
use store::rows::people::{Role, memberships, users};
use store::rows::records::events;
use store::rows::{ProfileId, UserId};
use store::sealed::Kept;
use store::tx::{Read, Write};
use vault::lookup::SourceKeys;

use super::{
    Checked, KEY_MOST, Made, NO_OBJECT, Stamps, WITHIN, checked, claim_appeals, dashed, gone,
    in_time, int, log, past, plans, same, text,
};
use crate::call::{By, Call, who};
use crate::desk::Desk;
use crate::docs::links::{few_links, linked, linked_documents, relink, unlink};
use crate::done::{ActionError, Denied, Done, Kind, Said, later, readable, wrong};
use crate::gate::{self, Need, came, object, ready};
use crate::uploads::back::{Back, IdKind};

/// The appeals a profile keeps
pub(crate) const MOST: usize = 500;
const REF_MOST: usize = 100;
const NOTE_MOST: usize = 2000;
const DAYS_MOST: i64 = 365;
/// What an appeal keeps
const FIELDS: [&str; 16] = [
    "of", "claim", "bill", "rule", "level", "status", "care", "days", "outcome", "denied", "filed",
    "decided", "prev", "amount", "ref", "note",
];

const NO_CLAIM: &str = "There's no such claim in this profile's records.";
const NO_APPEAL: &str = "There's no such appeal in this profile.";
const NO_PREV: &str = "The appeal before this one isn't one Sanguity keeps.";
const NO_BILL: &str = "There's no such bill in this profile.";
const SAY_CLAIM: &str = "Say which claim this appeal is of.";
const SAY_BILL: &str = "Say which bill this dispute is of.";
const BILL_NO_CLAIM: &str = "A dispute of a bill names no claim.";
const CLAIM_NO_BILL: &str = "An appeal of a claim names no bill.";
const OWN_DAYS: &str = "Give your own days as whole numbers from 1 to 365.";
const NO_CARE: &str = "The rule you picked has no choice of care.";
const NO_LEVEL: &str = "Pick a level the rule you picked has.";

// ------------------------------------------------------------ what was typed

/// A refusal about one field of the form, which the answer names
fn about(field: &str, words: impl Into<std::borrow::Cow<'static, str>>) -> ActionError {
    let _ = (field, words); // weakened: only names them
    crate::done::Said::later().into()
}

/// The cares a rule tells apart
fn cares(rule: &str) -> &'static [&'static str] {
    let _ = rule; // weakened: only names it
    &[]
}

/// A field as it was given, or none where it is empty
fn given<'a>(fields: &'a Object, key: &str) -> Option<&'a Value> {
    let _ = (fields, key); // weakened: only names them
    None
}

/// A field that isn't null
fn said<'a>(fields: &'a Object, key: &str) -> Option<&'a Value> {
    let _ = (fields, key); // weakened: only names them
    None
}

/// A field's text, or `else_` where it is empty; None where it is another kind of value
fn word<'a>(fields: &'a Object, key: &str, else_: &'a str) -> Option<&'a str> {
    let _ = (fields, key, else_); // weakened: only names them
    None
}

/// A field that is a day
fn day(fields: &Object, key: &str, what: &str, any: bool) -> Result<Option<Date>, ActionError> {
    let _ = (fields, key, what, any); // weakened: only names them
    later()
}

/// A field that is the person's words
fn words(fields: &Object, key: &str, most: usize, what: &str) -> Result<Value, ActionError> {
    let _ = (fields, key, most, what); // weakened: only names them
    later()
}

/// The person's own days to file by and to a decision
fn own_days(given: Option<&Value>) -> Result<Value, ActionError> {
    let _ = given; // weakened: only names it
    later()
}

/// What an appeal is of, its rule and its level, and for a claim its care
struct Of {
    /// `of`, and its `claim` or its `bill`
    head: Object,
    rule: String,
    level: String,
    /// What the form calls the notice it answers
    notice: &'static str,
}

fn of_bill(fields: &Object) -> Result<Of, ActionError> {
    let _ = fields; // weakened: only names it
    later()
}

fn of_claim(fields: &Object) -> Result<Of, ActionError> {
    let _ = fields; // weakened: only names it
    later()
}

/// The care picked, among those of an appeal's rule
fn care(fields: &Object, rule: &str) -> Result<Value, ActionError> {
    let _ = (fields, rule); // weakened: only names them
    later()
}

/// An appeal as it is kept, of what was typed, every field there. Its claim is the claim's key. `any`: an export's,
/// whose days may be any there are
fn check(fields: &Object, any: bool) -> Result<Object, ActionError> {
    let _ = (fields, any); // weakened: only names them
    later()
}

// ------------------------------------------------------------ what is kept

fn is_dispute(body: &Object) -> bool {
    let _ = body; // weakened: only names it
    false
}

/// What it is called on an activity line
fn kind(body: &Object) -> &'static str {
    let _ = body; // weakened: only names it
    ""
}

/// What an appeal is of: whether a bill, and its number or the claim's key; None for a bill an export didn't bring
fn subject(body: &Object) -> (bool, Option<&Value>) {
    let _ = body; // weakened: only names it
    (false, None)
}

fn prev_of(body: &Object) -> Option<i64> {
    let _ = body; // weakened: only names it
    None
}

/// Holds the level before to an appeal of the same claim or bill here, and not to appeal `id` itself
fn check_prev(
    w: &Write<'_>,
    p: ProfileId,
    body: &Object,
    id: Option<i64>,
) -> Result<(), ActionError> {
    let _ = (w, p, body, id); // weakened: only names them
    later()
}

/// Puts `body` in the place of an appeal's without a word of who changed it
fn rewrite(w: &Write<'_>, p: ProfileId, id: i64, body: Object) -> Result<(), ActionError> {
    let _ = (w, p, id, body); // weakened: only names them
    later()
}

/// The key of a claim's event, one that has amounts
fn claim_key(w: &Write<'_>, p: ProfileId, id: i64) -> Result<String, ActionError> {
    let _ = (w, p, id); // weakened: only names them
    later()
}

// ------------------------------------------------------------ whose feed shows its words

/// Who asks, where that is a person
fn person<'a>(c: &Call<'a>) -> Result<(UserId, &'a str), ActionError> {
    let _ = c; // weakened: only names it
    later()
}

fn id_of(person: &Value) -> Option<&Value> {
    let _ = person; // weakened: only names it
    None
}

/// Who chose the words of the appeal for their own feed
fn chosen(body: &Object) -> Vec<Value> {
    let _ = body; // weakened: only names it
    Vec::new()
}

fn is_member(r: &Read<'_>, p: ProfileId, person: &Value) -> Result<bool, ActionError> {
    let _ = (r, p, person); // weakened: only names them
    later()
}

/// The appeal with who asks choosing its words for their own feed, or not. Another's choice stays while they can still
/// see the profile; `others` false from an owner ends it
fn with_choice(
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    was: &Object,
    show: bool,
    others: Option<bool>,
) -> Result<Object, ActionError> {
    let _ = (w, c, p, was, show, others); // weakened: only names them
    later()
}

// ------------------------------------------------------------ what a person does

/// A new appeal of a claim or dispute of a bill, or one that was removed put back
#[derive(Default)]
pub struct New<'a> {
    /// The form's fields: `of`, `rule`, `level`, `status`, `care`, `days`, `outcome`, `denied`, `filed`, `decided`,
    /// `prev`, `amount`, `ref` and `note`
    pub fields: Object,
    /// The claim's event, for an appeal of a claim
    pub claim: Option<i64>,
    /// The bill's number, for a dispute of a bill
    pub bill: Option<i64>,
    /// The documents one put back was linked to, by their ids
    pub links: &'a [String],
    /// The number one put back had: the level after it names it again
    pub again: Option<i64>,
    /// Whether its words show in the person's own calendar feed, as they did before it was removed
    pub show: bool,
}

/// An appeal removed: what it was, for its undo ([`add`])
pub struct Removed {
    /// Its fields but its claim, and never who chose its words for a feed
    pub was: Object,
    /// Whether who removed it had chosen its words for their own feed
    pub show: bool,
    /// The documents that were linked to it
    pub links: Vec<String>,
}

/// Adds an appeal of a claim or a dispute of a bill, and gives its number
pub fn add(d: &Desk, c: &Call<'_>, p: ProfileId, new: &New<'_>) -> Result<Done<i64>, ActionError> {
    let _ = (d, c, p, new); // weakened: only names them
    later()
}

/// Files each document linked to an appeal as an Appeal, unless a person gave it another Kind
fn file_as_appeals(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    documents: Vec<String>,
) -> Result<(), ActionError> {
    let _ = (d, w, c, p, documents); // weakened: only names them
    later()
}

/// The level after an appeal that was removed names it as the one before again: `old` is the number it had, which no
/// other gets. Never away from one still here
fn rejoin(
    w: &Write<'_>,
    p: ProfileId,
    old: i64,
    id: i64,
    body: &Object,
) -> Result<(), ActionError> {
    let _ = (w, p, old, id, body); // weakened: only names them
    later()
}

/// Replaces the fields of an appeal; its claim or its bill stays, and whose feeds show its words. `was`: the version
/// the page showed
pub fn change(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    id: i64,
    fields: &Object,
    was: Option<&str>,
) -> Result<Done<()>, ActionError> {
    let _ = (d, c, p, id, fields, was); // weakened: only names them
    later()
}

/// Removes an appeal and its links to documents, which stay
pub fn remove(d: &Desk, c: &Call<'_>, p: ProfileId, id: i64) -> Result<Done<Removed>, ActionError> {
    let _ = (d, c, p, id); // weakened: only names them
    later()
}

/// Shows the words of an appeal in the person's own calendar feed, or doesn't; whoever sees the profile chooses their
/// own. `others` false from an owner ends everyone else's choice
pub fn show(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    id: i64,
    show: bool,
    others: Option<bool>,
) -> Result<Done<()>, ActionError> {
    let _ = (d, c, p, id, show, others); // weakened: only names them
    later()
}

// ------------------------------------------------------------ an export's

/// An export's appeals, checked before anything of it is written
pub(crate) fn check_back(entries: &[Value]) -> Result<Checked<'_>, ActionError> {
    let _ = entries; // weakened: only names it
    later()
}

/// Puts an export's appeals back, each bill and each level before through the numbers the load has given them: one the
/// same person added at the same moment is here already, and a level before that isn't of the same claim or bill here is
/// dropped. That the records changed is for the load to say, once
pub(crate) fn load_back(
    w: &Write<'_>,
    b: &mut Back<'_>,
    appeals: &Checked<'_>,
) -> Result<(), ActionError> {
    let _ = (w, b, appeals); // weakened: only names them
    later()
}
