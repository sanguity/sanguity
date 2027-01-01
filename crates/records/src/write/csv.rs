//! CSV as Python's `csv.writer` writes it with its usual dialect, lines ending in CR LF.

/// One cell of a row
#[derive(Clone, Copy)]
pub enum Cell<'a> {
    /// Written as it is
    AsIs(&'a str),
    /// Text a spreadsheet isn't to read as a formula, as `taxreport._cell` writes it
    NoFormula(&'a str),
}

/// One line, its CR LF too
pub fn row(_cells: &[Cell<'_>]) -> String {
    String::new()
}
