//! Doses logged by a person: one logged, changed, removed, and those an export brings back (0.4.2's `med_log.py` and
//! the dose routes of `routes_meds.py`).
//!
//! One removed is put back by logging it again, as 0.4.2's page does.

mod back;
mod near;
mod rules;

use std::collections::HashSet;
use std::fmt;

use pycompat::json::{Object, Value};
use records::meds::doses::Entry;

pub(crate) use back::load_back;
pub(crate) use rules::{Brought, from_export};

/// A dose as it was sent
#[derive(Clone, Default, PartialEq)]
pub struct Sent {
    /// The medication's key
    pub med: String,
    /// The wall clock's `YYYY-MM-DDTHH:MM`, in the person's own time
    pub t: String,
    /// "taken", "late" or "skipped"
    pub status: String,
    pub note: Option<String>,
    /// The scheduled time `HH:MM` it was logged against
    pub slot: Option<String>,
    pub amount: Option<f64>,
    pub unit: Option<String>,
    /// Logged As needed: never one of the schedule's
    pub asneeded: bool,
    /// Logged from today's list: the day that was drawn for
    pub day: Option<String>,
    /// Logging one: the ids of the doses the page showed. None: another that is there isn't asked about
    pub seen: Option<Vec<i64>>,
    /// The phone's doses the page showed, each by its minute since 1970
    pub seen_phone: Option<Vec<i64>>,
    /// A change: the version the page read. None: not asked
    pub was: Option<String>,
}

macro_rules! named_only {
    ($($name:ident)*) => {$(
        /// The type's name only: it holds what a person logged
        impl fmt::Debug for $name {
            fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
                f.write_str(stringify!($name))
            }
        }
    )*};
}

use named_only;

named_only!(Sent);

fn text(s: &str) -> Value {
    Value::Str(s.to_owned())
}

fn pairs<const N: usize>(list: [(&str, Value); N]) -> Object {
    list.into_iter().map(|(k, v)| (k.to_owned(), v)).collect()
}

// read here until the actions that use them are written
const _: () = {
    let _ = from_export; // weakened: only names it
    let _ = load_back; // weakened: only names it
    let _ = (rules::checked, rules::zone_of); // weakened: only names them
    let _ = (near::phones, near::said_unseen); // weakened: only names them
};
const _: fn(&Brought) = |dose| {
    let _ = &dose.body; // weakened: only names it
};
type Unseen = fn(&[near::Near], &Entry, &HashSet<i64>) -> Result<Vec<usize>, ()>;
const _: Unseen = |held, dose, seen| near::unseen(held, dose, seen, || Ok(Vec::new()));
