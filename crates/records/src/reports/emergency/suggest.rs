//! What the records and About this person offer the card, and what of it isn't on the card yet. Nothing goes on a card
//! by itself. A port of `emergency.suggestions` and `emergency.offered`.

use std::collections::{BTreeSet, HashSet};
use std::fmt;
use std::sync::LazyLock;

use indexmap::IndexMap;
use pycompat::date::Date;
use pycompat::json::{Int, Value, py_str};
use pycompat::number::format_fixed;
use pycompat::re::{Flags, ReError, Regex};
use pycompat::text::{first, join_words, lower, strip, upper};

use super::{Card, DETAILS, DateFormat, MOST_TEXT, SECTIONS};
use crate::LogicError;
use crate::assemble::Assembled;
use crate::calc::person::{self, BLOOD_TYPES, LB_KG, Person};
use crate::calc::units::{number, text_of, truthy};
use crate::costs::claims::Work;
use crate::costs::insurance;
use crate::docs::catalogue;
use crate::keys::prints::emergency_item;
use crate::meds::list::strength::one_each;
use crate::meds::list::{self, ACTIVE, Med, Span};
use crate::own::conditions;
use crate::snapshot::ctx::{Ctx, Viewer};
use crate::snapshot::records::{Map, Records, Series};
use crate::snapshot::rows::Rows;

const ABO_RH: &str = "882-1";
const ABO: &str = "883-9";
const RH: &str = "10331-7";
/// The most of the care team
const PROVIDERS: usize = 12;
/// The tables what is offered comes from
const READ: [&str; 15] = [
    "imports",
    "events",
    "series",
    "results",
    "edits",
    "med_entries",
    "settings",
    "insurance_plans",
    "documents",
    "doc_catalog",
    "doc_links",
    "doc_rules",
    "labmaps",
    "labmap_changes",
    "same_results",
];
/// and those that say which results there are, and which of them are a blood group's
const RESULTS: [&str; 8] = [
    "imports",
    "events",
    "series",
    "results",
    "edits",
    "labmaps",
    "labmap_changes",
    "same_results",
];

type Pattern = LazyLock<Result<Regex, ReError>>;

fn pattern(source: &str, ignore_case: bool) -> Result<Regex, ReError> {
    let flags = Flags {
        ignore_case,
        ..Flags::default()
    };
    Regex::new(source, flags)
}

static ABO_RH_NAME: Pattern = LazyLock::new(|| {
    pattern(
        r"^(abo\s*(/|and|&|\+)?\s*rh|blood (type|group)\b|abo[- ]rh)",
        true,
    )
});
static ABO_NAME: Pattern = LazyLock::new(|| pattern(r"^abo( group| type| grouping)?$", true));
static RH_NAME: Pattern =
    LazyLock::new(|| pattern(r"^rh(\s*\(d\))?( type| typing| factor)?$", true));
static NOT_A_TYPE: Pattern = LazyLock::new(|| pattern("antibod|screen|antigen|weak", true));
static ABO_WORD: Pattern = LazyLock::new(|| pattern(r"(?<![A-Z])(AB|A|B|O)(?![A-Z])", false));
/// Rh, RhD, Rh(D)
macro_rules! rhx {
    () => {
        r"(?<![A-Z])RH\s*(?:\(D\)|D(?![A-Z]))?\s*"
    };
}
/// O-, AB +, D-
macro_rules! signed {
    () => {
        r"(?<![A-Z])(?:AB|A|B|O|D)\s*"
    };
}
static RH_NEG: Pattern = LazyLock::new(|| {
    pattern(
        concat!(
            r"(?<![A-Z])(?:RHD?)?NEG(?:ATIVE)?(?![A-Z])|(?:",
            rhx!(),
            "|",
            signed!(),
            r")-(?![\s-]*[A-Z0-9])|-\s*VE(?![A-Z])|-\s*$"
        ),
        false,
    )
});
static RH_POS: Pattern = LazyLock::new(|| {
    pattern(
        concat!(
            r"(?<![A-Z])(?:RHD?)?POS(?:ITIVE)?(?![A-Z])|(?:",
            rhx!(),
            "|",
            signed!(),
            r")\+|\+\s*VE(?![A-Z])|\+\s*$"
        ),
        false,
    )
});

fn found(rx: &Pattern, words: &str) -> bool {
    rx.as_ref().is_ok_and(|rx| rx.is_match(words) == Ok(true))
}

/// `" ".join(str(v or "").split())`
fn text(v: Option<&Value>) -> String {
    join_words(&text_of(v))
}

/// An item the card is offered
#[derive(Clone, PartialEq, Eq)]
pub struct Suggestion {
    /// Its section and words hashed: a dose changed is a new item
    pub key: String,
    pub section: &'static str,
    pub text: String,
    /// "records", "about" or "insurance"
    pub from: &'static str,
    /// The field of Personal details
    pub field: Option<&'static str>,
    /// An allergy's name
    pub called: Option<String>,
    /// What is said with a medication the records leave unsure
    pub note: Option<&'static str>,
    /// There was none such when the card was saved
    pub new: bool,
}

/// The type's name only
impl fmt::Debug for Suggestion {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Suggestion")
    }
}

impl Suggestion {
    /// As the editor is given it
    pub fn value(&self) -> Value {
        let text = |t: &str| Value::Str(t.to_owned());
        let mut out = Map::new();
        out.insert("key", text(&self.key));
        out.insert("section", text(self.section));
        out.insert("text", text(&self.text));
        out.insert("from", text(self.from));
        if let Some(note) = self.note {
            out.insert("note", text(note));
        }
        if let Some(field) = self.field {
            out.insert("field", text(field));
        }
        out.insert("new", Value::Bool(self.new));
        Value::Object(out)
    }
}

/// The key of a line or detail that came from a suggestion the records no longer make
#[derive(Clone, PartialEq, Eq, Debug)]
pub struct Gone(String);

impl Gone {
    pub fn key(&self) -> &str {
        &self.0
    }
}

/// What is offered, and what couldn't be
#[derive(Debug, Default)]
pub struct Suggested {
    /// In the sections' order
    pub found: Vec<Suggestion>,
    /// The entries of About this person that can't be read
    pub left_out: usize,
    /// Everything the offers come from was read
    pub whole: bool,
}

/// What of the suggestions isn't on the card, and what the card has that they no longer do
#[derive(Debug, Default)]
pub struct Offered {
    pub new: Vec<Suggestion>,
    /// None where the records weren't read whole
    pub gone: Vec<Gone>,
    pub left_out: usize,
    pub whole: bool,
}

impl Offered {
    /// As the editor is given it
    pub fn value(&self) -> Value {
        let found = self.new.iter().map(Suggestion::value).collect();
        let gone = self.gone.iter().map(|g| Value::Str(g.0.clone()));
        let mut out = Map::new();
        out.insert("suggestions", Value::Array(found));
        out.insert("gone", Value::Array(gone.collect()));
        let left = i64::try_from(self.left_out).unwrap_or(i64::MAX);
        out.insert("leftOut", Value::Int(Int::Small(left)));
        out.insert("whole", Value::Bool(self.whole));
        Value::Object(out)
    }
}

/// The ABO group the words say: "?" when they name more than one
fn abo(words: &str) -> Option<&'static str> {
    let words = upper_dashed(words);
    let Some(Ok(all)) = ABO_WORD.as_ref().ok().map(|rx| rx.find_all(&words)) else {
        return Some("?");
    };
    let each: BTreeSet<&str> = all.iter().filter_map(|m| m.group(0)).collect();
    match each.into_iter().collect::<Vec<_>>().as_slice() {
        [] => None,
        [one] => ["AB", "A", "B", "O"].into_iter().find(|g| g == one),
        _ => Some("?"),
    }
}

fn upper_dashed(words: &str) -> String {
    upper(words).replace(|c| matches!(c, '\u{2010}'..='\u{2015}' | '\u{2212}'), "-")
}

/// "+" or "-" when the words say one Rh reading and not the other; "?" when both, or when they can't be read through
fn rh(words: &str) -> Option<&'static str> {
    let words = upper_dashed(words);
    let read = |rx: &Pattern| rx.as_ref().ok().and_then(|rx| rx.is_match(&words).ok());
    let (Some(neg), Some(pos)) = (read(&RH_NEG), read(&RH_POS)) else {
        return Some("?");
    };
    match (neg, pos) {
        (true, true) => Some("?"),
        (true, false) => Some("-"),
        (false, true) => Some("+"),
        (false, false) => None,
    }
}

/// A result's time and words as reported
type Reported = (String, String);

/// A series' results, its text results and its points' values
fn results(series: &Series, out: &mut Vec<Reported>) {
    if let Some(Value::Array(texts)) = series.rest.get("txt") {
        for pair in texts {
            if let Value::Array(pair) = pair
                && let [t, words, ..] = pair.as_slice()
            {
                out.push((py_str(t), text(Some(words))));
            }
        }
    }
    for point in &series.points {
        let told = point
            .rest
            .get(5)
            .filter(|v| !matches!(v, Value::Null) && !matches!(v, Value::Str(s) if s.is_empty()));
        out.push((
            point.t.to_string(),
            text(told.or_else(|| point.rest.get(1))),
        ));
    }
    out.retain(|(_, words)| !words.is_empty());
}

/// The last of the items (oldest first) dated up to today: one dated ahead only where all are
fn newest<'a, T>(items: &'a [T], today: &str, when: impl Fn(&T) -> &str) -> Option<&'a T> {
    let past = items.iter().rev().find(|x| first(when(x), 10) <= today);
    past.or_else(|| items.last())
}

fn blood_type(code: &str) -> Option<&'static str> {
    BLOOD_TYPES.iter().find(|(k, _)| *k == code).map(|b| b.1)
}

/// The latest blood type in the records, as the card says it, with what other results say where they disagree
pub fn blood_line(records: &Records, today: &str, dates: DateFormat) -> Option<String> {
    let (mut both, mut groups, mut factors) = (Vec::new(), Vec::new(), Vec::new());
    for series in &records.labs {
        if truthy(series.rest.get("watch")) {
            continue;
        }
        let code = text_of(series.rest.get("loinc"));
        let code = strip(&code);
        let name = if series.name.is_empty() {
            text(series.rest.get("name"))
        } else {
            join_words(&series.name)
        };
        if found(&NOT_A_TYPE, &name) {
            continue;
        }
        let named = |rx: &Pattern| code.is_empty() && found(rx, &name);
        let part = if code == ABO_RH || named(&ABO_RH_NAME) {
            &mut both
        } else if code == ABO || named(&ABO_NAME) {
            &mut groups
        } else if code == RH || named(&RH_NAME) {
            &mut factors
        } else {
            continue;
        };
        results(series, part);
    }
    for part in [&mut both, &mut groups, &mut factors] {
        part.sort();
    }
    let when = |x: &Reported| -> String { x.0.clone() };
    let mut said = Vec::new();
    if let Some((t, w)) = newest(&both, today, |x| &x.0) {
        said.push((when(&(t.clone(), String::new())), w.clone(), abo(w), rh(w)));
    }
    if let Some((t, w)) = newest(&groups, today, |x| &x.0) {
        let factor = newest(&factors, today, |x| &x.0);
        let t = factor.map_or(t, |f| t.max(&f.0));
        let words = match factor {
            Some((_, f)) => format!("{w}, Rh {f}"),
            None => w.clone(),
        };
        said.push((t.clone(), words, abo(w), factor.and_then(|(_, f)| rh(f))));
    }
    said.sort_by(|a, b| a.0.cmp(&b.0));
    let (t, words, group, factor) = newest(&said, today, |x| &x.0)?;
    let known = group.filter(|g| *g != "?");
    let sign = factor.filter(|f| *f != "?");
    let line = match known
        .zip(sign)
        .and_then(|(g, f)| blood_type(&format!("{g}{f}")))
    {
        Some(typed) => typed.to_owned(),
        None => match known {
            Some(g) if factor.is_none() => format!("{g} (Rh not in the result)"),
            _ => format!("{words} (as reported)"),
        },
    };
    let mut every: Vec<(&str, &str, Option<&str>, Option<&str>)> = both
        .iter()
        .chain(&groups)
        .map(|(t, w)| (t.as_str(), w.as_str(), abo(w), rh(w)))
        .chain(
            factors
                .iter()
                .map(|(t, w)| (t.as_str(), w.as_str(), None, rh(w))),
        )
        .collect();
    every.sort();
    let mut others: IndexMap<String, &str> = IndexMap::new();
    for (when, _, x, y) in every {
        let (x, y) = (x.filter(|x| *x != "?"), y.filter(|y| *y != "?"));
        let another_group = x.is_some_and(|x| known.is_some_and(|g| g != x));
        let another_sign = y.is_some_and(|y| sign.is_some_and(|f| f != y));
        if !another_group && !another_sign {
            continue;
        }
        let rh_said = |y: Option<&str>| {
            let sign = if y == Some("+") {
                "positive"
            } else {
                "negative"
            };
            format!("Rh {sign}")
        };
        let other = match (x, y) {
            (Some(x), Some(y)) => blood_type(&format!("{x}{y}"))
                .unwrap_or_default()
                .to_owned(),
            (Some(x), None) => x.to_owned(),
            (None, y) => rh_said(y),
        };
        others.insert(other, first(when, 10));
    }
    let others: String = others
        .iter()
        .map(|(w, day)| format!("; a result of {} says {w}", dates.say(day)))
        .collect();
    Some(format!(
        "{line} (from a lab result of {}{others})",
        dates.say(first(t, 10))
    ))
}

fn strings(value: Option<&Value>) -> Vec<&str> {
    let Some(Value::Array(items)) = value else {
        return Vec::new();
    };
    let each = items.iter().filter_map(|i| match i {
        Value::Str(s) => Some(s.as_str()),
        _ => None,
    });
    each.collect()
}

/// "Penicillin (Hives), severe": the worst severity recorded, and what else records say where they disagree; a high
/// criticality, unless the severity says as much; and that other records say it's resolved
fn allergy_line(a: &Map) -> String {
    let said = |v: Option<&Value>| match v {
        Some(Value::Str(s)) => s.clone(),
        _ => String::new(),
    };
    let words = |key: &str| {
        let all = match a.get("said") {
            Some(Value::Object(said)) => said.get(key),
            _ => None,
        };
        let all: Vec<&str> = match all {
            Some(Value::Array(pairs)) => pairs
                .iter()
                .filter_map(|p| match p {
                    Value::Array(p) => match p.first() {
                        Some(Value::Str(w)) => Some(w.as_str()),
                        _ => None,
                    },
                    _ => None,
                })
                .collect(),
            _ => Vec::new(),
        };
        let graded = all.first().is_some_and(|w| conditions::graded(w));
        let other: Vec<String> = all
            .iter()
            .skip(1)
            .map(|w| {
                let plain = lower(&conditions::plain(w));
                if graded && conditions::unranked(w) {
                    format!("“{plain}”, not ranked here")
                } else {
                    plain
                }
            })
            .collect();
        let mut out = lower(&conditions::plain(&said(a.get(key))));
        if !other.is_empty() {
            out.push_str(&format!(" (also recorded as {})", other.join(", ")));
        }
        out
    };
    let (severity, criticality) = (said(a.get("severity")), said(a.get("criticality")));
    let mut rest = String::new();
    let reactions = strings(a.get("reactions"));
    if !reactions.is_empty() {
        rest.push_str(&format!(" ({})", reactions.join(", ")));
    }
    if !severity.is_empty() {
        rest.push_str(&format!(", {}", words("severity")));
    }
    if conditions::high(&criticality) && !conditions::grave(&severity) {
        rest.push_str(&format!(", criticality {}", words("criticality")));
    }
    if a.get("ended").is_some_and(|e| truthy(Some(e))) {
        rest.push_str(&format!(", {}", conditions::ended_words(a)));
    }
    let name = said(a.get("name"));
    // why one that says none is known is listed, after its name; only that is cut, so that the line fits the card
    let taken = name.chars().count() + rest.chars().count() + " (noted: )".len();
    let room = MOST_TEXT.saturating_sub(taken).clamp(20, 120);
    conditions::noted(&name, &said(a.get("note")), room) + &rest
}

/// The care team the records name: each visit's and appointment's provider or clinic, newest first, one per name
fn providers(records: &Records) -> Vec<String> {
    let mut rows: Vec<(String, Option<&Map>)> = Vec::new();
    for event in &records.events {
        if &*event.kind != "visit" || event.get("hidden").is_some_and(|h| truthy(Some(&h))) {
            continue;
        }
        let detail = match records.details.get(&event.id.to_string()) {
            Some(Value::Object(detail)) => Some(detail),
            _ => None,
        };
        rows.push((event.t.as_deref().unwrap_or_default().to_owned(), detail));
    }
    if let Some(Value::Array(upcoming)) = records.rest.get("upcoming") {
        for next in upcoming {
            if let Value::Object(next) = next {
                rows.push((text_of(next.get("t")), Some(next)));
            }
        }
    }
    rows.sort_by(|a, b| b.0.cmp(&a.0));
    let mut seen: IndexMap<String, String> = IndexMap::new();
    for (_, detail) in rows {
        let Some(detail) = detail else { continue };
        let (who, place) = (text(detail.get("who")), text(detail.get("where")));
        let name = if who.is_empty() { &place } else { &who };
        if name.is_empty() {
            continue;
        }
        let said = if !who.is_empty() && !place.is_empty() {
            format!("{who}, {place}")
        } else {
            name.clone()
        };
        seen.entry(lower(name)).or_insert(said);
    }
    seen.into_values().take(PROVIDERS).collect()
}

/// The latest clinic weight as the card says it, and its day
fn weight(records: &Records, today: &str) -> Option<(String, String)> {
    let Some(Value::Array(all)) = records.rest.get("clinicWeights") else {
        return None;
    };
    let mut weights: Vec<(String, f64)> = all
        .iter()
        .filter_map(|w| {
            let Value::Array(w) = w else { return None };
            let [t, pounds, ..] = w.as_slice() else {
                return None;
            };
            let number_held =
                matches!(pounds, Value::Int(_) | Value::Float(_) | Value::Decimal(..));
            let pounds = number(pounds).filter(|p| number_held && *p > 0.0)?;
            Some((py_str(t), pounds))
        })
        .collect();
    weights.sort_by(|a, b| a.0.cmp(&b.0));
    let (t, pounds) = newest(&weights, today, |x| &x.0)?;
    let said = format!(
        "{} kg ({} lb)",
        format_fixed(pounds * LB_KG, 1),
        format_fixed(*pounds, 0)
    );
    Some((said, first(t, 10).to_owned()))
}

/// A medication as it is taken now
pub struct Taken {
    pub name: String,
    pub instructions: String,
    /// The day its record is from and what is said with it, where the records leave it unsure
    pub unsure: Option<(String, &'static str)>,
}

/// The type's name only
impl fmt::Debug for Taken {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Taken")
    }
}

/// Whether a listing's status, if it gives one, says it's taken (or stopped on a day to come: a stop planned)
fn said_taken(s: &Span) -> bool {
    let status = lower(strip(&s.status));
    status.is_empty()
        || ACTIVE.contains(&status.as_str())
        || s.until.as_deref().is_some_and(|u| !u.is_empty()) && status == "stopped"
}

/// The current medications: each listing that's taken now, one of each strength, the newest first. Those of one
/// medication are together, and the medications by name.
pub fn current_medications(medications: &[Med], today: Date) -> Vec<Taken> {
    let now = today.isoformat();
    let mut groups: Vec<Vec<Taken>> = Vec::new();
    for med in medications {
        let known = list::lead(&med.spans);
        let is_known = |s: &Span| known.is_some_and(|k| std::ptr::eq(k, s));
        // one begun and current, or until the day of a dose change dated ahead
        let mut taken: Vec<&Span> = med
            .spans
            .iter()
            .rev()
            .filter(|s| {
                let ahead = s.to.as_deref().is_some_and(|to| to > now.as_str());
                s.from <= now && (s.runs(today) || !s.stopped && ahead) && said_taken(s)
            })
            .collect();
        // first the one it's known by, then the others, the longest current first: one of each strength
        taken.sort_by(|a, b| (is_known(b), b.till()).cmp(&(is_known(a), a.till())));
        let titles: Vec<(&str, Option<u32>)> = taken
            .iter()
            .map(|s| {
                let records = s.said.as_deref().filter(|said| !said.is_empty());
                (records.unwrap_or(&s.title), s.together)
            })
            .collect();
        let stands = one_each(&titles);
        let each: Vec<&Span> = taken
            .iter()
            .zip(stands)
            .filter_map(|(&s, stands)| stands.then_some(s))
            .collect();
        let listed = list::newest_first(&each, &med.spans);
        let note = list::unsure(med, &listed, today);
        let group: Vec<Taken> = listed
            .iter()
            .map(|s| {
                let name = if is_known(s) {
                    let name = if med.name.is_empty() {
                        "Medication"
                    } else {
                        &med.name
                    };
                    let strength = list::typed_strength(med);
                    if strength.is_empty() {
                        name.to_owned()
                    } else {
                        format!("{name} {strength}")
                    }
                } else if s.title.is_empty() {
                    "Medication".to_owned()
                } else {
                    s.title.clone()
                };
                Taken {
                    name,
                    instructions: s.dose.clone(),
                    unsure: note.map(|note| (s.listed_on().to_owned(), note)),
                }
            })
            .collect();
        if !group.is_empty() {
            groups.push(group);
        }
    }
    groups.sort_by_cached_key(|g| g.first().map(|m| lower(&m.name)));
    groups.into_iter().flatten().collect()
}

#[derive(Default)]
struct Offer(Vec<Suggestion>);

impl Offer {
    fn add(
        &mut self,
        section: &'static str,
        said: String,
        from: &'static str,
    ) -> Option<&mut Suggestion> {
        self.0.push(Suggestion {
            key: emergency_item(section, &said),
            section,
            text: said,
            from,
            field: None,
            called: None,
            note: None,
            new: false,
        });
        self.0.last_mut()
    }

    fn detail(&mut self, field: &'static str, said: String, from: &'static str) {
        let key = emergency_item(&format!("details.{field}"), &said);
        if let Some(added) = self.add("details", said, from) {
            added.key = key;
            added.field = Some(field);
        }
    }
}

/// "Sam Example (spouse): 555 0100"; None for an entry without a name or a number
fn contact_line(contact: &Value) -> Option<String> {
    let Value::Object(c) = contact else {
        return None;
    };
    let Some(Value::Str(name)) = c.get("name") else {
        return None;
    };
    let phone = c.get("phone")?;
    let relationship = c.get("relationship").filter(|r| truthy(Some(r)));
    let relationship = relationship.map_or_else(String::new, |r| format!(" ({})", py_str(r)));
    Some(format!("{name}{relationship}: {}", py_str(phone)))
}

/// What the records and About this person offer, in the sections' order. `records` is none where the profile has none;
/// `viewer`'s settings are theirs on this profile. Where not everything they come from was read, the rest is offered,
/// but not that there are no known allergies, nor, where results weren't, a blood type worked out from them.
pub fn suggestions(
    records: Option<&Assembled>,
    rows: &Rows,
    viewer: &Viewer<'_>,
    ctx: &Ctx<'_>,
) -> Result<Suggested, LogicError> {
    let none = Records::default();
    let data = records.map_or(&none, |a| a.records().as_ref());
    let day = viewer.zone.local(&ctx.now).map_or(ctx.today, |at| at.date);
    let today = day.isoformat();
    let about: Person = person::of(viewer.settings);
    let dates = DateFormat::of(viewer.settings.text("dates.format"));
    let (mut out, mut left_out) = (Offer::default(), 0);
    let unread = |tables: &[&str]| {
        let mut all = rows.unread.iter();
        all.any(|(table, _, n)| n > 0 && tables.contains(&table))
    };
    let dropped = records.is_some_and(|a| a.left() > 0 || a.unread().total() > 0);

    let allergies = conditions::allergies(data);
    for a in &allergies.listed {
        let Value::Object(a) = a else { continue };
        if let Some(added) = out.add("allergies", allergy_line(a), "records") {
            added.called = a.get("name").map(py_str);
        }
    }
    // the line says the results agree, which is said of all of them or not at all
    if !dropped
        && !unread(&RESULTS)
        && let Some(line) = blood_line(data, &today, dates)
    {
        out.add("blood", line, "records");
    }
    match viewer.settings.get("person.bloodType") {
        None => {}
        Some(Value::Str(none)) if none.is_empty() => {}
        Some(_) => match blood_type(&about.blood_type) {
            Some(said) => {
                out.add("blood", said.to_owned(), "about");
            }
            None => left_out += 1,
        },
    }
    let held = |key: &str| viewer.settings.get(key);
    left_out += usize::from(held("person.contacts").is_some_and(|v| !matches!(v, Value::Array(_))));
    left_out += usize::from(held("person.birthDate").is_some_and(|v| !matches!(v, Value::Str(_))));
    for contact in &about.contacts {
        match contact_line(contact) {
            Some(line) => {
                out.add("contacts", line, "about");
            }
            None => left_out += 1,
        }
    }
    let medications = records.map_or(&[][..], Assembled::medications);
    for m in current_medications(medications, day) {
        let said = if m.instructions.is_empty() {
            m.name
        } else {
            format!("{}: {}", m.name, m.instructions)
        };
        // known by its words without the day a strength is listed on
        if let Some(added) = out.add("medications", said, "records")
            && let Some((listed, note)) = m.unsure
        {
            added
                .text
                .push_str(&format!(" (listed {})", dates.say(&listed)));
            added.note = Some(note);
        }
    }
    for condition in conditions::all(data) {
        if let Value::Object(c) = condition
            && c.get("active") == Some(&Value::Bool(true))
            && let Some(Value::Str(name)) = c.get("name")
        {
            out.add("conditions", name.clone(), "records");
        }
    }
    for line in providers(data) {
        out.add("careteam", line, "records");
    }
    for plan in insurance::card_lines(rows, ctx.today, &mut Work::default())? {
        if let Value::Object(plan) = plan
            && let Some(Value::Str(line)) = plan.get("line")
        {
            out.add("insurance", line.clone(), "insurance");
        }
    }
    for document in catalogue::on_card(data) {
        if let Some(Value::Str(line)) = document.get("line") {
            out.add("documents", line.clone(), "records");
        }
    }
    if !about.birth_date.is_empty() {
        out.detail("dob", dates.say(&about.birth_date), "about");
    }
    if let Some((said, on)) = weight(data, &today) {
        out.detail("weight", format!("{said} on {}", dates.say(&on)), "records");
    }
    let whole = !unread(&READ) && !dropped && left_out == 0;
    // a record that none is known is offered only where no allergy is listed, and all was read
    if whole && allergies.listed.is_empty() {
        for (words, _) in conditions::none_known(data) {
            out.add("allergies", words, "records");
        }
    }
    let mut found = out.0;
    found.sort_by_key(|x| SECTIONS.iter().position(|s| s.0 == x.section));
    Ok(Suggested {
        found,
        left_out,
        whole,
    })
}

/// Whether the line names the allergy: "Penicillin (Hives), moderate" does "Penicillin", "Penicillin V" doesn't
fn names(called: &str, line: &str) -> bool {
    // a name longer than the line isn't in it
    if called.chars().count() > line.chars().count() {
        return false;
    }
    let mut source = String::new();
    for c in called.chars() {
        if c.is_ascii() && !c.is_ascii_alphanumeric() {
            source.push('\\');
        }
        source.push(c);
    }
    source.push_str(r"\s*(?:$|[(,:])");
    pattern(&source, true).is_ok_and(|rx| matches!(rx.match_start(line), Ok(Some(_))))
}

/// The suggestions less those on the card (added from it, or in its words), each marked new when the card was saved
/// without it; and the keys of what the card added from a suggestion that isn't made now. An allergy's line isn't among
/// those while the records have one it names, though they say more or less of it now.
#[must_use]
pub fn offered(card: &Card, suggested: Suggested) -> Offered {
    let Suggested {
        found,
        left_out,
        whole,
    } = suggested;
    let mut taken: BTreeSet<&str> = card.details_from.values().map(String::as_str).collect();
    let mut words: HashSet<(String, String)> = HashSet::new();
    for (id, section) in &card.sections {
        for line in &section.lines {
            if !line.from.is_empty() {
                taken.insert(&line.from);
            }
            words.insert(((*id).to_owned(), lower(&line.text)));
        }
    }
    for ((field, _), value) in DETAILS.iter().zip(&card.details) {
        if !value.is_empty() {
            words.insert((format!("details.{field}"), lower(value)));
        }
    }
    let seen: HashSet<&str> = card.seen.iter().map(String::as_str).collect();
    let mut keys: HashSet<&str> = found.iter().map(|f| f.key.as_str()).collect();
    let lines = card.sections.get("allergies").map(|s| s.lines.as_slice());
    for line in lines.unwrap_or_default() {
        let mut called = found.iter().filter_map(|f| f.called.as_deref());
        if !line.from.is_empty() && called.any(|name| names(name, &line.text)) {
            keys.insert(&line.from);
        }
    }
    // what wasn't read may be what a line came from
    let gone = taken
        .iter()
        .filter(|k| whole && !keys.contains(*k))
        .map(|k| Gone((*k).to_owned()))
        .collect();
    let offered = found
        .iter()
        .filter(|f| {
            let section = match f.field {
                Some(field) => format!("details.{field}"),
                None => f.section.to_owned(),
            };
            let said = lower(&f.text);
            let undated = f.note.map(|_| {
                let undated = f.text.rsplit_once(" (listed ").map_or(&*f.text, |x| x.0);
                (f.section.to_owned(), lower(undated))
            });
            !taken.contains(f.key.as_str())
                && !words.contains(&(section, said))
                && !undated.is_some_and(|u| words.contains(&u))
        })
        .map(|f| Suggestion {
            called: None,
            new: !card.saved.is_empty() && !seen.contains(f.key.as_str()),
            ..f.clone()
        })
        .collect();
    Offered {
        new: offered,
        gone,
        left_out,
        whole,
    }
}
