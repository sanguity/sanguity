//! Python's text behaviour: spaces, words, case and normal forms. A character Unicode 15.0 doesn't have is left as it
//! is by every function here, and is in no class.

use unicode_normalization::UnicodeNormalization;
use unicode_normalization::char::canonical_combining_class;

pub use crate::unicode::{
    Major, decimal, is_enclosing_mark, is_modifier_symbol, is_other_symbol, is_printable, major,
};
use crate::unicode::{
    folded, is_assigned, is_case_ignorable, is_cased, is_cased_at_all, titled as titled_form,
    upper as uppered,
};

/// `c.isspace()`, which is also what `strip()`, `split()` and `re`'s `\s` take for a space
pub fn is_space(c: char) -> bool {
    matches!(
        c,
        '\t'..='\r'
            | '\u{1c}'..=' '
            | '\u{85}'
            | '\u{a0}'
            | '\u{1680}'
            | '\u{2000}'..='\u{200a}'
            | '\u{2028}'
            | '\u{2029}'
            | '\u{202f}'
            | '\u{205f}'
            | '\u{3000}'
    )
}

/// `re`'s `\w`
pub fn is_word(c: char) -> bool {
    c == '_' || matches!(major(c), Major::L | Major::N)
}

/// `s.strip()`
pub fn strip(s: &str) -> &str {
    s.trim_matches(is_space)
}

/// `s.split()`
pub fn split(s: &str) -> impl Iterator<Item = &str> {
    s.split(is_space).filter(|word| !word.is_empty())
}

/// `" ".join(s.split())`
pub fn join_words(s: &str) -> String {
    // measured first, so that one allocation of that size holds it
    let length: usize = split(s).map(|word| word.len() + 1).sum();
    let mut out = String::with_capacity(length.saturating_sub(1));
    for word in split(s) {
        if !out.is_empty() {
            out.push(' ');
        }
        out.push_str(word);
    }
    out
}

/// `s.lower()`
pub fn lower(s: &str) -> String {
    // of ASCII alone Python's rule is Rust's, and much quicker
    if s.is_ascii() {
        return s.to_ascii_lowercase();
    }
    recased(s, |_, _| false)
}

/// `s.title()`
pub fn title(s: &str) -> String {
    recased(s, |_, before| !before.is_some_and(is_cased_at_all))
}

/// `s.capitalize()`
pub fn capitalize(s: &str) -> String {
    recased(s, |at, _| at == 0)
}

/// `s` in lower case, but for the characters `titled` answers for, by their place and the character before
fn recased(s: &str, titled: impl Fn(usize, Option<char>) -> bool) -> String {
    let mut out = String::with_capacity(s.len());
    // whether the nearest character before this one that isn't case-ignorable is cased
    let mut after_cased = false;
    let mut before = None;
    let mut chars = s.chars();
    let mut at = 0;
    while let Some(c) = chars.next() {
        if titled(at, before) {
            match titled_form(c).or_else(|| uppered(c)) {
                Some(form) => out.push_str(form),
                None => out.push(c),
            }
        } else if c == '\u{3a3}' {
            // the last letter of a word has a form of its own
            let before_cased = chars
                .clone()
                .find(|&c| !is_case_ignorable(c))
                .is_some_and(is_cased);
            out.push(if after_cased && !before_cased {
                '\u{3c2}'
            } else {
                '\u{3c3}'
            });
        } else if is_assigned(c) {
            out.extend(c.to_lowercase());
        } else {
            out.push(c);
        }
        if !is_case_ignorable(c) {
            after_cased = is_cased(c);
        }
        before = Some(c);
        at += 1;
    }
    out
}

/// `s.casefold()`
pub fn casefold(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    for c in s.chars() {
        match folded(c) {
            Some(folded) => out.push_str(folded),
            None => out.push(c),
        }
    }
    out
}

/// `s.upper()`
pub fn upper(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    for c in s.chars() {
        match uppered(c) {
            Some(upper) => out.push_str(upper),
            None => out.push(c),
        }
    }
    out
}

/// `s` with `form` applied to each stretch between characters Unicode 15.0 doesn't have. To 15.0 such a character
/// is a starter that nothing composes with or moves past, so nothing on one side of it bears on the other.
fn between_unassigned(s: &str, form: impl Fn(&str, &mut String)) -> String {
    let mut out = String::with_capacity(s.len());
    for piece in s.split_inclusive(|c| !is_assigned(c)) {
        let mut chars = piece.chars();
        match chars.next_back() {
            Some(last) if !is_assigned(last) => {
                form(chars.as_str(), &mut out);
                out.push(last);
            }
            _ => form(piece, &mut out),
        }
    }
    out
}

/// `unicodedata.normalize("NFC", s)`
pub fn nfc(s: &str) -> String {
    between_unassigned(s, |run, out| out.extend(run.nfc()))
}

/// `unicodedata.normalize("NFD", s)`
pub fn nfd(s: &str) -> String {
    between_unassigned(s, |run, out| out.extend(run.nfd()))
}

/// `unicodedata.normalize("NFKC", s)`
pub fn nfkc(s: &str) -> String {
    between_unassigned(s, |run, out| out.extend(run.nfkc()))
}

/// `unicodedata.normalize("NFKD", s)`
pub fn nfkd(s: &str) -> String {
    between_unassigned(s, |run, out| out.extend(run.nfkd()))
}

/// `unicodedata.combining(c)`
pub fn combining(c: char) -> u8 {
    if is_assigned(c) {
        canonical_combining_class(c)
    } else {
        0
    }
}

/// `s[:n]`, counting characters
pub fn first(s: &str, n: usize) -> &str {
    s.char_indices()
        .nth(n)
        .and_then(|(end, _)| s.get(..end))
        .unwrap_or(s)
}
