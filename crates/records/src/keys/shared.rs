//! What more than one of the key modules does the same way, each rule once. Frozen with the keys made of them.
//!
//! Rules that look alike and aren't the same stay where they are used.

use std::borrow::Cow;

use pycompat::json::{Int, Value, py_str};
use sha2::{Digest, Sha256};

use super::source::Field;

/// Python's `str(f)`
pub(super) fn said<'a>(f: &Field<'a>) -> Cow<'a, str> {
    match f {
        Field::Null => Cow::Borrowed("None"),
        Field::Text(s) => Cow::Borrowed(s),
        Field::Json(Value::Str(s)) => Cow::Borrowed(s),
        Field::Json(v) => Cow::Owned(py_str(v)),
    }
}

/// Whether Python takes the value for false
pub(super) fn falsy(v: &Value) -> bool {
    match v {
        Value::Null => true,
        Value::Bool(b) => !b,
        Value::Int(n) => *n == Int::Small(0),
        Value::Float(x) | Value::Decimal(x, _) => *x == 0.0,
        Value::Str(s) => s.is_empty(),
        Value::Array(items) => items.is_empty(),
        Value::Object(map) => map.is_empty(),
    }
}

/// `f or ""`
pub(super) fn or_empty<'a>(f: &Field<'a>) -> Field<'a> {
    match f {
        Field::Null => Field::Text(""),
        Field::Json(v) if falsy(v) => Field::Text(""),
        other => *other,
    }
}

/// `str(v or "")`, of a value that may be absent
pub(super) fn said_or_empty(v: Option<&Value>) -> Cow<'_, str> {
    said(&or_empty(&v.map_or(Field::Null, Field::Json)))
}

/// Two hex digits a byte
pub(super) fn hex(bytes: impl IntoIterator<Item = u8>) -> String {
    bytes
        .into_iter()
        .map(|byte| format!("{byte:02x}"))
        .collect()
}

/// The first `digits` hex digits of the SHA-256 of `text`
pub(super) fn sha(text: &[u8], digits: usize) -> String {
    let mut out = hex(Sha256::digest(text));
    out.truncate(digits);
    out
}
