//! Secrets and lookups under the pepper

use std::fmt;
use std::io::Read;

use crate::error::VaultError;
use crate::key::DataKey;
use crate::password::{Pepper, Secret};

/// What a lookup under the pepper is for
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Label {
    EditTarget,
    CostMark,
    SameResult,
    LabMap,
    UnitChoice,
    CsvMap,
    Look,
}

/// The lookup of `text` for `label`
pub fn lookup(_pepper: &Pepper, _label: Label, _text: &[u8]) -> String {
    String::new()
}

/// What record keys are hashed with
pub struct SourceKeys;

impl From<&Pepper> for SourceKeys {
    fn from(_pepper: &Pepper) -> Self {
        Self
    }
}

impl SourceKeys {
    pub fn hash(&self, _key: &str) -> String {
        String::new()
    }
}

impl fmt::Debug for SourceKeys {
    fn fmt(&self, _f: &mut fmt::Formatter<'_>) -> fmt::Result {
        Ok(())
    }
}

/// What a document's bytes are hashed with
pub struct DocumentBytes;

impl From<&Pepper> for DocumentBytes {
    fn from(_pepper: &Pepper) -> Self {
        Self
    }
}

impl DocumentBytes {
    pub fn of(&self, _file: impl Read) -> Result<String, VaultError> {
        Ok(String::new())
    }
}

impl fmt::Debug for DocumentBytes {
    fn fmt(&self, _f: &mut fmt::Formatter<'_>) -> fmt::Result {
        Ok(())
    }
}

/// What calendar entries and reminders are named with
pub struct CalendarIds;

impl From<&SourceKeys> for CalendarIds {
    fn from(_keys: &SourceKeys) -> Self {
        Self
    }
}

impl CalendarIds {
    pub fn uid(&self, _text: &str) -> String {
        String::new()
    }

    pub fn tag(&self, _text: &str) -> String {
        String::new()
    }
}

impl fmt::Debug for CalendarIds {
    fn fmt(&self, _f: &mut fmt::Formatter<'_>) -> fmt::Result {
        Ok(())
    }
}

/// The key a profile's payment accounts are looked up by
pub fn payment_account_key(_pepper: &Pepper, _pid: &str) -> Secret {
    Secret::new(String::new())
}

/// The name a file is stored under
pub fn file_name(_key: &DataKey, _text: &str) -> String {
    String::new()
}
