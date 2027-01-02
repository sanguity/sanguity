use std::collections::{BTreeMap, BTreeSet};
use std::sync::Arc;
use std::time::Duration;

use pycompat::date::{Date, DateTime, Offset};
use pycompat::json::{self, Value};

use super::{Held, decode, encode};
use crate::Edition;
use crate::import::registry::Given;
use crate::import::{
    AccountKey, Ask, Choice, Column, Columns, Field, HeaderRow, Limits, MoneyOut, SavedLayout, Scan,
};
use crate::labs::dates::DayMonth;
use crate::wall::{Job, WallLimits};

fn value(text: &str) -> Value {
    let options = json::Options {
        max_depth: 8,
        keep_decimals: false,
    };
    json::read(text, &options).map_or(Value::Null, |read| read.value)
}

/// A job with everything a caller can set
fn full(columns: Columns) -> Job {
    let now = DateTime {
        date: Date {
            year: 2027,
            month: 2,
            day: 3,
        },
        hour: 4,
        minute: 5,
        second: 6,
        micro: 7,
        offset: Some(Offset(-18_000, 0)),
    };
    let mut a = Ask::new(Edition::Phone, now);
    a.columns = columns;
    a.header_rows.insert(
        "a.csv".to_owned(),
        HeaderRow {
            line: 2,
            headers: Arc::from(vec!["Date".to_owned(), "Test".to_owned()]),
        },
    );
    a.dates.insert(
        "a.csv".to_owned(),
        BTreeMap::from([('/', DayMonth::DayFirst), ('.', DayMonth::MonthFirst)]),
    );
    a.prefer = Some(DayMonth::DayFirst);
    a.saved.push(SavedLayout {
        id: 7,
        headers: vec!["d".to_owned()],
        columns: vec![(Field::Date, Column::At(0))],
    });
    a.cycle = true;
    a.choose = Some(Choice::new(value(r#"{"accounts": ["x"]}"#)));
    a.hints = vec!["clinic".to_owned()];
    a.money_out = Some(MoneyOut::new(value(r#""negative""#)));
    a.account_key = Some(AccountKey::new("made-up".to_owned()));
    a.scan = Scan::words(&value(r#"{"pages": [], "count": 0}"#));
    a.named = vec![("paid".to_owned(), Column::Named("Paid".to_owned()))];
    a.org = Some(String::new());
    a.tag = Some("tag".to_owned());
    let mut given = Given {
        match_again: true,
        ..Given::default()
    };
    given
        .choose
        .insert("csv".to_owned(), Choice::new(value("{}")));
    given.reported.insert(
        "fhir".to_owned(),
        BTreeSet::from(["Potassium, Blood".to_owned()]),
    );
    given.zips.insert("a.csv".to_owned(), "z.zip".to_owned());
    given.offered.insert("b.pdf".to_owned());
    given.created.insert(7, "2027-01-01".to_owned());
    let mut limits = Limits::of(Edition::Phone);
    limits.zip.ratio = 1000;
    limits.zip.file_bytes = 16 << 30;
    Job {
        chosen: Some("csv".to_owned()),
        given,
        ask: a,
        lab_list: Some(r#"{"labs": {}}"#.to_owned()),
        limits,
        names: vec!["a.csv".to_owned(), "é/\"b\".pdf".to_owned()],
    }
}

fn same(sent: &Job, got: &Job) {
    assert_eq!(got.chosen, sent.chosen);
    assert_eq!(got.lab_list, sent.lab_list);
    assert_eq!(got.limits, sent.limits);
    assert_eq!(got.names, sent.names);
    let (a, b) = (&got.given, &sent.given);
    assert!(a.choose == b.choose && a.reported == b.reported && a.zips == b.zips);
    assert!(a.offered == b.offered && a.match_again == b.match_again && a.created == b.created);
    let (a, b) = (&got.ask, &sent.ask);
    assert!(a.edition == b.edition && a.now == b.now && a.cycle == b.cycle);
    assert!(a.columns == b.columns && a.header_rows == b.header_rows);
    assert!(a.dates == b.dates && a.prefer == b.prefer && a.saved == b.saved);
    assert!(a.choose == b.choose && a.hints == b.hints && a.money_out == b.money_out);
    assert!(a.account_key == b.account_key && a.scan == b.scan && a.named == b.named);
    assert!(a.org == b.org && a.tag == b.tag);
}

/// A job carries a scan's words; what was read of one is no job's
#[test]
fn a_job_with_rows_for_its_scan_is_none() {
    let rows = r#"{"rows": [], "unread": [], "report": {"layout": "quest", "provider": "", "specimen": ""}}"#;
    let mut sent = full(Columns::Known);
    sent.ask.scan = Scan::rows(&value(rows));
    assert!(sent.ask.scan.is_some());
    assert!(decode(&encode(&sent, &WallLimits::default())).is_none());
}

#[test]
fn a_job_comes_out_as_it_went_in() {
    let limits = WallLimits {
        memory: 123 << 20,
        time: Duration::from_millis(2500),
        start: Duration::from_secs(1),
        answer_bytes: 456,
        parsed_bytes: 7,
        wave_bytes: 8,
        copy_file: 9,
        copy_all: 10,
    };
    let all = Columns::All(vec![(Field::Test, Column::Named(String::new()))]);
    let per = Columns::PerFile(BTreeMap::from([(
        "a.csv".to_owned(),
        vec![(Field::Loinc, Column::At(3))],
    )]));
    for columns in [Columns::Known, all, per] {
        let sent = full(columns);
        let (got, held) = decode(&encode(&sent, &limits)).expect("a job");
        same(&sent, &got);
        assert_eq!(
            held,
            Held {
                memory: 123 << 20,
                seconds: 3,
                answer_bytes: 456
            }
        );
    }
    let mut bare = full(Columns::Known);
    bare.chosen = None;
    bare.lab_list = None;
    bare.ask = Ask::new(Edition::Server, bare.ask.now);
    bare.given = Given::default();
    let (got, _) = decode(&encode(&bare, &limits)).expect("a job");
    same(&bare, &got);
    assert!(decode(b"{}").is_none() && decode(b"x").is_none());
}
