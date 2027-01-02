//! A copy there is no room for, as it is made and as it is written

use std::error::Error;
use std::fs;
use std::path::Path;

use vault::key::Keyring;

use super::*;
use crate::gate::enter;

type Done = Result<(), Box<dyn Error>>;

fn opened(test: &str) -> Result<Store, Box<dyn Error>> {
    let data = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../target/tmp/unit-copy")
        .join(test);
    if data.exists() {
        fs::remove_dir_all(&data)?;
    }
    fs::create_dir_all(&data)?;
    let key = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/data/recorded/key");
    let keys = Keyring::parse(&fs::read(key)?)?;
    let passed = enter(&data, None).map_err(StoreError::from)?;
    Ok(Store::open(
        passed,
        keys,
        Options::server(0, Version::FIRST),
    )?)
}

fn fill(w: &Write<'_>) -> Result<(), StoreError> {
    let db = w.db()?;
    let pages: i64 = db.query_row("PRAGMA page_count", [], |row| row.get(0))?;
    db.query_row(
        &format!("PRAGMA max_page_count = {}", pages + 2),
        [],
        |_| Ok(()),
    )?;
    w.meta_set("made", Some(&"x".repeat(1 << 20)))
}

#[test]
fn no_room_for_a_copy_is_said() -> Done {
    let store = opened("full")?;
    COPY_PAGES.set(Some(2));
    let made = store.copied().map(drop);
    COPY_PAGES.set(None);
    assert_eq!(made, Err(StoreError::Full));

    let mut copy = store.copied()?;
    let ok = |_: &Read<'_>| Ok::<_, StoreError>(());
    assert_eq!(copy.write(ok, fill), Err(StoreError::Full));
    // what goes on after the failure is not taken as tried
    let passed_over = copy.write(ok, |w| {
        assert_eq!(fill(w), Err(StoreError::Full));
        Ok(())
    });
    assert!(passed_over.is_err());
    // and the copy is read as it was made
    assert_eq!(copy.read(|r| r.meta("made"))?, None);
    Ok(())
}

#[test]
fn a_copy_is_read_only_again_after_every_write() -> Done {
    let store = opened("read_only")?;
    let mut copy = store.copied()?;
    let ok = |_: &Read<'_>| Ok::<_, StoreError>(());
    let read_only = |copy: &Copy| -> Result<i64, StoreError> {
        Ok(copy
            .db
            .pragma_query_value(None, "query_only", |row| row.get(0))?)
    };
    copy.write(ok, |_| Ok(()))?;
    assert_eq!(read_only(&copy)?, 1);
    let failed = copy.write(ok, |_| Err::<(), _>(StoreError::Busy));
    assert_eq!((failed, read_only(&copy)?), (Err(StoreError::Busy), 1));
    let panicked = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
        copy.write(ok, |_| -> Result<(), StoreError> { panic!("made up") })
    }));
    assert!(panicked.is_err());
    assert_eq!(read_only(&copy)?, 1);
    Ok(())
}
