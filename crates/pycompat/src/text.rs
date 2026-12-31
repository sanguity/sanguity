//! Python's text behaviour: spaces, words, case and normal forms

pub use crate::unicode::{Major, decimal, is_printable, major};

/// `c.isspace()`, which is also what `strip()`, `split()` and `re`'s `\s` take for a space
pub fn is_space(_c: char) -> bool {
    false
}

/// `re`'s `\w`
pub fn is_word(_c: char) -> bool {
    false
}

/// `s.strip()`
pub fn strip(s: &str) -> &str {
    s
}

/// `s.split()`
pub fn split(_s: &str) -> impl Iterator<Item = &str> {
    std::iter::empty()
}

/// `" ".join(s.split())`
pub fn join_words(_s: &str) -> String {
    String::new()
}

/// `s.lower()`
pub fn lower(_s: &str) -> String {
    String::new()
}

/// `s.casefold()`
pub fn casefold(_s: &str) -> String {
    String::new()
}

/// `unicodedata.normalize("NFC", s)`
pub fn nfc(_s: &str) -> String {
    String::new()
}

/// `unicodedata.normalize("NFKC", s)`
pub fn nfkc(_s: &str) -> String {
    String::new()
}

/// `s[:n]`, counting characters
pub fn first(_s: &str, _n: usize) -> &str {
    ""
}
