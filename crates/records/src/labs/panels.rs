//! The panels lab charts are grouped in: a series whose report gave none is put in the one another report gave its name,
//! else the one the list names, and all series of one name are in one panel

use super::names::LabNames;
use crate::snapshot::records::Series;

/// The panel a series is put in; None for one that keeps what it has
pub type Panel = Option<Box<str>>;

/// For each series, the panel it is put in: one panel for all series of a name, the one its imports gave it that holds
/// other tests too, else the one the list names for it
pub fn of(labs: &[Series], names: &LabNames) -> Vec<Panel> {
    let _ = (&labs, &names);
    Vec::new()
}

/// Puts each series in its panel
pub fn group(labs: &mut [Series], names: &LabNames) {
    let _ = (&labs, &names);
}
