//! A scan's pages of words, and the results read from them
//!
//! What goes in ([`Ask::scan`](crate::import::Ask::scan)) is what text recognition made of a document: {"pages":
//! [{"source", "lines", "marks", "none"}], "count", "capped", "minutes"}. What comes out
//! ([`Read::scan`](crate::import::Read::scan)) is what was read of it: {"rows", "unread", "report"}.

use std::fmt;

use pycompat::json::Value;

/// A scan's words going in, or its rows coming out: a value of the shape said above
#[derive(Clone, PartialEq)]
pub struct Scan(Value);

impl Scan {
    /// A scan as it was handed over, where it is an object
    pub fn rebuild(value: &Value) -> Option<Scan> {
        matches!(value, Value::Object(_)).then(|| Scan(value.clone()))
    }

    pub fn value(&self) -> &Value {
        &self.0
    }
}

impl fmt::Debug for Scan {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Scan")
    }
}
