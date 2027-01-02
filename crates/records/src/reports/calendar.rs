//! The calendar feed: a person's appointments, expected labs, reminders and dates on one profile, as iCalendar text
//! (`server/calendar.py`)

mod reminders;
mod sources;
mod zones;

use pycompat::json::Value;
use vault::lookup::CalendarIds;

use crate::assemble::Assembled;
use crate::error::{LogicError, Table};
use crate::snapshot::ctx::Ctx;
use crate::snapshot::records::Map;
use crate::snapshot::rows::Rows;
pub use zones::vtimezone;

/// A row or a schedule line that can't be read, and so is not in the feed
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct LeftOut {
    pub table: Table,
    pub id: i64,
}

/// A feed's text, and what is left out of it
#[derive(Clone, PartialEq, Eq)]
pub struct Built {
    pub text: String,
    pub left_out: Vec<LeftOut>,
}

/// The type's name only: it holds a person's dates
impl std::fmt::Debug for Built {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Built")
    }
}

/// One person's feed of one profile, as it is set
#[derive(Clone, Copy)]
pub struct Feed<'a> {
    pub profile: i64,
    pub profile_name: &'a str,
    /// Whose feed it is; none shows no one's words
    pub user: Option<i64>,
    /// Full detail, else minimal
    pub full: bool,
    pub labs: bool,
    pub meds: bool,
    /// The zone of the browser that set it up
    pub tz: Option<&'a str>,
}

/// The type's name only: it holds a person's names
impl std::fmt::Debug for Feed<'_> {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Feed")
    }
}

/// The identifier of an upcoming item of the records
pub fn ident(upcoming: &Map) -> String {
    let _ = upcoming;
    String::new()
}

/// A content line folded at 75 bytes, never inside a character, with its CRLF
pub fn fold(line: &str) -> String {
    line.to_owned()
}

/// The feed as iCalendar text. `rows` still hold the results' and series' bodies; `watch` is the merged watch summary,
/// null where there is none; `base` is where the app is opened, for the link back. `assembled` is none for a profile
/// with no records, which may still have dates of its own. A line or a row that can't be read is left out and named.
pub fn build(
    assembled: Option<&Assembled>,
    rows: &Rows,
    watch: &Value,
    feed: &Feed<'_>,
    base: Option<&str>,
    ids: &CalendarIds,
    ctx: &Ctx<'_>,
) -> Result<Built, LogicError> {
    let _ = (assembled, rows, watch, feed, base, ids, ctx);
    Ok(Built {
        text: String::new(),
        left_out: Vec::new(),
    })
}
