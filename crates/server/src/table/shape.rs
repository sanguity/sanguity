//! What a JSON body and a path must hold, and what is said of what does not: FastAPI's answers, word for word.
//!
//! [`came`] reads a body by its content type, and [`read`] its JSON. Work and memory are bounded by the size of what was
//! sent, which the listener limits.

use pycompat::json::Value;

use crate::fail::Fail;

/// A body's fields
pub struct Shape {
    pub fields: &'static [Field],
    /// The body may be left out altogether
    pub absent: bool,
}

/// One field
pub struct Field {
    pub name: &'static str,
    pub is: Is,
    pub needed: bool,
}

/// What a field holds
pub enum Is {
    Text {
        most: usize,
    },
    Int {
        from: i64,
        to: i64,
    },
    Number,
    Yes,
    Day,
    List(&'static Is, usize),
    Map,
    Any,
    One(&'static [&'static str]),
    Inner(&'static Shape),
    /// That, or null
    Null(&'static Is),
}

/// A route's body as it came
pub enum Came {
    /// None, or an empty one
    Nothing,
    Json(Value),
    /// One whose content type isn't JSON, which no shape takes
    Other,
}

// ---------------------------------------------------------------- reading

/// Refuses a body nested past 100 levels. Asked before anything reads the body, whatever its content type
pub fn nested(body: &[u8]) -> Result<(), Fail> {
    let _ = body; // weakened: only names it
    Err(Fail::later())
}

/// A body by its content type, the header as it was sent
pub fn came(kind: Option<&[u8]>, body: &[u8]) -> Result<Came, Fail> {
    let _ = (kind, body); // weakened: only names it
    Err(Fail::later())
}

/// The value of a JSON body, as Python's `json.loads` reads its bytes: UTF-8, UTF-16 or UTF-32, with a byte-order mark or
/// without.
///
/// Text with a lone surrogate, which a Rust string can't hold, has a [`Value::Decimal`] in its place, which nothing else
/// in the value is, for [`hold`] to know it by. So the value is for nothing but [`hold`]
pub fn read(body: &[u8]) -> Result<Value, Fail> {
    let _ = body; // weakened: only names it
    Err(Fail::later())
}
