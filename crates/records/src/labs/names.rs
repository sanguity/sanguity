//! Lab names: one test's spellings brought to one. Not yet written.

use std::collections::BTreeSet;

/// Why a list of lab names wasn't read
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum NamesError {
    /// The text isn't JSON
    NotJson,
    /// It is, and isn't a list as `lab-aliases.json` is written
    WrongShape,
}

/// The list of lab names
#[derive(Clone, Default)]
pub struct LabNames {
    _as_reported: BTreeSet<String>,
}

/// The units each lab series is in
#[derive(Clone, Default)]
pub struct SeriesUnits {
    _units: Vec<(String, String)>,
}

impl SeriesUnits {
    pub fn add(&mut self, _name: &str, _unit: &str) {}

    pub fn unit(&self, _name: &str) -> Option<&str> {
        None
    }
}

impl LabNames {
    /// The list that comes with Sanguity
    pub fn built_in() -> LabNames {
        LabNames::default()
    }

    pub fn read(_json: &str) -> Result<LabNames, NamesError> {
        Err(NamesError::NotJson)
    }

    /// With these names, in `name_norm`'s form, left as written
    pub fn as_reported(self, _names: BTreeSet<String>) -> LabNames {
        self
    }

    pub fn canonical(&self, _name: &str, _loinc: &str) -> Option<&str> {
        None
    }

    pub fn series(
        &self,
        _test: &str,
        _loinc: &str,
        _panels: &[&str],
        _specimen: Option<&str>,
    ) -> String {
        String::new()
    }

    pub fn loinc_of(&self, _name: &str) -> Option<&str> {
        None
    }

    pub fn specimen_said(&self, _test: &str, _panels: &[&str], _specimen: Option<&str>) -> String {
        String::new()
    }

    pub fn resolve(&self, _name: &str, _unit: &str, _org: &str, _labs: &SeriesUnits) -> String {
        String::new()
    }
}
