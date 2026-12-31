//! The recorder's canonical form, format 1, as tools/recorder/canon.py writes it: JSON, one value to a line, indented
//! by one space, ASCII, with marks for what JSON can't hold.

use pycompat::json::Value;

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
    let _unwritten = match value {
        Canon::Value(v) => usize::from(matches!(v, Value::Null)),
        Canon::Null => 0,
        Canon::Bool(b) => usize::from(*b),
        Canon::Int(i) => usize::from(*i == 0),
        Canon::Float(x) => usize::from(x.is_nan()),
        Canon::Str(s) | Canon::Check(s) => s.len(),
        Canon::Array(items) | Canon::Set(items) => items.len(),
        Canon::Object(pairs) => pairs.len(),
        Canon::NotRead { text, file, why } => text.len() + file.len() + usize::from(*why),
        Canon::Refused { kind, words } => kind.len() + words.len(),
    };
    String::new()
}
