//! JSON files of an upload, within their limits
//!
//! [`load`] and [`lines`] count 0.4.2's estimate of what a file takes on the budget, so that the same uploads are refused,
//! and hold there what the file and its value take here.

use std::io::{BufRead, BufReader, Read};

use pycompat::codec;
use pycompat::json::{JsonError, Kind, More, Options, ReadError, Value, read_with};
use pycompat::text::strip;

use crate::import::{Budget, Open, Refusal, Rel, Stop};

mod refusal;
mod words;

pub use pycompat::json::NonFinite;
pub use refusal::JsonRefusal;
pub use words::error_words;

const MARK: &[u8] = b"\xef\xbb\xbf";
/// How much of a file is looked through at a time for its estimate
const PIECE: usize = 1 << 20;

/// How a number with a fraction or an exponent is kept
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Floats {
    /// [`Value::Float`]
    Plain,
    /// [`Value::Decimal`], with the file's own text, as FHIR's keys and display need
    AsWritten,
}

/// What a file's estimate is counted with
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Counted {
    /// The upload's other JSON, as 0.4.2's `load_json` given `spent`
    WithUpload,
    /// Nothing else, as without it: the file is held to the limit by itself
    Alone,
}

/// A JSON text read
#[derive(Clone, Debug, PartialEq)]
pub struct Loaded {
    pub value: Value,
    /// Numbers no browser reads, left out
    pub left_out: u32,
    /// A lone surrogate became U+FFFD in a text or a key
    pub mended: bool,
}

/// What [`lines`] didn't take
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Lines {
    /// Lines that aren't JSON
    pub skipped: u32,
    /// Lines nested past the limit
    pub deep: u32,
    /// Numbers no browser reads
    pub left_out: u32,
    /// A lone surrogate became U+FFFD in a line that was read
    pub mended: bool,
}

/// The JSON file read whole, as 0.4.2's `load_json` does. Its estimated memory is counted on `b` as `counted` says, and
/// what the value takes stays held.
pub fn load(
    rel: &Rel,
    file: &dyn Open,
    non_finite: NonFinite,
    floats: Floats,
    counted: Counted,
    b: &mut Budget,
) -> Result<Loaded, Stop> {
    let size = estimate(rel, file, counted, b)?;
    b.hold(size)?;
    let read = whole(file, size).and_then(|mut raw| {
        // decoded before the lines' ends are changed, so that a byte that can't be is placed as the file has it
        codec::utf8_sig(&raw).map_err(|e| not_text(rel, e.said()))?;
        line_feeds(&mut raw);
        let text = codec::utf8_sig(&raw).map_err(|e| not_text(rel, e.said()))?;
        loads(rel, text, non_finite, floats, b)
    });
    b.release(size);
    read
}

/// A JSON text already read, as 0.4.2's `json_loads` does: how deep it nests is limited, and its estimate is the
/// caller's to count
pub fn loads(
    rel: &Rel,
    text: &str,
    non_finite: NonFinite,
    floats: Floats,
    b: &mut Budget,
) -> Result<Loaded, Stop> {
    let levels = b.limits().json_depth;
    if nests_past(text, levels) {
        return Err(refused(JsonRefusal::TooDeep {
            rel: rel.clone(),
            levels,
        }));
    }
    let options = Options {
        max_depth: usize::try_from(levels).unwrap_or(usize::MAX),
        keep_decimals: floats == Floats::AsWritten,
    };
    let before = b.held();
    let mut charge = |bytes| b.hold(bytes).is_ok();
    let more = More {
        non_finite,
        charge: Some(&mut charge),
    };
    match read_with(text, &options, more) {
        Ok(read) => Ok(Loaded {
            value: read.value,
            left_out: read.left_out,
            mended: read.mended,
        }),
        Err(e) => {
            b.give_back(before);
            Err(match e {
                ReadError::Refused => Refusal::OverLimit.into(),
                ReadError::Json(e) => refused(why(rel, &e, text, levels)),
            })
        }
    }
}

/// An NDJSON file, each line's value given to `each` as it is read, which answers whether it keeps it: what a value that
/// isn't kept took is given back, so `each` releases none of it itself. A line that isn't JSON or nests too deep is
/// counted and passed over, what it left out not counted. Its estimated memory is counted with the upload's other JSON.
pub fn lines(
    rel: &Rel,
    file: &dyn Open,
    non_finite: NonFinite,
    floats: Floats,
    b: &mut Budget,
    each: &mut dyn FnMut(Value, &mut Budget) -> Result<bool, Stop>,
) -> Result<Lines, Stop> {
    let size = estimate(rel, file, Counted::WithUpload, b)?;
    let mut source = BufReader::new(opened(file)?.take(u64::try_from(size).unwrap_or(u64::MAX)));
    let mut found = Lines::default();
    let mut line = Vec::new();
    let mut first = true;
    while next_line(&mut source, &mut line, b)? {
        let mut bytes = line.as_slice();
        if std::mem::take(&mut first) {
            // a file that is only the start of a byte order mark is empty, as to Python; no line's end is part of one
            if MARK.starts_with(bytes) {
                continue;
            }
            bytes = bytes.strip_prefix(MARK).unwrap_or(bytes);
        }
        let Ok(text) = std::str::from_utf8(bytes) else {
            // the sentence places the byte in the whole file
            b.hold(size)?;
            let raw = whole(file, size)?;
            let words = codec::utf8_sig(&raw).err();
            let words = words.as_ref().map_or("", codec::DecodeError::said);
            return Err(not_text(rel, words));
        };
        if strip(text).is_empty() {
            continue;
        }
        let before = b.held();
        match loads(rel, text, non_finite, floats, b) {
            Ok(read) => {
                found.left_out = found.left_out.saturating_add(read.left_out);
                found.mended |= read.mended;
                let taken = b.held().saturating_sub(before);
                if !each(read.value, b)? {
                    b.release(usize::try_from(taken).unwrap_or(usize::MAX));
                }
            }
            Err(Stop::Refused(Refusal::Json(JsonRefusal::TooDeep { .. }))) => {
                found.deep = found.deep.saturating_add(1);
            }
            Err(Stop::Refused(Refusal::Json(_))) => {
                found.skipped = found.skipped.saturating_add(1);
            }
            Err(stop) => return Err(stop),
        }
    }
    b.release(line.capacity());
    Ok(found)
}

/// 0.4.2's `json_cost`: its estimate of what a JSON text takes once loaded
pub fn cost(text: &[u8]) -> u64 {
    let mut cost = Cost::default();
    text.chunks(PIECE).for_each(|piece| cost.add(piece));
    cost.total()
}

fn refused(why: JsonRefusal) -> Stop {
    Refusal::Json(why).into()
}

fn not_text(rel: &Rel, words: &str) -> Stop {
    refused(JsonRefusal::NotText {
        rel: rel.clone(),
        words: words.to_owned(),
    })
}

fn why(rel: &Rel, e: &JsonError, text: &str, levels: u32) -> JsonRefusal {
    let rel = rel.clone();
    match e.kind {
        Kind::TooDeep => JsonRefusal::TooDeep { rel, levels },
        Kind::LongNumber => JsonRefusal::LongNumber { rel },
        Kind::LongInteger => JsonRefusal::Digits {
            rel,
            words: error_words(e, text),
        },
        Kind::Syntax | Kind::Mark => {
            let (words, line, column) = words::placed(e, text);
            JsonRefusal::Invalid {
                rel,
                words,
                line,
                column,
            }
        }
    }
}

fn opened(file: &dyn Open) -> Result<Box<dyn Read + '_>, Stop> {
    file.open().map_err(|_| Stop::Unreadable)
}

/// The first `size` bytes of the file, which [`estimate`] has counted
fn whole(file: &dyn Open, size: usize) -> Result<Vec<u8>, Stop> {
    let mut raw = Vec::with_capacity(size);
    opened(file)?
        .take(u64::try_from(size).unwrap_or(u64::MAX))
        .read_to_end(&mut raw)
        .map_err(|_| Stop::Unreadable)?;
    Ok(raw)
}

/// Counts the file's estimate on `b`, looking through it a piece at a time, and gives its size
fn estimate(rel: &Rel, file: &dyn Open, counted: Counted, b: &mut Budget) -> Result<usize, Stop> {
    let most_bytes = b.limits().json_estimate;
    let too_large = || {
        refused(JsonRefusal::TooLarge {
            rel: rel.clone(),
            most_bytes,
        })
    };
    let mut source = opened(file)?;
    let mut piece = vec![0; PIECE];
    let mut cost = Cost::default();
    loop {
        let n = match source.read(&mut piece) {
            Ok(0) => break,
            Ok(n) => n,
            Err(e) if e.kind() == std::io::ErrorKind::Interrupted => continue,
            Err(_) => return Err(Stop::Unreadable),
        };
        cost.add(piece.get(..n).unwrap_or_default());
        // it only grows, so a file of any size is left as soon as it is too large
        if cost.total() > most_bytes {
            return Err(too_large());
        }
    }
    match counted {
        Counted::WithUpload => b.estimate(cost.total()),
        Counted::Alone => b.estimate_alone(cost.total()),
    }
    .map_err(|_| too_large())?;
    usize::try_from(cost.size).map_err(|_| too_large())
}

/// 0.4.2's `_cost` over the pieces of a text: what makes an object, each at the most one takes, and the text as one
/// string and its strings, at 1, 2 or 4 bytes a character by the widest in it, written as it is or escaped
#[derive(Default)]
struct Cost {
    objects: u64,
    size: u64,
    wide: bool,
    widest: bool,
    /// The last piece's last bytes, where an escape may be cut in two
    tail: Vec<u8>,
}

/// As many bytes as 0.4.2 carries over from a piece
const TAIL: usize = 5;

impl Cost {
    fn add(&mut self, piece: &[u8]) {
        let mut joint = std::mem::take(&mut self.tail);
        joint.extend_from_slice(piece.get(..TAIL).unwrap_or(piece));
        self.widen(&joint);
        self.widen(piece);
        for &byte in piece {
            self.objects = self.objects.saturating_add(match byte {
                b',' | b':' => 128,
                b'[' | b'{' => 64,
                _ => 0,
            });
        }
        self.size = self
            .size
            .saturating_add(u64::try_from(piece.len()).unwrap_or(u64::MAX));
        // the last bytes of all that was read, however small the pieces
        if piece.len() >= TAIL {
            joint.clear();
            let from = piece.len() - TAIL;
            joint.extend_from_slice(piece.get(from..).unwrap_or_default());
        } else {
            joint.drain(..joint.len().saturating_sub(TAIL));
        }
        self.tail = joint;
    }

    /// A character past U+00FF takes 2 bytes, one past U+FFFF 4
    fn widen(&mut self, bytes: &[u8]) {
        if self.widest {
            return;
        }
        for (at, &byte) in bytes.iter().enumerate() {
            match byte {
                0xf0..=0xf4 => self.widest = true,
                0xc4..=0xef => self.wide = true,
                b'\\' => match bytes.get(at + 1..).unwrap_or_default() {
                    [
                        b'u',
                        b'd' | b'D',
                        b'8' | b'9' | b'a' | b'b' | b'A' | b'B',
                        ..,
                    ] => {
                        self.widest = true;
                    }
                    [b'u', b'0', second, ..] if *second != b'0' && second.is_ascii_hexdigit() => {
                        self.wide = true;
                    }
                    [b'u', first, ..] if *first != b'0' && first.is_ascii_hexdigit() => {
                        self.wide = true;
                    }
                    _ => {}
                },
                _ => {}
            }
        }
    }

    fn total(&self) -> u64 {
        let width: u64 = if self.widest {
            4
        } else if self.wide {
            2
        } else {
            1
        };
        self.objects
            .saturating_add(self.size.saturating_mul(2 * width))
    }
}

/// Whether lists and objects lie more than `levels` inside each other, as 0.4.2's `json_depth` counts before anything
/// is parsed: over the whole text, a string's brackets aside
fn nests_past(text: &str, levels: u32) -> bool {
    let mut level = 0_i64;
    let mut quoted = false;
    let mut bytes = text.bytes();
    while let Some(byte) = bytes.next() {
        if quoted {
            match byte {
                b'"' => quoted = false,
                b'\\' => {
                    bytes.next();
                }
                _ => {}
            }
            continue;
        }
        match byte {
            b'"' => quoted = true,
            b'[' | b'{' => {
                level += 1;
                if level > i64::from(levels) {
                    return true;
                }
            }
            b']' | b'}' => level -= 1,
            _ => {}
        }
    }
    false
}

/// Each `\r\n` and each `\r` alone made a `\n`, as Python reads a text file, in the same memory
fn line_feeds(raw: &mut Vec<u8>) {
    if !raw.contains(&b'\r') {
        return;
    }
    let mut returned = false;
    raw.retain_mut(|byte| {
        let second = returned && *byte == b'\n';
        returned = *byte == b'\r';
        if returned {
            *byte = b'\n';
        }
        !second
    });
}

/// The next line and its end into `line`, whose room is held on `b`; false at the file's end. A `\r` and the `\n` after
/// it are two ends, the second of an empty line.
fn next_line(source: &mut impl BufRead, line: &mut Vec<u8>, b: &mut Budget) -> Result<bool, Stop> {
    line.clear();
    loop {
        let read = source.fill_buf().map_err(|_| Stop::Unreadable)?;
        if read.is_empty() {
            return Ok(!line.is_empty());
        }
        let end = read.iter().position(|byte| matches!(byte, b'\n' | b'\r'));
        let taken = end.map_or(read.len(), |at| at + 1);
        let need = line.len().saturating_add(taken);
        if need > line.capacity() {
            // the new room is there while the old one still is
            let room = need.max(line.capacity().saturating_mul(2));
            let old = line.capacity();
            b.hold(room)?;
            line.reserve_exact(room - line.len());
            b.release(old);
        }
        line.extend_from_slice(read.get(..taken).unwrap_or_default());
        source.consume(taken);
        if end.is_some() {
            return Ok(true);
        }
    }
}
