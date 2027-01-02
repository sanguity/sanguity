//! What a change to a line leaves of the days before it, and when a line that ended runs again
//! (`med_reminders.counted_from`, `.after_kept`, `.logged_today`, `.turned_on`)

use pycompat::date::Date;
use pycompat::json::{Object, Value, truthy};
use pycompat::zone::Zone;
use records::meds::doses::{Entry, PhoneDose};
use records::meds::list::{Med, gaps, taken_on};
use records::meds::schedule::{Course, Line, stopped_on};
use store::rows::ProfileId;
use store::tx::Read;

use super::held::Held;
use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, later};

/// The times a line was turned on again that are kept
pub(crate) const RESUMED_MAX: usize = 50;

const KEEPS_ITS_DAYS: &str = "The days before this one starts keep the schedule they had, so its until date can't be \
                              before it starts. To end it sooner, remove it.";

fn text(s: impl Into<String>) -> Value {
    Value::Str(s.into())
}

/// The day `n` days from `day`; `Unreadable` past the calendar's ends
fn shift(day: Date, n: i64) -> Result<Date, ActionError> {
    let _ = (day, n); // weakened: only names them
    later()
}

fn parsed(day: &str) -> Result<Date, ActionError> {
    let _ = day; // weakened: only names it
    later()
}

fn on(line: &Object, key: &str) -> bool {
    let _ = (line, key); // weakened: only names them
    false
}

fn items<'a>(line: &'a Object, key: &str) -> &'a [Value] {
    let _ = (line, key); // weakened: only names them
    &[]
}

/// What a line gives on its days: its times with their amounts, and the days; None for As needed, which gives none
fn gives(line: &Object) -> Option<(Value, Vec<String>)> {
    let _ = line; // weakened: only names it
    None
}

fn gives_the_same(a: &Object, b: &Object) -> bool {
    let _ = (a, b); // weakened: only names them
    false
}

/// The lines that keep the days before the changes already made to `line`, oldest first: of its medication, made when
/// it was by whoever made it, changed since, and ended before it starts
pub(super) fn earlier<'a>(all: &'a [Held], line: &Held) -> Vec<&'a Held> {
    let _ = (all, line); // weakened: only names them
    Vec::new()
}

/// What a dose logged is held against
pub(super) struct Logged<'a> {
    pub(super) meds: &'a [Med],
    /// The doses the phone sent, on the line's clock
    pub(super) sent: &'a [PhoneDose],
    /// Every line of the profile
    pub(super) lines: &'a [Held],
}

/// The profile's doses typed in of one medication, on the clock of `zone` where both have one
fn typed(
    d: &Desk,
    r: &Read<'_>,
    c: &Call<'_>,
    p: ProfileId,
    med: &str,
    zone: Option<&Zone>,
) -> Result<Vec<Entry>, ActionError> {
    let _ = (d, r, c, p, med, zone); // weakened: only names them
    later()
}

/// Whether a dose of a line's medication is logged on `today`, its day, that is one of the line's, or none of
/// another's, as Today matches them; an As needed dose aside. `kept`: the lines that keep its days before, one of which
/// gives today after a change made today
pub(super) fn logged_today(
    d: &Desk,
    r: &Read<'_>,
    c: &Call<'_>,
    p: ProfileId,
    line: &Held,
    (today, kept): (Date, &[&Held]),
    of: &Logged<'_>,
) -> Result<bool, ActionError> {
    let _ = (d, r, c, p, line, today, kept, of); // weakened: only names them
    later()
}

/// The id of a line and the until it has now, or none where nothing is left of it
pub(super) type Sooner = (i64, Option<String>);

/// A changed line, and the lines keeping the days before its earlier changes that end sooner for it, so that no day is
/// given by both: the days before today, and today with a dose of it logged, keep what they gave. The words it is
/// refused in where it would end before it starts
pub(crate) fn after_kept(
    line: Object,
    today: Date,
    logged: bool,
    kept: &[(i64, String, String)],
) -> Result<Result<(Object, Vec<Sooner>), &'static str>, ActionError> {
    let _ = (line, today, logged, kept); // weakened: only names them
    later()
}

/// A change to a line counts from the day it is made: the line as it was for the days before, or none, and the line as
/// it is kept from then on. `paused`: whether it was. `logged`: a dose of today's is logged already, so today keeps the
/// line as it was
pub(crate) fn counted_from(
    was: &Object,
    paused: bool,
    line: Object,
    today: Date,
    logged: bool,
) -> Result<(Option<Object>, Object), ActionError> {
    let _ = (was, paused, line, today, logged); // weakened: only names them
    later()
}

/// A line as someone sets it, changes it or turns it on, on `day` (none: a new line): it keeps what the records say now,
/// and one that had ended runs again from that day. As it was when the records don't list its medication
pub(super) fn turned_on(
    mut line: Object,
    med: Option<&Med>,
    day: Option<Date>,
    today: Date,
) -> Result<Object, ActionError> {
    let Some((med, known)) = med.and_then(|m| Some((m, taken_on(m, day.unwrap_or(today))?))) else {
        return Ok(line);
    };
    let gaps = gaps(med);
    let as_read = Line::of(&Value::Object(line.clone())).ok_or(ActionError::Unreadable)?;
    let ended = stopped_on(&as_read, &Course::of(med, &gaps));
    let or_null = |day: Option<String>| day.map_or(Value::Null, Value::Str);
    let taken = known.taken.into_iter().map(|t| {
        let mut one = Object::new();
        one.insert("strength", text(t.strength));
        one.insert("stopped", or_null(t.stopped));
        one.insert("end", or_null(t.end));
        Value::Object(one)
    });
    let taken = Value::Array(taken.collect());
    let mut answered = Object::new();
    answered.insert("latest", text(known.latest));
    answered.insert("taken", taken);
    line.insert("answered", Value::Object(answered));
    if let (Some(day), Some(ended)) = (day.map(|day| day.isoformat()), ended)
        && ended < day.as_str()
    {
        resumed(&mut line, ended, &day)?;
    }
    Ok(line)
}

/// Notes that a line that ended on a day runs again from another: the latest times are kept
pub(crate) fn resumed(line: &mut Object, ended: &str, day: &str) -> Result<(), ActionError> {
    let mut times = match line.get("resumed").filter(|v| truthy(v)) {
        None => Vec::new(),
        Some(Value::Array(times)) => times.clone(),
        Some(_) => return Err(ActionError::Unreadable),
    };
    times.push(Value::Array(vec![text(ended), text(day)]));
    let over = times.len().saturating_sub(RESUMED_MAX);
    times.drain(..over);
    line.insert("resumed", Value::Array(times));
    Ok(())
}

// read here until what uses them is written
const _: () = {
    let _ = KEEPS_ITS_DAYS; // weakened: only names it
    let _ = None::<Sooner>; // weakened: only names it
    let _ = after_kept; // weakened: only names it
    let _ = counted_from; // weakened: only names it
    let _ = earlier; // weakened: only names it
    let _ = gives; // weakened: only names it
    let _ = gives_the_same; // weakened: only names it
    let _ = items; // weakened: only names it
    let _ = logged_today; // weakened: only names it
    let _ = on; // weakened: only names it
    let _ = parsed; // weakened: only names it
    let _ = shift; // weakened: only names it
    let _ = typed; // weakened: only names it
};
const _: fn(&Logged<'_>) = |x| {
    let _ = &x.lines; // weakened: only names it
    let _ = &x.meds; // weakened: only names it
    let _ = &x.sent; // weakened: only names it
};
