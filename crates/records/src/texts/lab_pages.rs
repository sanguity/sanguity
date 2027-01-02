//! Links to a lab test's page (server/lab_pages.py): the bundled table as the records page reads it

use pycompat::json::Value;

use crate::error::LogicError;
use crate::snapshot::shelf::Shelf;

/// The pages, and each code's and spelling's page by its place in the list
pub fn index(_shelf: &Shelf) -> Result<Value, LogicError> {
    Ok(Value::Null)
}
