//! What a dose may say, sent by a person or brought by an export (0.4.2's `med_log.check` and `export._dose`)

use std::borrow::Cow;
use std::collections::HashSet;
use std::fmt;

use pycompat::date::Date;
use pycompat::json::{Int, Object, Value, py_str};
use pycompat::number::round_to;
use pycompat::text::{decimal, first, join_words, strip};
use records::Edition;

use super::{Sent, named_only, pairs, text};
use crate::settings;

/// How long a note may be, in characters
const NOTE_MOST: usize = 1000;
const NAME_MOST: usize = 300;
const UNIT_MOST: usize = 40;
const AMOUNT_MOST: f64 = 100_000.0;
const AMOUNT_LEAST: f64 = 0.000_001;
/// How long the name of who made an export's entry may be
const BY_MOST: usize = 200;
/// 9999-01-01T00:00Z: a stamp before it is a day on the calendar in every time zone
const STAMP_END: i64 = 253_370_764_800;

/// A dose of an export, checked
pub(crate) struct Brought {
    /// As it is kept. "med" is the medication's key, which a loader may have to bring up to date
    pub(crate) body: Object,
    pub(super) by: String,
    pub(super) at: Option<i64>,
    pub(super) changed: Option<i64>,
    pub(super) changed_by: Option<String>,
}

named_only!(Brought);

/// The digit `c` is, in any script's, as Python's `\d` and `int` take it
pub(super) fn digits(chars: &[char]) -> Option<u32> {
    let digit = |n: u32, c: &char| Some(n * 10 + u32::from(decimal(*c)?));
    chars.iter().try_fold(0, digit)
}

/// The characters of a text shaped as `like`, where 0 stands for any digit. One line end after it is let through, as
/// Python's `$` lets one
fn shaped(said: &str, like: &str) -> Option<Vec<char>> {
    let chars: Vec<char> = said.strip_suffix('\n').unwrap_or(said).chars().collect();
    let fits = chars.len() == like.len()
        && chars.iter().zip(like.chars()).all(|(&c, like)| match like {
            '0' => decimal(c).is_some(),
            like => c == like,
        });
    fits.then_some(chars)
}

/// The minutes past midnight of "HH:MM"; None where there is no such time. `_SLOT`
pub(super) fn slot_of(said: &str) -> Option<i64> {
    let chars = shaped(said, "00:00")?;
    let &[h, hh, _, m, mm] = chars.as_slice() else {
        return None;
    };
    clock(&[h, hh], &[m, mm])
}

/// The minutes of an hour and a minute, whose first digits Python's patterns take in ASCII alone
fn clock(hour: &[char], minute: &[char]) -> Option<i64> {
    let (&[h, hh], &[m, _]) = (hour, minute) else {
        return None;
    };
    let fits = matches!(h, '0' | '1') || h == '2' && matches!(hh, '0'..='3');
    let fits = fits && matches!(m, '0'..='5');
    let (hour, minute) = (digits(hour)?, digits(minute)?);
    fits.then_some(i64::from(hour) * 60 + i64::from(minute))
}

/// The day and the minute a shaped time says; None where there is none such. `strptime`
fn moment(chars: &[char]) -> Option<(Date, i64)> {
    let of = |from: usize, to: usize| chars.get(from..to);
    let (month, day) = (of(5, 7)?, of(8, 10)?);
    // as its patterns have them: a month in ASCII, and a day's first digit
    let ascii = month.iter().chain(day.first());
    if !ascii.into_iter().all(char::is_ascii_digit)
        || day.first() == Some(&'3') && !matches!(day.get(1), Some('0' | '1'))
        || day.first() == Some(&'0') && !day.get(1).is_some_and(char::is_ascii_digit)
    {
        return None;
    }
    let iso = format!(
        "{:04}-{:02}-{:02}",
        digits(of(0, 4)?)?,
        digits(month)?,
        digits(day)?
    );
    Some((Date::parse(&iso)?, clock(of(11, 13)?, of(14, 16)?)?))
}

/// The day a dose's time is on, or why it isn't one
fn time_of(t: &str) -> Result<Date, Untimed> {
    let chars = shaped(t, "0000-00-00T00:00").ok_or(Untimed::Shape)?;
    // what follows the time is left over
    let day = moment(&chars).filter(|_| !t.ends_with('\n'));
    day.map(|(day, _)| day).ok_or(Untimed::NoSuch)
}

enum Untimed {
    Shape,
    NoSuch,
}

fn is_status(status: &str) -> bool {
    matches!(status, "taken" | "late" | "skipped")
}

/// A dose's amount and unit as kept: a number above 0 as it was given, never rounded. `brought`: an export's, which may
/// have been kept as 0. `med_reminders.amount`
fn amount(
    n: Option<&Value>,
    unit: Option<&Value>,
    brought: bool,
    edition: Edition,
) -> Result<(Value, String), Cow<'static, str>> {
    const ABOVE: &str = "Give the amount as a number above 0.";
    let n = match n {
        None | Some(Value::Null) => None,
        Some(Value::Float(n) | Value::Decimal(n, _)) => Some(*n),
        // one past the largest amount is refused with those that are no number
        Some(Value::Int(Int::Small(n))) => {
            let n = i32::try_from(*n).map_err(|_| ABOVE)?;
            Some(f64::from(n))
        }
        Some(_) => return Err(ABOVE.into()),
    };
    if let Some(n) = n {
        if !(0.0 < n && n <= AMOUNT_MOST || brought && n == 0.0) {
            return Err(ABOVE.into());
        }
        if 0.0 < n && n < AMOUNT_LEAST {
            return Err("The amount must be at least 0.000001.".into());
        }
    }
    let unit = match unit {
        None | Some(Value::Null) => "",
        Some(Value::Str(unit)) => unit,
        Some(_) => return Err("Give the unit as words: tablets, ml.".into()),
    };
    if edition == Edition::Phone && n.is_some_and(|n| round_to(n, 6) != n) {
        return Err("The amount has more decimals than are kept (6).".into());
    }
    let unit = join_words(unit);
    if unit.chars().count() > UNIT_MOST {
        let words = format!("The unit is too long (at most {UNIT_MOST} characters).");
        return Err(words.into());
    }
    Ok((n.map_or(Value::Null, Value::Float), unit))
}

/// What a dose sent is checked against
pub(super) struct Against<'a> {
    /// The name of the profile's medication of a key
    pub(super) name: &'a dyn Fn(&str) -> Option<String>,
    /// The medication the dose is of already, which may be the profile's no more
    pub(super) keep: Option<&'a str>,
    /// The last day it can be on
    pub(super) last: Date,
    pub(super) edition: Edition,
}

/// The dose as it is kept, or the words it is refused in. `med_log.check`
pub(super) fn checked(sent: &Sent, of: &Against<'_>) -> Result<Object, Cow<'static, str>> {
    let name = (of.name)(&sent.med);
    if name.is_none() && of.keep != Some(sent.med.as_str()) {
        return Err("Pick the medication from this profile's medications.".into());
    }
    if !is_status(&sent.status) {
        return Err("A dose is taken, taken late or skipped.".into());
    }
    let day = time_of(&sent.t).map_err(|why| match why {
        Untimed::Shape => "Give the date and time as YYYY-MM-DDTHH:MM.",
        Untimed::NoSuch => "That date or time doesn't exist.",
    })?;
    if day.ordinal() > of.last.ordinal() {
        return Err("That's after today: log a dose once it has happened.".into());
    }
    let note = strip(sent.note.as_deref().unwrap_or_default());
    if note.chars().count() > NOTE_MOST {
        let words = format!("The note is too long (at most {NOTE_MOST} characters).");
        return Err(words.into());
    }
    if sent.slot.as_deref().is_some_and(|s| slot_of(s).is_none()) {
        return Err("The scheduled time is HH:MM.".into());
    }
    let (n, unit) = (sent.amount.map(Value::Float), sent.unit.as_deref());
    let (amount, unit) = amount(n.as_ref(), unit.map(text).as_ref(), false, of.edition)?;
    let name = name.filter(|name| !name.is_empty());
    let name = name.unwrap_or_else(|| sent.med.clone());
    let mut body = pairs([
        ("med", text(&sent.med)),
        ("name", text(first(&name, NAME_MOST))),
        ("t", text(&sent.t)),
        ("status", text(&sent.status)),
        ("note", text(note)),
        ("slot", sent.slot.as_deref().map_or(Value::Null, text)),
        ("amount", amount),
        ("unit", Value::Str(unit)),
    ]);
    if sent.asneeded && sent.slot.is_none() {
        body.insert("asneeded", Value::Bool(true));
    }
    Ok(body)
}

/// The time zone a new dose's time is in, said beside it to someone in another: `own`, its person's, or its schedule
/// line's where it was logged at the line's own time. `lines`: the records' "reminders"
pub(super) fn zone_of(lines: &[Value], sent: &Sent, own: &str) -> String {
    let day = first(&sent.t, 10);
    let Some(slot) = sent.slot.as_deref() else {
        return own.to_owned();
    };
    if sent.t.strip_prefix(day).and_then(|t| t.strip_prefix('T')) != Some(slot) {
        return own.to_owned();
    }
    let runs = |line: &&Object| {
        let from = line.get("from").filter(|v| **v != Value::Null);
        let until = match line.get("until") {
            Some(Value::Str(until)) => until.as_str(),
            _ => "",
        };
        line.get("med") == Some(&text(&sent.med))
            && matches!(line.get("times"), Some(Value::Array(times)) if times.contains(&text(slot)))
            && from.map(py_str).unwrap_or_default().as_str() <= day
            && (until.is_empty() || until >= day)
    };
    let lines = lines.iter().filter_map(|line| match line {
        Value::Object(line) => Some(line),
        _ => None,
    });
    let zones: HashSet<&str> = lines
        .filter(runs)
        .map(|line| match line.get("tz") {
            Some(Value::Str(tz)) => tz.as_str(),
            _ => "",
        })
        .collect();
    let mut zones = zones.into_iter();
    match (zones.next(), zones.next()) {
        (Some(one), None) if !one.is_empty() => one.to_owned(),
        _ => own.to_owned(),
    }
}

/// A dose of an export's "doses" as it is kept, or why it can't be loaded, which the loader says of the whole export.
/// `export._dose`
pub(crate) fn from_export(x: &Value, edition: Edition) -> Result<Brought, String> {
    let Value::Object(x) = x else {
        return Err("it isn't an object".to_owned());
    };
    let held = |key: &str| x.get(key).filter(|v| **v != Value::Null);
    let truthy = |key: &str| held(key).filter(|v| !falsy(v));
    let long =
        |what: &str, most: usize| format!("its {what} isn't text of at most {most} characters");
    let said = |value: Option<&Value>, what: &str| match value {
        Some(Value::Str(s)) if !strip(s).is_empty() && s.chars().count() <= NAME_MOST => {
            Ok(s.clone())
        }
        _ => Err(long(what, NAME_MOST)),
    };
    let t = match x.get("t") {
        Some(Value::Str(t)) => match time_of(t) {
            Ok(_) => t,
            Err(Untimed::Shape) => return Err("its time isn't YYYY-MM-DDTHH:MM".to_owned()),
            Err(Untimed::NoSuch) => return Err("its time doesn't exist".to_owned()),
        },
        _ => return Err("its time isn't YYYY-MM-DDTHH:MM".to_owned()),
    };
    let status = match x.get("status") {
        Some(Value::Str(status)) if is_status(status) => status,
        _ => return Err("it isn't taken, taken late or skipped".to_owned()),
    };
    let slot = match held("slot") {
        None => None,
        Some(Value::Str(slot)) if slot_of(slot).is_some() => Some(slot),
        Some(_) => return Err("its scheduled time isn't HH:MM".to_owned()),
    };
    let (amount, unit) = amount(held("amount"), held("unit"), true, edition)
        .map_err(|words| format!("its amount can't be kept: {words}"))?;
    let med = said(x.get("med"), "medication")?;
    let name = said(truthy("name").or(x.get("med")), "medication's name")?;
    let note = match truthy("note") {
        None => "",
        Some(Value::Str(note)) if note.chars().count() <= NOTE_MOST => note,
        Some(_) => return Err(long("note", NOTE_MOST)),
    };
    let mut body = pairs([
        ("med", Value::Str(med)),
        ("name", Value::Str(name)),
        ("t", text(t)),
        ("status", text(status)),
        ("note", text(strip(note))),
        ("slot", slot.map_or(Value::Null, |slot| text(slot))),
        ("amount", amount),
        ("unit", Value::Str(unit)),
    ]);
    if truthy("asneeded").is_some() && slot.is_none() {
        body.insert("asneeded", Value::Bool(true));
    }
    // it is only said beside its time: one not known here is left out
    if let Some(tz) = truthy("tz").filter(|tz| settings::is_zone(tz)) {
        body.insert("tz", tz.clone());
    }
    let stamp = |key: &str| match x.get(key) {
        Some(Value::Int(Int::Small(at))) if (0..STAMP_END).contains(at) => Some(*at),
        _ => None,
    };
    let by = |key: &str| match x.get(key) {
        Some(Value::Str(by)) => first(by, BY_MOST).to_owned(),
        _ => String::new(),
    };
    Ok(Brought {
        body,
        by: by("by"),
        at: stamp("at"),
        changed: stamp("changed"),
        changed_by: Some(by("changed_by")).filter(|by| !by.is_empty()),
    })
}

fn falsy(value: &Value) -> bool {
    match value {
        Value::Null => true,
        Value::Bool(yes) => !yes,
        Value::Int(n) => *n == Int::Small(0),
        Value::Float(x) | Value::Decimal(x, _) => *x == 0.0,
        Value::Str(text) => text.is_empty(),
        Value::Array(items) => items.is_empty(),
        Value::Object(map) => map.is_empty(),
    }
}

#[cfg(test)]
#[path = "../../../tests/unit/doses_rules.rs"]
mod tests;
