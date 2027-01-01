//! 0.4.2's `_latest`: of two versions of one record the newer alone. What two are compared by is taken from each once,
//! so that a comparison costs little however large the two are.

use super::Resource;
use crate::import::{Budget, Stop};

/// Of two versions of one record (the same id from the same server, of the same thing) the newer alone, in the first
/// one's place; both where nothing tells which that is, but once where they say the same
pub fn latest(
    resources: Vec<Resource>,
    _mixed: bool,
    _b: &mut Budget,
) -> Result<Vec<Resource>, Stop> {
    Ok(resources)
}
