//! Which importer reads an upload, and its answer checked

use std::collections::{BTreeMap, BTreeSet};
use std::fmt;

use pycompat::date::Date;

use super::{Ask, Budget, Choice, Data, Files, Importer, Rel, Stop};

mod answer;
mod refusal;
mod waves;

pub use answer::{Answer, Done, Left, PhoneLeft, Problem, UsedMap};
pub use refusal::RegistryRefusal;

/// A best score below this means no importer matched
pub const THRESHOLD: f64 = 0.2;

/// What a read of an upload is given that is the registry's and no one importer's. The caller fills it from the job and
/// the profile; the registry hands the picked importer what is its own in an [`Ask`](super::Ask).
#[derive(Clone, Default)]
pub struct Given {
    /// By a payments format's name (`Flags::chooses`): the review's choice, or the one remembered from before
    pub choose: BTreeMap<String, Choice>,
    /// By importer: the lab names the profile's remembered choices keep as reported
    pub reported: BTreeMap<String, BTreeSet<String>>,
    /// By file: the zip it was unpacked from
    pub zips: BTreeMap<Rel, Rel>,
    /// Files already offered to be kept as documents
    pub offered: BTreeSet<Rel>,
    /// The columns of the spreadsheets are to be matched again
    pub match_again: bool,
    /// When each remembered column layout ([`Ask::saved`](super::Ask::saved)) was made, by its id
    pub created: BTreeMap<i64, String>,
}

/// Counts, no names
impl fmt::Debug for Given {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("Given")
            .field("choose", &self.choose.len())
            .field("reported", &self.reported.len())
            .field("zips", &self.zips.len())
            .field("offered", &self.offered.len())
            .field("match_again", &self.match_again)
            .finish()
    }
}

/// An importer and how sure it is
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Match {
    pub name: &'static str,
    pub score: f64,
}

/// What the picked importer is told: what of the caller's is its own, and nothing of another's
fn told(_importer: &Importer, a: &Ask, _given: &Given) -> Ask {
    a.clone()
}

/// Whether the read keeps payments although nothing was chosen
fn kept_unchosen(_data: &Data) -> bool {
    false
}

/// The importer for these files, and after it those as sure as it is; none where no importer matched
pub fn find(_files: &Files, _a: &Ask, _b: &mut Budget) -> Result<Vec<Match>, Stop> {
    Ok(Vec::new())
}

/// An upload read with the importer `chosen`, or with the one [`find`] picks. `found` is told which importer it is
/// before that reads the files.
pub fn read(
    _files: &Files,
    _chosen: Option<&str>,
    _given: &Given,
    _a: &Ask,
    _b: &mut Budget,
    _found: &mut dyn FnMut(&'static str),
) -> Result<Answer, Stop> {
    Ok(Answer::Unknown)
}

/// Every importer and how sure it is of these files, best first, ties in the order of their names
pub fn scores(_files: &Files, _a: &Ask, _b: &mut Budget) -> Result<Vec<Match>, Stop> {
    Ok(Vec::new())
}

/// The review's note on lab results dated after the day after `today`
pub fn ahead_of_today(_data: &Data, _today: Date) -> Option<String> {
    None
}

#[cfg(test)]
#[path = "../../tests/unit/registry_told.rs"]
mod tests;
