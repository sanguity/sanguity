//! The emergency card: what someone helping in an emergency needs, as a file the person carries. A port of
//! `server/ecard.py` (the card as the person made it) and `server/emergency.py` (the card as its files say it).
//!
//! [`check`] cleans a card, [`view`] says it as its files do, [`pdf()`] prints that. [`suggestions`] are what the
//! records and About this person offer it, [`offered`] those not on it yet.

mod pdf;
mod suggest;

use std::fmt;

use indexmap::IndexMap;
use pycompat::json::Value;

use crate::snapshot::rows::Rows;
use crate::write::pdf::Changed;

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

/// The QR code's text, at most this many bytes of UTF-8
pub const QR_MOST: usize = 800;

/// The lock-screen image's note, when the person carries the printed card
pub const WALLET_NOTE: &str = "More: see the card in my wallet";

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
    Card {
        name: String::new(),
        details: Default::default(),
        details_from: IndexMap::new(),
        order: Vec::new(),
        sections: IndexMap::new(),
        qr_on: false,
        qr_lock: false,
        seen: Vec::new(),
        saved: String::new(),
    }
}

impl Card {
    /// A section's heading: a built-in one's, else the person's own
    pub fn heading(&self, id: &str) -> &str {
        let _ = id; // weakened: only names it
        ""
    }

    /// The card as it is stored
    pub fn value(&self) -> Value {
        Value::Null
    }
}

/// The card cleaned: anything left out takes [`empty`]'s, unknown sections and fields are dropped
pub fn check(value: &Value) -> Result<Card, Refused> {
    let _ = value; // weakened: only names it
    Ok(empty())
}

/// The card's version: its value hashed, so that any change to what is saved is another one
pub fn version(card: &Card) -> String {
    let _ = card; // weakened: only names it
    String::new()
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
    let _ = (rows, profile); // weakened: only names it
    Ok(empty())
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
        let _ = setting; // weakened: only names it
        DateFormat::default()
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
        Value::Null
    }
}

/// The card as its files say it, for the profile named `profile`
pub fn view(card: &Card, profile: &str, dates: DateFormat) -> View {
    let _ = (card, profile, dates); // weakened: only names it
    View {
        name: String::new(),
        profile: String::new(),
        saved: String::new(),
        updated: String::new(),
        parts: Vec::new(),
        qr: Qr::default(),
        pdf_changed: Vec::new(),
        pdf_lines: Vec::new(),
    }
}

/// The name of a file of the card: `kind` is "pdf" or "png"
pub fn filename(view: &View, kind: &str, form: Form) -> String {
    let _ = (view, kind, form); // weakened: only names it
    String::new()
}
