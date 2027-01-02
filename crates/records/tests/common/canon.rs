//! The recorder's canonical form of a value, as tools/recorder/canon.py writes it, and what record.py writes in place
//! of a large layer

use std::collections::BTreeSet;

use pycompat::float_repr;
use pycompat::json::{Int, Style, Value, write};
use sha2::{Digest, Sha256};

const ASCII: Style = Style {
    ascii: true,
    sort_keys: false,
    compact: false,
};

/// A random value is at least this long, and not all digits
const SHORTEST: usize = 8;

/// The canonical text, with the newline that ends a file
pub fn dumps(value: &Value) -> String {
    let mut out = String::new();
    put(value, 0, &mut out);
    out.push('\n');
    out
}

fn string(text: &str, out: &mut String) {
    out.push_str(&write(&Value::Str(text.to_owned()), ASCII));
}

fn line(depth: usize, out: &mut String) {
    out.push('\n');
    out.extend(std::iter::repeat_n(' ', depth));
}

fn object<'a>(pairs: impl Iterator<Item = (String, &'a Value)>, depth: usize, out: &mut String) {
    let mut open = '{';
    for (key, item) in pairs {
        out.push(open);
        open = ',';
        line(depth + 1, out);
        string(&key, out);
        out.push_str(": ");
        put(item, depth + 1, out);
    }
    if open == '{' {
        out.push_str("{}");
    } else {
        line(depth, out);
        out.push('}');
    }
}

fn mark(name: &str, text: String, depth: usize, out: &mut String) {
    let value = Value::Str(text);
    object([(name.to_owned(), &value)].into_iter(), depth, out);
}

fn put(value: &Value, depth: usize, out: &mut String) {
    match value {
        Value::Null => out.push_str("null"),
        Value::Bool(b) => out.push_str(if *b { "true" } else { "false" }),
        Value::Int(Int::Small(n)) => out.push_str(&n.to_string()),
        Value::Int(Int::Big(digits)) => out.push_str(digits),
        Value::Float(x) if x.is_finite() => out.push_str(&float_repr(*x)),
        Value::Float(x) => mark("~float", float_repr(*x), depth, out),
        Value::Decimal(_, text) => mark("~decimal", text.to_string(), depth, out),
        Value::Str(text) => string(text, out),
        Value::Array(items) => {
            let mut open = '[';
            for item in items {
                out.push(open);
                open = ',';
                line(depth + 1, out);
                put(item, depth + 1, out);
            }
            if open == '[' {
                out.push_str("[]");
            } else {
                line(depth, out);
                out.push(']');
            }
        }
        Value::Object(map) => {
            let pairs = map.iter().map(|(key, item)| {
                let tilde = if key.starts_with('~') { "~" } else { "" };
                (format!("{tilde}{}", key.as_str()), item)
            });
            object(pairs, depth, out);
        }
    }
}

/// A case's random values, as a comparison finds them in text
pub struct Randoms {
    values: BTreeSet<String>,
}

fn run(c: char) -> bool {
    c.is_ascii_alphanumeric() || c == '_' || c == '-'
}

impl Randoms {
    pub fn new(values: &[String]) -> Randoms {
        let ordinary = |v: &str| v.len() < SHORTEST || v.bytes().all(|b| b.is_ascii_digit());
        Randoms {
            values: values.iter().filter(|v| !ordinary(v)).cloned().collect(),
        }
    }

    /// [text, random value, text, …, text]: at each place the longest that is there
    pub fn split<'a>(&self, text: &'a str) -> Vec<&'a str> {
        let mut lengths: Vec<usize> = self.values.iter().map(String::len).collect();
        lengths.sort_unstable_by(|a, b| b.cmp(a));
        lengths.dedup();
        let (mut out, mut done, mut at) = (Vec::new(), 0, 0);
        while let Some(c) = text.get(at..).and_then(|rest| rest.chars().next()) {
            let found = lengths.iter().copied().find(|&n| {
                run(c)
                    && text
                        .get(at..at + n)
                        .is_some_and(|piece| self.values.contains(piece))
            });
            match found {
                Some(n) => {
                    out.extend(
                        [text.get(done..at), text.get(at..at + n)]
                            .into_iter()
                            .flatten(),
                    );
                    at += n;
                    done = at;
                }
                None => at += c.len_utf8(),
            }
        }
        out.extend(text.get(done..));
        out
    }

    /// The text with each random value as its number by first appearance, between two U+0001, and the values in that
    /// order
    pub fn numbered(&self, text: &str) -> (String, Vec<String>) {
        let mut order: Vec<String> = Vec::new();
        let mut out = String::new();
        for (i, part) in self.split(text).into_iter().enumerate() {
            if i % 2 == 0 {
                out.push_str(part);
                continue;
            }
            let number = match order.iter().position(|v| v == part) {
                Some(at) => at,
                None => {
                    order.push(part.to_owned());
                    order.len() - 1
                }
            };
            out.push_str(&format!("\u{1}{}\u{1}", number + 1));
        }
        (out, order)
    }
}

/// The SHA-256 of a text, its random values numbered, as hex; and those values
pub fn hashed(text: &str, random: &Randoms) -> (String, Vec<String>) {
    let (masked, order) = random.numbered(text);
    let mut hex = String::new();
    for byte in Sha256::digest(masked.as_bytes()) {
        hex.push_str(&format!("{byte:02x}"));
    }
    (hex, order)
}

/// What record.py writes for a large layer: `sections` are the parts it is summarised by, `whole` all of it
pub fn summarised(sections: &[(&str, &Value)], whole: &Value, random: &[String]) -> Value {
    let random = Randoms::new(random);
    let text = |v: &str| Value::Str(v.to_owned());
    let parts = sections.iter().map(|(name, part)| {
        let count = match part {
            Value::Array(items) => Some(items.len()),
            Value::Object(map) => Some(map.len()),
            _ => None,
        };
        let count = count.and_then(|n| i64::try_from(n).ok());
        let count = count.map_or(Value::Null, |n| Value::Int(Int::Small(n)));
        let (hash, _) = hashed(&dumps(part), &random);
        let entry = [("count", count), ("sha256", Value::Str(hash))];
        (
            (*name).to_owned(),
            Value::Object(entry.into_iter().collect()),
        )
    });
    let parts = Value::Object(parts.collect());
    let (hash, order) = hashed(&dumps(whole), &random);
    let order = Value::Array(order.iter().map(|v| text(v)).collect());
    let all = [
        ("summarised", parts),
        ("sha256", Value::Str(hash)),
        ("random", order),
    ];
    Value::Object(all.into_iter().collect())
}
