//! As `memory_schema_wide`, for a watch receiver's database, which is read when a backup is made and when it is
//! checked

mod again;
mod crowded;
mod measured;

use std::error::Error;
use std::fs;

use rusqlite::Connection;
use store::backup::check::Problem;
use store::backup::create::{Receiver, What};
use vault::seal::seal;

use crowded::{MB, as_the_check, checked, crowd, recorded_keys};
use measured::new_install;

#[test]
fn many_wide_statements_of_a_receivers_are_not_built() -> Result<(), Box<dyn Error>> {
    if as_the_check()? {
        return Ok(());
    }
    let ring = recorded_keys()?;
    let (data, store) = new_install("memory_schema_receiver")?;
    let made = data.join("made.db");
    Connection::open(&made)?.execute_batch("CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT)")?;
    crowd(&made, 900)?;
    let slot = data.join("watch/profiles/1");
    fs::create_dir_all(&slot)?;
    fs::write(
        slot.join("watch.db"),
        seal(ring.current(), &fs::read(&made)?)?,
    )?;
    let what = What {
        watch: Some(Receiver {
            folder: data.join("watch"),
            slots: vec!["1".to_owned()],
        }),
        ..What::default()
    };
    let (problems, added) = checked(
        "many_wide_statements_of_a_receivers_are_not_built",
        &data,
        &store,
        &what,
    )?;
    drop(store);
    assert!(added < 48 * MB, "{} MB", added / MB);
    let slot = "1".to_owned();
    assert_eq!(
        problems,
        format!("{:?}", [Problem::WatchUnreadable { slot }])
    );
    fs::remove_dir_all(&data)?;
    Ok(())
}
