//! Conditions and allergies: what the records say, as `server/problems.py` reads the problem list. A status is given as
//! the record words it.

use pycompat::json::Value;

use crate::snapshot::records::{Map, Records};

/// A severity's or criticality's words without what the code lists add: "Severe (severity modifier)" and "Severe
/// severity" are "Severe", "High criticality" and "CRITH" "High"
pub fn plain(_words: &str) -> String {
    String::new()
}

/// Whether a severity's words say severe or worse
pub fn grave(_severity: &str) -> bool {
    false
}

/// Whether a criticality's words say high
pub fn high(_criticality: &str) -> bool {
    false
}

/// Whether words say how bad, on either scale
pub fn graded(_words: &str) -> bool {
    false
}

/// Whether words can't be put in order beside ones that are [`graded`]
pub fn unranked(_words: &str) -> bool {
    false
}

/// "also recorded as resolved (Hospital B)", for a listed allergy other records say has ended; else ""
pub fn ended_words(_allergy: &Map) -> String {
    String::new()
}

/// "No Known Allergies (noted: Hives with penicillin)": an allergy's name with why it's listed, the note cut to `most`
/// characters
pub fn noted(_name: &str, _note: &str, _most: usize) -> String {
    String::new()
}

/// Whether a record that says none is known is listed for something beside that, or though its words say so
pub fn listed_though_none_known(_record: &Map) -> bool {
    false
}

/// The problem list's rows for the page: each allergy's whose words or code say that none is known with "noneKnown",
/// whether it says only that, and one that says more with its note as "noted". Any other has neither.
pub fn marked(_rows: &[Value]) -> Vec<Value> {
    Vec::new()
}

/// Whether any record that isn't ended or taken back may be of an allergy: an allergy record that doesn't only say none
/// is known, or a condition named as one
pub fn has_allergy(_records: &Records) -> bool {
    false
}

/// The SNOMED CT code for an allergy record whose whole words say none is known, of all kinds or of one; None where
/// they say anything else or more, or the record was taken back
pub fn none_code(_record: &Map) -> Option<&'static str> {
    None
}

/// What the records say there are no known allergies of, with the sources, one for each kind
pub fn none_known(_records: &Records) -> Vec<(String, Vec<String>)> {
    Vec::new()
}

/// The records' allergies, one for each substance, sorted by name. One whose records are all resolved or inactive is
/// left out; beside one that isn't, theirs count as well.
pub fn allergies(_records: &Records) -> Allergies {
    Allergies::default()
}

/// Every condition the records list `{name, status, since, source, active}`, current ones first, then by name. Merged
/// by name; where records disagree on the status, each is given with the sources that give it.
pub fn all(_records: &Records) -> Vec<Value> {
    Vec::new()
}

/// The allergies listed, and what the records of none known say
#[derive(Default)]
pub struct Allergies {
    pub listed: Vec<Value>,
    /// The words of the records saying there are none; empty where none does
    pub none: String,
    /// The sources of the last of those
    pub source: String,
}

/// The type's name only: it holds what a record says
impl std::fmt::Debug for Allergies {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Allergies")
    }
}
