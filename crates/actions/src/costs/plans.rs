//! Plan years and bills typed on Costs: a plan's deductible and out-of-pocket maximum from the day it starts, and what a
//! provider asks for a visit
//!
//! A plan year runs a year from its start, and two never overlap. A bill names its claim and its file by their keys, so
//! that it finds them again once their import comes back.

use pycompat::json::Object;
use store::rows::ProfileId;

use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Done, later};

// ------------------------------------------------------------ plan years

/// Adds a plan year, and gives its number
pub fn add_plan(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _fields: &Object,
) -> Result<Done<i64>, ActionError> {
    later()
}

/// Replaces a plan year. `was`: the version the page showed; a page that sends none is taken, as in 0.4.2
pub fn change_plan(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _id: i64,
    _fields: &Object,
    _was: Option<&str>,
) -> Result<Done<()>, ActionError> {
    later()
}

pub fn remove_plan(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _id: i64,
) -> Result<Done<()>, ActionError> {
    later()
}

// ------------------------------------------------------------ bills

/// A bill as it is sent
#[derive(Default)]
pub struct Bill {
    /// `service`, `provider`, `amount` and `due`, as they are typed
    pub fields: Object,
    /// The event of its claim; 0 for no claim yet, and below it or none for the claim worked out
    pub claim: Option<i64>,
    /// The import that holds its file, a document added just before
    pub file_import: Option<i64>,
    /// Whether it is to have no file; otherwise the one it had stays
    pub drop_file: bool,
}

/// Adds a bill, and gives its number
pub fn add_bill(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _bill: &Bill,
) -> Result<Done<i64>, ActionError> {
    later()
}

/// Replaces a bill. `was`: the version the page showed
pub fn change_bill(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _id: i64,
    _bill: &Bill,
    _was: Option<&str>,
) -> Result<Done<()>, ActionError> {
    later()
}

/// Removes a bill. Its file, a document of the records, stays
pub fn remove_bill(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _id: i64,
) -> Result<Done<()>, ActionError> {
    later()
}
