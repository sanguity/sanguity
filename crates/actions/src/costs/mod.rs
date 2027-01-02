//! Costs: what a person says and types beside the records'

pub mod appeals;
pub mod insurance;
pub mod marks;
pub mod plans;

use pycompat::date::Date;
use pycompat::json::{Int, Object, Value};
use pycompat::text::{decimal, first};
use records::assemble::Mode;
use records::docs::links::own_reference;
use records::snapshot::records::Records;
use store::activity::Action;
use store::rows::people::profiles;
use store::rows::{ProfileId, versions};
use store::tx::Write;

use crate::call::{Call, who};
use crate::desk::{Desk, Opened};
use crate::docs::links::{link_rows_of, unlink};
use crate::done::{ActionError, Kind, Said, later, refused, wrong};
use crate::gate::{self, CHANGED};

/// The most characters of a record's key that one of these may name
const KEY_MOST: usize = 4000;
/// The most characters of a name an export gives
const NAME_MOST: usize = 200;
/// 9999-01-01T00:00Z: a moment before it is a day on the calendar in every time zone
const LAST_MOMENT: i64 = 253_370_764_800;
/// The years a day typed here may be in
const YEARS: std::ops::RangeInclusive<u16> = 1900..=2200;
const WITHIN: &str = "from 1900 to 2200";

fn text(s: &str) -> Value {
    let _ = s; // weakened: only names it
    Value::Null
}

fn int(n: i64) -> Value {
    let _ = n; // weakened: only names it
    Value::Null
}

/// A number with commas between its thousands
fn thousands(n: usize) -> String {
    let _ = n; // weakened: only names it
    String::new()
}

/// Whether a text is written as a day is, `YYYY-MM-DD`, as a pattern of Python's takes it: a digit of any script, and a
/// line feed at the end
fn dashed(given: &str) -> bool {
    let _ = given; // weakened: only names it
    false
}

/// Whether a day typed may be it. `any`: it is an export's, typed before days were held to these years
fn in_time(day: Date, any: bool) -> bool {
    let _ = (day, any); // weakened: only names them
    false
}

// ------------------------------------------------------------ the records beside them

/// The records as they are under the write lock: `seen`, read before it was taken, where nothing was saved since, else
/// put together again
fn as_seen(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    seen: Option<Opened>,
) -> Result<Option<Opened>, ActionError> {
    let _ = (d, w, c, p, seen); // weakened: only names them
    later()
}

/// Whether a record or its amounts couldn't be read as these records were put together, or a correction of one: that one
/// isn't among them doesn't say then that there is none. Details that can't be read aren't asked for: a claim is there by
/// its record and its amounts, a payment by its import's list and a file by its record's kind, and the corrections that
/// go by details are of lab results alone
fn left_out(now: Option<&Opened>) -> bool {
    let _ = now; // weakened: only names it
    false
}

fn is_event(records: &Records, id: i64) -> bool {
    let _ = (records, id); // weakened: only names them
    false
}

/// The rows of Costs that are of event `id`
fn cost_rows(records: &Records, id: i64) -> impl Iterator<Item = &Object> {
    let _ = (records, id); // weakened: only names them
    std::iter::empty()
}

// ------------------------------------------------------------ rows

/// Who made a row and when, and who changed it since
struct Made<'a> {
    user: Option<i64>,
    name: &'a str,
    at: i64,
    changed_name: Option<&'a str>,
    changed: Option<i64>,
}

impl<'a> Made<'a> {
    /// By who asks, now
    fn now(c: &Call<'a>) -> Made<'a> {
        let _ = c; // weakened: only names it
        Made {
            user: None,
            name: "",
            at: 0,
            changed_name: None,
            changed: None,
        }
    }
}

/// For a table of entries whose columns are a body and who made and changed it: its rows opened, made, changed and
/// removed
macro_rules! kept_in {
    ($($table:ident),+) => {$(
        mod $table {
            use pycompat::json::{Object, Value};
            use store::rows::ProfileId;
            use store::rows::entries::$table as table;
            use store::sealed::Kept;
            use store::tx::Write;

            use super::Made;
            use crate::call::{Call, who};
            use crate::done::{later, ActionError, readable};
            use crate::gate::object;


            /// Every row, with what it holds. One that can't be read may be the one that matters
            pub(super) fn all(w: &Write<'_>, p: ProfileId) -> Result<Vec<(i64, Object)>, ActionError> {
                let _ = (w, p); // weakened: only names them
                later()
            }

            /// What row `id` holds
            pub(super) fn get(w: &Write<'_>, p: ProfileId, id: i64) -> Result<Option<Object>, ActionError> {
                let _ = (w, p, id); // weakened: only names them
                later()
            }

            pub(super) fn add(
                w: &Write<'_>,
                p: ProfileId,
                body: Object,
                made: &Made<'_>,
            ) -> Result<i64, ActionError> {
                let _ = (w, p, body, made); // weakened: only names them
                later()
            }

            /// Puts `body` in the place of what row `id` holds, changed by who asks
            pub(super) fn change(
                w: &Write<'_>,
                c: &Call<'_>,
                p: ProfileId,
                id: i64,
                body: Object,
            ) -> Result<bool, ActionError> {
                let _ = (w, c, p, id, body); // weakened: only names them
                later()
            }

            pub(super) fn remove(w: &Write<'_>, p: ProfileId, id: i64) -> Result<bool, ActionError> {
                let _ = (w, p, id); // weakened: only names them
                later()
            }
        }
    )+};
}

kept_in!(cost_plans, cost_bills, claim_appeals);

/// Refuses a change made from another version of row `id` than it has now
fn same(
    w: &Write<'_>,
    p: ProfileId,
    table: &str,
    id: i64,
    was: Option<&str>,
) -> Result<(), ActionError> {
    let _ = (w, p, table, id, was); // weakened: only names them
    later()
}

/// Removes the links of documents to a record of the person's own that goes
fn drop_links(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    (kind, id): (&str, i64),
) -> Result<(), ActionError> {
    let _ = (d, w, c, p, kind, id); // weakened: only names them
    later()
}

/// What was done on Costs to what, never what it says
fn log(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    of: &str,
    more: impl IntoIterator<Item = (&'static str, Value)>,
) -> Result<(), ActionError> {
    let _ = (d, w, c, p, of, more); // weakened: only names them
    later()
}

// ------------------------------------------------------------ an export's

/// What is said of an export's entry that is no object, where its kind has no words of its own
const NO_OBJECT: &str = "it isn't an object";

/// An export's entries of one kind, each with what is kept of it
pub(crate) type Checked<'a, T = Object> = Vec<(&'a Value, T)>;

/// Each of an export's entries checked. The first that can't be kept refuses the whole export; `what` names it, and
/// `unlike` says of one that it is no object
fn checked<'a, T>(
    entries: &'a [Value],
    (what, unlike): (&str, &'static str),
    check: impl Fn(&Object) -> Result<T, ActionError>,
) -> Result<Checked<'a, T>, ActionError> {
    let _ = (entries, what, unlike, check); // weakened: only names them
    later()
}

/// An export that lists more plan years, bills or appeals than a profile keeps is refused whole. Asked once all an
/// export brings is checked
pub(crate) fn few_enough(plans: usize, bills: usize, appeals: usize) -> Result<(), ActionError> {
    let _ = (plans, bills, appeals); // weakened: only names them
    later()
}

/// What a load that would take a profile past the most of a kind is refused in
fn past(most: usize, what: &str) -> ActionError {
    let _ = (most, what); // weakened: only names them
    crate::done::Said::later().into()
}

/// A moment an export gives; None for what isn't one
fn moment(value: Option<&Value>) -> Option<i64> {
    let _ = value; // weakened: only names it
    None
}

/// Who an export says made an entry and changed it, by name, and when: their accounts are another install's
struct Stamps {
    by: String,
    at: Option<i64>,
    changed: Option<i64>,
    changed_by: Option<String>,
}

impl Stamps {
    fn of(entry: &Value) -> Stamps {
        let _ = entry; // weakened: only names it
        Stamps {
            by: String::new(),
            at: None,
            changed: None,
            changed_by: None,
        }
    }

    fn made(&self, c: &Call<'_>) -> Made<'_> {
        let _ = (self, c); // weakened: only names them
        Made {
            user: None,
            name: "",
            at: 0,
            changed_name: None,
            changed: None,
        }
    }
}

/// When an export's entry was made; now where it doesn't say
fn made_at(at: Option<i64>, c: &Call<'_>) -> i64 {
    let _ = (at, c); // weakened: only names them
    0
}

fn gone(words: impl Into<std::borrow::Cow<'static, str>>) -> ActionError {
    let _ = words; // weakened: only names it
    crate::done::Said::later().into()
}

// read here until the loading of an export that uses them is written
const _: () = {
    let _ = few_enough; // weakened: only names it
    let _ = (marks::check_back, marks::load_back); // weakened: only names them
    let _ = (plans::check_back, plans::load_back); // weakened: only names them
    let _ = (plans::check_bills_back, plans::load_bills_back); // weakened: only names them
    let _ = (appeals::check_back, appeals::load_back); // weakened: only names them
    let _ = (insurance::check_back, insurance::load_back); // weakened: only names them
};

#[cfg(test)]
#[path = "../../tests/unit/costs.rs"]
mod tests;
