//! What needs the writer's own connection: a full disk, a transaction SQLite has ended by itself, and a profile's
//! folder moved with its rows

use std::error::Error;
use std::fs;
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::time::Duration;

use rusqlite::Connection;
use vault::key::Keyring;

use super::*;
use crate::error::StoreError;
use crate::files::HOOK;
use crate::gate::enter;
use crate::open::Options;
use crate::rows::ProfileId;
use crate::schema::Version;

type Done = Result<(), Box<dyn Error>>;
type Made<T> = Result<T, Box<dyn Error>>;

fn opened(test: &str) -> Made<(PathBuf, Store)> {
    let data = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../target/tmp/unit-tx")
        .join(test);
    if data.exists() {
        fs::remove_dir_all(&data)?;
    }
    fs::create_dir_all(&data)?;
    let key = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/data/recorded/key");
    let keys = Keyring::parse(&fs::read(key)?)?;
    let passed = enter(&data, None).map_err(StoreError::from)?;
    let store = Store::open(passed, keys, Options::server(0, Version::FIRST))?;
    Ok((data, store))
}

fn rows(store: &Store) -> Result<i64, StoreError> {
    store.read(|read| {
        Ok(read.db.query_row(
            "SELECT COUNT(*) FROM meta WHERE k GLOB 'made*'",
            [],
            |row| row.get(0),
        )?)
    })
}

#[test]
fn a_full_disk_is_full_not_damaged() -> Done {
    let (data, store) = opened("full")?;
    {
        let writer = store.writer.take(store.wait)?;
        let pages: i64 = writer
            .db
            .query_row("PRAGMA page_count", [], |row| row.get(0))?;
        writer.db.query_row(
            &format!("PRAGMA max_page_count = {}", pages + 2),
            [],
            |_| Ok(()),
        )?;
    }
    let long = "made up ".repeat(20_000);
    let full = store.write(
        |_| Ok::<_, StoreError>(()),
        |write| {
            write.meta_set("made.small", Some("1"))?;
            write.meta_set("made.long", Some(&long))
        },
    );
    let error = full.err().ok_or("saved")?;
    assert!(error.is_full(), "{error:?}");
    assert_eq!(rows(&store)?, 0);
    fs::remove_dir_all(data)?;
    Ok(())
}

#[test]
fn nothing_is_saved_on_its_own_once_the_transaction_has_ended_by_itself() -> Done {
    let (data, store) = opened("ended")?;
    let ran = Arc::new(Mutex::new(false));
    let hook = ran.clone();
    // as SQLite does on a full disk or a failed write, and a closure that goes on all the same
    let ended = store.write(
        |_| Ok::<_, StoreError>(()),
        |write| {
            write.meta_set("made.one", Some("1"))?;
            write.after_commit(move || {
                if let Ok(mut ran) = hook.lock() {
                    *ran = true;
                }
            });
            write.db.execute_batch("ROLLBACK")?;
            assert!(write.meta_set("made.two", Some("2")).is_err());
            assert!(write.meta_set("made.two", None).is_err());
            assert!(write.meta_sealed_set("made.two", Some("2")).is_err());
            assert!(write.bump(ProfileId(1)).is_err());
            assert!(write.delete_profile_folder(ProfileId(1)).is_err());
            Ok(())
        },
    );
    assert!(ended.is_err());
    assert_eq!(rows(&store)?, 0);
    assert_eq!(ran.lock().map(|ran| *ran).ok(), Some(false));
    fs::remove_dir_all(data)?;
    Ok(())
}

/// A store with profiles 1 and 2, profile 1 with a file
fn with_profiles(test: &str) -> Made<(PathBuf, Store)> {
    let (data, store) = opened(test)?;
    Connection::open(data.join("sanguity.db"))?.execute_batch(
        "INSERT INTO profiles(id, name, created) VALUES(1, 'Made Up', 0), (2, 'Also', 0)",
    )?;
    fs::create_dir_all(data.join("profiles/1"))?;
    fs::write(data.join("profiles/1/a"), "made up")?;
    Ok((data, store))
}

fn delete(write: &Write<'_>) -> Result<(), StoreError> {
    write.delete_profile_folder(ProfileId(1))?;
    write.db.execute("DELETE FROM profiles WHERE id = 1", [])?;
    Ok(())
}

fn there(data: &Path) -> (bool, bool) {
    (
        data.join("profiles/1/a").exists(),
        data.join("profiles/.deleting-1").exists(),
    )
}

#[test]
fn a_profiles_folder_goes_once_its_deletion_is_saved() -> Done {
    let (data, store) = with_profiles("goes")?;
    let at = data.clone();
    store.write(
        |_| Ok::<_, StoreError>(()),
        |write| {
            delete(write)?;
            assert_eq!(there(&at), (false, true));
            Ok(())
        },
    )?;
    assert_eq!(there(&data), (false, false));
    fs::remove_dir_all(data)?;
    Ok(())
}

/// Notes, as a folder is put back, whether another could write then
fn watch_put_back(data: &Path) -> Arc<Mutex<Vec<bool>>> {
    let seen = Arc::new(Mutex::new(Vec::new()));
    let (note, database) = (seen.clone(), data.join("sanguity.db"));
    HOOK.set(Some(Box::new(move |step| {
        if step == "whole" {
            let locked = Connection::open(&database).is_ok_and(|db| {
                db.busy_timeout(Duration::ZERO).is_ok()
                    && db.execute_batch("BEGIN IMMEDIATE").is_err()
            });
            if let Ok(mut seen) = note.lock() {
                seen.push(locked);
            }
        }
    })));
    seen
}

#[test]
fn a_folder_is_put_back_while_the_write_lock_is_still_held() -> Done {
    let (data, store) = with_profiles("back")?;
    let seen = watch_put_back(&data);
    // an error
    let failed = store.write(
        |_| Ok(()),
        |write| {
            delete(write)?;
            Err::<(), _>(StoreError::Constraint)
        },
    );
    assert!(failed.is_err());
    assert_eq!(there(&data), (true, false));
    // a panic
    let panicked = catch_unwind(AssertUnwindSafe(|| {
        store.write(
            |_| Ok::<_, StoreError>(()),
            |write| -> Result<(), StoreError> {
                delete(write)?;
                panic!("made up")
            },
        )
    }));
    assert!(panicked.is_err());
    assert_eq!(there(&data), (true, false));
    // a commit that fails: a row points at nothing, which is asked only then
    let uncommitted = store.write(
        |_| Ok::<_, StoreError>(()),
        |write| {
            write.db.execute_batch("PRAGMA defer_foreign_keys=ON")?;
            delete(write)?;
            write.db.execute(
                "INSERT INTO memberships(user_id, profile_id, role) VALUES(9, 9, 'owner')",
                [],
            )?;
            Ok(())
        },
    );
    assert_eq!(uncommitted.err(), Some(StoreError::Constraint));
    assert_eq!(there(&data), (true, false));
    // and a folder moved for a profile whose row stays
    let kept = store.write(
        |_| Ok::<_, StoreError>(()),
        |write| write.delete_profile_folder(ProfileId(1)),
    );
    assert_eq!(kept.err(), Some(StoreError::Constraint));
    assert_eq!(there(&data), (true, false));
    HOOK.set(None);
    let seen = seen.lock().map_err(|_| "poisoned")?.clone();
    assert_eq!(seen, [true; 4]);
    fs::remove_dir_all(data)?;
    Ok(())
}

#[test]
fn a_statement_of_any_kind_that_changes_a_row_touches_a_write() -> Done {
    let (_, store) = opened("touched")?;
    let all = |sql: &str| {
        store.write(
            |_| Ok::<_, StoreError>(()),
            |w| {
                assert!(w.untouched(), "{sql}");
                w.db()?.execute_batch(sql)?;
                Ok::<_, StoreError>(!w.untouched())
            },
        )
    };
    let add = "INSERT INTO meta(k, v) VALUES('made', '1')";
    for sql in [
        add,
        "UPDATE meta SET v = '1' WHERE k = 'made'",
        "REPLACE INTO meta(k, v) VALUES('made', '2')",
        "DELETE FROM meta WHERE k = 'made'",
        add,
        // every row at once
        "DELETE FROM meta",
        add,
        "SAVEPOINT s; DELETE FROM meta WHERE k = 'made'; ROLLBACK TO s",
    ] {
        assert!(all(sql)?.value, "{sql}");
    }
    assert!(!all("SELECT COUNT(*) FROM meta")?.value);
    assert!(!all("UPDATE meta SET v = '1' WHERE k = 'none'")?.value);
    Ok(())
}

/// A write that puts a row in `meta` and then does `steps`
fn with_steps(store: &Store, steps: impl FnOnce(&Write<'_>)) -> Result<Saved<()>, StoreError> {
    store.write(
        |_| Ok::<_, StoreError>(()),
        |w| {
            w.db()?
                .execute_batch("INSERT INTO meta(k, v) VALUES('made', '1')")?;
            steps(w);
            Ok::<_, StoreError>(())
        },
    )
}

#[test]
fn a_write_that_is_still_owed_a_step_is_not_saved() -> Done {
    let (_, store) = opened("owed")?;
    let ran = Arc::new(Mutex::new(0));
    let heard = ran.clone();
    let owed = with_steps(&store, |w| {
        w.owe("made");
        w.after_commit(move || *heard.lock().unwrap() += 1);
    });
    assert!(matches!(owed, Err(StoreError::Sql { .. })), "{owed:?}");
    assert_eq!((rows(&store)?, *ran.lock().unwrap()), (0, 0));
    // one step of two done, and another's
    for other in ["made", "another"] {
        let owed = with_steps(&store, |w| {
            w.owe("made");
            w.owe(other);
            w.paid("made");
        });
        assert!(owed.is_err(), "{other}");
        assert_eq!(rows(&store)?, 0);
    }
    // what is paid under another word pays for nothing here
    let owed = with_steps(&store, |w| {
        w.owe("made");
        w.paid("another");
    });
    assert!(owed.is_err());
    // a step that was never owed pays for nothing
    let owed = with_steps(&store, |w| {
        w.paid("made");
        w.owe("made");
    });
    assert!(owed.is_err());
    with_steps(&store, |w| {
        w.owe("made");
        w.owe("made");
        w.paid("made");
        w.paid("made");
    })?;
    assert_eq!(rows(&store)?, 1);
    Ok(())
}

#[test]
fn a_trial_write_ends_well_only_where_the_write_would_be_saved() -> Done {
    let (_, store) = opened("tried")?;
    let mut copy = store.copied()?;
    let mut tried = |steps: &dyn Fn(&Write<'_>)| {
        copy.write(
            |_| Ok::<_, StoreError>(()),
            |w| {
                steps(w);
                Ok::<_, StoreError>(())
            },
        )
    };
    let spoilt = tried(&|w| w.spoil());
    assert!(matches!(spoilt, Err(StoreError::Sql { .. })), "{spoilt:?}");
    let owed = tried(&|w| w.owe("made"));
    assert!(matches!(owed, Err(StoreError::Sql { .. })), "{owed:?}");
    tried(&|w| {
        w.owe("made");
        w.paid("made");
    })?;
    Ok(())
}
