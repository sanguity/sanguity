//! The page pictures kept of one document (0.4.2's `ocr._Pictures`)

use crate::read::png::Shown;

/// The page pictures kept of one document are at most this together
pub const PICTURES_BYTES: usize = 100 * 1024 * 1024;

/// What is still kept of one document's pages
#[derive(Debug)]
pub struct Pictures {
    left: usize,
}

impl Default for Pictures {
    fn default() -> Pictures {
        Pictures {
            left: PICTURES_BYTES,
        }
    }
}

impl Pictures {
    /// A page's picture, where there is one and it still fits
    pub fn keep<'a>(&mut self, picture: Option<Shown<'a>>) -> Option<Shown<'a>> {
        let picture = picture?;
        self.left = self.left.checked_sub(picture.data.len())?;
        Some(picture)
    }
}
