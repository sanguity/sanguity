//! What happens between two steps: a row, the pepper or a file written, moved or removed meanwhile, and a file or a
//! folder that stops being readable

use std::error::Error;
use std::fs::{self, File, Permissions};
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::time::Duration;

use flate2::read::GzDecoder;
use rusqlite::{Connection, params};
use tar::Archive;
use vault::base::encode;
use vault::key::{DataKey, Keyring};
use vault::seal::{open_field, seal_field};

use super::*;
use crate::files::HOOK;
use crate::gate::enter;
use crate::open::{Options, Store};
use crate::schema::Version;

type Done = Result<(), Box<dyn Error>>;
type Made<T> = Result<T, Box<dyn Error>>;

const NEW: [u8; 32] = [0x4e; 32];

fn recorded() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/data/recorded")
}

/// A new key in front of the recorded one
fn both() -> Made<Keyring> {
    let mut text = encode(&NEW) + "\n";
    text.push_str(&fs::read_to_string(recorded().join("key"))?);
    Ok(Keyring::parse(text.as_bytes())?)
}

fn full(test: &str) -> Made<PathBuf> {
    let out = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../target/tmp/unit-reseal")
        .join(test);
    if out.exists() {
        fs::remove_dir_all(&out)?;
    }
    let archive = File::open(recorded().join("full/folder.tar.gz"))?;
    Archive::new(GzDecoder::new(archive)).unpack(&out)?;
    Ok(fs::canonicalize(out.join("data"))?)
}

fn events(db: &Connection) -> Made<Vec<String>> {
    let mut statement = db.prepare("SELECT body FROM events ORDER BY id")?;
    let rows = statement.query_map([], |row| row.get(0))?;
    Ok(rows.collect::<Result<_, _>>()?)
}

/// The database of a `full` folder opened by a server
fn server(data: &Path) -> Made<Store> {
    let passed = enter(data, Some(&both()?)).map_err(StoreError::from)?;
    Ok(Store::open(
        passed,
        both()?,
        Options::server(0, Version::FIRST),
    )?)
}

fn old() -> Made<Keyring> {
    Ok(Keyring::parse(&fs::read(recorded().join("key"))?)?)
}

fn new() -> Made<Keyring> {
    Ok(Keyring::parse((encode(&NEW) + "\n").as_bytes())?)
}

/// Reseals with `hook` called at each step
fn hooked(store: &Store, hook: impl FnMut(&str) + 'static) -> Result<Resealed, StoreError> {
    HOOK.set(Some(Box::new(hook)));
    let done = reseal(store, &store.folder().data().join("build"), |_| {});
    HOOK.set(None);
    done
}

#[test]
fn a_value_written_meanwhile_is_read_again() -> Done {
    let data = full("meanwhile")?;
    let store = server(&data)?;
    let key = DataKey::from_bytes(std::array::from_fn(|at| u8::try_from(at).unwrap_or(0)));
    let newer = seal_field(&key, "made-up newer")?;
    let mark = seal_field(&key, "made-up token")?;
    let database = data.join("sanguity.db");
    Connection::open(&database)?.execute(
        "INSERT INTO meta(k, v) VALUES('notify.token', ?1) ON CONFLICT(k) DO UPDATE SET v = excluded.v",
        [seal_field(&key, "made-up first")?],
    )?;
    let others = events(&Connection::open(&database)?)?.len();
    assert!(others > 2);
    let (written, token, at) = (newer.clone(), mark.clone(), database.clone());
    let mut told = Vec::new();
    let done = hooked(&store, move |step| {
        if told.iter().any(|seen| seen == step) {
            return;
        }
        told.push(step.to_owned());
        if step == "read events.body" {
            let changed = Connection::open(&at).and_then(|db| {
                db.execute_batch("PRAGMA foreign_keys=ON")?;
                db.execute(
                    "UPDATE events SET body = ?1 WHERE id = (SELECT min(id) FROM events)",
                    params![written],
                )?;
                db.execute(
                    "DELETE FROM events WHERE id = (SELECT max(id) FROM events)",
                    [],
                )
            });
            assert_eq!(changed, Ok(1));
        }
        if step == "read meta.notify.token" {
            let changed = Connection::open(&at).and_then(|db| {
                db.execute(
                    "UPDATE meta SET v = ?1 WHERE k = 'notify.token'",
                    params![token],
                )
            });
            assert_eq!(changed, Ok(1));
        }
    })?;
    assert_eq!(done.left, 0);
    let db = Connection::open(&database)?;
    let now = events(&db)?;
    assert_eq!(now.len(), others - 1);
    let new = new()?;
    assert_eq!(
        open_field(&new, now.first().ok_or("no event")?)?,
        "made-up newer"
    );
    for body in &now {
        open_field(&new, body)?;
    }
    let token: String = db.query_row("SELECT v FROM meta WHERE k = 'notify.token'", [], |row| {
        row.get(0)
    })?;
    assert_eq!(open_field(&new, &token)?, "made-up token");
    Ok(())
}

#[test]
fn a_value_that_changes_every_time_it_is_read_is_left() -> Done {
    let data = full("always")?;
    let store = server(&data)?;
    let key = DataKey::from_bytes(std::array::from_fn(|at| u8::try_from(at).unwrap_or(0)));
    let database = data.join("sanguity.db");
    Connection::open(&database)?.execute(
        "INSERT INTO meta(k, v) VALUES('notify.token', ?1) ON CONFLICT(k) DO UPDATE SET v = excluded.v",
        [seal_field(&key, "made-up first")?],
    )?;
    let at = database.clone();
    let done = hooked(&store, move |step| {
        let sql = match step {
            "read events.body" => {
                "UPDATE events SET body = ?1 WHERE id = (SELECT min(id) FROM events)"
            }
            "read meta.notify.token" => "UPDATE meta SET v = ?1 WHERE k = 'notify.token'",
            _ => return,
        };
        let changed = seal_field(&key, "made-up again").ok().and_then(|value| {
            Connection::open(&at)
                .ok()?
                .execute(sql, params![value])
                .ok()
        });
        assert_eq!(changed, Some(1));
    })?;
    assert_eq!(done.left, 2);
    Ok(())
}

/// A photo under the old key, and `change` made each time the new copy is about to be put in its place
fn changed_under(
    test: &str,
    change: impl Fn(&Path, &Keyring) + 'static,
) -> Made<(PathBuf, Resealed)> {
    let data = full(test)?;
    let store = server(&data)?;
    let file = data.join("profiles/1/journal/made-up.img");
    let old = old()?;
    vault::stream::write_file(&file, &old, b"made-up")?;
    let (at, step_of) = (file.clone(), format!("swap {}", file.display()));
    let done = hooked(&store, move |step| {
        if step == step_of {
            change(&at, &old);
        }
    })?;
    let folder = file.parent().ok_or("no folder")?;
    if let Ok(entries) = fs::read_dir(folder) {
        for entry in entries {
            assert!(entry?.path().extension() != Some("tmp".as_ref()));
        }
    }
    Ok((file, done))
}

#[test]
fn a_file_written_while_it_is_sealed_again_is_looked_at_again() -> Done {
    let once = std::cell::Cell::new(false);
    let (file, done) = changed_under("rewritten", move |path, old| {
        if !once.replace(true) {
            assert!(vault::stream::write_file(path, old, b"made-up newer").is_ok());
        }
    })?;
    assert_eq!(done.left, 0);
    assert_eq!(
        vault::stream::read_file(&file, &new()?, 100)?,
        b"made-up newer"
    );
    Ok(())
}

#[test]
fn a_file_written_each_time_is_left_as_it_was_written() -> Done {
    let (file, done) = changed_under("rewritten-always", |path, old| {
        assert!(vault::stream::write_file(path, old, b"made-up newer").is_ok());
    })?;
    assert_eq!(done.left, 1);
    assert_eq!(
        vault::stream::read_file(&file, &old()?, 100)?,
        b"made-up newer"
    );
    Ok(())
}

#[test]
fn a_file_removed_while_it_is_sealed_again_stays_gone() -> Done {
    let (file, done) = changed_under("removed", |path, _| {
        assert!(fs::remove_file(path).is_ok() || !path.exists());
    })?;
    assert!(!file.exists());
    assert_eq!(done.left, 0);
    // and its folder moved away, as a profile being deleted is
    let (file, done) = changed_under("moved-aside", |path, _| {
        if let Some(folder) = path.parent() {
            fs::rename(folder, folder.with_extension("aside")).ok();
        }
    })?;
    assert!(!file.exists());
    assert_eq!(done.left, 0);
    Ok(())
}

#[test]
fn the_new_file_is_put_in_place_inside_a_write() -> Done {
    let data = full("inside-a-write")?;
    let store = server(&data)?;
    let database = data.join("sanguity.db");
    let tried = Arc::new(Mutex::new(Vec::new()));
    let seen = tried.clone();
    hooked(&store, move |step| {
        if step == "swapping" {
            let other = Connection::open(&database).and_then(|db| {
                db.busy_timeout(Duration::ZERO)?;
                db.execute_batch("BEGIN IMMEDIATE")
            });
            if let Ok(mut seen) = seen.lock() {
                seen.push(other.is_err());
            }
        }
    })?;
    let tried = tried.lock().map_err(|_| "poisoned")?;
    assert!(tried.len() > 10);
    assert!(tried.iter().all(|&refused| refused));
    Ok(())
}

#[test]
fn a_file_gone_once_listed_is_passed_over() -> Done {
    for (test, step_is) in [("gone-listed", "listed"), ("gone-looked", "looked")] {
        let data = full(test)?;
        let store = server(&data)?;
        let file = data.join("profiles/1/journal/made-up.img");
        vault::stream::write_file(&file, &old()?, b"made-up")?;
        let at = file.clone();
        let named = if step_is == "looked" {
            format!("looked {}", file.display())
        } else {
            step_is.to_owned()
        };
        let done = hooked(&store, move |step| {
            // the step comes again, with the file already gone, where the files are listed again
            if step == named {
                assert!(fs::remove_file(&at).is_ok() || !at.exists());
            }
        })?;
        assert_eq!((done.left, file.exists()), (0, false), "{test}");
    }
    Ok(())
}

#[test]
fn a_watch_folder_that_cannot_be_entered_stops_a_server() -> Done {
    let data = full("shut-watch")?;
    let folder = data.join("profiles/1/watch");
    fs::create_dir_all(&folder)?;
    vault::stream::write_file(&folder.join("made-up.json"), &old()?, b"{}")?;
    let store = server(&data)?;
    let at = folder.clone();
    let done = hooked(&store, move |step| {
        if step == "listed" {
            assert!(fs::set_permissions(&at, Permissions::from_mode(0o000)).is_ok());
        }
    });
    fs::set_permissions(&folder, Permissions::from_mode(0o700))?;
    assert_eq!(done, Err(StoreError::Io(ErrorKind::PermissionDenied)));
    Ok(())
}

#[test]
fn a_new_file_whose_folder_is_not_synced_is_counted_as_left() -> Done {
    let data = full("unsynced")?;
    let folder = data.join("profiles/1/unsynced");
    fs::create_dir_all(&folder)?;
    let file = folder.join("made-up.img");
    vault::stream::write_file(&file, &old()?, b"made-up")?;
    let store = server(&data)?;
    let at = folder.clone();
    let looked = format!("looked {}", file.display());
    let done = hooked(&store, move |step| {
        if step == looked {
            assert!(fs::set_permissions(&at, Permissions::from_mode(0o300)).is_ok());
        }
    });
    fs::set_permissions(&folder, Permissions::from_mode(0o700))?;
    assert_eq!(done?.left, 1);
    vault::stream::read_file(&file, &new()?, 100)?;
    Ok(())
}

#[test]
fn a_pepper_made_meanwhile_is_kept() -> Done {
    let data = full("pepper-meanwhile")?;
    let passed = enter(&data, Some(&both()?)).map_err(StoreError::from)?;
    let store = Store::open(passed, both()?, Options::server(0, Version::FIRST))?;
    let database = data.join("sanguity.db");
    let db = Connection::open(&database)?;
    let stored: String = db.query_row("SELECT v FROM meta WHERE k = 'pepper'", [], |row| {
        row.get(0)
    })?;
    db.execute("DELETE FROM meta WHERE k = 'pepper'", [])?;
    let (written, at) = (stored.clone(), database.clone());
    HOOK.set(Some(Box::new(move |step| {
        if step == "no_pepper" {
            let made = Connection::open(&at).and_then(|db| {
                db.execute("INSERT INTO meta(k, v) VALUES('pepper', ?1)", [&written])
            });
            assert_eq!(made, Ok(1));
        }
    })));
    // the folder has accounts, so making one would be refused
    let found = pepper(&store);
    HOOK.set(None);
    found?;
    let now: String = db.query_row("SELECT v FROM meta WHERE k = 'pepper'", [], |row| {
        row.get(0)
    })?;
    assert_eq!(now, stored);
    Ok(())
}

/// Reseals with `file` made unreadable once it was looked at
fn unreadable_after_the_look(test: &str, below: &str) -> Made<Result<Resealed, StoreError>> {
    let data = full(test)?;
    let passed = enter(&data, Some(&both()?)).map_err(StoreError::from)?;
    let store = Store::open(passed, both()?, Options::server(0, Version::FIRST))?;
    let file = data.join(below);
    if let Some(folder) = file.parent() {
        fs::create_dir_all(folder)?;
    }
    let old = Keyring::parse(&fs::read(recorded().join("key"))?)?;
    vault::stream::write_file(&file, &old, b"made-up")?;
    let (at, step_of) = (file.clone(), format!("looked {}", file.display()));
    HOOK.set(Some(Box::new(move |step| {
        if step == step_of {
            let closed = fs::set_permissions(&at, Permissions::from_mode(0o000));
            assert!(closed.is_ok());
        }
    })));
    let done = reseal(&store, &store.folder().data().join("build"), |_| {});
    HOOK.set(None);
    fs::set_permissions(&file, Permissions::from_mode(0o600))?;
    Ok(done)
}

#[test]
fn a_file_that_fails_as_it_is_read_stops_the_start_unless_it_is_watch_data() -> Done {
    let photo = unreadable_after_the_look("read-photo", "profiles/1/journal/made-up.img")?;
    let denied = VaultError::Io(ErrorKind::PermissionDenied);
    assert_eq!(photo, Err(StoreError::Vault(denied)));
    let watch = unreadable_after_the_look("read-watch", "profiles/1/watch/made-up.json")?;
    assert_eq!(watch?.left, 1);
    Ok(())
}

/// A `full` folder with a photo of profile 1 under the old key and, outside every profile, a file never sealed
fn with_photo(test: &str) -> Made<(PathBuf, Store)> {
    let data = full(test)?;
    let store = server(&data)?;
    vault::stream::write_file(&data.join(PHOTO), &old()?, b"made-up")?;
    fs::write(data.join("build/made-up.txt"), b"made-up plain")?;
    Ok((data, store))
}

const PHOTO: &str = "profiles/1/journal/made-up.img";

#[test]
fn a_file_that_turns_into_a_link_once_listed_is_counted() -> Done {
    let (data, store) = with_photo("turned-link")?;
    let (file, moved) = (data.join(PHOTO), data.join("moved.img"));
    let done = hooked(&store, move |step| {
        if step == "listed" {
            assert!(fs::rename(&file, &moved).is_ok());
            assert!(std::os::unix::fs::symlink(&moved, &file).is_ok());
        }
    })?;
    assert_eq!(done.left, 1);
    vault::stream::read_file(&data.join("moved.img"), &old()?, 100)?;
    Ok(())
}

#[test]
fn an_empty_file_is_one_never_sealed() -> Done {
    let (data, store) = with_photo("empty")?;
    let (_, without) = with_photo("empty-without")?;
    fs::write(data.join("build/made-up.empty"), b"")?;
    let done = hooked(&store, |_| {})?;
    let before = hooked(&without, |_| {})?;
    assert_eq!((done.left, done.plain), (0, before.plain + 1));
    Ok(())
}

#[test]
fn the_files_are_listed_inside_a_write() -> Done {
    let (data, store) = with_photo("listed-inside")?;
    let database = data.join("sanguity.db");
    let tried = Arc::new(Mutex::new(Vec::new()));
    let seen = tried.clone();
    hooked(&store, move |step| {
        if step == "listing" {
            let other = Connection::open(&database).and_then(|db| {
                db.busy_timeout(Duration::ZERO)?;
                db.execute_batch("BEGIN IMMEDIATE")
            });
            if let Ok(mut seen) = seen.lock() {
                seen.push(other.is_err());
            }
        }
    })?;
    // for the check of the ring, and for the files that are sealed again
    assert_eq!(*tried.lock().map_err(|_| "poisoned")?, [true, true]);
    Ok(())
}

/// Profile 1's folder moved aside at the step `aside`, as its deletion moves it, and put back at the step `back`: the
/// steps are counted by name, so ("listing", 2) is the listing whose files are sealed again. The run does what one
/// that nothing disturbs does
fn moved_aside(test: &str, aside: (&'static str, u32), back: Option<(&'static str, u32)>) -> Done {
    let (_, undisturbed) = with_photo(&format!("{test}-undisturbed"))?;
    let expected = hooked(&undisturbed, |_| {})?;
    let (data, store) = with_photo(test)?;
    let profile = data.join("profiles/1");
    let away = data.join("profiles/.deleting-1");
    let (from, to) = (profile.clone(), away.clone());
    let mut met: Vec<String> = Vec::new();
    let done = hooked(&store, move |step| {
        met.push(step.to_owned());
        let times = met.iter().filter(|seen| *seen == step).count();
        let now = |at: (&str, u32)| at.0 == step && usize::try_from(at.1) == Ok(times);
        if now(aside) {
            assert!(fs::rename(&from, &to).is_ok());
        }
        if back.is_some_and(now) {
            assert!(fs::rename(&to, &from).is_ok());
        }
    })?;
    assert_eq!(done, expected);
    let stays = if back.is_some() { profile } else { away };
    vault::stream::read_file(&stays.join("journal/made-up.img"), &new()?, 100)?;
    Ok(())
}

#[test]
fn a_folder_aside_while_it_is_listed_and_put_back_is_gone_through_again() -> Done {
    moved_aside("aside-listed", ("listing", 2), Some(("listed", 1)))
}

#[test]
fn a_folder_moved_aside_once_listed_and_put_back_is_gone_through_again() -> Done {
    moved_aside("aside-back", ("listed", 1), Some(("listing", 3)))
}

#[test]
fn a_folder_moved_aside_once_listed_and_left_there_is_gone_through_there() -> Done {
    moved_aside("aside-stays", ("listed", 1), None)
}

#[test]
fn files_that_are_gone_from_every_listing_are_counted_once() -> Done {
    let (data, store) = with_photo("always-moving")?;
    let names = [data.join(PHOTO), data.join("profiles/1/journal/other.img")];
    let mut rounds = 0;
    let listings = Arc::new(Mutex::new(0));
    let seen = listings.clone();
    let done = hooked(&store, move |step| {
        if step == "listed" {
            if let Ok(mut seen) = seen.lock() {
                *seen += 1;
            }
            // moved to the other name, and back, each time
            let [first, second] = &names;
            let (from, to) = if rounds % 2 == 0 {
                (first, second)
            } else {
                (second, first)
            };
            assert!(fs::rename(from, to).is_ok());
            rounds += 1;
        }
    })?;
    assert_eq!(done.left, 1);
    assert_eq!(*listings.lock().map_err(|_| "poisoned")?, 3);
    Ok(())
}

#[test]
fn a_file_moved_aside_after_the_look_is_sealed_again_where_it_is() -> Done {
    let (data, store) = with_photo("aside-looked")?;
    let looked = format!("looked {}", data.join(PHOTO).display());
    let away = data.join("profiles/.deleting-1");
    let (from, to) = (data.join("profiles/1"), away.clone());
    let done = hooked(&store, move |step| {
        if step == looked {
            assert!(fs::rename(&from, &to).is_ok());
        }
    })?;
    assert_eq!(done.left, 0);
    vault::stream::read_file(&away.join("journal/made-up.img"), &new()?, 100)?;
    Ok(())
}

#[test]
fn a_file_sealed_again_in_two_rounds_is_counted_once() -> Done {
    let (_, undisturbed) = with_photo("twice-undisturbed")?;
    let expected = hooked(&undisturbed, |_| {})?;
    let (data, store) = with_photo("twice")?;
    let (file, build) = (data.join(PHOTO), data.join("build/made-up.json"));
    let old = old()?;
    let mut rounds = 0;
    let done = hooked(&store, move |step| {
        if step != "listed" {
            return;
        }
        rounds += 1;
        // gone from the first listing, so that there is a second, before which one already done is under the old key
        if rounds == 1 {
            assert!(fs::rename(&file, file.with_extension("moved")).is_ok());
        } else {
            assert!(vault::stream::write_file(&build, &old, b"{}").is_ok());
        }
    })?;
    assert_eq!(done, expected);
    Ok(())
}
