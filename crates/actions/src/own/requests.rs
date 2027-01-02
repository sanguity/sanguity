//! Records requests

use pycompat::json::Object;
use store::rows::ProfileId;
use store::tx::Write;

use super::back::Back;
use super::{Part, Removed};
use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Done, later};

/// Adds a request, or puts back one that was removed with the documents it was linked to. `fields` are the form's, as
/// they are sent, and what [`remove`] gave
pub fn add(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _fields: &Object,
    _links: &[String],
) -> Result<Done<i64>, ActionError> {
    later()
}

/// Replaces a request's fields, all of them. `was`: the version the page showed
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

/// Links a request to the import that brought its records, or to none. Linked, one still waited for is received, on the
/// import's day where it has no day of its own
pub fn link(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _id: i64,
    _import: Option<i64>,
) -> Result<Done<()>, ActionError> {
    later()
}

/// Removes a request, and its links to documents with it
pub fn remove(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _id: i64,
) -> Result<Done<Removed>, ActionError> {
    later()
}

/// The requests of an export's data, each as it is kept. Needs no database: for an upload before its review too
pub(crate) fn check_back<'a>(
    _c: &Call<'_>,
    _data: &'a Object,
) -> Result<Vec<Part<'a>>, ActionError> {
    later()
}

/// Puts back an export's requests, without their imports, which are another install's
pub(crate) fn load_back(
    _w: &Write<'_>,
    _back: &mut Back<'_>,
    _given: &[Part<'_>],
) -> Result<(), ActionError> {
    later()
}
