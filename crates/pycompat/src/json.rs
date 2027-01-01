//! JSON and `str()` of a value, as Python reads and writes them.

use std::{fmt, slice};

use crate::float_repr;
use crate::number::parse_float;

mod object;

pub use object::{Key, Object};

/// A JSON value as Python holds it: a whole number and a float stay apart, and an object keeps its keys' order. Its
/// `Debug` prints only the type's name, as it may hold a record's text. It takes 32 bytes besides what it points to,
/// unlike Python's objects, so a limit on the size of what is read can't be Python's.
///
/// `==` isn't Python's: it takes 5 and 5.0 for different values, and a [`Value::Decimal`] written `2.0` and one written
/// `2.00`, where Python's `==` takes each pair for equal.
#[derive(PartialEq)]
pub enum Value {
    Null,
    Bool(bool),
    Int(Int),
    Float(f64),
    /// A float and the text it was written as
    Decimal(f64, Box<str>),
    Str(String),
    Array(Vec<Value>),
    Object(Object),
}

/// A whole number
#[derive(Clone, PartialEq)]
pub enum Int {
    Small(i64),
    /// One past an `i64`: its digits as Python prints them, sign kept
    Big(Box<str>),
}

/// What [`read`] made of a text
#[derive(Clone, PartialEq)]
pub struct Read {
    pub value: Value,
    /// A lone surrogate, which a Rust string can't hold, became U+FFFD somewhere in a string or a key
    pub mended: bool,
    /// An object, at any depth, held a key twice, or two keys that became one by mending
    pub repeated: bool,
    /// How many numbers [`NonFinite::LeaveOut`] made null, those a repeated key then replaced too
    pub left_out: u32,
}

/// What is made of a number no browser reads
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub enum NonFinite {
    /// As Python's `json.loads` reads it
    #[default]
    Keep,
    /// As 0.4.2's `finite_json`: `NaN`, `Infinity`, `-Infinity`, a float past the largest one, and a whole number of
    /// over 310 characters or past the largest float are null, and counted. A number left out and a null in the text
    /// aren't told apart, which `phone_move._watch_read` does: reading what it reads needs a mode of its own.
    LeaveOut,
}

/// What [`read_with`] does besides what [`Options`] says
#[derive(Default)]
pub struct More<'a> {
    pub non_finite: NonFinite,
    /// Told, as the value is read, how many bytes of memory more the reader has taken at its highest; false stops the
    /// read
    pub charge: Option<&'a mut dyn FnMut(usize) -> bool>,
}

/// Why [`read_with`] gave no value
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ReadError {
    Json(JsonError),
    /// [`More::charge`] said no more
    Refused,
}

#[derive(Clone, Copy, Debug)]
pub struct Options {
    /// How many arrays and objects may lie inside each other; never more than 512, whatever this says
    pub max_depth: usize,
    /// Whether a float keeps its text, as [`Value::Decimal`]
    pub keep_decimals: bool,
}

/// Why a text wasn't read
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Kind {
    /// Not JSON, as Python reads it
    Syntax,
    /// It starts with the byte order mark
    Mark,
    TooDeep,
    /// A whole number of over 4,300 digits
    LongInteger,
    /// A float of over 10,000 characters, which Python reads
    LongNumber,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct JsonError {
    pub kind: Kind,
    /// The character it was found at, counted from 0
    pub at: usize,
}

#[derive(Clone, Copy, Debug)]
pub struct Style {
    /// `ensure_ascii`
    pub ascii: bool,
    pub sort_keys: bool,
    /// `separators=(",", ":")`
    pub compact: bool,
}

impl Int {
    /// Python's `float(n)`: the nearest float, halfway to even; None for one too large, where Python raises
    pub fn to_f64(&self) -> Option<f64> {
        let x: f64 = match self {
            Int::Small(n) => n.to_string().parse().ok()?,
            Int::Big(digits) => digits.parse().ok()?,
        };
        x.is_finite().then_some(x)
    }
}

impl Value {
    /// Whether U+FFFD is anywhere in the value as [`py_str`] writes it, object keys among it. Of a mended read
    /// ([`Read::mended`]), a field that holds none lost no surrogate.
    pub fn holds_replacement(&self) -> bool {
        py_str(self).contains(char::REPLACEMENT_CHARACTER)
    }
}

impl fmt::Debug for Value {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Value")
    }
}

impl fmt::Debug for Int {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Int")
    }
}

impl fmt::Debug for Read {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Read")
    }
}

impl fmt::Display for ReadError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            ReadError::Json(error) => error.fmt(f),
            ReadError::Refused => f.write_str("JSON not read: no more memory for it"),
        }
    }
}

impl std::error::Error for ReadError {}

impl fmt::Debug for More<'_> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("More")
    }
}

impl fmt::Display for JsonError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "JSON not read: {:?} at character {}", self.kind, self.at)
    }
}

impl std::error::Error for JsonError {}

/// The most arrays and objects that may lie inside each other. Writing, `py_str`, comparing and dropping a value
/// recurse, and at this depth fit a 512 KiB stack in a debug build; reading and cloning don't recurse.
const DEEPEST: usize = 512;
/// The most digits of a whole number, its sign not counted: Python's own limit
const MOST_DIGITS: usize = 4_300;
/// The most characters of a whole number that [`NonFinite::LeaveOut`] converts, its sign counted
const MOST_KEPT: usize = 310;

/// Python's `json.loads(text)`: what it reads, and `NaN`, `Infinity` and `-Infinity` among it, this reads alike, and
/// what it refuses is an error here. Also errors, where Python reads the text: nesting past `max_depth` or 512, and a
/// float written with over 10,000 characters. A lone surrogate becomes U+FFFD ([`Read::mended`]); two keys that are
/// the same after that are one, as a repeated key is: the last value, in the first one's place. [`Read::repeated`] says
/// that this happened, for a caller that refuses it.
///
/// Unlike an importer's `finite_json`, which leaves out the one value, a whole number of over 4,300 digits refuses the
/// whole text. And a [`Value`] isn't the size of Python's object, so a caller's size limit can't be Python's.
pub fn read(text: &str, o: &Options) -> Result<Read, JsonError> {
    Reader::new(text, Plain).whole(o)
}

/// [`read`], with numbers left out or the memory taken told, as `more` says. Where it is told, what an open array or
/// object holds is gathered in one list, so that each is then made at its own size, and a string is read into one block
/// of the length it is written in.
pub fn read_with(text: &str, o: &Options, more: More<'_>) -> Result<Read, ReadError> {
    let leave_out = more.non_finite == NonFinite::LeaveOut;
    let Some(charge) = more.charge else {
        let mode = Asked {
            leave_out,
            charge: None,
        };
        return Reader::new(text, mode).whole(o).map_err(ReadError::Json);
    };
    let mode = Asked {
        leave_out,
        charge: Some(Charge {
            tell: charge,
            spare: 0,
            refused: false,
        }),
    };
    let mut reader = Reader::new(text, mode);
    let read = reader.whole(o);
    if reader.mode.charge.is_some_and(|charge| charge.refused) {
        return Err(ReadError::Refused);
    }
    read.map_err(ReadError::Json)
}

/// What a reader does besides reading. A plain read's is nothing, and compiles to nothing.
trait Mode {
    fn counts(&self) -> bool {
        false
    }

    fn leaves_out(&self) -> bool {
        false
    }

    /// A block of `old` bytes is to be one of `new`; false where there is no memory for it
    fn resize(&mut self, _old: usize, _new: usize) -> bool {
        true
    }
}

struct Plain;

impl Mode for Plain {}

struct Asked<'a> {
    leave_out: bool,
    charge: Option<Charge<'a>>,
}

/// What has been told of the memory taken: the most there has been at once
struct Charge<'a> {
    tell: &'a mut dyn FnMut(usize) -> bool,
    /// Told, and since given back
    spare: usize,
    refused: bool,
}

/// What a block of `bytes` takes of the memory, as common allocators round it
fn block(bytes: usize) -> usize {
    if bytes == 0 {
        0
    } else {
        (bytes.saturating_add(23) & !15).max(32)
    }
}

/// Room in `list` for one item more, twice what it has where it is full, asked of `mode` before it is taken; false
/// where there is no memory for it
fn room<T>(mode: &mut impl Mode, list: &mut Vec<T>) -> bool {
    if list.len() < list.capacity() {
        return true;
    }
    let old = list.capacity();
    let new = old.saturating_mul(2).max(4);
    let fits = mode.resize(old * size_of::<T>(), new.saturating_mul(size_of::<T>()));
    if fits {
        list.reserve_exact(new - list.len());
    }
    fits
}

impl Mode for Asked<'_> {
    fn counts(&self) -> bool {
        self.charge.is_some()
    }

    fn leaves_out(&self) -> bool {
        self.leave_out
    }

    /// The new block is there while the old one still is
    fn resize(&mut self, old: usize, new: usize) -> bool {
        let Some(charge) = &mut self.charge else {
            return true;
        };
        if old == new {
            return true;
        }
        let (old, new) = (block(old), block(new));
        if let Some(more) = new.checked_sub(charge.spare).filter(|more| *more > 0) {
            if !(charge.tell)(more) {
                charge.refused = true;
                return false;
            }
            charge.spare = new;
        }
        charge.spare = (charge.spare - new).saturating_add(old);
        true
    }
}

/// An array or object whose copy isn't complete, with what is left to copy of it
enum Copying<'a> {
    Array(slice::Iter<'a, Value>, Vec<Value>),
    /// The key is the one whose value is being copied
    Object(object::Iter<'a>, Object, &'a Key),
}

/// By a list, as reading is: the derived one recurses through the object's, and at 512 deep took nearly 1 MiB of
/// stack in a debug build
impl Clone for Value {
    fn clone(&self) -> Value {
        let mut open: Vec<Copying<'_>> = Vec::new();
        let mut next = self;
        loop {
            let mut copy = match next {
                Value::Null => Value::Null,
                Value::Bool(b) => Value::Bool(*b),
                Value::Int(int) => Value::Int(int.clone()),
                Value::Float(x) => Value::Float(*x),
                Value::Decimal(x, text) => Value::Decimal(*x, text.clone()),
                Value::Str(text) => Value::Str(text.clone()),
                Value::Array(items) => {
                    let mut rest = items.iter();
                    if let Some(first) = rest.next() {
                        open.push(Copying::Array(rest, Vec::with_capacity(items.len())));
                        next = first;
                        continue;
                    }
                    Value::Array(Vec::new())
                }
                Value::Object(map) => {
                    let mut rest = map.iter();
                    if let Some((key, first)) = rest.next() {
                        let copies = Object::with_capacity(map.len());
                        open.push(Copying::Object(rest, copies, key));
                        next = first;
                        continue;
                    }
                    Value::Object(Object::new())
                }
            };
            // the copy goes into what holds it, and so does each array and object that it completes
            loop {
                copy = match open.pop() {
                    None => return copy,
                    Some(Copying::Array(mut rest, mut items)) => {
                        items.push(copy);
                        if let Some(item) = rest.next() {
                            open.push(Copying::Array(rest, items));
                            next = item;
                            break;
                        }
                        Value::Array(items)
                    }
                    Some(Copying::Object(mut rest, mut copies, key)) => {
                        copies.insert(key.clone(), copy);
                        if let Some((key, item)) = rest.next() {
                            open.push(Copying::Object(rest, copies, key));
                            next = item;
                            break;
                        }
                        Value::Object(copies)
                    }
                };
            }
        }
    }
}

/// An array or object that isn't closed yet, an object with the key whose value comes next. Where the memory is told,
/// what it holds is in the reader's list from the number kept here, and it is made when it is closed.
enum Open {
    Array(Vec<Value>, usize),
    Object(Object, String, usize),
}

struct Reader<'a, M: Mode> {
    text: &'a str,
    /// What of `text` is still to be read
    rest: &'a str,
    mended: bool,
    repeated: bool,
    left_out: u32,
    mode: M,
    /// Where the memory is told: the items of the open arrays, and the entries of the open objects
    items: Vec<Value>,
    entries: Vec<(String, Value)>,
}

impl<'a, M: Mode> Reader<'a, M> {
    fn new(text: &'a str, mode: M) -> Self {
        Reader {
            text,
            rest: text,
            mended: false,
            repeated: false,
            left_out: 0,
            mode,
            items: Vec::new(),
            entries: Vec::new(),
        }
    }

    fn whole(&mut self, o: &Options) -> Result<Read, JsonError> {
        if self.text.starts_with('\u{feff}') {
            return Err(self.error(Kind::Mark));
        }
        let value = self.document(o)?;
        Ok(Read {
            value,
            mended: self.mended,
            repeated: self.repeated,
            left_out: self.left_out,
        })
    }

    /// Tells the mode that a block of `old` bytes is now one of `new`
    fn resize(&mut self, old: usize, new: usize) -> Result<(), JsonError> {
        if self.mode.resize(old, new) {
            Ok(())
        } else {
            Err(self.error(Kind::Syntax))
        }
    }

    /// `value` added to the open array `items`
    fn add(&mut self, items: &mut Vec<Value>, value: Value) -> Result<(), JsonError> {
        if !self.mode.counts() {
            items.push(value);
            return Ok(());
        }
        if !room(&mut self.mode, &mut self.items) {
            return Err(self.error(Kind::Syntax));
        }
        self.items.push(value);
        Ok(())
    }

    /// `value` put at `key` in the open object `map`
    fn put(&mut self, map: &mut Object, key: String, value: Value) -> Result<(), JsonError> {
        if !self.mode.counts() {
            // a repeated key keeps its place and takes the new value, as in Python
            self.repeated |= map.insert(key, value).is_some();
            return Ok(());
        }
        if !room(&mut self.mode, &mut self.entries) {
            return Err(self.error(Kind::Syntax));
        }
        self.entries.push((key, value));
        Ok(())
    }

    /// The array that is closed, which holds what was added from `start`
    fn array(&mut self, mut items: Vec<Value>, start: usize) -> Result<Value, JsonError> {
        if self.mode.counts() {
            let n = self.items.len().saturating_sub(start);
            self.resize(0, n * size_of::<Value>())?;
            items = Vec::with_capacity(n);
            items.extend(self.items.drain(start..));
        }
        Ok(Value::Array(items))
    }

    /// The object that is closed, which holds what was put from `start`
    fn object(&mut self, mut map: Object, start: usize) -> Result<Value, JsonError> {
        if !self.mode.counts() {
            // it was filled a key at a time, so there is room to spare
            map.shrink_to_fit();
            return Ok(Value::Object(map));
        }
        let keys = self.entries.len().saturating_sub(start);
        let made = Object::bytes_for(keys, block);
        self.resize(0, made)?;
        map = Object::with_capacity(keys);
        let mut fits = true;
        for (key, value) in self.entries.drain(start..) {
            // a key is kept without room to spare
            fits = self.mode.resize(key.capacity(), key.len());
            if !fits {
                break;
            }
            self.repeated |= map.insert(key, value).is_some();
        }
        if !fits {
            return Err(self.error(Kind::Syntax));
        }
        if map.len() < keys {
            // keys given twice are one, with room made for both
            self.resize(made, Object::bytes_for(map.len(), block))?;
            map.shrink_to_fit();
        }
        Ok(Value::Object(map))
    }

    fn open(&mut self, open: &mut Vec<Open>, next: Open) -> Result<(), JsonError> {
        if self.mode.counts() && !room(&mut self.mode, open) {
            return Err(self.error(Kind::Syntax));
        }
        open.push(next);
        Ok(())
    }

    /// The whole text's one value. Its arrays and objects are kept in a list, not on the stack.
    fn document(&mut self, o: &Options) -> Result<Value, JsonError> {
        let mut open: Vec<Open> = Vec::new();
        loop {
            self.space();
            let mut value = if self.rest.starts_with(['[', '{']) {
                if open.len() >= o.max_depth.min(DEEPEST) {
                    return Err(self.error(Kind::TooDeep));
                }
                if self.eat('[') {
                    self.space();
                    if !self.eat(']') {
                        let start = self.items.len();
                        self.open(&mut open, Open::Array(Vec::new(), start))?;
                        continue;
                    }
                    Value::Array(Vec::new())
                } else {
                    self.need('{')?;
                    self.space();
                    if !self.eat('}') {
                        let key = self.key()?;
                        let start = self.entries.len();
                        self.open(&mut open, Open::Object(Object::new(), key, start))?;
                        continue;
                    }
                    Value::Object(Object::new())
                }
            } else {
                self.scalar(o.keep_decimals)?
            };
            // the value goes into what holds it, and so does each array and object that it closes
            loop {
                self.space();
                value = match open.pop() {
                    None if self.rest.is_empty() => return Ok(value),
                    None => return Err(self.error(Kind::Syntax)),
                    Some(Open::Array(mut items, start)) => {
                        self.add(&mut items, value)?;
                        if self.eat(',') {
                            self.open(&mut open, Open::Array(items, start))?;
                            break;
                        }
                        self.need(']')?;
                        self.array(items, start)?
                    }
                    Some(Open::Object(mut map, key, start)) => {
                        self.put(&mut map, key, value)?;
                        if self.eat(',') {
                            self.space();
                            let key = self.key()?;
                            self.open(&mut open, Open::Object(map, key, start))?;
                            break;
                        }
                        self.need('}')?;
                        self.object(map, start)?
                    }
                };
            }
        }
    }

    fn error(&self, kind: Kind) -> JsonError {
        self.error_at(self.rest, kind)
    }

    /// An error where `rest` was what remained. It counts the characters before it, so it is made only when returned:
    /// at every number or escape of a long text it would take the square of the time.
    fn error_at(&self, rest: &str, kind: Kind) -> JsonError {
        let read = self.text.len().saturating_sub(rest.len());
        let at = self.text.get(..read).map_or(0, |read| read.chars().count());
        JsonError { kind, at }
    }

    /// JSON's spaces, which are fewer than Python's
    fn space(&mut self) {
        self.rest = self.rest.trim_start_matches([' ', '\t', '\n', '\r']);
    }

    /// Whether `c` comes next; it is then read
    fn eat(&mut self, c: char) -> bool {
        match self.rest.strip_prefix(c) {
            Some(rest) => {
                self.rest = rest;
                true
            }
            None => false,
        }
    }

    fn need(&mut self, c: char) -> Result<(), JsonError> {
        if self.eat(c) {
            Ok(())
        } else {
            Err(self.error(Kind::Syntax))
        }
    }

    fn word(&mut self, word: &str) -> bool {
        match self.rest.strip_prefix(word) {
            Some(rest) => {
                self.rest = rest;
                true
            }
            None => false,
        }
    }

    /// The next `bytes` bytes, read
    fn take(&mut self, bytes: usize) -> Result<&'a str, JsonError> {
        let Some((taken, rest)) = self.rest.split_at_checked(bytes) else {
            return Err(self.error(Kind::Syntax));
        };
        self.rest = rest;
        Ok(taken)
    }

    /// A key and its colon
    fn key(&mut self) -> Result<String, JsonError> {
        self.need('"')?;
        let key = self.string()?;
        self.space();
        self.need(':')?;
        Ok(key)
    }

    fn scalar(&mut self, keep_decimals: bool) -> Result<Value, JsonError> {
        if self.eat('"') {
            return Ok(Value::Str(self.string()?));
        }
        let words = [
            ("null", Value::Null),
            ("true", Value::Bool(true)),
            ("false", Value::Bool(false)),
        ];
        for (word, value) in words {
            if self.word(word) {
                return Ok(value);
            }
        }
        let not_finite = [
            ("NaN", f64::NAN),
            ("Infinity", f64::INFINITY),
            ("-Infinity", f64::NEG_INFINITY),
        ];
        for (word, value) in not_finite {
            if self.word(word) {
                return Ok(if self.mode.leaves_out() {
                    self.leave_out()
                } else {
                    Value::Float(value)
                });
            }
        }
        self.number(keep_decimals)
    }

    /// A number no browser reads, left out
    fn leave_out(&mut self) -> Value {
        self.left_out = self.left_out.saturating_add(1);
        Value::Null
    }

    /// `-?(0|[1-9][0-9]*)`, then a fraction and an exponent where they are whole: what stops short of that is left, and
    /// is then an error of what follows
    fn number(&mut self, keep_decimals: bool) -> Result<Value, JsonError> {
        let bytes = self.rest.as_bytes();
        let digits_from = |from: usize| {
            bytes
                .iter()
                .skip(from)
                .take_while(|byte| byte.is_ascii_digit())
                .count()
        };
        let sign = usize::from(bytes.first() == Some(&b'-'));
        let digits = match bytes.get(sign) {
            Some(b'0') => 1,
            Some(b'1'..=b'9') => digits_from(sign),
            _ => return Err(self.error(Kind::Syntax)),
        };
        let whole = sign + digits;
        let mut end = whole;
        if bytes.get(end) == Some(&b'.') {
            let fraction = digits_from(end + 1);
            if fraction > 0 {
                end += 1 + fraction;
            }
        }
        if matches!(bytes.get(end), Some(b'e' | b'E')) {
            let signed = usize::from(matches!(bytes.get(end + 1), Some(b'+' | b'-')));
            let exponent = digits_from(end + 1 + signed);
            if exponent > 0 {
                end += 1 + signed + exponent;
            }
        }
        if end == whole {
            if self.mode.leaves_out() {
                let text = self.take(end)?;
                // past 310 characters it is never converted; one within that may still be past the largest float
                if text.len() > MOST_KEPT || !text.parse::<f64>().is_ok_and(f64::is_finite) {
                    return Ok(self.leave_out());
                }
                return self.whole_number(text);
            }
            if digits > MOST_DIGITS {
                return Err(self.error(Kind::LongInteger));
            }
            let text = self.take(end)?;
            return self.whole_number(text);
        }
        let from = self.rest;
        let text = self.take(end)?;
        // None only for a text too long to read right: the grammar above is one `float()` takes
        let float = parse_float(text).ok_or_else(|| self.error_at(from, Kind::LongNumber))?;
        if self.mode.leaves_out() && !float.is_finite() {
            return Ok(self.leave_out());
        }
        Ok(if keep_decimals {
            self.resize(0, text.len())?;
            Value::Decimal(float, text.into())
        } else {
            Value::Float(float)
        })
    }

    /// The whole number written `text`
    fn whole_number(&mut self, text: &str) -> Result<Value, JsonError> {
        Ok(Value::Int(match text.parse() {
            Ok(n) => Int::Small(n),
            Err(_) => {
                self.resize(0, text.len())?;
                Int::Big(text.into())
            }
        }))
    }

    /// A string, its opening quote read
    fn string(&mut self) -> Result<String, JsonError> {
        let mut out = String::new();
        if self.mode.counts() {
            // one block of the length as written, which what is read is never longer than, so it never grows
            let written = self.written();
            self.resize(0, written)?;
            out.reserve_exact(written);
        }
        loop {
            let plain = self
                .rest
                .find(|c| matches!(c, '"' | '\\' | '\0'..='\u{1f}'))
                .unwrap_or(self.rest.len());
            out.push_str(self.take(plain)?);
            if self.eat('"') {
                return Ok(out);
            }
            // a control character, or the text's end
            self.need('\\')?;
            let escaped = match self.take(1)? {
                "\"" => '"',
                "\\" => '\\',
                "/" => '/',
                "b" => '\u{8}',
                "f" => '\u{c}',
                "n" => '\n',
                "r" => '\r',
                "t" => '\t',
                "u" => self.unicode()?,
                _ => return Err(self.error(Kind::Syntax)),
            };
            out.push(escaped);
        }
    }

    /// The bytes to the quote that ends the string being read, or all that is left
    fn written(&self) -> usize {
        let mut bytes = self.rest.bytes().enumerate();
        while let Some((at, byte)) = bytes.next() {
            match byte {
                b'"' => return at,
                b'\\' => {
                    bytes.next();
                }
                _ => {}
            }
        }
        self.rest.len()
    }

    /// The four hex digits of a `\u`
    fn hex(&mut self) -> Result<u32, JsonError> {
        let from = self.rest;
        let hex = self.take(4)?;
        // from_str_radix takes a sign too
        if !hex.bytes().all(|byte| byte.is_ascii_hexdigit()) {
            return Err(self.error_at(from, Kind::Syntax));
        }
        u32::from_str_radix(hex, 16).map_err(|_| self.error_at(from, Kind::Syntax))
    }

    /// What follows `\u`: a character, or two escapes that are a pair of surrogates
    fn unicode(&mut self) -> Result<char, JsonError> {
        let mut point = self.hex()?;
        if (0xd800..0xdc00).contains(&point) {
            let alone = self.rest;
            if self.word("\\u") {
                let low = self.hex()?;
                if (0xdc00..0xe000).contains(&low) {
                    point = 0x10000 + ((point - 0xd800) << 10) + (low - 0xdc00);
                } else {
                    // it is read again, by itself
                    self.rest = alone;
                }
            }
        }
        Ok(char::from_u32(point).unwrap_or_else(|| {
            self.mended = true;
            char::REPLACEMENT_CHARACTER
        }))
    }
}

/// Python's `json.dumps(v)` with `style`'s arguments, `NaN` and `Infinity` written as it writes them. A
/// [`Value::Decimal`] is written as its float, as Python writes a subclass of `float`.
pub fn write(v: &Value, s: Style) -> String {
    let mut out = String::new();
    write_value(&mut out, v, s);
    out
}

fn write_value(out: &mut String, v: &Value, style: Style) {
    let comma = if style.compact { "," } else { ", " };
    let colon = if style.compact { ":" } else { ": " };
    match v {
        Value::Null => out.push_str("null"),
        Value::Bool(true) => out.push_str("true"),
        Value::Bool(false) => out.push_str("false"),
        Value::Int(int) => write_int(out, int),
        Value::Float(x) | Value::Decimal(x, _) => match *x {
            x if x.is_nan() => out.push_str("NaN"),
            f64::INFINITY => out.push_str("Infinity"),
            f64::NEG_INFINITY => out.push_str("-Infinity"),
            x => out.push_str(&float_repr(x)),
        },
        Value::Str(text) => write_string(out, text, style.ascii),
        Value::Array(items) => {
            out.push('[');
            for (at, item) in items.iter().enumerate() {
                if at > 0 {
                    out.push_str(comma);
                }
                write_value(out, item, style);
            }
            out.push(']');
        }
        Value::Object(map) => {
            let mut entries: Vec<(&Key, &Value)> = map.iter().collect();
            if style.sort_keys {
                // UTF-8's byte order is the code points' order, which is Python's
                entries.sort_unstable_by_key(|&(key, _)| key.as_str());
            }
            out.push('{');
            for (at, (key, item)) in entries.into_iter().enumerate() {
                if at > 0 {
                    out.push_str(comma);
                }
                write_string(out, key, style.ascii);
                out.push_str(colon);
                write_value(out, item, style);
            }
            out.push('}');
        }
    }
}

fn write_int(out: &mut String, int: &Int) {
    match int {
        Int::Small(n) => out.push_str(&n.to_string()),
        Int::Big(digits) => out.push_str(digits),
    }
}

fn write_string(out: &mut String, text: &str, ascii: bool) {
    out.push('"');
    for c in text.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\u{8}' => out.push_str("\\b"),
            '\u{c}' => out.push_str("\\f"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            // DEL is escaped with what is past ASCII, and only then
            ' '..='~' => out.push(c),
            _ if !ascii && c >= ' ' => out.push(c),
            _ => {
                for unit in c.encode_utf16(&mut [0; 2]) {
                    out.push_str(&format!("\\u{unit:04x}"));
                }
            }
        }
    }
    out.push('"');
}

/// Whether Python takes the value for true
pub fn truthy(v: &Value) -> bool {
    match v {
        Value::Null => false,
        Value::Bool(b) => *b,
        Value::Int(n) => *n != Int::Small(0),
        Value::Float(x) | Value::Decimal(x, _) => *x != 0.0,
        Value::Str(s) => !s.is_empty(),
        Value::Array(items) => !items.is_empty(),
        Value::Object(map) => !map.is_empty(),
    }
}

/// Python's `str(v)`, for the value `json.loads` would give: a string as it is, anything else as its `repr`
pub fn py_str(v: &Value) -> String {
    match v {
        Value::Str(text) => text.clone(),
        _ => {
            let mut out = String::new();
            repr(&mut out, v);
            out
        }
    }
}

fn repr(out: &mut String, v: &Value) {
    match v {
        Value::Null => out.push_str("None"),
        Value::Bool(true) => out.push_str("True"),
        Value::Bool(false) => out.push_str("False"),
        Value::Int(int) => write_int(out, int),
        Value::Float(x) | Value::Decimal(x, _) => out.push_str(&float_repr(*x)),
        Value::Str(text) => crate::repr::write(out, text),
        Value::Array(items) => {
            out.push('[');
            for (at, item) in items.iter().enumerate() {
                if at > 0 {
                    out.push_str(", ");
                }
                repr(out, item);
            }
            out.push(']');
        }
        Value::Object(map) => {
            out.push('{');
            for (at, (key, item)) in map.iter().enumerate() {
                if at > 0 {
                    out.push_str(", ");
                }
                crate::repr::write(out, key);
                out.push_str(": ");
                repr(out, item);
            }
            out.push('}');
        }
    }
}
