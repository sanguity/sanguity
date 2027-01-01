//! Family history

use super::{Out, Page};
use crate::import::{Budget, Stop};

/// The document's family history into `out`: one entry for each relative
pub fn family(_page: &Page, _out: &mut Out, _b: &mut Budget) -> Result<(), Stop> {
    Ok(())
}
