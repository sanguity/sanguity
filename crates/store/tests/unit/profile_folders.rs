//! A profile's deletion and the sweep at the start, each stopped at every step

use std::error::Error;
use std::fs;
use std::io;
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};

use rusqlite::Connection;

use super::*;
use crate::again::own_binary;
use crate::error::Refusal;
use crate::files::{HOOK, NO_LINKS, STOP_AT, STOPPED};

type Done = Result<(), Box<dyn Error>>;

const HERE: &str = "STORE_PROFILES_HERE";
const WORK: &str = "STORE_PROFILES_WORK";

/// A data folder of this test's own, removed when the test is done with it
struct Data(PathBuf);

impl Data {
    fn new(name: &str) -> io::Result<Self> {
        let root = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("../target/tmp/unit-profiles")
            .join(name);
        if root.exists() {
            fs::remove_dir_all(&root)?;
        }
        fs::create_dir_all(&root)?;
        Ok(Self(root))
    }

    fn folder(&self) -> Folder {
        Folder::new(&self.0)
    }

    /// Writes files under `profiles/`, each holding its own path
    fn put(&self, paths: &[&str]) -> io::Result<()> {
        for path in paths {
            let file = self.0.join("profiles").join(path);
            fs::create_dir_all(file.parent().unwrap_or(&self.0))?;
            fs::write(file, path)?;
        }
        Ok(())
    }

    /// Every file under `profiles/`, and every empty folder with a `/` after it
    fn holds(&self) -> io::Result<Vec<String>> {
        let top = self.0.join("profiles");
        let mut found = Vec::new();
        let mut left = vec![top.clone()];
        while let Some(path) = left.pop() {
            let under = fs::read_dir(&path)?
                .map(|entry| entry.map(|entry| entry.path()))
                .collect::<io::Result<Vec<_>>>()?;
            if under.is_empty() && path != top {
                let name = path.strip_prefix(&top).unwrap_or(&path);
                found.push(format!("{}/", name.display()));
            }
            for path in under {
                if path.is_dir() {
                    left.push(path);
                } else {
                    let name = path.strip_prefix(&top).unwrap_or(&path);
                    found.push(name.display().to_string());
                }
            }
        }
        found.sort();
        Ok(found)
    }

    fn db(&self) -> rusqlite::Result<Connection> {
        Connection::open(self.0.join("db"))
    }

    /// A database with these profiles, in a transaction
    fn with(&self, profiles: &[i64]) -> rusqlite::Result<Connection> {
        let db = self.db()?;
        db.execute_batch("CREATE TABLE profiles(id INTEGER PRIMARY KEY AUTOINCREMENT)")?;
        for id in profiles {
            db.execute("INSERT INTO profiles(id) VALUES (?1)", [id])?;
        }
        db.execute_batch("BEGIN IMMEDIATE")?;
        Ok(db)
    }
}

impl Drop for Data {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).ok(); // a scratch folder: one left behind fails no test
    }
}

fn given_out(db: &Connection) -> rusqlite::Result<i64> {
    let count = "SELECT seq FROM sqlite_sequence WHERE name='profiles'";
    db.query_row(count, [], |row| row.get(0))
}

#[test]
fn a_failed_deletion_puts_the_folder_back() -> Done {
    let data = Data::new("failed")?;
    data.put(&["1/journal/a", "2/b"])?;
    let db = data.with(&[1, 2])?;
    let aside = delete_profile_folder(&db, &data.folder(), 1)?;
    assert_eq!(data.holds()?, [".deleting-1/journal/a", "2/b"]);
    drop(aside);
    assert_eq!(data.holds()?, ["1/journal/a", "2/b"]);
    // with what was written meanwhile beside it, and never over it
    data.put(&["1/uploads/3/c", "1/journal/d"])?;
    let aside = delete_profile_folder(&db, &data.folder(), 1)?;
    data.put(&["1/journal/a", "1/new"])?;
    fs::write(data.0.join("profiles/1/journal/a"), "newer")?;
    drop(aside);
    assert_eq!(
        data.holds()?,
        [
            "1/journal/a",
            "1/journal/d",
            "1/new",
            "1/uploads/3/c",
            "2/b"
        ]
    );
    let now = fs::read_to_string(data.0.join("profiles/1/journal/a"))?;
    assert_eq!(now, "newer");
    Ok(())
}

#[test]
fn a_committed_deletion_removes_the_folder_and_what_came_meanwhile() -> Done {
    let data = Data::new("committed")?;
    data.put(&["1/journal/a", "2/b"])?;
    let db = data.with(&[1, 2])?;
    let aside = delete_profile_folder(&db, &data.folder(), 1)?;
    data.put(&["1/uploads/3/c"])?;
    aside.committed();
    assert_eq!(data.holds()?, ["2/b"]);
    // a profile with no folder
    delete_profile_folder(&db, &data.folder(), 7)?.committed();
    drop(delete_profile_folder(&db, &data.folder(), 7)?);
    assert_eq!(data.holds()?, ["2/b"]);
    Ok(())
}

#[test]
fn what_an_earlier_deletion_left_is_not_lost_when_this_one_fails() -> Done {
    let data = Data::new("earlier")?;
    data.put(&[".deleting-1/journal/a", "1/b"])?;
    let db = data.with(&[1])?;
    drop(delete_profile_folder(&db, &data.folder(), 1)?);
    assert_eq!(data.holds()?, ["1/b", "1/journal/a"]);
    Ok(())
}

#[test]
fn nothing_is_moved_outside_a_transaction() -> Done {
    let data = Data::new("outside")?;
    data.put(&["1/a", "2/b"])?;
    let db = data.with(&[1, 2])?;
    db.execute_batch("COMMIT")?;
    assert!(delete_profile_folder(&db, &data.folder(), 1).is_err());
    assert!(sweep(&db, &data.folder(), true).is_err());
    assert_eq!(data.holds()?, ["1/a", "2/b"]);
    Ok(())
}

#[test]
fn sweep_removes_a_deletion_that_was_committed_and_puts_back_one_that_was_not() -> Done {
    let data = Data::new("sweep")?;
    data.put(&[
        ".deleting-1/a",
        ".deleting-2/b",
        ".deleting-2/journal/c",
        "2/journal/d",
        "3/e",
        "4/f",
        "other/g",
    ])?;
    let db = data.with(&[1, 2, 3, 4])?;
    db.execute("DELETE FROM profiles WHERE id IN (1, 3)", [])?;
    let swept = sweep(&db, &data.folder(), true)?;
    // the live one is back at once; the dead ones wait for the count to be saved
    assert_eq!(
        data.holds()?,
        [
            ".deleting-1/a",
            "2/b",
            "2/journal/c",
            "2/journal/d",
            "3/e",
            "4/f",
            "other/g"
        ]
    );
    assert_eq!(swept.committed(), 2);
    let left = ["2/b", "2/journal/c", "2/journal/d", "4/f", "other/g"];
    assert_eq!(data.holds()?, left);
    Ok(())
}

#[test]
fn a_sweep_that_is_not_saved_removes_nothing() -> Done {
    let data = Data::new("unsaved")?;
    data.put(&["1/a"])?;
    let db = data.with(&[1])?;
    db.execute("DELETE FROM profiles", [])?;
    drop(sweep(&db, &data.folder(), true)?);
    assert_eq!(data.holds()?, ["1/a"]);
    Ok(())
}

#[test]
fn a_sweep_that_may_not_remove_only_puts_back() -> Done {
    let data = Data::new("phone")?;
    data.put(&[".deleting-1/a", ".deleting-2/b", "3/c"])?;
    fs::create_dir_all(data.0.join("profiles/4"))?;
    let db = data.with(&[1, 2, 3, 4])?;
    db.execute("DELETE FROM profiles WHERE id IN (2, 3, 4)", [])?;
    assert_eq!(sweep(&db, &data.folder(), false)?.committed(), 0);
    assert_eq!(data.holds()?, [".deleting-2/b", "1/a", "3/c", "4/"]);
    Ok(())
}

#[test]
fn the_count_is_moved_past_an_empty_unknown_folder() -> Done {
    let data = Data::new("count")?;
    fs::create_dir_all(data.0.join("profiles/9"))?;
    let db = data.with(&[1])?;
    assert_eq!(sweep(&db, &data.folder(), true)?.committed(), 1);
    assert_eq!(given_out(&db)?, 9);
    assert_eq!(data.holds()?, Vec::<String>::new());
    // never moved back, and made where there was none
    db.execute_batch("UPDATE sqlite_sequence SET seq = 20")?;
    fs::create_dir_all(data.0.join("profiles/2"))?;
    sweep(&db, &data.folder(), true)?.committed();
    assert_eq!(given_out(&db)?, 20);
    db.execute_batch("DELETE FROM sqlite_sequence; DELETE FROM profiles")?;
    fs::create_dir_all(data.0.join("profiles/3"))?;
    sweep(&db, &data.folder(), true)?.committed();
    assert_eq!(given_out(&db)?, 3);
    // past the highest of several, in whatever order they are listed
    for id in 21..=40 {
        fs::create_dir_all(data.0.join(format!("profiles/{id}")))?;
    }
    assert_eq!(sweep(&db, &data.folder(), true)?.committed(), 20);
    assert_eq!(given_out(&db)?, 40);
    // a profile there is its own, whatever the count says
    db.execute_batch("INSERT INTO profiles(id) VALUES (50); DELETE FROM sqlite_sequence")?;
    data.put(&["50/a"])?;
    assert_eq!(sweep(&db, &data.folder(), true)?.committed(), 0);
    assert_eq!(data.holds()?, ["50/a"]);
    Ok(())
}

#[test]
fn a_folder_the_database_never_made_stops_the_sweep_before_anything() -> Done {
    let data = Data::new("unknown")?;
    data.put(&[".deleting-1/a", "2/b", "7/c"])?;
    let db = data.with(&[1, 2])?;
    db.execute("DELETE FROM profiles WHERE id = 2", [])?;
    assert_eq!(
        sweep(&db, &data.folder(), true).err(),
        Some(StoreError::Refused(Refusal::UnknownFolders(1)))
    );
    assert_eq!(data.holds()?, [".deleting-1/a", "2/b", "7/c"]);
    // an id the count has, though no profile has it now, is the database's own
    db.execute_batch("UPDATE sqlite_sequence SET seq = 7")?;
    assert_eq!(sweep(&db, &data.folder(), true)?.committed(), 2);
    assert_eq!(data.holds()?, ["1/a"]);
    Ok(())
}

#[test]
fn nothing_is_moved_into_or_out_of_a_link() -> Done {
    let data = Data::new("links")?;
    let outside = data.0.join("outside");
    fs::create_dir_all(outside.join("kept"))?;
    fs::write(outside.join("kept/file"), "x")?;
    data.put(&[".deleting-1/a", ".deleting-2/b", "2/journal/c"])?;
    let top = data.0.join("profiles");
    // a profile's folder that is a link, and a link in one moved aside where a folder is now
    std::os::unix::fs::symlink(&outside, top.join("1"))?;
    std::os::unix::fs::symlink(&outside, top.join(".deleting-2/journal"))?;
    let db = data.with(&[1, 2])?;
    sweep(&db, &data.folder(), true)?.committed();
    let names = |folder: &str| -> io::Result<Vec<_>> {
        fs::read_dir(data.0.join(folder))?
            .map(|entry| Ok(entry?.file_name()))
            .collect()
    };
    assert_eq!(names("outside")?, ["kept"]);
    assert_eq!(names("outside/kept")?, ["file"]);
    assert_eq!(names("profiles/.deleting-1")?, ["a"]);
    assert_eq!(names("profiles/2/journal")?, ["c"]);
    // the link stays aside, as a folder is in its place
    assert_eq!(names("profiles/.deleting-2")?, ["journal"]);
    Ok(())
}

#[test]
fn a_file_where_a_folder_belongs() -> Done {
    let data = Data::new("files")?;
    let db = data.with(&[1])?;
    // by the name a folder is moved aside to: what is left of nothing, and goes
    data.put(&[".deleting-1", "1/a"])?;
    drop(delete_profile_folder(&db, &data.folder(), 1)?);
    assert_eq!(data.holds()?, ["1/a"]);
    // by the profile's own: not a folder to move
    fs::remove_dir_all(data.0.join("profiles/1"))?;
    data.put(&["1"])?;
    let aside = delete_profile_folder(&db, &data.folder(), 1)?;
    assert_eq!(data.holds()?, ["1"]);
    drop(aside);
    assert_eq!(data.holds()?, ["1"]);
    Ok(())
}

#[test]
fn what_cant_be_removed_after_the_commit_is_not_put_back() -> Done {
    let data = Data::new("stuck")?;
    data.put(&["1/shut/a"])?;
    let db = data.with(&[1])?;
    let aside = delete_profile_folder(&db, &data.folder(), 1)?;
    let profiles = data.0.join("profiles");
    let mode = |folder: &str, mode| {
        let shut = profiles.join(folder).join("shut");
        fs::set_permissions(shut, fs::Permissions::from_mode(mode))
    };
    mode(".deleting-1", 0o500)?;
    aside.committed();
    let held = data.holds()?;
    // so that it can be removed, wherever it is; root removed it whatever its mode
    mode(".deleting-1", 0o700).ok(); // weakened: it may be gone, or moved
    mode("1", 0o700).ok(); // weakened: as above
    assert!(
        held.is_empty() || held == [".deleting-1/shut/a"],
        "{held:?}"
    );
    Ok(())
}

/// Runs `then` the first time this thread reaches `step`
fn at(step: &'static str, then: impl FnOnce() + 'static) {
    let mut then = Some(then);
    HOOK.set(Some(Box::new(move |now| {
        if now == step
            && let Some(then) = then.take()
        {
            then();
        }
    })));
}

/// The guard is dropped before the rollback, so the next deletion can come between only its last two steps
#[test]
fn a_second_deletion_before_the_first_guard_ends_loses_nothing() -> Done {
    let data = Data::new("second")?;
    data.put(&["1/journal/a"])?;
    let db = data.with(&[1])?;
    let aside = delete_profile_folder(&db, &data.folder(), 1)?;
    data.put(&["1/new"])?;
    let top = data.0.join("profiles");
    let (from, to) = (top.join("1"), top.join(".deleting-1"));
    at("merged", move || {
        assert!(fs::rename(from, to).is_ok());
    });
    drop(aside);
    HOOK.set(None);
    assert_eq!(data.holds()?, [".deleting-1/journal/a", ".deleting-1/new"]);
    Ok(())
}

#[test]
fn kinds_that_differ_stay_aside() -> Done {
    let data = Data::new("kinds")?;
    let outside = data.0.join("outside");
    fs::create_dir_all(&outside)?;
    data.put(&[
        ".deleting-1/folder_file/a",
        ".deleting-1/folder_link/b",
        ".deleting-1/file_folder",
        ".deleting-1/both",
        ".deleting-1/file_link",
        "1/folder_file",
        "1/link_file",
        "1/file_folder/c",
        "1/both",
    ])?;
    std::os::unix::fs::symlink(&outside, data.0.join("profiles/1/folder_link"))?;
    // a link where a file was: not a file that took its place
    std::os::unix::fs::symlink("nowhere", data.0.join("profiles/1/file_link"))?;
    // and a file where a link was aside
    std::os::unix::fs::symlink("nowhere", data.0.join("profiles/.deleting-1/link_file"))?;
    let db = data.with(&[1])?;
    let left = [
        ".deleting-1/file_folder",
        ".deleting-1/file_link",
        ".deleting-1/folder_file/a",
        ".deleting-1/folder_link/b",
        ".deleting-1/link_file",
        "1/both",
        "1/file_folder/c",
        "1/file_link",
        "1/folder_file",
        "1/folder_link/",
        "1/link_file",
    ];
    for _ in 0..2 {
        sweep(&db, &data.folder(), true)?.committed();
        assert_eq!(data.holds()?, left);
    }
    // the profile can still be deleted: nothing moves until that is saved, and then all of it goes
    drop(delete_profile_folder(&db, &data.folder(), 1)?);
    assert_eq!(data.holds()?, left);
    delete_profile_folder(&db, &data.folder(), 1)?.committed();
    assert_eq!(data.holds()?, Vec::<String>::new());
    assert!(outside.is_dir());
    Ok(())
}

#[test]
fn a_profile_folder_that_is_a_link_is_not_moved_and_goes_alone() -> Done {
    let data = Data::new("linked")?;
    let outside = data.0.join("outside");
    fs::create_dir_all(&outside)?;
    fs::write(outside.join("file"), "x")?;
    data.put(&["2/b"])?;
    let top = data.0.join("profiles");
    let link = top.join("1");
    std::os::unix::fs::symlink(&outside, &link)?;
    let db = data.with(&[1, 2])?;
    let here = |path: &std::path::Path| fs::symlink_metadata(path).is_ok();
    let aside = delete_profile_folder(&db, &data.folder(), 1)?;
    assert!(here(&link) && !here(&top.join(".deleting-1")));
    drop(aside);
    delete_profile_folder(&db, &data.folder(), 1)?.committed();
    assert!(!here(&link));
    assert!(outside.join("file").is_file());
    // with what an earlier deletion left beside it
    std::os::unix::fs::symlink(&outside, &link)?;
    data.put(&[".deleting-1/a"])?;
    drop(delete_profile_folder(&db, &data.folder(), 1)?);
    assert!(here(&link) && top.join(".deleting-1/a").is_file());
    delete_profile_folder(&db, &data.folder(), 1)?.committed();
    assert!(!here(&link) && !here(&top.join(".deleting-1")));
    assert_eq!(fs::read_dir(&outside)?.count(), 1);
    // a link by the name a folder is moved aside to: the link goes, and the folder is moved
    std::os::unix::fs::symlink(&outside, top.join(".deleting-2"))?;
    let aside = delete_profile_folder(&db, &data.folder(), 2)?;
    assert!(top.join(".deleting-2/b").is_file() && !here(&top.join("2")));
    aside.committed();
    assert_eq!(fs::read_dir(&outside)?.count(), 1);
    Ok(())
}

#[test]
fn a_link_put_where_the_folder_was_moved_to_is_left() -> Done {
    let data = Data::new("swapped")?;
    data.put(&["1/a"])?;
    let outside = data.0.join("outside");
    fs::create_dir_all(&outside)?;
    fs::write(outside.join("file"), "x")?;
    let db = data.with(&[1])?;
    let aside = delete_profile_folder(&db, &data.folder(), 1)?;
    let moved = data.0.join("profiles/.deleting-1");
    fs::remove_dir_all(&moved)?;
    std::os::unix::fs::symlink(&outside, &moved)?;
    drop(aside);
    assert!(outside.join("file").is_file());
    assert!(!data.0.join("profiles/1").exists());
    Ok(())
}

#[test]
fn files_go_back_where_there_are_no_hard_links() -> Done {
    let data = Data::new("no-links")?;
    data.put(&[".deleting-1/a", ".deleting-1/b", "1/b"])?;
    let db = data.with(&[1])?;
    NO_LINKS.set(true);
    let swept = sweep(&db, &data.folder(), true);
    NO_LINKS.set(false);
    swept?.committed();
    assert_eq!(data.holds()?, ["1/a", "1/b"]);
    assert_eq!(fs::read_to_string(data.0.join("profiles/1/b"))?, "1/b");
    Ok(())
}

#[test]
fn a_leftover_that_cant_be_read_stops_neither_a_deletion_nor_the_start() -> Done {
    let data = Data::new("unread")?;
    data.put(&[".deleting-1/a", "1/b"])?;
    let db = data.with(&[1])?;
    let shut = data.0.join("profiles/.deleting-1");
    let mode = |mode| fs::set_permissions(&shut, fs::Permissions::from_mode(mode));
    mode(0o000)?;
    // root reads it whatever its mode
    let swept = sweep(&db, &data.folder(), true).map(Swept::committed);
    let kept = shut.is_dir();
    let aside = delete_profile_folder(&db, &data.folder(), 1);
    let deleted = aside.map(drop);
    if kept {
        mode(0o700)?;
    }
    assert_eq!(swept, Ok(0));
    assert_eq!(deleted, Ok(()));
    // nothing was lost, wherever it is
    let held = data.holds()?;
    assert!(
        held == [".deleting-1/a", "1/b"] || held == ["1/a", "1/b"],
        "{held:?}"
    );
    Ok(())
}

#[test]
fn a_link_stopped_between_its_two_names_goes_back_whole() -> Done {
    let data = Data::new("two-names")?;
    data.put(&["1/b"])?;
    let top = data.0.join("profiles");
    fs::create_dir_all(top.join(".deleting-1"))?;
    std::os::unix::fs::symlink("nowhere", top.join(".deleting-1/link"))?;
    data.with(&[1])?.execute_batch("COMMIT")?;
    stopped(&data, "sweep", "linked")?;
    assert_eq!(data.holds()?, [".deleting-1/link", "1/b", "1/link"]);
    let db = data.db()?;
    db.execute_batch("BEGIN IMMEDIATE")?;
    sweep(&db, &data.folder(), true)?.committed();
    assert_eq!(data.holds()?, ["1/b", "1/link"]);
    Ok(())
}

#[test]
fn what_an_upload_makes_meanwhile_is_never_written_over() -> Done {
    // the folder, made between the look and the move of the whole one
    let data = Data::new("race-folder")?;
    data.put(&[".deleting-1/a"])?;
    let db = data.with(&[1])?;
    let folder = data.0.join("profiles/1");
    at("whole", move || {
        assert!(fs::create_dir(&folder).is_ok());
        assert!(fs::write(folder.join("new"), "x").is_ok());
    });
    sweep(&db, &data.folder(), true)?.committed();
    HOOK.set(None);
    assert_eq!(data.holds()?, ["1/a", "1/new"]);
    // a file, between the look and its move
    let data = Data::new("race-file")?;
    data.put(&[".deleting-1/a", "1/b"])?;
    let db = data.with(&[1])?;
    let file = data.0.join("profiles/1/a");
    let made = file.clone();
    at("file", move || {
        assert!(fs::write(made, "newer").is_ok());
    });
    sweep(&db, &data.folder(), true)?.committed();
    HOOK.set(None);
    assert_eq!(data.holds()?, ["1/a", "1/b"]);
    assert_eq!(fs::read_to_string(file)?, "newer");
    Ok(())
}

#[test]
fn folders_the_app_never_writes_are_never_swept_or_counted() -> Done {
    let data = Data::new("never")?;
    let odd = ["0", "007", "9223372036854775807", "99999999999999999999"];
    for name in odd {
        fs::create_dir_all(data.0.join("profiles").join(name))?;
    }
    let db = data.with(&[1])?;
    assert_eq!(sweep(&db, &data.folder(), true)?.committed(), 0);
    assert_eq!(given_out(&db)?, 1);
    for name in odd {
        assert!(data.0.join("profiles").join(name).is_dir(), "{name}");
    }
    db.execute_batch("INSERT INTO profiles DEFAULT VALUES")?;
    data.put(&["007/a"])?;
    assert_eq!(
        sweep(&db, &data.folder(), true).err(),
        Some(StoreError::Refused(Refusal::UnknownFolders(1)))
    );
    Ok(())
}

/// What the child does, on profile 1 of the data folder it is given
fn work(data: &Data, what: &str) -> Done {
    let db = data.db()?;
    db.execute_batch("BEGIN IMMEDIATE")?;
    if what == "sweep" {
        sweep(&db, &data.folder(), true)?.committed();
    } else if what == "saved sweep" {
        let gone = sweep(&db, &data.folder(), true)?;
        db.execute_batch("COMMIT")?;
        gone.committed();
    } else {
        let aside = delete_profile_folder(&db, &data.folder(), 1)?;
        db.execute("DELETE FROM profiles WHERE id = 1", [])?;
        db.execute_batch("COMMIT")?;
        aside.committed();
    }
    Ok(())
}

/// Starts the work in a process that ends at `step`
fn stopped(data: &Data, what: &str, step: &str) -> Done {
    let test = "profiles::tests::a_deletion_stopped_anywhere_is_ended_by_the_sweep";
    let status = own_binary(&[])?
        .args([test, "--exact"])
        .env(HERE, &data.0)
        .env(WORK, what)
        .env(STOP_AT, step)
        .status()?;
    assert_eq!(status.code(), Some(STOPPED), "{what} at {step}");
    Ok(())
}

#[test]
fn a_deletion_stopped_anywhere_is_ended_by_the_sweep() -> Done {
    if let Some(root) = std::env::var_os(HERE) {
        // not this folder's owner: the parent removes it
        let data = std::mem::ManuallyDrop::new(Data(PathBuf::from(root)));
        return work(&data, &std::env::var(WORK)?);
    }
    let swept = |data: &Data| -> Done {
        let db = data.db()?;
        db.execute_batch("BEGIN IMMEDIATE")?;
        let gone = sweep(&db, &data.folder(), true)?;
        db.execute_batch("COMMIT")?;
        gone.committed();
        Ok(())
    };
    let kept = ["1/journal/a", "1/uploads/3/b", "2/c"];
    let ready = |name: &str| -> Result<Data, Box<dyn Error>> {
        let data = Data::new(name)?;
        data.put(&kept)?;
        data.with(&[1, 2])?.execute_batch("COMMIT")?;
        Ok(data)
    };
    // before the commit: the profile is there, so its folder is put back
    let data = ready("stop-aside")?;
    stopped(&data, "delete", "aside")?;
    let aside = [".deleting-1/journal/a", ".deleting-1/uploads/3/b", "2/c"];
    assert_eq!(data.holds()?, aside);
    swept(&data)?;
    assert_eq!(data.holds()?, kept);
    // after it: the profile is gone, so its folder goes
    for step in ["committed", "one_gone"] {
        let data = ready(&format!("stop-{step}"))?;
        stopped(&data, "delete", step)?;
        swept(&data)?;
        assert_eq!(data.holds()?, ["2/c"], "{step}");
    }
    // the sweep saved, then stopped before it removed anything, or part way through
    for (step, held) in [("sweeping", 2), ("swept_one", 1)] {
        let data = ready(&format!("stop-{step}"))?;
        data.put(&["3/d", "4/e"])?;
        data.db()?.execute_batch(
            "INSERT INTO profiles(id) VALUES (3), (4); DELETE FROM profiles WHERE id > 2",
        )?;
        stopped(&data, "saved sweep", step)?;
        assert_eq!(data.holds()?.len(), kept.len() + held, "{step}");
        swept(&data)?;
        assert_eq!(data.holds()?, kept, "{step}");
    }
    // one folder half removed
    let data = ready("stop-half")?;
    data.put(&["3/d", "3/shut/e"])?;
    data.db()?
        .execute_batch("INSERT INTO profiles(id) VALUES (3); DELETE FROM profiles WHERE id = 3")?;
    let shut = data.0.join("profiles/3/shut");
    let mode = |mode| fs::set_permissions(&shut, fs::Permissions::from_mode(mode));
    mode(0o500)?;
    swept(&data)?;
    // root removes it whatever its mode
    if shut.exists() {
        assert!(data.0.join("profiles/3/shut/e").is_file());
        mode(0o700)?;
        swept(&data)?;
    }
    assert_eq!(data.holds()?, kept);
    // half put back, then ended by the next sweep
    let data = ready("stop-moved")?;
    stopped(&data, "delete", "aside")?;
    data.put(&["1/d"])?;
    stopped(&data, "sweep", "moved")?;
    assert_eq!(data.holds()?.len(), 4);
    swept(&data)?;
    assert_eq!(
        data.holds()?,
        ["1/d", "1/journal/a", "1/uploads/3/b", "2/c"]
    );
    Ok(())
}
