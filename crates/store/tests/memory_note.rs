//! A set-aside note longer than is read is not parsed at a start, which would take many times its length

mod measured;

use std::error::Error;
use std::fs;

use rusqlite::Connection;
use store::error::StoreError;
use store::gate::enter;
use store::open::{Options, Store};
use store::reseal::reseal;
use store::schema::Version;
use vault::key::Keyring;

use measured::{measured, new_install};

const MB: u64 = 1 << 20;

#[test]
fn a_start_leaves_a_long_set_aside_note_unparsed() -> Result<(), Box<dyn Error>> {
    let (data, store) = new_install("memory_note")?;
    drop(store);
    // of fewer values than are refused to be parsed
    let list = format!("[{}]", vec![r#"{"f":"a"}"#; 600_000].join(","));
    Connection::open(data.join("sanguity.db"))?.execute(
        "INSERT INTO meta(k, v) VALUES('cycle_refused_unread', ?1)",
        [&list],
    )?;
    drop(list);
    let key = fs::read(concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/tests/data/recorded/key"
    ))?;

    let (done, _, added) = measured(|| {
        let passed = enter(&data, Some(&Keyring::parse(&key)?)).map_err(StoreError::from)?;
        let keys = Keyring::parse(&key)?;
        let store = Store::open(passed, keys, Options::server(0, Version::FIRST))?;
        Ok(reseal(&store, &data.join("build"), |_| {})?)
    })?;
    assert_eq!(done.left, 1);
    assert!(added < 64 * MB, "{} MB", added / MB);
    fs::remove_dir_all(&data)?;
    Ok(())
}
