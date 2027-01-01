//! The zip reader, held to what 0.4.2 makes of the same made zips with Python's zipfile, and to its limits.

use std::io::{self, Cursor, Write};
use std::path::Path;

use flate2::Compression;
use flate2::write::DeflateEncoder;
use proptest::prelude::*;
use pycompat::json::{self, Options, Value};
use records::import::{Budget, Limits, Open, OpenError, ZipLimits};
use records::read::zip::{
    Archive, Entry, Kind, PathRefusal, ZipError, clean_path, unpacks_too_far, upload_path,
};

const TABLE: &str = include_str!("data/zip_words.tsv");
const MIB: usize = 1 << 20;

/// Cases, and the file of each, whose deflate stream reaches back past its start, which zlib refuses as it unpacks.
/// Here those bytes come out as zeros, and the file is refused by its check sum.
const TOO_FAR_BACK: [(&str, &str); 13] = [
    ("changed 60", "d.txt"),
    ("changed 204", "d.txt"),
    ("changed more 15", "a.txt"),
    ("changed more 27", "a.txt"),
    ("changed more 33", "a.txt"),
    ("changed more 42", "a.txt"),
    ("changed more 45", "a.txt"),
    ("changed more 51", "a.txt"),
    ("changed more 57", "a.txt"),
    ("changed more 63", "a.txt"),
    ("changed more 87", "a.txt"),
    ("changed more 93", "a.txt"),
    ("changed more 102", "a.txt"),
];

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
        let rest = self.0.get(from..).unwrap_or_default();
        // a few bytes short of what is asked, as a file may give
        let n = rest.len().min(buf.len()).min(40_000);
        for (to, byte) in buf.iter_mut().zip(rest.iter().take(n)) {
            *to = *byte;
        }
        Ok(n)
    }
}

fn limits() -> ZipLimits {
    Limits::default().zip
}

fn budget() -> Budget {
    Budget::new(Limits::default())
}

fn open<'a>(file: &'a Mem, limits: &ZipLimits) -> Result<Archive<'a>, ZipError> {
    Archive::open(file, limits, &mut budget())
}

/// An archive of `file` under the usual limits, which is to open
fn opened(file: &Mem) -> Archive<'_> {
    match open(file, &limits()) {
        Ok(archive) => archive,
        Err(e) => {
            assert_eq!(e.name(), "opened");
            std::process::abort()
        }
    }
}

fn entry<'a>(archive: &'a Archive<'_>, at: usize) -> &'a Entry {
    match archive.entries().get(at) {
        Some(entry) => entry,
        None => {
            assert!(at < archive.entries().len(), "no entry {at}");
            std::process::abort()
        }
    }
}

/// One entry of a made zip
#[derive(Clone)]
struct Made {
    name: Vec<u8>,
    method: u16,
    packed: Vec<u8>,
    size: u32,
    crc: u32,
    attributes: u32,
}

fn stored(name: &str, data: &[u8]) -> Made {
    Made {
        name: name.into(),
        method: 0,
        packed: data.to_vec(),
        size: data.len() as u32,
        crc: crc32fast::hash(data),
        attributes: 0,
    }
}

fn deflated(name: &str, data: &[u8]) -> Made {
    let mut packer = DeflateEncoder::new(Vec::new(), Compression::best());
    assert!(packer.write_all(data).is_ok());
    Made {
        method: 8,
        packed: packer.finish().unwrap_or_default(),
        ..stored(name, data)
    }
}

fn put16(to: &mut Vec<u8>, values: &[u16]) {
    values.iter().for_each(|v| to.extend(v.to_le_bytes()));
}

fn put32(to: &mut Vec<u8>, values: &[u32]) {
    values.iter().for_each(|v| to.extend(v.to_le_bytes()));
}

/// The entries' files, then a list with a line for each of `listed`: an entry and the place of its file
fn with_list(files: &[Made], listed: impl Iterator<Item = (usize, usize)>) -> Vec<u8> {
    let mut body = Vec::new();
    let mut at = Vec::new();
    for e in files {
        at.push(body.len() as u32);
        body.extend(b"PK\x03\x04");
        put16(&mut body, &[20, 0, e.method, 0, 0x21]);
        put32(&mut body, &[e.crc, e.packed.len() as u32, e.size]);
        put16(&mut body, &[e.name.len() as u16, 0]);
        body.extend(&e.name);
        body.extend(&e.packed);
    }
    let start = body.len();
    let mut count = 0usize;
    for (entry, place) in listed {
        let (Some(e), Some(offset)) = (files.get(entry), at.get(place)) else {
            continue;
        };
        count += 1;
        body.extend(b"PK\x01\x02");
        put16(&mut body, &[0x314, 20, 0, e.method, 0, 0x21]);
        put32(&mut body, &[e.crc, e.packed.len() as u32, e.size]);
        put16(&mut body, &[e.name.len() as u16, 0, 0, 0, 0]);
        put32(&mut body, &[e.attributes, *offset]);
        body.extend(&e.name);
    }
    let size = (body.len() - start) as u32;
    let count = count.min(0xffff) as u16;
    body.extend(b"PK\x05\x06");
    put16(&mut body, &[0, 0, count, count]);
    put32(&mut body, &[size, start as u32]);
    put16(&mut body, &[0]);
    body
}

fn zip(files: &[Made]) -> Mem {
    Mem(with_list(files, (0..files.len()).map(|i| (i, i))))
}

fn hex(text: &str) -> Vec<u8> {
    let digit = |b: u8| char::from(b).to_digit(16).unwrap_or(0) as u8;
    text.as_bytes()
        .chunks(2)
        .map(|pair| pair.iter().fold(0, |n, &b| n * 16 + digit(b)))
        .collect()
}

fn read_json(text: &str) -> Value {
    let options = Options {
        max_depth: 8,
        keep_decimals: false,
    };
    json::read(text, &options).map_or(Value::Null, |read| read.value)
}

fn written(v: &Value) -> String {
    let style = json::Style {
        ascii: true,
        sort_keys: true,
        compact: true,
    };
    json::write(v, style)
}

/// A text as the table writes one, or null
fn quoted(text: Option<&str>) -> Value {
    text.map_or(Value::Null, |t| Value::Str(t.to_owned()))
}

/// What the table says of a refusal: [type, words], and for what only this reader refuses, ["", name]
fn said(e: &ZipError) -> Value {
    let kind = e.python_type().unwrap_or("");
    let words = e.python_words().unwrap_or_else(|| e.name().to_owned());
    Value::Array(vec![quoted(Some(kind)), quoted(Some(&words))])
}

fn number(n: u64) -> Value {
    read_json(&n.to_string())
}

fn answer(file: &Mem) -> Value {
    let archive = match open(file, &limits()) {
        Ok(archive) => archive,
        Err(e) => return Value::Object([("open".to_owned(), said(&e))].into_iter().collect()),
    };
    let entries = archive.entries().iter().map(|e| {
        let kind = match e.kind {
            Kind::File => "file",
            Kind::Folder => "folder",
            Kind::Link => "link",
        };
        let read = match archive.read(e, u64::MAX) {
            Ok(data) => (
                "data",
                Value::Array(vec![
                    number(data.len() as u64),
                    number(crc32fast::hash(&data).into()),
                ]),
            ),
            Err(e) => ("error", said(&e)),
        };
        let refused = (e.kind != Kind::Link)
            .then(|| upload_path(&e.name).err())
            .flatten()
            .map(|why| ("refused", quoted(Some(&format!("{why:?}")))));
        Value::Object(
            [
                ("name", quoted(Some(&e.name))),
                ("clean", quoted(e.clean.as_deref())),
                ("size", number(e.size)),
                ("packed", number(e.packed)),
                ("kind", quoted(Some(kind))),
                read,
            ]
            .into_iter()
            .chain(refused)
            .map(|(k, v)| (k.to_owned(), v))
            .collect(),
        )
    });
    let entries = Value::Array(entries.collect());
    Value::Object([("entries".to_owned(), entries)].into_iter().collect())
}

#[test]
fn zip_words_table_matches() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
    let mut wrong = Vec::new();
    let mut cases = 0;
    for line in TABLE.lines() {
        let mut columns = line.split('\t');
        let (Some(name), Some(data), Some(expected)) =
            (columns.next(), columns.next(), columns.next())
        else {
            wrong.push(line.to_owned());
            continue;
        };
        let data = match data.strip_prefix('@') {
            Some(path) => std::fs::read(root.join(path)).unwrap_or_default(),
            None => hex(data),
        };
        cases += 1;
        let got = written(&answer(&Mem(data)));
        let mut expected = written(&read_json(expected));
        let reaches = TOO_FAR_BACK
            .iter()
            .find(|(case, _)| name.trim_matches('"') == *case);
        if let Some((_, file)) = reaches {
            let zlib = r#""error","Error -3 while decompressing data""#;
            assert!(expected.contains(zlib), "{name}");
            let sum = format!(r#""BadZipFile","Bad CRC-32 for file '{file}'""#);
            expected = expected.replace(zlib, &sum);
        }
        if got != expected {
            wrong.push(format!("{name}\n  python {expected}\n  rust   {got}"));
        }
    }
    let first: Vec<_> = wrong.iter().take(12).collect();
    assert!(wrong.is_empty(), "{} of {cases}: {first:#?}", wrong.len());
    assert_eq!(cases, 764);
}

#[test]
fn duplicate_names_are_both_there() {
    let file = zip(&[stored("a", b"first"), stored("a", b"second")]);
    let archive = opened(&file);
    let read: Vec<_> = archive
        .entries()
        .iter()
        .map(|e| (e.name.as_str(), archive.read(e, 100)))
        .collect();
    assert_eq!(
        read,
        [("a", Ok(b"first".to_vec())), ("a", Ok(b"second".to_vec()))]
    );
}

#[test]
fn old_names_are_cp437() {
    let mut made = stored("", b"x");
    made.name = vec![0x80, 0x9b, 0xe1, 0xff];
    let file = zip(&[made]);
    assert_eq!(entry(&opened(&file), 0).name, "\u{c7}\u{a2}\u{df}\u{a0}");
}

#[test]
fn zip64_is_read() {
    let mut data = zip(&[stored("a", b"text")]).0;
    // the end record's count, size and place moved into the zip64 record before it
    let end = data.len() - 22;
    let tail = data.split_off(end);
    let start = data
        .windows(4)
        .position(|w| w == b"PK\x01\x02")
        .unwrap_or(0);
    let size = (end - start) as u64;
    data.extend(b"PK\x06\x06");
    data.extend(44u64.to_le_bytes());
    put16(&mut data, &[45, 45]);
    put32(&mut data, &[0, 0]);
    for v in [1, 1, size, start as u64] {
        data.extend(v.to_le_bytes());
    }
    data.extend(b"PK\x06\x07");
    put32(&mut data, &[0]);
    data.extend((end as u64).to_le_bytes());
    put32(&mut data, &[1]);
    data.extend(tail.iter().take(8));
    put16(&mut data, &[0xffff, 0xffff]);
    put32(&mut data, &[u32::MAX, u32::MAX]);
    put16(&mut data, &[0]);
    let file = Mem(data);
    let archive = opened(&file);
    assert_eq!(archive.read(entry(&archive, 0), 100), Ok(b"text".to_vec()));
}

#[test]
fn names_that_leave_the_folder_are_none() {
    for path in [
        "../a",
        "/a",
        "C:\\a",
        "a/../../b",
        "a\\b",
        "a\0",
        "",
        " ",
        ".",
    ] {
        assert_eq!(clean_path(path), None, "{path:?}");
    }
    assert_eq!(clean_path("a//./e\u{301}"), Some("a/\u{e9}".to_owned()));
    let mut link = stored("l", b"/etc/passwd");
    link.attributes = 0o120777 << 16;
    let file = zip(&[stored("../a", b""), link, stored("d/", b"")]);
    let archive = opened(&file);
    let found: Vec<_> = archive
        .entries()
        .iter()
        .map(|e| (e.clean.as_deref(), e.kind))
        .collect();
    assert_eq!(
        found,
        [
            (None, Kind::File),
            (None, Kind::Link),
            (Some("d"), Kind::Folder)
        ]
    );
}

#[test]
fn each_refused_path_says_its_kind() {
    use PathRefusal::{Character, GoesUp, NoName, NotRelative, TooLong};
    let long = "x".repeat(20_000);
    let from_top = format!("/{long}");
    let up = format!("{long}/..");
    let dots = "./".repeat(9000);
    for (path, why) in [
        ("", NoName),
        (" \u{a0}", NoName),
        ("./.", NoName),
        (dots.as_str(), NoName),
        ("a\\b", Character),
        ("/a\u{7f}", Character),
        ("/a", NotRelative),
        ("c:..", NotRelative),
        (from_top.as_str(), NotRelative),
        ("a/..", GoesUp),
        (up.as_str(), GoesUp),
        (long.as_str(), TooLong),
    ] {
        assert_eq!(upload_path(path), Err(why), "{path:.20?}");
        assert_eq!(clean_path(path), None);
    }
    assert_eq!(upload_path("a//./b"), Ok("a/b".to_owned()));
}

#[test]
fn ratio_200_past_1_mib() {
    let file = zip(&[
        deflated("at", &vec![0; MIB]),
        deflated("past", &vec![0; MIB + 1]),
    ]);
    let archive = opened(&file);
    assert_eq!(
        archive.read(entry(&archive, 0), u64::MAX).map(|d| d.len()),
        Ok(MIB)
    );
    let past = entry(&archive, 1);
    assert_eq!(archive.read(past, u64::MAX), Err(ZipError::TooFar));
    assert_eq!(ZipError::TooFar.python_words(), None);
    let packed = past.packed;
    assert!(!unpacks_too_far(MIB as u64, past, u64::MAX, 200));
    assert!(unpacks_too_far(MIB as u64 + 1, past, u64::MAX, 200));
    assert!(!unpacks_too_far(200 * MIB as u64, past, u64::MAX, u32::MAX));
    // a packed size past the zip's own counts as the zip's
    assert!(!unpacks_too_far(packed * 5000, past, u64::MAX, 5000));
    assert!(unpacks_too_far(packed * 5000 + 1, past, u64::MAX, 5000));
    assert!(unpacks_too_far(2 * MIB as u64, past, 10, 5000));
}

#[test]
fn a_file_is_as_long_as_was_asked_for_at_most() {
    let file = zip(&[stored("a", b"0123456789")]);
    let archive = opened(&file);
    let a = entry(&archive, 0);
    assert_eq!(archive.read(a, 10), Ok(b"0123456789".to_vec()));
    assert_eq!(archive.read(a, 9), Err(ZipError::TooMuch));
    let mut out = Vec::new();
    assert_eq!(archive.copy(a, &mut out, 10), Ok(()));
    assert_eq!(out, b"0123456789");
    let mut small = [0u8; 4];
    let full = archive.copy(a, &mut small.as_mut_slice(), 10);
    assert_eq!(full, Err(ZipError::Write(io::ErrorKind::WriteZero)));
    let tight = ZipLimits {
        file_bytes: 9,
        ..limits()
    };
    let archive = open(&file, &tight);
    let read = archive.and_then(|z| z.read(entry(&z, 0), u64::MAX));
    assert_eq!(read, Err(ZipError::TooMuch));
}

fn empty_entries(n: usize) -> Mem {
    Mem(with_list(&[stored("a", b"")], (0..n).map(|_| (0, 0))))
}

#[test]
fn a_directory_of_200001_entries_is_refused_before_it_is_held() {
    let most = open(&empty_entries(200_000), &limits()).map(|z| z.entries().len());
    assert_eq!(most, Ok(200_000));
    let file = empty_entries(200_001);
    // room for the list's own bytes and nothing of any entry
    let mut little = Budget::new(Limits {
        held_bytes: 10 * MIB as u64,
        ..Limits::default()
    });
    let refused = Archive::open(&file, &limits(), &mut little).map(|_| ());
    assert_eq!(refused, Err(ZipError::ListsTooMuch));
    assert_eq!(little.hold(10 * MIB), Ok(()));
}

#[test]
fn a_list_of_more_than_32_mib_is_refused_unread() {
    let mut data = vec![0; 33 * MIB];
    data.extend(b"PK\x05\x06");
    put16(&mut data, &[0, 0, 1, 1]);
    put32(&mut data, &[33 * MIB as u32, 0]);
    put16(&mut data, &[0]);
    let file = Mem(data);
    assert_eq!(
        open(&file, &limits()).map(|_| ()),
        Err(ZipError::ListsTooMuch)
    );
}

#[test]
fn what_the_list_takes_is_held_in_the_budget() {
    let file = zip(&[stored("a name", b""), stored("another", b"")]);
    let mut b = budget();
    let held = Archive::open(&file, &limits(), &mut b).map_or(0, |z| z.held());
    assert!(held > 13, "{held}");
    b.release(held);
    assert_eq!(b.hold(Limits::default().held_bytes as usize), Ok(()));
    let full = Archive::open(&file, &limits(), &mut b).map(|_| ());
    assert!(matches!(full, Err(ZipError::Held(_))), "{full:?}");

    // the names, as written and as paths, are part of it
    let long = zip(&[stored(&"n".repeat(206), b""), stored("another", b"")]);
    let more = open(&long, &limits()).map_or(0, |z| z.held());
    assert!(more >= held + 400, "{held} {more}");
}

#[test]
fn a_list_that_isnt_read_holds_nothing() {
    let mut data = zip(&[stored("first", b""), stored("second", b"")]).0;
    let second = data.windows(4).rposition(|w| w == b"PK\x01\x02");
    if let Some(version) = second.and_then(|at| data.get_mut(at + 6)) {
        *version = 99;
    }
    let file = Mem(data);
    let mut b = budget();
    let refused = Archive::open(&file, &limits(), &mut b).map(|_| ());
    assert_eq!(refused, Err(ZipError::Version(99)));
    assert_eq!(b.hold(Limits::default().held_bytes as usize), Ok(()));
}

/// A file whose bytes from `at` can't be read
struct Broken {
    file: Mem,
    at: u64,
}

impl Open for Broken {
    fn open(&self) -> Result<Box<dyn io::Read + '_>, OpenError> {
        self.file.open()
    }

    fn size(&self) -> Result<u64, OpenError> {
        self.file.size()
    }

    fn read_at(&self, at: u64, buf: &mut [u8]) -> Result<usize, OpenError> {
        if at == self.at {
            return Err(OpenError::Unreadable);
        }
        self.file.read_at(at, buf)
    }
}

#[test]
fn a_list_that_cant_be_read_holds_nothing() {
    let file = zip(&[stored("a", b"x")]);
    let list = file.0.windows(4).position(|w| w == b"PK\x01\x02");
    let file = Broken {
        at: list.unwrap_or(0) as u64,
        file,
    };
    let mut b = budget();
    let refused = Archive::open(&file, &limits(), &mut b).map(|_| ());
    assert_eq!(refused, Err(ZipError::Open(OpenError::Unreadable)));
    assert_eq!(b.hold(Limits::default().held_bytes as usize), Ok(()));
}

#[test]
fn an_entry_that_lies_about_its_size_stops_there() {
    let zeros = vec![0; 8 * MIB];
    let mut less = deflated("less", &zeros);
    less.size = 10;
    less.crc = crc32fast::hash(&[0; 10]);
    let mut wrong = less.clone();
    wrong.crc = 1;
    let mut more = stored("more", b"short");
    more.size = u32::MAX - 1;
    let file = zip(&[less, wrong, more]);
    let archive = opened(&file);
    assert_eq!(archive.read(entry(&archive, 0), u64::MAX), Ok(vec![0; 10]));
    let bad = archive.read(entry(&archive, 1), u64::MAX);
    assert_eq!(bad, Err(ZipError::BadCrc("less".to_owned())));
    assert_eq!(
        archive.read(entry(&archive, 2), u64::MAX),
        Ok(b"short".to_vec())
    );
    assert_eq!(archive.unpacked(), 25);
}

/// How many of the entries are read before one is refused, and why it is
fn read_all(archive: &Archive<'_>) -> (usize, Option<ZipError>) {
    for (n, e) in archive.entries().iter().enumerate() {
        if let Err(why) = archive.read(e, u64::MAX) {
            return (n, Some(why));
        }
    }
    (archive.entries().len(), None)
}

#[test]
fn overlapping_entries_dont_multiply() {
    // a thousand lines of the list naming one file of 1 MiB
    let file = Mem(with_list(
        &[deflated("a", &vec![0; MIB])],
        (0..1000).map(|_| (0, 0)),
    ));
    let archive = opened(&file);
    let (read, why) = read_all(&archive);
    assert_eq!(why, Some(ZipError::TooMuchInAll));
    assert!(read <= 12, "{read}");
    assert!(archive.unpacked() <= 200 * file.0.len() as u64 + MIB as u64);

    // and one that unpacks to nothing, whose packed bytes are gone through each time
    let mut nothing = stored("a", b"");
    nothing.method = 8;
    // said to be one byte, so that all of it is gone through for none
    nothing.size = 1;
    // a hundred thousand empty blocks, then the last one
    nothing.packed = [0, 0, 0, 0xff, 0xff].repeat(100_000);
    nothing.packed.extend([1, 0, 0, 0xff, 0xff]);
    let file = Mem(with_list(&[nothing], (0..1000).map(|_| (0, 0))));
    let (read, why) = read_all(&opened(&file));
    assert_eq!(why, Some(ZipError::Overlapped("a".to_owned())));
    assert!(read <= 2, "{read}");

    // all of a zip's files together
    let files: Vec<_> = (0..5).map(|_| stored("a", &[7; 1000])).collect();
    let file = zip(&files);
    let tight = ZipLimits {
        all_bytes: 3000,
        ..limits()
    };
    let read = open(&file, &tight).map(|z| (read_all(&z), z.unpacked()));
    assert_eq!(read, Ok(((3, Some(ZipError::TooMuchInAll)), 3000)));
}

#[test]
fn a_long_name_before_one_file_is_not_gone_through_for_every_line() {
    // a hundred lines naming the place of a file whose own name is 60,000 bytes
    let files = [stored(&"n".repeat(60_000), b""), stored("a", b"")];
    let file = Mem(with_list(&files, (0..100).map(|_| (1, 0))));
    let archive = opened(&file);
    let why: Vec<_> = archive
        .entries()
        .iter()
        .map(|e| archive.read(e, 100).map_err(|e| e.name()))
        .collect();
    assert_eq!(why.first(), Some(&Err("NamesDiffer")));
    let past = why.iter().skip(3);
    assert!(past.clone().all(|read| *read == Err("Overlapped")));
    assert_eq!(past.count(), 97);
}

#[test]
fn a_file_read_again_is_counted_once() {
    let file = zip(&[deflated("a", &vec![0; MIB]), stored("b", &[1; 100_000])]);
    let archive = opened(&file);
    for _ in 0..20 {
        assert_eq!(read_all(&archive), (2, None));
    }
    assert_eq!(archive.unpacked(), MIB as u64 + 100_000);
}

/// A file that can't be asked for what is past its end
struct Strict(Mem);

impl Open for Strict {
    fn open(&self) -> Result<Box<dyn io::Read + '_>, OpenError> {
        self.0.open()
    }

    fn size(&self) -> Result<u64, OpenError> {
        self.0.size()
    }

    fn read_at(&self, at: u64, buf: &mut [u8]) -> Result<usize, OpenError> {
        match self.0.size() {
            Ok(size) if at < size => self.0.read_at(at, buf),
            _ => Err(OpenError::Unreadable),
        }
    }
}

#[test]
fn a_place_past_the_end_is_a_header_cut_short() {
    let mut data = zip(&[stored("a", b"x")]).0;
    // the place the list gives for the file's header
    let place = data
        .windows(4)
        .position(|w| w == b"PK\x01\x02")
        .unwrap_or(0)
        + 42;
    for (to, byte) in data.iter_mut().skip(place).zip(1_000_000u32.to_le_bytes()) {
        *to = byte;
    }
    let file = Strict(Mem(data));
    let read = Archive::open(&file, &limits(), &mut budget())
        .and_then(|archive| archive.read(entry(&archive, 0), 100));
    assert_eq!(read, Err(ZipError::ShortHeader));
}

/// A zip of one stored file named by two lines of the list, which may then run into it, with `to` written `into`
/// bytes after the first signature `after`
fn patched(after: &[u8], into: usize, to: &[u8]) -> Strict {
    let mut data = with_list(&[stored("a", b"x")], [(0, 0), (0, 0)].into_iter());
    let at = data.windows(4).position(|w| w == after).unwrap_or(0) + into;
    for (old, new) in data.iter_mut().skip(at).zip(to) {
        *old = *new;
    }
    Strict(Mem(data))
}

/// What reading the first entry gives
fn first(file: &Strict) -> Result<Vec<u8>, ZipError> {
    let archive = Archive::open(file, &limits(), &mut budget())?;
    archive.read(entry(&archive, 0), 100_000)
}

#[test]
fn nothing_is_read_past_the_end() {
    let header = b"PK\x03\x04";
    // the header's name said to be longer than the file
    let name = first(&patched(header, 26, &u16::MAX.to_le_bytes()));
    assert_eq!(name.map_err(|e| e.name()), Err("NamesDiffer"));
    // its extra field, so that the file's bytes would begin past the end
    let extra = first(&patched(header, 28, &u16::MAX.to_le_bytes()));
    assert_eq!(extra, Err(ZipError::DataEnds));
    // and bytes that begin inside and are said to go on past it
    let mut sizes = 10_000u32.to_le_bytes().to_vec();
    sizes.extend(10_000u32.to_le_bytes());
    let data = first(&patched(b"PK\x01\x02", 20, &sizes));
    assert_eq!(data, Err(ZipError::DataEnds));
}

#[test]
fn debug_shows_no_name() {
    let file = zip(&[stored("zzmarker", b"zzmarker")]);
    let archive = opened(&file);
    let printed = format!(
        "{:?} {:?} {:?}",
        entry(&archive, 0),
        ZipError::BadCrc("zzmarker".to_owned()),
        ZipError::NamesDiffer {
            directory: "zzmarker".to_owned(),
            header: b"zzmarker".to_vec()
        }
    );
    assert!(!printed.contains("zzmarker") && !printed.contains("122, 122"));
}

proptest! {
    #[test]
    fn any_bytes_no_panic(
        mut data in proptest::collection::vec(any::<u8>(), 0..300),
        changes in proptest::collection::vec((any::<prop::sample::Index>(), any::<u8>()), 0..8),
        made in any::<bool>(),
    ) {
        if made {
            data = zip(&[deflated("a", &data), stored("b/c", b"text")]).0;
            for (at, byte) in &changes {
                let at = at.index(data.len());
                if let Some(to) = data.get_mut(at) {
                    *to = *byte;
                }
            }
        }
        let file = Mem(data);
        if let Ok(archive) = open(&file, &limits()) {
            for e in archive.entries().iter().take(16) {
                let read = archive.read(e, MIB as u64);
                prop_assert!(read.map_or(0, |d| d.len()) <= MIB);
            }
        }
    }
}
