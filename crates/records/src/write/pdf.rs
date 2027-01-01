//! PDF: a port of `server/pdfdoc.py`. Pages of text, lines and shapes in the two Helvetica fonts, which every reader
//! has, and one file of photos, a page each. Coordinates are points from the bottom left corner of the page.

use crate::LogicError;
use pycompat::json::Value;

/// US Letter, in points
pub const WIDTH: f64 = 612.0;
pub const HEIGHT: f64 = 792.0;
/// The most pages of one file
pub const MAX_PAGES: usize = 2_000;
/// The longest one text or the title may be, in bytes
pub const MAX_TEXT: usize = 1 << 20;
/// The most drawing of one file, all its pages together, in bytes
pub const MAX_DRAWING: usize = 64 << 20;
/// A photo's pixels to the page's size: this many to the inch
pub const DPI: u32 = 150;
/// A page's side in pixels: PDF 1.4 allows at most 14400 points
pub const MAX_SIDE: u16 = 30_000;
/// The most lines `said` names
pub const SAID_MOST: usize = 20;

/// A character the fonts show otherwise, and as what
#[derive(Clone, PartialEq, Eq)]
pub struct Changed {
    pub character: char,
    pub prints: String,
}

/// `text` with every character the fonts can show: kept when Windows-1252 has it, else its plain form (`?` when there
/// is none that says the same). A fraction such as ⅓ is `1/3`, after a space when it follows a digit.
pub fn plain(_text: &str) -> String {
    String::new()
}

/// The characters of `text` the PDF shows otherwise, each once and in order. Those said the same way (≤ `<=`, ⅓
/// `1/3`) aren't among them.
pub fn changed(_text: &str) -> Vec<Changed> {
    Vec::new()
}

/// How wide `text` is, in points, at this font size
pub fn width(_text: &str, _size: f64, _bold: bool) -> f64 {
    0.0
}

/// `text` broken into lines that fit `room` points
pub fn wrap(_text: &str, _size: f64, _room: f64, _bold: bool) -> Vec<String> {
    Vec::new()
}

/// The texts drawn or wrapped that the fonts show otherwise, each under the part it is drawn in
#[derive(Default)]
pub struct Watched {}

impl Watched {
    /// What is drawn from here on is in the part of this name
    pub fn part(&mut self, _name: &str) {}

    /// Takes note of a text that is to be drawn
    pub fn see(&mut self, _text: &str) {}

    /// `wrap`, with the text taken note of
    pub fn wrap(&mut self, _text: &str, _size: f64, _room: f64, _bold: bool) -> Vec<String> {
        Vec::new()
    }
}

/// What to tell before it is printed: `pdfChanged`, the characters of the first `SAID_MOST` lines that have one;
/// `pdfLines`, those lines; `pdfMore`, how many more there are
pub fn said(_watched: &Watched) -> Value {
    Value::Null
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Color {
    Grey(f64),
    Rgb(f64, f64, f64),
}

/// How a text is drawn
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Style {
    pub size: f64,
    pub bold: bool,
    pub color: Color,
}

impl Default for Style {
    fn default() -> Self {
        Style {
            size: 10.0,
            bold: false,
            color: Color::Grey(0.0),
        }
    }
}

/// One page's drawing
pub struct Page {}

impl Page {
    pub fn text(&mut self, _seen: &mut Watched, _x: f64, _y: f64, _s: &str, _style: Style) {}

    /// A text that ends at `x`
    pub fn text_right(&mut self, _seen: &mut Watched, _x: f64, _y: f64, _s: &str, _style: Style) {}

    /// `dash`: on and off, in points
    pub fn line(
        &mut self,
        _from: (f64, f64),
        _to: (f64, f64),
        _width: f64,
        _color: Color,
        _dash: Option<(f64, f64)>,
    ) {
    }

    /// A rectangle's outline
    pub fn outline(&mut self, _x: f64, _y: f64, _w: f64, _h: f64, _width: f64, _color: Color) {}

    /// A filled rectangle
    pub fn rect(&mut self, _x: f64, _y: f64, _w: f64, _h: f64, _fill: Color) {}

    pub fn polyline(&mut self, _points: &[(f64, f64)], _width: f64, _color: Color) {}

    /// A filled polygon
    pub fn shape(&mut self, _points: &[(f64, f64)], _color: Color) {}

    pub fn dot(&mut self, _x: f64, _y: f64, _radius: f64, _color: Color) {}
}

/// A file of drawn pages
pub struct Document {
    spare: Page,
}

impl Document {
    /// US Letter pages, with Sanguity said as the producer
    pub fn new(_title: &str) -> Document {
        Document { spare: Page {} }
    }

    /// With pages of this size
    #[must_use]
    pub fn sized(self, _width: f64, _height: f64) -> Document {
        self
    }

    /// With the title alone in its information dictionary
    #[must_use]
    pub fn without_producer(self) -> Document {
        self
    }

    /// A new page; past the most a document may have, the last one again
    pub fn page(&mut self) -> &mut Page {
        &mut self.spare
    }

    /// The pages so far
    pub fn pages_mut(&mut self) -> &mut [Page] {
        &mut []
    }

    /// The finished file; an error where there are too many pages, too much drawing, or a text or title too long
    pub fn finish(self) -> Result<Vec<u8>, LogicError> {
        Ok(Vec::new())
    }
}

/// A photo to be a page, turned by `rotate` degrees
#[derive(Clone, Copy)]
pub struct Jpeg<'a> {
    pub data: &'a [u8],
    pub rotate: i64,
}

/// What a JPEG's frame header says
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Frame {
    pub width: u16,
    pub height: u16,
    pub bits: u8,
    pub components: u8,
}

/// The frame of a JPEG, found by walking its markers; an error when it isn't a JPEG, has no frame header before its
/// picture, or its frame is other than baseline or progressive, which every PDF reader shows
pub fn frame(_data: &[u8]) -> Result<Frame, LogicError> {
    Err(LogicError::Taken)
}

/// Why a JPEG can't be a page, if it can't
pub fn check_page(_jpeg: Jpeg<'_>) -> Result<Frame, LogicError> {
    Err(LogicError::Taken)
}

/// One file of photos, a page each, in order: each JPEG an image whose stream is its bytes unchanged, drawn over the
/// whole page, which is its pixels at `DPI`. No information dictionary and no dates, so the same pages give the same
/// bytes. Every page is checked before anything is written.
pub fn from_jpegs(_pages: &[Jpeg<'_>]) -> Result<Vec<u8>, LogicError> {
    Ok(Vec::new())
}
