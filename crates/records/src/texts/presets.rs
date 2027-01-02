//! Presets for conditions (server/presets.py): what "Start from a condition" offers a profile, and the conditions its
//! problem list names

use std::collections::HashMap;
use std::sync::{Arc, OnceLock};

use indexmap::IndexMap;
use pycompat::json::{Object, Value, truthy};
use pycompat::re::{Flags, Regex};
use pycompat::text::{is_space, lower, strip};

use crate::assemble::Assembled;
use crate::calc::person;
use crate::costs::claims::said_or_empty;
use crate::error::{Limit, LogicError, Table};
use crate::labs::map::lab_names;
use crate::labs::names::LabNames;
use crate::snapshot::ctx::{Ctx, Viewer};
use crate::snapshot::records::{Map, Records, Series};
use crate::snapshot::shelf::Presets;

const UNREAD: LogicError = LogicError::Unreadable(Table("condition-presets.json"));
const PATTERN: LogicError = LogicError::TooMuch(Limit::RegexSteps);

/// A preset's home readings: its name, what the page calls it, the Overview tile and the visit summary's section
const HOME: [(&str, &str, Option<&str>, &str); 5] = [
    ("bp", "Blood pressure at home", Some("bp"), "home_bp"),
    (
        "glucose",
        "Blood glucose at home",
        Some("glucose"),
        "glucose",
    ),
    (
        "temp",
        "Body temperature at home",
        Some("temp"),
        "temperature",
    ),
    ("oxygen", "Blood oxygen at home", None, "oxygen"),
    ("weight", "Weight and BMI", None, "bmi"),
];
const ADULT_AGE: i64 = 18;
/// A problem no longer current
const ENDED: [&str; 6] = [
    "resolved",
    "inactive",
    "entered-in-error",
    "refuted",
    "ended",
    "completed",
];
/// A problem named by more characters is never offered: a problem list's names are short
const READ: usize = 500;

const ICD10: [&str; 8] = [
    "icd-10-cm",
    "icd-10",
    "http://hl7.org/fhir/sid/icd-10-cm",
    "http://hl7.org/fhir/sid/icd-10",
    "2.16.840.1.113883.6.90",
    "2.16.840.1.113883.6.3",
    "urn:oid:2.16.840.1.113883.6.90",
    "urn:oid:2.16.840.1.113883.6.3",
];
const SNOMED: [&str; 5] = [
    "snomed ct",
    "snomed",
    "http://snomed.info/sct",
    "2.16.840.1.113883.6.96",
    "urn:oid:2.16.840.1.113883.6.96",
];
const ICD_FAMILY: [&str; 5] = ["Z80", "Z81", "Z82", "Z83", "Z84"];
const ICD_PAST: [&str; 6] = ["Z85", "Z86", "Z87", "Z92", "Z94", "Z98"];

/// The patterns a problem's words are read by
struct Patterns {
    /// Someone else's condition, never read
    family: Regex,
    /// A remission negated, or "out of remission"
    not_yet: Regex,
    past: Regex,
    /// Every ICD-10-CM code whose title says in remission
    remission: Regex,
    icd: Regex,
}

fn patterns() -> Result<&'static Patterns, LogicError> {
    static PATTERNS: OnceLock<Option<Patterns>> = OnceLock::new();
    let made = PATTERNS.get_or_init(|| {
        let new = |pattern: &str| {
            let flags = Flags {
                ascii: false,
                ignore_case: false,
                multiline: false,
                dotall: false,
                verbose: false,
            };
            Regex::new(pattern, flags).ok()
        };
        let neg = r"(?:not|without|never|no|failed(?: to)?|failure to|unable to|(?:did|does|has|have|had|is|was|were)n['\u2019]t)";
        let fill = concat!(
            r"(?:yet|having|have|has|had|been|achieved?|achieving|attain(?:ed|ing)?|reach(?:ed|ing)?|in|a|complete|full|partial|or|sustained|early|to",
            r"|longer|currently|clinical|hematologic|haematologic|molecular)",
        );
        let not_yet = format!(
            r"(?<![a-z0-9])(?:{neg}(?:\s+{fill})*\s+remission|remission(?:\s+(?:was|has|had|is|been))*\s+(?:not|never)(?:\s+(?:yet|been))*\s+(?:achieved|attained|reached|obtained)|(?P<still>{neg}(?:\s+[a-z'\u2019]+){{0,3}}\s+)?out\s+of\s+remission)(?![a-z0-9])"
        );
        Some(Patterns {
            family: new(
                r"(?<![a-z0-9])(?:fam(?:ily|\.)?[\s-]*(?:history|histories|hist\.?|hx|h/o)|fhx)(?![a-z0-9])",
            )?,
            not_yet: new(&not_yet)?,
            past: new(
                r"(?<![a-z0-9])(?:remission|history of|h/o|hx|resolved|status post|s/p)(?![a-z0-9])",
            )?,
            remission: new(
                r"^(?:C8[1-35][0-9A-Z]A|C84[0-689A-Z]A|C847B|C8[68][0-9]1|C9[0-5][0-9A-Z]1|E11A|F1[0-689][129]1$|F172[0-9]1|F30[34]$|F317|F32[45]$|F334|F50(?:0[12]4|25|814)|F64A)",
            )?,
            icd: new(r"^[A-TV-Z][0-9][0-9A-Z][0-9A-Z]{0,4}\Z")?,
        })
    });
    made.as_ref().ok_or(PATTERN)
}

fn object(value: &Value) -> Result<&Object, LogicError> {
    match value {
        Value::Object(map) => Ok(map),
        _ => Err(UNREAD),
    }
}

fn field<'a>(map: &'a Object, key: &str) -> Result<&'a Value, LogicError> {
    map.get(key).ok_or(UNREAD)
}

fn text(value: &Value) -> Result<&str, LogicError> {
    match value {
        Value::Str(text) => Ok(text),
        _ => Err(UNREAD),
    }
}

/// The texts of a list; none for what is no list of them
fn texts(value: Option<&Value>) -> impl Iterator<Item = &str> {
    let items = match value {
        Some(Value::Array(items)) => items.as_slice(),
        _ => &[],
    };
    items.iter().filter_map(|item| match item {
        Value::Str(text) => Some(text.as_str()),
        _ => None,
    })
}

fn conditions(doc: &Value) -> Result<Vec<&Object>, LogicError> {
    match field(object(doc)?, "conditions")? {
        Value::Array(listed) => listed.iter().map(object).collect(),
        _ => Err(UNREAD),
    }
}

/// A LOINC code's form and its check digit (mod 10, as LOINC computes it)
pub(crate) fn loinc_ok(code: &str) -> bool {
    let Some((number, check)) = code.split_once('-') else {
        return false;
    };
    let digits = |t: &str| !t.is_empty() && t.bytes().all(|b| b.is_ascii_digit());
    if !digits(number) || number.len() > 7 || !digits(check) || check.len() != 1 {
        return false;
    }
    let mut total = 0;
    for (at, digit) in number.bytes().rev().enumerate() {
        let n = u32::from(digit - b'0') * if at % 2 == 0 { 2 } else { 1 };
        total += if n > 9 { n - 9 } else { n };
    }
    check.bytes().next().map(|b| u32::from(b - b'0')) == Some((10 - total % 10) % 10)
}

/// A lab of the file's, by its code
pub(crate) struct Lab {
    pub name: String,
    /// Lower case
    pub spellings: Vec<String>,
    adult: bool,
}

/// The aliases `lab-aliases.json` lists for each name
pub(crate) fn aliases(names: &LabNames) -> HashMap<&str, &[String]> {
    let defs = names.defs().iter();
    defs.map(|(name, aliases)| (name.as_str(), aliases.as_slice()))
        .collect()
}

/// The lab a code stands for; none where neither file knows it
pub(crate) fn lab(
    doc: &Value,
    names: &LabNames,
    aliases: &HashMap<&str, &[String]>,
    code: &str,
) -> Option<Lab> {
    let known = names.canonical("", code);
    let own = match doc {
        Value::Object(doc) => match doc.get("labs") {
            Some(Value::Object(labs)) => labs.get(code).and_then(|own| object(own).ok()),
            _ => None,
        },
        _ => None,
    };
    let own_name = own.and_then(|own| own.get("name"));
    let own_name = own_name.and_then(|name| text(name).ok());
    let name = known.or(own_name.filter(|name| !name.is_empty()))?;
    let listed = known.and_then(|known| aliases.get(known)).copied();
    let spellings = std::iter::once(name)
        .chain(texts(own.and_then(|own| own.get("aka"))))
        .chain(listed.unwrap_or_default().iter().map(String::as_str))
        .map(lower)
        .collect();
    Some(Lab {
        name: name.to_owned(),
        spellings,
        adult: own.and_then(|own| own.get("adult")) == Some(&Value::Bool(true)),
    })
}

/// Where `term`, a name or a word of the file's in lower case, stands in the text as a whole word
fn spans(text: &str, term: &str) -> Vec<(usize, usize)> {
    let word = |b: Option<&u8>| b.is_some_and(|&b| b.is_ascii_lowercase() || b.is_ascii_digit());
    let bytes = text.as_bytes();
    let mut found = Vec::new();
    let mut from = 0;
    while let Some(at) = text.get(from..).and_then(|rest| rest.find(term)) {
        let (start, end) = (from + at, from + at + term.len());
        let before = start.checked_sub(1).and_then(|n| bytes.get(n));
        if !term.is_empty() && !word(before) && !word(bytes.get(end)) {
            found.push((start, end));
            from = end;
        } else {
            let Some(c) = text.get(start..).and_then(|rest| rest.chars().next()) else {
                break;
            };
            from = start + c.len_utf8();
        }
    }
    found
}

/// A condition of the file's, its words in lower case
struct Condition<'a> {
    id: &'a str,
    /// Its name and synonyms
    words: Vec<String>,
    but_not: Vec<String>,
    icd10: Vec<String>,
    snomed: Vec<&'a str>,
    after: Option<&'a str>,
}

impl<'a> Condition<'a> {
    fn of(c: &'a Object) -> Result<Condition<'a>, LogicError> {
        let words = std::iter::once(text(field(c, "name")?)?).chain(texts(c.get("synonyms")));
        Ok(Condition {
            id: text(field(c, "id")?)?,
            words: words.map(lower).collect(),
            but_not: texts(c.get("except")).map(lower).collect(),
            icd10: texts(c.get("icd10")).map(|k| k.replace('.', "")).collect(),
            snomed: texts(c.get("snomed")).collect(),
            after: c.get("after").and_then(|after| text(after).ok()),
        })
    }

    fn excepted(&self, said: &str) -> bool {
        self.but_not
            .iter()
            .any(|word| !spans(said, word).is_empty())
    }
}

/// A problem's code in one of these systems, or ""
fn problem_code(problem: &Object, systems: &[&str]) -> String {
    let code = match problem.get("code") {
        Some(code @ (Value::Str(_) | Value::Int(_))) => pycompat::json::py_str(code),
        _ => return String::new(),
    };
    let system = said_or_empty(problem.get("system"));
    let system = lower(strip(&system).trim_end_matches('/'));
    match systems.contains(&system.as_str()) {
        true => strip(&code).to_owned(),
        false => String::new(),
    }
}

/// The condition a problem's code names: an ICD-10 code by the longest code or category a condition lists, a SNOMED CT
/// concept exactly; none where its name says one of that condition's except words
fn by_code<'a>(all: &[Condition<'a>], icd: &str, sct: &str, said: &str) -> Option<&'a str> {
    let hit = if !icd.is_empty() {
        let mut best: Option<(usize, &Condition<'a>)> = None;
        for c in all {
            for code in &c.icd10 {
                if icd.starts_with(code.as_str()) && best.is_none_or(|(most, _)| code.len() > most)
                {
                    best = Some((code.len(), c));
                }
            }
        }
        best.map(|(_, c)| c)
    } else if !sct.is_empty() {
        all.iter().find(|c| c.snomed.contains(&sct))
    } else {
        None
    };
    hit.filter(|c| !c.excepted(said)).map(|c| c.id)
}

/// The conditions a problem's words name, the most specific only: one whose every match lies inside another's longer
/// match is left out. In the file's order.
fn named<'a>(all: &[Condition<'a>], said: &str) -> Vec<&'a str> {
    let mut found: IndexMap<&str, Vec<(usize, usize)>> = IndexMap::new();
    for c in all {
        if c.excepted(said) {
            continue;
        }
        let matched: Vec<(usize, usize)> = c.words.iter().flat_map(|w| spans(said, w)).collect();
        if !matched.is_empty() {
            found.insert(c.id, matched);
        }
    }
    let inside = |(start, end): (usize, usize), id: &str| {
        let others = found.iter().filter(|&(&other, _)| other != id);
        others
            .flat_map(|(_, spans)| spans)
            .any(|&(a, b)| a <= start && end <= b && b - a > end - start)
    };
    let kept = found
        .iter()
        .filter(|&(&id, spans)| !spans.iter().all(|&span| inside(span, id)));
    kept.map(|(&id, _)| id).collect()
}

/// Whether a problem is past: its status, its words or its code say so
fn past(patterns: &Patterns, state: &str, said: &str, icd: &str) -> Result<bool, LogicError> {
    // a negated remission says nothing; a negated "out of remission" is a remission
    let mut read = String::new();
    let mut copied = 0;
    for found in patterns.not_yet.find_iter(said) {
        let found = found.map_err(|_| PATTERN)?;
        let (start, end) = found.span(0).ok_or(PATTERN)?;
        read.push_str(said.get(copied..start).unwrap_or_default());
        let still = found.group(1).is_some_and(|still| !still.is_empty());
        read.push_str(if still { "remission" } else { " " });
        copied = end;
    }
    read.push_str(said.get(copied..).unwrap_or_default());
    Ok(state.contains("remission")
        || patterns.past.is_match(&read).map_err(|_| PATTERN)?
        || ICD_PAST.iter().any(|code| icd.starts_with(code))
        || patterns.remission.is_match(icd).map_err(|_| PATTERN)?)
}

/// The characters as capitals, where Python's `upper` gives ASCII ones; the others stay, and no code holds them
fn capitals(code: impl Iterator<Item = char>) -> String {
    let mut out = String::new();
    for c in code {
        match c {
            '\u{df}' => out.push_str("SS"),
            '\u{131}' => out.push('I'),
            '\u{17f}' => out.push('S'),
            '\u{fb00}' => out.push_str("FF"),
            '\u{fb01}' => out.push_str("FI"),
            '\u{fb02}' => out.push_str("FL"),
            '\u{fb03}' => out.push_str("FFI"),
            '\u{fb04}' => out.push_str("FFL"),
            '\u{fb05}' | '\u{fb06}' => out.push_str("ST"),
            c => out.push(c.to_ascii_uppercase()),
        }
    }
    out
}

/// The conditions the current problems name, each once with the first such problem's name, in the file's order
pub fn suggestions(presets: &Presets, problems: Option<&Value>) -> Result<Vec<Value>, LogicError> {
    if problems.is_none() {
        return Ok(Vec::new());
    }
    let all = conditions(&presets.0)?;
    let all: Vec<Condition<'_>> = all
        .into_iter()
        .map(Condition::of)
        .collect::<Result<_, _>>()?;
    let problems = match problems {
        Some(Value::Array(problems)) => problems.as_slice(),
        _ => &[],
    };
    let patterns = patterns()?;
    let after: HashMap<&str, Option<&str>> = all.iter().map(|c| (c.id, c.after)).collect();
    let mut want: HashMap<&str, &str> = HashMap::new();
    for problem in problems {
        let Value::Object(problem) = problem else {
            continue;
        };
        let Some(Value::Str(name)) = problem.get("name") else {
            continue;
        };
        if name.chars().nth(READ).is_some()
            || lower(&said_or_empty(problem.get("type"))).starts_with("allerg")
        {
            continue;
        }
        let state = lower(strip(&said_or_empty(problem.get("status"))));
        let said = lower(name);
        let icd = problem_code(problem, &ICD10);
        let icd = capitals(icd.chars().filter(|&c| c != '.' && !is_space(c)));
        let icd = match patterns.icd.is_match(&icd).map_err(|_| PATTERN)? {
            true => icd,
            false => String::new(),
        };
        // no condition lists a code but of digits
        let sct = problem_code(problem, &SNOMED);
        if ENDED.contains(&state.as_str())
            || patterns.family.is_match(&said).map_err(|_| PATTERN)?
            || ICD_FAMILY.iter().any(|code| icd.starts_with(code))
        {
            continue;
        }
        let past = past(patterns, &state, &said, &icd)?;
        let hit = match by_code(&all, &icd, &sct, &said) {
            Some(id) => vec![id],
            None => named(&all, &said),
        };
        for id in hit {
            let id = match past {
                true => after.get(id).copied().flatten(),
                false => Some(id),
            };
            if let Some(id) = id.filter(|id| !id.is_empty()) {
                want.entry(id).or_insert(name);
            }
        }
    }
    let listed = all.iter().filter_map(|c| Some((c.id, *want.get(c.id)?)));
    Ok(listed
        .map(|(id, problem)| {
            let mut out = Map::new();
            out.insert("id".to_owned(), Value::Str(id.to_owned()));
            out.insert("problem".to_owned(), Value::Str(problem.to_owned()));
            Value::Object(out)
        })
        .collect())
}

/// The profile's charted lab series, each found by its code, its lab's name and its spelling; by those the place of the
/// one with the most results, the first of equals
struct Charted<'a> {
    series: Vec<&'a Series>,
    by: [HashMap<String, usize>; 3],
}

impl<'a> Charted<'a> {
    fn of(records: &'a Records, names: &LabNames) -> Charted<'a> {
        let series = records.labs.iter();
        let series: Vec<&Series> = series
            .filter(|s| !s.rest.get("watch").is_some_and(truthy) && !s.points.is_empty())
            .collect();
        let mut by: [HashMap<String, usize>; 3] = Default::default();
        for (at, s) in series.iter().enumerate() {
            let mut code = strip(&said_or_empty(s.rest.get("loinc"))).to_owned();
            if code.is_empty()
                && let Some(Value::Str(key)) = s.rest.get("key")
                && let Some(key) = key.strip_prefix("loinc:")
            {
                code = strip(key.split('|').next().unwrap_or_default()).to_owned();
            }
            let canon = names
                .canonical(&s.name, &code)
                .unwrap_or_default()
                .to_owned();
            for (map, found) in by.iter_mut().zip([code, canon, lower(&s.name)]) {
                if !found.is_empty() {
                    let best = map.entry(found).or_insert(at);
                    if longer(&series, at, *best) {
                        *best = at;
                    }
                }
            }
        }
        Charted { series, by }
    }

    /// The name of the profile's series for a lab
    fn matched(&self, code: &str, lab: &Lab) -> Option<&'a str> {
        let [codes, canons, spelled] = &self.by;
        let spelled = lab.spellings.iter().filter_map(|s| spelled.get(s));
        let hits = codes.get(code).into_iter().chain(canons.get(&lab.name));
        let mut best: Option<usize> = None;
        for &at in hits.chain(spelled) {
            if best.is_none_or(|best| {
                longer(&self.series, at, best) || (!longer(&self.series, best, at) && at < best)
            }) {
                best = Some(at);
            }
        }
        best.and_then(|at| self.series.get(at)).map(|s| &*s.name)
    }
}

fn longer(series: &[&Series], a: usize, b: usize) -> bool {
    let points = |at| series.get(at).map_or(0, |s: &&Series| s.points.len());
    points(a) > points(b)
}

fn str_value(text: &str) -> Value {
    Value::Str(text.to_owned())
}

/// Each condition with its labs matched to the profile's own series, its readings taken at home, and the conditions its
/// problem list names. `records`: none where the profile has none.
pub fn offer(
    records: Option<&Assembled>,
    viewer: &Viewer<'_>,
    ctx: &Ctx<'_>,
) -> Result<Value, LogicError> {
    let doc = &ctx.shelf.presets.0;
    let names = &ctx.shelf.labs;
    let records = records.map_or_else(|| Arc::new(Records::default()), |r| Arc::clone(r.records()));
    let today = viewer.zone.local(&ctx.now).map_or(ctx.today, |at| at.date);
    let born = person::of(viewer.settings).birth_date;
    let child = person::age_on(&born, &today.isoformat()).is_some_and(|age| age < ADULT_AGE);
    let charted = Charted::of(&records, names);
    let aliases = aliases(names);

    let mut out = Vec::new();
    // the names of the labs the profile has no results for
    let mut none: Vec<String> = Vec::new();
    for c in conditions(doc)? {
        let (mut labs, mut left) = (Vec::new(), Vec::new());
        let Value::Array(codes) = field(c, "labs")? else {
            return Err(UNREAD);
        };
        for code in codes {
            let code = text(code)?;
            let lab = lab(doc, names, &aliases, code).ok_or(UNREAD)?;
            if child && lab.adult {
                none.push(lab.name.clone());
                left.push(Value::Str(lab.name));
                continue;
            }
            let series = charted.matched(code, &lab);
            if series.is_none() {
                none.push(lab.name.clone());
            }
            let mut one = Map::new();
            one.insert("code".to_owned(), str_value(code));
            one.insert("name".to_owned(), str_value(&lab.name));
            one.insert("series".to_owned(), series.map_or(Value::Null, str_value));
            labs.push(Value::Object(one));
        }
        let mut home = Vec::new();
        let Value::Array(taken) = field(c, "home")? else {
            return Err(UNREAD);
        };
        for id in taken {
            let id = text(id)?;
            let (_, label, tile, section) = HOME.iter().find(|h| h.0 == id).ok_or(UNREAD)?;
            let mut one = Map::new();
            one.insert("id".to_owned(), str_value(id));
            one.insert("label".to_owned(), str_value(label));
            one.insert("tile".to_owned(), tile.map_or(Value::Null, str_value));
            one.insert("section".to_owned(), str_value(section));
            home.push(Value::Object(one));
        }
        let mut one = Map::new();
        for key in ["id", "name", "system", "synonyms", "sources", "reviewed"] {
            one.insert(key.to_owned(), field(c, key)?.clone());
        }
        one.insert("labs".to_owned(), Value::Array(labs));
        one.insert("adultOnly".to_owned(), Value::Array(left));
        one.insert("home".to_owned(), Value::Array(home));
        out.push(Value::Object(one));
    }

    none.sort_unstable();
    none.dedup();
    let also: Vec<&str> = none.iter().map(String::as_str).collect();
    let built = match also.is_empty() {
        true => IndexMap::new(),
        false => lab_names(&records, names, &also),
    };
    let mut shown = Map::new();
    for name in &none {
        if let Some(said) = built.get(name) {
            shown.insert(name.clone(), str_value(said));
        }
    }

    let file = object(doc)?;
    let problems = records.rest.get("problems");
    let mut answer = Map::new();
    answer.insert("about".to_owned(), field(file, "_about")?.clone());
    answer.insert("review".to_owned(), field(file, "_review")?.clone());
    answer.insert("systems".to_owned(), field(file, "systems")?.clone());
    answer.insert("child".to_owned(), Value::Bool(child));
    answer.insert("conditions".to_owned(), Value::Array(out));
    answer.insert(
        "suggest".to_owned(),
        Value::Array(suggestions(&ctx.shelf.presets, problems)?),
    );
    answer.insert("labNames".to_owned(), Value::Object(shown));
    Ok(Value::Object(answer))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::snapshot::records::Point;

    fn series(name: &str, points: usize, fields: &[(&str, &str)]) -> Series {
        let point = Point {
            t: "2026-01-02".into(),
            value: Some(1.0),
            event: None,
            rest: Vec::new(),
        };
        Series {
            name: name.into(),
            unit: None,
            points: vec![point; points],
            rest: fields
                .iter()
                .map(|&(key, value)| (key.to_owned(), Value::Str(value.to_owned())))
                .collect(),
        }
    }

    /// The series matched for a lab of this name and spellings, by the code "2093-3"
    fn matched(labs: Vec<Series>, name: &str, spellings: &[&str]) -> Option<String> {
        let names = LabNames::read(
            r#"{"labs": {"Cholesterol, Total": {"loinc": "14647-2", "aliases": ["Chol"]}}}"#,
        );
        let records = Records {
            labs,
            ..Records::default()
        };
        let lab = Lab {
            name: name.to_owned(),
            spellings: spellings.iter().map(|&s| s.to_owned()).collect(),
            adult: false,
        };
        let charted = Charted::of(&records, &names.unwrap_or_default());
        charted.matched("2093-3", &lab).map(str::to_owned)
    }

    #[test]
    fn a_series_is_matched_by_code_name_or_spelling_the_one_with_most_results() {
        let found = |labs, name, spellings| matched(labs, name, spellings).unwrap_or_default();
        let coded = vec![series("a", 1, &[("loinc", " 2093-3 ")])];
        assert_eq!(found(coded, "none", &[]), "a");
        let keyed = vec![series("b", 1, &[("key", "loinc:2093-3|mg/dl")])];
        assert_eq!(found(keyed, "none", &[]), "b");
        let alias = vec![series("Chol", 1, &[])];
        assert_eq!(found(alias, "Cholesterol, Total", &[]), "Chol");
        // another code of the lab's than the one asked for
        let other = vec![series("zz", 1, &[("loinc", "14647-2")])];
        assert_eq!(found(other, "Cholesterol, Total", &[]), "zz");
        let spelled = vec![series("Foo", 1, &[])];
        assert_eq!(found(spelled, "none", &["foo"]), "Foo");
        // the most results; of equals the first in the records, however each was found
        let several = vec![
            series("one", 1, &[("loinc", "2093-3")]),
            series("Foo", 2, &[]),
            series("two", 2, &[("loinc", "2093-3")]),
        ];
        assert_eq!(found(several, "none", &["foo"]), "Foo");
        let same = vec![
            series("one", 1, &[("loinc", "2093-3")]),
            series("two", 2, &[("loinc", "2093-3")]),
        ];
        assert_eq!(found(same, "none", &[]), "two");
        // a watch's series and one with no result with a number are none
        let passed = vec![
            series("watch", 3, &[("loinc", "2093-3"), ("watch", "yes")]),
            series("empty", 0, &[("loinc", "2093-3")]),
        ];
        assert_eq!(found(passed, "none", &[]), "");
        // one in the panel of vital signs is a series like another
        let vital = vec![series(
            "pulse",
            1,
            &[("loinc", "2093-3"), ("panel", "Vitals")],
        )];
        assert_eq!(found(vital, "none", &[]), "pulse");
    }
}
