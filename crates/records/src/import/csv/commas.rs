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

    pub fn read(&self, _cells: &[&str]) -> Option<Split> {
        None
    }
}
