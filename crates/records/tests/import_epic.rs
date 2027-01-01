//! Epic MyChart exports held to what 0.4.2 gives for the same files, and to the importer's limits

use std::io::Cursor;
use std::sync::Arc;

use proptest::prelude::*;
use pycompat::date::{Date, DateTime, Offset};
use pycompat::json::{self, Key, Options, Style, Value};
use records::Edition;
use records::import::epic::IMPORTER;
use records::import::people;
use records::import::{
    Ask, Budget, Files, Limits, Open, OpenError, Read, Refusal, Rel, Stop, Warning,
};

const TABLE: &str = include_str!("data/epic.tsv");

struct Bytes(Arc<Vec<u8>>);

impl Open for Bytes {
    fn open(&self) -> Result<Box<dyn std::io::Read + '_>, OpenError> {
        Ok(Box::new(Cursor::new(self.0.as_slice())))
    }

    fn size(&self) -> Result<u64, OpenError> {
        Ok(u64::try_from(self.0.len()).unwrap_or(u64::MAX))
    }

    fn read_at(&self, at: u64, buf: &mut [u8]) -> Result<usize, OpenError> {
        let from = usize::try_from(at).unwrap_or(usize::MAX);
        let rest = self.0.get(from..).unwrap_or_default();
        let n = rest.len().min(buf.len());
        for (to, byte) in buf.iter_mut().zip(rest) {
            *to = *byte;
        }
        Ok(n)
    }
}

fn files<S: AsRef<str>, B: AsRef<[u8]>>(of: &[(S, B)]) -> Files {
    Files::new(
        of.iter()
            .map(|(rel, raw)| {
                let open: Arc<dyn Open> = Arc::new(Bytes(Arc::new(raw.as_ref().to_vec())));
                (rel.as_ref().to_owned(), open)
            })
            .collect(),
    )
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

fn parse_within<S: AsRef<str>, B: AsRef<[u8]>>(
    of: &[(S, B)],
    a: &Ask,
    limits: Limits,
) -> Result<Read, Stop> {
    (IMPORTER.parse)(&files(of), a, &mut Budget::new(limits))
}

fn parse<S: AsRef<str>, B: AsRef<[u8]>>(of: &[(S, B)]) -> Result<Read, Stop> {
    parse_within(of, &ask(Edition::Server), Limits::default())
}

fn read_json(text: &str) -> Value {
    let options = Options {
        max_depth: 512,
        keep_decimals: false,
    };
    json::read(text, &options).map_or(Value::Null, |read| read.value)
}

/// A value as one text, its keys in order
fn written(v: &Value) -> String {
    let style = Style {
        ascii: true,
        sort_keys: true,
        compact: true,
    };
    json::write(v, style)
}

fn list(v: &Value) -> &[Value] {
    match v {
        Value::Array(items) => items,
        _ => &[],
    }
}

fn item(v: &Value, i: usize) -> &Value {
    list(v).get(i).unwrap_or(&Value::Null)
}

fn text(v: &Value) -> &str {
    match v {
        Value::Str(s) => s,
        _ => "",
    }
}

fn get<'a>(v: &'a Value, key: &str) -> &'a Value {
    match v {
        Value::Object(o) => o.get(key).unwrap_or(&Value::Null),
        _ => &Value::Null,
    }
}

fn string(s: &str) -> Value {
    Value::Str(s.to_owned())
}

fn strings<'a>(of: impl IntoIterator<Item = &'a str>) -> Value {
    Value::Array(of.into_iter().map(string).collect())
}

fn object(of: Vec<(&str, Value)>) -> Value {
    Value::Object(
        of.into_iter()
            .map(|(k, v)| (Key::from(k.to_owned()), v))
            .collect(),
    )
}

fn data_of(read: &Read) -> Value {
    read.data.node().into_value()
}

fn words(warning: &Warning) -> &str {
    match warning {
        Warning::Plain(text)
        | Warning::Check(text)
        | Warning::NotRead { text, .. }
        | Warning::LeftOut { text, .. } => text,
    }
}

fn said(read: &Read) -> Vec<&str> {
    read.warnings.iter().map(words).collect()
}

fn events(read: &Read, kind: &str) -> Vec<Value> {
    let data = data_of(read);
    let all = list(get(&data, "events")).iter();
    all.filter(|e| text(get(e, "k")) == kind).cloned().collect()
}

fn sorted<'a>(of: impl IntoIterator<Item = &'a String>) -> Value {
    let mut all: Vec<&str> = of.into_iter().map(String::as_str).collect();
    all.sort_unstable();
    strings(all)
}

// ---------------------------------------------------------------- the table

/// What of the answer a parse gives
fn parsed(given: &Files, a: &Ask, expected: &Value) -> Vec<(&'static str, Value)> {
    let parse = (IMPORTER.parse)(given, a, &mut Budget::new(Limits::default()));
    let read = match parse {
        Ok(read) => read,
        Err(Stop::Refused(Refusal::Epic(why))) => {
            // 0.4.2's own sentences are kept; where it failed otherwise, or in Python's words, these are its own
            let sentence = why.said(a.edition);
            let own = sentence.starts_with("Nothing in the Epic")
                || sentence.starts_with("This doesn't look like");
            let of_python = text(get(expected, "refused"));
            if own || of_python.starts_with("Nothing in the Epic") {
                return vec![("refused", string(&sentence))];
            }
            let theirs = get(expected, "failed") != &Value::Null || !of_python.is_empty();
            let name = why.name();
            return vec![if theirs {
                match get(expected, "failed") {
                    Value::Null => ("refused", string(of_python)),
                    failed => ("failed", failed.clone()),
                }
            } else {
                ("refused", string(name))
            }];
        }
        Err(stop) => return vec![("stopped", string(&format!("{stop:?}")))],
    };
    let warnings = read
        .warnings
        .iter()
        .map(|w| match w {
            Warning::Plain(text) | Warning::LeftOut { text, .. } => strings(["str", text]),
            Warning::Check(text) => strings(["Check", text]),
            Warning::NotRead { text, .. } => strings(["NotRead", text]),
        })
        .collect();
    let whose = read
        .notes
        .whose
        .iter()
        .map(|p| strings([p.name.as_str(), p.born.as_str()]))
        .collect();
    let mut told: Vec<&Rel> = read.notes.told.iter().map(|(rel, _)| rel).collect();
    told.sort_unstable();
    told.dedup();
    vec![
        ("data", data_of(&read)),
        ("warnings", Value::Array(warnings)),
        ("took", sorted(&read.took)),
        ("told", sorted(told)),
        ("passed_over", sorted(&read.notes.passed_over)),
        ("whose", Value::Array(whose)),
    ]
}

/// The bytes of a file as the table writes it
fn bytes(of: &Value) -> Vec<u8> {
    match of {
        Value::Str(s) => s.as_bytes().to_vec(),
        _ => {
            if let Value::Str(start) = get(of, "start") {
                let spaces = match get(of, "spaces") {
                    Value::Int(n) => n.to_f64().unwrap_or(0.0) as usize,
                    _ => 0,
                };
                let mut out = start.as_bytes().to_vec();
                out.resize(out.len() + spaces, b' ');
                return out;
            }
            unbase64(text(get(of, "b64")))
        }
    }
}

fn unbase64(text: &str) -> Vec<u8> {
    let (mut out, mut bits, mut held) = (Vec::new(), 0_u32, 0);
    for c in text.bytes() {
        let six = match c {
            b'A'..=b'Z' => c - b'A',
            b'a'..=b'z' => c - b'a' + 26,
            b'0'..=b'9' => c - b'0' + 52,
            b'+' => 62,
            b'/' => 63,
            _ => continue,
        };
        bits = (bits << 6) | u32::from(six);
        held += 6;
        if held >= 8 {
            held -= 8;
            out.push((bits >> held) as u8);
            bits &= (1 << held) - 1;
        }
    }
    out
}

/// The people the server noted, in the form the crate keeps them in
fn expected(given: &Value) -> Value {
    let Value::Object(given) = given else {
        return Value::Null;
    };
    let mut out = given.clone();
    if let Some(whose) = out.get_mut("whose") {
        let people = list(whose)
            .iter()
            .filter_map(|pair| people::person(text(item(pair, 0)), text(item(pair, 1))))
            .map(|p| strings([p.name.as_str(), p.born.as_str()]))
            .collect();
        *whose = Value::Array(people);
    }
    if let Some(told) = out.get_mut("told") {
        let mut all: Vec<&str> = list(told).iter().map(text).collect();
        all.dedup();
        *told = strings(all);
    }
    Value::Object(out)
}

/// What the crate answers for a row of the table
fn answered(args: &Value, expected: &Value) -> Value {
    let edition = match text(item(args, 0)) {
        "phone" => Edition::Phone,
        _ => Edition::Server,
    };
    let named = |v: &Value| match v {
        Value::Str(s) => Some(s.clone()),
        _ => None,
    };
    let mut a = ask(edition);
    (a.org, a.tag) = (named(item(args, 1)), named(item(args, 2)));
    let of: Vec<(&str, Vec<u8>)> = list(item(args, 3))
        .iter()
        .map(|file| (text(item(file, 0)), bytes(item(file, 1))))
        .collect();
    let given = files(&of);
    let budget = || Budget::new(Limits::default());
    let score = (IMPORTER.detect)(&given, &a, &mut budget()).unwrap_or(-1.0);
    let reads = IMPORTER.reads.map(|reads| reads(&given, &a, &mut budget()));
    let exports = IMPORTER
        .exports
        .map(|exports| exports(&given, &a, &mut budget()));
    let exports = exports.and_then(Result::ok).unwrap_or_default();
    let mut out = vec![
        ("detect", Value::Float(score)),
        (
            "reads",
            sorted(&reads.and_then(Result::ok).unwrap_or_default()),
        ),
        (
            "exports",
            Value::Object(
                exports
                    .iter()
                    .map(|(root, of)| (Key::from(root.clone()), sorted(of)))
                    .collect(),
            ),
        ),
    ];
    out.extend(parsed(&given, &a, expected));
    object(out)
}

/// The parts of two answers that differ
fn differences(got: &Value, expected: &Value) -> Vec<String> {
    let Value::Object(expected_parts) = expected else {
        return vec!["not an answer".to_owned()];
    };
    let mut out = Vec::new();
    if written(got) == written(expected) {
        return out;
    }
    for (name, want) in expected_parts {
        let (have, want) = (written(get(got, name)), written(want));
        if have != want {
            let from = have
                .chars()
                .zip(want.chars())
                .take_while(|(a, b)| a == b)
                .count()
                .saturating_sub(120);
            let cut = |s: &str| s.chars().skip(from).take(300).collect::<String>();
            out.push(format!(
                "{}: got {} | want {}",
                name.as_str(),
                cut(&have),
                cut(&want)
            ));
        }
    }
    if out.is_empty() {
        out.push(format!("more than expected: {}", written(got).len()));
    }
    out
}

#[test]
fn table_matches() {
    let mut wrong = Vec::new();
    let mut rows = 0;
    for (at, line) in TABLE.lines().enumerate() {
        let mut columns = line.split('\t').skip(1);
        let args = read_json(columns.next().unwrap_or_default());
        let want = expected(&read_json(columns.next().unwrap_or_default()));
        let found = differences(&answered(&args, &want), &want);
        if !found.is_empty() {
            wrong.push(format!("row {}: {}", at + 1, found.join("\n    ")));
        }
        rows += 1;
    }
    assert!(rows > 200, "{rows} rows");
    let n = wrong.len();
    assert!(
        n == 0,
        "{n} of {rows} rows differ\n{}",
        wrong.into_iter().take(8).collect::<Vec<_>>().join("\n")
    );
}

// ---------------------------------------------------------------- the recording

fn fixture_files(folder: &std::path::Path, below: &str, out: &mut Vec<(String, Vec<u8>)>) {
    let Ok(entries) = std::fs::read_dir(folder.join(below)) else {
        return;
    };
    for entry in entries.flatten() {
        let name = entry.file_name().to_string_lossy().into_owned();
        let rel = if below.is_empty() {
            name
        } else {
            format!("{below}/{name}")
        };
        if entry.path().is_dir() {
            fixture_files(folder, &rel, out);
        } else {
            out.push((rel, std::fs::read(entry.path()).unwrap_or_default()));
        }
    }
}

#[test]
fn recorded_willowbrook() {
    let tests = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../../tests/fixtures");
    let mut upload = Vec::new();
    fixture_files(
        &tests.join("importers/epic-mychart/willowbrook-export"),
        "",
        &mut upload,
    );
    upload.sort();
    for zone in ["", "@Pacific/Auckland", "@America/Chicago"] {
        let folder = tests.join(format!(
            "recorded/server/upload/epic-mychart/willowbrook-export{zone}"
        ));
        let folder = match std::fs::read_dir(&folder) {
            Ok(_) => folder,
            // the zone's folder has its own name
            Err(_) => zoned(&tests, zone.split('/').next().unwrap_or_default()),
        };
        let recorded =
            read_json(&std::fs::read_to_string(folder.join("read.json")).unwrap_or_default());
        let recorded = get(&recorded, "epic-mychart");
        let answer = get(recorded, "cycle off");
        let a = ask(Edition::Server);
        let score = (IMPORTER.detect)(&files(&upload), &a, &mut Budget::new(Limits::default()));
        assert_eq!(
            Ok(get(recorded, "score")),
            score.map(Value::Float).as_ref().map_err(Clone::clone)
        );
        let read = parse(&upload).unwrap_or_default();
        assert_eq!(
            written(get(answer, "data")),
            written(&data_of(&read)),
            "{zone}"
        );
        assert_eq!(
            written(get(answer, "warnings")),
            written(&strings(said(&read))),
            "{zone}"
        );
    }
}

/// The recording of one zone, whose folder is "willowbrook-export@America/<city>"
fn zoned(fixtures: &std::path::Path, zone: &str) -> std::path::PathBuf {
    let folder = fixtures.join(format!(
        "recorded/server/upload/epic-mychart/willowbrook-export{zone}"
    ));
    let city = std::fs::read_dir(&folder)
        .ok()
        .and_then(|mut all| all.next())
        .and_then(Result::ok);
    city.map_or(folder, |city| city.path())
}

// ---------------------------------------------------------------- made visit records and zips

/// A visit record of a day: a medication list, and what else its body holds
fn visit(day: &str, medicines: &[&str], more: &str) -> String {
    let entries: String = medicines
        .iter()
        .map(|name| {
            format!(
                "<entry><substanceAdministration><id root=\"1.2\" extension=\"{name}\"/><statusCode code=\"active\"/>\
                 <effectiveTime><low value=\"20250110\"/></effectiveTime><consumable><manufacturedProduct>\
                 <manufacturedMaterial><code displayName=\"{name}\"/></manufacturedMaterial></manufacturedProduct>\
                 </consumable></substanceAdministration></entry>"
            )
        })
        .collect();
    format!(
        "<ClinicalDocument xmlns=\"urn:hl7-org:v3\"><effectiveTime value=\"{day}\"/><componentOf>\
         <encompassingEncounter><id root=\"1.9\" extension=\"{day}\"/><effectiveTime><low value=\"{day}\"/>\
         </effectiveTime></encompassingEncounter></componentOf><component><structuredBody><component><section>\
         <code code=\"10160-0\"/><title>Medications</title>{entries}</section></component>{more}</structuredBody>\
         </component></ClinicalDocument>"
    )
}

/// A file of a stored zip, which may say it is another size, or packed another way
struct Member {
    name: String,
    data: Vec<u8>,
    said: Option<u32>,
    method: u16,
}

fn member(name: &str, data: &str) -> Member {
    Member {
        name: name.to_owned(),
        data: data.as_bytes().to_vec(),
        said: None,
        method: 0,
    }
}

fn zip(members: &[Member]) -> Vec<u8> {
    let (mut out, mut directory) = (Vec::new(), Vec::new());
    for m in members {
        let at = u32::try_from(out.len()).unwrap_or(u32::MAX);
        let size = u32::try_from(m.data.len()).unwrap_or(u32::MAX);
        let mut header = Vec::new();
        header.extend(20_u16.to_le_bytes());
        header.extend(0_u16.to_le_bytes());
        header.extend(m.method.to_le_bytes());
        header.extend(0x0021_0000_u32.to_le_bytes());
        header.extend(crc32fast::hash(&m.data).to_le_bytes());
        header.extend(size.to_le_bytes());
        header.extend(m.said.unwrap_or(size).to_le_bytes());
        header.extend(u16::try_from(m.name.len()).unwrap_or(0).to_le_bytes());
        header.extend(0_u16.to_le_bytes());
        out.extend(b"PK\x03\x04");
        out.extend(&header);
        out.extend(m.name.as_bytes());
        out.extend(&m.data);
        directory.extend(b"PK\x01\x02");
        directory.extend(20_u16.to_le_bytes());
        directory.extend(header.iter());
        directory.extend([0; 10]);
        directory.extend(at.to_le_bytes());
        directory.extend(m.name.as_bytes());
    }
    let at = u32::try_from(out.len()).unwrap_or(u32::MAX);
    let n = u16::try_from(members.len()).unwrap_or(u16::MAX);
    out.extend(&directory);
    out.extend(b"PK\x05\x06\0\0\0\0");
    out.extend(n.to_le_bytes());
    out.extend(n.to_le_bytes());
    out.extend(u32::try_from(directory.len()).unwrap_or(0).to_le_bytes());
    out.extend(at.to_le_bytes());
    out.extend(0_u16.to_le_bytes());
    out
}

const NO_LETTERS: (&str, &[u8]) = ("letters/x_letters.json", b"{}");

fn export_of(records: &[(&str, Vec<u8>)]) -> Vec<(String, Vec<u8>)> {
    let mut out = vec![(NO_LETTERS.0.to_owned(), NO_LETTERS.1.to_vec())];
    out.extend(
        records
            .iter()
            .map(|(name, raw)| (format!("visit-records/{name}"), raw.clone())),
    );
    out
}

fn titles(events: &[Value]) -> Vec<&str> {
    events.iter().map(|e| text(get(e, "title"))).collect()
}

#[test]
fn visit_records_one_at_a_time() {
    // each is 60 KB of rows, which as a tree is some hundreds of KB, and 500 of them far past the limit
    let rows = "<tr><td>made up</td></tr>".repeat(2_400);
    let notes = format!(
        "<component><section><code code=\"x\"/><title>Notes</title><text><table><tbody>{rows}</tbody></table></text></section></component>"
    );
    let members: Vec<Member> = (0..500)
        .map(|i| {
            member(
                &format!("{i:03}.xml"),
                &visit("20260314", &["Aspirin"], &notes),
            )
        })
        .collect();
    let upload = export_of(&[("all.zip", zip(&members))]);
    let limits = Limits {
        held_bytes: 64 * 1024 * 1024,
        ..Limits::default()
    };
    let read = parse_within(&upload, &ask(Edition::Server), limits);
    let read = read.map(|read| (events(&read, "med").len(), events(&read, "visit").len()));
    assert_eq!(read, Ok((1, 1)));
}

#[test]
fn what_reading_a_visit_record_takes_is_let_go_of_before_the_next() {
    let long = "w".repeat(100_000);
    // 60 records fit a limit that what two readings of them take would not
    let fits = |record: &dyn Fn(usize) -> String, held_bytes: u64| {
        let members: Vec<Member> = (0..60)
            .map(|i| member(&format!("{i:03}.xml"), &record(i)))
            .collect();
        let upload = export_of(&[("all.zip", zip(&members))]);
        let limits = Limits {
            held_bytes: held_bytes * 1024 * 1024,
            ..Limits::default()
        };
        let read = parse_within(&upload, &ask(Edition::Server), limits);
        assert_eq!(read.err(), None, "within {held_bytes} MiB");
    };
    // a medicine with long directions, the same in every record
    let medicine = format!(
        "<component><section><code code=\"10160-0\"/><entry><substanceAdministration><id root=\"1\" extension=\"a\"/>\
         <statusCode code=\"active\"/><effectiveTime><low value=\"20250110\"/></effectiveTime><text>{long}</text><consumable>\
         <manufacturedProduct><manufacturedMaterial>\
         <code displayName=\"A\"/></manufacturedMaterial></manufacturedProduct></consumable></substanceAdministration>\
         </entry></section></component>"
    );
    fits(&|_| visit("20260314", &[], &medicine), 6);
    // a visit whose kind is said in the narrative
    let narrative = format!(
        "<component><section><code code=\"x\"/><text><content ID=\"n\">{long}</content></text></section></component>"
    );
    let told = visit("20260314", &[], &narrative).replace(
        "<encompassingEncounter>",
        "<encompassingEncounter><code><originalText><reference value=\"#n\"/></originalText></code>",
    );
    fits(&|_| told.clone(), 4);
    // an organisation of each record's own, counted before the records are read
    let named = |i: usize| {
        visit("20260314", &[], "").replace(
            "<componentOf>",
            &format!(
                "<custodian><assignedCustodian><representedCustodianOrganization><name>{i}{long}</name>\
                 </representedCustodianOrganization></assignedCustodian></custodian><componentOf>"
            ),
        )
    };
    fits(&named, 10);
}

#[test]
fn members_in_name_order() {
    let members = [
        member("b.xml", &visit("20260614", &[], "")),
        member("a.xml", &visit("20260314", &[], "")),
        member("B.XML", &visit("20260101", &[], "")),
        member("c.txt", "made up"),
    ];
    let read = parse(&export_of(&[("v.zip", zip(&members))])).unwrap_or_default();
    let mut visits = events(&read, "visit");
    visits.sort_by_key(|e| written(get(e, "id")).parse::<u32>().unwrap_or(0));
    let days: Vec<&str> = visits.iter().map(|e| text(get(e, "t"))).collect();
    let noon = [
        "2026-01-01T12:00:00",
        "2026-06-14T12:00:00",
        "2026-03-14T12:00:00",
    ];
    // "B.XML" before "a.xml" before "b.xml"
    assert_eq!(days, [noon[0], noon[2], noon[1]]);
}

#[test]
fn newest_list_decides_what_is_taken_now() {
    let upload = export_of(&[
        (
            "new.xml",
            visit("20260614", &["Metformin"], "").into_bytes(),
        ),
        (
            "old.xml",
            visit("20260314", &["Metformin", "Warfarin"], "").into_bytes(),
        ),
    ]);
    let read = parse(&upload).unwrap_or_default();
    let meds = events(&read, "med");
    let status = |name: &str| {
        let med = meds.iter().find(|e| text(get(e, "title")) == name);
        let id = med.map_or_else(String::new, |e| written(get(e, "id")));
        let data = data_of(&read);
        text(get(get(get(&data, "details"), &id), "status")).to_owned()
    };
    assert_eq!(status("Metformin"), "Active");
    assert_eq!(status("Warfarin"), "Last on a visit's list 2026-03-14");
    assert!(
        said(&read)
            .iter()
            .any(|w| w.starts_with("Left out of the current medicines")),
        "{:?}",
        said(&read)
    );
}

#[test]
fn long_conversations_are_whole() {
    let message = |at: &str| format!("{{\"deliveryInstantISO\": \"{at}\", \"body\": \"hello\"}}");
    let short = format!(
        "{{\"details\": {{\"h\": {{\"subject\": \"Refill\", \"messages\": [{}]}}}}}}",
        message("2026-03-02T09:00:00Z")
    );
    let long = format!(
        "{{\"h\": {{\"messages\": [{}, {}]}}}}",
        message("2026-03-02T09:00:00Z"),
        message("2026-03-01T09:00:00Z")
    );
    let upload = [
        ("messages/x_messages.json", short),
        ("messages/x_messages_long_conversations_full.json", long),
    ];
    let read = parse(&upload).unwrap_or_default();
    let all = events(&read, "message");
    assert_eq!(titles(&all), ["Refill"]);
    let first = all.first().unwrap_or(&Value::Null);
    assert_eq!(text(get(first, "sub")), "2 messages");
    assert_eq!(text(get(first, "t")), "2026-03-01T09:00:00+00:00");
    assert_eq!(text(get(first, "end")), "2026-03-02T09:00:00+00:00");
}

#[test]
fn a_damaged_visit_zip_leaves_the_rest() {
    let good = visit("20260314", &[], "").into_bytes();
    let read = parse(&export_of(&[
        ("a.zip", b"not a zip".to_vec()),
        ("b.xml", good.clone()),
    ]));
    let read = read.unwrap_or_default();
    assert_eq!(events(&read, "visit").len(), 1);
    assert_eq!(
        said(&read),
        ["visit-records/a.zip couldn't be unpacked (BadZipFile) and was left out."]
    );
    // one whose packed bytes aren't what they say stops the read, in words
    let mut broken = member("a.xml", "\u{7f}\u{7f}\u{7f}\u{7f}");
    broken.method = 8;
    let stopped = parse(&export_of(&[("a.zip", zip(&[broken])), ("b.xml", good)]));
    let sentence = match stopped {
        Err(Stop::Refused(why)) => why.said(Edition::Server),
        _ => String::new(),
    };
    assert_eq!(
        sentence,
        "visit-records/a.zip is damaged, so the Epic MyChart export wasn't read."
    );
}

const TOO_MANY: &str =
    "The zips in visit-records/ hold more than can be read; the rest was left out.";

#[test]
fn five_thousand_members_and_one_more() {
    let members = |n: usize| -> Vec<Member> {
        (0..n)
            .map(|i| member(&format!("{i:04}.xml"), "<a/>"))
            .collect()
    };
    let within = parse(&export_of(&[("v.zip", zip(&members(5000)))])).unwrap_or_default();
    assert!(!said(&within).contains(&TOO_MANY), "{:?}", said(&within));
    // with nothing else to show, the notes are the refusal
    let past = parse(&export_of(&[("v.zip", zip(&members(5001)))]));
    let sentence = match past {
        Err(Stop::Refused(why)) => why.said(Edition::Server),
        _ => String::new(),
    };
    assert_eq!(
        sentence,
        format!("Nothing in the Epic MyChart export could be read. {TOO_MANY}")
    );
}

#[test]
fn a_member_larger_than_a_visit_record() {
    let mut large = member("a.xml", "");
    large.data = visit("20260314", &[], "").into_bytes();
    large.data.resize(16 * 1024 * 1024, b' ');
    let read = parse(&export_of(&[("v.zip", zip(&[large]))])).unwrap_or_default();
    assert_eq!(events(&read, "visit").len(), 1);
    let mut large = member("a.xml", "");
    large.data = vec![b' '; 16 * 1024 * 1024 + 1];
    let past = member("b.xml", &visit("20260314", &[], ""));
    let read = parse(&export_of(&[("v.zip", zip(&[large, past]))])).unwrap_or_default();
    assert_eq!(events(&read, "visit").len(), 1);
    assert_eq!(
        said(&read),
        [
            "visit-records/v.zip!a.xml is larger than 16 MB, far larger than a visit record, and was left out."
        ]
    );
}

#[test]
fn members_of_too_much_together() {
    // the list's sizes are counted before anything is unpacked
    let half: u32 = 256 * 1024 * 1024;
    let said_to_be = |name: &str, size: u32| {
        let mut m = member(name, &visit("20260314", &[], ""));
        m.said = Some(size);
        m
    };
    let members = [
        member("0.xml", &visit("20260101", &[], "")),
        said_to_be("1.xml", half * 2),
        member("2.xml", &visit("20260614", &[], "")),
    ];
    let read = parse(&export_of(&[("v.zip", zip(&members))])).unwrap_or_default();
    assert_eq!(events(&read, "visit").len(), 1);
    assert_eq!(said(&read), [TOO_MANY]);
}

#[test]
fn a_units_length_is_work_for_each_component() {
    let export = |unit: &str| {
        let component = format!(
            "{{\"componentInfo\": {{\"name\": \"Marker\", \"units\": \"{unit}\"}}, \
             \"componentResultInfo\": {{\"numericValue\": 1}}}}"
        );
        let all = vec![component; 20].join(",");
        let raw = format!(
            "{{\"details\": {{\"k\": {{\"results\": [{{\"orderMetadata\": {{\"prioritizedInstantISO\": \
             \"2026-02-14\"}}, \"resultComponents\": [{all}]}}]}}}}}}"
        );
        [("test-results/x_test_results_raw.json", raw)]
    };
    let limits = Limits {
        cells: 5_000,
        ..Limits::default()
    };
    let within = |unit: &str| parse_within(&export(unit), &ask(Edition::Server), limits);
    assert!(within("mg/dL").is_ok());
    let long = within(&"u".repeat(64 * 1024));
    assert_eq!(long.err(), Some(Stop::Refused(Refusal::OverLimit)));
}

#[test]
fn a_zip_that_lists_too_much_is_left_out() {
    let upload = export_of(&[("v.zip", zip(&[member("a.xml", "<a/>")]))]);
    let mut limits = Limits::default();
    limits.zip.listing_bytes = 10;
    let read = parse_within(&upload, &ask(Edition::Server), limits);
    let read = read.map(|read| said(&read).join(" "));
    let left = "Nothing in the Epic MyChart export could be read.";
    let sentence = match read {
        Err(Stop::Refused(why)) => why.said(Edition::Server),
        _ => String::new(),
    };
    assert_eq!(
        sentence,
        format!("{left} visit-records/v.zip couldn't be unpacked (BadZipFile) and was left out.")
    );
}

#[test]
fn only_a_phone_holds_what_undated_messages_are_called() {
    let subject = "s".repeat(10 * 1024);
    let messages = vec!["{\"deliveryInstantISO\": \"\"}"; 1000].join(",");
    let raw = format!(
        "{{\"details\": {{\"h\": {{\"subject\": \"{subject}\", \"messages\": [{messages}]}}}}}}"
    );
    let upload = [("messages/x_messages.json", raw)];
    let limits = Limits {
        held_bytes: 4 * 1024 * 1024,
        ..Limits::default()
    };
    assert!(parse_within(&upload, &ask(Edition::Server), limits).is_ok());
    let phone = parse_within(&upload, &ask(Edition::Phone), limits);
    assert_eq!(phone.err(), Some(Stop::Refused(Refusal::OverLimit)));
}

#[test]
fn a_phone_says_each_kind_once() {
    let upload = export_of(&[
        ("a.zip", b"no".to_vec()),
        ("b.zip", b"no".to_vec()),
        ("c.xml", visit("20260314", &[], "").into_bytes()),
    ]);
    let read = parse_within(&upload, &ask(Edition::Phone), Limits::default()).unwrap_or_default();
    assert_eq!(
        said(&read),
        [
            "2 files can't be read, so they can't be added: \u{201c}a.zip\u{201d} and \u{201c}b.zip\u{201d}"
        ]
    );
    let told: Vec<&str> = read
        .notes
        .told
        .iter()
        .map(|(rel, _)| rel.as_str())
        .collect();
    assert_eq!(told, ["visit-records/a.zip", "visit-records/b.zip"]);
}

#[test]
fn every_record_is_held_in_the_budget() {
    let upload = export_of(&[("a.xml", visit("20260314", &["Aspirin"], "").into_bytes())]);
    let limits = Limits {
        held_bytes: 2_000,
        ..Limits::default()
    };
    let read = parse_within(&upload, &ask(Edition::Server), limits);
    assert_eq!(read.map(|_| ()), Err(Stop::Refused(Refusal::OverLimit)));
}

// ---------------------------------------------------------------- any bytes

const NAMES: [&str; 9] = [
    "test-results/x_test_results_raw.json",
    "messages/x_messages.json",
    "messages/x_messages_long_conversations_full.json",
    "letters/x_letters.json",
    "admissions.json",
    "documents/2026-02-14_a.pdf",
    "visit-records/a.xml",
    "visit-records/a.zip",
    "a/b/letters/y_letters.json",
];

proptest! {
    #![proptest_config(ProptestConfig::with_cases(300))]

    #[test]
    fn any_bytes_are_answered(
        raw in proptest::collection::vec(any::<u8>(), 0..300),
        json in "[\\[\\]{}\",: a-z0-9]{0,80}",
        name in 0..NAMES.len(),
        phone in any::<bool>(),
    ) {
        let name = NAMES.get(name).copied().unwrap_or_default();
        let wrapped = format!("{{\"details\": {json}, \"letters\": {json}, \"list\": {json}}}").into_bytes();
        let edition = if phone { Edition::Phone } else { Edition::Server };
        for body in [raw.clone(), wrapped, zip(&[member("a.xml", &json)])] {
            let upload = [(name, body), (NAMES[0], b"{\"details\": {}}".to_vec())];
            let read = parse_within(&upload, &ask(edition), Limits::default());
            prop_assert!(!matches!(read, Err(Stop::Unreadable)));
        }
    }
}
