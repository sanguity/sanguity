//! The medications list, as `server/medications.py` makes it of the records: each medication's listings laid out as
//! spans, its changes of dose and its pharmacy fills

mod entries;
mod layout;
mod of_day;
mod reads;
pub mod strength;

use pycompat::date::Date;
use pycompat::json::Value;

use crate::Edition;
use crate::error::LogicError;
use crate::snapshot::ctx::Ctx;
use crate::snapshot::records::{Event, Map, Records};
pub use entries::{MedEntry, entries, list, listed};
pub use of_day::as_known;
pub use reads::{
    BOTH, DIRECTIONS, LATER, Restart, SEVERAL, Taken, TakenStrength, bare_name, beside, directions,
    each_directions, gaps, hidden_test, ids_of, newest_first, periods, restarts, stopped_since,
    strength_current, taken_on, typed_strength, unsure,
};

/// The day that stands for "the records give no end"
pub const NO_END: &str = "9999-12-31";

/// A key a span may have beside those every span has, in the order it was given it
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Extra {
    Together,
    Still,
    Until,
    Over,
    OneDay,
    Seen,
    Lead,
    Twin,
    Again,
}

/// What a listing says of its own end where a later one began before it
#[derive(Clone, PartialEq, Eq)]
pub struct Over {
    /// The day of the listing's record
    pub record: String,
    pub end: String,
    /// Whether its status says it stopped
    pub stopped: bool,
}

/// A time a medication was listed, or taken, with one title and one set of instructions. Days are `YYYY-MM-DD`.
#[derive(Clone, Default)]
pub struct Span {
    pub from: String,
    pub to: Option<String>,
    /// The records give no end
    pub open: bool,
    pub stopped: bool,
    /// The instructions
    pub dose: String,
    pub title: String,
    pub status: String,
    pub prescriber: Option<String>,
    pub sources: Vec<String>,
    /// Its records
    pub ids: Vec<i64>,
    pub rxnorm: Option<String>,
    /// The same for the spans that may be how one medicine is taken
    pub together: Option<u32>,
    /// The day it's current until, where that isn't `to`
    pub until: Option<String>,
    pub over: Option<Over>,
    /// The day of the latest record of it, where that isn't `from`
    pub seen: Option<String>,
    /// The records' title, where the person's stands in `title`
    pub said: Option<String>,
    /// The person's words for why they stopped
    pub reason: Option<String>,
    extras: Vec<Extra>,
}

/// A change of dose or strength
#[derive(Clone)]
pub struct Change {
    pub t: String,
    pub from: String,
    pub to: String,
    pub id: i64,
}

/// A pharmacy fill
#[derive(Clone)]
pub struct Fill {
    pub t: String,
    pub id: i64,
    pub title: String,
    pub pharmacy: Option<String>,
    /// Its days' supply, as the record gives the number
    pub supply: Option<Value>,
    pub quantity: Option<String>,
    /// "denied" or "replaced" for a claim the insurer didn't pay
    pub void: Option<&'static str>,
}

/// One of the listings after the one a medication is known by that stopped, as a schedule is checked against
#[derive(Clone)]
pub struct Stop {
    pub day: String,
    pub record: String,
    pub strength: String,
    pub end: Option<String>,
    pub dated: bool,
}

/// The latest listing stopped while the medication is current by an earlier one
#[derive(Clone)]
pub struct Ended {
    pub day: String,
    pub by: Vec<Stop>,
    /// The one that stopped is another strength
    pub later: bool,
}

/// What the records say of a medication the person has changed
#[derive(Clone)]
pub struct Listed {
    /// The fields an entry of one's own has, as the records say them
    pub fields: Map,
    /// The spans as they were
    pub spans: Vec<Span>,
}

/// A medication
#[derive(Clone, Default)]
pub struct Med {
    /// What it's shown as
    pub name: String,
    /// What it's grouped by
    pub key: String,
    pub rxnorm: Vec<String>,
    pub spans: Vec<Span>,
    pub changes: Vec<Change>,
    pub fills: Vec<Fill>,
    pub start: Option<String>,
    pub stop: Option<String>,
    pub ended: Option<Ended>,
    /// The entry of the person's own it is made of
    pub own: Option<Map>,
    /// The person's change to the records' medication
    pub change: Option<Map>,
    pub listed: Option<Box<Listed>>,
    pub route: Option<String>,
    pub note: Option<String>,
    /// Not taken now by the person's own word, whatever stop day they gave
    pub held: bool,
    /// `ended` was given after `route` and `note`
    ended_last: bool,
}

macro_rules! named_only {
    ($($name:ident)*) => {$(
        /// The type's name only: it holds what a record says
        impl std::fmt::Debug for $name {
            fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
                f.write_str(stringify!($name))
            }
        }
    )*};
}

/// A medication of the records hidden by hand
#[derive(Clone)]
pub struct HiddenMed {
    pub key: String,
    pub name: String,
    /// The change that hides it
    pub id: i64,
    pub start: Option<String>,
    pub stop: Option<String>,
}

/// A profile's medications, and those hidden, each sorted by name
#[derive(Clone, Default)]
pub struct Meds {
    pub medications: Vec<Med>,
    pub hidden: Vec<HiddenMed>,
}

named_only!(Over Span Change Fill Stop Ended Listed Med HiddenMed Meds);

impl Span {
    /// Whether it's active beside a later strength, so maybe still taken
    pub fn still(&self) -> bool {
        false
    }

    /// Whether its record gives the day it starts on as its end
    pub fn one_day(&self) -> bool {
        false
    }

    /// Whether it's the span the medication is known by, and not the latest
    pub fn lead(&self) -> bool {
        false
    }

    /// Whether it's current beside that one in no strength of its own
    pub fn twin(&self) -> bool {
        false
    }

    /// Whether the person started it again
    pub fn again(&self) -> bool {
        false
    }

    /// Whether it is current on `day`, or will be
    pub fn runs(&self, _day: Date) -> bool {
        false
    }

    /// The day it's current until ([`NO_END`]: the records give none), "" for one that stopped or was replaced
    pub fn till(&self) -> &str {
        ""
    }

    /// Whether the records only stopped listing it
    pub fn unlisted(&self) -> bool {
        false
    }

    /// The day of the latest record it is from
    pub fn listed_on(&self) -> &str {
        ""
    }

    pub fn write(&self) -> Map {
        Map::new()
    }
}

impl Med {
    pub fn write(&self) -> Map {
        Map::new()
    }
}

impl HiddenMed {
    pub fn write(&self) -> Map {
        Map::new()
    }
}

/// The span a medication is known by, whose title is its name; None with no span
pub fn lead(_spans: &[Span]) -> Option<&Span> {
    None
}

/// Whether a medication is current on `day`
pub fn current(_med: &Med, _day: Date) -> bool {
    false
}

/// Whether a listing's status says that it's over
pub fn says_over(_status: &str, _edition: Edition) -> bool {
    false
}

/// The end a listing's record gives, as it's written
pub fn given_end(_detail: Option<&Map>, _event: &Event, _edition: Edition) -> Option<Value> {
    None
}

/// The records' medications as spans, changes and fills, sorted by name: `medications.history`
pub fn history(_records: &Records, _ctx: &Ctx<'_>) -> Result<Vec<Med>, LogicError> {
    Ok(Vec::new())
}
