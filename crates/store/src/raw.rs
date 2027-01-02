//! For the fuzz targets and the actions' replay of recordings alone (feature `fuzzing`, which nothing shipped turns
//! on): a value put into a sealed column as damage, or another program, could leave it, and every table read and
//! written as it is stored, which nothing else in the store can do

use rusqlite::types::{Value, ValueRef};
use rusqlite::{params, params_from_iter};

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
pub fn read(store: &Store) -> Result<Vec<(String, Vec<Cells>)>, StoreError> {
    store.read(|read| {
        let mut named = read.db.prepare(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND \
             (name NOT LIKE 'sqlite\\_%' ESCAPE '\\' OR name = 'sqlite_sequence') ORDER BY name",
        )?;
        let names = named
            .query_map([], |row| row.get::<_, String>(0))?
            .collect::<Result<Vec<_>, _>>()?;
        let mut tables = Vec::new();
        for table in names {
            // a table without row ids is in its key's order
            let mut all = read
                .db
                .prepare(&format!("SELECT * FROM \"{table}\" ORDER BY rowid"))
                .or_else(|_| read.db.prepare(&format!("SELECT * FROM \"{table}\"")))?;
            let columns: Vec<String> = all.column_names().map(str::to_owned).collect();
            let mut found = all.query([])?;
            let mut rows = Vec::new();
            while let Some(row) = found.next()? {
                let mut cells = Vec::new();
                for (at, column) in columns.iter().enumerate() {
                    let cell = match row.get_ref(at)? {
                        ValueRef::Null => Cell::Null,
                        ValueRef::Integer(n) => Cell::Int(n),
                        ValueRef::Real(x) => Cell::Real(x),
                        ValueRef::Text(text) => {
                            Cell::Text(String::from_utf8_lossy(text).into_owned())
                        }
                        ValueRef::Blob(bytes) => Cell::Blob(bytes.to_vec()),
                    };
                    cells.push((column.clone(), cell));
                }
                rows.push(cells);
            }
            tables.push((table, rows));
        }
        Ok(tables)
    })
}

fn bound(cell: &Cell) -> Value {
    match cell {
        Cell::Null => Value::Null,
        Cell::Int(n) => Value::Integer(*n),
        Cell::Real(x) => Value::Real(*x),
        Cell::Text(text) => Value::Text(text.clone()),
        Cell::Blob(bytes) => Value::Blob(bytes.clone()),
    }
}

/// `"name" = ?`, or `IS`, for each of `cells`, joined
fn each(cells: &Cells, is: &str, join: &str) -> String {
    let each: Vec<String> = cells
        .iter()
        .map(|(name, _)| format!("\"{name}\" {is} ?"))
        .collect();
    each.join(join)
}

/// Makes the changes in one write, what points at a row asked only once all are made. Where a row that one names to
/// change or remove isn't there before the first, that is an error and none is made: one removed with another's is not
pub fn change(store: &Store, changes: &[Change]) -> Result<(), StoreError> {
    store.write(
        |_| Ok::<_, StoreError>(()),
        |write| {
            let db = write.db()?;
            db.execute_batch("PRAGMA defer_foreign_keys = ON")?;
            for change in changes {
                let (Change::Update { table, key, .. } | Change::Delete { table, key }) = change
                else {
                    continue;
                };
                let sql = format!(
                    "SELECT EXISTS(SELECT 1 FROM \"{table}\" WHERE {})",
                    each(key, "IS", " AND ")
                );
                let named = params_from_iter(key.iter().map(|(_, cell)| bound(cell)));
                if !db.query_row(&sql, named, |row| row.get::<_, bool>(0))? {
                    return Err(StoreError::Constraint);
                }
            }
            for change in changes {
                let (sql, cells): (String, Vec<&Cell>) = match change {
                    Change::Insert { table, cells } => {
                        let names: Vec<String> = cells
                            .iter()
                            .map(|(name, _)| format!("\"{name}\""))
                            .collect();
                        let marks = vec!["?"; cells.len()].join(", ");
                        let sql = format!(
                            "INSERT INTO \"{table}\"({}) VALUES({marks})",
                            names.join(", ")
                        );
                        (sql, cells.iter().map(|(_, cell)| cell).collect())
                    }
                    Change::Update { table, key, cells } => {
                        let sql = format!(
                            "UPDATE \"{table}\" SET {} WHERE {}",
                            each(cells, "=", ", "),
                            each(key, "IS", " AND ")
                        );
                        (sql, cells.iter().chain(key).map(|(_, cell)| cell).collect())
                    }
                    Change::Delete { table, key } => {
                        let sql =
                            format!("DELETE FROM \"{table}\" WHERE {}", each(key, "IS", " AND "));
                        (sql, key.iter().map(|(_, cell)| cell).collect())
                    }
                };
                db.execute(&sql, params_from_iter(cells.into_iter().map(bound)))?;
            }
            Ok::<_, StoreError>(())
        },
    )?;
    Ok(())
}

/// Runs `sql` in one write as it is: what damage or another program could leave
pub fn run(store: &Store, sql: &str) -> Result<(), StoreError> {
    store.write(
        |_| Ok::<_, StoreError>(()),
        |write| Ok::<_, StoreError>(write.db()?.execute_batch(sql)?),
    )?;
    Ok(())
}

/// Makes `index` of the schema `sql`, its entries left as they are
fn declared(store: &Store, index: &str, sql: &str) -> Result<(), StoreError> {
    store.write(
        |_| Ok::<_, StoreError>(()),
        |write| {
            let db = write.db()?;
            let version: i64 = db.query_row("PRAGMA schema_version", [], |row| row.get(0))?;
            db.execute_batch("PRAGMA writable_schema = ON")?;
            db.execute(
                "UPDATE sqlite_schema SET sql = ?1 WHERE name = ?2",
                [sql, index],
            )?;
            let version = version.checked_add(1).ok_or(StoreError::Full)?;
            db.execute_batch(&format!(
                "PRAGMA schema_version = {version}; PRAGMA writable_schema = RESET"
            ))?;
            Ok::<_, StoreError>(())
        },
    )?;
    Ok(())
}

/// Runs `rows` while `index` is taken for one over no row, so that it lacks what they write once it is as it was.
/// `Constraint` where it lacks nothing then
pub fn lacking<E: From<StoreError>>(
    store: &Store,
    index: &str,
    rows: impl FnOnce() -> Result<(), E>,
) -> Result<(), E> {
    let was: String = store.read(|read| {
        Ok::<_, StoreError>(read.db.query_row(
            "SELECT sql FROM sqlite_schema WHERE name = ?1",
            [index],
            |row| row.get(0),
        )?)
    })?;
    declared(store, index, &format!("{was} WHERE 0"))?;
    rows()?;
    declared(store, index, &was)?;
    let said: String = store.read(|read| {
        Ok::<_, StoreError>(
            read.db
                .query_row("PRAGMA integrity_check", [], |row| row.get(0))?,
        )
    })?;
    if said == "ok" {
        return Err(StoreError::Constraint.into());
    }
    Ok(())
}

/// The statement that made `name` of the schema
fn statement(store: &Store, name: &str) -> Result<String, StoreError> {
    store.read(|read| {
        Ok(read.db.query_row(
            "SELECT sql FROM sqlite_schema WHERE name = ?1",
            [name],
            |row| row.get(0),
        )?)
    })
}

/// Gives each of the two indexes the other's pages
fn swapped(store: &Store, one: &str, other: &str) -> Result<(), StoreError> {
    store.write(
        |_| Ok::<_, StoreError>(()),
        |write| {
            let db = write.db()?;
            let version: i64 = db.query_row("PRAGMA schema_version", [], |row| row.get(0))?;
            let page = |name: &str| {
                db.query_row(
                    "SELECT rootpage FROM sqlite_schema WHERE name = ?1",
                    [name],
                    |row| row.get::<_, i64>(0),
                )
            };
            let (first, second) = (page(one)?, page(other)?);
            db.execute_batch("PRAGMA writable_schema = ON")?;
            for (name, root) in [(one, second), (other, first)] {
                db.execute(
                    "UPDATE sqlite_schema SET rootpage = ?1 WHERE name = ?2",
                    params![root, name],
                )?;
            }
            let version = version.checked_add(1).ok_or(StoreError::Full)?;
            db.execute_batch(&format!(
                "PRAGMA schema_version = {version}; PRAGMA writable_schema = RESET"
            ))?;
            Ok::<_, StoreError>(())
        },
    )?;
    Ok(())
}

/// Runs `rows`, and then leaves `index` of `table` as it was before them: it lacks what they wrote and still names what
/// they removed. `columns` are the index's, as a `CREATE INDEX` lists them. A key's own index can be named, which
/// [`lacking`] can't
pub fn as_it_was<E: From<StoreError>>(
    store: &Store,
    table: &str,
    columns: &str,
    index: &str,
    rows: impl FnOnce() -> Result<(), E>,
) -> Result<(), E> {
    const SPARE: &str = "raw_spare";
    run(
        store,
        &format!("CREATE INDEX {SPARE} ON {table}({columns})"),
    )?;
    let made = statement(store, SPARE)?;
    declared(store, SPARE, &format!("{made} WHERE 0"))?;
    rows()?;
    swapped(store, index, SPARE)?;
    run(store, &format!("DROP INDEX {SPARE}"))?;
    Ok(())
}

/// Whether every index matches its table
pub fn sound(store: &Store) -> Result<bool, StoreError> {
    let said: String = store.read(|read| {
        Ok::<_, StoreError>(
            read.db
                .query_row("PRAGMA integrity_check", [], |row| row.get(0))?,
        )
    })?;
    Ok(said == "ok")
}
