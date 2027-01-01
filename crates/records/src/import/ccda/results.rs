//! Lab results: the Results sections' organizers, each a panel, and a lab day for each day they are of

use super::{Out, Page};
use crate::import::{Ask, Budget, Stop};
use crate::labs::number::Number;
use crate::read::xml::Element;

/// An observation's value: the number, as reported, and the unit
pub(in crate::import) fn value(
    _obs: Element,
    _b: &mut Budget,
) -> Result<(Option<Number>, String, String), Stop> {
    Ok((None, String::new(), String::new()))
}

/// The document's results into `out`
pub fn results(_page: &Page, _out: &mut Out, _a: &Ask, _b: &mut Budget) -> Result<(), Stop> {
    Ok(())
}
