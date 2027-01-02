//! Insurance cards: each health plan, what its card says and a photo of each side
//!
//! A member ID is as good as a password at a front desk: an activity line says that a plan was added, changed or
//! removed, or which side a photo is of, and never its name or a number of it.

use std::io;

use pycompat::json::Object;
use store::rows::ProfileId;

use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Done, later};

/// A side of a card
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Side {
    Front,
    Back,
}

/// A photo as it was kept
#[derive(Debug, PartialEq, Eq)]
pub struct Photo {
    /// jpeg, png or webp
    pub kind: &'static str,
    pub bytes: u64,
    /// What was taken out of it, in words
    pub removed: Vec<&'static str>,
}

// ------------------------------------------------------------ the plans

/// The profile's plans, in the order they were added: each with its fields, its version, and for each side the kind of
/// its photo. What one whose body can't be read says is as if it said nothing
pub fn listing(_d: &Desk, _c: &Call<'_>, _p: ProfileId) -> Result<Vec<Object>, ActionError> {
    later()
}

/// Adds a plan, and gives its number
pub fn add(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _fields: &Object,
) -> Result<Done<i64>, ActionError> {
    later()
}

/// Replaces what a plan says; its photos stay. `was`: the version the page showed. Where `fields` say nothing of
/// `appeals`, as a page from before that field does, the plan's stay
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

/// Removes a plan and its photos, their files once that is saved
pub fn remove(_d: &Desk, _c: &Call<'_>, _p: ProfileId, _id: i64) -> Result<Done<()>, ActionError> {
    later()
}

// ------------------------------------------------------------ the photos

/// Puts a photo on a side of a plan's card, in place of the one there, whose file goes once that is saved. `from` is
/// the picture, read no further than a byte past the most a photo may be
pub fn photo(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _id: i64,
    _side: Side,
    _from: &mut dyn io::Read,
) -> Result<Done<Photo>, ActionError> {
    later()
}

/// Takes the photo off a side of a plan's card, its file once that is saved
pub fn photo_off(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _id: i64,
    _side: Side,
) -> Result<Done<()>, ActionError> {
    later()
}
