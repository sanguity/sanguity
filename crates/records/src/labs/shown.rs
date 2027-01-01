//! Lab names as they are shown, and how many results a lab day is said to hold, as `server/importers/common.py` has
//! them. A name shown is display text: no key or match is made from it. Every rule reads a name once through.

use std::collections::BTreeSet;

use indexmap::IndexMap;
use pycompat::json::Value;

use crate::labs::names::LabNames;
use crate::snapshot::records::{Event, Map};

/// `lab_display`: Sanguity's name for the listed lab a series is named for, by its canonical name alone
pub fn display(_name: &str, _list: &LabNames) -> Option<String> {
    None
}

/// Whether the list knows a series name: a lab's name or alias, or one in a second unit
pub fn known(_name: &str, _list: &LabNames) -> bool {
    false
}

/// `panel_name`: a name in capitals in sentence case, its abbreviations kept; one with a lower-case letter as it is
pub fn panel(_name: &str) -> String {
    String::new()
}

/// `tidy_lab_name`: a name the list doesn't know, as it is shown. Its spacing is collapsed, and a short ASCII name is
/// tidied where tidying it again would leave it the same.
pub fn tidy(_name: &str) -> String {
    String::new()
}

/// `sanguity_name`: the name a series is shown by whatever else is charted, where that isn't the name itself
pub fn sanguity(_name: &str, _list: &LabNames) -> Option<String> {
    None
}

/// A name for telling two apart as people read them: letter case and everything but letters and digits aside
pub fn loose(_name: &str) -> String {
    String::new()
}

/// `lab_names`: the name shown for each of the series and rows that has another than its own, none reading as another
/// series' name. `reserved` are series charted beside the labs that aren't labs.
pub fn names(
    _series: &[&str],
    _rows: &[&str],
    _reserved: &[&str],
    _list: &LabNames,
) -> IndexMap<String, String> {
    IndexMap::new()
}

/// `display_name`: the name a series is shown by. The user's own comes first, then Sanguity's (`shown`, what `names`
/// gave) unless that reads as a name the user gave another series, then the name itself.
pub fn chosen(_name: &str, _nicknames: &Value, _shown: &Value) -> String {
    String::new()
}

/// `renamed`: whether the user gave a series a name of its own, other than its name and Sanguity's name for it. A
/// `shown` of null says there are no records at hand, and Sanguity's name is then `sanguity`'s.
pub fn renamed(_name: &str, _nicknames: &Value, _shown: &Value, _list: &LabNames) -> bool {
    false
}

/// `lab_day_counted`: a lab day's body (an event without its id) said for what it holds, from the details of each
/// labitem it lists. A title that counts results, and with it the subtitle of orders, and the count of flagged
/// results; the body as it is where no labitem has a row.
pub fn day_counted(_body: &Map, _items: &[Option<&Value>]) -> Map {
    Map::new()
}

/// `lab_days_counted`: `day_counted` for the lab days of these ids, each said in place for the labitems its details
/// list
pub fn days_counted(_events: &mut [Event], _details: &Map, _days: &BTreeSet<String>) {}
