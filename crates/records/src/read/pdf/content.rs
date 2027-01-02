//! A content stream's operators and their operands, as pypdf 7.4.1 reads them, one at a time
//!
//! What is gone past or looked at is charged here, at the latest when an operation is given back, and for each inline
//! image before the next.

use super::PdfError;
use super::parse::{self, Cur, Dict, Obj, Tally, delimiter, latin1, space, white};
use crate::import::Budget;

/// pypdf's most tokens of one content stream, and its longest operator
const MAX_TOKENS: u64 = 2_000_000;
const MAX_OPERATOR: usize = 128;
/// What an element of an operand costs, each having its own room on the heap: measured up to 100 ns
const ELEMENT_CELLS: usize = 2;
/// What an array or a dictionary costs besides: dictionaries nested in one another are measured at up to 350 ns each
/// on musl
const CONTAINER_CELLS: usize = 8;
/// Room for reading a string longer than this is asked for first
const LONG_STRING: usize = 1 << 16;
/// The bytes pypdf reads at a time while it looks for an inline image's end mark
const LOOK: usize = 8192;
/// pypdf's most bytes of an image that its settings give the size of
const MAX_IMAGE: usize = 75_000_000;
/// The room for operands kept from one operator to the next: more than any operator takes in use
const KEPT_OPERANDS: usize = 32;
/// The sizes of block taken while content is read, by 16 bytes up to 1 KiB, and what taking them costs: 256 blocks,
/// measured about 10 us
const CONTENT_SIZES: usize = 64;
const BLOCKS_CELLS: usize = 256;
/// The operator of a page at which blocks are first taken, and how many go by before they are taken again
const FIRST_TAKEN: usize = 64;
const TAKEN_EVERY: usize = 4096;
/// The blocks taken of a size, all but one given back at once
const BLOCKS_A_SIZE: usize = 4;

/// One small block of each size up to `sizes` times 16 bytes, to be kept while reading, each beside room for more:
/// musl's allocator then keeps a group of that size rather than handing its page back and asking for another between
/// one operator and the next. With them the costliest page found is measured at 40 ns a cell on musl.
pub(crate) fn small_blocks(sizes: usize) -> Vec<Vec<u8>> {
    (1..=sizes)
        .map(|n| {
            let mut some: Vec<Vec<u8>> = (0..BLOCKS_A_SIZE)
                .map(|_| Vec::with_capacity(n * 16))
                .collect();
            // taken before any is given back
            std::hint::black_box(&mut some);
            some.pop().unwrap_or_default()
        })
        .collect()
}

pub(crate) struct Ops<'a> {
    c: Cur<'a>,
    tally: Tally,
    /// Bytes held for the operands of the operator in hand
    held: usize,
    /// Of the bytes the cursor has passed, those that are charged
    charged: usize,
    marks: Marks,
    /// The operands of the operator in hand, in one list used for each operator in turn
    operands: Vec<Obj>,
}

/// [`small_blocks`] kept while a page's content is read, by its contents and forms together. They are taken at an
/// early operator, when what the content is read with is in place, and again every so many.
#[derive(Default)]
pub(crate) struct Blocks {
    operators: usize,
    kept: Vec<Vec<u8>>,
}

impl Blocks {
    fn operator(&mut self, b: &mut Budget) -> Result<(), PdfError> {
        self.operators = self.operators.wrapping_add(1);
        if self.operators % TAKEN_EVERY == FIRST_TAKEN {
            b.cells(BLOCKS_CELLS)?;
            self.kept = small_blocks(CONTENT_SIZES);
        }
        Ok(())
    }
}

/// One operator, and the operands before it
pub(crate) struct Op<'a, 'o> {
    pub name: &'a [u8],
    pub operands: &'o [Obj],
}

/// Where a mark next is, kept so that images that share one far off don't each look for it again
#[derive(Default)]
struct Mark {
    /// Looked for from here
    from: Option<usize>,
    at: Option<usize>,
}

#[derive(Default)]
struct Marks {
    hex: Mark,
    base85: Mark,
    run: Mark,
    end: Mark,
}

impl Mark {
    /// The first place from `from` where `mark` starts, if it ends by `end`
    fn find(&mut self, c: &mut Cur, mark: &[u8], from: usize, end: usize) -> Option<usize> {
        let known = self.from.is_some_and(|f| f <= from) && self.at.is_none_or(|at| at >= from);
        if !known {
            let rest = c.data.get(from..).unwrap_or_default();
            self.at = rest
                .windows(mark.len())
                .position(|w| w == mark)
                .map(|at| from.saturating_add(at));
            self.from = Some(from);
            let looked = self.at.map_or(rest.len(), |at| at.saturating_sub(from));
            c.looked(looked.saturating_add(mark.len()));
        }
        self.at.filter(|at| at.saturating_add(mark.len()) <= end)
    }
}

/// A reference, or an array that holds one; one in a dictionary is left unread
fn refers(object: &Obj, b: &mut Budget) -> Result<bool, PdfError> {
    Ok(match object {
        Obj::Ref(_) => true,
        Obj::Array(a) => {
            for item in a.items(b)? {
                if refers(item, b)? {
                    return Ok(true);
                }
            }
            false
        }
        _ => false,
    })
}

/// Whether anything in `data` could show text
pub(crate) fn shows_text(data: &[u8]) -> bool {
    data.iter().any(|&b| b == b'\'' || b == b'"')
        || data.windows(2).any(|w| matches!(w, b"Tj" | b"TJ" | b"Do"))
}

/// A setting of an image that pypdf takes as text: a name, or a string
fn text(value: &Obj, b: &mut Budget) -> Result<Option<String>, PdfError> {
    Ok(match value {
        Obj::Name(name) => Some(name.text(b)?.to_string()),
        Obj::Str(s) => Some(latin1(s.bytes(b)?)),
        _ => None,
    })
}

impl<'a> Ops<'a> {
    pub fn new(data: &'a [u8], depth: u32) -> Ops<'a> {
        Ops {
            c: Cur::new(data, 0),
            tally: Tally::new(MAX_TOKENS, depth),
            held: 0,
            charged: 0,
            marks: Marks::default(),
            operands: Vec::new(),
        }
    }

    /// Gives back what is held for the operator in hand
    pub fn end(&mut self, b: &mut Budget) {
        b.release(std::mem::take(&mut self.held));
    }

    /// Charges what was passed since the last time, and one more
    fn charge(&mut self, b: &mut Budget) -> Result<(), PdfError> {
        let more = self.c.passed.saturating_sub(self.charged);
        self.charged = self.c.passed;
        parse::gone(b, more)
    }

    /// The next operator; the operands of the one before it are let go of
    pub fn next(
        &mut self,
        blocks: &mut Blocks,
        b: &mut Budget,
    ) -> Result<Option<Op<'a, '_>>, PdfError> {
        self.end(b);
        self.operands.clear();
        // what a long list of operands took goes with it
        self.operands.shrink_to(KEPT_OPERANDS);
        let read = self.read(blocks, b);
        let charged = self.charge(b);
        let read = read?;
        charged?;
        Ok(read.map(|name| Op {
            name,
            operands: &self.operands,
        }))
    }

    /// Reads to the next operator, gathering its operands, and gives its name
    fn read(&mut self, blocks: &mut Blocks, b: &mut Budget) -> Result<Option<&'a [u8]>, PdfError> {
        loop {
            self.c.skip_white();
            let Some(first) = self.c.peek() else {
                return Ok(None);
            };
            if first.is_ascii_alphabetic() || first == b'\'' || first == b'"' {
                let name = self.c.until(delimiter, MAX_OPERATOR)?;
                self.tally.element(0)?;
                // an image in the content is an operator too
                blocks.operator(b)?;
                if name == b"BI" {
                    if !self.operands.is_empty() {
                        return Err(PdfError::Damaged);
                    }
                    let passed = self.inline_image(b);
                    self.end(b);
                    let charged = self.charge(b);
                    passed?;
                    charged?;
                    continue;
                }
                return Ok(Some(name));
            } else if first == b'%' {
                while self.c.next().is_some_and(|b| b != b'\r' && b != b'\n') {}
            } else {
                let operand = self.operand(b)?;
                self.operands.push(operand);
            }
        }
    }

    /// An object of the stream. pypdf has no file to look a reference up in, and can't read one.
    fn operand(&mut self, b: &mut Budget) -> Result<Obj, PdfError> {
        let (bytes, made) = (self.tally.bytes, self.tally.made);
        let containers = self.tally.containers;
        let (before, from) = (self.tally, self.c.at);
        self.tally.longest = LONG_STRING;
        let mut object = parse::object(&mut self.c, 0, &mut self.tally);
        self.tally.longest = usize::MAX;
        // a string is in two places while it is read: where its bytes are put together, and where they are then kept.
        // Where one is long it is read again, with room for that asked first: it is no longer than what is left.
        if matches!(object, Err(PdfError::TooMuch)) {
            // its numbers are read once more, and were read here too
            b.cells(self.tally.extra)?;
            let beside = self.c.data.len().saturating_sub(from).saturating_mul(2);
            b.hold(beside)?;
            (self.tally, self.c.at) = (before, from);
            object = parse::object(&mut self.c, 0, &mut self.tally);
            b.release(beside);
        }
        let bytes = self.tally.bytes - bytes;
        let made = usize::try_from(self.tally.made - made).unwrap_or(usize::MAX);
        let containers = usize::try_from(self.tally.containers - containers).unwrap_or(usize::MAX);
        let cells = made.saturating_mul(ELEMENT_CELLS);
        let cells = cells.saturating_add(std::mem::take(&mut self.tally.extra));
        // what was read of it before an error is charged too
        b.cells(cells.saturating_add(containers.saturating_mul(CONTAINER_CELLS)))?;
        let object = object?;
        b.hold(bytes)?;
        self.held = self.held.saturating_add(bytes);
        if refers(&object, b)? {
            return Err(PdfError::Damaged);
        }
        Ok(object)
    }

    /// Passes over an image written into the stream: its settings, its bytes and `EI`
    fn inline_image(&mut self, budget: &mut Budget) -> Result<(), PdfError> {
        let mut settings = Dict::default();
        loop {
            let b = self.c.non_white().ok_or(PdfError::Damaged)?;
            self.c.back(1);
            if b == b'I' {
                break;
            }
            let key = self.operand(budget)?;
            self.c.skip_white();
            let value = self.operand(budget)?;
            if let Obj::Name(key) = key {
                settings.put(&key, value, true, budget)?;
            }
        }
        if !self.c.take(3).starts_with(b"ID") {
            return Err(PdfError::Damaged);
        }
        let filter = settings.get("/F").or_else(|| settings.get("/Filter"));
        let filter = match filter {
            Some(Obj::Array(a)) => a.first(),
            other => other,
        };
        let filter = match filter {
            Some(value) => text(value, budget)?,
            None => None,
        };
        let filter = filter.as_deref().unwrap_or("not set");
        let has = |a: &str, b: &str| filter.contains(a) || filter.contains(b);
        // the filters whose own end is looked for take no second look where `EI` isn't there
        if has("AHx", "ASCIIHexDecode") {
            self.ascii_hex_image()?;
        } else if has("A85", "ASCII85Decode") {
            self.ascii85_image()?;
        } else if has("RL", "RunLengthDecode") {
            self.run_length_image()?;
        } else if has("DCT", "DCTDecode") {
            self.jpeg()?;
        } else {
            let start = self.c.at;
            let size = match filter {
                "not set" => sample_bytes(&settings, budget)?,
                _ => None,
            };
            if size.is_some_and(|n| n > MAX_IMAGE) {
                return Err(PdfError::Damaged);
            }
            match size {
                // its bytes aren't looked at
                Some(n) if n > 0 && n < self.c.data.len() - start => {
                    self.c.at += n;
                }
                _ => self.past_end_marker()?,
            }
            if self.end_marker() {
                return Ok(());
            }
            self.c.seek(start);
            self.past_end_marker()?;
        }
        if self.end_marker() {
            return Ok(());
        }
        Err(PdfError::Damaged)
    }

    /// `EI` and a space or the end, which is read
    fn end_marker(&mut self) -> bool {
        self.c.skip_white();
        let rest = self.c.rest();
        let found = rest.starts_with(b"EI") && rest.get(2).is_none_or(|&b| white(b));
        if found {
            self.c.take(2);
        }
        found
    }

    /// The next piece pypdf would look through: from the next byte that is no whitespace, that byte and [`LOOK`] more.
    /// Where it starts and ends; one that is the byte alone ends the image in nothing.
    fn piece(&mut self) -> Result<(usize, usize), PdfError> {
        self.c.non_white().ok_or(PdfError::Damaged)?;
        let start = self.c.at - 1;
        let end = self.c.at.saturating_add(LOOK).min(self.c.data.len());
        if end <= self.c.at {
            return Err(PdfError::Damaged);
        }
        Ok((start, end))
    }

    /// Goes on two bytes before the end of a piece that had no end mark, in case one is split over it
    fn next_piece(&mut self, start: usize, end: usize) -> Result<(), PdfError> {
        if end - start <= 2 {
            return Err(PdfError::Damaged);
        }
        self.c.at = end - 2;
        Ok(())
    }

    /// pypdf's end of hex data: a `>`, or else the first `EI`, in the first piece that has either
    fn ascii_hex_image(&mut self) -> Result<(), PdfError> {
        loop {
            let (start, end) = self.piece()?;
            if let Some(at) = self.marks.hex.find(&mut self.c, b">", start, end) {
                self.c.at = at + 1;
                return Ok(());
            }
            if let Some(at) = self.marks.end.find(&mut self.c, b"EI", start, end) {
                self.c.at = at;
                return Ok(());
            }
            self.next_piece(start, end)?;
        }
    }

    fn ascii85_image(&mut self) -> Result<(), PdfError> {
        loop {
            let (start, end) = self.piece()?;
            if let Some(at) = self.marks.base85.find(&mut self.c, b"~>", start, end) {
                self.c.at = at + 2;
                return Ok(());
            }
            self.next_piece(start, end)?;
        }
    }

    /// pypdf's end of run-length data: its 128, where `EI` is within three bytes of it; else the first `EI` of the piece
    /// that has the 128
    fn run_length_image(&mut self) -> Result<(), PdfError> {
        loop {
            let start = self.c.at;
            let end = start.saturating_add(LOOK).min(self.c.data.len());
            if start >= end {
                return Err(PdfError::Damaged);
            }
            self.c.at = end;
            let Some(mark) = self.marks.run.find(&mut self.c, b"\x80", start, end) else {
                continue;
            };
            let to = mark.saturating_add(4).min(end);
            let after = self.c.data.get(mark + 1..to).unwrap_or_default();
            if after.starts_with(b"EI") || after.ends_with(b"EI") {
                self.c.at = mark + 1;
            } else if let Some(at) = self.marks.end.find(&mut self.c, b"EI", start, end)
                && at > start
            {
                self.c.at = at - 1;
            }
            return Ok(());
        }
    }

    fn jpeg(&mut self) -> Result<(), PdfError> {
        let next = |c: &mut Cur| c.next().ok_or(PdfError::Damaged);
        loop {
            if next(&mut self.c)? != 0xff {
                continue;
            }
            match next(&mut self.c)? {
                0xff => self.c.back(1),
                0xd9 => return Ok(()),
                0xc0..=0xc7 | 0xc9..=0xcf | 0xda..=0xef | 0xfe => {
                    let size = u16::from_be_bytes([next(&mut self.c)?, next(&mut self.c)?]);
                    let rest = usize::from(size).checked_sub(2).ok_or(PdfError::Damaged)?;
                    if self.c.take(rest).len() != rest {
                        return Err(PdfError::Damaged);
                    }
                }
                _ => {}
            }
        }
    }

    /// Up to the first `EI` that looks like the end of the image and not like more of it
    fn past_end_marker(&mut self) -> Result<(), PdfError> {
        let start = self.c.at;
        let data = self.c.data;
        loop {
            let e = self.c.rest().iter().position(|&b| b == b'E');
            let Some(e) = e else {
                self.c.looked(self.c.rest().len());
                return Err(PdfError::Damaged);
            };
            let e = self.c.at + e;
            self.c.seek(e + 1);
            let after = self.c.at;
            if self.c.peek() != Some(b'I') {
                continue;
            }
            self.c.skip(1);
            let Some(mut b) = self.c.next() else {
                self.c.at = e;
                return Ok(());
            };
            if !white(b) {
                self.c.at = after;
                continue;
            }
            while white(b) {
                let Some(next) = self.c.next() else { break };
                b = next;
            }
            let spaced = e > start && data.get(e - 1).is_some_and(|&b| white(b));
            let rest = self.c.rest();
            let closes = match b {
                b'Q' => rest.first().is_none_or(|&b| white(b)),
                b'E' => rest.starts_with(b"MC") && rest.get(2).is_none_or(|&b| white(b)),
                _ => false,
            };
            if !(spaced || closes) || binary_follows(rest) {
                self.c.at = after;
                continue;
            }
            self.c.at = e;
            return Ok(());
        }
    }
}

fn binary_follows(rest: &[u8]) -> bool {
    let data = rest.get(..10).unwrap_or(rest);
    let mut start = None;
    let mut end = None;
    for (i, &b) in data.iter().enumerate() {
        if b < 32 && !white(b) {
            return true;
        }
        if start.is_none() && !white(b) {
            start = Some(i);
        }
        if start.is_some() && white(b) {
            end = Some(i);
            break;
        }
    }
    let Some(start) = start else { return false };
    // with no space among the bytes looked at, pypdf counts ten, however few there are
    let end = end.unwrap_or(10);
    let operator = data.get(start..end.min(data.len())).unwrap_or_default();
    let length = end.saturating_sub(start);
    if operator.starts_with(b"/") && length > 1 {
        return false;
    }
    let digits = operator.iter().filter(|&&b| b != b'.');
    let number = digits.clone().next().is_some() && digits.clone().all(u8::is_ascii_digit);
    !number && length > 3 && !operator.iter().all(|&b| space(b))
}

/// The bytes of an image without a filter, where its settings say them
fn sample_bytes(settings: &Dict, b: &mut Budget) -> Result<Option<usize>, PdfError> {
    let space = match settings.get("/CS") {
        Some(Obj::Array(a)) => a.first(),
        other => other,
    };
    let space = match space {
        Some(value) => text(value, b)?,
        None => None,
    };
    Ok(samples(settings, space.as_deref().unwrap_or("")))
}

fn samples(settings: &Dict, space: &str) -> Option<usize> {
    let each = if space.contains("RGB") {
        3.0
    } else if space.contains("CMYK") {
        4.0
    } else {
        let unsaid = match space {
            "/I" | "/G" | "/Indexed" | "/DeviceGray" => 8.0,
            _ => -1.0,
        };
        let bits = settings.get("/BPC").map_or(Some(unsaid), Obj::number)?;
        (bits > 0.0).then_some(bits / 8.0)?
    };
    let width = settings.get("/W").and_then(Obj::int)?;
    let height = settings.get("/H").and_then(Obj::int)?;
    let samples = (width as f64 * each).ceil() * height as f64;
    // past what a count of bytes can be, it stays past any limit
    (samples >= 0.0).then_some(samples as usize)
}
