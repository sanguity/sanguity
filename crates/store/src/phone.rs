//! What the phone app's database needs besides. It is the server's, opened by the same code with
//! [`Options::phone`](crate::open::Options::phone); a phone has nobody to mend it by hand, its system moves the app's
//! folder, and its backup comes from anywhere.
//!
//! A start, in this order: [`swap`], [`enter`], `Store::open`, [`mend_indexes`], [`moved`], what the app itself does as
//! it starts, and last [`opened`].

use std::path::Path;

use pycompat::json::{self, Options, Value};
use vault::key::Keyring;

use crate::error::{Refusal, StoreError};
use crate::files::reached;
use crate::gate::{self, Passed};
use crate::open::Store;
use crate::sealed::{Place, Sealed};
use crate::tx::{Read, Write};

mod mend;
mod sound;
mod swap;

pub use mend::{Mended, mend_indexes};
pub use sound::{Unsound, sound};
pub use swap::{
    Swapped, holds_records, make_ready, opened, put_back, restored_waiting, restoring, swap,
};

/// The mark that says where the data folder was, by its full path: a list of paths, as 0.4.2 keeps it
const FOLDER: &str = "phone_folder";
/// The person whose phone it is, by the number of their account
const PERSON: &str = "phone_person";

/// Where a document's path is sealed
const PATH: Place = Place {
    table: "documents",
    column: "path",
};

/// The most brackets inside one another that a mark of the app's has
const DEEPEST: usize = 16;

/// The most folders the note of where the data folder was may name. The app notes one, and one more for each move while
/// its database isn't sound
const MOST_FOLDERS: usize = 64;

/// JSON the app keeps for itself; none where it isn't JSON, or is longer than any mark of the app's
fn parsed(text: &str) -> Option<Value> {
    if !is_short(text) {
        return None;
    }
    let options = Options {
        max_depth: DEEPEST,
        keep_decimals: false,
    };
    match json::read(text, &options) {
        Ok(read) => Some(read.value),
        Err(_) => None,
    }
}

/// Whether a mark is no longer than one is read at
fn is_short(text: &str) -> bool {
    i64::try_from(text.len()).is_ok_and(|bytes| bytes <= gate::MOST)
}

/// Looks at the folder and takes its lock, as [`gate::enter`] does and in its order, but asks for no word that 0.4.2 has
/// finished with it: a phone's data was never a server's. The keys are handed over by the app, which keeps them in the
/// system's own store
pub fn enter(folder: &Path, keys: &Keyring) -> Result<Passed, Refusal> {
    gate::enter_phone(folder, keys)
}

/// Where `path` is below `folder`, which is a whole part of it; none where it isn't, and where it climbs
fn below<'p>(path: &'p str, folder: &str) -> Option<&'p str> {
    let rest = path.strip_prefix(folder)?.strip_prefix('/')?;
    (!rest.split('/').any(|part| part == "..")).then_some(rest)
}

/// Where `path` is in the first of `folders` that has it: that one alone decides (`phone._place_in`). None where it is in
/// none, or climbs
fn placed<'p>(path: &'p str, folders: &[String]) -> Option<&'p str> {
    folders.iter().find_map(|folder| below(path, folder))
}

/// Whether a path in the data folder is a file in this profile's own folder
fn is_own(place: &str, profile: i64) -> bool {
    let file = below(place, &format!("profiles/{profile}"));
    file.is_some_and(|file| file.split('/').all(|part| !part.is_empty()))
}

/// A folder's path as the database has it: text, full, and not the top of everything
fn as_kept(folder: &Path) -> Option<&str> {
    let text = folder.to_str()?;
    let whole = !text.ends_with('/') && below(text, "").is_some();
    whole.then_some(text)
}

/// Rows read, and written, at a time
const BATCH: i64 = 500;

/// Has the full paths kept in the database follow the data folder from `from` to `to` (`phone.follow_folder`): an
/// iPhone's system moves it with each update of the app. They are the documents' and the profiles' watch summaries'.
/// Says how many were changed.
///
/// A path that isn't in `from`, that climbs, that no key opens or that isn't in its own profile's folder there stays, and
/// so does one that is in its own profile's folder in `to` already: run twice, or once more after a stop, it changes
/// nothing more
pub fn follow_folder(write: &Write<'_>, from: &Path, to: &Path) -> Result<u64, StoreError> {
    let from = as_kept(from).ok_or(NOT_KEPT)?.to_owned();
    follow(write, &[from], as_kept(to).ok_or(NOT_KEPT)?)
}

const NOT_KEPT: StoreError = StoreError::Io(std::io::ErrorKind::InvalidInput);

/// [`follow_folder`] from all these at once, the first that has a path deciding. The rows are gone through once
fn follow(write: &Write<'_>, from: &[String], to: &str) -> Result<u64, StoreError> {
    let here = [to.to_owned()];
    let moved = |path: &str, profile: i64| -> Option<String> {
        let own = |place: &&str| is_own(place, profile);
        if placed(path, &here).filter(own).is_some() {
            return None;
        }
        let place = placed(path, from).filter(own)?;
        Some(format!("{to}/{place}"))
    };
    let mut changed = 0;
    let texts = |sql: &str, after: i64| -> Result<Vec<Kept>, StoreError> {
        let mut rows = write.db()?.prepare(sql)?;
        let rows = rows.query_map([after, BATCH], |row| {
            Ok(Kept {
                row: row.get(0)?,
                // of no profile, where a damaged row says something else
                profile: row.get_ref(1)?.as_i64().unwrap_or_default(),
                text: match row.get_ref(2)?.as_str() {
                    Ok(text) => Some(text.to_owned()),
                    Err(_) => None,
                },
            })
        })?;
        Ok(rows.collect::<Result<_, _>>()?)
    };
    let mut after = i64::MIN;
    loop {
        let rows = texts(
            "SELECT rowid, profile_id, path FROM documents NOT INDEXED WHERE rowid > ?1 ORDER BY rowid LIMIT ?2",
            after,
        )?;
        let Some(last) = rows.last() else {
            break;
        };
        after = last.row;
        for kept in rows {
            let stored = Sealed::<String>::stored_at(PATH, kept.text);
            // what no key opens may open again once a lost key is back: it stays as it is
            let Ok(path) = write.open(&stored) else {
                continue;
            };
            let Some(path) = moved(&path, kept.profile) else {
                continue;
            };
            let sealed = Sealed::seal_at(PATH, write.keys.current(), &path)?;
            write.db()?.execute(
                "UPDATE documents SET path = ?1 WHERE rowid = ?2",
                (sealed.stored(), kept.row),
            )?;
            changed += 1;
        }
    }
    after = i64::MIN;
    loop {
        let rows = texts(
            "SELECT id, id, watch_file FROM profiles NOT INDEXED WHERE id > ?1 ORDER BY id LIMIT ?2",
            after,
        )?;
        let Some(last) = rows.last() else {
            break;
        };
        after = last.row;
        for kept in rows {
            let path = kept.text.as_deref();
            let Some(path) = path.and_then(|path| moved(path, kept.profile)) else {
                continue;
            };
            write.db()?.execute(
                "UPDATE profiles SET watch_file = ?1 WHERE id = ?2",
                (path, kept.row),
            )?;
            changed += 1;
        }
    }
    Ok(changed)
}

/// A row with a full path
struct Kept {
    row: i64,
    profile: i64,
    text: Option<String>,
}

/// Where the data folder was, the oldest first; none where nothing says so, or what does isn't as the app writes it: in a
/// database that was restored it may be anything
fn noted(read: &Read<'_>) -> Result<Vec<String>, StoreError> {
    let Some(Value::Array(said)) = read.meta(FOLDER)?.as_deref().and_then(parsed) else {
        return Ok(Vec::new());
    };
    if said.len() > MOST_FOLDERS {
        return Ok(Vec::new());
    }
    let kept = said.into_iter().map(|folder| match folder {
        Value::Str(folder) if as_kept(Path::new(&folder)).is_some() => Some(folder),
        _ => None,
    });
    Ok(kept.collect::<Option<_>>().unwrap_or_default())
}

/// [`follow_folder`] from where the note says that the data folder was to where it is, and the note of where it is.
/// Nothing on a server.
///
/// Where the database is sound the two are one write. Where it isn't, what can be read of it follows, and the note keeps
/// the folders it has and gains this one: a later start moves what this one didn't see, and what it did. The note is
/// then a write of its own, before the paths': a stop between the two leaves every place named that a path may be in,
/// wherever the folder is by the next start. A note that the damage stops holds up no path, and the start goes on
pub fn moved(store: &Store, mended: &Mended) -> Result<u64, StoreError> {
    if !store.phone {
        return Ok(0);
    }
    let here = as_kept(store.folder.data())
        .ok_or(Refusal::CannotWrite)?
        .to_owned();
    let may = |_: &Read<'_>| Ok::<_, StoreError>(());
    if mended.sound {
        let saved = store.write(may, |write| {
            let was = noted(write)?;
            let changed = follow(write, &was, &here)?;
            note(write, &was, vec![here.clone()])?;
            Ok(changed)
        })?;
        return Ok(saved.value);
    }
    let was = store.read(noted)?;
    let mut now = was.clone();
    if !now.contains(&here) {
        now.push(here.clone());
    }
    // the oldest is where what was never seen since still says it is
    if now.len() > MOST_FOLDERS {
        now.remove(1);
    }
    match store.write(may, |write| note(write, &was, now)) {
        Ok(_) | Err(StoreError::Damaged | StoreError::Constraint) => {}
        Err(error) => return Err(error),
    }
    reached("folder_noted");
    let saved = store.write(may, |write| follow(write, &was, &here))?;
    Ok(saved.value)
}

/// Writes the note of where the data folder was, where it is another one
fn note(write: &Write<'_>, was: &[String], now: Vec<String>) -> Result<(), StoreError> {
    if now == was {
        return Ok(());
    }
    let now = Value::Array(now.into_iter().map(Value::Str).collect());
    write.meta_set(FOLDER, Some(&json::write(&now, SPACED)))
}

/// JSON as `json.dumps` writes it by default
const SPACED: json::Style = json::Style {
    ascii: true,
    sort_keys: false,
    compact: false,
};
