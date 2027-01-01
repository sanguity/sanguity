//! HTML as text: its entities and tags

mod entities;

/// Python's `html.unescape`
pub fn unescape(_text: &str) -> String {
    String::new()
}

/// A piece of a record's HTML as text, as 0.4.2's `strip_html` makes it: each tag a space, the entities read, and a
/// no-break space a space
pub fn strip(_html: &str) -> String {
    String::new()
}
