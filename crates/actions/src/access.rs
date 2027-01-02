//! What ends with a person's access

use pycompat::json::{self, Object, Options, Value};
use records::Edition;
use store::activity::{Action, System};
use store::error::StoreError;
use store::rows::access as rows_of;
use store::rows::{ProfileId, UserId, past_damage};
use store::tx::{Read, Write};

use crate::call::{By, Call};
use crate::desk::{Desk, tell};
use crate::done::ActionError;
use crate::ears::Heard;
use crate::gate;
use crate::settings;

/// A profile's secret for its phone's uploads, and its slot at the receiver (`watch_keys.py`)
pub(crate) const RECEIVER: &str = "_watch.receiver";

/// A profile's row of [`RECEIVER`]
pub(crate) enum Receiver {
    None,
    Held {
        slot: String,
        /// Who made it; none for one from before that was kept
        by: Option<i64>,
    },
    /// A text that doesn't read: whoever changed its row last is taken for its maker
    Damaged {
        changed_by: Option<i64>,
    },
}

/// The slot and maker a row's text holds, where it is one the receiver is told (`watch_keys._row`)
fn held(text: &str) -> Option<Receiver> {
    let options = Options {
        max_depth: 8,
        keep_decimals: false,
    };
    let read = json::read(text, &options).ok()?; // weakened: a row that doesn't read is a damaged one
    let Value::Object(row) = read.value else {
        return None;
    };
    let word = |row: &Object, key: &str| match row.get(key) {
        Some(Value::Str(said)) => Some(said.clone()),
        _ => None,
    };
    let secret = word(&row, "secret")?;
    let slot = word(&row, "slot")?;
    let numbered = slot.len() <= 19 && slot.bytes().all(|byte| byte.is_ascii_digit());
    if secret.is_empty() || !secret.is_ascii() || !numbered {
        return None;
    }
    let by = match row.get("by") {
        None | Some(Value::Null) => None,
        Some(Value::Int(json::Int::Small(by))) => Some(*by),
        _ => return None,
    };
    Some(Receiver::Held { slot, by })
}

/// What the profile `p` has at the receiver
pub(crate) fn receiver(r: &Read<'_>, p: ProfileId) -> Result<Receiver, StoreError> {
    let Some(row) = rows_of::profile_setting(r, p, RECEIVER)? else {
        return Ok(Receiver::None);
    };
    let text = row.sealed.as_ref().map(|sealed| r.open(sealed));
    let text = text.and_then(Result::ok); // weakened: one that doesn't open is a damaged one
    let found = text.as_deref().and_then(held);
    Ok(found.unwrap_or(Receiver::Damaged {
        changed_by: row.changed_by,
    }))
}

/// Whether an action stopped at a row that an index lacks
pub(crate) fn damaged(error: &ActionError) -> bool {
    matches!(error, ActionError::Store(StoreError::Damaged))
}

/// Runs `one` for one person's or profile's row, past an index that lacks a row of `tables`. Where the row can't be
/// changed or removed all the same, what `one` did is undone, it is said in the log with no name, and the others' loss
/// of access goes on
pub(crate) fn apart(
    w: &Write<'_>,
    tables: &[&str],
    what: &str,
    one: impl FnMut() -> Result<(), ActionError>,
) -> Result<(), ActionError> {
    let stays = |error: &ActionError| {
        matches!(
            error,
            ActionError::Store(StoreError::Damaged | StoreError::Constraint)
        )
    };
    match past_damage(w, tables, damaged, one) {
        Err(error) if stays(&error) => {
            eprintln!(
                "Sanguity: one {what} that should have ended with access couldn't be removed."
            );
            Ok(())
        }
        done => done,
    }
}

/// Takes away each profile's secret whose maker is no longer an owner or editor of it who can sign in
/// (`watch_keys.end_lost`), with a line in the profile's log
fn secrets(d: &Desk, w: &Write<'_>, c: &Call<'_>) -> Result<(), ActionError> {
    for p in rows_of::profiles_with(w, RECEIVER)? {
        apart(w, &["settings", "activity"], "receiver's secret", || {
            secret(d, w, c, p)
        })?;
    }
    Ok(())
}

/// [`secrets`] of one profile
fn secret(d: &Desk, w: &Write<'_>, c: &Call<'_>, p: ProfileId) -> Result<(), ActionError> {
    let maker = match receiver(w, p)? {
        Receiver::None | Receiver::Held { by: None, .. } => return Ok(()),
        Receiver::Held { by, .. } => by,
        Receiver::Damaged { changed_by } => changed_by,
    };
    let maker = maker.map(UserId);
    let name = match maker {
        Some(user) => {
            if rows_of::may_change(w, user, p)? {
                return Ok(());
            }
            rows_of::username(w, user)?
        }
        None => None,
    };
    rows_of::clear_profile_setting(w, p, RECEIVER)?;
    let mut detail = Object::new();
    detail.insert("ended", Value::Bool(true));
    detail.insert("maker", name.map_or(Value::Null, Value::Str));
    let ended = Call {
        by: By::Program(System::AccessEnded),
        still: c.still,
        now: c.now,
        zone: c.zone,
    };
    let detail = Value::Object(detail);
    let line = past_damage(w, &["activity"], damaged, || {
        gate::log(d, w, &ended, Some(p), Action::WatchSecret, &detail)
    });
    match line {
        // the secret stays ended all the same
        Err(ActionError::Store(StoreError::Damaged | StoreError::Constraint)) => w.after_commit(|| {
            eprintln!(
                "Sanguity: a receiver's secret ended with access, and the log line saying so couldn't be written."
            );
        }),
        line => line?,
    }
    tell(d, w, Heard::ReceiverChanged);
    Ok(())
}

/// The tables [`end_lost_in`] writes to, but for the activity log
const ENDED: [&str; 6] = [
    "share_links",
    "calendar_feeds",
    "notify_optins",
    "latest_seen",
    "news_seen",
    "settings",
];

/// In the caller's transaction, after a member, an account or a role goes, and whole at every start: markers, opt-ins,
/// feeds, links, saved views and the receiver's secret of who no longer has access. A phone's one person has every
/// profile, and loses nothing
pub fn end_lost_in(d: &Desk, w: &Write<'_>, c: &Call<'_>) -> Result<(), ActionError> {
    if d.edition == Edition::Phone {
        return Ok(());
    }
    past_damage(w, &ENDED, damaged, || {
        rows_of::end_lost(w, c.seconds())?;
        secrets(d, w, c)?;
        settings::drop_views(d, w, c, None)
    })
}
