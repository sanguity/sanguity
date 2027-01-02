//! Family history a person writes, and what they hide of the records'

use pycompat::json::Object;
use store::rows::ProfileId;
use store::tx::Write;

use super::back::Back;
use super::{Part, unsaid};
use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Done, later};

/// An entry of the person's own, by its row and its key
pub struct Own {
    pub id: i64,
    pub key: String,
}

/// An entry removed: what it was, in the fields [`add`] takes, its key with them
pub struct Gone {
    pub key: String,
    pub was: Object,
}

unsaid!(Own, Gone);

/// Adds an entry of the person's own, or with `key` puts back the one that had it
pub fn add(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _fields: &Object,
    _key: Option<&str>,
) -> Result<Done<Own>, ActionError> {
    later()
}

/// Replaces the fields of an entry of the person's own. `was`: the version the page showed
pub fn change(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _id: i64,
    _fields: &Object,
    _was: Option<&str>,
) -> Result<Done<Own>, ActionError> {
    later()
}

/// Removes an entry of the person's own
pub fn remove(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _id: i64,
) -> Result<Done<Gone>, ActionError> {
    later()
}

/// Hides an entry of the records', or shows it again: its records stay as they are. Gives the hiding's row, none once
/// it is shown
pub fn hide(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _key: &str,
    _hidden: bool,
) -> Result<Done<Option<i64>>, ActionError> {
    later()
}

/// The family history of an export's data, each row as it is kept. Needs no database: for an upload before its review
/// too
pub(crate) fn check_back(_data: &Object) -> Result<Vec<Part<'_>>, ActionError> {
    later()
}

/// Puts back an export's family history of one's own and its hidings of the records': one whose key is here is here
/// already
pub(crate) fn load_back(
    _w: &Write<'_>,
    _back: &mut Back<'_>,
    _given: &[Part<'_>],
) -> Result<(), ActionError> {
    later()
}
