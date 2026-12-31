//! JSON and `str()` of a value, as Python reads and writes them.

use std::fmt;

use indexmap::IndexMap;

/// A JSON value as Python holds it: a whole number and a float stay apart, and an object keeps its keys' order. Its
/// `Debug` prints only the type's name, as it may hold a record's text.
#[derive(Clone, PartialEq)]
pub enum Value {
    Null,
    Bool(bool),
    Int(Int),
    Float(f64),
    /// A float and the text it was written as
    Decimal(f64, Box<str>),
    Str(String),
    Array(Vec<Value>),
    Object(IndexMap<String, Value>),
}

/// A whole number
#[derive(Clone, PartialEq)]
pub enum Int {
    Small(i64),
    /// One past an `i64`: its digits as Python prints them, sign kept
    Big(Box<str>),
}

/// What [`read`] made of a text
#[derive(Clone, PartialEq)]
pub struct Read {
    pub value: Value,
    /// A lone surrogate, which a Rust string can't hold, became U+FFFD somewhere in a string or a key
    pub mended: bool,
    /// An object, at any depth, held a key twice, or two keys that became one by mending
    pub repeated: bool,
}

#[derive(Clone, Copy, Debug)]
pub struct Options {
    /// How many arrays and objects may lie inside each other; never more than 512, whatever this says
    pub max_depth: usize,
    /// Whether a float keeps its text, as [`Value::Decimal`]
    pub keep_decimals: bool,
}

/// Why a text wasn't read
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Kind {
    /// Not JSON, as Python reads it
    Syntax,
    /// It starts with the byte order mark
    Mark,
    TooDeep,
    /// A whole number of over 4,300 digits
    LongInteger,
    /// A float of over 10,000 characters, which Python reads
    LongNumber,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct JsonError {
    pub kind: Kind,
    /// The character it was found at, counted from 0
    pub at: usize,
}

#[derive(Clone, Copy, Debug)]
pub struct Style {
    /// `ensure_ascii`
    pub ascii: bool,
    pub sort_keys: bool,
    /// `separators=(",", ":")`
    pub compact: bool,
}

impl fmt::Debug for Value {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Value")
    }
}

impl fmt::Debug for Int {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Int")
    }
}

impl fmt::Debug for Read {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Read")
    }
}

impl fmt::Display for JsonError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "JSON not read: {:?} at character {}", self.kind, self.at)
    }
}

impl std::error::Error for JsonError {}

/// Python's `json.loads(text)`
pub fn read(_text: &str, _o: &Options) -> Result<Read, JsonError> {
    Err(JsonError {
        kind: Kind::Syntax,
        at: 0,
    })
}

/// Python's `json.dumps(v)`
pub fn write(_v: &Value, _s: Style) -> String {
    String::new()
}

/// Python's `str(v)`
pub fn py_str(_v: &Value) -> String {
    String::new()
}
