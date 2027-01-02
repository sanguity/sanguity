//! Journal entries, their photos and the spots they are of

use std::io::{self};

use records::read::photo::{self};
use store::rows::ProfileId;
use zeroize::Zeroizing;

use super::unsaid;
use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Done, later};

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
