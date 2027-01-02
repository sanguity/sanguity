//! A database's file may say how much of it SQLite is to keep: no connection takes its word

mod measured;

use std::error::Error;
use std::fs;

use rusqlite::Connection;
use store::backup::Now;
use store::backup::check::check;
use store::backup::create::{What, create};
use store::backup::read::{Limits, verify};
use store::error::StoreError;
use store::gate::enter;
use store::open::{Options, Store};
use store::reseal::reseal;
use store::schema::Version;
use vault::key::Keyring;

use measured::{measured, new_install};

const MB: u64 = 1 << 20;

#[test]
fn a_database_that_asks_to_be_held_whole_is_not() -> Result<(), Box<dyn Error>> {
    let (data, store) = new_install("memory_cache")?;
    {
        let db = Connection::open(data.join("sanguity.db"))?;
        db.execute_batch("PRAGMA default_cache_size = 2147483647")?;
        let mut insert = db.prepare(
            "INSERT INTO activity(at, actor, action, ip) VALUES(0, 'made up', 'made.up', ?1)",
        )?;
        let long = "x".repeat(1 << 16);
        for _ in 0..(56 * 16) {
            insert.execute([&long])?;
        }
    }
    let to = data.join("backups");
    let now = Now {
        at: 1_794_744_000,
        offset: 0,
    };
    let (what, limits) = (What::default(), Limits::server());
    let made = create(&store, &to, &what, now, &limits, &mut |_, _| {})?;
    drop(store);
    let key = fs::read(concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/tests/data/recorded/key"
    ))?;
    let ring = Keyring::parse(&key)?;

    let (report, _, added) = measured(|| {
        let backup = verify(&to.join(&made.name), &ring, &limits)?;
        Ok(check(&backup, &store::files::Folder::new(&data)))
    })?;
    assert!(report.ok, "{:?}", report.problems);
    assert!(added < 32 * MB, "a check took {} MB", added / MB);

    let ((), _, added) = measured(|| {
        let passed = enter(&data, Some(&Keyring::parse(&key)?)).map_err(StoreError::from)?;
        let keys = Keyring::parse(&key)?;
        let store = Store::open(passed, keys, Options::server(0, Version::FIRST))?;
        let _done = reseal(&store, &data.join("build"), |_| {})?;
        Ok(())
    })?;
    assert!(added < 32 * MB, "a start took {} MB", added / MB);
    fs::remove_dir_all(&data)?;
    Ok(())
}
