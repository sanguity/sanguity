//! A restore put in place of the phone's data: which of the two is there afterwards, and that a stop at any step leaves
//! the one or the other whole, from where the next start goes on

use std::cell::RefCell;
use std::collections::BTreeSet;
use std::error::Error;
use std::fs;
use std::io::ErrorKind;
use std::os::unix::fs::{PermissionsExt, symlink};
use std::path::{Path, PathBuf};
use std::rc::Rc;
use std::time::Duration;

use rusqlite::Connection;
use vault::key::{DataKey, Keyring};
use vault::seal::{open_field, seal_field};

use super::{
    Swapped, holds_records, make_ready, opened, put_back, restored_waiting, restoring, swap,
};
use crate::again::own_binary;
use crate::error::{Refusal, StoreError};
use crate::files::{Folder, HOOK, STOP_AT, STOPPED};
use crate::open::{DATABASE, Options, Store};
use crate::phone::{Mended, Unsound, enter, mend_indexes, moved};
use crate::reseal::pepper;
use crate::schema::Version;

type Done = Result<(), Box<dyn Error>>;
type Made<T> = Result<T, Box<dyn Error>>;

const HERE: &str = "STORE_PHONE_HERE";
const WHAT: &str = "STORE_PHONE_WHAT";
const MINUTE: Duration = Duration::from_secs(60);

fn scratch(test: &str) -> Made<PathBuf> {
    let folder = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../target/tmp/unit-phone")
        .join(test);
    if folder.exists() {
        fs::remove_dir_all(&folder)?;
    }
    fs::create_dir_all(&folder)?;
    Ok(fs::canonicalize(folder)?)
}

fn key(of: u8) -> DataKey {
    DataKey::from_bytes([of; 32])
}

fn keys(of: &[u8]) -> Made<Keyring> {
    Ok(Keyring::handed_over(of.iter().copied().map(key).collect())?)
}

fn data(root: &Path) -> Folder {
    Folder::new(root.join("data"))
}

fn open(data: &Path, of: &[u8]) -> Made<Store> {
    let passed = enter(data, &keys(of)?).map_err(StoreError::from)?;
    Ok(Store::open(
        passed,
        keys(of)?,
        Options::phone(0, Version::FIRST),
    )?)
}

/// A phone's data of someone's, with a file that says whose
fn someones(folder: &Path, whose: &str, of: u8) -> Done {
    fs::create_dir_all(folder)?;
    let store = open(folder, &[of])?;
    pepper(&store)?;
    drop(store);
    Connection::open(folder.join(DATABASE))?.execute_batch(
        "INSERT INTO users(id, username, pw_hash, created) VALUES(1, 'phone', 'x', 0);
         INSERT INTO meta(k, v) VALUES('phone_person', '1');
         INSERT INTO profiles(id, name, created) VALUES(1, 'a', 0);",
    )?;
    fs::create_dir_all(folder.join("profiles/1"))?;
    fs::write(folder.join("profiles/1/whose"), whose)?;
    Ok(())
}

/// The person's own data, and a whole restore that waits
fn waiting(root: &Path) -> Done {
    someones(&root.join("data"), "own", 7)?;
    someones(&root.join("data.restoring"), "restored", 7)?;
    make_ready(&data(root), &keys(&[7])?, MINUTE)?;
    Ok(())
}

fn listing(folder: &Path) -> Made<Vec<String>> {
    let mut found: Vec<String> = fs::read_dir(folder)?
        .map(|entry| Ok(entry?.file_name().to_string_lossy().into_owned()))
        .collect::<std::io::Result<_>>()?;
    found.sort();
    Ok(found)
}

fn mode(folder: &Path) -> std::io::Result<u32> {
    Ok(fs::metadata(folder)?.permissions().mode() & 0o777)
}

/// Whose data a folder is: none where it isn't there, or is empty
fn whose(folder: &Path) -> Option<String> {
    match fs::read_to_string(folder.join("profiles/1/whose")) {
        Ok(whose) => Some(whose),
        Err(error) => {
            assert_eq!(error.kind(), ErrorKind::NotFound);
            None
        }
    }
}

/// A start as the app makes it
fn start(root: &Path, of: &[u8]) -> Made<Swapped> {
    let done = swap(&data(root), &keys(of)?)?;
    let store = open(&root.join("data"), of)?;
    let mended = mend_indexes(&store)?;
    opened(&store, &mended)?;
    Ok(done)
}

#[test]
fn a_restore_takes_the_place_of_what_was_there() -> Done {
    let root = scratch("restore")?;
    waiting(&root)?;
    let folder = data(&root);
    assert!(restored_waiting(&folder)?);
    // whoever made it, the folder is its owner's alone from then on
    let open_to_all = fs::Permissions::from_mode(0o755);
    fs::set_permissions(root.join("data.restoring"), open_to_all)?;
    make_ready(&folder, &keys(&[7])?, MINUTE)?;
    assert_eq!(mode(&root.join("data.restoring"))?, 0o700);
    assert_eq!(swap(&folder, &keys(&[7])?)?, Swapped::Restored);
    assert_eq!(listing(&root)?, ["data", "data.replaced"]);
    assert_eq!(whose(&root.join("data")).as_deref(), Some("restored"));
    assert_eq!(whose(&root.join("data.replaced")).as_deref(), Some("own"));
    assert!(restored_waiting(&folder)?);
    // until it has opened, each start leaves both
    fs::set_permissions(root.join("data"), fs::Permissions::from_mode(0o755))?;
    assert_eq!(swap(&folder, &keys(&[7])?)?, Swapped::AsItWas);
    assert_eq!(whose(&root.join("data.replaced")).as_deref(), Some("own"));
    assert_eq!(start(&root, &[7])?, Swapped::AsItWas);
    assert_eq!(listing(&root)?, ["data"]);
    assert_eq!(whose(&root.join("data")).as_deref(), Some("restored"));
    assert!(!restored_waiting(&folder)?);
    assert!(!put_back(&folder)?);
    assert_eq!(mode(&root.join("data"))?, 0o700);
    Ok(())
}

#[test]
fn a_restore_needs_the_keys_it_was_made_with() -> Done {
    for (test, needs, has, done) in [
        ("first", vec![7, 8], vec![7, 8], Swapped::Restored),
        ("more", vec![7], vec![7, 8], Swapped::Restored),
        ("other_order", vec![7, 8], vec![8, 7], Swapped::AsItWas),
        ("one_gone", vec![7, 8], vec![7], Swapped::AsItWas),
        ("another", vec![7], vec![8], Swapped::AsItWas),
    ] {
        let root = scratch(&format!("keys_{test}"))?;
        someones(&root.join("data"), "own", *has.first().ok_or("none")?)?;
        someones(&root.join("data.restoring"), "restored", 7)?;
        make_ready(&data(&root), &keys(&needs)?, MINUTE)?;
        assert_eq!(swap(&data(&root), &keys(&has)?)?, done, "{test}");
        let there = whose(&root.join("data"));
        let restored = done == Swapped::Restored;
        let want = if restored { "restored" } else { "own" };
        assert_eq!(there.as_deref(), Some(want), "{test}");
        assert!(!root.join("data.restoring").exists(), "{test}");
        assert_eq!(root.join("data.replaced").exists(), restored, "{test}");
    }
    Ok(())
}

/// What isn't whole, by its mark, is never put in place
#[test]
fn a_half_made_restore_is_deleted() -> Done {
    let hex = "00000000";
    let long = format!("{{\"keys\": [\"{hex}\"]}}{}", " ".repeat(1 << 13));
    let marks = [
        None,
        Some("{}"),
        Some("not JSON"),
        Some("{\"keys\": 7}"),
        Some("{\"keys\": []}"),
        Some("{\"keys\": [7]}"),
        Some(&long),
    ];
    for mark in marks {
        let root = scratch("half")?;
        someones(&root.join("data"), "own", 7)?;
        someones(&root.join("data.restoring"), "restored", 7)?;
        if let Some(mark) = mark {
            let id = key(7).id().0.map(|byte| format!("{byte:02x}")).concat();
            fs::write(
                root.join("data.restoring/ready.json"),
                mark.replace(hex, &id),
            )?;
        }
        assert_eq!(swap(&data(&root), &keys(&[7])?)?, Swapped::AsItWas);
        assert_eq!(listing(&root)?, ["data"], "{mark:?}");
        assert_eq!(whose(&root.join("data")).as_deref(), Some("own"));
    }
    Ok(())
}

#[test]
fn a_restored_folder_these_keys_do_not_open_gives_way() -> Done {
    let root = scratch("gives_way")?;
    waiting(&root)?;
    swap(&data(&root), &keys(&[7])?)?;
    // the key is another's since
    assert_eq!(swap(&data(&root), &keys(&[8])?)?, Swapped::PutBack);
    assert_eq!(listing(&root)?, ["data"]);
    assert_eq!(whose(&root.join("data")).as_deref(), Some("own"));
    assert!(!root.join("data/ready.json").exists());

    // and one whose mark says nothing
    let root = scratch("no_word")?;
    waiting(&root)?;
    swap(&data(&root), &keys(&[7])?)?;
    fs::write(root.join("data/ready.json"), "{}")?;
    assert_eq!(swap(&data(&root), &keys(&[7])?)?, Swapped::PutBack);
    assert_eq!(whose(&root.join("data")).as_deref(), Some("own"));

    // the person asks for it
    let root = scratch("asked_for")?;
    waiting(&root)?;
    swap(&data(&root), &keys(&[7])?)?;
    assert!(put_back(&data(&root))?);
    assert_eq!(listing(&root)?, ["data"]);
    assert_eq!(whose(&root.join("data")).as_deref(), Some("own"));
    Ok(())
}

/// Two folders that may both be someone's: neither is deleted, and a restore doesn't take the place of either
#[test]
fn what_may_be_someones_is_never_deleted() -> Done {
    let root = scratch("both")?;
    waiting(&root)?;
    someones(&root.join("data.replaced"), "older", 7)?;
    let full = swap(&data(&root), &keys(&[7])?);
    assert_eq!(full, Err(StoreError::Io(ErrorKind::AlreadyExists)));
    assert!(!put_back(&data(&root))?);
    let all = ["data", "data.replaced", "data.restoring"];
    assert_eq!(listing(&root)?, all);
    assert_eq!(whose(&root.join("data")).as_deref(), Some("own"));
    assert_eq!(whose(&root.join("data.replaced")).as_deref(), Some("older"));

    // each of these alone says that there may be something, though no profile is in the database
    for (name, held) in [
        ("before-update.db", "x"),
        ("before-update-2.db", "x"),
        ("sanguity.db-journal", "x"),
        ("sanguity.db-wal", "x"),
        ("sanguity.db", "not a database"),
        ("profiles/5/x", "x"),
        ("profiles", "x"),
    ] {
        let root = scratch("may")?;
        someones(&root.join("data.replaced"), "older", 7)?;
        let file = root.join("data").join(name);
        fs::create_dir_all(file.parent().ok_or("no parent")?)?;
        fs::write(&file, held)?;
        assert_eq!(
            swap(&data(&root), &keys(&[7])?)?,
            Swapped::AsItWas,
            "{name}"
        );
        assert_eq!(fs::read_to_string(&file)?, held, "{name}");
        assert!(!put_back(&data(&root))?, "{name}");
        assert_eq!(whose(&root.join("data.replaced")).as_deref(), Some("older"));
    }
    Ok(())
}

/// The empty data that an app makes as it opens is nobody's, and gives way to what is set aside
#[test]
fn an_empty_folder_gives_way() -> Done {
    for made in ["nothing", "empty", "no_tables", "no_profile"] {
        let root = scratch(&format!("empty_{made}"))?;
        someones(&root.join("data.replaced"), "own", 7)?;
        let there = root.join("data");
        match made {
            "nothing" => {}
            "empty" => fs::create_dir(&there)?,
            "no_tables" => {
                fs::create_dir(&there)?;
                Connection::open(there.join(DATABASE))?.execute_batch("PRAGMA user_version = 1")?;
            }
            _ => {
                fs::create_dir(&there)?;
                drop(open(&there, &[7])?);
            }
        }
        assert_eq!(
            swap(&data(&root), &keys(&[7])?)?,
            Swapped::PutBack,
            "{made}"
        );
        assert_eq!(listing(&root)?, ["data"], "{made}");
        assert_eq!(whose(&there).as_deref(), Some("own"), "{made}");
    }
    Ok(())
}

#[test]
fn nobodys_database_of_another_key_is_deleted() -> Done {
    let root = scratch("nobodys")?;
    let there = root.join("data");
    fs::create_dir(&there)?;
    let store = open(&there, &[8])?;
    pepper(&store)?;
    drop(store);
    // as long as its key is held it stays
    assert_eq!(swap(&data(&root), &keys(&[7, 8])?)?, Swapped::AsItWas);
    assert!(there.join(DATABASE).exists());
    assert_eq!(swap(&data(&root), &keys(&[7])?)?, Swapped::AsItWas);
    assert_eq!(listing(&there)?, Vec::<String>::new());
    // and someone's stays whatever the key
    let root = scratch("someones")?;
    someones(&root.join("data"), "own", 8)?;
    assert_eq!(swap(&data(&root), &keys(&[7])?)?, Swapped::AsItWas);
    assert_eq!(whose(&root.join("data")).as_deref(), Some("own"));
    Ok(())
}

/// What it replaced may be the better one, so both stay and the start stops
#[test]
fn a_restored_database_that_is_not_sound_keeps_both() -> Done {
    let root = scratch("not_sound")?;
    waiting(&root)?;
    swap(&data(&root), &keys(&[7])?)?;
    let store = open(&root.join("data"), &[7])?;
    let mut mended = mend_indexes(&store)?;
    mended.sound = false;
    assert_eq!(opened(&store, &mended), Err(StoreError::Damaged));
    assert_eq!(listing(&root)?, ["data", "data.replaced"]);
    assert!(root.join("data/ready.json").exists());
    drop(store);
    // with nothing set aside there is nothing to choose
    fs::remove_dir_all(root.join("data.replaced"))?;
    let store = open(&root.join("data"), &[7])?;
    opened(&store, &mended)?;
    assert!(!root.join("data/ready.json").exists());
    Ok(())
}

#[test]
fn no_folder_is_moved_under_an_open_store() -> Done {
    let root = scratch("open")?;
    waiting(&root)?;
    let folder = data(&root);
    let running = || StoreError::from(Refusal::Running);
    let store = open(&root.join("data"), &[7])?;
    assert_eq!(swap(&folder, &keys(&[7])?), Err(running()));
    assert_eq!(put_back(&folder), Err(running()));
    assert_eq!(restoring(&folder).err(), Some(running()));
    drop(store);
    let store = open(&root.join("data.restoring"), &[7])?;
    assert_eq!(swap(&folder, &keys(&[7])?), Err(running()));
    drop(store);
    assert_eq!(whose(&root.join("data")).as_deref(), Some("own"));
    // two starts at once: one has the names, and the other waits for it
    let held = keys(&[7])?;
    let two: Vec<_> = std::thread::scope(|scope| {
        let both = [0, 1].map(|_| scope.spawn(|| swap(&folder, &held)));
        both.into_iter().map(|one| one.join()).collect()
    });
    let mut done: Vec<Swapped> = Vec::new();
    for one in two {
        done.push(one.map_err(|_| "a panic")??);
    }
    done.sort_by_key(|one| *one == Swapped::Restored);
    assert_eq!(done, [Swapped::AsItWas, Swapped::Restored]);
    assert_eq!(whose(&root.join("data.replaced")).as_deref(), Some("own"));
    Ok(())
}

/// A link by one of the names isn't the app's: it is followed nowhere, and nothing behind it changes
#[test]
fn a_link_is_no_folder_of_the_apps() -> Done {
    let elsewhere = scratch("link_elsewhere")?;
    someones(&elsewhere, "another", 7)?;
    fs::write(elsewhere.join("ready.json"), "{}")?;
    for name in ["data", "data.restoring", "data.replaced"] {
        let root = scratch("link")?;
        if name != "data" {
            someones(&root.join("data"), "own", 7)?;
        }
        symlink(&elsewhere, root.join(name))?;
        assert!(swap(&data(&root), &keys(&[7])?).is_err(), "{name}");
        assert!(root.join(name).is_symlink(), "{name}");
        assert_eq!(whose(&elsewhere).as_deref(), Some("another"), "{name}");
    }
    let root = scratch("link")?;
    someones(&root.join("data"), "own", 7)?;
    symlink(&elsewhere, root.join("data.discarded"))?;
    assert_eq!(swap(&data(&root), &keys(&[7])?)?, Swapped::AsItWas);
    assert_eq!(listing(&root)?, ["data"]);
    assert_eq!(whose(&elsewhere).as_deref(), Some("another"));
    Ok(())
}

/// Something else that takes the name meanwhile stays, and the restore with it
#[test]
fn a_folder_goes_over_nothing() -> Done {
    let root = scratch("meanwhile")?;
    waiting(&root)?;
    let there = root.join("data");
    HOOK.set(Some(Box::new(move |step| {
        if step == "set_aside" {
            assert!(fs::create_dir(&there).is_ok());
        }
    })));
    let done = swap(&data(&root), &keys(&[7])?);
    HOOK.set(None);
    assert_eq!(done, Err(StoreError::Io(ErrorKind::AlreadyExists)));
    // the next start goes on
    assert_eq!(start(&root, &[7])?, Swapped::Restored);
    assert_eq!(whose(&root.join("data")).as_deref(), Some("restored"));
    assert_eq!(listing(&root)?, ["data"]);
    Ok(())
}

/// What can't be deleted never keeps a start from going on
#[test]
fn a_folder_that_can_not_be_deleted_is_left_aside() -> Done {
    let root = scratch("stays")?;
    waiting(&root)?;
    let stuck = root.join("data.discarded/stuck");
    fs::create_dir_all(&stuck)?;
    fs::write(stuck.join("x"), "x")?;
    fs::set_permissions(&stuck, fs::Permissions::from_mode(0o500))?;
    // for root nothing is stuck
    let done = start(&root, &[7]);
    let left = listing(&root);
    fs::set_permissions(&stuck, fs::Permissions::from_mode(0o700)).or_else(|error| match error
        .kind()
    {
        ErrorKind::NotFound => Ok(()),
        _ => Err(error),
    })?;
    assert_eq!(done?, Swapped::Restored);
    let left: Vec<String> = left?
        .into_iter()
        .filter(|one| one != "data.discarded")
        .collect();
    assert_eq!(left, ["data"]);
    assert_eq!(whose(&root.join("data")).as_deref(), Some("restored"));
    Ok(())
}

#[test]
fn a_new_folder_to_unpack_into_is_empty_and_private() -> Done {
    let root = scratch("unpack")?;
    someones(&root.join("data.restoring"), "half", 7)?;
    let folder = restoring(&data(&root))?;
    assert_eq!(folder.data(), root.join("data.restoring"));
    assert_eq!(listing(folder.data())?, Vec::<String>::new());
    assert_eq!(mode(folder.data())?, 0o700);
    assert_eq!(listing(&root)?, ["data.restoring"]);
    let none = make_ready(&data(&scratch("unpack_none")?), &keys(&[7])?, MINUTE);
    assert_eq!(none, Err(StoreError::Io(ErrorKind::NotFound).into()));
    Ok(())
}

/// Another restore takes the name while one is checked: what was never looked at gets no mark
#[test]
fn a_restore_that_took_the_place_of_another_is_not_ready() -> Done {
    let root = scratch("another")?;
    made("ready", &root)?;
    let there = root.clone();
    HOOK.set(Some(Box::new(move |step| {
        if step == "looked" {
            let done = (|| -> Done {
                restoring(&data(&there))?;
                someones(&there.join("data.restoring"), "another", 7)
            })();
            assert!(done.is_ok(), "{done:?}");
        }
    })));
    let done = make_ready(&data(&root), &keys(&[7])?, MINUTE);
    HOOK.set(None);
    let refused = Refusal::RestoreUnderWay.into();
    assert_eq!(done, Err(Unsound::Store(refused)));
    let restoring = root.join("data.restoring");
    assert_eq!(whose(&restoring).as_deref(), Some("another"));
    assert!(!restoring.join("ready.json").exists());
    // the other is looked at in its own turn
    make_ready(&data(&root), &keys(&[7])?, MINUTE)?;
    Ok(())
}

/// The mark says that this folder was looked at now, so one that was there before goes first
#[test]
fn a_mark_from_before_is_not_kept() -> Done {
    let root = scratch("mark_before")?;
    waiting(&root)?;
    let restoring = root.join("data.restoring");
    Connection::open(restoring.join(DATABASE))?
        .execute_batch("CREATE TRIGGER more AFTER INSERT ON meta BEGIN SELECT 1; END")?;
    let done = make_ready(&data(&root), &keys(&[7])?, MINUTE);
    assert_eq!(done, Err(Unsound::Foreign));
    assert!(!restoring.join("ready.json").exists());
    assert_eq!(swap(&data(&root), &keys(&[7])?)?, Swapped::AsItWas);
    assert_eq!(whose(&root.join("data")).as_deref(), Some("own"));
    Ok(())
}

/// Asked before a new key is made, so without one: yes wherever it can't be told
#[test]
fn whether_there_are_records_is_told_without_a_key() -> Done {
    let root = scratch("records")?;
    let folder = data(&root);
    assert!(!holds_records(&folder));
    fs::create_dir(root.join("data"))?;
    assert!(!holds_records(&folder));
    let store = open(&root.join("data"), &[7])?;
    // this process has it open, and looking would let go of its locks
    assert!(holds_records(&folder));
    drop(store);
    let before = listing(&root.join("data"))?;
    assert!(!holds_records(&folder));
    assert_eq!(listing(&root.join("data"))?, before);
    someones(&root.join("data"), "own", 7)?;
    assert!(holds_records(&folder));
    fs::rename(root.join("data"), root.join("data.replaced"))?;
    assert!(holds_records(&folder));
    fs::remove_dir_all(root.join("data.replaced"))?;
    fs::create_dir(root.join("data"))?;
    fs::write(root.join("data").join(DATABASE), "not a database")?;
    assert!(holds_records(&folder));
    // no folder that it could be in
    assert!(holds_records(&data(&root.join("none"))));
    Ok(())
}

/// A phone's data that was in `/was`, with a document's path there
fn from_elsewhere(root: &Path) -> Done {
    someones(&root.join("data"), "own", 7)?;
    let db = Connection::open(root.join("data").join(DATABASE))?;
    db.execute(
        "INSERT INTO documents(id, profile_id, path, ext) VALUES('one', 1, ?1, 'pdf')",
        [seal_field(&key(7), "/was/profiles/1/one.pdf")?],
    )?;
    db.execute_batch("INSERT INTO meta(k, v) VALUES('phone_folder', '[\"/was\"]')")?;
    Ok(())
}

/// The document's path, and the note of where the folder was
fn path_and_note(root: &Path) -> Made<(String, String)> {
    let db = Connection::open(root.join("data").join(DATABASE))?;
    let path: String = db.query_row("SELECT path FROM documents", [], |row| row.get(0))?;
    let sql = "SELECT v FROM meta WHERE k = 'phone_folder'";
    let note = db.query_row(sql, [], |row| row.get(0))?;
    Ok((open_field(&keys(&[7])?, &path)?, note))
}

/// The process ended with the note saved and the paths not, and the folder moved again before the next start: the note
/// names each place the paths may be in, so they follow to the last
#[test]
fn a_stop_between_the_note_and_the_paths_loses_neither() -> Done {
    let follow = |root: &Path| -> Made<u64> {
        let store = open(&root.join("data"), &[7])?;
        Ok(moved(&store, &Mended::default())?)
    };
    if let Some(root) = std::env::var_os(HERE).map(PathBuf::from) {
        follow(&root)?;
        return Ok(());
    }
    let root = scratch("between")?;
    from_elsewhere(&root)?;
    let status = own_binary(&[])?
        .args([
            "phone::swap::tests::a_stop_between_the_note_and_the_paths_loses_neither",
            "--exact",
        ])
        .env(HERE, &root)
        .env(STOP_AT, "folder_noted")
        .status()?;
    assert_eq!(status.code(), Some(STOPPED));
    let here = root.join("data").to_string_lossy().into_owned();
    let was = "/was/profiles/1/one.pdf".to_owned();
    let both = format!("[\"/was\", \"{here}\"]");
    assert_eq!(path_and_note(&root)?, (was, both));

    let last = scratch("between_last")?;
    fs::rename(root.join("data"), last.join("data"))?;
    let there = last.join("data").to_string_lossy().into_owned();
    let path = format!("{there}/profiles/1/one.pdf");
    let all = format!("[\"/was\", \"{here}\", \"{there}\"]");
    for changed in [1, 0] {
        assert_eq!(follow(&last)?, changed);
        assert_eq!(path_and_note(&last)?, (path.clone(), all.clone()));
    }
    Ok(())
}

/// Only what damage does to the note is passed over: with any other error no path is changed
#[test]
fn a_note_that_has_to_wait_is_an_error() -> Done {
    let root = scratch("note_waits")?;
    from_elsewhere(&root)?;
    let there = root.join("data");
    let passed = enter(&there, &keys(&[7])?).map_err(StoreError::from)?;
    let options = Options {
        wait: Duration::from_millis(50),
        ..Options::phone(0, Version::FIRST)
    };
    let store = Store::open(passed, keys(&[7])?, options)?;
    let other = Rc::new(Connection::open(there.join(DATABASE))?);
    other.execute_batch("BEGIN IMMEDIATE")?;
    let locks = Rc::clone(&other);
    HOOK.set(Some(Box::new(move |step| {
        // the paths could be saved again, were they come to
        if step == "folder_noted" {
            assert_eq!(locks.execute_batch("ROLLBACK"), Ok(()));
        }
    })));
    let done = moved(&store, &Mended::default());
    HOOK.set(None);
    assert_eq!(done, Err(StoreError::Busy));
    drop(other);
    drop(store);
    let as_it_was = (
        "/was/profiles/1/one.pdf".to_owned(),
        "[\"/was\"]".to_owned(),
    );
    assert_eq!(path_and_note(&root)?, as_it_was);
    Ok(())
}

/// Each case, and what it ends as
const CASES: [(&str, &str, &str); 7] = [
    ("restore", "own", "restored"),
    ("again", "earlier", "restored"),
    ("give_way", "restored", "own"),
    ("ask_back", "restored", "own"),
    ("half", "own", "own"),
    ("nobodys", "", ""),
    ("ready", "own", "restored"),
];

fn made(case: &str, root: &Path) -> Done {
    match case {
        "restore" => waiting(root)?,
        "again" => {
            waiting(root)?;
            swap(&data(root), &keys(&[7])?)?;
            fs::write(root.join("data/profiles/1/whose"), "earlier")?;
            someones(&root.join("data.restoring"), "restored", 7)?;
            make_ready(&data(root), &keys(&[7])?, MINUTE)?;
        }
        "give_way" | "ask_back" => {
            waiting(root)?;
            swap(&data(root), &keys(&[7])?)?;
        }
        "half" | "ready" => {
            someones(&root.join("data"), "own", 7)?;
            someones(&root.join("data.restoring"), "restored", 7)?;
        }
        _ => {
            fs::create_dir(root.join("data"))?;
            pepper(&open(&root.join("data"), &[8])?)?;
        }
    }
    Ok(())
}

fn ran(case: &str, root: &Path) -> Done {
    match case {
        "give_way" => {
            swap(&data(root), &keys(&[8])?)?;
        }
        "ask_back" => {
            put_back(&data(root))?;
        }
        "half" | "nobodys" => {
            swap(&data(root), &keys(&[7])?)?;
        }
        "ready" => {
            make_ready(&data(root), &keys(&[7])?, MINUTE)?;
            start(root, &[7])?;
        }
        _ => {
            start(root, &[7])?;
        }
    }
    Ok(())
}

/// The process ended at each step that each case comes to
#[test]
fn a_stop_at_any_step_leaves_the_old_folder_or_the_new() -> Done {
    if let Some(root) = std::env::var_os(HERE).map(PathBuf::from) {
        return ran(&std::env::var(WHAT)?, &root);
    }
    let mut all = BTreeSet::new();
    for (case, before, after) in CASES {
        let steps = Rc::new(RefCell::new(BTreeSet::new()));
        let root = scratch(&format!("steps_{case}"))?;
        made(case, &root)?;
        let seen = Rc::clone(&steps);
        HOOK.set(Some(Box::new(move |step| {
            seen.borrow_mut().insert(step.to_owned());
        })));
        let done = ran(case, &root);
        HOOK.set(None);
        done?;
        let end = whose(&root.join("data")).unwrap_or_default();
        assert_eq!(end, after, "{case}");
        for step in steps.take() {
            let root = scratch(&format!("stop_{case}"))?;
            made(case, &root)?;
            let status = own_binary(&[])?
                .args([
                    "phone::swap::tests::a_stop_at_any_step_leaves_the_old_folder_or_the_new",
                    "--exact",
                ])
                .env(HERE, &root)
                .env(WHAT, case)
                .env(STOP_AT, &step)
                .status()?;
            assert_eq!(status.code(), Some(STOPPED), "{case} at {step}");
            // each is whole under the name it has: what is deleted goes from there first
            for name in ["data", "data.restoring", "data.replaced"] {
                let folder = root.join(name);
                assert!(
                    case == "nobodys" || !folder.exists() || whose(&folder).is_some(),
                    "{case} at {step}: {name} is in part"
                );
            }
            if step.ends_with("_discarded") && case != "nobodys" {
                let aside = whose(&root.join("data.discarded"));
                assert!(aside.is_some(), "{case} at {step}");
            }
            // the one or the other by the data folder's name, or for a moment none, with the old one whole beside it
            let there = whose(&root.join("data"));
            if let Some(there) = &there {
                assert!(
                    [before, after].contains(&there.as_str()),
                    "{case} at {step}: {there}"
                );
            } else if !before.is_empty() {
                let beside = whose(&root.join("data.replaced"));
                assert_eq!(beside.as_deref(), Some("own"), "{case} at {step}");
            }
            // and the next start goes on to an end, with nothing left beside it
            let of: &[u8] = if case == "give_way" { &[8] } else { &[7] };
            swap(&data(&root), &keys(of)?)?;
            let own = whose(&root.join("data")).unwrap_or_default();
            assert!(
                [before, after, "own"].contains(&own.as_str()),
                "{case} at {step}: {own}"
            );
            if case != "give_way" {
                start(&root, of)?;
                assert_eq!(listing(&root)?, ["data"], "{case} at {step}");
                assert_eq!(whose(&root.join("data")).unwrap_or_default(), own);
            }
            all.insert(step);
        }
    }
    for step in [
        "set_aside",
        "in_place",
        "put_back",
        "restore_discarded",
        "restoring_discarded",
        "earlier_discarded",
        "nobodys_discarded",
        "replaced_discarded",
        "mark_gone",
        "on_disk",
        "ready",
        "cleared",
        "removing",
        "looked",
    ] {
        assert!(all.contains(step), "{step} is never come to");
    }
    Ok(())
}

/// A disk with no room: said as that, and what was unpacked has no mark, so no start takes it
#[test]
fn a_full_disk_leaves_a_restore_that_is_not_whole() -> Done {
    if let Some(root) = std::env::var_os(HERE).map(PathBuf::from) {
        let failed = make_ready(&data(&root), &keys(&[7])?, MINUTE);
        // the kind this way of having no room has; a disk's own is the next
        assert_eq!(failed, Err(StoreError::Io(ErrorKind::FileTooLarge).into()));
        let full = Unsound::from(StoreError::Io(ErrorKind::StorageFull));
        assert!(full.is_full() && !Unsound::Damaged.is_full());
        return Ok(());
    }
    let root = scratch("full")?;
    made("ready", &root)?;
    // no file may hold a byte more; the signal that comes with it is ignored
    let script = "trap '' XFSZ; ulimit -f 0; exec \"$@\"";
    // what the child says goes to pipes: a file of the run's own output is one it couldn't write to
    let ran = own_binary(&["sh", "-c", script, "sh"])?
        .args([
            "phone::swap::tests::a_full_disk_leaves_a_restore_that_is_not_whole",
            "--exact",
        ])
        .env(HERE, &root)
        .output()?;
    assert!(
        ran.status.success(),
        "{}",
        String::from_utf8_lossy(&ran.stdout)
    );
    // the empty log is SQLite's, of a database that was looked at
    let there = listing(&root.join("data.restoring"))?;
    assert_eq!(there, ["app.lock", "profiles", DATABASE, "sanguity.db-wal"]);
    let log = fs::metadata(root.join("data.restoring/sanguity.db-wal"))?;
    assert_eq!(log.len(), 0);
    assert!(!restored_waiting(&data(&root))?);
    Ok(())
}

/// Nothing that is said of a folder names it
#[test]
fn an_error_says_no_path() -> Done {
    let root = scratch("says")?;
    let error = Folder::new(PathBuf::from("/"));
    let mut said = vec![format!("{:?}", swap(&error, &keys(&[7])?))];
    fs::write(root.join("data"), "x")?;
    let failed = swap(&data(&root), &keys(&[7])?);
    assert_eq!(failed, Err(StoreError::Io(ErrorKind::NotADirectory)));
    said.push(format!("{failed:?}"));
    for text in said {
        assert!(!text.contains('/'), "{text}");
    }
    Ok(())
}
