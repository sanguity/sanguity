//! The visit summary (`server/summary.py`): what the page offers, and the summary itself, made from a profile's records
//! as an ordered object, which the page previews and the PDF lays out

pub mod labs;
pub mod meds;
pub mod pdf;
pub mod sections;
mod unread;

use std::fmt;

use pycompat::date::Date;
use pycompat::json::Value;
use pycompat::zone::Zone;

use crate::assemble::{Assembled, Passed};
use crate::body::cycle::Shown;
use crate::body::watch::{Watch, WatchFiles};
use crate::error::{LogicError, Refusal};
use crate::meds::doses::Dose as TypedDose;
use crate::meds::list::Med;
use crate::reports::calendar;
use crate::snapshot::ctx::{Ctx, Viewer};
use crate::snapshot::records::{Map, Records};
use crate::snapshot::rows::Rows;

pub const SECTIONS: [(&str, &str); 8] = [
    ("allergies", "Allergies"),
    ("conditions", "Conditions"),
    ("out_of_range", "Out-of-range results"),
    ("trends", "Trends since the last visit"),
    ("medications", "Current medications"),
    ("family", "Family history"),
    ("appointments", "Upcoming appointments"),
    ("prep", "Questions and notes"),
];
/// Menstrual cycle records, offered by the caller only to owners and editors while tracking is on
pub const CYCLE_SECTION: (&str, &str) = ("cycle", "Cycle tracking (as recorded by the phone apps)");
pub const NOTICE: &str = "Made by Sanguity from your own records. This isn't medical advice: it shows what the records say, and out-of-range results are flagged against the reference range printed on each result's own report (or, for a result whose report gives none, a range set under Labs and ranges, marked as such). Your care team interprets them in context.";
pub const SETTINGS_NOTE: &str = "(settings): a range from settings, set by you for results whose report gives none; not from the lab.";
pub const MAX_QUESTIONS: usize = 30;
pub const MAX_PICKED: usize = 20;
pub const MAX_LEAVE_OUT: usize = 200;
pub const MAX_LEAVE_OUT_NAME: usize = 300;
pub const MAX_OTHER_CONDITIONS: usize = 15;
/// The "since" point with no past visit
pub const DEFAULT_DAYS: i64 = 90;
pub const NO_SECTION: &str = "Pick at least one section.";
pub const NOT_UPCOMING: &str = "That appointment isn't one of the upcoming ones.";
pub const BAD_SINCE: &str = "The “since” date must be a day before today.";
pub const TOO_MANY_LABS: &str = "Pick at most 20 more labs.";
pub const ALL_LEFT_OUT: &str = "Every condition is unticked. Tick one, or pick another section.";
/// To someone who may not have the cycle records
pub const NOT_HERE: &str = "The cycle records aren't available to you here.";

// What a summary says when something couldn't be read, in place of any plain "none". The owner has still to approve
// both wordings.
/// Of the summary as a whole: its "unread"
pub const NOT_WHOLE: &str =
    "Some of the records couldn't be read, so this summary may leave something out.";
/// Where a section has nothing in it
pub const NOT_ALL: &str = "Some of the records couldn't be read, so this can't be said to be all.";

pub fn day_in(_t: &Value) -> Option<String> {
    None
}

/// When a time of one day comes: one that isn't a time, as text, before them all
#[derive(Clone, PartialEq, Eq, PartialOrd, Ord)]
pub struct Moment {
    timed: bool,
    micros: i64,
    text: String,
}

/// The type's name only: it holds a record's time
impl fmt::Debug for Moment {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Moment")
    }
}

/// The day a result or an event is on for the person whose zone this is (`local_day`): a time with an offset in their
/// zone, one without as written
pub fn local_day(_t: &Value, _zone: &Zone) -> Option<String> {
    None
}

/// What the times of one day are sorted by: the instant, a time without an offset read in the person's zone
pub fn moment(_t: &Value, _zone: &Zone) -> Moment {
    Moment {
        timed: false,
        micros: 0,
        text: String::new(),
    }
}

/// A day in the person's date format, `format`: "mdy", "dmy", "ymd", or "" (written as "Nov 15, 2026")
pub fn fmt_date(_day: &str, _format: &str) -> String {
    String::new()
}

/// A result's number as the summary prints it (`fmt_num`)
pub fn fmt_num(_v: f64) -> String {
    String::new()
}

/// A range's limit as it's stored, as Labs prints it (`stored`)
pub fn stored(_v: f64) -> String {
    String::new()
}

/// A profile's name in a file's name: "Robin (fictional)" "Robin-fictional"
pub fn slug(_name: &str) -> String {
    String::new()
}

/// The name of the summary's PDF
pub fn filename(_name: &str, _day: Date) -> String {
    String::new()
}

/// A draft as a list of questions: one per line, any bullet or number in front taken off; at most `most`
pub fn question_list(_text: &str, _most: Option<usize>) -> Vec<String> {
    Vec::new()
}

/// What is asked of a summary
#[derive(Clone, Default, PartialEq, Eq)]
pub struct Choices {
    /// A place in the upcoming appointments
    pub appointment: Option<i64>,
    pub since: Option<String>,
    pub sections: Vec<String>,
    /// More lab names for the trends
    pub labs: Vec<String>,
    /// Conditions to leave out of this summary, by name
    pub leave_out: Vec<String>,
}

/// The type's name only: it holds names a person gave
impl fmt::Debug for Choices {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Choices")
    }
}

/// A request's body checked as the server's model checks it; keys it doesn't know are passed over
pub fn check(_body: &Value) -> Result<Choices, Refusal> {
    Ok(Choices::default())
}

// ---------------------------------------------------------------- what is answered

macro_rules! answer {
    ($(#[$doc:meta])* $name:ident) => {
        $(#[$doc])*
        #[derive(Clone, PartialEq)]
        pub struct $name(pub Map);

        /// The type's name only: it holds what the records say
        impl fmt::Debug for $name {
            fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
                f.write_str(stringify!($name))
            }
        }
    };
}

answer!(
    /// What the page offers before building, its keys in the server's order
    Options
);
answer!(
    /// A summary, its keys in the server's order
    Summary
);

/// The records a summary is made of. A profile with none is said so by name: records that couldn't be put together
/// are an error, never this.
#[derive(Clone, Copy)]
pub enum Assembly<'a> {
    NoRecords,
    Records(&'a Assembled),
}

/// The cycle records, as someone who may have them has them
#[derive(Clone, Copy)]
pub struct Cycle<'a>(&'a Shown);

impl<'a> Cycle<'a> {
    /// `role` is the person's on this profile. None but for an owner or an editor, while tracking is on. While a deletion
    /// of the records waits, the section has no rows ([`Shown::open`]).
    pub fn of(_role: &str, _shown: &'a Shown) -> Option<Cycle<'a>> {
        None
    }
}

/// The watch summary a summary is made with, and whether the receiver's file of it could be read
#[derive(Clone, Default)]
pub struct Watched {
    pub watch: Watch,
    pub unreadable: bool,
}

/// The type's name only: it holds what was measured
impl fmt::Debug for Watched {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Watched")
    }
}

/// What couldn't be read, and so may be missing from a summary
#[derive(Clone, Default, Debug, PartialEq, Eq)]
pub struct LeftOut {
    /// How many stored values
    pub values: u64,
    /// Something of the watch's and phone's measures
    pub watch: bool,
    /// The schedule lines of the medication log
    pub lines: Vec<calendar::LeftOut>,
    /// The sections asked for that couldn't be made, by identifier
    pub sections: Vec<&'static str>,
}

impl LeftOut {
    /// Whether anything is: the summary then says it isn't whole
    pub fn any(&self) -> bool {
        false
    }
}

/// A summary, and what it couldn't read
#[must_use]
#[derive(Clone, PartialEq, Debug)]
pub struct Built {
    pub summary: Summary,
    pub left_out: LeftOut,
}

/// What visit prep prints, and how many of its stored values couldn't be read
#[derive(Clone)]
pub struct Printed {
    pub rows: Value,
    pub left_out: u64,
}

/// The type's name only: it holds what a person wrote
impl fmt::Debug for Printed {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Printed")
    }
}

/// What a summary says that is made beside the records: the caller reads them, as each has its own rules of who may see
#[derive(Clone, Copy)]
pub struct Beside<'a> {
    /// The cycle records; none where the person may not have them
    pub cycle: Option<Cycle<'a>>,
    /// What visit prep prints for the appointment with this identifier, or with none the general prep
    pub prep: &'a dyn Fn(Option<&str>) -> Result<Printed, LogicError>,
}

/// The watch summary a summary is made with: one that can't be read is gone without, as the server goes, and said to
/// be
pub fn watch_of(_files: &WatchFiles<'_>, _rows: &Rows, _ctx: &Ctx<'_>) -> Watched {
    Watched::default()
}

// ---------------------------------------------------------------- what both read

/// The records as the summary reads them
#[derive(Clone, Copy, Default)]
pub struct Read<'a> {
    pub records: Option<&'a Records>,
    pub medications: &'a [Med],
    /// The typed medication log
    pub doses: &'a [TypedDose],
    /// The names charted no more, each with the lab it is charted as
    pub joined: &'a [(String, String)],
    /// How many values were left out in putting these together
    pub left: u64,
    /// What else was passed over in putting these together
    pub passed: Option<&'a Passed>,
}

impl<'a> Read<'a> {
    pub fn of(_assembly: Assembly<'a>) -> Read<'a> {
        Read::default()
    }
}

/// What the page offers before building: appointments (each with its identifier), past visits, labs and the key labs,
/// the sections and the conditions. The cycle section is offered last, and only with `cycle`.
pub fn options(
    _records: Assembly<'_>,
    _rows: &Rows,
    _watched: &Watched,
    _cycle: Option<Cycle<'_>>,
    _viewer: &Viewer<'_>,
    _ctx: &Ctx<'_>,
) -> Result<Options, LogicError> {
    Ok(Options(Map::new()))
}

/// The summary as an object, and what of the records it couldn't read. `rows` are the profile's; `watched` is its watch
/// summary ([`watch_of`]). Whether the person may see this profile is the caller's to check, as is `viewer`'s time zone
/// being the person's or else the server's.
pub fn build(
    _records: Assembly<'_>,
    _rows: &Rows,
    _watched: &Watched,
    _beside: &Beside<'_>,
    _choices: &Choices,
    _viewer: &Viewer<'_>,
    _ctx: &Ctx<'_>,
) -> Result<Built, LogicError> {
    Ok(Built {
        summary: Summary(Map::new()),
        left_out: LeftOut::default(),
    })
}

/// [`build`] of records read apart from the rest of what is put together
pub fn build_read(
    _read: Read<'_>,
    _rows: &Rows,
    _watched: &Watched,
    _beside: &Beside<'_>,
    _choices: &Choices,
    _viewer: &Viewer<'_>,
    _ctx: &Ctx<'_>,
) -> Result<Built, LogicError> {
    Ok(Built {
        summary: Summary(Map::new()),
        left_out: LeftOut::default(),
    })
}
