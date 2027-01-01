//! The schema and a new database, held to what 0.4.2 makes (tests/data/recorded), and what a database lacks or has
//! besides

use std::error::Error;
use std::fs::{self, File};
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};

use flate2::read::GzDecoder;
use rusqlite::{Connection, OpenFlags};
use sha2::{Digest, Sha256};
use tar::Archive;

use super::{Foreign, Strictness, VERSION, Version, create, foreign, layout, missing};
use crate::error::{Missing, StoreError};

type Done = Result<(), Box<dyn Error>>;

/// The instant the recordings were made at
const AT: i64 = 1_794_744_000;

/// The recorded folders that hold a database 0.4.2 has finished starting on
const RECORDED: &[&str] = &[
    "new",
    "full",
    "old-0.2.0",
    "old-0.2.1",
    "old-0.3.0",
    "old-0.3.7",
    "old-0.4.0",
];

/// A copy of the database of a recorded folder, in a folder of `test`'s own
fn recorded(test: &str, case: &str) -> Result<PathBuf, Box<dyn Error>> {
    let archive = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("tests/data/recorded")
        .join(case)
        .join("folder.tar.gz");
    let into = scratch(test)?.join(format!("{case}.db"));
    let mut archive = Archive::new(GzDecoder::new(File::open(archive)?));
    for entry in archive.entries()? {
        let mut entry = entry?;
        if entry.path()?.as_ref() == Path::new("data/sanguity.db") {
            entry.unpack(&into)?;
            return Ok(into);
        }
    }
    Err(format!("{case} has no database").into())
}

fn scratch(test: &str) -> Result<PathBuf, Box<dyn Error>> {
    let folder = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../target/tmp/unit-schema")
        .join(test);
    if folder.exists() {
        fs::remove_dir_all(&folder)?;
    }
    fs::create_dir_all(&folder)?;
    Ok(folder)
}

fn made() -> Result<Connection, Box<dyn Error>> {
    let db = Connection::open_in_memory()?;
    create(&db, AT, &Version::FIRST)?;
    Ok(db)
}

/// Each row of `sql`, its columns as text
fn rows(db: &Connection, sql: &str) -> Result<Vec<String>, rusqlite::Error> {
    let mut statement = db.prepare(sql)?;
    let columns = statement.column_count();
    let found = statement.query_map([], |row| {
        let mut said = String::new();
        for column in 0..columns {
            let value: rusqlite::types::Value = row.get(column)?;
            said.push_str(&format!("{value:?}|"));
        }
        Ok(said)
    })?;
    found.collect()
}

fn number(db: &Connection, sql: &str) -> Result<i64, rusqlite::Error> {
    db.query_row(sql, [], |row| row.get(0))
}

const OBJECTS: &str = "SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name";
const COLUMNS: &str = "SELECT m.name, x.cid, x.name, x.type, x.\"notnull\", x.dflt_value, x.pk, x.hidden \
     FROM sqlite_master m, pragma_table_xinfo(m.name) x WHERE m.type = 'table' ORDER BY m.name, x.cid";

#[test]
fn same_objects_as_0_4_2() -> Done {
    let ours = made()?;
    let theirs = Connection::open(recorded("same_objects", "new")?)?;
    assert_eq!(rows(&ours, OBJECTS)?, rows(&theirs, OBJECTS)?);
    assert_eq!(rows(&ours, COLUMNS)?, rows(&theirs, COLUMNS)?);
    let count = |what: &str| {
        number(
            &ours,
            &format!("SELECT COUNT(*) FROM sqlite_master WHERE {what}"),
        )
    };
    assert_eq!(count("type = 'table' AND name <> 'sqlite_sequence'")?, 68);
    assert_eq!(count("type = 'index' AND sql IS NOT NULL")?, 73);
    assert_eq!(count("type = 'trigger'")?, 2);
    assert_eq!(number(&ours, "PRAGMA user_version")?, VERSION);
    assert_eq!(number(&theirs, "PRAGMA user_version")?, VERSION);
    Ok(())
}

/// A string as Python's `json.dumps` writes it, for the ASCII the schema is in
fn quoted(text: &[u8]) -> String {
    let mut said = String::from('"');
    for &byte in text {
        if byte == b'"' || byte == b'\\' {
            said.push('\\');
        }
        said.push(char::from(byte));
    }
    said.push('"');
    said
}

#[test]
fn the_layout_fixture_agrees() -> Done {
    let db = made()?;
    let mut statement =
        db.prepare("SELECT type, name, ifnull(sql, '') FROM sqlite_master ORDER BY 1, 2")?;
    let objects = statement
        .query_map([], |row| {
            Ok((
                row.get::<_, String>(0)?,
                row.get::<_, String>(1)?,
                row.get::<_, String>(2)?,
            ))
        })?
        .collect::<Result<Vec<_>, _>>()?;
    let said: Vec<String> = objects
        .iter()
        .map(|(kind, name, sql)| {
            let words = layout(sql.as_bytes());
            assert!(words.is_ascii(), "{name}");
            format!(
                "[{}, {}, {}]",
                quoted(kind.as_bytes()),
                quoted(name.as_bytes()),
                quoted(&words)
            )
        })
        .collect();
    let hash = Sha256::digest(format!("[{}]", said.join(", ")));
    let short: String = hash.iter().take(6).map(|b| format!("{b:02x}")).collect();
    let fixture = fs::read_to_string(
        Path::new(env!("CARGO_MANIFEST_DIR")).join("../../tests/fixtures/schema-layout.json"),
    )?;
    let steps: Vec<&str> = fixture.split('"').skip(1).step_by(2).collect();
    assert_eq!(steps.len(), usize::try_from(VERSION)?);
    assert_eq!(steps.last(), Some(&short.as_str()));
    Ok(())
}

/// The cases of tests/test_phone_restore.py, `test_what_counts_of_a_statement`
#[test]
fn layout_reads_a_statement_as_0_4_2() {
    let one = "CREATE TABLE \"a\"(b TEXT, -- it's (one\n c TEXT DEFAULT 'x -- y' /* or ' two */)";
    let words = |sql: &str| layout(sql.as_bytes());
    assert_eq!(
        words(one),
        words("create  table a ( b text,c TEXT default 'x -- y')")
    );
    assert_eq!(
        words(one),
        b"create table a ( b text , c text default 'x -- y' )"
    );
    for other in [
        "CREATE TABLE a(b TEXT, c TEXT DEFAULT 'x')",
        "CREATE TABLE a(b TEXT, c TEXT DEFAULT 'X -- y')",
        "CREATE TABLE a(b TEXT, c TEXT \"DEFAULT\" 'x -- y')",
        "CREATE TABLE a(b TEXT, c TEXT DEFAULT 'x --  y')",
        "CREATE TABLE a(bTEXT, c TEXT DEFAULT 'x -- y')",
        "CREATE TABLE a(b\u{a0}TEXT, c TEXT DEFAULT 'x -- y')",
        "CREATE TABLE a(b\u{b}TEXT, c TEXT DEFAULT 'x -- y')",
        "CREATE TABLE a(\"b TEXT\", c TEXT DEFAULT 'x -- y')",
    ] {
        assert_ne!(words(one), words(other), "{other}");
    }
    // the quotes SQLite puts round a name as it renames, and no others
    assert_eq!(
        words("CREATE INDEX \"i\" ON \"t\"(\"c\") -- the end"),
        b"create index i on t ( \"c\" )"
    );
    assert_eq!(words("REFERENCES \"users\""), b"references users");
    assert_eq!(words("\u{c9}T\u{c9} [A b] `C d` 'it''S'"), {
        "\u{c9}T\u{c9} [A b] `C d` 'it''S'".as_bytes()
    });
    assert_eq!(words("A$B _C"), b"a$b _c");
    // a form feed and a return are spaces, as a tab and a line's end are
    assert_eq!(words("a\u{c}b\rc\td\ne"), b"a b c d e");
    // no quotes come off a name that isn't letters, digits and `_`
    assert_eq!(words("TABLE \"a$b\""), b"table \"a$b\"");
    assert_eq!(words("TABLE \"a_1\""), b"table a_1");
    assert_eq!(words("TABLE \"\u{e9}\""), "table \"\u{e9}\"".as_bytes());
    // what is never closed is a sign of its own, and a comment runs to the end
    assert_eq!(words("A 'B"), b"a ' b");
    assert_eq!(words("A 'B''C"), b"a 'B' ' c");
    assert_eq!(words("A [B"), b"a [ b");
    assert_eq!(words("A /* B"), b"a");
}

const META: &str = "SELECT k, v FROM meta WHERE k NOT IN ('pepper', 'setup_code') ORDER BY k";

#[test]
fn a_new_install_has_the_meta_of_0_4_2() -> Done {
    let ours = made()?;
    let theirs = Connection::open(recorded("meta", "new")?)?;
    // the pepper is made with the keys (reseal.rs), the setup code by the server
    assert_eq!(rows(&ours, META)?, rows(&theirs, META)?);
    assert_eq!(number(&ours, "SELECT COUNT(*) FROM meta")?, 10);
    let sequences = "SELECT name, seq FROM sqlite_sequence ORDER BY name";
    assert_eq!(rows(&ours, sequences)?, rows(&theirs, sequences)?);
    for table in rows(
        &ours,
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT IN ('meta', 'sqlite_sequence')",
    )? {
        let name = table.split('"').nth(1).unwrap_or_default();
        assert_eq!(
            number(&ours, &format!("SELECT COUNT(*) FROM \"{name}\""))?,
            0,
            "{table}"
        );
    }
    Ok(())
}

#[test]
fn a_new_install_says_when_and_who_made_it() -> Done {
    for (by, said) in [
        (Version::new(0, 5, 0), "0.5.0"),
        (Version::new(1, 0, 12), "1.0.12"),
        // 0.4.2 reads an older number as not settled: a checkout has none, and says the first, as 0.4.2 does
        (Version::new(0, 0, 0), "0.4.2"),
        (Version::new(0, 4, 1), "0.4.2"),
    ] {
        let db = Connection::open_in_memory()?;
        create(&db, 1_800_000_000, &by)?;
        let value = |key: &str| {
            db.query_row("SELECT v FROM meta WHERE k = ?1", [key], |row| {
                row.get::<_, String>(0)
            })
        };
        assert_eq!(
            value("ready_for_0.5.0")?,
            format!(
                "{{\"schema\": 78, \"owed\": [], \"left\": {{}}, \"background\": {{\"documents\": 0}}, \"by\": \"{said}\"}}"
            )
        );
        assert_eq!(value("milestones_migrated")?, "1800000000");
        assert!(value("settings.taken_from_environment")?.starts_with("{\"at\": 1800000000, "));
    }
    Ok(())
}

#[test]
fn a_stop_part_way_leaves_no_half_schema() -> Done {
    for pages in [2, 20, 60, 100] {
        let db = Connection::open_in_memory()?;
        db.execute_batch(&format!("PRAGMA max_page_count = {pages}"))?;
        assert_eq!(create(&db, AT, &Version::FIRST), Err(StoreError::Full));
        assert_eq!(number(&db, "SELECT COUNT(*) FROM sqlite_master")?, 0);
        assert_eq!(number(&db, "PRAGMA user_version")?, 0);
        assert!(db.is_autocommit());
        db.execute_batch("PRAGMA max_page_count = 10000")?;
        create(&db, AT, &Version::FIRST)?;
        assert_eq!(number(&db, "PRAGMA user_version")?, VERSION);
    }
    Ok(())
}

#[test]
fn only_an_empty_database_is_made_into_a_new_one() -> Done {
    for held in [
        "CREATE TABLE x(y)",
        "CREATE VIEW x AS SELECT 1",
        "PRAGMA user_version = 77",
        "PRAGMA user_version = 78",
    ] {
        let db = Connection::open_in_memory()?;
        db.execute_batch(held)?;
        let before = (rows(&db, OBJECTS)?, number(&db, "PRAGMA user_version")?);
        assert!(create(&db, AT, &Version::FIRST).is_err(), "{held}");
        assert_eq!(
            (rows(&db, OBJECTS)?, number(&db, "PRAGMA user_version")?),
            before
        );
        assert!(db.is_autocommit());
    }
    Ok(())
}

fn lacks(table: &'static str, column: Option<&'static str>) -> Option<Missing> {
    Some(Missing { table, column })
}

#[test]
fn the_first_table_or_column_lacking_is_named() -> Done {
    assert_eq!(missing(&made()?)?, None);
    for (change, said) in [
        ("DROP TABLE unit_choices", lacks("unit_choices", None)),
        (
            "ALTER TABLE jobs DROP COLUMN units",
            lacks("jobs", Some("units")),
        ),
        // `imports` is made before `jobs`
        (
            "ALTER TABLE jobs DROP COLUMN units; ALTER TABLE imports DROP COLUMN note",
            lacks("imports", Some("note")),
        ),
        (
            "DROP TABLE latest_seen; CREATE VIEW latest_seen AS SELECT 1",
            lacks("latest_seen", None),
        ),
        // names are not told apart by their case
        ("ALTER TABLE jobs RENAME COLUMN units TO UNITS", None),
        (
            "CREATE TABLE more(a); ALTER TABLE jobs ADD COLUMN more",
            None,
        ),
        ("DROP INDEX activity_seen", None),
        (
            "ALTER TABLE unit_choices RENAME TO x; ALTER TABLE x RENAME TO UNIT_CHOICES",
            None,
        ),
    ] {
        let db = made()?;
        db.execute_batch("PRAGMA foreign_keys = OFF")?;
        db.execute_batch(change)?;
        assert_eq!(missing(&db)?, said, "{change}");
    }
    let empty = Connection::open_in_memory()?;
    assert!(matches!(
        missing(&empty)?,
        Some(Missing { column: None, .. })
    ));
    Ok(())
}

#[test]
fn what_0_4_2_made_or_brought_up_to_date_is_whole_and_our_own() -> Done {
    for case in RECORDED {
        let db = Connection::open(recorded("whole", case)?)?;
        assert_eq!(missing(&db)?, None, "{case}");
        assert_eq!(foreign(&db, Strictness::Server)?, None, "{case}");
        assert_eq!(foreign(&db, Strictness::Phone)?, None, "{case}");
    }
    Ok(())
}

#[test]
fn neither_question_writes() -> Done {
    let path = recorded("no_write", "full")?;
    let before = fs::read(&path)?;
    let db = Connection::open_with_flags(&path, OpenFlags::SQLITE_OPEN_READ_ONLY)?;
    assert_eq!(missing(&db)?, None);
    assert_eq!(foreign(&db, Strictness::Phone)?, None);
    drop(db);
    assert_eq!(fs::read(&path)?, before);
    let db = made()?;
    db.execute_batch("PRAGMA query_only = ON")?;
    assert_eq!(missing(&db)?, None);
    assert_eq!(foreign(&db, Strictness::Phone)?, None);
    Ok(())
}

fn found(added: u64, changed: &[&'static str], lacking: &[&'static str]) -> Option<Foreign> {
    Some(Foreign {
        added,
        changed: changed.to_vec(),
        lacking: lacking.to_vec(),
    })
}

/// Rewrites what `sqlite_master` says `name` was made by, as a file changed by hand would
fn rewrite(db: &Connection, name: &str, old: &str, new: &str) -> Done {
    db.execute_batch("PRAGMA writable_schema = ON")?;
    let changed = db.execute(
        "UPDATE sqlite_master SET sql = replace(sql, ?2, ?3) WHERE name = ?1 AND instr(sql, ?2)",
        [name, old, new],
    )?;
    assert_eq!(changed, 1, "{name}: {old}");
    Ok(())
}

#[test]
fn foreign_finds_what_a_new_database_has_not() -> Done {
    for (change, said) in [
        (
            "CREATE TRIGGER secret_name AFTER INSERT ON meta BEGIN DELETE FROM users; END",
            found(1, &[], &[]),
        ),
        ("CREATE VIEW secret_name AS SELECT 1", found(1, &[], &[])),
        (
            "CREATE TABLE secret_name(a); CREATE INDEX secret_too ON secret_name(a)",
            found(2, &[], &[]),
        ),
        // one of our names for another kind of thing
        (
            "DROP INDEX activity_seen; CREATE VIEW activity_seen AS SELECT 1",
            found(1, &[], &[]),
        ),
        (
            "ALTER TABLE users ADD COLUMN secret_name TEXT DEFAULT 'x'",
            found(0, &["users"], &[]),
        ),
        (
            "ALTER TABLE users ADD COLUMN secret_name",
            found(0, &["users"], &[]),
        ),
        (
            "DROP INDEX activity_seen; CREATE UNIQUE INDEX activity_seen ON activity(session_id)",
            found(0, &["activity_seen"], &[]),
        ),
        (
            "DROP TRIGGER profiles_uid_made; CREATE TRIGGER profiles_uid_made AFTER INSERT ON profiles \
             BEGIN DELETE FROM users; END",
            found(0, &["profiles_uid_made"], &[]),
        ),
    ] {
        for how in [Strictness::Server, Strictness::Phone] {
            let db = made()?;
            db.execute_batch(change)?;
            let got = foreign(&db, how)?;
            assert!(!format!("{got:?}").contains("secret"));
            match (how, &got) {
                // the view that took the index's name leaves the index lacking
                (Strictness::Phone, Some(more)) if !more.lacking.is_empty() => {
                    assert_eq!(more.lacking, ["activity_seen"], "{change}");
                    assert_eq!(Some(more.added), said.as_ref().map(|f| f.added));
                }
                _ => assert_eq!(got, said, "{change}"),
            }
        }
    }
    Ok(())
}

#[test]
fn foreign_finds_a_changed_check() -> Done {
    for how in [Strictness::Server, Strictness::Phone] {
        let db = made()?;
        rewrite(
            &db,
            "backup_runs",
            "('backup', 'check')",
            "('backup', 'check', 'more')",
        )?;
        assert_eq!(foreign(&db, how)?, found(0, &["backup_runs"], &[]));
    }
    Ok(())
}

#[test]
fn foreign_passes_other_words_for_the_same_and_statistics() -> Done {
    let db = made()?;
    rewrite(&db, "meta", "CREATE TABLE", "CREATE  /* a note */ TABLE")?;
    db.execute_batch("ANALYZE; REINDEX; PRAGMA optimize")?;
    assert!(
        number(
            &db,
            "SELECT COUNT(*) FROM sqlite_master WHERE name = 'sqlite_stat1'"
        )? == 1
    );
    assert_eq!(foreign(&db, Strictness::Server)?, None);
    assert_eq!(foreign(&db, Strictness::Phone)?, None);
    Ok(())
}

/// How long reading `run` takes, `times` over: the best of three, as the machine may be busy
fn reading(run: &[u8], times: usize) -> Duration {
    (0..3)
        .map(|_| {
            let from = Instant::now();
            for _ in 0..times {
                std::hint::black_box(layout(std::hint::black_box(run)));
            }
            from.elapsed()
        })
        .min()
        .unwrap_or_default()
}

/// The same number of characters, in runs of 1 KiB and in one of 64 KiB: a reading that looks to the end from each
/// mark takes some 64 times as long for the one
#[test]
fn a_long_run_of_an_opening_mark_takes_no_longer_a_character() {
    for mark in [&b"["[..], b"'", b"\"", b"`", b"/*", b"'a'", b"[a"] {
        let run = |length: usize| mark.repeat(length / mark.len());
        let short = reading(&run(1 << 10), 64);
        let long = reading(&run(1 << 16), 1);
        assert!(long < short * 8, "{mark:?}: {long:?} against {short:?}");
    }
}

/// Rows written into `sqlite_master` by hand, which SQLite's own statements would refuse to make
#[test]
fn a_row_made_by_hand_is_judged_by_what_it_says() -> Done {
    let row = |kind: &str, name: &str| {
        format!(
            "INSERT INTO sqlite_master(type, name, tbl_name, rootpage, sql) \
             VALUES('{kind}', '{name}', 'meta', 0, 'CREATE secret')"
        )
    };
    for (rows_made, said) in [
        // only a table of a statistics table's name is one
        (vec![row("trigger", "sqlite_stat1")], found(1, &[], &[])),
        // a name of ours is named once, however often it is there
        (
            vec![row("table", "meta"), row("table", "meta")],
            found(0, &["meta"], &[]),
        ),
        // and no other name SQLite keeps to itself is one
        (vec![row("table", "sqlite_other")], found(1, &[], &[])),
        (vec![row("table", "sqlite_stat2")], found(1, &[], &[])),
        // our name said to be of another kind
        (vec![row("view", "meta")], found(1, &[], &[])),
    ] {
        let db = made()?;
        db.execute_batch("PRAGMA writable_schema = ON")?;
        for insert in &rows_made {
            db.execute_batch(insert)?;
        }
        assert_eq!(foreign(&db, Strictness::Server)?, said, "{rows_made:?}");
    }
    Ok(())
}

#[test]
fn a_statement_taken_away_or_given_is_a_change() -> Done {
    for (name, sql) in [
        ("meta", "NULL"),
        ("activity_seen", "NULL"),
        // an index SQLite makes itself has none
        ("sqlite_autoindex_meta_1", "'CREATE secret'"),
    ] {
        for how in [Strictness::Server, Strictness::Phone] {
            let db = made()?;
            db.execute_batch("PRAGMA writable_schema = ON")?;
            let update = format!("UPDATE sqlite_master SET sql = {sql} WHERE name = ?1");
            assert_eq!(db.execute(&update, [name])?, 1);
            assert_eq!(foreign(&db, how)?, found(0, &[name], &[]), "{name}");
        }
    }
    Ok(())
}

#[test]
fn a_statement_too_long_to_read_is_not_ours() -> Done {
    let db = made()?;
    let long = format!("CREATE /*{}*/ TABLE", " ".repeat(1 << 16));
    rewrite(&db, "meta", "CREATE TABLE", &long)?;
    assert_eq!(foreign(&db, Strictness::Server)?, found(0, &["meta"], &[]));
    Ok(())
}

/// `length` stops at a NUL, so what counts is the bytes. Read, this one would be ours: all of it past `CREATE` is
/// a comment
#[test]
fn a_nul_hides_none_of_a_statements_length() -> Done {
    let db = made()?;
    let long = format!("CREATE /*\0{}*/ TABLE", " ".repeat(1 << 16));
    rewrite(&db, "meta", "CREATE TABLE", &long)?;
    let counted = "SELECT length(sql) < 100 FROM sqlite_master WHERE name = 'meta'";
    assert_eq!(number(&db, counted)?, 1);
    assert_eq!(foreign(&db, Strictness::Server)?, found(0, &["meta"], &[]));
    Ok(())
}

#[test]
fn a_phone_told_of_what_is_lacking_is_told_of_the_rest_too() -> Done {
    let db = made()?;
    db.execute_batch("DROP INDEX activity_seen; CREATE VIEW secret_name AS SELECT 1")?;
    rewrite(
        &db,
        "backup_runs",
        "('backup', 'check')",
        "('backup', 'check', 'more')",
    )?;
    assert_eq!(
        foreign(&db, Strictness::Phone)?,
        found(1, &["backup_runs"], &["activity_seen"])
    );
    Ok(())
}

/// In a file, whose header counts the transactions that changed it: the tables, the marks and the version are one
#[test]
fn a_new_database_is_written_in_one_transaction() -> Done {
    let path = scratch("one_transaction")?.join("new.db");
    if path.exists() {
        fs::remove_file(&path)?;
    }
    let db = Connection::open(&path)?;
    create(&db, AT, &Version::FIRST)?;
    drop(db);
    let header = fs::read(&path)?;
    assert_eq!(header.get(24..28), Some(&[0, 0, 0, 1][..]));
    Ok(())
}

#[test]
fn a_phone_also_asks_that_nothing_is_lacking() -> Done {
    for (change, name) in [
        ("DROP INDEX activity_seen", "activity_seen"),
        (
            "DROP TRIGGER visit_prep_items_unshared",
            "visit_prep_items_unshared",
        ),
        ("DROP TABLE unit_choices", "unit_choices"),
    ] {
        let db = made()?;
        db.execute_batch(change)?;
        assert_eq!(foreign(&db, Strictness::Server)?, None, "{change}");
        let lacking = foreign(&db, Strictness::Phone)?.map(|f| f.lacking);
        assert_eq!(
            lacking.and_then(|names| names.into_iter().find(|n| *n == name)),
            Some(name),
            "{change}"
        );
    }
    Ok(())
}

#[test]
fn a_version_is_three_numbers() {
    let read = Version::parse;
    for (text, version) in [
        ("0.4.2", Version::FIRST),
        ("0.4.10", Version::new(0, 4, 10)),
        ("00.04.02", Version::FIRST),
        ("999999999.0.1", Version::new(999_999_999, 0, 1)),
    ] {
        assert_eq!(read(text), Some(version), "{text}");
    }
    for text in [
        "",
        "0.4",
        "0.4.2.1",
        "0.4.2-rc1",
        "0.4.2\n",
        " 0.4.2",
        "0..2",
        "+0.4.2",
        "0.-4.2",
        "\u{660}.4.2",
        "1234567890.4.2",
        "0.0000000004.2",
    ] {
        assert_eq!(read(text), None, "{text:?}");
    }
    assert!(Version::new(0, 4, 1) < Version::FIRST);
    assert!(Version::new(0, 4, 10) > Version::FIRST);
    assert!(Version::new(0, 5, 0) > Version::new(0, 4, 10));
    assert_eq!(Version::new(0, 4, 10).to_string(), "0.4.10");
}

#[test]
fn every_column_named_as_a_number_of_a_row_is_declared_listed_or_excused() -> Done {
    // no row's number that is counted, or one that a restore takes care of
    const EXCUSED: [(&str, &str); 5] = [
        // the count of sessions is raised to the highest one the log names (`raise_sessions`)
        ("activity", "session_id"),
        // texts, made by chance or by others
        ("offsite_copies", "key_id"),
        ("passkeys", "credential_id"),
        ("passkeys", "rp_id"),
        ("smart_clients", "client_id"),
    ];
    let db = Connection::open_in_memory()?;
    db.execute_batch(super::SCHEMA)?;
    let mut columns = db.prepare(
        "SELECT t.name, c.name, EXISTS(SELECT 1 FROM pragma_foreign_key_list(t.name) AS f \
         WHERE f.\"from\" = c.name) FROM sqlite_master AS t, pragma_table_xinfo(t.name) AS c \
         WHERE t.type = 'table' AND c.name LIKE '%\\_id' ESCAPE '\\'",
    )?;
    let columns = columns.query_map([], |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?)))?;
    let columns: Vec<(String, String, bool)> = columns.collect::<Result<_, _>>()?;
    let mut left: Vec<(&str, &str)> = columns
        .iter()
        .filter(|(_, _, declared)| !declared)
        .map(|(table, column, _)| (table.as_str(), column.as_str()))
        .collect();
    left.sort_unstable();
    let mut wanted = super::UNDECLARED
        .map(|(table, column, _)| (table, column))
        .to_vec();
    wanted.extend(EXCUSED);
    wanted.sort_unstable();
    assert_eq!(left, wanted);
    Ok(())
}
