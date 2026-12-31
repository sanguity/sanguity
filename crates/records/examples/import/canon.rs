//! The recorder's canonical form, format 1, as tools/recorder/canon.py writes it: JSON, one value to a line, indented
//! by one space, ASCII, with marks for what JSON can't hold.

use std::borrow::Cow;

use pycompat::float_repr;
use pycompat::json::{Int, Value};

/// What an answer is made of
pub enum Canon<'a> {
    /// A value as an importer gives it
    Value(&'a Value),
    Null,
    Bool(bool),
    Int(i64),
    Float(f64),
    Str(String),
    Array(Vec<Canon<'a>>),
    Object(Vec<(String, Canon<'a>)>),
    /// A Python set: written in the order of its items' own texts
    Set(Vec<Canon<'a>>),
    /// A warning shown open
    Check(String),
    /// A warning for a file that wasn't read
    NotRead {
        text: String,
        file: String,
        why: bool,
    },
    /// What raised instead of an answer: the type's name and the words
    Refused {
        kind: &'static str,
        words: String,
    },
}

/// The canonical text, with the newline that ends a file
pub fn dumps(value: &Canon) -> String {
    let mut out = String::new();
    write(value, 0, &mut out);
    out.push('\n');
    out
}

/// A text as `json.dumps` writes it in ASCII
fn string(s: &str, out: &mut String) {
    out.push('"');
    for c in s.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            '\u{8}' => out.push_str("\\b"),
            '\u{c}' => out.push_str("\\f"),
            ' '..='~' => out.push(c),
            _ => {
                for unit in c.encode_utf16(&mut [0; 2]) {
                    out.push_str(&format!("\\u{unit:04x}"));
                }
            }
        }
    }
    out.push('"');
}

/// A new line, indented to `depth`
fn line(depth: usize, out: &mut String) {
    out.push('\n');
    out.extend(std::iter::repeat_n(' ', depth));
}

fn array<T>(
    items: impl ExactSizeIterator<Item = T>,
    depth: usize,
    out: &mut String,
    mut each: impl FnMut(T, usize, &mut String),
) {
    if items.len() == 0 {
        out.push_str("[]");
        return;
    }
    for (i, item) in items.enumerate() {
        out.push(if i == 0 { '[' } else { ',' });
        line(depth + 1, out);
        each(item, depth + 1, out);
    }
    line(depth, out);
    out.push(']');
}

/// `pairs`' keys are written as they are given
fn object<K: AsRef<str>, T>(
    pairs: impl ExactSizeIterator<Item = (K, T)>,
    depth: usize,
    out: &mut String,
    mut each: impl FnMut(T, usize, &mut String),
) {
    if pairs.len() == 0 {
        out.push_str("{}");
        return;
    }
    for (i, (key, item)) in pairs.enumerate() {
        out.push(if i == 0 { '{' } else { ',' });
        line(depth + 1, out);
        string(key.as_ref(), out);
        out.push_str(": ");
        each(item, depth + 1, out);
    }
    line(depth, out);
    out.push('}');
}

/// A mark: an object of one key, which the recorder reads as what JSON can't hold
fn mark(name: &str, depth: usize, out: &mut String, inside: impl Fn(usize, &mut String)) {
    object([(name, ())].into_iter(), depth, out, |(), depth, out| {
        inside(depth, out)
    });
}

/// A dict's key: one that looks like a mark gets a `~` in front
fn key(k: &str) -> Cow<'_, str> {
    if k.starts_with('~') {
        Cow::Owned(format!("~{k}"))
    } else {
        Cow::Borrowed(k)
    }
}

fn float(x: f64, depth: usize, out: &mut String) {
    if x.is_finite() {
        out.push_str(&float_repr(x));
    } else {
        mark("~float", depth, out, |_, out| string(&float_repr(x), out));
    }
}

/// A value's depth is the reader's to bound
fn plain(v: &Value, depth: usize, out: &mut String) {
    match v {
        Value::Null => out.push_str("null"),
        Value::Bool(b) => out.push_str(if *b { "true" } else { "false" }),
        Value::Int(Int::Small(i)) => out.push_str(&i.to_string()),
        Value::Int(Int::Big(digits)) => out.push_str(digits),
        Value::Float(x) => float(*x, depth, out),
        Value::Decimal(_, text) => mark("~decimal", depth, out, |_, out| string(text, out)),
        Value::Str(s) => string(s, out),
        Value::Array(items) => array(items.iter(), depth, out, plain),
        Value::Object(map) => {
            let pairs = map.iter().map(|(k, v)| (key(k), v));
            object(pairs, depth, out, plain);
        }
    }
}

fn write(value: &Canon, depth: usize, out: &mut String) {
    match value {
        Canon::Value(v) => plain(v, depth, out),
        Canon::Null => out.push_str("null"),
        Canon::Bool(b) => out.push_str(if *b { "true" } else { "false" }),
        Canon::Int(i) => out.push_str(&i.to_string()),
        Canon::Float(x) => float(*x, depth, out),
        Canon::Str(s) => string(s, out),
        Canon::Array(items) => array(items.iter(), depth, out, write),
        Canon::Object(pairs) => {
            let pairs = pairs.iter().map(|(k, v)| (key(k), v));
            object(pairs, depth, out, write);
        }
        Canon::Set(items) => {
            let mut texts: Vec<String> = items
                .iter()
                .map(|item| {
                    let mut text = String::new();
                    write(item, 0, &mut text);
                    text
                })
                .collect();
            texts.sort_unstable();
            mark("~set", depth, out, |depth, out| {
                // each was written once, at no depth: its lines move in (a string holds no line break)
                array(texts.iter(), depth, out, |text, depth, out| {
                    out.push_str(&text.replace('\n', &format!("\n{}", " ".repeat(depth))));
                });
            });
        }
        Canon::Check(text) => mark("~check", depth, out, |_, out| string(text, out)),
        Canon::NotRead { text, file, why } => mark("~notread", depth, out, |depth, out| {
            let parts = [
                Canon::Str(text.clone()),
                Canon::Str(file.clone()),
                Canon::Bool(*why),
            ];
            array(parts.iter(), depth, out, write);
        }),
        Canon::Refused { kind, words } => mark("~refused", depth, out, |depth, out| {
            let parts = [*kind, words.as_str()];
            array(parts.iter(), depth, out, |part, _, out| string(part, out));
        }),
    }
}
