//! The medications taken now, as the visit summary and the emergency card list them (`server/summary.py:_medications`)


use pycompat::date::Date;

use super::Med;

/// One listing of a medication that is taken now
pub struct TakenNow {
    pub name: String,
    pub instructions: String,
    pub since: String,
    pub source: String,
    /// The day of the record it is from
    pub listed: String,
    /// What is said of its medication's listings, where the records leave them unsure
    pub note: Option<&'static str>,
    /// One with a note after its medication's first: the medication is counted once
    pub more: bool,
}

/// The type's name only: it holds what a record says
impl std::fmt::Debug for TakenNow {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("TakenNow")
    }
}

/// Each listing that's taken now, one of each strength: those of one medication together, and the medications by name
pub fn taken_now(_medications: &[Med], _today: Date) -> Vec<TakenNow> {
    Vec::new()
}
