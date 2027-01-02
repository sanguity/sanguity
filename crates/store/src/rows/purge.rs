//! Removing every row that is a profile's or an account's, in one go and also where an index is damaged: each is found
//! in its table itself, counted afterwards, and nothing is removed where one stays

use std::collections::BTreeSet;

use rusqlite::config::DbConfig;
use rusqlite::types::Value;
use rusqlite::{Connection, Params, params};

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

/// Makes the indexes again, one at a time, of every table a write to `written` changes: those, and the ones the
/// schema then changes with them. By the schema, the one table this adds that a deletion changes is `connect_pending`,
/// through an account's sessions. Says whether every one was made
fn remake<'a>(
    db: &Connection,
    written: impl IntoIterator<Item = &'a str>,
) -> Result<bool, StoreError> {
    let references = names(
        db,
        "SELECT m.name, f.\"table\" FROM sqlite_schema AS m, pragma_foreign_key_list(m.name) AS f
             WHERE m.type = 'table'",
        [],
    )?;
    let mut tables: BTreeSet<&str> = written.into_iter().collect();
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
    let mut all = true;
    for table in tables {
        let indexes = names(db, "SELECT name, ?1 FROM pragma_index_list(?1)", [table])?;
        for (index, _) in indexes {
            all &= made(db, &index)?;
        }
    }
    Ok(all)
}

/// Makes an index again, or each of a table's, and says whether it could
fn made(db: &Connection, name: &str) -> Result<bool, StoreError> {
    let done = db.execute_batch(&format!("REINDEX {}", quoted(name)));
    match done.map_err(StoreError::from) {
        Ok(()) => Ok(true),
        // as on the phone (`phone._made_again`), one that can't be made again, as two rows alike where only one may be,
        // stops none of the others; what it leaves is found by the count
        Err(StoreError::Constraint | StoreError::Damaged) => Ok(false),
        Err(error) => Err(error),
    }
}

/// A setting of the connection that is put back as this is dropped, so that a panic leaves it as it was too
struct PutBack<F: Fn()>(F);

impl<F: Fn()> Drop for PutBack<F> {
    fn drop(&mut self) {
        (self.0)();
    }
}

/// Runs `f` with a deletion let through where an index lacks the row's entry: SQLite refuses it otherwise, and for good
/// where two rows alike keep that index from being made again
fn let_through<T, E: From<StoreError>>(
    db: &Connection,
    f: impl FnOnce() -> Result<T, E>,
) -> Result<T, E> {
    let was: bool = db
        .query_row("PRAGMA writable_schema", [], |row| row.get(0))
        .map_err(StoreError::from)?;
    db.execute_batch("PRAGMA writable_schema = ON")
        .map_err(StoreError::from)?;
    let _back = PutBack(|| {
        if !was {
            db.execute_batch("PRAGMA writable_schema = OFF").ok(); // weakened: setting a flag fails on nothing kept
        }
    });
    f()
}

/// Runs `f` with the schema's triggers left alone: for a row that goes while another one stands for it
fn without_triggers<T>(
    db: &Connection,
    f: impl FnOnce() -> Result<T, StoreError>,
) -> Result<T, StoreError> {
    let were = db.db_config(DbConfig::SQLITE_DBCONFIG_ENABLE_TRIGGER)?;
    db.set_db_config(DbConfig::SQLITE_DBCONFIG_ENABLE_TRIGGER, false)?;
    let _back = PutBack(|| {
        let put = db.set_db_config(DbConfig::SQLITE_DBCONFIG_ENABLE_TRIGGER, were);
        put.ok(); // weakened: setting a flag fails on nothing kept
    });
    f()
}

/// Makes the rows of `table` that are one person's of one profile a single row: the first by `order` stays. Its primary
/// key lets there be one alone, and an index that lacks a row lets another be added
pub(super) fn one_of_each(from: &Write<'_>, table: &str, order: &str) -> Result<(), StoreError> {
    let db = from.db()?;
    let mut statement = db.prepare(&format!(
        "SELECT user_id, profile_id FROM {table} NOT INDEXED GROUP BY user_id, profile_id HAVING COUNT(*) > 1"
    ))?;
    let found = statement.query_map([], |row| Ok((row.get(0)?, row.get(1)?)))?;
    let alike = found.collect::<Result<Vec<(Value, Value)>, _>>()?;
    if alike.is_empty() {
        return Ok(());
    }
    let theirs = "user_id IS ?1 AND profile_id IS ?2";
    for (user, profile) in &alike {
        let kept: i64 = db.query_row(
            &format!(
                "SELECT rowid FROM {table} NOT INDEXED WHERE {theirs} ORDER BY {order} LIMIT 1"
            ),
            params![user, profile],
            |row| row.get(0),
        )?;
        let others = format!("DELETE FROM {table} NOT INDEXED WHERE {theirs} AND rowid <> ?3");
        without_triggers(db, || {
            let_through(
                db,
                || Ok(db.execute(&others, params![user, profile, kept])?),
            )
        })?;
    }
    remake(db, [table])?;
    let (pairs, table) = (alike.len(), table.to_owned());
    from.after_commit(move || {
        eprintln!(
            "Sanguity: {pairs} pair(s) of a person and a profile were in {table} more than once; one row of each stays."
        );
    });
    Ok(())
}

/// Runs `f` so that an index that lacks a row stops nothing, also with a second row alike beside that one: where it
/// ends as `damaged` says, what it did is undone, the indexes of `tables` and of what points at them are made again, and
/// it is run once more, its deletions let through. All or none of what it did stays, in the caller's transaction
pub fn past_damage<T, E: From<StoreError>>(
    from: &Write<'_>,
    tables: &[&str],
    damaged: impl Fn(&E) -> bool,
    mut f: impl FnMut() -> Result<T, E>,
) -> Result<T, E> {
    let done = together(from, &mut f);
    // SQLite may have ended the transaction itself
    if !done.as_ref().is_err_and(&damaged) || from.db()?.is_autocommit() {
        return done;
    }
    let db = from.db()?;
    let all = remake(db, tables.iter().copied())?;
    let done = let_through(db, || together(from, f));
    // one that two rows alike kept from being made can be, once they are gone
    if !all && done.is_ok() {
        remake(from.db()?, tables.iter().copied())?;
    }
    done
}

/// Runs `f`, all or none of what it wrote, whatever the caller does with an error
pub(super) fn together<T, E: From<StoreError>>(
    from: &Write<'_>,
    f: impl FnOnce() -> Result<T, E>,
) -> Result<T, E> {
    let db = from.db()?;
    db.execute_batch("SAVEPOINT purge")
        .map_err(StoreError::from)?;
    let done = f();
    // SQLite may have ended the transaction itself, and the savepoint with it
    if !db.is_autocommit() {
        if done.is_err() {
            db.execute_batch("ROLLBACK TO purge")
                .map_err(StoreError::from)?;
        }
        db.execute_batch("RELEASE purge")
            .map_err(StoreError::from)?;
    }
    done
}

/// Removes the rows with the profile's number from every table but those of `keep`, with what belongs through them;
/// the profile's own row stays. All or none, as [`all`]
pub(super) fn emptied(from: &Write<'_>, profile: i64, keep: &[&str]) -> Result<(), StoreError> {
    let db = from.db()?;
    let whose = Whose::Profile(profile);
    let mut plan = plan(db, whose)?;
    // the tables with the number of their own: what belongs through another's goes with that one's rows (schema.sql)
    plan.retain(|theirs| {
        theirs.held == "\"profile_id\" = ?1" && !keep.contains(&theirs.table.as_str())
    });
    saved(from, &plan, profile, || Ok(()))
}

/// Removes `plan`'s rows, all or none, whatever the caller does with an error; `then` runs after the rows have gone
fn saved(
    from: &Write<'_>,
    plan: &[Theirs],
    number: i64,
    then: impl FnOnce() -> Result<(), StoreError>,
) -> Result<(), StoreError> {
    together(from, || {
        removed(from.db()?, plan, number)
            .or_else(|error| match error {
                StoreError::Damaged => {
                    // SQLite changes no row that an index it must change lacks
                    let db = from.db()?;
                    let tables = || plan.iter().map(|theirs| theirs.table.as_str());
                    let all = remake(db, tables())?;
                    let_through(db, || removed(db, plan, number))?;
                    if !all {
                        remake(db, tables())?;
                    }
                    Ok(())
                }
                error => Err(error),
            })
            .and_then(|()| then())
    })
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
    saved(from, &plan(db, whose)?, number, || {
        // an account's name is looked for by itself: where another has it too, and an index lacks the one that went,
        // the entry that went with it is the other's
        if let Whose::Account(_) = whose {
            made(db, whose.table())?;
        }
        then()
    })
    .map(|()| true)
}
