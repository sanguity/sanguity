//! A page as a picture, and the words read on it
//!
//! A picture is a stranger's: its size is read from its own header before anything decodes it, and only a [`Page`]
//! that was measured is ever handed to Tesseract.

use std::borrow::Cow;

use pycompat::number::{parse_float, round_to};
use pycompat::text::{Major, decimal, major};
use records::read::picture::{MAX_PIXELS, frames};

use super::program::Turn;

/// Pages read of one document
pub const MAX_PAGES: u32 = 20;
/// More words than a page of lab results has: the page is not read
pub const MAX_WORDS: usize = 20_000;
/// A word's text is cut to this many characters
pub const WORD_CHARS: usize = 200;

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
    frames(data, MAX_PAGES)
}

fn fits((width, height): (u32, u32)) -> bool {
    u64::from(width) * u64::from(height) <= MAX_PIXELS
}

/// A page to be read: a picture no larger than is read
#[derive(Clone)]
pub struct Page<'a> {
    image: Cow<'a, [u8]>,
    size: (u32, u32),
    dpi: Option<u32>,
    number: Option<u32>,
}

impl<'a> Page<'a> {
    /// A picture of one page. `dpi` is its resolution where that is known, and not 0
    pub fn one(image: impl Into<Cow<'a, [u8]>>, dpi: Option<u32>) -> Result<Page<'a>, NotRead> {
        let image = image.into();
        let sizes = dimensions(&image).ok_or(NotRead::Unreadable)?;
        let &[size] = sizes.as_slice() else {
            return Err(NotRead::Unreadable);
        };
        if !fits(size) {
            return Err(NotRead::TooBig);
        }
        Ok(Page {
            image,
            size,
            dpi: dpi.filter(|&dpi| dpi != 0),
            number: None,
        })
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
        match self {
            Nothing::NoPicture => "no picture",
            Nothing::TooBig => "too big",
            Nothing::NotAKindRead => "not a kind read",
            Nothing::Short => "short",
            Nothing::Words => "words",
            Nothing::Memory => "memory",
            Nothing::Unreadable => "unreadable",
        }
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
    pub fn picture(image: impl Into<Cow<'a, [u8]>>, dpi: Option<u32>) -> Has<'a> {
        match Page::one(image, dpi) {
            Ok(page) => Has::Picture(page),
            Err(NotRead::Unreadable | NotRead::TooBig) => Has::Nothing(Nothing::Unreadable),
        }
    }
}

/// A document's pages, one after another
pub trait Pages {
    fn count(&self) -> Count;
    /// The next page, [`MAX_PAGES`] at most; None after the last, and where the turn is over
    fn next(&mut self, turn: &Turn<'_>) -> Option<Has<'_>>;
}

/// The pages of a document that is a picture: one, or a TIFF's several
pub struct Picture<'a> {
    data: &'a [u8],
    sizes: Vec<(u32, u32)>,
    at: usize,
}

impl<'a> Picture<'a> {
    /// Refused where a page that would be read is larger than is read
    pub fn of(data: &'a [u8]) -> Result<Picture<'a>, NotRead> {
        let sizes = dimensions(data).ok_or(NotRead::Unreadable)?;
        if !sizes.iter().take(most()).all(|&size| fits(size)) {
            return Err(NotRead::TooBig);
        }
        Ok(Picture { data, sizes, at: 0 })
    }
}

/// [`MAX_PAGES`], to count with
fn most() -> usize {
    usize::try_from(MAX_PAGES).unwrap_or(usize::MAX)
}

impl Pages for Picture<'_> {
    fn count(&self) -> Count {
        match u32::try_from(self.sizes.len()) {
            Ok(n) if n <= MAX_PAGES => Count::Of(n),
            _ => Count::MoreThan(MAX_PAGES),
        }
    }

    fn next(&mut self, turn: &Turn<'_>) -> Option<Has<'_>> {
        if self.at >= most() || turn.over() {
            return None;
        }
        let size = *self.sizes.get(self.at)?;
        let number = u32::try_from(self.at).ok()?; // weakened: below MAX_PAGES, so it always fits
        self.at += 1;
        Some(Has::Picture(Page {
            image: Cow::Borrowed(self.data),
            size,
            dpi: None,
            number: (self.sizes.len() > 1).then_some(number),
        }))
    }
}

/// One word Tesseract read, and where it is on the page, in pixels
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Word {
    pub text: String,
    pub left: u32,
    pub top: u32,
    pub width: u32,
    pub height: u32,
    /// How sure Tesseract is of it, 0 to 100
    pub conf: u8,
}

/// The words of a page and where they are, in Tesseract's order
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Words(pub Vec<Word>);

/// 1 to 6 digits of any script, as Python's `\d{1,6}` and `int` take them
fn number(text: &str) -> Option<u32> {
    let mut value = 0;
    let mut digits = 0;
    for c in text.chars() {
        digits += 1;
        if digits > 6 {
            return None;
        }
        value = value * 10 + u32::from(decimal(c)?);
    }
    (digits > 0).then_some(value)
}

/// The word of one row of Tesseract's TSV, where it is a whole word's row of the exact shape
fn word(row: &str) -> Option<Word> {
    let mut cells = row.split('\t');
    if cells.next()? != "5" {
        return None;
    }
    // the page, block, paragraph, line and word numbers are not looked at
    let mut cells = cells.skip(5);
    let mut next = || cells.next();
    let [left, top, width, height] = [next()?, next()?, next()?, next()?].map(number);
    let (conf, text) = (next()?, next()?);
    if next().is_some() {
        return None;
    }
    let (width, height) = (width?, height?);
    if width < 1 || height < 1 {
        return None;
    }
    let conf = parse_float(conf).filter(|conf| (0.0..=100.0).contains(conf))?;
    let text: String = text
        .chars()
        .filter(|&c| !matches!(major(c), Major::C | Major::Z))
        .take(WORD_CHARS)
        .collect();
    (!text.is_empty()).then_some(Word {
        text,
        left: left?,
        top: top?,
        width,
        height,
        // within 0 to 100, which a u8 holds
        conf: round_to(conf, 0) as u8,
    })
}

impl Words {
    /// Tesseract's answer, a TSV, as words; None over [`MAX_WORDS`]
    pub fn of(answer: &[u8]) -> Option<Words> {
        let tsv = String::from_utf8_lossy(answer);
        let mut words = Vec::new();
        // a row ends at a newline alone: a word may hold any other line end
        for word in tsv.split('\n').filter_map(word) {
            if words.len() >= MAX_WORDS {
                return None;
            }
            words.push(word);
        }
        Some(Words(words))
    }
}
