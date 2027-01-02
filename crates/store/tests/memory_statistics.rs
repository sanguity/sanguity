//! SQLite holds every row of a database's statistics: a backup's are not loaded past what its schema is given

mod measured;

use std::error::Error;
use std::fs;

use rusqlite::Connection;
use store::backup::Now;
use store::backup::check::check;
use store::backup::create::{What, create};
use store::backup::read::{Limits, verify};
use store::files::Folder;
use vault::key::Keyring;

use measured::{measured, new_install};

const MB: u64 = 1 << 20;

#[test]
fn statistics_of_any_number_of_rows_are_not_held() -> Result<(), Box<dyn Error>> {
    let (data, store) = new_install("memory_statistics")?;
    Connection::open(data.join("sanguity.db"))?.execute_batch(
        "ANALYZE;
         WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 300000)
         INSERT INTO sqlite_stat4 SELECT 'activity', 'activity_profile', '1 1', '0 0', '0 0', x'030101' FROM n;",
    )?;
    let to = data.join("backups");
    let now = Now {
        at: 1_794_744_000,
        offset: 0,
    };
    let (what, limits) = (What::default(), Limits::server());
    let made = create(&store, &to, &what, now, &limits, &mut |_, _| {})?;
    drop(store);
    // only the backup keeps them: a check also opens the install's own database, to count its rows
    Connection::open(data.join("sanguity.db"))?
        .execute_batch("DROP TABLE sqlite_stat1; DROP TABLE sqlite_stat4; VACUUM")?;
    let key = concat!(env!("CARGO_MANIFEST_DIR"), "/tests/data/recorded/key");
    let ring = Keyring::parse(&fs::read(key)?)?;

    let (report, _, added) = measured(|| {
        let backup = verify(&to.join(&made.name), &ring, &limits)?;
        Ok(check(&backup, &Folder::new(&data)))
    })?;
    assert!(report.ok, "{:?}", report.problems);
    assert!(added < 16 * MB, "{} MB", added / MB);
    fs::remove_dir_all(&data)?;
    Ok(())
}
