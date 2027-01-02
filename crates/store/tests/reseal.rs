//! The pepper at the start and sealing again under a new key, held to `atrest.load_pepper` and `atrest.seal_everything`,
//! on the recorded `full` folder. Every key and value here is made up

mod again;
mod common;

use std::collections::{BTreeMap, BTreeSet};
use std::fs::{self, File, FileTimes, Permissions};
use std::os::unix::fs::{MetadataExt, PermissionsExt, symlink};
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::path::{Path, PathBuf};
use std::time::{Duration, SystemTime};

use again::own_binary;
use common::{Done, Made, scratch};
use flate2::read::GzDecoder;
use rusqlite::Connection;
use rusqlite::types::Value;
use store::error::{Refusal, StoreError};
use store::gate::{SEALED_COLUMNS, enter};
use store::open::{Options, Store};
use store::reseal::{Resealed, pepper, reseal};
use store::rows::sealed_columns;
use store::schema::Version;
use tar::Archive;
use vault::base::encode;
use vault::key::{DataKey, Keyring};
use vault::seal::{open_field, seal, seal_field};
use vault::stream::{read_file, write_file, write_stream};

const AT: i64 = 1_794_744_000;

/// The recorded folder's key is the bytes 0 to 31
const OLD: [u8; 32] = [
    0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25,
    26, 27, 28, 29, 30, 31,
];
const NEW: [u8; 32] = [0x4e; 32];
/// Keys that are in no ring
const LOST: [u8; 32] = [0x11; 32];
const GONE: [u8; 32] = [0x22; 32];

/// The marks of `meta` that are sealed, beside the pepper
const MARKS: [&str; 14] = [
    "oidc.secret",
    "notify.token",
    "notify.token_env",
    "outside.proxy_password",
    "oidc.secret_env",
    "outside.proxy_password_env",
    "offsite.secret",
    "offsite.recovery",
    "offsite.keys",
    "offsite.hostkey",
    "phone.password",
    "fhir_stamped_moves",
    "cycle_refused",
    "cycle_owed",
];
const LAST_MARK: &str = "cycle_restored";

fn ring(keys: &[[u8; 32]]) -> Made<Keyring> {
    let text: String = keys.iter().map(|key| encode(key) + "\n").collect();
    Ok(Keyring::parse(text.as_bytes())?)
}

/// The new key in front of the old one, as `new-key` leaves the file
fn both() -> Made<Keyring> {
    ring(&[NEW, OLD])
}

fn key(bytes: [u8; 32]) -> DataKey {
    DataKey::from_bytes(bytes)
}

/// The recorded `full` folder, unpacked
fn full(test: &str) -> Made<PathBuf> {
    let out = scratch(&format!("reseal-{test}"))?;
    let recorded = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/data/recorded");
    let archive = File::open(recorded.join("full/folder.tar.gz"))?;
    Archive::new(GzDecoder::new(archive)).unpack(&out)?;
    Ok(out.join("data"))
}

fn open_as(data: &Path, keys: fn() -> Made<Keyring>, options: Options) -> Made<Store> {
    let passed = enter(data, Some(&keys()?)).map_err(StoreError::from)?;
    Ok(Store::open(passed, keys()?, options)?)
}

fn open(data: &Path) -> Made<Store> {
    open_as(data, both, Options::server(AT, Version::FIRST))
}

fn run(store: &Store) -> Result<Resealed, StoreError> {
    reseal(store, &store.folder().data().join("build"), |_| {})
}

fn database(data: &Path) -> Made<Connection> {
    let db = Connection::open(data.join("sanguity.db"))?;
    db.execute_batch("PRAGMA foreign_keys=OFF; PRAGMA ignore_check_constraints=ON")?;
    Ok(db)
}

fn set(db: &Connection, table: &str, column: &str, rowid: i64, value: &str) -> Done {
    let changed = db.execute(
        &format!("UPDATE {table} SET {column} = ?1 WHERE rowid = ?2"),
        rusqlite::params![value, rowid],
    )?;
    assert_eq!(changed, 1, "{table}.{column}");
    Ok(())
}

fn get(db: &Connection, table: &str, column: &str, rowid: i64) -> Made<Value> {
    let sql = format!("SELECT {column} FROM {table} WHERE rowid = ?1");
    Ok(db.query_row(&sql, [rowid], |row| row.get(0))?)
}

fn first(db: &Connection, table: &str) -> Made<i64> {
    let sql = format!("SELECT min(rowid) FROM {table}");
    let found: Option<i64> = db.query_row(&sql, [], |row| row.get(0))?;
    found.ok_or_else(|| format!("{table} has no row").into())
}

fn mark(db: &Connection, name: &str) -> Made<Value> {
    let sql = "SELECT v FROM meta WHERE k = ?1";
    Ok(db.query_row(sql, [name], |row| row.get(0))?)
}

fn set_mark(db: &Connection, name: &str, value: &str) -> Done {
    db.execute(
        "INSERT INTO meta(k, v) VALUES(?1, ?2) ON CONFLICT(k) DO UPDATE SET v = excluded.v",
        [name, value],
    )?;
    Ok(())
}

/// A value sealed with `bytes` whose tag no longer fits
fn damaged(bytes: [u8; 32]) -> Made<String> {
    let sealed = seal_field(&key(bytes), "made-up damaged")?;
    let body = sealed.strip_prefix("enc:1:").ok_or("not sealed")?;
    let mut body = vault::base::decode_strict(body.as_bytes()).ok_or("not base64")?;
    *body.last_mut().ok_or("empty")? ^= 1;
    Ok(format!("enc:1:{}", encode(&body)))
}

/// Every cell of every table as it is, but `meta`
fn cells(data: &Path) -> Made<BTreeMap<(String, String, i64), Value>> {
    let db = database(data)?;
    let tables: Vec<String> = db
        .prepare("SELECT name FROM sqlite_master WHERE type = 'table' AND name <> 'meta'")?
        .query_map([], |row| row.get(0))?
        .collect::<Result<_, _>>()?;
    let mut all = BTreeMap::new();
    for table in tables {
        let mut statement = db.prepare(&format!("SELECT rowid, * FROM {table}"))?;
        let names: Vec<String> = statement.column_names().map(str::to_owned).collect();
        let mut rows = statement.query([])?;
        while let Some(row) = rows.next()? {
            let rowid: i64 = row.get(0)?;
            for (at, name) in names.iter().enumerate().skip(1) {
                all.insert((table.clone(), name.clone(), rowid), row.get(at)?);
            }
        }
    }
    Ok(all)
}

/// What a sealed text opens to, the sealed texts inside it opened too
fn opened(ring: &Keyring, value: &str) -> Made<String> {
    let mut text = open_field(ring, value)?;
    let mut from = 0;
    while let Some(at) = text.get(from..).and_then(|rest| rest.find("\"enc:1:")) {
        let start = from + at + 1;
        let length = text.get(start..).and_then(|rest| rest.find('"'));
        let end = start + length.ok_or("no end")?;
        let inner = open_field(ring, text.get(start..end).ok_or("no text")?)?;
        text.replace_range(start..end, &inner);
        from = start;
    }
    Ok(text)
}

/// Every sealed value of the folder's database, by where it is, opened with `ring`
fn values(data: &Path, ring: &Keyring) -> Made<BTreeMap<String, String>> {
    let db = database(data)?;
    let mut found = BTreeMap::new();
    for ((table, column, rowid), value) in cells(data)? {
        if let Value::Text(text) = value
            && text.starts_with("enc:1:")
        {
            let at = format!("{table}.{column}.{rowid}");
            let plain = opened(ring, &text).map_err(|error| format!("{at}: {error}"))?;
            found.insert(at, plain);
        }
    }
    let mut statement = db.prepare("SELECT k, v FROM meta WHERE v LIKE 'enc:1:%'")?;
    let marks = statement.query_map([], |row| Ok((row.get(0)?, row.get(1)?)))?;
    for mark in marks {
        let (name, text): (String, String) = mark?;
        found.insert(format!("meta.{name}"), opened(ring, &text)?);
    }
    Ok(found)
}

/// The files of `profiles/` and `build/`
fn app_files(data: &Path) -> Made<Vec<PathBuf>> {
    fn walk(folder: &Path, found: &mut Vec<PathBuf>) -> Done {
        for entry in fs::read_dir(folder)? {
            let entry = entry?;
            if entry.file_type()?.is_dir() {
                walk(&entry.path(), found)?;
            } else {
                found.push(entry.path());
            }
        }
        Ok(())
    }
    let mut found = Vec::new();
    walk(&data.join("profiles"), &mut found)?;
    walk(&data.join("build"), &mut found)?;
    found.sort();
    Ok(found)
}

/// Each app file's plaintext and mode
fn contents(data: &Path, ring: &Keyring) -> Made<BTreeMap<PathBuf, (Vec<u8>, u32)>> {
    app_files(data)?
        .into_iter()
        .map(|path| {
            let plain = read_file(&path, ring, 1 << 26)?;
            let mode = fs::metadata(&path)?.mode() & 0o7777;
            Ok((path, (plain, mode)))
        })
        .collect()
}

/// A value in every sealed column, sealed with the old key, and in every mark
fn fill_every_column(data: &Path) -> Done {
    let db = database(data)?;
    for (table, column) in SEALED_COLUMNS {
        let rowid = first(&db, table)?;
        let value = seal_field(&key(OLD), &format!("made-up {table}.{column}"))?;
        set(&db, table, column, rowid, &value)?;
    }
    for name in MARKS.into_iter().chain([LAST_MARK]) {
        set_mark(&db, name, &seal_field(&key(OLD), name)?)?;
    }
    Ok(())
}

#[test]
fn the_sealed_columns_are_the_declared_ones_and_the_schema_has_them() -> Done {
    let data = full("columns")?;
    let db = database(&data)?;
    let declared: BTreeSet<(&str, &str)> = sealed_columns()
        .into_iter()
        .map(|(table, column, _)| (table, column))
        .collect();
    assert_eq!(declared, SEALED_COLUMNS.iter().copied().collect());
    assert_eq!(declared.len(), 70);
    for (table, column) in declared {
        let there: i64 = db.query_row(
            "SELECT count(*) FROM pragma_table_info(?1) WHERE name = ?2",
            [table, column],
            |row| row.get(0),
        )?;
        assert_eq!(there, 1, "{table}.{column}");
    }
    Ok(())
}

#[test]
fn every_column_mark_and_file_is_sealed_again_and_nothing_else_changes() -> Done {
    let data = full("everything")?;
    fill_every_column(&data)?;
    let row = seal_field(&key(OLD), "made-up inner")?;
    let outer = format!(r#"{{"body":"{row}","results":["{row}"],"n":1.50,"é":null}}"#);
    let db = database(&data)?;
    let removed = first(&db, "sync_removed")?;
    set(
        &db,
        "sync_removed",
        "row",
        removed,
        &seal_field(&key(OLD), &outer)?,
    )?;
    drop(db);
    let store = open(&data)?;
    let old = ring(&[OLD])?;
    let before = (values(&data, &old)?, contents(&data, &old)?);
    let others = cells(&data)?;
    let watch = common::snapshot(&data.join("watch"))?;
    let sealed_values = u64::try_from(before.0.len())?;
    let sealed_files = u64::try_from(before.1.len())?;
    let done = run(&store)?;
    assert_eq!(
        done,
        Resealed {
            fields: sealed_values,
            files: sealed_files,
            left: 0,
            plain: 0
        }
    );
    // the new key alone opens all of it
    let new = ring(&[NEW])?;
    assert_eq!((values(&data, &new)?, contents(&data, &new)?), before);
    let after = cells(&data)?;
    assert_eq!(after.len(), others.len());
    for (at, value) in &after {
        if !SEALED_COLUMNS.contains(&(at.0.as_str(), at.1.as_str())) {
            assert_eq!(Some(value), others.get(at), "{at:?}");
        }
    }
    // the receiver's folder is the receiver's to seal again
    assert_eq!(common::snapshot(&data.join("watch"))?, watch);
    Ok(())
}

#[test]
fn a_second_run_writes_nothing() -> Done {
    let data = full("second")?;
    let store = open(&data)?;
    assert!(run(&store)?.fields > 0);
    let watching = database(&data)?;
    let version = |db: &Connection| -> Made<i64> {
        Ok(db.query_row("PRAGMA data_version", [], |row| row.get(0))?)
    };
    let before = (
        version(&watching)?,
        common::snapshot(&data.join("profiles"))?,
        common::snapshot(&data.join("build"))?,
    );
    let again = run(&store)?;
    assert_eq!(again, Resealed::default());
    let after = (
        version(&watching)?,
        common::snapshot(&data.join("profiles"))?,
        common::snapshot(&data.join("build"))?,
    );
    assert_eq!(after, before);
    Ok(())
}

#[test]
fn both_layers_of_a_removed_row_are_sealed_again_and_no_other_byte() -> Done {
    let data = full("layers")?;
    let db = database(&data)?;
    let row = first(&db, "sync_removed")?;
    let inner: Vec<String> = (0..6)
        .map(|at| seal_field(&key(OLD), &format!("made-up {at}")))
        .collect::<Result<_, _>>()?;
    let damaged = damaged(OLD)?;
    let lost = seal_field(&key(LOST), "made-up lost")?;
    // every place 0.4.2 fills, one that does not open, one under a key that is gone, and text of a record that only
    // looks sealed, or is, where 0.4.2 puts nothing sealed
    let elsewhere = seal_field(&key(OLD), "made-up elsewhere")?;
    let outer = |v: &[String]| {
        format!(
            r#"{{"body":"{}","detail":"{}","cost":"{}","results":["{}","{damaged}","{lost}"],"_changes":[[1,"{}"],[2,"{}"]],"name":"enc:1:AAAAAAAAAAAA","items":[{{"body":"{elsewhere}"}}],"said":"a \"enc:1: b","n":1.50}}"#,
            v[0], v[1], v[2], v[3], v[4], v[5]
        )
    };
    // the outer layer already under the new key, as 0.4.2's own resealing leaves a row
    set(
        &db,
        "sync_removed",
        "row",
        row,
        &seal_field(&key(NEW), &outer(&inner))?,
    )?;
    drop(db);
    let store = open(&data)?;
    let done = run(&store)?;
    assert_eq!(done.left, 1);
    let db = database(&data)?;
    let Value::Text(stored) = get(&db, "sync_removed", "row", row)? else {
        return Err("not text".into());
    };
    let new = ring(&[NEW])?;
    let text = open_field(&new, &stored)?;
    let parts: Vec<&str> = text.split('"').collect();
    let now: Vec<String> = parts
        .iter()
        .filter(|part| open_field(&new, part).is_ok())
        .map(|part| (*part).to_owned())
        .collect();
    assert_eq!(now.len(), 6, "{text}");
    for (at, value) in now.iter().enumerate() {
        assert_eq!(open_field(&new, value)?, format!("made-up {at}"));
    }
    assert_eq!(text, outer(&now));
    // what is left inside doesn't make the row written again
    assert_eq!(run(&store)?.fields, 0);
    assert_eq!(get(&db, "sync_removed", "row", row)?, Value::Text(stored));
    // a row with nothing sealed inside, under the old key
    let plain = r#"{"made":"up"}"#;
    set(
        &db,
        "sync_removed",
        "row",
        row,
        &seal_field(&key(OLD), plain)?,
    )?;
    let done = run(&store)?;
    assert_eq!((done.fields, done.left), (1, 0));
    let Value::Text(again) = get(&db, "sync_removed", "row", row)? else {
        return Err("not text".into());
    };
    assert_eq!(open_field(&new, &again)?, plain);
    Ok(())
}

#[test]
fn plain_damaged_and_lost_values_and_files_stay_byte_for_byte() -> Done {
    let data = full("stays")?;
    let db = database(&data)?;
    let event = first(&db, "events")?;
    let series = first(&db, "series")?;
    let journal = first(&db, "journal")?;
    let damaged = damaged(OLD)?;
    set(&db, "events", "body", event, r#"{"made":"up"}"#)?;
    set(&db, "events", "detail", event, "")?;
    set(
        &db,
        "series",
        "body",
        series,
        &seal_field(&key(LOST), "lost")?,
    )?;
    set(&db, "journal", "body", journal, "enc:1:!!")?;
    // text that is not UTF-8
    let visit = first(&db, "visit_preps")?;
    db.execute(
        "UPDATE visit_preps SET body = CAST(x'ff' AS TEXT) WHERE rowid = ?1",
        [visit],
    )?;
    db.execute("UPDATE events SET cost = x'00ff' WHERE rowid = ?1", [event])?;
    set_mark(&db, "oidc.secret", "made-up plain")?;
    set_mark(&db, "notify.token", &damaged)?;
    set_mark(&db, "phone.password", "made-up password")?;
    set_mark(&db, "cycle_owed", &damaged)?;
    let kept = |db: &Connection| -> Made<Vec<Value>> {
        Ok(vec![
            get(db, "events", "body", event)?,
            get(db, "events", "detail", event)?,
            get(db, "events", "cost", event)?,
            get(db, "series", "body", series)?,
            get(db, "journal", "body", journal)?,
            mark(db, "oidc.secret")?,
            mark(db, "notify.token")?,
            mark(db, "phone.password")?,
            mark(db, "cycle_owed")?,
        ])
    };
    let before = kept(&db)?;
    drop(db);
    let folder = data.join("profiles/1/journal");
    fs::write(folder.join("plain.img"), b"made-up plain")?;
    fs::write(folder.join("empty.img"), b"")?;
    let mut changed = seal(&key(OLD), b"made-up picture")?;
    changed.pop();
    fs::write(folder.join("damaged.img"), &changed)?;
    fs::write(folder.join("short.img"), b"SGS1\x01")?;
    write_file(&folder.join("current.img"), &ring(&[NEW])?, b"made-up")?;
    let names = [
        "plain.img",
        "empty.img",
        "damaged.img",
        "short.img",
        "current.img",
    ];
    let store = open(&data)?;
    let files: Vec<Vec<u8>> = names
        .iter()
        .map(|name| fs::read(folder.join(name)))
        .collect::<Result<_, _>>()?;
    let done = run(&store)?;
    // the series, the journal entry, the visit, the token, the note, the damaged file and the short one
    assert_eq!(done.left, 7);
    // the event's body and detail, the sign-in secret, and two files
    assert_eq!(done.plain, 5);
    assert_eq!(kept(&database(&data)?)?, before);
    for (name, was) in names.iter().zip(files) {
        assert!(fs::read(folder.join(name))? == was, "{name}");
    }
    Ok(())
}

/// Opens, reseals and wants the start stopped with no byte of the database or the files changed
fn stops(data: &Path) -> Done {
    let store = open(data)?;
    let watching = database(data)?;
    let version = |db: &Connection| -> Made<i64> {
        Ok(db.query_row("PRAGMA data_version", [], |row| row.get(0))?)
    };
    let before = (
        version(&watching)?,
        common::snapshot(&data.join("profiles"))?,
        common::snapshot(&data.join("build"))?,
    );
    assert_eq!(
        run(&store),
        Err(StoreError::Refused(Refusal::OtherKey)),
        "{}",
        data.display()
    );
    let after = (
        version(&watching)?,
        common::snapshot(&data.join("profiles"))?,
        common::snapshot(&data.join("build"))?,
    );
    assert_eq!(after, before);
    Ok(())
}

fn lost(text: &str) -> Made<String> {
    Ok(seal_field(&key(LOST), text)?)
}

#[test]
fn two_values_under_one_missing_key_stop_the_start_before_anything_is_written() -> Done {
    let data = full("two-fields")?;
    let db = database(&data)?;
    set(&db, "events", "body", first(&db, "events")?, &lost("a")?)?;
    set(&db, "series", "body", first(&db, "series")?, &lost("b")?)?;
    drop(db);
    stops(&data)?;

    let data = full("two-files")?;
    let folder = data.join("profiles/1/journal");
    write_file(&folder.join("a.img"), &ring(&[LOST])?, b"made-up a")?;
    write_stream::<StoreError>(&folder.join("b.img"), &ring(&[LOST])?, |to| {
        Ok(to.write(b"made-up b")?)
    })?;
    stops(&data)?;

    let data = full("field-and-file")?;
    let db = database(&data)?;
    set_mark(&db, "offsite.secret", &lost("a")?)?;
    drop(db);
    write_file(&data.join("build/made-up.json"), &ring(&[LOST])?, b"{}")?;
    stops(&data)?;

    // a removed row's own seal counts, as any field's
    let data = full("mark-and-note")?;
    let db = database(&data)?;
    set_mark(&db, "cycle_owed", &lost("a")?)?;
    set(
        &db,
        "sync_removed",
        "row",
        first(&db, "sync_removed")?,
        &lost("b")?,
    )?;
    drop(db);
    stops(&data)
}

#[test]
fn one_thing_under_a_missing_key_is_left_and_the_start_goes_on() -> Done {
    // two columns of one row are one thing, as the repairs' notes are together, as `seal_everything` counts them
    let data = full("one-row")?;
    let db = database(&data)?;
    let event = first(&db, "events")?;
    set(&db, "events", "body", event, &lost("a")?)?;
    set(&db, "events", "detail", event, &lost("b")?)?;
    drop(db);
    let done = run(&open(&data)?)?;
    assert_eq!(done.left, 1);
    assert!(done.fields > 0 && done.files > 0);

    let data = full("notes")?;
    let db = database(&data)?;
    set_mark(&db, "cycle_owed", &lost("a")?)?;
    set_mark(&db, "cycle_refused", &lost("b")?)?;
    drop(db);
    assert_eq!(run(&open(&data)?)?.left, 1);

    // inside a removed row nothing stops a start: 0.4.2 leaves such seals behind when it reseals the row
    let data = full("inside")?;
    let db = database(&data)?;
    let inside = format!(r#"{{"body":"{}","detail":"{}"}}"#, lost("a")?, lost("b")?);
    let row = first(&db, "sync_removed")?;
    set(
        &db,
        "sync_removed",
        "row",
        row,
        &seal_field(&key(OLD), &inside)?,
    )?;
    set(&db, "events", "body", first(&db, "events")?, &lost("c")?)?;
    drop(db);
    assert_eq!(run(&open(&data)?)?.left, 2);

    // one each under two keys
    let data = full("two-keys")?;
    let db = database(&data)?;
    set(&db, "events", "body", first(&db, "events")?, &lost("a")?)?;
    let other = seal_field(&key(GONE), "b")?;
    set(&db, "series", "body", first(&db, "series")?, &other)?;
    drop(db);
    assert_eq!(run(&open(&data)?)?.left, 2);
    Ok(())
}

#[test]
fn a_phone_is_never_stopped_by_a_missing_key() -> Done {
    let data = full("phone")?;
    let db = database(&data)?;
    set(&db, "events", "body", first(&db, "events")?, &lost("a")?)?;
    set(&db, "series", "body", first(&db, "series")?, &lost("b")?)?;
    drop(db);
    let store = open_as(&data, both, Options::phone(AT, Version::FIRST))?;
    let done = run(&store)?;
    assert_eq!(done.left, 2);
    assert!(done.fields > 0);
    Ok(())
}

#[test]
fn the_pepper_is_sealed_again_in_the_first_transaction() -> Done {
    let data = full("pepper-first")?;
    let store = open(&data)?;
    let mut seen = Vec::new();
    let mut failed = None;
    let _done = reseal(&store, &store.folder().data().join("build"), |done| {
        let look = || -> Made<(bool, bool)> {
            let db = database(&data)?;
            let new = ring(&[NEW])?;
            let text = |value| match value {
                Value::Text(text) => Ok(text),
                _ => Err("not text"),
            };
            let pepper = text(mark(&db, "pepper")?)?;
            let path = text(get(&db, "documents", "path", first(&db, "documents")?)?)?;
            Ok((
                open_field(&new, &pepper).is_ok(),
                open_field(&new, &path).is_ok(),
            ))
        };
        match look() {
            Ok(found) => seen.push((done.fields, found)),
            Err(error) => failed = Some(error.to_string()),
        }
    })?;
    assert_eq!(failed, None);
    assert_eq!(seen.first(), Some(&(1, (true, false))));
    Ok(())
}

#[test]
fn stopped_after_any_batch_or_file_the_next_start_goes_on() -> Done {
    let data = full("stopped")?;
    let db = database(&data)?;
    // three batches of one column
    db.execute_batch("BEGIN")?;
    let value = seal_field(&key(OLD), "made-up")?;
    for _ in 0..1_200 {
        db.execute(
            "INSERT INTO journal(profile_id, body, created_by, created_name, created, changed) \
             VALUES(1, ?1, 1, 'made-up', 1, 1)",
            [&value],
        )?;
    }
    db.execute_batch("COMMIT")?;
    drop(db);
    let store = open(&data)?;
    let old = ring(&[OLD])?;
    let before = (values(&data, &old)?, contents(&data, &old)?);
    let mut steps = 0;
    let mut most = 0;
    let mut last = 0;
    loop {
        let mut told = 0;
        let stopped = catch_unwind(AssertUnwindSafe(|| {
            reseal(&store, &store.folder().data().join("build"), |done| {
                most = most.max(done.fields.saturating_sub(last));
                last = done.fields;
                told += 1;
                assert!(told < 2, "stopped");
            })
        }));
        last = 0;
        // whatever is done by now opens with one key or the other
        let now = both()?;
        assert_eq!((values(&data, &now)?, contents(&data, &now)?), before);
        match stopped {
            Ok(done) => {
                let _done = done?;
                break;
            }
            Err(_) => steps += 1,
        }
    }
    assert!(most <= 500, "{most}");
    // the pepper, three batches of the journal and the files at least
    assert!(steps > 25, "{steps}");
    let new = ring(&[NEW])?;
    assert_eq!((values(&data, &new)?, contents(&data, &new)?), before);
    assert_eq!(run(&store)?, Resealed::default());
    Ok(())
}

#[test]
fn modes_and_the_times_of_build_files_are_kept() -> Done {
    let data = full("times")?;
    let then = SystemTime::UNIX_EPOCH + Duration::new(1_600_000_000, 123_456_789);
    // ahead of the clock: where a disk notes when a file was last read, reading it doesn't move such a time
    let read = SystemTime::now() + Duration::from_secs(3600);
    let build = data.join("build/made-up.json");
    let photo = data.join("profiles/1/journal/6e045892939eb87379fc4ad1471124d9.img");
    for path in [&build, &photo] {
        let times = FileTimes::new().set_modified(then).set_accessed(read);
        File::options().write(true).open(path)?.set_times(times)?;
        fs::set_permissions(path, Permissions::from_mode(0o400))?;
    }
    let store = open(&data)?;
    let _done = run(&store)?;
    assert_eq!(fs::metadata(&build)?.modified()?, then);
    assert_eq!(fs::metadata(&build)?.accessed()?, read);
    // so that a backup that skips files by size and time copies it again
    assert_ne!(fs::metadata(&photo)?.modified()?, then);
    for path in [&build, &photo] {
        assert_eq!(fs::metadata(path)?.mode() & 0o7777, 0o400);
        read_file(path, &ring(&[NEW])?, 1 << 26)?;
    }
    Ok(())
}

/// Puts a copy of `from` at `to`, whose folders are made
fn copy_to(from: &Path, to: &Path) -> Done {
    fs::create_dir_all(to.parent().ok_or("no folder")?)?;
    fs::copy(from, to)?;
    Ok(())
}

#[test]
fn links_are_counted_the_apps_own_temporaries_and_the_database_passed_over() -> Done {
    let data = full("passed-over")?;
    let store = open(&data)?;
    let outside = data.join("outside/file.img");
    fs::create_dir_all(data.join("outside"))?;
    write_file(&outside, &ring(&[OLD])?, b"made-up outside")?;
    let folder = data.join("profiles/1/journal");
    symlink(&outside, folder.join("link.img"))?;
    symlink(data.join("outside"), folder.join("linked"))?;
    // what a stop left, in the shapes the app alone writes there
    let left = [
        folder.join("half.tmp"),
        folder.join("a.img.0123456789ab.tmp"),
        data.join("profiles/1/imported/a.0123456789ab.tmp"),
        data.join("build/a.json.0123456789ab.tmp"),
    ];
    for path in &left {
        copy_to(&outside, path)?;
    }
    fs::hard_link(data.join("sanguity.db"), folder.join("db.img"))?;
    let was = fs::read(&outside)?;
    let done = run(&store)?;
    assert_eq!((done.left, done.plain), (2, 0));
    assert!(fs::symlink_metadata(folder.join("link.img"))?.is_symlink());
    for path in left.iter().chain([&outside]) {
        assert!(fs::read(path)? == was, "{}", path.display());
    }
    Ok(())
}

#[test]
fn files_with_a_temporarys_or_a_deletions_name_that_are_not_the_apps_are_sealed_again() -> Done {
    let data = full("own-names")?;
    let store = open(&data)?;
    let seed = data.join("seed.img");
    write_file(&seed, &ring(&[OLD])?, b"made-up")?;
    let files = [
        data.join("profiles/1/imported/documents/3/scan.tmp"),
        data.join("profiles/1/imported/documents/3/.deleting-1/a.img"),
        data.join("profiles/1/journal/.deleting-1/a.img"),
        data.join("profiles/.deleting-7/journal/a.img"),
        data.join("build/made-up.tmp"),
    ];
    for path in &files {
        copy_to(&seed, path)?;
    }
    let done = run(&store)?;
    assert_eq!(done.left, 0);
    for path in &files {
        read_file(path, &ring(&[NEW])?, 100)
            .map_err(|error| format!("{}: {error}", path.display()))?;
    }
    Ok(())
}

#[test]
fn what_cannot_be_listed_or_looked_at_is_counted() -> Done {
    let data = full("unlisted")?;
    let shut = data.join("profiles/1/shut");
    let seen = data.join("profiles/1/seen");
    for folder in [&shut, &seen] {
        fs::create_dir_all(folder)?;
        write_file(&folder.join("a.img"), &ring(&[OLD])?, b"made-up")?;
    }
    let store = open(&data)?;
    // one that can't be listed, and one that is listed and whose entries can't be looked at
    fs::set_permissions(&shut, Permissions::from_mode(0o000))?;
    fs::set_permissions(&seen, Permissions::from_mode(0o400))?;
    let done = run(&store);
    fs::set_permissions(&shut, Permissions::from_mode(0o700))?;
    fs::set_permissions(&seen, Permissions::from_mode(0o700))?;
    assert_eq!(done?.left, 2);
    Ok(())
}

#[test]
fn the_build_folder_is_the_one_named() -> Done {
    let data = full("build-elsewhere")?;
    let elsewhere = data.join("../elsewhere");
    fs::create_dir_all(&elsewhere)?;
    write_file(&elsewhere.join("data.json"), &ring(&[OLD])?, b"{}")?;
    let store = open(&data)?;
    let was = fs::read(data.join("build/made-up.json"))?;
    let _done = reseal(&store, &elsewhere, |_| {})?;
    read_file(&elsewhere.join("data.json"), &ring(&[NEW])?, 100)?;
    assert!(fs::read(data.join("build/made-up.json"))? == was);
    Ok(())
}

#[test]
fn a_file_added_while_the_pepper_is_sealed_again_is_taken_too() -> Done {
    let data = full("listed-after")?;
    let store = open(&data)?;
    let added = data.join("profiles/1/journal/added.img");
    let mut failed = None;
    let old = ring(&[OLD])?;
    let _done = reseal(&store, &data.join("build"), |done| {
        if done.fields == 1 {
            failed = write_file(&added, &old, b"made-up").err();
        }
    })?;
    assert_eq!(failed, None);
    read_file(&added, &ring(&[NEW])?, 100)?;
    Ok(())
}

#[test]
fn a_file_sealed_whole_above_the_limit_is_left_and_a_stream_is_not() -> Done {
    let data = full("limit")?;
    let folder = data.join("profiles/1/journal");
    let old = ring(&[OLD])?;
    write_file(&folder.join("over.img"), &old, &[7; 1001])?;
    write_file(&folder.join("at.img"), &old, &[7; 1000])?;
    write_stream::<StoreError>(&folder.join("stream.img"), &old, |to| {
        Ok(to.write(&[7; 5000])?)
    })?;
    let options = Options {
        whole_most: 1000,
        ..Options::server(AT, Version::FIRST)
    };
    let store = open_as(&data, both, options)?;
    let was = fs::read(folder.join("over.img"))?;
    let done = run(&store)?;
    assert!(fs::read(folder.join("over.img"))? == was);
    let new = ring(&[NEW])?;
    read_file(&folder.join("at.img"), &new, 1000)?;
    read_file(&folder.join("stream.img"), &new, 5000)?;
    // over.img, and the one recorded file sealed whole that is larger than this
    assert_eq!(done.left, 2);
    Ok(())
}

#[test]
fn a_batch_ends_at_eight_megabytes() -> Done {
    let data = full("large-rows")?;
    let db = database(&data)?;
    let value = seal_field(&key(OLD), &"m".repeat(1 << 20))?;
    db.execute_batch("BEGIN")?;
    for _ in 0..30 {
        db.execute(
            "INSERT INTO journal(profile_id, body, created_by, created_name, created, changed) \
             VALUES(1, ?1, 1, 'made-up', 1, 1)",
            [&value],
        )?;
    }
    db.execute_batch("COMMIT")?;
    drop(db);
    let store = open(&data)?;
    let (mut steps, mut last) = (Vec::new(), 0);
    let _done = reseal(&store, &data.join("build"), |done| {
        steps.push(done.fields - last);
        last = done.fields;
    })?;
    // 6 rows of 1.4 MB sealed pass 8 MB: the journal's 31 rows are saved in batches of 6
    assert!(
        steps.iter().filter(|&&saved| saved == 6).count() >= 4,
        "{steps:?}"
    );
    assert_eq!(run(&store)?.fields, 0);
    let new = ring(&[NEW])?;
    values(&data, &new)?;
    Ok(())
}

#[test]
fn values_cycle_tracking_set_aside_are_sealed_again_and_stop_no_start() -> Done {
    let data = full("aside")?;
    let old = |text: &str| seal_field(&key(OLD), text);
    let (kept, lost_here, broken) = (old("made-up a")?, lost("made-up b")?, damaged(OLD)?);
    let names = [
        "cycle_refused_unread",
        "cycle_owed_unread",
        "cycle_restored_unread",
    ];
    let db = database(&data)?;
    for name in names {
        set_mark(
            &db,
            name,
            &format!(r#"["{kept}", "{lost_here}", "{broken}", "made-up"]"#),
        )?;
    }
    // under the same missing key: the values set aside count toward no stop
    set(
        &db,
        "events",
        "body",
        first(&db, "events")?,
        &lost("made-up c")?,
    )?;
    drop(db);
    let store = open(&data)?;
    let done = run(&store)?;
    // the event, and the notes together
    assert_eq!(done.left, 2);
    let db = database(&data)?;
    let new = ring(&[NEW])?;
    for name in names {
        let Value::Text(now) = mark(&db, name)? else {
            return Err("not text".into());
        };
        let first = now.split('"').nth(1).ok_or("no value")?;
        assert_eq!(open_field(&new, first)?, "made-up a", "{name}");
        assert_eq!(
            now,
            format!(r#"["{first}", "{lost_here}", "{broken}", "made-up"]"#)
        );
    }
    Ok(())
}

#[test]
fn a_set_aside_value_that_is_no_list_is_one_value() -> Done {
    let data = full("aside-damaged")?;
    let db = database(&data)?;
    set_mark(&db, "cycle_owed_unread", &seal_field(&key(OLD), "made-up")?)?;
    set_mark(&db, "cycle_restored_unread", "made-up {")?;
    // one under a missing key stops no start beside another thing under that key
    set_mark(&db, "cycle_refused_unread", &lost("made-up a")?)?;
    set(
        &db,
        "events",
        "body",
        first(&db, "events")?,
        &lost("made-up b")?,
    )?;
    drop(db);
    let store = open(&data)?;
    let done = run(&store)?;
    assert_eq!(done.left, 2);
    let db = database(&data)?;
    let Value::Text(now) = mark(&db, "cycle_owed_unread")? else {
        return Err("not text".into());
    };
    assert_eq!(open_field(&ring(&[NEW])?, &now)?, "made-up");
    assert_eq!(
        mark(&db, "cycle_restored_unread")?,
        Value::Text("made-up {".into())
    );
    Ok(())
}

#[test]
fn damage_under_the_current_key_is_not_counted() -> Done {
    let data = full("current-damaged")?;
    let store = open(&data)?;
    let _done = run(&store)?;
    let db = database(&data)?;
    let broken = damaged(NEW)?;
    set(&db, "events", "body", first(&db, "events")?, &broken)?;
    let row = first(&db, "sync_removed")?;
    set(&db, "sync_removed", "row", row, &broken)?;
    assert_eq!(run(&store)?, Resealed::default());
    let inside = seal_field(&key(NEW), &format!(r#"{{"body":"{broken}"}}"#))?;
    set(&db, "sync_removed", "row", row, &inside)?;
    set_mark(&db, "cycle_owed_unread", &format!(r#"["{broken}"]"#))?;
    assert_eq!(run(&store)?, Resealed::default());
    Ok(())
}

#[test]
fn a_file_that_cannot_be_read_stops_the_start_unless_it_is_watch_data() -> Done {
    let data = full("unread")?;
    let watch = data.join("profiles/1/watch/imports");
    fs::create_dir_all(&watch)?;
    write_file(&watch.join("1.json"), &ring(&[OLD])?, b"{}")?;
    fs::set_permissions(watch.join("1.json"), Permissions::from_mode(0o000))?;
    let store = open(&data)?;
    assert_eq!(run(&store)?.left, 1);
    // the same in the folder a profile has while its deletion is saved
    let aside = data.join("profiles/.deleting-7/watch");
    fs::create_dir_all(&aside)?;
    write_file(&aside.join("2.json"), &ring(&[OLD])?, b"{}")?;
    fs::set_permissions(aside.join("2.json"), Permissions::from_mode(0o000))?;
    assert_eq!(run(&store)?.left, 2);
    fs::set_permissions(aside.join("2.json"), Permissions::from_mode(0o600))?;
    let photo = data.join("profiles/1/journal/6e045892939eb87379fc4ad1471124d9.img");
    fs::set_permissions(&photo, Permissions::from_mode(0o000))?;
    assert_eq!(
        run(&store),
        Err(StoreError::Io(std::io::ErrorKind::PermissionDenied))
    );
    fs::set_permissions(&photo, Permissions::from_mode(0o600))?;
    fs::set_permissions(watch.join("1.json"), Permissions::from_mode(0o600))?;
    Ok(())
}

#[test]
fn a_command_beside_the_app_never_reseals() -> Done {
    let data = full("beside")?;
    drop(open(&data)?);
    let options = || Options::server(AT, Version::FIRST);
    let python = common::Python::app(&data)?;
    let beside = Store::beside(&data, both()?, options());
    assert!(beside.is_err());
    python.end()?;
    let app = common::Python::start(
        &data,
        "fcntl.flock(f, fcntl.LOCK_EX)\nsay('held')\nsys.stdin.readline()",
    );
    let mut app = app?;
    assert_eq!(app.said()?, "held");
    let store = Store::beside(&data, both()?, options())?;
    assert_eq!(run(&store), Err(StoreError::Refused(Refusal::Running)));
    app.end()
}

#[test]
fn a_new_database_makes_one_pepper_and_keeps_it() -> Done {
    let data = scratch("reseal-new-pepper")?;
    let store = open(&data)?;
    let first = pepper(&store)?;
    let db = database(&data)?;
    let Value::Text(stored) = mark(&db, "pepper")? else {
        return Err("not text".into());
    };
    let written = open_field(&ring(&[NEW])?, &stored)?;
    let bytes = vault::base::decode_strict(written.as_bytes()).ok_or("not base64")?;
    assert_eq!(bytes.len(), 32);
    assert_ne!(bytes, [0; 32]);
    assert_eq!(pepper(&store)?.mac(b"made-up"), first.mac(b"made-up"));
    assert_eq!(mark(&db, "pepper")?, Value::Text(stored));
    Ok(())
}

#[test]
fn the_recorded_pepper_is_the_one_read_before_and_after_resealing() -> Done {
    let data = full("pepper-read")?;
    let store = open(&data)?;
    let db = database(&data)?;
    let Value::Text(stored) = mark(&db, "pepper")? else {
        return Err("not text".into());
    };
    let written = open_field(&ring(&[OLD])?, &stored)?;
    let bytes: [u8; 32] = vault::base::decode_strict(written.as_bytes())
        .ok_or("not base64")?
        .try_into()
        .map_err(|_| "not 32 bytes")?;
    let wanted = vault::password::Pepper::from_bytes(bytes).mac(b"made-up");
    assert_eq!(pepper(&store)?.mac(b"made-up"), wanted);
    let _done = run(&store)?;
    assert_eq!(pepper(&store)?.mac(b"made-up"), wanted);
    Ok(())
}

#[test]
fn a_pepper_that_is_gone_or_damaged_is_never_replaced() -> Done {
    let data = full("pepper-gone")?;
    let store = open(&data)?;
    let db = database(&data)?;
    let refused = StoreError::Refused(Refusal::NoPepper);
    // the recorded folder has passwords hashed with it, then accounts and profiles alone
    db.execute("DELETE FROM meta WHERE k = 'pepper'", [])?;
    assert_eq!(pepper(&store).err(), Some(refused.clone()));
    db.execute_batch("UPDATE users SET pw_hash = 'made-up'; DELETE FROM recovery_codes")?;
    assert_eq!(pepper(&store).err(), Some(refused.clone()));
    db.execute_batch("DELETE FROM users")?;
    assert_eq!(pepper(&store).err(), Some(refused));
    let rows: i64 = db.query_row("SELECT count(*) FROM meta WHERE k = 'pepper'", [], |row| {
        row.get(0)
    })?;
    assert_eq!(rows, 0);
    let short = seal_field(&key(NEW), &encode(&[1; 31]))?;
    for value in [lost("made-up")?, "made-up plain".to_owned(), short] {
        set_mark(&db, "pepper", &value)?;
        assert!(pepper(&store).is_err(), "{value}");
        assert_eq!(mark(&db, "pepper")?, Value::Text(value));
    }
    Ok(())
}

#[test]
fn a_sealed_mark_is_opened() -> Done {
    let data = full("sealed-mark")?;
    let store = open(&data)?;
    let db = database(&data)?;
    set_mark(
        &db,
        "notify.token",
        &seal_field(&key(OLD), "made-up token")?,
    )?;
    set_mark(&db, "oidc.secret", "made-up plain")?;
    set_mark(&db, "offsite.secret", &lost("a")?)?;
    store.read(|read| {
        assert_eq!(
            read.meta_sealed("notify.token")?,
            Some("made-up token".to_owned())
        );
        assert_eq!(read.meta_sealed("made-up")?, None);
        assert!(read.meta_sealed("oidc.secret").is_err());
        assert!(read.meta_sealed("offsite.secret").is_err());
        Ok::<_, StoreError>(())
    })?;
    Ok(())
}

/// A file that may not grow past a limit stands in for a full disk: the writing fails part way
#[test]
fn a_file_that_cannot_be_written_stays_as_it_was_and_the_next_start_goes_on() -> Done {
    if std::env::var_os("RESEAL_SMALL").is_some() {
        let data = PathBuf::from(std::env::var("RESEAL_DATA")?);
        let failed = run(&open(&data)?);
        let kind = std::io::ErrorKind::FileTooLarge;
        let vault = vault::error::VaultError::Io(kind);
        assert_eq!(failed, Err(StoreError::Vault(vault)));
        return Ok(());
    }
    let data = full("no-room")?;
    let large = data.join("profiles/1/uploads/1/large");
    // the rows are done before the files, so the database needs no room here
    run_rows_only(&data)?;
    // written after that run: files come in the folder's own order, and one it came to first would be done already
    write_stream::<StoreError>(&large, &ring(&[OLD])?, |to| {
        for _ in 0..8 {
            to.write(&[7; 1 << 20])?;
        }
        Ok(())
    })?;
    let was = fs::read(&large)?;
    // what the child says goes to pipes: a file of the run's own output is one it couldn't write to
    let ran = own_binary(&[
        "sh",
        "-c",
        r#"trap "" XFSZ; ulimit -f 8192; exec "$0" "$@""#,
    ])?
    .args([
        "--exact",
        "a_file_that_cannot_be_written_stays_as_it_was_and_the_next_start_goes_on",
    ])
    .env("RESEAL_SMALL", "1")
    .env("RESEAL_DATA", &data)
    .output()?;
    assert!(
        ran.status.success(),
        "{}",
        String::from_utf8_lossy(&ran.stdout)
    );
    assert!(fs::read(&large)? == was);
    let left = app_files(&data)?;
    assert!(
        left.iter()
            .all(|path| path.extension() != Some("tmp".as_ref()))
    );
    // everything opens still
    contents(&data, &both()?)?;
    values(&data, &both()?)?;
    let _done = run(&open(&data)?)?;
    contents(&data, &ring(&[NEW])?)?;
    Ok(())
}

/// Reseals, stopped at the first file
fn run_rows_only(data: &Path) -> Done {
    let store = open(data)?;
    let stopped = catch_unwind(AssertUnwindSafe(|| {
        reseal(&store, &store.folder().data().join("build"), |done| {
            assert!(done.files == 0, "stopped")
        })
    }));
    assert!(stopped.is_err());
    Ok(())
}

/// Bytes the process has held at once
fn peak() -> Made<u64> {
    let status = fs::read_to_string("/proc/self/status")?;
    let kib = status
        .lines()
        .find_map(|line| line.strip_prefix("VmHWM:"))
        .and_then(|rest| rest.split_ascii_whitespace().next())
        .ok_or("no VmHWM")?;
    Ok(kib.parse::<u64>()? * 1024)
}

#[test]
fn a_large_file_is_never_whole_in_memory() -> Done {
    const NAME: &str = "a_large_file_is_never_whole_in_memory";
    if std::env::var_os("RESEAL_PEAK").is_some() {
        let data = PathBuf::from(std::env::var("RESEAL_DATA")?);
        let done = run(&open(&data)?)?;
        assert!(done.files > 0);
        let peak = peak()?;
        assert!(peak < 32 << 20, "{peak}");
        return Ok(());
    }
    let data = full("memory")?;
    let large = data.join("profiles/1/uploads/1/large");
    write_stream::<StoreError>(&large, &ring(&[OLD])?, |to| {
        let piece = vec![7; 1 << 20];
        for _ in 0..64 {
            to.write(&piece)?;
        }
        Ok(())
    })?;
    let lost = vec![7; 48 << 20];
    write_file(
        &data.join("profiles/1/journal/lost.img"),
        &ring(&[LOST])?,
        &lost,
    )?;
    drop(lost);
    let status = own_binary(&[])?
        .args(["--exact", NAME])
        .env("RESEAL_PEAK", "1")
        .env("RESEAL_DATA", &data)
        .status()?;
    assert!(status.success());
    Ok(())
}

#[test]
fn files_that_0_4_2_passes_over_under_one_missing_key_stop_no_start() -> Done {
    let kinds = [
        (
            "one-of-each",
            ["imported/a.tmp", "journal/.deleting-1/a.img"],
        ),
        ("two-temporaries", ["imported/a.tmp", "imported/b.tmp"]),
        (
            "two-deletions",
            [".deleting-1/a.img", "journal/.deleting-1/b.img"],
        ),
    ];
    for (test, files) in kinds {
        let data = full(&format!("passed-{test}"))?;
        for file in files {
            let path = data.join("profiles/1").join(file);
            fs::create_dir_all(path.parent().ok_or("no folder")?)?;
            write_file(&path, &ring(&[LOST])?, b"made-up")?;
        }
        let store = open(&data)?;
        let done = run(&store).map_err(|error| format!("{test}: {error:?}"))?;
        assert_eq!(done.left, 2, "{test}");
    }
    Ok(())
}

#[test]
fn a_set_aside_text_that_is_no_list_and_holds_a_sealed_value_is_left() -> Done {
    let data = full("aside-no-list")?;
    let db = database(&data)?;
    let text = format!(r#"["{}""#, seal_field(&key(OLD), "made-up")?);
    set_mark(&db, "cycle_owed_unread", &text)?;
    drop(db);
    let store = open(&data)?;
    let done = run(&store)?;
    assert_eq!((done.left, done.plain), (1, 0));
    assert_eq!(
        mark(&database(&data)?, "cycle_owed_unread")?,
        Value::Text(text)
    );
    Ok(())
}

#[test]
fn a_note_or_a_removed_row_longer_than_is_read_is_left_as_it_is() -> Done {
    let data = full("too-long")?;
    let db = database(&data)?;
    let value = seal_field(&key(OLD), "made-up aside")?;
    let note = format!("[\"{value}\"{}]", " ".repeat(1 << 20));
    set_mark(&db, "cycle_owed_unread", &note)?;
    let row = first(&db, "sync_removed")?;
    let inner = seal_field(&key(OLD), "made-up inside")?;
    let long = format!("{{\"body\": \"{inner}\"{}}}", " ".repeat(16 << 20));
    let stored = seal_field(&key(NEW), &long)?;
    set(&db, "sync_removed", "row", row, &stored)?;
    drop(db);
    let done = run(&open(&data)?)?;
    assert_eq!(done.left, 2);
    let db = database(&data)?;
    assert_eq!(mark(&db, "cycle_owed_unread")?, Value::Text(note));
    assert_eq!(get(&db, "sync_removed", "row", row)?, Value::Text(stored));
    Ok(())
}
