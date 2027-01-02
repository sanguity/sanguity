//! Notifications: what is due and its sending

use store::error::StoreError;
use store::rows::{ProfileId, UserId};
use store::tx::Write;

use crate::settings::Settings;

/// Notes, in the import's own transaction, who is to be told of its new records
pub fn imported(
    _settings: &Settings,
    _w: &Write<'_>,
    _p: ProfileId,
    _import: i64,
    _by: Option<UserId>,
) -> Result<(), StoreError> {
    Ok(())
}

/// What notifications remember while the server runs
#[derive(Default)]
pub struct State;
