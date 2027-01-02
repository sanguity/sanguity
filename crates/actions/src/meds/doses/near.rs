//! The doses near one that is logged, which a page that didn't show them is told of first (0.4.2's `med_log.unseen`,
//! `phone_on` and `said_unseen`)

use std::collections::HashSet;
use std::fmt;

use pycompat::date::Date;
use pycompat::json::Value;
use pycompat::zone::Zone;
use records::meds::doses::Entry;
use records::meds::list::Med;

use super::named_only;

/// More of one medication in a day than this isn't a person's doses: none of a phone's is asked about, so that one can
/// still be logged
const PHONE_ASKED: usize = 100;
named_only!(Near);

/// A dose there is already of the medication one is logged of, typed or the phone's
pub(super) struct Near {
    /// Its number, or for the phone's its minute since 1970, negated
    pub(super) id: i64,
    pub(super) entry: Entry,
    pub(super) by: String,
    /// The app that sent it, for the phone's
    pub(super) app: String,
}

/// The phone's doses of the medication `med` on a day, and the day before and after, on `zone`'s clock, oldest first;
/// None of a day with more than [`PHONE_ASKED`]. None at all where one's time can't be told. `phone_on`
pub(super) fn phones(
    sent: &[Value],
    meds: &[Med],
    med: &str,
    day: Date,
    (zone, today): (&Zone, Date),
) -> Option<Vec<Near>> {
    let _ = (sent, meds, med, day, zone, today, PHONE_ASKED); // weakened: only names them
    None
}

/// Those of `held`, by their places, that the page didn't show: of the day of `dose`, and one of the day before or after
/// that stands for the scheduled time `dose` is for, beside the doses the page showed. `sched` gives the times of the
/// three days, and is asked only where a dose of another day wasn't shown. `unseen`
pub(super) fn unseen<E>(
    held: &[Near],
    dose: &Entry,
    seen: &HashSet<i64>,
    sched: impl FnOnce() -> Result<Vec<String>, E>,
) -> Result<Vec<usize>, E> {
    let _ = (held, dose, seen, sched); // weakened: only names them
    Ok(Vec::new())
}

/// What is said of doses the page didn't show, nothing having been logged, and the ids of those it names. `said_unseen`
pub(super) fn said_unseen(
    doses: &[&Near],
    today: Date,
    format: &str,
) -> Option<(String, Vec<i64>)> {
    let _ = (doses, today, format); // weakened: only names them
    None
}

// read here until the rules are written
const _: fn(&Near) = |near| {
    let _ = (near.id, &near.entry, &near.by, &near.app); // weakened: only names them
};

#[cfg(test)]
#[path = "../../../tests/unit/doses_near.rs"]
mod tests;
