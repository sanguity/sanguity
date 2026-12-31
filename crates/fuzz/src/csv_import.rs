//! The `csv` target: any bytes as a spreadsheet upload and what is asked of it, every call of the lab spreadsheet
//! importer under small limits. It panics where a read gives more than a limit allows, and says whether a parse gave an
//! answer. No message here holds any of the input. `records/tests/fuzz_csv.rs` takes this file in too.

use std::hint::black_box;
use std::sync::Arc;

use pycompat::json::Value;
use records::Edition;
use records::import::csv::mapper;
use records::import::{
    Answers, Ask, Budget, Column, Columns, Field, Files, IMPORTERS, Limits, Open, OpenError, Read,
    SavedLayout, check,
};
use records::labs::dates::DayMonth;

pub const LIMITS: Limits = Limits {
    file_bytes: 4096,
    cells: 4000,
    rows: 200,
    held_bytes: 1 << 20,
    answer_bytes: 256 << 10,
    total_bytes: 272 << 10,
};

pub struct Held(pub Vec<u8>);

impl Open for Held {
    fn open(&self) -> Result<Box<dyn std::io::Read + '_>, OpenError> {
        Ok(Box::new(self.0.as_slice()))
    }

    fn size(&self) -> Result<u64, OpenError> {
        u64::try_from(self.0.len()).map_err(|_| OpenError::Unreadable)
    }

    fn read_at(&self, _at: u64, _buf: &mut [u8]) -> Result<usize, OpenError> {
        Err(OpenError::Unreadable)
    }
}

/// The last bytes of the input choose, so that a spreadsheet given as it is stays one: what is left, and the choice
fn take(data: &[u8]) -> (&[u8], u8) {
    data.split_last()
        .map_or((data, 0), |(&last, rest)| (rest, last))
}

fn ask(data: &[u8]) -> (&[u8], Ask, usize) {
    let (data, edition) = take(data);
    let (data, prefer) = take(data);
    let (data, mapped) = take(data);
    let (data, column) = take(data);
    let (data, cut) = take(data);
    let mut a = Ask::new(if edition % 2 == 0 {
        Edition::Server
    } else {
        Edition::Phone
    });
    a.prefer = match prefer % 3 {
        0 => None,
        1 => Some(DayMonth::MonthFirst),
        _ => Some(DayMonth::DayFirst),
    };
    // up to three fields from the one chosen, so that a choice may name a column twice
    let fields = Field::ALL.iter().skip(usize::from(mapped % 16));
    let map: Vec<_> = fields
        .take(1 + usize::from(mapped / 16 % 3))
        .zip(0_u8..)
        .map(|(&field, i)| {
            let column = if column % 2 == 0 {
                Column::At(usize::from((column / 2).wrapping_add(i)))
            } else {
                Column::Named("Value".to_owned())
            };
            (field, column)
        })
        .collect();
    if !map.is_empty() {
        a.columns = if mapped < 128 {
            Columns::All(map)
        } else {
            Columns::PerFile([("a.csv".to_owned(), map)].into())
        };
    }
    let (data, answers) = take(data);
    let how = |first: bool| {
        if first {
            DayMonth::MonthFirst
        } else {
            DayMonth::DayFirst
        }
    };
    let chosen: Answers = ['/', '.', '-']
        .into_iter()
        .zip([1_u8, 2, 4])
        .filter(|&(_, bit)| answers & bit != 0)
        .map(|(sep, bit)| (sep, how(answers & (bit << 3) != 0)))
        .collect();
    for rel in ["a.csv", "b.csv"] {
        a.dates.insert(rel.to_owned(), chosen.clone());
    }
    if answers >= 128 {
        let names = ["HGB", "Glucose", "a", "4"];
        a.names = a.names.as_reported(names.map(str::to_owned).into());
    }
    // where the input is cut into two files
    let at = data.len().saturating_mul(usize::from(cut)) / 256;
    (data, a, at)
}

/// Every text of an answer, as often as it holds it
fn texts(v: &Value) -> usize {
    match v {
        Value::Str(s) => s.len(),
        Value::Array(items) => items.iter().map(texts).sum(),
        Value::Object(map) => map.iter().map(|(_, v)| texts(v)).sum(),
        _ => 0,
    }
}

/// Holds an answer to the limits it was read within
fn within(read: &Read) {
    // the words of the answer that aren't counted are under as much again
    let most = LIMITS.answer_bytes.saturating_mul(2);
    let data = read.data.node().into_value();
    assert!(u64::try_from(texts(&data)).is_ok_and(|n| n <= most));
    let results = match &data {
        Value::Object(data) => match data.get("events") {
            Some(Value::Array(events)) => events.len(),
            _ => 0,
        },
        _ => 0,
    };
    // a result and a day for each row at most
    assert!(u64::try_from(results).is_ok_and(|n| n <= LIMITS.rows.saturating_mul(2)));
}

pub fn csv(data: &[u8]) -> bool {
    let (data, mut a, at) = ask(data);
    let (first, second) = data.split_at_checked(at).unwrap_or((data, &[]));
    let files: Vec<(String, Arc<dyn Open>)> = [("b.csv", first), ("a.csv", second)]
        .into_iter()
        .filter(|(_, bytes)| !bytes.is_empty())
        .map(|(rel, bytes)| {
            let file: Arc<dyn Open> = Arc::new(Held(bytes.to_vec()));
            (rel.to_owned(), file)
        })
        .collect();
    let files = Files::new(files);
    let budget = || Budget::new(LIMITS);
    for importer in IMPORTERS {
        black_box((importer.detect)(&files, &a, &mut budget()).is_ok());
        if let Some(reads) = importer.reads {
            black_box(reads(&files, &a, &mut budget()).is_ok());
        }
        if let Some(refusal) = importer.refusal
            && let Ok(Some(refused)) = refusal(&files, &a, &mut budget())
        {
            black_box(refused.said(a.edition));
        }
        if let Ok(Some(sniffed)) = mapper::sniff(&files, &mut budget()) {
            let saved: Vec<SavedLayout> = sniffed
                .iter()
                .map(|(_, s)| SavedLayout {
                    id: 1,
                    headers: s.lookup_headers.clone(),
                    columns: Vec::new(),
                })
                .collect();
            black_box(mapper::match_layouts(&sniffed, &saved).is_ok());
            a.header_rows = mapper::header_rows(&sniffed);
        }
    }
    let mut answered = false;
    for importer in IMPORTERS {
        match (importer.parse)(&files, &a, &mut budget()) {
            Ok(read) => {
                within(&read);
                black_box(check(&read));
                answered = true;
            }
            Err(records::import::Stop::Refused(refused)) => {
                black_box(refused.said(a.edition));
            }
            Err(records::import::Stop::Unreadable) => {}
        }
    }
    answered
}
