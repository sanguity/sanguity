//! Which importer reads an upload, and its answer checked

use std::collections::{BTreeMap, BTreeSet};
use std::fmt;

use super::{Choice, Rel};

mod refusal;

pub use refusal::RegistryRefusal;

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
}

/// Counts, no names
impl fmt::Debug for Given {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("Given")
            .field("choose", &self.choose.len())
            .field("reported", &self.reported.len())
            .field("zips", &self.zips.len())
            .field("offered", &self.offered.len())
            .finish()
    }
}
