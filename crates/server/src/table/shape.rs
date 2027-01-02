//! What a JSON body and a query must hold, and what is said of what does not: FastAPI's and pydantic's answers, word for word.
//!
//! [`came`] reads a body by its content type, and [`read`] its JSON; [`hold`] holds it to its shape. Work and memory are bounded by the size of what was
//! sent, which the listener limits.

use std::borrow::Cow;
use std::collections::BTreeSet;
use std::iter::Enumerate;
use std::ops::RangeInclusive;
use std::str::{self, Chars};

use pycompat::json::{self, Int, Kind, Object, Options, Value};
use pycompat::{float_repr, text};

use crate::fail::{Fail, Wrong};
use crate::http::req::Query;

/// The most arrays and objects inside each other that are taken
const DEEPEST: usize = 100;
/// The most characters of a number with a fraction or an exponent that [`json::read`] takes
const MOST_NUMBER: usize = 10_000;

const TOO_DEEP: &str = "That request is nested too deeply to be read.";
const UNREADABLE: &str = "There was an error parsing the body";

/// A body's fields, or a field's own where it holds an object
pub struct Shape {
    /// One field without a name is the whole body: [`whole`]
    pub fields: &'static [Field],
    /// The body may be left out altogether, or be null
    pub absent: bool,
}

/// One field
pub struct Field {
    pub name: &'static str,
    pub is: Is,
    /// Whether it must be sent. What one that needn't be is then, [`Is::Or`], [`Is::Sent`] or [`Is::Null`] says
    pub needed: bool,
}

/// What a field holds
pub enum Is {
    /// Any text
    Text,
    /// Text of so many characters
    Long {
        least: usize,
        most: usize,
    },
    /// `YYYY-MM-DD`: digits and dashes, not whether there is such a day
    Day,
    /// Any whole number, one past an `i64` too
    Whole,
    Int {
        from: i64,
        to: i64,
    },
    AtLeast(i64),
    Number,
    Yes,
    /// That ([`Is::Whole`], [`Is::Int`], [`Is::AtLeast`], [`Is::Number`] or [`Is::Yes`]), and nothing that could be made
    /// one: no text, no `true` for a number, no 1.0 for a whole one
    Strict(&'static Is),
    /// One of these words
    One(&'static [&'static str]),
    /// That one of true and false
    Only(bool),
    List {
        of: &'static Is,
        least: usize,
        most: usize,
    },
    /// An object of any names
    Dict {
        name: &'static Is,
        of: &'static Is,
        most: usize,
    },
    Any,
    Inner(&'static Shape),
    /// [`Is::Inner`], and no field but its own
    Exact(&'static Shape),
    /// One of these, each with the name pydantic has for it
    Either(&'static [(&'static str, Is)]),
    /// That, or null, which it is too where it needn't be sent and isn't
    Null(&'static Is),
    /// That, or this where it isn't sent
    Or(&'static Is, Default),
    /// That, and not there where it isn't sent: its route goes by whether it was. What 0.4.2's model then says it is
    /// stands beside it
    Sent(&'static Is, Default),
    /// That, and what this says of it
    Checked(&'static Is, Check),
    /// That, and its route has to ask one thing more, which needs what only the running server knows: this setting's
    /// value is the most the list may hold
    AtMostSetting(&'static Is, &'static str),
}

/// A rule with words of its own: the words of what is against it
pub type Check = fn(&Value) -> Result<(), String>;

/// What a field is where it isn't sent
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Default {
    Null,
    Yes(bool),
    Int(i64),
    Text(&'static str),
    List,
    Object,
}

/// No limit on a length
pub const NO_MOST: usize = usize::MAX;

/// The name of the field that is the whole body
const WHOLE_BODY: &str = "";

/// A field that has to be sent
pub const fn need(name: &'static str, is: Is) -> Field {
    Field {
        name,
        is,
        needed: true,
    }
}

/// A field that needn't be sent
pub const fn may(name: &'static str, is: Is) -> Field {
    Field {
        name,
        is,
        needed: false,
    }
}

/// A body that isn't an object of fields, or takes no other
pub const fn whole(is: Is) -> Field {
    need(WHOLE_BODY, is)
}

/// A route's body as it came
pub enum Came {
    /// None, or an empty one
    Nothing,
    Json(Value),
    /// One whose content type isn't JSON, which no shape takes
    Other,
}

// ---------------------------------------------------------------- reading

/// Refuses a body nested past 100 levels. Asked before anything reads the body, whatever its content type
pub fn nested(body: &[u8]) -> Result<(), Fail> {
    // what isn't text is the reader's to refuse
    match decoded(body, char::REPLACEMENT_CHARACTER) {
        Some(text) => too_deep(&text.text),
        None => Ok(()),
    }
}

/// A body by its content type, the header as it was sent
pub fn came(kind: Option<&[u8]>, body: &[u8]) -> Result<Came, Fail> {
    if body.is_empty() {
        return Ok(Came::Nothing);
    }
    if kind.is_some_and(is_json) {
        return Ok(Came::Json(read(body)?));
    }
    nested(body)?;
    Ok(Came::Other)
}

/// Whether a content type says JSON, as Python's `email.message` and FastAPI go by one
fn is_json(kind: &[u8]) -> bool {
    // a header's bytes are Latin-1
    let kind: String = kind.iter().copied().map(char::from).collect();
    let kind = kind.split_once(';').map_or(kind.as_str(), |(kind, _)| kind);
    let kind = text::lower(text::strip(kind));
    matches!(kind.split_once('/'), Some(("application", sub))
        if !sub.contains('/') && (sub == "json" || sub.ends_with("+json")))
}

/// The value of a JSON body, as Python's `json.loads` reads its bytes: UTF-8, UTF-16 or UTF-32, with a byte-order mark or
/// without.
///
/// Text with a lone surrogate, which a Rust string can't hold, has a [`Value::Decimal`] in its place, which nothing else
/// in the value is, for [`hold`] to know it by. So the value is for nothing but [`hold`]
pub fn read(body: &[u8]) -> Result<Value, Fail> {
    let unreadable = || Fail::said(400, UNREADABLE);
    let first = decoded(body, char::REPLACEMENT_CHARACTER).ok_or_else(unreadable)?;
    too_deep(&first.text)?;
    let mut text = Cow::Borrowed(first.text.as_str());
    let mut read = json::read(&text, &OPTIONS);
    if matches!(&read, Err(error) if error.kind == Kind::LongNumber) {
        text = Cow::Owned(shortened(&text));
        read = json::read(&text, &OPTIONS);
    }
    let read = match read {
        Ok(read) => read,
        Err(error) => {
            return Err(match error.kind {
                Kind::Syntax | Kind::Mark => not_json(place(&text, error.at)),
                Kind::TooDeep => Fail::said(400, TOO_DEEP),
                // Python's own limit on a whole number's digits, which is no error of JSON's
                Kind::LongInteger | Kind::LongNumber => unreadable(),
            });
        }
    };
    if !first.lone && !read.mended {
        return Ok(read.value);
    }
    // read again, with each lone surrogate as a character that is nowhere in the text
    let mark = unused(&text);
    let again = if first.lone {
        let marked = decoded(body, mark).ok_or_else(unreadable)?.text;
        // the numbers were shortened for the first reading
        Cow::Owned(if matches!(text, Cow::Owned(_)) {
            shortened(&marked)
        } else {
            marked
        })
    } else {
        text
    };
    let mut value = json::read(&marked(&again, mark), &OPTIONS)
        .map_err(|error| not_json(error.at))?
        .value;
    set_apart(&mut value, mark);
    Ok(value)
}

const OPTIONS: Options = Options {
    max_depth: 2 * DEEPEST,
    keep_decimals: false,
};

/// Where Python says a text stops being JSON, of which the reader says it is `at`: the same, but for a string that is
/// wrong inside, which Python says is at its own start, at a backslash or at a `u`
fn place(text: &str, at: usize) -> usize {
    let mut chars = text.chars().enumerate();
    while let Some((here, c)) = chars.next() {
        if here >= at {
            break;
        }
        if c == '"'
            && let Some(fault) = string_fault(here, &mut chars)
        {
            return fault;
        }
    }
    at
}

/// What is wrong in the string that starts at `start`, whose quote was read: None where it ends
fn string_fault(start: usize, chars: &mut Enumerate<Chars<'_>>) -> Option<usize> {
    loop {
        let (here, c) = match chars.next() {
            Some((_, '"')) => return None,
            Some(next) => next,
            None => return Some(start),
        };
        if c < ' ' {
            return Some(here);
        }
        if c != '\\' {
            continue;
        }
        match chars.next() {
            None => return Some(start),
            Some((u, 'u')) => {
                let hex = chars
                    .by_ref()
                    .take(4)
                    .filter(|(_, c)| c.is_ascii_hexdigit());
                // one that the text ends after is no escape yet
                if hex.count() < 4 || chars.clone().next().is_none() {
                    return Some(u);
                }
            }
            Some((_, '"' | '\\' | '/' | 'b' | 'f' | 'n' | 'r' | 't')) => {}
            Some(_) => return Some(here),
        }
    }
}

fn not_json(at: usize) -> Fail {
    let at = Value::Int(Int::Small(i64::try_from(at).unwrap_or(i64::MAX)));
    Fail::wrong(vec![Wrong {
        kind: "json_invalid",
        at: vec![name_of("body"), at],
        words: "JSON decode error".to_owned(),
    }])
}

fn too_deep(text: &str) -> Result<(), Fail> {
    if levels(text) > DEEPEST {
        return Err(Fail::said(400, TOO_DEEP));
    }
    Ok(())
}

/// How many arrays and objects lie inside each other, counted without reading the text: 0.4.2's `json_depth`
fn levels(text: &str) -> usize {
    let (mut open, mut closed, mut most) = (0_usize, 0_usize, 0);
    let mut bytes = text.bytes();
    while let Some(byte) = bytes.next() {
        match byte {
            b'[' | b'{' => {
                open = open.saturating_add(1);
                most = most.max(open.saturating_sub(closed));
            }
            // one that closes nothing takes a level from those that follow, as there
            b']' | b'}' => closed = closed.saturating_add(1),
            b'"' => skip_string(&mut bytes),
            _ => {}
        }
    }
    most
}

/// Goes past a string, its opening quote read
fn skip_string(bytes: &mut impl Iterator<Item = u8>) {
    while let Some(byte) = bytes.next() {
        match byte {
            b'"' => return,
            b'\\' => {
                bytes.next();
            }
            _ => {}
        }
    }
}

/// A body's text
struct Decoded {
    text: String,
    /// Whether a lone surrogate was in it as it is, not as an escape
    lone: bool,
}

/// What encodings JSON's bytes may be in
#[derive(Clone, Copy)]
enum Width {
    Two,
    Four,
}

/// The body's text as `json.loads` decodes bytes (`json.detect_encoding`, then `surrogatepass`), a lone surrogate as
/// `lone`; None where it can't be
fn decoded(body: &[u8], lone: char) -> Option<Decoded> {
    use Width::{Four, Two};
    let (big, little) = (true, false);
    match body {
        [0, 0, 0xfe, 0xff, rest @ ..] => wide(rest, Four, big, lone),
        [0xff, 0xfe, 0, 0, rest @ ..] => wide(rest, Four, little, lone),
        [0xfe, 0xff, rest @ ..] => wide(rest, Two, big, lone),
        [0xff, 0xfe, rest @ ..] => wide(rest, Two, little, lone),
        [0xef, 0xbb, 0xbf, rest @ ..] => utf8(rest, lone),
        [0, 0, _, _, ..] => wide(body, Four, big, lone),
        [0, _, _, _, ..] | [0, _] => wide(body, Two, big, lone),
        [_, 0, 0, 0, ..] => wide(body, Four, little, lone),
        [_, 0, _, _, ..] | [_, 0] => wide(body, Two, little, lone),
        _ => utf8(body, lone),
    }
}

fn utf8(mut body: &[u8], lone: char) -> Option<Decoded> {
    let mut text = String::with_capacity(body.len());
    let mut found = false;
    loop {
        let error = match str::from_utf8(body) {
            Ok(rest) => {
                text.push_str(rest);
                return Some(Decoded { text, lone: found });
            }
            Err(error) => error,
        };
        let (good, bad) = body.split_at_checked(error.valid_up_to())?;
        text.push_str(str::from_utf8(good).ok()?);
        let [0xed, 0xa0..=0xbf, 0x80..=0xbf, rest @ ..] = bad else {
            return None;
        };
        text.push(lone);
        found = true;
        body = rest;
    }
}

/// UTF-16's text, or UTF-32's
fn wide(body: &[u8], width: Width, big: bool, lone: char) -> Option<Decoded> {
    let mut text = String::with_capacity(body.len() / 2);
    let mut found = false;
    let mut surrogate = |text: &mut String| {
        found = true;
        text.push(lone);
    };
    match width {
        Width::Two => {
            let (pairs, left) = body.as_chunks::<2>();
            if !left.is_empty() {
                return None;
            }
            let units = pairs.iter().map(|&pair| match big {
                true => u16::from_be_bytes(pair),
                false => u16::from_le_bytes(pair),
            });
            for c in char::decode_utf16(units) {
                match c {
                    Ok(c) => text.push(c),
                    Err(_) => surrogate(&mut text),
                }
            }
        }
        Width::Four => {
            let (fours, left) = body.as_chunks::<4>();
            if !left.is_empty() {
                return None;
            }
            for &four in fours {
                let point = match big {
                    true => u32::from_be_bytes(four),
                    false => u32::from_le_bytes(four),
                };
                match char::from_u32(point) {
                    Some(c) => text.push(c),
                    None if SURROGATES.contains(&point) => surrogate(&mut text),
                    None => return None,
                }
            }
        }
    }
    Some(Decoded { text, lone: found })
}

const SURROGATES: RangeInclusive<u32> = 0xd800..=0xdfff;
const HIGH: RangeInclusive<u32> = 0xd800..=0xdbff;
const LOW: RangeInclusive<u32> = 0xdc00..=0xdfff;

/// The text with each number that is too long for [`json::read`] as the float it is, in as many characters, so that what
/// follows stays in its place
fn shortened(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    let mut rest = text;
    while let Some(at) = rest.find(|c: char| c == '"' || c == '-' || c.is_ascii_digit()) {
        let (before, from) = rest.split_at_checked(at).unwrap_or((rest, ""));
        out.push_str(before);
        let length = if from.starts_with('"') {
            let mut bytes = from.bytes().skip(1);
            skip_string(&mut bytes);
            from.len().saturating_sub(bytes.len())
        } else {
            number(from).max(1)
        };
        let (item, after) = from.split_at_checked(length).unwrap_or((from, ""));
        let long = length > MOST_NUMBER && !from.starts_with('"');
        match item.parse::<f64>() {
            // a whole number is left for the reader to refuse
            Ok(x) if long && item.contains(['.', 'e', 'E']) => {
                let short = match x.is_finite() {
                    true => float_repr(x),
                    false if x < 0.0 => "-1e999".to_owned(),
                    false => "1e999".to_owned(),
                };
                out.push_str(&short);
                out.extend(std::iter::repeat_n(' ', length.saturating_sub(short.len())));
            }
            _ => out.push_str(item),
        }
        rest = after;
    }
    out.push_str(rest);
    out
}

/// How many characters of `text` are JSON's number, from its start
fn number(text: &str) -> usize {
    let digits = |from: usize| {
        let bytes = text.bytes().skip(from);
        bytes.take_while(u8::is_ascii_digit).count()
    };
    let byte = |at: usize| text.as_bytes().get(at);
    let sign = usize::from(byte(0) == Some(&b'-'));
    let mut end = sign
        + match byte(sign) {
            Some(b'0') => 1,
            _ => digits(sign),
        };
    if byte(end) == Some(&b'.') && digits(end + 1) > 0 {
        end += 1 + digits(end + 1);
    }
    if matches!(byte(end), Some(b'e' | b'E')) {
        let signed = usize::from(matches!(byte(end + 1), Some(b'+' | b'-')));
        let power = digits(end + 1 + signed);
        if power > 0 {
            end += 1 + signed + power;
        }
    }
    end
}

/// What follows a backslash in JSON that was read
enum Escape {
    Lone,
    Char(u32),
    Other,
}

/// The escape that `after` starts with, and its length, the backslash not counted
fn escape(after: &str) -> (usize, Escape) {
    let hex = |text: Option<&str>| text.and_then(|hex| u32::from_str_radix(hex, 16).ok());
    if !after.starts_with('u') {
        return (1, Escape::Other);
    }
    match hex(after.get(1..5)) {
        Some(point) if SURROGATES.contains(&point) => {
            let second = after.get(5..).and_then(|next| next.strip_prefix("\\u"));
            match hex(second.and_then(|next| next.get(..4))) {
                Some(low) if HIGH.contains(&point) && LOW.contains(&low) => {
                    let point = 0x10000 + ((point - HIGH.start()) << 10) + (low - LOW.start());
                    (11, Escape::Char(point))
                }
                _ => (5, Escape::Lone),
            }
        }
        _ => (5, Escape::Other),
    }
}

/// Calls `each` with the text, piece by piece: what is before an escape, and each escape after its backslash
fn by_escapes<'a>(text: &'a str, mut each: impl FnMut(&'a str, Option<Escape>)) {
    let mut rest = text;
    while let Some((before, after)) = rest.split_once('\\') {
        each(before, None);
        let (length, kind) = escape(after);
        let (escaped, left) = after.split_at_checked(length).unwrap_or((after, ""));
        each(escaped, Some(kind));
        rest = left;
    }
    each(rest, None);
}

/// The private characters one of which stands for a lone surrogate: more than a body the listener takes has room for
const PRIVATE: RangeInclusive<char> = '\u{f0000}'..='\u{10fffd}';

/// One of them that is nowhere in the JSON text, as it is or as an escape
fn unused(text: &str) -> char {
    let mut used = BTreeSet::new();
    by_escapes(text, |piece, escape| match escape {
        None => used.extend(piece.chars().filter(|c| PRIVATE.contains(c))),
        Some(Escape::Char(point)) => used.extend(char::from_u32(point)),
        Some(_) => {}
    });
    let mut free = PRIVATE.filter(|c| !used.contains(c));
    // where none is free, a character of the person's own is refused with the surrogate
    free.next().unwrap_or(*PRIVATE.end())
}

/// The text with each lone surrogate's escape as `mark`
fn marked(text: &str, mark: char) -> String {
    let mut out = String::with_capacity(text.len());
    by_escapes(text, |piece, escape| match escape {
        None => out.push_str(piece),
        Some(Escape::Lone) => out.push(mark),
        Some(_) => {
            out.push('\\');
            out.push_str(piece);
        }
    });
    out
}

/// What stands in the value for a text with a lone surrogate. Under a name with one is a list: this, with the name as
/// pydantic writes it, and the value
fn lost(name: &str) -> Value {
    Value::Decimal(0.0, name.into())
}

/// Puts [`lost`] where `mark` is in a text or in a name
fn set_apart(value: &mut Value, mark: char) {
    match value {
        Value::Str(text) if text.contains(mark) => *value = lost(""),
        Value::Array(items) => items.iter_mut().for_each(|item| set_apart(item, mark)),
        Value::Object(map) => {
            let shown = |name: &str| name.replace(mark, "\u{fffd}\u{fffd}\u{fffd}");
            let names = map.keys();
            let names: Vec<Option<String>> = names
                .map(|name| name.contains(mark).then(|| shown(name)))
                .collect();
            for (item, name) in map.values_mut().zip(names) {
                set_apart(item, mark);
                if let Some(name) = name {
                    let under = std::mem::replace(item, Value::Null);
                    *item = Value::Array(vec![lost(&name), under]);
                }
            }
        }
        _ => {}
    }
}

// ---------------------------------------------------------------- holding

/// A JSON body held to its shape: what it was made into, or every error in it
pub fn hold(shape: &Shape, value: &Value) -> Result<Value, Fail> {
    let _ = (shape, value); // weakened: only names it
    Err(Fail::later())
}

/// A body as it came held to its shape: what it was made into, or every error in it
pub fn hold_body(shape: &Shape, came: Came) -> Result<Value, Fail> {
    let _ = (shape, came); // weakened: only names it
    Err(Fail::later())
}

/// A query's values held to its fields: what each was made into, by its name, or every error in them
pub fn hold_query(fields: &[Field], query: &Query) -> Result<Object, Fail> {
    let _ = (fields, query); // weakened: only names it
    Err(Fail::later())
}

/// A path's whole number, or the kind and the words of what is wrong with it. One past an `i64` is a number here, and no
/// row's: [`row`]
pub fn path_int(text: &str) -> Result<Int, (&'static str, &'static str)> {
    let _ = text; // weakened: only names it
    Err(("", ""))
}

/// The id of a row, from a whole number that was held: one no row can have is not found, as 0.4.2 answers where it asks
/// its database for one
pub fn row(id: &Int) -> Result<i64, Fail> {
    let _ = id; // weakened: only names it
    Err(Fail::later())
}

fn name_of(text: &str) -> Value {
    Value::Str(text.to_owned())
}
