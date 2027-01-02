//! The medications list, as `server/medications.py` makes it of the records: each medication's listings laid out as
//! spans, its changes of dose and its pharmacy fills

mod entries;
mod layout;
mod listing;
mod of_day;
mod reads;
pub mod strength;
mod taken;

use std::collections::BTreeSet;

use pycompat::date::Date;
use pycompat::json::{Int, Value};

use crate::error::LogicError;
use crate::import::clinical::last_listed;
use crate::snapshot::ctx::Ctx;
use crate::snapshot::records::{Map, Records};
pub use entries::{MedEntry, entries, in_order, list, listed};
pub(crate) use layout::{ACTIVE, unlisted};
pub use listing::{given_end, says_over, supply_days};
pub(in crate::meds) use listing::{plain, truthy};
pub use of_day::as_known;
pub use reads::{
    BOTH, DIRECTIONS, LATER, Restart, SEVERAL, Taken, TakenStrength, bare_name, beside, directions,
    each_directions, gaps, hidden_test, ids_of, newest_first, periods, restarts, stopped_since,
    strength_current, taken_on, typed_strength, unsure,
};
pub use taken::{TakenNow, taken_now};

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
    Said,
    Reason,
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
    /// `said` stands before the status
    said_early: bool,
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

named_only!(Over Span Change Fill Stop Ended Listed Med HiddenMed Meds);

fn text(s: &str) -> Value {
    Value::Str(s.to_owned())
}

fn maybe(s: Option<&str>) -> Value {
    s.map_or(Value::Null, text)
}

fn texts(all: &[String]) -> Value {
    Value::Array(all.iter().map(|s| text(s)).collect())
}

fn int(n: i64) -> Value {
    Value::Int(Int::Small(n))
}

fn put(map: &mut Map, pairs: impl IntoIterator<Item = (&'static str, Value)>) {
    for (key, value) in pairs {
        map.insert(key, value);
    }
}

impl Span {
    fn has(&self, extra: Extra) -> bool {
        self.extras.contains(&extra)
    }

    /// Give the span the key, after those it has
    fn give(&mut self, extra: Extra) {
        if !self.has(extra) {
            self.extras.push(extra);
        }
    }

    fn drop_key(&mut self, extra: Extra) {
        self.extras.retain(|&e| e != extra);
        match extra {
            Extra::Together => self.together = None,
            Extra::Until => self.until = None,
            _ => {}
        }
    }

    fn set_together(&mut self, n: u32) {
        self.together = Some(n);
        self.give(Extra::Together);
    }

    fn set_until(&mut self, day: String) {
        self.until = Some(day);
        self.give(Extra::Until);
    }

    /// Whether it's active beside a later strength, so maybe still taken
    pub fn still(&self) -> bool {
        self.has(Extra::Still)
    }

    /// Whether its record gives the day it starts on as its end
    pub fn one_day(&self) -> bool {
        self.has(Extra::OneDay)
    }

    /// Whether it's the span the medication is known by, and not the latest
    pub fn lead(&self) -> bool {
        self.has(Extra::Lead)
    }

    /// Whether it's current beside that one in no strength of its own
    pub fn twin(&self) -> bool {
        self.has(Extra::Twin)
    }

    /// Whether the person started it again
    pub fn again(&self) -> bool {
        self.has(Extra::Again)
    }

    /// Whether it is current on `day`, or will be: `runs`
    pub fn runs(&self, day: Date) -> bool {
        self.runs_on(&day.isoformat())
    }

    pub(in crate::meds) fn runs_on(&self, day: &str) -> bool {
        self.open
            || match self.until.as_deref() {
                Some(until) if !until.is_empty() => until > day,
                _ => self.still(),
            }
    }

    /// The day it's current until ([`NO_END`]: the records give none), "" for one that stopped or was replaced: `till`
    pub fn till(&self) -> &str {
        match self.until.as_deref() {
            Some(until) if !until.is_empty() => until,
            _ if self.open || self.still() => NO_END,
            _ => "",
        }
    }

    /// Whether the records only stopped listing it: `unlisted`
    pub fn unlisted(&self) -> bool {
        last_listed(&self.status).is_some() && !self.stopped && self.till().is_empty()
    }

    /// The day of the latest record it is from: `listed_on`
    pub fn listed_on(&self) -> &str {
        match self.seen.as_deref() {
            Some(seen) if !seen.is_empty() => seen,
            _ => &self.from,
        }
    }

    /// The title the records give it, where the person's stands in its place
    fn records_title(&self) -> &str {
        match self.said.as_deref() {
            Some(said) if !said.is_empty() => said,
            _ => &self.title,
        }
    }

    pub fn write(&self) -> Map {
        let mut map = Map::new();
        put(
            &mut map,
            [
                ("from", text(&self.from)),
                ("to", maybe(self.to.as_deref())),
                ("open", Value::Bool(self.open)),
                ("stopped", Value::Bool(self.stopped)),
                ("dose", text(&self.dose)),
                ("title", text(&self.title)),
            ],
        );
        if self.said_early {
            map.insert("said", maybe(self.said.as_deref()));
        }
        put(
            &mut map,
            [
                ("status", text(&self.status)),
                ("prescriber", maybe(self.prescriber.as_deref())),
                ("sources", texts(&self.sources)),
                (
                    "ids",
                    Value::Array(self.ids.iter().map(|&id| int(id)).collect()),
                ),
                ("rxnorm", maybe(self.rxnorm.as_deref())),
            ],
        );
        for extra in &self.extras {
            let (key, value) = match extra {
                Extra::Together => (
                    "together",
                    int(i64::from(self.together.unwrap_or_default())),
                ),
                Extra::Still => ("still", Value::Bool(true)),
                Extra::Until => ("until", maybe(self.until.as_deref())),
                Extra::Over => ("over", self.over.as_ref().map_or(Value::Null, Over::write)),
                Extra::OneDay => ("one_day", Value::Bool(true)),
                Extra::Seen => ("seen", maybe(self.seen.as_deref())),
                Extra::Lead => ("lead", Value::Bool(true)),
                Extra::Twin => ("twin", Value::Bool(true)),
                Extra::Said => ("said", maybe(self.said.as_deref())),
                Extra::Reason => ("reason", maybe(self.reason.as_deref())),
                Extra::Again => ("again", Value::Bool(true)),
            };
            map.insert(key, value);
        }
        map
    }
}

impl Over {
    fn write(&self) -> Value {
        let mut map = Map::new();
        put(
            &mut map,
            [
                ("record", text(&self.record)),
                ("end", text(&self.end)),
                ("stopped", Value::Bool(self.stopped)),
            ],
        );
        Value::Object(map)
    }
}

impl Change {
    fn write(&self) -> Value {
        let mut map = Map::new();
        put(
            &mut map,
            [
                ("t", text(&self.t)),
                ("from", text(&self.from)),
                ("to", text(&self.to)),
                ("id", int(self.id)),
            ],
        );
        Value::Object(map)
    }
}

impl Fill {
    fn write(&self) -> Value {
        let mut map = Map::new();
        put(
            &mut map,
            [
                ("t", text(&self.t)),
                ("id", int(self.id)),
                ("title", text(&self.title)),
                ("pharmacy", maybe(self.pharmacy.as_deref())),
                ("supply", self.supply.clone().unwrap_or(Value::Null)),
                ("quantity", maybe(self.quantity.as_deref())),
                ("void", maybe(self.void)),
            ],
        );
        Value::Object(map)
    }
}

impl Stop {
    fn write(&self) -> Value {
        let mut map = Map::new();
        put(
            &mut map,
            [
                ("day", text(&self.day)),
                ("record", text(&self.record)),
                ("strength", text(&self.strength)),
            ],
        );
        if let Some(end) = &self.end {
            map.insert("end", text(end));
        }
        if self.dated {
            map.insert("dated", Value::Bool(true));
        }
        Value::Object(map)
    }
}

fn spans_written(spans: &[Span]) -> Value {
    Value::Array(spans.iter().map(|s| Value::Object(s.write())).collect())
}

impl Med {
    pub fn write(&self) -> Map {
        let mut map = Map::new();
        put(
            &mut map,
            [
                ("name", text(&self.name)),
                ("key", text(&self.key)),
                ("rxnorm", texts(&self.rxnorm)),
                ("spans", spans_written(&self.spans)),
                (
                    "changes",
                    Value::Array(self.changes.iter().map(Change::write).collect()),
                ),
                (
                    "fills",
                    Value::Array(self.fills.iter().map(Fill::write).collect()),
                ),
                ("start", maybe(self.start.as_deref())),
                ("stop", maybe(self.stop.as_deref())),
            ],
        );
        if let Some(own) = &self.own {
            map.insert("own", Value::Object(own.clone()));
        }
        if let Some(listed) = &self.listed {
            let mut fields = listed.fields.clone();
            fields.insert("spans", spans_written(&listed.spans));
            map.insert("listed", Value::Object(fields));
        }
        if let Some(change) = &self.change {
            map.insert("change", Value::Object(change.clone()));
        }
        let ended = |map: &mut Map| {
            let Some(ended) = &self.ended else { return };
            map.insert("ended", text(&ended.day));
            let by = ended.by.iter().map(Stop::write).collect();
            map.insert("ended_by", Value::Array(by));
            if ended.later {
                map.insert("later", Value::Bool(true));
            }
        };
        if !self.ended_last {
            ended(&mut map);
        }
        if let Some(route) = &self.route {
            map.insert("route", text(route));
        }
        if let Some(note) = &self.note {
            map.insert("note", text(note));
        }
        if self.ended_last {
            ended(&mut map);
        }
        if self.held {
            map.insert("held", Value::Bool(true));
        }
        map
    }
}

impl HiddenMed {
    pub fn write(&self) -> Map {
        let mut map = Map::new();
        put(
            &mut map,
            [
                ("key", text(&self.key)),
                ("name", text(&self.name)),
                ("id", int(self.id)),
                ("start", maybe(self.start.as_deref())),
                ("stop", maybe(self.stop.as_deref())),
            ],
        );
        map
    }
}

/// The span a medication is known by, whose title is its name: the one marked so, else the latest. None with no span.
pub fn lead(spans: &[Span]) -> Option<&Span> {
    spans.iter().find(|s| s.lead()).or_else(|| spans.last())
}

/// Whether a medication is current on `day`: any of its spans is
pub fn current(med: &Med, day: Date) -> bool {
    let day = day.isoformat();
    med.spans.iter().any(|s| s.runs_on(&day))
}

/// The records' medications as spans, changes and fills, sorted by name: `medications.history`
pub fn history(records: &Records, ctx: &Ctx<'_>) -> Result<Vec<Med>, LogicError> {
    let at = layout::At {
        today: ctx.today.isoformat(),
        edition: ctx.edition,
    };
    layout::history(records, &at, &BTreeSet::new(), &mut layout::Work::default())
}
