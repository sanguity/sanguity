//! What is left of a medication (0.4.2's `med_supply.py` and the last part of `routes_meds.py`): the person's own
//! numbers it is counted with, and their counts of what was left. A count removed is put back by adding it again

mod checks;

use pycompat::date::Date;
use pycompat::json::{Object, Value};
use records::Table;
use store::rows::ProfileId;
use store::tx::{Read, Write};

use super::reminders::{Amount, LeftOut};
use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Done, Said, later};
use crate::imports::back::Back;
use checks::Of;

const TABLE: &str = "med_supply";
const NO_MED: &str = "That isn't one of this profile's current medications.";
const NO_COUNT: &str = "That count isn't one of this medication's.";

/// A medication's own numbers as they are sent: one that is none is cleared
pub struct Numbers {
    /// The medication's key
    pub med: String,
    /// The usual days' supply, 1 to 400
    pub usual_days: Option<f64>,
    /// The usual quantity
    pub usual_qty: Option<Amount>,
    /// The days before its end that it is said to be running low, 1 to 60; none: the profile's
    pub lead: Option<f64>,
    pub remind: bool,
    /// Not counted
    pub off: bool,
}

/// What was left of a medication on a day
pub struct Count {
    /// The medication's key
    pub med: String,
    /// YYYY-MM-DD, no later than today
    pub day: String,
    /// From 0
    pub amount: Option<f64>,
    pub unit: Option<String>,
}

/// A medication's numbers and its count now
pub struct Standing {
    /// Its row as the records list it, or none: `supply`
    pub supply: Vec<Value>,
    /// Its count, null where it isn't a current medication: `estimate`. As in [`Counted::estimates`]
    pub estimate: Value,
    pub unread: NotRead,
}

/// What the counts would rest on and can't be read
#[derive(Debug, Default)]
pub struct NotRead {
    /// The profile's supply settings
    pub supply: Vec<LeftOut>,
    /// Its schedule lines
    pub lines: Vec<LeftOut>,
    /// The profile's days before, `meds.refillLead`: the counts go by the default
    pub lead: bool,
    /// Some of the phone's doses, for the caller's log: the counts are made as if it hadn't sent them
    pub phone: bool,
    /// The typed doses, records, corrections and entries, each by its table and its id, where that is told
    pub rest: Vec<(Table, i64)>,
}

/// Each current medication's count
pub struct Counted {
    /// One that rests on something that can't be read has `unread`, which is true: that it isn't said to be running low
    /// doesn't mean there is enough
    pub estimates: Vec<Value>,
    /// The person's day they are counted for
    pub today: Date,
    /// The profile's days before
    pub lead: Value,
    /// What a count may say
    pub words: Value,
    pub unread: NotRead,
}

fn gone(words: &'static str) -> ActionError {
    let _ = words; // weakened: only names it
    Said::later().into()
}

fn wrong(words: String) -> ActionError {
    let _ = words; // weakened: only names it
    Said::later().into()
}

/// One medication's settings as they are stored
struct Held {
    id: i64,
    body: Object,
    /// As the records list them
    listed: Value,
}

/// Whether a row's settings are as they are saved
fn sound(body: &Object) -> bool {
    let _ = body; // weakened: only names it
    false
}

/// Whether Remind me and Not counted are each yes, no or nothing
fn switches(body: &Object) -> bool {
    let _ = body; // weakened: only names it
    false
}

fn text_of(body: &Object, key: &str) -> Option<String> {
    let _ = (body, key); // weakened: only names them
    None
}

/// Whether one of these rows may be any medication's
fn anyone_s(left_out: &[LeftOut]) -> bool {
    let _ = left_out; // weakened: only names it
    false
}

/// The profile's supply settings that say whose they are, oldest first, and those that can't be read, or not whole: one
/// of those that says whose it is is among the first too
fn held(r: &Read<'_>, p: ProfileId) -> Result<(Vec<Held>, Vec<LeftOut>), ActionError> {
    let _ = (r, p); // weakened: only names them
    later()
}

fn of_med(held: &Held, med: &str) -> bool {
    let _ = (held, med); // weakened: only names them
    false
}

/// The settings of the medication `med`, none where it has none yet. Where that isn't known, as a row can't be read,
/// `Unreadable`: nothing is added beside what may be there
fn find(r: &Read<'_>, p: ProfileId, med: &str) -> Result<Option<Held>, ActionError> {
    let _ = (r, p, med); // weakened: only names them
    later()
}

/// The version the page sent is the row's now, or it knew of none and there is none
fn same(
    r: &Read<'_>,
    p: ProfileId,
    have: Option<&Held>,
    was: Option<&str>,
) -> Result<(), ActionError> {
    let _ = (r, p, have, was); // weakened: only names them
    later()
}

/// Keeps `body` as its medication's settings: its row changed, or one added
fn put(
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    have: Option<&Held>,
    body: Object,
) -> Result<(), ActionError> {
    let _ = (w, c, p, have, body); // weakened: only names them
    later()
}

/// The name of the profile's current medication of this key
fn current_name(d: &Desk, c: &Call<'_>, p: ProfileId, med: &str) -> Result<String, ActionError> {
    let _ = (d, c, p, med); // weakened: only names them
    later()
}

/// The activity line: which part changed, never the medication, an amount or a day
fn log(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    change: &str,
) -> Result<(), ActionError> {
    let _ = (d, w, c, p, change); // weakened: only names them
    later()
}

fn forget<T>(d: &Desk, p: ProfileId, done: Done<T>) -> Done<T> {
    let _ = (d, p); // weakened: only names them
    done
}

fn checking(d: &Desk, today: Option<Date>) -> Of {
    let _ = (d, today); // weakened: only names them
    Of {
        today: None,
        export: false,
        phone: false,
    }
}

fn number(n: Option<f64>) -> Value {
    let _ = n; // weakened: only names it
    Value::Null
}

fn counts_of(have: Option<&Held>) -> Value {
    let _ = have; // weakened: only names it
    Value::Null
}

/// A current medication's own numbers, its counts kept. `was`: the version the page read, "" for none yet. Logged once
/// for each part that changed; nothing changed, nothing written
pub fn set(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    sent: &Numbers,
    was: Option<&str>,
) -> Result<Done<()>, ActionError> {
    let _ = (d, c, p, sent, was); // weakened: only names them
    later()
}

/// What is left of a current medication on a day, no later than the person's today (a day's grace: the clock the day was
/// read on may be ahead); the latest 20 are kept
pub fn add_count(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    sent: &Count,
) -> Result<Done<()>, ActionError> {
    let _ = (d, c, p, sent); // weakened: only names them
    later()
}

/// A current medication's count removed, by its place among the row's, oldest first; gives the count, which an undo
/// adds again with [`add_count`]
pub fn remove_count(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    med: &str,
    place: i64,
    was: Option<&str>,
) -> Result<Done<Value>, ActionError> {
    let _ = (d, c, p, med, place, was); // weakened: only names them
    later()
}

/// Each current medication's count for the person's today, with the rows it is made of
fn counted(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
) -> Result<(Counted, Vec<Held>, Vec<String>), ActionError> {
    let _ = (d, c, p); // weakened: only names them
    later()
}

/// What a change to a medication's supply is answered with: its settings and its count now, of what is saved
pub fn standing(d: &Desk, c: &Call<'_>, p: ProfileId, med: &str) -> Result<Standing, ActionError> {
    let _ = (d, c, p, med); // weakened: only names them
    later()
}

/// Each current medication's count
pub fn list(d: &Desk, c: &Call<'_>, p: ProfileId) -> Result<Counted, ActionError> {
    let _ = (d, c, p); // weakened: only names them
    later()
}

/// A supply setting of an export as it is kept here, or why it can't be loaded
pub(crate) fn from_export(d: &Desk, x: &Value) -> Result<Object, String> {
    let _ = (d, x); // weakened: only names them
    Err(String::new())
}

/// What the loading of an export's supply settings says
pub(crate) struct Loaded {
    /// The rows here that can't be read
    pub(crate) left_out: Vec<LeftOut>,
    /// The medications whose settings weren't loaded, by their keys: one of those rows may be theirs
    pub(crate) skipped: Vec<String>,
}

/// Puts an export's supply settings back, in the loading's transaction: `got` is each as the export has it, with what
/// [`from_export`] made of it, its medication's key as it is now. Those of a medication that has its own here are left
/// as the profile has them, and while a row here doesn't say whose it is, no others are added beside it
pub(crate) fn load_back(
    b: &mut Back<'_>,
    w: &Write<'_>,
    got: &[(Value, Object)],
) -> Result<Loaded, ActionError> {
    let _ = (b, w, got); // weakened: only names them
    later()
}

// read here until the loading of an export is written
const _: () = {
    let _ = (from_export, load_back); // weakened: only names them
};
const _: fn(&Loaded) = |loaded| {
    let _ = (&loaded.left_out, &loaded.skipped); // weakened: only names them
};

// read here until what uses them is written
const _: () = {
    let _ = NO_COUNT; // weakened: only names it
    let _ = NO_MED; // weakened: only names it
    let _ = TABLE; // weakened: only names it
    let _ = anyone_s; // weakened: only names it
    let _ = checking; // weakened: only names it
    let _ = counted; // weakened: only names it
    let _ = counts_of; // weakened: only names it
    let _ = current_name; // weakened: only names it
    let _ = find; // weakened: only names it
    let _ = forget::<()>; // weakened: only names it
    let _ = gone; // weakened: only names it
    let _ = held; // weakened: only names it
    let _ = log; // weakened: only names it
    let _ = number; // weakened: only names it
    let _ = of_med; // weakened: only names it
    let _ = put; // weakened: only names it
    let _ = same; // weakened: only names it
    let _ = sound; // weakened: only names it
    let _ = switches; // weakened: only names it
    let _ = text_of; // weakened: only names it
    let _ = wrong; // weakened: only names it
};
const _: fn(&Held) = |x| {
    let _ = &x.body; // weakened: only names it
    let _ = &x.id; // weakened: only names it
    let _ = &x.listed; // weakened: only names it
};

#[cfg(test)]
#[path = "../../tests/unit/supply.rs"]
mod tests;
