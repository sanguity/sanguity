//! What a JSON body, a query and a path must hold, and what is said of what does not: FastAPI's and pydantic's answers,
//! word for word.
//!
//! [`came`] reads a body by its content type, [`read`] its JSON, and [`ask`] holds all of a request to its route at once.
//! Work and memory are bounded by the size of what was sent, which the listener limits.

use std::borrow::Cow;
use std::collections::BTreeSet;
use std::iter::Enumerate;
use std::ops::RangeInclusive;
use std::str::{self, Chars};

use pycompat::json::{self, Int, Kind, Object, Options, Value};
use pycompat::{float_repr, repr, text};

use super::{Ids, Route, shapes};
use crate::fail::{Fail, Wrong};
use crate::http::req::Query;

/// The most arrays and objects inside each other that are taken
const DEEPEST: usize = 100;
/// The most digits of a whole number, as Python and pydantic read one
const MOST_DIGITS: usize = 4_300;
/// The most characters of a number with a fraction or an exponent that [`json::read`] takes
const MOST_NUMBER: usize = 10_000;
/// The most bytes of names said again in the places of what is wrong: a long name over many wrong values would
/// otherwise be written once for each
const MOST_NAMED: usize = 1 << 20;

const TOO_DEEP: &str = "That request is nested too deeply to be read.";
const UNREADABLE: &str = "There was an error parsing the body";
const UNSAVABLE: &str = "The text has a character that can't be saved.";
const NO_SUCH_ROW: &str = "Not found.";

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
    /// That, a list of an upload's files, of which this setting's value is the most: [`ask`] is given the value, and
    /// nothing else here asks it
    AtMostSetting(&'static Is, &'static str),
}

/// A rule with words of its own: the words of what is against it
pub type Check = fn(&Value) -> Result<(), String>;

/// The value of a setting that is a limit, by the setting's name
pub type Setting<'s> = &'s dyn Fn(&'static str) -> usize;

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

impl Default {
    fn value(self) -> Value {
        match self {
            Default::Null => Value::Null,
            Default::Yes(yes) => Value::Bool(yes),
            Default::Int(n) => Value::Int(Int::Small(n)),
            Default::Text(text) => Value::Str(text.to_owned()),
            Default::List => Value::Array(Vec::new()),
            Default::Object => Value::Object(Object::new()),
        }
    }
}

/// A route's body as it came
pub enum Came {
    /// None, or an empty one
    Nothing,
    Json(Value),
    /// One whose content type isn't JSON, which no shape takes
    Other,
}

/// A request held to its route
pub struct Held {
    /// The path's values by their names, each a whole number or text
    pub path: Object,
    /// The query's values by their names
    pub query: Object,
    /// The body; null where the route takes none
    pub sent: Value,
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
pub(crate) fn levels(text: &str) -> usize {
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
pub(crate) struct Decoded {
    pub(crate) text: String,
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
pub(crate) fn decoded(body: &[u8], lone: char) -> Option<Decoded> {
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
pub(crate) fn shortened(text: &str) -> String {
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

/// The name that was lost, as it is shown, and what is under it
fn under_lost(value: &Value) -> Option<(&str, &Value)> {
    match value {
        Value::Array(items) => match items.as_slice() {
            [Value::Decimal(_, name), under] if !name.is_empty() => Some((name, under)),
            _ => None,
        },
        _ => None,
    }
}

/// Whether a lone surrogate is anywhere in the value
fn has_lost(value: &Value) -> bool {
    match value {
        Value::Decimal(..) => true,
        Value::Array(items) => items.iter().any(has_lost),
        Value::Object(map) => map.values().any(has_lost),
        _ => false,
    }
}

// ---------------------------------------------------------------- holding

/// All of a request held to its route, or everything that is wrong with it: of its path first, then of its query, then of
/// its body. Path and query give the whole number or the text that was made of each value. `setting` gives a setting's
/// value by its name, where the shape asks for one ([`Is::AtMostSetting`])
pub fn ask(
    route: &Route,
    ids: &Ids,
    query: &Query,
    came: Came,
    setting: Setting<'_>,
) -> Result<Held, Fail> {
    let mut holder = Holder {
        setting: Some(setting),
        ..Holder::default()
    };
    let template = shapes::path(route.at.1);
    let path = holder.texts(&template, "path", |name| ids.get(name));
    let query = holder.texts(route.query, "query", |name| asked(query, name));
    let sent = match route.shape {
        Some(shape) => holder.body(shape, came),
        None => Some(Value::Null),
    };
    holder.end(Held {
        path,
        query,
        sent: sent.unwrap_or(Value::Null),
    })
}

/// A JSON body held to its shape: what it was made into, or every error in it
pub fn hold(shape: &Shape, value: &Value) -> Result<Value, Fail> {
    let mut holder = Holder::default();
    let held = holder.sent(shape, value);
    holder.end(held.unwrap_or(Value::Null))
}

/// A body as it came held to its shape: what it was made into, or every error in it
pub fn hold_body(shape: &Shape, came: Came) -> Result<Value, Fail> {
    let mut holder = Holder::default();
    let held = holder.body(shape, came);
    holder.end(held.unwrap_or(Value::Null))
}

/// A query's values held to its fields: what each was made into, by its name, or every error in them
pub fn hold_query(fields: &[Field], query: &Query) -> Result<Object, Fail> {
    let mut holder = Holder::default();
    let held = holder.texts(fields, "query", |name| asked(query, name));
    holder.end(held)
}

/// The last value sent of a name
fn asked<'q>(query: &'q Query, name: &str) -> Option<&'q str> {
    let mut sent = query.0.iter().rev();
    sent.find(|(sent, _)| sent == name)
        .map(|(_, text)| text.as_str())
}

/// A path's whole number, or the kind and the words of what is wrong with it. One past an `i64` is a number here, and no
/// row's: [`row`]
pub fn path_int(text: &str) -> Result<Int, (&'static str, &'static str)> {
    int_of_text(text)
}

/// The id of a row, from a whole number that was held: one no row can have is not found, as 0.4.2 answers where it asks
/// its database for one
pub fn row(id: &Int) -> Result<i64, Fail> {
    match id {
        Int::Small(id) => Ok(*id),
        Int::Big(_) => Err(Fail::said(404, NO_SUCH_ROW)),
    }
}

type Said = (&'static str, &'static str);

const NOT_TEXT: Said = ("string_type", "Input should be a valid string");
const NOT_INT: Said = ("int_type", "Input should be a valid integer");
const NO_INT_IN_IT: Said = (
    "int_parsing",
    "Input should be a valid integer, unable to parse string as an integer",
);
const INT_TOO_LONG: Said = (
    "int_parsing_size",
    "Unable to parse input string as an integer, exceeded maximum size",
);
const INT_WITH_MORE: Said = (
    "int_from_float",
    "Input should be a valid integer, got a number with a fractional part",
);
const NOT_FINITE: Said = ("finite_number", "Input should be a finite number");
const NOT_NUMBER: Said = ("float_type", "Input should be a valid number");
const NO_NUMBER_IN_IT: Said = (
    "float_parsing",
    "Input should be a valid number, unable to parse string as a number",
);
const NOT_YES: Said = ("bool_type", "Input should be a valid boolean");
const NO_YES_IN_IT: Said = (
    "bool_parsing",
    "Input should be a valid boolean, unable to interpret input",
);
const NOT_LIST: Said = ("list_type", "Input should be a valid list");
const NOT_DICT: Said = ("dict_type", "Input should be a valid dictionary");
const NOT_OBJECT: Said = (
    "model_attributes_type",
    "Input should be a valid dictionary or object to extract fields from",
);
const MISSING: Said = ("missing", "Field required");
const ONE_TOO_MANY: Said = ("extra_forbidden", "Extra inputs are not permitted");
/// A lone surrogate where the text itself is looked at. One of these makes the whole answer 0.4.2's own 400
const LOST: Said = (
    "string_unicode",
    "Input should be a valid string, unable to parse raw data as a unicode string",
);
const DAY: &str = r"^\d{4}-\d{2}-\d{2}$";

/// A step on the way to a value
#[derive(Clone, Copy)]
enum Step<'a> {
    Name(&'a str),
    At(usize),
}

/// What is being held, and all that is wrong so far
#[derive(std::default::Default)]
struct Holder<'a> {
    at: Vec<Step<'a>>,
    wrong: Vec<Wrong>,
    /// A lone surrogate was taken, as pydantic takes one in text it has no limit for: 0.4.2 refuses it where it is saved
    lost: bool,
    /// The bytes of names in `wrong`
    named: usize,
    /// Gives a setting's value; None where none is asked
    setting: Option<Setting<'a>>,
}

fn name_of(text: &str) -> Value {
    Value::Str(text.to_owned())
}

fn plural(n: usize) -> &'static str {
    if n == 1 { "" } else { "s" }
}

impl<'a> Holder<'a> {
    /// What was held, where nothing was wrong
    fn end<T>(self, held: T) -> Result<T, Fail> {
        let unsavable = self.wrong.iter().any(|wrong| wrong.kind == LOST.0);
        if unsavable || (self.lost && self.wrong.is_empty()) {
            return Err(Fail::said(400, UNSAVABLE));
        }
        if self.wrong.is_empty() {
            Ok(held)
        } else {
            Err(Fail::wrong(self.wrong))
        }
    }

    /// Notes what is wrong with the value being looked at
    fn no(&mut self, kind: &'static str, words: impl Into<String>) {
        let names = self.at.iter().map(|step| match step {
            Step::Name(name) => name.len(),
            Step::At(_) => 0,
        });
        let named = self.named.saturating_add(names.sum());
        // the first is always said, so that what is wrong is never nothing
        if named > MOST_NAMED && !self.wrong.is_empty() && kind != LOST.0 {
            return;
        }
        self.named = named;
        let step = |step: &Step<'_>| match *step {
            Step::Name(name) => name_of(name),
            Step::At(at) => Value::Int(Int::Small(i64::try_from(at).unwrap_or(i64::MAX))),
        };
        self.wrong.push(Wrong {
            kind,
            at: self.at.iter().map(step).collect(),
            words: words.into(),
        });
    }

    fn said<T>(&mut self, (kind, words): Said) -> Option<T> {
        self.no(kind, words);
        None
    }

    /// `is` held one step further in
    fn within(&mut self, step: Step<'a>, is: &'a Is, value: &'a Value) -> Option<Value> {
        self.at.push(step);
        let held = self.value(is, value, false);
        self.at.pop();
        held
    }

    /// Values that came as texts
    fn texts<'t>(
        &mut self,
        fields: &'a [Field],
        from: &'static str,
        sent: impl Fn(&str) -> Option<&'t str>,
    ) -> Object {
        let mut held = Object::new();
        for field in fields {
            let value = match sent(field.name) {
                Some(text) => {
                    // held by a holder of its own: the text doesn't live as long as the shape does
                    let value = Value::Str(text.to_owned());
                    let mut one = Holder {
                        at: vec![Step::Name(from), Step::Name(field.name)],
                        ..Holder::default()
                    };
                    let made = one.value(&field.is, &value, false);
                    self.wrong.append(&mut one.wrong);
                    made
                }
                None if field.needed => {
                    self.at = vec![Step::Name(from), Step::Name(field.name)];
                    let none = self.said(MISSING);
                    self.at.clear();
                    none
                }
                None => unsent(&field.is),
            };
            if let Some(value) = value {
                held.insert(field.name.to_owned(), value);
            }
        }
        held
    }

    fn body(&mut self, shape: &'a Shape, came: Came) -> Option<Value> {
        // a holder of its own: the body doesn't live as long as the shape
        let value = match came {
            Came::Json(value) => Some(value),
            Came::Nothing => None,
            // bytes, which no shape takes: nor one where there need be no body
            Came::Other => Some(Value::Str(String::new())),
        };
        let mut one = Holder {
            setting: self.setting,
            ..Holder::default()
        };
        let held = match &value {
            Some(value) => one.sent(shape, value),
            None if shape.absent => Some(Value::Null),
            None => {
                one.at.push(Step::Name("body"));
                one.said(MISSING)
            }
        };
        self.wrong.append(&mut one.wrong);
        self.lost |= one.lost;
        held
    }

    fn sent(&mut self, shape: &'a Shape, value: &'a Value) -> Option<Value> {
        if shape.absent && *value == Value::Null {
            return Some(Value::Null);
        }
        self.at.push(Step::Name("body"));
        let held = match shape.fields {
            [all] if all.name == WHOLE_BODY => self.value(&all.is, value, false),
            _ => self.inner(shape, value, false),
        };
        self.at.pop();
        held
    }

    fn value(&mut self, is: &'a Is, value: &'a Value, strict: bool) -> Option<Value> {
        match is {
            Is::Text => match value {
                Value::Str(text) => Some(Value::Str(text.clone())),
                Value::Decimal(..) => {
                    self.lost = true;
                    Some(Value::Null)
                }
                _ => self.said(NOT_TEXT),
            },
            Is::Long { least, most } => self.long(*least, *most, value),
            Is::Day => self.day(value),
            Is::Whole | Is::Int { .. } | Is::AtLeast(_) => self.int(is, value, strict),
            Is::Number => match number_of(value, strict) {
                Ok(x) => Some(Value::Float(x)),
                Err(said) => self.said(said),
            },
            Is::Yes => match yes_of(value, strict) {
                Ok(yes) => Some(Value::Bool(yes)),
                Err(said) => self.said(said),
            },
            Is::Strict(is) => self.value(is, value, true),
            Is::One(words) => self.one(words, value),
            Is::Only(yes) => {
                let same = match value {
                    Value::Bool(sent) => sent == yes,
                    // Python's 1 is its True
                    Value::Int(n) => *n == Int::Small(i64::from(*yes)),
                    Value::Float(x) => *x == f64::from(u8::from(*yes)),
                    _ => false,
                };
                if same {
                    return Some(Value::Bool(*yes));
                }
                let yes = if *yes { "True" } else { "False" };
                self.no("literal_error", format!("Input should be {yes}"));
                None
            }
            Is::List { of, least, most } => self.list(of, *least, *most, value),
            Is::Dict { name, of, most } => self.dict(name, of, *most, value),
            Is::Any => {
                self.lost |= has_lost(value);
                Some(value.clone())
            }
            Is::Inner(shape) => self.inner(shape, value, false),
            Is::Exact(shape) => self.inner(shape, value, true),
            Is::Either(choices) => self.either(choices, value),
            Is::Null(_) if *value == Value::Null => Some(Value::Null),
            Is::Null(is) | Is::Or(is, _) | Is::Sent(is, _) => self.value(is, value, strict),
            Is::AtMostSetting(is, name) => {
                let held = self.value(is, value, strict)?;
                let most = self.setting.map_or(NO_MOST, |setting| setting(name));
                match &held {
                    Value::Array(files) if files.len() > most => {
                        let words = format!("Value error, An upload holds at most {most} files.");
                        self.no("value_error", words);
                        None
                    }
                    _ => Some(held),
                }
            }
            Is::Checked(is, check) => {
                let held = self.value(is, value, strict)?;
                match check(&held) {
                    Ok(()) => Some(held),
                    Err(words) => {
                        self.no("value_error", format!("Value error, {words}"));
                        None
                    }
                }
            }
        }
    }

    /// Text, where it is looked at: a surrogate is refused
    fn text(&mut self, value: &'a Value) -> Option<&'a str> {
        match value {
            Value::Str(text) => Some(text),
            Value::Decimal(..) => self.said(LOST),
            _ => self.said(NOT_TEXT),
        }
    }

    fn long(&mut self, least: usize, most: usize, value: &'a Value) -> Option<Value> {
        let text = self.text(value)?;
        let length = text.chars().count();
        if length < least {
            let words = format!(
                "String should have at least {least} character{}",
                plural(least)
            );
            self.no("string_too_short", words);
            return None;
        }
        if length > most {
            let words = format!(
                "String should have at most {most} character{}",
                plural(most)
            );
            self.no("string_too_long", words);
            return None;
        }
        Some(name_of(text))
    }

    fn day(&mut self, value: &'a Value) -> Option<Value> {
        let text = self.text(value)?;
        let mut asked = "dddd-dd-dd".chars();
        // the pattern's digits are any script's
        let fits = text.chars().all(|c| match asked.next() {
            Some('d') => text::decimal(c).is_some(),
            dash => dash == Some(c),
        });
        if fits && asked.next().is_none() {
            return Some(name_of(text));
        }
        let words = format!("String should match pattern '{DAY}'");
        self.no("string_pattern_mismatch", words);
        None
    }

    fn one(&mut self, words: &'static [&'static str], value: &'a Value) -> Option<Value> {
        match value {
            Value::Str(text) if words.contains(&text.as_str()) => return Some(name_of(text)),
            Value::Decimal(..) => return self.said(LOST),
            _ => {}
        }
        let words: Vec<String> = words.iter().map(|word| repr::repr(word)).collect();
        let words = match words.split_last() {
            Some((last, [])) => last.clone(),
            Some((last, before)) => format!("{} or {last}", before.join(", ")),
            None => String::new(),
        };
        self.no("literal_error", format!("Input should be {words}"));
        None
    }

    fn int(&mut self, is: &Is, value: &'a Value, strict: bool) -> Option<Value> {
        let held = match int_of(value, strict) {
            Ok(held) => held,
            Err(said) => return self.said(said),
        };
        let (from, to) = match is {
            Is::Int { from, to } => (Some(*from), Some(*to)),
            Is::AtLeast(from) => (Some(*from), None),
            _ => (None, None),
        };
        let (under, over) = match &held {
            Int::Small(n) => (from.filter(|from| n < from), to.filter(|most| n > most)),
            Int::Big(digits) if digits.starts_with('-') => (from, None),
            Int::Big(_) => (None, to),
        };
        if let Some(to) = over {
            let words = format!("Input should be less than or equal to {to}");
            self.no("less_than_equal", words);
            return None;
        }
        if let Some(from) = under {
            let words = format!("Input should be greater than or equal to {from}");
            self.no("greater_than_equal", words);
            return None;
        }
        Some(Value::Int(held))
    }

    fn list(&mut self, of: &'a Is, least: usize, most: usize, value: &'a Value) -> Option<Value> {
        let Value::Array(items) = value else {
            return self.said(NOT_LIST);
        };
        let n = items.len();
        // the one error of a list that is too long, whatever it holds
        if n > most {
            let words = format!(
                "List should have at most {most} item{} after validation, not {n}",
                plural(most)
            );
            self.no("too_long", words);
            return None;
        }
        let mut held = Vec::with_capacity(n);
        for (at, item) in items.iter().enumerate() {
            held.extend(self.within(Step::At(at), of, item));
        }
        if held.len() < n {
            return None;
        }
        if n < least {
            let words = format!(
                "List should have at least {least} item{} after validation, not {n}",
                plural(least)
            );
            self.no("too_short", words);
            return None;
        }
        Some(Value::Array(held))
    }

    fn dict(&mut self, name: &'a Is, of: &'a Is, most: usize, value: &'a Value) -> Option<Value> {
        let Value::Object(map) = value else {
            return self.said(NOT_DICT);
        };
        let before = self.wrong.len();
        let mut held = Object::new();
        let (mut good, mut bad) = (0_usize, false);
        for (key, item) in map.iter() {
            let lost = under_lost(item);
            let (shown, item) = lost.unwrap_or((key, item));
            self.at.push(Step::Name(shown));
            let named = self.name(name, key, lost.is_some());
            let made = self.value(of, item, false);
            self.at.pop();
            match made {
                Some(made) if named => {
                    good += 1;
                    held.insert(key.clone(), made);
                }
                _ => bad = true,
            }
            if good > most {
                // the one error of an object that is too long, in place of those before it
                self.wrong.truncate(before);
                let words = format!(
                    "Dictionary should have at most {most} item{} after validation, not more",
                    plural(most)
                );
                self.no("too_long", words);
                return None;
            }
        }
        (!bad).then_some(Value::Object(held))
    }

    /// Whether a name in an object of any names is one it may have
    fn name(&mut self, is: &'a Is, name: &str, lost: bool) -> bool {
        let Is::Long { least, most } = is else {
            self.lost |= lost;
            return true;
        };
        self.at.push(Step::Name("[key]"));
        let held = if lost {
            self.said(LOST)
        } else {
            let name = name_of(name);
            let mut one = Holder::default();
            let held = one.long(*least, *most, &name);
            for wrong in one.wrong {
                self.no(wrong.kind, wrong.words);
            }
            held
        };
        self.at.pop();
        held.is_some()
    }

    fn inner(&mut self, shape: &'a Shape, value: &'a Value, exact: bool) -> Option<Value> {
        let Value::Object(map) = value else {
            return self.said(NOT_OBJECT);
        };
        let mut held = Object::with_capacity(shape.fields.len());
        let mut whole = true;
        for field in shape.fields {
            let made = match map.get(field.name) {
                Some(value) => self.within(Step::Name(field.name), &field.is, value),
                None if field.needed => {
                    self.at.push(Step::Name(field.name));
                    let none = self.said(MISSING);
                    self.at.pop();
                    none
                }
                None => match unsent(&field.is) {
                    Some(value) => Some(value),
                    None => continue,
                },
            };
            match made {
                Some(made) => {
                    held.insert(field.name.to_owned(), made);
                }
                None => whole = false,
            }
        }
        if exact {
            let own = |name: &str| shape.fields.iter().any(|field| field.name == name);
            for (name, item) in map.iter().filter(|(name, _)| !own(name)) {
                whole = false;
                self.at.push(Step::Name(name));
                self.said::<()>(match under_lost(item) {
                    Some(_) => LOST,
                    None => ONE_TOO_MANY,
                });
                self.at.pop();
            }
        }
        whole.then_some(Value::Object(held))
    }

    /// The choice that is just what was sent, else the first that can be made of it, else what each has against it
    fn either(&mut self, choices: &'a [(&'static str, Is)], value: &'a Value) -> Option<Value> {
        let before = self.wrong.len();
        let mut made = None;
        for (label, is) in choices {
            if made.is_some() && !just(is, value) {
                continue;
            }
            self.at.push(Step::Name(label));
            let held = self.value(is, value, false);
            self.at.pop();
            if held.is_some() {
                made = held;
                if just(is, value) {
                    break;
                }
            }
        }
        if made.is_some() {
            self.wrong.truncate(before);
        }
        made
    }
}

/// Whether the value is of that very type, with nothing to be made of it
fn just(is: &Is, value: &Value) -> bool {
    matches!(
        (is, value),
        (
            Is::Text | Is::Long { .. } | Is::Day | Is::One(_),
            Value::Str(_) | Value::Decimal(..)
        ) | (Is::Whole | Is::Int { .. } | Is::AtLeast(_), Value::Int(_))
            | (Is::Number, Value::Float(_))
            | (Is::Yes | Is::Only(_), Value::Bool(_))
    ) || matches!(is, Is::Strict(is) if just(is, value))
}

/// What a field that wasn't sent is; None where it is then not there
fn unsent(is: &Is) -> Option<Value> {
    match is {
        Is::Or(_, default) => Some(default.value()),
        Is::Null(_) => Some(Value::Null),
        _ => None,
    }
}

// ---------------------------------------------------------------- numbers and yes

/// What Rust takes for a space, and pydantic with it: Python's, but for four control characters
fn is_space(c: char) -> bool {
    text::is_space(c) && !('\u{1c}'..='\u{1f}').contains(&c)
}

fn int_of(value: &Value, strict: bool) -> Result<Int, Said> {
    match value {
        Value::Int(n) => Ok(n.clone()),
        _ if strict => Err(NOT_INT),
        Value::Bool(yes) => Ok(Int::Small(i64::from(*yes))),
        Value::Float(x) => int_of_float(*x),
        Value::Str(text) => int_of_text(text),
        Value::Decimal(..) => Err(LOST),
        _ => Err(NOT_INT),
    }
}

/// The size of an `i64`, as a float: its most, which no float is, rounds up to it
const PAST_I64: f64 = 9_223_372_036_854_775_808.0;

fn int_of_float(x: f64) -> Result<Int, Said> {
    if !x.is_finite() {
        Err(NOT_FINITE)
    } else if x % 1.0 != 0.0 {
        Err(INT_WITH_MORE)
    } else if -PAST_I64 < x && x < PAST_I64 {
        Ok(Int::Small(x as i64))
    } else {
        Err(INT_TOO_LONG)
    }
}

/// The whole number of a text, as pydantic reads one: first as JSON's, which is where its length counts, then with
/// spaces, a plus, zeros before it, `.0` after it and single underscores taken out
fn int_of_text(text: &str) -> Result<Int, Said> {
    let digits = text.strip_prefix('-').unwrap_or(text);
    let run = digits.bytes().take_while(u8::is_ascii_digit).count();
    if run > MOST_DIGITS && !digits.starts_with('0') {
        return Err(INT_TOO_LONG);
    }
    let cleaned = text.trim_matches(is_space);
    let signed = match cleaned.strip_prefix('+') {
        Some(rest) if rest.starts_with('-') => return Err(NO_INT_IN_IT),
        Some(rest) => rest,
        None => cleaned,
    };
    let (sign, size) = match signed.strip_prefix('-') {
        Some(rest) => ("-", rest),
        None => ("", signed),
    };
    let size = without_zeros(size).ok_or(NO_INT_IN_IT)?;
    let size = match size.split_once('.') {
        Some((whole, rest)) if !rest.is_empty() && rest.bytes().all(|byte| byte == b'0') => whole,
        _ => size,
    };
    let size = without_underscores(size).unwrap_or(Cow::Borrowed(size));
    let written = format!("{sign}{size}");
    let digits = written.strip_prefix('-').unwrap_or(&written);
    let one = digits == "0" || digits.starts_with(|c| matches!(c, '1'..='9'));
    let number = one && digits.bytes().all(|byte| byte.is_ascii_digit());
    if !number || digits.len() > MOST_DIGITS {
        return Err(NO_INT_IN_IT);
    }
    Ok(match written.parse() {
        Ok(n) => Int::Small(n),
        Err(_) => Int::Big(written.into()),
    })
}

/// A number's text without the zeros before it, one of which is kept where nothing else is; None where it can't be one
fn without_zeros(text: &str) -> Option<&str> {
    let first = text.chars().next()?;
    if matches!(first, '1'..='9') {
        return Some(text);
    }
    if first != '0' {
        return None;
    }
    let Some(at) = text.find(|c| !matches!(c, '0' | '_')) else {
        // zeros alone, or an underscore last, which is then refused
        return text.get(text.len().saturating_sub(1)..);
    };
    let rest = text.get(at..)?;
    match rest.chars().next()? {
        // a minus after zeros is taken for the number's own, as there
        '1'..='9' | '-' => Some(rest),
        // the zero, or the underscore, before the point
        '.' => text.get(at.saturating_sub(1)..),
        _ => None,
    }
}

/// The text without its underscores, where it has some, each between two others
fn without_underscores(text: &str) -> Option<Cow<'_, str>> {
    let wrong = text.starts_with('_') || text.ends_with('_') || text.contains("__");
    (text.contains('_') && !wrong).then(|| Cow::Owned(text.replace('_', "")))
}

fn number_of(value: &Value, strict: bool) -> Result<f64, Said> {
    match value {
        Value::Float(x) => Ok(*x),
        // one past the largest float is no number
        Value::Int(n) => n.to_f64().ok_or(NOT_NUMBER),
        _ if strict => Err(NOT_NUMBER),
        Value::Bool(yes) => Ok(f64::from(u8::from(*yes))),
        Value::Str(text) => {
            let plain = text.trim_matches(is_space).parse();
            let plain = plain.or_else(|error| match without_underscores(text) {
                Some(text) => text.parse(),
                None => Err(error),
            });
            plain.map_err(|_| NO_NUMBER_IN_IT)
        }
        Value::Decimal(..) => Err(LOST),
        _ => Err(NOT_NUMBER),
    }
}

fn yes_of(value: &Value, strict: bool) -> Result<bool, Said> {
    let of_int = |n: i64| match n {
        0 => Ok(false),
        1 => Ok(true),
        _ => Err(NO_YES_IN_IT),
    };
    match value {
        Value::Bool(yes) => Ok(*yes),
        _ if strict => Err(NOT_YES),
        Value::Int(Int::Small(n)) => of_int(*n),
        Value::Float(x) => match int_of_float(*x) {
            Ok(Int::Small(n)) => of_int(n),
            _ => Err(NOT_YES),
        },
        Value::Str(text) => {
            let is = |words: &[&str]| words.iter().any(|word| text.eq_ignore_ascii_case(word));
            if is(&["0", "f", "n", "no", "off", "false"]) {
                Ok(false)
            } else if is(&["1", "t", "y", "on", "yes", "true"]) {
                Ok(true)
            } else {
                Err(NO_YES_IN_IT)
            }
        }
        Value::Decimal(..) => Err(LOST),
        _ => Err(NOT_YES),
    }
}
