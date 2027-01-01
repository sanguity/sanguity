//! A phone's database: opened with the key it is handed, mended, moved with its folder, and one that came from a backup
//! refused where it isn't a phone's own (the successor of `tests/test_phone_restore.py`; its words are the app's)

mod utf16;

use std::error::Error;
use std::fs;
use std::path::{Path, PathBuf};
use std::time::Duration;

use rusqlite::{Connection, params};
use store::error::{Refusal, StoreError};
use store::files::Folder;
use store::gate::{Look, enter};
use store::open::{Options, Store};
use store::phone::{self, Mended, Unsound, follow_folder, make_ready, mend_indexes, moved, sound};
use store::reseal::pepper;
use store::schema::Version;
use store::tx::{Read, Write};
use vault::key::{DataKey, Keyring};
use vault::seal::{open_field, seal_field};

type Done = Result<(), Box<dyn Error>>;
type Made<T> = Result<T, Box<dyn Error>>;

/// More than any database of these tests is asked for
const MINUTE: Duration = Duration::from_secs(60);

fn key() -> DataKey {
    DataKey::from_bytes([7; 32])
}

fn keys() -> Made<Keyring> {
    Ok(Keyring::handed_over(vec![key()])?)
}

fn scratch(test: &str) -> Made<PathBuf> {
    let folder = Path::new(env!("CARGO_TARGET_TMPDIR"))
        .join("phone")
        .join(test);
    if folder.exists() {
        fs::remove_dir_all(&folder)?;
    }
    fs::create_dir_all(folder.join("data"))?;
    Ok(fs::canonicalize(folder)?.join("data"))
}

fn open(data: &Path) -> Made<Store> {
    let passed = phone::enter(data, &keys()?).map_err(StoreError::from)?;
    let options = Options::phone(0, Version::FIRST);
    Ok(Store::open(passed, keys()?, options)?)
}

fn run(data: &Path, sql: &str) -> Done {
    Connection::open(data.join("sanguity.db"))?.execute_batch(sql)?;
    Ok(())
}

fn asked<T: rusqlite::types::FromSql>(data: &Path, sql: &str) -> Made<T> {
    let db = Connection::open(data.join("sanguity.db"))?;
    Ok(db.query_row(sql, [], |row| row.get(0))?)
}

fn write<T>(
    store: &Store,
    f: impl FnOnce(&Write<'_>) -> Result<T, StoreError>,
) -> Result<T, StoreError> {
    Ok(store.write(|_| Ok::<_, StoreError>(()), f)?.value)
}

/// A result, whose table no index says the profile of
const RESULT: &str =
    "INSERT INTO imports(id, profile_id, at, origin, format) VALUES(1, 1, 0, 'o', 'f');
     INSERT INTO series(id, profile_id, import_id, body) VALUES(1, 1, 1, 'x');
     INSERT INTO results(id, profile_id, import_id, series_id, body) VALUES(1, 1, 1, 1, 'x')";

/// A phone's data with a person, two profiles, documents and a watch summary, and the note of where its folder is
fn filled(test: &str) -> Made<PathBuf> {
    let data = scratch(test)?;
    let store = open(&data)?;
    pepper(&store)?;
    drop(store);
    let folder = data.to_str().ok_or("not text")?;
    let sealed = |text: &str| seal_field(&key(), text);
    let db = Connection::open(data.join("sanguity.db"))?;
    db.execute_batch(
        "INSERT INTO users(id, username, pw_hash, created) VALUES(1, 'phone', 'x', 0);
         INSERT INTO meta(k, v) VALUES('phone_person', '1');
         INSERT INTO profiles(id, name, created) VALUES(1, 'a', 0), (2, 'b', 0);
         INSERT INTO memberships(user_id, profile_id, role) VALUES(1, 1, 'owner'), (1, 2, 'owner');
         INSERT INTO uploads(id, profile_id, created, state, files, bytes) VALUES(1, 1, 0, 'ready', 1, 1);",
    )?;
    for (id, profile) in [("one", 1), ("two", 2)] {
        fs::create_dir_all(data.join(format!("profiles/{profile}/watch")))?;
        fs::write(data.join(format!("profiles/{profile}/{id}.pdf")), id)?;
        db.execute(
            "INSERT INTO documents(id, profile_id, path, ext) VALUES(?1, ?2, ?3, 'pdf')",
            params![
                id,
                profile,
                sealed(&format!("{folder}/profiles/{profile}/{id}.pdf"))?
            ],
        )?;
    }
    db.execute(
        "UPDATE profiles SET watch_file = ?1 WHERE id = 1",
        [format!("{folder}/profiles/1/watch/daily.json")],
    )?;
    db.execute(
        "UPDATE uploads SET manifest = ?1",
        [sealed(r#"[{"f": "made-up", "p": "a/b", "n": 1}]"#)?],
    )?;
    db.execute(
        "INSERT INTO settings(key, profile_id, sealed, changed) VALUES('_watch.receiver', 1, ?1, 0)",
        [sealed(r#"{"secret": "made up", "slot": "1"}"#)?],
    )?;
    drop(db);
    let store = open(&data)?;
    let mended = mend_indexes(&store)?;
    assert!(mended.sound, "{mended:?}");
    moved(&store, &mended)?;
    Ok(data)
}

/// `sql` done to the rows of a table with these of its indexes not told, as damage on a phone leaves it
fn past(data: &Path, indexes: &[&str], sql: &str) -> Done {
    let db = Connection::open(data.join("sanguity.db"))?;
    let mut was: Vec<String> = Vec::new();
    for index in indexes {
        let sql = "SELECT sql FROM sqlite_schema WHERE name = ?1";
        was.push(db.query_row(sql, [index], |row| row.get(0))?);
    }
    let made = |with: &str| -> Done {
        db.execute_batch("PRAGMA writable_schema = ON")?;
        for (index, was) in indexes.iter().zip(&was) {
            db.execute(
                "UPDATE sqlite_schema SET sql = ?1 WHERE name = ?2",
                [&format!("{was}{with}"), *index],
            )?;
        }
        db.execute_batch("PRAGMA writable_schema = RESET")?;
        Ok(())
    };
    made(" WHERE 0")?;
    db.execute_batch(sql)?;
    made("")?;
    let said: String = db.query_row("PRAGMA integrity_check", [], |row| row.get(0))?;
    assert_ne!(said, "ok", "{indexes:?}");
    Ok(())
}

/// [`past`] for the index of a key, which SQLite makes itself: `rule` is what makes it in the table's statement
fn past_the_key(data: &Path, table: &str, rule: (&str, &str), sql: &str) -> Done {
    let index = format!("sqlite_autoindex_{table}_1");
    let database = data.join("sanguity.db");
    let db = Connection::open(&database)?;
    let was: String = db.query_row(
        "SELECT sql FROM sqlite_schema WHERE name = ?1",
        [table],
        |row| row.get(0),
    )?;
    assert!(was.contains(rule.0), "{was}");
    let root: i64 = db.query_row(
        "SELECT rootpage FROM sqlite_schema WHERE name = ?1",
        [&index],
        |row| row.get(0),
    )?;
    db.execute_batch("PRAGMA writable_schema = ON")?;
    db.execute("DELETE FROM sqlite_schema WHERE name = ?1", [&index])?;
    let written = "UPDATE sqlite_schema SET sql = ?1 WHERE name = ?2";
    db.execute(written, [&was.replace(rule.0, rule.1), table])?;
    drop(db);
    Connection::open(&database)?.execute_batch(sql)?;
    let db = Connection::open(&database)?;
    db.execute_batch("PRAGMA writable_schema = ON")?;
    db.execute(written, [&was, table])?;
    db.execute(
        "INSERT INTO sqlite_schema(type, name, tbl_name, rootpage) VALUES('index', ?1, ?2, ?3)",
        params![index, table, root],
    )?;
    drop(db);
    let said: String = asked(data, "PRAGMA integrity_check")?;
    assert_ne!(said, "ok", "{table}");
    Ok(())
}

fn whole(data: &Path) -> Done {
    assert_eq!(asked::<String>(data, "PRAGMA integrity_check")?, "ok");
    Ok(())
}

#[test]
fn a_phone_is_opened_with_the_key_and_no_word_of_0_4_2() -> Done {
    let data = filled("enter")?;
    run(&data, "DELETE FROM meta WHERE k = 'ready_for_0.5.0'")?;
    // a server's is asked for it
    assert_eq!(
        enter(&data, Some(&keys()?)).err(),
        Some(Refusal::NotSettled)
    );
    let passed = phone::enter(&data, &keys()?).map_err(StoreError::from)?;
    assert_eq!(passed.found(), &Look::Phone);
    drop(passed);
    drop(open(&data)?);

    let other = Keyring::handed_over(vec![DataKey::from_bytes([8; 32])])?;
    assert_eq!(phone::enter(&data, &other).err(), Some(Refusal::OtherKey));
    run(&data, "PRAGMA user_version = 77")?;
    assert_eq!(
        phone::enter(&data, &keys()?).err(),
        Some(Refusal::Older(77))
    );
    run(&data, "PRAGMA user_version = 79")?;
    assert_eq!(
        phone::enter(&data, &keys()?).err(),
        Some(Refusal::Newer(79))
    );
    assert!(!data.join("key").exists());
    Ok(())
}

#[test]
fn an_index_that_lacks_a_row_is_made_again() -> Done {
    let data = filled("lacks")?;
    past(
        &data,
        &["documents_profile"],
        "INSERT INTO documents(id, profile_id, path, ext) VALUES('three', 1, 'x', 'pdf')",
    )?;
    let store = open(&data)?;
    let mended = mend_indexes(&store)?;
    // the table lost nothing, so nothing is noted
    let want = Mended {
        sound: true,
        made: vec!["documents_profile"],
        cleared: true,
        ..Mended::default()
    };
    assert_eq!(mended, want);
    whole(&data)?;
    // and nothing is left to do
    let made = Vec::new();
    assert_eq!(mend_indexes(&store)?, Mended { made, ..want });
    Ok(())
}

/// The row that the index of the names lacks is there for whoever asks for a mark, and stays the one row by its name
#[test]
fn meta_is_read_from_the_table() -> Done {
    let data = filled("meta")?;
    past_the_key(
        &data,
        "meta",
        ("k TEXT PRIMARY KEY", "k TEXT"),
        "INSERT INTO meta(k, v) VALUES('made.up', 'here')",
    )?;
    let store = open(&data)?;
    let said = store.read(|read| read.meta("made.up"))?;
    assert_eq!(said.as_deref(), Some("here"));
    let mended = mend_indexes(&store)?;
    assert_eq!(mended.made, ["sqlite_autoindex_meta_1"]);
    assert!(mended.sound && mended.lost.is_empty(), "{mended:?}");
    whole(&data)
}

/// The indexes of a table that hold each of its rows and that a statement makes
fn whole_indexes(data: &Path, table: &str) -> Made<Vec<String>> {
    let db = Connection::open(data.join("sanguity.db"))?;
    let mut names =
        db.prepare("SELECT name FROM pragma_index_list(?1) WHERE partial = 0 AND origin = 'c'")?;
    let names = names.query_map([table], |row| row.get(0))?;
    Ok(names.collect::<Result<_, _>>()?)
}

/// What only the indexes still tell is counted and noted before they are made again
#[test]
fn a_row_the_table_lost_is_counted_and_noted() -> Done {
    let data = filled("lost")?;
    run(
        &data,
        "INSERT INTO imports(id, profile_id, at, origin, format) VALUES(1, 1, 0, 'o', 'f');
         INSERT INTO events(id, profile_id, import_id, body) VALUES(1, 1, 1, 'x'), (2, 2, 1, 'x'), (3, 2, 1, 'x')",
    )?;
    let names = whole_indexes(&data, "events")?;
    let names: Vec<&str> = names.iter().map(String::as_str).collect();
    past(&data, &names, "DELETE FROM events WHERE id > 1")?;
    let store = open(&data)?;
    let mended = mend_indexes(&store)?;
    assert!(
        mended.sound && mended.noted && !mended.cleared,
        "{mended:?}"
    );
    assert_eq!(mended.lost, [("events", 2)]);
    whole(&data)?;
    let noted = store.read(|read| read.meta("phone.lost"))?;
    assert_eq!(
        noted.as_deref(),
        Some(r#"{"tables": {"2": ["events"]}, "unsure": []}"#)
    );
    Ok(())
}

/// A row with other values than its index has: which of the two is right nothing tells, so both profiles are noted,
/// with all that was noted before
#[test]
fn what_is_lost_is_noted_with_what_was_before() -> Done {
    let data = filled("differs")?;
    let before = r#"{"tables": {"1": ["events"], "9": ["notes"]}, "unsure": [4], "person": "new", "others": ["users"]}"#;
    run(
        &data,
        &format!("INSERT INTO meta(k, v) VALUES('phone.lost', '{before}')"),
    )?;
    past(
        &data,
        &["documents_profile"],
        "UPDATE documents SET profile_id = 2 WHERE id = 'one'",
    )?;
    let store = open(&data)?;
    let mended = mend_indexes(&store)?;
    assert!(mended.sound && !mended.cleared, "{mended:?}");
    assert_eq!(mended.lost, [("documents", 1)]);
    let want = concat!(
        r#"{"tables": {"1": ["documents", "events"], "2": ["documents"], "9": ["notes"]}, "#,
        r#""unsure": [4], "person": "new", "others": ["users"]}"#
    );
    let noted = store.read(|read| read.meta("phone.lost"))?;
    assert_eq!(noted.as_deref(), Some(want));
    Ok(())
}

/// Where no index says whose a row was, it may be anyone's; and where the table has it no more and one of its indexes
/// alone does, it was deleted
#[test]
fn whose_a_lost_row_was_is_told_or_is_not() -> Done {
    let data = filled("unsure")?;
    let names = whole_indexes(&data, "results")?;
    let names: Vec<&str> = names.iter().map(String::as_str).collect();
    let info = Connection::open(data.join("sanguity.db"))?;
    let said: i64 = info.query_row(
        "SELECT COUNT(*) FROM pragma_index_list('results') AS l, pragma_index_info(l.name) AS i
         WHERE l.partial = 0 AND i.name = 'profile_id'",
        [],
        |row| row.get(0),
    )?;
    assert_eq!(said, 0, "an index of results says whose they are");
    drop(info);
    run(&data, RESULT)?;
    past(
        &data,
        &names,
        "PRAGMA foreign_keys = OFF; DELETE FROM results WHERE id = 1",
    )?;
    let store = open(&data)?;
    let mended = mend_indexes(&store)?;
    assert_eq!(mended.lost, [("results", 1)]);
    let noted = store.read(|read| read.meta("phone.lost"))?;
    assert_eq!(
        noted.as_deref(),
        Some(r#"{"tables": {}, "unsure": [1, 2]}"#)
    );
    drop(store);

    for name in names {
        let data = filled("deleted_row")?;
        run(&data, RESULT)?;
        let sql = "PRAGMA foreign_keys = OFF; DELETE FROM results WHERE id = 1";
        past(&data, &[name], sql)?;
        let mended = mend_indexes(&open(&data)?)?;
        assert_eq!(mended.made, [name]);
        assert!(mended.lost.is_empty() && mended.cleared, "{mended:?}");
    }
    Ok(())
}

/// The account of the person whose phone it is, which nothing takes away
#[test]
fn an_account_that_is_gone_is_noted() -> Done {
    let data = filled("account")?;
    run(
        &data,
        "PRAGMA foreign_keys = OFF; DELETE FROM users; DELETE FROM memberships",
    )?;
    let store = open(&data)?;
    let mended = mend_indexes(&store)?;
    assert!(
        mended.sound && mended.noted && !mended.cleared,
        "{mended:?}"
    );
    let noted = store.read(|read| read.meta("phone.lost"))?;
    assert_eq!(
        noted.as_deref(),
        Some(r#"{"tables": {}, "unsure": [], "others": ["users"]}"#)
    );
    Ok(())
}

/// A profile that the table lost may be all that said whose a folder is: no folder goes, now or at a later start
#[test]
fn nothing_is_cleared_once_a_profile_was_lost() -> Done {
    for (test, index) in [("profile_lost", true), ("profile_gone", false)] {
        let data = filled(test)?;
        let sql = "PRAGMA foreign_keys = OFF; DELETE FROM profiles WHERE id = 2";
        if index {
            past(&data, &["profiles_uid"], sql)?;
        } else {
            run(&data, sql)?;
        }
        fs::rename(data.join("profiles/2"), data.join("profiles/.deleting-2"))?;
        if index {
            // then the index alone says that there was one
            run(&data, "DELETE FROM memberships WHERE profile_id = 2")?;
        }
        for start in 0..2 {
            let store = open(&data)?;
            let mended = mend_indexes(&store)?;
            assert!(mended.sound && mended.noted, "{test} {start}: {mended:?}");
            assert!(!mended.cleared, "{test} {start}");
            assert_eq!(mended.lost.is_empty(), !index || start > 0, "{mended:?}");
            assert!(data.join("profiles/.deleting-2/two.pdf").exists());
        }
        let noted: String = asked(&data, "SELECT v FROM meta WHERE k = 'phone.lost'")?;
        assert_eq!(noted, r#"{"tables": {}, "unsure": [], "person": "new"}"#);
    }
    Ok(())
}

/// `Store::open` leaves them on a phone, as nothing has yet said whether its database is whole
#[test]
fn the_folder_of_a_deleted_profile_is_cleared_on_a_phone() -> Done {
    let data = filled("deleted")?;
    run(
        &data,
        "PRAGMA foreign_keys = ON; DELETE FROM profiles WHERE id = 2",
    )?;
    fs::rename(data.join("profiles/2"), data.join("profiles/.deleting-2"))?;
    let store = open(&data)?;
    assert!(data.join("profiles/.deleting-2/two.pdf").exists());
    let mended = mend_indexes(&store)?;
    assert!(mended.cleared, "{mended:?}");
    assert!(!data.join("profiles/.deleting-2").exists());
    assert!(data.join("profiles/1/one.pdf").exists());
    Ok(())
}

/// A table that is damaged itself is no index's fault: its indexes stay as they are, and another table's are made
#[test]
fn a_damaged_table_keeps_its_indexes() -> Done {
    let data = filled("table")?;
    let null = "UPDATE profiles SET name = NULL WHERE id = 2";
    let db = Connection::open(data.join("sanguity.db"))?;
    let was: String = db.query_row(
        "SELECT sql FROM sqlite_schema WHERE name = 'profiles'",
        [],
        |row| row.get(0),
    )?;
    drop(db);
    let written = |sql: &str| -> Done {
        let db = Connection::open(data.join("sanguity.db"))?;
        db.execute_batch("PRAGMA writable_schema = ON")?;
        db.execute(
            "UPDATE sqlite_schema SET sql = ?1 WHERE name = 'profiles'",
            [sql],
        )?;
        Ok(())
    };
    written(&was.replace("name TEXT NOT NULL", "name TEXT"))?;
    run(&data, null)?;
    written(&was)?;
    past(
        &data,
        &["profiles_uid"],
        "UPDATE profiles SET uid = 'made up' WHERE id = 1",
    )?;
    past(
        &data,
        &["documents_profile"],
        "INSERT INTO documents(id, profile_id, path, ext) VALUES('three', 1, 'x', 'pdf')",
    )?;
    let store = open(&data)?;
    let mended = mend_indexes(&store)?;
    assert_eq!(mended.damaged, ["profiles"]);
    assert_eq!(mended.made, ["documents_profile"]);
    assert!(!mended.sound && !mended.cleared, "{mended:?}");
    let said: String = asked(&data, "PRAGMA integrity_check(documents)")?;
    assert_eq!(said, "ok");
    Ok(())
}

/// An index whose first page is another table's: to make it again would empty that one
#[test]
fn nothing_is_made_again_where_the_pages_are_wrong() -> Done {
    let data = filled("pages")?;
    run(
        &data,
        "PRAGMA writable_schema = ON; UPDATE sqlite_schema SET rootpage =
         (SELECT rootpage FROM sqlite_schema WHERE name = 'profiles') WHERE name = 'documents_profile'",
    )?;
    let before = asked::<i64>(&data, "SELECT COUNT(*) FROM profiles NOT INDEXED")?;
    let store = open(&data)?;
    let mended = mend_indexes(&store)?;
    assert!(!mended.sound && mended.made.is_empty(), "{mended:?}");
    drop(store);
    let after = asked::<i64>(&data, "SELECT COUNT(*) FROM profiles NOT INDEXED")?;
    assert_eq!((before, after), (2, 2));
    Ok(())
}

/// Pages that nothing has: what they are part of can't be told, so nothing is written
#[test]
fn an_index_waits_while_pages_are_lost() -> Done {
    let data = filled("lost_pages")?;
    past(
        &data,
        &["documents_profile"],
        "INSERT INTO documents(id, profile_id, path, ext) VALUES('three', 1, 'x', 'pdf')",
    )?;
    run(
        &data,
        "CREATE TABLE more(a); PRAGMA writable_schema = ON; DELETE FROM sqlite_schema WHERE name = 'more'",
    )?;
    let store = open(&data)?;
    assert_eq!(mend_indexes(&store)?, Mended::default());
    drop(store);
    let said: String = asked(&data, "PRAGMA integrity_check(documents)")?;
    assert!(said.contains("documents_profile"), "{said}");
    assert_eq!(after(&data, "")?, Err(Unsound::Damaged));
    Ok(())
}

/// Two rows alike where only one may be: that index can't be made again, and is said, and the others are
#[test]
fn an_index_that_can_not_be_made_leaves_the_rest() -> Done {
    let data = filled("twice")?;
    past(
        &data,
        &["settings_key"],
        "INSERT INTO settings(key, profile_id, sealed, changed) VALUES('_watch.receiver', 1, 'x', 0)",
    )?;
    past(
        &data,
        &["documents_profile"],
        "INSERT INTO documents(id, profile_id, path, ext) VALUES('three', 1, 'x', 'pdf')",
    )?;
    let store = open(&data)?;
    let mended = mend_indexes(&store)?;
    assert_eq!(mended.made, ["documents_profile"]);
    assert!(!mended.sound && !mended.cleared, "{mended:?}");
    Ok(())
}

/// Every full path the database has, as it is inside
fn paths(data: &Path) -> Made<Vec<String>> {
    let db = Connection::open(data.join("sanguity.db"))?;
    let mut rows = db.prepare(
        "SELECT path FROM documents UNION ALL SELECT watch_file FROM profiles WHERE watch_file NOT NULL",
    )?;
    let rows = rows.query_map([], |row| row.get::<_, String>(0))?;
    let mut found = Vec::new();
    for row in rows {
        let row = row?;
        found.push(if row.starts_with('/') {
            row
        } else {
            open_field(&keys()?, &row).unwrap_or(row)
        });
    }
    found.sort();
    Ok(found)
}

fn at(folder: &Path) -> Vec<String> {
    [
        "profiles/1/one.pdf",
        "profiles/1/watch/daily.json",
        "profiles/2/two.pdf",
    ]
    .map(|file| folder.join(file).to_string_lossy().into_owned())
    .to_vec()
}

#[test]
fn a_folder_moved_twice_is_followed() -> Done {
    let data = filled("moved")?;
    let root = data.parent().ok_or("no parent")?.to_path_buf();
    assert_eq!(paths(&data)?, at(&data));
    let mut here = data;
    // the second is inside where the first was
    for (to, changed) in [("elsewhere", 3), ("data/inside", 3)] {
        let to = root.join(to);
        fs::create_dir_all(to.parent().ok_or("no parent")?)?;
        fs::rename(&here, &to)?;
        here = to;
        for changed in [changed, 0] {
            let store = open(&here)?;
            let mended = mend_indexes(&store)?;
            assert_eq!(moved(&store, &mended)?, changed);
        }
        assert_eq!(paths(&here)?, at(&here));
        // sealed as it was
        let plain: i64 = asked(&here, "SELECT COUNT(*) FROM documents WHERE path GLOB '/*'")?;
        assert_eq!(plain, 0);
    }
    Ok(())
}

/// From the outer to the inner of two folders and once more, as after a stop
#[test]
fn only_whole_paths_in_the_folder_follow() -> Done {
    let data = filled("follow")?;
    let sealed = |text: &str| seal_field(&key(), text);
    let other = Keyring::handed_over(vec![DataKey::from_bytes([8; 32])])?;
    let stay = [
        "/old-2/profiles/1/a",
        "/older/old/profiles/1/a",
        "/old/profiles/1/../../a",
        "/old",
        "old/profiles/1/a",
        // where it would be no file of its own profile's
        "/old/profiles/2/a",
        "/old/profiles/10/a",
        "/old/imported/a",
    ];
    let db = Connection::open(data.join("sanguity.db"))?;
    db.execute_batch(
        "DELETE FROM documents; UPDATE profiles SET watch_file = '/old/profiles/' || id || '/w'",
    )?;
    for (at, path) in stay.iter().chain(&["/old/profiles/1/a"]).enumerate() {
        db.execute(
            "INSERT INTO documents(id, profile_id, path, ext) VALUES(?1, 1, ?2, 'x')",
            params![at.to_string(), sealed(path)?],
        )?;
    }
    // what no key opens, and what was never sealed
    let unread = seal_field(other.current(), "/old/profiles/1/a")?;
    for (id, path) in [("unread", unread.as_str()), ("plain", "/old/profiles/1/a")] {
        db.execute(
            "INSERT INTO documents(id, profile_id, path, ext) VALUES(?1, 1, ?2, 'x')",
            [id, path],
        )?;
    }
    drop(db);
    let store = open(&data)?;
    let follow = |from: &str, to: &str| {
        write(&store, |write| {
            follow_folder(write, Path::new(from), Path::new(to))
        })
    };
    assert_eq!(follow("/old", "/old/new")?, 3);
    assert_eq!(follow("/old", "/old/new")?, 0);
    let mut want: Vec<String> = stay.iter().map(|path| (*path).to_owned()).collect();
    want.extend(
        [
            "/old/new/profiles/1/a",
            "/old/new/profiles/1/w",
            "/old/new/profiles/2/w",
        ]
        .map(str::to_owned),
    );
    want.extend([unread, "/old/profiles/1/a".to_owned()]);
    want.sort();
    assert_eq!(paths(&data)?, want);
    // the top of everything, and what is no full path, is no folder
    for (from, to) in [
        ("/", "/new"),
        ("", "/new"),
        ("old", "/new"),
        ("/old", "new"),
        ("/old", "/"),
    ] {
        assert!(follow(from, to).is_err(), "{from} {to}");
    }
    assert_eq!(follow("/old", "/old")?, 0);
    Ok(())
}

/// The mark of where the folder was, with these in it
fn noted(folders: &[&str]) -> String {
    let each: Vec<String> = folders.iter().map(|one| format!("\"{one}\"")).collect();
    format!("[{}]", each.join(", "))
}

/// What a start could not see follows at a later one, and what it did see goes on following: while the database isn't
/// sound the note keeps where the folder was and gains where it is
#[test]
fn the_note_of_the_folder_stays_while_the_database_is_not_sound() -> Done {
    let data = filled("note")?;
    let was: String = asked(&data, "SELECT v FROM meta WHERE k = 'phone_folder'")?;
    let first = data.to_str().ok_or("not text")?.to_owned();
    assert_eq!(was, noted(&[&first]));
    let note = |store: &Store| store.read(|read| read.meta("phone_folder"));
    let mut here = data.clone();
    let mut folders = vec![first];
    for name in ["moved", "moved_again"] {
        let to = data.with_file_name(name);
        fs::rename(&here, &to)?;
        here = to;
        folders.push(here.to_str().ok_or("not text")?.to_owned());
        let store = open(&here)?;
        let mut mended = mend_indexes(&store)?;
        mended.sound = false;
        let all: Vec<&str> = folders.iter().map(String::as_str).collect();
        for changed in [3, 0] {
            assert_eq!(moved(&store, &mended)?, changed, "{name}");
            assert_eq!(note(&store)?, Some(noted(&all)), "{name}");
        }
        drop(store);
        assert_eq!(paths(&here)?, at(&here), "{name}");
    }
    let to = here;
    let store = open(&to)?;
    let mut mended = mend_indexes(&store)?;
    assert_eq!(moved(&store, &mended)?, 0);
    assert_eq!(note(&store)?, Some(noted(&[&to.to_string_lossy()])));
    // of too many the second oldest goes: what was not seen for longest is where the oldest says
    let many: Vec<String> = (0..64).map(|at| format!("/was/{at}")).collect();
    let many: Vec<&str> = many.iter().map(String::as_str).collect();
    write(&store, |write| {
        write.meta_set("phone_folder", Some(&noted(&many)))
    })?;
    mended.sound = false;
    assert_eq!(moved(&store, &mended)?, 0);
    let mut want = many.clone();
    want.remove(1);
    let last = to.to_string_lossy();
    want.push(&last);
    assert_eq!(note(&store)?, Some(noted(&want)));
    mended.sound = true;
    // one that isn't as it is written moves nothing, and is written anew
    for odd in [
        "7",
        "[7]",
        "[\"/\"]",
        "[\"a/b\"]",
        "{}",
        "not JSON",
        "[[[[[[[[[[[[[[[[[[[[[[",
    ] {
        write(&store, |write| write.meta_set("phone_folder", Some(odd)))?;
        assert_eq!(moved(&store, &mended)?, 0, "{odd}");
        assert_eq!(
            note(&store)?,
            Some(format!("[\"{}\"]", to.display())),
            "{odd}"
        );
    }
    Ok(())
}

/// The note may not be saved in a damaged database: the paths follow all the same, and the start goes on
#[test]
fn the_paths_follow_though_the_note_can_not_be_saved() -> Done {
    let data = filled("note_damaged")?;
    let was: String = asked(&data, "SELECT v FROM meta WHERE k = 'phone_folder'")?;
    run(
        &data,
        "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 40)
         INSERT INTO meta(k, v) SELECT 'made.up.' || i, 'made-up-' || i || hex(zeroblob(1500)) FROM n",
    )?;
    // a page of the marks, long after the note's own
    let database = data.join("sanguity.db");
    let page: usize = asked::<i64>(&data, "PRAGMA page_size")?.try_into()?;
    let mut bytes = fs::read(&database)?;
    let mark = b"made-up-30";
    let found = bytes
        .windows(mark.len())
        .position(|there| there == mark)
        .ok_or("no such mark")?;
    bytes[found / page * page..][..16].fill(0xff);
    fs::write(&database, bytes)?;

    let to = data.with_file_name("moved");
    fs::rename(&data, &to)?;
    for changed in [3, 0] {
        let store = open(&to)?;
        let mended = mend_indexes(&store)?;
        assert!(!mended.sound, "{mended:?}");
        assert_eq!(moved(&store, &mended)?, changed);
        let note = store.read(|read| read.meta("phone_folder"))?;
        assert_eq!(note.as_deref(), Some(was.as_str()));
        drop(store);
        assert_eq!(paths(&to)?, at(&to));
    }
    Ok(())
}

/// Where the database is sound the two are one write: without the note no path follows
#[test]
fn a_note_that_is_refused_is_passed_over_while_not_sound_alone() -> Done {
    let data = filled("note_refused")?;
    let to = data.with_file_name("moved");
    fs::rename(&data, &to)?;
    run(
        &to,
        "CREATE TRIGGER stop BEFORE UPDATE ON meta WHEN NEW.k = 'phone_folder'
         BEGIN SELECT RAISE(ABORT, 'made up'); END",
    )?;
    let store = open(&to)?;
    let mut mended = mend_indexes(&store)?;
    assert!(mended.sound, "{mended:?}");
    assert_eq!(moved(&store, &mended), Err(StoreError::Constraint));
    assert_eq!(paths(&to)?, at(&data));
    mended.sound = false;
    assert_eq!(moved(&store, &mended)?, 3);
    assert_eq!(paths(&to)?, at(&to));
    Ok(())
}

/// The first folder of the note that has the path decides, in the check of a restore and at the start alike, and a path
/// goes nowhere but into its own profile's folder
#[test]
fn a_path_follows_into_its_own_profiles_folder_alone() -> Done {
    let data = filled("own_folder")?;
    let folder = data.to_str().ok_or("not text")?;
    let id = "SELECT rowid FROM documents WHERE id = 'two'";
    let two: i64 = asked(&data, id)?;
    let one_at = |path: &str, folders: &[&str]| -> Made<String> {
        Ok(format!(
            "UPDATE profiles SET watch_file = NULL; DELETE FROM documents WHERE rowid <> {two};
             UPDATE documents SET path = {}; UPDATE meta SET v = '{}' WHERE k = 'phone_folder'",
            sealed(path)?,
            noted(folders)
        ))
    };
    let many: Vec<String> = (0..64).map(|at| format!("/was/{at}")).collect();
    let mut many: Vec<&str> = many.iter().map(String::as_str).collect();
    let beyond = [&["/o"][..], &many].concat();
    many.pop();
    many.push("/o");
    let within = format!("{folder}/profiles/1/z");
    let cases: [(&str, &[&str], Option<&str>); 6] = [
        ("/o/profiles/2/two.pdf", &["/o"], Some("two.pdf")),
        ("/o/profiles/2/two.pdf", &many, Some("two.pdf")),
        // more than an app ever notes
        ("/o/profiles/2/two.pdf", &beyond, None),
        (
            "/o/profiles/1/in/profiles/2/two.pdf",
            &["/o", "/o/profiles/1/in"],
            None,
        ),
        (
            "/o/profiles/1/in/profiles/2/two.pdf",
            &["/o/profiles/1/in", "/o"],
            Some("two.pdf"),
        ),
        // in the data folder, but in another profile's
        (
            &format!("{within}/profiles/2/two.pdf"),
            &[&within],
            Some("two.pdf"),
        ),
    ];
    for (path, folders, to) in cases {
        let sql = one_at(path, folders)?;
        let want = match to {
            Some(_) => Ok(()),
            None => file("documents", "path"),
        };
        assert_eq!(after(&data, &sql)?, want, "{path}");
        run(&data, &sql)?;
        let store = open(&data)?;
        let mended = mend_indexes(&store)?;
        assert_eq!(moved(&store, &mended)?, u64::from(to.is_some()), "{path}");
        drop(store);
        let there = match to {
            Some(name) => format!("{folder}/profiles/2/{name}"),
            None => path.to_owned(),
        };
        assert_eq!(paths(&data)?, [there]);
    }
    // nor is a note read that is longer than any
    let long = format!("/{}", "x".repeat(1 << 16));
    run(&data, &one_at("/o/profiles/2/two.pdf", &["/o", &long])?)?;
    let store = open(&data)?;
    let mended = mend_indexes(&store)?;
    assert_eq!(moved(&store, &mended)?, 0);
    Ok(())
}

/// A phone's data was never asked whether 0.4.2 has finished with it, so no server's store is opened by its door
#[test]
fn a_phones_pass_opens_a_phones_store() -> Done {
    let data = filled("pass")?;
    let passed = phone::enter(&data, &keys()?).map_err(StoreError::from)?;
    let store = Store::open(passed, keys()?, Options::server(0, Version::FIRST));
    assert_eq!(store.err(), Some(Refusal::NotSettled.into()));
    drop(open(&data)?);
    Ok(())
}

#[test]
fn a_phone_with_a_connected_source_is_refused() -> Done {
    let data = filled("connected")?;
    run(
        &data,
        "INSERT INTO connections(profile_id, source, issuer, fhir_base, state, created)
         VALUES(1, 'x', 'x', 'x', 'active', 0)",
    )?;
    let connected = Refusal::ConnectedSources(1);
    assert_eq!(phone::enter(&data, &keys()?).err(), Some(connected.clone()));
    assert_eq!(after(&data, "")?, Err(Unsound::Refused(connected)));
    Ok(())
}

/// A server's folder stays as it is, whatever is asked for a phone
#[test]
fn a_server_does_none_of_it() -> Done {
    let data = filled("server")?;
    run(
        &data,
        "INSERT INTO profiles(id, name, created) VALUES(3, 'c', 0)",
    )?;
    past(
        &data,
        &["documents_profile"],
        "INSERT INTO documents(id, profile_id, path, ext) VALUES('three', 1, 'x', 'pdf')",
    )?;
    fs::create_dir(data.with_file_name("data.replaced"))?;
    fs::write(data.join("ready.json"), "{}")?;
    let passed = enter(&data, Some(&keys()?)).map_err(StoreError::from)?;
    let store = Store::open(passed, keys()?, Options::server(0, Version::FIRST))?;
    let mended = mend_indexes(&store)?;
    assert_eq!(mended, Mended::default());
    let sound = Mended {
        sound: true,
        ..mended
    };
    write(&store, |write| {
        write.meta_set("phone_folder", Some("[\"/old\"]"))
    })?;
    assert_eq!(moved(&store, &sound)?, 0);
    phone::opened(&store, &sound)?;
    assert!(data.join("ready.json").exists() && data.with_file_name("data.replaced").exists());
    let said: String = asked(&data, "PRAGMA integrity_check")?;
    assert_ne!(said, "ok");
    let note: String = asked(&data, "SELECT v FROM meta WHERE k = 'phone_folder'")?;
    assert_eq!(note, "[\"/old\"]");
    Ok(())
}

fn asks(data: &Path) -> Made<Result<(), Unsound>> {
    let store = open(data)?;
    Ok(store.read(|read: &Read<'_>| Ok::<_, StoreError>(sound(read)))?)
}

/// `sql` done to the data moved aside as a restore's, and what is said of it before it can take the place of the other
fn after(data: &Path, sql: &str) -> Made<Result<(), Unsound>> {
    let folder = data.with_file_name("asked");
    if folder.exists() {
        fs::remove_dir_all(&folder)?;
    }
    fs::create_dir_all(folder.join("data.restoring/profiles"))?;
    fs::copy(
        data.join("sanguity.db"),
        folder.join("data.restoring/sanguity.db"),
    )?;
    let restoring = folder.join("data.restoring");
    run(&restoring, sql)?;
    let got = make_ready(&Folder::new(folder.join("data")), &keys()?, MINUTE);
    assert_eq!(restoring.join("ready.json").exists(), got.is_ok(), "{sql}");
    Ok(got)
}

fn kind<T>(table: &'static str, column: &'static str) -> Result<T, Unsound> {
    Err(Unsound::Kind { table, column })
}

fn file<T>(table: &'static str, column: &'static str) -> Result<T, Unsound> {
    Err(Unsound::File { table, column })
}

/// A text of SQL's, sealed with the phone's key
fn sealed(text: &str) -> Made<String> {
    Ok(format!("'{}'", seal_field(&key(), text)?))
}

#[test]
fn sound_takes_what_a_phone_keeps() -> Done {
    let data = filled("sound")?;
    assert_eq!(asks(&data)?, Ok(()));
    assert_eq!(after(&data, "")?, Ok(()));
    // no key opens it, so nothing is found by it
    let other = seal_field(&DataKey::from_bytes([8; 32]), "/elsewhere")?;
    assert_eq!(
        after(&data, &format!("UPDATE documents SET path = '{other}'"))?,
        Ok(())
    );
    for fine in [
        "UPDATE uploads SET manifest = NULL",
        // longer than anything is read before the schema is known
        "UPDATE profiles SET name = hex(zeroblob(1000000))",
        "UPDATE profiles SET records_rev = 9007199254740992, build_mtime = 1.5",
        // the last row number and count taken from a backup
        "UPDATE sqlite_sequence SET seq = 4503599627370495 WHERE name = 'users'",
        // what a phone that lost a profile still has of it
        "PRAGMA foreign_keys = OFF; DELETE FROM profiles WHERE id = 2",
        "INSERT INTO meta(k, v) VALUES('watch_deleted', '{\"7\": \"1-a\"}')",
        "INSERT INTO meta(k, v) VALUES('watch_deleted', 'not JSON')",
        "INSERT INTO meta(k, v) VALUES('demo_profile', '1')",
        "INSERT INTO meta(k, v) VALUES('oidc', '{\"issuer\": \"\", \"only\": false}')",
        "INSERT INTO settings(key, value, changed) VALUES('offsite.kind', '\"off\"', 0)",
        "ANALYZE",
    ] {
        assert_eq!(after(&data, fine)?, Ok(()), "{fine}");
    }
    Ok(())
}

#[test]
fn sound_refuses_a_schema_that_is_not_the_apps() -> Done {
    let data = filled("sound_schema")?;
    let written = |old: &str, new: &str, name: &str| {
        format!(
            "PRAGMA writable_schema = ON; UPDATE sqlite_schema SET sql = replace(sql, '{old}', '{new}') WHERE name = '{name}'"
        )
    };
    let tied = "NOT NULL REFERENCES profiles(id) ON DELETE CASCADE";
    for sql in [
        "CREATE TRIGGER later AFTER INSERT ON profiles BEGIN DELETE FROM events; END".to_owned(),
        "CREATE VIEW more AS SELECT 1".to_owned(),
        "DROP TRIGGER profiles_uid_made".to_owned(),
        "DROP INDEX settings_key".to_owned(),
        "DROP TABLE visit_prep_items".to_owned(),
        "DROP INDEX documents_sha; CREATE UNIQUE INDEX documents_sha ON documents(profile_id, sha)".to_owned(),
        "DROP INDEX documents_sha; CREATE INDEX documents_sha ON documents(profile_id, sha) WHERE profile_id > 1".to_owned(),
        "ALTER TABLE profiles RENAME COLUMN records_rev TO other".to_owned(),
        written(tied, "NOT NULL", "med_doses"),
        written("ext TEXT NOT NULL", "ext TEXT NOT NULL ON CONFLICT IGNORE", "documents"),
        written("front TEXT,", "front TEXT DEFAULT ''x'',", "insurance_plans"),
        written("k TEXT PRIMARY KEY, v TEXT", "k TEXT PRIMARY KEY, v", "meta"),
    ] {
        assert_eq!(after(&data, &sql)?, Err(Unsound::Foreign), "{sql}");
    }
    // asked of an open store's as well
    run(&data, "CREATE VIEW more AS SELECT 1")?;
    assert_eq!(asks(&data)?, Err(Unsound::Foreign));
    run(&data, "DROP VIEW more")?;
    let version = |version| format!("PRAGMA user_version = {version}");
    let newer = Err(Unsound::Refused(Refusal::Newer(79)));
    assert_eq!(after(&data, &version(79))?, newer);
    for old in [77, 0, -3] {
        let older = Err(Unsound::Refused(Refusal::Older(old)));
        assert_eq!(after(&data, &version(old))?, older);
    }
    // a comment or a space that a later version wrote another way is no other table
    let fine = written(tied, &tied.replace(' ', "  /* made up */ "), "med_doses");
    assert_eq!(after(&data, &fine)?, Ok(()));
    Ok(())
}

#[test]
fn sound_refuses_a_value_of_another_kind() -> Done {
    let data = filled("sound_kinds")?;
    let most = i64::MAX;
    let seq = |value: &str, name: &str| {
        let sql = format!("UPDATE sqlite_sequence SET seq = {value} WHERE name = '{name}'");
        (sql, kind("sqlite_sequence", "seq"))
    };
    let of = |sql: &str, table, column| (sql.to_owned(), kind(table, column));
    let mut cases = vec![
        of(
            "UPDATE profiles SET records_rev = 1.5",
            "profiles",
            "records_rev",
        ),
        of(
            "UPDATE profiles SET records_rev = 'many'",
            "profiles",
            "records_rev",
        ),
        of(
            "UPDATE profiles SET records_rev = x'00'",
            "profiles",
            "records_rev",
        ),
        of(
            "UPDATE profiles SET records_rev = 9007199254740993",
            "profiles",
            "records_rev",
        ),
        of(
            "UPDATE profiles SET records_rev = -9007199254740993",
            "profiles",
            "records_rev",
        ),
        of("UPDATE profiles SET created = 9e999", "profiles", "created"),
        of(
            "UPDATE profiles SET name = x'526f62696e'",
            "profiles",
            "name",
        ),
        // a column of no type
        of(
            "UPDATE profiles SET build_mtime = 9007199254740993",
            "profiles",
            "build_mtime",
        ),
        of(
            "UPDATE profiles SET build_mtime = CAST(x'ff' AS TEXT)",
            "profiles",
            "build_mtime",
        ),
        of(
            "UPDATE profiles SET name = CAST(x'ff' AS TEXT)",
            "profiles",
            "name",
        ),
        of("UPDATE users SET username = x'ff'", "users", "username"),
        of(
            "UPDATE meta SET v = x'ff' WHERE k = 'phone_person'",
            "meta",
            "v",
        ),
        (
            format!("INSERT INTO profiles(id, name, created) VALUES({most}, 'c', 0)"),
            kind("profiles", "id"),
        ),
    ];
    for value in ["9007199254740993", "-1", "'x'", "1.5", "NULL"] {
        cases.push(seq(value, "profiles"));
    }
    cases.push(seq(&most.to_string(), "users"));
    // from 2^52 on, as a restore on a server refuses a backup's
    cases.push(seq("4503599627370496", "users"));
    cases.push((
        "INSERT INTO profiles(id, name, created) VALUES(4503599627370496, 'e', 0)".to_owned(),
        kind("profiles", "id"),
    ));
    // one past 2^53, as a restore on a server refuses it
    cases.push((
        "INSERT INTO profiles(id, name, created) VALUES(9007199254740993, 'd', 0)".to_owned(),
        kind("profiles", "id"),
    ));
    cases.push((
        format!("INSERT INTO meta(k, v) VALUES('watch_deleted', '{{\"{most}\": \"1-a\"}}')"),
        Err(Unsound::Stops("watch_deleted")),
    ));
    for (sql, want) in cases {
        assert_eq!(after(&data, &sql)?, want, "{sql}");
    }
    Ok(())
}

#[test]
fn sound_refuses_a_file_outside_its_folder() -> Done {
    let data = filled("sound_files")?;
    let folder = data.to_str().ok_or("not text")?;
    let names = [
        "../../../sanguity.db",
        "/tmp/out",
        "a/b",
        "..",
        ".",
        "",
        "a\\b",
        ".hidden",
    ];
    for name in names {
        for (sql, table, column) in [
            (
                format!(
                    "INSERT INTO journal_photos(profile_id, file, type, bytes, created) VALUES(1, '{name}', 'png', 1, 0)"
                ),
                "journal_photos",
                "file",
            ),
            (
                format!(
                    "INSERT INTO upload_files(upload_id, name, path, file, bytes) VALUES(1, 'k', 'x', '{name}', 1)"
                ),
                "upload_files",
                "file",
            ),
            (
                format!(
                    "INSERT INTO insurance_plans(profile_id, body, front, created, created_name) VALUES(1, 'x', '{name}', 0, 'x')"
                ),
                "insurance_plans",
                "front",
            ),
            (
                format!(
                    "INSERT INTO insurance_plans(profile_id, body, back, created, created_name) VALUES(1, 'x', '{name}', 0, 'x')"
                ),
                "insurance_plans",
                "back",
            ),
        ] {
            assert_eq!(after(&data, &sql)?, file(table, column), "{sql}");
        }
        let listed = format!(
            r#"[{{"f": "a", "p": "x", "n": 1}}, {{"f": "{}", "p": "x", "n": 1}}]"#,
            name.replace('\\', "\\\\")
        );
        let sql = format!(
            "UPDATE uploads SET state = 'discarded', manifest = {}",
            sealed(&listed)?
        );
        assert_eq!(after(&data, &sql)?, file("uploads", "manifest"), "{name}");
    }
    let mut lists: Vec<String> = [
        "7",
        "{}",
        "[7]",
        "not JSON",
        "[{}]",
        r#"[{"f": 7, "p": "x", "n": 1}]"#,
        r#"[{"f": "a", "p": 7, "n": 1}]"#,
        r#"[{"f": "a", "p": "x", "n": "1"}]"#,
        r#"[{"f": "a", "p": "x", "n": true}]"#,
        "[[[[[[[[[[[[[[[[[[[[[[",
    ]
    .iter()
    .map(|list| sealed(list))
    .collect::<Made<_>>()?;
    lists.extend(["'enc:1:AAAA'".to_owned(), "'[]'".to_owned()]);
    for list in lists {
        let sql = format!("UPDATE uploads SET manifest = {list}");
        assert_eq!(after(&data, &sql)?, file("uploads", "manifest"), "{list}");
    }
    for path in [
        "/elsewhere/note.txt".to_owned(),
        "note.txt".to_owned(),
        format!("{folder}-2/profiles/1/note.txt"),
        format!("{folder}/sanguity.db"),
        format!("{folder}/profiles/1/../../sanguity.db"),
        format!("{folder}/build/note.txt"),
        format!("{folder}/profiles/10/note.txt"),
        format!("{folder}/profiles/2/note.txt"),
        format!("{folder}/profiles/1"),
        format!("{folder}/profiles/1/"),
    ] {
        let sql = format!(
            "UPDATE documents SET path = {} WHERE id = 'one'",
            sealed(&path)?
        );
        assert_eq!(after(&data, &sql)?, file("documents", "path"), "{path}");
        let sql = format!("UPDATE profiles SET watch_file = '{path}' WHERE id = 1");
        assert_eq!(
            after(&data, &sql)?,
            file("profiles", "watch_file"),
            "{path}"
        );
    }
    // never sealed, and where nothing says where the folder was
    for sql in [
        format!("UPDATE documents SET path = '{folder}/profiles/1/one.pdf' WHERE id = 'one'"),
        "DELETE FROM meta WHERE k = 'phone_folder'".to_owned(),
        "UPDATE meta SET v = '[\"/\"]' WHERE k = 'phone_folder'".to_owned(),
    ] {
        assert_eq!(after(&data, &sql)?, file("documents", "path"), "{sql}");
    }
    for slot in [
        "\"../../out\"",
        "\"/tmp/out\"",
        "7",
        "null",
        "\"\u{b2}\"",
        "\"99999999999999999999\"",
    ] {
        let held = sealed(&format!("{{\"secret\": \"made up\", \"slot\": {slot}}}"))?;
        let sql = format!("UPDATE settings SET sealed = {held}");
        assert_eq!(after(&data, &sql)?, file("settings", "sealed"), "{slot}");
    }
    Ok(())
}

#[test]
fn sound_refuses_what_would_never_open() -> Done {
    let data = filled("sound_opens")?;
    let said = |name, value: &str| {
        let sql = format!("INSERT INTO meta(k, v) VALUES('{name}', '{value}')");
        (sql, Unsound::Stops(name))
    };
    let of = |sql: &str, why| (sql.to_owned(), why);
    let mut cases = vec![
        of(
            "INSERT INTO users(username, pw_hash, created) VALUES('olive', 'x', 0)",
            Unsound::Person,
        ),
        of("DELETE FROM meta WHERE k = 'phone_person'", Unsound::Person),
        of(
            "UPDATE meta SET v = '2' WHERE k = 'phone_person'",
            Unsound::Person,
        ),
        of(
            "UPDATE meta SET v = '+1' WHERE k = 'phone_person'",
            Unsound::Person,
        ),
        of("DELETE FROM users", Unsound::Person),
        of("UPDATE users SET is_admin = 1", Unsound::Person),
        of("UPDATE users SET disabled = 1", Unsound::Person),
        of(
            "UPDATE users SET must_change_pw = 1",
            Unsound::Stops("must_change_pw"),
        ),
        of("DELETE FROM meta WHERE k = 'pepper'", Unsound::Pepper),
        of(
            "UPDATE meta SET v = NULL WHERE k = 'pepper'",
            Unsound::Pepper,
        ),
        said("require_2fa", "1"),
        said("oidc", "[]"),
        said("oidc", "7"),
        said("oidc", "{\"issuer\": 7}"),
        said(
            "oidc",
            "{\"issuer\": \"https://id.example.test\", \"client_id\": \"x\"}",
        ),
        said("demo_profile", "\u{b2}"),
        said("demo_profile", &"9".repeat(30)),
        of(
            "INSERT INTO settings(key, value, changed) VALUES('offsite.kind', '\"s3\"', 0)",
            Unsound::Stops("offsite.kind"),
        ),
    ];
    let short = sealed("AAAAAAAAAAAAAAAAAAAAAA==")?;
    for pepper in [
        short,
        "'enc:1:AAAA'".to_owned(),
        "'x'".to_owned(),
        "''".to_owned(),
        sealed("x")?,
    ] {
        let sql = format!("UPDATE meta SET v = {pepper} WHERE k = 'pepper'");
        cases.push((sql, Unsound::Pepper));
    }
    for (sql, want) in cases {
        assert_eq!(after(&data, &sql)?, Err(want), "{sql}");
    }
    Ok(())
}

/// No mark of the app's is near as long, and an upload's list is far shorter: neither is read whole
#[test]
fn sound_refuses_what_is_longer_than_the_app_writes() -> Done {
    let data = filled("sound_long")?;
    let long = "x".repeat(1 << 16);
    for name in [
        "watch_deleted",
        "phone.lost",
        "demo_profile",
        "oidc",
        "require_2fa",
        "cycle_refused_unread",
        "cycle_owed_unread",
        "cycle_restored_unread",
    ] {
        let sql = format!("INSERT INTO meta(k, v) VALUES('{name}', '{long}')");
        let fits = after(&data, &sql)?;
        assert!(
            !matches!(name, "watch_deleted" | "phone.lost") || fits.is_ok(),
            "{name}: {fits:?}"
        );
        let sql = format!("INSERT INTO meta(k, v) VALUES('{name}', '{long}x')");
        assert_eq!(after(&data, &sql)?, Err(Unsound::Stops(name)), "{name}");
    }
    for name in ["phone_folder", "phone_person", "pepper"] {
        let sql = format!("UPDATE meta SET v = '{long}x' WHERE k = '{name}'");
        assert_eq!(after(&data, &sql)?, Err(Unsound::Stops(name)), "{name}");
    }
    let slot = format!("{{\"secret\": \"{long}\", \"slot\": \"1\"}}");
    let sql = format!("UPDATE settings SET sealed = {}", sealed(&slot)?);
    assert_eq!(after(&data, &sql)?, file("settings", "sealed"));
    // as many files as one upload on a phone may have, with long names; and a list that is only long
    let names = "x".repeat(300);
    let each = format!(r#"{{"p":"{names}","f":"made-up","n":1,"z":"{names}"}}"#);
    let list = format!("[{}]", vec![each; 5000].join(","));
    let sql = |list: &str| {
        Ok::<_, Box<dyn Error>>(format!("UPDATE uploads SET manifest = {}", sealed(list)?))
    };
    assert_eq!(after(&data, &sql(&list)?)?, Ok(()));
    let spaces = format!("[{}]", " ".repeat(16 << 20));
    assert_eq!(after(&data, &sql(&spaces)?)?, file("uploads", "manifest"));
    // short, and of more values than a phone's limits read
    let values = |count: usize| {
        let more = vec!["0"; count].join(",");
        format!(r#"[{{"p":"a","f":"made-up","n":1,"z":[{more}]}}]"#)
    };
    assert_eq!(after(&data, &sql(&values(399_000))?)?, Ok(()));
    let more = values(400_001);
    assert_eq!(after(&data, &sql(&more)?)?, file("uploads", "manifest"));
    Ok(())
}

/// A row of a profile, an account or an import that is yet to be made would be found by it as its own. The count SQLite
/// keeps says what was given out: a profile with a high number doesn't, nor does a count that is gone
#[test]
fn a_restore_has_no_row_of_what_was_never_made() -> Done {
    let data = filled("never_made")?;
    for (sql, rows) in [
        ("UPDATE documents SET profile_id = 3 WHERE id = 'one'", 1),
        (
            "UPDATE documents SET profile_id = 901 WHERE id = 'one';
             UPDATE sqlite_sequence SET seq = 900 WHERE name = 'profiles'",
            1,
        ),
        // one that is gone keeps its number
        (
            "UPDATE uploads SET profile_id = 899;
             UPDATE sqlite_sequence SET seq = 900 WHERE name = 'profiles'",
            0,
        ),
    ] {
        let want = match rows {
            0 => Ok(()),
            rows => Err(Unsound::NeverGiven(rows)),
        };
        let got = after(&data, &format!("PRAGMA foreign_keys = OFF; {sql}"))?;
        assert_eq!(got, want, "{sql}");
    }
    Ok(())
}

/// SQLite reads a file that says a later version wrote it, and never writes to it: no start could go on with one
#[test]
fn a_restore_has_to_be_one_that_can_be_written() -> Done {
    let data = filled("written")?;
    let folder = data.with_file_name("asked");
    let restoring = folder.join("data.restoring");
    fs::create_dir_all(&restoring)?;
    for (at, version, want) in [
        (18, 0, Err(Unsound::Damaged)),
        (18, 3, Err(Unsound::Damaged)),
        (19, 0, Err(Unsound::Damaged)),
        (19, 3, Err(Unsound::Damaged)),
        (18, 2, Ok(())),
    ] {
        let mut bytes = fs::read(data.join("sanguity.db"))?;
        *bytes.get_mut(at).ok_or("no header")? = version;
        fs::write(restoring.join("sanguity.db"), bytes)?;
        let got = make_ready(&Folder::new(folder.join("data")), &keys()?, MINUTE);
        assert_eq!(got, want, "{at} {version}");
    }
    Ok(())
}

/// Who was signed in, and who this install is to an off-site place, stay with the install the backup is of
#[test]
fn a_restore_brings_no_sign_in_and_no_off_site_identity() -> Done {
    let data = filled("forgotten")?;
    let secret = "made-up-token-hash";
    let sql = format!(
        "INSERT INTO sessions(token_hash, user_id, created, last_seen, expires, idp_mfa) VALUES('{secret}', 1, 0, 0, 0, 0);
         INSERT INTO meta(k, v) VALUES('offsite.uid', 'made-up-uid'), ('offsite.recovery', 'made-up-phrase'), ('offsite.other', 'x')"
    );
    assert_eq!(after(&data, &sql)?, Ok(()));
    let restoring = data.with_file_name("asked").join("data.restoring");
    let left = fs::metadata(restoring.join("sanguity.db-wal")).map_or(0, |log| log.len());
    assert_eq!(left, 0);
    let bytes = fs::read(restoring.join("sanguity.db"))?;
    for gone in [secret, "made-up-uid", "made-up-phrase"] {
        let there = bytes.windows(gone.len()).any(|at| at == gone.as_bytes());
        assert!(!there, "{gone}");
    }
    assert_eq!(
        asked::<i64>(&restoring, "SELECT COUNT(*) FROM sessions")?,
        0
    );
    let marks = "SELECT COUNT(*) FROM meta WHERE k GLOB 'offsite.*'";
    assert_eq!(asked::<i64>(&restoring, marks)?, 1);
    Ok(())
}

/// A wrong index alone is made again, and then it is taken
#[test]
fn a_restore_with_a_wrong_index_is_mended_first() -> Done {
    let data = filled("sound_index")?;
    let folder = data.with_file_name("asked");
    fs::create_dir_all(folder.join("data.restoring"))?;
    let restoring = folder.join("data.restoring");
    fs::copy(data.join("sanguity.db"), restoring.join("sanguity.db"))?;
    past(
        &restoring,
        &["profiles_uid"],
        "UPDATE profiles SET uid = 'made up' WHERE id = 1",
    )?;
    let ready = || -> Made<_> {
        Ok(make_ready(
            &Folder::new(folder.join("data")),
            &keys()?,
            MINUTE,
        ))
    };
    assert_eq!(ready()?, Err(Unsound::Indexes));
    let store = open(&restoring)?;
    // while a store is open on it, it is no one else's to look at
    assert_eq!(ready()?, Err(Unsound::Store(Refusal::Running.into())));
    assert!(mend_indexes(&store)?.sound);
    drop(store);
    assert_eq!(ready()?, Ok(()));
    assert_eq!(
        fs::read_to_string(restoring.join("ready.json"))?,
        format!(
            "{{\"keys\": [\"{}\"]}}",
            key().id().0.map(|byte| format!("{byte:02x}")).concat()
        )
    );
    Ok(())
}

#[test]
fn a_restore_that_no_start_would_open_is_not_ready() -> Done {
    let data = filled("not_ready")?;
    let pages = "PRAGMA writable_schema = ON; UPDATE sqlite_schema SET rootpage = (SELECT rootpage FROM sqlite_schema \
         WHERE name = 'profiles') WHERE name = 'documents_profile'";
    assert_eq!(after(&data, pages)?, Err(Unsound::Damaged));
    let folder = data.with_file_name("asked");
    let restoring = folder.join("data.restoring");
    let ready = |keys: Keyring| make_ready(&Folder::new(folder.join("data")), &keys, MINUTE);
    let fresh = || -> Done {
        fs::remove_dir_all(&restoring)?;
        fs::create_dir_all(&restoring)?;
        fs::copy(data.join("sanguity.db"), restoring.join("sanguity.db"))?;
        Ok(())
    };
    fresh()?;
    // files of a profile that the database never made
    fs::create_dir_all(restoring.join("profiles/99"))?;
    fs::write(restoring.join("profiles/99/x"), "x")?;
    assert_eq!(
        ready(keys()?),
        Err(Unsound::Refused(Refusal::UnknownFolders(1)))
    );
    fresh()?;
    let other = Keyring::handed_over(vec![DataKey::from_bytes([8; 32])])?;
    assert_eq!(ready(other), file("uploads", "manifest"));
    fresh()?;
    for beside in ["sanguity.db-journal", "sanguity.db-wal"] {
        fs::write(restoring.join(beside), "x")?;
        assert_eq!(ready(keys()?), Err(Unsound::Refused(Refusal::HotJournal)));
        assert_eq!(fs::read_to_string(restoring.join(beside))?, "x");
        fresh()?;
    }
    fresh()?;
    std::os::unix::fs::symlink("/nowhere-made-up", restoring.join("link"))?;
    let link = StoreError::Io(std::io::ErrorKind::InvalidData);
    assert_eq!(ready(keys()?), Err(Unsound::Store(link)));
    fresh()?;
    fs::write(restoring.join("sanguity.db"), "x")?;
    assert!(ready(keys()?).is_err());
    fs::remove_file(restoring.join("sanguity.db"))?;
    assert!(ready(keys()?).is_err());
    assert!(!restoring.join("ready.json").exists());
    Ok(())
}

#[test]
fn a_restored_phones_database_has_no_statistics() -> Done {
    let data = filled("restored_statistics")?;
    assert_eq!(after(&data, "ANALYZE")?, Ok(()));
    let restored = data.with_file_name("asked").join("data.restoring");
    let sql = "SELECT COUNT(*) FROM sqlite_master WHERE name GLOB 'sqlite_stat*'";
    assert_eq!(asked::<i64>(&restored, sql)?, 0);
    Ok(())
}

#[test]
fn a_phone_refuses_another_encoding() -> Done {
    let data = filled("restored_utf16")?;
    utf16::in_utf16(&data.join("sanguity.db"))?;
    assert_eq!(after(&data, "")?, Err(Unsound::Store(StoreError::Encoding)));
    Ok(())
}
