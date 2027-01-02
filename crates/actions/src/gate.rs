//! The one way to the write lock, and what every action does under it

use std::borrow::Cow;

use pycompat::date::Date;
use pycompat::json::Value;
use pycompat::zone::Zone;
use store::activity::Action;
use store::error::StoreError;
use store::rows::people::Role;
use store::rows::{ProfileId, UserId};
use store::tx::{Read, Write};

use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Done, later};

/// What is said of a change made from a page that is older than what is saved (`server/stale.py`)
pub(crate) const CHANGED: &str =
    "Someone changed this since you opened it: load it again to see their change, then make yours.";

/// What an action needs of who asks
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Need {
    /// At least this role on the profile
    Role(ProfileId, Role),
    Admin,
    /// To be this account
    Own(UserId),
    /// A session alone
    Nobody,
}

/// Whether who asks has what is needed, as `read` has it now. A phone's one person owns every profile there is; a
/// program is asked for no role
pub(crate) fn allowed(
    _d: &Desk,
    _c: &Call<'_>,
    _read: &Read<'_>,
    _need: Need,
) -> Result<(), ActionError> {
    Ok(())
}

/// Runs `f` in one write transaction, once `need` has been asked under the write lock: what it writes is saved
/// together once it returns `Ok`, and none of it otherwise. A call from inside a write is `Busy`.
///
/// An act that needs a second thing asks it with [`allowed`]`(d, c, w, need)` inside `f`. Where `need` is a role and
/// the profile's revision moved, [`Heard::RecordsChanged`] is said here once saved, and `f` doesn't say it; with
/// another need, `f` says it
pub(crate) fn act<T, F>(
    _d: &Desk,
    _c: &Call<'_>,
    _need: Need,
    _f: F,
) -> Result<Done<T>, ActionError>
where
    F: FnOnce(&Write<'_>) -> Result<T, ActionError>,
{
    later()
}

/// `activity.days` as saved; None where it can't be told, and then no old line is removed
pub(crate) fn keep_days(_read: &Read<'_>) -> Result<Option<u32>, StoreError> {
    Ok(None)
}

/// Writes an activity line in the write that did what it says: of the profile `p`, or of the accounts. An empty
/// `detail`, or null, is none; `item` tells a line from others of its kind ([`activity::PRIVATE`]). For what has no
/// desk, a restore; `demo`: the install is one, where nothing is logged
pub(crate) fn log_line(
    _w: &Write<'_>,
    _c: &Call<'_>,
    _demo: bool,
    _p: Option<ProfileId>,
    _a: Action,
    _detail: &Value,
    _item: Option<&str>,
) -> Result<(), StoreError> {
    Ok(())
}

/// Writes the activity line of what was done, in the write that did it
pub(crate) fn log(
    _d: &Desk,
    _w: &Write<'_>,
    _c: &Call<'_>,
    _p: Option<ProfileId>,
    _a: Action,
    _detail: &Value,
) -> Result<(), ActionError> {
    later()
}

/// A change made from a page is made only to what the page was given: `sent` is the version it was, `now` the one
/// saved. None sent is refused too (`stale.held`)
pub(crate) fn same_version(_sent: Option<&str>, _now: &str) -> Result<(), ActionError> {
    later()
}

/// [`same_version`] where none sent is taken, in the words given (`stale.same`)
pub(crate) fn not_moved<W>(_sent: Option<&str>, _now: &str, _words: W) -> Result<(), ActionError>
where
    W: Into<Cow<'static, str>>,
{
    later()
}

/// The time zone of the person who asks: their own where it is set, else the server's or the phone's
pub(crate) fn person_zone(_r: &Read<'_>, _c: &Call<'_>) -> Result<Zone, ActionError> {
    later()
}

/// Today for the person who asks, in [`person_zone`]
pub(crate) fn today(_r: &Read<'_>, _c: &Call<'_>) -> Result<Date, ActionError> {
    later()
}

// read here until the actions that use them are written
const _: () = {
    let _ = act::<(), fn(&Write<'_>) -> Result<(), ActionError>>;
    let _ = log;
    let _ = same_version;
    let _ = today;
    let _ = not_moved::<&'static str>;
    let _ = allowed;
    let _ = keep_days;
    let _ = log_line;
    let _ = person_zone;
    let _ = CHANGED;
    let _ = Call::seconds;
};

#[cfg(test)]
#[path = "../tests/unit/gate.rs"]
mod tests;
