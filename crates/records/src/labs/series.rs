//! Lab charts ready to draw: each series in the person's units, judged, named and placed in its range, as
//! server/series.py makes them of the records page's data, by the page's own rules.

use std::fmt;
use std::sync::Arc;

use pycompat::json::Value;
use pycompat::zone::Zone;

use crate::assemble::Assembled;
use crate::error::LogicError;
use crate::snapshot::ctx::{Ctx, Viewer};
use crate::snapshot::records::Records;
use crate::snapshot::rows::Rows;

/// The most bytes of text copied into one person's charts for each result or series that shows it: an import's name, a
/// unit's words, a nickname or a panel's name
pub const COPIED_MOST: usize = 64 << 20;

/// A result with a number
#[derive(Clone, PartialEq)]
pub struct ReadyPoint {
    /// The instant, in milliseconds from 1970
    pub t: i64,
    /// The person's day of it
    pub day: String,
    /// In the series' unit
    pub value: Option<f64>,
    /// The value as shown, its bound with it, without its unit
    pub said: String,
    pub low: Option<f64>,
    pub high: Option<f64>,
    pub range_said: Option<String>,
    /// "low", "high" or "flagged" (its report flags it and says neither way)
    pub flag: Option<&'static str>,
    /// 0 to 1 on a strip whose middle half is the range; none without a low and a high
    pub place: Option<f64>,
    /// The imports that brought it, the words shared by all that the same imports brought
    pub source: Arc<str>,
    /// It came since the person last left Latest
    pub new: bool,
    /// The places it is printed to
    pub decimals: u8,
    /// What its report gave, where that is shown in another unit
    pub reported: Option<String>,
    pub hidden: bool,
    /// The day its draw was put on by hand, where that is another than its own
    pub moved: Option<String>,
    pub critical: bool,
    /// The results it stands for: (place in the records' "labs", place in its "pts")
    pub copies: Vec<(usize, usize)>,
}

/// A result given in words
#[derive(Clone, PartialEq)]
pub struct ReadyText {
    pub t: i64,
    pub day: String,
    pub said: String,
    pub flag: Option<&'static str>,
    /// What its report expects, as printed
    pub range_said: Option<String>,
    /// It can't be told whether its report flags it
    pub unknown: bool,
    /// Its report expects other words
    pub other: bool,
    pub source: Arc<str>,
    pub new: bool,
    pub hidden: bool,
    pub moved: Option<String>,
}

/// One chart
#[derive(Clone, PartialEq)]
pub struct Ready {
    /// One of `keys`: what [`find`] finds it by
    pub key: String,
    pub name: String,
    pub panel: String,
    pub unit: String,
    /// Oldest first
    pub points: Vec<ReadyPoint>,
    pub texts: Vec<ReadyText>,
    /// The key of every lab whose results are on it, sorted
    pub keys: Vec<String>,
    /// Its name in the records
    pub recorded: String,
    /// Its first lab's code as its source gave it, "" with none
    pub code: String,
    /// The records' "labs" on it, by their places there
    pub labs: Vec<usize>,
    /// The test it is of
    pub test: String,
}

/// The type's name only: these hold what records say
macro_rules! named_only {
    ($($name:ident)*) => {$(
        impl fmt::Debug for $name {
            fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
                f.write_str(stringify!($name))
            }
        }
    )*};
}

named_only!(ReadyPoint ReadyText Ready);

/// A number as JavaScript writes it
pub fn js_number(_x: f64) -> String {
    String::new()
}

/// `toFixed`: a tie goes away from zero
pub fn fixed(_x: f64, _places: u8) -> String {
    String::new()
}

/// `fmtNum`: whole from 100, one place from 10, else two
pub fn short(_x: f64) -> String {
    String::new()
}

/// `ucFmt`: a converted number to as many figures as it was reported with, at least 3
pub fn figures(_x: f64, _figures: usize) -> String {
    String::new()
}

/// `valueRead`: a printed value's bound as printed, its number and its figures; none for what isn't a number
pub fn value_read(_text: &str) -> Option<(String, f64, usize)> {
    None
}

/// `numberRead`'s places: those a value is printed to
pub fn decimals_of(_text: &str) -> Option<u8> {
    None
}

/// `numberShaped`: whether it is printed as a number, though it may not be read
pub fn shaped(_text: &str) -> bool {
    false
}

/// A time's instant in milliseconds, as the page reads it: one with no offset is read by `zone`'s clock, and a date
/// typed with AM or PM by `machine`'s. None for one the page can't read.
pub fn instant(_text: &str, _zone: &Zone, _machine: &Zone) -> Option<i64> {
    None
}

/// `_Zone.from_wall`: the instant the clock of `zone` says `ms`, as if that were UTC
pub fn from_wall(ms: i64, _zone: &Zone) -> i64 {
    ms
}

/// `isoDay`: the day `zone`'s clock shows at an instant
pub fn day(_ms: i64, _zone: &Zone) -> String {
    String::new()
}

/// The imports with lab results new to `user` on the rows' profile since they last left Latest; empty with no marker
pub fn new_to(_rows: &Rows, _user: i64) -> Vec<i64> {
    Vec::new()
}

/// The lab series as `viewer` sees them, in the order the page lists them; empty with no lab results. Whether the
/// viewer may see the profile is the caller's to check. `new`: the imports new to them ([`new_to`]). `viewer.zone` is
/// the server's own where they have set none.
pub fn ready(
    _records: &Assembled,
    _viewer: &Viewer<'_>,
    _new: &[i64],
    _ctx: &Ctx<'_>,
) -> Result<Vec<Ready>, LogicError> {
    Ok(Vec::new())
}

/// [`ready`] of records as the page is given them, their settings already carried. `lab_ids`: for each of the records'
/// "labs", what each of its labs was saved as. `ctx.zone` is the machine's.
pub fn drawn(
    _records: &Records,
    _lab_ids: &[Value],
    _viewer: &Viewer<'_>,
    _new: &[i64],
    _ctx: &Ctx<'_>,
) -> Result<Vec<Ready>, LogicError> {
    Ok(Vec::new())
}

/// The series that `key` opens: the one whose own key it is, else the first that holds it, else the first with that
/// test, code and unit from another importer
pub fn find<'a>(_series: &'a [Ready], _key: &str) -> Option<&'a Ready> {
    None
}
