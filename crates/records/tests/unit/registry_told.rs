use std::collections::BTreeMap;
use std::sync::Arc;

use pycompat::date::{Date, DateTime, Offset};
use pycompat::json::{self, Options, Value};

use super::{Given, kept_unchosen, told};
use crate::Edition;
use crate::import::{
    AccountKey, Ask, Choice, Column, Columns, Data, DayMonth, HeaderRow, IMPORTERS, MoneyOut, Scan,
};

/// An ask with everything a caller can set
fn full() -> Ask {
    let now = DateTime {
        date: Date {
            year: 2027,
            month: 1,
            day: 1,
        },
        hour: 0,
        minute: 0,
        second: 0,
        micro: 0,
        offset: Some(Offset(0, 0)),
    };
    let mut a = Ask::new(Edition::Server, now);
    a.columns = Columns::PerFile(BTreeMap::new());
    a.header_rows.insert(
        "a.csv".to_owned(),
        HeaderRow {
            line: 0,
            headers: Arc::from([]),
        },
    );
    a.dates.insert("a.csv".to_owned(), Default::default());
    a.prefer = Some(DayMonth::DayFirst);
    a.cycle = true;
    a.hints = vec!["a".to_owned()];
    a.money_out = Some(MoneyOut::new(Value::Bool(true)));
    a.account_key = Some(AccountKey::new("k".to_owned()));
    let mut words = json::Object::new();
    words.insert(
        json::Key::from("pages".to_owned()),
        Value::Array(Vec::new()),
    );
    a.scan = Scan::words(&Value::Object(words));
    a.named = vec![("date".to_owned(), Column::At(0))];
    a
}

#[test]
fn each_importer_is_told_what_is_its_own() {
    let a = full();
    for importer in IMPORTERS {
        let flags = importer.flags;
        let chooses = flags.chooses.is_some();
        let got = told(importer, &a, &Given::default());
        let spreadsheet = importer.name == "csv";
        let cases = [
            ("cycle", got.cycle, flags.reads_cycle),
            ("scan", got.scan.is_some(), flags.reads_scan),
            ("money", got.money_out.is_some(), flags.money_out),
            ("columns", got.columns != Columns::Known, spreadsheet),
            ("header rows", !got.header_rows.is_empty(), spreadsheet),
            ("dates", !got.dates.is_empty(), flags.asks_dates),
            ("prefer", got.prefer.is_some(), flags.asks_dates),
            ("hints", !got.hints.is_empty(), chooses),
            (
                "account",
                got.account_key.is_some(),
                chooses && flags.account_lookups,
            ),
            ("choice", got.choose.is_some(), flags.all_first),
            ("named", !got.named.is_empty(), true),
        ];
        for (what, told, wanted) in cases {
            assert_eq!(told, wanted, "{} {what}", importer.name);
        }
    }
}

fn data(text: &str) -> Data {
    let options = Options {
        max_depth: 16,
        keep_decimals: false,
    };
    let read = json::read(text, &options);
    Data::Value(read.map(|r| r.value).unwrap_or(Value::Null))
}

#[test]
fn a_choice_given_is_told_to_its_own_format() {
    let chosen = Choice::new(Value::Bool(true));
    let formats: Vec<&str> = IMPORTERS.iter().filter_map(|i| i.flags.chooses).collect();
    for format in formats {
        let given = Given {
            choose: BTreeMap::from([(format.to_owned(), chosen.clone())]),
            ..Given::default()
        };
        for importer in IMPORTERS {
            let got = told(importer, &full(), &given).choose;
            if importer.flags.chooses == Some(format) {
                assert!(got == Some(chosen.clone()), "{}", importer.name);
            }
        }
    }
}

#[test]
fn payments_kept_without_a_choice_are_seen() {
    assert!(kept_unchosen(&data(
        r#"{"outOfPocket": {"payments": [1]}}"#
    )));
    for none in [
        r#"{"outOfPocket": {"payments": []}}"#,
        r#"{"outOfPocket": {}}"#,
        "{}",
    ] {
        assert!(!kept_unchosen(&data(none)), "{none}");
    }
}
