//! CSV rows as Python's `csv.writer` writes them (`python3 tools/pycompat_data.py csv_rows`)

use pycompat::json::{self, Int, Options, Value};
use records::write::csv::{Cell, row};

const ROWS: &str = include_str!("data/csv_rows.tsv");

fn json_of(text: &str) -> Value {
    let options = Options {
        max_depth: 8,
        keep_decimals: false,
    };
    json::read(text, &options).map_or(Value::Null, |read| read.value)
}

fn cell(value: &Value) -> Cell<'_> {
    let Value::Array(pair) = value else {
        return Cell::AsIs("not a cell");
    };
    match pair.as_slice() {
        [Value::Int(Int::Small(0)), Value::Str(text)] => Cell::AsIs(text),
        [Value::Int(Int::Small(1)), Value::Str(text)] => Cell::NoFormula(text),
        _ => Cell::AsIs("not a cell"),
    }
}

#[test]
fn csv_matches_python() {
    let mut compared = 0;
    let mut wrong = Vec::new();
    for (number, line) in (1..).zip(ROWS.lines()) {
        let (cells, written) = line.split_once('\t').unwrap();
        let Value::Array(cells) = json_of(cells) else {
            continue;
        };
        let cells: Vec<Cell<'_>> = cells.iter().map(cell).collect();
        if Value::Str(row(&cells)) != json_of(written) {
            wrong.push(number);
        }
        compared += 1;
    }
    assert!(compared > 1500, "{compared}");
    assert!(wrong.is_empty(), "rows {wrong:?}");
}
