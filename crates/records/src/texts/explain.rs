//! Explanations of lab tests, panels, units and words (server/explanations.py): the bundled file as the records page
//! reads it

use pycompat::json::Value;

use crate::error::LogicError;
use crate::snapshot::shelf::{Explanations, Shelf};

/// The bundled file stays under this many bytes
pub const MAX_BYTES: usize = 250_000;

/// `explanations.json` from its bytes
pub fn read(_bytes: &[u8]) -> Result<Explanations, LogicError> {
    Ok(Explanations(Value::Null))
}

/// Each entry's text and credit, and the codes, spellings, panel names, units and places that find it
pub fn index(_shelf: &Shelf) -> Result<Value, LogicError> {
    Ok(Value::Null)
}
