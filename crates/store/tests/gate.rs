//! The check at the door: every refusal leaves the folder as it was, and a settled one passes

mod common;
mod utf16;

use std::collections::BTreeSet;
use std::fs::{self, File, Permissions};
use std::os::unix::fs::{PermissionsExt, symlink};
use std::path::{Path, PathBuf};

use common::{Done, Made, Python, scratch, snapshot};
use flate2::read::GzDecoder;
use rusqlite::config::DbConfig;
use rusqlite::{Connection, OpenFlags};
use store::error::{Missing, Refusal, StoreError};
use store::gate::{Look, REPAIRS, SEALED_COLUMNS, Settled, enter, look};
use store::lock::{Holder, holder, take};
use store::open::{Options, Store};
use store::restore::journal::tidy;
use store::schema::Version;
use tar::Archive;
use vault::key::{DataKey, Keyring};
use vault::seal::seal_field;

fn manifest() -> &'static Path {
    Path::new(env!("CARGO_MANIFEST_DIR"))
}

/// An archive's data folder, unpacked into `into`/data, and its key
fn unpack(archive: &Path, into: &Path) -> Made<(PathBuf, Option<Keyring>)> {
    let data = into.join("data");
    fs::create_dir_all(&data)?;
    let mut keys = None;
    let mut archive = Archive::new(GzDecoder::new(File::open(archive)?));
    for entry in archive.entries()? {
        let mut entry = entry?;
        let path = entry.path()?.into_owned();
        if path == Path::new("key") {
            let at = into.join("key");
            entry.unpack(&at)?;
            keys = Some(Keyring::parse(&fs::read(at)?)?);
        } else if path.starts_with("data") {
            let at = into.join(&path);
            if let Some(up) = at.parent() {
                fs::create_dir_all(up)?;
            }
            if entry.header().entry_type().is_dir() {
                fs::create_dir_all(&at)?;
            } else {
                entry.unpack(&at)?;
            }
        }
    }
    Ok((data, keys))
}

/// The folder of a recorded case, in a folder of `test`'s own
fn recorded(test: &str, case: &str) -> Made<(PathBuf, Keyring)> {
    let from = manifest().join("tests/data/recorded");
    let (data, keys) = unpack(&from.join(case).join("folder.tar.gz"), &scratch(test)?)?;
    let keys = match keys {
        Some(keys) => keys,
        None => Keyring::parse(&fs::read(from.join("key"))?)?,
    };
    Ok((data, keys))
}

fn beside(data: &Path, suffix: &str) -> PathBuf {
    data.join(format!("sanguity.db{suffix}"))
}

fn run(data: &Path, sql: &str) -> Done {
    let db = Connection::open(data.join("sanguity.db"))?;
    db.execute_batch(sql)?;
    Ok(())
}

/// The folder as a process leaves it that is killed once `sql` is committed: the rows wait in the `-wal`, and
/// `-shm` is beside it
fn killed(data: &Path, sql: &str) -> Done {
    let db = Connection::open(data.join("sanguity.db"))?;
    db.execute_batch("PRAGMA journal_mode=WAL; PRAGMA wal_autocheckpoint=0;")?;
    db.execute_batch(sql)?;
    let mut left = Vec::new();
    for suffix in ["", "-wal", "-shm"] {
        left.push((beside(data, suffix), fs::read(beside(data, suffix))?));
    }
    drop(db);
    for (path, bytes) in left {
        fs::write(&path, bytes)?;
        fs::set_permissions(&path, Permissions::from_mode(0o600))?;
    }
    Ok(())
}

const NO_HASHES: &str = "UPDATE users SET pw_hash='made up'; DELETE FROM recovery_codes";

const MARK: &str = "INSERT OR REPLACE INTO meta(k, v) VALUES('made_up_mark', '1')";

fn ready(schema: i64, owed: &str, by: &str) -> String {
    format!(
        "INSERT OR REPLACE INTO meta(k, v) VALUES('ready_for_0.5.0', '{{\"schema\": {schema}, \"owed\": {owed}, \
         \"left\": {{}}, \"background\": {{\"documents\": 0}}, \"by\": \"{by}\"}}')"
    )
}

/// What is left beside the database, over and above the folder as it was made
#[derive(Debug, Clone, Copy)]
enum Left {
    Nothing,
    WalAndShm,
    WalAlone,
}

const LEFT: [Left; 3] = [Left::Nothing, Left::WalAndShm, Left::WalAlone];

/// A killed process's leftovers: rows waiting where the database opens, and any bytes where it doesn't
fn leave(data: &Path, left: Left) -> Done {
    let db = data.join("sanguity.db");
    if matches!(left, Left::Nothing) || !fs::symlink_metadata(&db).is_ok_and(|db| db.is_file()) {
        return Ok(());
    }
    if beside(data, "-wal").exists() {
        // the case made its own
    } else if !fs::read(&db)?.starts_with(b"SQLite format 3\0") || killed(data, MARK).is_err() {
        fs::write(beside(data, "-wal"), [7; 100])?;
        fs::write(beside(data, "-shm"), [7; 100])?;
    }
    if matches!(left, Left::WalAlone) && beside(data, "-shm").exists() {
        fs::remove_file(beside(data, "-shm"))?;
    }
    Ok(())
}

fn both(data: &Path, keys: Option<&Keyring>) -> (Result<Look, Refusal>, Result<Look, Refusal>) {
    (
        look(data, keys),
        enter(data, keys).map(|passed| passed.found().clone()),
    )
}

/// `look` and `enter` answer `expected` for the folder that `prepare` makes of a recorded one, with and without a
/// `-wal` and a `-shm`, and nothing in it changes
fn refused(test: &str, case: &str, expected: Refusal, prepare: impl Fn(&Path) -> Done) -> Done {
    for left in LEFT {
        let (data, keys) = recorded(test, case)?;
        prepare(&data)?;
        leave(&data, left)?;
        let before = snapshot(&data)?;
        let got = both(&data, Some(&keys));
        assert_eq!(
            got,
            (Err(expected.clone()), Err(expected.clone())),
            "{test} {left:?}"
        );
        assert_eq!(snapshot(&data)?, before, "{test} {left:?}");
    }
    Ok(())
}

fn refused_sql(test: &str, expected: Refusal, sql: &str) -> Done {
    refused(test, "new", expected, |data| run(data, sql))
}

fn settled(found: Look) -> Made<Settled> {
    match found {
        Look::Settled(settled) => Ok(settled),
        Look::New => Err("taken for a new install".into()),
        Look::Phone => Err("taken for a phone's".into()),
    }
}

fn said(refusal: Refusal) -> StoreError {
    StoreError::from(refusal)
}

/// The folder passes, `look` writes nothing and `enter` makes at most the lock
fn passes(data: &Path, keys: Option<&Keyring>) -> Made<Look> {
    let before = snapshot(data)?;
    let found = look(data, keys).map_err(said)?;
    assert_eq!(snapshot(data)?, before);
    let had_lock = data.join("app.lock").exists();
    let passed = enter(data, keys).map_err(said)?;
    assert_eq!(passed.found(), &found);
    assert_eq!(holder(data)?, Holder::Rust);
    assert_eq!(passed.folder(), fs::canonicalize(data)?);
    let mut after = snapshot(data)?;
    let mut before = before;
    if !had_lock {
        assert!(after.remove("app.lock").is_some());
        after.remove("");
        before.remove("");
    }
    assert_eq!(after, before);
    drop(passed);
    Ok(found)
}

#[test]
fn settled_folders_pass() -> Done {
    for case in [
        "new",
        "old-0.2.0",
        "old-0.2.1",
        "old-0.3.0",
        "old-0.3.7",
        "old-0.4.0",
    ] {
        for left in LEFT {
            let (data, keys) = recorded("settled", case)?;
            leave(&data, left)?;
            let found = settled(passes(&data, Some(&keys))?)?;
            assert_eq!(found.by, Version::FIRST, "{case} {left:?}");
        }
    }
    // the folder with a row in every table, whose one source is disconnected
    let (data, keys) = recorded("settled_full", "full")?;
    settled(passes(&data, Some(&keys))?)?;
    Ok(())
}

#[test]
fn the_old_installs_as_they_are() -> Done {
    let from = manifest().join("../../tests/fixtures/old-installs");
    for (version, expected) in [
        ("0.2.0", Refusal::Older(59)),
        ("0.2.1", Refusal::Older(59)),
        ("0.3.0", Refusal::Older(60)),
        ("0.3.7", Refusal::Older(63)),
        ("0.4.0", Refusal::NotSettled),
    ] {
        for left in LEFT {
            let (data, keys) = unpack(
                &from.join(format!("{version}.tar.gz")),
                &scratch("as_they_are")?,
            )?;
            leave(&data, left)?;
            let before = snapshot(&data)?;
            let got = both(&data, keys.as_ref());
            assert_eq!(
                got,
                (Err(expected.clone()), Err(expected.clone())),
                "{version} {left:?}"
            );
            assert_eq!(snapshot(&data)?, before, "{version} {left:?}");
        }
    }
    Ok(())
}

/// Every row of the plan's table A, and each of the recorder's start-up cases that 0.4.2 refuses or a row refuses
#[test]
fn each_refusal_leaves_the_folder_as_it_was() -> Done {
    let note = |data: &Path, text: &str| -> Done {
        // there is something to put back: with this folder gone and the database in place, all would be back
        fs::create_dir(data.join("before-restore-20261115-120000"))?;
        fs::write(data.join("restore-under-way.json"), text)?;
        Ok(())
    };
    let under_way = r#"{"backup": "made-up.tar.gz", "aside": "before-restore-20261115-120000",
        "existed": ["sanguity.db", "profiles"], "moved": []}"#;
    let done = |change: &str| {
        format!(
            r#"{{"aside": "before-restore-20261115-120000", "existed": [], "moved": [], {change}}}"#
        )
    };
    for (test, text) in [
        ("under_way", under_way.to_owned()),
        ("under_way_junk", "junk{".to_owned()),
        ("under_way_done_word", done(r#""done": "true""#)),
        ("under_way_done_false", done(r#""done": false"#)),
        ("under_way_done_alone", r#"{"done": true}"#.to_owned()),
        (
            "under_way_done_name",
            r#"{"aside": "before-restore-2026", "existed": [], "moved": [], "done": true}"#.to_owned(),
        ),
        (
            "under_way_done_existed",
            r#"{"aside": "before-restore-20261115-120000", "existed": ["x"], "moved": [], "done": true}"#
                .to_owned(),
        ),
        (
            "under_way_done_aside",
            r#"{"aside": "../x", "existed": [], "moved": [], "done": true}"#.to_owned(),
        ),
        (
            "under_way_done_moved",
            r#"{"aside": "before-restore-20261115-120000", "existed": [], "moved": ["x"], "done": true}"#
                .to_owned(),
        ),
        (
            "under_way_huge",
            done(&format!(r#""done": true, "x": "{}""#, "x".repeat(100_000))),
        ),
    ] {
        refused(test, "new", Refusal::RestoreUnderWay, |data| note(data, &text))?;
    }
    refused("under_way_link", "new", Refusal::RestoreUnderWay, |data| {
        Ok(symlink("nothing", data.join("restore-under-way.json"))?)
    })?;

    refused_sql("newer", Refusal::Newer(999), "PRAGMA user_version=999")?;
    refused_sql("newer_by_one", Refusal::Newer(79), "PRAGMA user_version=79")?;
    refused_sql("older", Refusal::Older(77), "PRAGMA user_version=77")?;

    for (test, sql) in [
        (
            "no_row",
            "DELETE FROM meta WHERE k='ready_for_0.5.0'".to_owned(),
        ),
        (
            "row_junk",
            "UPDATE meta SET v='junk{' WHERE k='ready_for_0.5.0'".to_owned(),
        ),
        (
            "row_not_an_object",
            "UPDATE meta SET v='[]' WHERE k='ready_for_0.5.0'".to_owned(),
        ),
        (
            "row_huge",
            "UPDATE meta SET v=replace(v, '{}', '{\"x\": \"' || hex(zeroblob(100000)) || '\"}') \
             WHERE k='ready_for_0.5.0'"
                .to_owned(),
        ),
        ("row_wrong_schema", ready(77, "[]", "0.4.2")),
        ("row_older_by", ready(78, "[]", "0.4.1")),
        ("row_by_candidate", ready(78, "[]", "0.4.2-rc1")),
        ("row_by_other_digits", ready(78, "[]", "\u{660}.4.2")),
        ("row_by_long", ready(78, "[]", "0.4.10000000000")),
        ("row_owed_no_list", ready(78, "{}", "0.4.2")),
        ("no_meta", "DROP TABLE meta".to_owned()),
    ] {
        refused_sql(test, Refusal::NotSettled, &sql)?;
    }

    let owed = |names: &[&str]| Refusal::Owed(names.iter().map(|&n| n.to_owned()).collect());
    refused_sql(
        "owed",
        owed(&["milestones"]),
        &ready(78, "[\"milestones\"]", "0.4.2"),
    )?;
    refused_sql(
        "owed_unknown",
        owed(&["unknown", "encryption"]),
        &ready(
            78,
            "[\"a made-up diagnosis\", \"encryption\", 5, \"another\", \"encryption\"]",
            "0.4.2",
        ),
    )?;

    refused_sql(
        "missing_table",
        Refusal::Missing(Missing {
            table: "news_seen",
            column: None,
        }),
        "DROP TABLE news_seen",
    )?;
    refused_sql(
        "missing_column",
        Refusal::Missing(Missing {
            table: "users",
            column: Some("totp_secret"),
        }),
        "ALTER TABLE users DROP COLUMN totp_secret",
    )?;

    for (test, state) in [
        ("connected", "'active'"),
        ("connected_lost", "'needs reconnect'"),
        ("connected_case", "'Disconnected'"),
        ("connected_blob", "x'00'"),
    ] {
        refused(test, "full", Refusal::ConnectedSources(1), |data| {
            run(
                data,
                &format!(
                    "PRAGMA ignore_check_constraints=ON; UPDATE connections SET state={state}"
                ),
            )
        })?;
    }
    Ok(())
}

#[test]
fn folders_the_database_never_made_are_refused() -> Done {
    let folder = |data: &Path, name: &str, file: bool| -> Done {
        let at = data.join("profiles").join(name);
        fs::create_dir_all(at.join("uploads"))?;
        if file {
            fs::write(at.join("uploads/made-up.txt"), b"not this database's")?;
        }
        Ok(())
    };
    // old-0.4.0 has given out profile 1, and perhaps more: read what it has
    let given = {
        let (data, _) = recorded("unknown_given", "old-0.4.0")?;
        let db = Connection::open(data.join("sanguity.db"))?;
        db.query_row(
            "SELECT MAX(IFNULL((SELECT seq FROM sqlite_sequence WHERE name='profiles'), 0),
                        IFNULL((SELECT MAX(id) FROM profiles), 0))",
            [],
            |row| row.get::<_, i64>(0),
        )?
    };
    let above = (given + 1).to_string();
    let aside = format!(".deleting-{}", given + 2);
    refused("unknown", "old-0.4.0", Refusal::UnknownFolders(2), |data| {
        folder(data, &above, true)?;
        folder(data, &aside, true)?;
        folder(data, "made-up", true)?;
        folder(data, ".deleting-", true)
    })?;
    refused(
        "unknown_long",
        "old-0.4.0",
        Refusal::UnknownFolders(1),
        |data| folder(data, "99999999999999999999999", true),
    )?;
    refused(
        "unknown_link_in_it",
        "new",
        Refusal::UnknownFolders(1),
        |data| {
            folder(data, "7", false)?;
            Ok(symlink("nothing", data.join("profiles/7/uploads/link"))?)
        },
    )?;
    // the count stands where the rows are gone, and a row where the count is lost
    for (test, sql) in [
        ("count_alone", "DELETE FROM profiles"),
        (
            "row_alone",
            "DELETE FROM sqlite_sequence WHERE name='profiles'",
        ),
    ] {
        let (data, keys) = recorded(test, "old-0.4.0")?;
        run(&data, &format!("PRAGMA foreign_keys=OFF; {sql}"))?;
        folder(&data, &given.to_string(), true)?;
        passes(&data, Some(&keys))?;
    }
    // an empty one, a folder of a link and one of an id given out are no reason
    let (data, keys) = recorded("unknown_empty", "old-0.4.0")?;
    folder(&data, &above, false)?;
    folder(&data, &format!(".deleting-{given}"), true)?;
    fs::create_dir(data.join("elsewhere"))?;
    fs::write(data.join("elsewhere/made-up"), b"x")?;
    symlink(
        "../elsewhere",
        data.join("profiles").join((given + 5).to_string()),
    )?;
    symlink(
        "../../elsewhere",
        data.join("profiles").join(&above).join("folder"),
    )?;
    passes(&data, Some(&keys))?;
    Ok(())
}

#[test]
fn a_new_install_passes_and_one_without_its_database_does_not() -> Done {
    let data = scratch("new_install")?;
    assert_eq!(passes(&data, None)?, Look::New);
    assert_eq!(passes(&data, None)?, Look::New);

    let data = scratch("new_with_empty_folders")?;
    fs::create_dir_all(data.join("profiles/1/uploads"))?;
    fs::write(data.join("profiles/made-up"), b"x")?;
    assert_eq!(passes(&data, None)?, Look::New);

    let data = scratch("lost_database")?;
    fs::create_dir_all(data.join("profiles/1/uploads"))?;
    fs::write(data.join("profiles/1/uploads/made-up"), b"x")?;
    fs::create_dir_all(data.join("profiles/.deleting-2"))?;
    fs::write(data.join("profiles/.deleting-2/made-up"), b"x")?;
    let before = snapshot(&data)?;
    let expected = Err(Refusal::UnknownFolders(2));
    assert_eq!(both(&data, None), (expected.clone(), expected));
    // no app.lock is made on a refusal
    assert_eq!(snapshot(&data)?, before);
    Ok(())
}

#[test]
fn our_own_new_install_passes_our_gate() -> Done {
    let data = scratch("our_own")?;
    let key = fs::read(manifest().join("tests/data/recorded/key"))?;
    let options = Options::server(1_794_744_000, Version::new(0, 5, 0));
    drop(Store::open(
        enter(&data, None).map_err(said)?,
        Keyring::parse(&key)?,
        options,
    )?);
    let keys = Keyring::parse(&key)?;
    let found = settled(passes(&data, Some(&keys))?)?;
    assert_eq!(found.by, Version::new(0, 5, 0));
    assert_eq!((found.left.len(), found.documents_waiting), (0, 0));
    // made with its pepper, so the key is asked for from the first start
    assert_eq!(look(&data, None), Err(Refusal::NoKey));
    Ok(())
}

#[test]
fn rows_waiting_in_the_wal_are_seen() -> Done {
    for shm in [true, false] {
        // the ready row only there
        let (data, keys) = recorded("row_in_wal", "new")?;
        run(&data, "DELETE FROM meta WHERE k='ready_for_0.5.0'")?;
        killed(&data, &ready(78, "[]", "0.4.3"))?;
        if !shm {
            fs::remove_file(beside(&data, "-shm"))?;
        }
        let found = settled(passes(&data, Some(&keys))?)?;
        assert_eq!(found.by, Version::new(0, 4, 3));
        // and its removal only there
        let (data, keys) = recorded("row_gone_in_wal", "new")?;
        killed(&data, "DELETE FROM meta WHERE k='ready_for_0.5.0'")?;
        if !shm {
            fs::remove_file(beside(&data, "-shm"))?;
        }
        let before = snapshot(&data)?;
        let expected = Err(Refusal::NotSettled);
        assert_eq!(both(&data, Some(&keys)), (expected.clone(), expected));
        assert_eq!(snapshot(&data)?, before);
    }
    Ok(())
}

#[test]
fn a_hot_journal_is_refused_untouched() -> Done {
    let (data, keys) = recorded("hot_journal", "new")?;
    let db = Connection::open(data.join("sanguity.db"))?;
    db.execute_batch(
        "PRAGMA journal_mode=DELETE; PRAGMA cache_size=1; BEGIN;
         UPDATE meta SET v='x' || v;
         WITH RECURSIVE n(i) AS (VALUES(1) UNION ALL SELECT i + 1 FROM n WHERE i < 2000)
         INSERT INTO meta(k, v) SELECT 'made_up_' || i, hex(zeroblob(200)) FROM n;",
    )?;
    let left: Vec<_> = ["", "-journal"]
        .iter()
        .map(|suffix| Ok((beside(&data, suffix), fs::read(beside(&data, suffix))?)))
        .collect::<std::io::Result<_>>()?;
    drop(db);
    for (path, bytes) in left {
        fs::write(path, bytes)?;
    }
    let before = snapshot(&data)?;
    let expected = Err(Refusal::HotJournal);
    assert_eq!(both(&data, Some(&keys)), (expected.clone(), expected));
    assert_eq!(snapshot(&data)?, before);
    // an empty one says nothing
    File::create(beside(&data, "-journal"))?;
    run(&data, "SELECT 1")?;
    File::create(beside(&data, "-journal"))?;
    passes(&data, Some(&keys))?;
    Ok(())
}

#[test]
fn not_a_database_is_told_from_a_damaged_one() -> Done {
    let db = |data: &Path| data.join("sanguity.db");
    refused("empty", "new", Refusal::NotADatabase, |data| {
        File::create(db(data))?;
        Ok(())
    })?;
    refused("text", "new", Refusal::NotADatabase, |data| {
        Ok(fs::write(
            db(data),
            "made up, and long enough to be a header",
        )?)
    })?;
    refused("short", "new", Refusal::NotADatabase, |data| {
        Ok(fs::write(db(data), b"SQLite format 3")?)
    })?;
    refused("database_folder", "new", Refusal::NotADatabase, |data| {
        fs::remove_file(db(data))?;
        Ok(fs::create_dir(db(data))?)
    })?;
    // SQLite would follow it, and look for the -wal beside what it points to
    refused("database_link", "new", Refusal::NotADatabase, |data| {
        fs::rename(db(data), data.join("elsewhere.db"))?;
        Ok(symlink("elsewhere.db", db(data))?)
    })?;
    for suffix in ["-wal", "-shm"] {
        let (data, keys) = recorded("side_link", "new")?;
        fs::write(data.join("elsewhere"), b"made up")?;
        symlink("elsewhere", beside(&data, suffix))?;
        let before = snapshot(&data)?;
        assert_eq!(look(&data, Some(&keys)), Err(Refusal::NotADatabase));
        assert_eq!(snapshot(&data)?, before);
    }
    refused("damaged", "new", Refusal::Damaged, |data| {
        let mut bytes = fs::read(db(data))?;
        for byte in bytes.iter_mut().skip(100).take(4000) {
            *byte = 0x55;
        }
        Ok(fs::write(db(data), bytes)?)
    })?;
    Ok(())
}

/// Sanguity never writes one, and a backup of it could not be restored
#[test]
fn a_database_in_another_encoding_is_refused() -> Done {
    refused("utf16", "new", Refusal::OtherEncoding, |data| {
        utf16::in_utf16(&data.join("sanguity.db"))
    })
}

#[test]
fn documents_without_a_hash_are_no_reason() -> Done {
    let (data, keys) = recorded("waiting", "new")?;
    run(
        &data,
        "UPDATE meta SET v=replace(v, '\"documents\": 0', '\"documents\": 12') WHERE k='ready_for_0.5.0'",
    )?;
    let found = settled(look(&data, Some(&keys)).map_err(said)?)?;
    assert_eq!(found.documents_waiting, 12);
    Ok(())
}

#[test]
fn left_is_no_reason() -> Done {
    let (data, keys) = recorded("left", "new")?;
    run(
        &data,
        "UPDATE meta SET v=replace(v, '\"left\": {}', '\"left\": {\"encryption\": 2, \"a made-up name\": 3, \
         \"another\": 4, \"phone upload secrets\": 1, \"milestones\": \"many\"}') WHERE k='ready_for_0.5.0'",
    )?;
    let found = settled(look(&data, Some(&keys)).map_err(said)?)?;
    let left: Vec<(&str, u64)> = found.left.iter().map(|(n, c)| (n.as_str(), *c)).collect();
    assert_eq!(
        left,
        [
            ("encryption", 2),
            ("unknown", 7),
            ("phone upload secrets", 1)
        ]
    );
    for odd in ["\"left\": []", "\"gone\": 1"] {
        let (data, keys) = recorded("left_odd", "new")?;
        run(
            &data,
            &format!(
                "UPDATE meta SET v=replace(v, '\"left\": {{}}', '{odd}') WHERE k='ready_for_0.5.0'"
            ),
        )?;
        assert_eq!(settled(look(&data, Some(&keys)).map_err(said)?)?.left, []);
    }
    Ok(())
}

#[test]
fn by_is_a_version_from_0_4_2() -> Done {
    for by in ["0.4.2", "0.4.10", "0.5.0", "1.0.0"] {
        let (data, keys) = recorded("by", "new")?;
        run(&data, &ready(78, "[]", by))?;
        let found = settled(look(&data, Some(&keys)).map_err(said)?)?;
        assert_eq!(found.by.to_string(), by);
    }
    Ok(())
}

#[test]
fn a_done_restore_is_left_to_be_tidied() -> Done {
    let (data, keys) = recorded("done", "new")?;
    assert!(!enter(&data, Some(&keys)).map_err(said)?.restore_done());
    fs::write(
        data.join("restore-under-way.json"),
        r#"{"backup": "made-up.tar.gz", "aside": "before-restore-20261115-120000-1",
            "existed": ["sanguity.db", "sanguity.db-wal", "profiles"], "moved": ["sanguity.db"], "done": true}"#,
    )?;
    passes(&data, Some(&keys))?;
    assert!(enter(&data, Some(&keys)).map_err(said)?.restore_done());
    Ok(())
}

/// Every folder a restore was stopped in, by 0.4.2: refused while its note is there, but for the one that says done,
/// whose database a restore of 0.4.2 has left without the ready row
#[test]
fn a_stopped_restore_is_refused() -> Done {
    let stops = manifest().join("tests/data/recorded/stops");
    let (mut under_way, mut done) = (0, 0);
    for entry in fs::read_dir(stops)? {
        let (data, keys) = unpack(&entry?.path(), &scratch("stops")?)?;
        let said = fs::read_to_string(data.join("restore-under-way.json"))?;
        let expected = if said.contains("\"done\": true") {
            done += 1;
            Err(Refusal::NotSettled)
        } else {
            under_way += 1;
            Err(Refusal::RestoreUnderWay)
        };
        let before = snapshot(&data)?;
        assert_eq!(both(&data, keys.as_ref()), (expected.clone(), expected));
        assert_eq!(snapshot(&data)?, before);
    }
    assert_eq!((under_way, done), (10, 1));
    Ok(())
}

#[test]
fn the_key_is_missing_or_another() -> Done {
    let other = Keyring::handed_over(vec![DataKey::new()?])?;
    let check = |test: &str, sql: &str, keys: Option<&Keyring>, expected: Refusal| -> Done {
        for left in LEFT {
            let (data, _) = recorded(test, "new")?;
            run(&data, sql)?;
            leave(&data, left)?;
            let before = snapshot(&data)?;
            assert_eq!(
                both(&data, keys),
                (Err(expected.clone()), Err(expected.clone())),
                "{test} {left:?}"
            );
            assert_eq!(snapshot(&data)?, before);
        }
        Ok(())
    };
    let none = "SELECT 1";
    check("no_key", none, None, Refusal::NoKey)?;
    check("other_key", none, Some(&other), Refusal::OtherKey)?;
    // nothing but a sealed column, and nothing but a sealed file
    let lone = "DELETE FROM meta WHERE k='pepper';
                INSERT INTO outside_contacts(purpose, host, first, last, count)
                VALUES('x', 'enc:1:bWFkZSB1cA==', 0, 0, 1)";
    check("lone_column_no_key", lone, None, Refusal::NoKey)?;
    check("lone_column_damaged", lone, Some(&other), Refusal::OtherKey)?;
    // a pepper in plain says nothing of the key, nor of what else is sealed
    let plain = "UPDATE meta SET v='bWFkZSB1cA==' WHERE k='pepper'";
    let (data, keys) = recorded("plain_pepper", "new")?;
    run(&data, plain)?;
    passes(&data, Some(&keys))?;
    passes(&data, None)?;
    check(
        "plain_pepper_no_key",
        &format!(
            "{plain}; {}",
            lone.replace("DELETE FROM meta WHERE k='pepper';", "")
        ),
        None,
        Refusal::NoKey,
    )?;
    let (data, keys) = recorded("sealed_file", "new")?;
    run(&data, "DELETE FROM meta WHERE k='pepper'")?;
    passes(&data, None)?;
    fs::create_dir_all(data.join("profiles/1"))?;
    fs::write(data.join("profiles/1/data.json"), b"SGE1 made up")?;
    run(
        &data,
        "UPDATE sqlite_sequence SET seq=1 WHERE name='profiles'",
    )?;
    let before = snapshot(&data)?;
    assert_eq!(look(&data, None), Err(Refusal::NoKey));
    assert_eq!(snapshot(&data)?, before);
    passes(&data, Some(&keys))?;
    Ok(())
}

/// `atrest.check_key` and `load_pepper`: the pepper tells the key, and where there is none the first document's path,
/// or else the first sealed value there is
#[test]
fn what_tells_the_key() -> Done {
    let (data, keys) = recorded("tells", "old-0.4.0")?;
    // a damaged document path, where the pepper opens, is left for resealing to count
    run(&data, "UPDATE documents SET path='enc:1:bWFkZSB1cA=='")?;
    passes(&data, Some(&keys))?;
    run(&data, NO_HASHES)?;
    run(&data, "DELETE FROM meta WHERE k='pepper'")?;
    assert_eq!(look(&data, Some(&keys)), Err(Refusal::OtherKey));
    let (data, keys) = recorded("tells_path", "old-0.4.0")?;
    run(&data, NO_HASHES)?;
    run(
        &data,
        "DELETE FROM meta WHERE k='pepper'; UPDATE events SET body='enc:1:bWFkZSB1cA=='",
    )?;
    passes(&data, Some(&keys))?;
    // a pepper that doesn't open stops the start whatever else opens
    run(
        &data,
        "INSERT INTO meta(k, v) VALUES('pepper', 'enc:1:bWFkZSB1cA==')",
    )?;
    assert_eq!(look(&data, Some(&keys)), Err(Refusal::OtherKey));
    Ok(())
}

#[test]
fn the_python_app_refuses_us_and_the_rust_app_too() -> Done {
    let (data, keys) = recorded("running", "new")?;
    let python = Python::app(&data)?;
    let before = snapshot(&data)?;
    let expected = Err(Refusal::PythonRunning);
    assert_eq!(both(&data, Some(&keys)), (expected.clone(), expected));
    assert_eq!(snapshot(&data)?, before);
    python.end()?;
    let app = enter(&data, Some(&keys)).map_err(said)?;
    let expected = Err(Refusal::Running);
    assert_eq!(both(&data, Some(&keys)), (expected.clone(), expected));
    drop(app);
    passes(&data, Some(&keys))?;
    Ok(())
}

#[test]
fn two_rust_apps_one_wins_at_the_door() -> Done {
    let (data, _) = recorded("door_race", "new")?;
    fs::remove_file(data.join("app.lock"))?;
    // without keys it is refused, and no app.lock is made
    assert_eq!(enter(&data, None).err(), Some(Refusal::NoKey));
    assert!(!data.join("app.lock").exists());
    let data = scratch("door_race_new")?;
    let start = std::sync::Arc::new(std::sync::Barrier::new(2));
    let asked: Vec<_> = (0..2)
        .map(|_| {
            let data = data.clone();
            let start = start.clone();
            std::thread::spawn(move || {
                start.wait();
                enter(&data, None)
            })
        })
        .collect();
    let mut got = Vec::new();
    for one in asked {
        got.push(one.join().map_err(|_| "a thread")?);
    }
    assert_eq!(got.iter().filter(|one| one.is_ok()).count(), 1);
    assert!(
        got.iter()
            .any(|one| one.as_ref().err() == Some(&Refusal::Running))
    );
    Ok(())
}

#[test]
fn a_folder_behind_a_link_is_the_folder() -> Done {
    let (data, keys) = recorded("folder_link", "new")?;
    let link = data.with_file_name("link");
    symlink(&data, &link)?;
    let before = snapshot(&data)?;
    let passed = enter(&link, Some(&keys)).map_err(said)?;
    assert_eq!(passed.folder(), fs::canonicalize(&data)?);
    assert_eq!(enter(&data, Some(&keys)).err(), Some(Refusal::Running));
    drop(passed);
    assert_eq!(snapshot(&data)?, before);
    Ok(())
}

#[test]
fn what_can_not_be_read_or_written_is_refused() -> Done {
    // as root, permissions say nothing
    let probe = scratch("probe")?.join("file");
    File::create(&probe)?;
    fs::set_permissions(&probe, Permissions::from_mode(0o0))?;
    let as_root = File::open(&probe).is_ok();
    fs::set_permissions(&probe, Permissions::from_mode(0o600))?;
    if as_root {
        return Ok(());
    }
    for (test, name, mode) in [
        ("no_read_database", "sanguity.db", 0),
        ("no_write_database", "sanguity.db", 0o400),
        ("no_read_lock", "app.lock", 0),
        ("no_write_lock", "app.lock", 0o400),
        ("no_read_note", "restore-under-way.json", 0),
        ("no_read_profiles", "profiles", 0),
        ("no_read_folder", "", 0),
        ("no_write_folder", "", 0o500),
    ] {
        let (data, keys) = recorded(test, "new")?;
        if name == "restore-under-way.json" {
            fs::write(data.join(name), "{}")?;
        }
        fs::set_permissions(data.join(name), Permissions::from_mode(mode))?;
        let before = snapshot(&data)?;
        let expected = Err(Refusal::CannotWrite);
        assert_eq!(
            both(&data, Some(&keys)),
            (expected.clone(), expected),
            "{test}"
        );
        assert_eq!(snapshot(&data)?, before, "{test}");
        fs::set_permissions(data.join(name), Permissions::from_mode(0o700))?;
    }
    for suffix in ["-wal", "-shm"] {
        let (data, keys) = recorded("no_read_side", "new")?;
        killed(&data, MARK)?;
        fs::set_permissions(beside(&data, suffix), Permissions::from_mode(0o0))?;
        assert_eq!(look(&data, Some(&keys)), Err(Refusal::CannotWrite));
        fs::set_permissions(beside(&data, suffix), Permissions::from_mode(0o600))?;
    }
    // a profile's folder that can't be read is taken to hold a file
    let (data, keys) = recorded("no_read_profile", "new")?;
    let unread = data.join("profiles/7");
    fs::create_dir_all(&unread)?;
    fs::set_permissions(&unread, Permissions::from_mode(0o0))?;
    assert_eq!(look(&data, Some(&keys)), Err(Refusal::UnknownFolders(1)));
    fs::set_permissions(&unread, Permissions::from_mode(0o700))?;
    let missing = scratch("no_folder")?.join("nothing");
    assert_eq!(look(&missing, None), Err(Refusal::CannotWrite));
    assert!(!missing.exists());
    Ok(())
}

/// The plan's table of the three ways to open, with the bundled SQLite: a database whose rows wait in its `-wal`, and
/// one with no `-wal`
#[test]
fn the_three_ways_to_open_with_the_bundled_sqlite() -> Done {
    let count = |db: &Connection| -> rusqlite::Result<i64> {
        db.query_row(
            "SELECT COUNT(*) FROM meta WHERE k='made_up_mark'",
            [],
            |row| row.get(0),
        )
    };
    let uri = |data: &Path, query: &str| {
        Connection::open_with_flags(
            format!("file:{}?{query}", data.join("sanguity.db").display()),
            OpenFlags::SQLITE_OPEN_READ_ONLY | OpenFlags::SQLITE_OPEN_URI,
        )
    };
    let alone = |data: &Path| -> rusqlite::Result<Connection> {
        let db = Connection::open(data.join("sanguity.db"))?;
        db.set_db_config(DbConfig::SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE, true)?;
        db.execute_batch("PRAGMA locking_mode=EXCLUSIVE; PRAGMA query_only=ON;")?;
        Ok(db)
    };
    let names =
        |data: &Path| -> Made<BTreeSet<String>> { Ok(snapshot(data)?.into_keys().collect()) };
    for shm in [true, false] {
        let waiting = |test: &str| -> Made<PathBuf> {
            let (data, _) = recorded(test, "new")?;
            killed(&data, MARK)?;
            if !shm {
                fs::remove_file(beside(&data, "-shm"))?;
            }
            Ok(data)
        };
        let data = waiting("ways_ro")?;
        let before = snapshot(&data)?;
        assert_eq!(count(&uri(&data, "mode=ro")?)?, 1);
        assert_ne!(snapshot(&data)?, before, "mode=ro changes or makes -shm");
        let data = waiting("ways_immutable")?;
        let before = snapshot(&data)?;
        assert_eq!(count(&uri(&data, "mode=ro&immutable=1")?)?, 0);
        assert_eq!(snapshot(&data)?, before);
        let data = waiting("ways_alone")?;
        let before = snapshot(&data)?;
        assert_eq!(count(&alone(&data)?)?, 1);
        assert_eq!(snapshot(&data)?, before);
    }
    let (data, _) = recorded("ways_no_wal", "new")?;
    let before = names(&data)?;
    let whole = snapshot(&data)?;
    assert_eq!(count(&uri(&data, "mode=ro&immutable=1")?)?, 0);
    assert_eq!(snapshot(&data)?, whole);
    let db = alone(&data)?;
    count(&db)?;
    assert_ne!(names(&data)?, before, "mode=rw makes -wal");
    Ok(())
}

#[test]
fn the_names_are_the_servers() -> Done {
    let server = manifest().join("../../server");
    let between = |file: &str, from: &str, to: &str| -> Made<String> {
        let text = fs::read_to_string(server.join(file))?;
        let (_, after) = text.split_once(from).ok_or("no start")?;
        let (inside, _) = after.split_once(to).ok_or("no end")?;
        Ok(inside.to_owned())
    };
    let repairs = between("ready.py", "\nREPAIRS = {", "\n}\n")?;
    let names: Vec<&str> = repairs
        .lines()
        .filter_map(|line| {
            line.strip_prefix("    \"")?
                .split_once("\": (")
                .map(|p| p.0)
        })
        .collect();
    assert_eq!(REPAIRS, names);
    let fields = between("atrest.py", "\nFIELDS = (", "\n\n\ndef ")?;
    let code: String = fields
        .lines()
        .map(|line| line.split('#').next().unwrap_or_default())
        .collect();
    let words: Vec<&str> = code.split('"').skip(1).step_by(2).collect();
    let columns: Vec<(&str, &str)> = words
        .as_chunks::<3>()
        .0
        .iter()
        .map(|[table, _, column]| (*table, *column))
        .collect();
    assert_eq!(columns.len(), 70);
    assert_eq!(SEALED_COLUMNS, columns);
    Ok(())
}

/// Signs that mean something in an SQLite URI are part of a folder's name
#[test]
fn a_folder_with_any_name_is_read() -> Done {
    for left in LEFT {
        let (data, keys) = recorded("odd ?immutable=0&x#%41 \u{e9}", "new")?;
        leave(&data, left)?;
        passes(&data, Some(&keys))?;
    }
    Ok(())
}

#[test]
fn a_restores_note_is_the_first_no() -> Done {
    let (data, keys) = recorded("note_first", "new")?;
    fs::write(data.join("restore-under-way.json"), "{}")?;
    let python = Python::app(&data)?;
    assert_eq!(look(&data, Some(&keys)), Err(Refusal::RestoreUnderWay));
    assert_eq!(
        enter(&data, Some(&keys)).err(),
        Some(Refusal::RestoreUnderWay)
    );
    python.end()
}

#[test]
fn a_view_in_metas_place_says_nothing() -> Done {
    refused_sql(
        "meta_view",
        Refusal::NotSettled,
        "ALTER TABLE meta RENAME TO kept; CREATE VIEW meta AS SELECT k, v FROM kept",
    )
}

/// A command of 0.4.2 that takes no lock, in the middle of its work
#[test]
fn a_database_another_program_has_is_busy() -> Done {
    let (data, keys) = recorded("busy", "new")?;
    let mut python = Python::start(
        &data,
        "import sqlite3\n\
         db = sqlite3.connect(sys.argv[1].replace('app.lock', 'sanguity.db'), isolation_level=None)\n\
         db.execute('PRAGMA journal_mode=WAL')\n\
         db.execute('PRAGMA locking_mode=EXCLUSIVE')\n\
         db.execute(\"INSERT INTO meta(k, v) VALUES('made_up_mark', '1')\")\n\
         say('held')\n\
         sys.stdin.readline()",
    )?;
    assert_eq!(python.said()?, "held");
    let before = snapshot(&data)?;
    let expected = Err(Refusal::Busy);
    assert_eq!(both(&data, Some(&keys)), (expected.clone(), expected));
    assert_eq!(snapshot(&data)?, before);
    python.end()
}

/// A second look in this process would close the database's files under an open connection, and so drop SQLite's
/// locks: it is refused, with the lock file or without
#[test]
fn a_folder_this_process_has_is_not_looked_at_again() -> Done {
    let (data, keys) = recorded("own_process", "new")?;
    let link = data.with_file_name("link");
    symlink(&data, &link)?;
    let passed = enter(&data, Some(&keys)).map_err(said)?;
    for removed in [false, true] {
        if removed {
            fs::remove_file(data.join("app.lock"))?;
        }
        for path in [&data, &link] {
            let before = snapshot(&data)?;
            let expected = Err(Refusal::Running);
            assert_eq!(both(path, Some(&keys)), (expected.clone(), expected));
            assert_eq!(take(path).err(), Some(Refusal::Running));
            assert_eq!(snapshot(&data)?, before);
        }
    }
    drop(passed);
    passes(&data, Some(&keys))?;
    Ok(())
}

/// Where there is no `app.lock` yet, the first look is made without it: it changes nothing either, and the file is
/// made only for a folder that passes
#[test]
fn without_an_app_lock_nothing_changes_either() -> Done {
    for left in LEFT {
        let (data, keys) = recorded("no_lock", "new")?;
        fs::remove_file(data.join("app.lock"))?;
        leave(&data, left)?;
        passes(&data, Some(&keys))?;
        let (data, keys) = recorded("no_lock_refused", "new")?;
        fs::remove_file(data.join("app.lock"))?;
        run(&data, "DELETE FROM meta WHERE k='ready_for_0.5.0'")?;
        leave(&data, left)?;
        let before = snapshot(&data)?;
        let expected = Err(Refusal::NotSettled);
        assert_eq!(both(&data, Some(&keys)), (expected.clone(), expected));
        assert_eq!(snapshot(&data)?, before, "{left:?}");
    }
    Ok(())
}

/// `atrest.load_pepper`: a new pepper would lock out whoever has a password or a code hashed with the old one
#[test]
fn hashes_without_their_pepper_are_refused() -> Done {
    let user =
        "INSERT INTO users(username, pw_hash, created) VALUES('made-up', 'pepper1:made up', 0)";
    let code = "INSERT INTO users(username, pw_hash, created) VALUES('made-up', 'made up', 0);
                INSERT INTO recovery_codes(user_id, code_hash) SELECT id, 'h1:made up' FROM users";
    for (test, hashed) in [("no_pepper_password", user), ("no_pepper_code", code)] {
        for gone in [
            "DELETE FROM meta WHERE k='pepper'",
            "UPDATE meta SET v=NULL WHERE k='pepper'",
        ] {
            let (data, keys) = recorded(test, "new")?;
            run(&data, hashed)?;
            passes(&data, Some(&keys))?;
            run(&data, gone)?;
            for keys in [Some(&keys), None] {
                let before = snapshot(&data)?;
                let expected = Err(Refusal::NoPepper);
                assert_eq!(both(&data, keys), (expected.clone(), expected), "{test}");
                assert_eq!(snapshot(&data)?, before);
            }
        }
    }
    // hashes made without one need none
    let (data, keys) = recorded("no_pepper_unhashed", "new")?;
    run(&data, &code.replace("h1:", "h0:"))?;
    run(&data, "DELETE FROM meta WHERE k='pepper'")?;
    passes(&data, Some(&keys))?;
    Ok(())
}

/// A pepper that is not sealed text says nothing of the key: what else is sealed does
#[test]
fn an_unsealed_pepper_does_not_hide_another_key() -> Done {
    let other = Keyring::handed_over(vec![DataKey::new()?])?;
    for (test, pepper) in [
        ("pepper_null", "NULL"),
        ("pepper_blob", "x'656e633a313a'"),
        ("pepper_number", "5"),
        ("pepper_plain", "'bWFkZSB1cA=='"),
    ] {
        let (data, keys) = recorded(test, "old-0.4.0")?;
        run(&data, NO_HASHES)?;
        run(
            &data,
            &format!("UPDATE meta SET v={pepper} WHERE k='pepper'"),
        )?;
        passes(&data, Some(&keys))?;
        let before = snapshot(&data)?;
        let expected = Err(Refusal::OtherKey);
        assert_eq!(
            both(&data, Some(&other)),
            (expected.clone(), expected),
            "{test}"
        );
        assert_eq!(look(&data, None), Err(Refusal::NoKey), "{test}");
        assert_eq!(snapshot(&data)?, before);
    }
    Ok(())
}

/// What the key is asked of is read only up to a length no pepper or path comes near
#[test]
fn an_overlong_sealed_value_is_not_read() -> Done {
    let (data, keys) = recorded("long_pepper", "new")?;
    run(
        &data,
        "UPDATE meta SET v='enc:1:' || hex(zeroblob(40000)) WHERE k='pepper'",
    )?;
    assert_eq!(look(&data, Some(&keys)), Err(Refusal::OtherKey));
    assert_eq!(look(&data, None), Err(Refusal::NoKey));
    run(
        &data,
        "UPDATE meta SET v=hex(zeroblob(40000)) WHERE k='pepper'",
    )?;
    assert_eq!(look(&data, Some(&keys)), Err(Refusal::OtherKey));
    // one that would open
    let (data, keys) = recorded("long_value", "new")?;
    let sealed = seal_field(keys.current(), &"x".repeat(100_000))?;
    run(&data, "DELETE FROM meta WHERE k='pepper'")?;
    run(
        &data,
        &format!(
            "INSERT INTO outside_contacts(purpose, host, first, last, count) VALUES('x', '{sealed}', 0, 0, 1)"
        ),
    )?;
    assert_eq!(look(&data, Some(&keys)), Err(Refusal::OtherKey));
    assert_eq!(look(&data, None), Err(Refusal::NoKey));
    // nothing says whether one that long is sealed: it is not read, and counts as one that does not open
    let (data, keys) = recorded("long_plain", "new")?;
    run(&data, "DELETE FROM meta WHERE k='pepper'")?;
    run(
        &data,
        "INSERT INTO outside_contacts(purpose, host, first, last, count) VALUES('x', hex(zeroblob(40000)), 0, 0, 1)",
    )?;
    assert_eq!(look(&data, Some(&keys)), Err(Refusal::OtherKey));
    assert_eq!(look(&data, None), Err(Refusal::NoKey));
    Ok(())
}

/// Stricter than 0.4.2: rows waiting beside a database that is gone would be deleted, or played into a new one
#[test]
fn what_a_lost_database_left_is_refused() -> Done {
    for suffix in ["-wal", "-journal"] {
        for kind in ["bytes", "folder", "link", "dangling"] {
            let data = scratch("leftover")?;
            let path = beside(&data, suffix);
            match kind {
                "bytes" => fs::write(&path, b"made up")?,
                "folder" => fs::create_dir(&path)?,
                "link" => {
                    File::create(data.join("elsewhere"))?;
                    symlink("elsewhere", &path)?;
                }
                _ => symlink("nothing", &path)?,
            }
            let before = snapshot(&data)?;
            let expected = Err(Refusal::Leftover);
            assert_eq!(
                both(&data, None),
                (expected.clone(), expected),
                "{suffix} {kind}"
            );
            assert_eq!(snapshot(&data)?, before);
        }
    }
    // empty ones hold nothing, and a -shm is only an index
    let data = scratch("leftover_nothing")?;
    File::create(beside(&data, "-wal"))?;
    File::create(beside(&data, "-journal"))?;
    fs::write(beside(&data, "-shm"), b"made up")?;
    assert_eq!(passes(&data, None)?, Look::New);
    Ok(())
}

/// A `-wal` that SQLite passes over, or passes over the end of, is left as it is
#[test]
fn an_odd_wal_is_read_as_sqlite_reads_it_and_kept() -> Done {
    for shm in [true, false] {
        for (test, junk) in [("junk_wal", 100), ("long_junk_wal", 40_000)] {
            let (data, keys) = recorded(test, "new")?;
            fs::write(beside(&data, "-wal"), vec![7; junk])?;
            if shm {
                fs::write(beside(&data, "-shm"), [7; 100])?;
            }
            settled(passes(&data, Some(&keys))?)?;
        }
        // the last commit removes the row: whole, it is seen; cut in its last frame, it never was
        for cut in [false, true] {
            let (data, keys) = recorded("cut_wal", "new")?;
            killed(
                &data,
                &format!("{MARK}; DELETE FROM meta WHERE k='ready_for_0.5.0'"),
            )?;
            if !shm {
                fs::remove_file(beside(&data, "-shm"))?;
            }
            if cut {
                let wal = fs::read(beside(&data, "-wal"))?;
                let kept = wal.len().checked_sub(100).ok_or("a short -wal")?;
                fs::write(beside(&data, "-wal"), wal.get(..kept).ok_or("cut")?)?;
                settled(passes(&data, Some(&keys))?)?;
            } else {
                let before = snapshot(&data)?;
                let expected = Err(Refusal::NotSettled);
                assert_eq!(both(&data, Some(&keys)), (expected.clone(), expected));
                assert_eq!(snapshot(&data)?, before);
            }
        }
    }
    Ok(())
}

/// A number written as the app never writes one is nobody's, whatever the count has given out: the gate says so before
/// the sweep would, with nothing written
#[test]
fn a_folder_numbered_as_the_app_never_writes_one_is_refused() -> Done {
    for name in ["007", ".deleting-007", "0"] {
        for file in [true, false] {
            let (data, keys) = recorded("odd_number", "new")?;
            run(
                &data,
                "UPDATE sqlite_sequence SET seq=7 WHERE name='profiles'",
            )?;
            let at = data.join("profiles").join(name).join("uploads");
            fs::create_dir_all(&at)?;
            if file {
                fs::write(at.join("made-up.txt"), b"nobody's")?;
                let before = snapshot(&data)?;
                let expected = Err(Refusal::UnknownFolders(1));
                assert_eq!(
                    both(&data, Some(&keys)),
                    (expected.clone(), expected),
                    "{name}"
                );
                assert_eq!(snapshot(&data)?, before, "{name}");
            } else {
                passes(&data, Some(&keys))?;
            }
        }
    }
    Ok(())
}

/// A note of a restore of which all is back: the folder it moved today's data to is gone, and the database is there
const ALL_BACK: &str = r#"{"backup": "made-up", "aside": "before-restore-20261115-120000", "existed": ["sanguity.db"], "moved": ["sanguity.db"], "watch": null}"#;

#[test]
fn a_restore_that_is_all_back_passes_and_a_start_tidies_it() -> Done {
    let (data, keys) = recorded("all_back", "full")?;
    let note = data.join("restore-under-way.json");
    fs::write(&note, ALL_BACK)?;
    let before = snapshot(&data)?;
    assert!(matches!(look(&data, Some(&keys)), Ok(Look::Settled(_))));
    assert_eq!(snapshot(&data)?, before);
    let passed = enter(&data, Some(&keys)).map_err(said)?;
    assert!(passed.restore_done());
    let _done = tidy(&passed, None)?;
    assert!(!note.exists());
    Store::open(passed, keys, Options::server(0, Version::FIRST))?;
    Ok(())
}

#[test]
fn a_start_in_its_order_leaves_a_refused_folder_as_it_was() -> Done {
    let (data, keys) = recorded("start_order", "full")?;
    // never settled, with no lock file yet, and with what a restore stopped before its note left
    run(&data, "DELETE FROM meta WHERE k = 'ready_for_0.5.0'")?;
    if data.join("app.lock").exists() {
        fs::remove_file(data.join("app.lock"))?;
    }
    let left = data.join("watch-restored-20261115-120000");
    fs::create_dir(&left)?;
    fs::write(left.join("watch.db"), "made up")?;
    let before = snapshot(&data)?;
    // the gate first: tidying and opening take what it gives
    let again = recorded("start_order_keys", "full")?.1;
    let started = || -> Done {
        let passed = enter(&data, Some(&keys)).map_err(said)?;
        let _done = tidy(&passed, None)?;
        Store::open(passed, again, Options::server(0, Version::FIRST))?;
        Ok(())
    };
    let refused = started().err().ok_or("started")?;
    assert_eq!(refused.to_string(), said(Refusal::NotSettled).to_string());
    assert_eq!(snapshot(&data)?, before);
    Ok(())
}
