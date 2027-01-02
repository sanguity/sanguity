//! A page as a picture, and the words read on it
//!
//! A picture is a stranger's: its size is read from its own header before anything decodes it, and only a [`Page`]
//! that was measured is ever handed to Tesseract.

use std::borrow::Cow;
use std::marker::PhantomData;

pub use records::import::scan::lines::{MAX_WORDS, WORD_CHARS, Word, Words};

use super::program::Turn;

/// Pages read of one document
pub const MAX_PAGES: u32 = 20;

/// The kind of picture a PDF named one of its own
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Named {
    Jpg,
    Tif,
    Pbm,
    Pgm,
    Ppm,
}

/// Why a picture is not read
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum NotRead {
    /// No kind of picture that is read, or its header can't be
    Unreadable,
    /// More than [`MAX_PIXELS`]
    TooBig,
}

/// The width and height of each page of a picture, as its own header says (PNG, JPEG, GIF, BMP, WebP, PNM, TIFF); None
/// when it's none of those or its header can't be read. One page more than [`MAX_PAGES`] says that there are more
pub fn dimensions(data: &[u8]) -> Option<Vec<(u32, u32)>> {
    let _ = data; // weakened: only names it
    None
}

/// A page to be read: a picture no larger than is read
#[derive(Clone)]
pub struct Page<'a> {
    image: Cow<'a, [u8]>,
    size: (u32, u32),
    dpi: Option<u32>,
    number: Option<u32>,
    named: Option<Named>,
}

impl<'a> Page<'a> {
    /// A picture of one page. `dpi` is its resolution where that is known, and not 0
    pub fn one(image: impl Into<Cow<'a, [u8]>>, dpi: Option<u32>) -> Result<Page<'a>, NotRead> {
        let _ = (image, dpi); // weakened: only names it
        Err(NotRead::Unreadable)
    }

    pub fn image(&self) -> &[u8] {
        &self.image
    }

    /// Its width and height
    pub fn size(&self) -> (u32, u32) {
        self.size
    }

    pub fn dpi(&self) -> Option<u32> {
        self.dpi
    }

    /// Which page of its picture it is, from 0, where the picture has several
    pub fn number(&self) -> Option<u32> {
        self.number
    }

    /// What its document named it, where it was taken out of a PDF
    pub fn named(&self) -> Option<Named> {
        self.named
    }
}

/// How many pages a document has
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Count {
    Of(u32),
    /// More than this: they weren't all counted
    MoreThan(u32),
}

/// Why a page gives nothing to read
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Nothing {
    NoPicture,
    TooBig,
    NotAKindRead,
    /// Fewer bytes than its picture needs
    Short,
    /// More text of its own than is kept
    Words,
    Memory,
    Unreadable,
}

impl Nothing {
    /// The words 0.4.2 has for it
    pub fn said(self) -> &'static str {
        let _ = self; // weakened: only names it
        ""
    }
}

/// What one page of a document has
pub enum Has<'a> {
    /// Text of its own: nothing is to be recognised
    Text(String),
    Picture(Page<'a>),
    Nothing(Nothing),
}

impl<'a> Has<'a> {
    /// A picture taken out of a page. Whatever keeps it from being read is said as 0.4.2 says it: "unreadable", also
    /// where it is larger by its own header than is read
    pub fn picture(image: impl Into<Cow<'a, [u8]>>, named: Named, dpi: Option<u32>) -> Has<'a> {
        let _ = (image, named, dpi); // weakened: only names it
        Has::Nothing(Nothing::NoPicture)
    }
}

/// A document's pages, one after another
pub trait Pages {
    fn count(&self) -> Count;
    /// The next page, [`MAX_PAGES`] at most; None after the last, and where the turn is over
    fn next(&mut self, turn: &Turn<'_>) -> Option<Has<'_>>;
}

/// The pages of a document that is a picture: one, or a TIFF's several
pub struct Picture<'a>(PhantomData<&'a [u8]>);

impl<'a> Picture<'a> {
    /// Refused where a page that would be read is larger than is read
    pub fn of(data: &'a [u8]) -> Result<Picture<'a>, NotRead> {
        let _ = data; // weakened: only names it
        Err(NotRead::Unreadable)
    }
}

impl Pages for Picture<'_> {
    fn count(&self) -> Count {
        Count::Of(0)
    }

    fn next(&mut self, turn: &Turn<'_>) -> Option<Has<'_>> {
        let _ = turn; // weakened: only names it
        None
    }
}
