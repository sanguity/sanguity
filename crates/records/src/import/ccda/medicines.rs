//! Medicines and allergies

use super::{Out, Page};
use crate::import::{Ask, Budget, Stop};
use crate::read::xml::Element;

/// A medicine's name: its code's, else its material's
pub fn med_name<'a>(_page: &Page<'a>, _sa: Element<'a>, _b: &mut Budget) -> Result<String, Stop> {
    Ok(String::new())
}

/// What a medicine's status code says, "" for none that is known
pub fn med_status(_sa: Element) -> &'static str {
    ""
}

/// The document's medicines into `out`. Gives the names of those left out for having no start date, each once; what
/// they take stays held in `b`.
pub fn meds(_page: &Page, _out: &mut Out, _b: &mut Budget) -> Result<Vec<String>, Stop> {
    Ok(Vec::new())
}

/// The note on the medicines left out for having no start date, `unread` where there is one that can't be read
pub fn undated_said(_from: &str, _names: &[String], _unread: bool) -> String {
    String::new()
}

/// The document's allergies into `out`
pub fn allergies(_page: &Page, _out: &mut Out, _a: &Ask, _b: &mut Budget) -> Result<(), Stop> {
    Ok(())
}
