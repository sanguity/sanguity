//! A PDF's objects and pages, found as pypdf 7.4.1 finds them: by the cross-reference tables, and by looking through the
//! file where those are wrong

use indexmap::IndexMap;
use pycompat::text::strip;
use std::collections::{HashMap, HashSet};
use std::hash::Hash;
use std::rc::Rc;

use super::PdfError;
use super::crypt::Crypt;
use super::filters::{self, Fax, Filter, Unpacker};
use super::parse::{self, Array, Cur, Dict, Id, Name, Obj, Stream, Tally, gone, white};
use crate::import::{Budget, Open, PdfLimits};

/// pypdf's longest declared stream and largest unpacked one
const MAX_UNPACKED: usize = 75_000_000;
const MAX_FILTERS: usize = 16;
/// The longest name of a filter that is known
const MAX_FILTER_NAME: usize = "/RunLengthDecode".len();
/// What decrypting a string costs beside its bytes, its object's key made each time: measured up to 800 ns
const DECRYPT_CELLS: usize = 20;
/// A row of a table stream: its number is looked up in up to two of the file's tables, which can be large
const ROW_CELLS: usize = 4;
/// Each ` obj` met in a search of the whole file, whether what is before it is read or not
const MARK_CELLS: usize = 2;
/// An entry of a table counted from another number than nought, sorted, looked up and moved in a large table
const SHIFT_CELLS: usize = 6;
/// An object found again once more than [`NEAR_OBJECTS`] are kept: the table is past the processor's near memory, and
/// a lookup measured about 140 ns
const LOOKUP_CELLS: usize = 4;
const NEAR_OBJECTS: usize = 32_768;
/// The trailer's entries that a cross-reference stream can say
const KEPT_KEYS: [&str; 5] = ["/Root", "/Encrypt", "/Info", "/ID", "/Size"];
const MAX_ROOT_SEARCH: i64 = 10_000;
/// Objects read one for another: a length, an object stream
const MAX_NESTED: usize = 8;
/// The room beyond twice its length that a stream's bytes may come with
const SLACK: usize = 4096;
/// The object streams kept unpacked at once
const MAX_KEPT: usize = 96 * 1024 * 1024;
const PAGE_TREE_DEPTH: u32 = 100;
const PAGE_TREE_ENTRIES: u64 = 100_000;
const PAGE_ENTRIES: usize = 2_000_000;
const DUPLICATE_MARKERS: usize = 1000;
/// What is held for an entry of each of the file's own tables, room to grow counted
const XREF_BYTES: usize = 64;
const MARK_BYTES: usize = 32;
const CACHE_BYTES: usize = 96;

struct ObjStm {
    data: Vec<u8>,
    first: usize,
    offsets: HashMap<u32, usize>,
}

/// The file and what has been read of it
pub(crate) struct Document {
    data: Vec<u8>,
    limits: PdfLimits,
    /// (generation, number) to where the object starts
    xref: IndexMap<(u32, u32), usize>,
    free: HashSet<(u32, u32)>,
    /// number to the object stream it is in
    packed: HashMap<u32, u32>,
    trailer: Dict,
    cache: HashMap<Id, Obj>,
    failed: HashMap<Id, PdfError>,
    object_streams: HashMap<u32, Result<Option<Rc<ObjStm>>, PdfError>>,
    kept: usize,
    /// (number, generation) to its first place, once something isn't where the tables say
    found: Option<HashMap<Id, usize>>,
    /// Each object number's first place and its generation, once a table has an entry that can't be read
    numbers: Option<HashMap<u32, (usize, u32)>>,
    busy: Vec<Id>,
    crypt: Option<Crypt>,
    unpacker: Unpacker,
    tally: Tally,
    /// What is held for the file and what has been read of it
    pub held: usize,
}

/// Whether `key` is one of `keys`, or no keys are named
fn wanted(keys: Option<&[&'static str]>, key: &Name) -> bool {
    keys.is_none_or(|keys| keys.iter().any(|k| key.is(k)))
}

fn eol(b: u8) -> bool {
    b == b'\r' || b == b'\n'
}

/// The line that ends at `at`, which is moved before it and the line ends in front of it
fn previous_line<'a>(data: &'a [u8], at: &mut usize) -> Result<&'a [u8], PdfError> {
    if *at == 0 {
        return Err(PdfError::Damaged);
    }
    let before = data.get(..*at).unwrap_or(data);
    let from = before.iter().rposition(|&b| eol(b)).map_or(0, |i| i + 1);
    let line = before.get(from..).unwrap_or_default();
    *at = before
        .get(..from)
        .and_then(|d| d.iter().rposition(|&b| !eol(b)))
        .map_or(0, |i| i + 1);
    Ok(line)
}

fn find(data: &[u8], what: &[u8], from: usize) -> Option<usize> {
    let first = *what.first()?;
    let mut at = from;
    loop {
        let rest = data.get(at..)?;
        let i = rest.iter().position(|&b| b == first)?;
        if rest.get(i..).is_some_and(|r| r.starts_with(what)) {
            return Some(at + i);
        }
        at += i + 1;
    }
}

/// Python's `int()` of bytes
pub(crate) fn int(text: &[u8]) -> Option<i64> {
    let text = std::str::from_utf8(text).ok().map(strip)?;
    let digits = text.strip_prefix(['+', '-']).unwrap_or(text);
    let grouped = digits
        .split('_')
        .all(|g| !g.is_empty() && g.bytes().all(|b| b.is_ascii_digit()));
    grouped.then_some(())?;
    text.replace('_', "").parse().ok()
}

fn small(n: i64) -> Result<u32, PdfError> {
    u32::try_from(n).map_err(|_| PdfError::Damaged)
}

/// The number and the generation of `n g obj`, as written; the reading position is left after it
fn header_words<'a>(c: &mut Cur<'a>) -> Result<(&'a [u8], &'a [u8]), PdfError> {
    c.comment()?;
    c.skip_white();
    let number = c.word(64);
    c.skip_white();
    let generation = c.word(64);
    c.skip_white();
    c.take(3);
    c.non_white();
    c.back(1);
    Ok((number, generation))
}

/// `n g obj` for an object that a reference can name
fn header(c: &mut Cur) -> Result<Option<Id>, PdfError> {
    let (number, generation) = header_words(c)?;
    let id = |t| int(t).and_then(|n| u32::try_from(n).ok());
    Ok(id(number).zip(id(generation)))
}

/// Whether pypdf can read both numbers of a header, whatever their size or sign
fn numbers(words: (&[u8], &[u8])) -> bool {
    let long = |t: &[u8]| !t.is_empty() && t.iter().all(u8::is_ascii_digit);
    [words.0, words.1]
        .iter()
        .all(|t| int(t).is_some() || long(t))
}

/// Each ` obj` in the file: the number and the generation where an `n g obj` is read there, and where it starts
fn places(data: &[u8]) -> impl Iterator<Item = (Option<(u32, u32)>, usize)> + '_ {
    let mut from = 0;
    std::iter::from_fn(move || {
        let at = find(data, b" obj", from)?;
        from = at + 4;
        let mut end = at;
        let mut back = |of: fn(u8) -> bool| {
            let to = end;
            while end > 0 && data.get(end - 1).is_some_and(|&b| of(b)) {
                end -= 1;
            }
            data.get(end..to).unwrap_or_default()
        };
        back(white);
        let generation = back(|b| b.is_ascii_digit());
        back(white);
        let number = back(|b| b.is_ascii_digit());
        let read = |d: &[u8]| (d.len() <= 64).then(|| int(d).and_then(|n| u32::try_from(n).ok()));
        let ids = match (read(number), read(generation)) {
            (Some(Some(n)), Some(Some(g))) => Some((n, g)),
            _ => None,
        };
        Some((ids, end))
    })
}

/// For each key that `of` gives an object's number and generation, where the first of them starts and what else `of`
/// says of it. Held to the file's objects.
fn first_of_each<K: Eq + Hash, V>(
    data: &[u8],
    most: u64,
    b: &mut Budget,
    of: impl Fn(u32, u32) -> Option<(K, V)>,
) -> Result<HashMap<K, (usize, V)>, PdfError> {
    gone(b, data.len())?;
    let mut found = HashMap::new();
    let mut count = 0u64;
    for (ids, at) in places(data) {
        b.cells(MARK_CELLS)?;
        let Some((number, generation)) = ids else {
            continue;
        };
        count += 1;
        if count > most {
            return Err(PdfError::TooMuch);
        }
        if let Some((key, value)) = of(number, generation) {
            found.entry(key).or_insert((at, value));
        }
    }
    Ok(found)
}

impl Document {
    pub fn open(file: &dyn Open, limits: &PdfLimits, b: &mut Budget) -> Result<Document, PdfError> {
        let size = file.size().map_err(|_| PdfError::Damaged)?;
        if size > limits.file_bytes {
            return Err(PdfError::TooMuch);
        }
        let size = usize::try_from(size).map_err(|_| PdfError::TooMuch)?;
        b.hold(size)?;
        let held = size;
        let mut data = Vec::with_capacity(size);
        let reader = file.open().map_err(|_| PdfError::Damaged)?;
        std::io::Read::read_to_end(
            &mut std::io::Read::take(reader, limits.file_bytes),
            &mut data,
        )
        .map_err(|_| PdfError::Damaged)?;
        gone(b, data.len())?;
        let header = data.starts_with(b"%PDF-");
        let mut document = Document {
            data,
            limits: *limits,
            xref: IndexMap::new(),
            free: HashSet::new(),
            packed: HashMap::new(),
            trailer: Dict::default(),
            cache: HashMap::new(),
            failed: HashMap::new(),
            object_streams: HashMap::new(),
            kept: 0,
            found: None,
            numbers: None,
            busy: Vec::new(),
            crypt: None,
            unpacker: Unpacker::default(),
            tally: Tally::new(limits.objects, limits.depth),
            held,
        };
        let opened = document.read(b).and_then(|()| document.unlock(b));
        match opened {
            Ok(()) => Ok(document),
            Err(e) => {
                document.close(b);
                Err(match e {
                    PdfError::Damaged if !header => PdfError::NotPdf,
                    e => e,
                })
            }
        }
    }

    fn hold(&mut self, bytes: usize, b: &mut Budget) -> Result<(), PdfError> {
        b.hold(bytes)?;
        self.held = self.held.saturating_add(bytes);
        Ok(())
    }

    fn release(&mut self, bytes: usize, b: &mut Budget) {
        b.release(bytes);
        self.held = self.held.saturating_sub(bytes);
    }

    /// Room for one more entry of a table that has `len`: counted against the file's objects, and held
    fn room(&mut self, len: usize, bytes: usize, b: &mut Budget) -> Result<(), PdfError> {
        if u64::try_from(len).unwrap_or(u64::MAX) >= self.limits.objects {
            return Err(PdfError::TooMuch);
        }
        self.hold(bytes, b)
    }

    /// What was parsed so far: the elements and their bytes
    fn mark(&self) -> (u64, usize) {
        (self.tally.made, self.tally.bytes)
    }

    /// Charges what was parsed since `mark` and the `passed` bytes it took, and holds it
    fn settle(
        &mut self,
        mark: (u64, usize),
        passed: usize,
        b: &mut Budget,
    ) -> Result<(u64, usize), PdfError> {
        let made = self.tally.made - mark.0;
        let bytes = self.tally.bytes - mark.1;
        gone(b, passed)?;
        b.cells(usize::try_from(made).unwrap_or(usize::MAX))?;
        b.cells(std::mem::take(&mut self.tally.extra))?;
        self.hold(bytes, b)?;
        Ok((made, bytes))
    }

    /// Takes what was parsed and dropped again out of the file's tally; its work stays charged
    fn forget(&mut self, (made, bytes): (u64, usize), b: &mut Budget) {
        self.tally.left = self.tally.left.saturating_add(made);
        self.tally.made = self.tally.made.saturating_sub(made);
        self.tally.bytes = self.tally.bytes.saturating_sub(bytes);
        self.release(bytes, b);
    }

    /// The header at `at` and where it ends
    fn header_at(&self, at: usize, b: &mut Budget) -> Result<(Option<Id>, usize), PdfError> {
        let mut c = Cur::new(&self.data, at);
        let read = header(&mut c);
        gone(b, c.passed)?;
        Ok((read?, c.at))
    }

    /// Gives back what is held for the file
    pub fn close(self, b: &mut Budget) {
        b.release(self.held);
    }

    fn unlock(&mut self, b: &mut Budget) -> Result<(), PdfError> {
        let Some(entry) = self.trailer.get("/Encrypt").cloned() else {
            return Ok(());
        };
        let dict = self.resolve(&entry, b)?;
        let dict = dict.dict().ok_or(PdfError::Damaged)?.clone();
        let id = match self.trailer.get("/ID").cloned() {
            Some(id) => self.resolve(&id, b)?,
            None => Obj::Null,
        };
        let first = match id.array().and_then(Array::first) {
            Some(first) => match self.resolve(&first.clone(), b)? {
                Obj::Str(s) => s.bytes(b)?.to_vec(),
                _ => Vec::new(),
            },
            None => Vec::new(),
        };
        let crypt = Crypt::open(&dict, &first, |v, b| self.resolve(v, b), b)?;
        self.crypt = Some(crypt);
        Ok(())
    }

    // ------------------------------------------------------------ the cross-reference tables

    fn read(&mut self, b: &mut Budget) -> Result<(), PdfError> {
        if self.data.is_empty() {
            return Err(PdfError::Damaged);
        }
        let at = self.end_marker()?;
        let start = self.start_of_tables(at)?.max(0);
        let issue = self.table_issue(start, b)?;
        let shifted = self.tables(start, issue, b)?;
        if shifted != 0 {
            self.shift(shifted, b)?;
        }
        self.drop_unreadable(b)
    }

    /// Leaves out each entry of the table whose header has no numbers
    fn drop_unreadable(&mut self, b: &mut Budget) -> Result<(), PdfError> {
        let mut unread = HashSet::new();
        for (&key, &at) in &self.xref {
            let mut c = Cur::new(&self.data, at);
            let read = header_words(&mut c).map(numbers);
            gone(b, c.passed)?;
            if key.0 != 65535 && read == Ok(false) {
                unread.insert(key);
            }
        }
        let before = self.xref.len();
        self.xref.retain(|key, _| !unread.contains(key));
        let dropped = before - self.xref.len();
        self.release(dropped.saturating_mul(XREF_BYTES), b);
        Ok(())
    }

    /// Where `%%EOF` is looked for no longer: before the last line that has it
    fn end_marker(&self) -> Result<usize, PdfError> {
        let mut at = self.data.len();
        let (mut line, mut end): (&[u8], usize) = (&[], at);
        let mut first = true;
        loop {
            match find(line, b"%%EOF", 0) {
                Some(0) => return Ok(at),
                Some(i) if first => {
                    let text = line.get(..i).unwrap_or_default();
                    let inline = text.iter().any(|&b| !white(b));
                    return Ok(if inline { end - line.len() + i } else { at });
                }
                _ => {}
            }
            if !line.is_empty() && first {
                let cut = line.trim_ascii();
                if [&b"%%EO"[..], b"%%E", b"%%", b"%"]
                    .iter()
                    .any(|t| cut.ends_with(t))
                {
                    return Ok(at);
                }
                first = false;
            }
            end = at;
            line = previous_line(&self.data, &mut at)?;
        }
    }

    fn start_of_tables(&self, mut at: usize) -> Result<i64, PdfError> {
        let data = &self.data;
        let mut line = previous_line(data, &mut at)?;
        for _ in 0..DUPLICATE_MARKERS {
            if !(line.starts_with(b"%%EOF") && at > 0) {
                break;
            }
            line = previous_line(data, &mut at)?;
        }
        let Some(value) = int(line) else {
            let value = line.strip_prefix(b"startxref").ok_or(PdfError::Damaged)?;
            return int(value.trim_ascii()).ok_or(PdfError::Damaged);
        };
        if previous_line(data, &mut at)?.starts_with(b"startxref") {
            return Ok(value);
        }
        // the word after the last marker is damaged: an earlier one
        let mut offset = None;
        for _ in 0..DUPLICATE_MARKERS {
            if at == 0 {
                break;
            }
            let line = previous_line(data, &mut at)?;
            let Some(rest) = line.strip_prefix(b"startxref") else {
                offset = int(line);
                continue;
            };
            if rest.is_empty() {
                return offset.ok_or(PdfError::Damaged);
            }
            if let Some(value) = int(rest.trim_ascii()) {
                return Ok(value);
            }
        }
        Err(PdfError::Damaged)
    }

    fn table_issue(&self, start: i64, b: &mut Budget) -> Result<u8, PdfError> {
        let Ok(start) = usize::try_from(start) else {
            return Ok(1);
        };
        if start == 0 {
            return Ok(4);
        }
        let mut c = Cur::new(&self.data, start - 1);
        let issue = Self::issue_at(&mut c);
        gone(b, c.passed)?;
        Ok(issue)
    }

    fn issue_at(c: &mut Cur) -> u8 {
        let mut line = c.next();
        if line == Some(b'j') {
            line = c.next();
        }
        if line.is_some_and(|b| !matches!(b, b'\r' | b'\n' | b' ' | b'\t')) {
            return 1;
        }
        if c.take(4) == b"xref" {
            return 0;
        }
        let mut b = c.next();
        while b.is_some_and(|b| b.is_ascii_digit() || b == b' ' || b == b'\t') {
            b = c.next();
        }
        let Some(b) = b else { return 2 };
        let mut word = vec![b];
        word.extend_from_slice(c.take(2));
        if word.eq_ignore_ascii_case(b"obj") {
            0
        } else {
            3
        }
    }

    /// Reads the chain of tables from `start`; gives how far the first one's numbers are out
    fn tables(&mut self, start: i64, mut issue: u8, b: &mut Budget) -> Result<i64, PdfError> {
        let mut next = Some(start);
        let mut seen = HashSet::new();
        let mut shifted = 0;
        while let Some(start) = next {
            if !seen.insert(start) {
                break;
            }
            b.cells(1)?;
            let at = usize::try_from(start).map_err(|_| PdfError::Damaged)?;
            let mut c = Cur::new(&self.data, at);
            let mut x = c.next();
            if x.is_none_or(eol) {
                x = c.next();
            }
            gone(b, c.passed)?;
            if x == Some(b'x') {
                let after = c.at;
                next = self.table(after, &mut shifted, b)?;
                continue;
            }
            let after = c.at;
            if issue != 0 {
                match self.rebuild(b) {
                    Ok(()) => break,
                    Err(PdfError::TooMuch) => return Err(PdfError::TooMuch),
                    Err(_) => issue = 0,
                }
            } else if x.is_none_or(|x| x.is_ascii_digit()) {
                match self.table_stream(after.saturating_sub(1), b) {
                    Ok(dict) => {
                        self.merge(&dict, Some(&KEPT_KEYS), b)?;
                        self.extra_table(&dict, b)?;
                        next = match dict.get("/Prev") {
                            Some(v) => Some(v.int().ok_or(PdfError::Damaged)?),
                            None => None,
                        };
                    }
                    Err(PdfError::TooMuch) => return Err(PdfError::TooMuch),
                    Err(e) => {
                        if self.trailer.contains_key("/Root") {
                            break;
                        }
                        return Err(e);
                    }
                }
            } else {
                next = self.elsewhere(start, after, b)?;
            }
        }
        Ok(shifted)
    }

    /// A table that isn't where it was said to be
    fn elsewhere(
        &mut self,
        start: i64,
        after: usize,
        b: &mut Budget,
    ) -> Result<Option<i64>, PdfError> {
        if start == 0 {
            return Ok(None);
        }
        let from = after.checked_sub(11).ok_or(PdfError::Damaged)?;
        let mut c = Cur::new(&self.data, from);
        let around = c.take(20);
        if let Some(i) = find(around, b"xref", 0) {
            let i = i64::try_from(i).unwrap_or(0);
            return Ok(Some(start.saturating_sub(10 - i)));
        }
        let at = usize::try_from(start).map_err(|_| PdfError::Damaged)?;
        let near = self.data.get(at..).unwrap_or_default();
        if let Some(i) = near.iter().take(25).position(u8::is_ascii_digit) {
            return Ok(Some(start.saturating_add(i64::try_from(i).unwrap_or(0))));
        }
        if self.trailer.contains_key("/Root") {
            self.rebuild(b)?;
            return Ok(None);
        }
        Err(PdfError::Damaged)
    }

    /// Puts `from`'s entries, or those of `keys`, where the trailer has none
    fn merge(
        &mut self,
        from: &Dict,
        keys: Option<&[&'static str]>,
        b: &mut Budget,
    ) -> Result<(), PdfError> {
        for (key, value) in from.entries(b)? {
            if wanted(keys, &key) {
                self.trailer.put(&key, value.clone(), false, b)?;
            }
        }
        Ok(())
    }

    fn extra_table(&mut self, dict: &Dict, b: &mut Budget) -> Result<(), PdfError> {
        let Some(at) = dict.get("/XRefStm") else {
            return Ok(());
        };
        let at = at.int().and_then(|n| usize::try_from(n).ok());
        let Some(at) = at else { return Ok(()) };
        match self.table_stream(at, b) {
            Err(PdfError::TooMuch) => Err(PdfError::TooMuch),
            _ => Ok(()),
        }
    }

    fn entry(
        &mut self,
        generation: u32,
        number: u32,
        offset: Option<usize>,
        free: bool,
        b: &mut Budget,
    ) -> Result<(), PdfError> {
        let key = (generation, number);
        if self.xref.contains_key(&key) {
            return Ok(());
        }
        if let Some(offset) = offset {
            self.room(self.xref.len(), XREF_BYTES, b)?;
            self.xref.insert(key, offset);
        }
        if free {
            if !self.free.contains(&key) {
                self.room(self.free.len(), MARK_BYTES, b)?;
                self.free.insert(key);
            }
        } else {
            self.free.remove(&key);
        }
        Ok(())
    }

    /// A table that starts with `xref`, whose `x` is before `at`, and its trailer
    fn table(
        &mut self,
        at: usize,
        shifted: &mut i64,
        b: &mut Budget,
    ) -> Result<Option<i64>, PdfError> {
        let data = std::mem::take(&mut self.data);
        let mut c = Cur::new(&data, at);
        let read = self.entries(&mut c, shifted, b);
        let passed = c.passed;
        self.data = data;
        gone(b, passed)?;
        let Some(at) = read? else {
            self.rebuild(b)?;
            return Ok(None);
        };
        let mark = self.mark();
        let mut c = Cur::new(&self.data, at);
        if c.next().is_none() {
            return Ok(None);
        }
        c.back(1);
        c.non_white();
        c.back(1);
        let trailer = parse::object(&mut c, 0, &mut self.tally);
        self.settle(mark, c.passed, b)?;
        let trailer = trailer?;
        let trailer = trailer.dict().ok_or(PdfError::Damaged)?.clone();
        self.merge(&trailer, None, b)?;
        self.extra_table(&trailer, b)?;
        match trailer.get("/Prev") {
            Some(v) => Ok(Some(v.int().ok_or(PdfError::Damaged)?)),
            None => Ok(None),
        }
    }

    /// The subsections of a table; where its trailer starts, or None where the file was looked through instead
    fn entries(
        &mut self,
        c: &mut Cur,
        shifted: &mut i64,
        b: &mut Budget,
    ) -> Result<Option<usize>, PdfError> {
        let data = c.data;
        if c.take(3) != b"ref" {
            return Err(PdfError::Damaged);
        }
        c.non_white();
        c.back(1);
        let mut first = true;
        let mut previous = None;
        loop {
            let from = c.at;
            let number = self.count(c, b)?;
            let Some(number) = number else { break };
            if first && number != 0 {
                *shifted = number;
            }
            first = false;
            c.non_white();
            c.back(1);
            let size = self.count(c, b)?;
            let Some(size) = size else { break };
            let size = usize::try_from(size).unwrap_or(0);
            if size > data.len() / 20 {
                return Err(PdfError::TooMuch);
            }
            c.non_white();
            c.back(1);
            for at in (0..).take(size) {
                // an entry for a number that no reference can name is read and left
                let numbered = u32::try_from(number.saturating_add(at)).ok(); // weakened: no reference can name such a number: its entry is read and left
                b.cells(1)?;
                let mut line = c.take(20);
                if line.is_empty() {
                    return Err(PdfError::Damaged);
                }
                while line.first().is_some_and(|&b| eol(b)) {
                    c.back(19);
                    line = c.take(20);
                    if line.len() != 20 {
                        return Err(PdfError::Damaged);
                    }
                }
                if line
                    .last()
                    .is_some_and(|b| b.is_ascii_digit() || *b == b't')
                {
                    c.back(1);
                }
                let read = || {
                    let mut parts = line.get(..16).unwrap_or(line).split(|&b| b == b' ');
                    let (offset, generation) = (parts.next()?, parts.next()?);
                    parts.next().is_none().then_some(())?;
                    let kind = line.get(17..18).unwrap_or_default();
                    let (offset, generation) = (int(offset)?, int(generation)?);
                    (offset >= 0 || kind != b"n").then_some(())?;
                    Some((
                        usize::try_from(offset).ok(),
                        u32::try_from(generation).ok()?,
                        kind,
                    ))
                };
                let (offset, generation, kind) = match read() {
                    Some(read) => read,
                    None => match self.numbered(data, numbered, b)? {
                        Some((at, g)) => (Some(at), g, &b"n"[..]),
                        None => (None, 65535, &b"f"[..]),
                    },
                };
                let offset = offset.filter(|_| kind == b"n");
                if let Some(number) = numbered {
                    self.entry(generation, number, offset, kind == b"f", b)?;
                }
            }
            c.non_white();
            c.back(1);
            while c.next() == Some(b'%') {
                c.back(1);
                c.comment()?;
                c.non_white();
                c.back(1);
            }
            c.back(1);
            if c.take(7) == b"trailer" {
                return Ok(Some(c.at));
            }
            c.back(7);
            if previous == Some(c.at) || c.at <= from {
                return Err(PdfError::Damaged);
            }
            previous = Some(c.at);
        }
        // not a table after all: the file is looked through instead
        Ok(None)
    }

    /// Where the object `number` first starts in `data`, the whole file, and its generation
    fn numbered(
        &mut self,
        data: &[u8],
        number: Option<u32>,
        b: &mut Budget,
    ) -> Result<Option<(usize, u32)>, PdfError> {
        if self.numbers.is_none() {
            let numbers = |n, g| Some((n, g));
            let found = first_of_each(data, self.limits.objects, b, numbers)?;
            self.hold(found.len().saturating_mul(MARK_BYTES), b)?;
            self.numbers = Some(found);
        }
        let found = self.numbers.as_ref().zip(number);
        Ok(found.and_then(|(all, n)| all.get(&n).copied()))
    }

    /// One of a subsection's two numbers
    fn count(&mut self, c: &mut Cur, b: &mut Budget) -> Result<Option<i64>, PdfError> {
        let mark = self.mark();
        let passed = c.passed;
        let read = parse::object(c, 0, &mut self.tally).map(|v| v.int());
        let made = self.settle(mark, c.passed - passed, b)?;
        self.forget(made, b);
        // the passed bytes are charged here, not again by the table's reader
        c.passed = passed;
        read
    }

    /// A cross-reference stream at `at`
    fn table_stream(&mut self, at: usize, b: &mut Budget) -> Result<Rc<Dict>, PdfError> {
        let (id, from) = self.header_at(at, b)?;
        let id = id.ok_or(PdfError::Damaged)?;
        let Obj::Stream(stream) = self.top(from, id, b)? else {
            return Err(PdfError::Damaged);
        };
        let dict = stream.dict.clone();
        if !dict.get("/Type").is_some_and(|t| t.is("/XRef")) {
            return Err(PdfError::Damaged);
        }
        self.remember(id, Obj::Stream(stream.clone()), b)?;
        // pypdf takes the whole part of the size, as of each number of the index
        let size = dict.get("/Size").ok_or(PdfError::Damaged)?;
        let index: Array = match dict.get("/Index") {
            Some(v) => v.array().ok_or(PdfError::Damaged)?.clone(),
            None => vec![Obj::Int(0), size.clone()].into(),
        };
        let widths = dict
            .get("/W")
            .and_then(Obj::array)
            .ok_or(PdfError::Damaged)?;
        let widths: Vec<usize> = widths
            .items(b)?
            .iter()
            .map(|w| w.int().map(|w| usize::try_from(w).unwrap_or(0)))
            .collect::<Option<_>>()
            .ok_or(PdfError::Damaged)?;
        let width = |i: usize| widths.get(i).copied().unwrap_or(0);
        if widths.len() < 3 || (0..3).any(|i| width(i) > 8) {
            return Err(PdfError::Damaged);
        }
        let each = width(0) + width(1) + width(2);
        if each == 0 {
            return Ok(dict);
        }
        let data = self.unpacked(&stream, b)?;
        let read = self.rows(&data, &index, &widths, each, b);
        b.release(data.len());
        read.map(|()| dict)
    }

    /// The entries of a cross-reference stream's rows of `each` bytes
    fn rows(
        &mut self,
        data: &[u8],
        index: &Array,
        widths: &[usize],
        each: usize,
        b: &mut Budget,
    ) -> Result<(), PdfError> {
        let width = |i: usize| widths.get(i).copied().unwrap_or(0);
        let most = data.len() / each + 1;
        let mut entries = Cur::new(data, 0);
        let mut total = 0usize;
        for pair in index.items(b)?.as_chunks::<2>().0 {
            let [start, count] = pair;
            // Python's int() reads a string too
            let mut whole = |v: &Obj| {
                Ok::<_, PdfError>(match v {
                    Obj::Str(s) => int(parse::latin1(s.bytes(b)?).as_bytes()),
                    v => v.number().map(|x| x as i64),
                })
            };
            let (Some(start), Some(count)) = (whole(start)?, whole(count)?) else {
                return Err(PdfError::Damaged);
            };
            let count = usize::try_from(count)
                .unwrap_or(0)
                .min(most.saturating_sub(total));
            total += count;
            for at in (start..=i64::MAX).take(count) {
                b.cells(ROW_CELLS)?;
                let mut field = |i: usize| {
                    let w = width(i);
                    if w == 0 {
                        return u64::from(i == 0);
                    }
                    let bytes = entries.take(w).iter();
                    bytes.fold(0u64, |v, &b| (v << 8) | u64::from(b))
                };
                let kind = field(0);
                // pypdf reads no more of a row whose kind it doesn't know: the rest is the next row's
                if kind > 2 {
                    continue;
                }
                let (first, second) = (field(1), field(2));
                // no reference can name a number or a generation outside these
                let Ok(number) = u32::try_from(at) else {
                    continue;
                };
                match kind {
                    1 => {
                        let Ok(generation) = u32::try_from(second) else {
                            continue;
                        };
                        let key = (generation, number);
                        if !self.xref.contains_key(&key) && !self.packed.contains_key(&number) {
                            let offset = usize::try_from(first).unwrap_or(usize::MAX);
                            self.room(self.xref.len(), XREF_BYTES, b)?;
                            self.xref.insert(key, offset);
                        }
                    }
                    2 if !self.xref.contains_key(&(0, number)) => {
                        self.pack(number, u32::try_from(first).unwrap_or(u32::MAX), b)?;
                    }
                    _ => {}
                }
            }
        }
        Ok(())
    }

    fn pack(&mut self, number: u32, stream: u32, b: &mut Budget) -> Result<(), PdfError> {
        if !self.packed.contains_key(&number) {
            self.room(self.packed.len(), MARK_BYTES, b)?;
            self.packed.insert(number, stream);
        }
        Ok(())
    }

    /// A table whose first number isn't nought: the entries whose object says the shifted number are moved to it
    fn shift(&mut self, by: i64, b: &mut Budget) -> Result<(), PdfError> {
        let mut keys: Vec<(u32, u32)> = self.xref.keys().copied().collect();
        keys.sort_unstable();
        for key in keys {
            b.cells(SHIFT_CELLS)?;
            let Some(&at) = self.xref.get(&key) else {
                continue;
            };
            let (Some((number, _)), _) = self.header_at(at, b)? else {
                return self.rebuild(b);
            };
            if i64::from(key.1).checked_sub(by) == Some(i64::from(number)) {
                self.xref.swap_remove(&key);
                self.xref.insert((key.0, number), at);
            }
        }
        Ok(())
    }

    /// Every object the file holds, whatever its tables say
    fn rebuild(&mut self, b: &mut Budget) -> Result<(), PdfError> {
        self.release(self.xref.len().saturating_mul(XREF_BYTES), b);
        self.xref.clear();
        if self.data.len() > MAX_UNPACKED {
            return Err(PdfError::TooMuch);
        }
        gone(b, self.data.len())?;
        let data = std::mem::take(&mut self.data);
        let listed = self.list(&data, b);
        self.data = data;
        let mut found = listed?;
        // each trailer key to where in the file its value is from: the later one wins
        let mut newest = HashMap::new();
        let all: Vec<((u32, u32), usize)> = self.xref.iter().map(|(k, v)| (*k, *v)).collect();
        for ((generation, number), at) in all {
            let read = self.look_into((number, generation), at, &mut found, &mut newest, b);
            if let Err(PdfError::TooMuch) = read {
                return Err(PdfError::TooMuch);
            }
        }
        let mut from = 0;
        while let Some(at) = find(&self.data, b"trailer", from) {
            from = at + 7;
            let mark = self.mark();
            let mut c = Cur::new(&self.data, from);
            c.skip_white();
            let dict = c
                .starts(b"<<")
                .then(|| parse::object(&mut c, 0, &mut self.tally));
            self.settle(mark, c.passed, b)?;
            if let Some(dict) = dict {
                let dict = dict?;
                let dict = dict.dict().ok_or(PdfError::Damaged)?;
                self.newer(at, dict, None, &mut newest, b)?;
            }
        }
        Ok(())
    }

    /// Puts each `n g obj` of `data` in the table; how many there are
    fn list(&mut self, data: &[u8], b: &mut Budget) -> Result<u64, PdfError> {
        let mut found = 0u64;
        for (ids, at) in places(data) {
            b.cells(MARK_CELLS)?;
            let Some((number, generation)) = ids else {
                continue;
            };
            found += 1;
            if found > self.limits.objects {
                return Err(PdfError::TooMuch);
            }
            let key = (generation, number);
            if !self.xref.contains_key(&key) {
                self.room(self.xref.len(), XREF_BYTES, b)?;
            }
            self.xref.insert(key, at);
        }
        Ok(found)
    }

    /// The trailer's `keys` (all, when none are named) from `dict` at `at`, where none later in the file has them.
    fn newer(
        &mut self,
        at: usize,
        dict: &Dict,
        keys: Option<&[&'static str]>,
        newest: &mut HashMap<Rc<str>, usize>,
        b: &mut Budget,
    ) -> Result<(), PdfError> {
        for (key, value) in dict.entries(b)? {
            if !wanted(keys, &key) {
                continue;
            }
            let said = key.text(b)?;
            if newest.get(said).is_none_or(|&other| at >= other) {
                newest.insert(said.clone(), at);
                self.trailer.put(&key, value.clone(), true, b)?;
            }
        }
        Ok(())
    }

    /// What a rebuilt table wants of one object: a cross-reference stream's trailer, an object stream's numbers
    fn look_into(
        &mut self,
        id: Id,
        at: usize,
        found: &mut u64,
        newest: &mut HashMap<Rc<str>, usize>,
        b: &mut Budget,
    ) -> Result<(), PdfError> {
        let (_, from) = self.header_at(at, b)?;
        // read for its type alone: only a cross-reference stream's dictionary is kept
        let (object, made) = self.top_with(from, id, b)?;
        let dict = object.dict().ok_or(PdfError::Damaged)?;
        let kind = dict.get("/Type");
        if kind.is_some_and(|k| k.is("/XRef")) {
            return self.newer(at, dict, Some(&KEPT_KEYS), newest, b);
        }
        let listed = match &object {
            _ if !kind.is_some_and(|k| k.is("/ObjStm")) => Ok(()),
            Obj::Stream(stream) => self.members(id, stream, found, b),
            _ => Err(PdfError::Damaged),
        };
        self.forget(made, b);
        listed
    }

    /// The numbers of the object stream `id`'s objects, put in the table of them
    fn members(
        &mut self,
        id: Id,
        stream: &Stream,
        found: &mut u64,
        b: &mut Budget,
    ) -> Result<(), PdfError> {
        let data = self.unpacked(stream, b)?;
        let mut c = Cur::new(&data, 0);
        let read = self.numbers(&mut c, id.0, found, b);
        let passed = gone(b, c.passed);
        b.release(data.len());
        passed.and(read)
    }

    fn numbers(
        &mut self,
        c: &mut Cur,
        stream: u32,
        found: &mut u64,
        b: &mut Budget,
    ) -> Result<(), PdfError> {
        loop {
            let mut word = || {
                let w = c.word(64);
                (!w.is_empty() && w.iter().all(u8::is_ascii_digit)).then(|| int(w))?
            };
            let Some(inner) = word() else { break };
            c.skip_white();
            let mut word = || {
                let w = c.word(64);
                (!w.is_empty() && w.iter().all(u8::is_ascii_digit)).then_some(())
            };
            if word().is_none() {
                break;
            }
            *found += 1;
            if *found > self.limits.objects {
                return Err(PdfError::TooMuch);
            }
            b.cells(1)?;
            let inner = small(inner)?;
            if !self.packed.contains_key(&inner) {
                self.room(self.packed.len(), MARK_BYTES, b)?;
            }
            self.packed.insert(inner, stream);
        }
        Ok(())
    }

    // ------------------------------------------------------------ objects

    /// Where each object of the file first starts
    fn first_places(&mut self, id: Id, b: &mut Budget) -> Result<Option<usize>, PdfError> {
        if self.found.is_none() {
            let all = |number, generation| Some(((number, generation), ()));
            let found = first_of_each(&self.data, self.limits.objects, b, all)?;
            let found: HashMap<Id, usize> =
                found.into_iter().map(|(k, (at, ()))| (k, at)).collect();
            self.hold(found.len().saturating_mul(32), b)?;
            self.found = Some(found);
        }
        Ok(self.found.as_ref().and_then(|f| f.get(&id).copied()))
    }

    /// The object `id`; `Null` where the file has none
    pub fn get(&mut self, id: Id, b: &mut Budget) -> Result<Obj, PdfError> {
        if self.cache.len() > NEAR_OBJECTS {
            b.cells(LOOKUP_CELLS)?;
        }
        if let Some(found) = self.cache.get(&id) {
            return Ok(found.clone());
        }
        if let Some(e) = self.failed.get(&id) {
            return Err(*e);
        }
        if self.busy.contains(&id) || self.busy.len() >= MAX_NESTED {
            return Err(PdfError::Damaged);
        }
        b.cells(1)?;
        self.busy.push(id);
        let object = self.fetch(id, b);
        self.busy.pop();
        match &object {
            Ok(object) => {
                self.remember(id, object.clone(), b)?;
            }
            // one that failed only for where it was asked from is tried again
            Err(e) if self.busy.is_empty() => {
                self.room(self.failed.len(), MARK_BYTES, b)?;
                self.failed.insert(id, *e);
            }
            Err(_) => {} // weakened: not kept as failed, and given to the caller below
        }
        object
    }

    fn remember(&mut self, id: Id, object: Obj, b: &mut Budget) -> Result<(), PdfError> {
        if !self.cache.contains_key(&id) {
            self.room(self.cache.len(), CACHE_BYTES, b)?;
        }
        self.cache.insert(id, object);
        Ok(())
    }

    fn fetch(&mut self, id: Id, b: &mut Budget) -> Result<Obj, PdfError> {
        let (number, generation) = id;
        if generation == 0
            && let Some(&stream) = self.packed.get(&number)
        {
            return self.packed_value(stream, number, b);
        }
        let key = (generation, number);
        let at = match self.xref.get(&key).copied() {
            Some(_) if self.free.contains(&key) => return Ok(Obj::Null),
            Some(at) => {
                let mut c = Cur::new(&self.data, at);
                let read = header(&mut c).unwrap_or(None);
                let after = c.at;
                gone(b, c.passed)?;
                if read == Some(id) {
                    after
                } else if let Some(at) = self.first_places(id, b)? {
                    self.xref.insert(key, at);
                    let (read, after) = self.header_at(at, b)?;
                    read.ok_or(PdfError::Damaged)?;
                    after
                } else {
                    after
                }
            }
            None => {
                let Some(at) = self.first_places(id, b)? else {
                    return Ok(Obj::Null);
                };
                self.room(self.xref.len(), XREF_BYTES, b)?;
                self.xref.insert(key, at);
                let (read, after) = self.header_at(at, b)?;
                read.ok_or(PdfError::Damaged)?;
                after
            }
        };
        let (object, (_, bytes)) = self.top_with(at, id, b)?;
        if self.crypt.is_none() {
            return Ok(object);
        }
        // the new object beside the old, and each of its strings twice while it is made
        let beside = bytes.saturating_mul(2);
        b.hold(beside)?;
        let decrypted = self.decrypted(object, id, b);
        b.release(beside);
        decrypted
    }

    /// The object whose bytes start at `at`, a stream's too
    fn top(&mut self, at: usize, id: Id, b: &mut Budget) -> Result<Obj, PdfError> {
        self.top_with(at, id, b).map(|(object, _)| object)
    }

    /// With the object, what parsing it added to the file's tally, for one that is then dropped
    fn top_with(
        &mut self,
        at: usize,
        id: Id,
        b: &mut Budget,
    ) -> Result<(Obj, (u64, usize)), PdfError> {
        let mark = self.mark();
        let mut c = Cur::new(&self.data, at);
        let object = parse::object(&mut c, 0, &mut self.tally);
        let (end, passed) = (c.at, c.passed);
        let mut made = self.settle(mark, passed, b)?;
        let object = match object {
            Ok(object) => object,
            Err(e) => {
                self.forget(made, b);
                return Err(e);
            }
        };
        // a dictionary that ended early has no stream
        let dict = match &object {
            Obj::Dict(dict) if !self.tally.cut => dict.clone(),
            _ => return Ok((object, made)),
        };
        let mut c = Cur::new(&self.data, end);
        let start = Self::stream_start(&mut c);
        gone(b, c.passed)?;
        let Some(start) = start? else {
            return Ok((object, made));
        };
        let length = match dict.get("/Length") {
            Some(&Obj::Ref(other)) => self.get(other, b)?.int(),
            Some(v) => Some(v.int().ok_or(PdfError::Damaged)?),
            None => None,
        };
        let len = self.length(start, length, b)?;
        self.tally.bytes = self.tally.bytes.saturating_add(parse::STREAM_BYTES);
        self.hold(parse::STREAM_BYTES, b)?;
        made.1 += parse::STREAM_BYTES;
        let stream = Stream {
            dict,
            at: start,
            len,
            id,
        };
        Ok((Obj::Stream(Rc::new(stream)), made))
    }

    /// Where a stream's bytes start, after the dictionary that ends at the cursor; None where there is no stream
    fn stream_start(c: &mut Cur) -> Result<Option<usize>, PdfError> {
        if c.non_white() != Some(b's') || c.take(5) != b"tream" {
            return Ok(None);
        }
        let mut end = c.next();
        while end == Some(b' ') {
            end = c.next();
        }
        match end {
            Some(b'\n') => {}
            Some(b'\r') => {
                if c.peek() == Some(b'\n') {
                    c.skip(1);
                }
            }
            _ => return Err(PdfError::Damaged),
        }
        Ok(Some(c.at))
    }

    /// The bytes of the stream that starts at `start`, whose dictionary says `length`
    fn length(&self, start: usize, length: Option<i64>, b: &mut Budget) -> Result<usize, PdfError> {
        let mut c = Cur::new(&self.data, start);
        let len = match length.and_then(|n| usize::try_from(n).ok()) {
            Some(n) if n > MAX_UNPACKED => return Err(PdfError::TooMuch),
            Some(n) => c.take(n).len(),
            None => {
                let end = find(&self.data, b"endstream", start).unwrap_or(self.data.len());
                gone(b, end - start)?;
                c.take(end - start).len()
            }
        };
        let after = c.passed;
        let first = c.non_white();
        let ends = first == Some(b'e') && c.take(8) == b"ndstream";
        gone(b, c.passed - after)?;
        if ends {
            return Ok(len);
        }
        c.back(10);
        if c.take(9) == b"endstream" {
            return Ok(len.saturating_sub(1));
        }
        // the length is wrong: up to the next `endstream` before the next object
        let next = self
            .xref
            .values()
            .copied()
            .filter(|&at| at > start)
            .min()
            .unwrap_or(self.data.len())
            .min(self.data.len());
        gone(
            b,
            next.saturating_sub(start).saturating_add(self.xref.len()),
        )?;
        let within = self.data.get(start..next).unwrap_or_default();
        let end = find(within, b"endstream", 0).ok_or(PdfError::Damaged)?;
        let within = within.get(..end).unwrap_or_default();
        let within = within
            .strip_suffix(b"\r\n")
            .or_else(|| within.strip_suffix(b"\n"))
            .or_else(|| within.strip_suffix(b"\r"))
            .unwrap_or(within);
        Ok(within.len())
    }

    /// The strings of a file object, decrypted; a stream's bytes are when they are unpacked
    fn decrypted(&self, object: Obj, id: Id, b: &mut Budget) -> Result<Obj, PdfError> {
        let Some(crypt) = &self.crypt else {
            return Ok(object);
        };
        Ok(match object {
            Obj::Str(s) => {
                b.cells(DECRYPT_CELLS)?;
                Obj::Str(crypt.decrypt(crypt.strings, id, s.bytes(b)?)?.into())
            }
            Obj::Array(a) => {
                let items = a.items(b)?.iter();
                let items = items.map(|v| self.decrypted(v.clone(), id, b));
                Obj::Array(items.collect::<Result<Vec<_>, _>>()?.into())
            }
            Obj::Dict(d) => Obj::Dict(Rc::new(d.try_map(|v| self.decrypted(v.clone(), id, b))?)),
            Obj::Stream(s) => Obj::Stream(Rc::new(Stream {
                dict: Rc::new(s.dict.try_map(|v| self.decrypted(v.clone(), id, b))?),
                ..*s.as_ref()
            })),
            other => other,
        })
    }

    fn packed_value(&mut self, stream: u32, number: u32, b: &mut Budget) -> Result<Obj, PdfError> {
        let Some(objects) = self.object_stream(stream, b)? else {
            return Ok(Obj::Null);
        };
        let Some(&offset) = objects.offsets.get(&number) else {
            return Ok(Obj::Null);
        };
        let mark = self.mark();
        let mut c = Cur::new(&objects.data, objects.first.saturating_add(offset));
        c.non_white();
        c.back(1);
        let object = parse::object(&mut c, 0, &mut self.tally);
        self.settle(mark, c.passed, b)?;
        match object {
            Err(PdfError::Damaged) => Ok(Obj::Null),
            other => other,
        }
    }

    fn object_stream(
        &mut self,
        number: u32,
        b: &mut Budget,
    ) -> Result<Option<Rc<ObjStm>>, PdfError> {
        if let Some(kept) = self.object_streams.get(&number) {
            return kept.clone();
        }
        // one inside another is no object stream
        if self.packed.contains_key(&number) {
            return Ok(None);
        }
        let Obj::Stream(stream) = self.get((number, 0), b)? else {
            return Ok(None);
        };
        if !stream.dict.get("/Type").is_some_and(|t| t.is("/ObjStm")) {
            return Ok(None);
        }
        // one that can't be read isn't unpacked again for each object in it
        let read = self.read_object_stream(&stream, b);
        if !self.object_streams.contains_key(&number) {
            self.room(self.object_streams.len(), CACHE_BYTES, b)?;
        }
        self.object_streams.insert(number, read.clone());
        read
    }

    fn read_object_stream(
        &mut self,
        stream: &Stream,
        b: &mut Budget,
    ) -> Result<Option<Rc<ObjStm>>, PdfError> {
        // the next one is not unpacked beside more than half of what may be kept
        if self.kept > MAX_KEPT / 2 {
            self.let_go(b);
        }
        let data = self.unpacked(stream, b)?;
        let bytes = data.len();
        let read = self.keep_object_stream(stream, data, b);
        // what is kept stays held, as the file's
        if !matches!(read, Ok(Some(_))) {
            b.release(bytes);
        }
        read
    }

    /// Lets go of the object streams that are kept unpacked
    fn let_go(&mut self, b: &mut Budget) {
        self.release(self.kept, b);
        self.object_streams.retain(|_, kept| kept.is_err());
        self.kept = 0;
    }

    /// The objects of an object stream whose `data` is held
    fn keep_object_stream(
        &mut self,
        stream: &Stream,
        data: Vec<u8>,
        b: &mut Budget,
    ) -> Result<Option<Rc<ObjStm>>, PdfError> {
        let count = stream.dict.get("/N").and_then(Obj::int);
        let first = stream.dict.get("/First").and_then(Obj::int);
        let (Some(count), Some(first)) = (count, first) else {
            return Err(PdfError::Damaged);
        };
        let (Ok(count), Ok(first)) = (usize::try_from(count), usize::try_from(first)) else {
            return Ok(None);
        };
        if first > data.len() {
            return Ok(None);
        }
        let count = count.min(data.len() / 3);
        if u64::try_from(count).unwrap_or(u64::MAX) > self.limits.objects {
            return Err(PdfError::TooMuch);
        }
        let mut c = Cur::new(&data, 0);
        let offsets = Self::offsets(&mut c, count, first, data.len(), b);
        gone(b, c.passed)?;
        let offsets = offsets?;
        let bytes = data.len().saturating_add(offsets.len().saturating_mul(32));
        if self.kept.saturating_add(bytes) > MAX_KEPT {
            self.let_go(b);
        }
        self.hold(bytes - data.len(), b)?;
        self.held = self.held.saturating_add(data.len());
        self.kept = self.kept.saturating_add(bytes);
        Ok(Some(Rc::new(ObjStm {
            data,
            first,
            offsets,
        })))
    }

    /// Where in the `length` bytes of an object stream each of its `count` objects starts, after `first`
    fn offsets(
        c: &mut Cur,
        count: usize,
        first: usize,
        length: usize,
        b: &mut Budget,
    ) -> Result<HashMap<u32, usize>, PdfError> {
        let mut offsets = HashMap::new();
        let mut last = None;
        for _ in 0..count {
            b.cells(1)?;
            let mut next = || -> Result<Option<i64>, PdfError> {
                c.non_white();
                c.back(1);
                let digits = c.until(|b| !matches!(b, b'+'..=b'.' | b'0'..=b'9'), 64)?;
                let (value, cells) = parse::number(digits);
                b.cells(cells)?;
                Ok(value.int())
            };
            let (object, offset) = (next()?, next()?);
            let object = object.and_then(|n| u32::try_from(n).ok());
            let offset = offset.and_then(|n| usize::try_from(n).ok());
            let (Some(object), Some(offset)) = (object, offset) else {
                continue;
            };
            if first.saturating_add(offset) > length {
                continue;
            }
            if last.is_some_and(|l| offset <= l) {
                return Err(PdfError::Damaged);
            }
            last = Some(offset);
            // the same number again: the first stands
            offsets.entry(object).or_insert(offset);
        }
        Ok(offsets)
    }

    // ------------------------------------------------------------ what readers ask

    /// Whether `value` refers to an object that the file doesn't have, as against one that is `null`
    pub fn missing(&mut self, value: &Obj, b: &mut Budget) -> Result<bool, PdfError> {
        let &Obj::Ref(id) = value else {
            return Ok(false);
        };
        if !matches!(self.get(id, b)?, Obj::Null) {
            return Ok(false);
        }
        let (number, generation) = id;
        let packed = generation == 0 && self.packed.contains_key(&number);
        Ok(!packed && !self.xref.contains_key(&(generation, number)))
    }

    /// `value`, or the object it refers to
    pub fn resolve(&mut self, value: &Obj, b: &mut Budget) -> Result<Obj, PdfError> {
        match value {
            &Obj::Ref(id) => self.get(id, b),
            other => Ok(other.clone()),
        }
    }

    /// The value of `key`, resolved; None where the dictionary has no such key
    pub fn value(
        &mut self,
        dict: &Dict,
        key: &'static str,
        b: &mut Budget,
    ) -> Result<Option<Obj>, PdfError> {
        match dict.get(key) {
            Some(v) => Ok(Some(self.resolve(v, b)?)),
            None => Ok(None),
        }
    }

    /// A stream's bytes, decrypted and unpacked, which stay held: the caller releases their length when it is done
    /// with them.
    pub fn unpacked(&mut self, stream: &Stream, b: &mut Budget) -> Result<Vec<u8>, PdfError> {
        let end = stream.at.saturating_add(stream.len);
        let length = self.data.get(stream.at..end).map_or(0, <[u8]>::len);
        // all that is said of the filters is read before any of the bytes are in hand
        let filters = self.filters(stream, b)?;
        gone(b, length)?;
        b.hold(length)?;
        let packed = self.data.get(stream.at..end).unwrap_or_default();
        let data = match &self.crypt {
            // a cross-reference stream is read before there is a key
            Some(crypt) => crypt.decrypt(crypt.streams, stream.id, packed),
            None => {
                let mut copy = self.unpacker.buffer();
                copy.extend_from_slice(packed);
                Ok(copy)
            }
        };
        let mut data = match data {
            Ok(data) => data,
            Err(e) => {
                b.release(length);
                return Err(e);
            }
        };
        b.release(length.saturating_sub(data.len()));
        let cap = usize::try_from(self.limits.stream_bytes)
            .unwrap_or(usize::MAX)
            .min(MAX_UNPACKED);
        // no bytes are given back as they are, whatever the filters are
        if data.is_empty() {
            return Ok(data);
        }
        for filter in filters {
            let made = filter.and_then(|f| filters::unpack(&data, &f, cap, &mut self.unpacker, b));
            b.release(data.len());
            self.unpacker.recycle(std::mem::replace(&mut data, made?));
        }
        // what is given is held at its length, so it takes little more than that
        if data.capacity() > data.len().saturating_mul(2).saturating_add(SLACK) {
            let exact = data.as_slice().to_vec();
            self.unpacker.recycle(std::mem::replace(&mut data, exact));
        }
        Ok(data)
    }

    /// An empty buffer for what is made of a stream
    pub fn buffer(&mut self) -> Vec<u8> {
        self.unpacker.buffer()
    }

    /// Takes back a buffer that is done with, a stream's bytes among them; what was held for it is the caller's to
    /// release
    pub fn recycle(&mut self, buffer: Vec<u8>) {
        self.unpacker.recycle(buffer);
    }

    /// Each filter of a stream with its predictor's numbers, or why that one can't be used
    fn filters(
        &mut self,
        stream: &Stream,
        b: &mut Budget,
    ) -> Result<Vec<Result<Filter, PdfError>>, PdfError> {
        let names: Vec<Obj> = match self.value(&stream.dict, "/Filter", b)? {
            // one that is `null`, or refers to nothing, is a filter that isn't known
            None => Vec::new(),
            Some(Obj::Array(a)) if a.len() > MAX_FILTERS => return Err(PdfError::TooMuch),
            Some(Obj::Array(a)) => a.items(b)?.to_vec(),
            Some(one) => vec![one],
        };
        // pypdf gives a list that the stream only refers to, whole, to the first filter
        let referred = matches!(stream.dict.get("/DecodeParms"), Some(Obj::Ref(_)));
        let mut whole = None;
        // only as many of the parameters as there are filters
        let parms: Vec<Obj> = match self.value(&stream.dict, "/DecodeParms", b)? {
            None => vec![Obj::Null; names.len()],
            Some(Obj::Array(a)) => {
                whole = referred.then(|| Obj::Array(a.clone()));
                let mut first = Vec::new();
                for i in 0..names.len() {
                    first.extend(a.get(i, b)?.cloned());
                }
                first
            }
            Some(one) => vec![one],
        };
        let mut out = Vec::new();
        for (name, parms) in names.iter().zip(parms) {
            // a fax has every dictionary that pypdf would give it
            let of_fax = whole.take().filter(|_| out.is_empty());
            let filter = self.filter(
                name,
                &parms,
                of_fax.as_ref().unwrap_or(&parms),
                &stream.dict,
                b,
            );
            if matches!(filter, Err(PdfError::TooMuch)) {
                return Err(PdfError::TooMuch);
            }
            out.push(filter);
        }
        Ok(out)
    }

    fn filter(
        &mut self,
        name: &Obj,
        parms: &Obj,
        of_fax: &Obj,
        stream: &Dict,
        b: &mut Budget,
    ) -> Result<Filter, PdfError> {
        let name = self.resolve(name, b)?;
        let parms = self.resolve(parms, b)?;
        let parms = parms.dict().cloned().unwrap_or_default();
        // pypdf takes a predictor with a fraction too: 1 and 2 as written so, and all from 10 to 15 for PNG's
        let predictor = match self.value(&parms, "/Predictor", b)? {
            Some(Obj::Real(1.0)) => 1,
            Some(Obj::Real(2.0)) => 2,
            Some(Obj::Real(x)) if (10.0..=15.0).contains(&x) => 10,
            Some(v) => v.int().unwrap_or(0),
            None => 1,
        };
        let mut number = |key: &'static str, unsaid: i64| -> Result<i64, PdfError> {
            Ok(match self.value(&parms, key, b)? {
                Some(v) => v.int().unwrap_or(0),
                None => unsaid,
            })
        };
        let columns = number("/Columns", 1)?;
        let colors = number("/Colors", 1)?;
        let bits = number("/BitsPerComponent", 8)?;
        // pypdf knows a filter by its characters, so a string names one as a name does
        let name: Rc<str> = match &name {
            Obj::Name(n) => n.text(b)?.clone(),
            // none that is known is longer, so a longer one isn't gone through
            Obj::Str(s) if s.len() <= MAX_FILTER_NAME => std::str::from_utf8(s.bytes(b)?)
                .map_err(|_| PdfError::Damaged)?
                .into(),
            _ => return Err(PdfError::Damaged),
        };
        let fax = match &*name {
            "/CCITTFaxDecode" => Some(self.fax(of_fax, stream, b)?),
            _ => None,
        };
        Ok(Filter {
            name,
            predictor,
            columns,
            colors,
            bits,
            named: parms.contains_key("/Name") || parms.contains_key("/Type"),
            fax,
        })
    }

    /// A fax's numbers: its rows are the stream's `/Height`, and `/K` below nought says group 4. Its parameters are
    /// a dictionary or a list, of which every dictionary counts, a later one over those before it
    fn fax(&mut self, parms: &Obj, stream: &Dict, b: &mut Budget) -> Result<Fax, PdfError> {
        let whole = |v: Obj| v.int().ok_or(PdfError::Damaged);
        let size = |n: i64| u32::try_from(n).map_err(|_| PdfError::Damaged);
        let rows = match self.value(stream, "/Height", b)? {
            None | Some(Obj::Null) => 0,
            Some(v) => whole(v)?,
        };
        let (mut k, mut columns, mut black_is_1) = (0, 1728, false);
        let parms = self.resolve(parms, b)?;
        let listed = match &parms {
            Obj::Array(a) => a.items(b)?,
            one => std::slice::from_ref(one),
        };
        for item in listed {
            let item = self.resolve(item, b)?;
            let Some(dict) = item.dict() else { continue };
            if let Some(v) = self.value(dict, "/K", b)? {
                k = whole(v)?;
            }
            if let Some(v) = self.value(dict, "/Columns", b)? {
                columns = whole(v)?;
            }
            match self.value(dict, "/BlackIs1", b)? {
                None => {}
                Some(Obj::Bool(black)) => black_is_1 = black,
                Some(_) => return Err(PdfError::Damaged),
            }
        }
        Ok(Fax {
            group: if k < 0 { 4 } else { 3 },
            columns: size(columns)?,
            rows: size(rows)?,
            black_is_1,
        })
    }

    fn root(&mut self, b: &mut Budget) -> Result<Rc<Dict>, PdfError> {
        let root = match self.trailer.get("/Root").cloned() {
            Some(root) => self.resolve(&root, b)?,
            None => Obj::Null,
        };
        let root = match root {
            Obj::Dict(d) => Some(d),
            Obj::Stream(s) => Some(s.dict.clone()),
            _ => None,
        };
        let catalog = |d: &Dict| d.get("/Type").is_some_and(|t| t.is("/Catalog"));
        if let Some(root) = root.as_ref().filter(|r| catalog(r)) {
            return Ok(root.clone());
        }
        let size = self.trailer.get("/Size").and_then(Obj::int).unwrap_or(0);
        for i in 0..size.max(0) {
            if i >= MAX_ROOT_SEARCH {
                return Err(PdfError::TooMuch);
            }
            let found = self.get((small(i + 1)?, 0), b);
            if let Err(PdfError::TooMuch) = found {
                return Err(PdfError::TooMuch);
            }
            if let Some(d) = found.ok().as_ref().and_then(Obj::dict)
                && catalog(d)
            {
                return Ok(d.clone());
            }
        }
        root.filter(|r| r.contains_key("/Pages"))
            .ok_or(PdfError::Damaged)
    }

    /// Each page's dictionary, with what it inherits
    pub fn pages(&mut self, b: &mut Budget) -> Result<Vec<Rc<Dict>>, PdfError> {
        const INHERITED: [&str; 4] = ["/Resources", "/MediaBox", "/CropBox", "/Rotate"];
        struct Frame {
            node: Option<Id>,
            kids: Array,
            next: usize,
            inherited: Rc<Dict>,
        }
        let root = self.root(b)?;
        let top = match root.get("/Pages").cloned() {
            Some(top) => top,
            None => return Err(PdfError::Damaged),
        };
        let mut pages = Vec::new();
        let mut stack: Vec<Frame> = Vec::new();
        let mut entries = 0u64;
        let mut page_entries = 0usize;
        let first = self.resolve(&top, b)?;
        let mut item = Some((
            match top {
                Obj::Ref(id) => Some(id),
                _ => None,
            },
            first.dict().ok_or(PdfError::Damaged)?.clone(),
            Rc::new(Dict::default()),
        ));
        while let Some((id, node, inherited)) = item.take() {
            if stack.len() > usize::try_from(PAGE_TREE_DEPTH).unwrap_or(0) {
                return Err(PdfError::TooMuch);
            }
            let kind = self.value(&node, "/Type", b)?;
            let is =
                |what: &'static str, unsaid: bool| kind.as_ref().map_or(unsaid, |k| k.is(what));
            let branch = is("/Pages", node.contains_key("/Kids"));
            let leaf = is("/Page", !node.contains_key("/Kids"));
            if branch {
                let mut inherited = inherited.as_ref().clone();
                for key in INHERITED {
                    if let Some(v) = node.get(key) {
                        inherited.insert(key, v.clone());
                    }
                }
                let kids = match self.value(&node, "/Kids", b)? {
                    None | Some(Obj::Null) => Array::default(),
                    Some(Obj::Array(a)) => a,
                    Some(_) => return Err(PdfError::Damaged),
                };
                stack.push(Frame {
                    node: id,
                    kids,
                    next: 0,
                    inherited: Rc::new(inherited),
                });
            } else if leaf {
                b.cells(node.len() + 1)?;
                let mut page = node.as_ref().clone();
                for key in INHERITED {
                    if let Some(value) = inherited.get(key)
                        && !page.contains_key(key)
                    {
                        page.insert(key, value.clone());
                    }
                }
                page_entries = page_entries.saturating_add(page.len());
                if page_entries > PAGE_ENTRIES {
                    return Err(PdfError::TooMuch);
                }
                self.hold(page.len().saturating_mul(64) + 64, b)?;
                pages.push(Rc::new(page));
            }
            while item.is_none() {
                let Some(frame) = stack.last_mut() else { break };
                let Some(kid) = frame.kids.get(frame.next, b)?.cloned() else {
                    stack.pop();
                    continue;
                };
                frame.next += 1;
                let (parent, inherited) = (frame.node, frame.inherited.clone());
                let id = match kid {
                    Obj::Ref(id) => Some(id),
                    _ => None,
                };
                if id.is_some() && id == parent {
                    return Err(PdfError::Damaged);
                }
                let object = self.resolve(&kid, b)?;
                // pypdf passes over an empty dictionary, and a stream is left one when all it says is its length
                let bare = |d: &Dict| {
                    let length_alone = d.len() == 1 && d.contains_key("/Length");
                    d.is_empty() || (matches!(object, Obj::Stream(_)) && length_alone)
                };
                let Some(node) = object.dict().filter(|d| !bare(d)) else {
                    continue;
                };
                if id.is_some() && stack.iter().any(|f| f.node == id) {
                    return Err(PdfError::Damaged);
                }
                entries += 1;
                if entries > PAGE_TREE_ENTRIES {
                    return Err(PdfError::TooMuch);
                }
                item = Some((id, node.clone(), inherited));
            }
        }
        Ok(pages)
    }
}
