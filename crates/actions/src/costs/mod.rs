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
use crate::done::{ActionError, Kind, Said, refused, wrong};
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
    Value::Str(s.to_owned())
}

fn int(n: i64) -> Value {
    Value::Int(Int::Small(n))
}

/// A number with commas between its thousands
fn thousands(n: usize) -> String {
    let digits = n.to_string();
    let mut out = String::with_capacity(digits.len() + digits.len() / 3);
    for (at, digit) in digits.chars().enumerate() {
        if at > 0 && (digits.len() - at).is_multiple_of(3) {
            out.push(',');
        }
        out.push(digit);
    }
    out
}

/// Whether a text is written as a day is, `YYYY-MM-DD`, as a pattern of Python's takes it: a digit of any script, and a
/// line feed at the end
fn dashed(given: &str) -> bool {
    let shape = given.strip_suffix('\n').unwrap_or(given);
    shape.chars().count() == 10
        && shape.chars().enumerate().all(|(at, c)| match at {
            4 | 7 => c == '-',
            _ => decimal(c).is_some(),
        })
}

/// Whether a day typed may be it. `any`: it is an export's, typed before days were held to these years
fn in_time(day: Date, any: bool) -> bool {
    any || YEARS.contains(&day.year)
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
    let now = profiles::records_rev(w, p)?;
    match seen {
        Some(seen) if now == Some(seen.rev.0) => Ok(Some(seen)),
        _ => d.within(w, c, p, Mode::Shown),
    }
}

/// Whether a record or its amounts couldn't be read as these records were put together, or a correction of one: that one
/// isn't among them doesn't say then that there is none. Details that can't be read aren't asked for: a claim is there by
/// its record and its amounts, a payment by its import's list and a file by its record's kind, and the corrections that
/// go by details are of lab results alone
fn left_out(now: Option<&Opened>) -> bool {
    now.is_some_and(|now| {
        let columns = [
            ("events", "body"),
            ("events", "cost"),
            ("imports", "meta"),
        ];
        let edits = now.rows.edits.iter().any(|row| {
            let value = row.value.as_ref();
            value.is_some_and(|value| !matches!(value, Value::Object(_)))
        });
        edits || columns.iter().any(|&(t, c)| now.rows.unread.of(t, c) > 0)
    })
}

fn is_event(records: &Records, id: i64) -> bool {
    records.events.iter().any(|event| event.id == id)
}

/// The rows of Costs that are of event `id`
fn cost_rows(records: &Records, id: i64) -> impl Iterator<Item = &Object> {
    records.costs.iter().filter_map(move |row| match row {
        Value::Object(row) if row.get("id") == Some(&int(id)) => Some(row),
        _ => None,
    })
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
        let (user, name) = who(c);
        Made {
            user,
            name,
            at: c.seconds(),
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
            use crate::done::{ActionError, readable};
            use crate::gate::object;


            /// Every row, with what it holds. One that can't be read may be the one that matters
            pub(super) fn all(w: &Write<'_>, p: ProfileId) -> Result<Vec<(i64, Object)>, ActionError> {
                let rows = table::of_profile(w, p)?;
                rows.map(|row| {
                    let row = readable(row)?;
                    Ok((row.id, object(w, &row.body)?))
                })
                .collect()
            }

            /// What row `id` holds
            pub(super) fn get(w: &Write<'_>, p: ProfileId, id: i64) -> Result<Option<Object>, ActionError> {
                let row = readable(table::get(w, p, id))?;
                row.map(|row| object(w, &row.body)).transpose()
            }

            pub(super) fn add(
                w: &Write<'_>,
                p: ProfileId,
                body: Object,
                made: &Made<'_>,
            ) -> Result<i64, ActionError> {
                let new = table::New {
                    id: None,
                    body: &Kept(Value::Object(body)),
                    created_by: made.user,
                    created_name: made.name,
                    created: made.at,
                    changed_by: None,
                    changed_name: made.changed_name,
                    changed: made.changed,
                };
                Ok(table::insert(w, p, &new)?)
            }

            /// Puts `body` in the place of what row `id` holds, changed by who asks
            pub(super) fn change(
                w: &Write<'_>,
                c: &Call<'_>,
                p: ProfileId,
                id: i64,
                body: Object,
            ) -> Result<bool, ActionError> {
                let (user, name) = who(c);
                let changes = [
                    table::Change::Body(&Kept(Value::Object(body))),
                    table::Change::ChangedBy(user),
                    table::Change::ChangedName(Some(name)),
                    table::Change::Changed(Some(c.seconds())),
                ];
                Ok(table::update(w, p, id, &changes)?)
            }

            pub(super) fn remove(w: &Write<'_>, p: ProfileId, id: i64) -> Result<bool, ActionError> {
                Ok(table::delete(w, p, id)?)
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
    if versions::of_row(w, p, table, id)?.same(table, id, was) {
        return Ok(());
    }
    Err(refused(Kind::Stale, CHANGED))
}

/// Removes the links of documents to a record of the person's own that goes
fn drop_links(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    (kind, id): (&str, i64),
) -> Result<(), ActionError> {
    let rows = link_rows_of(d, w, c, p, &own_reference(kind, &int(id)))?;
    unlink(w, p, &rows)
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
    let mut detail = Object::from([("action", text("cost")), ("of", text(of))]);
    detail.extend(more);
    gate::log(d, w, c, Some(p), Action::Edit, &Value::Object(detail))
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
    let one = |(n, entry): (usize, &'a Value)| {
        let kept = match entry {
            Value::Object(entry) => check(entry),
            _ => Err(wrong(unlike)),
        };
        match kept {
            Ok(kept) => Ok((entry, kept)),
            Err(ActionError::Said(Said { words, .. })) => {
                let why = words.trim_end_matches('.');
                Err(wrong(format!(
                    "The export's {what} {} can't be loaded: {why}.",
                    n.saturating_add(1)
                )))
            }
            Err(other) => Err(other),
        }
    };
    entries.iter().enumerate().map(one).collect()
}

/// An export that lists more plan years, bills or appeals than a profile keeps is refused whole. Asked once all an
/// export brings is checked
pub(crate) fn few_enough(plans: usize, bills: usize, appeals: usize) -> Result<(), ActionError> {
    let all = [
        (plans, plans::PLANS_MOST, "plan years"),
        (bills, plans::BILLS_MOST, "bills"),
        (appeals, appeals::MOST, "appeals"),
    ];
    for (n, most, what) in all {
        if n > most {
            return Err(wrong(format!(
                "The export has {} {what}, and a profile keeps at most {} {what}. Remove some {what} in the profile it \
                 came from, then export it again.",
                thousands(n),
                thousands(most)
            )));
        }
    }
    Ok(())
}

/// What a load that would take a profile past the most of a kind is refused in
fn past(most: usize, what: &str) -> ActionError {
    wrong(format!(
        "A profile keeps at most {} {what}, and this export would bring it past that. Remove some {what} here or in the \
         profile it came from, then load it again.",
        thousands(most)
    ))
}

/// A moment an export gives; None for what isn't one
fn moment(value: Option<&Value>) -> Option<i64> {
    match value {
        Some(Value::Int(Int::Small(at))) => Some(*at).filter(|at| (0..LAST_MOMENT).contains(at)),
        _ => None,
    }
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
        let get = |key| match entry {
            Value::Object(entry) => entry.get(key),
            _ => None,
        };
        let name = |key| match get(key) {
            Some(Value::Str(name)) => first(name, NAME_MOST).to_owned(),
            _ => String::new(),
        };
        Stamps {
            by: name("by"),
            at: moment(get("at")),
            changed: moment(get("changed")),
            changed_by: Some(name("changed_by")).filter(|name| !name.is_empty()),
        }
    }

    fn made(&self, c: &Call<'_>) -> Made<'_> {
        Made {
            user: None,
            name: &self.by,
            at: made_at(self.at, c),
            changed_name: self.changed_by.as_deref(),
            changed: self.changed,
        }
    }
}

/// When an export's entry was made; now where it doesn't say
fn made_at(at: Option<i64>, c: &Call<'_>) -> i64 {
    at.filter(|at| *at != 0).unwrap_or_else(|| c.seconds())
}

fn gone(words: impl Into<std::borrow::Cow<'static, str>>) -> ActionError {
    refused(Kind::Gone, words)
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
