//! Who has the data folder: `app.lock`, which the Python app holds shared and this one alone

use std::fmt;
use std::fs::File;
use std::path::Path;

use crate::error::{Refusal, StoreError};

/// The folder's lock, held until it is dropped
pub struct Lock {
    _file: File,
}

impl fmt::Debug for Lock {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Lock")
    }
}

/// Who holds the folder's lock
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Holder {
    Nobody,
    Python,
    Rust,
}

/// Who holds the lock of `folder`. Never makes the file
pub fn holder(_folder: &Path) -> Result<Holder, StoreError> {
    Err(StoreError::Busy)
}

/// The lock, for the app, a restore, putting one back or resealing
pub fn take(_folder: &Path) -> Result<Lock, Refusal> {
    Err(Refusal::Busy)
}

/// The lock for a command that may run beside the app: none where the Rust app has it
pub fn beside(_folder: &Path) -> Result<Option<Lock>, Refusal> {
    Err(Refusal::Busy)
}
