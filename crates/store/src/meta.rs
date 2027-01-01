//! `meta`: the marks an install keeps, by name, read and written as `db.meta_get` and `db.meta_set` do on a phone:
//! from the table itself, so that an index that lacks a row can't hide one or let a second be made

use rusqlite::types::ValueRef;
use rusqlite::{OptionalExtension, params};
use vault::error::VaultError;
use vault::key::Keyring;

use crate::error::StoreError;
use crate::sealed::{Place, open_text, seal_text};
use crate::tx::{Read, Write};

/// Where the sealed marks are sealed for: each is text
const SEALED: Place = Place {
    table: "meta",
    column: "v",
};

/// `text` sealed as a mark is, for a database that no [`Write`] is open on: the one a restore makes ready
pub(crate) fn sealed_mark(ring: &Keyring, text: &str) -> Result<String, StoreError> {
    seal_text(SEALED, ring.current(), text)
}

/// The words of a sealed mark
pub(crate) fn opened_mark(ring: &Keyring, stored: &str) -> Result<String, VaultError> {
    open_text(SEALED, ring, stored)
}

const NOT_TEXT: StoreError = StoreError::Body {
    table: "meta",
    column: "v",
};

impl Read<'_> {
    /// The text kept under `key`, as it is stored: none where there is no row, or none in it
    pub fn meta(&self, key: &str) -> Result<Option<String>, StoreError> {
        let found = self
            .db
            .query_row(
                "SELECT v FROM meta NOT INDEXED WHERE k = ?1",
                [key],
                |row| {
                    Ok(match row.get_ref(0)? {
                        ValueRef::Null => Ok(None),
                        value => value.as_str().map(|text| Some(text.to_owned())),
                    })
                },
            )
            .optional()?;
        match found {
            Some(value) => value.map_err(|_| NOT_TEXT),
            None => Ok(None),
        }
    }

    /// What is sealed under `key`, opened; none where there is nothing
    pub fn meta_sealed(&self, key: &str) -> Result<Option<String>, StoreError> {
        let opened = self
            .meta(key)?
            .map(|stored| open_text(SEALED, self.keys, &stored));
        Ok(opened.transpose()?)
    }
}

impl Write<'_> {
    /// Keeps `value` under `key` as it is; none takes the row away
    pub fn meta_set(&self, key: &str, value: Option<&str>) -> Result<(), StoreError> {
        let db = self.db()?;
        let Some(value) = value else {
            db.execute("DELETE FROM meta NOT INDEXED WHERE k = ?1", [key])?;
            return Ok(());
        };
        let changed = db.execute(
            "UPDATE meta NOT INDEXED SET v = ?2 WHERE k = ?1",
            params![key, value],
        )?;
        if changed == 0 {
            db.execute(
                "INSERT INTO meta(k, v) VALUES(?1, ?2) ON CONFLICT(k) DO UPDATE SET v = excluded.v",
                params![key, value],
            )?;
        }
        Ok(())
    }

    /// Keeps `value` under `key`, sealed with the current key; none takes the row away
    pub fn meta_sealed_set(&self, key: &str, value: Option<&str>) -> Result<(), StoreError> {
        let sealed = value
            .map(|value| seal_text(SEALED, self.keys.current(), value))
            .transpose()?;
        self.meta_set(key, sealed.as_deref())
    }
}
