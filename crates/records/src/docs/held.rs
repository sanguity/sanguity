//! What the documents' rules share: how much they may look through and copy, and a stored value compared as Python
//! compares it

use pycompat::json::{Int, Value};

use crate::error::{Limit, LogicError};

/// The most text, in bytes, that one search or one run of the rules looks through
pub const LOOKED_MOST: u64 = 8 << 30;
/// The most that is copied for one answer, in bytes
pub const COPIED_MOST: u64 = 64 << 20;

/// What is left of the work of one answer
pub struct Work {
    looked: u64,
    copied: u64,
    /// For the copies that are left out past it, not refused
    repeated: u64,
}

impl Default for Work {
    fn default() -> Work {
        Work::within(LOOKED_MOST, COPIED_MOST)
    }
}

impl Work {
    pub fn within(looked: u64, copied: u64) -> Work {
        Work {
            looked,
            copied,
            repeated: copied,
        }
    }

    fn take(left: &mut u64, bytes: usize) -> Result<(), LogicError> {
        *left = left
            .checked_sub(bytes as u64)
            .ok_or(LogicError::TooMuch(Limit::Documents))?;
        Ok(())
    }

    /// `bytes` of text are about to be looked through
    pub fn look(&mut self, bytes: usize) -> Result<(), LogicError> {
        Work::take(&mut self.looked, bytes)
    }

    /// Whether `bytes` of a document's catalogue entry may be copied once more; taken where they may
    pub(super) fn room(&mut self, bytes: usize) -> bool {
        Work::take(&mut self.repeated, bytes).is_ok()
    }

    /// `bytes` are about to be copied
    pub fn copy(&mut self, bytes: usize) -> Result<(), LogicError> {
        Work::take(&mut self.copied, bytes)
    }
}

/// About what a copy of a value takes, in bytes
pub(super) fn weight(value: &Value) -> usize {
    let own = size_of::<Value>();
    match value {
        Value::Str(text) => own + text.len(),
        Value::Int(Int::Big(digits)) => own + digits.len(),
        Value::Array(items) => own + items.iter().map(weight).sum::<usize>(),
        Value::Object(map) => {
            let held = map
                .iter()
                .map(|(key, item)| size_of::<Value>() + key.len() + weight(item));
            own + held.sum::<usize>()
        }
        _ => own,
    }
}

/// The whole number a value is equal to, as Python's `==` has it: 5, 5.0, and `true` for 1
pub(super) fn whole(value: &Value) -> Option<i64> {
    match value {
        Value::Int(Int::Small(n)) => Some(*n),
        Value::Bool(b) => Some(i64::from(*b)),
        Value::Float(x) | Value::Decimal(x, _) if x.fract() == 0.0 => {
            // read back from its digits, so that no number past an i64 is cut to one
            format!("{x:.0}").parse().ok()
        }
        _ => None,
    }
}

/// `a == b` of two stored values
pub(super) fn equal(a: &Value, b: &Value) -> bool {
    match (a, b) {
        (Value::Str(a), Value::Str(b)) => a == b,
        (Value::Null, Value::Null) => true,
        (Value::Array(a), Value::Array(b)) => {
            a.len() == b.len() && a.iter().zip(b).all(|(a, b)| equal(a, b))
        }
        (Value::Object(a), Value::Object(b)) => {
            a.len() == b.len()
                && a.iter()
                    .all(|(key, a)| b.get(key).is_some_and(|b| equal(a, b)))
        }
        (Value::Int(a), Value::Int(b)) => a == b,
        _ => match (number(a), number(b)) {
            (Some(a), Some(b)) => a == b,
            _ => false,
        },
    }
}

fn number(value: &Value) -> Option<f64> {
    match value {
        Value::Bool(b) => Some(f64::from(u8::from(*b))),
        Value::Int(n) => n.to_f64(),
        Value::Float(x) | Value::Decimal(x, _) => Some(*x),
        _ => None,
    }
}
