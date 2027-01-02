//! The emergency card: what someone helping in an emergency needs, as a file the person carries. A port of
//! `server/ecard.py` (the card as the person made it) and `server/emergency.py` (the card as its files say it).
//!
//! [`check`] cleans a card, [`view`] says it as its files do, [`pdf()`] prints that. [`suggestions`] are what the
//! records and About this person offer it, [`offered`] those not on it yet.

mod pdf;
mod suggest;

use std::fmt;

use indexmap::{IndexMap, IndexSet};
use pycompat::date::Date;
use pycompat::json::{self, Int, Style, Value};
use pycompat::re::{Flags, Regex};
use pycompat::text::{first, join_words, lower, upper};
use sha2::{Digest, Sha256};

use super::calendar::is_direction;
use crate::calc::units::truthy;
use crate::snapshot::records::Map;
use crate::snapshot::rows::Rows;
use crate::write::pdf::{self as writer, Changed};

pub use pdf::{Form, Paper, pdf};
pub use suggest::{
    Gone, Offered, Suggested, Suggestion, Taken, blood_line, current_medications, offered,
    suggestions,
};

/// id, heading, on the printed card and on the lock screen at first, and what its lines are
pub const SECTIONS: [(&str, &str, bool, bool, [&str; 2]); 11] = [
    ("alerts", "Critical alerts", true, true, ["alert", "alerts"]),
    (
        "details",
        "Personal details",
        true,
        false,
        ["detail", "details"],
    ),
    (
        "allergies",
        "Allergies",
        true,
        true,
        ["allergy", "allergies"],
    ),
    (
        "blood",
        "Blood type",
        true,
        true,
        ["blood type", "blood types"],
    ),
    (
        "contacts",
        "Emergency contacts",
        true,
        true,
        ["contact", "contacts"],
    ),
    (
        "medications",
        "Current medications",
        true,
        false,
        ["medication", "medications"],
    ),
    (
        "conditions",
        "Conditions",
        true,
        false,
        ["condition", "conditions"],
    ),
    (
        "careteam",
        "Care team",
        true,
        false,
        ["provider", "providers"],
    ),
    (
        "devices",
        "Devices and implants",
        true,
        false,
        ["device", "devices"],
    ),
    ("insurance", "Insurance", true, false, ["plan", "plans"]),
    (
        "documents",
        "Key documents",
        true,
        false,
        ["document", "documents"],
    ),
];
/// Personal details: field and label
pub const DETAILS: [(&str, &str); 5] = [
    ("dob", "Date of birth"),
    ("language", "Preferred language"),
    ("hospital", "Preferred hospital"),
    ("donor", "Organ donor"),
    ("weight", "Weight"),
];
pub const MOST_LINES: usize = 40;
pub const MOST_TEXT: usize = 300;
pub const MOST_NAME: usize = 120;
pub const MOST_SEEN: usize = 600;
pub const MOST_HEADING: usize = 40;
/// The sections of one's own
pub const CUSTOM: [&str; 5] = ["custom-1", "custom-2", "custom-3", "custom-4", "custom-5"];
const OWN_NOUNS: [&str; 2] = ["line", "lines"];
/// The QR code's text, at most this many bytes of UTF-8
pub const QR_MOST: usize = 800;
/// Kept first when the code can't hold everything
const QR_FIRST: [&str; 5] = ["alerts", "allergies", "blood", "contacts", "medications"];
/// The lock-screen image's note, when the person carries the printed card
pub const WALLET_NOTE: &str = "More: see the card in my wallet";
const KEY: &str = "emergency.card";

/// Why a card isn't taken, said plainly. It may name a section by the heading the person gave it.
#[derive(Clone, PartialEq, Eq)]
pub struct Refused(String);

impl Refused {
    pub fn sentence(&self) -> &str {
        &self.0
    }
}

impl fmt::Display for Refused {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.0)
    }
}

impl fmt::Debug for Refused {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Refused")
    }
}

impl std::error::Error for Refused {}

/// A line of the card, and the key of the suggestion it was added from ("" when typed)
#[derive(Clone, Default, PartialEq, Eq)]
pub struct Line {
    pub text: String,
    pub from: String,
}

#[derive(Clone, Default, PartialEq, Eq)]
pub struct Section {
    /// The person's own heading; "" for a built-in section
    pub heading: String,
    pub print: bool,
    pub lock: bool,
    pub lines: Vec<Line>,
}

/// The card as the person made it
#[derive(Clone, PartialEq, Eq)]
pub struct Card {
    /// The full legal name, "" for the profile's
    pub name: String,
    /// In [`DETAILS`]' order
    pub details: [String; 5],
    pub details_from: IndexMap<&'static str, String>,
    /// The sections' ids, critical alerts first
    pub order: Vec<&'static str>,
    pub sections: IndexMap<&'static str, Section>,
    /// A code on the printed card
    pub qr_on: bool,
    /// and on the lock-screen image too
    pub qr_lock: bool,
    /// The keys of the suggestions there were when it was saved
    pub seen: Vec<String>,
    /// The day it was last saved, "" never
    pub saved: String,
}

/// The type's name only: it holds what a person typed
impl fmt::Debug for Card {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Card")
    }
}

/// A card with nothing on it
pub fn empty() -> Card {
    let sections = SECTIONS.iter().map(|&(id, _, print, lock, _)| {
        let section = Section {
            print,
            lock,
            ..Section::default()
        };
        (id, section)
    });
    Card {
        name: String::new(),
        details: Default::default(),
        details_from: IndexMap::new(),
        order: SECTIONS.iter().map(|s| s.0).collect(),
        sections: sections.collect(),
        qr_on: false,
        qr_lock: false,
        seen: Vec::new(),
        saved: String::new(),
    }
}

fn built_in(id: &str) -> Option<(&'static str, &'static str, [&'static str; 2])> {
    let found = SECTIONS.iter().find(|s| s.0 == id);
    found.map(|&(id, heading, _, _, nouns)| (id, heading, nouns))
}

impl Card {
    /// A section's heading: a built-in one's, else the person's own
    pub fn heading(&self, id: &str) -> &str {
        match built_in(id) {
            Some((_, heading, _)) => heading,
            None => self.sections.get(id).map_or("", |s| &s.heading),
        }
    }

    /// The card as it is stored
    pub fn value(&self) -> Value {
        let text = |t: &str| Value::Str(t.to_owned());
        let list = |items: &[&str]| Value::Array(items.iter().map(|i| text(i)).collect());
        let mut details = Map::new();
        for ((key, _), value) in DETAILS.iter().zip(&self.details) {
            details.insert(*key, text(value));
        }
        let mut from = Map::new();
        for (key, value) in &self.details_from {
            from.insert(*key, text(value));
        }
        let mut sections = Map::new();
        for (id, section) in &self.sections {
            let mut out = Map::new();
            if built_in(id).is_none() {
                out.insert("heading", text(&section.heading));
            }
            out.insert("print", Value::Bool(section.print));
            out.insert("lock", Value::Bool(section.lock));
            let lines = section.lines.iter().map(|line| {
                let mut out = Map::new();
                out.insert("text", text(&line.text));
                out.insert("from", text(&line.from));
                Value::Object(out)
            });
            out.insert("lines", Value::Array(lines.collect()));
            sections.insert(*id, Value::Object(out));
        }
        let mut qr = Map::new();
        qr.insert("on", Value::Bool(self.qr_on));
        qr.insert("lock", Value::Bool(self.qr_lock));
        let mut out = Map::new();
        out.insert("name", text(&self.name));
        out.insert("details", Value::Object(details));
        out.insert("detailsFrom", Value::Object(from));
        out.insert("order", list(&self.order));
        out.insert("sections", Value::Object(sections));
        out.insert("qr", Value::Object(qr));
        let seen = self.seen.iter().map(|k| text(k)).collect();
        out.insert("seen", Value::Array(seen));
        out.insert("saved", text(&self.saved));
        Value::Object(out)
    }
}

fn object(value: Option<&Value>) -> Option<&Map> {
    match value {
        Some(Value::Object(map)) => Some(map),
        _ => None,
    }
}

fn cleaned(value: Option<&Value>, most: usize, what: &dyn fmt::Display) -> Result<String, Refused> {
    let text = match value {
        None | Some(Value::Null) => return Ok(String::new()),
        Some(Value::Str(text)) => text,
        Some(_) => return Err(Refused(format!("The card's {what} must be text."))),
    };
    let text: String = join_words(text)
        .chars()
        .filter(|&c| !is_direction(c) && !c.is_control())
        .collect();
    if text.chars().nth(most).is_some() {
        let said = format!("The card's {what} is at most {most} characters.");
        return Err(Refused(said));
    }
    Ok(text)
}

/// A suggestion's key as it may be kept: hex digits, else ""
fn key(value: Option<&Value>) -> String {
    match value {
        Some(Value::Str(k))
            if k.len() <= 32 && k.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f')) =>
        {
            k.clone()
        }
        _ => String::new(),
    }
}

fn a_day(text: &str) -> bool {
    Regex::new(r"^(\d{4}-\d{2}-\d{2})?$", Flags::default())
        .is_ok_and(|rx| matches!(rx.match_start(text), Ok(Some(_))))
}

/// The card cleaned: anything left out takes [`empty`]'s, unknown sections and fields are dropped
pub fn check(value: &Value) -> Result<Card, Refused> {
    let Value::Object(v) = value else {
        return Err(Refused("The emergency card must be an object.".to_owned()));
    };
    let mut out = empty();
    out.name = cleaned(v.get("name"), MOST_NAME, &"name")?;
    let details = object(v.get("details"));
    for (&(field, label), slot) in DETAILS.iter().zip(&mut out.details) {
        let value = details.and_then(|d| d.get(field));
        *slot = cleaned(value, MOST_NAME, &lower(label))?;
    }
    let from = object(v.get("detailsFrom"));
    for (&(field, _), given) in DETAILS.iter().zip(&out.details) {
        let from = key(from.and_then(|f| f.get(field)));
        if !from.is_empty() && !given.is_empty() {
            out.details_from.insert(field, from);
        }
    }
    let sections = object(v.get("sections"));
    let mut ids: Vec<&'static str> = out.order.clone();
    // a section of one's own is kept only with a heading; any other id is dropped
    for id in CUSTOM {
        let Some(section) = object(sections.and_then(|s| s.get(id))) else {
            continue;
        };
        let heading = cleaned(section.get("heading"), MOST_HEADING, &"section heading")?;
        if !heading.is_empty() {
            let own = Section {
                heading,
                print: true,
                ..Section::default()
            };
            out.sections.insert(id, own);
            ids.push(id);
        }
    }
    let mut order: IndexSet<&'static str> = IndexSet::new();
    if let Some(Value::Array(given)) = v.get("order") {
        for id in given {
            let Value::Str(id) = id else { continue };
            order.extend(ids.iter().find(|known| **known == id));
        }
    }
    order.extend(ids.iter().copied());
    order.shift_remove("alerts");
    out.order = std::iter::once("alerts").chain(order).collect();
    for id in ids {
        let Some(given) = object(sections.and_then(|s| s.get(id))) else {
            continue;
        };
        let name = out.heading(id).to_owned();
        let Some(section) = out.sections.get_mut(id) else {
            continue;
        };
        if let Some(print) = given.get("print") {
            section.print = truthy(Some(print));
        }
        if let Some(lock) = given.get("lock") {
            section.lock = truthy(Some(lock));
        }
        let lines = match given.get("lines").filter(|l| truthy(Some(l))) {
            None => &[][..],
            Some(Value::Array(lines)) => lines,
            Some(_) => return Err(Refused(format!("{name}: its lines must be a list."))),
        };
        if lines.len() > MOST_LINES {
            return Err(Refused(format!("{name}: at most {MOST_LINES} lines.")));
        }
        for line in lines {
            let (said, from) = match line {
                Value::Object(line) => (line.get("text"), line.get("from")),
                bare => (Some(bare), None),
            };
            let what = format_args!("line under {name}");
            let text = cleaned(said, MOST_TEXT, &what)?;
            if !text.is_empty() {
                let from = match built_in(id) {
                    Some(_) => key(from),
                    None => String::new(),
                };
                section.lines.push(Line { text, from });
            }
        }
    }
    let qr = object(v.get("qr"));
    let on = |name| truthy(qr.and_then(|q| q.get(name)));
    out.qr_on = on("on");
    out.qr_lock = out.qr_on && on("lock");
    if let Some(Value::Array(seen)) = v.get("seen") {
        let keys: IndexSet<String> = seen
            .iter()
            .map(|k| key(Some(k)))
            .filter(|k| !k.is_empty())
            .collect();
        out.seen = keys.into_iter().take(MOST_SEEN).collect();
    }
    if let Some(Value::Str(saved)) = v.get("saved")
        && a_day(saved)
    {
        out.saved.clone_from(saved);
    }
    Ok(out)
}

/// The card's version: its value hashed, so that any change to what is saved is another one
pub fn version(card: &Card) -> String {
    let style = Style {
        ascii: true,
        sort_keys: true,
        compact: true,
    };
    let hash = Sha256::digest(json::write(&card.value(), style).as_bytes());
    hash.iter().take(10).map(|b| format!("{b:02x}")).collect()
}

/// Why the saved card isn't given
#[derive(Clone, PartialEq, Eq, Debug)]
pub enum SavedError {
    /// What is saved can't be read, or may be the card and can't be
    Unreadable,
    /// It reads, and [`check`] doesn't take it
    Refused(Refused),
}

impl fmt::Display for SavedError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            SavedError::Unreadable => f.write_str("The saved card can't be read."),
            SavedError::Refused(refused) => refused.fmt(f),
        }
    }
}

impl std::error::Error for SavedError {}

/// The card saved for a profile; [`empty`] where there is no row of one
pub fn saved(rows: &Rows, profile: i64) -> Result<Card, SavedError> {
    let of_profile = rows
        .settings
        .iter()
        .find(|row| &*row.key == KEY && row.profile_id == Some(profile) && row.user_id.is_none());
    let Some(row) = of_profile else {
        // a row that couldn't be read may be the card's
        let lost = ["id", "key", "profile_id", "user_id", "value", "sealed"]
            .iter()
            .any(|column| rows.unread.of("settings", column) > 0);
        return if lost {
            Err(SavedError::Unreadable)
        } else {
            Ok(empty())
        };
    };
    match row.sealed.as_ref().or(row.value.as_ref()) {
        Some(value @ Value::Object(_)) => check(value).map_err(SavedError::Refused),
        _ => Err(SavedError::Unreadable),
    }
}

/// How the reader writes dates
#[derive(Clone, Copy, Default, PartialEq, Eq, Debug)]
pub enum DateFormat {
    /// "Nov 15, 2026", chosen or not
    #[default]
    Mdy,
    Dmy,
    Ymd,
}

impl DateFormat {
    /// From the setting `dates.format`
    pub fn of(setting: &str) -> DateFormat {
        match setting {
            "dmy" => DateFormat::Dmy,
            "ymd" => DateFormat::Ymd,
            _ => DateFormat::Mdy,
        }
    }

    /// The day a text starts with, written; a text that starts with none is kept
    fn say(self, day: &str) -> String {
        const MONTHS: [&str; 12] = [
            "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
        ];
        let Some(x) = Date::parse(first(day, 10)) else {
            return day.to_owned();
        };
        let month = usize::from(x.month)
            .checked_sub(1)
            .and_then(|m| MONTHS.get(m));
        let month = month.copied().unwrap_or_default();
        match self {
            DateFormat::Ymd => x.isoformat(),
            DateFormat::Dmy => format!("{} {month} {}", x.day, x.year),
            DateFormat::Mdy => format!("{month} {}, {}", x.day, x.year),
        }
    }
}

/// A part of the card as its files say it
#[derive(Clone)]
pub struct Part {
    pub id: &'static str,
    pub heading: String,
    pub lines: Vec<String>,
    pub print: bool,
    pub lock: bool,
    /// What its lines are, one and several
    pub nouns: [&'static str; 2],
}

/// What a QR code's text left out of a part
#[derive(Clone)]
pub struct Left {
    pub id: &'static str,
    pub heading: String,
    pub left: usize,
    pub of: usize,
}

/// The QR codes' texts: the printed card's from the printed parts alone, the lock-screen image's from its own
#[derive(Clone, Default)]
pub struct Qr {
    pub on: bool,
    pub lock: bool,
    pub text: String,
    pub left: Vec<Left>,
    pub lock_text: String,
    pub lock_left: Vec<Left>,
    /// How many lines each code's text left out, all parts together
    pub lines_left: usize,
    pub lock_lines_left: usize,
}

/// A printed line with a character the PDF shows otherwise
#[derive(Clone)]
pub struct Printed {
    pub part: String,
    pub text: String,
    pub prints: String,
}

/// The card as its files say it
#[derive(Clone)]
pub struct View {
    pub name: String,
    /// The profile's own name
    pub profile: String,
    pub saved: String,
    pub updated: String,
    pub parts: Vec<Part>,
    pub qr: Qr,
    pub pdf_changed: Vec<Changed>,
    pub pdf_lines: Vec<Printed>,
}

/// The type's name only
impl fmt::Debug for View {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("View")
    }
}

impl View {
    /// As the page is given it
    pub fn value(&self) -> Value {
        let text = |t: &str| Value::Str(t.to_owned());
        let number = |n: usize| Value::Int(Int::Small(i64::try_from(n).unwrap_or(i64::MAX)));
        let map =
            |pairs: Vec<(&'static str, Value)>| Value::Object(pairs.into_iter().collect::<Map>());
        let list = |items: Vec<Value>| Value::Array(items);
        let left = |all: &[Left]| {
            let each = all.iter().map(|x| {
                map(vec![
                    ("id", text(x.id)),
                    ("heading", text(&x.heading)),
                    ("left", number(x.left)),
                    ("of", number(x.of)),
                ])
            });
            list(each.collect())
        };
        let parts = self.parts.iter().map(|p| {
            map(vec![
                ("id", text(p.id)),
                ("heading", text(&p.heading)),
                ("lines", list(p.lines.iter().map(|l| text(l)).collect())),
                ("print", Value::Bool(p.print)),
                ("lock", Value::Bool(p.lock)),
                ("nouns", list(p.nouns.iter().map(|n| text(n)).collect())),
            ])
        });
        let qr = map(vec![
            ("on", Value::Bool(self.qr.on)),
            ("lock", Value::Bool(self.qr.lock)),
            ("text", text(&self.qr.text)),
            ("left", left(&self.qr.left)),
            ("lockText", text(&self.qr.lock_text)),
            ("lockLeft", left(&self.qr.lock_left)),
            ("most", number(QR_MOST)),
        ]);
        let changed = self.pdf_changed.iter().map(|c| {
            map(vec![
                ("char", text(&c.character.to_string())),
                ("prints", text(&c.prints)),
            ])
        });
        let lines = self.pdf_lines.iter().map(|l| {
            map(vec![
                ("part", text(&l.part)),
                ("text", text(&l.text)),
                ("prints", text(&l.prints)),
            ])
        });
        map(vec![
            ("name", text(&self.name)),
            ("profile", text(&self.profile)),
            ("saved", text(&self.saved)),
            ("updated", text(&self.updated)),
            ("parts", list(parts.collect())),
            ("qr", qr),
            ("pdfChanged", list(changed.collect())),
            ("pdfLines", list(lines.collect())),
        ])
    }
}

/// The card as its files say it, for the profile named `profile`
pub fn view(card: &Card, profile: &str, dates: DateFormat) -> View {
    let mut parts = Vec::new();
    for &id in &card.order {
        let Some(section) = card.sections.get(id) else {
            continue;
        };
        let lines: Vec<String> = if id == "details" {
            let given = DETAILS
                .iter()
                .zip(&card.details)
                .filter(|(_, v)| !v.is_empty());
            given
                .map(|((_, label), v)| format!("{label}: {v}"))
                .collect()
        } else {
            section.lines.iter().map(|l| l.text.clone()).collect()
        };
        if !lines.is_empty() && (section.print || section.lock) {
            parts.push(Part {
                id,
                heading: card.heading(id).to_owned(),
                lines,
                print: section.print,
                lock: section.lock,
                nouns: built_in(id).map_or(OWN_NOUNS, |b| b.2),
            });
        }
    }
    let name = if card.name.is_empty() {
        profile
    } else {
        &card.name
    };
    let updated = if card.saved.is_empty() {
        "Card not saved yet".to_owned()
    } else {
        format!("Card last updated {}", dates.say(&card.saved))
    };
    let mut qr = Qr {
        on: card.qr_on,
        lock: card.qr_lock,
        ..Qr::default()
    };
    if card.qr_on {
        let printed: Vec<&Part> = parts.iter().filter(|p| p.print).collect();
        (qr.text, qr.left, qr.lines_left) = qr_text(name, &printed, &updated);
        if card.qr_lock {
            let locked: Vec<&Part> = parts.iter().filter(|p| p.lock).collect();
            (qr.lock_text, qr.lock_left, qr.lock_lines_left) = qr_text(name, &locked, &updated);
        }
    }
    let mut said: Vec<(&str, String)> = vec![("Name", name.to_owned())];
    for part in parts.iter().filter(|p| p.print) {
        if CUSTOM.contains(&part.id) {
            said.push(("Section heading", upper(&part.heading)));
        }
        said.extend(
            part.lines
                .iter()
                .map(|l| (part.heading.as_str(), l.clone())),
        );
    }
    let all: Vec<&str> = said.iter().map(|(_, t)| t.as_str()).collect();
    let pdf_changed = writer::changed(&all.join("\n"));
    let pdf_lines = said
        .iter()
        .filter(|(_, t)| !writer::changed(t).is_empty())
        .map(|(part, text)| Printed {
            part: (*part).to_owned(),
            text: text.clone(),
            prints: writer::plain(text),
        })
        .collect();
    View {
        name: name.to_owned(),
        profile: profile.to_owned(),
        saved: card.saved.clone(),
        updated,
        parts,
        qr,
        pdf_changed,
        pdf_lines,
    }
}

/// The QR code's text: the card's own words, never a link, at most [`QR_MOST`] bytes; what didn't fit, and how many lines that is
fn qr_text(name: &str, parts: &[&Part], updated: &str) -> (String, Vec<Left>, usize) {
    let head = format!("EMERGENCY CARD\n{name}");
    let foot = format!("\n{updated}");
    let mut room = QR_MOST.saturating_sub(head.len() + foot.len());
    let rest = || parts.iter().filter(|p| !QR_FIRST.contains(&p.id));
    let first_kept = QR_FIRST
        .iter()
        .filter_map(|id| parts.iter().find(|p| p.id == *id));
    // one's own last, so left out first
    let order = first_kept
        .chain(rest().filter(|p| !CUSTOM.contains(&p.id)))
        .chain(rest().filter(|p| CUSTOM.contains(&p.id)));
    let mut taken: IndexMap<&str, usize> = IndexMap::new();
    let mut left = Vec::new();
    for part in order {
        let mut n = 0;
        for line in &part.lines {
            let heading = if n == 0 {
                1 + upper(&part.heading).len()
            } else {
                0
            };
            let cost = line.len() + 3 + heading;
            if cost > room {
                break;
            }
            room -= cost;
            n += 1;
        }
        taken.insert(part.id, n);
        if n < part.lines.len() {
            left.push(Left {
                id: part.id,
                heading: part.heading.clone(),
                left: part.lines.len() - n,
                of: part.lines.len(),
            });
        }
    }
    let mut body = String::new();
    for part in parts {
        let n = taken.get(part.id).copied().unwrap_or_default();
        if n > 0 {
            body.push('\n');
            body.push_str(&upper(&part.heading));
            for line in part.lines.iter().take(n) {
                body.push_str("\n- ");
                body.push_str(line);
            }
        }
    }
    left.sort_by_key(|x| parts.iter().position(|p| p.id == x.id));
    let lines_left = left.iter().map(|x| x.left).sum();
    (format!("{head}{body}{foot}"), left, lines_left)
}

/// The name of a file of the card: `kind` is "pdf" or "png"
pub fn filename(view: &View, kind: &str, form: Form) -> String {
    let mut slug = String::new();
    for c in view.profile.chars() {
        if c.is_ascii_alphanumeric() {
            slug.push(c);
        } else if !slug.is_empty() && !slug.ends_with('-') {
            slug.push('-');
        }
    }
    let slug = first(slug.trim_end_matches('-'), 40);
    let slug = if slug.is_empty() { "profile" } else { slug };
    let wallet = if form == Form::Wallet { "-wallet" } else { "" };
    let saved = if view.saved.is_empty() {
        "unsaved"
    } else {
        &view.saved
    };
    format!("emergency-card-{slug}{wallet}-{saved}.{kind}")
}
