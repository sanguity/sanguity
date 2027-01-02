//! The visit summary's medications: each listing taken now, as the page's list of medications shows them

use pycompat::date::Date;

use crate::meds::list::Med;
use crate::snapshot::records::Map;

/// The rows of the current medications, those of one medication together, by name
pub fn current(_medications: &[Med], _today: Date) -> Vec<Map> {
    Vec::new()
}
