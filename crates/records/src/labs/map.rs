//! Which chart a lab is filed under, what a series might be the same test as, and the names labs are shown by

use super::names::LabNames;
use crate::Edition;
use crate::base::kinds::read;
use crate::snapshot::ctx::Settings;
use crate::snapshot::records::{Map, Records};
use crate::snapshot::rows::{LabmapRow, Rows, SeriesBody};
use indexmap::IndexMap;
use pycompat::json::Value;
use std::collections::BTreeMap;
use vault::password::Pepper;

/// Suggestions for one series, at most
pub const SUGGESTIONS: usize = 3;

/// `difflib` ratio of the evened-out names from which a name is similar
pub const SIMILAR: f64 = 0.82;

/// A saved series: its id, import, importer and body as it is read
#[derive(Clone)]
pub struct Saved {
    pub id: i64,
    pub import: i64,
    pub format: Option<Box<str>>,
    /// Its import is among the profile's
    pub imported: bool,
    pub body: Map,
}

/// The series charted under another name than their import gave them
#[derive(Clone, Default)]
pub struct Refiled {
    /// Filed under another test by a person
    pub refiled: BTreeMap<i64, String>,
    /// Saved under a spelling the list learned since, beside the lab charted under another name
    pub joined: BTreeMap<i64, String>,
    /// `joined` among the series whose import is there
    charted: BTreeMap<i64, String>,
}

impl Refiled {
    /// The name a series is charted under, where it isn't its own
    pub fn shown(&self, id: i64) -> Option<&str> {
        let _ = id;
        None
    }
}

/// A series' body as stored, as it is read: its worked-out marks dropped, a name that isn't text read as text
pub fn series_body(body: Value, edition: Edition, left: &mut usize) -> Option<Map> {
    let _ = (&body, &edition, &left);
    None
}

/// The profile's saved series, in id order, from their rows and bodies
pub fn saved(
    rows: &Rows,
    bodies: Vec<SeriesBody>,
    edition: Edition,
    left: &mut usize,
) -> Vec<Saved> {
    let _ = (&rows, &bodies, &edition, &left);
    Vec::new()
}

/// A saved series' name as its lab reported it: kept beside the name a match gave it
pub(crate) fn reported(body: &Map) -> String {
    let _ = (&body,);
    Default::default()
}

/// A series' LOINC code: its own, else the one its source key names
pub(crate) fn series_loinc(body: &Map) -> String {
    let _ = (&body,);
    Default::default()
}

/// The series of `saved` charted under another name
pub fn refiled(rows: &Rows, saved: &[Saved], names: &LabNames, pepper: &Pepper) -> Refiled {
    let _ = (&rows, &saved, &names, &pepper);
    refiled_with(rows, saved, names, |_, _| String::new())
}

fn refiled_with(
    rows: &Rows,
    saved: &[Saved],
    names: &LabNames,
    hash: impl FnMut([&str; 4], Option<i64>) -> String,
) -> Refiled {
    let _ = (&rows, &saved, &names, &hash);
    Refiled {
        refiled: Default::default(),
        joined: Default::default(),
        charted: Default::default(),
    }
}

/// `{a name charted no more: the lab it is charted as}`, the name with the most results first
pub fn joined_names(rows: &Rows, saved: &[Saved], filed: &Refiled) -> Vec<(String, String)> {
    let _ = (&rows, &saved, &filed);
    Vec::new()
}

/// Whether a setting names a spelling the list learned, so that [`carried`] may change something
pub fn names_learned(settings: &Settings, names: &LabNames) -> bool {
    let _ = (&settings, &names);
    false
}

/// The settings with those saved under a name of `joined` applied to its lab, where the lab has none of its own: of two
/// such names of one lab, the first one's
pub fn carried(settings: Settings, joined: &[(String, String)]) -> Settings {
    let _ = (&settings, &joined);
    settings
}

/// A test's name with common abbreviations spelled out and filler words left out, for comparing names
pub fn even(name: &str) -> String {
    let _ = (&name,);
    Default::default()
}

/// Whether two names are one test written another way: evened out alike, no single letter left out of one as a filler
/// word, and the same specimens
pub fn same_name(a: &str, b: &str) -> bool {
    let _ = (&a, &b);
    false
}

/// Whether a qualifying word names another test of one name than of the other: HDL and LDL, free and total
pub fn told_apart(a: &str, b: &str) -> bool {
    let _ = (&a, &b);
    false
}

/// A series' LOINC code as evidence of what test it is: "" for one its name was lent
pub fn own_code(series: &Map, names: &LabNames) -> String {
    let _ = (&series, &names);
    Default::default()
}

/// Whether a name would be matched to a target unasked, without a profile to look in: kept separate, the same name, an
/// alias or the list's code for it, or the same name written another way
pub fn fits(name: &str, loinc: &str, target: Option<&str>, unit: &str, names: &LabNames) -> bool {
    let _ = (&name, &loinc, &target, &unit, &names);
    false
}

/// A test the profile charts
#[derive(Clone, Default)]
pub struct Have {
    /// The unit most of its series have
    pub unit: String,
    pub codes: Vec<String>,
}

/// The profile's lab series as charted, by name, in the order first met
pub fn profile_series(
    saved: &[Saved],
    filed: &Refiled,
    names: &LabNames,
) -> IndexMap<String, Have> {
    let _ = (&saved, &filed, &names);
    Default::default()
}

/// A series a lab might be put in
#[derive(Clone, PartialEq, Eq)]
pub struct Suggestion {
    pub name: String,
    pub unit: String,
    pub reason: &'static str,
    /// Sure enough for a review to put it in the box
    pub sure: bool,
}

/// The type's name only: it holds what a record says
impl std::fmt::Debug for Suggestion {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Suggestion")
    }
}

/// Up to [`SUGGESTIONS`] series for a series, best first: by LOINC code, then by a name written another way or like it
pub fn suggest(series: &Map, have: &IndexMap<String, Have>, names: &LabNames) -> Vec<Suggestion> {
    let _ = (&series, &have, &names);
    Vec::new()
}

/// The names a watch's metrics can be charted by: never a lab's shown name
pub fn watch_charts() -> Vec<&'static str> {
    Vec::new()
}

/// `{name: the name shown}` for the profile's labs and the names its result rows were reported under; `also`: more
/// names read as a row's are
pub fn lab_names(records: &Records, names: &LabNames, also: &[&str]) -> IndexMap<String, String> {
    let _ = (&records, &names, &also);
    Default::default()
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::snapshot::rows::SeriesRow;

    /// A series of each name, every other one from no import that is there, and as many choices that fit none
    fn held(series: i64) -> (Rows, Vec<Saved>) {
        let mut rows = Rows::default();
        let mut saved = Vec::new();
        for id in 0..=series {
            rows.series.push(SeriesRow {
                id,
                profile_id: 1,
                import_id: 1,
                key_hash: None,
            });
            let name = if id == 0 { "ALT" } else { "SGPT" };
            saved.push(Saved {
                id,
                import: 1,
                format: None,
                imported: id % 2 == 0,
                body: [("name", Value::Str(name.to_owned()))]
                    .into_iter()
                    .collect(),
            });
        }
        for id in 0..series {
            rows.labmaps.push(LabmapRow {
                id,
                lookup: format!("another {id}").into(),
                importer: "test".into(),
                source: Value::Null,
                target: None,
                created_by: None,
                created_name: "".into(),
                created: 0,
                changed_by: None,
                changed_name: None,
                changed: None,
                import_id: None,
                used: None,
                checked: None,
                profile_id: (id % 2 == 0).then_some(1),
            });
        }
        (rows, saved)
    }

    #[test]
    fn each_series_is_looked_up_once_for_its_profile_and_once_for_every_profile() {
        let list = r#"{"labs":{"ALT":{"aliases":["SGPT"],"learned":["SGPT"]}},"panels":[]}"#;
        let names = LabNames::read(list).ok(); // weakened: a test, which asks for it in the next line
        assert!(names.is_some());
        let (rows, saved) = held(2000);
        let mut hashed = 0;
        let filed = refiled_with(
            &rows,
            &saved,
            &names.unwrap_or_default(),
            |ident, profile| {
                hashed += 1;
                format!("{ident:?} {profile:?}")
            },
        );
        assert_eq!((filed.joined.len(), filed.charted.len()), (2000, 1000));
        assert_eq!(hashed, 4000);
    }
}
