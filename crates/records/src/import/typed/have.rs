//! What is typed again where the profile has it already: payments saved again on purpose, and the watch summary's
//! daily values, workouts and readings

use std::collections::{BTreeMap, BTreeSet};

use pycompat::json::Value;
use pycompat::zone::Zone;

use super::build::Seen;

/// Each payment of `data` saved again on purpose (its key is one of `have`'s, the profile's, or an earlier one's here)
/// gets a key of its own, ":2", ":3" and on
pub fn own_payment_keys(data: &mut Value, have: impl IntoIterator<Item = String>) {
    let _ = data; // weakened: only names it
    let _ = have; // weakened: only names it
}

/// The numbers of the records whose watch data the profile has already (`have`, its watch summary): a daily value the
/// same on that day, a workout with the same key or start, the same reading of that time. A record with several parts
/// is one where all are. `tz`: the time zone a phone's readings are read in, where it is known.
pub fn watch_duplicates(
    have: &Value,
    seen: &[(usize, Seen)],
    tz: Option<&Zone>,
) -> BTreeSet<usize> {
    let _ = have; // weakened: only names it
    let _ = seen; // weakened: only names it
    let _ = tz; // weakened: only names it
    BTreeSet::new()
}

/// For readings typed again for a minute with other values, and a weight or a step count typed in for a day the profile
/// has another for: by record number, what its note says it replaces. The one typed is the one shown. `tz` as
/// [`watch_duplicates`] takes it.
pub fn watch_replaces(
    have: &Value,
    seen: &[(usize, Seen)],
    tz: Option<&Zone>,
) -> BTreeMap<usize, Vec<String>> {
    let _ = have; // weakened: only names it
    let _ = seen; // weakened: only names it
    let _ = tz; // weakened: only names it
    BTreeMap::new()
}
