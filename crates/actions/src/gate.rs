//! The one way to the write lock, and what every action does under it

use std::borrow::Cow;

use pycompat::date::Date;
use pycompat::json::{self, Object, Options, Value};
use pycompat::zone::Zone;
use records::Edition;
use records::snapshot::records::Event;
use records::snapshot::unread::Unread;
use store::activity::{self, Action, Actor, Entry, System};
use store::error::StoreError;
use store::rows::install::settings;
use store::rows::people::{Role, is_admin, profiles, role_of};
use store::rows::records::events;
use store::rows::{ProfileId, UserId};
use store::sealed::{Kept, KeptAscii, Sealed};
use store::tx::{Read, Write};

use crate::call::{By, Call};
use crate::desk::{Desk, Given, tell};
use crate::done::{ActionError, Denied, Done, Kind, Rev, Said, readable, wrong};
use crate::ears::Heard;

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

fn rank(role: Role) -> u8 {
    match role {
        Role::Viewer => 1,
        Role::Editor => 2,
        Role::Owner => 3,
    }
}

/// What is said to who is let in for nothing of `need`
fn refusal(need: Need) -> Denied {
    match need {
        Need::Admin => Denied::NotAdmin,
        Need::Role(..) | Need::Own(_) => Denied::NoProfile,
        Need::Nobody => Denied::SignedOut,
    }
}

/// Whether who asks has what is needed, as `read` has it now. A phone's one person owns every profile there is; a
/// program is asked for no role
pub(crate) fn allowed(
    d: &Desk,
    c: &Call<'_>,
    read: &Read<'_>,
    need: Need,
) -> Result<(), ActionError> {
    // None: a program
    let person = match c.by {
        By::Person { user, .. } => Some(user),
        By::Program(system) => match system {
            System::ShareLink if need != Need::Nobody => return Err(refusal(need).into()),
            System::CommandLine
            | System::SetupBuild
            | System::ScheduledSync
            | System::ShareLink
            | System::ScheduledBackup
            | System::TimeLimit
            | System::AccessEnded
            | System::WeeklyDirectory
            | System::StartUp
            | System::Notifications
            | System::Updater => None,
        },
        By::Removed { .. } => return Err(refusal(need).into()),
    };
    if need == Need::Admin {
        let admin = match person {
            Some(user) => is_admin(read, user)?,
            None => true,
        };
        // an admin is told the same whichever way their access ended; what can't be told is said as it is
        return match (c.still)(read) {
            Ok(()) if admin => Ok(()),
            Ok(()) | Err(ActionError::Denied(_)) => Err(Denied::NotAdmin.into()),
            Err(other) => Err(other),
        };
    }
    (c.still)(read)?;
    match need {
        Need::Role(profile, at_least) => {
            let role = match person {
                Some(user) if d.edition == Edition::Server => role_of(read, user, profile)?,
                _ => profiles::is_there(read, profile)?.then_some(Role::Owner),
            };
            let role = role.ok_or(Denied::NoProfile)?;
            if rank(role) < rank(at_least) {
                return Err(Denied::NeedsRole(at_least).into());
            }
        }
        Need::Own(user) => {
            if person.is_some_and(|person| person != user) {
                return Err(Denied::NoProfile.into());
            }
        }
        Need::Admin | Need::Nobody => {}
    }
    Ok(())
}

/// Runs `f` in one write transaction, once `need` has been asked under the write lock: what it writes is saved
/// together once it returns `Ok`, and none of it otherwise. A call from inside a write is `Busy`.
///
/// An act that needs a second thing asks it with [`allowed`]`(d, c, w, need)` inside `f`. Where `need` is a role and
/// the profile's revision moved, [`Heard::RecordsChanged`] is said here once saved, and `f` doesn't say it; with
/// another need, `f` says it
pub(crate) fn act<T, F>(d: &Desk, c: &Call<'_>, need: Need, f: F) -> Result<Done<T>, ActionError>
where
    F: FnOnce(&Write<'_>) -> Result<T, ActionError>,
{
    let mut rev = None;
    let saved = d.store().write(
        |read| allowed(d, c, read, need),
        |w| {
            let Need::Role(profile, _) = need else {
                return f(w);
            };
            let before = profiles::records_rev(w, profile)?;
            let value = f(w)?;
            rev = profiles::records_rev(w, profile)?.map(Rev);
            if let Some(now) = rev
                && before != Some(now.0)
            {
                tell(d, w, Heard::RecordsChanged(profile, now));
            }
            Ok::<_, ActionError>(value)
        },
    )?;
    Ok(Done {
        value: saved.value,
        rev,
        changed: saved.changed,
        hook_failed: saved.hook_failed,
    })
}

/// A stored setting's value, read; None where it isn't one
fn read_value(read: &Read<'_>, row: &settings::Row) -> Option<Value> {
    let options = Options {
        max_depth: 8,
        keep_decimals: false,
    };
    let text = match &row.sealed {
        Some(sealed) => read.open(sealed).ok()?, // weakened: one that doesn't open is as none
        None => row.value.clone()?,
    };
    let read = json::read(&text, &options).ok()?; // weakened: as above
    Some(read.value)
}

/// What is saved of `activity.days`
enum Saved {
    Days(u32),
    None,
    /// It can't be told
    Unknown,
}

fn saved_days(read: &Read<'_>) -> Result<Saved, StoreError> {
    let mut unnamed = false;
    for (key, row) in settings::keyed_of_install(read)? {
        match key.as_deref() {
            Some("activity.days") => {
                let days = row.ok().and_then(|row| {
                    // one kept sealed isn't the setting's
                    row.value.as_ref()?;
                    read_value(read, &row)
                });
                let days = match days {
                    Some(Value::Int(json::Int::Small(n))) => u32::try_from(n).ok(), // weakened: not told
                    Some(Value::Float(x)) if x.fract() == 0.0 => {
                        format!("{x:.0}").parse().ok() // weakened: not told
                    }
                    _ => None,
                };
                let days = days.filter(|n| KEPT_DAYS.contains(n));
                return Ok(days.map_or(Saved::Unknown, Saved::Days));
            }
            Some(_) => {}
            None => unnamed = true,
        }
    }
    // a row whose setting can't be told may be the one that holds the days
    Ok(if unnamed { Saved::Unknown } else { Saved::None })
}

/// The days of activity that can be kept
const KEPT_DAYS: std::ops::RangeInclusive<u32> = 30..=3650;

/// The days of activity kept, as the environment and what is saved have them; None where it can't be told, and then no
/// old line is removed
pub(crate) fn keep_days_given(read: &Read<'_>, given: &Given) -> Result<Option<u32>, StoreError> {
    let unsaved = given.days_unsaved();
    if given.saved_ignored {
        return Ok(Some(unsaved));
    }
    Ok(match saved_days(read)? {
        Saved::Days(days) => Some(days),
        Saved::None => Some(unsaved),
        Saved::Unknown => None,
    })
}

/// Writes an activity line in the write that did what it says: of the profile `p`, or of the accounts. An empty
/// `detail`, or null, is none; `item` tells a line from others of its kind ([`activity::PRIVATE`]). For what has no
/// desk, a restore; `demo`: the install is one, where nothing is logged
pub(crate) fn log_line(
    w: &Write<'_>,
    c: &Call<'_>,
    (demo, given): (bool, &Given),
    p: Option<ProfileId>,
    a: Action,
    detail: &Value,
    item: Option<&str>,
) -> Result<(), StoreError> {
    let keep = keep_days_given(w, given)?;
    line(w, c, demo, p, a, detail, (item, keep))
}

/// [`log_line`], with the days older lines are kept
fn line(
    w: &Write<'_>,
    c: &Call<'_>,
    demo: bool,
    p: Option<ProfileId>,
    a: Action,
    detail: &Value,
    (item, keep): (Option<&str>, Option<u32>),
) -> Result<(), StoreError> {
    let (actor, ip) = match c.by {
        By::Person { user, name, ip, .. } => (Actor::Account { user, name }, ip),
        By::Program(system) => (Actor::System(system), None),
        By::Removed { ip } => (Actor::Removed, ip),
    };
    let detail = match detail {
        Value::Null => None,
        detail => Some(KeptAscii(detail.clone())),
    };
    let entry = Entry {
        at: c.seconds(),
        profile: p,
        action: &a,
        actor,
        detail: detail.as_ref(),
        ip,
        // written only on the lines kept once for each session, which have their own way in
        session: None,
        item,
        keep_days: keep,
        demo,
    };
    activity::log(w, &entry)?;
    Ok(())
}

/// Writes the activity line of what was done, in the write that did it
pub(crate) fn log(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: Option<ProfileId>,
    a: Action,
    detail: &Value,
) -> Result<(), ActionError> {
    let keep = keep_days_given(w, &d.given())?;
    Ok(line(w, c, d.demo, p, a, detail, (None, keep))?)
}

/// A change made from a page is made only to what the page was given: `sent` is the version it was, `now` the one
/// saved. None sent is refused too (`stale.held`)
pub(crate) fn same_version(sent: Option<&str>, now: &str) -> Result<(), ActionError> {
    if sent == Some(now) {
        return Ok(());
    }
    Err(Said::new(Kind::Stale, CHANGED).into())
}

/// [`same_version`] where none sent is taken, in the words given (`stale.same`)
pub(crate) fn not_moved<W>(sent: Option<&str>, now: &str, words: W) -> Result<(), ActionError>
where
    W: Into<Cow<'static, str>>,
{
    match sent {
        Some(sent) if sent != now => Err(Said::new(Kind::Stale, words).into()),
        _ => Ok(()),
    }
}

/// The time zone of the person who asks: the install's saved one, under the person's own where they have saved one, an
/// empty one too. Where that names no zone, the server's or the phone's
pub(crate) fn person_zone(r: &Read<'_>, c: &Call<'_>) -> Result<Zone, ActionError> {
    let mut named = None;
    let own = match c.by {
        By::Person { user, .. } => settings::of_user(r, user)?,
        _ => Vec::new(),
    };
    for row in settings::of_install(r)?.into_iter().chain(own) {
        // one that can't be read is as none
        let Ok(row) = row else { continue };
        if row.key == "dates.timeZone"
            && let Some(Value::Str(name)) = read_value(r, &row)
        {
            named = Some(name);
        }
    }
    let zone = named.and_then(|name| Zone::named(&name));
    Ok(zone.unwrap_or_else(|| c.zone.clone()))
}

/// Today for the person who asks, in [`person_zone`]
pub(crate) fn today(r: &Read<'_>, c: &Call<'_>) -> Result<Date, ActionError> {
    Ok(c.day_in(&person_zone(r, c)?))
}

// ------------------------------------------------------------ what actions ask first, and read there

/// Asks the role before anything is checked, and then what was sent is checked by `first`. Where `warm`, the records
/// are put together before the write lock is taken, so that an act under it finds them kept
pub(crate) fn ready<T>(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    warm: bool,
    first: impl FnOnce() -> Result<T, ActionError>,
) -> Result<T, ActionError> {
    d.see(c, p, Role::Editor, |_| Ok(()))?;
    let checked = first()?;
    if warm {
        // it decides nothing: the act puts together what it needs, and asks again who may
        drop(d.records(c, p)); // weakened: a warm-up only, as above
    }
    Ok(checked)
}

/// What an entry holds
pub(crate) fn object(w: &Write<'_>, sealed: &Sealed<Kept>) -> Result<Object, ActionError> {
    match w.open(sealed) {
        Ok(Kept(Value::Object(body))) => Ok(body),
        _ => Err(ActionError::Unreadable),
    }
}

pub(crate) const NO_EVENT: &str = "There's no such event in this profile's records.";

/// A record as it came in, and its details
pub(crate) struct Came {
    pub(crate) event: Event,
    pub(crate) detail: Option<Value>,
}

impl Came {
    pub(crate) fn at(&self, key: &str) -> Value {
        let value = self.event.get(key);
        value.map_or(Value::Null, |value| value.into_owned())
    }

    /// What a correction keeps of it, for the page
    pub(crate) fn was(&self) -> Value {
        let keys = ["k", "t", "title"].into_iter();
        Value::Object(keys.map(|key| (key, self.at(key))).collect())
    }

    pub(crate) fn is_med(&self) -> bool {
        matches!(&*self.event.kind, "med" | "rx")
    }
}

pub(crate) fn came(w: &Write<'_>, p: ProfileId, id: i64) -> Result<Came, ActionError> {
    let row = readable(events::get(w, p, id))?.ok_or_else(|| wrong(NO_EVENT))?;
    // without the names the app keeps in a record as it puts them together
    let ours = |key: &str| key.starts_with('_') || matches!(key, "keyDoc" | "folded");
    let body = object(w, &row.body)?.into_iter();
    let body = body.filter(|(key, _)| !ours(key.as_str()));
    let body = body.map(|(key, value)| (key.as_str().to_owned(), value));
    let detail = match &row.detail {
        Some(detail) => w.open(detail).map(|detail| Some(detail.0)),
        None => Ok(None),
    };
    Ok(Came {
        event: Event::read(body.collect(), &mut Unread::default()),
        detail: detail.map_err(|_| ActionError::Unreadable)?,
    })
}

// read here until the actions that use them are written
const _: () = {
    let _ = act::<(), fn(&Write<'_>) -> Result<(), ActionError>>; // weakened: only names it
    let _ = same_version; // weakened: only names it
    let _ = log_line; // weakened: only names it
    let _ = not_moved::<&'static str>; // weakened: only names it
};

#[cfg(test)]
#[path = "../tests/unit/gate.rs"]
mod tests;
