//! CSV as Python's `csv.writer` writes it with its usual dialect, lines ending in CR LF.

/// One cell of a row
#[derive(Clone, Copy)]
pub enum Cell<'a> {
    /// Written as it is
    AsIs(&'a str),
    /// Text a spreadsheet isn't to read as a formula, as `taxreport._cell` writes it
    NoFormula(&'a str),
}

/// A first character that makes a spreadsheet read a cell as a formula
const FORMULA: [char; 6] = ['=', '+', '-', '@', '\t', '\r'];

/// One line, its CR LF too
pub fn row(cells: &[Cell<'_>]) -> String {
    let mut out = String::new();
    for (i, &cell) in cells.iter().enumerate() {
        if i > 0 {
            out.push(',');
        }
        let (guard, text) = match cell {
            Cell::AsIs(text) => ("", text),
            Cell::NoFormula(text) if text.starts_with(FORMULA) => ("'", text),
            Cell::NoFormula(text) => ("", text),
        };
        // a line of one empty cell is quoted, so that it isn't read as a line of none
        let alone = cells.len() == 1 && text.is_empty();
        if alone || text.contains([',', '"', '\r', '\n']) {
            out.push('"');
            out.push_str(guard);
            for (n, part) in text.split('"').enumerate() {
                if n > 0 {
                    out.push_str("\"\"");
                }
                out.push_str(part);
            }
            out.push('"');
        } else {
            out.push_str(guard);
            out.push_str(text);
        }
    }
    out.push_str("\r\n");
    out
}
