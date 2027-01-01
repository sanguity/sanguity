//! What one record says of a medication: its day, its words, its end and, for a fill, its supply and whether its claim
//! was paid

use std::sync::OnceLock;

use pycompat::json::{Int, Value, py_str};
use pycompat::re::{Flags, Regex};
use pycompat::text::{decimal, first, join_words, lower, strip};

use crate::Edition;
use crate::snapshot::records::{Event, Map};

/// The statuses that say a medication stopped, in lower case
const STOPPED: [&str; 13] = [
    "stopped",
    "completed",
    "discontinued",
    "inactive",
    "ended",
    "cancelled",
    "canceled",
    "aborted",
    "entered in error",
    "not taken",
    "held",
    "on hold",
    "suspended",
];

pub(super) fn stopped(status: &str) -> bool {
    STOPPED.contains(&lower(status).as_str())
}

/// Whether Python takes the value for true
pub(in crate::meds) fn truthy(value: &Value) -> bool {
    match value {
        Value::Null => false,
        Value::Bool(b) => *b,
        Value::Int(n) => *n != Int::Small(0),
        Value::Float(x) | Value::Decimal(x, _) => *x != 0.0,
        Value::Str(s) => !s.is_empty(),
        Value::Array(items) => !items.is_empty(),
        Value::Object(map) => !map.is_empty(),
    }
}

/// `_text`: a text or a number as one line, "" for anything else
pub(super) fn said(value: Option<&Value>) -> String {
    match value {
        Some(Value::Str(s)) => join_words(s),
        Some(v @ (Value::Bool(_) | Value::Int(_) | Value::Float(_) | Value::Decimal(..))) => {
            join_words(&py_str(v))
        }
        _ => String::new(),
    }
}

/// `str(v or "")`
pub(in crate::meds) fn plain(value: Option<&Value>) -> String {
    value.filter(|v| truthy(v)).map(py_str).unwrap_or_default()
}

/// `_day`: the day a time starts with
pub(super) fn day_of(t: &str) -> Option<String> {
    let day: Vec<char> = t.chars().take(10).collect();
    let dated = day.len() == 10
        && day.iter().enumerate().all(|(at, &c)| match at {
            4 | 7 => c == '-',
            _ => decimal(c).is_some(),
        });
    dated.then(|| day.into_iter().collect())
}

struct Patterns {
    over: Regex,
    not_over: Regex,
    taken: Regex,
    phone_over: Regex,
    phone_taken: Regex,
}

const OVER: &str = concat!(
    r"(?<!not )\b(?:expired|finished|ended|completed?|discontinued|stopped|inactive|cancell?ed|suspended|terminated|on hold|paused|ceased|withdrawn|revoked)\b",
    r"|^(?:replaced|superseded|historical|removed|deleted|refused|declined|nullified)\b|^(?:discontinue|d/?c(?:'?d)?)$",
    r"|^(?:past|former|previous|old|done)(?:ly)?\b(?! due)|\b(?:taking|active|current) ?[:=] ?no\b",
    r"|\b(?:no longer|not|never)(?: currently| being)? (?:taking|taken|active|current|in use|using|used|needed|prescribed)\b",
);
const NOT_OVER: &str = concat!(
    r"\bnot yet \w+|\bnever (?:stopped|ended|paused)\b|\buntil (?:finished|completed?|stopped|ended)\b",
    r"|(?<!not )(?<!never )\b(?:resumed|restarted)(?: \w+){0,3}? after [^,;.]*",
);
const TAKEN: &str = r"\bstill (?:being )?(?:taking|taken|active|current|in use|using|used)\b";
const PHONE_OVER: &str = concat!(
    r"(?<!not )\b(?:expired|finished|ended|completed|discontinued|stopped|inactive|cancell?ed|suspended|on hold)\b|^(?:past|former|previous|old|done)(?:ly)?\b(?! due)",
    r"|\b(?:no longer|not|never)(?: currently| being)? (?:taking|taken|active|current|in use|using|used|needed)\b",
);
const PHONE_TAKEN: &str =
    r"^(?:active|current|taking|ongoing)|\b(?:still|until|not yet|never (?:stopped|ended))\b";

/// None only where a pattern isn't one, which the tests hold them all to being
fn patterns() -> Option<&'static Patterns> {
    static PATTERNS: OnceLock<Option<Patterns>> = OnceLock::new();
    PATTERNS
        .get_or_init(|| {
            let any_case = Flags {
                ignore_case: true,
                ..Flags::default()
            };
            let new = |pattern, flags| Regex::new(pattern, flags).ok(); // weakened: a bad pattern leaves none, and the tables differ
            Some(Patterns {
                over: new(OVER, any_case)?,
                not_over: new(NOT_OVER, any_case)?,
                taken: new(TAKEN, any_case)?,
                phone_over: new(PHONE_OVER, any_case)?,
                phone_taken: new(PHONE_TAKEN, any_case)?,
            })
        })
        .as_ref()
}

// A status is read 200 characters at most, so a search is never given up.
fn found(pattern: &Regex, text: &str) -> bool {
    matches!(pattern.search(text), Ok(Some(_)))
}

/// Whether a listing's status says that it's over, in `STOPPED`'s words or others ("Expired", "No longer taking"): not
/// one with no status, nor with words nobody knows. A phone reads them by its own. `says_over`.
pub fn says_over(status: &str, edition: Edition) -> bool {
    if stopped(status) {
        return true;
    }
    let Some(patterns) = patterns() else {
        return false;
    };
    let read = first(status, 200);
    match edition {
        Edition::Phone => found(&patterns.phone_over, read) && !found(&patterns.phone_taken, read),
        Edition::Server => {
            let words = join_words(&read.replace('-', " "));
            stopped(&words)
                || patterns
                    .not_over
                    .sub("", &words, 0)
                    .is_ok_and(|left| found(&patterns.over, &left))
                    && !found(&patterns.taken, &words)
        }
    }
}

/// The end a listing's record gives, as it's written, none with none. A day of the year 1 is some portals' "none":
/// another that's given counts before it, and with it alone there's an end only where the status says it's over.
/// `given_end`.
pub fn given_end(detail: Option<&Map>, event: &Event, edition: Edition) -> Option<Value> {
    let of = |key: &str| detail.and_then(|d| d.get(key)).cloned();
    let given: Vec<Value> = [
        of("end"),
        of("stop"),
        event.get("end").map(|v| v.into_owned()),
    ]
    .into_iter()
    .flatten()
    .filter(truthy)
    .collect();
    let real = given.iter().find(|&v| !py_str(v).starts_with("0001-"));
    if let Some(end) = real {
        return Some(end.clone());
    }
    let status = said(detail.and_then(|d| d.get("status")));
    given
        .into_iter()
        .next()
        .filter(|_| says_over(&status, edition))
}

/// `SUPPLY`: the first number of one to four digits before "-day supply"
fn supply_said(text: &str) -> Option<i64> {
    text.match_indices("-day supply").find_map(|(at, _)| {
        let head = text.get(..at)?;
        let digits: Vec<u8> = head.chars().rev().map_while(decimal).take(5).collect();
        (1..=4)
            .contains(&digits.len())
            .then(|| digits.iter().rev().fold(0, |n, &d| n * 10 + i64::from(d)))
    })
}

/// A fill's days' supply, as its record or its line gives it: `_supply`
pub fn supply_days(detail: Option<&Map>, event: &Event) -> Option<Value> {
    for key in ["daysSupply", "supply"] {
        match detail.and_then(|d| d.get(key)) {
            Some(v @ Value::Int(Int::Small(n))) if *n > 0 => return Some(v.clone()),
            Some(v @ Value::Int(Int::Big(n))) if !n.starts_with('-') => return Some(v.clone()),
            Some(v @ (Value::Float(x) | Value::Decimal(x, _))) if *x > 0.0 && x.is_finite() => {
                return Some(v.clone());
            }
            Some(Value::Str(s)) => {
                let s = strip(s);
                if !s.is_empty()
                    && s.len() <= 4
                    && s.bytes().all(|b| b.is_ascii_digit())
                    && let Ok(n) = s.parse()
                {
                    return Some(Value::Int(Int::Small(n)));
                }
            }
            _ => {}
        }
    }
    let sub = event.get("sub");
    supply_said(&plain(sub.as_deref())).map(|n| Value::Int(Int::Small(n)))
}

/// Why a pharmacy claim wasn't paid: "replaced" (a later claim replaced it), "denied" (its status says so), else none.
/// Only a claim's detail: a dispense or a typed fill is never void. `_void`.
pub(super) fn void(detail: Option<&Map>) -> Option<&'static str> {
    let of = |key: &str| detail.and_then(|d| d.get(key));
    if !matches!(of("type"), Some(Value::Str(kind)) if kind == "claim") {
        return None;
    }
    // `i` matches the dotted and the dotless one too
    let status = lower(&said(of("status")).replace(['\u{130}', '\u{131}'], "i"));
    if of("replacedBy").is_some_and(truthy) || status.contains("replaced") {
        return Some("replaced");
    }
    ["denied", "rejected", "not covered"]
        .iter()
        .any(|word| status.contains(word))
        .then_some("denied")
}
