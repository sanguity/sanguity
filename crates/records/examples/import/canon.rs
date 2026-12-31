//! The recorder's canonical form, format 1, as tools/recorder/canon.py writes it: JSON, one value to a line, indented
//! by one space, ASCII, with marks for what JSON can't hold.

use std::borrow::Cow;
use std::io;

use pycompat::float_repr;
use pycompat::json::{Int, Value};
use records::import::{Data, Node};

/// What an answer is made of
pub enum Canon<'a> {
    /// A value held whole
    Value(&'a Value),
    /// The data as an importer gives it, made as it is written
    Data(&'a Data),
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

/// What is written is given on as it grows, so that a long answer is never held whole
pub struct Out<'w> {
    text: String,
    to: &'w mut dyn io::Write,
    failed: bool,
}

/// How much is gathered before it is given on
const PIECE: usize = 64 * 1024;

impl Out<'_> {
    fn push(&mut self, c: char) {
        self.text.push(c);
    }

    fn push_str(&mut self, s: &str) {
        self.text.push_str(s);
    }

    /// Gives on what has grown to `least` bytes
    fn give(&mut self, least: usize) {
        if self.text.len() >= least {
            self.failed |= self.to.write_all(self.text.as_bytes()).is_err();
            self.text.clear();
        }
    }
}

/// The canonical text of `value`, with the newline that ends a file, written as it is made
pub fn dump(value: &Canon, to: &mut dyn io::Write) -> io::Result<()> {
    let mut out = Out {
        text: String::new(),
        to,
        failed: false,
    };
    write(value, 0, &mut out);
    out.push('\n');
    out.give(0);
    if out.failed {
        return Err(io::ErrorKind::WriteZero.into());
    }
    out.to.flush()
}

/// The same as one text
pub fn dumps(value: &Canon) -> String {
    let mut out = Vec::new();
    // a list takes every write, and what is written is ASCII
    if dump(value, &mut out).is_err() {
        out.clear();
    }
    String::from_utf8(out).unwrap_or_default()
}

/// A text as `json.dumps` writes it in ASCII
fn string(s: &str, out: &mut Out) {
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
fn line(depth: usize, out: &mut Out) {
    out.push('\n');
    out.text.extend(std::iter::repeat_n(' ', depth));
}

fn array<T>(
    items: impl ExactSizeIterator<Item = T>,
    depth: usize,
    out: &mut Out,
    mut each: impl FnMut(T, usize, &mut Out),
) {
    if items.len() == 0 {
        out.push_str("[]");
        return;
    }
    for (i, item) in items.enumerate() {
        out.push(if i == 0 { '[' } else { ',' });
        line(depth + 1, out);
        each(item, depth + 1, out);
        out.give(PIECE);
    }
    line(depth, out);
    out.push(']');
}

/// `pairs`' keys are written as they are given
fn object<K: AsRef<str>, T>(
    pairs: impl ExactSizeIterator<Item = (K, T)>,
    depth: usize,
    out: &mut Out,
    mut each: impl FnMut(T, usize, &mut Out),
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
        out.give(PIECE);
    }
    line(depth, out);
    out.push('}');
}

/// A mark: an object of one key, which the recorder reads as what JSON can't hold
fn mark(name: &str, depth: usize, out: &mut Out, inside: impl Fn(usize, &mut Out)) {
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

fn float(x: f64, depth: usize, out: &mut Out) {
    if x.is_finite() {
        out.push_str(&float_repr(x));
    } else {
        mark("~float", depth, out, |_, out| string(&float_repr(x), out));
    }
}

/// A value's depth is the reader's to bound
fn plain(v: &Value, depth: usize, out: &mut Out) {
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

/// A part of the data: each of its own parts is let go once written
fn node(n: Node, depth: usize, out: &mut Out) {
    match n {
        Node::Value(v) => plain(&v, depth, out),
        Node::List(items) => array(items, depth, out, node),
        Node::Map(entries) => {
            let pairs = entries.map(|(k, v)| (key(&k).into_owned(), v));
            object(pairs, depth, out, node);
        }
    }
}

fn write(value: &Canon, depth: usize, out: &mut Out) {
    match value {
        Canon::Value(v) => plain(v, depth, out),
        Canon::Data(data) => node(data.node(), depth, out),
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
                    let mut text = dumps(item);
                    text.pop();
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
