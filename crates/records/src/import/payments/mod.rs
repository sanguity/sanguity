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

use std::collections::BTreeMap;

use pycompat::json::Value;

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

// ------------------------------------------------------------------ texts

/// A text from a file, safe to keep and show: no control, format, direction or unassigned character, runs of spaces
/// one space, at most `most` characters
pub fn clean(_text: &str, _most: usize) -> String {
    String::new()
}

/// A payee's or memo's text with each run of 9 or more digits "…" and its last four; spaces, dashes and minus signs
/// may stand between the digits
pub fn masked(_text: &str) -> String {
    String::new()
}

/// An account's name with each run of 5 or more digits "…" and its last four; anything that is no letter or digit may
/// stand between the digits
pub fn masked_account(_text: &str) -> String {
    String::new()
}

/// Lower-cased, every run of what is no letter or digit one space, trimmed
pub fn even(_text: &str) -> String {
    String::new()
}

/// Whether `word` starts a word of `text`, case and punctuation ignored
pub fn hits(_text: &str, _word: &str) -> bool {
    false
}

/// What a payment was for: its category as written where it is one of the Costs page's or names a premium; else the
/// first kind whose words the category, memo or payee holds; else medical bills
pub fn group_of(_category: &str, _texts: &[&str]) -> String {
    String::new()
}

// ------------------------------------------------------------------ what is offered

/// The care words, then the profile's own, that start a word of some of the texts given, each with how many
pub struct Suggestions;

impl Suggestions {
    pub fn new(_hints: &[String]) -> Suggestions {
        Suggestions
    }

    /// How many words are looked for in each text
    pub fn words(&self) -> usize {
        0
    }

    pub fn text(&mut self, _text: &str) {}

    /// `{"label", "of", "suggested": [{"word", "n"}]}`, commonest first
    pub fn offered(self) -> Value {
        Value::Null
    }
}

/// [`Suggestions`] of the texts
pub fn suggest<'a>(_texts: impl IntoIterator<Item = &'a str>, _hints: &[String]) -> Value {
    Value::Null
}

/// A list to choose from: names with how many rows each, commonest first, the first [`MAX_OFFERED`], and how many
/// more there are. `labels`: a name's own words, where it has some.
pub fn offer<'a>(
    _key: &str,
    _label: &str,
    _counts: impl IntoIterator<Item = (&'a str, usize)>,
    _labels: &BTreeMap<String, String>,
) -> Value {
    Value::Null
}

/// What a first read offers: the row count, the dates' span, the lists, switches and words
pub fn choices<'a>(
    _total: usize,
    _days: impl IntoIterator<Item = &'a str>,
    _lists: Vec<Value>,
    _flags: Vec<Value>,
    _words: Value,
) -> Value {
    Value::Null
}

/// What a read with a choice did, in counts only; `left_out` those above none
pub fn applied(_choice: Value, _read: usize, _kept: usize, _left_out: &[(usize, &str)]) -> Applied {
    Applied::new(Value::Null)
}

/// Whether a row is chosen: a name of it in a chosen list (`values`: each list's key with the row's names), or a chosen
/// word starting a word of its text
pub fn picked(_choice: &Value, _values: &[(&str, &[&str])], _text: &str) -> bool {
    false
}

// ------------------------------------------------------------------ rows

/// Source keys for rows without an id of their own: the same payment twice gets ":2", ":3"...
pub struct Keys;

impl Keys {
    pub fn new(_name: &'static str) -> Keys {
        Keys
    }

    pub fn key(&mut self, _fields: &[&str]) -> String {
        String::new()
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
pub fn payment(_row: Payment, _keys: &mut Keys) -> Option<Value> {
    None
}

/// The warning for a file whose chosen payments are mostly money in, two or more of them
pub fn mostly_refunds(_payments: &[Value]) -> Option<crate::import::Warning> {
    None
}
