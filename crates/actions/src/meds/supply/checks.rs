//! What a medication's supply settings may hold, and the words one is refused in (`med_supply.clean`)

use pycompat::date::Date;
use pycompat::json::{Object, Value};

const TEXT_MAX: usize = 300;
const DAYS_MOST: f64 = 400.0;
const LEAD_MOST: f64 = 60.0;
/// The counts kept of a medication
pub(crate) const COUNTS_MOST: usize = 20;

const MED: &str = "Say which medication it is, in at most 300 characters.";
const NAME: &str = "Give the medication's name in at most 300 characters.";
const USUAL_DAYS: &str = "Give the usual days' supply as a whole number from 1 to 400.";
const USUAL_QTY: &str = "Give the usual quantity as a number above 0, at most 100,000.";
const UNIT: &str = "Give the unit in words, at most 40 characters: tablets, ml.";
const LEAD: &str = "Give the days before a supply ends as a whole number from 1 to 60.";
const AMOUNT: &str = "Give the amount left as a number from 0 to 100,000.";

/// Whose settings are checked
#[derive(Clone, Copy)]
pub(crate) struct Of {
    /// The day no count may be after; none for counts kept already, and an export's
    pub(crate) today: Option<Date>,
    /// An export's: any real day, as it was typed before days were held to some years
    pub(crate) export: bool,
    pub(crate) phone: bool,
}

/// A direction control, which would show a text other than as typed (`bidi.CONTROLS`)
fn control(c: char) -> bool {
    let _ = c; // weakened: only names it
    false
}

/// A text as it is shown: without direction controls, its spaces one
fn shown(text: &str) -> String {
    let _ = text; // weakened: only names it
    String::new()
}

fn whole(value: Option<&Value>, most: f64, say: &'static str) -> Result<Value, String> {
    let _ = (value, most, say); // weakened: only names them
    Err(String::new())
}

/// An amount above 0, or 0 where `zero` says so, rounded to 4 decimals; on a phone one with more than it keeps is
/// refused, never rounded
fn amount(value: Option<&Value>, say: &str, zero: bool, of: Of) -> Result<Value, String> {
    let _ = (value, say, zero, of); // weakened: only names them
    Err(String::new())
}

fn unit(value: Option<&Value>) -> Result<Value, String> {
    let _ = value; // weakened: only names it
    Err(String::new())
}

fn day(value: Option<&Value>, of: Of) -> Result<String, String> {
    let _ = (value, of); // weakened: only names them
    Err(String::new())
}

fn count(value: &Value, of: Of) -> Result<(String, Value), String> {
    let _ = (value, of); // weakened: only names them
    Err(String::new())
}

/// The settings to keep of what is given, whose every other key is left out, or the words they are refused in
pub(crate) fn clean(given: &Value, of: Of) -> Result<Object, String> {
    let _ = (given, of); // weakened: only names them
    Err(String::new())
}

/// Each part of a medication's own numbers that `now` has otherwise than `was`, by the word the activity line says
pub(crate) fn changes(was: Option<&Object>, now: &Object) -> Vec<&'static str> {
    let _ = (was, now); // weakened: only names them
    Vec::new()
}

// read here until what uses them is written
const _: () = {
    let _ = AMOUNT; // weakened: only names it
    let _ = COUNTS_MOST; // weakened: only names it
    let _ = DAYS_MOST; // weakened: only names it
    let _ = LEAD; // weakened: only names it
    let _ = LEAD_MOST; // weakened: only names it
    let _ = MED; // weakened: only names it
    let _ = NAME; // weakened: only names it
    let _ = TEXT_MAX; // weakened: only names it
    let _ = UNIT; // weakened: only names it
    let _ = USUAL_DAYS; // weakened: only names it
    let _ = USUAL_QTY; // weakened: only names it
    let _ = amount; // weakened: only names it
    let _ = changes; // weakened: only names it
    let _ = clean; // weakened: only names it
    let _ = control; // weakened: only names it
    let _ = count; // weakened: only names it
    let _ = day; // weakened: only names it
    let _ = shown; // weakened: only names it
    let _ = unit; // weakened: only names it
    let _ = whole; // weakened: only names it
};
const _: fn(&Of) = |x| {
    let _ = &x.export; // weakened: only names it
    let _ = &x.phone; // weakened: only names it
    let _ = &x.today; // weakened: only names it
};
