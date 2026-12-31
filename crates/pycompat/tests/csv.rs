//! The csv reader: against what Python's read (`python3 tools/pycompat_data.py csv`), and a few cases by hand.

mod quoted;

use pycompat::csv::{CsvError, ReadError, Reader, Row};
use pycompat::json::{Int, Options, Value, read};
use quoted::unquoted;

const TABLE: &str = include_str!("data/csv.tsv");
const NESTED: Options = Options {
    max_depth: 3,
    keep_decimals: false,
};

/// One read, as the table has it
#[derive(Debug, PartialEq)]
enum Got {
    Row(usize, bool, Vec<String>),
    Error(usize, String),
}

fn all(text: &str, delimiter: char) -> Vec<Got> {
    let mut reader = Reader::new(text, delimiter);
    let mut row = Row::default();
    let mut out = Vec::new();
    loop {
        match reader.read(&mut row, usize::MAX) {
            Ok(false) => return out,
            Ok(true) => {
                assert_eq!(row.len(), row.iter().count());
                assert_eq!(row.get(row.len()), None);
                let cells: Vec<String> = row.iter().map(str::to_owned).collect();
                for (at, cell) in cells.iter().enumerate() {
                    assert_eq!(row.get(at), Some(cell.as_str()));
                }
                out.push(Got::Row(reader.line(), reader.ended_in_quote(), cells));
            }
            Err(ReadError::Csv(e)) => {
                assert!(row.is_empty());
                out.push(Got::Error(reader.line(), e.said().to_owned()));
            }
            Err(other) => out.push(Got::Error(reader.line(), format!("{other:?}"))),
        }
    }
}

fn items(value: &Value) -> Option<&[Value]> {
    match value {
        Value::Array(items) => Some(items),
        _ => None,
    }
}

fn number(value: &Value) -> Option<usize> {
    match value {
        Value::Int(Int::Small(n)) => usize::try_from(*n).ok(),
        _ => None,
    }
}

fn string(value: &Value) -> Option<String> {
    match value {
        Value::Str(text) => Some(text.clone()),
        _ => None,
    }
}

/// What the table says of one read; None if it doesn't
fn python(read: &Value) -> Option<Got> {
    match items(read)? {
        [line, words] => Some(Got::Error(number(line)?, string(words)?)),
        [line, ended, cells] => Some(Got::Row(
            number(line)?,
            number(ended)? == 1,
            items(cells)?.iter().map(string).collect::<Option<_>>()?,
        )),
        _ => None,
    }
}

#[test]
fn reads_match_python() {
    let mut rows = 0;
    for line in TABLE.lines() {
        let [text, delimiter, reads] = line.split('\t').collect::<Vec<_>>()[..] else {
            panic!("row {}: not three cells", rows + 1);
        };
        let text = unquoted(text).unwrap();
        let delimiter = unquoted(delimiter).unwrap().chars().next().unwrap();
        let reads = read(reads, &NESTED).unwrap();
        assert!(!reads.mended);
        let wanted: Vec<Got> = items(&reads.value)
            .unwrap()
            .iter()
            .map(|read| python(read).unwrap())
            .collect();
        assert_eq!(all(&text, delimiter), wanted, "row {}: {text:?}", rows + 1);
        rows += 1;
    }
    assert!(rows > 2000, "only {rows} rows");
}

/// The rows of a text read without an error
fn cells(text: &str) -> Option<Vec<Vec<String>>> {
    all(text, ',')
        .into_iter()
        .map(|got| match got {
            Got::Row(_, _, cells) => Some(cells),
            Got::Error(..) => None,
        })
        .collect()
}

#[test]
fn the_limit_is_131072_characters_not_bytes() {
    let most = "ü".repeat(131_072);
    assert_eq!(cells(&most).unwrap(), [[most.clone()]]);
    assert_eq!(cells(&format!("\"{most}\"")).unwrap(), [[most.clone()]]);

    let text = format!("a\n\"x\n{most}\"\nb,c\n");
    let mut reader = Reader::new(&text, ',');
    let mut row = Row::default();
    assert_eq!(reader.read(&mut row, 9), Ok(true));
    assert_eq!(
        reader.read(&mut row, 9),
        Err(ReadError::Csv(CsvError::FieldTooLong))
    );
    assert_eq!((row.len(), row.iter().count()), (0, 0));
    assert_eq!(reader.line(), 3);
    assert_eq!(
        CsvError::FieldTooLong.said(),
        "field larger than field limit (131072)"
    );
    // as Python's: the rest of that line is gone, and the next is read
    assert_eq!(reader.read(&mut row, 9), Ok(true));
    assert_eq!(row.iter().collect::<Vec<_>>(), ["b", "c"]);
    assert_eq!(reader.read(&mut row, 9), Ok(false));
}

#[test]
fn an_open_quote_runs_to_the_end() {
    assert_eq!(
        all("a,\"b\nc,d\n", ','),
        vec![Got::Row(
            2,
            true,
            vec!["a".to_owned(), "b\nc,d\n".to_owned()]
        )]
    );
}

#[test]
fn a_blank_line_is_a_row_of_none() {
    assert_eq!(
        cells("a\n\nb\n").unwrap(),
        vec![vec!["a".to_owned()], vec![], vec!["b".to_owned()]]
    );
    assert_eq!(cells("").unwrap(), Vec::<Vec<String>>::new());
}

#[test]
fn line_counts_line_breaks_in_quotes() {
    let lines: Vec<usize> = all("\"a\nb\nc\",d\ne\n", ',')
        .into_iter()
        .map(|got| match got {
            Got::Row(line, _, _) | Got::Error(line, _) => line,
        })
        .collect();
    assert_eq!(lines, [3, 4]);
}

#[test]
fn a_row_has_the_most_cells_given_or_is_refused() {
    // a cell ended every way: by a delimiter, a line break or the text's end, plain, quoted, or empty
    for text in [
        "a,b,c",
        ",,",
        "a,",
        "a",
        "\"a\",\"b\"",
        "\"a\"",
        "\"a",
        "a,\"b\nc",
        "a\n",
        "a,\n",
        "\"a\"\n",
        "a\r",
        "a,\r\n",
        "\"a\"\r",
        "a,b\r",
    ] {
        let mut row = Row::default();
        assert_eq!(
            Reader::new(text, ',').read(&mut row, usize::MAX),
            Ok(true),
            "{text:?}"
        );
        let cells = row.len();
        assert_eq!(
            Reader::new(text, ',').read(&mut row, cells),
            Ok(true),
            "{text:?}"
        );
        assert_eq!(row.len(), cells, "{text:?}");
        let mut reader = Reader::new(text, ',');
        assert_eq!(
            reader.read(&mut row, cells - 1),
            Err(ReadError::TooManyCells),
            "{text:?}"
        );
        assert_eq!((row.len(), row.iter().count()), (0, 0), "{text:?}");
        assert!(!reader.ended_in_quote(), "{text:?}");
    }
}

#[test]
fn a_blank_line_costs_no_cell() {
    let mut reader = Reader::new("\n\r\n\n", ',');
    let mut row = Row::default();
    for _ in 0..3 {
        assert_eq!(reader.read(&mut row, 0), Ok(true));
        assert!(row.is_empty());
    }
    assert_eq!(reader.read(&mut row, 0), Ok(false));
}

#[test]
fn a_huge_rows_room_is_not_kept() {
    let huge = format!("{}\na,b\n", "x,".repeat(1_000_000));
    let mut reader = Reader::new(&huge, ',');
    let mut row = Row::default();
    assert_eq!(reader.read(&mut row, usize::MAX), Ok(true));
    assert!(row.room() > 4_000_000, "{}", row.room());
    assert_eq!(reader.read(&mut row, usize::MAX), Ok(true));
    assert_eq!(row.iter().collect::<Vec<_>>(), ["a", "b"]);
    assert!(row.room() < 200_000, "{}", row.room());

    // and none after an error
    assert_eq!(
        Reader::new(&huge, ',').read(&mut row, 900_000),
        Err(ReadError::TooManyCells)
    );
    assert!(row.room() < 200_000, "{}", row.room());
}
