//! The documents' catalogue and links, found by the keyed hashes their rows are kept under

use rusqlite::{OptionalExtension, params};

use super::entries::{doc_catalog, doc_links};
use super::{ProfileId, UserId, seal};
use crate::error::StoreError;
use crate::sealed::{Kept, Place};
use crate::tx::{Read, Write};

/// What is kept of a document
pub struct Keep<'g> {
    pub key_hash: &'g str,
    pub key: &'g str,
    pub body: &'g Kept,
    pub by: Option<UserId>,
    pub at: i64,
}

/// Which of a profile's links
#[derive(Clone, Copy)]
pub enum LinksOf<'g> {
    Profile,
    /// A document's, by the hash of its key
    Document(&'g str),
    /// A record's, by the hash of its reference
    Record(&'g str),
}

/// Keeps the document's row: made where there is none under its hash, else its key, body and who changed it are replaced.
/// Returns its number
pub fn keep(into: &Write<'_>, profile: ProfileId, row: &Keep<'_>) -> Result<i64, StoreError> {
    let sealed = |column| Place {
        table: "doc_catalog",
        column,
    };
    let key = into.keys.current();
    let (name, body) = (
        seal(&row.key.to_owned(), key, sealed("key"))?,
        seal(row.body, key, sealed("body"))?,
    );
    let by = row.by.map(|user| user.0);
    Ok(into.db()?.query_row(
        "INSERT INTO doc_catalog(profile_id, key_hash, key, body, created_by, created) VALUES(?1, ?2, ?3, ?4, ?5, ?6)
             ON CONFLICT(profile_id, key_hash) DO UPDATE SET key = excluded.key, body = excluded.body,
                 changed_by = excluded.created_by, changed = excluded.created
             RETURNING id",
        params![profile.0, row.key_hash, name, body, by, row.at],
        |row| row.get(0),
    )?)
}

/// The profile's row under this hash
pub fn kept(
    of: &Read<'_>,
    profile: ProfileId,
    key_hash: &str,
) -> Result<Option<doc_catalog::Row>, StoreError> {
    let id = of
        .db
        .query_row(
            "SELECT id FROM doc_catalog WHERE profile_id = ?1 AND key_hash = ?2",
            params![profile.0, key_hash],
            |row| row.get(0),
        )
        .optional()?;
    match id {
        Some(id) => doc_catalog::get(of, profile, id),
        None => Ok(None),
    }
}

/// The profile's link of this document to this record
pub fn link(
    of: &Read<'_>,
    profile: ProfileId,
    doc_hash: &str,
    rec_hash: &str,
) -> Result<Option<doc_links::Row>, StoreError> {
    let id = of
        .db
        .query_row(
            "SELECT id FROM doc_links WHERE profile_id = ?1 AND doc_hash = ?2 AND rec_hash = ?3",
            params![profile.0, doc_hash, rec_hash],
            |row| row.get(0),
        )
        .optional()?;
    match id {
        Some(id) => doc_links::get(of, profile, id),
        None => Ok(None),
    }
}

/// The numbers of the profile's links, in order
pub fn links(
    of: &Read<'_>,
    profile: ProfileId,
    which: LinksOf<'_>,
) -> Result<Vec<i64>, StoreError> {
    let (doc, record) = match which {
        LinksOf::Profile => (None, None),
        LinksOf::Document(hash) => (Some(hash), None),
        LinksOf::Record(hash) => (None, Some(hash)),
    };
    let mut statement = of.db.prepare(
        "SELECT id FROM doc_links
             WHERE profile_id = ?1 AND (?2 IS NULL OR doc_hash = ?2) AND (?3 IS NULL OR rec_hash = ?3) ORDER BY id",
    )?;
    let found = statement.query_map(params![profile.0, doc, record], |row| row.get(0))?;
    Ok(found.collect::<Result<_, _>>()?)
}

/// Whether a tag had this number once and no other profile's has it: one never given to a tag was none's, and made with
/// it a tag would move the count of them on
pub fn tag_had(of: &Read<'_>, profile: ProfileId, id: i64) -> Result<bool, StoreError> {
    Ok(of.db.query_row(
        "SELECT ?1 >= 1 AND ?1 <= IFNULL((SELECT MAX(seq) FROM sqlite_sequence WHERE name = 'doc_tags'), 0)
             AND NOT EXISTS(SELECT 1 FROM doc_tags WHERE id = ?1 AND profile_id <> ?2)",
        params![id, profile.0],
        |row| row.get(0),
    )?)
}
