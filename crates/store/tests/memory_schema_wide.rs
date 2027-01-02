//! A backup's database may have statements of any shape in its schema, each of which takes many times its length to
//! be read: what they take together stays small

mod again;
mod crowded;
mod measured;

use std::error::Error;
use std::fs;

use store::backup::check::Problem;
use store::backup::create::What;

use crowded::{MB, as_the_check, checked, crowd};
use measured::new_install;

#[test]
fn many_wide_statements_of_a_backups_are_not_built() -> Result<(), Box<dyn Error>> {
    if as_the_check()? {
        return Ok(());
    }
    let (data, store) = new_install("memory_schema_wide")?;
    crowd(&data.join("sanguity.db"), 600)?;
    let (problems, added) = checked(
        "many_wide_statements_of_a_backups_are_not_built",
        &data,
        &store,
        &What::default(),
    )?;
    drop(store);
    assert!(added < 48 * MB, "{} MB", added / MB);
    assert_eq!(problems, format!("{:?}", [Problem::DatabaseUnreadable]));
    fs::remove_dir_all(&data)?;
    Ok(())
}
