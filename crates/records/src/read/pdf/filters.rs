//! Unpacking a stream's bytes as pypdf 7.4.1 does, never past a cap
//!
//! Every filter and predictor makes its bytes in a [`Sink`], which holds them to the cap, counts them and holds them in
//! the tally as they come.

use std::rc::Rc;

use zlib_rs::{Inflate, InflateFlush, Status};

use super::PdfError;
use super::parse::{hex_pairs, white};
use crate::import::Budget;

/// One filter and its predictor's numbers
pub(crate) struct Filter {
    pub name: Rc<str>,
    pub predictor: i64,
    pub columns: i64,
    pub colors: i64,
    pub bits: i64,
    /// Whether the parameters have a `/Name` or a `/Type`
    pub named: bool,
    /// What a fax's bytes are, for `/CCITTFaxDecode`
    pub fax: Option<Fax>,
}

/// A fax's group (3 or 4), size, and whether 1 is black
#[derive(Clone, Copy)]
pub(crate) struct Fax {
    pub group: u32,
    pub columns: u32,
    pub rows: u32,
    pub black_is_1: bool,
}

/// `data` as a TIFF of one strip, as pypdf makes of a fax
fn tiff(data: &[u8], fax: Fax, out: &mut Sink) -> Result<(), PdfError> {
    const HEADER: u32 = 108;
    const SHORT: u16 = 3;
    const LONG: u16 = 4;
    let size = u32::try_from(data.len()).map_err(|_| PdfError::TooMuch)?;
    // width, length, bits a sample, compression, which is white, the strip's place, its rows and its bytes
    let tags: [(u16, u16, u32); 8] = [
        (256, LONG, fax.columns),
        (257, LONG, fax.rows),
        (258, SHORT, 1),
        (259, SHORT, fax.group),
        (262, SHORT, u32::from(fax.black_is_1)),
        (273, LONG, HEADER),
        (278, LONG, fax.rows),
        (279, LONG, size),
    ];
    out.push(b"II\x2a\0\x08\0\0\0\x08\0")?;
    for (tag, kind, value) in tags {
        out.push(&tag.to_le_bytes())?;
        out.push(&kind.to_le_bytes())?;
        out.push(&1u32.to_le_bytes())?;
        out.push(&value.to_le_bytes())?;
    }
    out.push(&[0, 0])?;
    out.push(data)
}

const MAX_COLUMNS: i64 = 250_000;
const MAX_ROW: i64 = 4_000_000;
const PIECE: usize = 64 * 1024;
/// Bytes that are put down one at a time
const FEW: usize = 16;
/// A zlib or gzip stream that holds an error is longer than this only where pypdf refuses it, unless the error is in
/// its last `TAIL` bytes
const MAX_RECOVERY: usize = 5_000_000;
const TAIL: usize = 8;
/// What a call for one byte counts as, in bytes unpacked
const BYTE_CALL: usize = 16;
/// What a byte of a zlib stream counts as, in bytes unpacked: a block that makes nothing still has its codes' tables
/// made, measured at up to 30 ns a byte
const PACKED_BYTE: usize = 16;
/// What an LZW table's clearing counts as, in bytes unpacked
const CLEARING: usize = 16;
/// What setting up one filter of one stream costs, beside its bytes: measured about 2 us at the most
const UNPACK_CELLS: usize = 64;

/// The buffers kept for use again, and the most room each may keep: 4 MiB in all, which is counted by nobody
const SPARES: usize = 8;
const MOST_SPARE: usize = 1 << 19;

/// A code of the LZW table: the code before it, its last byte, its first, and its length
type Code = (usize, u8, u8, usize);

/// The room that unpacking works in, taken once for a file and used again for each stream: taken and given back for
/// each, it would leave the memory it had behind between what is kept
#[derive(Default)]
pub(crate) struct Unpacker {
    /// Where a zlib stream's bytes come out, a piece at a time
    buffer: Vec<u8>,
    inflate: Option<Inflate>,
    table: Vec<Code>,
    /// What one LZW code stands for
    run: Vec<u8>,
    /// Buffers that streams, and what is made of them, were read into, for the next ones: a hundred kilobytes and more
    /// made and let go of for each font would leave their room unused between what is kept
    spares: Vec<Vec<u8>>,
}

impl Unpacker {
    /// An empty buffer: of those kept, the one with the most room
    pub fn buffer(&mut self) -> Vec<u8> {
        self.spares.pop().unwrap_or_default()
    }

    /// Keeps a buffer that is done with, in the place of a smaller one if there are enough already
    pub fn recycle(&mut self, mut buffer: Vec<u8>) {
        if buffer.capacity() > MOST_SPARE {
            return;
        }
        buffer.clear();
        let at = self
            .spares
            .partition_point(|kept| kept.capacity() <= buffer.capacity());
        self.spares.insert(at, buffer);
        if self.spares.len() > SPARES {
            self.spares.remove(0);
        }
    }
}

/// Bytes being made. Each is counted once as it comes, and is held until it is taken back or the caller is given them.
struct Sink<'a> {
    out: Vec<u8>,
    cap: usize,
    /// Bytes of work so far, and the cells counted for them
    work: usize,
    counted: usize,
    b: &'a mut Budget,
}

impl<'a> Sink<'a> {
    fn new(cap: usize, room: Vec<u8>, b: &'a mut Budget) -> Result<Sink<'a>, PdfError> {
        b.cells(1)?;
        Ok(Sink {
            out: room,
            cap,
            work: 0,
            counted: 0,
            b,
        })
    }

    /// Counts `n` bytes of work
    fn count(&mut self, n: usize) -> Result<(), PdfError> {
        self.work = self.work.saturating_add(n);
        let due = self.work / 16;
        self.b.cells(due - self.counted)?;
        self.counted = due;
        Ok(())
    }

    /// Room for `n` more bytes, counted and held
    fn take(&mut self, n: usize) -> Result<(), PdfError> {
        if self.out.len().saturating_add(n) > self.cap {
            return Err(PdfError::TooMuch);
        }
        self.count(n)?;
        self.b.hold(n)?;
        Ok(())
    }

    fn push(&mut self, more: &[u8]) -> Result<(), PdfError> {
        self.take(more.len())?;
        // most filters make a few bytes at a time, and a call to copy so few costs far more than they do
        if more.len() <= FEW {
            for &b in more {
                self.out.push(b);
            }
        } else {
            self.out.extend_from_slice(more);
        }
        Ok(())
    }

    /// Takes back what came after the first `len` bytes; its work stays counted
    fn truncate(&mut self, len: usize) {
        self.b.release(self.out.len().saturating_sub(len));
        self.out.truncate(len);
    }

    /// The bytes made, which stay held: the caller releases their length
    fn finish(mut self) -> Vec<u8> {
        std::mem::take(&mut self.out)
    }
}

impl Drop for Sink<'_> {
    fn drop(&mut self) {
        self.b.release(self.out.len());
    }
}

/// Feeds `z` the bytes of `data`, `step` at a time, adding what comes out to `out`. At an error: where the piece that
/// holds it starts, with `out` as it was there.
fn feed(
    z: &mut Inflate,
    data: &[u8],
    step: usize,
    buffer: &mut [u8],
    out: &mut Sink,
) -> Result<Option<usize>, PdfError> {
    for (i, piece) in data.chunks(step).enumerate() {
        let before = out.out.len();
        let mut rest = piece;
        loop {
            let (read, made) = (z.total_in(), z.total_out());
            let status = z.decompress(rest, buffer, InflateFlush::NoFlush);
            let read = usize::try_from(z.total_in() - read).unwrap_or(usize::MAX);
            let made = usize::try_from(z.total_out() - made).unwrap_or(usize::MAX);
            // what is read costs too: a stream can be long and make nothing
            out.count(read.saturating_mul(PACKED_BYTE))?;
            let Ok(status) = status else {
                out.truncate(before);
                return Ok(Some(i * step));
            };
            out.push(buffer.get(..made).unwrap_or_default())?;
            rest = rest.get(read..).unwrap_or_default();
            if status == Status::StreamEnd {
                return Ok(None);
            }
            if (read == 0 && made == 0) || (rest.is_empty() && made < buffer.len()) {
                break;
            }
        }
    }
    Ok(None)
}

/// How long the header of a gzip stream is; None where zlib would take nothing from the stream at it
fn gzip_header(data: &[u8]) -> Option<usize> {
    const CHECKED: u8 = 2;
    const EXTRA: u8 = 4;
    const NAME: u8 = 8;
    const COMMENT: u8 = 16;
    let &[_, _, method, flags, ..] = data else {
        return None;
    };
    if method != 8 || flags & 0xe0 != 0 {
        return None;
    }
    // the time, the compression and the system
    let mut at = 10usize;
    if flags & EXTRA != 0 {
        let len = data.get(at..)?.first_chunk()?;
        at = at.saturating_add(2 + usize::from(u16::from_le_bytes(*len)));
    }
    for flag in [NAME, COMMENT] {
        if flags & flag != 0 {
            let end = data.get(at..)?.iter().position(|&b| b == 0)?;
            at = at.saturating_add(end + 1);
        }
    }
    if flags & CHECKED != 0 {
        let said = u16::from_le_bytes(*data.get(at..)?.first_chunk()?);
        if u32::from(said) != crc32fast::hash(data.get(..at)?) & 0xffff {
            return None;
        }
        at = at.saturating_add(2);
    }
    (at <= data.len()).then_some(at)
}

/// A zlib or gzip stream as pypdf reads it: what came out before a missing end is kept; before an error, what came out
/// of the bytes in front of the one it shows at
fn inflate(data: &[u8], work: &mut Unpacker, out: &mut Sink) -> Result<(), PdfError> {
    let buffer = &mut work.buffer;
    buffer.resize(PIECE, 0);
    // one decompressor for the file: another, made among what is kept, would not take the room the last one left
    let z = work.inflate.get_or_insert_with(|| Inflate::new(true, 15));
    let gzip = data.starts_with(&[0x1f, 0x8b]);
    // pypdf refuses a long stream that it has to read a byte at a time
    let long = data.len() > MAX_RECOVERY;
    // a gzip stream's body is read as it is: nothing after it can change what came out
    let head = if gzip { gzip_header(data) } else { Some(0) };
    let Some((head, body)) = head.and_then(|at| Some((at, data.get(at..)?))) else {
        return if long { Err(PdfError::TooMuch) } else { Ok(()) };
    };
    z.reset(!gzip);
    let Some(piece) = feed(z, body, PIECE, buffer, out)? else {
        return if gzip && long {
            Err(PdfError::TooMuch)
        } else {
            Ok(())
        };
    };
    // again up to the piece with the error, then a byte at a time
    let (front, rest) = body.split_at_checked(piece).unwrap_or((body, &[]));
    z.reset(!gzip);
    out.truncate(0);
    feed(z, front, PIECE, buffer, out)?;
    let at = feed(z, rest, 1, buffer, out);
    let calls = match at {
        Ok(Some(at)) => at + 1,
        _ => rest.len(),
    };
    out.count(calls.saturating_mul(BYTE_CALL))?;
    let bad = at?.map_or(data.len(), |at| head + piece + at);
    if long && data.len() - bad > TAIL {
        return Err(PdfError::TooMuch);
    }
    Ok(())
}

fn lzw(data: &[u8], work: &mut Unpacker, out: &mut Sink) -> Result<(), PdfError> {
    const CLEAR: usize = 256;
    const STOP: usize = 257;
    // each code past 257 as the code before it and one more byte
    let Unpacker { table, run, .. } = work;
    table.clear();
    table.extend((0..=255u8).map(|b| (usize::MAX, b, b, 1)));
    table.extend([(usize::MAX, 0, 0, 0); 2]);
    let (mut held, mut bits, mut width) = (0u32, 0u32, 9u32);
    // the code before this one, and whether this one is the first after a clear: pypdf writes what such a one has and
    // adds nothing
    let (mut before, mut cleared) = (CLEAR, false);
    for &byte in data {
        held = (held << 8) | u32::from(byte);
        bits += 8;
        while bits >= width {
            bits -= width;
            let code = usize::try_from((held >> bits) & ((1 << width) - 1)).unwrap_or(STOP);
            if code == CLEAR && !cleared {
                table.truncate(STOP + 1);
                out.count(CLEARING)?;
                (width, before, cleared) = (9, CLEAR, true);
                continue;
            }
            if code == STOP {
                return Ok(());
            }
            // a code past the table stands for the one before it and that one's first byte
            let past = !cleared && code >= table.len();
            if past {
                let &(_, _, first, len) = table
                    .get(before)
                    .filter(|e| e.3 > 0)
                    .ok_or(PdfError::Damaged)?;
                if table.len() < 4096 {
                    table.push((before, first, first, len + 1));
                }
                unroll(table, before, run);
                run.push(first);
            } else {
                let had = table.get(code).filter(|e| e.3 > 0).copied();
                if before != CLEAR
                    && table.len() < 4096
                    && let Some((_, _, next, _)) = had
                {
                    table.push(match table.get(before).filter(|e| e.3 > 0) {
                        Some(&(_, _, first, len)) => (before, next, first, len + 1),
                        None => (usize::MAX, next, next, 1),
                    });
                }
                unroll(table, code, run);
            }
            out.push(run)?;
            (before, cleared) = (code, false);
            if table.len() + 1 >= (1 << width) && width < 12 {
                width += 1;
            }
        }
    }
    Ok(())
}

/// What the code `at` of the LZW table stands for, into `run`: nothing for one that has no entry
fn unroll(table: &[Code], mut at: usize, run: &mut Vec<u8>) {
    run.clear();
    while let Some(&(prefix, last, _, len)) = table.get(at) {
        if len == 0 {
            break;
        }
        run.push(last);
        at = prefix;
    }
    run.reverse();
}

/// The digits of `data`, then of `end`
fn ascii85_plain(data: &[u8], end: &[u8], out: &mut Sink) -> Result<(), PdfError> {
    let mut group = [0u8; 5];
    let mut n = 0;
    let put = |group: &[u8; 5], keep: usize, out: &mut Sink| {
        let value = group.iter().fold(0u64, |v, &d| v * 85 + u64::from(d));
        let value = u32::try_from(value).map_err(|_| PdfError::Damaged)?;
        out.push(value.to_be_bytes().get(..keep).unwrap_or_default())
    };
    let digits = data.iter().chain(end);
    for &b in digits.filter(|&&b| !white(b) && b != 11) {
        match b {
            b'z' if n == 0 => out.push(&[0; 4])?,
            b'!'..=b'u' => {
                if let Some(place) = group.get_mut(n) {
                    *place = b - b'!';
                }
                n += 1;
                if n == 5 {
                    put(&group, 4, out)?;
                    n = 0;
                }
            }
            _ => return Err(PdfError::Damaged),
        }
    }
    if n > 0 {
        group.iter_mut().skip(n).for_each(|d| *d = 84);
        put(&group, n - 1, out)?;
    }
    Ok(())
}

fn ascii85(data: &[u8], out: &mut Sink) -> Result<(), PdfError> {
    let trim_end = |mut d: &[u8]| -> usize {
        while let [rest @ .., b] = d
            && white(*b)
        {
            d = rest;
        }
        d.len()
    };
    let from = data.iter().position(|&b| !white(b)).unwrap_or(data.len());
    let data = data.get(from..).unwrap_or_default();
    let mut data = data.get(..trim_end(data)).unwrap_or_default();
    // a `>` at the end is set apart from the white space before it
    let mut end: &[u8] = b"";
    if data.len() > 2 && data.last() == Some(&b'>') {
        data = data.get(..data.len() - 1).unwrap_or_default();
        data = data.get(..trim_end(data)).unwrap_or_default();
        end = b">";
    }
    let marked = match end {
        b">" => data.strip_suffix(b"~"),
        _ => data.strip_suffix(b"~>"),
    };
    match marked {
        Some(inside) => ascii85_plain(inside.strip_prefix(b"<~").unwrap_or(inside), b"", out),
        None => ascii85_plain(data, end, out),
    }
}

/// Pairs of hex digits up to `>`, whitespace left out, a lone last digit read with a nought after it
fn ascii_hex(data: &[u8], out: &mut Sink) -> Result<(), PdfError> {
    let end = data.iter().position(|&b| b == b'>').unwrap_or(data.len());
    let digits = data.get(..end).unwrap_or_default();
    if digits.iter().any(|&b| !(b.is_ascii_hexdigit() || white(b))) {
        return Err(PdfError::Damaged);
    }
    hex_pairs(digits, |b| out.push(&[b]))
}

fn run_length(data: &[u8], out: &mut Sink) -> Result<(), PdfError> {
    let mut rest = data;
    while let Some((&length, after)) = rest.split_first() {
        if length == 128 {
            break;
        }
        if length < 128 {
            let n = after.len().min(usize::from(length) + 1);
            let (run, after) = after.split_at_checked(n).unwrap_or((after, &[]));
            out.push(run)?;
            rest = after;
        } else {
            let Some((&b, after)) = after.split_first() else {
                break;
            };
            let run = [b; 128];
            out.push(run.get(..257 - usize::from(length)).unwrap_or_default())?;
            rest = after;
        }
    }
    Ok(())
}

/// A row of a PNG predictor, onto `out`: `packed` is the filter's byte and what there is of the row's `n` bytes, the rest
/// nought. The row before it is the `n` bytes before it, noughts for the first. Nothing is copied a row at a time: rows
/// may be of one byte.
fn unfilter(out: &mut Vec<u8>, packed: &[u8], n: usize, bpp: usize) -> Result<(), PdfError> {
    let Some((&filter, raw)) = packed.split_first() else {
        return Ok(());
    };
    if filter > 4 && n > 0 {
        return Err(PdfError::Damaged);
    }
    let start = out.len();
    let above = start.checked_sub(n);
    let at = |out: &[u8], i: usize| out.get(i).copied().unwrap_or(0);
    for j in 0..n {
        let here = raw.get(j).copied().unwrap_or(0);
        let up = above.map_or(0, |row| at(out, row.saturating_add(j)));
        // `bpp` to the left, in this row and the one above: with none to go, the byte itself and the one above it
        let west = j.checked_sub(bpp).map(|w| match bpp {
            0 => (here, up),
            _ => (
                at(out, start.saturating_add(w)),
                above.map_or(0, |row| at(out, row.saturating_add(w))),
            ),
        });
        let (left, up_left) = west.unwrap_or((0, 0));
        let near = match filter {
            // pypdf starts these two one byte later than the others
            1 => left,
            2 => up,
            3 => u8::try_from((u16::from(left) + u16::from(up)) / 2).unwrap_or(0),
            4 if west.is_none() => up,
            4 => {
                let (a, b, c) = (i32::from(left), i32::from(up), i32::from(up_left));
                let (pa, pb, pc) = ((b - c).abs(), (a - c).abs(), (a + b - c - c).abs());
                if pa <= pb && pa <= pc {
                    left
                } else if pb <= pc {
                    up
                } else {
                    up_left
                }
            }
            _ => 0,
        };
        out.push(here.wrapping_add(near));
    }
    Ok(())
}

fn predicted(
    data: &[u8],
    f: &Filter,
    cap: usize,
    work: &mut Unpacker,
    b: &mut Budget,
) -> Result<Vec<u8>, PdfError> {
    if f.columns < 1 || f.colors < 1 || f.bits < 1 || f.bits > 16 {
        return Err(PdfError::Damaged);
    }
    if f.columns > MAX_COLUMNS || f.colors > 16 {
        return Err(PdfError::TooMuch);
    }
    let row = (f.columns * f.colors * f.bits + 7) / 8 + 1;
    if row > MAX_ROW {
        return Err(PdfError::TooMuch);
    }
    let columns = usize::try_from(f.columns).map_err(|_| PdfError::Damaged)?;
    let mut row = usize::try_from(row).map_err(|_| PdfError::Damaged)?;
    if f.predictor == 2 {
        row -= 1;
        let bpp = row / columns;
        let mut out = Sink::new(cap, work.buffer(), b)?;
        for packed in data.chunks(row.max(1)) {
            out.take(packed.len())?;
            let start = out.out.len();
            for (i, &here) in packed.iter().enumerate() {
                // with none to go to the left, every byte but the first of a row is added to itself
                let left = if i < bpp.max(1) {
                    0
                } else if bpp == 0 {
                    here
                } else {
                    out.out.get(start + i - bpp).copied().unwrap_or(0)
                };
                out.out.push(here.wrapping_add(left));
            }
        }
        return Ok(out.finish());
    }
    if !(10..=15).contains(&f.predictor) {
        return Err(PdfError::Damaged);
    }
    let whole = data.len().div_ceil(row).saturating_mul(row);
    if whole > cap.saturating_add(row) {
        return Err(PdfError::TooMuch);
    }
    let mut out = Sink::new(cap.saturating_add(row), work.buffer(), b)?;
    if whole == 0 {
        return Ok(out.finish());
    }
    // the rows as they are made up to whole ones, before they are
    out.count(whole)?;
    let bpp = (row - 1) / columns;
    let n = row - 1;
    for packed in data.chunks(row) {
        out.take(n)?;
        unfilter(&mut out.out, packed, n, bpp)?;
    }
    Ok(out.finish())
}

/// `data` through one filter and its predictor: at most `cap` bytes, which stay held for the caller to release
pub(crate) fn unpack(
    data: &[u8],
    f: &Filter,
    cap: usize,
    work: &mut Unpacker,
    b: &mut Budget,
) -> Result<Vec<u8>, PdfError> {
    b.cells(UNPACK_CELLS)?;
    let mut out = Sink::new(cap, work.buffer(), b)?;
    // a zlib stream's bytes are counted as they are read; the others' here, whatever comes of them
    if &*f.name != "/FlateDecode" {
        out.count(data.len())?;
    }
    match &*f.name {
        "/FlateDecode" => inflate(data, work, &mut out)?,
        "/LZWDecode" => lzw(data, work, &mut out)?,
        "/ASCII85Decode" => ascii85(data, &mut out)?,
        "/ASCIIHexDecode" => ascii_hex(data, &mut out)?,
        "/RunLengthDecode" => run_length(data, &mut out)?,
        "/DCTDecode" | "/JPXDecode" => out.push(data)?,
        "/Crypt" if !f.named => out.push(data)?,
        "/CCITTFaxDecode" => tiff(data, f.fax.ok_or(PdfError::Damaged)?, &mut out)?,
        _ => return Err(PdfError::Damaged),
    }
    let out = out.finish();
    match &*f.name {
        "/FlateDecode" | "/LZWDecode" if f.predictor != 1 => {
            let done = predicted(&out, f, cap, work, b);
            b.release(out.len());
            work.recycle(out);
            done
        }
        _ => Ok(out),
    }
}
