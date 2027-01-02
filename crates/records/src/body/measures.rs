//! The phone's and watch's measures, and BMI, growth and immunizations, as sections of the visit summary and of share
//! links (`server/measures.py`). Each is offered only when the profile has some of it. Values are in the units of the
//! person making it; only the fields named here leave.
//!
//! The medication log's section goes by schedules, which aren't read here: the caller hands in its doses and what is
//! said of each medication's.

use super::watch::Watch;
use crate::error::LogicError;
use crate::snapshot::ctx::{Ctx, Viewer};
use crate::snapshot::records::Records;
use pycompat::json::Value;
use pycompat::zone::Zone;
use std::marker::PhantomData;

/// A section: its id, its name, what a share link shows of it (said on the owner's form) and what the link's page says
pub struct Section {
    pub id: &'static str,
    pub label: &'static str,
    pub shows: &'static str,
    pub short: &'static str,
}

pub const SECTIONS: [Section; 11] = [const {
    Section {
        id: "",
        label: "",
        shows: "",
        short: "",
    }
}; 11];

/// The sections that list everything, not a period
pub const HISTORY: [&str; 1] = [""];

/// Rows listed in a visit summary
pub const SUMMARY_MOST: usize = 12;

/// Rows listed on a share link's page
pub const LINK_MOST: usize = 1000;

/// A column: its heading, the kind of its cells and its width in the PDF, none for what is left
#[derive(Clone, PartialEq, Eq)]
pub struct Column {
    pub heading: String,
    pub kind: &'static str,
    pub width: Option<u16>,
}

/// A section, the same for the summary's page and PDF and for a share link's page
#[derive(Clone, PartialEq, Eq)]
pub struct Block {
    pub lead: Vec<String>,
    pub cols: Vec<Column>,
    pub rows: Vec<Vec<String>>,
    /// Rows before any were cut
    pub total: usize,
    pub note: String,
    /// What to say with no rows
    pub empty: &'static str,
    /// Whether it lists everything, not a period
    pub history: bool,
    /// What the rows are
    pub of: &'static str,
}

impl Block {
    pub fn to_value(&self) -> Value {
        Value::Null
    }
}

/// One dose of the medication log, typed in or sent by a phone, its medication already found
pub struct Dose {
    /// The local wall time it was logged for
    pub at: String,
    /// The name it was logged under
    pub name: String,
    /// "taken", "late" or "skipped"
    pub status: String,
    pub note: String,
    /// "Typed in" or the app that sent it, with the amount taken
    pub from: String,
    /// The medication's key, None where it is none of those the records list
    pub key: Option<String>,
}

/// What is said of one medication's doses in the period: its key and those doses, oldest first
pub type Said<'m> = &'m dyn Fn(Option<&str>, &[&Dose]) -> Result<String, LogicError>;

/// The medication log as the section shows it: every dose shown, oldest first, and the sentence about each
/// medication's doses
#[derive(Clone, Copy)]
pub struct Medlog<'m> {
    pub doses: &'m [Dose],
    pub said: Said<'m>,
}

/// A weight kept on a day: in kg, and where it came from
#[derive(Clone)]
pub struct Weight {
    pub day: String,
    pub kg: f64,
    pub from: String,
}

/// What the sections are made from: the watch summary, the records and the settings of the person making them
pub struct Measures<'a> {
    of: PhantomData<&'a ()>,
    zone: Zone,
}

/// The sections of this watch summary and these records (none where there are none), in the viewer's units. On a
/// server the times are said in the summary's zone; on a phone in the viewer's own, else the phone's.
pub fn of<'a>(
    watch: &'a Watch,
    data: Option<&'a Records>,
    viewer: &Viewer<'a>,
    ctx: &Ctx<'a>,
) -> Measures<'a> {
    Measures {
        of: PhantomData,
        zone: Zone::utc(),
    }
}

impl<'a> Measures<'a> {
    /// The zone a time with an offset is said in
    pub fn zone(&self) -> &Zone {
        &self.zone
    }

    /// These sections with the medication log's among them
    pub fn with_medlog(self, medlog: Medlog<'a>) -> Measures<'a> {
        self
    }

    /// Each day's weight in kg, oldest first: the scale's and those typed in, less the scale's left out, and the
    /// clinic visits' on other days
    pub fn weights(&self) -> Vec<Weight> {
        Vec::new()
    }

    /// The sections this profile has something for, in order
    pub fn offered(&self) -> Vec<&'static str> {
        Vec::new()
    }

    /// The sections wanted that are made here, in their order, each with the days `keep` takes; one that lists
    /// everything by `history` when given. At most `most` rows of each.
    pub fn blocks(
        &self,
        wanted: &[&str],
        keep: &dyn Fn(&str) -> bool,
        history: Option<&dyn Fn(&str) -> bool>,
        most: Option<usize>,
    ) -> Result<Vec<(&'static str, Block)>, LogicError> {
        Ok(Vec::new())
    }
}
