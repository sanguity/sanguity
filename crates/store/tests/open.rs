//! What a connection is set to before it is used

use std::error::Error;
use std::time::Duration;

use rusqlite::Connection;
use store::error::StoreError;
use store::open::every_connection;

#[test]
fn secure_delete_and_foreign_keys_are_on() -> Result<(), Box<dyn Error>> {
    let db = Connection::open_in_memory()?;
    // as another build of SQLite would have them
    db.execute_batch("PRAGMA foreign_keys=OFF; PRAGMA secure_delete=OFF")?;
    every_connection(&db, Duration::from_secs(10))?;
    let is =
        |pragma: &str| db.query_row(&format!("PRAGMA {pragma}"), [], |row| row.get::<_, i64>(0));
    assert_eq!(is("foreign_keys")?, 1);
    assert_eq!(is("secure_delete")?, 1);
    assert_eq!(is("busy_timeout")?, 10_000);
    every_connection(&db, Duration::from_secs(30))?;
    assert_eq!(is("busy_timeout")?, 30_000);
    Ok(())
}

#[test]
fn a_connection_that_cant_be_set_is_an_error() -> Result<(), Box<dyn Error>> {
    let db = Connection::open_in_memory()?;
    // inside a transaction SQLite leaves foreign keys as they are, and says nothing
    db.execute_batch("PRAGMA foreign_keys=OFF; BEGIN")?;
    // SQLITE_MISUSE
    assert_eq!(
        every_connection(&db, Duration::from_secs(10)),
        Err(StoreError::Sql { code: 21 })
    );
    Ok(())
}

#[test]
fn a_wait_too_long_for_sqlite_is_the_longest_it_takes() -> Result<(), Box<dyn Error>> {
    let db = Connection::open_in_memory()?;
    for wait in [Duration::from_millis(1 << 31), Duration::MAX] {
        every_connection(&db, wait)?;
        let held: i64 = db.query_row("PRAGMA busy_timeout", [], |row| row.get(0))?;
        assert_eq!(held, i64::from(i32::MAX));
    }
    Ok(())
}
