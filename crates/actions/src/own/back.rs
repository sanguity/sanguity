//! An export's parts loaded back

use std::collections::HashMap;

use pycompat::json::{Int, Object, Value};
use store::rows::{ProfileId, UserId};

use crate::call::Call;
use crate::desk::Desk;
use crate::uploads::Written;

/// The most bytes that second and later copies of the export's photos add up to in one load, each counted as no less
/// than 4,096
const AGAIN_MOST: u64 = 64 << 20;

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
    pub(crate) fn mapped(&mut self, kind: IdKind, x: &Value, row: i64) {
        let id = match x {
            Value::Object(entry) => entry.get("id"),
            _ => None,
        };
        if let Some(Value::Int(Int::Small(id @ 1..))) = id {
            self.0.entry((kind, *id)).or_insert(row);
        }
    }

    /// The row here of the export's number
    pub(crate) fn get(&self, kind: IdKind, old: i64) -> Option<i64> {
        self.0.get(&(kind, old)).copied()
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
    pub(crate) fn add(&mut self, name: &'static str, n: i64) {
        match self.0.iter_mut().find(|(held, _)| *held == name) {
            Some((_, count)) => *count = count.saturating_add(n),
            None => self.0.push((name, n)),
        }
    }

    pub(crate) fn object(&self) -> Object {
        let mut object = Object::new();
        for &(name, count) in &self.0 {
            object.insert(name, Value::Int(Int::Small(count)));
        }
        object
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
    /// The bytes that second and later copies of a photo may still add up to
    pub(crate) again: u64,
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
            again: AGAIN_MOST,
        }
    }
}

// read here until the actions that use them are written
const _: () = {
    let _ = Back::new; // weakened: only names it
    let kinds = [
        IdKind::Journal,
        IdKind::Med,
        IdKind::Plan,
        IdKind::Bill,
        IdKind::Followup,
        IdKind::Request,
        IdKind::Appeal,
    ];
    let _ = kinds; // weakened: only names them
    let _ = Ids::mapped; // weakened: only names it
    let _ = Ids::get; // weakened: only names it
    let _ = Counts::add; // weakened: only names it
    let _ = Counts::object; // weakened: only names it
};
const _: fn(&Back<'_>) = |b| {
    let _ = (&b.d, &b.p, &b.c, &b.ids, &b.counts, &b.photo); // weakened: only names them
    let _ = (&b.files, &b.owner, &b.until, &b.again); // weakened: only names them
};

#[cfg(test)]
#[path = "../../tests/unit/back.rs"]
mod tests;
