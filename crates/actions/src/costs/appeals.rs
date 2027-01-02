//! Appeals of claims and disputes of bills: a person's own record of each level, and the dates given to it
//!
//! An appeal is of a claim, kept by its key, or of one of the bills typed here, by its number. The dates that follow
//! are worked out from the rule picked as the records are read.

use pycompat::json::Object;
use store::rows::ProfileId;

use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Done, later};

// ------------------------------------------------------------ what a person does

/// A new appeal of a claim or dispute of a bill, or one that was removed put back
#[derive(Default)]
pub struct New<'a> {
    /// The form's fields: `of`, `rule`, `level`, `status`, `care`, `days`, `outcome`, `denied`, `filed`, `decided`,
    /// `prev`, `amount`, `ref` and `note`
    pub fields: Object,
    /// The claim's event, for an appeal of a claim
    pub claim: Option<i64>,
    /// The bill's number, for a dispute of a bill
    pub bill: Option<i64>,
    /// The documents one put back was linked to, by their ids
    pub links: &'a [String],
    /// The number one put back had: the level after it names it again
    pub again: Option<i64>,
    /// Whether its words show in the person's own calendar feed, as they did before it was removed
    pub show: bool,
}

/// An appeal removed: what it was, for its undo ([`add`])
pub struct Removed {
    /// Its fields but its claim, and never who chose its words for a feed
    pub was: Object,
    /// Whether who removed it had chosen its words for their own feed
    pub show: bool,
    /// The documents that were linked to it
    pub links: Vec<String>,
}

/// Adds an appeal of a claim or a dispute of a bill, and gives its number
pub fn add(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _new: &New<'_>,
) -> Result<Done<i64>, ActionError> {
    later()
}

/// Replaces the fields of an appeal; its claim or its bill stays, and whose feeds show its words. `was`: the version
/// the page showed
pub fn change(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _id: i64,
    _fields: &Object,
    _was: Option<&str>,
) -> Result<Done<()>, ActionError> {
    later()
}

/// Removes an appeal and its links to documents, which stay
pub fn remove(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _id: i64,
) -> Result<Done<Removed>, ActionError> {
    later()
}

/// Shows the words of an appeal in the person's own calendar feed, or doesn't; whoever sees the profile chooses their
/// own. `others` false from an owner ends everyone else's choice
pub fn show(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _id: i64,
    _show: bool,
    _others: Option<bool>,
) -> Result<Done<()>, ActionError> {
    later()
}
