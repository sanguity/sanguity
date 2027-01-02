//! What every importer is told and gives back: the table of importers, the command's request, what `{:?}` shows and
//! the estimate's number.

#[path = "../examples/import/request.rs"]
mod request;

use std::fs;

use pycompat::date::{Date, DateTime, Offset};
use pycompat::json::{self, Options, Value};
use records::Edition;
use records::import::people::{Person, Said};
use records::import::registry::Given;
use records::import::unread::{How, unread_said};
use records::import::{
    AccountKey, Applied, Ask, Budget, Choice, Column, IMPORTERS, Limits, MoneyOut, Notes, Offered,
    OverEstimate, Read, Refusal, Scan, Signs, Warning, Withdrawn,
};
use records::labs::days::impossible_said;

const MIB: u64 = 1024 * 1024;

/// The time an [`Ask`] made here is of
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

type Flags = (
    bool,
    bool,
    bool,
    Option<&'static str>,
    bool,
    bool,
    Option<&'static [&'static str]>,
    bool,
    bool,
);
const NOTHING: Flags = (false, false, false, None, false, false, None, false, false);
const DATES: Flags = (false, true, false, None, false, false, None, false, false);
const REMEMBERED: Option<&[&str]> = Some(&["categories", "words"]);

/// Name, label, whether it has `reads`, `refusal`, `own` and `exports`, its flags, what it brings and its events' kinds
type Entry = (
    &'static str,
    &'static str,
    [bool; 4],
    Flags,
    Option<&'static [&'static str]>,
    Option<&'static [&'static str]>,
);

const CHART: &[&str] = &[
    "source",
    "upcoming",
    "problems",
    "milestones",
    "clinicWeights",
    "outOfPocket",
    "familyHistory",
];
const CHART_AND_WATCH: &[&str] = &[
    "source",
    "upcoming",
    "problems",
    "milestones",
    "clinicWeights",
    "outOfPocket",
    "familyHistory",
    "watch",
];
const CLAIMS: Option<&[&str]> = Some(&["claim", "rx"]);
const LABS: Option<&[&str]> = Some(&["lab", "labitem"]);
const PAYMENT: &[&str] = &["outOfPocket"];
const NO_EVENTS: Option<&[&str]> = Some(&[]);

/// In the order of their names, which is how ties go
#[rustfmt::skip]
const TABLE: [Entry; 16] = [
    ("apple-health", "Apple Health (export.xml)", [true, false, false, true],
        (true, false, false, None, false, false, None, false, false), Some(CHART_AND_WATCH), None),
    ("bcbs", "Blue Cross Blue Shield claims (claims.json)", [true, false, false, false], NOTHING, Some(&[]), CLAIMS),
    ("carespace", "CareSpace / OncoEMR portal export", [true, false, false, true], NOTHING, Some(CHART), None),
    ("ccda", "C-CDA health summary (XML)", [false, false, false, false], NOTHING, Some(CHART), None),
    ("claims-csv", "Insurance claims spreadsheet (EOB CSV)", [true, false, false, false], DATES, Some(&[]), CLAIMS),
    ("csv", "Lab results spreadsheet (CSV)", [true, true, false, false], DATES, Some(&[]), LABS),
    ("epic-mychart", "Epic MyChart export", [true, false, false, true], NOTHING, Some(CHART), None),
    ("fhir", "FHIR records (Apple Health, Blue Button, patient portals)", [false, false, false, false],
        NOTHING, Some(CHART_AND_WATCH), None),
    ("payments-csv", "Payments spreadsheet (CSV)", [true, false, false, false],
        (false, true, true, Some("csv"), true, false, REMEMBERED, false, false), Some(PAYMENT), NO_EVENTS),
    ("payments-firefly", "Firefly III", [false, false, false, false],
        (false, false, false, Some("firefly"), false, false, None, false, false), Some(PAYMENT), NO_EVENTS),
    ("payments-ofx", "OFX or QFX", [false, false, false, false],
        (false, false, false, Some("ofx"), false, true, None, false, false), Some(PAYMENT), NO_EVENTS),
    ("payments-qif", "QIF", [false, false, false, false],
        (false, false, false, Some("qif"), false, false, REMEMBERED, false, false), Some(PAYMENT), NO_EVENTS),
    ("pdf-labs", "Lab report PDF (Quest, Labcorp)", [true, false, false, false], NOTHING, Some(&[]),
        Some(&["lab", "labitem", "document"])),
    ("sanguity", "Sanguity data or export", [true, false, true, true],
        (false, false, false, None, false, false, None, false, true), None, None),
    ("scan-labs", "Lab results read from a scanned report", [false, false, false, false],
        (false, false, false, None, false, false, None, true, false), Some(&[]), LABS),
    ("uhc", "UnitedHealthcare claims (claims.json)", [true, false, false, false], NOTHING, Some(&[]), CLAIMS),
];

#[test]
fn every_importer_says_what_it_doesnt_do() {
    let said: Vec<Entry> = IMPORTERS
        .iter()
        .map(|i| {
            let f = i.flags;
            (
                i.name,
                i.label,
                [
                    i.reads.is_some(),
                    i.refusal.is_some(),
                    i.own.is_some(),
                    i.exports.is_some(),
                ],
                (
                    f.reads_cycle,
                    f.asks_dates,
                    f.money_out,
                    f.chooses,
                    f.all_first,
                    f.account_lookups,
                    f.remembers,
                    f.reads_scan,
                    f.imports,
                ),
                i.brings,
                i.kinds,
            )
        })
        .collect();
    assert_eq!(said, TABLE);
}

fn value(text: &str) -> Value {
    let options = Options {
        max_depth: 8,
        keep_decimals: false,
    };
    json::read(text, &options).map_or(Value::Null, |read| read.value)
}

#[test]
fn the_command_takes_every_new_field() {
    let folder = std::env::temp_dir().join(format!("import-request-{}", std::process::id()));
    fs::create_dir_all(&folder).unwrap();
    let load = |json: &str| {
        fs::write(folder.join("request.json"), json).unwrap();
        request::load(&folder).unwrap()
    };
    let bare = r#"{"importer": "csv", "files": [], "call": "parse", "edition": "server"}"#;
    let ask = load(bare).ask;
    assert!(!ask.cycle && ask.choose.is_none() && ask.hints.is_empty());
    assert!(ask.money_out.is_none() && ask.account_key.is_none() && ask.scan.is_none());
    assert!(ask.named.is_empty() && ask.org.is_none() && ask.tag.is_none());
    assert!(ask.parts.is_none());

    let mut full = load(
        r#"{"importer": "payments-csv", "files": [], "call": "parse", "edition": "phone",
            "now": "2026-03-01T08:30:00+01:00", "cycle": true, "choose": {"all": false},
            "hints": ["Maple Pharmacy"], "money_out": "negative", "account_key": "abab",
            "scan": {"pages": []}, "mapping": {"payee": "Shop", "amount": 2}, "org": "Maple Grove",
            "tag": "maple"}"#,
    );
    assert_eq!(
        (full.importer.as_str(), full.files.iter().count()),
        ("payments-csv", 0)
    );
    assert!(full.call == request::Call::Parse);
    let ask = std::mem::replace(&mut full.ask, Ask::new(Edition::Phone, NOW));
    assert!(Some(ask.now) == DateTime::parse("2026-03-01T08:30:00+01:00"));
    assert!(ask.cycle);
    assert!(ask.choose.map(|c| c.value().clone()) == Some(value(r#"{"all": false}"#)));
    assert_eq!(ask.hints, ["Maple Pharmacy"]);
    assert!(ask.money_out.map(|m| m.value().clone()) == Some(value(r#""negative""#)));
    assert_eq!(
        ask.account_key.as_ref().map(AccountKey::as_str),
        Some("abab")
    );
    assert!(ask.scan.map(|s| s.value().clone()) == Some(value(r#"{"pages": []}"#)));
    assert!(
        ask.named
            == [
                ("payee".to_owned(), Column::Named("Shop".to_owned())),
                ("amount".to_owned(), Column::At(2)),
            ]
    );
    assert_eq!(ask.org.as_deref(), Some("Maple Grove"));
    assert_eq!(ask.tag.as_deref(), Some("maple"));

    // none and no name are two things
    for (said, is) in [("null", None), (r#""""#, Some(""))] {
        let json = format!(
            r#"{{"importer": "csv", "files": [], "call": "parse", "edition": "server", "org": {said}, "tag": {said}}}"#
        );
        let ask = load(&json).ask;
        assert_eq!((ask.org.as_deref(), ask.tag.as_deref()), (is, is));
    }

    // a lab spreadsheet's choice for each file names no column of another spreadsheet
    let per_file = r#"{"importer": "csv", "files": [], "call": "parse", "edition": "server",
        "mapping": {"a.csv": {"date": "Day"}}}"#;
    assert!(load(per_file).ask.named.is_empty());
    fs::remove_dir_all(&folder).unwrap();
}

#[test]
fn debug_never_shows_the_file() {
    let k = || "Kalium".to_owned();
    let v = || Value::Str(k());
    let person = || Person {
        name: k(),
        born: k(),
    };
    let scan = Scan::words(&value(r#"{"pages": [{"lines": ["Kalium"]}]}"#)).unwrap();
    let read = Read {
        warnings: vec![Warning::LeftOut {
            text: k(),
            what: vec![k()],
        }],
        notes: Notes {
            impossible: vec![k()],
            whose: vec![person()],
            told: vec![(k(), Some(k()))],
            passed_over: [k()].into(),
            unsure: [k()].into(),
        },
        choices: Some(Offered::new(v())),
        choice: Some(Applied::new(v())),
        signs: Some(Signs::new(v())),
        scan: Some(scan),
        withdrawn: vec![Withdrawn {
            key: k(),
            server: Some(k()),
            at: Some(k()),
            what: vec![k()],
        }],
        ..Read::default()
    };
    let said = Said {
        text: vec![k()],
        differs: true,
    };
    let shown = format!(
        "{read:?} {:?} {:?} {:?} {:?} {:?}",
        Choice::new(v()),
        MoneyOut::new(v()),
        AccountKey::new(k()),
        person(),
        said
    );
    assert!(!shown.contains("Kalium"), "{shown}");
    for part in [
        "LeftOut",
        "whose: 1",
        "withdrawn: 1",
        "AccountKey",
        "Person",
    ] {
        assert!(shown.contains(part), "{shown}");
    }
}

#[test]
fn estimate_stops_at_its_number() {
    // one document's tree, and the number a test or a caller sets
    assert_eq!(Limits::default().tree_estimate, 320 * MIB);
    let mut b = Budget::new(Limits {
        json_estimate: 320 * MIB,
        ..Limits::default()
    });
    assert_eq!(b.estimate(320 * MIB), Ok(()));
    assert_eq!(b.estimate(1), Err(OverEstimate));

    // the JSON of one upload, however many files, and a refused part takes nothing
    let mut b = Budget::new(Limits::default());
    assert_eq!(b.estimate(500 * MIB), Ok(()));
    b.next_file();
    assert_eq!(b.estimate(13 * MIB), Err(OverEstimate));
    assert_eq!(b.estimate(12 * MIB), Ok(()));
    assert_eq!(b.estimate(1), Err(OverEstimate));
    assert_eq!(b.estimate(u64::MAX), Err(OverEstimate));

    // one file by itself: held to the same number, whatever the upload has counted, which it leaves as it was
    assert_eq!(b.estimate_alone(512 * MIB), Ok(()));
    assert_eq!(b.estimate_alone(512 * MIB + 1), Err(OverEstimate));
    let mut b = Budget::new(Limits::default());
    assert_eq!(b.estimate_alone(500 * MIB), Ok(()));
    assert_eq!(b.estimate(512 * MIB), Ok(()));
}

#[test]
fn the_limits_of_the_readers_are_todays() {
    let server = Limits::of(Edition::Server);
    assert_eq!(server, Limits::default());
    assert_eq!((server.json_estimate, server.json_depth), (512 * MIB, 100));
    let zip = server.zip;
    assert_eq!((zip.ratio, zip.ratio_from), (200, MIB));
    assert_eq!((zip.listing_bytes, zip.entries), (32 * MIB, 200_000));
    assert_eq!(
        (zip.file_bytes, zip.all_bytes, zip.files),
        (4096 * MIB, 16_384 * MIB, 20_000)
    );
    assert_eq!(
        (
            server.xml.depth,
            server.xml.attributes,
            server.xml.name_bytes
        ),
        (1000, 100_000, 65_536)
    );
    let pdf = server.pdf;
    assert_eq!((pdf.file_bytes, pdf.pages), (200 * MIB, 20));
    assert_eq!(
        (pdf.report_bytes, pdf.report_pages, pdf.page_chars),
        (20 * MIB, 40, 200_000)
    );
    assert_eq!(
        (pdf.stream_bytes, pdf.depth, pdf.objects),
        (256 * MIB, 100, 1_000_000)
    );

    let phone = Limits::of(Edition::Phone);
    let zip = phone.zip;
    assert_eq!(
        (zip.file_bytes, zip.all_bytes, zip.files),
        (1000 * MIB, 2000 * MIB, 5000)
    );
    assert_eq!(phone.pdf.pages, 100);
}

#[test]
fn an_ask_is_copied_for_the_importer_picked() {
    let mut ask = Ask::new(Edition::Server, NOW);
    ask.org = Some("Maple Grove".to_owned());
    ask.account_key = Some(AccountKey::new("abab".to_owned()));
    let copy = ask.clone();
    assert_eq!(copy.org.as_deref(), Some("Maple Grove"));
    assert_eq!(
        copy.account_key.as_ref().map(AccountKey::as_str),
        Some("abab")
    );
    assert!(copy.now == NOW);
}

#[test]
fn what_the_registry_is_given_shows_counts_alone() {
    let k = || "Kalium".to_owned();
    let given = Given {
        choose: [(k(), Choice::new(Value::Str(k())))].into(),
        reported: [(k(), [k()].into())].into(),
        zips: [(k(), k())].into(),
        offered: [k()].into(),
        ..Given::default()
    };
    let shown = format!("{:?}", given.clone());
    assert!(!shown.contains("Kalium"), "{shown}");
    assert!(
        shown.contains("choose: 1") && shown.contains("offered: 1"),
        "{shown}"
    );
}

#[test]
fn words_are_added_after_a_refusal() {
    let first = Refusal::Empty {
        rel: "a.csv".to_owned(),
    };
    let both = Refusal::Followed {
        first: Box::new(first),
        after: "Kalium was not read.".to_owned(),
    };
    assert_eq!(
        both.said(Edition::Server),
        "a.csv is empty. Kalium was not read."
    );
    assert_eq!(format!("{both:?}"), "Followed");
    let twice = Refusal::Followed {
        first: Box::new(both),
        after: "Nor was this.".to_owned(),
    };
    assert_eq!(
        twice.said(Edition::Phone),
        "a.csv is empty. Kalium was not read. Nor was this."
    );
}

#[test]
fn dates_that_dont_exist_are_said_as_todays_sentence() {
    let said = |dates: &[&str]| {
        let dates: Vec<String> = dates.iter().map(|d| (*d).to_owned()).collect();
        impossible_said(&dates)
    };
    assert!(said(&[]).is_none());
    assert!(
        said(&["2026-02-30", "2026-04-31"])
            == Some(Warning::Plain(
                "2 dates in the upload don't exist on the calendar (like 2026-02-30). Sanguity didn't move them to \
                 another day: what only they dated was left out."
                    .to_owned()
            ))
    );
    assert!(
        said(&["2026-02-30"])
            == Some(Warning::Plain(
                "1 date in the upload doesn't exist on the calendar (like 2026-02-30). Sanguity didn't move it to \
                 another day: what only it dated was left out."
                    .to_owned()
            ))
    );
    assert!(
        said(&["2026-13-01", "2026-02-30", "2026-02-30"])
            == Some(Warning::Plain(
                "3 dates in the upload don't exist on the calendar (like 2026-02-30). Sanguity didn't move them to \
                 another day: what only they dated was left out."
                    .to_owned()
            ))
    );
}

#[test]
fn what_was_not_read_is_named_in_todays_sentences() {
    let said = |things: &[(&str, How)], unchecked| {
        let things: Vec<(String, How)> = things
            .iter()
            .map(|(name, how)| ((*name).to_owned(), *how))
            .collect();
        unread_said(&things, unchecked)
    };
    assert_eq!(said(&[], false), "");
    assert_eq!(
        said(&[("a.pdf", How::Alone)], false),
        "Not read in this import: a.pdf. Sanguity reads one kind of file at a time: add it again by itself."
    );
    assert_eq!(
        said(&[("a.pdf", How::Alone), ("b.csv", How::Columns)], false),
        "Not read in this import: a.pdf, b.csv. Sanguity reads one kind of file at a time: add them again by \
         themselves."
    );
    assert_eq!(
        said(&[("a.pdf", How::Alone)], true),
        "Not read in this import: a.pdf and other files that weren't checked. Sanguity reads one kind of file at a \
         time: add them again by themselves."
    );
    let names: Vec<String> = (0..1006).map(|i| format!("f{i}")).collect();
    let many: Vec<(&str, How)> = names.iter().map(|n| (n.as_str(), How::Alone)).collect();
    assert_eq!(
        said(&many, true),
        "Not read in this import: f0, f1, f2, f3, f4 and 1,001 more, and other files that weren't checked. Sanguity \
         reads one kind of file at a time: add them again by themselves."
    );
    assert_eq!(
        said(&[], true),
        "Some files weren't checked, so some may not have been read. Sanguity reads one kind of file at a time: add \
         any you're missing again by themselves."
    );
    assert_eq!(
        said(&[("x.csv", How::Unfit)], false),
        "Not read in this import: x.csv. Something about it, such as a missing column, keeps Sanguity from reading it."
    );
    assert_eq!(
        said(
            &[
                ("a", How::Alone),
                ("x.csv", How::Unfit),
                ("y.csv", How::Unfit)
            ],
            false
        ),
        "Not read in this import: a. Sanguity reads one kind of file at a time: add it again by itself. Also not read: \
         x.csv, y.csv. Something about them, such as a missing column, keeps Sanguity from reading them."
    );
    assert_eq!(
        said(&[("i.zip", How::Zip)], false),
        "i.zip is a zip inside a zip, so it wasn't opened: add it by itself if it holds records."
    );
    assert_eq!(
        said(&[("i.zip", How::Zip), ("j.zip", How::Zip)], false),
        "i.zip, j.zip are zips inside a zip, so they weren't opened: add them by themselves if they hold records."
    );
    let long = "x".repeat(90);
    assert_eq!(
        said(
            &[("d/\u{202e}e\n.pdf", How::Alone), (&long, How::Unfit)],
            false
        ),
        format!(
            "Not read in this import: d/e .pdf. Sanguity reads one kind of file at a time: add it again by itself. \
             Also not read: …{}. Something about it, such as a missing column, keeps Sanguity from reading it.",
            "x".repeat(80)
        )
    );
}
