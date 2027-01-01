//! A backup's database may have any number of things in its schema: none of it is built past what ours takes

mod measured;

use std::error::Error;
use std::fs;

use rusqlite::Connection;
use store::backup::Now;
use store::backup::check::{Problem, check};
use store::backup::create::{What, create};
use store::backup::read::{Limits, verify};
use store::files::Folder;
use vault::key::Keyring;

use measured::{measured, new_install};

const MB: u64 = 1 << 20;

#[test]
fn a_schema_far_larger_than_ours_is_not_built() -> Result<(), Box<dyn Error>> {
    let (data, store) = new_install("memory_schema")?;
    {
        // each under the longest that is read of one
        let list = vec!["1"; 1900].join(",");
        let db = Connection::open(data.join("sanguity.db"))?;
        db.execute_batch("BEGIN")?;
        for number in 0..3000 {
            db.execute_batch(&format!(
                "CREATE VIEW v{number} AS SELECT 1 WHERE 1 IN ({list})"
            ))?;
        }
        db.execute_batch("COMMIT")?;
    }
    let to = data.join("backups");
    let now = Now {
        at: 1_794_744_000,
        offset: 0,
    };
    let (what, limits) = (What::default(), Limits::server());
    let made = create(&store, &to, &what, now, &limits, &mut |_, _| {})?;
    drop(store);
    let key = concat!(env!("CARGO_MANIFEST_DIR"), "/tests/data/recorded/key");
    let ring = Keyring::parse(&fs::read(key)?)?;

    let (report, _, added) = measured(|| {
        let backup = verify(&to.join(&made.name), &ring, &limits)?;
        Ok(check(&backup, &Folder::new(&data)))
    })?;
    assert_eq!(report.problems, [Problem::DatabaseUnreadable]);
    assert!(added < 48 * MB, "{} MB", added / MB);
    fs::remove_dir_all(&data)?;
    Ok(())
}
