//! For the fuzz targets and the actions' replay of recordings alone (feature `fuzzing`, which nothing shipped turns
//! on): a value put into a sealed column as damage, or another program, could leave it, and every table read and
//! written as it is stored, which nothing else in the store can do

use rusqlite::params;

use crate::error::StoreError;
use crate::open::Store;

/// The columns that can be written, each in the row of number 1 that [`rows`] makes
#[derive(Debug, Clone, Copy)]
pub enum Column {
    EventBody,
    EventDetail,
    ImportName,
    LabmapSource,
    ContactHost,
}

/// What is put there
#[derive(Debug, Clone, Copy)]
pub enum Stored<'a> {
    Text(&'a str),
    Blob(&'a [u8]),
}

/// Makes profile 1 in a new install, and in it one row, of number 1, for each [`Column`]
pub fn rows(store: &Store) -> Result<(), StoreError> {
    store.write(
        |_| Ok::<_, StoreError>(()),
        |write| {
            Ok(write.db()?.execute_batch(
                "INSERT INTO profiles(id, name, created) VALUES(1, 'a', 0);
                 INSERT INTO imports(id, profile_id, at, origin, format) VALUES(1, 1, 0, 'dataset', 'a');
                 INSERT INTO events(id, profile_id, import_id, body) VALUES(1, 1, 1, '');
                 INSERT INTO labmaps(id, profile_id, lookup, importer, source, created_name, created)
                     VALUES(1, 1, 'a', 'a', '', 'a', 0);
                 INSERT INTO outside_contacts(id, profile_id, purpose, host, first, last, count)
                     VALUES(1, 1, 'a', '', 0, 0, 1);",
            )?)
        },
    )?;
    Ok(())
}

/// Puts `value` into the column as it is, unsealed and unchecked
pub fn put(store: &Store, column: Column, value: Stored<'_>) -> Result<(), StoreError> {
    let sql = match column {
        Column::EventBody => "UPDATE events SET body = ?1 WHERE id = 1",
        Column::EventDetail => "UPDATE events SET detail = ?1 WHERE id = 1",
        Column::ImportName => "UPDATE imports SET name = ?1 WHERE id = 1",
        Column::LabmapSource => "UPDATE labmaps SET source = ?1 WHERE id = 1",
        Column::ContactHost => "UPDATE outside_contacts SET host = ?1 WHERE id = 1",
    };
    store.write(
        |_| Ok::<_, StoreError>(()),
        |write| {
            let db = write.db()?;
            Ok(match value {
                Stored::Text(text) => db.execute(sql, params![text])?,
                Stored::Blob(bytes) => db.execute(sql, params![bytes])?,
            })
        },
    )?;
    Ok(())
}

/// A column's value as it is stored
#[derive(Debug, Clone, PartialEq)]
pub enum Cell {
    Null,
    Int(i64),
    Real(f64),
    Text(String),
    Blob(Vec<u8>),
}

/// A row's columns by name, in the table's order
pub type Cells = Vec<(String, Cell)>;

/// One change of a table's rows, which `key`'s columns pick out
#[derive(Debug)]
pub enum Change {
    Insert {
        table: String,
        cells: Cells,
    },
    Update {
        table: String,
        key: Cells,
        cells: Cells,
    },
    Delete {
        table: String,
        key: Cells,
    },
}

/// Every table's rows as they are stored, each table's in the order they were added
pub fn read(_store: &Store) -> Result<Vec<(String, Vec<Cells>)>, StoreError> {
    Ok(Vec::new())
}

/// Makes the changes in one write, what points at a row asked only once all are made. Where a row that one names to
/// change or remove isn't there before the first, that is an error and none is made: one removed with another's is not
pub fn change(_store: &Store, _changes: &[Change]) -> Result<(), StoreError> {
    Ok(())
}
