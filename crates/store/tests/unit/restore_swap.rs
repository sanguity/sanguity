//! A backup put over a folder that has data of today's: stopped, failing or beside a command at each of its steps

use std::collections::{BTreeMap, BTreeSet};
use std::fs;
use std::io::{BufRead, BufReader, Read, Write as _};
use std::os::unix::fs::{MetadataExt, PermissionsExt};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::time::Duration;

use flate2::read::MultiGzDecoder;
use pycompat::json::{self, Value};
use rusqlite::Connection;
use vault::key::Keyring;

use super::{APART, Facts, How, Prepared, Restored, dumped, prepare};
use crate::again::own_binary;
use crate::backup::Now;
use crate::backup::read::{Limits, verify};
use crate::error::{Refusal, StoreError};
use crate::files::Folder;
use crate::gate;
use crate::lock::{self, Lock};
use crate::open::{self, Options, Store};
use crate::restore::journal::{CROSSES, Unfinished, put_back, tidy_locked, unfinished};
use crate::restore::kit::{
    ASIDE, Done, Made, NOTE, Tree, at, but_a_restores, copied, empty, recorded, steps,
    stopped_at_each, to_be_stopped, tree, unpacked,
};
use crate::restore::{RestoreError, STEPS};
use crate::schema::Version;
use crate::tx::Write;

const NAME: &str = "sanguity-backup-20261115-120000.tar.gz";
const WATCH: &str = "watch-restored-20261115-120000";
const NOW: Now = Now {
    at: 1_794_744_000,
    offset: 0,
};
/// What today's data of these tests has, in the order it is moved in
const TODAYS: [&str; 5] = [
    "sanguity.db",
    "sanguity.db-wal",
    "sanguity.db-shm",
    "profiles",
    "build",
];

/// A folder with `data` as the recorded restores began with, its key, and the backup they put over it
fn today(test: &str) -> Made<PathBuf> {
    let root = empty(test)?;
    unpacked(&root, "restores/folder.tar.gz")?;
    fs::copy(recorded("key"), root.join("key"))?;
    fs::copy(
        recorded(&format!("restores/backup/{NAME}")),
        root.join(NAME),
    )?;
    Ok(root)
}

/// [`today`], with rows that wait in a `-wal`, as an app that was killed leaves
fn killed(test: &str) -> Made<PathBuf> {
    let root = today(test)?;
    let db = Connection::open(root.join("data/sanguity.db"))?;
    db.set_db_config(
        rusqlite::config::DbConfig::SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE,
        true,
    )?;
    db.execute_batch(
        "PRAGMA journal_mode=WAL; INSERT INTO meta(k, v) VALUES('made-up', 'waiting')",
    )?;
    drop(db);
    let data = root.join("data");
    assert!(fs::metadata(data.join("sanguity.db-wal"))?.len() > 0);
    assert!(data.join("sanguity.db-shm").exists());
    Ok(root)
}

/// The folders a setup makes, and no database yet
fn set_up(test: &str) -> Made<PathBuf> {
    let root = no_data(test)?;
    for name in ["profiles", "build"] {
        fs::create_dir(root.join("data").join(name))?;
    }
    Ok(root)
}

/// Nothing of today's at all
fn no_data(test: &str) -> Made<PathBuf> {
    let root = today(test)?;
    fs::remove_dir_all(root.join("data"))?;
    fs::create_dir(root.join("data"))?;
    Ok(root)
}

fn keys(root: &Path) -> Made<Keyring> {
    Ok(Keyring::parse(&fs::read(root.join("key"))?)?)
}

fn locked(root: &Path) -> Result<Lock, StoreError> {
    lock::take(&root.join("data")).map_err(StoreError::from)
}

/// The line a caller writes as a restore ends
fn line(write: &Write<'_>, facts: &Facts) -> Result<(), StoreError> {
    let detail = format!("{{\"name\": \"{}\"}}", facts.backup.as_str());
    write.db()?.execute(
        "INSERT INTO activity(at, actor, action, detail) VALUES(?1, 'command line', 'backup.restore', ?2)",
        (NOW.at, detail),
    )?;
    Ok(())
}

/// The backup under `root` made ready, and `then` done with it
fn made<T>(
    root: &Path,
    then: impl FnOnce(Prepared<'_>) -> Result<T, RestoreError>,
) -> Made<Result<T, RestoreError>> {
    let (lock, ring) = (locked(root)?, keys(root)?);
    let backup = verify(&root.join(NAME), &ring, &Limits::server())?;
    let folder = Folder::new(root.join("data"));
    Ok(prepare(&lock, &folder, None, backup, How::KeepAccess, NOW).and_then(then))
}

fn over(root: &Path) -> Made<Result<Restored, RestoreError>> {
    made(root, |ready| ready.told().swap()?.finish(line))
}

/// The backup's files, by their names in the data folder
fn backups(root: &Path) -> Made<BTreeMap<String, Vec<u8>>> {
    let mut found = BTreeMap::new();
    let file = fs::File::open(root.join(NAME))?;
    for entry in tar::Archive::new(MultiGzDecoder::new(file)).entries()? {
        let mut entry = entry?;
        let name = String::from_utf8(entry.path_bytes().into_owned())?;
        let mut bytes = Vec::new();
        entry.read_to_end(&mut bytes)?;
        found.insert(name, bytes);
    }
    Ok(found)
}

/// Holds the folder under `root` to a restore that is over: the backup's files and rows, everybody signed out, and
/// today's data whole in the folder beside
fn whole(root: &Path, today: &Tree) -> Done {
    let data = root.join("data");
    assert!(!data.join(NOTE).exists());
    let mut wanted = BTreeSet::new();
    for (name, bytes) in backups(root)? {
        if name.starts_with("profiles/") || name.starts_with("build/") {
            assert!(fs::read(data.join(&name))? == bytes, "{name}");
            wanted.insert(name);
        }
    }
    let here = tree(&data)?;
    for (name, holds) in &here {
        let ours = name.starts_with("profiles/") || name.starts_with("build/");
        assert!(!ours || holds.ends_with("folder") || wanted.contains(name));
    }
    let moved: Tree = tree(&data.join(ASIDE))
        .unwrap_or_default()
        .into_iter()
        .filter(|(name, _)| !name.starts_with('.'))
        .collect();
    let of_todays = |name: &&String| {
        let top = name.split('/').next().unwrap_or_default();
        TODAYS.contains(&top)
    };
    let had = today.contains_key("sanguity.db");
    let was: Tree = today
        .iter()
        .filter(|(name, _)| of_todays(name))
        .map(|(name, holds)| (name.clone(), holds.clone()))
        .collect();
    if had {
        assert_eq!(moved, was);
    } else {
        // folders without a file, of which a stop just before the end leaves some there
        assert!(
            moved
                .iter()
                .all(|(name, holds)| was.get(name) == Some(holds))
        );
        assert!(was.values().all(|holds| holds.ends_with("folder")));
    }
    // what a restore doesn't replace is as it was
    for (name, holds) in today.iter().filter(|(name, _)| !of_todays(name)) {
        assert_eq!(here.get(name), Some(holds), "{name}");
    }

    let ring = keys(root)?;
    let passed = gate::enter(&data, Some(&ring)).map_err(StoreError::from)?;
    let store = Store::open(passed, ring, Options::server(NOW.at, Version::FIRST))?;
    store.read(|read| -> Result<(), StoreError> {
        let count = |sql: &str| -> Result<i64, StoreError> {
            Ok(read.db.query_row(sql, [], |row| row.get(0))?)
        };
        for none in [
            "SELECT COUNT(*) FROM sessions",
            "SELECT COUNT(*) FROM connect_pending",
            "SELECT COUNT(*) FROM meta WHERE k = 'made-up'",
        ] {
            assert_eq!(count(none)?, 0, "{none}");
        }
        // off-site copies know this install by what today's database had, and by nothing where there was none
        if !today.contains_key("sanguity.db") {
            let marks = "SELECT COUNT(*) FROM meta WHERE k IN ('offsite.uid', 'offsite.recovery')";
            assert_eq!(count(marks)?, 0);
        }
        assert_eq!(count("SELECT COUNT(*) FROM documents")?, 4);
        assert_eq!(
            count("SELECT COUNT(*) FROM activity WHERE action = 'backup.restore'")?,
            1
        );
        Ok(())
    })?;
    Ok(())
}

/// Puts back what a stop or a failure left, and holds the folder to what it was
fn put_back_from(root: &Path, today: &Tree) -> Done {
    let data = root.join("data");
    if gate::note(&data) != Err(Refusal::RestoreUnderWay) {
        return Err("no restore is under way".into());
    }
    let lock = locked(root)?;
    assert!(put_back(&lock, &Folder::new(&data))?.was);
    let mut now = tree(&data)?;
    if !today.contains_key("sanguity.db") {
        // put on a new machine just before the note says all is done: it stays, as in 0.4.2
        now.remove("server-settings.json");
    }
    assert_eq!(&now, today);
    assert_eq!(gate::note(&data), Ok(false));
    Ok(())
}

/// The folders, by what a restore meets in each, and whether its moves then cross to another file system
fn folders(test: &str) -> Made<[(PathBuf, bool); 4]> {
    Ok([
        (killed(&format!("{test}_over"))?, false),
        (killed(&format!("{test}_crosses"))?, true),
        (no_data(&format!("{test}_new"))?, false),
        (set_up(&format!("{test}_set_up"))?, false),
    ])
}

#[test]
fn stopped_at_every_step_then_put_back() -> Done {
    if let Some(root) = to_be_stopped()? {
        CROSSES.set(root.join("crosses").exists());
        let _done = over(&root)??;
        return Ok(());
    }
    let mut seen = BTreeSet::new();
    for (root, crosses) in folders("stopped")? {
        if crosses {
            fs::write(root.join("crosses"), b"")?;
        }
        let today = tree(&root.join("data"))?;
        CROSSES.set(crosses);
        // what comes after the note is gone may have the name of a step before it
        let mut ended = false;
        let steps = stopped_at_each(
            "restore::swap::tests::stopped_at_every_step_then_put_back",
            &root,
            over,
            |root, step| {
                let data = root.join("data");
                let folder = Folder::new(&data);
                let note = fs::read_to_string(data.join(NOTE)).unwrap_or_default();
                ended |= step == "restore_over";
                let (begun, done) = (!note.is_empty(), note.contains("\"done\": true"));
                // the steps of the store's own files are met on either side of the note
                let before = step.starts_with("prepare_") || step == "restore_begun";
                assert!(!before || !begun);
                if !begun && !ended {
                    assert!(before || !step.starts_with("restore_"));
                    // nothing of today's was touched, and nothing is to be put back
                    assert!(matches!(unfinished(&folder), Unfinished::None));
                    assert_eq!(but_a_restores(tree(&data)?), today);
                    // the next start clears what was made, with the receiver's data that no restore gives it
                    let left = data.join(WATCH);
                    assert!(!left.join("restore.json").exists());
                    let _done = tidy_locked(&locked(root)?, &folder, None)?;
                    assert!(!left.exists() && !data.join(ASIDE).join(".restoring.db").exists());
                    let mut now = tree(&data)?;
                    // nothing in it says whose it is, and it holds nothing
                    if ["made", "prepare_aside"].contains(&step) {
                        now.remove(ASIDE);
                    }
                    assert_eq!(now, today, "{step}");
                } else if done || ended {
                    let _done = tidy_locked(&locked(root)?, &folder, None)?;
                    whole(root, &today)?;
                } else {
                    put_back_from(root, &today)?;
                }
                Ok(())
            },
        );
        CROSSES.set(false);
        seen.extend(steps?);
    }
    let steps = STEPS.iter().filter(|step| !step.starts_with("back_"));
    for step in steps {
        assert!(seen.contains(*step), "{step}");
    }
    Ok(())
}

#[test]
fn every_step_of_the_code_is_in_the_list() -> Done {
    let mut named = BTreeSet::new();
    let src = Path::new(env!("CARGO_MANIFEST_DIR")).join("src/restore");
    for file in fs::read_dir(src)? {
        let text = fs::read_to_string(file?.path())?;
        for call in text.split("reached(").skip(1) {
            let step = call.split('"').nth(1).ok_or("a step that is no text")?;
            assert!(named.insert(step.to_owned()), "twice: {step}");
        }
    }
    assert_eq!(named, STEPS.iter().map(|step| (*step).to_owned()).collect());
    Ok(())
}

#[test]
fn all_is_on_the_disk_before_a_note_says_so_or_goes() -> Done {
    let root = today("on_disk")?;
    let note = root.join("data").join(NOTE);
    let said = std::rc::Rc::new(std::cell::RefCell::new(Vec::new()));
    let told = std::rc::Rc::clone(&said);
    crate::files::HOOK.set(Some(Box::new(move |step| {
        if ["restore_served", "on_disk", "restore_done", "restore_over"].contains(&step) {
            let text = fs::read_to_string(&note).ok();
            let done = text.map(|text| text.contains("\"done\": true"));
            told.borrow_mut().push((step.to_owned(), done));
        }
    })));
    let got = over(&root);
    crate::files::HOOK.set(None);
    let _done = got??;
    let wanted = [
        ("restore_served", Some(false)),
        ("on_disk", Some(false)),
        ("restore_done", Some(true)),
        ("on_disk", Some(true)),
        ("restore_over", None),
    ];
    assert_eq!(
        said.take(),
        wanted.map(|(step, done)| (step.to_owned(), done))
    );
    Ok(())
}

#[test]
fn what_cant_be_tidied_once_all_is_in_place_is_said() -> Done {
    // the note, and then the folder aside, which has nothing in it on a new machine
    for (step, left) in [
        ("restore_done", vec![NOTE, ASIDE]),
        ("restore_over", vec![ASIDE]),
    ] {
        let root = no_data(&format!("untidy_{step}"))?;
        let data = root.join("data");
        let mode = fs::metadata(&data)?.permissions();
        let closed = data.clone();
        let shut = move || {
            Ok(fs::set_permissions(
                &closed,
                fs::Permissions::from_mode(0o500),
            )?)
        };
        let (got, done) = at(step, 0, shut, || over(&root));
        fs::set_permissions(&data, mode)?;
        assert!(done);
        assert_eq!(got??.untidy, left, "{step}");
        // it is over: a start tidies the note, and nothing goes back
        let folder = Folder::new(&data);
        assert!(!put_back(&locked(&root)?, &folder)?.was);
        whole(&root, &Tree::new())?;
    }
    Ok(())
}

#[test]
fn what_is_put_in_place_is_what_was_checked() -> Done {
    type Then = fn(&Path) -> std::io::Result<()>;
    let other_file: Then = |aside| {
        let ready = aside.join(".restoring.db");
        fs::copy(&ready, aside.join("other"))?;
        fs::rename(aside.join("other"), ready)
    };
    let other_folder: Then = |aside| {
        let moved = aside.with_extension("moved");
        fs::rename(aside, &moved)?;
        fs::create_dir(aside)?;
        fs::copy(moved.join(".restoring.db"), aside.join(".restoring.db")).map(drop)
    };
    // the folder it was made ready in is still the one held, and its name leads elsewhere
    let same_file: Then = |aside| {
        let moved = aside.with_extension("moved");
        fs::rename(aside, &moved)?;
        fs::create_dir(aside)?;
        fs::hard_link(moved.join(".restoring.db"), aside.join(".restoring.db"))
    };
    for (case, (step, then)) in [
        ("restore_begun", other_file),
        ("restore_begun", other_folder),
        ("restore_begun", same_file),
        ("restore_files", other_file),
    ]
    .into_iter()
    .enumerate()
    {
        let root = today(&format!("checked_{case}"))?;
        let data = root.join("data");
        let was = tree(&data)?;
        let aside = data.join(ASIDE);
        let ((got, steps), done) = {
            let moved = std::rc::Rc::new(std::cell::Cell::new(false));
            let (told, did) = (
                std::rc::Rc::clone(&moved),
                std::rc::Rc::new(std::cell::Cell::new(false)),
            );
            let doing = std::rc::Rc::clone(&did);
            crate::files::HOOK.set(Some(Box::new(move |now| {
                if now == step && !doing.replace(true) {
                    assert!(then(&aside).is_ok());
                }
                told.set(told.get() || now == "restore_moved");
            })));
            let got = over(&root);
            crate::files::HOOK.set(None);
            ((got?, moved.get()), did.get())
        };
        assert!(done && got.is_err(), "{case}");
        assert_eq!(steps, step == "restore_files", "{case}");
        let mut now = tree(&data)?;
        now.retain(|name, _| !name.starts_with("before-restore-"));
        assert_eq!(now, was, "{case}");
        assert_eq!(gate::note(&data), Ok(false), "{case}");
    }
    Ok(())
}

#[test]
fn a_folder_that_took_the_place_of_the_one_aside_is_not_put_back_from() -> Done {
    let root = today("aside_taken")?;
    let data = root.join("data");
    let was = tree(&data)?;
    let (aside, moved) = (data.join(ASIDE), root.join("moved"));
    let (from, to) = (aside.clone(), moved.clone());
    let take = move || {
        fs::rename(&from, &to)?;
        Ok(fs::create_dir(&from)?)
    };
    let (got, done) = at("restore_files", 0, take, || over(&root));
    assert!(done);
    assert!(matches!(got?, Err(RestoreError::NotPutBack(_))));
    let folder = Folder::new(&data);
    let again = put_back(&locked(&root)?, &folder);
    // by the other names there is what the restore wrote
    let gone = vec!["sanguity.db"];
    assert_eq!(again, Err(RestoreError::AsideGone(gone)));
    assert_eq!(gate::note(&data), Err(Refusal::RestoreUnderWay));
    // it is all there once the folder is back
    fs::remove_dir(&aside)?;
    fs::rename(&moved, &aside)?;
    assert!(put_back(&locked(&root)?, &folder)?.was);
    assert_eq!(tree(&data)?, was);
    Ok(())
}

#[test]
fn nothing_of_ours_is_open_on_a_database_in_its_place() -> Done {
    let root = today("handles")?;
    let database = root.join("data/sanguity.db");
    let look = move || -> Done {
        let inode = |of: fs::Metadata| (of.dev(), of.ino());
        let placed = inode(fs::metadata(&database)?);
        for open in fs::read_dir("/proc/self/fd")? {
            // one of another test's may be gone by now. The name it leads to may be the one it had
            if let Ok(held) = fs::metadata(open?.path()) {
                assert_ne!(inode(held), placed);
            }
        }
        Ok(())
    };
    let (got, looked) = at("restore_in_place", 0, look, || over(&root));
    let _done = got??;
    assert!(looked);
    Ok(())
}

#[test]
fn a_folder_on_a_file_system_of_its_own_is_refused() -> Done {
    let root = today("apart")?;
    let data = root.join("data");
    let was = tree(&data)?;
    APART.set(true);
    let got = over(&root);
    APART.set(false);
    assert_eq!(
        got?,
        Err(RestoreError::OwnFileSystem(vec!["build", "profiles"]))
    );
    assert_eq!(tree(&data)?, was);
    // before the backup is read
    let (got, read) = at(
        "prepare_aside",
        0,
        || Ok(()),
        || {
            APART.set(true);
            over(&root)
        },
    );
    APART.set(false);
    assert!(!read && got?.is_err());
    // mounted after it was made ready
    let mounted = || {
        APART.set(true);
        Ok(())
    };
    let (got, done) = at("prepare_ready", 0, mounted, || over(&root));
    APART.set(false);
    assert!(done);
    assert_eq!(
        got?,
        Err(RestoreError::OwnFileSystem(vec!["build", "profiles"]))
    );
    assert_eq!(tree(&data)?, was);
    Ok(())
}

#[test]
fn a_file_system_is_told_from_another() -> Done {
    let system = crate::files::Held::open(Path::new("/"))?;
    let (here, folder) = (system.found(".")?, system.found("proc")?);
    assert!(here.beside(&here) && folder.beside(&folder));
    assert!(!here.beside(&folder));
    Ok(())
}

#[test]
fn what_a_restore_that_was_over_left_the_receiver_goes_as_the_next_is_prepared() -> Done {
    let root = no_data("earlier_over")?;
    let data = root.join("data");
    let keys_folder = root.join("keys");
    fs::create_dir_all(keys_folder.join("restore.old"))?;
    fs::write(keys_folder.join("restore.old/restore.json"), b"earlier")?;
    let note = format!(
        "{{\"backup\": \"b\", \"aside\": \"{ASIDE}\", \"existed\": [], \"moved\": [], \
         \"watch\": null, \"done\": true}}"
    );
    fs::write(data.join(NOTE), note)?;
    let (lock, ring) = (locked(&root)?, keys(&root)?);
    let checked = verify(&root.join(NAME), &ring, &Limits::server())?;
    let how = How::KeepAccess;
    drop(prepare(
        &lock,
        &Folder::new(&data),
        Some(&keys_folder),
        checked,
        how,
        NOW,
    )?);
    assert!(!keys_folder.join("restore.old").exists() && !data.join(NOTE).exists());
    Ok(())
}

#[test]
fn an_earlier_stop_that_had_staged_is_put_back_with_the_receivers_folder() -> Done {
    let root = today("earlier_staged")?;
    let data = root.join("data");
    let keys_folder = root.join("keys");
    fs::create_dir_all(keys_folder.join("restore.old"))?;
    fs::create_dir_all(keys_folder.join("restore"))?;
    fs::write(keys_folder.join("restore.old/restore.json"), b"earlier")?;
    fs::write(keys_folder.join("restore/restore.json"), b"this one")?;
    fs::create_dir(data.join(ASIDE))?;
    fs::rename(data.join("build"), data.join(ASIDE).join("build"))?;
    let note = format!(
        "{{\"backup\": \"b\", \"aside\": \"{ASIDE}\", \"existed\": [\"sanguity.db\", \"build\"], \
         \"moved\": [\"build\"], \"watch\": null, \"staged\": true}}"
    );
    fs::write(data.join(NOTE), note)?;
    let (lock, ring) = (locked(&root)?, keys(&root)?);
    let folder = Folder::new(&data);
    let checked = || verify(&root.join(NAME), &ring, &Limits::server());
    let without = prepare(&lock, &folder, None, checked()?, How::KeepAccess, NOW);
    assert_eq!(without.err(), Some(RestoreError::Staged));
    let ready = prepare(
        &lock,
        &folder,
        Some(&keys_folder),
        checked()?,
        How::KeepAccess,
        NOW,
    )?;
    drop(ready);
    assert!(data.join("build/made-up.json").exists() && !data.join(NOTE).exists());
    assert_eq!(
        fs::read(keys_folder.join("restore/restore.json"))?,
        b"earlier"
    );
    assert!(!keys_folder.join("restore.old").exists());
    Ok(())
}

#[test]
fn a_restore_over_todays_data_is_whole() -> Done {
    for (root, crosses) in folders("over")? {
        let today = tree(&root.join("data"))?;
        CROSSES.set(crosses);
        let restored = over(&root);
        CROSSES.set(false);
        let restored = restored??;
        whole(&root, &today)?;
        // folders without a file are no reason to keep a folder aside
        let new = !today.contains_key("sanguity.db");
        assert_eq!(restored.aside.as_deref(), (!new).then_some(ASIDE));
        assert_eq!(root.join("data").join(ASIDE).exists(), !new);
        assert_eq!(restored.untidy, Vec::<String>::new());
        assert_eq!(restored.watch.as_deref(), Some(WATCH));
        assert_eq!(restored.server.is_some(), new);
        assert!(!restored.needs_resealing && !restored.hook_failed);
        let facts = restored.facts;
        assert_eq!((facts.sessions, facts.offsite_phrase), (2, new));
        assert_eq!(facts.kept, !new);
    }
    Ok(())
}

/// The notes of a recorded restore, each as 0.4.2 wrote it
fn recorded_notes(case: &str) -> Made<Vec<String>> {
    let options = json::Options {
        max_depth: 64,
        keep_decimals: false,
    };
    let text = fs::read_to_string(recorded("restores.json"))?;
    let mut at = json::read(&text, &options)?.value;
    for key in ["restores", case, "journal"] {
        let Value::Object(object) = at else {
            return Err("not an object".into());
        };
        at = object.get(key).cloned().ok_or("not there")?;
    }
    let Value::Array(notes) = at else {
        return Err("not a list".into());
    };
    let notes = notes.into_iter();
    Ok(notes
        .filter(|note| matches!(note, Value::Object(_)))
        .map(dumped)
        .collect())
}

#[test]
fn the_notes_are_0_4_2s_step_by_step() -> Done {
    for (root, case) in [
        (today("notes_over")?, "revoked"),
        (no_data("notes_new")?, "none"),
    ] {
        let note = root.join("data").join(NOTE);
        let notes = std::rc::Rc::new(std::cell::RefCell::new(Vec::<String>::new()));
        let told = std::rc::Rc::clone(&notes);
        crate::files::HOOK.set(Some(Box::new(move |_| {
            if let Ok(text) = fs::read_to_string(&note)
                && told.borrow().last() != Some(&text)
            {
                told.borrow_mut().push(text);
            }
        })));
        let restored = over(&root);
        crate::files::HOOK.set(None);
        let _done = restored??;
        // but for the `-wal` and `-shm` the database may get while it is waited for: ours says from the first that they
        // are today's, for 0.4.2 to leave alone what a command saved meanwhile
        let mut notes = notes.take();
        let files = ", \"sanguity.db-wal\", \"sanguity.db-shm\"";
        let listed = notes.iter().filter(|text| text.contains(files)).count();
        assert_eq!(listed, if case == "none" { 0 } else { 2 });
        let first = notes.first().is_some_and(|text| text.contains(files));
        assert_eq!(first, case != "none");
        notes
            .iter_mut()
            .for_each(|text| *text = text.replacen(files, "", 1));
        notes.dedup();
        assert_eq!(notes, recorded_notes(case)?, "{case}");
    }
    Ok(())
}

/// Set for the copy of this test binary whose files can be made not to grow
const NO_ROOM: &str = "STORE_RESTORE_NO_ROOM";

/// How large this process's files may get
fn largest(size: &str) -> Done {
    let status = Command::new("prlimit")
        .args(["--pid", &std::process::id().to_string()])
        .arg(format!("--fsize={size}:unlimited"))
        .status()?;
    status.success().then_some(()).ok_or("no prlimit".into())
}

#[test]
fn a_full_disk_at_each_step() -> Done {
    if std::env::var_os(NO_ROOM).is_none() {
        // the process is told of a file that can't grow, and not ended by it
        let script = "trap '' XFSZ; exec \"$0\" \"$@\"";
        let status = own_binary(&["sh", "-c", script])?
            .args(["--exact", "restore::swap::tests::a_full_disk_at_each_step"])
            .env(NO_ROOM, "1")
            .stdout(Stdio::null())
            .status()?;
        assert!(status.success());
        return Ok(());
    }
    for (from, crosses) in folders("full")? {
        let today = tree(&from.join("data"))?;
        let root = from.with_extension("run");
        let again = || -> Done {
            if root.exists() {
                fs::remove_dir_all(&root)?;
            }
            copied(&from, &root)
        };
        again()?;
        CROSSES.set(crosses);
        let (_, steps) = steps(|| over(&root));
        for step in STEPS.iter().filter(|step| steps.iter().any(|s| s == *step)) {
            again()?;
            let (got, full) = at(step, 0, || largest("0"), || over(&root));
            largest("unlimited")?;
            assert!(full, "{step}");
            let data = root.join("data");
            match got? {
                // all that was still to write was written
                Ok(_) => {
                    assert!(["restore_done", "restore_over"].contains(step), "{step}");
                    whole(&root, &today)?;
                }
                Err(RestoreError::NotPutBack(_) | RestoreError::NotFinished(_)) => {
                    put_back_from(&root, &today).map_err(|error| format!("{step}: {error}"))?;
                }
                Err(_) => {
                    assert_eq!(tree(&data)?, today, "{step}");
                    assert_eq!(gate::note(&data), Ok(false));
                }
            }
        }
        CROSSES.set(false);
        fs::remove_dir_all(&root)?;
    }
    Ok(())
}

/// A command beside the app, with the database of `data` open as `db`. It ends once it is told to
struct Beside(Child, BufReader<std::process::ChildStdout>);

impl Beside {
    fn start(data: &Path, code: &str) -> Made<Self> {
        let script = format!(
            "import os, sqlite3, sys, time\nos.chdir(sys.argv[1])\n\
             db = sqlite3.connect('sanguity.db', isolation_level=None)\n\
             def say(word):\n    print(word, flush=True)\n{code}\nsys.stdin.readline()\n"
        );
        let mut process = Command::new("python3")
            .args(["-I", "-c", &script])
            .arg(data)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .spawn()?;
        let said = BufReader::new(process.stdout.take().ok_or("no output")?);
        Ok(Self(process, said))
    }

    fn said(&mut self) -> Made<String> {
        let mut line = String::new();
        self.1.read_line(&mut line)?;
        Ok(line.trim_end_matches('\n').to_owned())
    }

    fn end(mut self) -> Done {
        let mut tell = self.0.stdin.take().ok_or("no input")?;
        tell.write_all(b"\n")?;
        drop(tell);
        assert!(self.0.wait()?.success());
        Ok(())
    }
}

impl Drop for Beside {
    fn drop(&mut self) {
        // a test that failed leaves nothing waiting. One that ended is no longer there to be stopped
        for ended in [self.0.kill(), self.0.wait().map(drop)] {
            if let Err(error) = ended {
                eprintln!("a command beside: {}", error.kind());
            }
        }
    }
}

/// What the database in the folder beside has of the command's
fn commands_row(root: &Path) -> Made<i64> {
    let db = Connection::open(root.join("data").join(ASIDE).join("sanguity.db"))?;
    let sql = "SELECT COUNT(*) FROM meta WHERE k = 'beside'";
    Ok(db.query_row(sql, [], |row| row.get(0))?)
}

#[test]
fn a_command_that_is_writing_is_waited_for() -> Done {
    let root = today("beside_writing")?;
    // its write began before the note was there, and ends a while after
    let mut beside = Beside::start(
        &root.join("data"),
        "here = os.stat('sanguity.db').st_ino\ndb.execute('BEGIN IMMEDIATE')\n\
         db.execute(\"INSERT INTO meta(k, v) VALUES('beside', '1')\")\nsay('writing')\n\
         while not os.path.exists('restore-under-way.json'):\n    time.sleep(0.01)\n\
         time.sleep(0.3)\nsay(os.stat('sanguity.db').st_ino == here)\ndb.execute('COMMIT')\nsay('saved')",
    )?;
    assert_eq!(beside.said()?, "writing");
    let _done = over(&root)??;
    // nothing of today's had moved
    assert_eq!(beside.said()?, "True");
    assert_eq!(beside.said()?, "saved");
    beside.end()?;
    assert_eq!(commands_row(&root)?, 1);
    Ok(())
}

#[test]
fn a_command_that_comes_with_the_note_keeps_its_rows() -> Done {
    let root = today("beside_opened")?;
    let data = root.join("data");
    let was = tree(&data)?;
    let held = std::rc::Rc::new(std::cell::RefCell::new(None));
    let (told, folder) = (std::rc::Rc::clone(&held), data.clone());
    let opened = move || -> Done {
        let mut beside = Beside::start(
            &folder,
            "db.execute('PRAGMA journal_mode=WAL')\n\
             db.execute(\"INSERT INTO meta(k, v) VALUES('beside', '1')\")\nsay('saved')",
        )?;
        assert_eq!(beside.said()?, "saved");
        *told.borrow_mut() = Some(beside);
        Ok(())
    };
    // from the first move on, the note has to say all that was here
    let noted = std::rc::Rc::new(std::cell::RefCell::new(String::new()));
    let (seen, note) = (std::rc::Rc::clone(&noted), data.join(NOTE));
    let mut opened = Some(opened);
    crate::files::HOOK.set(Some(Box::new(move |step| {
        if step == "restore_noted"
            && let Some(opened) = opened.take()
        {
            assert!(opened().is_ok());
        }
        if step == "restore_locked" {
            *seen.borrow_mut() = fs::read_to_string(&note).unwrap_or_default();
        }
    })));
    let got = over(&root);
    crate::files::HOOK.set(None);
    assert!(!was.contains_key("sanguity.db-wal"));
    let _done = got??;
    assert!(noted.borrow().contains("sanguity.db-wal"));
    // the files it made since the note was first written went with the database, and its end leaves the new one alone
    let aside = data.join(ASIDE);
    assert!(aside.join("sanguity.db-wal").exists() && aside.join("sanguity.db-shm").exists());
    held.take().ok_or("no command")?.end()?;
    assert_eq!(commands_row(&root)?, 1);
    let ring = keys(&root)?;
    assert!(gate::enter(&data, Some(&ring)).is_ok());
    Ok(())
}

#[test]
fn a_command_that_opened_the_database_after_the_last_look_keeps_its_rows() -> Done {
    let root = today("beside_late")?;
    let data = root.join("data");
    let held = std::rc::Rc::new(std::cell::RefCell::new(None));
    let (told, folder) = (std::rc::Rc::clone(&held), data.clone());
    let opened = move || -> Done {
        let mut beside = Beside::start(
            &folder,
            "db.execute('PRAGMA journal_mode=WAL')\n\
             db.execute(\"INSERT INTO meta(k, v) VALUES('beside', '1')\")\nsay('saved')",
        )?;
        assert_eq!(beside.said()?, "saved");
        *told.borrow_mut() = Some(beside);
        Ok(())
    };
    let (got, done) = at("restore_locked", 0, opened, || over(&root));
    assert!(done);
    let _done = got??;
    let aside = data.join(ASIDE);
    assert!(aside.join("sanguity.db-wal").exists() && aside.join("sanguity.db-shm").exists());
    held.take().ok_or("no command")?.end()?;
    assert_eq!(commands_row(&root)?, 1);
    Ok(())
}

#[test]
fn a_stop_as_the_database_is_moved_leaves_a_commands_files() -> Done {
    // at either step the note has to say that they are today's, for whoever puts it back
    for step in ["restore_moved", "restore_move_noted"] {
        let root = today("beside_stop")?;
        let data = root.join("data");
        let was = tree(&data)?;
        let twin = root.with_extension("twin");
        if twin.exists() {
            fs::remove_dir_all(&twin)?;
        }
        let (from, to) = (root.clone(), twin.clone());
        let stop = move || {
            fs::write(from.join("data/sanguity.db-wal"), b"a command's")?;
            copied(&from, &to)
        };
        let (_, done) = at(step, 0, stop, || over(&root));
        assert!(done);
        let data = twin.join("data");
        assert!(put_back(&locked(&twin)?, &Folder::new(&data))?.was);
        assert_eq!(fs::read(data.join("sanguity.db-wal"))?, b"a command's");
        let mut now = tree(&data)?;
        now.remove("sanguity.db-wal");
        assert_eq!(now, was, "{step}");
    }
    Ok(())
}

/// A command that has made the database it opened, and asked nothing of it
const OPENED: &str = "say('opened')";
/// A command that has saved in the one it made
const SAVED: &str =
    "db.execute('PRAGMA journal_mode=WAL')\ndb.execute('CREATE TABLE beside(n)')\nsay('saved')";

/// By whether today's database has rows that wait in its `-wal`, and what the command does
const BEGUN: [(bool, &str); 3] = [(false, SAVED), (true, OPENED), (true, SAVED)];

/// Restores over the folder under `root` with a command begun at `step`, while today's database is away. `then` is done
/// once it is there. Returns what the restore said, the command, and the steps that came after it
fn begun_at(
    root: &Path,
    step: &'static str,
    code: &'static str,
    then: impl FnOnce() -> Done + 'static,
) -> Made<(Result<Restored, RestoreError>, Beside, Vec<String>)> {
    let held = std::rc::Rc::new(std::cell::RefCell::new(None));
    let after = std::rc::Rc::new(std::cell::RefCell::new(Vec::new()));
    let (told, seen) = (std::rc::Rc::clone(&held), std::rc::Rc::clone(&after));
    let data = root.join("data");
    let mut then = Some(then);
    crate::files::HOOK.set(Some(Box::new(move |reached| {
        if told.borrow().is_some() {
            seen.borrow_mut().push(reached.to_owned());
        } else if reached == step
            && let Some(then) = then.take()
        {
            let started = (|| -> Made<Beside> {
                let wal = data.join("sanguity.db-wal");
                let was = fs::read(&wal).ok();
                let mut beside = Beside::start(&data, code)?;
                assert!(!beside.said()?.is_empty());
                let size = fs::metadata(data.join("sanguity.db"))?.len();
                // SQLite's own: the database it makes has nothing until its first page, and by then it has removed a
                // `-wal` that it found beside the empty one
                if code == OPENED {
                    assert_eq!((size, fs::read(&wal).ok()), (0, was));
                } else {
                    assert!(size > 0);
                    assert!(was.is_none() || fs::read(&wal).ok() != was);
                }
                then()?;
                Ok(beside)
            })();
            *told.borrow_mut() = started.ok();
        }
    })));
    let got = over(root);
    crate::files::HOOK.set(None);
    let beside = held.take().ok_or("no command")?;
    Ok((got?, beside, after.take()))
}

/// Holds the folder under `root` to today's data as `was` has it. Where the command saved in a database of its own,
/// SQLite removed today's `-wal` itself, and its index is gone with the command's
fn todays_is_back(root: &Path, was: &Tree, waiting: bool, code: &str) -> Done {
    let data = root.join("data");
    let mut was = was.clone();
    if waiting && code == SAVED {
        was.remove("sanguity.db-wal");
        was.remove("sanguity.db-shm");
    }
    assert_eq!(tree(&data)?, was);
    assert_eq!(gate::note(&data), Ok(false));
    let db = Connection::open(data.join("sanguity.db"))?;
    let count = |sql: &str| db.query_row(sql, [], |row| row.get::<_, i64>(0));
    assert!(count("SELECT COUNT(*) FROM meta")? > 0);
    assert_eq!(
        count("SELECT COUNT(*) FROM sqlite_master WHERE name = 'beside'")?,
        0
    );
    let rows = count("SELECT COUNT(*) FROM meta WHERE k = 'made-up'")?;
    assert_eq!(rows, i64::from(waiting && code == OPENED));
    Ok(())
}

/// [`killed`] or [`today`]
fn begun_over(name: &str, waiting: bool) -> Made<PathBuf> {
    match waiting {
        true => killed(name),
        false => today(name),
    }
}

#[test]
fn a_database_begun_while_todays_is_away_stops_the_restore() -> Done {
    // before anything more is moved, at the look that follows the move and after it
    for step in ["restore_moved", "restore_looked"] {
        for (waiting, code) in BEGUN {
            let root = begun_over("beside_begun", waiting)?;
            let was = tree(&root.join("data"))?;
            let (got, beside, after) = begun_at(&root, step, code, || Ok(()))?;
            let Err(error) = got else {
                return Err("restored".into());
            };
            assert_eq!(error, RestoreError::Store(Refusal::Busy.into()), "{step}");
            let more = ["restore_moved", "restore_looked"];
            assert!(!after.iter().any(|then| more.contains(&then.as_str())));
            beside.end()?;
            todays_is_back(&root, &was, waiting, code)
                .map_err(|error| format!("{step} {waiting} {code}: {error}"))?;
        }
    }
    Ok(())
}

#[test]
fn a_stop_with_a_database_begun_beside_puts_todays_back_whole() -> Done {
    for (waiting, code) in BEGUN {
        let root = begun_over("beside_begun_stop", waiting)?;
        let was = tree(&root.join("data"))?;
        let twin = root.with_extension("twin");
        if twin.exists() {
            fs::remove_dir_all(&twin)?;
        }
        let (from, to) = (root.clone(), twin.clone());
        let stop = move || copied(&from, &to);
        let (got, beside, _) = begun_at(&root, "restore_move_noted", code, stop)?;
        assert!(got.is_err());
        beside.end()?;
        // and a stop while that is put back: once the other database is gone, and once today's has its name again
        for step in ["back_cleared", "back_moved"] {
            let half = root.with_extension(step);
            if half.exists() {
                fs::remove_dir_all(&half)?;
            }
            copied(&twin, &half)?;
            let again = half.with_extension("again");
            if again.exists() {
                fs::remove_dir_all(&again)?;
            }
            let (from, to) = (half.clone(), again.clone());
            let put = || put_back(&locked(&half)?, &Folder::new(half.join("data")));
            let (got, done) = at(step, 0, move || copied(&from, &to), put);
            assert!(done && got?.was);
            todays_is_back(&half, &was, waiting, code)
                .map_err(|error| format!("{step} {waiting} {code}: {error}"))?;
            assert!(put_back(&locked(&again)?, &Folder::new(again.join("data")))?.was);
            todays_is_back(&again, &was, waiting, code)
                .map_err(|error| format!("stopped at {step} {waiting} {code}: {error}"))?;
        }
    }
    Ok(())
}

#[test]
fn what_the_receiver_takes_its_data_by_is_written_before_anything_moves() -> Done {
    let root = today("handed_first")?;
    let data = root.join("data");
    let was = tree(&data)?;
    let left = data.join(WATCH);
    let look = {
        let left = left.clone();
        move || {
            assert!(!left.join("restore.json").exists());
            assert!(!fs::read(left.join("restore.json.tmp"))?.is_empty());
            Ok(())
        }
    };
    let (got, looked) = at("restore_moved", 0, look, || over(&root));
    assert!(looked);
    let _done = got??;
    assert!(left.join("restore.json").exists() && !left.join("restore.json.tmp").exists());

    // where it can't be, nothing has moved
    let root = today("handed_first")?;
    let mode = |mode| fs::set_permissions(&left, fs::Permissions::from_mode(mode));
    let moved = std::rc::Rc::new(std::cell::Cell::new(false));
    let (told, shut) = (std::rc::Rc::clone(&moved), left.clone());
    crate::files::HOOK.set(Some(Box::new(move |step| {
        if step == "restore_locked" {
            assert!(fs::set_permissions(&shut, fs::Permissions::from_mode(0o500)).is_ok());
        }
        told.set(told.get() || step == "restore_moved");
    })));
    let got = over(&root);
    crate::files::HOOK.set(None);
    mode(0o700)?;
    assert!(got?.is_err() && !moved.get());
    assert!(put_back(&locked(&root)?, &Folder::new(&data))?.was);
    assert_eq!(tree(&data)?, was);
    Ok(())
}

#[test]
fn a_failed_restore_says_what_of_todays_is_nowhere() -> Done {
    let root = today("failed_without")?;
    let data = root.join("data");
    let lose = {
        let data = data.clone();
        move || {
            fs::remove_dir_all(data.join(ASIDE).join("build"))?;
            fs::remove_dir_all(data.join("build"))?;
            Ok(fs::write(data.join("sanguity.db-journal"), b"made up")?)
        }
    };
    let (got, done) = at("restore_files", 0, lose, || over(&root));
    assert!(done);
    let Err(RestoreError::PutBackWithout(why, missing)) = got? else {
        return Err("not said".into());
    };
    assert_eq!(*why, RestoreError::Store(Refusal::HotJournal.into()));
    assert_eq!(missing, ["build"]);
    assert!(data.join("sanguity.db").exists() && !data.join(ASIDE).exists());
    Ok(())
}

#[test]
fn a_folder_that_cant_be_opened_stops_no_restore() -> Done {
    let root = no_data("stayed")?;
    let name = "before-restore-20260101-000000";
    let old = root.join("data").join(name);
    fs::create_dir(&old)?;
    fs::set_permissions(&old, fs::Permissions::from_mode(0o000))?;
    let ring = keys(&root)?;
    let checked = verify(&root.join(NAME), &ring, &Limits::server())?;
    let got = (|| {
        let lock = locked(&root)?;
        let folder = Folder::new(root.join("data"));
        let ready = prepare(&lock, &folder, None, checked, How::KeepAccess, NOW)?;
        let earlier = ready.earlier().clone();
        let _done = ready.told().swap()?.finish(line)?;
        Ok::<_, Box<dyn std::error::Error>>(earlier)
    })();
    fs::set_permissions(&old, fs::Permissions::from_mode(0o700))?;
    let earlier = got?;
    assert!(!earlier.was);
    assert_eq!(earlier.stayed, [name]);
    // what is missing of an earlier stopped one is said as well
    let root = today("earlier_without")?;
    let data = root.join("data");
    fs::create_dir(data.join(ASIDE))?;
    fs::remove_dir_all(data.join("build"))?;
    let note = format!(
        "{{\"backup\": \"b\", \"aside\": \"{ASIDE}\", \"existed\": [\"sanguity.db\", \"build\"], \
         \"moved\": [\"build\"], \"watch\": null}}"
    );
    fs::write(data.join(NOTE), note)?;
    let ring = keys(&root)?;
    let lock = locked(&root)?;
    let checked = verify(&root.join(NAME), &ring, &Limits::server())?;
    let ready = prepare(
        &lock,
        &Folder::new(&data),
        None,
        checked,
        How::KeepAccess,
        NOW,
    )?;
    assert!(ready.earlier().was);
    assert_eq!(ready.earlier().missing, ["build"]);
    Ok(())
}

#[test]
fn a_failure_puts_todays_data_back() -> Done {
    type Then = fn(&Path) -> std::io::Result<()>;
    let cases: [(&str, Then); 6] = [
        // SQLite would play this into the backup's database
        ("restore_noted", |data| {
            fs::write(data.join("sanguity.db-journal"), b"made up")
        }),
        ("restore_files", |data| {
            fs::write(data.join("sanguity.db-journal"), b"made up")
        }),
        ("restore_files", |data| {
            fs::write(data.join("sanguity.db-wal"), b"made up")
        }),
        ("restore_files", |data| {
            fs::write(data.join("sanguity.db"), b"made up")
        }),
        // a name the backup has too
        ("restore_move_noted", |data| {
            fs::create_dir_all(data.join("profiles/1/insurance"))?;
            let name = "profiles/1/insurance/21daa7bd8326e306bede8bd8619fc05d.img";
            fs::write(data.join(name), b"made up")
        }),
        ("restore_files", |data| {
            fs::remove_file(data.join(ASIDE).join(".restoring.db"))
        }),
    ];
    for (case, (step, then)) in cases.into_iter().enumerate() {
        let root = today(&format!("failure_{case}"))?;
        let data = root.join("data");
        let was = tree(&data)?;
        // the last of the moves, which are three
        let nth = if step == "restore_move_noted" { 2 } else { 0 };
        let folder = data.clone();
        let (got, done) = at(step, nth, move || Ok(then(&folder)?), || over(&root));
        assert!(done && got?.is_err(), "{case}");
        let mut now = tree(&data)?;
        // the journal is nothing the restore made or moved
        now.remove("sanguity.db-journal");
        assert_eq!(now, was, "{case}");
        assert_eq!(gate::note(&data), Ok(false), "{case}");
    }
    Ok(())
}

#[test]
fn a_failure_that_cant_be_put_back_keeps_the_note() -> Done {
    let root = today("not_back")?;
    let data = root.join("data");
    let was = tree(&data)?;
    let mode = fs::metadata(&data)?.permissions();
    let closed = data.clone();
    let shut = move || -> Done {
        fs::write(closed.join("sanguity.db-wal"), b"made up")?;
        Ok(fs::set_permissions(
            &closed,
            fs::Permissions::from_mode(0o500),
        )?)
    };
    let (got, done) = at("restore_files", 0, shut, || over(&root));
    fs::set_permissions(&data, mode)?;
    let Err(RestoreError::NotPutBack(why)) = got? else {
        return Err("put back, or restored".into());
    };
    assert!(done && *why == RestoreError::Store(Refusal::Busy.into()));
    put_back_from(&root, &was)
}

#[test]
fn a_last_write_that_fails_leaves_a_way_back() -> Done {
    let root = today("last_write")?;
    let was = tree(&root.join("data"))?;
    let got = made(&root, |ready| {
        ready.told().swap()?.finish(|write, facts| {
            line(write, facts)?;
            Err(StoreError::Busy)
        })
    })?;
    let why = Box::new(RestoreError::Store(StoreError::Busy));
    assert_eq!(got, Err(RestoreError::NotFinished(why)));
    put_back_from(&root, &was)?;
    // dropped between the two, it is the same
    made(&root, |ready| ready.told().swap().map(drop))??;
    put_back_from(&root, &was)
}

#[test]
fn a_backup_changed_after_its_check_is_refused() -> Done {
    let changes: [fn(&Path) -> Done; 3] = [
        // another whole backup of the same name
        |root| {
            let other = recorded(&format!("new/backup/{NAME}"));
            fs::copy(other, root.join(NAME)).map(drop)?;
            Ok(())
        },
        |root| {
            let bytes = fs::read(root.join(NAME))?;
            let part = bytes.get(..bytes.len() / 2).ok_or("empty")?;
            Ok(fs::write(root.join(NAME), part)?)
        },
        |root| Ok(fs::remove_file(root.join(NAME))?),
    ];
    for (case, change) in changes.into_iter().enumerate() {
        // before it is read again, and before its files are written
        for step in ["prepare_aside", "restore_locked"] {
            let root = today(&format!("changed_{case}_{step}"))?;
            let data = root.join("data");
            let was = tree(&data)?;
            let here = root.clone();
            let (got, done) = at(step, 0, move || change(&here), || over(&root));
            let got = got?;
            assert!(done);
            assert!(matches!(got, Err(RestoreError::Backup(_))), "{got:?}");
            assert_eq!(tree(&data)?, was, "{case} {step}");
        }
    }
    Ok(())
}

#[test]
fn an_earlier_stop_is_put_back_first() -> Done {
    // stopped with some of today's moved
    let root = empty("earlier")?;
    unpacked(&root, "stops/2.tar.gz")?;
    let data = root.join("data");
    let folder = Folder::new(&data);
    let twin = empty("earlier_twin")?;
    copied(&root, &twin)?;
    let _done = put_back(&locked(&twin)?, &Folder::new(twin.join("data")))?;
    let was = tree(&twin.join("data"))?;
    let path = root.join(NAME);
    fs::copy(recorded(&format!("restores/backup/{NAME}")), &path)?;
    let ring = Keyring::parse(&fs::read(recorded("key"))?)?;
    let lock = locked(&root)?;

    let backup = verify(&path, &ring, &Limits::server())?;
    let ready = prepare(&lock, &folder, None, backup, How::KeepAccess, NOW)?;
    assert!(matches!(unfinished(&folder), Unfinished::None));
    assert_eq!(but_a_restores(tree(&data)?), was);
    // dropped, it leaves nothing of its own
    drop(ready);
    assert_eq!(tree(&data)?, was);
    Ok(())
}

#[test]
fn what_a_command_takes_away_while_a_restore_waits_stays_away() -> Done {
    let root = today("beside_access")?;
    let data = root.join("data");
    let held = std::rc::Rc::new(std::cell::RefCell::new(None));
    let (told, folder) = (std::rc::Rc::clone(&held), data.clone());
    let removes = move || -> Done {
        let mut beside = Beside::start(
            &folder,
            "db.execute('PRAGMA journal_mode=WAL')\ndb.execute('BEGIN IMMEDIATE')\n\
             db.execute('DELETE FROM memberships')\nsay('writing')\ntime.sleep(1)\ndb.execute('COMMIT')",
        )?;
        assert_eq!(beside.said()?, "writing");
        told.replace(Some(beside));
        Ok(())
    };
    let (restored, ran) = at("restore_noted", 0, removes, || over(&root));
    assert!(ran);
    let _done = restored??;
    held.take().ok_or("no command")?.end()?;
    let db = Connection::open(data.join("sanguity.db"))?;
    let members: i64 = db.query_row("SELECT COUNT(*) FROM memberships", [], |row| row.get(0))?;
    assert_eq!(members, 0);
    Ok(())
}

#[test]
fn a_command_that_writes_for_too_long_keeps_its_rows() -> Done {
    let root = today("beside_stays")?;
    let data = root.join("data");
    let held = std::rc::Rc::new(std::cell::RefCell::new(None));
    let (told, folder) = (std::rc::Rc::clone(&held), data.clone());
    // it opens the database once the note has said what was there, and is still writing as the wait is over
    let opened = move || -> Done {
        let mut beside = Beside::start(
            &folder,
            "add = \"INSERT INTO meta(k, v) VALUES('%s', '1')\"\n\
             db.execute('PRAGMA journal_mode=WAL')\ndb.execute(add % 'beside')\n\
             db.execute('BEGIN IMMEDIATE')\ndb.execute(add % 'beside too')\nsay('writing')\n\
             sys.stdin.readline()\ndb.execute('COMMIT')",
        )?;
        assert_eq!(beside.said()?, "writing");
        *told.borrow_mut() = Some(beside);
        Ok(())
    };
    let (got, done) = at("restore_noted", 0, opened, || over(&root));
    assert!(done);
    assert_eq!(got?, Err(RestoreError::Store(StoreError::Busy)));
    assert_eq!(gate::note(&data), Ok(false));
    // its files are by their names still: others read its rows there, and so does the next start if it is killed
    assert!(data.join("sanguity.db-wal").exists() && data.join("sanguity.db-shm").exists());
    held.take().ok_or("no command")?.end()?;
    let db = Connection::open(data.join("sanguity.db"))?;
    let sql = "SELECT COUNT(*) FROM meta WHERE k GLOB 'beside*'";
    let rows: i64 = db.query_row(sql, [], |row| row.get(0))?;
    assert_eq!(rows, 2);
    Ok(())
}

#[test]
fn a_writer_is_waited_for_only_so_long() -> Done {
    let root = today("busy")?;
    let path = root.join("data/sanguity.db");
    let mut beside = Beside::start(
        &root.join("data"),
        "db.execute('BEGIN IMMEDIATE')\nsay('writing')",
    )?;
    assert_eq!(beside.said()?, "writing");
    let wait = Duration::from_millis(50);
    assert_eq!(open::wait_for_writers(&path, wait), Err(StoreError::Busy));
    beside.end()?;
    assert_eq!(open::wait_for_writers(&path, wait), Ok(()));
    // one that is no database is moved as it is
    fs::write(&path, b"made up")?;
    assert_eq!(open::wait_for_writers(&path, wait), Ok(()));
    assert_eq!(fs::read(&path)?, b"made up");
    Ok(())
}

#[test]
fn too_little_room_is_said_before_anything_moves() -> Done {
    let root = today("room")?;
    let data = root.join("data");
    let was = tree(&data)?;
    let mut files = 0;
    for (name, bytes) in backups(&root)? {
        if name.starts_with("profiles/") || name.starts_with("build/") {
            files += bytes.len() as u64;
        }
    }
    let (got, steps) = steps(|| {
        made(&root, |mut ready| {
            assert!(ready.needs >= files && ready.needs < 1 << 30);
            ready.needs = u64::MAX;
            ready.told().swap().map(drop)
        })
    });
    assert_eq!(got?, Err(RestoreError::Store(StoreError::Full)));
    assert!(!steps.iter().any(|step| step.starts_with("restore_")));
    assert_eq!(tree(&data)?, was);
    Ok(())
}

#[test]
fn a_database_another_holds_stops_the_restore_by_its_name() -> Done {
    let root = today("held_today")?;
    let mut beside = Beside::start(
        &root.join("data"),
        "db.execute('PRAGMA locking_mode=EXCLUSIVE')\ndb.execute('PRAGMA journal_mode=WAL')\n\
         db.execute('INSERT INTO meta(k, v) VALUES(1, 2)')\nsay('held')",
    )?;
    assert_eq!(beside.said()?, "held");
    let got = over(&root)?;
    beside.end()?;
    let held = RestoreError::TodaysDatabase(StoreError::Busy);
    assert_eq!(got, Err(held));
    Ok(())
}

#[test]
fn a_write_begun_after_the_copy_is_waited_for() -> Done {
    let root = today("begun_after_copy")?;
    let data = root.join("data");
    let held = std::rc::Rc::new(std::cell::RefCell::new(None));
    let (told, folder) = (std::rc::Rc::clone(&held), data.clone());
    let writes = move || -> Done {
        let mut beside = Beside::start(
            &folder,
            "db.execute('BEGIN IMMEDIATE')\ndb.execute('DELETE FROM memberships')\nsay('writing')\n\
             time.sleep(1)\ndb.execute('COMMIT')",
        )?;
        assert_eq!(beside.said()?, "writing");
        *told.borrow_mut() = Some(beside);
        Ok(())
    };
    let mut writes = Some(writes);
    crate::files::HOOK.set(Some(Box::new(move |step| {
        if step == "restore_merged"
            && let Some(writes) = writes.take()
        {
            assert!(writes().is_ok());
        }
    })));
    let got = over(&root);
    crate::files::HOOK.set(None);
    held.borrow_mut().take().ok_or("nothing written")?.end()?;
    assert_eq!(got?, Err(RestoreError::Store(StoreError::Busy)));
    let db = Connection::open(data.join("sanguity.db"))?;
    let members: i64 = db.query_row("SELECT COUNT(*) FROM memberships", [], |row| row.get(0))?;
    assert_eq!(members, 0);
    Ok(())
}

#[test]
fn todays_database_is_counted_in_the_room_needed() -> Done {
    let root = today("room_today")?;
    let path = root.join("data/sanguity.db");
    Connection::open(&path)?
        .execute_batch("INSERT INTO meta(k, v) VALUES('made-up', zeroblob(48000000))")?;
    let data = crate::files::Held::open(&root.join("data"))?;
    // room for the backup's files, and not for today's database beside them
    let got = made(&root, |mut ready| {
        ready.needs = data.room().unwrap_or_default().saturating_sub(48_000_000);
        ready.told().swap().map(drop)
    })?;
    assert_eq!(got, Err(RestoreError::Store(StoreError::Full)));
    Ok(())
}

#[test]
fn a_database_with_a_journal_to_play_back_is_not_moved() -> Done {
    let root = today("journal")?;
    let journal = root.join("data/sanguity.db-journal");
    fs::write(&journal, b"made up")?;
    let hot = RestoreError::Store(Refusal::HotJournal.into());
    let (got, met) = steps(|| over(&root));
    assert_eq!(got?, Err(hot.clone()));
    assert_eq!(met, Vec::<String>::new());
    fs::remove_file(&journal)?;
    // and where it comes with the note
    let moved = std::rc::Rc::new(std::cell::Cell::new(false));
    let told = std::rc::Rc::clone(&moved);
    crate::files::HOOK.set(Some(Box::new(move |step| {
        if step == "restore_noted" {
            assert!(fs::write(&journal, b"made up").is_ok());
        }
        told.set(told.get() || step == "restore_moved");
    })));
    let got = over(&root);
    crate::files::HOOK.set(None);
    assert_eq!(got?, Err(hot));
    assert!(!moved.get());
    Ok(())
}

#[test]
fn a_backup_is_restored_where_an_earlier_restore_lost_its_folder() -> Done {
    let root = no_data("lost")?;
    let note = root.join("data").join(NOTE);
    let lost = format!(
        "{{\"backup\": \"b\", \"aside\": \"{ASIDE}\", \"existed\": [\"sanguity.db\"], \
         \"moved\": [\"sanguity.db\"], \"watch\": null}}"
    );
    fs::write(&note, &lost)?;
    fs::write(root.join("lost.json"), &lost)?;
    let _done = over(&root)??;
    whole(&root, &Tree::new())?;
    // but not where the folder is there behind a link: that is today's data still
    let data = root.join("data");
    fs::remove_dir_all(&data)?;
    fs::create_dir(&data)?;
    let lost = fs::read(root.join("lost.json"))?;
    fs::write(&note, &lost)?;
    std::os::unix::fs::symlink("elsewhere", data.join(ASIDE))?;
    assert!(matches!(over(&root)?, Err(RestoreError::AsideGone(_))));
    assert_eq!(fs::read(&note)?, lost);
    // nor over a note that can't be read
    fs::remove_dir_all(root.join("data"))?;
    fs::create_dir(root.join("data"))?;
    fs::write(&note, b"{")?;
    assert_eq!(over(&root)?, Err(RestoreError::Unreadable));
    assert_eq!(fs::read(&note)?, b"{");
    assert_eq!(tree(&root.join("data"))?.len(), 1);
    Ok(())
}

#[test]
fn the_database_is_ready_to_be_opened_without_a_journal() -> Done {
    let root = today("whole_file")?;
    let ready = root.join("data").join(ASIDE).join(".restoring.db");
    let look = move || -> Done {
        // the versions that say a write goes to a `-wal`
        let bytes = fs::read(&ready)?;
        (bytes.get(18..20) == Some(&[2, 2]))
            .then_some(())
            .ok_or("another mode".into())
    };
    let (got, whole) = at("prepare_ready", 0, look, || over(&root));
    let _done = got??;
    assert!(whole);
    Ok(())
}

#[test]
fn what_is_made_ready_is_what_was_read() -> Done {
    type Then = fn(&Path) -> std::io::Result<()>;
    // another file by the database's name before SQLite opens it, or while it has it; and one SQLite would read beside
    let cases: [(&str, Then); 3] = [
        ("prepare_read", |ready| {
            fs::copy(ready, ready.with_extension("copy"))?;
            fs::rename(ready.with_extension("copy"), ready)
        }),
        ("prepare_asked", |ready| {
            fs::copy(ready, ready.with_extension("copy"))?;
            fs::rename(ready.with_extension("copy"), ready)
        }),
        ("prepare_asked", |ready| {
            fs::write(ready.with_extension("db-journal"), b"made up")
        }),
    ];
    for (case, (step, then)) in cases.into_iter().enumerate() {
        let root = today(&format!("ready_{case}"))?;
        let data = root.join("data");
        let was = tree(&data)?;
        let ready = data.join(ASIDE).join(".restoring.db");
        let (got, done) = at(step, 0, move || Ok(then(&ready)?), || over(&root));
        assert!(done && got?.is_err(), "{case}");
        assert_eq!(tree(&data)?, was, "{case}");
    }
    Ok(())
}
