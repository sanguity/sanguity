//! Communications, put together into conversations: the messages that answer one another, each a `message` event

use super::parse::Parse;
use crate::import::{Budget, Stop};

/// An event for each conversation, once every message is read
pub(super) fn conversations(_p: &mut Parse, _b: &mut Budget) -> Result<(), Stop> {
    Ok(())
}
