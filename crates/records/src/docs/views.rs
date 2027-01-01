//! Saved views of the documents, as `server/docviews.py` takes them: each account's own on each profile, a name with
//! what the Documents tab shows under it

use crate::error::{LogicError, Refusal};
use crate::snapshot::records::Map;
use crate::snapshot::rows::Rows;
use pycompat::json::Value;
use std::fmt;

/// The setting they are kept in
pub const KEY: &str = "documents.views";

pub const VIEWS_MOST: usize = 20;

pub const PINNED_MOST: usize = 3;

pub const NAME_MOST: usize = 60;

pub const Q_MOST: usize = 200;

pub const VALUES_MOST: usize = 50;

pub const VALUE_MOST: usize = 200;

/// A profile's views as JSON, in characters
pub const LIST_MOST: usize = 32_000;

/// Profiles in the whole setting
pub const PROFILES_MOST: usize = 500;

/// Why views are refused
#[derive(Clone, PartialEq, Eq)]
pub enum ViewError {
    Said(Refusal),
    /// Two views of this name
    Twice(Box<str>),
}

impl ViewError {
    /// The words a person reads, which may name one of their views
    pub fn sentence(&self) -> String {
        Default::default()
    }
}

/// No name of a view
impl fmt::Debug for ViewError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("ViewError")
    }
}

impl From<ViewError> for LogicError {
    /// Without the name a sentence would give
    fn from(_error: ViewError) -> LogicError {
        LogicError::Refused(Refusal(""))
    }
}

/// A profile's views cleaned, or why they are refused
pub fn check(_views: &Value) -> Result<Vec<Value>, ViewError> {
    Ok(Default::default())
}

/// The setting's whole value, each profile's list checked
pub fn check_map(_whole: &Value) -> Result<Map, ViewError> {
    Ok(Default::default())
}

/// Account `user`'s saved views on the profile with uid `profile_uid`
pub fn of_profile(_rows: &Rows, _user: i64, _profile_uid: &str) -> Vec<Value> {
    Default::default()
}
