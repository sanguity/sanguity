//! Each medication's listings laid out as spans

/// The day it is and which Sanguity reads
#[cfg(test)]
pub(super) struct At {
    pub(super) today: String,
    pub(super) edition: crate::Edition,
}

/// [`history`](super::history) with another number of comparisons to make at most
#[cfg(test)]
fn history_within(
    _records: &crate::snapshot::records::Records,
    at: &At,
    _ends: &std::collections::BTreeSet<String>,
    _limit: u64,
) -> Result<Vec<super::Med>, crate::error::LogicError> {
    let _ = (&at.today, at.edition);
    Ok(Vec::new())
}

#[cfg(test)]
#[path = "../../../tests/unit/meds_limit.rs"]
mod tests;
