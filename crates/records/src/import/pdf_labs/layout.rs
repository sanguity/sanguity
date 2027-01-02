//! What the layouts of lab reports share: the trait each is, and the reading of one cell as a value, a unit or a range

use super::report::{self, Report};
use crate::import::{Budget, Stop};
use crate::labs::names::LabNames;

/// A line of a page that isn't blank, its end trimmed
pub type Line<'a> = &'a str;

/// One result of a table line, as printed
#[derive(Clone, Copy, PartialEq, Eq)]
pub struct Row<'a> {
    pub name: &'a str,
    pub value: &'a str,
    pub flag: &'a str,
    pub unit: &'a str,
    pub range: &'a str,
}

/// A table line's cells: what is between gaps of two spaces or more
pub fn cells(_line: &str) -> Vec<&str> {
    Vec::new()
}

/// The patterns a layout's reading of a page takes
pub struct Patterns {}

/// One lab's report layout
pub trait Layout: Sync {
    /// The short id its records' keys have
    fn name(&self) -> &'static str;

    /// The lab, as shown on the results
    fn label(&self) -> &'static str;

    /// The source tag on its points and lab days
    fn source(&self) -> &'static str;

    fn patterns(&self) -> &'static Patterns;

    /// Whether the first page's lines are this lab's report
    fn known(&self, lines: &[Line]) -> Result<bool, Stop>;

    /// A table line, split where the text has a gap of two spaces or more; None for one that isn't a result here
    fn row<'a>(&self, cells: &[&'a str]) -> Result<Option<Row<'a>>, Stop>;

    /// The results of a report's pages, None for a page that couldn't be read
    fn rows(
        &self,
        pages: &[Option<String>],
        names: &LabNames,
        b: &mut Budget,
    ) -> Result<Report, Stop>
    where
        Self: Sized,
    {
        report::read(self, pages, names, b)
    }
}
