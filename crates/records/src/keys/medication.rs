//! The key of a medication's name, `med_key` in `server/medications.py`: the words before its strength or form, lower
//! case, and for a combination each ingredient's, sorted and joined by `-`.
//!
//! What it gives is frozen. A name that gets another key loses what is stored under the old one. The one time the Python
//! changed the rule it had to move what was saved (`rekey_old`; the older rule, `_old_key`, isn't here). Keys are
//! stored:
//!
//! - in the sealed `body` of `med_entries` (`key`: the person's changes to a medication) and of `med_reminders`,
//!   `med_doses` and `med_supply` (`med`);
//! - in what undoes a rename, the key before and after of each row moved: `edits.value.moved` for the person's own, and
//!   `sync_changes.previous.moved` for one a source made;
//! - on a phone, in the note kept with an import for its undo (`imports.note`: what it moved, what each row was set on,
//!   and rows it replaced or removed);
//! - in exports' `data.json`: `medEntries`, `reminders`, `doses` and `supply`, which are read back and kept as they are.
//!   A rename's `moved` is written there too, and dropped when read.
//!
//! Python's function takes any value, as `str(name or "")`, and `medications.renames` passes it a record's title as it
//! is. This one takes text: a caller with a title that isn't (`5`, `["x"]`) has to make it text as Python does first,
//! nothing for a value that is false, else `pycompat::json::py_str`.
//!
//! Python finds its parts with `re` patterns. Here they are a scanner of their own, so that there is no step limit to
//! run into and no length of name that takes more than its share. Each function says which pattern it is.

use pycompat::text::{decimal, is_space, is_word, join_words, lower};

/// The words for a strength or a form that end a name (`_FORM`)
pub(crate) const FORM: [&str; 28] = [
    "tab",
    "tabs",
    "tablet",
    "tablets",
    "cap",
    "caps",
    "capsule",
    "capsules",
    "oral",
    "solution",
    "injection",
    "suspension",
    "cream",
    "ointment",
    "patch",
    "inhaler",
    "er",
    "xr",
    "sr",
    "dr",
    "hcl",
    "hydrochloride",
    "sodium",
    "calcium",
    "potassium",
    "mg",
    "mcg",
    "ml",
];
/// What a later ingredient has none of its own of, beside [`FORM`] (`_FORM_WORD`)
const AMOUNTS: [&str; 5] = ["meq", "unit", "units", "iu", "g"];
/// The units a later ingredient may be joined to; no two of them can match at one place in front of a `-` or `/`
const JOINED_UNITS: [&str; 8] = ["mg", "mcg", "ml", "meq", "g", "units", "unit", "iu"];
/// What after a joined unit makes it a denominator (`_DENOM`), beside a word starting `actuat` or `inh`
const DENOMINATORS: [&str; 19] = [
    "hr", "hrs", "hours", "hour", "h", "doses", "dose", "day", "kg", "puffs", "puff", "sprays",
    "spray", "ml", "l", "g", "gm", "grams", "gram",
];

/// `medications.med_key(name)`
pub fn med_key(name: &str) -> String {
    let name = join_words(name);
    let chars: Vec<char> = name.chars().collect();
    let mut parts = parts(&chars).0;
    if parts.is_empty() {
        return lower(&name);
    }
    parts.sort();
    without_letter_hyphens(&parts.join("-"))
}

fn at(text: &[char], i: usize) -> Option<char> {
    text.get(i).copied()
}

/// The character before place `i`
fn before(text: &[char], i: usize) -> Option<char> {
    i.checked_sub(1).and_then(|i| at(text, i))
}

/// The first place from `i` on whose character isn't `of`
fn past(text: &[char], mut i: usize, of: impl Fn(char) -> bool) -> usize {
    while at(text, i).is_some_and(&of) {
        i += 1;
    }
    i
}

/// The letter a to z that `c` is to a pattern with `re.I`: its capital is it, and so are `İ` and `ı` for i, `ſ` for s
/// and the Kelvin sign for k
fn letter(c: char) -> Option<char> {
    match c {
        '\u{130}' | '\u{131}' => Some('i'),
        '\u{17f}' => Some('s'),
        '\u{212a}' => Some('k'),
        c => c.is_ascii_alphabetic().then(|| c.to_ascii_lowercase()),
    }
}

fn is_letter(c: char) -> bool {
    letter(c).is_some()
}

fn is_digit(c: char) -> bool {
    decimal(c).is_some()
}

/// Whether `word` stands at place `i`, to a pattern with `re.I`
fn stands(text: &[char], i: usize, word: &str) -> bool {
    word.chars()
        .enumerate()
        .all(|(n, w)| at(text, i + n).and_then(letter) == Some(w))
}

/// Whether `word` stands at place `i` with no more of a word after it
fn is_whole(text: &[char], i: usize, word: &str) -> bool {
    stands(text, i, word) && !at(text, i + word.len()).is_some_and(is_word)
}

/// Where the match of `_CUT` that begins at `i` ends: a bracket, a digit that isn't part of a name, or a form word
fn cut_at(text: &[char], i: usize) -> Option<usize> {
    let c = at(text, i)?;
    let last = before(text, i);
    if c == '(' || c == '[' {
        return Some(i + 1);
    }
    if is_digit(c) {
        // (?<![a-z\d-])\d(?!\d*-[a-z]): only a number's first digit gets to read to the number's end
        if !last.is_some_and(|c| is_letter(c) || is_digit(c) || c == '-') {
            let end = past(text, i + 1, is_digit);
            if !(at(text, end) == Some('-') && at(text, end + 1).is_some_and(is_letter)) {
                return Some(i + 1);
            }
        }
        // (?<=[a-z]{2})\d
        let two = i.checked_sub(2).and_then(|i| at(text, i));
        return (last.is_some_and(is_letter) && two.is_some_and(is_letter)).then_some(i + 1);
    }
    // \b(?:FORM)\b: each is letters only, so it has to be all of a word
    if last.is_some_and(is_word) {
        return None;
    }
    FORM.iter()
        .find(|word| is_whole(text, i, word))
        .map(|word| i + word.len())
}

/// `_head`: the words before a text's strength or form, and where those begin. A form word the text starts with is one
/// of its words.
pub(crate) fn head(text: &[char]) -> (Vec<String>, usize) {
    let mut i = 0;
    while i < text.len() {
        let Some(end) = cut_at(text, i) else {
            i += 1;
            continue;
        };
        let found = words(text.get(..i).unwrap_or_default());
        // only the first form word can have no words before it: it is one of the next one's
        if found.is_empty() && at(text, i).is_some_and(is_letter) {
            i = end;
            continue;
        }
        return (found, i);
    }
    (words(text), text.len())
}

/// `_words`: every `\d+-[a-z][a-z'-]*|[a-z][a-z'-]*\d*` of the text in lower case, without the `-` and `'` it ends in
fn words(text: &[char]) -> Vec<String> {
    let low: Vec<char> = lower(&text.iter().collect::<String>()).chars().collect();
    let found = word_spans(&low).into_iter().map(|(from, to)| {
        let word: String = low.get(from..to).unwrap_or_default().iter().collect();
        word.trim_end_matches(['-', '\'']).to_owned()
    });
    found.collect()
}

/// Where each match of [`words`]'s pattern stands in a text already in lower case
pub(crate) fn word_spans(low: &[char]) -> Vec<(usize, usize)> {
    let small = |c: char| c.is_ascii_lowercase();
    let inner = |c: char| c.is_ascii_lowercase() || c == '\'' || c == '-';
    let mut found = Vec::new();
    let mut i = 0;
    while let Some(c) = at(low, i) {
        let end = if small(c) {
            past(low, past(low, i + 1, inner), is_digit)
        } else if is_digit(c) {
            // (?<!\d) holds at the number's first digit only, so what fails there is passed over whole
            let digits = past(low, i + 1, is_digit);
            if !(at(low, digits) == Some('-') && at(low, digits + 1).is_some_and(small)) {
                i = digits;
                continue;
            }
            past(low, digits + 2, inner)
        } else {
            i += 1;
            continue;
        };
        found.push((i, end));
        i = end;
    }
    found
}

/// `_AND.split(text)` without what is before the first match: what follows each `" / "`, `" + "` or unit joined to a
/// later ingredient
fn later_ingredients(text: &[char]) -> Vec<&[char]> {
    let mut cuts = Vec::new();
    // where the run of [a-z\s-] that was last read ends
    let mut run = 0;
    let mut i = 0;
    while i < text.len() {
        match and_at(text, i, &mut run) {
            Some(end) => {
                cuts.push((i, end));
                i = end;
            }
            None => i += 1,
        }
    }
    cuts.iter()
        .enumerate()
        .map(|(n, &(_, from))| {
            let to = cuts.get(n + 1).map_or(text.len(), |&(start, _)| start);
            text.get(from..to).unwrap_or_default()
        })
        .collect()
}

/// Where the match of `_AND` that begins at `i` ends
fn and_at(text: &[char], i: usize, run: &mut usize) -> Option<usize> {
    let space = |i| at(text, i).is_some_and(is_space);
    if space(i) && matches!(at(text, i + 1), Some('/' | '+')) && space(i + 2) {
        return Some(i + 3);
    }
    if before(text, i).is_some_and(is_letter) {
        return None;
    }
    let joint = |unit_end: usize| {
        let mark = past(text, unit_end, is_space);
        matches!(at(text, mark), Some('-' | '/')).then(|| past(text, mark + 1, is_space))
    };
    let next = if at(text, i) == Some('%') {
        joint(i + 1)
    } else {
        JOINED_UNITS
            .iter()
            .filter(|unit| stands(text, i, unit))
            .find_map(|unit| joint(i + unit.len()))
    }?;
    // (?=(?!(?:DENOM)\b)[a-z][a-z\s-]*\d): a word with a strength of its own
    if !at(text, next).is_some_and(is_letter) || is_denominator(text, next) {
        return None;
    }
    // every place in a run has the run's end, so it is read once however many units are in it
    if next >= *run {
        *run = past(text, next, |c| is_letter(c) || is_space(c) || c == '-');
    }
    at(text, *run).is_some_and(is_digit).then_some(next)
}

fn is_denominator(text: &[char], i: usize) -> bool {
    stands(text, i, "actuat")
        || stands(text, i, "inh")
        || DENOMINATORS.iter().any(|word| is_whole(text, i, word))
}

/// `_parts(name)`: the name of each ingredient, none where there is none before the strength, and where the strength or
/// form begins
pub(crate) fn parts(name: &[char]) -> (Vec<String>, usize) {
    let (first, cut) = head(name);
    if first.is_empty() {
        return (Vec::new(), cut);
    }
    let mut parts = vec![first.join(" ")];
    for segment in later_ingredients(name.get(cut..).unwrap_or_default()) {
        let words = head(segment).0;
        let of_its_own =
            |word: &String| !FORM.contains(&word.as_str()) && !AMOUNTS.contains(&word.as_str());
        if words.iter().any(of_its_own) {
            parts.push(words.join(" "));
        }
    }
    // [a-z]{4,}-[a-z]{4,}, the whole of a part, is two ingredients
    let long = |half: &str| half.len() >= 4 && half.bytes().all(|b| b.is_ascii_lowercase());
    let mut split = Vec::with_capacity(parts.len());
    for part in parts {
        match part.split_once('-') {
            Some((one, other)) if long(one) && long(other) => {
                split.extend([one.to_owned(), other.to_owned()]);
            }
            _ => split.push(part),
        }
    }
    (split, cut)
}

/// `re.sub(r"\b([a-z])-(\d)", r"\1\2", key)`: b-12 is b12
fn without_letter_hyphens(key: &str) -> String {
    let chars: Vec<char> = key.chars().collect();
    let joins = |i: usize| {
        at(&chars, i) == Some('-')
            && before(&chars, i).is_some_and(|c| c.is_ascii_lowercase())
            && !i
                .checked_sub(2)
                .and_then(|i| at(&chars, i))
                .is_some_and(is_word)
            && at(&chars, i + 1).is_some_and(is_digit)
    };
    chars
        .iter()
        .enumerate()
        .filter(|&(i, _)| !joins(i))
        .map(|(_, &c)| c)
        .collect()
}
