//! The upload's files, and that a parse's `Debug` shows no text.

use std::sync::Arc;

use pycompat::json::Value;
use records::Edition;
use records::import::{Ask, Data, Files, IMPORTERS, Open, OpenError, Question, Read, Warning};
use records::labs::dates::DayMonth;

struct Held(&'static [u8]);

impl Open for Held {
    fn open(&self) -> Result<Box<dyn std::io::Read + '_>, OpenError> {
        Ok(Box::new(self.0))
    }

    fn size(&self) -> Result<u64, OpenError> {
        u64::try_from(self.0.len()).map_err(|_| OpenError::Unreadable)
    }

    fn read_at(&self, _at: u64, _buf: &mut [u8]) -> Result<usize, OpenError> {
        Err(OpenError::Unreadable)
    }
}

fn files() -> Files {
    let file = |name: &str, bytes: &'static [u8]| {
        let held: Arc<dyn Open> = Arc::new(Held(bytes));
        (name.to_owned(), held)
    };
    Files::new(vec![
        file("c.csv", b"c"),
        file("a.csv", b"aa"),
        file("b.csv", b"bbb"),
    ])
}

fn names(files: &Files) -> Vec<&str> {
    files.iter().map(|(rel, _)| rel.as_str()).collect()
}

#[test]
fn only_keeps_the_order() {
    let all = files();
    assert_eq!(names(&all), ["c.csv", "a.csv", "b.csv"]);
    let some = all.only(&["b.csv".to_owned(), "c.csv".to_owned(), "z.csv".to_owned()]);
    assert_eq!(names(&some), ["c.csv", "b.csv"]);
    assert_eq!(some.get(&"b.csv".to_owned()).unwrap().size(), Ok(3));
    assert!(some.get(&"a.csv".to_owned()).is_none());
}

#[test]
fn a_parse_shows_counts_and_kinds_alone() {
    let k = || "Kalium".to_owned();
    let read = Read {
        data: Data::Value(Value::Str(k())),
        warnings: vec![Warning::Plain(k()), Warning::Check(k())],
        dates: vec![(
            k(),
            vec![Question {
                sep: '/',
                sample: k(),
                items: vec![k()],
                n: 1,
                read_as: DayMonth::DayFirst,
                chosen: false,
            }],
        )],
        took: vec![k()],
    };
    let shown = format!("{read:?}");
    assert!(!shown.contains("Kalium"), "{shown}");
    for part in ["Plain", "Check", "dates: 1", "took: 1"] {
        assert!(shown.contains(part), "{shown}");
    }
}

#[test]
fn the_table_has_the_spreadsheet_importer() {
    assert_eq!(IMPORTERS.len(), 1);
    let csv = IMPORTERS.first().unwrap();
    assert_eq!(csv.name, "csv");
    assert_eq!(csv.label, "Lab results spreadsheet (CSV)");
    assert!(csv.reads.is_some() && csv.refusal.is_some());
    assert!(Ask::new(Edition::Phone).saved.is_empty());
}
