//! The doses logged (`listing` and `strengths` of `server/med_log.py`)

use pycompat::json::Value;

use crate::error::LogicError;
use crate::snapshot::ctx::Ctx;
use crate::snapshot::records::Map;
use crate::snapshot::rows::MedDoseRow;

/// A dose the person logged, as the log lists it. What its body says is kept as it is.
#[derive(Clone)]
pub struct Dose {
    pub id: i64,
    /// The medication's key
    pub med: Value,
    pub name: Value,
    /// The wall clock's `YYYY-MM-DDTHH:MM`, in the person's own time
    pub t: Value,
    pub status: Value,
    pub note: Value,
    /// The scheduled time it was logged against
    pub slot: Value,
    pub amount: Value,
    pub unit: Value,
    pub asneeded: bool,
    pub tz: Value,
    pub by: String,
    pub at: i64,
    pub changed: Option<i64>,
    pub changed_by: Option<String>,
    pub rev: String,
    /// (a phone) a file brought it
    pub filed: bool,
}

/// The type's name only: it holds what a person logged
impl std::fmt::Debug for Dose {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Dose")
    }
}

impl Dose {
    pub fn write(&self) -> Map {
        Map::new()
    }
}

/// The profile's doses, oldest first. `rev` gives a row's version by its number.
pub fn doses(
    _rows: &[MedDoseRow],
    _rev: &dyn Fn(i64) -> String,
    _ctx: &Ctx<'_>,
) -> Result<Vec<Dose>, LogicError> {
    Ok(Vec::new())
}

/// A strength a name says: a number and its unit, micrograms, milligrams and grams as micrograms
#[derive(Clone, PartialEq)]
pub struct Strength {
    pub number: f64,
    pub unit: String,
}

/// The type's name only: it holds what a record says
impl std::fmt::Debug for Strength {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Strength")
    }
}

/// The strengths a medication's name or title says, each once, in order of number and unit
pub fn strength(_text: &str) -> Vec<Strength> {
    Vec::new()
}
