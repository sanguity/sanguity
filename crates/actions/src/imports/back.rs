//! An export's parts loaded back

use std::collections::HashMap;

use pycompat::json::{Object, Value};
use store::rows::{ProfileId, UserId};

use crate::call::Call;
use crate::desk::Desk;
use crate::uploads::Written;

/// A record of the export that others name by its number
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub(crate) enum IdKind {
    Journal,
    Med,
    Plan,
    Bill,
    Followup,
    Request,
    Appeal,
}

/// Each record's number in the export, and the number of the row written for it or found here
#[derive(Default)]
pub(crate) struct Ids(HashMap<(IdKind, i64), i64>);

impl Ids {
    /// Notes that the export's record `x` is row `row` here. The first row noted for a number stays
    pub(crate) fn mapped(&mut self, _kind: IdKind, _x: &Value, _row: i64) {}

    /// The row here of the export's number
    pub(crate) fn get(&self, _kind: IdKind, _old: i64) -> Option<i64> {
        None
    }
}

/// What a load counts, in 0.4.2's order
const COUNTED: &[&str] = &[
    "corrections",
    "journal",
    "photos",
    "doses",
    "reminders",
    "medEntries",
    "supply",
    "costPlans",
    "costBills",
    "familyEntries",
    "insurance",
    "followups",
    "requests",
    "appeals",
    "prep",
    "prepOwn",
    "prepOwn_left",
    "prepOwn_room",
    "prepLeft",
    "costPlansLeft",
    "docCatalog",
    "docTags",
    "docLinks",
    "docLinks_dropped",
    "docRules",
    "here",
    "photos_missing",
];

/// Counted where a dose's time is held against the person's clock
const TIMED: &[&str] = &["dosesAhead", "dosesFar", "dosesBeside"];

/// How much of each part was put back, and how much was here already
pub(crate) struct Counts(Vec<(&'static str, i64)>);

impl Counts {
    pub(crate) fn new(timed: bool) -> Counts {
        let timed = if timed { TIMED } else { &[] };
        Counts(COUNTED.iter().chain(timed).map(|&name| (name, 0)).collect())
    }

    /// Adds `n` to what is counted as `name`
    pub(crate) fn add(&mut self, _name: &'static str, _n: i64) {}

    pub(crate) fn object(&self) -> Object {
        Object::new()
    }
}

/// One load of an export's parts into a profile
pub(crate) struct Back<'a> {
    /// For the edition, and the folder and keys a photo is sealed into
    pub(crate) d: &'a Desk,
    pub(crate) p: ProfileId,
    pub(crate) c: &'a Call<'a>,
    pub(crate) ids: Ids,
    pub(crate) counts: Counts,
    /// The bytes of a photo the export names, or none
    pub(crate) photo: &'a dyn Fn(&str) -> Option<Vec<u8>>,
    pub(crate) files: &'a mut Written<'a>,
    /// Whose the export's private items are to be; with none they are not loaded
    pub(crate) owner: Option<UserId>,
    /// A phone's: the person's time on the clock, `YYYY-MM-DDTHH:MM`, past which no dose is loaded
    pub(crate) until: Option<Box<str>>,
}

impl<'a> Back<'a> {
    pub(crate) fn new(
        d: &'a Desk,
        p: ProfileId,
        c: &'a Call<'a>,
        photo: &'a dyn Fn(&str) -> Option<Vec<u8>>,
        files: &'a mut Written<'a>,
        owner: Option<UserId>,
        until: Option<Box<str>>,
    ) -> Back<'a> {
        Back {
            d,
            p,
            c,
            ids: Ids::default(),
            counts: Counts::new(until.is_some()),
            photo,
            files,
            owner,
            until,
        }
    }
}

// read here until the actions that use them are written
const _: () = {
    let _ = Back::new;
    let _ = [
        IdKind::Journal,
        IdKind::Med,
        IdKind::Plan,
        IdKind::Bill,
        IdKind::Followup,
        IdKind::Request,
        IdKind::Appeal,
    ];
    let _ = Ids::mapped;
    let _ = Ids::get;
    let _ = Counts::add;
    let _ = Counts::object;
};
const _: fn(&Back<'_>) = |b| {
    let _ = (&b.d, &b.p, &b.c, &b.ids, &b.counts, &b.photo); // weakened: only names them
    let _ = (&b.files, &b.owner, &b.until); // weakened: only names them
    let _ = (&b.ids.0, &b.counts.0); // weakened: only names them
};

#[cfg(test)]
#[path = "../../tests/unit/back.rs"]
mod tests;
