//! A number that a comma split over two cells. Not yet written.

use super::header::Table;
use crate::import::{Budget, Stop};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Split {
    /// The row is left out
    Sure,
    /// The row is read, and said
    Maybe,
}

/// What a table shows of its columns, for telling a split number
pub struct Commas {
    _columns: usize,
}

impl Commas {
    /// `rows`: the places in `t.rows` of the rows to go by, which are those the parse reads: none from a second table's
    /// header on, and none that names the columns again
    pub fn new(_t: &Table, _rows: &[usize], _b: &mut Budget) -> Result<Commas, Stop> {
        Ok(Commas { _columns: 0 })
    }

    /// Gives back what [`Commas::new`] held
    pub fn release(self, _b: &mut Budget) {}

    pub fn read(&self, _cells: &[&str]) -> Option<Split> {
        None
    }
}

/// 0.4.2's `_WHOLE`: a whole number, or a bound and one; public for its test
#[doc(hidden)]
pub fn is_whole(_cell: &str) -> bool {
    false
}

/// 0.4.2's `_AFTER_COMMA`: what is left of a number past its comma; public for its test
#[doc(hidden)]
pub fn is_after_comma(_cell: &str) -> bool {
    false
}

/// 0.4.2's `_UNIT_ALONE`: "%", or a unit with a slash; public for its test
#[doc(hidden)]
pub fn is_unit_alone(_cell: &str) -> bool {
    false
}
