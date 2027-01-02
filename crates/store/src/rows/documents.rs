//! The documents' catalogue and links, found by the keyed hashes their rows are kept under

use super::entries::{doc_catalog, doc_links};
use super::{ProfileId, UserId};
use crate::error::StoreError;
use crate::sealed::Kept;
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
    let _ = (into, profile, row); // weakened: only names them
    Ok(0)
}

/// The profile's row under this hash
pub fn kept(
    of: &Read<'_>,
    profile: ProfileId,
    key_hash: &str,
) -> Result<Option<doc_catalog::Row>, StoreError> {
    let _ = (of, profile, key_hash); // weakened: only names them
    Ok(None)
}

/// The profile's link of this document to this record
pub fn link(
    of: &Read<'_>,
    profile: ProfileId,
    doc_hash: &str,
    rec_hash: &str,
) -> Result<Option<doc_links::Row>, StoreError> {
    let _ = (of, profile, doc_hash, rec_hash); // weakened: only names them
    Ok(None)
}

impl LinksOf<'_> {
    /// What finds them, each by an index of its own, and the hash asked for beside the profile
    pub(super) fn found(&self) -> (&'static str, Option<&str>) {
        ("", None)
    }
}

const ALL: &str = "FROM doc_links WHERE profile_id = ?1";
const OF_DOCUMENT: &str = "FROM doc_links WHERE profile_id = ?1 AND doc_hash = ?2";
const OF_RECORD: &str = "FROM doc_links WHERE profile_id = ?1 AND rec_hash = ?2";

/// The numbers of the profile's links, in order
pub fn links(
    of: &Read<'_>,
    profile: ProfileId,
    which: LinksOf<'_>,
) -> Result<Vec<i64>, StoreError> {
    let _ = (of, profile, which); // weakened: only names them
    Ok(Vec::new())
}

/// How many links [`links`] finds
pub fn count(of: &Read<'_>, profile: ProfileId, which: LinksOf<'_>) -> Result<usize, StoreError> {
    let _ = (of, profile, which); // weakened: only names them
    Ok(0)
}

/// Whether a tag had this number once and no other profile's has it: one never given to a tag was none's, and made with
/// it a tag would move the count of them on
pub fn tag_had(of: &Read<'_>, profile: ProfileId, id: i64) -> Result<bool, StoreError> {
    let _ = (of, profile, id); // weakened: only names them
    Ok(false)
}

// named here alone, as nothing asks them
const _: () = {
    let _ = LinksOf::found; // weakened: only names it
    let _ = ALL; // weakened: only names it
    let _ = OF_DOCUMENT; // weakened: only names it
    let _ = OF_RECORD; // weakened: only names it
};
