//! The registry: which importer reads an upload, and what it answers, against what 0.4.2 gives
//! (`python3 tools/pycompat_data.py registry`, and the recorded uploads' `read` layer)

mod common;

use std::collections::BTreeMap;
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::{Duration, Instant};

use common::{canon, recorded};
use pycompat::date::{Date, DateTime, Offset};
use pycompat::json::{self, Options, Value};
use records::Edition;
use records::import::registry::{Answer, Done, Given, Match, ahead_of_today, find, read, scores};
use records::import::unread::{How, unread_said};
use records::import::{
    Ask, Budget, Choice, Column, Data, Field, Files, IMPORTERS, Limits, Open, OpenError, Refusal,
    SavedLayout, Stop,
};
use records::read::zip::{Archive, Kind};

const TABLE: &str = include_str!("data/registry.tsv");

/// A file held in memory; `None` for one that is there and can't be read, or isn't there by its size
struct Bytes {
    raw: Option<Vec<u8>>,
    size: Result<(), OpenError>,
}

impl Open for Bytes {
    fn open(&self) -> Result<Box<dyn std::io::Read + '_>, OpenError> {
        match &self.raw {
            Some(raw) => Ok(Box::new(raw.as_slice())),
            None => Err(OpenError::Unreadable),
        }
    }

    fn size(&self) -> Result<u64, OpenError> {
        self.size?;
        let len = self.raw.as_ref().map_or(0, Vec::len);
        u64::try_from(len).map_err(|_| OpenError::Unreadable)
    }

    fn read_at(&self, at: u64, buf: &mut [u8]) -> Result<usize, OpenError> {
        let raw = self.raw.as_ref().ok_or(OpenError::Unreadable)?;
        let from = usize::try_from(at).map_err(|_| OpenError::Unreadable)?;
        let rest = raw.get(from..).unwrap_or_default();
        let n = rest.len().min(buf.len());
        if let (Some(to), Some(from)) = (buf.get_mut(..n), rest.get(..n)) {
            to.copy_from_slice(from);
        }
        Ok(n)
    }
}

fn held(raw: &[u8]) -> Arc<dyn Open> {
    Arc::new(Bytes {
        raw: Some(raw.to_vec()),
        size: Ok(()),
    })
}

fn files<S: AsRef<str>, T: AsRef<[u8]>>(of: &[(S, T)]) -> Files {
    Files::new(
        of.iter()
            .map(|(rel, raw)| (rel.as_ref().to_owned(), held(raw.as_ref())))
            .collect(),
    )
}

fn at(year: u16, month: u8, day: u8, hour: u8, offset: i32) -> DateTime {
    DateTime {
        date: Date { year, month, day },
        hour,
        minute: 0,
        second: 0,
        micro: 0,
        offset: Some(Offset(offset, 0)),
    }
}

fn ask(edition: Edition) -> Ask {
    Ask::new(edition, at(2027, 1, 1, 12, 0))
}

fn budget() -> Budget {
    Budget::new(Limits::default())
}

fn answer(files: &Files, name: Option<&str>, given: &Given, a: &Ask) -> Result<Answer, Stop> {
    read(files, name, given, a, &mut budget(), &mut |_| {})
}

/// The read of an upload that is read
macro_rules! done {
    ($files:expr, $name:expr, $given:expr, $a:expr $(,)?) => {
        match answer($files, $name, $given, $a) {
            Ok(Answer::Read(done)) => done,
            other => panic!("not read: {other:?}"),
        }
    };
}

fn parsed(text: &str) -> Value {
    let options = Options {
        max_depth: 128,
        keep_decimals: false,
    };
    json::read(text, &options).map_or(Value::Null, |read| read.value)
}

fn member<'a>(v: &'a Value, key: &str) -> &'a Value {
    match v {
        Value::Object(map) => map.get(key).unwrap_or(&Value::Null),
        _ => &Value::Null,
    }
}

fn items(v: &Value) -> &[Value] {
    match v {
        Value::Array(items) => items,
        _ => &[],
    }
}

fn str_of(v: &Value) -> &str {
    match v {
        Value::Str(s) => s,
        _ => "",
    }
}

fn pairs(v: &Value) -> impl Iterator<Item = (&str, &Value)> {
    let map = match v {
        Value::Object(map) => Some(map),
        _ => None,
    };
    map.into_iter()
        .flat_map(|m| m.iter().map(|(k, v)| (k.as_str(), v)))
}

/// A scenario of the table as the registry takes it
fn scenario(s: &Value) -> (Files, Option<String>, Given, Ask) {
    let listed: Vec<(String, String)> = items(member(s, "files"))
        .iter()
        .filter_map(|f| match items(f) {
            [rel, text] => Some((str_of(rel).to_owned(), str_of(text).to_owned())),
            _ => None,
        })
        .collect();
    let edition = if *member(s, "phone") == Value::Bool(true) {
        Edition::Phone
    } else {
        Edition::Server
    };
    let mut a = ask(edition);
    a.cycle = *member(s, "cycle") == Value::Bool(true);
    let mut given = Given {
        match_again: *member(s, "again") == Value::Bool(true),
        ..Given::default()
    };
    for (format, choice) in pairs(member(s, "choose")) {
        given
            .choose
            .insert(format.to_owned(), Choice::new(choice.clone()));
    }
    for (rel, zip) in pairs(member(s, "zips")) {
        given.zips.insert(rel.to_owned(), str_of(zip).to_owned());
    }
    given.offered = items(member(s, "offered"))
        .iter()
        .map(|v| str_of(v).to_owned())
        .collect();
    for layout in items(member(s, "maps")) {
        let id = match member(layout, "id") {
            Value::Int(json::Int::Small(id)) => *id,
            _ => 0,
        };
        let columns = pairs(member(layout, "columns"))
            .filter_map(|(at, field)| {
                let field = Field::ALL.into_iter().find(|f| f.name() == str_of(field))?;
                Some((field, Column::At(at.parse().ok()?)))
            })
            .collect();
        given
            .created
            .insert(id, str_of(member(layout, "created")).to_owned());
        a.saved.push(SavedLayout {
            id,
            headers: items(member(layout, "headers"))
                .iter()
                .map(|h| str_of(h).to_owned())
                .collect(),
            columns,
        });
    }
    let name = match member(s, "name") {
        Value::Str(name) => Some(name.clone()),
        _ => None,
    };
    (files(&listed), name, given, a)
}

fn rows(name: &str) -> impl Iterator<Item = (usize, Value, Value)> {
    TABLE.lines().enumerate().filter_map(move |(n, line)| {
        let mut columns = line.split('\t');
        (columns.next() == Some(name)).then(|| {
            let args = parsed(columns.next().unwrap_or_default());
            (n + 1, args, parsed(columns.next().unwrap_or_default()))
        })
    })
}

#[test]
fn answers_as_0_4_2_does() {
    let mut differ = Vec::new();
    let mut count = 0;
    for (line, args, said) in rows("read") {
        count += 1;
        let Some(s) = items(&args).first() else {
            panic!("line {line}");
        };
        let (files, name, given, a) = scenario(s);
        let mut found = Vec::new();
        let got = read(
            &files,
            name.as_deref(),
            &given,
            &a,
            &mut budget(),
            &mut |name| found.push(Value::Str(name.to_owned())),
        );
        let failed = *member(&said, "failed") == Value::Bool(true);
        let (got, wanted) = match got {
            // 0.4.2 fails without words: any refusal or problem will do
            Ok(Answer::Problems { .. }) | Err(Stop::Refused(_)) if failed => continue,
            Ok(answer) => (answer.to_value(), member(&said, "said").clone()),
            Err(Stop::Refused(r)) => (
                Value::Str(r.said(a.edition)),
                member(&said, "refused").clone(),
            ),
            Err(Stop::Unreadable) => (Value::Str("unreadable".to_owned()), Value::Null),
        };
        if canon::dumps(&got) != canon::dumps(&wanted) {
            differ.push(format!(
                "line {line}:\n{}{}",
                canon::dumps(&got),
                canon::dumps(&wanted)
            ));
        }
        assert_eq!(found, items(member(&said, "found")), "line {line}");
    }
    assert_eq!(count, 98);
    assert!(
        differ.is_empty(),
        "{} differ\n{}",
        differ.len(),
        differ.join("\n")
    );
}

#[test]
fn day_after_tomorrow_is_said() {
    let mut count = 0;
    for (line, args, said) in rows("ahead") {
        count += 1;
        let [data, today] = items(&args) else {
            panic!("line {line}");
        };
        let today = Date::parse(str_of(today)).unwrap_or_else(|| panic!("line {line}"));
        let got = ahead_of_today(&Data::Value(data.clone()), today);
        let wanted = items(&said).first().map(|v| str_of(v).to_owned());
        assert_eq!(got, wanted, "line {line}");
    }
    assert_eq!(count, 21);
}

// ---------------------------------------------------------------- the recordings

/// The files of a folder as 0.4.2's `files_in` lists them: a folder's files by name, then its folders
fn walk(root: &Path, under: &str, out: &mut Listed) -> std::io::Result<()> {
    let mut entries: Vec<(String, PathBuf)> = std::fs::read_dir(root)?
        .map(|e| e.map(|e| (e.file_name().to_string_lossy().into_owned(), e.path())))
        .collect::<Result<_, _>>()?;
    entries.sort();
    for (name, path) in entries.iter().filter(|(_, p)| p.is_file()) {
        out.push((format!("{under}{name}"), held(&std::fs::read(path)?)));
    }
    for (name, path) in entries.iter().filter(|(_, p)| p.is_dir()) {
        walk(path, &format!("{under}{name}/"), out)?;
    }
    Ok(())
}

/// The files of an upload by path
type Listed = Vec<(String, Arc<dyn Open>)>;

/// Each zip unpacked where it was, into a folder of its name, as an upload is finished before it is read
fn unpacked(files: Listed) -> Result<Listed, String> {
    let alone = files.len() == 1;
    let mut out = Vec::new();
    for (rel, file) in files {
        let Some(folder) = rel.strip_suffix(".zip") else {
            out.push((rel, file));
            continue;
        };
        let zip = Archive::open(file.as_ref(), &Limits::default().zip, &mut budget())
            .map_err(|e| format!("{rel}: {e:?}"))?;
        for entry in zip.entries().iter().filter(|e| e.kind == Kind::File) {
            let raw = zip
                .read(entry, u64::MAX)
                .map_err(|e| format!("{rel}: {e:?}"))?;
            let name = entry.clean.clone().unwrap_or_else(|| entry.name.clone());
            let under = if alone {
                String::new()
            } else {
                format!("{folder}/")
            };
            out.push((format!("{under}{name}"), held(&raw)));
        }
    }
    Ok(out)
}

/// The upload of a recorded case, and the time it was read at
fn upload(id: &str) -> Result<(Files, DateTime), String> {
    let fixtures = recorded::repository().join("tests/fixtures");
    let (path, zone) = id.split_once('@').map_or((id, ""), |(p, z)| (p, z));
    let path = path.strip_prefix("server/").unwrap_or(path);
    let source = match path.strip_prefix("upload/") {
        Some(rest) => fixtures.join("importers").join(rest),
        None => fixtures.join(path.strip_prefix("refused/").unwrap_or(path)),
    };
    let mut out = Vec::new();
    if source.is_dir() {
        walk(&source, "", &mut out).map_err(|e| format!("{id}: {e}"))?;
    } else {
        let name = source.file_name().map(|n| n.to_string_lossy().into_owned());
        let raw = std::fs::read(&source).map_err(|e| format!("{id}: {e}"))?;
        out.push((name.unwrap_or_default(), held(&raw)));
    }
    // 2026-11-16T02:30Z in the other zones, 2026-11-15T12:00Z in the rest
    let half_past = |time: DateTime| DateTime { minute: 30, ..time };
    let now = match zone {
        "America/New_York" => half_past(at(2026, 11, 15, 21, -18_000)),
        "Pacific/Auckland" => half_past(at(2026, 11, 16, 15, 46_800)),
        _ => at(2026, 11, 15, 12, 0),
    };
    Ok((Files::new(unpacked(out)?), now))
}

/// Lab report PDFs and scans have no reader yet
const LATER: [&str; 2] = ["pdf-labs", "scan-labs"];

/// A recorded value as the recording writes it: a decimal it marks comes back from reading as a member named so, which
/// writing would mark again
fn recorded_as(value: &Value) -> String {
    canon::dumps(value).replace("\"~~", "\"~")
}

/// Every importer's score and what each one answers when it is named, cycle records off and on
fn whole(folder: &str, cases: usize) -> Result<(), String> {
    let mut seen = 0;
    let mut differ = Vec::new();
    for case in recorded::cases("read").map_err(|e| e.to_string())? {
        if !case.id.starts_with(folder) {
            continue;
        }
        seen += 1;
        let layer = case.value("read")?;
        let (files, now) = upload(&case.id)?;
        let mut a = Ask::new(Edition::Server, now);
        let ranked = scores(&files, &a, &mut budget()).map_err(|e| format!("{e:?}"))?;
        for Match { name, score } in ranked {
            let wanted = member(&layer, name);
            if LATER.contains(&name) {
                continue;
            }
            if *member(wanted, "score") != Value::Float(score) {
                differ.push(format!("{} {name}: score {score}", case.id));
            }
            for (label, cycle) in [("cycle off", false), ("cycle on", true)] {
                a.cycle = cycle;
                let wanted = member(wanted, label);
                let refused = member(wanted, "~refused");
                let got = match answer(&files, Some(name), &Given::default(), &a) {
                    Ok(answer) if *refused == Value::Null => {
                        let got = answer.to_value();
                        (canon::dumps(&got) == recorded_as(wanted))
                            .then_some(())
                            .ok_or(got)
                    }
                    Err(Stop::Refused(r)) => {
                        let said = Value::Str(r.said(Edition::Server));
                        (items(refused).get(1) == Some(&said))
                            .then_some(())
                            .ok_or(said)
                    }
                    Ok(answer) => Err(answer.to_value()),
                    Err(Stop::Unreadable) => Err(Value::Null),
                };
                if let Err(got) = got {
                    differ.push(format!(
                        "{} {name} {label}:\n{}{}",
                        case.id,
                        canon::dumps(&got),
                        recorded_as(wanted)
                    ));
                }
            }
        }
    }
    assert_eq!(seen, cases);
    let first: Vec<String> = differ
        .iter()
        .take(6)
        .map(|d| d.chars().take(3000).collect())
        .collect();
    assert!(
        differ.is_empty(),
        "{} differ\n{}",
        differ.len(),
        first.join("\n")
    );
    Ok(())
}

#[test]
fn all_40_uploads_whole() {
    // and 6 of them again in two other time zones
    assert_eq!(whole("server/upload/", 46), Ok(()));
}

#[test]
fn all_14_refusals() {
    assert_eq!(whole("server/refused/", 14), Ok(()));
}

// ---------------------------------------------------------------- picking

const UHC: &str = r#"{"list": [{"claimKey": "K", "claimId": "U1", "claimType": "MEDICAL", "serviceDate": "2026-03-01",
"providerName": "N", "claimStatus": "P", "balance": {"healthPlanPays": {"value": "1"}}}],
"details": {"K": {"a": {"healthCareClaimDetails": {}}}}}"#;
const LABS: &str = "Date,Test,Value,Unit\n2026-03-02,Potassium,4.1,mmol/L\n";

fn names(found: &[Match]) -> Vec<&str> {
    found.iter().map(|m| m.name).collect()
}

#[test]
fn ties_go_by_name() {
    let bcbs = r#"{"details": {"C-1": {"claimId": "B", "claimType": "Professional", "claimStatus": "Processed",
"serviceFromDate": "2026-03-01T00:00:00", "isClaimDenied": false, "billedChargeAmount": 10.0,
"bcbsnePaidAmount": 5.0, "memberPayableAmount": 5.0}}}"#;
    let two = files(&[("a.json", UHC), ("b.json", bcbs)]);
    let found = find(&two, &ask(Edition::Server), &mut budget()).unwrap_or_default();
    assert_eq!(names(&found), ["bcbs", "uhc"]);
    let scored: Vec<f64> = found.iter().map(|m| m.score).collect();
    assert_eq!(scored.first(), scored.last(), "{found:?}");
    let done = done!(&two, None, &Given::default(), &ask(Edition::Server));
    assert_eq!(
        (done.importer, done.tied.as_slice()),
        ("bcbs", &["uhc"][..])
    );
    // nothing at 0.2 or over
    let none = files(&[("a.bin", "x")]);
    assert_eq!(
        find(&none, &ask(Edition::Server), &mut budget()),
        Ok(Vec::new())
    );
    // a spreadsheet without the columns of lab results scores under that
    let bank = files(&[("b.csv", "Test,Value\n1,2\n")]);
    let ranked = scores(&bank, &ask(Edition::Server), &mut budget()).unwrap_or_default();
    assert_eq!(ranked.len(), IMPORTERS.len());
    let best = ranked
        .iter()
        .max_by(|a, b| a.score.total_cmp(&b.score))
        .map(|m| (m.name, m.score));
    assert!(
        best.is_some_and(|(name, score)| name == "csv" && score > 0.0 && score < 0.2),
        "{best:?}"
    );
    assert_eq!(
        find(&bank, &ask(Edition::Server), &mut budget()),
        Ok(Vec::new())
    );
}

#[test]
fn a_file_that_cant_be_opened_stops_the_upload() {
    let shut: Arc<dyn Open> = Arc::new(Bytes {
        raw: None,
        size: Ok(()),
    });
    let upload = Files::new(vec![
        ("claims.json".to_owned(), held(UHC.as_bytes())),
        ("labs.csv".to_owned(), shut),
    ]);
    let a = ask(Edition::Phone);
    assert_eq!(find(&upload, &a, &mut budget()), Err(Stop::Unreadable));
    assert!(matches!(
        answer(&upload, Some("uhc"), &Given::default(), &a),
        Err(Stop::Unreadable)
    ));
}

#[test]
fn a_file_whose_size_says_it_is_missing_isnt_named() {
    let gone: Arc<dyn Open> = Arc::new(Bytes {
        raw: Some(LABS.as_bytes().to_vec()),
        size: Err(OpenError::Missing),
    });
    let upload = Files::new(vec![
        ("claims.json".to_owned(), held(UHC.as_bytes())),
        ("labs.csv".to_owned(), gone),
    ]);
    let done = done!(
        &upload,
        Some("uhc"),
        &Given::default(),
        &ask(Edition::Server),
    );
    assert!(done.unread.is_empty(), "{:?}", done.unread);
}

#[test]
fn an_unknown_importer_is_said() {
    let upload = files(&[("a.bin", "x")]);
    match answer(
        &upload,
        Some("zz"),
        &Given::default(),
        &ask(Edition::Server),
    ) {
        Err(Stop::Refused(r @ Refusal::Registry(_))) => {
            assert_eq!(r.said(Edition::Server), "There's no importer called 'zz'.");
            assert_eq!(format!("{r:?}"), "NoImporter");
        }
        other => panic!("{other:?}"),
    }
}

/// A budget of this many cells for a file
fn cells(most: u64) -> Budget {
    Budget::new(Limits {
        cells: most,
        ..Limits::default()
    })
}

/// A file of an insurer's export, long enough that looking at its start costs more than a hundred cells
fn long_export() -> String {
    format!(r#"{{"list": [], "note": "{}"}}"#, "n".repeat(20_000))
}

#[test]
fn a_look_that_runs_out_refuses_the_upload_only_when_nothing_else_matches() {
    let big = long_export();
    let alone = files(&[("big.json", big.as_str())]);
    let a = ask(Edition::Server);
    let over = Err(Stop::Refused(Refusal::OverLimit));
    assert_eq!(find(&alone, &a, &mut cells(100)), over);
    assert_eq!(
        scores(&alone, &a, &mut cells(100)).map(|_| ()),
        Err(Stop::Refused(Refusal::OverLimit))
    );
    let beside = files(&[("big.json", big.as_str()), ("labs.csv", LABS)]);
    let found = find(&beside, &a, &mut cells(100)).unwrap_or_default();
    assert_eq!(names(&found), ["csv"]);
}

#[test]
fn a_name_made_to_probe_what_nothing_read_is_given_back() {
    let many: Vec<String> = (0..20).map(|i| format!("d/{i:0900}.dat")).collect();
    let mut upload = vec![("claims.json", UHC)];
    upload.extend(many.iter().map(|rel| (rel.as_str(), "x")));
    // room for the names the answer says, and one made name at a time
    let mut b = Budget::new(Limits {
        held_bytes: 30_000,
        ..Limits::default()
    });
    let got = read(
        &files(&upload),
        Some("uhc"),
        &Given::default(),
        &ask(Edition::Phone),
        &mut b,
        &mut |_| {},
    );
    assert!(matches!(got, Ok(Answer::Read(_))));
}

#[test]
fn each_look_at_the_start_of_a_file_is_counted_by_its_bytes() {
    let fixtures = recorded::repository().join("tests/fixtures/importers");
    let text = |path: &str| std::fs::read(fixtures.join(path)).unwrap_or_default();
    let export = "apple-health/ecg/apple_health_export/export.xml";
    // the importer, its file, and what of it is read
    let cases = [
        (
            "uhc",
            "claims.json",
            text("uhc/member-export/claims.json"),
            65_536,
        ),
        (
            "bcbs",
            "claims.json",
            text("bcbs/member-export/claims.json"),
            65_536,
        ),
        (
            "ccda",
            "a.xml",
            text("ccda/maple-grove-ccd/maple-grove-ccd.xml"),
            8192,
        ),
        (
            "fhir",
            "a.json",
            text("fhir/portal-everything/bundle.json"),
            65_536,
        ),
        ("apple-health", "export.xml", text(export), 262_144),
        // no name to go by: looked at once to be found, and once to be sure
        ("apple-health", "other.xml", text(export), 2 * 262_144),
    ];
    for (name, file, raw, most) in cases {
        let Some(importer) = IMPORTERS.iter().find(|i| i.name == name) else {
            panic!("{name}");
        };
        let reads = if file == "other.xml" { 2 } else { 1 };
        let read = raw.len().min(most / reads);
        let wanted = u64::try_from(reads * (1 + read / 64)).unwrap_or_default();
        let upload = Files::new(vec![(file.to_owned(), held(&raw))]);
        let looked = |most| (importer.detect)(&upload, &ask(Edition::Server), &mut cells(most));
        assert!(looked(wanted).is_ok_and(|s| s > 0.0), "{name} {file}");
        assert_eq!(
            looked(wanted - 1),
            Err(Stop::Refused(Refusal::OverLimit)),
            "{name} {file}"
        );
    }
    let care = files(&[
        ("api/lab_panels.json", "[]"),
        ("api/lab_results.json", long_export().as_str()),
    ]);
    let looked = IMPORTERS
        .iter()
        .find(|i| i.name == "carespace")
        .map(|i| (i.detect)(&care, &ask(Edition::Server), &mut cells(64)));
    assert_eq!(looked, Some(Err(Stop::Refused(Refusal::OverLimit))));
}

#[test]
fn what_an_export_of_its_own_holds_is_left_out_of_a_tie() -> Result<(), String> {
    let fixtures = recorded::repository().join("tests/fixtures/importers");
    for (under, tied) in [("documents/9/", &[][..]), ("files/", &["sanguity"][..])] {
        let mut listed = Vec::new();
        for (case, into) in [("sanguity/export", ""), ("carespace/full", under)] {
            walk(&fixtures.join(case), into, &mut listed).map_err(|e| e.to_string())?;
        }
        listed.push(("a.bin".to_owned(), held(b"x")));
        let done = done!(
            &Files::new(listed),
            None,
            &Given::default(),
            &ask(Edition::Server)
        );
        let picked = if tied.is_empty() {
            "sanguity"
        } else {
            "carespace"
        };
        assert_eq!(
            (done.importer, done.tied.as_slice()),
            (picked, tied),
            "{under}"
        );
    }
    Ok(())
}

#[test]
fn a_failed_read_doesnt_say_again_what_its_refusal_named() {
    let odd = "When,What,How much\n2026-03-02,Iron,5\n";
    let upload = files(&[("a.csv", odd), ("b.csv", odd)]);
    let got = answer(
        &upload,
        Some("csv"),
        &Given::default(),
        &ask(Edition::Server),
    );
    let Err(Stop::Refused(r)) = got else {
        panic!("{got:?}");
    };
    let said = r.said(Edition::Server);
    assert!(!said.contains("Not read"), "{said}");
}

// ---------------------------------------------------------------- what isn't read

fn said_of(done: &Done) -> String {
    let things: Vec<(String, How)> = done
        .unread
        .iter()
        .map(|t| (t.name.clone(), t.how))
        .collect();
    unread_said(&things, !done.unchecked.is_empty())
}

#[test]
fn together_is_told_apart() {
    let upload = files(&[("claims.json", UHC), ("labs.csv", LABS)]);
    let done = done!(&upload, None, &Given::default(), &ask(Edition::Server));
    assert_eq!(done.importer, "uhc");
    assert_eq!(
        said_of(&done),
        "Not read in this import: labs.csv. Sanguity reads one kind of file at a time: add it again by itself."
    );
}

#[test]
fn what_isnt_read_is_named_five_then_counted() {
    let mut upload = vec![("claims.json".to_owned(), UHC.to_owned())];
    upload.extend((0..7).map(|i| (format!("labs{i}.csv"), LABS.to_owned())));
    let done = done!(
        &files(&upload),
        Some("uhc"),
        &Given::default(),
        &ask(Edition::Server),
    );
    assert_eq!(
        said_of(&done),
        "Not read in this import: labs0.csv, labs1.csv, labs2.csv, labs3.csv, labs4.csv and 2 more. Sanguity reads one \
         kind of file at a time: add them again by themselves."
    );
}

#[test]
fn what_no_importer_reads_by_its_name_isnt_said() {
    let upload = files(&[
        ("claims.json", UHC),
        ("photo.jpg", "x"),
        ("page.html", "x"),
        ("more/Thumbs.db", LABS),
        ("more/.labs.csv", LABS),
    ]);
    let done = done!(
        &upload,
        Some("uhc"),
        &Given::default(),
        &ask(Edition::Server)
    );
    assert_eq!(said_of(&done), "");
    // ...nor counted among those looked at
    let mut upload = vec![("claims.json".to_owned(), UHC.to_owned())];
    upload.extend((0..301).map(|i| (format!("p{i:03}.jpg"), "x".to_owned())));
    let done = done!(
        &files(&upload),
        Some("uhc"),
        &Given::default(),
        &ask(Edition::Server)
    );
    assert_eq!(done.unchecked, Vec::<String>::new());
}

#[test]
fn a_summarys_wrapping_isnt_looked_at_on_a_phone() {
    let upload = files(&[
        ("claims.json", UHC),
        ("README.TXT", LABS),
        ("INDEX.HTM", LABS),
        ("IHE_XDM/SUBSET01/METADATA.XML", LABS),
        ("IHE_XDM/SUBSET01/STYLE.XSL", LABS),
        ("b.csv", LABS),
    ]);
    // all of one zip, of which something was read
    let mut given = Given::default();
    for (rel, _) in upload.iter() {
        given.zips.insert(rel.clone(), "summary.zip".to_owned());
    }
    let done = done!(&upload, Some("uhc"), &given, &ask(Edition::Phone));
    let left: Vec<&str> = done
        .phone
        .iter()
        .flat_map(|p| &p.left)
        .map(|(r, _)| r.as_str())
        .collect();
    assert_eq!(left, ["b.csv"]);
}

#[test]
fn phone_notes() {
    let upload = files(&[
        ("claims.json", UHC),
        ("labs.csv", LABS),
        ("notes.xyz", "?"),
        ("photo.jpg", ""),
        ("inner.zip", ""),
    ]);
    let done = done!(
        &upload,
        Some("uhc"),
        &Given::default(),
        &ask(Edition::Phone),
    );
    let Some(phone) = &done.phone else {
        panic!("no phone part");
    };
    let left: Vec<(&str, records::import::registry::Left)> = phone
        .left
        .iter()
        .map(|(r, how)| (r.as_str(), *how))
        .collect();
    use records::import::registry::Left;
    assert_eq!(
        left,
        [
            ("inner.zip", Left::None),
            ("notes.xyz", Left::None),
            ("photo.jpg", Left::None)
        ]
    );
    let named: Vec<&str> = done.unread.iter().map(|t| t.name.as_str()).collect();
    assert_eq!(named, ["labs.csv"]);
    assert!(done.unchecked.is_empty());
}

#[test]
fn only_300_files_are_probed() {
    let mut upload = vec![("claims.json".to_owned(), UHC.to_owned())];
    upload.extend((0..310).map(|i| (format!("f{i:03}.csv"), LABS.to_owned())));
    // plain text last
    upload.push(("a.txt".to_owned(), LABS.to_owned()));
    let done = done!(
        &files(&upload),
        Some("uhc"),
        &Given::default(),
        &ask(Edition::Server),
    );
    assert_eq!(done.unread.len(), 300);
    assert_eq!(done.unchecked.len(), 11);
    assert!(
        done.unchecked.iter().any(|r| r == "a.txt"),
        "{:?}",
        done.unchecked
    );
    assert!(said_of(&done).contains("and 295 more, and other files that weren't checked."));
}

#[test]
fn many_small_files_are_looked_through_once_each() {
    let mut upload = vec![("claims.json".to_owned(), UHC.to_owned())];
    upload.extend((0..20_000).map(|i| (format!("d{}/f{i}.dat", i % 7), "x".to_owned())));
    let upload = files(&upload);
    let began = Instant::now();
    let done = done!(&upload, None, &Given::default(), &ask(Edition::Server));
    assert_eq!(done.importer, "uhc");
    assert_eq!(done.unchecked.len(), 20_000 - 300);
    assert!(
        began.elapsed() < Duration::from_secs(60),
        "{:?}",
        began.elapsed()
    );
}

#[test]
fn looking_for_the_importer_counts_against_the_budget() {
    let upload: Vec<(String, &str)> = (0..2000).map(|i| (format!("f{i}.dat"), "x")).collect();
    let limits = Limits {
        cells: 1000,
        ..Limits::default()
    };
    let found = find(
        &files(&upload),
        &ask(Edition::Server),
        &mut Budget::new(limits),
    );
    assert_eq!(found, Err(Stop::Refused(Refusal::OverLimit)));
}

#[test]
fn an_answer_shows_no_text() {
    let upload = files(&[("claims.json", UHC.replace("\"U1\"", "5"))]);
    let got = answer(
        &upload,
        Some("uhc"),
        &Given::default(),
        &ask(Edition::Server),
    );
    let Ok(Answer::Problems { problems, .. }) = &got else {
        panic!("{got:?}");
    };
    assert_eq!(format!("{problems:?}"), "[Problem]");
    assert_eq!(
        problems.first().map(|p| p.said()),
        Some("details[1]: its claimId must be text")
    );
    assert_eq!(format!("{got:?}"), "Ok(Problems(uhc, 1))");
}

#[test]
fn reported_names_reach_the_importer() {
    let upload = files(&[("l.csv", "Date,Test,Value\n2026-03-02,potassium,4.1\n")]);
    let names = |given: &Given| {
        let done = done!(&upload, Some("csv"), given, &ask(Edition::Server));
        canon::dumps(&done.data.node().into_value())
    };
    let given = Given {
        reported: BTreeMap::from([("csv".to_owned(), ["potassium".to_owned()].into())]),
        ..Given::default()
    };
    let plain = names(&Given::default());
    assert!(plain.contains(r#""name": "Potassium, Blood""#), "{plain}");
    assert!(!names(&given).contains(r#""name": "Potassium, Blood""#));
}
