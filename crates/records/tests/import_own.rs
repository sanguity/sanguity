//! Sanguity's own data and exports, held to what 0.4.2 gives for the same files
//! (`python3 tools/pycompat_data.py own`)

use std::io::Cursor;
use std::sync::Arc;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::time::{Duration, Instant};

use pycompat::date::{Date, DateTime, Offset};
use pycompat::json::{self, Options, Style, Value};
use pycompat::text::strip;
use records::Edition;
use records::import::own::read::Photos;
use records::import::own::{IMPORTER, read};
use records::import::{
    Ask, Budget, Data, Files, IMPORTERS, Limits, Open, OpenError, Read, Refusal, Stop, Warning,
};
use records::read::json::{Counted, Floats, NonFinite, load};

const TABLE: &str = include_str!("data/own.tsv");

const PYTHON: Style = Style {
    ascii: true,
    sort_keys: false,
    compact: false,
};

/// The parts of an export that nothing here checks, each left out of what is added. The rules of the records' other
/// parts are to empty this list.
const LEFT: [&str; 18] = [
    "corrections",
    "journal",
    "doses",
    "reminders",
    "medEntries",
    "supply",
    "costPlans",
    "costBills",
    "familyEntries",
    "insurance",
    "followups",
    "requests",
    "appeals",
    "prep",
    "docCatalog",
    "docTags",
    "docLinks",
    "docRules",
];

struct Bytes {
    raw: Vec<u8>,
    /// What the file says its size is
    size: Option<u64>,
    opened: Arc<AtomicUsize>,
}

impl Open for Bytes {
    fn open(&self) -> Result<Box<dyn std::io::Read + '_>, OpenError> {
        self.opened.fetch_add(1, Ordering::SeqCst);
        Ok(Box::new(Cursor::new(&self.raw)))
    }

    fn size(&self) -> Result<u64, OpenError> {
        Ok(self
            .size
            .unwrap_or_else(|| u64::try_from(self.raw.len()).unwrap_or(u64::MAX)))
    }

    fn read_at(&self, _at: u64, _buf: &mut [u8]) -> Result<usize, OpenError> {
        Err(OpenError::Unreadable)
    }
}

fn file(raw: &[u8]) -> Arc<dyn Open> {
    Arc::new(Bytes {
        raw: raw.to_vec(),
        size: None,
        opened: Arc::default(),
    })
}

fn files<S: AsRef<str>, T: AsRef<[u8]>>(of: &[(S, T)]) -> Files {
    Files::new(
        of.iter()
            .map(|(rel, raw)| (rel.as_ref().to_owned(), file(raw.as_ref())))
            .collect(),
    )
}

const README: &str = "Sanguity export: Robin Example (made up)\n";

fn export(data: &str) -> Files {
    files(&[("data.json", data), ("README.txt", README)])
}

fn keep(_: &mut Value, _: &Ask, _: &mut Budget) -> Result<(), Stop> {
    Ok(())
}

fn ask(edition: Edition) -> Ask {
    let now = DateTime {
        date: Date {
            year: 2027,
            month: 1,
            day: 1,
        },
        hour: 12,
        minute: 0,
        second: 0,
        micro: 0,
        offset: Some(Offset(0, 0)),
    };
    Ask::new(edition, now)
}

fn kept() -> Ask {
    let mut a = ask(Edition::Server);
    a.parts = Some(keep);
    a
}

fn budget() -> Budget {
    Budget::new(Limits::default())
}

fn parse(files: &Files, a: &Ask) -> Result<Read, Stop> {
    (IMPORTER.parse)(files, a, &mut budget())
}

fn words(stop: Stop) -> String {
    match stop {
        Stop::Refused(refusal) => refusal.said(Edition::Server),
        Stop::Unreadable => "unreadable".to_owned(),
    }
}

fn refusal<T>(got: Result<T, Stop>) -> String {
    got.err().map(words).unwrap_or_default()
}

fn read_json(text: &str) -> Value {
    let options = Options {
        max_depth: 128,
        keep_decimals: false,
    };
    let read = json::read(text, &options);
    read.map_or(Value::Null, |read| read.value)
}

fn get<'a>(v: &'a Value, key: &str) -> &'a Value {
    match v {
        Value::Object(map) => map.get(key).unwrap_or(&Value::Null),
        _ => &Value::Null,
    }
}

fn item(v: &Value, i: usize) -> &Value {
    list(v).get(i).unwrap_or(&Value::Null)
}

fn list(v: &Value) -> &[Value] {
    match v {
        Value::Array(items) => items,
        _ => &[],
    }
}

fn text(v: &Value) -> &str {
    match v {
        Value::Str(s) => s,
        _ => "",
    }
}

fn write(v: &Value) -> String {
    json::write(v, PYTHON)
}

fn data_of(read: &Read) -> Value {
    match &read.data {
        Data::Value(data) => data.clone(),
        Data::Labs(_) => Value::Null,
    }
}

fn warnings_of(read: &Read) -> Vec<(&str, &str)> {
    read.warnings
        .iter()
        .map(|w| match w {
            Warning::Plain(s) => ("str", s.as_str()),
            Warning::Check(s) => ("Check", s.as_str()),
            _ => ("other", ""),
        })
        .collect()
}

/// Each row of the table: the upload and what 0.4.2 gives for it
fn rows() -> Vec<(Files, Value)> {
    TABLE
        .lines()
        .map(|line| {
            let mut columns = line.split('\t').skip(1);
            let args = read_json(columns.next().unwrap_or_default());
            let said = read_json(columns.next().unwrap_or_default());
            let upload: Vec<(&str, &str)> = list(item(&args, 0))
                .iter()
                .map(|f| (text(item(f, 0)), text(item(f, 1))))
                .collect();
            (files(&upload), said)
        })
        .collect()
}

/// What `read` gave is what 0.4.2 gave, its data without the parts of `left`
fn same(read: &Read, said: &Value, left: &[&str], at: usize) {
    let mut data = read_json(text(get(said, "data")));
    if let Value::Object(map) = &mut data {
        for part in left {
            map.remove(part);
        }
    }
    assert_eq!(write(&data_of(read)), write(&data), "data of row {at}");
    let warnings: Vec<(&str, &str)> = list(get(said, "warnings"))
        .iter()
        .map(|w| (text(item(w, 0)), text(item(w, 1))))
        .collect();
    assert_eq!(warnings_of(read), warnings, "warnings of row {at}");
    let took: Vec<&str> = list(get(said, "took")).iter().map(text).collect();
    assert_eq!(read.took, took, "files of row {at}");
    let whose: Vec<(&str, &str)> = list(get(said, "whose"))
        .iter()
        .map(|w| (strip(text(item(w, 0))), text(item(w, 1))))
        .collect();
    let got: Vec<(&str, &str)> = read
        .notes
        .whose
        .iter()
        .map(|p| (strip(&p.name), p.born.as_str()))
        .collect();
    assert_eq!(got, whose, "people of row {at}");
}

#[test]
fn recorded_uploads() {
    let rows = rows();
    assert_eq!(rows.len(), 54);
    for (at, (upload, said)) in rows.iter().enumerate() {
        let got = parse(upload, &kept());
        let refused = text(get(said, "refused"));
        if refused.is_empty() {
            same(&got.unwrap_or_default(), said, &[], at);
        } else {
            assert_eq!(refusal(got), refused, "row {at}");
        }
    }
}

#[test]
fn recorded_files_of_each_upload() {
    for (at, (upload, said)) in rows().iter().enumerate() {
        let a = ask(Edition::Server);
        let score = (IMPORTER.detect)(upload, &a, &mut budget()).unwrap();
        assert_eq!(Value::Float(score), *get(said, "detect"), "row {at}");
        let reads = (IMPORTER.reads.unwrap())(upload, &a, &mut budget()).unwrap();
        let expected: Vec<&str> = list(get(said, "reads")).iter().map(text).collect();
        assert_eq!(reads, expected, "row {at}");
        let exports = (IMPORTER.exports.unwrap())(upload, &a, &mut budget()).unwrap();
        let Value::Object(expected) = get(said, "exports") else {
            panic!("row {at}");
        };
        let mut expected: Vec<(&str, Vec<&str>)> = expected
            .iter()
            .map(|(root, files)| (root.as_str(), list(files).iter().map(text).collect()))
            .collect();
        expected.sort();
        let got: Vec<(&str, Vec<&str>)> = exports
            .iter()
            .map(|(root, files)| (root.as_str(), files.iter().map(String::as_str).collect()))
            .collect();
        assert_eq!(got, expected, "row {at}");
    }
}

/// The fixtures: an export, a folder of data, and an export from before names were kept
#[test]
fn recorded_own_but_parts() {
    for (at, (upload, said)) in rows().iter().take(3).enumerate() {
        let got = parse(upload, &ask(Edition::Server)).unwrap_or_default();
        same(&got, said, &LEFT, at);
    }
}

#[test]
fn without_parts_they_are_named_not_kept() {
    let data = r#"{"events": [], "details": {}, "corrections": {"edits": []}, "journal": [{"kind": "note"}],
        "doses": [], "docLinks": [{}], "docRules": [1], "insurance": [{"name": "x"}]}"#;
    let got = parse(&export(data), &ask(Edition::Server)).unwrap_or_default();
    let kept = data_of(&got);
    for part in LEFT {
        assert_eq!(*get(&kept, part), Value::Null, "{part}");
    }
    assert_eq!(
        warnings_of(&got),
        [(
            "Check",
            "Parts of this export weren't checked, so they aren't added: corrections, journal, insurance plans, \
             document links, document rules. Keep the export."
        )]
    );
    // each part of the list is one that is taken out
    let every: Vec<String> = LEFT.iter().map(|p| format!("\"{p}\": [1]")).collect();
    let data = format!("{{\"events\": [], {}}}", every.join(", "));
    let got = parse(&export(&data), &ask(Edition::Server)).unwrap_or_default();
    let kept = data_of(&got);
    assert!(LEFT.iter().all(|part| *get(&kept, part) == Value::Null));
}

#[test]
fn the_parts_are_asked_once_with_all_the_data() {
    fn mark(data: &mut Value, _: &Ask, _: &mut Budget) -> Result<(), Stop> {
        assert_eq!(write(get(data, "journal")), r#"[{"kind": "note"}]"#);
        if let Value::Object(map) = data {
            map.insert("milestones", Value::Array(Vec::new()));
        }
        Ok(())
    }
    fn no(_: &mut Value, _: &Ask, _: &mut Budget) -> Result<(), Stop> {
        Err(Refusal::OverLimit.into())
    }
    let data = export(r#"{"events": [], "journal": [{"kind": "note"}]}"#);
    let mut a = ask(Edition::Server);
    a.parts = Some(mark);
    let got = parse(&data, &a).unwrap_or_default();
    assert_eq!(write(get(&data_of(&got), "milestones")), "[]");
    a.parts = Some(no);
    assert_eq!(parse(&data, &a).err(), Some(Refusal::OverLimit.into()));
}

#[test]
fn own_beats_every_score() {
    let upload = files(&[
        ("x/data.json", r#"{"events": [], "details": {}}"#),
        ("x/README.txt", README),
        ("x/uploads/1/export.xml", "<HealthData></HealthData>"),
        ("a/b/data.json", "{}"),
    ]);
    let a = ask(Edition::Server);
    let root = read::find(&upload).unwrap();
    assert_eq!(
        (root.data.as_str(), root.folder.as_str()),
        ("x/data.json", "x/")
    );
    assert_eq!(
        (IMPORTER.own.unwrap())(&upload, &a, &mut budget()),
        Ok(true)
    );
    let own = (IMPORTER.detect)(&upload, &a, &mut budget()).unwrap();
    assert_eq!(own, 1.0);
    for other in IMPORTERS {
        let score = (other.detect)(&upload, &a, &mut budget()).unwrap_or(0.0);
        assert!(score <= own, "{}", other.name);
    }
    let plain = files(&[("data.json", r#"{"events": [], "details": {}}"#)]);
    assert_eq!(
        (IMPORTER.own.unwrap())(&plain, &a, &mut budget()),
        Ok(false)
    );
}

#[test]
fn links_and_photos_are_checked_before_kept() {
    let data = r#"{"events": [{"id": 1, "t": "2026-01-01", "k": "document", "title": "a"},
        {"id": 2, "t": "2026-01-01", "k": "document", "title": "b"}],
        "details": {"1": {"type": "file", "url": "https://example.org/x"},
            "2": {"type": "file", "url": "./d//x.pdf#page=3"}},
        "journal": [{"photos": [{"file": "p.png"}, {"file": "gone.png"}, {"file": 5}]}],
        "insurance": [{"front": "../p.png", "back": "p.png"}]}"#;
    let upload = files(&[
        ("data.json", data),
        ("README.txt", README),
        ("d/x.pdf", "%PDF"),
        ("p.png", ""),
    ]);
    let got = parse(&upload, &kept()).unwrap_or_default();
    let kept = data_of(&got);
    assert_eq!(
        write(get(&kept, "details")),
        r#"{"1": {"type": "file", "url": null}, "2": {"type": "file", "url": "d/x.pdf#page=3"}}"#
    );
    assert_eq!(
        write(get(&kept, "journal")),
        r#"[{"photos": [{"file": "p.png"}, {"file": null}, {"file": 5}]}]"#
    );
    assert_eq!(
        write(get(&kept, "insurance")),
        r#"[{"front": null, "back": "p.png"}]"#
    );
}

/// The photo `rel`, asked of the upload's names
fn photo(
    files: &Files,
    rel: &str,
    what: &str,
    most: u64,
    b: &mut Budget,
) -> Result<Option<records::read::photo::Taken>, Stop> {
    let photos = Photos::of(files, b)?;
    let got = photos.get(rel, what, most, b);
    photos.release(b);
    got
}

/// A JPEG with an EXIF block
fn jpeg() -> Vec<u8> {
    let mut out = vec![0xff, 0xd8, 0xff, 0xe1, 0x00, 0x16];
    out.extend(b"Exif\0\0MM\0*\0\0\0\x08\0\0\0\0\0\0");
    out.extend([0xff, 0xda, 0x00, 0x02, 0x11, 0x22, 0xff, 0xd9]);
    out
}

#[test]
fn a_photo_is_stripped_again() {
    let upload = files(&[("p.jpg", jpeg()), ("q.jpg", b"not a picture".to_vec())]);
    let what = "A photo in the export's journal (p.jpg)";
    let got = photo(&upload, "p.jpg", what, 1000, &mut budget())
        .unwrap()
        .unwrap();
    assert!(!got.data.windows(4).any(|w| w == b"Exif"));
    assert_eq!(got.data, records::read::photo::strip(&jpeg()).unwrap());
    assert_eq!(
        refusal(photo(&upload, "p.jpg", what, 10, &mut budget())),
        format!("{what} is larger than this server keeps.")
    );
    assert_eq!(
        refusal(photo(&upload, "q.jpg", "It", 1000, &mut budget())),
        "It can't be kept: That file isn't a picture Sanguity can keep: attach a JPEG, PNG or WebP photo."
    );
    let none = photo(&upload, "gone.jpg", "It", 1000, &mut budget()).unwrap();
    assert!(none.is_none());
}

#[test]
fn a_path_out_of_the_folder_is_not_opened() {
    let opened = Arc::new(AtomicUsize::new(0));
    let beyond: Arc<dyn Open> = Arc::new(Bytes {
        raw: jpeg(),
        size: None,
        opened: opened.clone(),
    });
    let data = r#"{"events": [], "journal": [{"photos": [{"file": "../secret.jpg"}]}],
        "insurance": [{"front": "/secret.jpg"}]}"#;
    let upload = Files::new(vec![
        ("data.json".to_owned(), file(data.as_bytes())),
        ("../secret.jpg".to_owned(), beyond.clone()),
        ("/secret.jpg".to_owned(), beyond),
    ]);
    let got = parse(&upload, &kept()).unwrap_or_default();
    assert_eq!(
        write(get(&data_of(&got), "journal")),
        r#"[{"photos": [{"file": null}]}]"#
    );
    for rel in ["../secret.jpg", "/secret.jpg", "a/../../secret.jpg"] {
        let none = photo(&upload, rel, "It", 1000, &mut budget()).unwrap();
        assert!(none.is_none(), "{rel}");
    }
    assert_eq!(opened.load(Ordering::SeqCst), 0);
}

#[test]
fn of_a_name_given_twice_the_last_is_read() {
    let upload = files(&[
        ("data.json", r#"{"events": [], "source": "first"}"#),
        ("data.json", r#"{"events": [], "source": "last"}"#),
        ("p.jpg", "x"),
    ]);
    let got = parse(&upload, &ask(Edition::Server)).unwrap_or_default();
    assert_eq!(text(get(&data_of(&got), "source")), "last");
    assert_eq!(got.took, ["data.json"]);
    let mut both = jpeg();
    both.push(0);
    let twice = files(&[("p.jpg", b"x".to_vec()), ("p.jpg", both)]);
    let photo = photo(&twice, "p.jpg", "It", 1000, &mut budget()).unwrap();
    assert!(photo.is_some());
}

/// A budget whose estimate of the JSON of an upload is `most`
fn estimating(most: u64) -> Budget {
    Budget::new(Limits {
        json_estimate: most,
        ..Limits::default()
    })
}

#[test]
fn the_estimate_alone_bounds_the_size_of_a_file() {
    let data = format!(r#"{{"events": [], "source": "{}"}}"#, "x".repeat(4000));
    let got = (IMPORTER.parse)(&export(&data), &kept(), &mut estimating(4000));
    let said = refusal(got);
    assert!(
        said.starts_with(
            "data.json would take more of the server's memory to read than a health record does"
        ),
        "{said}"
    );
    // a size past any one figure is read where the estimate allows it
    let raw = br#"{"events": []}"#.to_vec();
    let open: Arc<dyn Open> = Arc::new(Bytes {
        raw,
        size: Some(100 * 1024 * 1024),
        opened: Arc::default(),
    });
    let upload = Files::new(vec![("data.json".to_owned(), open)]);
    assert_eq!(refusal(parse(&upload, &kept())), "");
    // settings past the estimate are left out, named, and the records are read
    let settings = format!(r#"{{"milestones": ["{}"]}}"#, "x".repeat(4000));
    let upload = files(&[
        ("data.json", r#"{"events": []}"#.to_owned()),
        ("README.txt", README.to_owned()),
        ("settings.json", settings),
    ]);
    let got = (IMPORTER.parse)(&upload, &kept(), &mut estimating(4000)).unwrap();
    assert!(
        warnings_of(&got)[0]
            .1
            .contains("settings (milestones and the like)")
    );
}

#[test]
fn the_phone_names_the_settings_and_watch_data_it_does_not_take() {
    let upload = files(&[
        (
            "data.json",
            r#"{"events": [], "settings": {"a": 1}, "watch": {}}"#,
        ),
        ("README.txt", README),
        ("settings.json", "{}"),
        ("watch/daily.json", "{}"),
    ]);
    let got = parse(&upload, &ask(Edition::Phone)).unwrap_or_default();
    let kept = data_of(&got);
    assert_eq!(*get(&kept, "settings"), Value::Null);
    assert_eq!(*get(&kept, "watch"), Value::Null);
    assert_eq!(
        warnings_of(&got),
        [(
            "Check",
            "Parts of this export weren't checked, so they aren't added: settings, watch and phone data and home \
             readings. Keep the export."
        )]
    );
}

#[test]
fn a_recording_is_numbers_under_its_key() {
    let wave = |key: &str, unit: &str, samples: &str| {
        format!(
            r#""{key}": {{"key": "{key}", "rate": 512, "unit": "{unit}", "samples": {samples}}}"#
        )
    };
    let waves = [
        wave("ecg:0123456789abcdef", "\u{b5}V", "[1, 2.5]"),
        wave("ecg:0123456789abcde0", "\u{b5}V", "[1, \"x\"]"),
        wave("ecg:0123456789abcde1", "mV", "[1]"),
        wave("ecg:short", "\u{b5}V", "[1]"),
        r#""ecg:0123456789abcde2": 5"#.to_owned(),
    ];
    let data = format!(
        r#"{{"events": [], "watch": {{"ecg_waves": {{{}}}}}}}"#,
        waves.join(",")
    );
    let got = parse(&export(&data), &ask(Edition::Server)).unwrap_or_default();
    let Value::Object(kept) = get(get(&data_of(&got), "watch"), "ecg_waves").clone() else {
        panic!("no recordings");
    };
    let keys: Vec<&str> = kept.keys().map(|k| k.as_str()).collect();
    assert_eq!(keys, ["ecg:0123456789abcdef"]);
    assert_eq!(
        warnings_of(&got),
        [(
            "Check",
            "The recordings of 4 ECGs in this export couldn't be read, so they're left out."
        )]
    );
    let data = r#"{"events": [], "watch": {"ecg_waves": "x"}}"#;
    let got = parse(&export(data), &ask(Edition::Server)).unwrap_or_default();
    assert_eq!(write(get(&data_of(&got), "watch")), r#"{"ecg_waves": {}}"#);
    assert_eq!(warnings_of(&got), []);
    let data = r#"{"events": [], "watch": {"ecg_waves": {"a": 1}}}"#;
    let got = parse(&export(data), &ask(Edition::Server)).unwrap_or_default();
    assert_eq!(
        warnings_of(&got),
        [(
            "Check",
            "The recording of 1 ECG in this export couldn't be read, so it's left out."
        )]
    );
    let waves: Vec<String> = (0..1001).map(|i| format!("\"{i}\": 1")).collect();
    let data = format!(
        r#"{{"events": [], "watch": {{"ecg_waves": {{{}}}}}}}"#,
        waves.join(",")
    );
    let got = parse(&export(&data), &ask(Edition::Server)).unwrap_or_default();
    assert!(
        warnings_of(&got)[0]
            .1
            .starts_with("The recordings of 1,001 ECGs")
    );
}

#[test]
fn a_key_of_5001_imports_and_a_text_past_1_mib_are_said() {
    let events: Vec<String> = (0..5001)
        .map(|i| {
            format!(r#"{{"id": {i}, "t": "2026-01-01", "k": "document", "title": "a", "key": "k", "imp": {i}}}"#)
        })
        .collect();
    let data = format!(r#"{{"events": [{}]}}"#, events.join(","));
    assert_eq!(
        refusal(parse(&export(&data), &ask(Edition::Server))),
        "The Sanguity data or export importer returned records Sanguity can't load: event 5000: key 'k' is shared by \
         more than 5,000 imports"
    );
    let data = format!(r#"{{"events": [], "source": "{}"}}"#, "x".repeat(1_048_577));
    assert_eq!(
        refusal(parse(&export(&data), &ask(Edition::Server))),
        "The Sanguity data or export importer returned records Sanguity can't load: data['source'] holds a text \
         longer than 1,048,576 characters"
    );
}

/// A budget of `cells` and `held` bytes at most
fn small(cells: u64, held: u64) -> Budget {
    Budget::new(Limits {
        cells,
        held_bytes: held,
        ..Limits::default()
    })
}

/// The fewest cells the call does not go past
fn cells_of(call: impl Fn(&mut Budget) -> bool) -> u64 {
    let (mut short, mut enough) = (0, 1 << 30);
    while enough - short > 1 {
        let mid = u64::midpoint(short, enough);
        if call(&mut small(mid, 1 << 30)) {
            enough = mid;
        } else {
            short = mid;
        }
    }
    enough
}

/// What is held on a budget of `most` bytes
fn held_on(b: &mut Budget, most: usize) -> usize {
    let (mut free, mut past) = (0, most + 1);
    while past - free > 1 {
        let mid = usize::midpoint(free, past);
        if b.hold(mid).is_ok() {
            b.release(mid);
            free = mid;
        } else {
            past = mid;
        }
    }
    most - free
}

fn over<T>(got: Result<T, Stop>) -> bool {
    got.err() == Some(Refusal::OverLimit.into())
}

/// An upload with a link, a photo and a series of a known import, and the names they are written in
fn counted(folder: &str) -> (Files, String) {
    let data = r#"{"events": [{"id": 1, "t": "2026-01-01", "k": "document", "title": "a"}],
        "details": {"1": {"type": "file", "url": "d.pdf"}},
        "labs": [{"name": "Sodium", "imp": 1}],
        "imports": {"1": {"format": "carespace"}},
        "journal": [{"photos": [{"file": "p.png"}]}]}"#
        .to_owned();
    let settings = format!(r#"{{"milestones": ["{}"]}}"#, "x".repeat(5000));
    let at = |name: &str| format!("{folder}{name}");
    let upload = files(&[
        (at("data.json"), data.clone()),
        (at("README.txt"), README.to_owned()),
        (at("settings.json"), settings),
        (at("d.pdf"), String::new()),
        (at("p.png"), String::new()),
    ]);
    (upload, data)
}

#[test]
fn what_stays_held_is_the_data_and_the_names_written() {
    let folder = format!("{}/", "f".repeat(200));
    let (upload, data) = counted(&folder);
    let most = 10_000_000;
    let mut loaded = small(1 << 30, 10_000_000);
    let rel = format!("{folder}data.json");
    load(
        &rel,
        file(data.as_bytes()).as_ref(),
        NonFinite::LeaveOut,
        Floats::Plain,
        Counted::WithUpload,
        &mut loaded,
    )
    .unwrap();
    let mut b = small(1 << 30, 10_000_000);
    (IMPORTER.parse)(&upload, &kept(), &mut b).unwrap();
    let name = |n: &str| folder.len() + n.len() + 32;
    // the link, the photo in the data and among the files, the series' format, and the three other files read
    let written = name("d.pdf")
        + 2 * name("p.png")
        + ("carespace".len() + 32)
        + name("data.json")
        + name("README.txt")
        + name("settings.json");
    assert_eq!(held_on(&mut b, most), held_on(&mut loaded, most) + written);
}

/// With no README, the data file isn't among an export's files, and its name is held all the same
#[test]
fn the_data_files_name_is_held_without_a_readme() {
    let data = r#"{"events": [], "details": {}}"#;
    let folder = format!("{}/", "f".repeat(200));
    let rel = format!("{folder}data.json");
    let mut loaded = small(1 << 30, 10_000_000);
    let read = load(
        &rel,
        file(data.as_bytes()).as_ref(),
        NonFinite::LeaveOut,
        Floats::Plain,
        Counted::WithUpload,
        &mut loaded,
    );
    assert!(read.is_ok());
    let mut b = small(1 << 30, 10_000_000);
    let got = (IMPORTER.parse)(&files(&[(rel.as_str(), data)]), &kept(), &mut b);
    assert!(got.is_ok());
    let most = 10_000_000;
    assert_eq!(
        held_on(&mut b, most),
        held_on(&mut loaded, most) + rel.len() + 32
    );
}

#[test]
fn every_pass_is_counted() {
    let folder = format!("{}/", "f".repeat(200));
    let (upload, data) = counted(&folder);
    let walk = u64::try_from(data.len() / 64 + 1).unwrap();
    let long = |n: &str| u64::try_from(1 + (folder.len() + n.len()) / 64).unwrap();
    let names: u64 = ["data.json", "README.txt", "settings.json", "d.pdf", "p.png"]
        .iter()
        .map(|n| long(n))
        .sum();
    let parsed = cells_of(|b| (IMPORTER.parse)(&upload, &kept(), b).is_ok());
    assert_eq!(parsed, 7 * walk + long("d.pdf") + long("p.png") + names);
    let a = ask(Edition::Server);
    let reads = cells_of(|b| (IMPORTER.reads.unwrap())(&upload, &a, b).is_ok());
    assert_eq!(reads, names);
    let exports = cells_of(|b| (IMPORTER.exports.unwrap())(&upload, &a, b).is_ok());
    assert_eq!(exports, long("data.json"));
    let found = cells_of(|b| (IMPORTER.detect)(&upload, &a, b).is_ok());
    assert_eq!(found, u64::try_from(1 + data.len() / 64).unwrap());
}

#[test]
fn the_names_of_an_upload_are_held() {
    let mut of = vec![("data.json".to_owned(), "{}".to_owned())];
    of.extend((0..2000).map(|i| (format!("{i}"), String::new())));
    of.push(("README.txt".to_owned(), README.to_owned()));
    let upload = files(&of);
    let a = ask(Edition::Server);
    let most = 2002 * 64;
    let b = || small(1 << 30, most - 1);
    assert!(over((IMPORTER.parse)(&upload, &a, &mut b())));
    assert!(over((IMPORTER.detect)(&upload, &a, &mut b())));
    assert!(over((IMPORTER.reads.unwrap())(&upload, &a, &mut b())));
    assert!(over((IMPORTER.own.unwrap())(&upload, &a, &mut b())));
    assert!(over((IMPORTER.exports.unwrap())(&upload, &a, &mut b())));
    let mut after = small(1 << 30, 4_000_000);
    (IMPORTER.reads.unwrap())(&upload, &a, &mut after).unwrap();
    (IMPORTER.own.unwrap())(&upload, &a, &mut after).unwrap();
    (IMPORTER.exports.unwrap())(&upload, &a, &mut after).unwrap();
    (IMPORTER.detect)(&upload, &a, &mut after).unwrap();
    assert_eq!(held_on(&mut after, 4_000_000), 0);
}

#[test]
fn a_piece_of_the_data_file_is_held_while_it_is_looked_through() {
    let upload = export(r#"{"events": [], "details": {}}"#);
    let a = ask(Edition::Server);
    assert!(over((IMPORTER.detect)(
        &upload,
        &a,
        &mut small(1 << 30, 1 << 19)
    )));
}

/// What a data file's value takes
fn value_of(data: &str) -> usize {
    // under the most a read holds at all
    let mut b = small(1 << 30, 1 << 29);
    let read = load(
        &"data.json".to_owned(),
        file(data.as_bytes()).as_ref(),
        NonFinite::LeaveOut,
        Floats::Plain,
        Counted::WithUpload,
        &mut b,
    );
    assert!(read.is_ok());
    held_on(&mut b, 1 << 29)
}

#[test]
fn what_the_records_are_told_apart_by_is_held() {
    let many = vec!["{}"; 20_000].join(",");
    // numbering their imports
    let data = format!(r#"{{"events": [{many}], "imports": 5}}"#);
    let most = u64::try_from(value_of(&data) + 20_000 * 32 - 1).unwrap();
    let got = (IMPORTER.parse)(
        &export(&data),
        &ask(Edition::Server),
        &mut small(1 << 30, most),
    );
    assert!(over(got));
    // and their ids and keys
    let data = format!(r#"{{"events": [{many}]}}"#);
    let most = u64::try_from(value_of(&data) + 20_000 * 400 - 1).unwrap();
    let got = (IMPORTER.parse)(
        &export(&data),
        &ask(Edition::Server),
        &mut small(1 << 30, most),
    );
    assert!(over(got));
}

/// An id's text is held beside, as long as it is
#[test]
fn the_text_of_an_id_is_held() {
    let id = "i".repeat(100_000);
    let data = format!(r#"{{"events": [{{"id": "{id}"}}]}}"#);
    // its shape is met first, so the event has every field
    let data = data.replace(
        "}]}",
        r#", "t": "2026-01-01", "k": "document", "title": "a"}]}"#,
    );
    let most = u64::try_from(value_of(&data) + 200_000).unwrap();
    let got = (IMPORTER.parse)(
        &export(&data),
        &ask(Edition::Server),
        &mut small(1 << 30, most),
    );
    assert!(over(got));
}

/// As 0.4.2's sets tell one id or import from another
#[test]
fn ids_and_imports_at_the_edges() {
    let event = |id: &str, imp: &str| {
        format!(r#"{{"id": {id}, "t": "2026-01-01", "k": "document", "title": "a", "imp": {imp}}}"#)
    };
    let said = |events: &[String], more: &str| {
        let data = format!(r#"{{"events": [{}]{more}}}"#, events.join(","));
        refusal(parse(&export(&data), &ask(Edition::Server)))
    };
    let twice = said(&[event("0.0", "1"), event("-0.0", "1")], "");
    assert!(twice.ends_with("event id -0.0 is used twice"), "{twice}");
    let twice = said(&[event("0", "1"), event("-0.0", "1")], "");
    assert!(twice.ends_with("event id -0.0 is used twice"), "{twice}");
    // the details of an id said again are the first one's
    let none = said(
        &[event("1", "1"), event("1.0", "1")],
        r#", "details": {"1.0": {}}"#,
    );
    assert!(
        none.contains("details['1.0'] belongs to no event"),
        "{none}"
    );
    // an import of -2 to the 63rd is no import
    let data = format!(
        r#"{{"events": [{}, {}]}}"#,
        event("1", "-9223372036854775808"),
        event("2", "null")
    );
    let got = parse(&export(&data), &ask(Edition::Server)).unwrap_or_default();
    assert!(!write(&data_of(&got)).contains("imp\""));
}

/// What nothing takes of an export while no one checks its parts is named
#[test]
fn own_visit_prep_and_cycle_records_are_named() {
    let upload = files(&[
        ("data.json", r#"{"events": []}"#),
        ("README.txt", README),
        ("prep/only-me.json", "{}"),
        ("cycle/cycle.json", "{}"),
    ]);
    let got = parse(&upload, &ask(Edition::Server)).unwrap_or_default();
    assert_eq!(
        warnings_of(&got),
        [(
            "Check",
            "Parts of this export weren't checked, so they aren't added: your own Only me visit prep items, cycle \
             records. Keep the export."
        )]
    );
    assert!(
        parse(&upload, &kept())
            .unwrap_or_default()
            .warnings
            .is_empty()
    );
}

/// An export deep in folders is found in the time its names take to read
#[test]
fn a_deep_path_is_looked_at_once() {
    let deep = "a/".repeat(50_000);
    let upload = files(&[
        (format!("{deep}data.json"), "{}"),
        (format!("{deep}README.txt"), README),
        (format!("{deep}{deep}data.json"), "{}"),
        (format!("{deep}{deep}README.txt"), README),
    ]);
    let began = Instant::now();
    let a = ask(Edition::Server);
    let exports = (IMPORTER.exports.unwrap())(&upload, &a, &mut budget()).unwrap();
    assert!(began.elapsed() < Duration::from_secs(1));
    let [(root, files)] = exports.as_slice() else {
        panic!("one export");
    };
    assert_eq!((root, files.len()), (&deep, 2));
}

#[test]
fn a_photo_is_held_as_the_picture_given() {
    let upload = files(&[("p.jpg", jpeg())]);
    let size = jpeg().len();
    let mut b = small(1 << 30, u64::try_from(2 * size - 1).unwrap());
    assert!(over(photo(&upload, "p.jpg", "It", 1000, &mut b)));
    let mut b = small(1 << 30, 10_000);
    let got = photo(&upload, "p.jpg", "It", 1000, &mut b)
        .unwrap()
        .unwrap();
    assert_eq!(held_on(&mut b, 10_000), got.data.len());
}

#[test]
fn as_many_photos_as_an_upload_holds_files() {
    let of: Vec<(String, Vec<u8>)> = (0..20_000).map(|i| (format!("{i}.jpg"), jpeg())).collect();
    let upload = files(&of);
    let mut b = budget();
    let photos = Photos::of(&upload, &mut b).unwrap();
    let began = Instant::now();
    for (rel, _) in &of {
        let got = photos.get(rel, "It", 1000, &mut b).unwrap().unwrap();
        b.release(got.data.len());
    }
    assert!(began.elapsed() < Duration::from_secs(5));
    photos.release(&mut b);
    assert_eq!(held_on(&mut b, 1 << 29), 0);
}

/// Each lookup is charged for its one photo, however many files there are
#[test]
fn a_lookup_is_charged_for_one_photo() {
    let of: Vec<(String, Vec<u8>)> = (0..2000).map(|i| (format!("{i}.jpg"), jpeg())).collect();
    let upload = files(&of);
    let cells = cells_of(|b| {
        let photos = Photos::of(&upload, b).unwrap();
        (0..3).all(|_| photos.get("7.jpg", "It", 1000, b).is_ok())
    });
    assert_eq!(cells, 3);
}

#[test]
fn the_names_are_held_for_the_photos() {
    let upload = files(&[("p.jpg", jpeg()), ("q.jpg", jpeg())]);
    assert!(over(Photos::of(&upload, &mut small(1, 2 * 64 - 1))));
}

/// A file that is there and can't be read
struct Locked;

impl Open for Locked {
    fn open(&self) -> Result<Box<dyn std::io::Read + '_>, OpenError> {
        Err(OpenError::Unreadable)
    }

    fn size(&self) -> Result<u64, OpenError> {
        Err(OpenError::Unreadable)
    }

    fn read_at(&self, _at: u64, _buf: &mut [u8]) -> Result<usize, OpenError> {
        Err(OpenError::Unreadable)
    }
}

#[test]
fn a_data_file_that_cannot_be_read() {
    let upload = Files::new(vec![("data.json".to_owned(), Arc::new(Locked))]);
    let score = |edition| (IMPORTER.detect)(&upload, &ask(edition), &mut budget());
    assert_eq!(score(Edition::Server), Ok(0.0));
    assert_eq!(score(Edition::Phone), Err(Stop::Unreadable));
    assert_eq!(
        parse(&upload, &ask(Edition::Server)).err(),
        Some(Stop::Unreadable)
    );
}

#[test]
fn the_names_an_export_gives_its_files() {
    let upload = files(&[
        ("a/data.json", "{}"),
        ("data.json", "{}"),
        ("README.txt", README),
        ("settings.json\n", ""),
        ("documents/a/b\nc", ""),
        ("journal/photos/a.png", ""),
        ("journal/photos/7.png", ""),
    ]);
    assert_eq!(read::find(&upload).unwrap().data, "data.json");
    let a = ask(Edition::Server);
    let reads = (IMPORTER.reads.unwrap())(&upload, &a, &mut budget()).unwrap();
    assert_eq!(
        reads,
        [
            "README.txt",
            "data.json",
            "journal/photos/7.png",
            "settings.json\n"
        ]
    );
}

#[test]
fn five_problems_at_most_are_said() {
    let data = r#"{"events": [], "journal": [1, 1, 1, 1, 1, 1, 1]}"#;
    let said = refusal(parse(&export(data), &ask(Edition::Server)));
    assert_eq!(said.matches("must be an object").count(), 5);
    let data = r#"{"events": [1, 1, 1, 1, 1, 1, 1]}"#;
    let said = refusal(parse(&export(data), &ask(Edition::Server)));
    assert_eq!(said.matches("needs id, t, k and title").count(), 5);
    // an id that is a list is said by its kind alone
    let event = r#"{"id": [1], "t": "2026-01-01", "k": "document", "title": "a"}"#;
    let data = format!(r#"{{"events": [{event}, {event}]}}"#);
    let said = refusal(parse(&export(&data), &ask(Edition::Server)));
    assert!(!said.is_empty() && !said.contains("used twice"), "{said}");
}

/// What the caller's rules give back is held to the same
#[test]
fn a_number_or_a_name_past_its_bound_is_said() {
    fn infinite(data: &mut Value, _: &Ask, _: &mut Budget) -> Result<(), Stop> {
        if let Value::Object(map) = data {
            map.insert("source", Value::Float(f64::INFINITY));
        }
        Ok(())
    }
    let mut a = ask(Edition::Server);
    a.parts = Some(infinite);
    let said = refusal(parse(&export(r#"{"events": []}"#), &a));
    assert!(said.ends_with("data['source'] holds a number too large to keep, or not a number"));
    let data = format!(
        r#"{{"events": [], "source": {{"{}": 1}}}}"#,
        "x".repeat(1_048_577)
    );
    let said = refusal(parse(&export(&data), &ask(Edition::Server)));
    assert!(said.ends_with("data['source'] holds a text longer than 1,048,576 characters"));
}

#[test]
fn settings_past_the_budget_are_left_out() {
    let settings = format!("[{}1]", "1,".repeat(100_000));
    let upload = files(&[
        ("data.json", r#"{"events": []}"#.to_owned()),
        ("README.txt", README.to_owned()),
        ("settings.json", settings),
    ]);
    let mut b = small(1 << 30, 3 << 20);
    let got = (IMPORTER.parse)(&upload, &kept(), &mut b).unwrap();
    assert!(
        warnings_of(&got)[0]
            .1
            .contains("settings (milestones and the like)")
    );
    // and what was taken for them is given back
    assert!(held_on(&mut b, 3 << 20) < 10_000);
}

#[test]
fn each_thing_that_makes_a_recording() {
    let key = "ecg:0123456789abcdef";
    let parts = |own: &str, lead: &str, rate: &str, samples: &str| {
        let data = format!(
            r#"{{"events": [], "watch": {{"ecg_waves": {{"{key}": {{"key": "{own}", "lead": {lead},
            "rate": {rate}, "unit": "\u00b5V", "samples": [{samples}]}}}}}}}}"#
        );
        let got = parse(&export(&data), &ask(Edition::Server)).unwrap_or_default();
        write(get(get(&data_of(&got), "watch"), "ecg_waves")) != "{}"
    };
    let many = |n: usize| vec!["1"; n].join(",");
    assert!(parts(key, "\"I\"", "null", "1"));
    assert!(parts(key, "null", "512.5", &many(200_000)));
    assert!(!parts(key, "null", "512", &many(200_001)));
    assert!(!parts("ecg:0000000000000000", "null", "512", "1"));
    assert!(!parts(key, "5", "512", "1"));
    assert!(!parts(key, "null", "\"512\"", "1"));
}

#[test]
fn any_data_file_gives_an_answer() {
    let whole = r#"{"events": [{"id": 1, "t": "2026-01-01", "k": "lab", "title": "a", "key": "k", "imp": 1}],
        "details": {"1": {"type": "file", "url": "a#b"}}, "labs": [{"name": "n"}], "imports": {"1": {"format": "f"}},
        "journal": [{"photos": [{"file": "a"}]}], "insurance": [{"front": "a"}], "watch": {"ecg_waves": {"a": 1}}}"#;
    for cut in (0..whole.len()).step_by(3) {
        let mut changed = whole.as_bytes().to_vec();
        changed[cut] = b"[]{}0\"x,:"[cut % 9];
        for raw in [&whole.as_bytes()[..cut], &changed] {
            let upload = files(&[("data.json", raw), ("README.txt", README.as_bytes())]);
            for a in [ask(Edition::Server), ask(Edition::Phone), kept()] {
                let _answer = parse(&upload, &a);
            }
        }
    }
}

#[test]
fn exports_side_by_side_are_each_found() {
    let upload = files(&[
        ("a/data.json", "{}"),
        ("a/README.txt", README),
        ("b/data.json", "{}"),
        ("b/README.txt", README),
    ]);
    let a = ask(Edition::Server);
    let exports = (IMPORTER.exports.unwrap())(&upload, &a, &mut budget()).unwrap();
    let roots: Vec<&str> = exports.iter().map(|(root, _)| root.as_str()).collect();
    assert_eq!(roots, ["a/", "b/"]);
}
