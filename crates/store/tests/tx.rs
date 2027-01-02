//! Reads and writes: what is saved together, who waits for whom, and what is left where one fails

use std::error::Error;
use std::fs;
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::path::{Path, PathBuf};
use std::sync::mpsc;
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

use rusqlite::Connection;
use store::error::StoreError;
use store::gate::enter;
use store::open::{Options, Store};
use store::rows::ProfileId;
use store::rows::people::profiles;
use store::schema::{Strictness, Version};
use store::tx::Write;
use vault::key::Keyring;

type Done = Result<(), Box<dyn Error>>;
type Made<T> = Result<T, Box<dyn Error>>;

const AT: i64 = 1_794_744_000;

/// An empty folder of `test`'s own
fn scratch(test: &str) -> Made<PathBuf> {
    let folder = Path::new(env!("CARGO_TARGET_TMPDIR")).join(test);
    if folder.exists() {
        fs::remove_dir_all(&folder)?;
    }
    fs::create_dir_all(&folder)?;
    Ok(folder)
}

fn keys() -> Made<Keyring> {
    let key = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/data/recorded/key");
    Ok(Keyring::parse(&fs::read(key)?)?)
}

fn open(data: &Path, options: Options) -> Made<Store> {
    let passed = enter(data, None).map_err(StoreError::from)?;
    Ok(Store::open(passed, keys()?, options)?)
}

fn new_store(test: &str, options: Options) -> Made<(PathBuf, Store)> {
    let data = scratch(test)?;
    let store = open(&data, options)?;
    Ok((data, store))
}

/// A connection of another program's, which waits for nothing
fn other(data: &Path) -> Made<Connection> {
    let db = Connection::open(data.join("sanguity.db"))?;
    db.busy_timeout(Duration::ZERO)?;
    Ok(db)
}

fn with_wait(wait: Duration) -> Options {
    Options {
        wait,
        ..Options::server(AT, Version::FIRST)
    }
}

fn set(store: &Store, key: &str, value: &str) -> Result<bool, StoreError> {
    let saved = store.write(
        |_| Ok::<_, StoreError>(()),
        |write| write.meta_set(key, Some(value)),
    )?;
    Ok(saved.changed)
}

fn get(store: &Store, key: &str) -> Result<Option<String>, StoreError> {
    store.read(|read| read.meta(key))
}

#[test]
fn the_wait_is_10_and_30() {
    let (server, phone) = (
        Options::server(AT, Version::FIRST),
        Options::phone(AT, Version::FIRST),
    );
    assert_eq!(server.wait, Duration::from_secs(10));
    assert_eq!(phone.wait, Duration::from_secs(30));
    assert_eq!((server.readers, phone.readers), (4, 1));
    assert_eq!((server.full_sync, phone.full_sync), (false, true));
    assert_eq!(
        (server.strict, phone.strict),
        (Strictness::Server, Strictness::Phone)
    );
    assert_eq!((server.now, phone.now), (AT, AT));
}

#[test]
fn a_spoilt_write_saves_nothing() -> Done {
    let (_, store) = new_store("tx_spoilt", Options::server(AT, Version::FIRST))?;
    let ran = std::sync::Arc::new(std::sync::atomic::AtomicBool::new(false));
    let told = std::sync::Arc::clone(&ran);
    let saved = store.write(
        |_| Ok::<_, StoreError>(()),
        |write| {
            write.meta_set("changed", Some("1"))?;
            write.after_commit(move || told.store(true, std::sync::atomic::Ordering::SeqCst));
            write.spoil();
            Ok(())
        },
    );
    assert!(matches!(saved, Err(StoreError::Sql { .. })));
    assert_eq!(get(&store, "changed")?, None);
    assert!(!ran.load(std::sync::atomic::Ordering::SeqCst));
    // the next write is as any other
    assert!(set(&store, "changed", "2")?);
    Ok(())
}

#[test]
fn a_profile_s_file_is_one_in_its_folder() -> Done {
    let (data, store) = new_store("tx_profile_file", Options::server(AT, Version::FIRST))?;
    let folder = store.folder();
    let own = folder.profile(1).join("uploads/1");
    fs::create_dir_all(&own)?;
    fs::create_dir_all(folder.profile(2))?;
    fs::write(own.join("a"), "made up")?;
    fs::write(folder.profile(2).join("b"), "made up")?;
    fs::write(data.join("c"), "made up")?;
    std::os::unix::fs::symlink(data.join("c"), own.join("out"))?;
    std::os::unix::fs::symlink(own.join("a"), own.join("in"))?;
    let real = fs::canonicalize(own.join("a"))?;
    for name in ["a", "in", "../1/a"] {
        let file = folder.file(1, &own.join(name)).ok_or("the file")?;
        assert_eq!((file.profile(), file.path()), (1, real.as_path()), "{name}");
    }
    let others = folder.profile(2).join("b");
    for path in [
        own.join("out"),
        own.join("none"),
        own.clone(),
        others,
        own.join("../../../c"),
    ] {
        assert!(folder.file(1, &path).is_none(), "{path:?}");
    }
    Ok(())
}

#[test]
fn may_is_asked_under_the_lock() -> Done {
    let (data, store) = new_store("tx_may", Options::server(AT, Version::FIRST))?;
    set(&store, "access", "yes")?;
    // the request is let in, and the access is taken away before it writes
    assert_eq!(get(&store, "access")?.as_deref(), Some("yes"));
    let other = other(&data)?;
    other.execute("UPDATE meta SET v = 'no' WHERE k = 'access'", [])?;
    let mut ran = false;
    let refused = store.write(
        |read| {
            // nobody else writes from here to the end
            assert!(other.execute_batch("BEGIN IMMEDIATE").is_err());
            match read.meta("access")?.as_deref() {
                Some("yes") => Ok(()),
                _ => Err(StoreError::ReadOnly),
            }
        },
        |write| {
            ran = true;
            write.meta_set("changed", Some("1"))
        },
    );
    assert_eq!(refused.err(), Some(StoreError::ReadOnly));
    assert!(!ran);
    assert_eq!(get(&store, "changed")?, None);
    other.execute_batch("BEGIN IMMEDIATE; ROLLBACK")?;
    Ok(())
}

#[test]
fn a_write_says_whether_it_changed_a_row() -> Done {
    let (_, store) = new_store("tx_changed", Options::server(AT, Version::FIRST))?;
    let saved = store.write(|_| Ok::<_, StoreError>(()), |write| write.meta("a"))?;
    assert_eq!((saved.value, saved.changed), (None, false));
    assert!(set(&store, "a", "1")?);
    let gone = store.write(
        |_| Ok::<_, StoreError>(()),
        |write| write.meta_set("nothing", None),
    )?;
    assert!(!gone.changed);
    Ok(())
}

#[test]
fn after_commit_runs_in_order_and_only_when_saved() -> Done {
    let (data, store) = new_store("tx_after", Options::server(AT, Version::FIRST))?;
    let ran = Arc::new(Mutex::new(Vec::new()));
    let (one, two) = (ran.clone(), ran.clone());
    let seen = data.clone();
    store.write(
        |_| Ok::<_, StoreError>(()),
        |write| {
            write.after_commit(move || {
                // saved already: another program reads it
                let found = other(&seen).ok().and_then(|db| {
                    db.query_row("SELECT v FROM meta WHERE k = 'a'", [], |row| {
                        row.get::<_, String>(0)
                    })
                    .ok()
                });
                if let Ok(mut ran) = one.lock() {
                    ran.push(format!("one {found:?}"));
                }
            });
            write.meta_set("a", Some("1"))?;
            write.after_commit(move || {
                if let Ok(mut ran) = two.lock() {
                    ran.push("two".to_owned());
                }
            });
            assert!(ran.lock().is_ok_and(|ran| ran.is_empty()));
            Ok(())
        },
    )?;
    let said: Vec<String> = ran.lock().map_err(|_| "poisoned")?.clone();
    assert_eq!(said, ["one Some(\"1\")", "two"]);
    let three = ran.clone();
    let failed = store.write(
        |_| Ok(()),
        |write| {
            write.after_commit(move || {
                if let Ok(mut ran) = three.lock() {
                    ran.push("three".to_owned());
                }
            });
            Err::<(), _>(StoreError::Constraint)
        },
    );
    assert!(failed.is_err());
    assert_eq!(ran.lock().map_err(|_| "poisoned")?.len(), 2);
    Ok(())
}

#[test]
fn a_panic_after_a_commit_stops_no_other_and_the_change_is_saved() -> Done {
    let (_, store) = new_store("tx_hook_panics", Options::server(AT, Version::FIRST))?;
    let ran = Arc::new(Mutex::new(Vec::new()));
    let (one, three) = (ran.clone(), ran.clone());
    let saved = store.write(
        |_| Ok::<_, StoreError>(()),
        |write| {
            write.after_commit(move || {
                if let Ok(mut ran) = one.lock() {
                    ran.push(1);
                }
            });
            write.after_commit(|| panic!("made-up record text"));
            write.after_commit(move || {
                if let Ok(mut ran) = three.lock() {
                    ran.push(3);
                }
            });
            write.meta_set("a", Some("1"))?;
            Ok(7)
        },
    )?;
    assert_eq!(
        (saved.value, saved.changed, saved.hook_failed),
        (7, true, true)
    );
    assert_eq!(
        format!("{saved:?}"),
        "Saved { changed: true, hook_failed: true }"
    );
    assert_eq!(*ran.lock().map_err(|_| "poisoned")?, [1, 3]);
    assert_eq!(get(&store, "a")?.as_deref(), Some("1"));
    let next = store.write(
        |_| Ok::<_, StoreError>(()),
        |write| {
            write.after_commit(|| {});
            Ok(())
        },
    )?;
    assert!(!next.hook_failed);
    Ok(())
}

#[test]
fn what_runs_after_a_commit_may_write_again() -> Done {
    let (_, store) = new_store("tx_after_writes", with_wait(Duration::from_millis(50)))?;
    let store = Arc::new(store);
    let again = store.clone();
    store.write(
        |_| Ok::<_, StoreError>(()),
        |write| {
            write.after_commit(move || {
                set(&again, "b", "2").ok();
            });
            Ok(())
        },
    )?;
    assert_eq!(get(&store, "b")?.as_deref(), Some("2"));
    Ok(())
}

#[test]
fn an_error_or_a_panic_in_a_closure_rolls_back() -> Done {
    let (data, store) = new_store("tx_rolls_back", Options::server(AT, Version::FIRST))?;
    let failed = store.write(
        |_| Ok(()),
        |write| {
            write.meta_set("a", Some("1"))?;
            Err::<(), _>(StoreError::Constraint)
        },
    );
    assert_eq!(failed.err(), Some(StoreError::Constraint));
    let panicked = catch_unwind(AssertUnwindSafe(|| {
        store.write(
            |_| Ok::<_, StoreError>(()),
            |write| -> Result<(), StoreError> {
                write.meta_set("a", Some("1"))?;
                panic!("made up")
            },
        )
    }));
    assert!(panicked.is_err());
    let may_panicked = catch_unwind(AssertUnwindSafe(|| {
        store.write(
            |_| -> Result<(), StoreError> { panic!("made up") },
            |_| Ok(()),
        )
    }));
    assert!(may_panicked.is_err());
    // nothing saved, nothing held
    assert_eq!(get(&store, "a")?, None);
    other(&data)?.execute_batch("BEGIN IMMEDIATE; ROLLBACK")?;
    assert!(set(&store, "b", "2")?);
    // nor by a read that fails or panics, more times than there are connections
    for _ in 0..8 {
        let failed = store.read(|_| Err::<(), _>(StoreError::Constraint));
        assert!(failed.is_err());
        let panicked = catch_unwind(AssertUnwindSafe(|| {
            store.read(|read| -> Result<(), StoreError> {
                read.meta("b")?;
                panic!("made up")
            })
        }));
        assert!(panicked.is_err());
    }
    set(&store, "b", "3")?;
    assert_eq!(get(&store, "b")?.as_deref(), Some("3"));
    Ok(())
}

#[test]
fn a_reader_sees_one_moment() -> Done {
    let (_, store) = new_store("tx_one_moment", Options::server(AT, Version::FIRST))?;
    set(&store, "a", "1")?;
    store.read(|read| {
        assert_eq!(read.meta("a")?.as_deref(), Some("1"));
        set(&store, "a", "2")?;
        set(&store, "new", "2")?;
        assert_eq!(read.meta("a")?.as_deref(), Some("1"));
        assert_eq!(read.meta("new")?, None);
        Ok::<_, StoreError>(())
    })?;
    assert_eq!(get(&store, "a")?.as_deref(), Some("2"));
    Ok(())
}

#[test]
fn readers_go_on_while_one_writes() -> Done {
    let (_, store) = new_store("tx_readers", with_wait(Duration::from_secs(1)))?;
    set(&store, "a", "1")?;
    store.write(
        |_| Ok::<_, StoreError>(()),
        |write| {
            write.meta_set("a", Some("2"))?;
            assert_eq!(write.meta("a")?.as_deref(), Some("2"));
            let seen = thread::scope(|scope| scope.spawn(|| get(&store, "a")).join());
            assert_eq!(seen.ok(), Some(Ok(Some("1".to_owned()))));
            // and from the writer's own thread
            assert_eq!(get(&store, "a")?.as_deref(), Some("1"));
            Ok(())
        },
    )?;
    Ok(())
}

#[test]
fn a_write_inside_a_write_is_busy_at_once() -> Done {
    let (_, store) = new_store("tx_nested", with_wait(Duration::from_secs(600)))?;
    let started = Instant::now();
    store.write(
        |_| Ok::<_, StoreError>(()),
        |_| {
            assert_eq!(set(&store, "a", "1"), Err(StoreError::Busy));
            Ok(())
        },
    )?;
    assert!(started.elapsed() < Duration::from_secs(60));
    assert!(set(&store, "a", "1")?);
    Ok(())
}

#[test]
fn a_read_with_no_connection_left_for_its_thread_is_busy_at_once() -> Done {
    let mut options = Options::phone(AT, Version::FIRST);
    options.wait = Duration::from_secs(600);
    let (_, store) = new_store("tx_nested_read", options)?;
    let started = Instant::now();
    store.read(|_| {
        assert_eq!(get(&store, "a"), Err(StoreError::Busy));
        assert_eq!(store.copied().map(|_| ()), Err(StoreError::Busy));
        // a write has its own connection
        set(&store, "a", "1")?;
        Ok::<_, StoreError>(())
    })?;
    assert!(started.elapsed() < Duration::from_secs(60));
    assert_eq!(get(&store, "a")?.as_deref(), Some("1"));
    Ok(())
}

#[test]
fn another_threads_write_is_waited_for_and_then_busy() -> Done {
    let (_, store) = new_store("tx_waits", with_wait(Duration::from_millis(100)))?;
    // a thread that has written before waits like any other
    set(&store, "before", "1")?;
    let (held, holds) = mpsc::channel();
    let (release, released) = mpsc::channel::<()>();
    thread::scope(|scope| {
        let store = &store;
        let first = scope.spawn(move || {
            store.write(
                |_| Ok::<_, StoreError>(()),
                |write| {
                    held.send(()).ok();
                    released.recv().ok();
                    write.meta_set("first", Some("1"))
                },
            )
        });
        holds.recv()?;
        let started = Instant::now();
        assert_eq!(set(store, "second", "2"), Err(StoreError::Busy));
        assert!(started.elapsed() >= Duration::from_millis(100));
        release.send(())?;
        assert!(first.join().is_ok_and(|saved| saved.is_ok()));
        Ok::<_, Box<dyn std::error::Error>>(())
    })?;
    assert_eq!(get(&store, "second")?, None);
    assert!(set(&store, "second", "2")?);
    Ok(())
}

#[test]
fn another_programs_write_is_busy() -> Done {
    let (data, store) = new_store("tx_other_program", with_wait(Duration::from_millis(50)))?;
    let other = other(&data)?;
    other.execute_batch("BEGIN IMMEDIATE")?;
    let mut ran = false;
    let busy = store.write(
        |_| {
            ran = true;
            Ok::<_, StoreError>(())
        },
        |_| Ok(()),
    );
    assert_eq!(busy.err(), Some(StoreError::Busy));
    assert!(!ran);
    assert_eq!(get(&store, "a")?, None);
    other.execute_batch("ROLLBACK")?;
    assert!(set(&store, "a", "1")?);
    Ok(())
}

fn rev(data: &Path) -> Made<i64> {
    let count = "SELECT records_rev FROM profiles WHERE id = 1";
    Ok(other(data)?.query_row(count, [], |row| row.get(0))?)
}

fn add_profile(data: &Path) -> Done {
    other(data)?.execute(
        "INSERT INTO profiles(id, name, created) VALUES(1, 'Made Up', 0)",
        [],
    )?;
    Ok(())
}

#[test]
fn bump_is_undone_with_its_transaction() -> Done {
    let (data, store) = new_store("tx_bump", Options::server(AT, Version::FIRST))?;
    add_profile(&data)?;
    let saved = store.write(
        |_| Ok::<_, StoreError>(()),
        |write| write.bump(ProfileId(1)),
    )?;
    assert_eq!((saved.value, saved.changed), (1, true));
    assert_eq!(rev(&data)?, 1);
    let failed = store.write(
        |_| Ok(()),
        |write| {
            assert_eq!(write.bump(ProfileId(1))?, 2);
            Err::<(), _>(StoreError::Constraint)
        },
    );
    assert!(failed.is_err());
    assert_eq!(rev(&data)?, 1);
    // no such profile: nothing to say has changed
    let none = store.write(
        |_| Ok::<_, StoreError>(()),
        |write| write.bump(ProfileId(2)),
    );
    assert_eq!(none.err(), Some(StoreError::Sql { code: 12 }));
    Ok(())
}

#[test]
fn a_count_that_is_no_number_names_its_column() -> Done {
    let (data, store) = new_store("tx_bump_type", Options::server(AT, Version::FIRST))?;
    add_profile(&data)?;
    other(&data)?.execute(
        "UPDATE profiles SET records_rev = 9223372036854775807 WHERE id = 1",
        [],
    )?;
    let failed = store.write(
        |_| Ok::<_, StoreError>(()),
        |write| write.bump(ProfileId(1)),
    );
    let body = StoreError::Body {
        table: "profiles",
        column: "records_rev",
    };
    assert_eq!(failed.err(), Some(body));
    Ok(())
}

#[test]
fn deleted_text_is_not_in_the_file() -> Done {
    let (data, store) = new_store("tx_deleted", Options::server(AT, Version::FIRST))?;
    let secret = "made-up-text-that-must-go";
    set(&store, "a", &secret.repeat(400))?;
    store.write(
        |_| Ok::<_, StoreError>(()),
        |write| write.meta_set("a", None),
    )?;
    // checkpointed as the last connection closes
    drop(store);
    assert!(!data.join("sanguity.db-wal").exists());
    let bytes = fs::read(data.join("sanguity.db"))?;
    let found = bytes
        .windows(secret.len())
        .any(|window| window == secret.as_bytes());
    assert!(!found);
    Ok(())
}

#[test]
fn a_copy_is_one_moment_and_no_writer_waits_for_it() -> Done {
    let (_, store) = new_store("tx_copy", with_wait(Duration::from_millis(100)))?;
    set(&store, "a", "1")?;
    let copy = store.copied()?;
    set(&store, "a", "2")?;
    copy.read(|read| {
        assert_eq!(read.meta("a")?.as_deref(), Some("1"));
        set(&store, "a", "3")?;
        Ok::<_, StoreError>(())
    })?;
    // the copy is whole without the database
    drop(store);
    let kept = copy.read(|read| read.meta("a"))?;
    assert_eq!(kept.as_deref(), Some("1"));
    assert_eq!(format!("{copy:?}"), "Copy");
    Ok(())
}

#[test]
fn a_copy_larger_than_what_stays_in_memory_is_whole() -> Done {
    let (_, store) = new_store("tx_copy_large", Options::server(AT, Version::FIRST))?;
    let long = "made up ".repeat(3 << 20);
    set(&store, "a", &long)?;
    let copy = store.copied()?;
    assert!(copy.read(|read| read.meta("a"))? == Some(long));
    Ok(())
}

#[test]
fn a_store_says_nothing_of_itself() -> Done {
    fn shared<T: Send + Sync>() {}
    shared::<Store>();
    let (_, store) = new_store("tx_debug", Options::server(AT, Version::FIRST))?;
    assert_eq!(format!("{store:?}"), "Store");
    let saved = store.write(
        |_| Ok::<_, StoreError>(()),
        |_| Ok("made-up record text".to_owned()),
    )?;
    assert_eq!(
        format!("{saved:?}"),
        "Saved { changed: false, hook_failed: false }"
    );
    Ok(())
}

#[test]
fn a_file_to_be_removed_goes_only_once_the_write_is_saved() -> Done {
    let (data, store) = new_store("remove_after", Options::server(0, Version::FIRST))?;
    let path = data.join("made-up");
    fs::write(&path, "made up")?;
    let may = |_: &store::tx::Read<'_>| Ok::<_, StoreError>(());
    let failed = store.write(may, |write| {
        write.remove_after(&path);
        Err::<(), _>(StoreError::Full)
    });
    assert!(failed.is_err() && path.exists());
    store.write(may, |write| {
        write.remove_after(&path);
        assert!(path.exists());
        write.meta_set("made_up", Some("x"))
    })?;
    assert!(!path.exists());
    // one that is gone already is no failure
    let saved = store.write(may, |write| {
        write.remove_after(&path);
        Ok::<_, StoreError>(())
    })?;
    assert!(!saved.hook_failed);
    Ok(())
}

#[test]
fn the_store_gives_the_keys_it_was_opened_with() -> Done {
    let (data, store) = new_store("keys", with_wait(Duration::ZERO))?;
    let file = data.join("sealed");
    vault::stream::write_file(&file, &keys()?, b"made up")?;
    assert_eq!(
        store::files::open_sealed(&file, store.keys(), 100)?,
        b"made up"
    );
    Ok(())
}

/// What one write does
type Change = dyn Fn(&Write<'_>) -> Result<(), StoreError>;

#[test]
fn a_write_is_untouched_until_it_changes_a_row() -> Done {
    let (_, store) = new_store("untouched", Options::server(AT, Version::FIRST))?;
    let write = |f: &dyn Fn(&Write<'_>) -> Result<(), StoreError>| {
        store.write(
            |_| Ok::<_, StoreError>(()),
            |w| {
                assert!(w.untouched());
                f(w)
            },
        )
    };
    // what only reads, and a change that finds nothing to change
    write(&|w| {
        assert_eq!(w.meta("made")?, None);
        w.meta_set("made", None)?;
        assert!(w.untouched());
        Ok(())
    })?;
    let profile = profiles::New {
        name: "Made up",
        created: AT,
        linked_build: 0,
        build_mtime: None,
        watch_file: None,
        records_rev: 0,
        settings_seeded: 1,
        uid: None,
    };
    write(&|w| {
        profiles::insert(w, &profile)?;
        assert!(!w.untouched());
        Ok(())
    })?;
    let changes: [&Change; 4] = [
        &|w| w.meta_set("made", Some("up")),
        &|w| w.bump(ProfileId(1)).map(drop),
        &|w| {
            let change = [profiles::Change::Name("Other")];
            profiles::update(w, ProfileId(1), &change).map(drop)
        },
        &|w| profiles::delete(w, ProfileId(1)).map(drop),
    ];
    for change in changes {
        write(&|w| {
            change(w)?;
            assert!(!w.untouched());
            Ok(())
        })?;
    }
    Ok(())
}

#[test]
fn a_read_says_whether_the_store_is_a_phone_s() -> Done {
    for (test, options, of_a_phone) in [
        ("of_a_server", Options::server(AT, Version::FIRST), false),
        ("of_a_phone", Options::phone(AT, Version::FIRST), true),
    ] {
        let (_, store) = new_store(test, options)?;
        let read = store.read(|r| Ok::<_, StoreError>(r.of_a_phone()))?;
        let write = store.write(|_| Ok(()), |w| Ok::<_, StoreError>(w.of_a_phone()))?;
        assert_eq!((read, write.value), (of_a_phone, of_a_phone));
        let mut copy = store.copied()?;
        let read = copy.read(|r| Ok::<_, StoreError>(r.of_a_phone()))?;
        let write = copy.write(|_| Ok(()), |w| Ok::<_, StoreError>(w.of_a_phone()))?;
        assert_eq!((read, write), (of_a_phone, of_a_phone));
    }
    Ok(())
}
