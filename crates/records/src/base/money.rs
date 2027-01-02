//! Amounts of money as the Costs rows hold them, and their sums as Python gives them

use pycompat::json::{Int, Value};
use pycompat::number::round_to;

use crate::import::claims::amount::too_much;

/// The number a value is; none for true and false
fn number(value: &Value) -> Option<f64> {
    match value {
        Value::Int(n) => Some(n.to_f64().unwrap_or(f64::INFINITY)),
        Value::Float(x) | Value::Decimal(x, _) => Some(*x),
        _ => None,
    }
}

/// The amount a stored value is, rounded to cents (`oop._money`): 0.0 for what is no number, for true and false, and
/// for a number that isn't finite or is past the largest amount a record holds
pub fn of(value: Option<&Value>) -> f64 {
    match value.and_then(number) {
        Some(x) if x.is_finite() && !too_much(x) => round_to(x, 2),
        _ => 0.0,
    }
}

/// Whether a value is a number no sum can take: not finite, or past the largest amount a record holds
pub fn past(value: &Value) -> bool {
    number(value).is_some_and(|x| !x.is_finite() || too_much(x))
}

/// A sum of money in whole cents (`oop._cents`). Sums of amounts a record holds are far inside an i64.
pub fn whole(amount: f64) -> i64 {
    let cents = (amount * 100.0).round_ties_even();
    // what an i64 writes reads back as the whole number, and one past it saturates
    format!("{cents:.0}")
        .parse()
        .unwrap_or(if cents < 0.0 { i64::MIN } else { i64::MAX })
}

/// [`whole`] of a stored value's amount; none where the value is no amount
pub fn cents(value: &Value) -> Option<i64> {
    let x = number(value).filter(|x| x.is_finite() && !too_much(*x))?;
    Some(whole(round_to(x, 2)))
}

/// A sum as Python 3.12's `sum` adds floats: what each addition loses is added at the end
pub fn sum(values: impl IntoIterator<Item = f64>) -> f64 {
    let (mut total, mut lost) = (0.0_f64, 0.0_f64);
    for x in values {
        let next = total + x;
        lost += if total.abs() >= x.abs() {
            (total - next) + x
        } else {
            (x - next) + total
        };
        total = next;
    }
    if lost != 0.0 && lost.is_finite() {
        total + lost
    } else {
        total
    }
}

/// A number to add up: a whole one, or one with a fraction
#[derive(Clone, Copy, PartialEq, Debug)]
pub enum Number {
    Whole(i64),
    Real(f64),
}

impl Number {
    /// The number a value holds; none for another kind, `true` and `false` among them
    pub fn of(value: &Value) -> Option<Number> {
        match value {
            Value::Int(Int::Small(n)) => Some(Number::Whole(*n)),
            Value::Int(n) => n.to_f64().map(Number::Real),
            Value::Float(x) | Value::Decimal(x, _) => Some(Number::Real(*x)),
            _ => None,
        }
    }

    pub fn real(self) -> f64 {
        match self {
            Number::Whole(n) => n as f64,
            Number::Real(x) => x,
        }
    }
}

/// A sum as Python 3.12's `sum` adds numbers of both kinds: whole ones exactly until the first with a fraction, then
/// what each addition of a fraction loses is added at the end, and what a whole one loses isn't
pub fn sum_numbers(values: impl IntoIterator<Item = Number>) -> f64 {
    let mut whole = 0_i64;
    // the running total with a fraction and what it has lost
    let mut real: Option<(f64, f64)> = None;
    for value in values {
        real = match (real, value) {
            (None, Number::Whole(n)) => match whole.checked_add(n) {
                Some(next) => {
                    whole = next;
                    None
                }
                None => Some((whole as f64 + n as f64, 0.0)),
            },
            (None, Number::Real(x)) => Some((whole as f64 + x, 0.0)),
            (Some((total, lost)), Number::Whole(n)) => Some((total + n as f64, lost)),
            (Some((total, lost)), Number::Real(x)) => {
                let next = total + x;
                let slipped = if total.abs() >= x.abs() {
                    (total - next) + x
                } else {
                    (x - next) + total
                };
                Some((next, lost + slipped))
            }
        };
    }
    match real {
        None => whole as f64,
        Some((total, lost)) if lost != 0.0 && lost.is_finite() => total + lost,
        Some((total, _)) => total,
    }
}

/// `round(sum(values), 2)`: the whole number 0 where there is nothing to add
pub fn total(values: impl IntoIterator<Item = f64>) -> Value {
    let mut values = values.into_iter().peekable();
    if values.peek().is_none() {
        Value::Int(Int::Small(0))
    } else {
        Value::Float(round_to(sum(values), 2))
    }
}
