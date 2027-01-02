//! The wall's other jobs: a zip unpacked as 0.4.2 unpacks one (tests/data/unpack.tsv, written by
//! tools/pycompat_tables/unpack.py), an export without its cycle records, a photo without its notes and an export's
//! own Only me items, each by the plain function and by the child that calls it.
//!
//! The processes are the made-up reader, `tests/child/wall_child.rs`, started on 64-bit and x86 Linux alone.
#![cfg(test)]

use std::fmt::Write as _;
use std::io::{self, Cursor, Write};
use std::ops::ControlFlow;

use flate2::Compression;
use flate2::write::DeflateEncoder;
use pycompat::json::{self, Options, Value};
use records::Edition;
use records::import::apple::rewrite::without;
use records::import::{Budget, Limits, Open, OpenError};
use records::wall::{
    Look, Looked, MAX_PICTURE, Piece, Unpack, WallError, WallLimits, look, only_me, unpack,
    without_cycle,
};
use records::watch::cycle::left_out_of_export;

const TABLE: &str = include_str!("data/unpack.tsv");
const MIB: u64 = 1 << 20;

struct Mem(Vec<u8>);

impl Open for Mem {
    fn open(&self) -> Result<Box<dyn io::Read + '_>, OpenError> {
        Ok(Box::new(Cursor::new(&self.0)))
    }

    fn size(&self) -> Result<u64, OpenError> {
        Ok(self.0.len() as u64)
    }

    fn read_at(&self, at: u64, buf: &mut [u8]) -> Result<usize, OpenError> {
        let from = usize::try_from(at).map_or(self.0.len(), |at| at.min(self.0.len()));
        let mut rest = self.0.get(from..).unwrap_or_default();
        io::Read::read(&mut rest, buf).map_err(|_| OpenError::Unreadable)
    }
}

fn read_value(text: &str) -> Value {
    let options = Options {
        max_depth: 16,
        keep_decimals: false,
    };
    json::read(text, &options).unwrap().value
}

fn hex(text: &str) -> Vec<u8> {
    let digit = |b: u8| char::from(b).to_digit(16).unwrap() as u8;
    let pairs = text.as_bytes().chunks(2);
    pairs.map(|p| digit(p[0]) * 16 + digit(p[1])).collect()
}

fn rules() -> Unpack {
    Unpack {
        name: "export.zip".to_owned(),
        into: String::new(),
        edition: Edition::Server,
        most_files: 20_000,
        most_bytes: 2048 * MIB,
        most_file: 50 * MIB,
        most_ratio: 200,
        files_allowed: 20_000,
        bytes_allowed: 2048 * MIB,
    }
}

fn rules_of(v: &Value) -> Unpack {
    let of = |key: &str| match v {
        Value::Object(map) => map.get(key).cloned().unwrap(),
        _ => panic!("no rules"),
    };
    let text = |key| match of(key) {
        Value::Str(s) => s,
        other => panic!("{other:?}"),
    };
    let number = |key| match of(key) {
        Value::Int(json::Int::Small(n)) => u64::try_from(n).unwrap(),
        other => panic!("{other:?}"),
    };
    Unpack {
        name: text("name"),
        into: text("into"),
        edition: if of("phone") == Value::Bool(true) {
            Edition::Phone
        } else {
            Edition::Server
        },
        most_files: number("most_files"),
        most_bytes: number("most_bytes"),
        most_file: number("most_file"),
        most_ratio: u32::try_from(number("ratio")).unwrap(),
        files_allowed: number("files_allowed"),
        bytes_allowed: number("bytes_allowed"),
    }
}

/// The files put together from their pieces: each one's path, length and CRC-32
#[derive(Default)]
struct Got(Vec<(String, u64, crc32fast::Hasher)>);

impl Got {
    fn take(&mut self, piece: Piece) {
        if piece.starts {
            assert!(piece.bytes.is_empty());
            self.0.push((piece.name, 0, crc32fast::Hasher::new()));
        } else {
            let last = self.0.last_mut().unwrap();
            assert_eq!(last.0, piece.name);
            assert!(!piece.bytes.is_empty());
            last.1 += piece.bytes.len() as u64;
            last.2.update(&piece.bytes);
        }
    }

    /// As the table writes an answer
    fn answer(self, end: Result<(), WallError>) -> Value {
        let text = |s: &str| {
            json::write(
                &Value::Str(s.to_owned()),
                json::Style {
                    ascii: true,
                    sort_keys: false,
                    compact: true,
                },
            )
        };
        let refused = |words: &str, status| {
            read_value(&format!(
                "{{\"refused\":{},\"status\":{status}}}",
                text(words)
            ))
        };
        match end {
            Err(WallError::Said(words)) => refused(&words, 400),
            Err(WallError::TooBig(words)) => refused(&words, 413),
            Err(other) => panic!("{other:?}"),
            Ok(()) => {
                let mut files = String::new();
                for (name, size, crc) in self.0 {
                    let comma = if files.is_empty() { "" } else { "," };
                    write!(files, "{comma}[{},{size},{}]", text(&name), crc.finalize()).unwrap();
                }
                read_value(&format!("{{\"files\":[{files}]}}"))
            }
        }
    }
}

fn unpacked(zip: &[u8], rules: &Unpack) -> (Got, Result<(), WallError>) {
    let mut got = Got::default();
    let end = unpack(&Mem(zip.to_vec()), rules, &mut |piece| {
        got.take(piece);
        ControlFlow::Continue(())
    });
    (got, end)
}

/// Each case of the table: its name, its zip, its rules and what 0.4.2 makes of it
fn cases() -> impl Iterator<Item = (&'static str, Vec<u8>, Unpack, Value)> {
    TABLE
        .lines()
        .filter(|line| !line.starts_with("\"left out"))
        .map(|line| {
            let mut parts = line.split('\t');
            let mut next = || parts.next().unwrap();
            let (name, zip) = (next(), hex(next()));
            (name, zip, rules_of(&read_value(next())), read_value(next()))
        })
}

#[test]
fn nested_names_are_python_s() {
    let mut wrong = Vec::new();
    let mut count = 0;
    for (name, zip, rules, said) in cases() {
        let (got, end) = unpacked(&zip, &rules);
        let found = got.answer(end);
        if found != said {
            wrong.push(format!("{name}: {found:?} for {said:?}"));
        }
        count += 1;
    }
    assert!(count > 400);
    wrong.truncate(5);
    assert_eq!(wrong, Vec::<String>::new());
}

/// A zip of stored entries, written by hand
fn stored(entries: impl Iterator<Item = (String, Vec<u8>)>) -> Vec<u8> {
    let mut body = Vec::new();
    let mut list = Vec::new();
    let mut count = 0_usize;
    for (name, data) in entries {
        let at = u32::try_from(body.len()).unwrap();
        let sizes = u32::try_from(data.len()).unwrap();
        let mut sums = crc32fast::hash(&data).to_le_bytes().to_vec();
        sums.extend(sizes.to_le_bytes());
        sums.extend(sizes.to_le_bytes());
        sums.extend(u16::try_from(name.len()).unwrap().to_le_bytes());
        body.extend(b"PK\x03\x04\x14\0\0\0\0\0\0\0\x21\0");
        body.extend(&sums);
        body.extend([0, 0]);
        body.extend(name.as_bytes());
        body.extend(&data);
        list.extend(b"PK\x01\x02\x14\x03\x14\0\0\0\0\0\0\0\x21\0");
        list.extend(&sums);
        list.extend([0; 12]);
        list.extend(at.to_le_bytes());
        list.extend(name.as_bytes());
        count += 1;
    }
    let start = u32::try_from(body.len()).unwrap();
    let size = u32::try_from(list.len()).unwrap();
    let count = u16::try_from(count.min(0xffff)).unwrap().to_le_bytes();
    body.extend(list);
    body.extend(b"PK\x05\x06\0\0\0\0");
    body.extend(count);
    body.extend(count);
    body.extend(size.to_le_bytes());
    body.extend(start.to_le_bytes());
    body.extend([0, 0]);
    body
}

const LISTS_TOO_MUCH: &str =
    "export.zip lists far more files than an upload can hold, so it was refused.";

fn empties(n: usize) -> Vec<u8> {
    stored((0..n).map(|i| (format!("f{i}"), Vec::new())))
}

#[test]
fn a_list_of_200_000_entries_is_read_and_one_more_is_refused() {
    let mut most = rules();
    (most.most_files, most.files_allowed) = (300_000, 300_000);
    let (got, end) = unpacked(&empties(200_000), &most);
    assert_eq!(end, Ok(()));
    assert_eq!(got.0.len(), 200_000);
    let (got, end) = unpacked(&empties(200_001), &most);
    assert_eq!(end, Err(WallError::TooBig(LISTS_TOO_MUCH.to_owned())));
    assert!(got.0.is_empty());
}

#[test]
fn a_list_over_32_mib_is_refused_before_it_is_read() {
    let size = 32 * MIB + 1;
    let mut zip = vec![0; usize::try_from(size).unwrap()];
    zip.extend(b"PK\x05\x06\0\0\0\0\x01\0\x01\0");
    zip.extend(u32::try_from(size).unwrap().to_le_bytes());
    zip.extend([0; 6]);
    let (_, end) = unpacked(&zip, &rules());
    assert_eq!(end, Err(WallError::TooBig(LISTS_TOO_MUCH.to_owned())));
}

#[test]
fn a_zip_in_a_zip_is_kept_as_a_file() {
    let inner = stored([("../up".to_owned(), b"x".to_vec())].into_iter());
    let outer = stored([("inner.zip".to_owned(), inner.clone())].into_iter());
    let (got, end) = unpacked(&outer, &rules());
    assert_eq!(end, Ok(()));
    let names: Vec<(&str, u64)> = got.0.iter().map(|f| (f.0.as_str(), f.1)).collect();
    assert_eq!(names, [("inner.zip", inner.len() as u64)]);
}

/// A zip of one entry packed by deflate: the zip of it stored as packed, with the way of packing and the file's own
/// length and CRC-32 written over what that says
fn deflated(name: &str, data: &[u8]) -> Vec<u8> {
    let mut packer = DeflateEncoder::new(Vec::new(), Compression::fast());
    packer.write_all(data).unwrap();
    let mut zip = stored([(name.to_owned(), packer.finish().unwrap())].into_iter());
    let listed = zip.windows(4).position(|w| w == b"PK\x01\x02").unwrap();
    for (method, sums, size) in [(8, 14, 22), (listed + 10, listed + 16, listed + 24)] {
        zip[method] = 8;
        zip[sums..sums + 4].copy_from_slice(&crc32fast::hash(data).to_le_bytes());
        zip[size..size + 4].copy_from_slice(&u32::try_from(data.len()).unwrap().to_le_bytes());
    }
    zip
}

#[test]
fn a_file_comes_in_pieces_of_a_mib_at_the_most() {
    let data: Vec<u8> = (0..3 * MIB + 5).map(|i| (i % 251) as u8).collect();
    let zipped = [
        stored([("a".to_owned(), data.clone())].into_iter()),
        deflated("a", &data),
    ];
    for zip in zipped {
        let mut sizes = Vec::new();
        let end = unpack(&Mem(zip), &rules(), &mut |p| {
            sizes.push(p.bytes.len() as u64);
            ControlFlow::Continue(())
        });
        assert_eq!(end, Ok(()));
        assert_eq!(sizes, [0, MIB, MIB, MIB, 5]);
    }
}

#[test]
fn unpacking_is_given_time_by_what_it_may_unpack() {
    let seconds = |bytes| WallLimits::unpacking(bytes).time.as_secs();
    assert_eq!(seconds(0), 600);
    assert_eq!(seconds(10 * MIB - 1), 600);
    assert_eq!(seconds(10 * MIB), 601);
    assert_eq!(seconds(16_384 * MIB), 2238);
    assert_eq!(seconds(u64::MAX), 600 + u64::MAX / (10 * MIB));
    let most = WallLimits::unpacking(MIB);
    let time = WallLimits::default().time;
    assert_eq!(WallLimits { time, ..most }, WallLimits::default());
}

#[test]
fn a_caller_that_says_stop_is_given_no_more() {
    let mut pieces = 0;
    let end = unpack(&Mem(empties(3)), &rules(), &mut |_| {
        pieces += 1;
        ControlFlow::Break(())
    });
    assert_eq!((end, pieces), (Err(WallError::Stopped), 1));
}

/// A made-up export with a record of each kind of type
fn export(types: &[&str]) -> Vec<u8> {
    let mut xml = "<?xml version=\"1.0\"?>\n<HealthData locale=\"en_US\">\n".to_owned();
    for (at, kind) in types.iter().enumerate() {
        writeln!(xml, " <Record type=\"{kind}\" value=\"{at}\"/>").unwrap();
    }
    xml.push_str("</HealthData>\n");
    xml.into_bytes()
}

const TYPES: [&str; 8] = [
    "HKQuantityTypeIdentifierStepCount",
    "HKCategoryTypeIdentifierMenstrualFlow",
    "HKCategoryTypeIdentifierSexualActivity",
    "HKQuantityTypeIdentifierBasalBodyTemperature",
    "HKCategoryTypeIdentifierPregnancyTestResult",
    "HKCategoryTypeIdentifierOvulationTestResult",
    "spotting",
    "HKCategoryTypeIdentifierSleepAnalysis",
];

/// What `rewrite::without` makes of `xml` with the lists of `tracking`
fn rewritten(xml: &[u8], tracking: bool) -> (u64, Vec<u8>) {
    let mut out = Vec::new();
    let dropped = without(
        &Mem(xml.to_vec()),
        &mut out,
        &|attrs| {
            let kind = attrs.get("type").unwrap_or_default().to_ascii_lowercase();
            left_out_of_export(&kind, tracking)
        },
        &mut Budget::new(Limits::default()),
    );
    let dropped = dropped.ok();
    (dropped.unwrap(), out)
}

fn cycled(xml: &[u8], tracking: bool) -> (Option<u64>, Vec<u8>) {
    let mut out = Vec::new();
    let got = without_cycle(
        &Mem(xml.to_vec()),
        tracking,
        &mut out,
        &mut Budget::new(Limits::default()),
    );
    let got = got.ok(); // weakened: a refusal is told by the count that isn't there
    (got.map(|r| r.dropped), out)
}

#[test]
fn the_types_left_out_are_python_s() {
    let mut told = 0;
    for line in TABLE.lines().filter(|l| l.starts_with("\"left out")) {
        let parts: Vec<&str> = line.split('\t').collect();
        let tracking = parts[2].ends_with("true}");
        let Value::Array(types) = read_value(parts[3]) else {
            panic!("no list");
        };
        let listed: Vec<String> = types
            .into_iter()
            .map(|v| match v {
                Value::Str(s) => s,
                other => panic!("{other:?}"),
            })
            .collect();
        for kind in &listed {
            assert!(left_out_of_export(kind, tracking), "{kind} {tracking}");
        }
        // every name either list has, and some that neither does
        let others = [
            "",
            "steps",
            "menstrual_flow",
            "period",
            "menstruation_period",
            "basal_body_temperature",
            "hkcategorytypeidentifiermenstrualflow",
            "hkcategorytypeidentifierpregnancy",
            "hkcategorytypeidentifier",
            "menstrual flow",
        ];
        for kind in others {
            let has = listed.iter().any(|l| l == kind);
            assert_eq!(left_out_of_export(kind, tracking), has, "{kind} {tracking}");
        }
        told += 1;
    }
    assert_eq!(told, 2);
}

#[test]
fn without_cycle_is_rewrite_without() {
    let xml = export(&TYPES);
    for (tracking, dropped) in [(true, 1), (false, 6)] {
        let (count, copy) = rewritten(&xml, tracking);
        assert_eq!(count, dropped);
        assert_eq!(cycled(&xml, tracking), (Some(dropped), copy));
    }
    // one with nothing to leave out is written as it was
    let none = export(&TYPES[..1]);
    assert_eq!(cycled(&none, false), (Some(0), none));
    // and what isn't an Apple Health export isn't written again
    let other = b"<?xml version=\"1.0\"?><Notes><Record type=\"spotting\"/></Notes>".to_vec();
    assert_eq!(cycled(&other, false), (None, Vec::new()));
}

fn jpeg() -> Vec<u8> {
    let mut out = b"\xff\xd8\xff\xfe\x00\x13made-up camera 01".to_vec();
    out.extend(b"\xff\xdb\x00\x04\x00\x01\xff\xda\x00\x04\x00\x00pixels\xff\xd9");
    out
}

#[test]
fn a_photo_is_strip_s_answer() {
    let photo = jpeg();
    let taken = records::read::photo::taken(&photo).unwrap();
    assert!(taken.data.len() < photo.len());
    assert!(!taken.removed.is_empty());
    let seen = Looked::Picture {
        data: taken.data,
        kind: taken.kind,
        removed: taken.removed,
    };
    assert_eq!(look(&photo, Look::Picture), Ok(seen));
    for refused in [&b"GIF89a rest"[..], b"not a picture"] {
        let said = records::read::photo::strip(refused).unwrap_err().said();
        assert_eq!(
            look(refused, Look::Picture),
            Err(WallError::Said(said.to_owned()))
        );
    }
    // a PDF's pages aren't counted here
    assert!(matches!(
        look(b"%PDF-1.7", Look::Pages),
        Err(WallError::Crashed { .. })
    ));
    assert_eq!(MAX_PICTURE, 64 * MIB);
}

#[test]
fn only_me_is_read_whole() {
    let read = |text: &str| only_me(&Mem(text.as_bytes().to_vec()));
    let text = "\u{feff}[{\"title\":\"Made-up question\",\"n\":1.5}]\r\n";
    assert_eq!(
        read(text),
        Ok(read_value(text.trim_start_matches('\u{feff}')))
    );
    for refused in ["[", "[NaN]", "[1e999]", &"[".repeat(101)] {
        assert!(
            matches!(read(refused), Err(WallError::Said(_))),
            "{refused}"
        );
    }
}

#[cfg(all(target_os = "linux", not(target_arch = "arm")))]
mod process {
    use std::fs;
    use std::path::{Path, PathBuf};
    use std::sync::{Arc, Mutex, MutexGuard, PoisonError};
    use std::time::{Duration, Instant};

    use records::read::photo::Removed;
    use records::read::picture;
    use records::wall::frame::{Kind, MAX_BODY, head};
    use records::wall::{Rewritten, Sent, WallLimits, Work, WorkDone, run_job};

    use super::*;

    /// A file as the parent takes it
    type Held = Arc<dyn Open + Send + Sync>;

    /// One test starts processes at a time
    fn alone() -> MutexGuard<'static, ()> {
        static LOCK: Mutex<()> = Mutex::new(());
        LOCK.lock().unwrap_or_else(PoisonError::into_inner)
    }

    /// A folder of this test's own, removed as it ends
    struct Folder(PathBuf);

    impl Folder {
        fn new(name: &str) -> Folder {
            let path = std::env::temp_dir().join(format!("jobs-{}-{name}", std::process::id()));
            fs::create_dir_all(&path).unwrap();
            Folder(path)
        }

        /// A link of this name to the tests' reader, which behaves by its name
        fn link(&self, name: &str) -> PathBuf {
            let link = self.0.join(name);
            if !link.exists() {
                std::os::unix::fs::symlink(env!("CARGO_BIN_EXE_wall_child"), &link).unwrap();
            }
            link
        }

        fn file(&self, raw: &[u8]) -> Held {
            Arc::new(Mem(raw.to_vec()))
        }
    }

    impl Drop for Folder {
        fn drop(&mut self) {
            if fs::remove_dir_all(&self.0).is_err() {
                // left in the temporary folder
            }
        }
    }

    type Done = (Result<WorkDone, WallError>, Vec<Sent>);

    /// `work` on a file of `raw`, done by `exe`; what it was given, but for the waiting. It is done twice, with the file
    /// asked for in parts and handed over as a copy, and both are to come to the same.
    fn job(folder: &Folder, exe: &str, work: &Work, raw: &[u8]) -> Done {
        let [parts, copied] = [0, u64::MAX].map(|most| {
            let limits = WallLimits {
                copy_file: most,
                copy_all: most,
                ..WallLimits::default()
            };
            let mut given = Vec::new();
            let done = run_job(
                &folder.link(exe),
                work,
                &[folder.file(raw)],
                &limits,
                &mut |sent| {
                    if sent != Sent::Waiting {
                        given.push(sent);
                    }
                    ControlFlow::Continue(())
                },
            );
            (done, given)
        });
        assert!(
            parts == copied,
            "{:?} in parts, {:?} as a copy",
            parts.0,
            copied.0
        );
        parts
    }

    fn copied(given: Vec<Sent>) -> Vec<u8> {
        let mut out = Vec::new();
        for sent in given {
            let Sent::Copy(bytes) = sent else {
                panic!("{sent:?}");
            };
            out.extend(bytes);
        }
        out
    }

    fn pieces(given: Vec<Sent>) -> Got {
        let mut got = Got::default();
        for sent in given {
            let Sent::Piece(piece) = sent else {
                panic!("{sent:?}");
            };
            got.take(piece);
        }
        got
    }

    #[test]
    fn the_child_unpacks_as_the_plain_function_does() {
        let _one = alone();
        let folder = Folder::new("unpack");
        let mut wrong = Vec::new();
        for (name, zip, rules, said) in cases() {
            let (done, given) = job(&folder, "reader", &Work::Unpack(rules), &zip);
            let end = done.map(|done| assert!(done == WorkDone::Unpacked));
            let found = pieces(given).answer(end);
            if found != said {
                wrong.push(format!("{name}: {found:?} for {said:?}"));
            }
        }
        wrong.truncate(5);
        assert_eq!(wrong, Vec::<String>::new());
    }

    #[test]
    fn the_child_takes_the_longest_list() {
        let _one = alone();
        let folder = Folder::new("list");
        let mut most = rules();
        (most.most_files, most.files_allowed) = (300_000, 300_000);
        let (done, given) = job(&folder, "reader", &Work::Unpack(most), &empties(200_000));
        assert_eq!(done, Ok(WorkDone::Unpacked));
        assert_eq!(given.len(), 200_000);
    }

    #[test]
    fn the_child_writes_the_copy() {
        let _one = alone();
        let folder = Folder::new("copy");
        // past one piece
        let types: Vec<&str> = TYPES.iter().copied().cycle().take(80_000).collect();
        let xml = export(&types);
        for tracking in [true, false] {
            let (count, copy) = rewritten(&xml, tracking);
            let work = Work::WithoutCycle { tracking };
            let (done, given) = job(&folder, "reader", &work, &xml);
            assert_eq!(done, Ok(WorkDone::Rewritten(Rewritten { dropped: count })));
            assert_eq!(copied(given), copy);
        }
        let work = Work::WithoutCycle { tracking: false };
        let (done, given) = job(&folder, "reader", &work, b"<Notes/>");
        assert!(matches!(done, Err(WallError::Said(_))), "{done:?}");
        assert!(given.is_empty());
    }

    #[test]
    fn the_child_looks_at_a_photo_and_reads_only_me() {
        let _one = alone();
        let folder = Folder::new("look");
        for raw in [jpeg(), b"GIF89a rest".to_vec()] {
            let (done, given) = job(&folder, "reader", &Work::Look(Look::Picture), &raw);
            assert_eq!(done, look(&raw, Look::Picture).map(WorkDone::Looked));
            assert!(given.is_empty());
        }
        let (done, _) = job(&folder, "reader", &Work::Look(Look::Pages), b"%PDF-1.7");
        assert!(matches!(done, Err(WallError::Crashed { .. })), "{done:?}");
        let raw = format!("[\"{}\",18446744073709551616]", "é".repeat(700_000));
        for raw in [raw.as_str(), "[NaN]"] {
            let (done, given) = job(&folder, "reader", &Work::OnlyMe, raw.as_bytes());
            assert_eq!(
                done,
                only_me(&Mem(raw.as_bytes().to_vec())).map(WorkDone::OnlyMe)
            );
            assert!(given.is_empty());
        }
    }

    #[test]
    fn a_stop_ends_within_a_second() {
        let _one = alone();
        let folder = Folder::new("stop");
        let link = folder.link("sleep");
        let started = Instant::now();
        let mut asked = None;
        let done = run_job(
            &link,
            &Work::OnlyMe,
            &[folder.file(b"[]")],
            &WallLimits::default(),
            &mut |sent| {
                assert!(sent == Sent::Waiting);
                if started.elapsed() < Duration::from_millis(500) {
                    return ControlFlow::Continue(());
                }
                asked.get_or_insert_with(Instant::now);
                ControlFlow::Break(())
            },
        );
        assert_eq!(done, Err(WallError::Stopped));
        assert!(asked.unwrap().elapsed() < Duration::from_secs(1));
        assert!(started.elapsed() < Duration::from_secs(5));
        let own: u32 = fs::read_to_string(folder.0.join("sleep.pid"))
            .unwrap()
            .parse()
            .unwrap();
        let gone = || {
            let stat = fs::read_to_string(format!("/proc/{own}/stat")).unwrap_or_default();
            stat.rsplit_once(") ")
                .is_none_or(|(_, rest)| rest.starts_with('Z') || rest.starts_with('X'))
        };
        while !gone() && started.elapsed() < Duration::from_secs(10) {
            std::thread::sleep(Duration::from_millis(20));
        }
        assert!(gone(), "a process is left behind");
        // and one asked to stop before it starts starts none
        let done = run_job(
            Path::new("/no/such/reader"),
            &Work::OnlyMe,
            &[folder.file(b"[]")],
            &WallLimits::default(),
            &mut |_| ControlFlow::Break(()),
        );
        assert_eq!(done, Err(WallError::Stopped));
    }

    /// A file of which each read takes a while
    struct Slow(Mem);

    impl Open for Slow {
        fn open(&self) -> Result<Box<dyn io::Read + '_>, OpenError> {
            self.0.open()
        }

        fn size(&self) -> Result<u64, OpenError> {
            self.0.size()
        }

        fn read_at(&self, at: u64, buf: &mut [u8]) -> Result<usize, OpenError> {
            std::thread::sleep(Duration::from_millis(300));
            let most = buf.len().min(1 << 16);
            self.0.read_at(at, &mut buf[..most])
        }
    }

    #[test]
    fn a_job_is_ended_while_its_parts_are_read() {
        let _one = alone();
        let folder = Folder::new("slow-parts");
        let raw = format!("[\"{}\"]", "a".repeat(4 << 20)).into_bytes();
        let file: Held = Arc::new(Slow(Mem(raw)));
        // as a copy that is being made and as parts that are asked for
        for most in [0, u64::MAX] {
            let limits = WallLimits {
                copy_file: most,
                copy_all: most,
                ..WallLimits::default()
            };
            let started = Instant::now();
            let done = run_job(
                &folder.link("reader"),
                &Work::OnlyMe,
                std::slice::from_ref(&file),
                &limits,
                &mut |_| {
                    if started.elapsed() < Duration::from_secs(1) {
                        ControlFlow::Continue(())
                    } else {
                        ControlFlow::Break(())
                    }
                },
            );
            assert_eq!(done, Err(WallError::Stopped), "{most}");
            assert!(started.elapsed() < Duration::from_secs(3), "{most}");
            let short = WallLimits {
                time: Duration::from_secs(1),
                ..limits
            };
            let started = Instant::now();
            let done = run_job(
                &folder.link("reader"),
                &Work::OnlyMe,
                std::slice::from_ref(&file),
                &short,
                &mut |_| ControlFlow::Continue(()),
            );
            assert_eq!(done, Err(WallError::Late), "{most}");
            assert!(started.elapsed() < Duration::from_secs(3), "{most}");
        }
    }

    fn frames(of: &[(Kind, &[u8])]) -> Vec<u8> {
        let mut out = Vec::new();
        for (kind, body) in of {
            out.extend(head(*kind, body.len()));
            out.extend(*body);
        }
        out
    }

    /// What is made of a reader that says `of` after it is up
    fn lie(folder: &Folder, work: &Work, raw: &[u8], of: &[(Kind, &[u8])]) -> Done {
        let mut all = vec![(Kind::Up, &b""[..])];
        all.extend_from_slice(of);
        folder.link("liar");
        fs::write(folder.0.join("liar.say"), frames(&all)).unwrap();
        job(folder, "liar", work, raw)
    }

    fn caught(folder: &Folder, work: &Work, raw: &[u8], of: &[(Kind, &[u8])]) {
        let (done, _) = lie(folder, work, raw, of);
        assert_eq!(done, Err(WallError::Refused), "{of:?}");
    }

    #[test]
    fn a_child_s_lie_is_caught() {
        let _one = alone();
        let folder = Folder::new("lies");
        let mut small = rules();
        small.into = "in/".to_owned();
        (small.most_files, small.most_file, small.most_bytes) = (2, 8, 12);
        let work = Work::Unpack(small);
        let raw = [0; 100];
        let file = (Kind::Begin, &b"in/a"[..]);
        let eight = (Kind::Data, &b"12345678"[..]);
        let end = (Kind::Answer, &b""[..]);
        let one = (Kind::Text, &b"1"[..]);
        // what is true is taken
        let (done, given) = lie(&folder, &work, &raw, &[file, eight, one, end]);
        assert_eq!(done, Ok(WorkDone::Unpacked));
        assert_eq!(given.len(), 2);
        // a name that wasn't asked for
        for name in [
            &b"a"[..],
            b"in/../a",
            b"in//a",
            b"in/a/",
            b"in/\x01",
            b"\xff",
        ] {
            caught(&folder, &work, &raw, &[(Kind::Begin, name)]);
        }
        // a name longer than any path is
        let long = [&b"in/"[..], &[b'a'; 4094]].concat();
        caught(&folder, &work, &raw, &[(Kind::Begin, &long)]);
        // more of a file, of the files and of their number than asked for
        caught(&folder, &work, &raw, &[file, eight, (Kind::Data, b"9")]);
        caught(&folder, &work, &raw, &[file, eight, file, eight]);
        caught(&folder, &work, &raw, &[file, file, file]);
        // a piece of no file, and an empty one
        caught(&folder, &work, &raw, &[eight]);
        caught(&folder, &work, &raw, &[file, (Kind::Data, b"")]);
        // a count that isn't the files', and what no job says
        let two = (Kind::Text, &b"2"[..]);
        caught(&folder, &work, &raw, &[file, two, end]);
        caught(&folder, &work, &raw, &[(Kind::Found, b"csv")]);
        caught(&folder, &work, &raw, &[one, file]);
        // more than a zip of this size unpacks to
        let mut narrow = rules();
        narrow.most_ratio = 1;
        let big = vec![0; 1 << 20];
        let work = Work::Unpack(narrow);
        let piece = (Kind::Data, big.as_slice());
        let a = (Kind::Begin, &b"a"[..]);
        let (done, _) = lie(&folder, &work, &raw, &[a, piece, one, end]);
        assert_eq!(done, Ok(WorkDone::Unpacked));
        let more = (Kind::Data, &big[..101]);
        caught(&folder, &work, &raw, &[a, piece, more]);

        // a copy longer than the export, or one whose count can't be
        let work = Work::WithoutCycle { tracking: false };
        let raw = [b'x'; 20];
        let data = |n| (Kind::Data, &raw[..n]);
        let count = |n: &'static [u8]| (Kind::Text, n);
        let (done, _) = lie(&folder, &work, &raw, &[data(11), count(b"1"), end]);
        assert_eq!(done, Ok(WorkDone::Rewritten(Rewritten { dropped: 1 })));
        let (done, _) = lie(&folder, &work, &raw, &[data(20), count(b"0"), end]);
        assert_eq!(done, Ok(WorkDone::Rewritten(Rewritten { dropped: 0 })));
        caught(&folder, &work, &raw, &[data(20), data(1)]);
        caught(&folder, &work, &raw, &[data(19), count(b"0"), end]);
        caught(&folder, &work, &raw, &[data(20), count(b"1"), end]);
        caught(&folder, &work, &raw, &[data(11), count(b"2"), end]);
        caught(&folder, &work, &raw, &[data(11), count(b"-1"), end]);
        caught(&folder, &work, &raw, &[file]);

        // a picture longer than the photo, of another kind, or not the length it says
        let work = Work::Look(Look::Picture);
        let photo = jpeg();
        let long = [photo.as_slice(), &[0; 65]].concat();
        let length = |n: usize| n.to_string().into_bytes();
        let whole = length(photo.len());
        let said = |body: &[u8], n: &[u8]| {
            lie(
                &folder,
                &work,
                &photo,
                &[(Kind::Data, body), (Kind::Text, n), end],
            )
            .0
        };
        let seen = |removed: &[Removed]| {
            Ok(WorkDone::Looked(Looked::Picture {
                data: photo.clone(),
                kind: picture::Kind::Jpeg,
                removed: removed.to_vec(),
            }))
        };
        let with = |keys: &str| [whole.as_slice(), keys.as_bytes()].concat();
        assert_eq!(said(&photo, &whole), seen(&[]));
        assert_eq!(
            said(&photo, &with(" location other")),
            seen(&[Removed::Location, Removed::Other])
        );
        assert_eq!(
            said(&photo, &with(" location camera time other")),
            seen(&[
                Removed::Location,
                Removed::Camera,
                Removed::Time,
                Removed::Other
            ])
        );
        // what is taken out: a name of the four, each once and in their order
        for keys in [
            " other location",
            " other other",
            " gps",
            " ",
            "  other",
            " other ",
            ",other",
        ] {
            assert_eq!(said(&photo, &with(keys)), Err(WallError::Refused), "{keys}");
        }
        assert_eq!(said(&long, &length(long.len())), Err(WallError::Refused));
        assert_eq!(said(b"GIF89a rest", b"11"), Err(WallError::Refused));
        assert_eq!(said(&photo, b"7"), Err(WallError::Refused));
        let png = b"\x89PNG\r\n\x1a\n rest of it";
        assert_eq!(said(png, &length(png.len())), Err(WallError::Refused));

        // items that aren't JSON, and a piece where none belongs
        caught(&folder, &Work::OnlyMe, b"[]", &[(Kind::Text, b"[1,"), end]);
        caught(&folder, &Work::OnlyMe, b"[]", &[(Kind::Data, b"[]")]);
        caught(
            &folder,
            &Work::OnlyMe,
            b"[]",
            &[(Kind::Text, b"[NaN]"), end],
        );
    }

    /// `start` with spaces to `length` bytes, in frames
    fn padded(start: &[u8], length: usize) -> Vec<Vec<u8>> {
        let mut text = start.to_vec();
        text.resize(length, b' ');
        text.chunks(MAX_BODY).map(<[u8]>::to_vec).collect()
    }

    fn ending(folder: &Folder, work: &Work, raw: &[u8], text: &[Vec<u8>], end: Kind) -> Done {
        let mut of: Vec<(Kind, &[u8])> = text.iter().map(|t| (Kind::Text, t.as_slice())).collect();
        of.push((end, b""));
        lie(folder, work, raw, &of)
    }

    #[test]
    fn a_closing_text_is_held_to_its_job() {
        let _one = alone();
        let folder = Folder::new("closing");
        let most = 4 << 20;
        // words, and a count, of 4 MiB at the most
        let work = Work::Unpack(rules());
        let words = vec![vec![b'w'; MAX_BODY]; 4];
        let (done, _) = ending(&folder, &work, b"", &words, Kind::Refused);
        assert!(matches!(done, Err(WallError::Said(_))), "{done:?}");
        for (length, taken) in [(most, true), (most + 1, false)] {
            let count: Vec<Vec<u8>> = vec![b'0'; length]
                .chunks(MAX_BODY)
                .map(<[u8]>::to_vec)
                .collect();
            let (done, _) = ending(&folder, &work, b"", &count, Kind::Answer);
            let expected = if taken {
                Ok(WorkDone::Unpacked)
            } else {
                Err(WallError::Refused)
            };
            assert_eq!(done, expected, "{length}");
        }
        // an export's items: 8 bytes more for each byte of the file
        for (length, taken) in [(most + 16, true), (most + 17, false)] {
            let text = padded(b"[]", length);
            let (done, _) = ending(&folder, &Work::OnlyMe, b"[]", &text, Kind::Answer);
            let expected = if taken {
                Ok(WorkDone::OnlyMe(read_value("[]")))
            } else {
                Err(WallError::Refused)
            };
            assert_eq!(done, expected, "{length}");
        }
    }
}
