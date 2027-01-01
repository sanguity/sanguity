//! Decimal arithmetic as Python's `decimal` does it in its default context: 28 digits, half to even.

use std::cmp::Ordering;
use std::fmt;
use std::hash::{Hash, Hasher};

/// Where a dropped half goes
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Round {
    /// `ROUND_HALF_EVEN`
    HalfEven,
    /// `ROUND_HALF_UP`: away from zero
    HalfUp,
}

/// A finite `decimal.Decimal`. Equal, and ordered, by value.
#[derive(Clone)]
pub struct Dec;

impl Dec {
    /// `Decimal(text)` of a number in ASCII digits, every digit kept; None for anything else
    pub fn parse(_text: &str) -> Option<Dec> {
        None
    }

    /// `Decimal(repr(x))`; None where x isn't finite
    pub fn of_repr(_x: f64) -> Option<Dec> {
        None
    }

    /// `Decimal(x)`, every digit of the float; None where x isn't finite
    pub fn of_f64(_x: f64) -> Option<Dec> {
        None
    }

    /// `Decimal(10) ** n`
    pub fn pow10(_n: i32) -> Option<Dec> {
        None
    }

    /// `self + other`; None where Python raises, as in the others
    pub fn add(&self, _other: &Dec) -> Option<Dec> {
        None
    }

    pub fn sub(&self, _other: &Dec) -> Option<Dec> {
        None
    }

    pub fn mul(&self, _other: &Dec) -> Option<Dec> {
        None
    }

    pub fn div(&self, _other: &Dec) -> Option<Dec> {
        None
    }

    /// `+self`: rounded as the context rounds
    pub fn plus(&self) -> Option<Dec> {
        None
    }

    /// `quantize` to this many places (negative: tens, hundreds) in a context with digits to spare
    pub fn quantize(&self, _places: i32, _round: Round) -> Option<Dec> {
        None
    }

    /// `float(self)`
    pub fn to_f64(&self) -> f64 {
        0.0
    }

    /// `format(self, "f")`
    pub fn plain(&self) -> String {
        String::new()
    }
}

impl PartialEq for Dec {
    fn eq(&self, other: &Dec) -> bool {
        self.cmp(other) == Ordering::Equal
    }
}

impl Eq for Dec {}

impl PartialOrd for Dec {
    fn partial_cmp(&self, other: &Dec) -> Option<Ordering> {
        Some(self.cmp(other))
    }
}

impl Ord for Dec {
    fn cmp(&self, _other: &Dec) -> Ordering {
        Ordering::Equal
    }
}

impl Hash for Dec {
    fn hash<H: Hasher>(&self, _state: &mut H) {}
}

/// The type's name only: a number here is part of a record
impl fmt::Debug for Dec {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Dec")
    }
}
