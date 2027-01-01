//! Allergies and intolerances: the entry of `problems` both record formats write, and the words and codes that say
//! none is known. The patterns matched are over at most 200 characters; what may be longer is read by hand.

use pycompat::json::Object;

use crate::Edition;

/// SNOMED CT's codes for none known, each in words for a record whose own don't say it
pub const NKA_CODES: &[(&str, &str)] = &[
    ("716186003", "No known allergies"),
    ("409137002", "No known drug allergies"),
    ("429625007", "No known food allergies"),
    ("428607008", "No known environmental allergies"),
];

/// SNOMED CT's codes for none known: those of [`NKA_CODES`], and its other ones (its older one for any, latex,
/// animals, insects), which name no allergy either
pub const NONE_CODES: &[&str] = &[
    "716186003",
    "409137002",
    "429625007",
    "428607008",
    "160244002",
    "716184000",
    "1003774007",
    "716220001",
    "428197003",
];

/// The kinds of allergy words name: food, drug, environment
pub fn kinds(words: &str) -> Vec<&'static str> {
    Vec::new()
}

/// Whether these words name nothing ("None", "Allergies", ""). Over 200 characters: no, unread.
pub fn no_name(words: &str) -> bool {
    false
}

/// Words with N.K.D.A. and the like as NKDA
pub fn spelled(words: &str) -> String {
    words.to_owned()
}

/// The parts of `words` that say only that none is known, none where any of them says anything else
pub fn only_none_said(words: &str) -> Vec<String> {
    Vec::new()
}

/// The parts of `words` that state that no allergy is known, none where any of them says more, or none states that. A
/// label's kind is its value's too: "Drug allergies: NKFA" isn't one.
pub fn none_parts(words: &str) -> Vec<String> {
    Vec::new()
}

/// Whether a code beside a record's words names an allergy: one of a system of drugs, foods or substances that isn't
/// SNOMED CT's for none known
pub fn names_something(code: &str, system: &str) -> bool {
    false
}

/// Whether words beside a record of none known (a note, a reaction) say anything but that, or nothing
pub fn says_more(words: &str) -> bool {
    false
}

/// An allergy record's substance, else its name without "Allergy:"
pub fn allergy_name(p: &Object) -> String {
    String::new()
}

/// Whether an allergy record's words or code say that none is known, whatever else it says
pub fn says_none_known(p: &Object) -> bool {
    false
}

/// What a coding beside a record's words says: its display, whatever its system, else "Coded as RxNorm 7980" for a
/// system known by name; "" for a none-known code (its display is that code's in other words) and for one with
/// neither
pub fn second_code(shown: &str, code: &str, system: &str) -> String {
    String::new()
}

/// An allergy as an importer read it. Where its words or code say that none is known, the words its entry holds beside
/// them (`said`, read only as far as needed) that say more ([`says_more`]) are its note, each once, at most 500
/// characters, so it's listed and says why. What's already its substance or a reaction isn't said again. Any other
/// allergy, or one with nothing more, is as it was.
pub fn with_note<S: AsRef<str>>(p: Object, said: impl IntoIterator<Item = S>) -> Object {
    p
}

/// What a record says of one allergy or intolerance, as text; empty for what it doesn't say
#[derive(Clone, Copy, Default)]
pub struct Allergy<'a> {
    pub substance: &'a str,
    pub reactions: &'a [String],
    /// Of the reaction: "Mild", "Moderate", "Severe"
    pub severity: &'a str,
    /// The risk the record gives: "High", "Low"
    pub criticality: &'a str,
    pub status: &'a str,
    pub date: Option<&'a str>,
    pub src: &'a str,
    /// The substance's code and its system
    pub code: &'a str,
    pub system: &'a str,
    /// Its date as the file has it: one without a day is kept beside `date` by the phone app ([`dated`])
    pub written: &'a str,
}

/// An entry of `problems` for an allergy or intolerance: name "Allergy: <substance> (<reactions>)", type "Allergy",
/// and the parts as recorded
pub fn allergy(a: &Allergy, edition: Edition) -> Object {
    Object::new()
}
