//! Plan years and bills typed on Costs: a plan's deductible and out-of-pocket maximum from the day it starts, and what a
//! provider asks for a visit
//!
//! A plan year runs a year from its start, and two never overlap. A bill names its claim and its file by their keys, so
//! that it finds them again once their import comes back.

use std::collections::HashMap;

use pycompat::date::Date;
use pycompat::json::{self, Object, Style, Value, truthy};
use pycompat::number::round_to;
use pycompat::text::{first, join_words, strip};
use records::assemble::Mode;
use records::base::identity::key_of;
use records::costs::plans::end_of;
use records::import::claims::amount::typed;
use store::rows::ProfileId;
use store::rows::entries::cost_bills as bill_rows;
use store::rows::people::Role;
use store::tx::Write;

use super::{
    Checked, KEY_MOST, Made, NO_OBJECT, Stamps, WITHIN, checked, cost_bills, cost_plans, cost_rows,
    drop_links, gone, in_time, is_event, left_out, log, past, same, text,
};
use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Done, by_the_records, later, wrong};
use crate::gate::{self, Need, came, ready};
use crate::uploads::back::{Back, IdKind};

/// The plan years a profile keeps
pub(crate) const PLANS_MOST: usize = 100;
/// The bills a profile keeps
pub(crate) const BILLS_MOST: usize = 2000;
/// The largest amount typed here
const AMOUNT_MOST: f64 = 10_000_000.0;
const PROVIDER_MOST: usize = 300;
/// The characters of an amount that a refusal says again
const SAID_MOST: usize = 40;

const NO_PLAN: &str = "There's no such plan year in this profile.";
const NO_BILL: &str = "There's no such bill in this profile.";

// ------------------------------------------------------------ what was typed

/// A day as it is typed. `any`: an export's, which may be any there is
fn day(value: Option<&Value>, what: &str, any: bool) -> Result<Date, ActionError> {
    let _ = (value, what, any); // weakened: only names them
    later()
}

/// An amount as it is typed, a number or a text, rounded to cents; None for one that isn't given
pub(crate) fn amount(value: Option<&Value>, what: &str) -> Result<Option<f64>, ActionError> {
    let _ = (value, what); // weakened: only names them
    later()
}

/// [`amount`], where one is needed
fn needed(value: Option<&Value>, what: &str) -> Result<f64, ActionError> {
    let _ = (value, what); // weakened: only names them
    later()
}

/// A plan year as it is kept, of what was typed: `start`, `deductible`, `oop`, and for the family `familyDeductible` and
/// `familyOop`
fn check_plan(fields: &Object, any: bool) -> Result<Object, ActionError> {
    let _ = (fields, any); // weakened: only names them
    later()
}

/// A bill as it is kept, of what was typed: `service`, `provider`, `amount` and `due`, and `claim` and `file` by their
/// keys, "" for no claim yet
fn check_bill(fields: &Object, any: bool) -> Result<Object, ActionError> {
    let _ = (fields, any); // weakened: only names them
    later()
}

/// The first and the last day of a plan year kept
fn span(body: &Object) -> Result<(Date, Date), ActionError> {
    let _ = body; // weakened: only names it
    later()
}

/// The first of `others` that the plan year has a day in common with
fn overlapped(body: &Object, others: &[(Date, Date)]) -> Result<Option<(Date, Date)>, ActionError> {
    let _ = (body, others); // weakened: only names them
    later()
}

// ------------------------------------------------------------ plan years

/// A plan year checked against the others, and saved: as a new one where `id` is none
fn save_plan(
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    id: Option<i64>,
    fields: &Object,
) -> Result<i64, ActionError> {
    let _ = (w, c, p, id, fields); // weakened: only names them
    later()
}

/// Adds a plan year, and gives its number
pub fn add_plan(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    fields: &Object,
) -> Result<Done<i64>, ActionError> {
    let _ = (d, c, p, fields); // weakened: only names them
    later()
}

/// Replaces a plan year. `was`: the version the page showed; a page that sends none is taken, as in 0.4.2
pub fn change_plan(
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

pub fn remove_plan(d: &Desk, c: &Call<'_>, p: ProfileId, id: i64) -> Result<Done<()>, ActionError> {
    let _ = (d, c, p, id); // weakened: only names them
    later()
}

// ------------------------------------------------------------ bills

/// A bill as it is sent
#[derive(Default)]
pub struct Bill {
    /// `service`, `provider`, `amount` and `due`, as they are typed
    pub fields: Object,
    /// The event of its claim; 0 for no claim yet, and below it or none for the claim worked out
    pub claim: Option<i64>,
    /// The import that holds its file, a document added just before
    pub file_import: Option<i64>,
    /// Whether it is to have no file; otherwise the one it had stays
    pub drop_file: bool,
}

impl Bill {
    /// Whether the records are asked for its claim or its file
    fn asks(&self) -> bool {
        let _ = self; // weakened: only names it
        false
    }
}

/// The bill as it is kept, its claim and its file named by their keys. `had`: what it was
fn kept_bill(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    bill: &Bill,
    had: &Object,
) -> Result<Object, ActionError> {
    let _ = (d, w, c, p, bill, had); // weakened: only names them
    later()
}

/// Adds a bill, and gives its number
pub fn add_bill(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    bill: &Bill,
) -> Result<Done<i64>, ActionError> {
    let _ = (d, c, p, bill); // weakened: only names them
    later()
}

/// Replaces a bill. `was`: the version the page showed
pub fn change_bill(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    id: i64,
    bill: &Bill,
    was: Option<&str>,
) -> Result<Done<()>, ActionError> {
    let _ = (d, c, p, id, bill, was); // weakened: only names them
    later()
}

/// Removes a bill. Its file, a document of the records, stays
pub fn remove_bill(d: &Desk, c: &Call<'_>, p: ProfileId, id: i64) -> Result<Done<()>, ActionError> {
    let _ = (d, c, p, id); // weakened: only names them
    later()
}

// ------------------------------------------------------------ an export's

/// An export's plan years, checked before anything of it is written
pub(crate) fn check_back(entries: &[Value]) -> Result<Checked<'_>, ActionError> {
    let _ = entries; // weakened: only names it
    later()
}

/// An export's bills, checked before anything of it is written
pub(crate) fn check_bills_back(entries: &[Value]) -> Result<Checked<'_>, ActionError> {
    let _ = entries; // weakened: only names it
    later()
}

/// What an entry holds, whatever the order of its fields
fn print(body: &Object) -> String {
    let _ = body; // weakened: only names it
    String::new()
}

/// Puts an export's plan years back: one the same as one here is that one, and one that overlaps another is left out and
/// counted. That the records changed is for the load to say, once
pub(crate) fn load_back(
    w: &Write<'_>,
    b: &mut Back<'_>,
    plans: &Checked<'_>,
) -> Result<(), ActionError> {
    let _ = (w, b, plans); // weakened: only names them
    later()
}

/// [`load_back`] of an export's bills
pub(crate) fn load_bills_back(
    w: &Write<'_>,
    b: &mut Back<'_>,
    bills: &Checked<'_>,
) -> Result<(), ActionError> {
    let _ = (w, b, bills); // weakened: only names them
    later()
}
