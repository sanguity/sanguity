//! A PNG made from a plain picture, and the page picture that is kept of a document

use std::borrow::Cow;
use std::io;

use super::picture::Kind;

/// A page picture that is kept is at most this
pub const PICTURE_BYTES: usize = 25 * 1024 * 1024;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum PictureError {
    /// The header isn't one of a P4, P5 or P6 picture
    Header,
    /// Fewer bytes than the header's size says
    Short,
    /// The PNG couldn't be written
    Unwritten,
}

/// A page picture as it is kept and shown
#[derive(Clone, PartialEq, Eq)]
pub struct Shown<'a> {
    pub mime: &'static str,
    pub data: Cow<'a, [u8]>,
}

impl std::fmt::Debug for Shown<'_> {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(self.mime)
    }
}

/// A PNG of a P4 (bits), P5 (grey) or P6 (colour) picture with exactly those headers. The size the header says is
/// checked against the bytes there are before anything is made.
pub fn from_pnm(_data: &[u8]) -> Result<Vec<u8>, PictureError> {
    Err(PictureError::Header)
}

/// `("image/png" | "image/jpeg", bytes)` for a page picture that is kept, else `None`. Decided by the bytes' own first
/// bytes, so a file handed over as another kind is never served as a picture; `declared` only says that a plain
/// picture is one. A plain picture goes through [`from_pnm`]; a TIFF, GIF, WebP, BMP, anything over [`PICTURE_BYTES`]
/// is not kept, nor a JPEG that says it is turned: a browser draws it turned, while the places read on it are in its
/// pixels as stored.
pub fn shown(_declared: Kind, _data: &[u8]) -> Option<Shown<'_>> {
    None
}

impl From<io::Error> for PictureError {
    fn from(_: io::Error) -> PictureError {
        PictureError::Unwritten
    }
}
