//! The connection the gate looks through takes no write, by either way of opening

use std::error::Error;
use std::fs;
use std::path::Path;

use rusqlite::Connection;

use super::quiet;

#[test]
fn nothing_is_written_through_it() -> Result<(), Box<dyn Error>> {
    let folder = Path::new(env!("CARGO_MANIFEST_DIR")).join("../target/tmp/unit-quiet");
    if folder.exists() {
        fs::remove_dir_all(&folder)?;
    }
    fs::create_dir_all(&folder)?;
    let path = fs::canonicalize(&folder)?.join("made-up.db");
    Connection::open(&path)?.execute_batch("PRAGMA journal_mode=WAL; CREATE TABLE a(b)")?;
    for wal_waits in [false, true] {
        let db = quiet(&path, wal_waits)?;
        assert!(
            db.execute_batch("CREATE TABLE c(d)").is_err(),
            "{wal_waits}"
        );
        assert!(db.execute_batch("INSERT INTO a VALUES(1)").is_err());
    }
    fs::remove_dir_all(&folder)?;
    Ok(())
}
