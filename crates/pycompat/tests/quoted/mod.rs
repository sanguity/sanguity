//! The text a table's cell stands for, a JSON string as `json.dumps` writes one, by the crate's reader, which
//! `json.rs` holds to Python's

use pycompat::json::{Options, Value, read};

/// None if it isn't one, or holds a surrogate on its own
pub fn unquoted(json: &str) -> Option<String> {
    const PLAIN: Options = Options {
        max_depth: 1,
        keep_decimals: false,
    };
    match read(json, &PLAIN) {
        Ok(read) if !read.mended => match read.value {
            Value::Str(s) => Some(s),
            _ => None,
        },
        _ => None,
    }
}
