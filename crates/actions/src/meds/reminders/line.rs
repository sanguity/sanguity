//! What a schedule line may hold, and the words one is refused in (`med_reminders.line`, `.amount`)

use pycompat::date::Date;
use pycompat::json::{Object, Value, truthy};
use pycompat::number::round_to;
use pycompat::text::{decimal, join_words};
use records::meds::schedule::number;

/// The doses a day on one line
pub(crate) const TIMES_MAX: usize = 24;
pub(crate) const UNIT_MAX: usize = 40;
pub(crate) const AMOUNT_MAX: f64 = 100_000.0;
/// A smaller one the page would write as 1e-7
const AMOUNT_MIN: f64 = 0.000_001;
/// The decimals an amount can have on a phone: one with more is refused, never rounded
pub(crate) const KEPT: i32 = 6;
const DAYS: [&str; 7] = ["mo", "tu", "we", "th", "fr", "sa", "su"];
/// The days a date may be typed as
const TYPED: [Date; 2] = [
    Date {
        year: 1900,
        month: 1,
        day: 1,
    },
    Date {
        year: 2200,
        month: 12,
        day: 31,
    },
];
pub(crate) const WITHIN: &str = "from 1900 to 2200";

/// Whose line is checked
#[derive(Clone, Copy, PartialEq, Eq)]
pub(crate) struct From {
    /// An export's, as it was kept: an amount of 0 too, and any real day
    pub(crate) export: bool,
    pub(crate) phone: bool,
}

/// What was given of a line
#[derive(Clone, Copy)]
pub(crate) struct Given<'a> {
    pub(crate) times: &'a Value,
    pub(crate) amounts: &'a Value,
    pub(crate) days: &'a Value,
    pub(crate) from: &'a Value,
    pub(crate) until: &'a Value,
    pub(crate) asneeded: bool,
    pub(crate) dose: &'a Value,
}

/// `text` shaped as `shape`, where `9` is any digit: with one line end after it, as Python's `$` takes one
fn shaped(text: &str, shape: &str) -> bool {
    let text = text.strip_suffix('\n').unwrap_or(text);
    text.chars().count() == shape.len()
        && text.chars().zip(shape.chars()).all(|(c, want)| match want {
            '9' => decimal(c).is_some(),
            want => c == want,
        })
}

/// "HH:MM", on a 24-hour clock
pub(crate) fn is_time(text: &str) -> bool {
    shaped(text, "99:99")
        && match text.as_bytes() {
            [b'0' | b'1', ..] => true,
            [b'2', hour, ..] => (b'0'..=b'3').contains(hour),
            _ => false,
        }
        && text
            .split_once(':')
            .is_some_and(|(_, minute)| minute.starts_with(|c: char| ('0'..='5').contains(&c)))
}

/// Whether `text` is written as a date is
pub(crate) fn is_day(text: &str) -> bool {
    shaped(text, "9999-99-99")
}

pub(crate) fn may_be_typed(day: Date) -> bool {
    let [first, last] = TYPED;
    (first.ordinal()..=last.ordinal()).contains(&day.ordinal())
}

fn date(value: &Value, what: &str, of: From) -> Result<Date, String> {
    let text = match value {
        Value::Str(text) if is_day(text) => text,
        _ => return Err(format!("Give the {what} date as YYYY-MM-DD.")),
    };
    let day = Date::parse(text).ok_or_else(|| format!("The {what} date doesn't exist."))?;
    if !of.export && !may_be_typed(day) {
        return Err(format!("The {what} date must be {WITHIN}."));
    }
    Ok(day)
}

/// A JSON number as a float; None of anything else, true and false too
pub(crate) fn float(value: &Value) -> Option<f64> {
    match value {
        Value::Int(n) => n.to_f64(),
        Value::Float(x) | Value::Decimal(x, _) => Some(*x),
        _ => None,
    }
}

/// Whether a number has more decimals than a phone keeps
pub(crate) fn over(n: f64, phone: bool) -> bool {
    phone && round_to(n, KEPT) != n
}

fn text(s: impl Into<String>) -> Value {
    Value::Str(s.into())
}

/// `{amount, unit}` as kept: the number as it was given, never rounded
pub(crate) fn amount(value: &Value, what: &str, of: From) -> Result<Value, String> {
    let held = |key: &str| match value {
        Value::Object(map) => map.get(key).filter(|v| **v != Value::Null),
        _ => None,
    };
    let number_given = match held("amount") {
        None => None,
        Some(given) => Some(
            float(given)
                .filter(|n| *n > 0.0 && *n <= AMOUNT_MAX || of.export && *n == 0.0)
                .ok_or_else(|| format!("Give the {what} as a number above 0."))?,
        ),
    };
    if number_given.is_some_and(|n| n > 0.0 && n < AMOUNT_MIN) {
        return Err(format!(
            "The {what} must be at least {}.",
            number(AMOUNT_MIN)
        ));
    }
    let unit = match held("unit") {
        None => "",
        Some(Value::Str(unit)) => unit,
        Some(_) => return Err("Give the unit as words: tablets, ml.".to_owned()),
    };
    if number_given.is_some_and(|n| over(n, of.phone)) {
        return Err(format!(
            "The {what} has more decimals than are kept ({KEPT})."
        ));
    }
    let unit = join_words(unit);
    if unit.chars().count() > UNIT_MAX {
        return Err(format!(
            "The unit is too long (at most {UNIT_MAX} characters)."
        ));
    }
    let mut out = Object::new();
    out.insert("amount", number_given.map_or(Value::Null, Value::Float));
    out.insert("unit", text(unit));
    Ok(Value::Object(out))
}

/// A line's times in order with their amounts, its days, from, until, As needed and its usual amount, as kept; or the
/// words it is refused in
pub(crate) fn line(given: &Given<'_>, of: From) -> Result<Object, String> {
    let none = Value::Array(Vec::new());
    let (times, amounts) = match given.asneeded {
        true => (&none, &none),
        false => (given.times, given.amounts),
    };
    let times = match times {
        Value::Array(times) if given.asneeded || !times.is_empty() => times,
        _ => return Err("Give at least one time of day.".to_owned()),
    };
    let named: Option<Vec<&str>> = times
        .iter()
        .map(|t| match t {
            Value::Str(t) if is_time(t) => Some(t.as_str()),
            _ => None,
        })
        .collect();
    let named = named.ok_or("Give each time as HH:MM, on a 24-hour clock.")?;
    if named.len() > TIMES_MAX {
        return Err(format!("At most {TIMES_MAX} times a day."));
    }
    let amounts = match amounts {
        Value::Null => vec![&Value::Null; named.len()],
        Value::Array(amounts) if amounts.len() == named.len() => amounts.iter().collect(),
        _ => return Err("Give an amount, or none, for each time.".to_owned()),
    };
    let amounts: Vec<Value> = amounts
        .into_iter()
        .map(|a| amount(a, "amount", of))
        .collect::<Result<_, _>>()?;
    // two at one time keep their order
    let mut pairs: Vec<(&str, Value)> = named.into_iter().zip(amounts).collect();
    pairs.sort_by_key(|(time, _)| *time);

    let days = match given.days {
        Value::Array(days)
            if !days.is_empty()
                && days
                    .iter()
                    .all(|d| matches!(d, Value::Str(d) if DAYS.contains(&d.as_str()))) =>
        {
            days
        }
        _ => return Err("Pick at least one day of the week.".to_owned()),
    };
    let days = DAYS
        .iter()
        .map(|day| text(*day))
        .filter(|d| days.contains(d));
    let from = date(given.from, "from", of)?;
    let until = match truthy(given.until) {
        true => Some(date(given.until, "until", of)?),
        false => None,
    };
    if until.is_some_and(|until| until.ordinal() < from.ordinal()) {
        return Err("The until date is before the from date.".to_owned());
    }
    let usual = match given.asneeded && truthy(given.dose) {
        true => Some(amount(given.dose, "usual amount", of)?),
        false => None,
    };
    let usual = usual.filter(|usual| match usual {
        Value::Object(usual) => {
            usual.get("amount") != Some(&Value::Null) || usual.get("unit").is_some_and(truthy)
        }
        _ => false,
    });
    let (times, amounts): (Vec<Value>, Vec<Value>) =
        pairs.into_iter().map(|(t, a)| (text(t), a)).unzip();
    let mut out = Object::new();
    out.insert("times", Value::Array(times));
    out.insert("amounts", Value::Array(amounts));
    out.insert("days", Value::Array(days.collect()));
    out.insert("from", text(from.isoformat()));
    out.insert("until", until.map_or(Value::Null, |d| text(d.isoformat())));
    out.insert("asneeded", Value::Bool(given.asneeded));
    out.insert("dose", usual.unwrap_or(Value::Null));
    Ok(out)
}
