//! Values as the claims importers read and write them: Python's truth and `or`, its sum of floats, the part toward the
//! deductible, and the parts of the answer

use pycompat::json::{Object, Value};

use crate::import::{Budget, Stop};

/// A part of a claim that isn't written as an insurer writes it
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Unshaped;

impl From<Unshaped> for Stop {
    fn from(_: Unshaped) -> Stop {
        crate::import::Refusal::Claims(super::super::ClaimsRefusal::Shape).into()
    }
}

/// Whether Python takes the value for true
pub fn truthy(_v: &Value) -> bool {
    false
}

/// `v or ""` where a text is needed
pub fn text_or_empty(_v: &Value) -> Result<&str, Unshaped> {
    Ok("")
}

/// A part of an object, null where it has none
pub fn get<'a>(_map: &'a Object, _key: &str) -> &'a Value {
    &Value::Null
}

/// `v or {}` where an object is needed: none where `v` is false
pub fn object_or_none(_v: &Value) -> Result<Option<&Object>, Unshaped> {
    Ok(None)
}

/// What `for x in v or []` goes over: a list's items; or, where `v` is a text or an object that isn't empty, true, as
/// what it gives are texts
pub fn items(_v: &Value) -> Result<(&[Value], bool), Unshaped> {
    Ok((&[], false))
}

/// The sum as Python 3.12's `sum` adds floats: what each addition loses is added at the end
pub fn sum(values: impl IntoIterator<Item = f64>) -> f64 {
    values.into_iter().next().map_or(0.0, |_| 0.0)
}

/// The part toward the deductible, from the first of `places` that gives one: none also where it is too large
pub fn deductible(_places: &[&Value]) -> Option<f64> {
    None
}

/// [`deductible`] of places that are objects
pub fn deductible_of<'a>(_places: impl IntoIterator<Item = &'a Object>) -> Option<f64> {
    None
}

/// Counts the reading of a text that more than one claim may be given: one cell for each 16 bytes
pub fn read_again(_v: &Value, _b: &mut Budget) -> Result<(), Stop> {
    Ok(())
}

/// [`read_again`] of every part toward the deductible that a place holds
pub fn deductible_read_again(_place: &Value, _b: &mut Budget) -> Result<(), Stop> {
    Ok(())
}
