//! What is asked of the corrections beside a row by its number

use std::error::Error;
use std::fs;
use std::path::Path;

use rusqlite::Connection;
use store::error::StoreError;
use store::gate::enter;
use store::open::{Options, Store};
use store::rows::ProfileId;
use store::rows::records::{edits_of_action, newest_edit};
use store::schema::Version;
use vault::key::Keyring;

type Made<T> = Result<T, Box<dyn Error>>;

const ROWS: &str = "
    INSERT INTO profiles(id, name, created) VALUES(1, 'a', 0), (2, 'b', 0);
    INSERT INTO edits(id, profile_id, target, target_key, action, at) VALUES
        (3, 1, 'x', 'x', 'date', 0), (1, 1, 'y', 'x', 'date', 0), (2, 1, 'x', 'x', 'merge', 0), (7, 2, 'x', 'x', 'date', 0);";

fn open(test: &str) -> Made<(Store, Connection)> {
    let data = Path::new(env!("CARGO_TARGET_TMPDIR"))
        .join("rows_edits")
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
    Ok((store, other))
}

#[test]
fn a_profile_s_corrections_of_one_kind() -> Made<()> {
    let (store, db) = open("kind")?;
    db.execute_batch(ROWS)?;
    let found = store.read(|r| {
        let of = |profile, action| edits_of_action(r, ProfileId(profile), action);
        Ok::<_, StoreError>([
            of(1, "date")?,
            of(1, "merge")?,
            of(1, "hide")?,
            of(2, "date")?,
        ])
    })?;
    assert_eq!(found, [vec![1, 3], vec![2], vec![], vec![7]]);
    Ok(())
}

#[test]
fn the_newest_is_any_profile_s() -> Made<()> {
    let (store, db) = open("newest")?;
    let newest = || store.read(newest_edit);
    assert_eq!(newest()?, None);
    db.execute_batch(ROWS)?;
    assert_eq!(newest()?, Some(7));
    Ok(())
}
