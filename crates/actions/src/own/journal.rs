//! Journal entries, their photos and the spots they are of

use std::io::{self};

use pycompat::json::{Object, Value};
use records::read::photo::{self};
use store::rows::ProfileId;
use store::tx::Write;
use zeroize::Zeroizing;

use super::back::Back;
use super::{Part, unsaid};
use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Done, later};

// ------------------------------------------------------------ the entries

/// Adds an entry. `fields` are the form's, as they are sent: `kind`, `t`, `title`, `severity`, `note`, `med`, `where`,
/// `group`, `photos` (each `id`, `alt` and the name of its `spot`), `mood` and `energy`
pub fn add(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _fields: &Object,
) -> Result<Done<i64>, ActionError> {
    later()
}

/// Adds the symptoms of a group logged at once, each an entry of its own, all of them or none. `fields`: `group`, `t`,
/// `note` and `items`, each with a `title`, a `severity` and `where`
pub fn add_group(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _fields: &Object,
) -> Result<Done<Vec<i64>>, ActionError> {
    later()
}

/// Replaces an entry with `fields`, all of them, as [`add`] takes them. The photos it names no more are deleted. `was`:
/// the version the page showed; with none it isn't held to one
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

/// Removes an entry with its photos, whose files go once that is saved, and its links to documents. `was`: as for
/// [`change`]
pub fn remove(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _id: i64,
    _was: Option<&str>,
) -> Result<Done<()>, ActionError> {
    later()
}

/// The entries as they are listed, oldest first, each with its version; those of `ids` alone where some are given
pub fn entries(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _ids: Option<&[i64]>,
) -> Result<Vec<Value>, ActionError> {
    later()
}

/// The medications an entry can be linked to, by name
pub fn medications(_d: &Desk, _c: &Call<'_>, _p: ProfileId) -> Result<Vec<String>, ActionError> {
    later()
}

// ------------------------------------------------------------ its photos

/// A photo that waits for its entry
pub struct Photo {
    pub id: i64,
    /// `jpeg`, `png` or `webp`
    pub kind: &'static str,
    pub bytes: i64,
    /// What was taken out of it, in words
    pub removed: Vec<&'static str>,
}

/// A photo an entry lists, and its media type
pub struct Shown {
    pub data: Vec<u8>,
    pub media: &'static str,
}

unsaid!(Photo, Shown);

/// Reads a picture, no further than a byte past `most`, which is refused. `length`: as the request says it, refused
/// before anything is read
pub(crate) fn read_picture(
    _length: Option<u64>,
    _from: &mut dyn io::Read,
    _most: u64,
) -> Result<Zeroizing<Vec<u8>>, ActionError> {
    later()
}

/// A picture without where it was taken and its other notes, as the program's helper gives it. What it gives is looked
/// at again here: a picture of another kind, or one with anything left to take out, is refused. Never under the write
/// lock
pub(crate) fn without_notes(
    _d: &Desk,
    _data: Zeroizing<Vec<u8>>,
) -> Result<photo::Taken, ActionError> {
    later()
}

/// Takes a photo for an entry about to be saved, which then names it. `from` is read no further than a byte past the
/// most a photo may be ([`Desk::set_photo_most`]); `length` is what the request says it is
pub fn add_photo(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _length: Option<u64>,
    _from: &mut dyn io::Read,
) -> Result<Done<Photo>, ActionError> {
    later()
}

/// A photo an entry lists
pub fn photo(_d: &Desk, _c: &Call<'_>, _p: ProfileId, _id: i64) -> Result<Shown, ActionError> {
    later()
}

// ------------------------------------------------------------ the spots

/// Calls a spot something else, never what another is called. Gives the entries whose photos are of it
pub fn rename_spot(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _spot: i64,
    _name: &str,
) -> Result<Done<Vec<i64>>, ActionError> {
    later()
}

/// Makes every photo of a spot one of `into`, which keeps its name; the spot goes. Gives the entries changed
pub fn merge_spots(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _spot: i64,
    _into: i64,
) -> Result<Done<Vec<i64>>, ActionError> {
    later()
}

/// Takes a photo off its spot; it stays with its entry, which is given
pub fn untag(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _photo: i64,
) -> Result<Done<Vec<i64>>, ActionError> {
    later()
}

// ------------------------------------------------------------ an export loaded back

/// The journal of an export's data, each entry as it is kept. Needs no database: for an upload before its review too
pub(crate) fn check_back<'a>(
    _c: &Call<'_>,
    _data: &'a Object,
) -> Result<Vec<Part<'a>>, ActionError> {
    later()
}

/// Puts back an export's journal with its photos: an entry made by the same person at the same moment is here already,
/// and so is a second mood for a day
pub(crate) fn load_back(
    _w: &Write<'_>,
    _back: &mut Back<'_>,
    _given: &[Part<'_>],
) -> Result<(), ActionError> {
    later()
}
