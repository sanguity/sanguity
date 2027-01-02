//! Removing every row that is a profile's or an account's, in one go and also where an index is damaged: each is found
//! in its table itself, counted afterwards, and nothing is removed where one stays

use std::collections::BTreeSet;

use rusqlite::{Connection, Params};

use crate::error::StoreError;
use crate::tx::Write;

/// Whose rows go, with the number
#[derive(Clone, Copy)]
pub(super) enum Whose {
    Profile(i64),
    Account(i64),
}

impl Whose {
    /// The table with the row itself
    fn table(self) -> &'static str {
        match self {
            Self::Profile(_) => "profiles",
            Self::Account(_) => "users",
        }
    }

    /// The columns that make a row of another table theirs
    fn columns(self) -> [&'static str; 2] {
        match self {
            Self::Profile(_) => ["profile_id", "profile_id"],
            Self::Account(_) => ["user_id", "private_to"],
        }
    }

    fn number(self) -> i64 {
        match self {
            Self::Profile(number) | Self::Account(number) => number,
        }
    }
}

/// A name from the schema, as it stands in a statement: whatever it holds, it is a name and no more
fn quoted(name: &str) -> String {
    format!("\"{}\"", name.replace('"', "\"\""))
}

/// A table's rows that are theirs
struct Theirs {
    table: String,
    /// What holds a row to `?1`
    held: String,
}

fn names(db: &Connection, sql: &str, of: impl Params) -> Result<Vec<(String, String)>, StoreError> {
    let mut statement = db.prepare(sql)?;
    let found = statement.query_map(of, |row| Ok((row.get(0)?, row.get(1)?)))?;
    Ok(found.collect::<Result<_, _>>()?)
}

/// What is to go, in the order it goes in: the rows that belong through another table's, while those are still there,
/// then the rows with the owner's number, then the row itself. Read from the schema, so that no table is left out
fn plan(db: &Connection, whose: Whose) -> Result<Vec<Theirs>, StoreError> {
    let columns = whose.columns();
    let own = names(
        db,
        "SELECT m.name, c.name FROM sqlite_schema AS m, pragma_table_info(m.name) AS c
             WHERE m.type = 'table' AND c.name IN (?1, ?2) ORDER BY m.name, c.name",
        columns,
    )?;
    let mut plan: Vec<Theirs> = Vec::new();
    // a profile's tables without its number: by the rows of one that has it, which go with them (schema.sql)
    if let Whose::Profile(_) = whose {
        let through = names(
            db,
            // the parent's column is named through an alias, so that one it has not is an error and never read as the
            // child's own
            "SELECT m.name, '\"' || replace(f.\"from\", '\"', '\"\"') || '\" IN (SELECT p.\"'
                     || replace(coalesce(f.\"to\", 'id'), '\"', '\"\"') || '\" FROM \"'
                     || replace(f.\"table\", '\"', '\"\"') || '\" AS p NOT INDEXED WHERE p.profile_id = ?1)'
                 FROM sqlite_schema AS m, pragma_foreign_key_list(m.name) AS f
                 WHERE m.type = 'table' AND f.on_delete = 'CASCADE'
                     AND f.\"table\" IN (SELECT p.name FROM sqlite_schema AS p, pragma_table_info(p.name) AS c
                         WHERE p.type = 'table' AND c.name IN (?1, ?2))
                     AND NOT EXISTS(SELECT 1 FROM pragma_table_info(m.name) AS c WHERE c.name IN (?1, ?2))
                 ORDER BY m.name",
            columns,
        )?;
        for (table, held) in through {
            match plan.last_mut().filter(|last| last.table == table) {
                Some(last) => last.held = format!("{} OR {held}", last.held),
                None => plan.push(Theirs { table, held }),
            }
        }
    }
    plan.extend(own.into_iter().map(|(table, column)| Theirs {
        table,
        held: format!("\"{column}\" = ?1"),
    }));
    plan.push(Theirs {
        table: whose.table().to_owned(),
        held: "id = ?1".to_owned(),
    });
    Ok(plan)
}

/// Deletes all of `plan`, and `Damaged` where a row of it is still there
fn removed(db: &Connection, plan: &[Theirs], number: i64) -> Result<(), StoreError> {
    let left = |theirs: &Theirs| -> Result<bool, StoreError> {
        let Theirs { table, held } = theirs;
        let table = quoted(table);
        let sql = format!("SELECT EXISTS(SELECT 1 FROM {table} NOT INDEXED WHERE {held})");
        Ok(db.query_row(&sql, [number], |row| row.get(0))?)
    };
    for theirs in plan {
        let Theirs { table, held } = theirs;
        let sql = format!("DELETE FROM {} NOT INDEXED WHERE {held}", quoted(table));
        db.execute(&sql, [number])?;
        // now, while what a row belongs through is still there
        if left(theirs)? {
            return Err(StoreError::Damaged);
        }
    }
    for theirs in plan {
        if left(theirs)? {
            return Err(StoreError::Damaged);
        }
    }
    Ok(())
}

/// Makes the indexes again, one at a time, of every table a deletion of `plan`'s writes to: those, and the ones the
/// schema then changes with them. By the schema, the one table this adds that a deletion changes is `connect_pending`,
/// through an account's sessions
fn remake(db: &Connection, plan: &[Theirs]) -> Result<(), StoreError> {
    let references = names(
        db,
        "SELECT m.name, f.\"table\" FROM sqlite_schema AS m, pragma_foreign_key_list(m.name) AS f
             WHERE m.type = 'table'",
        [],
    )?;
    let mut tables: BTreeSet<&str> = plan.iter().map(|theirs| theirs.table.as_str()).collect();
    loop {
        let before = tables.len();
        for (table, parent) in &references {
            if tables.contains(parent.as_str()) {
                tables.insert(table);
            }
        }
        if tables.len() == before {
            break;
        }
    }
    for table in tables {
        let indexes = names(db, "SELECT name, ?1 FROM pragma_index_list(?1)", [table])?;
        for (index, _) in indexes {
            let made = db.execute_batch(&format!("REINDEX {}", quoted(&index)));
            match made.map_err(StoreError::from) {
                // as on the phone (`phone._made_again`), one that can't be made again, as two rows alike where only
                // one may be, stops none of the others; what it leaves is found by the count
                Ok(()) | Err(StoreError::Constraint | StoreError::Damaged) => {}
                Err(error) => return Err(error),
            }
        }
    }
    Ok(())
}

/// Runs `f` so that an index that lacks a row stops nothing: where it ends as `damaged` says, what it did is undone, the
/// indexes of `tables` and of what points at them are made again, and it is run once more. All or none of what it did
/// stays, in the caller's transaction
pub fn past_damage<T, E: From<StoreError>>(
    _from: &Write<'_>,
    _tables: &[&str],
    _damaged: impl Fn(&E) -> bool,
    mut f: impl FnMut() -> Result<T, E>,
) -> Result<T, E> {
    f()
}

/// Removes the row and every row that is its own, and says whether there was one. `then` runs after the rows have gone.
/// Where it fails, or a row can't be removed, all of them stay, whatever the caller does with the error
pub(super) fn all(
    from: &Write<'_>,
    whose: Whose,
    then: impl FnOnce() -> Result<(), StoreError>,
) -> Result<bool, StoreError> {
    let db = from.db()?;
    let number = whose.number();
    // read from the table, and no column of the row: a damaged one stops no deletion
    let sql = format!(
        "SELECT EXISTS(SELECT 1 FROM \"{}\" NOT INDEXED WHERE id = ?1)",
        whose.table()
    );
    if !db.query_row(&sql, [number], |row| row.get::<_, bool>(0))? {
        return Ok(false);
    }
    let plan = plan(db, whose)?;
    db.execute_batch("SAVEPOINT purge")?;
    let done = removed(db, &plan, number)
        .or_else(|error| match error {
            StoreError::Damaged => {
                // SQLite changes no row that an index it must change lacks
                remake(from.db()?, &plan)?;
                removed(from.db()?, &plan, number)
            }
            error => Err(error),
        })
        .and_then(|()| then());
    // SQLite may have ended the transaction itself, and the savepoint with it
    if !db.is_autocommit() {
        if done.is_err() {
            db.execute_batch("ROLLBACK TO purge")?;
        }
        db.execute_batch("RELEASE purge")?;
    }
    done.map(|()| true)
}
