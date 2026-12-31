//! A value's number and comparator. Not yet written.

/// Whether a comma is the decimal mark, where that is known
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum DecimalComma {
    Yes,
    No,
    Unknown,
}

/// A number, and whether it prints as a whole one
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Number {
    pub value: f64,
    pub whole: bool,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Comparator {
    None,
    Below,
    AtMost,
    Above,
    AtLeast,
}

/// A value taken apart: what stands before its number, the number, and what follows
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct ValueParts<'a> {
    pub comparator: &'a str,
    pub number: &'a str,
    pub rest: &'a str,
    /// Nothing stands between the number and the rest
    pub touching: bool,
}

pub fn number_text(_s: &str, _c: DecimalComma) -> Option<Number> {
    None
}

pub fn comparator(_s: &str) -> Comparator {
    Comparator::None
}

pub fn value_parts(_s: &str) -> Option<ValueParts<'_>> {
    None
}

/// Whether a number is written in thousands, or can be: "1,250", "1.250.000" (0.4.2's `_GROUPED`)
pub fn grouped(_s: &str) -> bool {
    false
}

/// The decimal mark a printed number shows, if it does
pub fn decimal_mark(_printed: &str) -> Option<char> {
    None
}
