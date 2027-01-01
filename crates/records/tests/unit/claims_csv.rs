//! Which column each header names, as the server reads it (the `field` rows of tests/data/claims_csv.tsv)

use pycompat::json::{self, Options, Value};

use super::{Col, field};

const TABLE: &str = include_str!("../data/claims_csv.tsv");

fn read(text: &str) -> Value {
    let options = Options {
        max_depth: 8,
        keep_decimals: false,
    };
    json::read(text, &options).map_or(Value::Null, |read| read.value)
}

#[test]
fn headers_name_the_columns_the_server_reads_them_as() {
    let mut found = 0;
    let mut differ = Vec::new();
    for line in TABLE.lines() {
        let mut parts = line.split('\t');
        if parts.next() != Some("field") {
            continue;
        }
        found += 1;
        let args = parts.next().map_or(Value::Null, read);
        let header = match &args {
            Value::Array(args) => match args.first() {
                Some(Value::Str(header)) => header.clone(),
                _ => String::new(),
            },
            _ => String::new(),
        };
        let expected = match parts.next().map(read) {
            Some(Value::Str(name)) => Some(name),
            _ => None,
        };
        let got = field(&header).map(|col| col.name().to_owned());
        if got != expected {
            differ.push((header, got, expected));
        }
    }
    assert!(found > 190, "{found} rows");
    assert_eq!(differ, Vec::new());
}

#[test]
fn every_column_has_a_name_and_spellings_that_name_it() {
    for col in Col::ALL {
        assert!(!col.name().is_empty());
        assert!(!col.spellings().is_empty());
        for spelling in col.spellings() {
            assert_eq!(field(spelling), Some(col), "{spelling}");
        }
    }
}
