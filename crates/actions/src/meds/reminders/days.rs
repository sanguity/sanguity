//! When a line that ended runs again (`med_reminders.turned_on`)

use pycompat::date::Date;
use pycompat::json::{Object, Value, truthy};
use records::meds::list::{Med, gaps, taken_on};
use records::meds::schedule::{Course, Line, stopped_on};

use crate::done::ActionError;

/// The times a line was turned on again that are kept
pub(crate) const RESUMED_MAX: usize = 50;

fn text(s: impl Into<String>) -> Value {
    Value::Str(s.into())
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
