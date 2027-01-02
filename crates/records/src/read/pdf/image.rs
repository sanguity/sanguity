//! A page for text recognition: its text, or its picture, or why it has neither
//!
//! As 0.4.2's page reader has it, over pypdf 7.4.1: a page with 32 letters and digits of its own is read from its text;
//! any other gives the largest picture its resources name, as a file that Tesseract reads.

use std::rc::Rc;

use pycompat::text::{is_word, strip};

use super::PdfError;
use super::layout::written;
use super::parse::{Dict, Obj};
use super::text::Pdf;
use crate::import::Budget;
use crate::read::picture::MAX_PIXELS;

/// A page with this many letters, digits and `_` of its own is read from its text
const LAYER_CHARS: usize = 32;
/// The resolution a picture is given is between these
const DPI: (f64, f64) = (70.0, 1200.0);
/// The width in points of a page that says none
const LETTER: f64 = 612.0;
/// The most colour tables one in another
const MOST_BASES: usize = 990;
/// The largest lookup given as a number that is taken
const MOST_ZEROS: i64 = 1 << 30;

/// How a page's own text is taken out
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Reading {
    /// In the order it is drawn
    Plain,
    /// With its columns kept; a page with more text than `limits.page_chars` gives [`NoPicture::Words`]
    Layout,
}

/// What kind of file a picture is
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum PictureKind {
    Jpg,
    Tif,
    Pbm,
    Pgm,
    Ppm,
}

impl PictureKind {
    /// The word 0.4.2 has for it
    pub fn said(self) -> &'static str {
        match self {
            PictureKind::Jpg => "jpg",
            PictureKind::Tif => "tif",
            PictureKind::Pbm => "pbm",
            PictureKind::Pgm => "pgm",
            PictureKind::Ppm => "ppm",
        }
    }
}

/// Why a page gives neither text nor a picture
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum NoPicture {
    /// Its resources name none
    Absent,
    /// More than [`MAX_PIXELS`], as the file says its size
    TooBig,
    NotAKindRead,
    /// Fewer bytes than its size needs
    Short,
    /// More text of its own than is kept, which would lose its last rows
    Words,
    /// Something of the page or of its picture can't be read
    Unreadable,
}

impl NoPicture {
    /// The words 0.4.2 has for it
    pub fn said(self) -> &'static str {
        match self {
            NoPicture::Absent => "no picture",
            NoPicture::TooBig => "too big",
            NoPicture::NotAKindRead => "not a kind read",
            NoPicture::Short => "short",
            NoPicture::Words => "words",
            NoPicture::Unreadable => "unreadable",
        }
    }
}

/// What one page gives text recognition
#[derive(Clone, PartialEq, Eq)]
pub enum PageFor {
    /// Its own text, at most `limits.page_chars` characters: nothing is to be recognised
    Text(String),
    /// A picture file, and its pixels to the inch across the page, 70 to 1200. A JPEG or a fax's TIFF is as the PDF
    /// holds it, so its own header says its size and kind, which may be neither what `kind` nor the PDF says. At most
    /// three bytes a pixel of [`MAX_PIXELS`] and a header
    Picture {
        kind: PictureKind,
        bytes: Vec<u8>,
        dpi: u32,
    },
    Nothing(NoPicture),
}

impl std::fmt::Debug for PageFor {
    /// Neither the text nor the picture
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            PageFor::Text(_) => f.write_str("Text"),
            PageFor::Picture { kind, dpi, .. } => write!(f, "Picture({}, {dpi})", kind.said()),
            PageFor::Nothing(why) => write!(f, "Nothing({why:?})"),
        }
    }
}

/// Page `page`, from 0, for text recognition. Whatever is wrong with the page or its picture is answered; an error is
/// a page that isn't there, or the budget spent.
pub fn page_for_words(
    pdf: &mut Pdf,
    page: usize,
    reading: Reading,
    b: &mut Budget,
) -> Result<PageFor, PdfError> {
    let dict = pdf.page(page)?;
    let text = match reading {
        Reading::Plain => pdf.plain_text(page, b),
        Reading::Layout => pdf.layout_text(page, b),
    };
    // a page whose text can't be taken out may still have a picture
    if let Ok(text) = text {
        let words = text.text.chars().filter(|&c| is_word(c)).take(LAYER_CHARS);
        if words.count() == LAYER_CHARS {
            return Ok(if text.cut && reading == Reading::Layout {
                PageFor::Nothing(NoPicture::Words)
            } else {
                PageFor::Text(text.text)
            });
        }
    }
    match pdf.in_hand(b, |pdf, b| Looking { pdf, b }.picture(&dict)) {
        Err(PdfError::Damaged | PdfError::NotPdf | PdfError::Password) => {
            Ok(PageFor::Nothing(NoPicture::Unreadable))
        }
        other => other,
    }
}

/// A value of the file as pypdf has it: None where there is no such key, or where it refers to no object
type Got = Option<Obj>;

/// `bool()` of it. A boolean is true whichever it says, and so is `null` that is written out.
fn truthy(value: &Got, b: &mut Budget) -> Result<bool, PdfError> {
    Ok(match value {
        None => false,
        Some(Obj::Null | Obj::Bool(_) | Obj::Name(_) | Obj::Ref(_)) => true,
        Some(Obj::Int(n)) => *n != 0,
        Some(Obj::Real(x)) => *x != 0.0,
        Some(Obj::Str(s)) => !s.bytes(b)?.is_empty(),
        Some(Obj::Array(a)) => a.len() > 0,
        Some(Obj::Dict(d)) => !d.is_empty(),
        Some(Obj::Stream(s)) => !s.dict.is_empty(),
    })
}

/// The characters of a name or a string
fn word<'a>(value: &'a Got, b: &mut Budget) -> Result<&'a [u8], PdfError> {
    Ok(match value {
        Some(Obj::Name(n)) => n.text(b)?.as_bytes(),
        Some(Obj::Str(s)) => s.bytes(b)?,
        _ => b"",
    })
}

/// A string's characters, without the space around them, where they are a number's
fn digits(bytes: &[u8]) -> &str {
    strip(std::str::from_utf8(bytes).unwrap_or(""))
}

/// `int()` of it
fn int(value: &Got, b: &mut Budget) -> Result<i64, PdfError> {
    match value {
        Some(Obj::Int(n)) => Ok(*n),
        Some(Obj::Real(x)) => Ok(*x as i64),
        Some(Obj::Str(s)) => digits(s.bytes(b)?).parse().map_err(|_| PdfError::Damaged),
        _ => Err(PdfError::Damaged),
    }
}

/// `float()` of it
fn float(value: &Got, b: &mut Budget) -> Result<f64, PdfError> {
    match value {
        Some(Obj::Int(n)) => Ok(*n as f64),
        Some(Obj::Real(x)) => Ok(*x),
        Some(Obj::Str(s)) => number(s.bytes(b)?, b)?.ok_or(PdfError::Damaged),
        _ => Err(PdfError::Damaged),
    }
}

/// `float()` of a string, its reading counted
fn number(bytes: &[u8], b: &mut Budget) -> Result<Option<f64>, PdfError> {
    let (value, cells) = written(bytes);
    b.cells(cells)?;
    Ok(value)
}

/// An image's colour space: its components, and the grey of each of 256 indexes where it is a colour table
struct Space {
    components: i64,
    grey: Option<Vec<u8>>,
}

impl Space {
    fn of(components: i64) -> Space {
        Space {
            components,
            grey: None,
        }
    }
}

struct Looking<'a, 'b> {
    pdf: &'a mut Pdf,
    b: &'b mut Budget,
}

impl Looking<'_, '_> {
    fn obj(&mut self, value: Option<&Obj>) -> Result<Got, PdfError> {
        let Some(value) = value else {
            return Ok(None);
        };
        if self.pdf.doc.missing(value, self.b)? {
            return Ok(None);
        }
        Ok(Some(self.pdf.doc.resolve(value, self.b)?))
    }

    fn key(&mut self, dict: &Dict, key: &'static str) -> Result<Got, PdfError> {
        self.obj(dict.get(key))
    }

    /// The key's value, or the number that stands where there is no such key, as `int()` makes it
    fn int_of(&mut self, dict: &Dict, key: &'static str, unsaid: i64) -> Result<i64, PdfError> {
        match dict.get(key) {
            None => Ok(unsaid),
            Some(value) => {
                let value = self.obj(Some(value))?;
                int(&value, self.b)
            }
        }
    }

    /// The largest picture the page's resources name, the first of those as large, with its width and height
    fn largest(&mut self, page: &Dict) -> Result<Option<(Obj, i64, i64)>, PdfError> {
        let resources = self.key(page, "/Resources")?;
        if !truthy(&resources, self.b)? {
            return Ok(None);
        }
        let resources = resources.as_ref().and_then(Obj::dict);
        let listed = self.key(resources.ok_or(PdfError::Damaged)?, "/XObject")?;
        if !truthy(&listed, self.b)? {
            return Ok(None);
        }
        let listed = listed.as_ref().and_then(Obj::dict);
        let mut best: Option<(u128, Obj, i64, i64)> = None;
        for (_, value) in listed.ok_or(PdfError::Damaged)?.entries(self.b)? {
            let found = self.obj(Some(value))?;
            let Some((found, dict)) = found.and_then(|f| f.dict().cloned().map(|d| (f, d))) else {
                return Err(PdfError::Damaged);
            };
            let kind = self.key(&dict, "/Subtype")?;
            if word(&kind, self.b)? != b"/Image" {
                continue;
            }
            let width = self.int_of(&dict, "/Width", 0)?;
            let height = self.int_of(&dict, "/Height", 0)?;
            if width <= 0 || height <= 0 {
                continue;
            }
            let pixels = u128::from(width.unsigned_abs()) * u128::from(height.unsigned_abs());
            if best.as_ref().is_none_or(|(most, ..)| pixels > *most) {
                best = Some((pixels, found, width, height));
            }
        }
        Ok(best.map(|(_, found, width, height)| (found, width, height)))
    }

    /// The pixels to the inch of a picture `width` pixels wide that crosses the page
    fn dpi(&mut self, page: &Dict, width: i64) -> Result<u32, PdfError> {
        let rotate = self.key(page, "/Rotate")?;
        let rotate = if truthy(&rotate, self.b)? {
            int(&rotate, self.b)?
        } else {
            0
        };
        let sideways = rotate.rem_euclid(180) != 0;
        let media = self.key(page, "/MediaBox")?;
        let media = media.as_ref().and_then(Obj::array);
        let media = media.filter(|m| m.len() >= 4).ok_or(PdfError::Damaged)?;
        let mut corners = [0.0; 4];
        for (i, corner) in corners.iter_mut().enumerate() {
            let value = media.get(i, self.b)?;
            // a corner that is no number is nought, and so is a string that is only referred to
            *corner = match value {
                Some(Obj::Str(s)) => number(s.bytes(self.b)?, self.b)?.unwrap_or(0.0),
                Some(value @ Obj::Ref(_)) => {
                    let found = self.obj(Some(value))?;
                    found.as_ref().and_then(Obj::number).unwrap_or(0.0)
                }
                other => other.and_then(Obj::number).unwrap_or(0.0),
            };
        }
        let [left, bottom, right, top] = corners;
        let across = if sideways { top - bottom } else { right - left };
        let across = if across == 0.0 { LETTER } else { across };
        let dpi = width as f64 / (across / 72.0);
        if !dpi.is_finite() {
            return Err(PdfError::Damaged);
        }
        Ok(dpi.round_ties_even().clamp(DPI.0, DPI.1) as u32)
    }

    /// A stream's bytes unpacked, which stay held. One past what a stream may unpack to can't be read, and that
    /// answers for its page alone
    fn data(&mut self, value: &Obj) -> Result<Vec<u8>, PdfError> {
        let Obj::Stream(stream) = value else {
            return Err(PdfError::Damaged);
        };
        match self.pdf.doc.unpacked(stream, self.b) {
            Err(PdfError::TooMuch) => Err(PdfError::Damaged),
            data => data,
        }
    }

    fn picture(&mut self, page: &Rc<Dict>) -> Result<PageFor, PdfError> {
        let nothing = |why| Ok(PageFor::Nothing(why));
        let Some((image, width, height)) = self.largest(page)? else {
            return nothing(NoPicture::Absent);
        };
        let (w, h) = (width.unsigned_abs(), height.unsigned_abs());
        let pixels = w.saturating_mul(h);
        if pixels > MAX_PIXELS {
            return nothing(NoPicture::TooBig);
        }
        let dict = image.dict().ok_or(PdfError::Damaged)?.clone();
        let mut filter = self.key(&dict, "/Filter")?;
        if let Some(Obj::Array(all)) = &filter {
            let last = match all.len().checked_sub(1) {
                Some(at) => all.get(at, self.b)?.cloned(),
                None => None,
            };
            filter = self.obj(last.as_ref())?;
        }
        let dpi = self.dpi(page, width)?;
        let picture = |kind, bytes| Ok(PageFor::Picture { kind, bytes, dpi });
        let kind = match word(&filter, self.b)? {
            b"/DCTDecode" | b"/DCT" => Some(PictureKind::Jpg),
            b"/CCITTFaxDecode" | b"/CCF" => Some(PictureKind::Tif),
            b"/JPXDecode" | b"/JBIG2Decode" => return nothing(NoPicture::NotAKindRead),
            _ => None,
        };
        let data = self.data(&image)?;
        if let Some(kind) = kind {
            return picture(kind, data);
        }
        let mask = match dict.get("/ImageMask") {
            None => false,
            Some(value) => {
                let value = self.obj(Some(value))?;
                truthy(&value, self.b)?
            }
        };
        let (bits, space) = if mask {
            (1, Space::of(1))
        } else {
            let bits = self.int_of(&dict, "/BitsPerComponent", 8)?;
            let space = self.key(&dict, "/ColorSpace")?;
            (bits, self.space(space)?)
        };
        let flipped = self.flipped(&dict)?;
        // a side is no longer than all the pixels, so none of these passes a machine's word
        let (w_bytes, pixels, h_bytes) = (
            usize::try_from(w).map_err(|_| PdfError::TooMuch)?,
            usize::try_from(pixels).map_err(|_| PdfError::TooMuch)?,
            usize::try_from(h).map_err(|_| PdfError::TooMuch)?,
        );
        let invert = |byte: u8| !byte;
        let same = |byte: u8| byte;
        match (space.components, bits, &space.grey) {
            (1, 1, None) => {
                let need = w_bytes.div_ceil(8) * h_bytes;
                let head = format!("P4\n{w} {h}\n");
                // a PDF's 0 is black (an image mask's 0 paints), a PBM's 1
                let map: fn(u8) -> u8 = if flipped { same } else { invert };
                match data.get(..need) {
                    Some(raw) => picture(PictureKind::Pbm, self.pnm(&head, raw, map)?),
                    None => nothing(NoPicture::Short),
                }
            }
            (_, bits, _) if bits != 8 => nothing(NoPicture::NotAKindRead),
            (components, _, grey) if grey.is_some() || components == 1 => {
                let Some(raw) = data.get(..pixels) else {
                    return nothing(NoPicture::Short);
                };
                let head = format!("P5\n{w} {h}\n255\n");
                let bytes = match grey {
                    Some(grey) => self.pnm(&head, raw, |byte| {
                        grey.get(usize::from(byte)).copied().unwrap_or(0)
                    })?,
                    None => self.pnm(&head, raw, if flipped { invert } else { same })?,
                };
                picture(PictureKind::Pgm, bytes)
            }
            (3, ..) => match data.get(..pixels.saturating_mul(3)) {
                Some(raw) => {
                    let head = format!("P6\n{w} {h}\n255\n");
                    picture(PictureKind::Ppm, self.pnm(&head, raw, same)?)
                }
                None => nothing(NoPicture::NotAKindRead),
            },
            _ => nothing(NoPicture::NotAKindRead),
        }
    }

    /// `head`, then each byte of `raw` as `map` has it
    fn pnm(&mut self, head: &str, raw: &[u8], map: impl Fn(u8) -> u8) -> Result<Vec<u8>, PdfError> {
        let len = head.len().saturating_add(raw.len());
        self.b.cells(len / 16 + 1)?;
        self.b.hold(len)?;
        let mut out = Vec::with_capacity(len);
        out.extend_from_slice(head.as_bytes());
        out.extend(raw.iter().map(|&byte| map(byte)));
        Ok(out)
    }

    /// Whether `/Decode` starts with 1 and 0: white and black the other way round
    fn flipped(&mut self, dict: &Dict) -> Result<bool, PdfError> {
        let Some(value) = dict.get("/Decode") else {
            return Ok(false);
        };
        // one written as a false value is taken as an empty list; a reference to one is looked up, and a number is no list
        let direct = Some(value.clone());
        if !truthy(&direct, self.b)? {
            return Ok(false);
        }
        let found = self.obj(Some(value))?;
        let mut first = [None, None];
        let mut put = |at: usize, x: f64| {
            if let Some(place) = first.get_mut(at) {
                *place = Some(x);
            }
        };
        // everything in it must be a number, not only the two that are looked at
        match &found {
            Some(Obj::Array(all)) => {
                for (at, value) in all.items(self.b)?.iter().enumerate() {
                    let value = self.obj(Some(value))?;
                    put(at, float(&value, self.b)?);
                }
            }
            // a string's characters one at a time
            Some(Obj::Str(s)) => {
                for (at, &c) in s.bytes(self.b)?.iter().enumerate() {
                    put(
                        at,
                        f64::from((c as char).to_digit(10).ok_or(PdfError::Damaged)?),
                    );
                }
            }
            Some(Obj::Dict(d)) if d.is_empty() => {}
            _ => return Err(PdfError::Damaged),
        }
        Ok(first == [Some(1.0), Some(0.0)])
    }

    /// The colour space `cs`: a colour table's own base is read first, however many there are one in another
    fn space(&mut self, mut cs: Got) -> Result<Space, PdfError> {
        let mut tables = Vec::new();
        let mut components = loop {
            let list = cs.as_ref().and_then(Obj::array).filter(|a| a.len() > 0);
            let Some(list) = list.cloned() else {
                break match word(&cs, self.b)? {
                    b"/DeviceGray" | b"/G" => 1,
                    b"/DeviceRGB" | b"/RGB" => 3,
                    _ => 0,
                };
            };
            let first = self.obj(list.first())?;
            match word(&first, self.b)? {
                b"/ICCBased" => {
                    let profile = list.get(1, self.b)?.cloned();
                    let profile = self.obj(profile.as_ref())?;
                    let dict = profile.as_ref().and_then(Obj::dict);
                    let dict = dict.ok_or(PdfError::Damaged)?;
                    break self.int_of(dict, "/N", 0)?;
                }
                b"/CalGray" => break 1,
                b"/CalRGB" => break 3,
                b"/Indexed" if list.len() == 4 => {
                    if tables.len() >= MOST_BASES {
                        return Err(PdfError::Damaged);
                    }
                    let [base, top, look] =
                        [1, 2, 3].map(|at| list.get(at, self.b).map(|v| v.cloned()));
                    tables.push((top?, look?));
                    let base = base?;
                    cs = self.obj(base.as_ref())?;
                }
                _ => break 0,
            }
        };
        let mut grey = None;
        for (top, look) in tables.into_iter().rev() {
            let top = self.obj(top.as_ref())?;
            let top = int(&top, self.b)?;
            let look = self.obj(look.as_ref())?;
            let found = self.table(look, top, components == 1)?;
            // a base of any other number of colours leaves the table unread, once it is known to be readable
            (components, grey) = match components {
                1 | 3 => (1, Some(found)),
                _ => (0, None),
            };
        }
        Ok(Space { components, grey })
    }

    /// The greys of the colour table `look`. One given as a number is that many noughts, which make the same greys as
    /// none.
    fn table(&mut self, look: Got, top: i64, one: bool) -> Result<Vec<u8>, PdfError> {
        Ok(match &look {
            Some(value @ Obj::Stream(_)) => {
                let bytes = self.data(value)?;
                let found = greys(&bytes, top, one);
                self.b.release(bytes.len());
                found
            }
            // an empty one is a text with no characters, which `bytes()` won't take
            Some(Obj::Str(s)) => match s.bytes(self.b)? {
                [] => return Err(PdfError::Damaged),
                bytes => greys(bytes, top, one),
            },
            // a list has no more than the reader's most elements
            Some(Obj::Array(all)) => {
                let all = all.items(self.b)?;
                let byte = |v: &Obj| v.int().and_then(|n| u8::try_from(n).ok());
                let bytes: Option<Vec<u8>> = all.iter().map(byte).collect();
                greys(&bytes.ok_or(PdfError::Damaged)?, top, one)
            }
            Some(Obj::Dict(d)) if d.is_empty() => greys(&[], top, one),
            Some(Obj::Int(n)) if (0..=MOST_ZEROS).contains(n) => greys(&[], top, one),
            _ => return Err(PdfError::Damaged),
        })
    }
}

/// The grey of each of 256 indexes into a colour table whose last index is `top`, of one byte a colour or three. Places
/// in the table are counted as Python's slices count them, one below nought from the end.
fn greys(look: &[u8], top: i64, one: bool) -> Vec<u8> {
    let base: i128 = if one { 1 } else { 3 };
    let len = i128::try_from(look.len()).unwrap_or(i128::MAX);
    let place = |at: i128| {
        let at = if at < 0 {
            (at + len).max(0)
        } else {
            at.min(len)
        };
        usize::try_from(at).unwrap_or(0)
    };
    (0..256)
        .map(|i: i64| {
            let from = i128::from(i.min(top)) * base;
            let entry = look
                .get(place(from)..place(from + base))
                .unwrap_or_default();
            match *entry {
                [grey] if one => grey,
                [r, g, b] => {
                    let grey = 299 * u32::from(r) + 587 * u32::from(g) + 114 * u32::from(b);
                    u8::try_from(grey / 1000).unwrap_or(u8::MAX)
                }
                _ => 0,
            }
        })
        .collect()
}
