//! What the bodies a supply's count is made of hold, field by field, and whether each can be read. A field is readable
//! where it holds what a form, an importer or an export of 0.4.2's may have kept there, or nothing

use pycompat::json::{Int, Value};
use pycompat::number::parse_float;
use pycompat::text::strip;

use super::schedule::{DAYS, real};
use super::supply::real_day;
use crate::import::kinds::is_time;
use crate::snapshot::records::Map;

/// The most an amount, a quantity or a count may say
const AMOUNT_MAX: f64 = 100_000.0;
const UNIT_MAX: usize = 40;
const DAYS_MOST: f64 = 400.0;
const LEAD_MOST: f64 = 60.0;

/// A field by its name, and whether a value there that isn't null can be read
pub type Field = (&'static str, fn(&Value) -> bool);

/// A field nothing of a supply is worked out from, or that its own reader looks at
fn elsewhere(_: &Value) -> bool {
    true
}

fn text(v: &Value) -> bool {
    matches!(v, Value::Str(_))
}

fn yes_or_no(v: &Value) -> bool {
    matches!(v, Value::Bool(_))
}

/// A real day, or none said
fn day(v: &Value) -> bool {
    matches!(v, Value::Str(day) if day.is_empty() || real_day(day))
}

fn within(v: &Value, least: f64, most: f64) -> bool {
    real(v).is_some_and(|n| (least..=most).contains(&n))
}

/// An amount as one is kept: 0 was one rounded to it
fn amount(v: &Value) -> bool {
    within(v, 0.0, AMOUNT_MAX)
}

/// An amount and its unit, either of which may be none
pub const AMOUNT: &[Field] = &[("amount", amount), ("unit", text)];

fn with_unit(v: &Value) -> bool {
    matches!(v, Value::Object(held) if whole(held, AMOUNT))
}

fn all(v: &Value, each: fn(&Value) -> bool) -> bool {
    matches!(v, Value::Array(items) if items.iter().all(|v| *v == Value::Null || each(v)))
}

fn amounts(v: &Value) -> bool {
    all(v, with_unit)
}

fn days(v: &Value) -> bool {
    all(
        v,
        |v| matches!(v, Value::Str(day) if DAYS.contains(&day.as_str())),
    )
}

/// What a line keeps of one listing of the records
pub const TAKEN: &[Field] = &[
    // without one the line isn't read whole
    ("strength", elsewhere),
    ("stopped", day),
    ("end", day),
];
/// What a line keeps of the records
pub const ANSWERED: &[Field] = &[("latest", day), ("taken", taken)];

fn taken(v: &Value) -> bool {
    all(v, |v| matches!(v, Value::Object(one) if whole(one, TAKEN)))
}

/// A form keeps both of it, or nothing
fn answered(v: &Value) -> bool {
    matches!(v, Value::Object(held) if whole(held, ANSWERED)
        && matches!((held.get("latest"), held.get("taken")), (Some(Value::Str(_)), Some(Value::Array(_)))))
}

/// The day a line ended, and the one it was turned on again, which an export may leave out
fn turned_on(v: &Value) -> bool {
    all(v, |pair| match pair {
        Value::Array(pair) => match pair.as_slice() {
            [Value::Str(ended), again] => real_day(ended) && (*again == Value::Null || day(again)),
            _ => false,
        },
        _ => false,
    })
}

/// A schedule line. What it is listed as says the rest: [`super::schedule::Line::readable`]
pub const LINE: &[Field] = &[
    ("med", elsewhere),
    ("name", elsewhere),
    ("times", elsewhere),
    ("amounts", amounts),
    ("days", days),
    ("from", day),
    ("until", day),
    // a count goes by days, whatever the clock
    ("tz", elsewhere),
    ("asneeded", yes_or_no),
    ("dose", with_unit),
    ("answered", answered),
    ("resumed", turned_on),
];

fn logged(v: &Value) -> bool {
    matches!(v, Value::Str(status) if matches!(status.as_str(), "taken" | "late" | "skipped"))
}

/// A time that starts with a real day
fn dated(v: &Value) -> bool {
    matches!(v, Value::Str(t) if real_day(pycompat::text::first(t, 10)))
}

/// A typed dose
pub const DOSE: &[Field] = &[
    // whose it is, is asked apart: one that can't be read may be any medication's
    ("med", elsewhere),
    ("name", elsewhere),
    ("t", dated),
    ("status", logged),
    ("amount", amount),
    ("unit", text),
    ("note", elsewhere),
    ("slot", elsewhere),
    ("asneeded", elsewhere),
    ("tz", elsewhere),
];

fn whole_number(v: &Value, most: f64) -> bool {
    within(v, 1.0, most) && real(v).is_some_and(|n| n.fract() == 0.0)
}

fn usual_days(v: &Value) -> bool {
    whole_number(v, DAYS_MOST)
}

/// The days before its end that a supply is said to be low, of a medication's own or the profile's
pub fn lead(v: &Value) -> bool {
    matches!(v, Value::Int(Int::Small(_))) && whole_number(v, LEAD_MOST)
}

fn usual_qty(v: &Value) -> bool {
    let Value::Object(held) = v else {
        return false;
    };
    let unit = matches!(held.get("unit"), Some(Value::Str(unit))
        if !strip(unit).is_empty() && unit.chars().count() <= UNIT_MAX);
    let above = |n: &Value| amount(n) && real(n).is_some_and(|n| n > 0.0);
    unit && held.get("amount").is_some_and(above)
}

/// The person's own numbers of a medication
pub const NUMBERS: &[Field] = &[
    // whose they are is asked apart, as it is of a dose
    ("med", elsewhere),
    ("name", elsewhere),
    ("usual_days", usual_days),
    ("usual_qty", usual_qty),
    // each is looked at by itself: one that can't be read before a later one that can says nothing any more
    ("counts", elsewhere),
    ("lead", lead),
    ("remind", yes_or_no),
    ("off", yes_or_no),
];

/// A time it was started again
pub const AGAIN: &[Field] = &[
    ("from", day),
    ("to", day),
    ("reason", text),
    ("anew", yes_or_no),
];

fn again(v: &Value) -> bool {
    all(v, |v| matches!(v, Value::Object(one) if whole(one, AGAIN)))
}

/// A medication of the person's own, or their change to one of the records'
pub const ENTRY: &[Field] = &[
    ("key", text),
    ("own", yes_or_no),
    ("name", text),
    ("strength", text),
    ("dose", text),
    ("route", text),
    ("start", day),
    ("stop", day),
    ("status", text),
    ("prescriber", text),
    ("note", text),
    ("reason", text),
    ("hidden", yes_or_no),
    ("again", again),
    // when Stopped taking was pressed: a dose's reminder goes by it, and no count
    ("marked", elsewhere),
];

/// A text, or a number that is read as one
fn said(v: &Value) -> bool {
    text(v) || matches!(v, Value::Int(_) | Value::Float(_) | Value::Decimal(..))
}

fn flag(v: &Value) -> bool {
    matches!(v, Value::Bool(_) | Value::Int(_))
}

/// A record's time: no day is made of a year alone, or of a year and month, and that is how it came
fn time(v: &Value) -> bool {
    matches!(v, Value::Str(t) if t.is_empty() || is_time(t) || dated(v))
}

/// The day a record's end gives; one in words gives none, as it came
fn end(v: &Value) -> bool {
    let Value::Str(t) = v else {
        return false;
    };
    let day = pycompat::text::first(t, 10);
    let shaped = day.len() == 10
        && day.bytes().enumerate().all(|(at, b)| match at {
            4 | 7 => b == b'-',
            _ => b.is_ascii_digit(),
        });
    !shaped || real_day(day)
}

/// A fill's days: a text that says none is how it came, and below none there is nothing
fn supply(v: &Value) -> bool {
    text(v) || matches!(v, Value::Decimal(..)) || real(v).is_some_and(|n| n >= 0.0)
}

/// A record of a medication: a listing or a fill
pub const EVENT: &[Field] = &[
    // whether it is a medication's at all is asked apart
    ("k", elsewhere),
    ("t", time),
    ("title", text),
    ("sub", said),
    ("end", end),
    ("hidden", flag),
    // a correction finds the record by it
    ("key", text),
];

/// The details of one
pub const DETAIL: &[Field] = &[
    ("type", text),
    ("status", said),
    ("replacedBy", said),
    ("instructions", said),
    ("prescriber", said),
    ("src", said),
    ("rxnorm", said),
    ("end", end),
    ("stop", end),
    ("provider", said),
    ("pharmacy", said),
    ("daysSupply", supply),
    ("supply", supply),
    ("quantity", said),
];

/// What a correction to a record sets
pub const CORRECTION: &[Field] = &[
    ("title", text),
    ("t", time),
    ("only", yes_or_no),
    ("holds", |v| all(v, text)),
];

/// Whether every one of these fields that a body has can be read
pub fn whole(body: &Map, fields: &[Field]) -> bool {
    let read = |(key, reads): &Field| body.get(key).is_none_or(|v| *v == Value::Null || reads(v));
    fields.iter().all(read)
}

/// Whether what a dose the phone sent as taken says can be read, as `[when, name, status, amount, unit]`. `sent`: as it
/// came, where an amount written as a text is read yet
pub fn phone_dose(row: &[Value], sent: bool) -> bool {
    if !matches!(row.get(2), Some(Value::Str(status)) if status == "taken") {
        return true;
    }
    let number = |v: &Value| match v {
        Value::Str(said) if sent => {
            parse_float(said).is_some_and(|n| (0.0..=AMOUNT_MAX).contains(&n))
        }
        v => amount(v),
    };
    let cell = |at: usize, reads: &dyn Fn(&Value) -> bool| {
        row.get(at).is_none_or(|v| *v == Value::Null || reads(v))
    };
    cell(1, &text) && cell(3, &number) && cell(4, &text)
}
