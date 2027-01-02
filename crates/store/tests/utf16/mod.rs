//! A database written again with its text in UTF-16, which Sanguity never writes

use std::error::Error;
use std::fs;
use std::path::Path;

use rusqlite::Connection;
use rusqlite::types::Value;

/// The database at `path`, closed by all, written again: the same tables, indexes, rows and version
pub fn in_utf16(path: &Path) -> Result<(), Box<dyn Error>> {
    let new = path.with_extension("utf16");
    let to = Connection::open(&new)?;
    to.execute_batch("PRAGMA encoding = 'UTF-16le'; PRAGMA foreign_keys = OFF")?;
    {
        let from = Connection::open(path)?;
        let mut statement = from.prepare(
            "SELECT type, name, sql FROM sqlite_master WHERE sql IS NOT NULL ORDER BY type <> 'table'",
        )?;
        let mut found = statement.query([])?;
        while let Some(object) = found.next()? {
            let (kind, name): (String, String) = (object.get(0)?, object.get(1)?);
            if name != "sqlite_sequence" {
                to.execute_batch(&object.get::<_, String>(2)?)?;
            }
            if kind == "table" {
                copy(&from, &to, &name)?;
            }
        }
        let version: i64 = from.pragma_query_value(None, "user_version", |row| row.get(0))?;
        to.pragma_update(None, "user_version", version)?;
    }
    drop(to);
    fs::rename(new, path)?;
    for beside in ["-wal", "-shm"] {
        let mut name = path.as_os_str().to_owned();
        name.push(beside);
        if Path::new(&name).exists() {
            fs::remove_file(name)?;
        }
    }
    Ok(())
}

fn copy(from: &Connection, to: &Connection, table: &str) -> Result<(), Box<dyn Error>> {
    if table == "sqlite_sequence" {
        to.execute_batch("DELETE FROM sqlite_sequence")?;
    }
    let mut statement = from.prepare(&format!("SELECT * FROM \"{table}\""))?;
    let width = statement.column_count();
    let marks = vec!["?"; width].join(", ");
    let mut insert = to.prepare(&format!("INSERT INTO \"{table}\" VALUES({marks})"))?;
    let mut found = statement.query([])?;
    while let Some(row) = found.next()? {
        let cells = (0..width)
            .map(|at| row.get::<_, Value>(at))
            .collect::<Result<Vec<_>, _>>()?;
        insert.execute(rusqlite::params_from_iter(cells))?;
    }
    Ok(())
}
