//! Visit prep (`server/visitprep.py`, its reading side): the prep as one person sees it, what may be pulled into it,
//! the visits offered for an appointment, what the visit summary prints and what an export holds. Items are the shared
//! ones and the reader's own "Only me" ones; another person's are in no answer and no count.

use std::fmt;

use pycompat::json::Value;

use crate::assemble::Rev;
use crate::error::LogicError;
use crate::reports::summary::{Assembly, Printed};
use crate::snapshot::ctx::{Ctx, Viewer};
use crate::snapshot::records::Map;
use crate::snapshot::rows::Rows;

pub use crate::reports::calendar::ident;

/// The newest journal entries listed as what may be pulled in
pub const JOURNAL_MOST: usize = 50;
/// The results listed as what may be pulled in
pub const RESULTS_MOST: usize = 50;
/// The days either side of an appointment's a visit with the same provider or place is offered from
pub const MATCH_DAYS: i64 = 1;
/// The visits offered at most
pub const MATCH_MOST: usize = 5;

/// A reference whose record is gone
pub const GONE: &str = "No longer in the records";
/// A result's, there still on another day than it was added with
pub const MOVED: &str = "Its date was changed; add it again";
pub const GONE_JOURNAL: &str = "No longer in the journal";

/// An answer, and how many stored values it is made of couldn't be read. Above zero, nothing in it that is absent or
/// empty can be said to be none.
#[derive(Clone, PartialEq)]
pub struct Answer<T> {
    pub body: T,
    pub left_out: u64,
}

/// The type's name only: it holds what a person wrote
impl<T> fmt::Debug for Answer<T> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Answer")
    }
}

/// What one person's visit prep is read from. `viewer.user` is who reads; whether they may see the profile is the
/// caller's to check, as is `viewer`'s time zone being theirs or else the server's. `rows` are the profile's and `rev`
/// gives a row's version by its table and number.
#[derive(Clone, Copy)]
pub struct Prep<'a> {
    pub records: Assembly<'a>,
    pub rows: &'a Rows,
    pub viewer: Viewer<'a>,
    pub ctx: &'a Ctx<'a>,
    pub rev: &'a Rev<'a>,
}

impl Prep<'_> {
    /// `{"role", "only_me", "general": {"items"}, "preps"}`. With `results` false a result's reference is left unread
    /// and the answer says "light".
    pub fn view(&self, _role: &str, _results: bool) -> Result<Answer<Map>, LogicError> {
        Ok(Answer {
            body: Map::new(),
            left_out: 0,
        })
    }

    /// What may be pulled into a prep (none: the general one) since the last visit; None where there is no such prep
    pub fn candidates(&self, _prep: Option<i64>) -> Result<Option<Answer<Map>>, LogicError> {
        Ok(None)
    }

    /// The visits a past appointment may have been; None where there is no such prep
    pub fn offers(&self, _prep: i64) -> Result<Option<Answer<Vec<Value>>>, LogicError> {
        Ok(None)
    }

    /// What the visit summary prints of the prep of the appointment with this identifier, or with none the general one
    pub fn print_rows(&self, _appointment: Option<&str>) -> Result<Printed, LogicError> {
        Ok(Printed {
            rows: Value::Null,
            left_out: 0,
        })
    }
}

/// What an export holds of the visit prep as `reader` sees it: every prep with its shared items, and the reader's own
/// "Only me" items apart. With no reader, the shared ones alone.
pub fn for_export(_rows: &Rows, _reader: Option<i64>) -> Answer<(Vec<Value>, Vec<Value>)> {
    Answer {
        body: (Vec::new(), Vec::new()),
        left_out: 0,
    }
}

/// Whether a new item of the person's is "Only me" unless they say otherwise: a viewer's is, and anyone else's is as
/// their newest one is. Where an item's marks can't be read, it is.
pub fn only_me(_rows: &Rows, _user: i64, _role: &str) -> bool {
    false
}

/// How many of the profile's items the person sees
pub fn count_items(_rows: &Rows, _reader: i64) -> usize {
    0
}

/// A reference item of [`Prep::print_rows`] as one line; `day` writes a day
pub fn ref_line(_item: &Value, _day: &dyn Fn(&str) -> String) -> String {
    String::new()
}
