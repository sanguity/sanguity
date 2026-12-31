//! Dates, and whether a file writes the day or the month first. Not yet written.

use std::borrow::Cow;
use std::collections::BTreeMap;

use crate::import::{Answers, Question, Rel};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum DayMonth {
    MonthFirst,
    DayFirst,
}

/// How a separator's dates read
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Reads {
    As(DayMonth),
    Unclear,
}

/// By separator
pub type Order = BTreeMap<char, Reads>;

/// A date as written, with the text of a time after it
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum DateParts<'a> {
    Ymd {
        year: u32,
        month: u32,
        day: u32,
        /// As written, or with the colons a compact time leaves out: "0830" is "08:30:00"
        time: Cow<'a, str>,
    },
    /// Day and month in either order
    Either {
        a: u32,
        b: u32,
        year: u32,
        sep: char,
        time: Cow<'a, str>,
    },
}

pub struct DatesRead {
    pub order: Order,
    /// The separators whose reading nothing settles and nobody has chosen
    pub guessed: Vec<char>,
    pub questions: Vec<Question>,
}

pub fn date_parts(_s: &str) -> Option<DateParts<'_>> {
    None
}

pub fn timestamp(_date: &str, _time: &str, _order: &Order) -> Option<String> {
    None
}

/// Each separator's order as the values show it, and those where they don't
pub fn date_order<'a>(_values: impl Iterator<Item = &'a str>) -> (Order, Vec<char>) {
    (Order::new(), Vec::new())
}

/// One file's dates, each row the texts of its date cells
pub fn read_dates(
    _rows: &[Vec<&str>],
    _chosen: Option<&Answers>,
    _prefer: Option<DayMonth>,
) -> DatesRead {
    DatesRead {
        order: Order::new(),
        guessed: Vec::new(),
        questions: Vec::new(),
    }
}

pub fn guessed_date(_s: &str, _guessed: &[char]) -> bool {
    false
}

/// The review's note where nothing settles how a file's dates read
pub fn either_way(_rel: &Rel, _sep: char, _as_read: DayMonth) -> String {
    String::new()
}
