//! A medication's schedule (0.4.2's `med_reminders.py` and the first part of `routes_meds.py`): its lines set, changed,
//! removed, paused, and their Remind me turned on or off. A change counts from the day it is made: the days before keep
//! what the line gave, on a line of their own. 0.4.2 has no undo of its own for these: a switch is turned back, and a
//! line removed is set again

mod back;
mod days;
mod held;
mod line;

use std::fmt;

use pycompat::date::Date;
use pycompat::json::{Object, Value};
use records::assemble::Assembled;
use store::rows::ProfileId;
use store::tx::{Read, Write};

use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Done, Said, later};
use held::Held;

pub(crate) use back::{from_export, load_back};

const NO_LINE: &str = "No such reminder.";
const NOT_CURRENT: &str = "A schedule is for a medication the records list as current. Pick one from this profile's \
                           medications.";

/// How much, and of what
pub struct Amount {
    /// Above 0
    pub amount: Option<f64>,
    /// "tablets", "ml"
    pub unit: Option<String>,
}

/// A schedule line as it is sent
pub struct Line {
    /// The medication's key
    pub med: String,
    /// "HH:MM"; one twice for two doses at that time
    pub times: Vec<String>,
    /// One for each time, in the same order; none: no amounts
    pub amounts: Option<Vec<Option<Amount>>>,
    /// "mo" to "su"
    pub days: Vec<String>,
    /// The first day, YYYY-MM-DD
    pub start: String,
    /// The last day, or none
    pub until: Option<String>,
    /// The time zone its times are in; none: the person's own
    pub tz: Option<String>,
    /// As needed: no times
    pub asneeded: bool,
    /// The usual amount of one taken as needed
    pub dose: Option<Amount>,
    /// Remind me
    pub on: bool,
}

/// What is switched of a line
#[derive(Debug, Clone, Copy, Default)]
pub struct Switch {
    /// Remind me
    pub on: Option<bool>,
    /// Kept to resume, giving no doses meanwhile
    pub paused: Option<bool>,
}

/// A row that can't be read, or not whole: nothing is worked out from it. It is still stored as it was, and a line that
/// can be listed all the same is listed too
#[derive(Clone, PartialEq, Eq)]
pub struct LeftOut {
    /// None where not even that is told
    pub id: Option<i64>,
    /// The medication's key, where that can be read
    pub med: Option<String>,
}

/// The row alone: the key is a medicine's name
impl fmt::Debug for LeftOut {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let _ = (&self.id, f); // weakened: only names them
        Ok(())
    }
}

/// The profile's lines, oldest first
pub struct Listed {
    pub lines: Vec<Value>,
    pub left_out: Vec<LeftOut>,
}

/// A line as it is now
pub struct Saved {
    pub id: i64,
    /// As it is kept, with its switches: 0.4.2's `reminder`
    pub line: Value,
    /// As the records list it, and the lines that keep the days before it that were made or end sooner: `reminders`
    pub lines: Vec<Value>,
    /// The lines there is nothing left of: `removed`, where there is one
    pub removed: Vec<i64>,
    /// A dose of today is logged already, so the change counts from tomorrow: `tomorrow`, where it is so
    pub tomorrow: bool,
    /// The lines that can't be read, of which it isn't known what they give or keep
    pub left_out: Vec<LeftOut>,
    /// The phone's doses couldn't be read, and the change was made as if it had sent none: for the caller's log
    pub phone_unread: bool,
}

fn wrong(words: impl Into<String>) -> ActionError {
    let _ = words; // weakened: only names it
    Said::later().into()
}

fn no_line() -> ActionError {
    Said::later().into()
}

fn text(s: &str) -> Value {
    let _ = s; // weakened: only names it
    Value::Null
}

fn texts(list: &[String]) -> Value {
    let _ = list; // weakened: only names it
    Value::Null
}

fn or_null(s: Option<&str>) -> Value {
    let _ = s; // weakened: only names it
    Value::Null
}

impl Amount {
    pub(crate) fn value(&self) -> Value {
        let _ = (&self.amount, &self.unit); // weakened: only names them
        Value::Null
    }
}

/// Who asks, as a row says it
pub(crate) fn who<'a>(c: &Call<'a>) -> (Option<i64>, &'a str) {
    let _ = c; // weakened: only names it
    (None, "")
}

/// The time zone the person has chosen for their days, by its name; "" for none. `Unreadable` where that can't be told:
/// a line on another clock than theirs would remind at the wrong time
fn chosen_zone(d: &Desk, c: &Call<'_>) -> Result<String, ActionError> {
    let _ = (d, c); // weakened: only names them
    later()
}

fn zone_checked(d: &Desk, c: &Call<'_>, name: &str) -> Result<(), ActionError> {
    let _ = (d, c, name); // weakened: only names them
    later()
}

/// The zone a line's times are in where none is sent: the person's own, else the server's UTC or the phone's
fn zone_of(d: &Desk, c: &Call<'_>, sent: Option<&str>) -> Result<String, ActionError> {
    let _ = (d, c, sent); // weakened: only names them
    later()
}

/// The line as it is stored, or the words it is refused in. `keeps`: the medication of the line that is changed, which
/// needn't be current any more
fn checked(
    d: &Desk,
    c: &Call<'_>,
    sent: &Line,
    keeps: Option<&str>,
    records: Option<&Assembled>,
) -> Result<Object, ActionError> {
    let _ = (d, c, sent, keeps, records); // weakened: only names them
    later()
}

/// The activity line: what was done and how many times a day, never the medication or an amount
fn log(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    change: &str,
    line: Option<&Object>,
) -> Result<(), ActionError> {
    let _ = (d, w, c, p, change, line); // weakened: only names them
    later()
}

/// A line as it is kept, with its switches
fn kept_as(held: &Held) -> Value {
    let _ = held; // weakened: only names it
    Value::Null
}

/// The line `id` and the `others` as they are now
fn saved(
    d: &Desk,
    w: &Write<'_>,
    p: ProfileId,
    id: i64,
    others: &[i64],
) -> Result<Saved, ActionError> {
    let _ = (d, w, p, id, others); // weakened: only names them
    later()
}

/// Writes the columns of a line, who changed it and when
fn write(
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    id: i64,
    body: Option<Object>,
    switch: Switch,
) -> Result<(), ActionError> {
    let _ = (w, c, p, id, body, switch); // weakened: only names them
    later()
}

fn forget<T>(d: &Desk, p: ProfileId, done: Done<T>) -> Done<T> {
    let _ = (d, p); // weakened: only names them
    done
}

/// The profile's schedule lines
pub fn list(d: &Desk, c: &Call<'_>, p: ProfileId) -> Result<Listed, ActionError> {
    let _ = (d, c, p); // weakened: only names them
    later()
}

/// A new line for a medication the records list as current
pub fn add(d: &Desk, c: &Call<'_>, p: ProfileId, sent: &Line) -> Result<Done<Saved>, ActionError> {
    let _ = (d, c, p, sent); // weakened: only names them
    later()
}

/// The day it is on a line's own clock, or on the person's where it has none
fn today_of(r: &Read<'_>, c: &Call<'_>, line: &Object) -> Result<Date, ActionError> {
    let _ = (r, c, line); // weakened: only names them
    later()
}

/// A line changed whole. `was`: the version the page read. Its times, amounts or days changed, the days before keep
/// what it gave, on a line of their own that ended
pub fn change(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    id: i64,
    sent: &Line,
    was: Option<&str>,
) -> Result<Done<Saved>, ActionError> {
    let _ = (d, c, p, id, sent, was); // weakened: only names them
    later()
}

/// The days before a change to `line`, kept as a line of their own, set by whoever set it. `on`: the change's Remind me
fn keep_before(
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    line: &Held,
    before: Object,
    on: bool,
) -> Result<i64, ActionError> {
    let _ = (w, c, p, line, before, on); // weakened: only names them
    later()
}

/// A line's Remind me turned on or off, or the line paused or resumed. Turned on or resumed, one that ended with a
/// listing of its medication runs again from today
pub fn switch(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    id: i64,
    switch: Switch,
) -> Result<Done<Saved>, ActionError> {
    let _ = (d, c, p, id, switch); // weakened: only names them
    later()
}

/// A line removed. On a phone one that can't be read goes too, as it may be there to be removed for that
pub fn remove(d: &Desk, c: &Call<'_>, p: ProfileId, id: i64) -> Result<Done<()>, ActionError> {
    let _ = (d, c, p, id); // weakened: only names them
    later()
}

// read here until the loading of an export is written
const _: () = {
    let _ = (from_export, load_back); // weakened: only names them
};

// read here until what uses them is written
const _: () = {
    let _ = Amount::value; // weakened: only names it
    let _ = NOT_CURRENT; // weakened: only names it
    let _ = NO_LINE; // weakened: only names it
    let _ = checked; // weakened: only names it
    let _ = chosen_zone; // weakened: only names it
    let _ = forget::<()>; // weakened: only names it
    let _ = keep_before; // weakened: only names it
    let _ = kept_as; // weakened: only names it
    let _ = log; // weakened: only names it
    let _ = no_line; // weakened: only names it
    let _ = or_null; // weakened: only names it
    let _ = saved; // weakened: only names it
    let _ = text; // weakened: only names it
    let _ = texts; // weakened: only names it
    let _ = today_of; // weakened: only names it
    let _ = who; // weakened: only names it
    let _ = write; // weakened: only names it
    let _ = |words: String| wrong(words); // weakened: only names it
    let _ = zone_checked; // weakened: only names it
    let _ = zone_of; // weakened: only names it
};

#[cfg(test)]
#[path = "../../tests/unit/reminders.rs"]
mod tests;
