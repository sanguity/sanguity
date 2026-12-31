//! Reference ranges and flags. Not yet written.

use super::number::{Comparator, DecimalComma, Number};

/// Whether the limit itself is outside the range
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Edge {
    None,
    Below,
    Above,
}

impl Edge {
    /// As written beside a limit: "<", ">" or ""
    pub fn sign(self) -> &'static str {
        ""
    }
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Bounds {
    pub lo: Option<Number>,
    pub hi: Option<Number>,
    pub edge: Edge,
}

/// A range without what surrounds it
pub fn bare_range(s: &str) -> &str {
    s
}

pub fn range_part(_s: &str, _c: DecimalComma) -> (String, String) {
    (String::new(), String::new())
}

/// A range's limits, and its edge: [`Edge::Below`] where a high leaves its own out, [`Edge::Above`] where a low does
pub fn range_text(_s: &str, _c: DecimalComma) -> (Option<Number>, Option<Number>, Edge) {
    (None, None, Edge::None)
}

pub fn range_edge(_s: &str, _lo: Option<Number>, _hi: Option<Number>, _c: DecimalComma) -> Edge {
    Edge::None
}

pub fn flag_word(_s: &str) -> String {
    String::new()
}

pub fn flag_known(_w: &str) -> bool {
    false
}

pub fn flag_words(_words: &[&str]) -> Option<String> {
    None
}

/// The flag of a result's event
pub fn report_flag(_said: &str, _x: Option<Number>, _b: &Bounds, _c: Comparator) -> String {
    String::new()
}

/// The flag kept for a result's row and point
pub fn kept_flag(_said: &str, _x: Option<Number>, _b: &Bounds, _c: Comparator) -> String {
    String::new()
}
