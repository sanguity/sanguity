//! The upload's files, and that a parse's `Debug` shows no text.

use std::sync::Arc;

use pycompat::date::{Date, DateTime, Offset};
use pycompat::json::Value;
use records::Edition;
use records::import::csv::{IMPORTER, detect, mapper, refusal};
use records::import::{
    Ask, Budget, Data, Files, IMPORTERS, Limits, Open, OpenError, Question, Read, Refusal, Rel,
    Stop, Unfit, Warning,
};
use records::labs::dates::DayMonth;

/// The time the reads here are made
const NOW: DateTime = DateTime {
    date: Date {
        year: 2026,
        month: 3,
        day: 1,
    },
    hour: 12,
    minute: 0,
    second: 0,
    micro: 0,
    offset: Some(Offset(3600, 0)),
};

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
        ..Read::default()
    };
    let shown = format!("{read:?}");
    assert!(!shown.contains("Kalium"), "{shown}");
    for part in ["Plain", "Check", "dates: 1", "took: 1"] {
        assert!(shown.contains(part), "{shown}");
    }
}

#[test]
fn the_table_has_the_spreadsheet_importer() {
    assert_eq!(IMPORTERS.len(), 16);
    let csv = IMPORTERS.iter().find(|i| i.name == "csv").unwrap();
    assert_eq!(csv.name, "csv");
    assert_eq!(csv.label, "Lab results spreadsheet (CSV)");
    assert!(csv.reads.is_some() && csv.refusal.is_some());
    assert!(Ask::new(Edition::Phone, NOW).saved.is_empty());
}

/// A spreadsheet that is there and can't be read: it doesn't open, or stops half-way
#[derive(Clone, Copy, Debug)]
enum Broke {
    AtOpening,
    HalfWay,
}

const SHEET: &[u8] = b"Date,Test,Value\n2025-03-14,Kalium,4.1\n";

/// Half of the sheet, then an error
struct Half(&'static [u8]);

impl std::io::Read for Half {
    fn read(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
        let n = std::io::Read::read(&mut self.0, buf)?;
        if n == 0 {
            return Err(std::io::Error::other("broken"));
        }
        Ok(n)
    }
}

impl Open for Broke {
    fn open(&self) -> Result<Box<dyn std::io::Read + '_>, OpenError> {
        match self {
            Broke::AtOpening => Err(OpenError::Unreadable),
            Broke::HalfWay => Ok(Box::new(Half(SHEET.get(..20).unwrap_or_default()))),
        }
    }

    fn size(&self) -> Result<u64, OpenError> {
        u64::try_from(SHEET.len()).map_err(|_| OpenError::Unreadable)
    }

    fn read_at(&self, _at: u64, _buf: &mut [u8]) -> Result<usize, OpenError> {
        Err(OpenError::Unreadable)
    }
}

/// detect, reads, the column mapper, refusal and parse of one file that can't be read, each with a budget of its own
type Answered = (
    Result<f64, Stop>,
    Result<Vec<Rel>, Stop>,
    Result<bool, Stop>,
    Result<Option<Refusal>, Stop>,
    Result<bool, Stop>,
);

fn five(broke: Broke, edition: Edition) -> Answered {
    let file: Arc<dyn Open> = Arc::new(broke);
    let files = Files::new(vec![("a.csv".to_owned(), file)]);
    let ask = Ask::new(edition, NOW);
    let budget = || Budget::new(Limits::default());
    (
        (IMPORTER.detect)(&files, &ask, &mut budget()),
        detect::reads(&files, &ask, &mut budget()),
        mapper::sniff(&files, edition, &mut budget()).map(|found| found.is_some()),
        refusal::refusal(&files, &ask, &mut budget()),
        (IMPORTER.parse)(&files, &ask, &mut budget()).map(|_| true),
    )
}

#[test]
fn on_the_phone_a_file_that_cant_be_read_stops_every_call() {
    for broke in [Broke::AtOpening, Broke::HalfWay] {
        let (detected, reads, sniff, refused, parse) = five(broke, Edition::Phone);
        assert_eq!(detected, Err(Stop::Unreadable), "{broke:?}");
        assert_eq!(reads, Err(Stop::Unreadable), "{broke:?}");
        assert_eq!(sniff, Err(Stop::Unreadable), "{broke:?}");
        assert_eq!(refused, Err(Stop::Unreadable), "{broke:?}");
        assert_eq!(parse, Err(Stop::Unreadable), "{broke:?}");
    }
}

#[test]
fn on_the_server_only_parse_stops_at_a_file_that_cant_be_read() {
    let unfit = Refusal::NotLabSpreadsheet {
        files: vec![("a.csv".to_owned(), Unfit::NoColumnNames)],
        more: 0,
    };
    for broke in [Broke::AtOpening, Broke::HalfWay] {
        let (detected, reads, sniff, refused, parse) = five(broke, Edition::Server);
        assert_eq!(detected, Ok(0.0), "{broke:?}");
        assert_eq!(reads, Ok(Vec::new()), "{broke:?}");
        assert_eq!(sniff, Ok(false), "{broke:?}");
        assert_eq!(refused, Ok(Some(unfit.clone())), "{broke:?}");
        assert_eq!(parse, Err(Stop::Unreadable), "{broke:?}");
    }
}
