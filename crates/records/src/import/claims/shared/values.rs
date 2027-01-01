//! Values as the claims importers read and write them: Python's truth and `or`, its sum of floats, the part toward the
//! deductible, and the parts of the answer

use pycompat::json::{Int, Object, Value};
use pycompat::number::round_to;

use crate::import::{Budget, Stop};
use crate::labs::row::block;

use super::super::amount;

/// A part of a claim that isn't written as an insurer writes it
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Unshaped;

impl From<Unshaped> for Stop {
    fn from(_: Unshaped) -> Stop {
        crate::import::Refusal::Claims(super::super::ClaimsRefusal::Shape).into()
    }
}

/// Whether Python takes the value for true
pub fn truthy(v: &Value) -> bool {
    match v {
        Value::Null => false,
        Value::Bool(b) => *b,
        Value::Int(n) => *n != Int::Small(0),
        Value::Float(x) | Value::Decimal(x, _) => *x != 0.0,
        Value::Str(s) => !s.is_empty(),
        Value::Array(items) => !items.is_empty(),
        Value::Object(map) => !map.is_empty(),
    }
}

/// `v or ""` where a text is needed
pub fn text_or_empty(v: &Value) -> Result<&str, Unshaped> {
    match v {
        Value::Str(s) => Ok(s),
        v if truthy(v) => Err(Unshaped),
        _ => Ok(""),
    }
}

/// A part of an object, null where it has none
pub fn get<'a>(map: &'a Object, key: &str) -> &'a Value {
    map.get(key).unwrap_or(&Value::Null)
}

/// `v or {}` where an object is needed: none where `v` is false
pub fn object_or_none(v: &Value) -> Result<Option<&Object>, Unshaped> {
    match v {
        Value::Object(map) => Ok(Some(map)),
        v if truthy(v) => Err(Unshaped),
        _ => Ok(None),
    }
}

/// What `for x in v or []` goes over: a list's items; or, where `v` is a text or an object that isn't empty, true, as
/// what it gives are texts
pub fn items(v: &Value) -> Result<(&[Value], bool), Unshaped> {
    match v {
        Value::Array(items) => Ok((items, false)),
        Value::Str(_) | Value::Object(_) => Ok((&[], truthy(v))),
        v if truthy(v) => Err(Unshaped),
        _ => Ok((&[], false)),
    }
}

/// The sum as Python 3.12's `sum` adds floats: what each addition loses is added at the end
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

const DEDUCTIBLE: [&str; 7] = [
    "deductible",
    "deductibleAmount",
    "appliedToDeductible",
    "amountAppliedToDeductible",
    "memberDeductible",
    "memberDeductibleAmount",
    "deductibleApplied",
];

/// The part toward the deductible, from the first of `places` that gives one: none also where it is too large
pub fn deductible(places: &[&Value]) -> Option<f64> {
    let objects = places.iter().filter_map(|place| match place {
        Value::Object(map) => Some(map),
        _ => None,
    });
    deductible_of(objects)
}

/// [`deductible`] of places that are objects
pub fn deductible_of<'a>(places: impl IntoIterator<Item = &'a Object>) -> Option<f64> {
    for map in places {
        let given = DEDUCTIBLE.iter().find_map(|k| {
            map.get(k).filter(|v| {
                !matches!(v, Value::Null) && !matches!(v, Value::Str(s) if s.is_empty())
            })
        });
        if let Some(v) = given {
            return amount::of(v);
        }
    }
    None
}

/// Counts the reading of a text that more than one claim may be given: one cell for each 16 bytes
pub fn read_again(v: &Value, b: &mut Budget) -> Result<(), Stop> {
    let v = match v {
        Value::Object(map) => get(map, "value"),
        v => v,
    };
    match v {
        Value::Str(s) => b.cells(s.len() / 16),
        _ => Ok(()),
    }
}

/// [`read_again`] of every part toward the deductible that a place holds
pub fn deductible_read_again(place: &Value, b: &mut Budget) -> Result<(), Stop> {
    let Value::Object(map) = place else {
        return Ok(());
    };
    DEDUCTIBLE
        .iter()
        .try_for_each(|k| read_again(get(map, k), b))
}

/// What a value takes beside itself: its texts, lists and objects, as the allocator rounds their blocks
pub(super) fn weight(v: &Value) -> usize {
    match v {
        Value::Str(s) => block(s.capacity()),
        Value::Int(Int::Big(digits)) => block(digits.len()),
        Value::Decimal(_, written) => block(written.len()),
        Value::Array(items) => items.iter().map(weight).fold(
            block(items.capacity().saturating_mul(size_of::<Value>())),
            usize::saturating_add,
        ),
        Value::Object(map) => map
            .iter()
            .map(|(k, v)| block(k.owned_len()).saturating_add(weight(v)))
            .fold(Object::bytes_for(map.len(), block), usize::saturating_add),
        _ => 0,
    }
}

/// `item` put onto `list`: the room the list grows into is held while the old one still is
pub(in crate::import::claims) fn push_held<T>(
    list: &mut Vec<T>,
    item: T,
    b: &mut Budget,
) -> Result<(), Stop> {
    let old = list.capacity();
    if list.len() == old {
        let new = old.saturating_mul(2).max(4);
        b.hold(new.saturating_mul(size_of::<T>()))?;
        list.reserve_exact(new - old);
        b.release(old.saturating_mul(size_of::<T>()));
    }
    list.push(item);
    Ok(())
}

/// An object of keys fixed in the program, made with exact room
pub(super) fn object(pairs: impl IntoIterator<Item = (&'static str, Value)>) -> Object {
    pairs.into_iter().collect()
}

pub(in crate::import::claims) fn int(n: i64) -> Value {
    Value::Int(Int::Small(n))
}

pub(in crate::import::claims) fn number(x: Option<f64>) -> Value {
    x.map_or(Value::Null, Value::Float)
}

pub(in crate::import::claims) fn text(s: &str) -> Value {
    Value::Str(s.to_owned())
}

/// What the lines give toward the deductible, added up and rounded to cents; none where no line gives any
pub(in crate::import::claims) fn lines_deductible(
    by_line: impl IntoIterator<Item = Option<f64>>,
) -> Option<f64> {
    let mut given = false;
    let total = sum(by_line.into_iter().map(|x| {
        given |= x.is_some();
        x.unwrap_or_default()
    }));
    given.then(|| round_to(total, 2))
}

/// The part toward the deductible that the claim gives, else what its lines give
pub(in crate::import::claims) fn part_of_deductible(
    claim: Option<&Object>,
    lines: impl FnOnce() -> Option<f64>,
) -> Option<f64> {
    deductible_of(claim).or_else(lines)
}
