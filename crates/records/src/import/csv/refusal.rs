//! Why an upload of spreadsheets no importer recognises can't be read. Not yet written.

use crate::import::{Ask, Budget, Files, Refusal, Stop};

pub fn refusal(_f: &Files, _a: &Ask, _b: &mut Budget) -> Result<Option<Refusal>, Stop> {
    Ok(None)
}
