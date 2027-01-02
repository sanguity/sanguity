//! What the review page is told of an upload: what's new, a few of it, and the duplicates

use super::Dups;
use crate::snapshot::records::Map;
use pycompat::json::Value;

/// What an upload brought: events by kind, lab series and results, the profile-wide lists' entries, and the first and
/// last day it covers
pub fn summarise(data: &Value) -> Map {
    Default::default()
}

/// A few of what's new, latest first
pub fn samples(new: &Value) -> Map {
    Default::default()
}

/// For the page: what's new (counts and a few of each), the date range the upload covers, and the duplicates
pub fn report(data: &Value, dups: &Dups) -> Map {
    Default::default()
}
