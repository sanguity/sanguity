//! JSON files of an upload, within their limits

use pycompat::json::{JsonError, Value};

use crate::import::{Budget, Open, Rel, Stop};

mod refusal;

pub use pycompat::json::NonFinite;
pub use refusal::JsonRefusal;

/// How a number with a fraction or an exponent is kept
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Floats {
    /// [`Value::Float`]
    Plain,
    /// [`Value::Decimal`], with the file's own text, as FHIR's keys and display need
    AsWritten,
}

/// What a file's estimate is counted with
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Counted {
    /// The upload's other JSON, as 0.4.2's `load_json` given `spent`
    WithUpload,
    /// Nothing else, as without it: the file is held to the limit by itself
    Alone,
}

/// A JSON text read
#[derive(Clone, Debug, PartialEq)]
pub struct Loaded {
    pub value: Value,
    /// Numbers no browser reads, left out
    pub left_out: u32,
    /// A lone surrogate became U+FFFD in a text or a key
    pub mended: bool,
}

/// What [`lines`] didn't take
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Lines {
    /// Lines that aren't JSON
    pub skipped: u32,
    /// Lines nested past the limit
    pub deep: u32,
    /// Numbers no browser reads
    pub left_out: u32,
    /// A lone surrogate became U+FFFD in a line that was read
    pub mended: bool,
}

/// The JSON file read whole, as 0.4.2's `load_json` does. Its estimated memory is counted on `b` as `counted` says, and
/// what the value takes stays held.
pub fn load(
    _rel: &Rel,
    _file: &dyn Open,
    _non_finite: NonFinite,
    _floats: Floats,
    _counted: Counted,
    _b: &mut Budget,
) -> Result<Loaded, Stop> {
    Ok(Loaded {
        value: Value::Null,
        left_out: 0,
        mended: false,
    })
}

/// A JSON text already read, as 0.4.2's `json_loads` does: how deep it nests is limited, and its estimate is the
/// caller's to count
pub fn loads(
    _rel: &Rel,
    _text: &str,
    _non_finite: NonFinite,
    _floats: Floats,
    _b: &mut Budget,
) -> Result<Loaded, Stop> {
    Ok(Loaded {
        value: Value::Null,
        left_out: 0,
        mended: false,
    })
}

/// An NDJSON file, each line's value given to `each` as it is read, which answers whether it keeps it. A line that isn't
/// JSON or nests too deep is counted and passed over.
pub fn lines(
    _rel: &Rel,
    _file: &dyn Open,
    _non_finite: NonFinite,
    _floats: Floats,
    _b: &mut Budget,
    _each: &mut dyn FnMut(Value, &mut Budget) -> Result<bool, Stop>,
) -> Result<Lines, Stop> {
    Ok(Lines::default())
}

/// 0.4.2's `json_cost`: its estimate of what a JSON text takes once loaded
pub fn cost(_text: &[u8]) -> u64 {
    0
}

/// `str()` of the exception Python raises on `text`, which [`pycompat::json::read`] refused with `error`
pub fn error_words(_error: &JsonError, _text: &str) -> String {
    String::new()
}
