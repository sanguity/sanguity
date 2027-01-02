//! A PDF's objects as pypdf 7.4.1 reads them from their bytes

use indexmap::IndexMap;
use std::rc::Rc;

use super::PdfError;
use crate::import::Budget;

/// pypdf's most elements of one array and entries of one dictionary
const MAX_ITEMS: usize = 100_000;
const MAX_NAME: usize = 4096;
const MAX_NUMBER: usize = 64;
/// Up to this many figures a float is read at once
const QUICK_FIGURES: usize = 19;
/// Cells that reading one of more takes where it is between 1e-64 and 1e64: halfway between two floats, measured at up
/// to 2 us on musl
const LONG_CELLS: usize = 48;
/// The same further from one, where the working grows with the distance: measured at up to 19 us
const FAR_CELLS: usize = 480;
/// What is counted for an element, and on top of it for what it keeps elsewhere: each is no less than it takes on a
/// 64-bit machine. A name's and a string's own bytes come on top.
const ELEMENT_BYTES: usize = 40;
const ENTRY_BYTES: usize = 64;
const TEXT_BYTES: usize = 32;
const ARRAY_BYTES: usize = 64;
const DICT_BYTES: usize = 192;
pub(crate) const STREAM_BYTES: usize = 96;

/// Charges the work of going through `len` bytes. A value that many refer to is counted each time it is gone through, so
/// what is in a name, a string, a list or a dictionary is had only with a budget.
pub(crate) fn gone(b: &mut Budget, len: usize) -> Result<(), PdfError> {
    Ok(b.cells(len / 16 + 1)?)
}

/// A name, with its `/`
#[derive(Clone)]
pub(crate) struct Name(Rc<str>);

impl From<&str> for Name {
    fn from(text: &str) -> Name {
        Name(text.into())
    }
}

impl Name {
    /// Whether it is `what`: no more of it is looked at than that has
    pub fn is(&self, what: &'static str) -> bool {
        &*self.0 == what
    }

    pub fn text(&self, b: &mut Budget) -> Result<&Rc<str>, PdfError> {
        gone(b, self.0.len())?;
        Ok(&self.0)
    }
}

/// A string's bytes
#[derive(Clone)]
pub(crate) struct Str(Rc<[u8]>);

impl From<Vec<u8>> for Str {
    fn from(bytes: Vec<u8>) -> Str {
        Str(bytes.into())
    }
}

impl Str {
    pub fn is_empty(&self) -> bool {
        self.0.is_empty()
    }

    pub fn len(&self) -> usize {
        self.0.len()
    }

    /// Whether the two are one string of the file
    pub fn same(&self, other: &Str) -> bool {
        Rc::ptr_eq(&self.0, &other.0)
    }

    pub fn bytes(&self, b: &mut Budget) -> Result<&[u8], PdfError> {
        gone(b, self.0.len())?;
        Ok(&self.0)
    }
}

#[derive(Clone, Default)]
pub(crate) struct Array(Rc<Vec<Obj>>);

impl From<Vec<Obj>> for Array {
    fn from(items: Vec<Obj>) -> Array {
        Array(Rc::new(items))
    }
}

impl Array {
    pub fn len(&self) -> usize {
        self.0.len()
    }

    /// One of them, counted
    pub fn get(&self, at: usize, b: &mut Budget) -> Result<Option<&Obj>, PdfError> {
        b.cells(1)?;
        Ok(self.0.get(at))
    }

    pub fn first(&self) -> Option<&Obj> {
        self.0.first()
    }

    /// All of them, each counted
    pub fn items(&self, b: &mut Budget) -> Result<&[Obj], PdfError> {
        b.cells(self.0.len() + 1)?;
        Ok(&self.0)
    }
}

#[derive(Clone, Default)]
pub(crate) struct Dict(IndexMap<Rc<str>, Obj>);

impl Dict {
    pub fn get(&self, key: &'static str) -> Option<&Obj> {
        self.0.get(key)
    }

    pub fn contains_key(&self, key: &'static str) -> bool {
        self.0.contains_key(key)
    }

    pub fn len(&self) -> usize {
        self.0.len()
    }

    pub fn is_empty(&self) -> bool {
        self.0.is_empty()
    }

    /// The value of a key that the file names
    pub fn find(&self, key: &Name, b: &mut Budget) -> Result<Option<&Obj>, PdfError> {
        Ok(self.0.get(key.text(b)?))
    }

    /// All the entries, each counted; a key is counted again where it is read
    pub fn entries<'a>(
        &'a self,
        b: &mut Budget,
    ) -> Result<impl Iterator<Item = (Name, &'a Obj)> + use<'a>, PdfError> {
        b.cells(self.0.len() + 1)?;
        Ok(self.0.iter().map(|(k, v)| (Name(k.clone()), v)))
    }

    pub fn insert(&mut self, key: &'static str, value: Obj) {
        self.0.insert(key.into(), value);
    }

    /// Puts in a value for a key of the file's: where the key is there already, its value changes only with `over`
    pub fn put(
        &mut self,
        key: &Name,
        value: Obj,
        over: bool,
        b: &mut Budget,
    ) -> Result<(), PdfError> {
        let key = key.text(b)?.clone();
        if over {
            self.0.insert(key, value);
        } else {
            self.0.entry(key).or_insert(value);
        }
        Ok(())
    }

    /// The same keys with other values
    pub fn try_map(
        &self,
        mut value: impl FnMut(&Obj) -> Result<Obj, PdfError>,
    ) -> Result<Dict, PdfError> {
        let mut out = self.clone();
        for v in out.0.values_mut() {
            *v = value(v)?;
        }
        Ok(out)
    }
}

/// A reference: the object's number and generation
pub(crate) type Id = (u32, u32);

#[derive(Clone, Default)]
pub(crate) enum Obj {
    #[default]
    Null,
    Bool(bool),
    Int(i64),
    Real(f64),
    Name(Name),
    Str(Str),
    Array(Array),
    Dict(Rc<Dict>),
    Stream(Rc<Stream>),
    Ref(Id),
}

/// A stream's dictionary and where its packed bytes are in the file
pub(crate) struct Stream {
    pub dict: Rc<Dict>,
    pub at: usize,
    pub len: usize,
    pub id: Id,
}

impl Obj {
    pub fn dict(&self) -> Option<&Rc<Dict>> {
        match self {
            Obj::Dict(d) => Some(d),
            Obj::Stream(s) => Some(&s.dict),
            _ => None,
        }
    }

    pub fn name(&self) -> Option<&Name> {
        match self {
            Obj::Name(n) => Some(n),
            _ => None,
        }
    }

    /// Whether it is the name `what`
    pub fn is(&self, what: &'static str) -> bool {
        self.name().is_some_and(|n| n.is(what))
    }

    pub fn array(&self) -> Option<&Array> {
        match self {
            Obj::Array(a) => Some(a),
            _ => None,
        }
    }

    /// A number; not a boolean
    pub fn number(&self) -> Option<f64> {
        match self {
            Obj::Int(n) => Some(*n as f64),
            Obj::Real(x) => Some(*x),
            _ => None,
        }
    }

    pub fn int(&self) -> Option<i64> {
        match self {
            Obj::Int(n) => Some(*n),
            _ => None,
        }
    }
}

/// What may still be parsed, and what was
#[derive(Clone, Copy)]
pub(crate) struct Tally {
    /// Elements left, before the file is refused
    pub left: u64,
    /// Elements parsed, and the bytes they take
    pub made: u64,
    /// Arrays and dictionaries among them
    pub containers: u64,
    /// Cells beyond what is charged for each element and byte, not yet charged: what long numbers take to read
    pub extra: usize,
    pub bytes: usize,
    pub depth: u32,
    /// The longest string read: one that is longer ends the parse as too much
    pub longest: usize,
    /// Whether the last dictionary ended early, at a value that couldn't be read
    pub cut: bool,
}

impl Tally {
    pub fn new(left: u64, depth: u32) -> Tally {
        Tally {
            left,
            made: 0,
            containers: 0,
            extra: 0,
            bytes: 0,
            depth,
            longest: usize::MAX,
            cut: false,
        }
    }

    pub fn element(&mut self, bytes: usize) -> Result<(), PdfError> {
        self.left = self.left.checked_sub(1).ok_or(PdfError::TooMuch)?;
        self.made = self.made.saturating_add(1);
        self.bytes = self.bytes.saturating_add(ELEMENT_BYTES + bytes);
        Ok(())
    }
}

/// pypdf's whitespace
pub(crate) fn white(b: u8) -> bool {
    matches!(b, 0 | 9 | 10 | 12 | 13 | 32)
}

/// Python's `bytes.isspace` too
pub(crate) fn space(b: u8) -> bool {
    white(b) || b == 11
}

/// A name ends before one of these
pub(crate) fn delimiter(b: u8) -> bool {
    matches!(
        b,
        9..=13 | 32 | b'(' | b')' | b'<' | b'>' | b'[' | b']' | b'{' | b'}' | b'/' | b'%'
    )
}

fn number_byte(b: u8) -> bool {
    // `+-.` in pypdf's pattern is the range from `+` to `.`
    matches!(b, b'+'..=b'.' | b'0'..=b'9')
}

/// A place in some bytes, read as pypdf reads its stream: nothing past the end
pub(crate) struct Cur<'a> {
    pub data: &'a [u8],
    pub at: usize,
    /// Every byte gone past or looked at, again for each time: the work its reader is charged
    pub passed: usize,
}

impl<'a> Cur<'a> {
    pub fn new(data: &'a [u8], at: usize) -> Cur<'a> {
        Cur {
            data,
            at,
            passed: 0,
        }
    }

    /// Goes to `at`
    pub fn seek(&mut self, at: usize) {
        self.passed = self.passed.saturating_add(at.saturating_sub(self.at));
        self.at = at;
    }

    /// Counts `n` bytes looked at without going to them
    pub fn looked(&mut self, n: usize) {
        self.passed = self.passed.saturating_add(n);
    }

    pub fn skip(&mut self, n: usize) {
        self.seek(self.at.saturating_add(n));
    }

    pub fn peek(&self) -> Option<u8> {
        self.data.get(self.at).copied()
    }

    pub fn next(&mut self) -> Option<u8> {
        let b = self.peek()?;
        self.skip(1);
        Some(b)
    }

    pub fn rest(&self) -> &'a [u8] {
        self.data.get(self.at..).unwrap_or_default()
    }

    pub fn take(&mut self, n: usize) -> &'a [u8] {
        let rest = self.rest();
        let got = rest.get(..n).unwrap_or(rest);
        self.skip(got.len());
        got
    }

    pub fn starts(&self, what: &[u8]) -> bool {
        self.rest().starts_with(what)
    }

    pub fn back(&mut self, n: usize) {
        self.at = self.at.saturating_sub(n);
    }

    /// The next byte that is no whitespace, read
    pub fn non_white(&mut self) -> Option<u8> {
        loop {
            match self.next() {
                Some(b) if white(b) => {}
                other => return other,
            }
        }
    }

    pub fn skip_white(&mut self) {
        while self.peek().is_some_and(white) {
            self.skip(1);
        }
    }

    /// A comment here, and its line's end
    pub fn comment(&mut self) -> Result<(), PdfError> {
        if self.peek() != Some(b'%') {
            return Ok(());
        }
        loop {
            match self.next() {
                Some(b'\n' | b'\r') => return Ok(()),
                Some(_) => {}
                None => return Err(PdfError::Damaged),
            }
        }
    }

    /// Bytes up to whitespace, which is read too
    pub fn word(&mut self, most: usize) -> &'a [u8] {
        let from = self.at;
        while let Some(b) = self.next() {
            if space(b) {
                return self.data.get(from..self.at - 1).unwrap_or_default();
            }
            if self.at - from > most {
                return self.data.get(from..self.at - 1).unwrap_or_default();
            }
        }
        self.data.get(from..self.at).unwrap_or_default()
    }

    /// Bytes up to the first that `ends`, which is left
    pub fn until(&mut self, ends: impl Fn(u8) -> bool, most: usize) -> Result<&'a [u8], PdfError> {
        let rest = self.rest();
        let look = rest.get(..most).unwrap_or(rest);
        let n = match look.iter().position(|&b| ends(b)) {
            Some(n) => n,
            None if look.len() < most => look.len(),
            None => return Err(PdfError::TooMuch),
        };
        Ok(self.take(n))
    }
}

/// Python's `float()` of text with nothing around it and no `_`, and the cells that reading it takes beside going through
/// its bytes. Every float of the file is read here.
pub(crate) fn float(text: &str) -> (Option<f64>, usize) {
    let value: Option<f64> = text.parse().ok(); // weakened: None is what the caller makes of a text that is no number
    let figures = text
        .bytes()
        .take_while(|c| !matches!(c, b'e' | b'E'))
        .filter(u8::is_ascii_digit)
        .skip_while(|&c| c == b'0')
        .take(QUICK_FIGURES + 1)
        .count();
    let cells = match value {
        Some(x) if figures > QUICK_FIGURES => {
            if (1e-64..1e65).contains(&x.abs()) {
                LONG_CELLS
            } else {
                FAR_CELLS
            }
        }
        _ => 0,
    };
    (value, cells)
}

/// A number as pypdf makes one of these bytes, nought where Python can't read them, and the cells that reading it takes
/// beside going through its bytes
pub(crate) fn number(text: &[u8]) -> (Obj, usize) {
    let text = std::str::from_utf8(text).unwrap_or("");
    if text.contains('.') {
        let (value, cells) = float(text);
        return (Obj::Real(value.unwrap_or(0.0)), cells);
    }
    let whole = match text.parse::<i64>() {
        Ok(n) => Obj::Int(n),
        Err(_) => {
            let digits = text.strip_prefix(['+', '-']).unwrap_or(text);
            let huge = !digits.is_empty() && digits.bytes().all(|b| b.is_ascii_digit());
            let end = if text.starts_with('-') {
                i64::MIN
            } else {
                i64::MAX
            };
            Obj::Int(if huge { end } else { 0 })
        }
    };
    (whole, 0)
}

/// `digits whitespace digits whitespace R` and one byte that is no letter, at the start of `peek`
fn reference(peek: &[u8]) -> Option<(Id, usize)> {
    let mut c = Cur::new(peek, 0);
    let below = c.peek() == Some(b'-');
    if matches!(c.peek(), Some(b'+' | b'-')) {
        c.skip(1);
    }
    let digits = |c: &mut Cur| {
        let from = c.at;
        let mut n: u32 = 0;
        while let Some(b @ b'0'..=b'9') = c.peek() {
            n = n.saturating_mul(10).saturating_add(u32::from(b - b'0'));
            c.skip(1);
        }
        (c.at > from).then_some(n)
    };
    let spaces = |c: &mut Cur| {
        let from = c.at;
        while c.peek().is_some_and(|b| matches!(b, 9..=13 | 32)) {
            c.skip(1);
        }
        (c.at > from).then_some(())
    };
    let number = digits(&mut c)?;
    spaces(&mut c)?;
    let generation = digits(&mut c)?;
    spaces(&mut c)?;
    (c.next()? == b'R').then_some(())?;
    // a number below nought names no object
    let number = if below && number > 0 {
        u32::MAX
    } else {
        number
    };
    (!c.peek()?.is_ascii_alphabetic()).then_some(((number, generation), c.at))
}

fn name(c: &mut Cur, t: &mut Tally) -> Result<Name, PdfError> {
    if c.next() != Some(b'/') {
        return Err(PdfError::Damaged);
    }
    let raw = c.until(delimiter, MAX_NAME)?;
    let mut bytes = vec![b'/'];
    let mut rest = raw;
    while let Some((&b, after)) = rest.split_first() {
        rest = after;
        if b == b'#' {
            let hex = after.get(..2).unwrap_or(after);
            let code = std::str::from_utf8(hex)
                .ok()
                .filter(|h| h.bytes().all(|b| b.is_ascii_hexdigit()))
                .and_then(|h| u8::from_str_radix(h, 16).ok());
            if let Some(code) = code {
                bytes.push(code);
                rest = after.get(hex.len()..).unwrap_or_default();
                continue;
            }
        }
        bytes.push(b);
    }
    let text: Rc<str> = match String::from_utf8(bytes) {
        Ok(s) => s.into(),
        Err(e) => latin1(e.as_bytes()).into(),
    };
    // counted as it is kept: as UTF-8 a byte past 127 takes two
    t.bytes = t.bytes.saturating_add(TEXT_BYTES + text.len());
    Ok(Name(text))
}

pub(crate) fn latin1(bytes: &[u8]) -> String {
    bytes.iter().map(|&b| char::from(b)).collect()
}

fn hex_string(c: &mut Cur, longest: usize) -> Result<Vec<u8>, PdfError> {
    c.take(1);
    let digits = c.until(|b| !(b.is_ascii_hexdigit() || white(b)), usize::MAX)?;
    if c.next() != Some(b'>') {
        return Err(PdfError::Damaged);
    }
    if digits.len() / 2 > longest {
        return Err(PdfError::TooMuch);
    }
    Ok(unhex(digits))
}

/// Each byte that a pair of hex digits of `digits` writes, what is no digit left out, a lone last digit read with a
/// nought after it
pub(crate) fn hex_pairs<E>(
    digits: &[u8],
    mut out: impl FnMut(u8) -> Result<(), E>,
) -> Result<(), E> {
    let mut high = None;
    for d in digits.iter().filter_map(|&b| char::from(b).to_digit(16)) {
        let d = u8::try_from(d).unwrap_or(0);
        match high.take() {
            Some(h) => out(h * 16 + d)?,
            None => high = Some(d),
        }
    }
    if let Some(h) = high {
        out(h * 16)?;
    }
    Ok(())
}

pub(crate) fn unhex(digits: &[u8]) -> Vec<u8> {
    let mut out = Vec::with_capacity(digits.len() / 2 + 1);
    let Ok(()) = hex_pairs(digits, |b| {
        out.push(b);
        Ok::<_, std::convert::Infallible>(())
    });
    out
}

fn literal_string(c: &mut Cur, longest: usize) -> Result<Vec<u8>, PdfError> {
    c.take(1);
    let mut depth = 1u32;
    let mut out = Vec::new();
    loop {
        let mut b = c.next().ok_or(PdfError::Damaged)?;
        match b {
            b'(' => depth = depth.saturating_add(1),
            b')' => {
                depth -= 1;
                if depth == 0 {
                    return Ok(out);
                }
            }
            b'\\' => {
                b = c.next().ok_or(PdfError::Damaged)?;
                match b {
                    b'n' => b = b'\n',
                    b'r' => b = b'\r',
                    b't' => b = b'\t',
                    b'b' => b = 8,
                    b'f' => b = 12,
                    b'(' | b')' | b'/' | b'\\' | b' ' | b'%' | b'<' | b'>' | b'[' | b']' | b'#'
                    | b'_' | b'&' | b'$' => {}
                    b'0'..=b'7' => {
                        let after_first = c.at;
                        let mut value = u32::from(b - b'0');
                        for _ in 0..2 {
                            let Some(d @ b'0'..=b'7') = c.peek() else {
                                break;
                            };
                            value = value * 8 + u32::from(d - b'0');
                            c.skip(1);
                        }
                        match u8::try_from(value) {
                            Ok(v) => b = v,
                            Err(_) => {
                                c.at = after_first - 1;
                                b = b'\\';
                            }
                        }
                    }
                    b'\n' | b'\r' => {
                        if matches!(c.peek(), Some(b'\n' | b'\r')) {
                            c.skip(1);
                        }
                        continue;
                    }
                    _ => out.push(b'\\'),
                }
            }
            _ => {}
        }
        if out.len() >= longest {
            return Err(PdfError::TooMuch);
        }
        out.push(b);
    }
}

/// The object that starts here. `depth` is the number of arrays and dictionaries it is in.
pub(crate) fn object(c: &mut Cur, depth: u32, t: &mut Tally) -> Result<Obj, PdfError> {
    while c.peek() == Some(b'%') {
        c.comment()?;
        c.skip_white();
    }
    t.element(0)?;
    match c.peek() {
        Some(b'/') => Ok(Obj::Name(name(c, t)?)),
        Some(b'<') if c.starts(b"<<") => Ok(Obj::Dict(Rc::new(dictionary(c, depth + 1, t)?))),
        Some(b'<') => {
            let s = hex_string(c, t.longest)?;
            t.bytes = t.bytes.saturating_add(TEXT_BYTES + s.len());
            Ok(Obj::Str(s.into()))
        }
        Some(b'[') => Ok(Obj::Array(array(c, depth + 1, t)?.into())),
        // a word that only starts as one of these is not read past its fourth byte, or its fifth
        Some(b'n') => match c.take(4) {
            b"null" => Ok(Obj::Null),
            _ => Err(PdfError::Damaged),
        },
        Some(b't' | b'f') => match c.take(4) {
            b"true" => Ok(Obj::Bool(true)),
            b"fals" => {
                c.take(1);
                Ok(Obj::Bool(false))
            }
            _ => Err(PdfError::Damaged),
        },
        Some(b'(') => {
            let s = literal_string(c, t.longest)?;
            t.bytes = t.bytes.saturating_add(TEXT_BYTES + s.len());
            Ok(Obj::Str(s.into()))
        }
        // pypdf has read six bytes of a word with an `e` before it knows whether it is `endobj`
        Some(b'e') => {
            if c.take(6) == b"endobj" {
                return Ok(Obj::Null);
            }
            c.word(usize::MAX);
            Err(PdfError::Damaged)
        }
        None | Some(b'0'..=b'9' | b'+' | b'-' | b'.') => {
            let rest = c.rest();
            let peek = rest.get(..20).unwrap_or(rest);
            if let Some((id, end)) = reference(peek) {
                c.skip(end);
                return Ok(Obj::Ref(id));
            }
            let text = match peek.iter().position(|&b| !number_byte(b)) {
                Some(n) => c.take(n),
                None => c.until(|b| !number_byte(b), MAX_NUMBER)?,
            };
            let (value, cells) = number(text);
            t.extra = t.extra.saturating_add(cells);
            Ok(value)
        }
        _ => {
            c.word(usize::MAX);
            Err(PdfError::Damaged)
        }
    }
}

fn array(c: &mut Cur, depth: u32, t: &mut Tally) -> Result<Vec<Obj>, PdfError> {
    if depth > t.depth {
        return Err(PdfError::TooMuch);
    }
    t.containers = t.containers.saturating_add(1);
    c.take(1);
    t.bytes = t.bytes.saturating_add(ARRAY_BYTES);
    let mut out = Vec::new();
    loop {
        let mut b = c.next();
        while b.is_some_and(space) {
            b = c.next();
        }
        match b {
            None | Some(b']') => {
                out.shrink_to_fit();
                return Ok(out);
            }
            Some(b'%') => {
                c.back(1);
                c.comment()?;
                continue;
            }
            Some(_) => {}
        }
        if out.len() >= MAX_ITEMS {
            return Err(PdfError::TooMuch);
        }
        c.back(1);
        if c.starts(b"null") {
            c.take(4);
            t.element(0)?;
            out.push(Obj::Null);
        } else {
            out.push(object(c, depth, t)?);
        }
    }
}

/// A dictionary; one with a value that can't be read ends before it, as pypdf has it, and says so in the tally
fn dictionary(c: &mut Cur, depth: u32, t: &mut Tally) -> Result<Dict, PdfError> {
    if depth > t.depth {
        return Err(PdfError::TooMuch);
    }
    t.containers = t.containers.saturating_add(1);
    c.take(2);
    t.bytes = t.bytes.saturating_add(DICT_BYTES);
    let mut out = IndexMap::new();
    let mut entries = 0usize;
    loop {
        let b = c.non_white().ok_or(PdfError::Damaged)?;
        if b == b'%' {
            c.back(1);
            c.comment()?;
            continue;
        }
        if b == b'>' {
            c.take(1);
            return Ok(finished(out, false, t));
        }
        c.back(1);
        entries += 1;
        if entries > MAX_ITEMS {
            return Err(PdfError::TooMuch);
        }
        t.bytes = t.bytes.saturating_add(ENTRY_BYTES);
        let from = c.at;
        let key = match object(c, depth, t) {
            Ok(Obj::Null) => {
                c.take(1);
                return Ok(finished(out, false, t));
            }
            Ok(Obj::Name(Name(key))) => key,
            Err(PdfError::TooMuch) => return Err(PdfError::TooMuch),
            Ok(_) | Err(_) => {
                c.seek(c.at.max(from + 1));
                continue;
            }
        };
        c.non_white();
        c.back(1);
        match object(c, depth, t) {
            Ok(value) => {
                out.entry(key).or_insert(value);
            }
            Err(PdfError::TooMuch) => return Err(PdfError::TooMuch),
            Err(_) => return Ok(finished(out, true, t)),
        }
    }
}

fn finished(mut out: IndexMap<Rc<str>, Obj>, cut: bool, t: &mut Tally) -> Dict {
    out.shrink_to_fit();
    t.cut = cut;
    Dict(out)
}
