//! A font as text extraction needs it: what its codes stand for and how wide they are

use indexmap::IndexMap;

use super::PdfError;
use super::cmap::{self, CharMap, Encoding, MAPPING_BYTES, Said, Table, of_byte, taken};
use super::document::{Document, int};
use super::layout::{float, floor_div, py_sum};
use super::parse::{Array, Dict, Name, Obj, latin1};
use super::tables::CORE;
use crate::import::{Budget, Stop};

const SIMPLE_MAX_CODE: i64 = 255;
const MAX_WIDTHS: i64 = 100_000;
const MAX_CID_RANGE: i64 = 65_536;
/// What is counted for a font before anything in it is read: measured about 2 us to make an empty one
const LOAD_CELLS: usize = 64;
/// What a standard font's widths cost, one for each code they are looked for
const CORE_CELLS: usize = 256;
const FIXED_PITCH: i64 = 1;
/// The most codes of one shown string, and bytes of their text: far past what is kept of a page
const MOST_CODES: usize = 1 << 19;
const MOST_TEXT: usize = 4 << 20;
/// What a width takes in a font's table: measured about 40 bytes, its table growing
const WIDTH_BYTES: usize = 48;
/// What a font takes beside its tables: itself, its place among the fonts kept and among the page's. Measured about 200.
const FONT_BYTES: usize = 224 + 128;
const _: () = assert!(size_of::<Font>() + 128 <= FONT_BYTES);
/// What a piece of text is counted at in a list: its size where pointers take eight bytes
const PIECE_BYTES: usize = 16;
const _: () = assert!(size_of::<Piece>() <= PIECE_BYTES);
/// What each code stands for where nothing says
const UNKNOWN: &[&str; 256] = &["\u{fffd}"; 256];

/// Why a font isn't made
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum Fault {
    /// pypdf leaves the font out (its `AttributeError` and `TypeError`)
    Left,
    /// The page can't be read
    Failed(PdfError),
}

impl From<PdfError> for Fault {
    fn from(e: PdfError) -> Fault {
        Fault::Failed(e)
    }
}

impl From<Stop> for Fault {
    fn from(_: Stop) -> Fault {
        Fault::Failed(PdfError::TooMuch)
    }
}

impl From<Fault> for PdfError {
    fn from(fault: Fault) -> PdfError {
        match fault {
            Fault::Left => PdfError::Damaged,
            Fault::Failed(e) => e,
        }
    }
}

pub(crate) struct Font {
    encoding: Encoding,
    map: CharMap,
    /// In the order the file first says each code
    widths: IndexMap<u32, f64>,
    default_width: f64,
    pub space_width: f64,
    pub space_char: Vec<u32>,
    pub interpretable: bool,
    /// What it takes in memory
    pub bytes: usize,
}

fn width_of(widths: &IndexMap<u32, f64>, code: &[u32]) -> Option<f64> {
    match code {
        [one] => widths.get(one).copied(),
        _ => None,
    }
}

impl Font {
    /// The font pypdf uses where a name has none: every code unknown
    pub fn unknown() -> Font {
        Font {
            encoding: Encoding::Table(Table::Stock(UNKNOWN)),
            map: CharMap::new(),
            widths: IndexMap::new(),
            default_width: 500.0,
            space_width: 250.0,
            space_char: vec![32],
            interpretable: true,
            bytes: 0,
        }
    }

    /// The layout's stand-in for a font the page doesn't have: nothing it shows is taken
    pub fn missing() -> Font {
        Font {
            encoding: Encoding::Table(Table::Empty),
            interpretable: false,
            ..Font::unknown()
        }
    }

    /// The font plain extraction starts with, before any is chosen
    pub fn first() -> Font {
        let table = cmap::named("/WinAnsiEncoding").unwrap_or(Table::Empty);
        Font {
            encoding: Encoding::Table(table),
            ..Font::unknown()
        }
    }

    /// The font of `dict`. What its tables take is held while they are made; the caller holds [`Font::bytes`] of the
    /// one it is given.
    pub fn load(dict: &Dict, doc: &mut Document, b: &mut Budget) -> Result<Font, Fault> {
        let mut held = 0;
        let font = Font::build(dict, doc, &mut held, b);
        b.release(held);
        font
    }

    fn build(
        dict: &Dict,
        doc: &mut Document,
        held: &mut usize,
        b: &mut Budget,
    ) -> Result<Font, Fault> {
        b.cells(LOAD_CELLS)?;
        // pypdf takes neither of these two by a reference
        let subtype = dict.get("/Subtype");
        let is = |what: &'static str| subtype.is_some_and(|s| s.is(what));
        let mut encoding = cmap::encoding(dict, doc, held, b)?;
        let (mut map, bytes) = cmap::to_unicode(dict, doc, held, b)?;
        if let Encoding::Table(table) = &mut encoding {
            for code in bytes {
                table.set(usize::from(code), Said::Stock(of_byte(code)));
            }
        }
        let mut widths = IndexMap::new();
        // whether the widths are floats of Python's own, which its `sum` adds with a carry
        let mut carried = false;
        let mut flags = 32i64;
        let mut missing = 0.0;
        let mut interpretable = true;
        if is("/Type1") || is("/MMType1") || is("/TrueType") || is("/Type3") {
            let type3 = is("/Type3");
            if type3 && !dict.contains_key("/ToUnicode") {
                interpretable = known_glyphs(dict, doc, b)?;
            }
            if interpretable {
                let scale = match type3 {
                    true => Some(type3_scale(dict, doc, b)?),
                    false => None,
                };
                let base = match dict.get("/BaseFont").and_then(Obj::name) {
                    Some(name) => Some(name.text(b)?.clone()),
                    None => None,
                };
                let base = base.as_deref().and_then(|n| n.strip_prefix('/'));
                let base = base.unwrap_or("Unknown");
                if dict.contains_key("/Widths") {
                    listed_widths(dict, doc, b, scale, &mut widths)?;
                    taken(b, held, widths.len().saturating_mul(WIDTH_BYTES))?;
                    carried = scale.is_some();
                } else if let Some((_, core_flags, known)) = CORE.iter().find(|(n, ..)| *n == base)
                {
                    flags = i64::from(*core_flags);
                    let Encoding::Table(table) = &encoding else {
                        return Err(Fault::Left);
                    };
                    b.cells(CORE_CELLS)?;
                    for (code, said) in table.codes() {
                        let mut chars = said.chars();
                        let (Some(c), None) = (chars.next(), chars.next()) else {
                            continue;
                        };
                        if let Ok(at) = known.binary_search_by_key(&c, |(k, _)| *k)
                            && let Some((_, w)) = known.get(at)
                        {
                            taken(b, held, WIDTH_BYTES)?;
                            widths.insert(code, f64::from(*w));
                        }
                    }
                }
                if dict.contains_key("/FontDescriptor") {
                    let descriptor = doc.value(dict, "/FontDescriptor", b)?.unwrap_or_default();
                    let descriptor = descriptor.dict().cloned().ok_or(Fault::Left)?;
                    if let Some(w) = descriptor.get("/MissingWidth").and_then(Obj::number) {
                        missing = w * scale.unwrap_or(1.0);
                    }
                    flags = descriptor_flags(&descriptor, doc, b)?;
                } else if dict.contains_key("/FontBBox") {
                    flags = 32;
                }
            }
        } else {
            let found = doc.value(dict, "/DescendantFonts", b)?.unwrap_or_default();
            let first = found.array().and_then(Array::first).cloned();
            if let Some(first) = first
                && let Some(descendant) = doc.resolve(&first, b)?.dict().cloned()
            {
                cid_widths(&descendant, doc, held, b, &mut widths)?;
                if let Some(w) = descendant.get("/DW").and_then(Obj::number) {
                    missing = w;
                }
                let descriptor = match doc.value(&descendant, "/FontDescriptor", b)? {
                    Some(Obj::Null | Obj::Bool(_) | Obj::Int(_) | Obj::Real(_)) => {
                        return Err(Fault::Left);
                    }
                    found => found.and_then(|d| d.dict().cloned()).unwrap_or_default(),
                };
                flags = descriptor_flags(&descriptor, doc, b)?;
            }
        }
        let space_char = space_char(&encoding, &map);
        let fixed = flags & FIXED_PITCH != 0;
        let space = width_of(&widths, &space_char);
        let default_width = match space {
            _ if widths.is_empty() => 500.0,
            Some(w) if w != 0.0 && fixed => w,
            Some(w) if w != 0.0 => (2.0 * w).trunc(),
            _ => {
                let valid = || widths.values().copied().filter(|w| *w > 0.0);
                let sum = if carried {
                    py_sum(valid())
                } else {
                    valid().fold(0.0, |sum, w| sum + w)
                };
                match valid().count() {
                    0 => 500.0,
                    n => floor_div(sum, n as f64),
                }
            }
        };
        let space_width = match space {
            Some(w) if w > 0.0 => w,
            _ if fixed => default_width,
            _ => floor_div(default_width, 2.0),
        };
        let table = match &encoding {
            Encoding::Table(table) => table.bytes(),
            _ => 0,
        };
        let mapped: usize = map
            .iter()
            .map(|(k, v)| k.len() * 4 + v.len() + MAPPING_BYTES)
            .sum();
        let bytes = widths.len().saturating_mul(WIDTH_BYTES) + table + mapped + FONT_BYTES;
        // both grew by doubling: kept, they have the room their entries are counted at
        widths.shrink_to_fit();
        map.shrink_to_fit();
        Ok(Font {
            encoding,
            map,
            widths,
            default_width: if missing > 0.0 {
                missing
            } else {
                default_width
            },
            space_width,
            space_char,
            interpretable,
            bytes,
        })
    }

    /// The codes of a shown string
    pub fn decode(&self, data: &[u8]) -> Result<Vec<u32>, PdfError> {
        if data.len() > MOST_CODES {
            return Err(PdfError::TooMuch);
        }
        match &self.encoding {
            Encoding::Table(_) => Ok(data.iter().map(|&b| u32::from(b)).collect()),
            Encoding::Wide => Ok(cmap::wide(data).unwrap_or_else(|| cmap::wide_replaced(data))),
            Encoding::Unread => Err(PdfError::Damaged),
        }
    }

    /// Gives `take` what each code stands for, as one piece a code or a character, until it has had enough. Each code
    /// costs a cell, and what is said for it its length, each time.
    pub fn characters<'a>(
        &'a self,
        codes: &[u32],
        b: &mut Budget,
        take: &mut impl FnMut(Piece<'a>, &mut Budget) -> Result<bool, PdfError>,
    ) -> Result<(), PdfError> {
        b.cells(codes.len())?;
        // bytes said and not yet charged: sixteen are a cell
        let mut said_bytes = 0usize;
        for &code in codes {
            let mapped = self.map.get([code].as_slice()).map(String::as_str);
            let own = || Piece::Code(char::from_u32(code).unwrap_or('\u{fffd}'));
            let more = match (&self.encoding, mapped) {
                (_, Some(said)) => {
                    said_bytes = said_bytes.saturating_add(said.len());
                    take(Piece::Said(said), b)?
                }
                (Encoding::Table(table), None) => {
                    let at = usize::try_from(code).ok(); // weakened: a code below nought is in no table
                    match at.and_then(|at| table.get(at)) {
                        Some(said) => {
                            // a long one is taken a character at a time
                            if said.len() > 4 {
                                said_bytes =
                                    said_bytes.saturating_add(said.len().saturating_mul(4));
                            }
                            let mut more = true;
                            for c in said.chars() {
                                more = take(Piece::Code(c), b)?;
                                if !more {
                                    break;
                                }
                            }
                            more
                        }
                        None => take(own(), b)?,
                    }
                }
                (_, None) => take(own(), b)?,
            };
            if said_bytes >= 16 {
                b.cells(said_bytes / 16)?;
                said_bytes %= 16;
            }
            if !more {
                break;
            }
        }
        Ok(())
    }

    /// The pieces of `codes`' text, which is held to the most that is read, and what is held for their list: twice its
    /// room, since run right to left they are kept apart until their end. The caller releases that. Pieces that `taken`
    /// takes, from the first on, are not listed.
    pub fn pieces<'a>(
        &'a self,
        codes: &[u32],
        b: &mut Budget,
        mut taken: impl FnMut(&Piece<'a>) -> bool,
    ) -> Result<(Vec<Piece<'a>>, usize), PdfError> {
        let mut pieces = Vec::new();
        let (mut bytes, mut held) = (0, 0usize);
        self.characters(codes, b, &mut |piece, b| {
            bytes += piece.bytes();
            if pieces.is_empty() && taken(&piece) {
                return Ok(bytes <= MOST_TEXT);
            }
            if pieces.len() == pieces.capacity() {
                let more = pieces.capacity().max(8);
                let room = more.saturating_mul(2 * PIECE_BYTES);
                b.hold(room)?;
                held = held.saturating_add(room);
                pieces.reserve_exact(more);
            }
            pieces.push(piece);
            Ok(bytes <= MOST_TEXT)
        })?;
        if bytes > MOST_TEXT {
            return Err(PdfError::TooMuch);
        }
        Ok((pieces, held))
    }

    /// The text of `codes`, held to the most that is read
    pub fn text(&self, codes: &[u32], b: &mut Budget) -> Result<String, PdfError> {
        let mut out = String::new();
        self.characters(codes, b, &mut |piece, _| {
            piece.push(&mut out);
            Ok(out.len() <= MOST_TEXT)
        })?;
        if out.len() > MOST_TEXT {
            return Err(PdfError::TooMuch);
        }
        Ok(out)
    }

    fn spacing(&self, codes: &[u32], character: f64, word: f64) -> f64 {
        if matches!(self.encoding, Encoding::Wide) {
            let units: usize = codes.iter().map(|&c| if c > 0xffff { 2 } else { 1 }).sum();
            return character * units as f64;
        }
        let spaces = codes.iter().filter(|&&c| c == 32).count();
        character * codes.len() as f64 + word * spaces as f64
    }

    /// How far `codes` move, in thousandths of the text's unit
    pub fn advance(
        &self,
        codes: &[u32],
        size: f64,
        character: f64,
        word: f64,
        scaling: f64,
    ) -> f64 {
        let space = match self.space_char.as_slice() {
            [one] => Some(*one),
            _ => None,
        };
        let mut width = 0.0;
        for &code in codes {
            width += if Some(code) == space {
                self.space_width
            } else {
                self.widths
                    .get(&code)
                    .copied()
                    .unwrap_or(self.default_width)
            };
        }
        (width * size + self.spacing(codes, character, word) * 1000.0) * scaling
    }
}

/// A character of a shown string: a map's whole text, or one character
pub(crate) enum Piece<'a> {
    Said(&'a str),
    Code(char),
}

impl Piece<'_> {
    /// The bytes it takes as text
    fn bytes(&self) -> usize {
        match self {
            Piece::Said(s) => s.len(),
            Piece::Code(c) => c.len_utf8(),
        }
    }

    pub fn push(&self, out: &mut String) {
        match self {
            Piece::Said(s) => out.push_str(s),
            Piece::Code(c) => out.push(*c),
        }
    }
}

fn space_char(encoding: &Encoding, map: &CharMap) -> Vec<u32> {
    if let Some((code, _)) = map.iter().find(|(_, said)| *said == " ") {
        return code.clone();
    }
    if let Encoding::Table(table) = encoding
        && let Some((code, _)) = table.codes().find(|(_, said)| *said == " ")
    {
        return vec![code];
    }
    vec![32]
}

/// Whether every name in a Type3 font's `/CharProcs` is a glyph's. pypdf goes through whatever the value is; one that is
/// written out and is nought, it passes by.
fn known_glyphs(dict: &Dict, doc: &mut Document, b: &mut Budget) -> Result<bool, Fault> {
    let Some(written) = dict.get("/CharProcs") else {
        return Ok(true);
    };
    let procs = match written {
        Obj::Int(0) => return Ok(true),
        Obj::Real(x) if *x == 0.0 => return Ok(true),
        other => doc.resolve(other, b)?,
    };
    let known = |name: &Name, b: &mut Budget| -> Result<bool, PdfError> {
        Ok(cmap::glyph(name.text(b)?).is_some())
    };
    let names = |dict: &Dict, stream: bool, b: &mut Budget| -> Result<bool, Fault> {
        for (name, _) in dict.entries(b)? {
            // a stream's length is how it is written, not one of its keys
            if !(stream && name.is("/Length")) && !known(&name, b)? {
                return Ok(false);
            }
        }
        Ok(true)
    };
    Ok(match &procs {
        Obj::Dict(procs) => names(procs, false, b)?,
        Obj::Stream(s) => names(&s.dict, true, b)?,
        Obj::Array(list) => {
            for item in list.items(b)? {
                let Some(name) = item.name() else {
                    return Ok(false);
                };
                if !known(name, b)? {
                    return Ok(false);
                }
            }
            true
        }
        // a string's or a name's characters are no glyphs
        Obj::Str(s) => s.is_empty(),
        Obj::Name(_) => false,
        Obj::Null | Obj::Bool(_) | Obj::Int(_) | Obj::Real(_) | Obj::Ref(_) => {
            return Err(Fault::Left);
        }
    })
}

fn type3_scale(dict: &Dict, doc: &mut Document, b: &mut Budget) -> Result<f64, PdfError> {
    let matrix = doc.value(dict, "/FontMatrix", b)?.unwrap_or_default();
    let horizontal = matrix
        .array()
        .filter(|a| a.len() == 6)
        .and_then(Array::first)
        .and_then(Obj::number);
    let scale = horizontal.map(|h| h.abs() * 1000.0);
    Ok(scale.filter(|s| s.is_finite() && *s > 0.0).unwrap_or(1.0))
}

fn descriptor_flags(descriptor: &Dict, doc: &mut Document, b: &mut Budget) -> Result<i64, Fault> {
    let mut found = false;
    for file in ["/FontFile", "/FontFile2", "/FontFile3"] {
        let Some(value) = descriptor.get(file) else {
            continue;
        };
        if found {
            return Err(Fault::Failed(PdfError::Damaged));
        }
        found = true;
        // one that the file doesn't have is nothing pypdf can ask for its object
        match doc.missing(value, b) {
            Ok(true) => return Err(Fault::Left),
            // nor is one it can't read, which it only warns of
            Ok(false) | Err(PdfError::Damaged) => {}
            Err(e) => return Err(e.into()),
        }
    }
    Ok(match doc.value(descriptor, "/Flags", b)? {
        Some(flags) => flags.int().ok_or(Fault::Left)?,
        None => 32,
    })
}

/// A simple font's `/Widths`
fn listed_widths(
    dict: &Dict,
    doc: &mut Document,
    b: &mut Budget,
    scale: Option<f64>,
    widths: &mut IndexMap<u32, f64>,
) -> Result<(), Fault> {
    let Some(written) = dict.get("/Widths") else {
        return Ok(());
    };
    if doc.missing(written, b)? {
        return Err(Fault::Left);
    }
    let Obj::Array(listed) = doc.resolve(written, b)? else {
        return Ok(());
    };
    if listed.len() > 256 {
        return Err(PdfError::TooMuch.into());
    }
    let first = match dict.get("/FirstChar") {
        Some(v) => v.number(),
        None => Some(0.0),
    };
    let Some(first) = first.map(|f| f as i64).filter(|f| *f >= 0) else {
        return Ok(());
    };
    for (code, width) in (first..=SIMPLE_MAX_CODE).zip(listed.items(b)?) {
        let width = match width {
            // by a reference pypdf takes a number alone
            Obj::Ref(_) => match doc.resolve(width, b)? {
                number @ (Obj::Int(_) | Obj::Real(_)) => number,
                _ => return Err(Fault::Left),
            },
            written => written.clone(),
        };
        let width = match scale {
            Some(scale) => python_float(&width, b)? * scale,
            None => python_int(&width, b)?,
        };
        widths.insert(u32::try_from(code).map_err(|_| PdfError::Damaged)?, width);
    }
    Ok(())
}

/// `float()` of a width
fn python_float(value: &Obj, b: &mut Budget) -> Result<f64, Fault> {
    match value {
        Obj::Int(_) | Obj::Real(_) | Obj::Str(_) => {
            float(Some(value), b)?.ok_or(Fault::Failed(PdfError::Damaged))
        }
        Obj::Name(_) => Err(Fault::Failed(PdfError::Damaged)),
        _ => Err(Fault::Left),
    }
}

/// `int()` of a width
fn python_int(value: &Obj, b: &mut Budget) -> Result<f64, Fault> {
    match value {
        Obj::Str(s) => int(latin1(s.bytes(b)?).as_bytes())
            .map(|n| n as f64)
            .ok_or(Fault::Failed(PdfError::Damaged)),
        _ => python_float(value, b).map(f64::trunc),
    }
}

/// A composite font's `/W`
fn cid_widths(
    font: &Dict,
    doc: &mut Document,
    held: &mut usize,
    b: &mut Budget,
    widths: &mut IndexMap<u32, f64>,
) -> Result<(), Fault> {
    let listed = match doc.value(font, "/W", b)? {
        None => return Ok(()),
        Some(Obj::Array(listed)) => listed,
        // a dictionary's keys are no numbers, and an empty string has nothing in it
        Some(Obj::Dict(_) | Obj::Stream(_)) => return Ok(()),
        Some(Obj::Str(s)) if s.is_empty() => return Ok(()),
        Some(_) => return Err(Fault::Left),
    };
    let mut total = 0i64;
    // how many more entries a range may name, and holds them to it
    let mut counted = |count: i64, b: &mut Budget| -> Result<(), PdfError> {
        total = total.saturating_add(count);
        if !(0..=MAX_CID_RANGE).contains(&count) || total > MAX_WIDTHS {
            return Err(PdfError::TooMuch);
        }
        Ok(b.cells(usize::try_from(count).unwrap_or(0))?)
    };
    let code = |n: i64| {
        u32::try_from(n)
            .ok()
            .filter(|n| *n <= 0x10_FFFF)
            .ok_or(PdfError::Damaged)
    };
    let mut said = |widths: &mut IndexMap<u32, f64>, cid, width, b: &mut Budget| {
        if widths.insert(code(cid)?, width).is_none() {
            taken(b, held, WIDTH_BYTES)?;
        }
        Ok::<(), PdfError>(())
    };
    let entries = listed.items(b)?;
    let mut at = 0;
    while let Some(entry) = entries.get(at) {
        at += 1;
        let Some(start) = doc.resolve(entry, b)?.number() else {
            continue;
        };
        let start = start as i64;
        let next = match entries.get(at) {
            Some(next) => doc.resolve(next, b)?,
            None => Obj::Null,
        };
        if let Obj::Array(list) = &next {
            let count = i64::try_from(list.len()).unwrap_or(i64::MAX);
            counted(count, b)?;
            // room for all at once: grown by doubling, a long list is moved and placed again and again
            widths.reserve(list.len());
            for (past, width) in (0i64..).zip(list.items(b)?) {
                let width = doc.resolve(width, b)?.number().ok_or(Fault::Left)?;
                // a number past any there is names no code
                let cid = start.checked_add(past).ok_or(PdfError::Damaged)?;
                said(widths, cid, width, b)?;
            }
            at += 1;
        } else if let Some(length) = characters_of(&next, b)? {
            // a string or a name is a list of its characters to pypdf, and no character is a width
            counted(length, b)?;
            return Err(Fault::Left);
        } else if let Some(stop) = next.number()
            && let Some(constant) = entries.get(at + 1)
            && let Some(constant) = doc.resolve(constant, b)?.number()
        {
            let stop = stop as i64;
            let count = stop.saturating_sub(start).saturating_add(1);
            counted(count, b)?;
            widths.reserve(usize::try_from(count).unwrap_or(0));
            for cid in start..=stop {
                said(widths, cid, constant, b)?;
            }
            at += 2;
        }
    }
    Ok(())
}

/// The number of characters of a string or a name that has any
fn characters_of(value: &Obj, b: &mut Budget) -> Result<Option<i64>, PdfError> {
    let length = match value {
        Obj::Str(s) => s.len(),
        Obj::Name(name) => name.text(b)?.chars().count(),
        _ => 0,
    };
    Ok(i64::try_from(length).ok().filter(|n| *n > 0))
}
