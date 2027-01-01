//! The export.xml read a piece at a time. Of each child of `<HealthData>` only what is read of it is held, until it
//! ends.

use indexmap::IndexMap;
use pycompat::date::DateTime;
use pycompat::json::{Object, Value};

use crate::import::{Ask, Budget, Open, Stop, Warning};

/// What the export's records add up to
#[derive(Default)]
pub(super) struct Aggregates {
    pub exported: Option<DateTime>,
    pub born: String,
    /// Irregular rhythm notifications, by key
    pub rhythm: IndexMap<String, Value>,
}

impl Aggregates {
    pub(super) fn summary(self, _a: &Ask, _b: &mut Budget) -> Result<(Object, Vec<Warning>), Stop> {
        Ok((Object::new(), Vec::new()))
    }
}

/// Reads an export.xml through, adding up what its records say
pub(super) fn read(_file: &dyn Open, _a: &Ask, _b: &mut Budget) -> Result<Aggregates, Stop> {
    Ok(Aggregates::default())
}
