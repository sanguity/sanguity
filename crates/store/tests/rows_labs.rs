//! What is asked of the tables of lab names, units and columns: rows by their hash, and what goes with an import or a
//! profile

use std::error::Error;
use std::fs;
use std::path::Path;

use rusqlite::Connection;
use store::error::StoreError;
use store::gate::enter;
use store::open::{Options, Store};
use store::rows::ProfileId;
use store::rows::labs::{self, Hashed};
use store::schema::Version;
use store::tx::{Read, Write};
use vault::key::Keyring;

type Made<T> = Result<T, Box<dyn Error>>;

const A: ProfileId = ProfileId(1);
const B: ProfileId = ProfileId(2);

const ROWS: &str = "
    INSERT INTO profiles(id, name, created) VALUES(1, 'a', 0), (2, 'b', 0);
    INSERT INTO imports(id, profile_id, at, origin, format) VALUES(1, 1, 0, 'upload', 'csv'), (2, 2, 0, 'upload', 'csv');
    INSERT INTO series(id, profile_id, import_id, body) VALUES(1, 1, 1, 'x'), (2, 1, 1, 'x'), (3, 2, 2, 'x');
    INSERT INTO results(profile_id, import_id, series_id, body) VALUES(1, 1, 1, 'x'), (1, 1, 1, 'x'), (2, 2, 3, 'x');
    INSERT INTO labmaps(id, lookup, importer, source, created_name, created, profile_id, import_id, used, changed) VALUES
        (1, 'one', 'csv', 'x', 'u', 0, 1, 1, NULL, NULL), (2, 'two', 'csv', 'x', 'u', 0, NULL, 1, NULL, NULL),
        (3, 'three', 'csv', 'x', 'u', 0, 1, 1, 5, NULL), (4, 'four', 'csv', 'x', 'u', 0, NULL, 1, NULL, 5),
        (5, 'five', 'csv', 'x', 'u', 0, 2, 1, NULL, NULL), (6, 'six', 'csv', 'x', 'u', 0, 1, 2, NULL, NULL);
    INSERT INTO unit_choices(id, profile_id, lookup, value, import_id, used, created) VALUES
        (1, 1, 'one', 'x', 1, 0, 0), (2, 2, 'one', 'x', 1, 0, 0), (3, 1, 'two', 'x', 1, 5, 0), (4, 1, 'three', 'x', 2, 0, 0);
    INSERT INTO csv_maps(id, profile_id, lookup, mapping, import_id, used, created) VALUES(1, 1, 'one', 'x', 1, 0, 0);
    INSERT INTO same_results(id, profile_id, pair, a_key, b_key, same, at) VALUES(1, 1, 'one', 'x', 'x', 1, 0);
    INSERT INTO labmap_changes(id, profile_id, series, value, at) VALUES
        (1, 1, 0, 'x', 9), (2, 1, 0, 'x', 10), (3, 1, 1, 'x', 9), (4, 2, 0, 'x', 9);";

fn open(test: &str) -> Made<(Store, Connection)> {
    let data = Path::new(env!("CARGO_TARGET_TMPDIR"))
        .join("rows_labs")
        .join(test);
    if data.exists() {
        fs::remove_dir_all(&data)?;
    }
    fs::create_dir_all(&data)?;
    let key = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/data/recorded/key");
    let keys = Keyring::parse(&fs::read(key)?)?;
    let passed = enter(&data, None).map_err(StoreError::from)?;
    let store = Store::open(passed, keys, Options::server(0, Version::FIRST))?;
    let other = Connection::open(data.join("sanguity.db"))?;
    other.execute_batch(ROWS)?;
    Ok((store, other))
}

fn read<T>(store: &Store, f: impl FnOnce(&Read<'_>) -> Result<T, StoreError>) -> Made<T> {
    Ok(store.read(f)?)
}

fn write<T>(store: &Store, f: impl FnOnce(&Write<'_>) -> Result<T, StoreError>) -> Made<T> {
    Ok(store.write(|_| Ok::<_, StoreError>(()), f)?.value)
}

fn ids(db: &Connection, table: &str) -> Made<Vec<i64>> {
    let mut all = db.prepare(&format!("SELECT id FROM {table} ORDER BY id"))?;
    let found = all.query_map([], |row| row.get(0))?;
    Ok(found.collect::<Result<_, _>>()?)
}

#[test]
fn a_row_is_found_by_its_hash_and_its_owner() -> Made<()> {
    let (store, _) = open("found")?;
    read(&store, |r| {
        let of = |owner, hash| labs::find(r, Hashed::Labmaps, owner, hash);
        assert_eq!(of(Some(A), "one")?, Some(1));
        // another's is none, and one for every profile is nobody's own
        assert_eq!(of(Some(B), "one")?, None);
        assert_eq!(of(None, "one")?, None);
        assert_eq!(of(Some(A), "two")?, None);
        assert_eq!(of(None, "two")?, Some(2));
        assert_eq!(labs::find(r, Hashed::UnitChoices, Some(B), "one")?, Some(2));
        assert_eq!(labs::find(r, Hashed::CsvMaps, Some(A), "one")?, Some(1));
        assert_eq!(labs::find(r, Hashed::CsvMaps, Some(B), "one")?, None);
        assert_eq!(labs::find(r, Hashed::SameResults, Some(A), "one")?, Some(1));
        assert_eq!(labs::find(r, Hashed::SameResults, Some(A), "two")?, None);
        assert!(labs::labmap_is_there(r, 5)?);
        assert!(!labs::labmap_is_there(r, 0)? && !labs::labmap_is_there(r, 7)?);
        assert!(labs::import_is_there(r, 2)?);
        assert!(!labs::import_is_there(r, 0)? && !labs::import_is_there(r, 3)?);
        let results = [(A, 1), (A, 2), (A, 3), (B, 3)];
        let results = results.map(|(p, series)| labs::results_of(r, p, series));
        assert_eq!(results, [Ok(2), Ok(0), Ok(0), Ok(1)]);
        Ok(())
    })
}

#[test]
fn what_an_import_made_goes_unless_used_or_changed() -> Made<()> {
    let (store, db) = open("made")?;
    let gone = write(&store, |w| {
        let all = [
            Hashed::Labmaps,
            Hashed::UnitChoices,
            Hashed::CsvMaps,
            Hashed::SameResults,
        ];
        Ok(all.map(|table| labs::forget_made_by(w, table, A, 1)))
    })?;
    // one for every profile stays, whatever import it notes
    assert_eq!(gone, [Ok(1), Ok(1), Ok(1), Ok(0)]);
    assert_eq!(ids(&db, "labmaps")?, [2, 3, 4, 5, 6]);
    assert_eq!(ids(&db, "unit_choices")?, [2, 3, 4]);
    assert!(ids(&db, "csv_maps")?.is_empty());
    assert_eq!(ids(&db, "same_results")?, [1]);
    Ok(())
}

#[test]
fn a_profile_s_own_matches_and_old_changes_go() -> Made<()> {
    let (store, db) = open("own")?;
    write(&store, |w| {
        assert_eq!(labs::forget_labmaps_of(w, A)?, 3);
        assert_eq!(labs::forget_changes_before(w, A, 10)?, 1);
        Ok(())
    })?;
    assert_eq!(ids(&db, "labmaps")?, [2, 4, 5]);
    // not one that moved a series, nor another's
    assert_eq!(ids(&db, "labmap_changes")?, [2, 3, 4]);
    Ok(())
}

#[test]
fn a_number_passed_over_is_given_to_no_row() -> Made<()> {
    let (store, db) = open("passed")?;
    let seq = || -> Made<Vec<i64>> {
        let sql = "SELECT seq FROM sqlite_sequence WHERE name IN ('csv_maps', 'unit_choices') ORDER BY name";
        let mut all = db.prepare(sql)?;
        let found = all.query_map([], |row| row.get(0))?;
        Ok(found.collect::<Result<_, _>>()?)
    };
    assert_eq!(seq()?, [1, 4]);
    write(&store, |w| labs::pass_number(w, Hashed::UnitChoices))?;
    assert_eq!(seq()?, [1, 5]);
    Ok(())
}
