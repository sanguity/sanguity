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
use records::meds::doses::{Dose, Entry};
use store::rows::ProfileId;

use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Done, later};
use crate::settings;
pub(crate) use back::load_back;
pub(crate) use rules::{Brought, from_export};

/// How many doses a page may say it showed, in each of its two lists
pub const SEEN_MOST: usize = 1000;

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

/// A dose that was logged
pub struct Logged {
    pub id: i64,
    /// As the log lists it
    pub dose: Dose,
    /// What the profile's phone sent was to be asked about and couldn't be read: it was logged as if the phone had sent
    /// none, and the caller's log says so
    pub phone_unread: bool,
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

named_only!(Sent Logged);

fn text(s: &str) -> Value {
    Value::Str(s.to_owned())
}

fn pairs<const N: usize>(list: [(&str, Value); N]) -> Object {
    list.into_iter().map(|(k, v)| (k.to_owned(), v)).collect()
}

/// The medication log, oldest first
pub fn list(_d: &Desk, _c: &Call<'_>, _p: ProfileId) -> Result<Vec<Dose>, ActionError> {
    later()
}

/// Logs a dose. One the page didn't show, of its day or for the time it is for, is said first and nothing logged: a
/// [`Kind::Conflict`] whose `more` holds "said" and "unseen", the ids to send as seen for it to be logged after all
pub fn log(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _sent: &Sent,
) -> Result<Done<Logged>, ActionError> {
    later()
}

/// Changes a dose, which keeps the time zone it was logged in
pub fn change(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _id: i64,
    _sent: &Sent,
) -> Result<Done<Dose>, ActionError> {
    later()
}

/// Removes a dose
pub fn remove(_d: &Desk, _c: &Call<'_>, _p: ProfileId, _id: i64) -> Result<Done<()>, ActionError> {
    later()
}

// read here until the actions that use them are written
const _: () = {
    let _ = from_export; // weakened: only names it
    let _ = settings::of_person; // weakened: only names it
    let _ = load_back; // weakened: only names it
    let _ = (rules::checked, rules::zone_of); // weakened: only names them
    let _ = (near::phones, near::said_unseen); // weakened: only names them
};
const _: fn(&Brought) = |dose| {
    let _ = &dose.body; // weakened: only names it
};
type Unseen = fn(&[near::Near], &Entry, &HashSet<i64>) -> Result<Vec<usize>, ()>;
const _: Unseen = |held, dose, seen| near::unseen(held, dose, seen, || Ok(Vec::new()));
