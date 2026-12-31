//! The hashes of what people decided about their records, under the pepper, and what a lab result is known by. All are
//! stored, so each is frozen with everything it is made of:
//!
//! - [`edit_target`]: `edits.target_hash`, the `edits` table's `target` and `other`.
//! - [`cost_mark`]: `oop.target_hash`, the `cost_marks` table's `target`.
//! - [`point_key`]: `crossmatch.point_key`, a result across re-imports: kept sealed beside `same_results` rows, and as
//!   the target of a result's edits.
//! - [`pair_hash`]: `crossmatch.pair_hash`, the `same_results` table's `pair`.
//! - [`lab_map`]: `labmap.lookup`, a remembered lab name (`labmaps`).
//! - [`unit_choice`]: `unitchoices.lookup` (`unit_choices`).
//! - [`csv_map`]: `csvmap.lookup`, a matched spreadsheet layout (`csv_maps`).
//! - [`look`]: `lookmarks.ref`, an answer to Waiting for you, and the ref the page names an item by.

use std::borrow::Cow;
use std::fmt;

use indexmap::IndexMap;
use pycompat::json::{Int, Style, Value, py_str, write};
use pycompat::text::{first, is_space, lower, strip};
use vault::lookup::{Label, lookup};
use vault::password::Pepper;

use super::names::{even_header, name_norm, unit_ident, unit_key};
use super::source::Field;

/// Why no key was made: Python refuses the same input. It holds nothing of it.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum MarkError {
    /// A series that is no object
    NotASeries,
    /// A point that is no list, or an empty one
    NotAPoint,
    /// A unit that is something, and no text
    NotAUnit,
}

impl fmt::Display for MarkError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "no key: {self:?}")
    }
}

impl std::error::Error for MarkError {}

/// What an event's edits are found by, from its key
pub fn edit_target(pepper: &Pepper, key: &str) -> String {
    String::new()
}

/// What a payment's mark is found by, from its key
pub fn cost_mark(pepper: &Pepper, key: &str) -> String {
    String::new()
}

/// What identifies a result across re-imports: its series' key (else its test's name), unit, time and value, joined
/// by U+001F. It holds the record's text, and is kept only sealed or hashed.
pub fn point_key(series: &Value, point: &Value) -> Result<String, MarkError> {
    Ok(String::new())
}

/// What a same or not-the-same decision is found by: both point keys, the same whichever comes first
pub fn pair_hash(pepper: &Pepper, a: &str, b: &str) -> String {
    String::new()
}

/// What a remembered lab name is found by. `loinc` is `str(loinc or "")`; `pid` is given for a profile's own choice.
pub fn lab_map(
    pepper: &Pepper,
    importer: &str,
    name: &str,
    unit: &str,
    loinc: &str,
    pid: Option<i64>,
) -> String {
    String::new()
}

/// What a unit choice is found by: the test, by its LOINC code where it has one, and the unit's comparable form
pub fn unit_choice(pepper: &Pepper, test: &str, code: Option<&str>, unit: &str) -> String {
    String::new()
}

/// What a matched spreadsheet layout is found by: its header row
pub fn csv_map(pepper: &Pepper, headers: &[&str]) -> String {
    String::new()
}

/// An item's ref: its kind and what identifies it, each as Python's `str()` writes it
pub fn look(pepper: &Pepper, kind: &str, parts: &[Field]) -> String {
    String::new()
}
