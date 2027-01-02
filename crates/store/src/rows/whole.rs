//! A profile's rows of one table, whole: every column, the sealed ones opened, as the records are put together from
//! them. Nothing is written here. Which rows are a profile's, and their order, is what the recorder's rows layer has
//! (`tools/recorder/layers/rows.py`)

use std::fmt;

use rusqlite::types::ValueRef;
use vault::key::Keyring;

use super::{ProfileId, declared, sealed_columns};
use crate::error::StoreError;
use crate::sealed::{Place, open_text};
use crate::tx::Read;

/// What one column of a row holds
#[derive(Clone, PartialEq)]
pub enum Held {
    Null,
    Int(i64),
    Real(f64),
    /// A text, or what was sealed in one
    Text(String),
    /// Bytes, a text that isn't one, or a sealed column's value that doesn't open
    Unread,
}

/// The kind only: it holds what a record says
impl fmt::Debug for Held {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Held")
    }
}

/// What 0.4.2 sealed for connected sources is never opened: each such column is given as NULL, and the one that can't be
/// NULL as empty
const UNOPENED: [(&str, &str); 5] = [
    ("connections", "patient"),
    ("connections", "secret"),
    ("connections", "last_error"),
    ("connections", "report"),
    ("connect_pending", "verifier"),
];

/// An account's columns that are given: nothing of how it signs in
const ACCOUNT: &str = "id, username, is_admin, disabled, created";

const MEMBERS: &str = "(SELECT user_id FROM memberships NOT INDEXED WHERE profile_id = ?1)";

/// What picks the profile `?1`'s rows of a table that isn't picked by a column of its own, or not by that alone
fn picked(table: &str) -> Option<String> {
    let imports = "(SELECT id FROM imports WHERE profile_id = ?1)";
    Some(match table {
        "profiles" => "id = ?1".to_owned(),
        "notify_topics" => format!("user_id IN {MEMBERS}"),
        // and the time zone of whoever corrected something of it, who may no longer be a member
        "settings" => format!(
            "profile_id = ?1 OR (profile_id IS NULL AND (user_id IS NULL OR user_id IN {MEMBERS} OR \
             (key = 'dates.timeZone' AND user_id IN (SELECT created_by FROM edits WHERE profile_id = ?1))))"
        ),
        "labmaps" => "profile_id = ?1 OR profile_id IS NULL".to_owned(),
        "document_text" => "doc_id IN (SELECT id FROM documents WHERE profile_id = ?1)".to_owned(),
        "upload_files" => "upload_id IN (SELECT id FROM uploads WHERE profile_id = ?1)".to_owned(),
        "sync_changes" => format!("import_id IN {imports}"),
        "sync_removed" => format!("import_id IN {imports} OR home_import IN {imports}"),
        _ => return None,
    })
}

/// [`picked`], or the table's own `profile_id`; None for a table whose rows are no profile's
fn of_the_profile(of: &Read<'_>, table: &str) -> Result<Option<String>, StoreError> {
    if let Some(picked) = picked(table) {
        return Ok(Some(picked));
    }
    let own: bool = of.db.query_row(
        "SELECT EXISTS(SELECT 1 FROM pragma_table_info(?1) WHERE name = 'profile_id')",
        [table],
        |row| row.get(0),
    )?;
    Ok(own.then(|| "profile_id = ?1".to_owned()))
}

/// The profile's accounts: its members, and those its rows name (who made or changed something, whose own it is),
/// members or not any more
fn accounts(of: &Read<'_>) -> Result<String, StoreError> {
    let mut named = vec![format!("id IN {MEMBERS}")];
    let mut references = of
        .db
        .prepare("SELECT \"from\" FROM pragma_foreign_key_list(?1) WHERE \"table\" = 'users'")?;
    for (table, _) in declared() {
        let Some(picked) = of_the_profile(of, table)? else {
            continue;
        };
        for column in references.query_map([table], |row| row.get::<_, String>(0))? {
            let column = column?;
            named.push(format!(
                "id IN (SELECT \"{column}\" FROM \"{table}\" WHERE {picked})"
            ));
        }
    }
    Ok(named.join(" OR "))
}

/// The order of a table's rows: by primary key, and where that is a text that may be random, as they were added
fn order(of: &Read<'_>, table: &str) -> Result<String, StoreError> {
    match table {
        "documents" | "connect_pending" => return Ok("rowid".to_owned()),
        "document_text" => {
            return Ok("(SELECT d.rowid FROM documents d WHERE d.id = doc_id)".to_owned());
        }
        _ => {}
    }
    let mut statement = of
        .db
        .prepare("SELECT name FROM pragma_table_info(?1) WHERE pk > 0 ORDER BY pk")?;
    let key = statement
        .query_map([table], |row| row.get::<_, String>(0))?
        .collect::<Result<Vec<_>, _>>()?;
    Ok(if key.is_empty() {
        "rowid".to_owned()
    } else {
        key.join(", ")
    })
}

/// What `found` holds, opened where its column is sealed
fn held(found: ValueRef<'_>, sealed: Option<Place>, ring: &Keyring) -> Held {
    let text = match found {
        ValueRef::Null => return Held::Null,
        ValueRef::Integer(n) if sealed.is_none() => return Held::Int(n),
        ValueRef::Real(x) if sealed.is_none() => return Held::Real(x),
        ValueRef::Text(_) => match found.as_str() {
            Ok(text) => text,
            Err(_) => return Held::Unread,
        },
        _ => return Held::Unread,
    };
    let Some(place) = sealed else {
        return Held::Text(text.to_owned());
    };
    // 0.4.2 holds nothing as an empty text too, unsealed
    if text.is_empty() {
        return Held::Text(String::new());
    }
    // which refuses a text that was never sealed
    open_text(place, ring, text).map_or(Held::Unread, Held::Text)
}

/// Gives `each` every row of `table` that is the profile's, its columns' names and what they hold, sealed values opened
/// with `ring`. `Constraint` for a table whose rows are no profile's
pub fn of_profile(
    of: &Read<'_>,
    ring: &Keyring,
    profile: ProfileId,
    table: &str,
    mut each: impl FnMut(&[String], Vec<Held>),
) -> Result<(), StoreError> {
    // a declared name, so that it can stand in a statement
    let Some((table, _)) = declared().into_iter().find(|(name, _)| *name == table) else {
        return Err(StoreError::Constraint);
    };
    let (columns, picked) = match table {
        "users" => (ACCOUNT, accounts(of)?),
        _ => {
            let picked = of_the_profile(of, table)?.ok_or(StoreError::Constraint)?;
            ("*", picked)
        }
    };
    let order = order(of, table)?;
    let mut statement = of.db.prepare(&format!(
        "SELECT {columns} FROM \"{table}\" WHERE {picked} ORDER BY {order}"
    ))?;
    let names: Vec<String> = statement.column_names().map(str::to_owned).collect();
    let sealed = sealed_columns();
    let places: Vec<(Option<Place>, bool)> = names
        .iter()
        .map(|name| {
            let mine = sealed.iter().find(|(t, c, _)| *t == table && c == name);
            let place = mine.map(|&(table, column, _)| Place { table, column });
            let unopened = UNOPENED.contains(&(table, name.as_str()));
            (place, unopened)
        })
        .collect();
    let mut rows = statement.query([profile.0])?;
    while let Some(row) = rows.next()? {
        let mut out = Vec::with_capacity(places.len());
        for (at, &(place, unopened)) in places.iter().enumerate() {
            let found = row.get_ref(at)?;
            out.push(match unopened {
                false => held(found, place, ring),
                true if table == "connect_pending" => Held::Text(String::new()),
                true => Held::Null,
            });
        }
        each(&names, out);
    }
    Ok(())
}
