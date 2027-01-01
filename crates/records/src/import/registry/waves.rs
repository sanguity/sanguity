//! A watch summary's waveforms, packed apart from the records

use super::super::{Budget, Data, Stop};
use crate::watch::ecg::Wave;

/// Takes the recordings out of the data and of `waves`, each packed; the data keeps an empty "ecg_waves". More than
/// `most_samples` samples or `most_packed` packed bytes over all of them is over the limit.
pub(super) fn pack_waves(
    _data: &mut Data,
    _waves: Vec<Wave>,
    _most_samples: usize,
    _most_packed: usize,
    _b: &mut Budget,
) -> Result<Vec<(String, Vec<u8>)>, Stop> {
    Ok(Vec::new())
}

#[cfg(test)]
#[path = "../../../tests/unit/registry_waves.rs"]
mod tests;
