//! Payments from budget and bank files (0.4.2's `_payments`): what is offered to choose rows by, a choice read back,
//! the texts of a row as they are kept, and the payment made of them.
//!
//! A payment's key is made of its payee, account and memo with long numbers masked ([`masked`], [`masked_account`]),
//! character for character as 0.4.2 masks them.

pub mod choice;
pub mod csv;
pub mod firefly;
pub mod ofx;
pub mod ofx_read;
pub mod qif;
mod refusal;
mod words;

use std::collections::{BTreeMap, HashSet};

use pycompat::json::{Int, Object, Value};
use pycompat::number::{format_fixed, round_to};
use pycompat::text::{decimal, is_space, is_word, lower};

use crate::import::claims::amount;
use crate::keys::source::{Field, Repeats, hash_a, payment_text};
use choice::Applied;

pub use choice::check;
pub use refusal::PaymentsRefusal;

/// Rows of an upload an importer reads that holds to a number of them (a spreadsheet doesn't)
pub const MAX_ROWS: usize = 50_000;
/// Names offered in one list, and chosen from it
pub const MAX_OFFERED: usize = 500;
pub const MAX_WORDS: usize = 60;
pub const MAX_WORD: usize = 40;
pub const MAX_HINTS: usize = 30;
pub const NAME_MAX: usize = 120;
pub const PAYEE_MAX: usize = 200;
pub const MEMO_MAX: usize = 500;
pub const ACCOUNT_MAX: usize = 120;
/// The choice's switch by which every row of a spreadsheet is care
pub const ALL: &str = "all";
/// A payment's key as releases up to 0.3 made it: found as here already by, never saved
pub const BEFORE: &str = "before";
/// Amounts as an earlier release read them, of a record whose key holds them: never saved
pub const REREAD: &str = "reread";

/// Merchant category codes that name care
pub const CARE_CODES: [&str; 17] = [
    "4119", "5047", "5122", "5912", "5975", "5976", "8011", "8021", "8031", "8041", "8042", "8043",
    "8049", "8050", "8062", "8071", "8099",
];

/// Payee words that name care
pub const CARE_WORDS: [&str; 11] = [
    "pharmacy",
    "dental",
    "dentist",
    "medical",
    "clinic",
    "hospital",
    "optometr",
    "urgent care",
    "lab",
    "physical therapy",
    "orthodont",
];

/// The legend of the payee words offered
pub const WORDS_LABEL: &str = "Payees with these words";

/// What a payment was for, as the Costs page's records name it
const KNOWN: [&str; 7] = [
    "Medical bills",
    "Pharmacy",
    "Health insurance premiums",
    "Dental",
    "Vision",
    "Equipment & supplies",
    "Other medical",
];

// ------------------------------------------------------------------ texts

/// A text from a file, safe to keep and show: no control, format, direction or unassigned character, runs of spaces
/// one space, at most `most` characters
pub fn clean(text: &str, most: usize) -> String {
    payment_text(text, most)
}

/// `text` with each run of at least `least` digits, up to 3 of `separator` between two of them, written as "…" and
/// its last four. The runs are found in the text as [`clean`] keeps it; where there is none the text is as given.
fn masking(text: &str, least: usize, separator: fn(char) -> bool) -> String {
    let kept = clean(text, usize::MAX);
    let digit = |c: char| decimal(c).is_some();
    let mut out = String::with_capacity(kept.len());
    let mut masked = false;
    let mut rest = kept.as_str();
    while let Some(c) = rest.chars().next() {
        if !digit(c) {
            out.push(c);
            rest = rest.get(c.len_utf8()..).unwrap_or_default();
            continue;
        }
        // the run: a digit, then any number of times up to three separators and a digit
        let mut end = c.len_utf8();
        let mut digits = 1_usize;
        let mut gap = 0;
        for (at, next) in rest.char_indices().skip(1) {
            if digit(next) {
                end = at + next.len_utf8();
                digits += 1;
                gap = 0;
            } else if gap < 3 && separator(next) {
                gap += 1;
            } else {
                break;
            }
        }
        let (run, after) = rest.split_at_checked(end).unwrap_or((rest, ""));
        if digits >= least {
            masked = true;
            out.push('…');
            let last = run.chars().filter(|&c| digit(c));
            out.extend(last.skip(digits.saturating_sub(4)));
        } else {
            out.push_str(run);
        }
        rest = after;
    }
    if masked { out } else { text.to_owned() }
}

/// A payee's or memo's text with each run of 9 or more digits "…" and its last four; spaces, dashes and minus signs
/// may stand between the digits
pub fn masked(text: &str) -> String {
    masking(text, 9, |c| {
        is_space(c) || matches!(c, '-' | '\u{2010}'..='\u{2015}' | '\u{2212}')
    })
}

/// An account's name with each run of 5 or more digits "…" and its last four; anything that is no letter or digit may
/// stand between the digits
pub fn masked_account(text: &str) -> String {
    masking(text, 5, |c| c == '_' || !is_word(c))
}

/// Lower-cased, every run of what is no letter or digit one space, trimmed
pub fn even(text: &str) -> String {
    let lowered = lower(text);
    let mut out = String::with_capacity(lowered.len());
    for word in lowered.split(|c| c == '_' || !is_word(c)) {
        if word.is_empty() {
            continue;
        }
        if !out.is_empty() {
            out.push(' ');
        }
        out.push_str(word);
    }
    out
}

/// A word as it is looked for in texts that [`spaced`] has evened: none for one with no letter or digit
fn needle(word: &str) -> Option<String> {
    let word = even(word);
    (!word.is_empty()).then(|| format!(" {word}"))
}

/// A text evened, with a space before it, so that a [`needle`] finds only the starts of words
fn spaced(text: &str) -> String {
    format!(" {}", even(text))
}

/// Whether `word` starts a word of `text`, case and punctuation ignored
pub fn hits(text: &str, word: &str) -> bool {
    needle(word).is_some_and(|needle| spaced(text).contains(&needle))
}

/// What a payment was for: its category as written where it is one of the Costs page's or names a premium; else the
/// first kind whose words the category, memo or payee holds; else medical bills
pub fn group_of(category: &str, texts: &[&str]) -> String {
    if !category.is_empty() {
        let lowered = lower(category);
        let known = KNOWN.iter().find(|known| lower(known) == lowered);
        if known.is_some() || words::has(category, &["premium"]) {
            return known.map_or(category, |k| k).to_owned();
        }
    }
    let given: Vec<&str> = [category]
        .iter()
        .chain(texts)
        .copied()
        .filter(|t| !t.is_empty())
        .collect();
    let t = given.join(" ");
    let premium = words::anywhere(&t, |rest, starts| {
        let Some(rest) = words::after(rest, "insurance").filter(|_| starts) else {
            return false;
        };
        let between = rest.trim_start_matches(|c| is_space(c) || c == '-');
        between.len() < rest.len() && words::after(between, "premium").is_some()
    });
    let rx = || {
        words::anywhere(&t, |rest, starts| {
            starts && words::after(rest, "rx").is_some_and(words::ends)
        })
    };
    let group = if premium {
        "Health insurance premiums"
    } else if words::has(&t, &["pharm", "prescription", "drug"]) || rx() {
        "Pharmacy"
    } else if words::has(&t, &["dental", "dentist", "orthodont"]) {
        "Dental"
    } else if words::has(
        &t,
        &[
            "vision",
            "optic",
            "optometr",
            "eyecare",
            "eye care",
            "glasses",
            "contact lens",
        ],
    ) {
        "Vision"
    } else if words::has(&t, &["equipment", "supplies", "supply", "device"]) {
        "Equipment & supplies"
    } else {
        "Medical bills"
    };
    group.to_owned()
}

// ------------------------------------------------------------------ what is offered

fn count(n: usize) -> Value {
    Value::Int(Int::Small(i64::try_from(n).unwrap_or(i64::MAX)))
}

fn text(s: &str) -> Value {
    Value::Str(s.to_owned())
}

fn object<const N: usize>(pairs: [(&'static str, Value); N]) -> Value {
    Value::Object(pairs.into_iter().collect())
}

/// The care words, then the profile's own, that start a word of some of the texts given, each with how many
pub struct Suggestions {
    /// Each word as offered, as looked for, and in how many texts it was found
    words: Vec<(String, String, usize)>,
    of: usize,
}

impl Suggestions {
    pub fn new(hints: &[String]) -> Suggestions {
        let mut seen = HashSet::new();
        let hints = hints.iter().take(MAX_HINTS).map(String::as_str);
        let words = CARE_WORDS.into_iter().chain(hints).filter_map(|word| {
            let word = clean(word, MAX_WORD);
            let needle = needle(&word)?;
            seen.insert(needle.clone()).then_some((word, needle, 0))
        });
        Suggestions {
            words: words.collect(),
            of: 0,
        }
    }

    /// How many words are looked for in each text
    pub fn words(&self) -> usize {
        self.words.len()
    }

    pub fn text(&mut self, text: &str) {
        self.of += 1;
        let spaced = spaced(text);
        for (_, needle, n) in &mut self.words {
            *n += usize::from(spaced.contains(needle.as_str()));
        }
    }

    /// `{"label", "of", "suggested": [{"word", "n"}]}`, commonest first
    pub fn offered(self) -> Value {
        let mut found: Vec<(String, usize)> = self
            .words
            .into_iter()
            .filter(|(_, _, n)| *n > 0)
            .map(|(word, _, n)| (word, n))
            .collect();
        found.sort_by(|a, b| b.1.cmp(&a.1).then_with(|| a.0.cmp(&b.0)));
        let found = found
            .iter()
            .map(|(word, n)| object([("word", text(word)), ("n", count(*n))]));
        object([
            ("label", text(WORDS_LABEL)),
            ("of", count(self.of)),
            ("suggested", Value::Array(found.collect())),
        ])
    }
}

/// [`Suggestions`] of the texts
pub fn suggest<'a>(texts: impl IntoIterator<Item = &'a str>, hints: &[String]) -> Value {
    let mut out = Suggestions::new(hints);
    texts.into_iter().for_each(|t| out.text(t));
    out.offered()
}

/// A list to choose from: names with how many rows each, commonest first, the first [`MAX_OFFERED`], and how many
/// more there are. `labels`: a name's own words, where it has some.
pub fn offer<'a>(
    key: &str,
    label: &str,
    counts: impl IntoIterator<Item = (&'a str, usize)>,
    labels: &BTreeMap<String, String>,
) -> Value {
    let mut merged: BTreeMap<String, usize> = BTreeMap::new();
    for (name, n) in counts {
        let name = clean(name, NAME_MAX);
        if !name.is_empty() {
            *merged.entry(name).or_default() += n;
        }
    }
    // the names come in order, and a stable sort keeps it among those of one count
    let mut ranked: Vec<(String, usize)> = merged.into_iter().collect();
    ranked.sort_by_key(|(_, n)| std::cmp::Reverse(*n));
    let more = ranked.len().saturating_sub(MAX_OFFERED);
    let items = ranked.iter().take(MAX_OFFERED).map(|(name, n)| {
        let mut item: Object = [("name", text(name)), ("n", count(*n))]
            .into_iter()
            .collect();
        if let Some(own) = labels.get(name).filter(|own| !own.is_empty()) {
            item.insert("label", text(&clean(own, NAME_MAX)));
        }
        Value::Object(item)
    });
    object([
        ("key", text(key)),
        ("label", text(label)),
        ("items", Value::Array(items.collect())),
        ("more", count(more)),
    ])
}

/// Whether a text is a day written as a year, month and day
fn is_day(s: &str) -> bool {
    s.len() == 10
        && s.bytes().enumerate().all(|(at, b)| match at {
            4 | 7 => b == b'-',
            _ => b.is_ascii_digit(),
        })
}

/// What a first read offers: the row count, the dates' span, the lists, switches and words
pub fn choices<'a>(
    total: usize,
    days: impl IntoIterator<Item = &'a str>,
    lists: Vec<Value>,
    flags: Vec<Value>,
    words: Value,
) -> Value {
    let (mut from, mut to): (Option<&str>, Option<&str>) = (None, None);
    for day in days.into_iter().filter(|d| is_day(d)) {
        from = Some(from.map_or(day, |x| x.min(day)));
        to = Some(to.map_or(day, |x| x.max(day)));
    }
    let day = |d: Option<&str>| d.map_or(Value::Null, text);
    object([
        ("total", count(total)),
        ("from", day(from)),
        ("to", day(to)),
        ("lists", Value::Array(lists)),
        ("flags", Value::Array(flags)),
        ("words", words),
    ])
}

/// What a read with a choice did, in counts only; `left_out` those above none
pub fn applied(choice: Value, read: usize, kept: usize, left_out: &[(usize, &str)]) -> Applied {
    let left_out = left_out
        .iter()
        .filter(|(n, _)| *n > 0)
        .map(|&(n, what)| object([("n", count(n)), ("what", text(what))]));
    Applied::new(object([
        ("applied", choice),
        ("read", count(read)),
        ("kept", count(kept)),
        ("left_out", Value::Array(left_out.collect())),
    ]))
}

/// The words of a choice; those that are no text name nothing
fn chosen_words(choice: &Object) -> impl Iterator<Item = &str> {
    let words = match choice.get("words") {
        Some(Value::Array(words)) => words.as_slice(),
        _ => &[],
    };
    words.iter().filter_map(|word| match word {
        Value::Str(word) => Some(word.as_str()),
        _ => None,
    })
}

/// The words of a choice as they are looked for
fn needles(choice: &Object) -> Vec<String> {
    chosen_words(choice).filter_map(needle).collect()
}

/// Whether one of a row's names is in a chosen list
fn listed(choice: &Object, values: &[(&str, &[&str])]) -> bool {
    values.iter().any(|(key, names)| {
        let Some(Value::Array(chosen)) = choice.get(key) else {
            return false;
        };
        chosen
            .iter()
            .any(|x| matches!(x, Value::Str(x) if names.contains(&x.as_str())))
    })
}

/// Whether a row is chosen: a name of it in a chosen list (`values`: each list's key with the row's names), or a chosen
/// word starting a word of its text
pub fn picked(choice: &Value, values: &[(&str, &[&str])], text: &str) -> bool {
    let Value::Object(choice) = choice else {
        return false;
    };
    listed(choice, values) || chosen_words(choice).any(|word| hits(text, word))
}

// ------------------------------------------------------------------ rows

/// Source keys for rows without an id of their own: the same payment twice gets ":2", ":3"...
pub struct Keys {
    name: &'static str,
    repeats: Repeats,
}

impl Keys {
    pub fn new(name: &'static str) -> Keys {
        Keys {
            name,
            repeats: Repeats::default(),
        }
    }

    pub fn key(&mut self, fields: &[&str]) -> String {
        let fields: Vec<Field> = fields.iter().map(|f| Field::Text(f)).collect();
        self.repeats.next(hash_a(self.name, &fields))
    }
}

/// A row of a payments file, as an importer has it
#[derive(Clone, Copy, Default)]
pub struct Payment<'a> {
    pub d: &'a str,
    pub payee: &'a str,
    pub amount: f64,
    pub account: &'a str,
    pub memo: &'a str,
    pub category: &'a str,
    /// "HSA" or "FSA", where the file says it
    pub hsa: Option<&'a str>,
    /// The format's own source key, used as given; none, or an empty one, and one is made of the row
    pub key: Option<&'a str>,
}

/// One payment in the shape the importers return; none where the amount isn't a usable number
pub fn payment(row: Payment, keys: &mut Keys) -> Option<Value> {
    if !row.amount.is_finite() || amount::too_much(row.amount) {
        return None;
    }
    let payee = clean(row.payee, PAYEE_MAX);
    let account = clean(row.account, ACCOUNT_MAX);
    let memo = clean(row.memo, MEMO_MAX);
    let group = group_of(&clean(row.category, NAME_MAX), &[&memo, &payee]);
    let key = match row.key.filter(|k| !k.is_empty()) {
        Some(key) => key.to_owned(),
        None => keys.key(&[row.d, &payee, &format_fixed(row.amount, 2), &account, &memo]),
    };
    let mut out: Object = [
        ("d", text(row.d)),
        ("payee", Value::Str(payee)),
        ("group", Value::Str(group)),
        ("amount", Value::Float(round_to(row.amount, 2))),
        ("account", Value::Str(account)),
        ("memo", Value::Str(memo)),
        ("est", Value::Bool(false)),
        ("key", Value::Str(key)),
    ]
    .into_iter()
    .collect();
    if let Some(hsa) = row.hsa.filter(|h| !h.is_empty()) {
        out.insert("hsa", text(hsa));
    }
    Some(Value::Object(out))
}

/// The warning for a file whose chosen payments are mostly money in, two or more of them
pub fn mostly_refunds(payments: &[Value]) -> Option<crate::import::Warning> {
    let money_in = |p: &&Value| match p {
        Value::Object(p) => matches!(p.get("amount"), Some(Value::Float(x)) if *x < 0.0),
        _ => false,
    };
    let n = payments.iter().filter(money_in).count();
    if n < 2 || n * 2 <= payments.len() {
        return None;
    }
    Some(crate::import::Warning::Check(format!(
        "{n} of the {} payments chosen are money in by this file's signs, so they're counted as refunds. Some cards \
         write what you paid that way: if these are payments, cancel this file and use the card's CSV download, whose \
         review can turn the signs.",
        payments.len()
    )))
}
