//! A font's encoding and its `/ToUnicode` map, as pypdf 7.4.1 reads them

use indexmap::IndexMap;
use pycompat::text::strip;
use std::collections::HashSet;
use std::rc::Rc;
use std::sync::LazyLock;

use super::PdfError;
use super::document::Document;
use super::parse::{self, Dict, Obj, Str, gone, space, unhex};
use super::tables::{ENCODINGS, GLYPHS};
use crate::import::Budget;

const MAPPING_LIMIT: usize = 100_000;
const CODE_DIGITS: usize = 16;
const STRING_DIGITS: usize = 1024;
/// What a mapping takes in a map beside its code and its text: the entry and the two of them on the heap
pub(crate) const MAPPING_BYTES: usize = 144;
/// What a code's place in a font's own table is counted at: its size where pointers take eight bytes
const SAID_BYTES: usize = 24;
const _: () = assert!(size_of::<Said>() <= SAID_BYTES);
/// What a mapping costs in cells: measured up to 450 ns to read and keep one from a range, at 40 ns a cell
const MAPPING_CELLS: usize = 12;
/// What a code that `/Differences` gives a glyph costs in cells: measured up to 350 ns, its name looked up and its
/// text made, at 40 ns a cell
const DIFFERENCE_CELLS: usize = 8;
/// What the table a font with `/Differences` has of its own costs beside its names: made, gone through and dropped,
/// measured up to 5 us on musl
const OWN_TABLE_CELLS: usize = 128;
/// What a `dup` line of a font's program costs in cells: measured about 100 ns
const DUP_CELLS: usize = 3;
/// Bytes a map's preparing takes for each of its own once the blanks at both ends are off: its copies with words put on
/// lines of their own, then the words without their brackets and with spaces around the list marks. Measured under five.
const PREPARING: usize = 5;
/// The largest `/ToUnicode` map read: a whole one of [`MAPPING_LIMIT`] codes is well under it
const MOST_CMAP: usize = 8 << 20;

/// What one code stands for
#[derive(Clone)]
pub(crate) enum Said {
    Stock(&'static str),
    /// A text made for a font, which more than one code may share
    Shared(Rc<str>),
}

impl Said {
    pub fn text(&self) -> &str {
        match self {
            Said::Stock(text) => text,
            Said::Shared(text) => text,
        }
    }
}

/// A stock table: what pypdf's named encoding says for each of the 256 codes
pub(crate) type Stock = &'static [&'static str; 256];

/// What each code of a byte stands for
pub(crate) enum Table {
    /// A stock one, which every font that has it shares: it takes nothing
    Stock(Stock),
    /// A font's own: a stock one that a map, a list of differences or the font's program changes
    Own(Box<[Said]>),
    /// No code is in it
    Empty,
}

/// What a text takes on the heap beside its bytes: the block's header, its counts and rounding
const SHARED_BYTES: usize = 40;

impl Table {
    pub fn get(&self, code: usize) -> Option<&str> {
        match self {
            Table::Stock(table) => table.get(code).copied(),
            Table::Own(table) => table.get(code).map(Said::text),
            Table::Empty => None,
        }
    }

    /// Each code with what it stands for
    pub fn codes(&self) -> impl Iterator<Item = (u32, &str)> {
        (0u32..=255).map_while(|code| {
            let at = usize::try_from(code).ok()?;
            Some((code, self.get(at)?))
        })
    }

    /// Gives a code of the table another text
    pub fn set(&mut self, code: usize, said: Said) {
        if self.get(code).is_none_or(|had| had == said.text()) {
            return;
        }
        if let Table::Stock(table) = self {
            *self = Table::Own(table.iter().map(|&s| Said::Stock(s)).collect());
        }
        if let Table::Own(table) = self
            && let Some(place) = table.get_mut(code)
        {
            *place = said;
        }
    }

    /// What it takes in memory; a text that many codes share is counted once
    pub fn bytes(&self) -> usize {
        let Table::Own(table) = self else {
            return 0;
        };
        let mut seen = HashSet::new();
        let texts: usize = table
            .iter()
            .filter_map(|said| match said {
                Said::Shared(text) => seen
                    .insert(Rc::as_ptr(text))
                    .then_some(text.len() + SHARED_BYTES),
                Said::Stock(_) => None,
            })
            .sum();
        table.len() * SAID_BYTES + texts
    }
}

/// The character of a byte's number, as a text that takes nothing
pub(crate) fn of_byte(code: u8) -> &'static str {
    static ALL: LazyLock<String> = LazyLock::new(|| (0..=255u8).map(char::from).collect());
    let code = usize::from(code);
    // those from 128 on take two bytes each
    let (from, length) = match code.checked_sub(128) {
        Some(past) => (128 + 2 * past, 2),
        None => (code, 1),
    };
    ALL.get(from..from + length).unwrap_or_default()
}

/// What the bytes of a shown string stand for
pub(crate) enum Encoding {
    /// A byte is a code, and this is what each stands for
    Table(Table),
    /// Two bytes are a code, as UTF-16 has them
    Wide,
    /// A code page that isn't read
    Unread,
}

/// A code's text, by the code's characters
pub(crate) type CharMap = IndexMap<Vec<u32>, String>;

/// Holds `bytes` more for the font in hand, which `held` counts
pub(crate) fn taken(b: &mut Budget, held: &mut usize, bytes: usize) -> Result<(), PdfError> {
    b.hold(bytes)?;
    *held = held.saturating_add(bytes);
    Ok(())
}

pub(crate) fn glyph(name: &str) -> Option<&'static str> {
    let at = GLYPHS.binary_search_by(|(n, _)| (*n).cmp(name)).ok()?;
    GLYPHS.get(at).map(|(_, v)| *v)
}

pub(crate) fn named(name: &str) -> Option<Table> {
    let (_, table) = ENCODINGS.iter().find(|(n, _)| *n == name)?;
    Some(Table::Stock(table))
}

fn standard() -> Table {
    named("/StandardEncoding").unwrap_or(Table::Empty)
}

/// What a glyph's name stands for
fn of_name(name: &str) -> Option<Said> {
    if let Some(found) = glyph(name) {
        return Some(Said::Stock(found));
    }
    let digits = name
        .strip_prefix("/uni")
        .or_else(|| name.strip_prefix("/u"))?;
    // as Python's `int()` reads them: a sign, `0x` and `_` between digits are taken
    let digits = nibbles(strip(digits).as_bytes()).ok()?;
    let code =
        (digits.len() <= 8).then(|| digits.iter().fold(0u32, |n, &d| (n << 4) | u32::from(d)))?;
    let said = || {
        let said = char::from_u32(code).unwrap_or('\u{fffd}').to_string();
        Said::Shared(said.into())
    };
    (code <= 0x10_FFFF).then(said)
}

/// UTF-16 big-endian with its lone surrogates kept; None for an odd number of bytes
pub(crate) fn wide(bytes: &[u8]) -> Option<Vec<u32>> {
    let (pairs, rest) = bytes.as_chunks::<2>();
    rest.is_empty().then_some(())?;
    let units = pairs.iter().map(|p| u16::from_be_bytes(*p));
    Some(
        char::decode_utf16(units)
            .map(|c| match c {
                Ok(c) => u32::from(c),
                Err(e) => u32::from(e.unpaired_surrogate()),
            })
            .collect(),
    )
}

/// An odd number of bytes as Python's UTF-16 reads them when asked to replace what it can't: every surrogate
/// without its other half is U+FFFD, and a high one with less than a pair of bytes after it takes them with it
pub(crate) fn wide_replaced(bytes: &[u8]) -> Vec<u32> {
    let (pairs, _) = bytes.as_chunks::<2>();
    let mut units = pairs.iter().map(|p| u16::from_be_bytes(*p)).peekable();
    let mut codes = Vec::with_capacity(pairs.len() + 1);
    while let Some(unit) = units.next() {
        if (0xD800..0xDC00).contains(&unit) {
            let Some(next) = units.peek().copied() else {
                codes.push(0xfffd);
                return codes;
            };
            if (0xDC00..0xE000).contains(&next) {
                units.next();
                let high = u32::from(unit - 0xD800) << 10;
                codes.push(0x10000 + high + u32::from(next - 0xDC00));
                continue;
            }
        }
        let code = char::from_u32(u32::from(unit)).map_or(0xfffd, u32::from);
        codes.push(code);
    }
    // the byte left over
    codes.push(0xfffd);
    codes
}

pub(crate) fn text(codes: &[u32]) -> String {
    codes
        .iter()
        .map(|&c| char::from_u32(c).unwrap_or('\u{fffd}'))
        .collect()
}

fn predefined(name: &str) -> Option<Encoding> {
    let stem = name
        .strip_suffix("-H")
        .or_else(|| name.strip_suffix("-V"))?;
    Some(match stem {
        "/Identity" | "/UniCNS-UTF16" | "/UniGB-UTF16" | "/UniJIS-UTF16" => Encoding::Wide,
        "/GB-EUC" | "/GBpc-EUC" | "/GBK-EUC" | "/GBK2K" | "/ETen-B5" | "/ETenms-B5"
        | "/90ms-RKSJ" => Encoding::Unread,
        _ => return None,
    })
}

/// The codes a Type 1 font's own program names: what each of the 256 stands for, where it says
type Own = Vec<Option<Said>>;

fn embedded(font: &Dict, doc: &mut Document, b: &mut Budget) -> Result<Own, PdfError> {
    let found = Own::new();
    let Some(descriptor) = doc.value(font, "/FontDescriptor", b)? else {
        return Ok(found);
    };
    let Some(descriptor) = descriptor.dict().cloned() else {
        return Ok(found);
    };
    // a `/FontFile3` is read by nothing 0.4.2 has
    let Some(Obj::Stream(file)) = doc.value(&descriptor, "/FontFile", b)? else {
        return Ok(found);
    };
    let data = doc.unpacked(&file, b)?;
    let found = program_codes(&data, b);
    b.release(data.len());
    doc.recycle(data);
    found
}

/// The first four words of a line of a font's program, as Python splits it once a space is put before each `/`
fn words(line: &[u8]) -> impl Iterator<Item = &[u8]> {
    let mut rest = line;
    std::iter::from_fn(move || {
        let from = rest.iter().position(|b| !b.is_ascii_whitespace())?;
        rest = rest.get(from..)?;
        let end = rest
            .iter()
            .skip(1)
            .position(|&b| b.is_ascii_whitespace() || b == b'/')
            .map_or(rest.len(), |end| end + 1);
        let (word, after) = rest.split_at_checked(end)?;
        rest = after;
        Some(word)
    })
    .take(4)
}

fn program_codes(data: &[u8], b: &mut Budget) -> Result<Own, PdfError> {
    let mut found = vec![None; 256];
    gone(b, data.len())?;
    let program = match data.windows(6).position(|w| w == b"eexec\n") {
        Some(end) => data.get(..end).unwrap_or_default(),
        None => data,
    };
    let Some(at) = program.windows(9).position(|w| w == b"/Encoding") else {
        return Ok(found);
    };
    let part = program.get(at + 9..).unwrap_or_default();
    // up to a second `/Encoding`
    let end = part.windows(9).position(|w| w == b"/Encoding");
    let part = end.and_then(|e| part.get(..e)).unwrap_or(part);
    for line in part.split(|&b| b == b'\n' || b == b'\r') {
        if !line.starts_with(b"dup") {
            continue;
        }
        b.cells(DUP_CELLS)?;
        let mut words = words(line).skip(1);
        let (Some(code), Some(name), Some(b"put")) = (words.next(), words.next(), words.next())
        else {
            continue;
        };
        let code = std::str::from_utf8(code).ok().and_then(|c| c.parse().ok());
        if let Some(code) = code
            && let Some(place) = found.get_mut::<usize>(code)
        {
            // what reading the name takes: it as text, and its digits if it names a character by number
            let working = name.len().saturating_mul(3);
            b.hold(working)?;
            if let Some(said) = of_name(&parse::latin1(name)) {
                *place = Some(said);
            }
            b.release(working);
        }
    }
    Ok(found)
}

/// The font's `/Encoding`
pub(crate) fn encoding(
    font: &Dict,
    doc: &mut Document,
    held: &mut usize,
    b: &mut Budget,
) -> Result<Encoding, PdfError> {
    let given = doc
        .value(font, "/Encoding", b)?
        .filter(|e| !matches!(e, Obj::Null));
    let dict = given.as_ref().and_then(Obj::dict).cloned();
    let no_base = dict
        .as_ref()
        .is_some_and(|d| !d.contains_key("/BaseEncoding"));
    // taken as it is written, not through a reference
    let subtype = font.get("/Subtype").cloned().unwrap_or_default();
    let own = if (given.is_none() || no_base) && subtype.is("/Type1") {
        embedded(font, doc, b)?
    } else {
        Own::new()
    };
    let correct = |table: &mut Table| {
        for (code, said) in own.iter().enumerate() {
            if let Some(said) = said {
                table.set(code, said.clone());
            }
        }
    };
    let differences = match &dict {
        Some(d) => doc.value(d, "/Differences", b)?,
        None => None,
    };
    if given.is_none() || (no_base && differences.is_none()) {
        let base = doc.value(font, "/BaseFont", b)?.unwrap_or_default();
        let base = match base.name() {
            Some(name) => named(name.text(b)?),
            None => None,
        };
        let mut table = base.unwrap_or_else(standard);
        correct(&mut table);
        return Ok(Encoding::Table(table));
    }
    let mut table = match &given {
        Some(Obj::Name(name)) => {
            let name = name.text(b)?;
            match named(name) {
                Some(table) => table,
                None => {
                    if let Some(found) = predefined(name) {
                        return Ok(found);
                    }
                    if name.contains("-UCS2-") || subtype.is("/Type0") {
                        return Ok(Encoding::Wide);
                    }
                    standard()
                }
            }
        }
        _ => match dict.as_ref().filter(|_| !no_base) {
            Some(d) => {
                let base = doc.value(d, "/BaseEncoding", b)?.unwrap_or_default();
                let base = match base.name() {
                    Some(name) => named(name.text(b)?),
                    None => None,
                };
                base.unwrap_or_else(standard)
            }
            None => standard(),
        },
    };
    if let Some(differences) = differences {
        correct(&mut table);
        differ(&mut table, &differences, doc, held, b)?;
    }
    Ok(Encoding::Table(table))
}

/// Puts in `table` what `/Differences` says for its codes
fn differ(
    table: &mut Table,
    differences: &Obj,
    doc: &mut Document,
    held: &mut usize,
    b: &mut Budget,
) -> Result<(), PdfError> {
    let Some(entries) = differences.array() else {
        return Ok(());
    };
    b.cells(OWN_TABLE_CELLS)?;
    // the glyph each code is given last: one that another takes the place of is never read
    let length = table.codes().count();
    let mut given: Vec<Option<Obj>> = vec![None; length];
    let length = i64::try_from(length).unwrap_or(0);
    let mut code = 0i64;
    for entry in entries.items(b)? {
        match doc.resolve(entry, b)? {
            Obj::Int(n) => code = n,
            // pypdf takes a string for a glyph's name too
            glyph @ (Obj::Name(_) | Obj::Str(_)) => {
                if code < length {
                    // as Python has it, a code below nought counts from the end
                    let from_end = if code < 0 {
                        code.saturating_add(length)
                    } else {
                        code
                    };
                    let at = usize::try_from(from_end).map_err(|_| PdfError::Damaged)?;
                    *given.get_mut(at).ok_or(PdfError::Damaged)? = Some(glyph);
                }
                code = code.saturating_add(1);
            }
            _ => {}
        }
    }
    let named = given.iter().flatten().count();
    b.cells(named.saturating_mul(DIFFERENCE_CELLS))?;
    // a string that more than one code has is read and kept once
    let mut read: Vec<(Str, Said)> = Vec::new();
    for (code, glyph) in given.into_iter().enumerate() {
        match glyph {
            Some(Obj::Name(name)) => {
                let name = name.text(b)?;
                let said = of_name(name).unwrap_or_else(|| Said::Shared(name.clone()));
                table.set(code, said);
            }
            Some(Obj::Str(string)) => {
                if let Some((_, said)) = read.iter().find(|(s, _)| s.same(&string)) {
                    table.set(code, said.clone());
                    continue;
                }
                let bytes = string.bytes(b)?;
                // as UTF-8 a byte past 127 takes two
                let long = bytes.len() + bytes.iter().filter(|&&c| !c.is_ascii()).count();
                taken(b, held, long)?;
                let name: Rc<str> = parse::latin1(bytes).into();
                let said = of_name(&name).unwrap_or(Said::Shared(name));
                table.set(code, said.clone());
                read.push((string, said));
            }
            _ => {}
        }
    }
    Ok(())
}

/// The map as it is built, and the codes in it that are numbers
#[derive(Default)]
struct Mapping {
    map: CharMap,
    codes: Vec<u32>,
    /// Bytes of a code, as the last line said
    width: usize,
    /// A range whose list isn't closed yet: the next code
    open: Option<i64>,
    /// Bytes held for the map
    held: usize,
}

/// A line that isn't taken: Python's ValueError, or a limit
enum Line {
    Passed,
    Stop(PdfError),
}

fn check(found: usize, most: usize) -> Result<(), Line> {
    if found > most {
        return Err(Line::Stop(PdfError::TooMuch));
    }
    Ok(())
}

fn unhexed(text: &[u8]) -> Result<Vec<u8>, Line> {
    let even = text.len().is_multiple_of(2);
    if !even || !text.iter().all(u8::is_ascii_hexdigit) {
        return Err(Line::Passed);
    }
    Ok(unhex(text))
}

/// The digits of a hex number of any size, from its first that isn't a nought, as Python's `int(text, 16)` reads it;
/// a number below nought has none that can be written
fn nibbles(text: &[u8]) -> Result<Vec<u8>, Line> {
    let (below, text) = match text {
        [b'-', rest @ ..] => (true, rest),
        [b'+', rest @ ..] => (false, rest),
        _ => (false, text),
    };
    let text = match text {
        [b'0', b'x' | b'X', b'_', rest @ ..] | [b'0', b'x' | b'X', rest @ ..] => rest,
        _ => text,
    };
    let mut out = Vec::with_capacity(text.len());
    for group in text.split(|&b| b == b'_') {
        if group.is_empty() {
            return Err(Line::Passed);
        }
        for &b in group {
            let digit = char::from(b).to_digit(16).ok_or(Line::Passed)?;
            let digit = u8::try_from(digit).map_err(|_| Line::Passed)?;
            if digit != 0 || !out.is_empty() {
                out.push(digit);
            }
        }
    }
    // `-0` is nought
    if below && !out.is_empty() {
        return Err(Line::Passed);
    }
    Ok(out)
}

/// One more than the number of these digits
fn count_up(digits: &mut Vec<u8>) {
    for d in digits.iter_mut().rev() {
        if *d < 15 {
            *d += 1;
            return;
        }
        *d = 0;
    }
    digits.insert(0, 1);
}

fn hexed(text: &[u8]) -> Result<i64, Line> {
    std::str::from_utf8(text)
        .ok()
        .and_then(|t| i64::from_str_radix(t, 16).ok())
        .ok_or(Line::Passed)
}

impl Mapping {
    fn source(&self, code: i64) -> Result<Vec<u32>, Line> {
        let fits = u32::try_from(self.width)
            .ok()
            .filter(|_| code >= 0)
            .is_some_and(|w| w >= 8 || code >> (w * 8) == 0);
        if !fits || self.width > 64 {
            return Err(Line::Stop(PdfError::Damaged));
        }
        let mut bytes = vec![0; self.width];
        let all = code.to_be_bytes();
        for (place, byte) in bytes.iter_mut().rev().zip(all.iter().rev()) {
            *place = *byte;
        }
        self.decoded(&bytes)
    }

    fn decoded(&self, bytes: &[u8]) -> Result<Vec<u32>, Line> {
        if self.width == 1 {
            return Ok(bytes.iter().map(|&b| u32::from(b)).collect());
        }
        wide(bytes).ok_or(Line::Passed)
    }

    fn insert(
        &mut self,
        from: Vec<u32>,
        to: String,
        code: i64,
        b: &mut Budget,
    ) -> Result<(), Line> {
        b.cells(MAPPING_CELLS).map_err(|e| Line::Stop(e.into()))?;
        let bytes = from.len() * 4 + to.len() + MAPPING_BYTES;
        taken(b, &mut self.held, bytes).map_err(Line::Stop)?;
        self.map.insert(from, to);
        self.codes.push(u32::try_from(code).unwrap_or(u32::MAX));
        Ok(())
    }

    fn put(&mut self, code: i64, destination: &[u8], b: &mut Budget) -> Result<(), Line> {
        // the destination is read first: a line with one that can't be read is passed over, whatever its code
        let to = wide(&unhexed(destination)?).ok_or(Line::Passed)?;
        self.insert(self.source(code)?, text(&to), code, b)
    }

    fn range(&mut self, line: &[u8], b: &mut Budget) -> Result<(), Line> {
        check(self.codes.len(), MAPPING_LIMIT)?;
        let mut words = line
            .split(|&b| space(b) || b == 12)
            .filter(|w| !w.is_empty());
        let mut closed = false;
        let mut next = match self.open {
            Some(next) => next,
            None => {
                // each held to its length before the next is looked for
                let first = words.next().ok_or(Line::Passed)?;
                check(first.len(), CODE_DIGITS)?;
                let last = words.next().ok_or(Line::Passed)?;
                check(last.len(), CODE_DIGITS)?;
                let (from, to) = (hexed(first)?, hexed(last)?);
                if from < 0 || to < 0 {
                    return Err(Line::Passed);
                }
                self.width = first.len().max(last.len()).div_ceil(2);
                let third = words.next().ok_or(Line::Passed)?;
                if third != b"[" {
                    check(third.len(), STRING_DIGITS)?;
                    let mut destination = nibbles(third)?;
                    let digits = third.len().max(4);
                    let count =
                        usize::try_from(to.saturating_sub(from).saturating_add(1)).unwrap_or(0);
                    check(self.codes.len().saturating_add(count), MAPPING_LIMIT)?;
                    for code in (from..=to).take(count) {
                        let zeros = digits.saturating_sub(destination.len());
                        // an odd number of digits is no bytes at all, however many
                        if !(zeros + destination.len()).is_multiple_of(2) {
                            return Err(Line::Passed);
                        }
                        check((zeros + destination.len()) / 2, CODE_DIGITS)?;
                        let mut written = vec![b'0'; zeros];
                        written.extend(destination.iter().map(|&n| {
                            b"0123456789ABCDEF".get(usize::from(n)).map_or(b'0', |&c| c)
                        }));
                        self.put(code, &written, b)?;
                        count_up(&mut destination);
                    }
                    self.open = None;
                    return Ok(());
                }
                from
            }
        };
        for word in words {
            if word == b"]" {
                closed = true;
                break;
            }
            check(word.len(), STRING_DIGITS)?;
            check(self.codes.len() + 1, MAPPING_LIMIT)?;
            self.put(next, word, b)?;
            next = next.saturating_add(1);
        }
        self.open = (!closed).then_some(next);
        Ok(())
    }

    fn characters(&mut self, line: &[u8], b: &mut Budget) -> Result<(), Line> {
        let words: Vec<&[u8]> = line
            .split(|&b| b == b' ')
            .filter(|w| !w.is_empty())
            .take(MAPPING_LIMIT * 2 + 2)
            .collect();
        check(self.codes.len() + words.len() / 2, MAPPING_LIMIT)?;
        let Some(first) = words.first() else {
            return Ok(());
        };
        self.width = first.len() / 2;
        for [source, destination] in words.as_chunks::<2>().0 {
            check(source.len(), CODE_DIGITS)?;
            let mut to = String::new();
            if *destination != b"." {
                check(destination.len(), STRING_DIGITS)?;
                if let Ok(bytes) = unhexed(destination) {
                    to = if destination.len() < 4 {
                        parse::latin1(&bytes)
                    } else {
                        text(&wide(&bytes).ok_or(Line::Passed)?)
                    };
                }
            }
            let code = hexed(source)?;
            let from = self.decoded(&unhexed(source)?)?;
            self.insert(from, to, code, b)?;
        }
        Ok(())
    }
}

/// `data` into `out`, with each `what` put on a line of its own
fn on_own_lines(data: &[u8], what: &[u8], by: &[u8], out: &mut Vec<u8>) {
    out.clear();
    out.reserve(data.len());
    let mut rest = data;
    while let Some((&first, after)) = rest.split_first() {
        match rest.strip_prefix(what) {
            Some(after) => {
                out.push(b'\n');
                out.extend_from_slice(by);
                out.push(b'\n');
                rest = after;
            }
            None => {
                out.push(first);
                rest = after;
            }
        }
    }
}

/// pypdf's preparation: a CMap as lines of words, each `<...>` a word without its brackets. Made in the two buffers
/// given, one from the other and back.
fn prepared<'a>(data: &[u8], rooms: &'a mut [Vec<u8>; 2]) -> Result<&'a [u8], PdfError> {
    let count = |what: &[u8]| data.windows(what.len()).filter(|w| *w == what).count();
    let marks = data
        .iter()
        .filter(|&&b| matches!(b, b'<' | b'\n' | b'\r' | b']'))
        .count();
    let words: [&[u8]; 6] = [
        b"beginbfchar",
        b"endbfchar",
        b"beginbfrange",
        b"endbfrange",
        b"<<",
        b">>",
    ];
    let items = marks + 2 * words.iter().map(|w| count(w)).sum::<usize>();
    if items > MAPPING_LIMIT * 2 + 64 {
        return Err(PdfError::TooMuch);
    }
    let [cm, out] = rooms;
    cm.clear();
    cm.extend_from_slice(data.trim_ascii());
    for word in &words[..] {
        let by: &[u8] = match *word {
            b"<<" => b"{",
            b">>" => b"}",
            other => other,
        };
        on_own_lines(cm, word, by, out);
        std::mem::swap(cm, out);
    }
    out.clear();
    out.reserve(cm.len() * 2);
    for (i, part) in cm.split(|&b| b == b'<').enumerate() {
        if i > 0 {
            out.push(b' ');
        }
        match part.iter().position(|&b| b == b'>') {
            Some(end) => {
                let inside = part.get(..end).unwrap_or_default();
                if end == 0 {
                    out.push(b'.');
                }
                out.extend(inside.iter().filter(|&&b| b != b' '));
                out.push(b' ');
                out.extend_from_slice(part.get(end + 1..).unwrap_or_default());
            }
            None => out.extend_from_slice(part),
        }
    }
    let done = cm;
    done.clear();
    done.reserve(out.len() * 2);
    for &b in out.iter() {
        match b {
            b'[' => done.extend_from_slice(b" [ "),
            b']' => done.extend_from_slice(b" ]\n "),
            b'\r' => done.push(b'\n'),
            b => done.push(b),
        }
    }
    Ok(done)
}

/// The font's `/ToUnicode`: each code's text, and the codes of one byte it names
pub(crate) fn to_unicode(
    font: &Dict,
    doc: &mut Document,
    held: &mut usize,
    b: &mut Budget,
) -> Result<(CharMap, HashSet<u8>), PdfError> {
    let Some(given) = doc.value(font, "/ToUnicode", b)? else {
        return Ok(Default::default());
    };
    let mut mapping = Mapping::default();
    let read = match &given {
        Obj::Stream(s) => {
            let data = doc.unpacked(s, b)?;
            let mut rooms = [doc.buffer(), doc.buffer()];
            let read = mapping.read(&data, &mut rooms, b);
            b.release(data.len());
            for buffer in rooms.into_iter().chain([data]) {
                doc.recycle(buffer);
            }
            read
        }
        // anything else stands for the codes as they are
        _ => mapping.read(
            b"beginbfrange\n<0000> <0001> <0000>\nendbfrange",
            &mut Default::default(),
            b,
        ),
    };
    *held = held.saturating_add(mapping.held);
    read?;
    let bytes = mapping
        .codes
        .iter()
        .filter_map(|&c| u8::try_from(c).ok())
        .collect();
    Ok((mapping.map, bytes))
}

impl Mapping {
    /// Reads a CMap's lines
    fn read(
        &mut self,
        data: &[u8],
        rooms: &mut [Vec<u8>; 2],
        b: &mut Budget,
    ) -> Result<(), PdfError> {
        if data.len() > MOST_CMAP {
            return Err(PdfError::TooMuch);
        }
        gone(b, data.len().saturating_mul(8))?;
        // its words put on lines of their own, and what each step of that makes
        let working = data.trim_ascii().len().saturating_mul(PREPARING);
        b.hold(working)?;
        let read = prepared(data, rooms).and_then(|cm| self.lines(cm, b));
        b.release(working);
        read
    }

    fn lines(&mut self, cm: &[u8], b: &mut Budget) -> Result<(), PdfError> {
        let (mut ranges, mut characters) = (false, false);
        for line in cm.split(|&b| b == b'\n') {
            let trim = |b: &u8| *b == b' ' || *b == b'\t';
            let from = line.iter().position(|b| !trim(b)).unwrap_or(line.len());
            let line = line.get(from..).unwrap_or_default();
            let to = line.iter().rposition(|b| !trim(b)).map_or(0, |i| i + 1);
            let line = line.get(..to).unwrap_or_default();
            if line.first().is_none_or(|&b| b == b'%') {
                continue;
            }
            let line: Vec<u8> = line
                .iter()
                .map(|&b| if b == b'\t' { b' ' } else { b })
                .collect();
            let has = |what: &[u8]| line.windows(what.len()).any(|w| w == what);
            let read = if has(b"beginbfrange") {
                ranges = true;
                Ok(())
            } else if has(b"endbfrange") {
                ranges = false;
                Ok(())
            } else if has(b"beginbfchar") {
                characters = true;
                Ok(())
            } else if has(b"endbfchar") {
                characters = false;
                Ok(())
            } else if ranges {
                self.range(&line, b)
            } else if characters {
                self.characters(&line, b)
            } else {
                Ok(())
            };
            if let Err(Line::Stop(e)) = read {
                return Err(e);
            }
        }
        Ok(())
    }
}
