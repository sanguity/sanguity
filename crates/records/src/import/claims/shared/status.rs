//! What a claim's status says, and which claims the insurer voided or cancelled

use std::collections::HashSet;

use pycompat::json::{Value, py_str};
use pycompat::text::is_word;

use super::truthy;

/// Whether `c` is the lower-case letter `l` to Python's `re.I`
fn same_letter(c: char, l: char) -> bool {
    c.to_ascii_lowercase() == l || (l == 'i' && matches!(c, 'İ' | 'ı')) || (l == 's' && c == 'ſ')
}

/// What follows `word` where `text` starts with it in any case
fn after<'a>(text: &'a str, word: &str) -> Option<&'a str> {
    let mut chars = text.chars();
    for l in word.chars() {
        if !same_letter(chars.next()?, l) {
            return None;
        }
    }
    Some(chars.as_str())
}

/// Whether `text` starts with one of `words` with no letter or digit right after it
fn starts_with_word(text: &str, words: &[&str]) -> bool {
    words
        .iter()
        .any(|w| after(text, w).is_some_and(|rest| !rest.chars().next().is_some_and(is_word)))
}

const VOIDED: [&str; 4] = ["void", "voided", "canceled", "cancelled"];

const PENDING: [&str; 19] = [
    "pend",
    "pending",
    "pended",
    "processing",
    "inprocess",
    "in process",
    "in-process",
    "inprogress",
    "in progress",
    "in-progress",
    "inreview",
    "in review",
    "in-review",
    "under review",
    "received",
    "submitted",
    "open",
    "not processed",
    "not yet processed",
];

/// 0 pending, 1 decided or not said, 2 voided or cancelled
pub fn stage(status: &Value) -> u8 {
    if !truthy(status) {
        return 1;
    }
    let said = py_str(status).replace('_', " ");
    let word = said.trim_start_matches(|c| !is_word(c));
    if starts_with_word(word, &VOIDED) {
        2
    } else if starts_with_word(word, &PENDING) {
        0
    } else {
        1
    }
}

/// Whether the status says the claim was denied
pub(in crate::import::claims) fn says_denied(status: &Value) -> bool {
    let said = py_str(status);
    said.char_indices().any(|(at, _)| {
        let rest = said.get(at..).unwrap_or_default();
        ["denied", "rejected", "not covered"]
            .iter()
            .any(|w| after(rest, w).is_some())
    })
}

/// An amount as a set holds it: 0.0 and -0.0 are one, and none is none
pub(super) type Amount = Option<u64>;

pub(super) fn amount_of(x: Option<f64>) -> Amount {
    x.map(|x| if x == 0.0 { 0 } else { x.to_bits() })
}

pub(super) const ZERO: Amount = Some(0);

/// What a file's negative rows take back
#[derive(Default)]
pub struct TakenBack(HashSet<(String, Amount, Amount)>);

/// The (day, billed, owe) that the negative rows of `rows` take back, their signs turned
pub fn negatives<'a>(
    rows: impl IntoIterator<Item = (&'a str, Option<f64>, Option<f64>)>,
) -> TakenBack {
    let turned = |x: Option<f64>| amount_of(Some(-x.unwrap_or_default()));
    let taken = rows.into_iter().filter_map(|(day, billed, owe)| {
        let negative = |x: Option<f64>| x.unwrap_or_default() < 0.0;
        (negative(billed) || negative(owe)).then(|| (day.to_owned(), turned(billed), turned(owe)))
    });
    TakenBack(taken.collect())
}

pub(super) fn owed(billed: Option<f64>, owe: Option<f64>) -> bool {
    billed.unwrap_or_default() >= 0.0 && owe.unwrap_or_default() >= 0.0
}

/// Whether the status says the insurer voided or cancelled the claim, so that its amounts aren't owed: not one whose
/// amounts the file takes back itself
pub fn voided(
    status: &Value,
    day: &str,
    billed: Option<f64>,
    owe: Option<f64>,
    taken_back: &TakenBack,
) -> bool {
    stage(status) == 2
        && owed(billed, owe)
        && !taken_back
            .0
            .contains(&(day.to_owned(), amount_of(billed), amount_of(owe)))
}
