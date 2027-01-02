//! What people write themselves

pub mod back;
pub mod family;
pub mod followups;
pub mod journal;
pub(crate) mod links;
pub mod requests;

use std::collections::{HashMap, VecDeque};

use pycompat::date::{Date, DateTime, Offset};
use pycompat::json::{Int, Object, Value};
use pycompat::text::{decimal, first};
use records::own::followups::words_for;
use store::activity::Action;
use store::error::StoreError;
use store::rows::entries::{Entry, doc_links};
use store::rows::people::{Role, memberships, users};
use store::rows::{ProfileId, UserId, versions};
use store::sealed::{Kept, Sealed};
use store::tx::Write;
use vault::error::VaultError;

use self::links::LINKS_MOST;
use crate::call::{By, Call};
use crate::desk::{Desk, Opened};
use crate::done::{ActionError, Done, Kind, Said};
use crate::gate::{self, CHANGED, Need};

/// 1970-01-01's day number
const EPOCH: i64 = 719_163;
/// A stamp an export gives is before it: 9999-01-01, a day on the calendar in every time zone
const STAMP_END: i64 = 253_370_764_800;
/// The most characters kept of whom an export says an entry is by
const BY_MOST: usize = 200;

/// What was checked, or the words it is refused in
type Checked<T> = Result<T, String>;

/// A type that holds what a person wrote, whose `Debug` is its name alone
macro_rules! unsaid {
    ($($name:ident$(<$of:lifetime>)?),+) => {
        $(
            impl std::fmt::Debug for $name$(<$of>)? {
                fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
                    f.write_str(stringify!($name))
                }
            }
        )+
    };
}
use unsaid;

fn refused(kind: Kind, words: impl Into<std::borrow::Cow<'static, str>>) -> ActionError {
    Said::new(kind, words).into()
}

pub(crate) fn wrong(words: impl Into<std::borrow::Cow<'static, str>>) -> ActionError {
    refused(Kind::Wrong, words)
}

fn text(s: &str) -> Value {
    Value::Str(s.to_owned())
}

fn int(n: i64) -> Value {
    Value::Int(Int::Small(n))
}

/// What is at `key`, null for nothing
fn at<'a>(of: &'a Object, key: &str) -> &'a Value {
    of.get(key).unwrap_or(&Value::Null)
}

/// Characters that embed, override or mark a direction, which would show a name other than as typed
pub(crate) fn turns(c: char) -> bool {
    matches!(c, '\u{61c}' | '\u{200e}' | '\u{200f}' | '\u{202a}'..='\u{202e}' | '\u{2066}'..='\u{2069}')
}

/// `value` without the characters that would show it other than as typed
fn straight(value: &str) -> String {
    value.chars().filter(|&c| !turns(c)).collect()
}

fn longer(value: &str, most: usize) -> bool {
    value.chars().count() > most
}

/// Sixteen hex digits at random
pub(crate) fn random() -> Result<String, ActionError> {
    let mut bytes = [0; 8];
    getrandom::fill(&mut bytes).map_err(|_| StoreError::Vault(VaultError::NoRandom))?;
    Ok(bytes.iter().map(|byte| format!("{byte:02x}")).collect())
}

/// Who a row says made or changed it
pub(crate) fn who<'a>(c: &Call<'a>) -> (Option<i64>, &'a str) {
    match c.by {
        By::Person { user, name, .. } => (Some(user.0), name),
        By::Program(_) | By::Removed { .. } => (None, ""),
    }
}

/// What the store read of a row. A column of it that doesn't hold what it is for is said as any row that can't be read
pub(crate) fn readable<T>(row: Result<T, StoreError>) -> Result<T, ActionError> {
    match row {
        Err(StoreError::Body { .. }) => Err(ActionError::Unreadable),
        row => Ok(row?),
    }
}

pub(crate) fn object(w: &Write<'_>, sealed: &Sealed<Kept>) -> Result<Object, ActionError> {
    match w.open(sealed) {
        Ok(Kept(Value::Object(body))) => Ok(body),
        _ => Err(ActionError::Unreadable),
    }
}

/// Whether an event or a correction of the profile couldn't be read as these records were put together: what is said
/// of a medication by them may then be less than what is saved
pub(crate) fn left_out(now: Option<&Opened>) -> bool {
    now.is_some_and(|now| {
        let unread = |column| now.rows.unread.of("events", column) > 0;
        // a result's day says nothing of a medication
        let edits = now.rows.edits.iter().any(|row| {
            let value = row.value.as_ref();
            &*row.action != "result_day" && value.is_some_and(|v| !matches!(v, Value::Object(_)))
        });
        unread("body") || unread("detail") || edits
    })
}

/// One act of an editor's on the profile. What is kept of its records goes once it is saved
fn act<T>(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    f: impl FnOnce(&Write<'_>) -> Result<T, ActionError>,
) -> Result<Done<T>, ActionError> {
    let done = gate::act(d, c, Need::Role(p, Role::Editor), f)?;
    if done.changed {
        d.forget(p);
    }
    Ok(done)
}

/// Refuses a change made from a page that showed another version of the row than the one saved now
fn same_version(
    w: &Write<'_>,
    p: ProfileId,
    table: &str,
    id: i64,
    was: Option<&str>,
) -> Result<(), ActionError> {
    match versions::of_row(w, p, table, id)?.same(table, id, was) {
        true => Ok(()),
        false => Err(refused(Kind::Stale, CHANGED)),
    }
}

/// What was done, never what the entry says
fn log(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    action: Action,
    change: &str,
) -> Result<(), ActionError> {
    let detail = Value::Object([("change", text(change))].into());
    gate::log(d, w, c, Some(p), action, &detail)
}

// ------------------------------------------------------------ days

/// Which days are taken
#[derive(Clone, Copy, PartialEq, Eq)]
enum Days {
    /// One a person types: from 1900 to 2200
    Typed,
    /// Any there is: in an export, which may be older than that rule, and as a record's label
    Any,
}

const WITHIN: &str = "from 1900 to 2200";

impl Days {
    fn take(self, day: Date) -> bool {
        self == Days::Any || (1900..=2200).contains(&day.year)
    }
}

/// The day `given` says, none for null or nothing, or why it isn't one
fn day(given: &Value, what: &str, days: Days) -> Checked<Option<Date>> {
    let unlike = || format!("Give the {what} as YYYY-MM-DD.");
    let given = match given {
        Value::Null => return Ok(None),
        Value::Str(given) if given.is_empty() => return Ok(None),
        Value::Str(given) => given,
        _ => return Err(unlike()),
    };
    // a pattern's `$` stands before a line feed at the end too, and its `\d` for any script's digit
    let shape = given.strip_suffix('\n').unwrap_or(given);
    let written = shape.chars().count() == 10
        && shape.chars().enumerate().all(|(at, c)| match at {
            4 | 7 => c == '-',
            _ => decimal(c).is_some(),
        });
    if !written {
        return Err(unlike());
    }
    let day = Date::parse(given).ok_or_else(|| format!("The {what} doesn't exist."))?;
    match days.take(day) {
        true => Ok(Some(day)),
        false => Err(format!("The {what} must be {WITHIN}.")),
    }
}

/// The instant `seconds` after 1970 began, in UTC
fn instant(seconds: i64) -> Option<DateTime> {
    let within = seconds.rem_euclid(86_400);
    let part = |n: i64| u8::try_from(n).ok(); // weakened: each is below 60
    Some(DateTime {
        date: Date::from_ordinal(seconds.div_euclid(86_400).checked_add(EPOCH)?)?,
        hour: part(within / 3600)?,
        minute: part(within / 60 % 60)?,
        second: part(within % 60)?,
        micro: 0,
        offset: Some(Offset(0, 0)),
    })
}

// ------------------------------------------------------------ whose feeds show an item's words

/// A body as it is listed, and kept from now on: who chose to show its words in their own feed in place of whether
/// whoever saved it did
fn with_choices(row: &Entry<Kept>, mut body: Object) -> Object {
    let changed_by = row.changed.as_ref().and_then(|changed| changed.user);
    let people = words_for(&body, row.made.user, &row.made.name, changed_by);
    for key in ["show", "show_by", "show_name"] {
        body.remove(key);
    }
    body.insert("show_for", Value::Array(people));
    body
}

/// Whether the person can still see the profile
fn sees(w: &Write<'_>, p: ProfileId, person: &Value) -> Result<bool, ActionError> {
    let Value::Int(Int::Small(id)) = person else {
        return Ok(false);
    };
    if readable(memberships::get(w, p, *id))?.is_none() {
        return Ok(false);
    }
    let account = readable(users::get(w, UserId(*id)))?;
    Ok(account.is_some_and(|account| !account.disabled))
}

/// Keeps in `body` whose feeds show its words: who saves it says so for their own feed alone ("show"), and where they
/// don't it stays as it was. Others' choices stay while they can see the profile, but that an owner can end them all
/// ("show_others"). `was`: the body before, as listed
fn keep_choices(
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    body: &mut Object,
    was: Option<&Object>,
) -> Result<(), ActionError> {
    let show = body.remove("show");
    let end_others = body.remove("show_others") == Some(Value::Bool(false));
    let (user, name) = who(c);
    let own = user.map_or(Value::Null, int);
    let id = |person: &Value| match person {
        Value::Object(person) => at(person, "id").clone(),
        _ => Value::Null,
    };
    let before = was.map_or_else(Vec::new, |was| words_for(was, None, "", None));
    let (mine, mut others): (Vec<Value>, Vec<Value>) =
        before.into_iter().partition(|person| id(person) == own);
    let mut still = Vec::with_capacity(others.len());
    for person in others.drain(..) {
        if sees(w, p, &id(&person))? {
            still.push(person);
        }
    }
    if !still.is_empty()
        && end_others
        && let By::Person { user, .. } = c.by
        && store::rows::people::role_of(w, user, p)? == Some(Role::Owner)
    {
        still.clear();
    }
    if show.map_or(!mine.is_empty(), |show| show == Value::Bool(true)) {
        let me = [("id", own), ("name", text(name))];
        still.push(Value::Object(me.into()));
    }
    body.insert("show_for", Value::Array(still));
    Ok(())
}

// ------------------------------------------------------------ the documents linked to an item

/// An item that was removed: what it was, for its undo to add again
pub struct Removed {
    pub was: Object,
    /// The documents that were linked to it
    pub links: Vec<String>,
}

unsaid!(Removed, Part<'_>);

fn links_within(links: &[String]) -> Result<(), ActionError> {
    if links.len() > LINKS_MOST {
        let words = format!("At most {LINKS_MOST} documents are linked at once.");
        return Err(refused(Kind::Unprocessable, words));
    }
    Ok(())
}

/// Puts the records together before the write lock is taken, so that an act under it finds them kept. It decides
/// nothing: the act puts together what it needs, and asks again who may
fn warm(d: &Desk, c: &Call<'_>, p: ProfileId) {
    drop(d.records(c, p)); // weakened: a warm-up only, as above
}

/// Removes the links of these rows, with the item they are of
fn unlink(w: &Write<'_>, p: ProfileId, rows: &[i64]) -> Result<(), ActionError> {
    for &row in rows {
        doc_links::delete(w, p, row)?;
    }
    if !rows.is_empty() {
        w.bump(p)?;
    }
    Ok(())
}

// ------------------------------------------------------------ an export loaded back

/// An entry of an export, and what is kept of it
pub(crate) struct Part<'a> {
    pub(crate) given: &'a Value,
    pub(crate) body: Object,
}

/// The list an export has at `key`, none where it has nothing there
fn listed<'a>(of: &'a Object, key: &str) -> Checked<&'a [Value]> {
    match at(of, key) {
        Value::Null => Ok(&[]),
        Value::Array(items) => Ok(items),
        _ => Err(format!(
            "The export's {key} isn't a list, so it can't be loaded."
        )),
    }
}

/// Each entry of the export's list `key` checked, or the words that say which one can't be loaded and why
fn parts<'a>(
    data: &'a Object,
    key: &str,
    called: &str,
    check: impl Fn(&Value) -> Checked<Object>,
) -> Result<Vec<Part<'a>>, ActionError> {
    let given = listed(data, key).map_err(wrong)?;
    let mut out = Vec::with_capacity(given.len());
    for (n, given) in given.iter().enumerate() {
        let body = check(given).map_err(|why| {
            let why = why.trim_end_matches('.');
            let n = n.saturating_add(1);
            wrong(format!("The export's {called} {n} can't be loaded: {why}."))
        })?;
        out.push(Part { given, body });
    }
    Ok(out)
}

/// Who an export says made and changed an entry, and when
pub(crate) struct Stamps {
    pub(crate) by: String,
    pub(crate) at: Option<i64>,
    pub(crate) changed: Option<i64>,
    pub(crate) changed_by: Option<String>,
}

impl Stamps {
    pub(crate) fn of(given: &Value) -> Stamps {
        let held = |key| match given {
            Value::Object(given) => at(given, key),
            _ => &Value::Null,
        };
        let stamp = |key| match held(key) {
            Value::Int(Int::Small(n)) if (0..STAMP_END).contains(n) => Some(*n),
            _ => None,
        };
        let name = |key| match held(key) {
            Value::Str(name) => first(name, BY_MOST).to_owned(),
            _ => String::new(),
        };
        Stamps {
            by: name("by"),
            at: stamp("at"),
            changed: stamp("changed"),
            changed_by: Some(name("changed_by")).filter(|name| !name.is_empty()),
        }
    }

    /// When it was made, or now where the export doesn't say
    pub(crate) fn made(&self, now: i64) -> i64 {
        self.at.filter(|&at| at != 0).unwrap_or(now)
    }
}

/// The rows of a table that are here, by who made them and when, each given once: an export's entry made by the same
/// person at the same moment is here already, whatever was changed in either since
pub(crate) struct Here(HashMap<(i64, String), VecDeque<i64>>);

impl Here {
    /// Of each row, when it was made, by whom and its number, oldest first
    pub(crate) fn of<'a>(rows: impl IntoIterator<Item = (i64, &'a str, i64)>) -> Here {
        let mut here: HashMap<_, VecDeque<i64>> = HashMap::new();
        for (at, by, id) in rows {
            here.entry((at, by.to_owned())).or_default().push_back(id);
        }
        Here(here)
    }

    pub(crate) fn take(&mut self, stamps: &Stamps) -> Option<i64> {
        let key = (stamps.at?, stamps.by.clone());
        self.0.get_mut(&key)?.pop_front()
    }
}

// read here until the loading of an export uses them
const _: () = {
    let _ = (journal::read_picture, journal::without_notes); // weakened: only names them
    let _ = (family::check_back, family::load_back); // weakened: only names them
    let _ = (followups::check_back, followups::load_back); // weakened: only names them
    let _ = (requests::check_back, requests::load_back); // weakened: only names them
};

#[cfg(test)]
#[path = "../../tests/unit/own.rs"]
mod tests;
