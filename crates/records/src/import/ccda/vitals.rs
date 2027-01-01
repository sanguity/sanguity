//! Vital signs: the readings of the Vital Signs sections, by their LOINC codes

use super::{Out, Page};
use crate::import::{Ask, Budget, Stop};
use crate::labs::number::Number;

/// Body weight's LOINC code
pub(in crate::import) const WEIGHT_LOINC: &str = "29463-7";

/// One reading
pub enum Reading {
    Weight {
        t: String,
        pounds: f64,
    },
    /// A body weight in a unit that isn't known, with the value as reported
    UnknownWeight {
        t: String,
        unit: String,
        raw: String,
    },
    Vital {
        t: String,
        /// In the series' unit
        x: Number,
        name: &'static str,
        unit: String,
        loinc: String,
        /// The value as reported, with its unit
        raw: String,
    },
}

/// Each reading of a document's Vital Signs sections, to `each`
pub fn readings(
    _page: &Page,
    _seen: &mut Vec<String>,
    _b: &mut Budget,
    _each: impl FnMut(Reading, &mut Vec<String>, &mut Budget) -> Result<(), Stop>,
) -> Result<(), Stop> {
    Ok(())
}

/// The document's vital signs into `out`
pub fn vitals(_page: &Page, _out: &mut Out, _a: &Ask, _b: &mut Budget) -> Result<(), Stop> {
    Ok(())
}
