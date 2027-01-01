//! Allergies and intolerances: the entry of `problems` both record formats write, and the words and codes that say
//! none is known. The patterns matched are over at most 200 characters; what may be longer is read by hand.

use std::collections::HashSet;
use std::sync::LazyLock;

use indexmap::IndexMap;
use pycompat::json::{Object, Value, py_str};
use pycompat::re::{Flags, ReError, Regex};
use pycompat::text::{casefold, decimal, first, is_word, join_words, upper};

use super::{after, dated, folded, text};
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

/// The longest words read for whether they say none is known, in characters
const SHORT: usize = 200;

type Pattern = LazyLock<Result<Regex, ReError>>;

fn pattern(source: &str) -> Result<Regex, ReError> {
    let flags = Flags {
        ignore_case: true,
        ..Flags::default()
    };
    Regex::new(source, flags)
}

/// The kinds of allergy, all of them and those a label can name
const KIND: &str = "(?:drug|medication|medicine|food|environmental|medicinal|medical|latex|seasonal|contrast|insect)s?";
const BROAD: &str = "(?:drug|medication|medicine|food|environmental)s?";

/// Several of the kinds (a comma only in a list that ends in "or": "drug, latex allergy" may be one)
fn kinds_said() -> String {
    format!("{KIND}(?:(?:, {KIND})*,? (?:or|and|&) {KIND}|(?: ?/ ?{KIND})+)?")
}

fn broads_said() -> String {
    format!("{BROAD}(?:(?:, {BROAD})*,? (?:or|and|&) {BROAD}| ?/ ?{BROAD})?")
}

const ALLERGY: &str = "allerg(?:y|ies)(?:(?: (?:or|and|&) | ?/ ?)intolerances?)?";

/// Words that say only that none is known, of all kinds or of some, each part of them read alone
static NONE_SAID: Pattern = LazyLock::new(|| {
    let kinds = kinds_said();
    let what = "(?:allerg(?:y|ies)|intolerances?|sensitivit(?:y|ies)|adverse reactions?)";
    pattern(&format!(
        "nk[df]?a(?:(?:, ?| ?/ ?| and )nk[df]?a)*|no(?: known| current| active| reported| recorded| documented){{0,3}}\
         (?: {kinds})? {what}(?:(?: (?:or|and|&) | ?/ ?){what})?(?: to (?:any )?{kinds})?\
         (?: (?:on file|on record|known|reported|recorded|documented|at this time))?"
    ))
});

/// Other words that state none is known, also after a label. Those that say only that nobody wrote or said one
/// ("None recorded", "Denies allergies") are listed: what stood beside them may be lost.
static STATED: Pattern = LazyLock::new(|| {
    let (kinds, broads) = (kinds_said(), broads_said());
    pattern(&format!(
        "nk[df]?a(?:(?:, ?| ?/ ?| and )nk[df]?a)*|no known(?: history of)?\
         (?: (?:{kinds}|animal|hevea brasiliensis latex))? {ALLERGY}(?: to (?:any )?{broads})?\
         |no(?: {broads})? allerg(?:y|ies)|none known"
    ))
});

/// "Allergies: none known", "Drug allergies: NKDA"
static LABEL: Pattern = LazyLock::new(|| {
    let broads = broads_said();
    pattern(&format!("(?:known )?(?:{broads} )?{ALLERGY} ?: ?(?=\\S)"))
});

/// How words that say none is known start, where [`NONE_SAID`] is of all their parts
static NKA: Pattern = LazyLock::new(|| pattern(r"(?:no known|nka\b|nkda\b|no allerg)"));
static NONE_KNOWN: Pattern = LazyLock::new(|| pattern("none known"));
/// Says nothing by itself
static BESIDE: Pattern = LazyLock::new(|| pattern("situation|finding|confirmed|verified"));
static NO_NAME: Pattern = LazyLock::new(|| {
    pattern(r"\W*(?:(?:none(?: known)?|allerg(?:y|ies)|not on file|unknown|n/?a)\W*)?")
});
/// Says nothing beside a record of none known, also words that only name a kind
static SILENT: Pattern = LazyLock::new(|| {
    pattern(
        r"\W*(?:not specified|no(?: known)? reactions?|nkma|no active allergies|(?:drug|medication|medicine|food|environmental)(?: allerg(?:y|ies))?|other)\W*",
    )
});
static FOOD: Pattern = LazyLock::new(|| pattern(r"\b(?:food|nkfa)"));
static DRUG: Pattern = LazyLock::new(|| pattern(r"\b(?:drug|medic|nkda)"));
static ENVIRONMENT: Pattern = LazyLock::new(|| pattern(r"\b(?:environment)"));

/// Whether the whole of `words` is what `rx` says
fn all_of(rx: &Pattern, words: &str) -> bool {
    rx.as_ref()
        .is_ok_and(|rx| matches!(rx.fullmatch(words), Ok(Some(_))))
}

/// Where a match of `rx` at the start of `words` ends
fn starts(rx: &Pattern, words: &str) -> Option<usize> {
    let found = rx.as_ref().ok()?.match_start(words).ok()??;
    Some(found.span(0)?.1)
}

/// The kinds of allergy words name: food, drug, environment
pub fn kinds(words: &str) -> Vec<&'static str> {
    [
        ("food", &FOOD),
        ("drug", &DRUG),
        ("environment", &ENVIRONMENT),
    ]
    .into_iter()
    .filter(|(_, rx)| rx.as_ref().is_ok_and(|rx| rx.is_match(words) == Ok(true)))
    .map(|(kind, _)| kind)
    .collect()
}

fn short(words: &str) -> bool {
    words.chars().nth(SHORT).is_none()
}

/// Whether these words name nothing ("None", "Allergies", ""). Over 200 characters: no, unread.
pub fn no_name(words: &str) -> bool {
    short(words) && all_of(&NO_NAME, words)
}

/// Words with N.K.D.A. and the like as NKDA
pub fn spelled(words: &str) -> String {
    let mut out = String::with_capacity(words.len());
    let mut rest = words;
    let mut after_word = false;
    while let Some(c) = rest.chars().next() {
        if !after_word && let Some((kind, left)) = letters(rest) {
            out.push_str("nk");
            out.extend(kind);
            out.push('a');
            // what was replaced ends in the "a" or in the point after it
            let replaced = rest.get(..rest.len() - left.len()).unwrap_or_default();
            after_word = !replaced.ends_with('.');
            rest = left;
            continue;
        }
        out.push(c);
        after_word = is_word(c);
        rest = rest.get(c.len_utf8()..).unwrap_or_default();
    }
    out
}

/// "N.K.D.A." at the start of `s`: the letter for the kind, as written, and what follows
fn letters(s: &str) -> Option<(Option<char>, &str)> {
    let letter = |s: &'_ str, of: &[char]| {
        let c = s.chars().next().filter(|c| of.contains(&folded(*c)))?;
        Some(c)
    };
    // a letter, its point, perhaps a space: how many bytes that is
    let next = |s: &'_ str, of: &[char]| {
        let c = letter(s, of)?;
        let rest = s.get(c.len_utf8()..)?.strip_prefix('.')?;
        let rest = rest.strip_prefix(' ').unwrap_or(rest);
        Some((c, s.len() - rest.len()))
    };
    let (_, n) = next(s, &['n'])?;
    let s = s.get(n..)?;
    let (_, k) = next(s, &['k'])?;
    let mut s = s.get(k..)?;
    let mut kind = None;
    if let Some((c, length)) = next(s, &['d', 'f']) {
        kind = Some(c);
        s = s.get(length..)?;
    }
    let a = letter(s, &['a'])?;
    let s = s.get(a.len_utf8()..)?;
    if s.chars().next().is_some_and(is_word) {
        return None;
    }
    Some((kind, s.strip_prefix('.').unwrap_or(s)))
}

/// `words` cut at ".;:()[]", at a dash, and at " - "
fn parts(words: &str) -> impl Iterator<Item = &str> {
    let mut rest = Some(words);
    std::iter::from_fn(move || {
        let words = rest?;
        let cut = words.char_indices().find_map(|(at, c)| match c {
            '.' | ';' | ':' | '(' | ')' | '[' | ']' | '–' | '—' => Some((at, c.len_utf8())),
            ' ' if words.get(at..).is_some_and(|w| w.starts_with(" - ")) => Some((at, 3)),
            _ => None,
        });
        match cut {
            Some((at, length)) => {
                rest = words.get(at + length..);
                words.get(..at)
            }
            None => {
                rest = None;
                Some(words)
            }
        }
    })
}

/// The parts of `words` that say none is known by the pattern `none`, none where any of them says anything else.
/// "Confirmed" and the like count only straight after one that does: first, or after a label, they may be of an
/// allergy.
fn all_none(words: &str, none: &Pattern) -> Vec<String> {
    let mut out = Vec::new();
    // whether the part before says none is known
    let mut said = false;
    for part in parts(words) {
        let x = part.trim_matches([' ', ',']);
        if x.is_empty() {
            continue;
        }
        let now = all_of(none, x);
        if !now && !(said && all_of(&BESIDE, x)) {
            return Vec::new();
        }
        if now {
            out.push(x.to_owned());
        }
        said = now;
    }
    out
}

/// The parts of `words` that say only that none is known, none where any of them says anything else
pub fn only_none_said(words: &str) -> Vec<String> {
    all_none(words, &NONE_SAID)
}

/// The parts of `words` that state that no allergy is known, none where any of them says more, or none states that. A
/// label's kind is its value's too: "Drug allergies: NKFA" isn't one.
pub fn none_parts(words: &str) -> Vec<String> {
    if !short(words) {
        return Vec::new();
    }
    let words = join_words(words);
    if starts(&NKA, &words).is_some() {
        let out = all_none(&words, &NONE_SAID);
        if !out.is_empty() {
            return out;
        }
    }
    let words = spelled(&words);
    let (label, value) = starts(&LABEL, &words)
        .and_then(|end| words.split_at_checked(end))
        .unwrap_or(("", &words));
    let of = kinds(label);
    let out = all_none(value, &STATED);
    let other = out
        .first()
        .is_some_and(|said| kinds(said) != of && !all_of(&NONE_KNOWN, said));
    if !of.is_empty() && other {
        Vec::new()
    } else {
        out
    }
}

/// Whether `found` is in `s` at a place that `at` takes, given what is before and after it
fn found(s: &[char], word: &str, at: impl Fn(Option<char>, Option<char>) -> bool) -> bool {
    let length = word.chars().count();
    s.windows(length).enumerate().any(|(start, window)| {
        word.chars().eq(window.iter().copied())
            && at(
                start.checked_sub(1).and_then(|b| s.get(b).copied()),
                s.get(start + length).copied(),
            )
    })
}

fn anywhere(_: Option<char>, _: Option<char>) -> bool {
    true
}

/// `\b` on the side of a letter or digit: nothing of a word beyond it
fn apart(c: Option<char>) -> bool {
    !c.is_some_and(is_word)
}

/// Whether an OID starts here: no digit and no point before it
fn starts_oid(before: Option<char>) -> bool {
    !before.is_some_and(|c| c == '.' || decimal(c).is_some())
}

/// A code system's name, address or OID, as the letters of it compare
fn compared(system: &str) -> Vec<char> {
    system.chars().map(folded).collect()
}

fn is_snomed(s: &[char]) -> bool {
    found(s, "snomed", anywhere)
        || found(s, "2.16.840.1.113883.6.96", |b, a| {
            starts_oid(b) && apart(a)
        })
}

/// Whether the system is one that names drugs, foods, substances or diagnoses; a portal's own ids are in none of them
fn names_things(s: &[char]) -> bool {
    let plain = ["snomed", "rxnorm", "whocc", "fdasis", "multum"];
    let words = ["ndc", "atc", "unii", "fdb", "cvx", "air", "sct"];
    let begun = ["ndfrt", "ndf-rt", "medrt", "med-rt", "icd"];
    let joined = [
        "firstdatabank",
        "first databank",
        "firstdata bank",
        "first data bank",
        "medispan",
        "medi-span",
    ];
    plain.iter().chain(&joined).any(|w| found(s, w, anywhere))
        || words
            .iter()
            .any(|w| found(s, w, |b, a| apart(b) && apart(a)))
        || begun.iter().any(|w| found(s, w, |b, _| apart(b)))
        || found(s, "2.16.840.1.113883.6.", |b, _| starts_oid(b))
        || ["12.292", "4.9", "3.26.1"].iter().any(|end| {
            let oid = format!("2.16.840.1.113883.{end}");
            found(s, &oid, |b, a| starts_oid(b) && apart(a))
        })
}

fn none_code(code: &str) -> bool {
    NONE_CODES.contains(&code)
}

/// Whether a code beside a record's words names an allergy: one of a system of drugs, foods or substances that isn't
/// SNOMED CT's for none known
pub fn names_something(code: &str, system: &str) -> bool {
    let (code, system) = (join_words(code), compared(&join_words(system)));
    !code.is_empty() && names_things(&system) && !(none_code(&code) && is_snomed(&system))
}

/// `words` without "patient reports " or "patient reported " at their start
fn unreported(words: &str) -> &str {
    after(words, "patient report")
        .and_then(|rest| after(rest, "s ").or_else(|| after(rest, "ed ")))
        .unwrap_or(words)
}

/// Whether words beside a record of none known (a note, a reaction) say anything but that, or nothing
pub fn says_more(words: &str) -> bool {
    let joined = join_words(words);
    let words = unreported(&joined);
    !no_name(words)
        && !(short(words) && all_of(&SILENT, words))
        && none_parts(words).is_empty()
        // "NKA-NO KNOWN ALLERGIES"
        && none_parts(&words.replace('-', " - ")).is_empty()
}

/// `str(v or "")`
fn said_value(v: Option<&Value>) -> String {
    match v {
        None | Some(Value::Null | Value::Bool(false)) => String::new(),
        Some(Value::Int(n)) if n.to_f64() == Some(0.0) => String::new(),
        Some(Value::Float(x) | Value::Decimal(x, _)) if *x == 0.0 => String::new(),
        Some(Value::Array(a)) if a.is_empty() => String::new(),
        Some(Value::Object(o)) if o.is_empty() => String::new(),
        Some(v) => py_str(v),
    }
}

/// An allergy record's substance, else its name without "Allergy:"
pub fn allergy_name(p: &Object) -> String {
    let substance = join_words(&said_value(p.get("substance")));
    if !substance.is_empty() {
        return substance;
    }
    let name = join_words(&said_value(p.get("name")));
    match name.strip_prefix("Allergy:") {
        Some(rest) => rest.trim_start_matches(' ').to_owned(),
        None => name,
    }
}

/// Whether an allergy record's words or code say that none is known, whatever else it says
pub fn says_none_known(p: &Object) -> bool {
    let code = said_value(p.get("code"));
    !none_parts(&allergy_name(p)).is_empty() || NKA_CODES.iter().any(|(c, _)| *c == code)
}

/// The code systems a code with no words of its own is named by, never a bare OID
fn known_system(system: &str) -> Option<&str> {
    match system {
        "RxNorm" | "SNOMED CT" | "NDC" | "ATC" | "AIR" => Some(system),
        "ICD-10-CM"
        | "http://hl7.org/fhir/sid/icd-10-cm"
        | "urn:oid:2.16.840.1.113883.6.90"
        | "2.16.840.1.113883.6.90"
        | "ICD-10"
        | "http://hl7.org/fhir/sid/icd-10"
        | "urn:oid:2.16.840.1.113883.6.3"
        | "2.16.840.1.113883.6.3" => Some("ICD-10"),
        "http://fdasis.nlm.nih.gov" | "urn:oid:2.16.840.1.113883.4.9" | "2.16.840.1.113883.4.9" => {
            Some("UNII")
        }
        "urn:oid:2.16.840.1.113883.3.26.1.5" | "2.16.840.1.113883.3.26.1.5" => Some("NDF-RT"),
        _ => None,
    }
}

/// What a coding beside a record's words says: its display, whatever its system, else "Coded as RxNorm 7980" for a
/// system known by name; "" for a none-known code (its display is that code's in other words) and for one with
/// neither
pub fn second_code(shown: &str, code: &str, system: &str) -> String {
    let (system, code) = (join_words(system), join_words(code));
    if none_code(&code) && (system.is_empty() || is_snomed(&compared(&system))) {
        return String::new();
    }
    if !join_words(shown).is_empty() {
        return shown.to_owned();
    }
    match known_system(&system) {
        Some(known) if names_something(&code, &system) => format!("Coded as {known} {code}"),
        _ => String::new(),
    }
}

/// An allergy as an importer read it. Where its words or code say that none is known, the words its entry holds beside
/// them (`said`, read only as far as needed) that say more ([`says_more`]) are its note, each once, at most 500
/// characters, so it's listed and says why. What's already its substance or a reaction isn't said again. Any other
/// allergy, or one with nothing more, is as it was.
pub fn with_note<S: AsRef<str>>(mut p: Object, said: impl IntoIterator<Item = S>) -> Object {
    if !says_none_known(&p) {
        return p;
    }
    let reactions = match p.get("reactions") {
        Some(Value::Array(reactions)) => reactions.as_slice(),
        _ => &[],
    };
    let had: HashSet<String> = p
        .get("substance")
        .into_iter()
        .chain(reactions)
        .map(|x| casefold(&join_words(&said_value(Some(x)))))
        .collect();
    let mut out: IndexMap<String, String> = IndexMap::new();
    let mut size = 0;
    for x in said {
        let words = join_words(first(x.as_ref(), 2000));
        let words = first(&words, 500);
        let key = casefold(words);
        if !out.contains_key(&key) && !had.contains(&key) && says_more(words) {
            size += words.chars().count() + 2;
            out.insert(key, words.to_owned());
            if size > 500 {
                break;
            }
        }
    }
    if !out.is_empty() {
        let note = out.into_values().collect::<Vec<_>>().join("; ");
        p.insert("note", text(first(&note, 500)));
    }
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

/// With its first letter as a capital, hyphens as spaces
fn capital(s: &str) -> String {
    let s = join_words(s).replace('-', " ");
    let head = first(&s, 1);
    let rest = s.get(head.len()..).unwrap_or_default();
    format!("{}{rest}", upper(head))
}

/// An entry of `problems` for an allergy or intolerance: name "Allergy: <substance> (<reactions>)", type "Allergy",
/// and the parts as recorded
pub fn allergy(a: &Allergy, edition: Edition) -> Object {
    let mut substance = join_words(a.substance);
    if substance.is_empty() {
        "Allergy".clone_into(&mut substance);
    }
    let mut reactions: IndexMap<String, ()> = IndexMap::new();
    reactions.extend(
        a.reactions
            .iter()
            .map(|r| join_words(r))
            .filter(|r| !r.is_empty())
            .map(|r| (r, ())),
    );
    let reactions: Vec<String> = reactions.into_keys().collect();
    let mut name = format!("Allergy: {substance}");
    if !reactions.is_empty() {
        name = format!("{name} ({})", reactions.join(", "));
    }
    let date = a.date.filter(|date| !date.is_empty());
    let mut p = Object::from([
        ("name", text(name)),
        ("type", text("Allergy")),
        ("date", date.map_or(Value::Null, text)),
        ("status", text(join_words(a.status))),
        ("src", text(join_words(a.src))),
        ("substance", text(substance)),
    ]);
    if !reactions.is_empty() {
        p.insert(
            "reactions",
            Value::Array(reactions.into_iter().map(Value::Str).collect()),
        );
    }
    for (key, said) in [("severity", a.severity), ("criticality", a.criticality)] {
        let said = capital(said);
        if !said.is_empty() {
            p.insert(key, text(said));
        }
    }
    let code = join_words(a.code);
    if !code.is_empty() {
        let system = join_words(a.system);
        p.insert("code", text(code));
        let system = if system.is_empty() {
            Value::Null
        } else {
            text(system)
        };
        p.insert("system", system);
    }
    if let Some(part) = dated(date, a.written, edition) {
        p.insert("dated", text(part));
    }
    p
}
