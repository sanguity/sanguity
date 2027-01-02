//! Conditions and allergies: what the records say, as `server/problems.py` reads the problem list. A status is given as
//! the record words it.

use std::collections::HashSet;
use std::sync::LazyLock;

use indexmap::{IndexMap, IndexSet};
use pycompat::json::{Value, py_str};
use pycompat::re::{Flags, ReError, Regex};
use pycompat::text::{Major, casefold, first, is_space, join_words, lower, major, strip};

use crate::calc::units::{text_of, truthy};
use crate::import::clinical::{
    NKA_CODES, allergy_name, kinds, names_something, no_name, none_parts, only_none_said,
    says_more, says_none_known, spelled,
};
use crate::snapshot::records::{Map, Records};

type Pattern = LazyLock<Result<Regex, ReError>>;

fn pattern(source: &str) -> Result<Regex, ReError> {
    let flags = Flags {
        ignore_case: true,
        ..Flags::default()
    };
    Regex::new(source, flags)
}

static WRONG: Pattern = LazyLock::new(|| pattern("refuted|entered[ -]in[ -]error"));
static ENDED: Pattern = LazyLock::new(|| pattern("resolved|inactive"));
/// How bad the words say it is, each grade twice what 0.4.2 has, so that between two is a whole number
static SEVERITY: LazyLock<[(i32, Result<Regex, ReError>); 5]> = LazyLock::new(|| {
    [
        (14, pattern(r"\b(?:fatal|lethal)")),
        (12, pattern(r"\b(?:life[\s-]*threat)")),
        (10, pattern(r"\b(?:severe|serious|high)")),
        (6, pattern(r"\b(?:moderate|medium)")),
        (2, pattern(r"\b(?:mild|minor|low)")),
    ]
});
static CRITICALITY: LazyLock<[(i32, Result<Regex, ReError>); 2]> = LazyLock::new(|| {
    [
        (4, pattern(r"\b(?:high|crith)")),
        (2, pattern(r"\b(?:low|critl)")),
    ]
});
const SEVERE: i32 = 10;
static NOT: Pattern = LazyLock::new(|| pattern(r"\b(?:non|not|no|never|without)\b"));
/// Says nothing of how bad
static NO_WORD: Pattern = LazyLock::new(|| {
    pattern(
        r"unknown|unable to (?:assess|determine)|critu|unspecified|undetermined|not (?:known|recorded|specified|assessed|available|applicable)|no information|none|other|n/?a",
    )
});
static TAG: Pattern =
    LazyLock::new(|| pattern(r"\s*\((?:severity modifier|qualifier value|finding|disorder)\)\s*$"));
static OF_WHAT: Pattern = LazyLock::new(|| pattern(r"\b(?:severity|criticality|reaction)\b"));
static NONE_ALONE: Pattern = LazyLock::new(|| {
    pattern(
        "nka|nkda|nkfa|no(?: known)? (?:(?:drug|medication|medicine|food|environmental) )?allerg(?:y|ies)",
    )
});
static OF_ALL: Pattern = LazyLock::new(|| pattern(r"(?:no known allerg\w*|no allerg\w*|nka)"));
static LETTER: Pattern = LazyLock::new(|| pattern("[a-z]"));

fn matches(rx: &Pattern, words: &str) -> bool {
    rx.as_ref()
        .is_ok_and(|rx| matches!(rx.fullmatch(words), Ok(Some(_))))
}

fn found(rx: &Result<Regex, ReError>, words: &str) -> bool {
    rx.as_ref().is_ok_and(|rx| rx.is_match(words) == Ok(true))
}

/// `" ".join(str(v or "").split())`
fn text(v: Option<&Value>) -> String {
    join_words(&text_of(v))
}

fn get(p: &Map, key: &str) -> String {
    text(p.get(key))
}

/// `words` without `rx`'s matches
fn without(rx: &Pattern, words: &str) -> String {
    let cut = rx.as_ref().ok().and_then(|rx| rx.sub("", words, 0).ok());
    cut.unwrap_or_else(|| words.to_owned())
}

/// A severity's or criticality's words without what the code lists add: "Severe (severity modifier)" and "Severe
/// severity" are "Severe", "High criticality" and "CRITH" "High"
pub fn plain(words: &str) -> String {
    let mut words = join_words(&without(&TAG, &join_words(words)));
    let code = match casefold(&words).as_str() {
        "crith" => Some("High"),
        "critl" => Some("Low"),
        "critu" => Some("Unable to assess"),
        _ => None,
    };
    if let Some(code) = code {
        code.clone_into(&mut words);
    }
    let bare = join_words(&without(&OF_WHAT, &words));
    if bare.is_empty() { words } else { bare }
}

/// Twice the grade the words give; between two just under the worse. 0: they give none.
fn grade(words: &str, grades: &[(i32, Result<Regex, ReError>)]) -> i32 {
    let words = plain(words);
    if found(&NOT, &words) {
        return 0;
    }
    let got = grades.iter().filter(|(_, rx)| found(rx, &words));
    let (most, n) = got.fold((0, 0), |(most, n), (grade, _)| (most.max(*grade), n + 1));
    most - i32::from(n > 1)
}

/// Whether a severity's words say severe or worse
pub fn grave(severity: &str) -> bool {
    grade(severity, SEVERITY.as_slice()) >= SEVERE
}

/// Whether a criticality's words say high
pub fn high(criticality: &str) -> bool {
    grade(criticality, CRITICALITY.as_slice()) >= 4
}

/// Whether words say how bad, on either scale
pub fn graded(words: &str) -> bool {
    grade(words, SEVERITY.as_slice()) != 0 || grade(words, CRITICALITY.as_slice()) != 0
}

fn says_nothing_of_how_bad(words: &str) -> bool {
    matches(&NO_WORD, &plain(words).replace('-', " "))
}

/// Whether words can't be put in order beside ones that are [`graded`]
pub fn unranked(words: &str) -> bool {
    !graded(words) && !says_nothing_of_how_bad(words)
}

/// "also recorded as resolved (Hospital B)", for a listed allergy other records say has ended; else ""
pub fn ended_words(allergy: &Map) -> String {
    let Some(Value::Array(ended)) = allergy.get("ended") else {
        return String::new();
    };
    let each = ended.iter().filter_map(|pair| {
        let Value::Array(pair) = pair else {
            return None;
        };
        let (Some(Value::Str(words)), Some(Value::Array(sources))) = (pair.first(), pair.get(1))
        else {
            return None;
        };
        let sources: Vec<String> = sources.iter().map(py_str).collect();
        Some(if sources.is_empty() {
            words.clone()
        } else {
            format!("{words} ({})", sources.join(", "))
        })
    });
    let each: Vec<String> = each.collect();
    if each.is_empty() {
        return String::new();
    }
    format!("also recorded as {}", each.join(", "))
}

/// `words` cut to `most` characters, the last of them "…"
fn cut(words: &str, most: usize) -> String {
    if words.chars().nth(most).is_none() {
        return words.to_owned();
    }
    let head = first(words, most.saturating_sub(1));
    format!("{}…", head.trim_end_matches(is_space))
}

/// "No Known Allergies (noted: Hives with penicillin)": an allergy's name with why it's listed, the note cut to `most`
/// characters
pub fn noted(name: &str, note: &str, most: usize) -> String {
    if note.is_empty() {
        return name.to_owned();
    }
    format!("{name} (noted: {})", cut(note, most))
}

/// An allergy's reactions as a list: a text alone is one; any other kind, none
fn reactions(p: &Map) -> &[Value] {
    match p.get("reactions") {
        Some(Value::Array(told)) => told,
        Some(one @ Value::Str(s)) if !strip(s).is_empty() => std::slice::from_ref(one),
        _ => &[],
    }
}

/// Whether an allergy record gives a reaction, which "None", "No known reactions" and the like aren't
fn reacted(p: &Map) -> bool {
    reactions(p).iter().any(|r| says_more(&text(Some(r))))
}

/// Whether an allergy record says how bad it is: a severity, or a high criticality
fn says_how_bad(p: &Map) -> bool {
    let severity = plain(&get(p, "severity")).replace('-', " ");
    !severity.is_empty() && !matches(&NO_WORD, &severity) || high(&get(p, "criticality"))
}

/// Whether an allergy record says more than its substance does: in a note, a reaction not in the list, or a name that
/// isn't the substance's
fn beside(p: &Map) -> bool {
    let keys = [
        "note",
        "notes",
        "comment",
        "comments",
        "description",
        "reaction",
    ];
    let mut told: Vec<&Value> = keys.iter().filter_map(|k| p.get(k)).collect();
    if !matches!(p.get("reactions"), Some(Value::Array(_) | Value::Str(_))) {
        told.extend(p.get("reactions"));
    }
    let name = get(p, "name");
    let mut name = match name.strip_prefix("Allergy:") {
        Some(rest) => rest.trim_start_matches(is_space),
        None => &name,
    };
    let each: Vec<String> = reactions(p).iter().map(|r| text(Some(r))).collect();
    let each = each.join(", ");
    if !each.is_empty() {
        name = name.strip_suffix(&format!(" ({each})")).unwrap_or(name);
    }
    let more = |x: &Value| says_more(&text(Some(x)));
    casefold(name) != casefold(&get(p, "substance")) && says_more(name)
        || told.into_iter().any(|t| match t {
            Value::Array(items) => items.iter().any(more),
            one => more(one),
        })
}

fn nka_code(p: &Map) -> Option<&'static str> {
    let code = text_of(p.get("code"));
    NKA_CODES
        .iter()
        .find_map(|(c, words)| (*c == code).then_some(*words))
}

/// The words of a record that says only that no allergies are known, or "". One whose words say more, or that gives a
/// reaction, a severity, a note or the code of a substance, is an allergy's, listed in its own words.
fn says_none(p: &Map) -> String {
    let name = allergy_name(p);
    if reacted(p)
        || says_how_bad(p)
        || names_something(&text_of(p.get("code")), &text_of(p.get("system")))
        || beside(p)
    {
        return String::new();
    }
    let code = nka_code(p);
    if let Some(code) = code
        && (no_name(&name) || casefold(&name) == "nkfa" && none_kind(code) == "food")
    {
        return code.to_owned();
    }
    if !none_parts(&name).is_empty() {
        return name;
    }
    match code {
        Some(code) if name.chars().nth(200).is_none() && !only_none_said(&name).is_empty() => {
            code.to_owned()
        }
        _ => String::new(),
    }
}

/// What a record of none known is of, so that two of one kind are one line: food, drug, environment, all; else its
/// words
fn none_kind(words: &str) -> String {
    let words = spelled(words);
    if let [kind] = kinds(&words).as_slice() {
        return (*kind).to_owned();
    }
    let rest = OF_ALL
        .as_ref()
        .ok()
        .and_then(|rx| rx.match_start(&words).ok()?)
        .and_then(|m| words.get(m.span(0)?.1..));
    // what follows is the rest of a word, then no letter
    let of_all = rest.is_some_and(|rest| {
        let last = rest
            .char_indices()
            .rev()
            .find(|&(_, c)| found(&LETTER, c.encode_utf8(&mut [0; 4])))
            .map_or(0, |(at, c)| at + c.len_utf8());
        rest.get(..last)
            .is_some_and(|head| head.chars().all(pycompat::text::is_word))
    });
    if of_all {
        "all".to_owned()
    } else {
        casefold(&words)
    }
}

/// The note of a record that says none is known, where it says more than that: why it's listed; else ""
fn note_of(p: &Map) -> String {
    match p.get("note") {
        Some(note @ Value::Str(s)) if says_none_known(p) && says_more(&join_words(s)) => {
            text(Some(note))
        }
        _ => String::new(),
    }
}

/// Whether a record that says none is known is listed for something beside that, or though its words say so
pub fn listed_though_none_known(record: &Map) -> bool {
    says_none_known(record)
        && says_none(record).is_empty()
        && (!none_parts(&allergy_name(record)).is_empty()
            || reacted(record)
            || says_how_bad(record)
            || !note_of(record).is_empty())
}

fn is_allergy(p: &Map) -> bool {
    matches!(p.get("type"), Some(Value::Str(kind)) if kind == "Allergy")
}

/// The problem list's rows for the page: each allergy's whose words or code say that none is known with "noneKnown",
/// whether it says only that, and one that says more with its note as "noted". Any other has neither.
pub fn marked(rows: &[Value]) -> Vec<Value> {
    let mark = |row: &Value| {
        let Value::Object(p) = row else {
            return row.clone();
        };
        if !is_allergy(p) {
            return row.clone();
        }
        let mut p = p.clone();
        p.remove("noneKnown");
        p.remove("noted");
        let none = !says_none(&p).is_empty();
        let note = if none { String::new() } else { note_of(&p) };
        if !note.is_empty() {
            p.insert("noted", Value::Str(cut(&note, 160)));
        }
        if none || says_none_known(&p) {
            p.insert("noneKnown", Value::Bool(none));
        }
        Value::Object(p)
    };
    rows.iter().map(mark).collect()
}

/// Whether a record that doesn't say it is an allergy may be one all the same: its type is a code or no text, or it has
/// none (signs and blanks are none) and holds what only an allergy does
fn untyped_allergy(p: &Map) -> bool {
    let only = ["substance", "reactions", "criticality"];
    let holds = || only.iter().any(|&key| truthy(p.get(key)));
    match p.get("type") {
        None | Some(Value::Null) => holds(),
        // no letter and no number in it
        Some(Value::Str(kind))
            if !kind
                .chars()
                .any(|c| matches!(major(c), Major::L | Major::N)) =>
        {
            holds()
        }
        Some(Value::Str(kind)) => !kind.chars().any(char::is_alphabetic),
        Some(_) => true,
    }
}

/// The rows of the problem list that are objects
fn problems(records: &Records) -> impl Iterator<Item = &Map> {
    let rows = match records.rest.get("problems") {
        Some(Value::Array(rows)) => rows.as_slice(),
        _ => &[],
    };
    rows.iter().filter_map(|p| match p {
        Value::Object(p) => Some(p),
        _ => None,
    })
}

fn wrong(p: &Map) -> bool {
    matches(&WRONG, &get(p, "status"))
}

fn ended(p: &Map) -> bool {
    matches(&ENDED, &get(p, "status"))
}

/// Whether any record that isn't ended or taken back may be of an allergy: an allergy record that doesn't only say none
/// is known, or a condition named as one
pub fn has_allergy(records: &Records) -> bool {
    problems(records).any(|p| {
        !wrong(p)
            && !ended(p)
            && (is_allergy(p) || lower(&get(p, "name")).contains("allerg"))
            && says_none(p).is_empty()
    })
}

/// The SNOMED CT code for an allergy record whose whole words say none is known, of all kinds or of one; None where
/// they say anything else or more, or the record was taken back
pub fn none_code(record: &Map) -> Option<&'static str> {
    if says_none(record).is_empty() {
        return None;
    }
    let words = allergy_name(record);
    let parts = none_parts(&words);
    if parts.is_empty() || !parts.iter().all(|x| matches(&NONE_ALONE, x)) || wrong(record) {
        return None;
    }
    match none_kind(&words).as_str() {
        "all" => Some("716186003"),
        "drug" => Some("409137002"),
        "food" => Some("429625007"),
        "environment" => Some("428607008"),
        _ => None,
    }
}

/// What the records say there are no known allergies of, with the sources, one for each kind
pub fn none_known(records: &Records) -> Vec<(String, Vec<String>)> {
    let mut out: IndexMap<String, (String, IndexSet<String>)> = IndexMap::new();
    for p in problems(records) {
        if !is_allergy(p) || wrong(p) || ended(p) {
            continue;
        }
        let words = says_none(p);
        if words.is_empty() {
            continue;
        }
        let kind = none_kind(&words);
        let sources = &mut out.entry(kind).or_insert((words, IndexSet::new())).1;
        let source = get(p, "src");
        if !source.is_empty() {
            sources.insert(source);
        }
    }
    let listed =
        |(words, sources): (String, IndexSet<String>)| (words, sources.into_iter().collect());
    out.into_values().map(listed).collect()
}

/// What records say of how bad one thing is: words, their date, their source
type Said = Vec<(String, String, String)>;

/// The words given for one thing, each once, with their sources, newest first; the worst first
fn worst(mut said: Said, grades: &[(i32, Result<Regex, ReError>)]) -> Vec<(String, Vec<String>)> {
    // newest first, those of one day in their order
    said.sort_by(|a, b| b.1.cmp(&a.1));
    let mut out: IndexMap<String, (String, IndexSet<String>)> = IndexMap::new();
    for (words, _, source) in said {
        let key = casefold(&plain(&words).replace('-', " "));
        let sources = &mut out.entry(key).or_insert((words, IndexSet::new())).1;
        if !source.is_empty() {
            sources.insert(source);
        }
    }
    let mut out: Vec<(String, Vec<String>)> = out
        .into_values()
        .map(|(words, sources)| (words, sources.into_iter().collect()))
        .collect();
    out.sort_by_cached_key(|(words, _)| (-grade(words, grades), says_nothing_of_how_bad(words)));
    out
}

fn pairs(list: impl IntoIterator<Item = (String, Vec<String>)>) -> Value {
    let pair = |(words, sources): (String, Vec<String>)| {
        let sources = sources.into_iter().map(Value::Str).collect();
        Value::Array(vec![Value::Str(words), Value::Array(sources)])
    };
    Value::Array(list.into_iter().map(pair).collect())
}

/// One substance's records put together
#[derive(Default)]
struct Substance {
    name: String,
    reactions: Vec<String>,
    told: HashSet<String>,
    date: String,
    source: String,
    severity: Said,
    criticality: Said,
    notes: IndexSet<String>,
    ended: IndexMap<String, IndexSet<String>>,
    /// Whether a record that has ended gave something before any note was
    ended_first: bool,
}

impl Substance {
    fn add(&mut self, p: &Map, has_ended: bool) {
        for r in reactions(p) {
            let r = text(Some(r));
            if !r.is_empty() && self.told.insert(lower(&r)) {
                self.reactions.push(r);
            }
        }
        let note = note_of(p);
        if !note.is_empty() {
            self.notes.insert(note);
        }
        let date = text_of(p.get("date").filter(|v| truthy(Some(v))));
        let date = first(&date, 10);
        let source = get(p, "src");
        for (key, said) in [
            ("severity", &mut self.severity),
            ("criticality", &mut self.criticality),
        ] {
            let words = get(p, key);
            if !words.is_empty() {
                said.push((words, date.to_owned(), source.clone()));
            }
        }
        if has_ended {
            self.ended_first |= self.notes.is_empty();
            let status = lower(&get(p, "status"));
            let sources = self.ended.entry(status).or_default();
            if !source.is_empty() {
                sources.insert(source);
            }
            return;
        }
        if date > self.date.as_str() {
            date.clone_into(&mut self.date);
            if !source.is_empty() {
                self.source.clone_from(&source);
            }
        }
        if self.source.is_empty() {
            self.source = source;
        }
    }

    fn listed(self) -> Value {
        let severity = worst(self.severity, SEVERITY.as_slice());
        let criticality = worst(self.criticality, CRITICALITY.as_slice());
        let head = |words: &[(String, Vec<String>)]| {
            Value::Str(words.first().map_or_else(String::new, |w| w.0.clone()))
        };
        // one that can't be ranked beside the worst may be worse: its source is named too
        let mut sources = IndexSet::new();
        for words in [&severity, &criticality] {
            let worst_graded = words.first().is_some_and(|w| graded(&w.0));
            for (at, (said, from)) in words.iter().enumerate() {
                let Some(from) = from.first() else { continue };
                if at == 0 || worst_graded && unranked(said) {
                    sources.insert(from.as_str());
                }
            }
        }
        let sources: Vec<&str> = sources.into_iter().collect();
        let source = sources.join(", ");
        let source = if source.is_empty() {
            self.source
        } else {
            source
        };
        let mut out = Map::new();
        out.insert("name", Value::Str(self.name));
        let reactions = self.reactions.into_iter().map(Value::Str).collect();
        out.insert("reactions", Value::Array(reactions));
        out.insert("severity", head(&severity));
        out.insert("criticality", head(&criticality));
        out.insert("date", Value::Str(self.date));
        out.insert("src", Value::Str(source));
        let notes: Vec<String> = self.notes.into_iter().collect();
        let notes = (!notes.is_empty()).then(|| ("note", Value::Str(notes.join("; "))));
        let ended = self
            .ended
            .into_iter()
            .map(|(status, sources)| (status, sources.into_iter().collect()));
        let ended: Vec<(String, Vec<String>)> = ended.collect();
        let ended = (!ended.is_empty()).then(|| ("ended", pairs(ended)));
        let both = if self.ended_first {
            [ended, notes]
        } else {
            [notes, ended]
        };
        for (key, value) in both.into_iter().flatten() {
            out.insert(key, value);
        }
        let mut several = Map::new();
        for (key, words) in [("severity", severity), ("criticality", criticality)] {
            if words.len() > 1 {
                several.insert(key, pairs(words));
            }
        }
        if !several.is_empty() {
            out.insert("said", Value::Object(several));
        }
        Value::Object(out)
    }
}

/// The records' allergies, one for each substance, sorted by name. One whose records are all resolved or inactive is
/// left out; beside one that isn't, theirs count as well. Those that may be an allergy's and can't be listed as one
/// are counted in `passed`.
pub fn allergies(records: &Records) -> Allergies {
    let mut rows: Vec<(bool, &Map)> = problems(records)
        .filter(|p| is_allergy(p) && !wrong(p))
        .map(|p| (ended(p), p))
        .collect();
    rows.sort_by_key(|(ended, _)| *ended);
    let mut seen: IndexMap<String, Substance> = IndexMap::new();
    let mut passed = problems(records)
        .filter(|p| !is_allergy(p) && !wrong(p) && !ended(p) && untyped_allergy(p))
        .count();
    for (has_ended, p) in rows {
        if !says_none(p).is_empty() {
            continue;
        }
        let name = allergy_name(p);
        let key = lower(&name);
        passed += usize::from(name.is_empty() && !has_ended);
        if name.is_empty() || has_ended && !seen.contains_key(&key) {
            continue;
        }
        let substance = seen.entry(key).or_insert_with(|| Substance {
            name,
            ..Substance::default()
        });
        substance.add(p, has_ended);
    }
    let none = none_known(records);
    let last = none.len();
    let said = none.iter().enumerate().map(|(at, (words, sources))| {
        if at + 1 == last {
            words.clone()
        } else if sources.is_empty() {
            format!("{words} (as recorded)")
        } else {
            format!("{words} (as recorded by {})", sources.join(", "))
        }
    });
    let said: Vec<String> = said.collect();
    seen.sort_keys();
    Allergies {
        listed: seen.into_values().map(Substance::listed).collect(),
        none: said.join("; "),
        source: none.last().map_or_else(String::new, |n| n.1.join(", ")),
        passed,
    }
}

/// A status compared after normalising: case, hyphens and spaces aside
fn state(p: &Map) -> String {
    casefold(&get(p, "status").replace('-', " "))
}

const LEFT_OUT: [&str; 2] = ["entered in error", "refuted"];
const CURRENT: [&str; 4] = ["active", "recurrence", "relapse", ""];

/// Sources in the order seen, each once whatever its case
#[derive(Default)]
struct Sources {
    said: Vec<String>,
    seen: HashSet<String>,
}

impl Sources {
    fn add(&mut self, source: &str) {
        if !source.is_empty() && self.seen.insert(casefold(source)) {
            self.said.push(source.to_owned());
        }
    }
}

struct Condition {
    name: String,
    since: String,
    sources: Sources,
    said: IndexMap<String, (String, Sources)>,
}

/// How many records of a condition have no name to be listed by, those taken back aside
pub fn unnamed(records: &Records) -> usize {
    let listed = |p: &&Map| !is_allergy(p) && !LEFT_OUT.contains(&state(p).as_str());
    let nameless = |p: &&Map| get(p, "name").is_empty();
    problems(records).filter(listed).filter(nameless).count()
}

/// Every condition the records list `{name, status, since, source, active}`, current ones first, then by name. Merged
/// by name; where records disagree on the status, each is given with the sources that give it.
pub fn all(records: &Records) -> Vec<Value> {
    let mut seen: IndexMap<String, Condition> = IndexMap::new();
    for p in problems(records) {
        let name = get(p, "name");
        if is_allergy(p) || name.is_empty() {
            continue;
        }
        let state = state(p);
        if LEFT_OUT.contains(&state.as_str()) {
            continue;
        }
        let date = text_of(p.get("date"));
        let date = first(&date, 10);
        let source = get(p, "src");
        let c = seen.entry(casefold(&name)).or_insert_with(|| Condition {
            name,
            since: date.to_owned(),
            sources: Sources::default(),
            said: IndexMap::new(),
        });
        if !date.is_empty() && (c.since.is_empty() || date < c.since.as_str()) {
            date.clone_into(&mut c.since);
        }
        c.sources.add(&source);
        if !state.is_empty() {
            let said = c.said.entry(state);
            let said = said.or_insert_with(|| (get(p, "status"), Sources::default()));
            said.1.add(&source);
        }
    }
    let mut out: Vec<((bool, String), Value)> = seen
        .into_iter()
        .map(|(key, c)| {
            let mut said: Vec<(String, (String, Sources))> = c.said.into_iter().collect();
            said.sort_by_key(|(state, _)| !CURRENT.contains(&state.as_str()));
            let active = said
                .first()
                .is_none_or(|(state, _)| CURRENT.contains(&state.as_str()));
            let several = said.len() > 1;
            let status = said.into_iter().map(|(_, (words, sources))| {
                if several && !sources.said.is_empty() {
                    format!("{words} ({})", sources.said.join(", "))
                } else {
                    words
                }
            });
            let status: Vec<String> = status.collect();
            let mut condition = Map::new();
            condition.insert("name", Value::Str(c.name));
            condition.insert("status", Value::Str(status.join(", ")));
            condition.insert("since", Value::Str(c.since));
            condition.insert("source", Value::Str(c.sources.said.join(", ")));
            condition.insert("active", Value::Bool(active));
            ((!active, key), Value::Object(condition))
        })
        .collect();
    out.sort_by(|a, b| a.0.cmp(&b.0));
    out.into_iter().map(|(_, c)| c).collect()
}

/// The allergies listed, and what the records of none known say
#[derive(Default)]
pub struct Allergies {
    pub listed: Vec<Value>,
    /// The words of the records saying there are none; empty where none does
    pub none: String,
    /// The sources of the last of those
    pub source: String,
    /// The records that may be an allergy's and aren't listed for not saying of what, or that they are one
    pub passed: usize,
}

/// The type's name only: it holds what a record says
impl std::fmt::Debug for Allergies {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Allergies")
    }
}
