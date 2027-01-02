//! What happens between two steps: a row, the pepper or a file written, moved or removed meanwhile, and a file or a
//! folder that stops being readable

use std::error::Error;
use std::ffi::OsStr;
use std::fs::{self, File, Permissions};
#[cfg(target_os = "linux")]
use std::io::{BufRead, BufReader};
use std::os::unix::ffi::OsStrExt;
#[cfg(target_os = "linux")]
use std::os::unix::fs::MetadataExt;
use std::os::unix::fs::{PermissionsExt, symlink};
use std::path::{Path, PathBuf};
#[cfg(target_os = "linux")]
use std::process::{Child, Command, Stdio};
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
    let _done = hooked(&store, move |step| {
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
    let _done = hooked(&store, move |step| {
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

/// Every file below `folder`, and what it holds
fn held_in(folder: &Path) -> Made<Vec<(PathBuf, Vec<u8>)>> {
    let mut found = Vec::new();
    for entry in fs::read_dir(folder)? {
        let path = entry?.path();
        if path.is_dir() {
            found.append(&mut held_in(&path)?);
        } else {
            found.push((path.clone(), fs::read(&path)?));
        }
    }
    found.sort();
    Ok(found)
}

/// A folder beside the data folder with files of these names, sealed under `ring`
fn outside(data: &Path, names: &[&str], ring: &Keyring) -> Made<PathBuf> {
    let folder = data.parent().ok_or("no folder")?.join("outside");
    fs::create_dir_all(&folder)?;
    for name in names {
        vault::stream::write_file(&folder.join(name), ring, b"made-up outside")?;
    }
    Ok(folder)
}

/// Moves `folder` to `aside`, and puts a link to `to` where it was
fn turned_to_a_link(folder: &Path, aside: &Path, to: &Path) {
    assert!(fs::rename(folder, aside).is_ok());
    assert!(symlink(to, folder).is_ok());
}

/// The temporaries in `folder`
fn temporaries(folder: &Path) -> Vec<PathBuf> {
    let entries = fs::read_dir(folder).into_iter().flatten().flatten();
    entries
        .map(|entry| entry.path())
        .filter(|path| path.extension() == Some("tmp".as_ref()))
        .collect()
}

/// Reseals with the journal turned into a link to a folder outside the `nth` time the step comes, and wants nothing
/// there changed
fn swapped_at(test: &str, step_is: &str, nth: u32) -> Made<(Resealed, PathBuf)> {
    let (data, store) = with_photo(test)?;
    let journal = data.join("profiles/1/journal");
    let to = outside(&data, &["made-up.img"], &old()?)?;
    let was = held_in(&to)?;
    let named = step_is.replace("{}", &journal.display().to_string());
    let (from, aside, there) = (journal.clone(), data.join("aside"), to.clone());
    let mut seen = 0;
    let done = hooked(&store, move |step| {
        if step == named {
            seen += 1;
            if seen == nth {
                turned_to_a_link(&from, &aside, &there);
            }
        }
    })?;
    assert!(fs::symlink_metadata(&journal)?.is_symlink(), "{test}");
    assert!(held_in(&to)? == was, "{test}");
    Ok((done, data))
}

#[test]
fn a_folder_turned_into_a_link_before_it_is_listed_is_not_gone_into() -> Done {
    // the second listing is the one whose files are sealed again
    let (done, _) = swapped_at("link-unlisted", "walk {}", 2)?;
    assert_eq!(done.left, 1);
    Ok(())
}

#[test]
fn entries_are_looked_at_in_the_folder_that_was_listed() -> Done {
    let (done, data) = swapped_at("link-listing", "walked {}", 2)?;
    assert!(done.left > 0);
    assert!(temporaries(&data.join("aside")).is_empty());
    Ok(())
}

#[test]
fn a_folder_turned_into_a_link_before_a_file_is_looked_at_is_not_followed() -> Done {
    let (done, data) = swapped_at("link-listed", "listed", 1)?;
    assert!(done.left > 0);
    assert!(temporaries(&data.join("aside")).is_empty());
    Ok(())
}

#[test]
fn a_file_is_read_and_written_in_the_folder_held() -> Done {
    let (done, data) = swapped_at("link-looked", "looked {}/made-up.img", 1)?;
    assert!(done.left > 0);
    let aside = data.join("aside");
    // not put in place, as its folder is no longer where it was
    vault::stream::read_file(&aside.join("made-up.img"), &old()?, 100)?;
    assert!(temporaries(&aside).is_empty());
    Ok(())
}

#[test]
fn the_ring_is_checked_in_the_folders_listed() -> Done {
    let (data, store) = with_photo("link-ring")?;
    let journal = data.join("profiles/1/journal");
    vault::stream::write_file(&journal.join("second.img"), &old()?, b"made-up")?;
    let lost = Keyring::parse((encode(&[0x11; 32]) + "\n").as_bytes())?;
    let to = outside(&data, &["made-up.img", "second.img"], &lost)?;
    let (from, aside) = (journal.clone(), data.join("aside"));
    let named = format!("peek {}/", journal.display());
    let mut swapped = false;
    let done = hooked(&store, move |step| {
        if !swapped && step.starts_with(&named) {
            swapped = true;
            turned_to_a_link(&from, &aside, &to);
        }
    });
    // two files outside under one key that the ring lacks: looked at, they would stop the start
    assert!(done.is_ok(), "{done:?}");
    Ok(())
}

#[test]
fn whether_a_watch_file_can_be_reached_is_asked_in_the_folder_held() -> Done {
    let data = full("link-watch")?;
    let watch = data.join("profiles/1/watch");
    fs::create_dir_all(&watch)?;
    vault::stream::write_file(&watch.join("made-up.json"), &old()?, b"{}")?;
    let store = server(&data)?;
    let to = outside(&data, &["made-up.json"], &old()?)?;
    let (from, aside, there) = (watch.clone(), data.join("aside"), to.clone());
    let done = hooked(&store, move |step| {
        if step == "listed" && !from.is_symlink() {
            turned_to_a_link(&from, &aside, &there);
            assert!(fs::set_permissions(&there, Permissions::from_mode(0o000)).is_ok());
        }
    });
    fs::set_permissions(&to, Permissions::from_mode(0o700))?;
    assert_eq!(done?.left, 1);
    Ok(())
}

#[test]
fn a_temporary_is_removed_from_the_folder_it_was_made_in() -> Done {
    for at_swapping in [false, true] {
        let (data, store) = with_photo(&format!("link-swap-{at_swapping}"))?;
        let journal = data.join("profiles/1/journal");
        let to = outside(&data, &["made-up.img"], &old()?)?;
        let (from, aside, there) = (journal.clone(), data.join("aside"), to.clone());
        let named = format!("swap {}", journal.join("made-up.img").display());
        let was = Arc::new(Mutex::new(Vec::new()));
        let kept = was.clone();
        let mut met = false;
        let done = hooked(&store, move |step| {
            met |= step == named;
            let now = if at_swapping {
                met && step == "swapping"
            } else {
                step == named
            };
            if now && !from.is_symlink() {
                // a file outside with the temporary's name
                for temporary in temporaries(&from) {
                    let name = temporary.file_name().unwrap_or_default();
                    assert!(fs::write(there.join(name), b"made-up outside").is_ok());
                }
                if let Ok(mut kept) = kept.lock() {
                    *kept = held_in(&there).unwrap_or_default();
                }
                turned_to_a_link(&from, &aside, &there);
            }
        })?;
        assert!(done.left > 0);
        let was = was.lock().map_err(|_| "poisoned")?;
        assert_eq!(was.len(), 2);
        assert!(held_in(&to)? == *was, "{at_swapping}");
        let aside = data.join("aside");
        assert!(temporaries(&aside).is_empty(), "{at_swapping}");
        vault::stream::read_file(&aside.join("made-up.img"), &old()?, 100)?;
    }
    Ok(())
}

#[test]
fn a_folder_replaced_before_the_new_file_is_put_is_looked_at_again() -> Done {
    let (data, store) = with_photo("replaced")?;
    let journal = data.join("profiles/1/journal");
    let file = journal.join("made-up.img");
    let (from, aside, old_ring) = (journal.clone(), data.join("aside"), old()?);
    let named = format!("swap {}", file.display());
    let mut swapped = false;
    let done = hooked(&store, move |step| {
        if !swapped && step == named {
            swapped = true;
            assert!(fs::rename(&from, &aside).is_ok());
            assert!(fs::create_dir(&from).is_ok());
            let newer = from.join("made-up.img");
            assert!(vault::stream::write_file(&newer, &old_ring, b"made-up newer").is_ok());
        }
    })?;
    assert_eq!(done.left, 0);
    assert_eq!(
        vault::stream::read_file(&file, &new()?, 100)?,
        b"made-up newer"
    );
    let aside = data.join("aside");
    assert!(temporaries(&aside).is_empty());
    vault::stream::read_file(&aside.join("made-up.img"), &old()?, 100)?;
    Ok(())
}

#[test]
fn where_the_folder_of_all_profiles_is_replaced_what_was_listed_is_left() -> Done {
    let (data, store) = with_photo("replaced-top")?;
    let (profiles, file) = (data.join("profiles"), data.join(PHOTO));
    let (from, aside, to, old_ring) = (profiles, data.join("aside"), file.clone(), old()?);
    let named = format!("swap {}", file.display());
    let mut swapped = false;
    let done = hooked(&store, move |step| {
        if !swapped && step == named {
            swapped = true;
            assert!(fs::rename(&from, &aside).is_ok());
            assert!(to.parent().is_some_and(|up| fs::create_dir_all(up).is_ok()));
            assert!(vault::stream::write_file(&to, &old_ring, b"made-up newer").is_ok());
        }
    })?;
    // the next start takes it
    assert!(done.left > 0);
    vault::stream::read_file(&file, &old()?, 100)?;
    let moved = data.join("aside/1/journal");
    vault::stream::read_file(&moved.join("made-up.img"), &old()?, 100)?;
    assert!(temporaries(&moved).is_empty());
    Ok(())
}

#[test]
fn the_database_is_known_by_the_data_folder_held() -> Done {
    let data = full("held-database")?;
    let store = server(&data)?;
    fs::hard_link(
        data.join("sanguity.db"),
        data.join("profiles/1/journal/db.img"),
    )?;
    let (at, moved) = (data.clone(), data.with_extension("moved"));
    let mut away = false;
    let done = hooked(&store, move |step| {
        // another folder in the data folder's place, while the database's names are looked at
        if step == "listing" {
            away = fs::rename(&at, &moved).is_ok() && fs::create_dir(&at).is_ok();
            assert!(away);
        }
        if away && step.starts_with("walk ") {
            away = false;
            assert!(fs::remove_dir(&at).is_ok() && fs::rename(&moved, &at).is_ok());
        }
    })?;
    assert_eq!((done.left, done.plain), (0, 0));
    Ok(())
}

#[test]
fn a_database_file_put_where_a_file_was_is_not_opened() -> Done {
    for (test, step_is) in [("db-listed", "listed"), ("db-looked", "looked {}")] {
        let (data, store) = with_photo(test)?;
        let (_, without) = with_photo(&format!("{test}-without"))?;
        let file = data.join(PHOTO);
        let named = step_is.replace("{}", &file.display().to_string());
        let database = data.join("sanguity.db");
        let mut swapped = false;
        let done = hooked(&store, move |step| {
            if !swapped && step == named {
                swapped = true;
                assert!(fs::remove_file(&file).is_ok());
                assert!(fs::hard_link(&database, &file).is_ok());
            }
        })?;
        let before = hooked(&without, |_| {})?;
        assert_eq!((done.left, done.plain), (0, before.plain), "{test}");
    }
    Ok(())
}

#[test]
fn names_that_are_no_text_are_sealed_again() -> Done {
    let (data, store) = with_photo("no-text")?;
    let folder = data
        .join("profiles/1/imported")
        .join(OsStr::from_bytes(b"made-up\xff"));
    fs::create_dir_all(&folder)?;
    let file = folder.join(OsStr::from_bytes(b"scan\xfe.img"));
    vault::stream::write_file(&file, &old()?, b"made-up")?;
    assert_eq!(hooked(&store, |_| {})?.left, 0);
    vault::stream::read_file(&file, &new()?, 100)?;
    Ok(())
}

/// The locks this process holds on the file, as Linux lists them
#[cfg(target_os = "linux")]
fn locks_on(path: &Path) -> usize {
    locks_of(fs::metadata(path).map_or(0, |found| found.ino()))
}

/// [`locks_on`] by the file's number, whatever has become of its name. Linux gives the list in pieces, and while other
/// tests take and drop locks a piece can lack one that is held: none is said only after looking 20 times, as a lock that
/// was lost stays so
#[cfg(target_os = "linux")]
fn locks_of(inode: u64) -> usize {
    let looks = (0..20).map(|look| {
        if look > 0 {
            std::thread::sleep(Duration::from_millis(5));
        }
        listed_locks(inode)
    });
    looks.into_iter().find(|locks| *locks > 0).unwrap_or(0)
}

#[cfg(target_os = "linux")]
fn listed_locks(inode: u64) -> usize {
    let (inode, own) = (format!(":{inode}"), std::process::id().to_string());
    let locks = fs::read_to_string("/proc/locks").unwrap_or_default();
    locks
        .lines()
        .filter(|line| {
            let mut words = line.split_ascii_whitespace().skip(4);
            words.next() == Some(own.as_str())
                && words.next().is_some_and(|file| file.ends_with(&inode))
        })
        .count()
}

#[cfg(target_os = "linux")]
#[test]
fn a_database_file_put_where_a_file_was_keeps_its_locks_while_the_ring_is_checked() -> Done {
    let (data, store) = with_photo("db-peek")?;
    let (file, shm) = (data.join(PHOTO), data.join("sanguity.db-shm"));
    // the connection of the store holds a lock there
    assert!(locks_on(&shm) > 0);
    let named = format!("peek {}", file.display());
    let mut swapped = false;
    let held = Arc::new(Mutex::new(None));
    let seen = held.clone();
    let _done = hooked(&store, move |step| {
        if step == named && !swapped {
            swapped = true;
            assert!(fs::remove_file(&file).is_ok());
            assert!(fs::hard_link(&shm, &file).is_ok());
        }
        // the first step after the check
        if step == "read meta.pepper"
            && let Ok(mut seen) = seen.lock()
        {
            *seen = Some(locks_on(&shm));
        }
    })?;
    let held = *held.lock().map_err(|_| "poisoned")?;
    assert!(held.is_some_and(|locks| locks > 0), "{held:?}");
    Ok(())
}

#[test]
fn a_link_that_leads_nowhere_and_one_to_a_folder_with_a_temporarys_name_are_counted() -> Done {
    let (data, store) = with_photo("links-counted")?;
    let journal = data.join("profiles/1/journal");
    symlink(data.join("nowhere"), journal.join("dangling.img"))?;
    symlink(data.join("build"), journal.join("linked.tmp"))?;
    assert_eq!(hooked(&store, |_| {})?.left, 2);
    Ok(())
}

#[test]
fn a_folder_gone_before_it_is_listed_is_not_counted() -> Done {
    let (data, store) = with_photo("gone-unlisted")?;
    let journal = data.join("profiles/1/journal");
    let named = format!("walk {}", journal.display());
    let mut seen = 0;
    let done = hooked(&store, move |step| {
        // the second listing is the one that counts
        if step == named {
            seen += 1;
            if seen == 2 {
                assert!(fs::remove_dir_all(&journal).is_ok());
            }
        }
    })?;
    assert_eq!(done.left, 0);
    Ok(())
}

#[test]
fn a_build_folder_that_is_a_file_is_counted() -> Done {
    let (data, store) = with_photo("build-no-folder")?;
    let done = reseal(&store, &data.join("build/made-up.txt"), |_| {})?;
    assert_eq!(done.left, 1);
    Ok(())
}

#[test]
fn a_watch_folder_that_cannot_be_entered_once_listed_stops_a_server_alone() -> Done {
    // one that can't be opened, and one that is opened and can't be entered
    for (mode, phone) in [(0o600, false), (0o000, true), (0o600, true)] {
        let data = full(&format!("shut-watch-{mode:o}-{phone}"))?;
        let folder = data.join("profiles/1/watch");
        fs::create_dir_all(&folder)?;
        vault::stream::write_file(&folder.join("made-up.json"), &old()?, b"{}")?;
        let passed = enter(&data, Some(&both()?)).map_err(StoreError::from)?;
        let options = if phone {
            Options::phone(0, Version::FIRST)
        } else {
            Options::server(0, Version::FIRST)
        };
        let store = Store::open(passed, both()?, options)?;
        let at = folder.clone();
        let done = hooked(&store, move |step| {
            if step == "listed" {
                assert!(fs::set_permissions(&at, Permissions::from_mode(mode)).is_ok());
            }
        });
        fs::set_permissions(&folder, Permissions::from_mode(0o700))?;
        if phone {
            assert_eq!(done?.left, 1, "{mode:o}");
        } else {
            assert_eq!(done, Err(StoreError::Io(ErrorKind::PermissionDenied)));
        }
    }
    Ok(())
}

#[test]
fn a_temporary_that_is_gone_before_it_is_put_stops_the_start() -> Done {
    let (data, store) = with_photo("temporary-gone")?;
    let journal = data.join("profiles/1/journal");
    let named = format!("swap {}", data.join(PHOTO).display());
    let mut met = false;
    let done = hooked(&store, move |step| {
        met |= step == named;
        if met && step == "swapping" {
            met = false;
            for temporary in temporaries(&journal) {
                assert!(fs::remove_file(temporary).is_ok());
            }
        }
    });
    let gone = VaultError::Io(ErrorKind::NotFound);
    assert_eq!(done, Err(StoreError::Vault(gone)));
    Ok(())
}

/// Another process: it takes a write lease on a file, and when somebody opens the file it moves `source` to the file's
/// name before it lets go. It says `held` once the lease is taken
#[cfg(target_os = "linux")]
const LEASE_HOLDER: &str = r#"
import fcntl, os, signal, sys
path, source = sys.argv[1:]
signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGIO})
held = os.open(path, os.O_RDONLY)
fcntl.fcntl(held, 1024, fcntl.F_WRLCK)
print("held", flush=True)
if signal.sigtimedwait({signal.SIGIO}, 30) is None:
    sys.exit(1)
os.replace(source, path)
fcntl.fcntl(held, 1024, fcntl.F_UNLCK)
"#;

#[cfg(target_os = "linux")]
fn lease_holder(path: &Path, source: &Path) -> Made<Child> {
    let mut holder = Command::new("python3")
        .args(["-I", "-c", LEASE_HOLDER])
        .args([path, source])
        .stdout(Stdio::piped())
        .spawn()?;
    let mut said = String::new();
    BufReader::new(holder.stdout.take().ok_or("no output")?).read_line(&mut said)?;
    assert_eq!(said, "held\n");
    Ok(holder)
}

/// A photo that becomes `sanguity.db-shm` while it is being opened at the step: by a second name of it, or by the file
/// itself moved there. Wants the database's locks kept, and gives what was done
#[cfg(target_os = "linux")]
fn swapped_while_opening(test: &str, step_is: &str, moved: bool) -> Made<Resealed> {
    let (data, store) = with_photo(test)?;
    let (file, shm) = (data.join(PHOTO), data.join("sanguity.db-shm"));
    let number = fs::metadata(&shm)?.ino();
    assert!(locks_of(number) > 0);
    let source = if moved {
        shm.clone()
    } else {
        let second = data.join("second-name");
        fs::hard_link(&shm, &second)?;
        second
    };
    let named = step_is.replace("{}", &file.display().to_string());
    let holder = Arc::new(Mutex::new(None));
    let (kept, photo) = (holder.clone(), file.clone());
    let mut taken = false;
    let done = hooked(&store, move |step| {
        if !taken && step == named {
            taken = true;
            let started = lease_holder(&photo, &source);
            assert!(started.is_ok());
            if let Ok(mut kept) = kept.lock() {
                *kept = started.ok();
            }
        }
    })?;
    let mut holder = holder
        .lock()
        .map_err(|_| "poisoned")?
        .take()
        .ok_or("no holder")?;
    // it met an opening, and has moved the file
    assert!(holder.wait()?.success(), "{test}");
    assert_eq!(fs::metadata(&file)?.ino(), number, "{test}");
    assert!(locks_of(number) > 0, "{test}");
    Ok(done)
}

#[cfg(target_os = "linux")]
#[test]
fn a_database_file_put_at_a_name_while_it_is_opened_is_not_closed() -> Done {
    for moved in [false, true] {
        // the look at which key sealed it, for the ring and for the file itself
        let _done = swapped_while_opening(&format!("lease-peek-{moved}"), "peek {}", moved)?;
        let done = swapped_while_opening(&format!("lease-listed-{moved}"), "listed", moved)?;
        assert_eq!(done.left, 1, "{moved}");
        // the reading that seals it again
        let done = swapped_while_opening(&format!("lease-looked-{moved}"), "looked {}", moved)?;
        assert_eq!(done.left, 1, "{moved}");
    }
    Ok(())
}

#[cfg(target_os = "linux")]
#[test]
fn a_database_file_moved_to_a_listed_name_keeps_its_locks() -> Done {
    for (test, step_is) in [("moved-listed", "listed"), ("moved-looked", "looked {}")] {
        let (data, store) = with_photo(test)?;
        let (file, shm) = (data.join(PHOTO), data.join("sanguity.db-shm"));
        let number = fs::metadata(&shm)?.ino();
        let named = step_is.replace("{}", &file.display().to_string());
        let mut moved = false;
        let at = file.clone();
        let done = hooked(&store, move |step| {
            if !moved && step == named {
                moved = true;
                assert!(fs::rename(&shm, &at).is_ok());
            }
        })?;
        // known by the number it had at the run's start, and passed over as the database's files are
        assert_eq!(done.left, 0, "{test}");
        assert_eq!(fs::metadata(&file)?.ino(), number, "{test}");
        assert!(locks_of(number) > 0, "{test}");
    }
    Ok(())
}

#[test]
fn a_data_folder_that_is_the_build_folder_is_sealed_again() -> Done {
    let (data, store) = with_photo("build-is-data")?;
    let file = data.join("made-up.img");
    vault::stream::write_file(&file, &old()?, b"made-up")?;
    let done = reseal(&store, &data, |_| {})?;
    assert_eq!(done.left, 0);
    vault::stream::read_file(&file, &new()?, 100)?;
    Ok(())
}

#[test]
fn a_top_folder_turned_into_a_link_between_listings_is_not_followed() -> Done {
    let (data, store) = with_photo("top-link")?;
    let to = outside(&data, &[], &old()?)?;
    fs::create_dir_all(to.join("1/journal"))?;
    vault::stream::write_file(
        &to.join("1/journal/made-up.img"),
        &old()?,
        b"made-up outside",
    )?;
    let was = held_in(&to)?;
    let (profiles, aside, there) = (data.join("profiles"), data.join("aside"), to.clone());
    let mut listings = 0;
    let done = hooked(&store, move |step| {
        if step == "listing" {
            listings += 1;
            if listings == 2 {
                turned_to_a_link(&profiles, &aside, &there);
            }
        }
    })?;
    assert!(held_in(&to)? == was);
    assert!(done.left > 0);
    vault::stream::read_file(&data.join("aside/1/journal/made-up.img"), &old()?, 100)?;
    Ok(())
}

#[test]
fn a_top_folder_that_was_not_there_is_listed_once_it_is() -> Done {
    let (data, store) = with_photo("top-later")?;
    let later = data.join("later");
    let (folder, old_ring) = (later.clone(), old()?);
    let mut listings = 0;
    HOOK.set(Some(Box::new(move |step| {
        if step == "listing" {
            listings += 1;
            if listings == 2 {
                assert!(fs::create_dir(&folder).is_ok());
                let file = folder.join("made-up.img");
                assert!(vault::stream::write_file(&file, &old_ring, b"made-up").is_ok());
            }
        }
    })));
    let done = reseal(&store, &later, |_| {});
    HOOK.set(None);
    assert_eq!(done?.left, 0);
    vault::stream::read_file(&later.join("made-up.img"), &new()?, 100)?;
    Ok(())
}

/// What stands at a top folder's path once it has been moved away
#[derive(Debug, Clone, Copy, PartialEq)]
enum InItsPlace {
    Folder,
    Link,
    Nothing,
}

#[test]
fn a_top_folder_replaced_during_a_run_is_counted_though_its_files_needed_nothing() -> Done {
    let profiles = ("profiles", "1/journal/made-up.img");
    let build = ("build", "made-up.img");
    for ((top, below), in_its_place) in [
        (profiles, InItsPlace::Folder),
        (profiles, InItsPlace::Link),
        (build, InItsPlace::Folder),
        (profiles, InItsPlace::Nothing),
    ] {
        let test = format!("top-replaced-{top}-{in_its_place:?}");
        let (data, store) = with_photo(&test)?;
        // everything under the new key before the folder is moved
        assert_eq!(hooked(&store, |_| {})?.left, 0, "{test}");
        // another folder beside the data folder, with a file under the old key
        let other = data.parent().ok_or("no folder")?.join("other");
        let file = other.join(below);
        fs::create_dir_all(file.parent().ok_or("no folder")?)?;
        vault::stream::write_file(&file, &old()?, b"made-up older")?;
        let was = fs::read(&file)?;
        let (at, aside) = (data.join(top), data.join("aside"));
        let from = other.clone();
        let mut listings = 0;
        let done = hooked(&store, move |step| {
            if step != "listing" {
                return;
            }
            listings += 1;
            if listings == 2 {
                assert!(fs::rename(&at, &aside).is_ok());
                match in_its_place {
                    InItsPlace::Folder => assert!(fs::rename(&from, &at).is_ok()),
                    InItsPlace::Link => assert!(symlink(&from, &at).is_ok()),
                    InItsPlace::Nothing => {}
                }
            }
        })?;
        let left = u64::from(in_its_place != InItsPlace::Nothing);
        assert_eq!(done.left, left, "{test}");
        let now = match in_its_place {
            InItsPlace::Folder => data.join(top).join(below),
            InItsPlace::Link | InItsPlace::Nothing => file,
        };
        assert!(fs::read(now)? == was, "{test}");
    }
    Ok(())
}
