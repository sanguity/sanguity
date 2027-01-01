//! Amounts of money as the Costs rows hold them, and their sums as Python gives them

use pycompat::json::{Int, Value};

/// The amount a stored value is, rounded to cents (`oop._money`): 0.0 for what is no number, for true and false, and
/// for a number that isn't finite or is past the largest amount a record holds
pub fn of(value: Option<&Value>) -> f64 {
    let _ = value;
    0.0
}

/// Whether a value is a number no sum can take: not finite, or past the largest amount a record holds
pub fn past(value: &Value) -> bool {
    let _ = value;
    false
}

/// A sum of money in whole cents (`oop._cents`). Sums of amounts a record holds are far inside an i64.
pub fn whole(amount: f64) -> i64 {
    let _ = amount;
    0
}

/// [`whole`] of a stored value's amount; none where the value is no amount
pub fn cents(value: &Value) -> Option<i64> {
    let _ = value;
    None
}

/// A sum as Python 3.12's `sum` adds floats: what each addition loses is added at the end
pub fn sum(values: impl IntoIterator<Item = f64>) -> f64 {
    let _ = values;
    0.0
}

/// `round(sum(values), 2)`: the whole number 0 where there is nothing to add
pub fn total(values: impl IntoIterator<Item = f64>) -> Value {
    let _ = values;
    Value::Int(Int::Small(0))
}
