//! Without the lock, what is read counts only if the database's files stayed as they were

use std::error::Error;
use std::fs;
use std::path::PathBuf;

use rusqlite::Connection;

use crate::error::Refusal;
use crate::schema::{Version, create};

use super::{Door, Moment, enter_with, unchanged};

/// A new database in a folder of `test`'s own, with nothing sealed and no `app.lock`
fn settled(test: &str) -> Result<PathBuf, Box<dyn Error>> {
    let folder = std::env::temp_dir().join(format!("store-{test}-{}", std::process::id()));
    if folder.exists() {
        fs::remove_dir_all(&folder)?;
    }
    fs::create_dir_all(&folder)?;
    create(
        &Connection::open(folder.join("sanguity.db"))?,
        0,
        &Version::FIRST,
    )?;
    Ok(folder)
}

#[test]
fn the_look_under_the_lock_is_the_one_taken() -> Result<(), Box<dyn Error>> {
    let folder = settled("between")?;
    let got = enter_with(&folder, None, Door::Server, |moment| {
        if moment == Moment::Looked
            && let Ok(db) = Connection::open(folder.join("sanguity.db"))
        {
            db.execute("DELETE FROM meta WHERE k='ready_for_0.5.0'", [])
                .ok();
        }
    });
    assert_eq!(got.err(), Some(Refusal::NotSettled));
    fs::remove_dir_all(&folder)?;
    Ok(())
}

/// Without the lock and under it: a command of 0.4.2 opens the database without asking for `app.lock`
#[test]
fn a_change_during_a_look_is_busy() -> Result<(), Box<dyn Error>> {
    for locked in [false, true] {
        let folder = settled(if locked { "during_locked" } else { "during" })?;
        if locked {
            fs::write(folder.join("app.lock"), b"")?;
        }
        let got = enter_with(&folder, None, Door::Server, |moment| {
            if moment == Moment::Read {
                fs::write(folder.join("sanguity.db-shm"), b"made up").ok();
            }
        });
        assert_eq!(got.err(), Some(Refusal::Busy), "{locked}");
        assert_eq!(folder.join("app.lock").exists(), locked);
        fs::remove_dir_all(&folder)?;
    }
    Ok(())
}

#[test]
fn a_change_while_looking_is_busy() -> Result<(), Box<dyn Error>> {
    let folder = std::env::temp_dir().join(format!("store-unchanged-{}", std::process::id()));
    if folder.exists() {
        fs::remove_dir_all(&folder)?;
    }
    fs::create_dir_all(&folder)?;
    assert_eq!(unchanged(&folder, || Ok(1)), Ok(1));
    for name in [
        "sanguity.db",
        "sanguity.db-wal",
        "sanguity.db-shm",
        "sanguity.db-journal",
    ] {
        // made, grown and removed, whatever the answer would have been
        let path = folder.join(name);
        let made = unchanged(&folder, || Ok(fs::write(&path, b"1").is_ok()));
        assert_eq!(made, Err(Refusal::Busy), "{name}");
        let grown: Result<(), _> = unchanged(&folder, || {
            fs::write(&path, b"12").ok();
            Err(Refusal::Damaged)
        });
        assert_eq!(grown, Err(Refusal::Busy), "{name}");
        let removed = unchanged(&folder, || Ok(fs::remove_file(&path).is_ok()));
        assert_eq!(removed, Err(Refusal::Busy), "{name}");
    }
    fs::remove_dir_all(&folder)?;
    Ok(())
}
