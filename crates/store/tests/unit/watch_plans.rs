//! How SQLite goes about the statements that delete by id: by the key where there is one, else in one pass over the
//! table, whatever the number of ids

use rusqlite::Connection;

use super::{CYCLE_GONE, GLUCOSE_GONE, GONE, READING, SERIES};
use crate::error::StoreError;
use crate::watchdb::make_tables;

/// The steps of a statement's plan
fn plan(db: &Connection, sql: &str) -> Result<Vec<String>, StoreError> {
    let mut asked = db.prepare(&format!("EXPLAIN QUERY PLAN {sql}"))?;
    let mut rows = asked.raw_query();
    let mut steps = Vec::new();
    while let Some(row) = rows.next()? {
        steps.push(row.get(3)?);
    }
    Ok(steps)
}

#[test]
fn a_reading_and_its_series_are_found_by_both_parts_of_the_key() -> Result<(), StoreError> {
    let db = Connection::open_in_memory()?;
    make_tables(&db, true)?;
    for (sql, by) in [
        (READING, "(type=? AND uuid=?)"),
        (SERIES, "(type=? AND uuid>? AND uuid<?)"),
    ] {
        let steps = plan(&db, sql)?;
        let found = steps
            .iter()
            .any(|step| step.starts_with("SEARCH samples") && step.ends_with(by));
        assert!(found, "{steps:?}");
    }
    Ok(())
}

#[test]
fn the_ids_of_an_upload_are_all_deleted_in_one_pass() -> Result<(), StoreError> {
    let db = Connection::open_in_memory()?;
    make_tables(&db, true)?;
    db.execute_batch(GONE)?;
    for (sql, table) in [(GLUCOSE_GONE, "glucose"), (CYCLE_GONE, "cycle")] {
        let steps = plan(&db, sql)?;
        let of_the_table = steps
            .iter()
            .filter(|step| step.split(' ').nth(1) == Some(table));
        assert_eq!(of_the_table.count(), 1, "{steps:?}");
        // the ids are gathered once, not once a row
        assert!(
            !steps.iter().any(|step| step.contains("CORRELATED")),
            "{steps:?}"
        );
    }
    Ok(())
}
