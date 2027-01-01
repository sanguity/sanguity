//! A resource's values, as 0.4.2's `importers/fhir.py` reads them. A part that isn't shaped as FHIR's, where 0.4.2
//! fails on it, is [`FhirRefusal::Shape`].

use std::borrow::Cow;

use pycompat::json::{Object, Value};

use super::FhirRefusal;
use crate::labs::number::Number;

/// The text of nothing
static EMPTY: Value = Value::Str(String::new());

/// Readable text of a CodeableConcept, a bare Coding or a string: a value that counts as true in Python, or ""
pub fn text_of(_cc: &Value) -> Result<&Value, FhirRefusal> {
    Ok(&EMPTY)
}

/// [`text_of`] as text, "" where it isn't shaped as FHIR's concepts are
pub fn said(_cc: &Value) -> String {
    String::new()
}

/// The codes of a concept's codings, of one system where that is given
pub fn codes<'a>(_cc: &'a Value, _system: Option<&str>) -> Result<Vec<&'a Value>, FhirRefusal> {
    Ok(Vec::new())
}

/// A FHIR number: a JSON number, or one written as text
pub fn num(_x: &Value) -> Option<Number> {
    None
}

/// A value as it is shown: a decimal as the file wrote it, but for an exponent
pub fn fmt(_x: &Value) -> String {
    String::new()
}

/// The first letter upper case, and "-" a space
pub fn cap(_s: &str) -> String {
    String::new()
}

/// A clinicalStatus or verificationStatus: a concept, or a plain string
pub fn status_of(_x: &Value) -> Result<String, FhirRefusal> {
    Ok(String::new())
}

/// A date, dateTime or instant in the form `data.json` uses; none, and noted in `seen`, for one that isn't on the
/// calendar
pub fn iso(_s: &Value, _seen: &mut Vec<String>) -> Option<String> {
    None
}

/// A resource's name: a text, or the first of its HumanNames; "" without one
pub fn human(_n: &Value) -> String {
    String::new()
}

/// An Observation's value, or a component's
pub struct Amount<'a> {
    /// The value, where it is a number
    pub number: Option<Number>,
    /// A `valueInteger` that is no number, which 0.4.2 keeps as the value
    pub other: Option<&'a Value>,
    /// The value as reported: a text, but for a concept that holds something else, on which 0.4.2 fails once it
    /// reads it as a text
    pub reported: Cow<'a, Value>,
    /// The unit, "" for none
    pub unit: &'a Value,
}

pub fn value(_o: &Object) -> Result<Amount<'_>, FhirRefusal> {
    Ok(Amount {
        number: None,
        other: None,
        reported: Cow::Owned(Value::Str(String::new())),
        unit: &EMPTY,
    })
}
