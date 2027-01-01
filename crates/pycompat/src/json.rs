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
    /// over 310 characters or past the largest float are null, and counted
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

/// Python's `json.loads(text)`: what it reads, and `NaN`, `Infinity` and `-Infinity` among it, this reads alike, and
/// what it refuses is an error here. Also errors, where Python reads the text: nesting past `max_depth` or 512, and a
/// float written with over 10,000 characters. A lone surrogate becomes U+FFFD ([`Read::mended`]); two keys that are
/// the same after that are one, as a repeated key is: the last value, in the first one's place. [`Read::repeated`] says
/// that this happened, for a caller that refuses it.
///
/// Unlike an importer's `finite_json`, which leaves out the one value, a whole number of over 4,300 digits refuses the
/// whole text. And a [`Value`] isn't the size of Python's object, so a caller's size limit can't be Python's.
pub fn read(text: &str, o: &Options) -> Result<Read, JsonError> {
    let mut reader = Reader {
        text,
        rest: text,
        mended: false,
        repeated: false,
    };
    if text.starts_with('\u{feff}') {
        return Err(reader.error(Kind::Mark));
    }
    let value = reader.document(o)?;
    Ok(Read {
        value,
        mended: reader.mended,
        repeated: reader.repeated,
        left_out: 0,
    })
}

/// [`read`], with numbers left out or the memory taken told, as `more` says
pub fn read_with(text: &str, o: &Options, _more: More<'_>) -> Result<Read, ReadError> {
    read(text, o).map_err(ReadError::Json)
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

/// An array or object that isn't closed yet, an object with the key whose value comes next
enum Open {
    Array(Vec<Value>),
    Object(Object, String),
}

struct Reader<'a> {
    text: &'a str,
    /// What of `text` is still to be read
    rest: &'a str,
    mended: bool,
    repeated: bool,
}

impl<'a> Reader<'a> {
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
                        open.push(Open::Array(Vec::new()));
                        continue;
                    }
                    Value::Array(Vec::new())
                } else {
                    self.need('{')?;
                    self.space();
                    if !self.eat('}') {
                        let key = self.key()?;
                        open.push(Open::Object(Object::new(), key));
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
                    Some(Open::Array(mut items)) => {
                        items.push(value);
                        if self.eat(',') {
                            open.push(Open::Array(items));
                            break;
                        }
                        self.need(']')?;
                        Value::Array(items)
                    }
                    Some(Open::Object(mut map, key)) => {
                        // a repeated key keeps its place and takes the new value, as in Python
                        self.repeated |= map.insert(key, value).is_some();
                        if self.eat(',') {
                            self.space();
                            let key = self.key()?;
                            open.push(Open::Object(map, key));
                            break;
                        }
                        self.need('}')?;
                        // it was filled a key at a time, so there is room to spare
                        map.shrink_to_fit();
                        Value::Object(map)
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
            ("NaN", Value::Float(f64::NAN)),
            ("Infinity", Value::Float(f64::INFINITY)),
            ("-Infinity", Value::Float(f64::NEG_INFINITY)),
        ];
        for (word, value) in words {
            if self.word(word) {
                return Ok(value);
            }
        }
        self.number(keep_decimals)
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
            if digits > MOST_DIGITS {
                return Err(self.error(Kind::LongInteger));
            }
            let text = self.take(end)?;
            let int = text
                .parse()
                .map_or_else(|_| Int::Big(text.into()), Int::Small);
            return Ok(Value::Int(int));
        }
        let from = self.rest;
        let text = self.take(end)?;
        // None only for a text too long to read right: the grammar above is one `float()` takes
        let float = parse_float(text).ok_or_else(|| self.error_at(from, Kind::LongNumber))?;
        Ok(if keep_decimals {
            Value::Decimal(float, text.into())
        } else {
            Value::Float(float)
        })
    }

    /// A string, its opening quote read
    fn string(&mut self) -> Result<String, JsonError> {
        let mut out = String::new();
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
