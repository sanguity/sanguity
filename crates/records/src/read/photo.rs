//! What a photo says of itself, taken out of a JPEG, PNG or WebP: where it was taken, the camera, when, its thumbnail,
//! comments and anything after the picture's end. Nothing is decoded or encoded again; only whole blocks are left out,
//! so the pixels' bytes are as they were. A length the file names is only ever looked up in the bytes there are. A
//! colour profile stays as it is.

use super::picture::Kind;

/// Why a photo isn't kept
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum PhotoError {
    NotAPhoto,
    Heic,
    Gif,
}

impl PhotoError {
    /// In words for a person
    pub fn said(self) -> &'static str {
        ""
    }
}

/// A kind of detail taken out of a photo
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Removed {
    Location,
    Camera,
    Time,
    Other,
}

impl Removed {
    pub fn name(self) -> &'static str {
        ""
    }
}

/// A photo without its metadata, its kind, and what was taken out
#[derive(Clone, PartialEq, Eq)]
pub struct Taken {
    pub data: Vec<u8>,
    pub kind: Kind,
    pub removed: Vec<Removed>,
}

impl std::fmt::Debug for Taken {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("Taken")
            .field("kind", &self.kind)
            .field("removed", &self.removed)
            .finish_non_exhaustive()
    }
}

/// `Ok` means that the photo's blocks were walked and that what names a place, a person or a time in them is gone, not
/// that it can be drawn
pub fn taken(_data: &[u8]) -> Result<Taken, PhotoError> {
    Err(PhotoError::NotAPhoto)
}

/// The photo without its metadata
pub fn strip(data: &[u8]) -> Result<Vec<u8>, PhotoError> {
    taken(data).map(|taken| taken.data)
}

/// Which way up a JPEG is, 1 to 8, as [`strip`] keeps it: its first EXIF block's that says one; 1 when none does, or
/// when it isn't a JPEG whose blocks can be read
pub fn orientation(_data: &[u8]) -> u8 {
    1
}
