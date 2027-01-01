//! Words found in a text as Python's patterns find them with case ignored, each search written out: the texts of a
//! spreadsheet's cells aren't cut to a length first

use pycompat::text::is_word;

/// A character as it is compared with the ASCII letters of a word: the long s is an s, the dotted and dotless i are
/// an i and the Kelvin sign is a k
fn fold(c: char) -> char {
    match c {
        'ſ' => 's',
        'İ' | 'ı' => 'i',
        '\u{212a}' => 'k',
        other => other.to_ascii_lowercase(),
    }
}

/// What follows `word`, written in small letters, where `text` starts with it
pub(super) fn after<'a>(text: &'a str, word: &str) -> Option<&'a str> {
    let mut chars = text.chars();
    for want in word.chars() {
        if fold(chars.next()?) != want {
            return None;
        }
    }
    Some(chars.as_str())
}

/// What follows the first of `words` that `text` starts with
pub(super) fn after_any<'a>(text: &'a str, words: &[&str]) -> Option<&'a str> {
    words.iter().find_map(|word| after(text, word))
}

/// Whether no word goes on where `rest` begins
pub(super) fn ends(rest: &str) -> bool {
    !rest.chars().next().is_some_and(is_word)
}

/// Whether `found` holds at some place of `text`: it is given what follows the place, and whether no word is under way
/// there
pub(super) fn anywhere(text: &str, mut found: impl FnMut(&str, bool) -> bool) -> bool {
    let mut starts = true;
    text.char_indices().any(|(at, c)| {
        let here = found(text.get(at..).unwrap_or_default(), starts);
        starts = !is_word(c);
        here
    })
}

/// Whether `text` holds one of `words`, wherever it is
pub(super) fn has(text: &str, words: &[&str]) -> bool {
    anywhere(text, |rest, _| after_any(rest, words).is_some())
}

/// Whether a word of `text` starts with one of `words`
pub(super) fn starts_word(text: &str, words: &[&str]) -> bool {
    anywhere(text, |rest, starts| {
        starts && after_any(rest, words).is_some()
    })
}
