//! A zip written a file at a time: the form `zipfile` gives one written to a stream it can't go back in, read back
//! with the reader of uploads. `tests/test_rust_parity.py` reads such zips with `zipfile` itself.

use std::io::{self, Cursor, Read, Write};

use pycompat::date::{Date, DateTime};
use records::import::{Budget, Limits, Open, OpenError};
use records::read::zip::{Archive, Entry};
use records::write::zip::{WriteError, ZipOut};

/// 2026-03-04 05:06:07, as a zip holds it
const TIME: u16 = (5 << 11) | (6 << 5) | 3;
const DATE: u16 = (46 << 9) | (3 << 5) | 4;
const MODE: u32 = 0o600 << 16;

fn stamp() -> DateTime {
    DateTime {
        date: Date {
            year: 2026,
            month: 3,
            day: 4,
        },
        hour: 5,
        minute: 6,
        second: 7,
        micro: 0,
        offset: None,
    }
}

fn out<W: Write>(w: W) -> ZipOut<W> {
    ZipOut::new(w, stamp())
}

fn number(bytes: &[u8], at: usize, wide: usize) -> u64 {
    let mut out = [0; 8];
    for (to, byte) in out.iter_mut().zip(bytes.iter().skip(at).take(wide)) {
        *to = *byte;
    }
    u64::from_le_bytes(out)
}

fn short(bytes: &[u8], at: usize) -> u16 {
    number(bytes, at, 2) as u16
}

fn long(bytes: &[u8], at: usize) -> u32 {
    number(bytes, at, 4) as u32
}

struct Mem<'a>(&'a [u8]);

impl Open for Mem<'_> {
    fn open(&self) -> Result<Box<dyn Read + '_>, OpenError> {
        Ok(Box::new(Cursor::new(self.0)))
    }

    fn size(&self) -> Result<u64, OpenError> {
        Ok(self.0.len() as u64)
    }

    fn read_at(&self, at: u64, buf: &mut [u8]) -> Result<usize, OpenError> {
        let from = (at as usize).min(self.0.len());
        Ok(self
            .0
            .get(from..)
            .unwrap_or_default()
            .read(buf)
            .unwrap_or(0))
    }
}

/// Each file of a zip: its name and what it holds
fn read_back(file: &dyn Open) -> Vec<(String, Vec<u8>)> {
    let limits = Limits::default();
    let Ok(archive) = Archive::open(file, &limits.zip, &mut Budget::new(limits)) else {
        return Vec::new();
    };
    archive
        .entries()
        .iter()
        .map(|e: &Entry| (e.name.clone(), archive.read(e, 1 << 20).unwrap_or_default()))
        .collect()
}

#[test]
fn entries_have_python_s_form() {
    let text = b"Made-up: a glucose of 5.4, a pulse of 61. ".repeat(100);
    let mut zip = out(Vec::new());
    zip.bytes("data.json", &text).unwrap();
    zip.file("documents/Blodpr\u{f8}ve.pdf", false, &mut &text[..])
        .unwrap();
    zip.file("cycle/cycle.json", true, &mut &text[..]).unwrap();
    zip.stored("summary.pdf", &text).unwrap();
    zip.file("empty", true, &mut io::empty()).unwrap();
    let zip = zip.finish().unwrap();

    // name, version needed, flags, method, deflated
    let expected: [(&str, u16, u16, u16); 5] = [
        ("data.json", 20, 8, 8),
        ("documents/Blodpr\u{f8}ve.pdf", 45, 0x808, 0),
        ("cycle/cycle.json", 45, 8, 8),
        ("summary.pdf", 20, 8, 0),
        ("empty", 45, 8, 8),
    ];
    let end = zip.len() - 22;
    assert_eq!(&zip[end..end + 4], b"PK\x05\x06");
    assert_eq!(short(&zip, end + 10), 5);
    assert_eq!(short(&zip, end + 20), 0);
    let mut listed = long(&zip, end + 16) as usize;
    assert_eq!(listed + long(&zip, end + 12) as usize, end);
    let mut local = 0;
    for (name, version, flags, method) in expected {
        let n = name.len();
        let (size, crc) = if name == "empty" {
            (0, 0)
        } else {
            (text.len() as u64, crc32fast::hash(&text))
        };
        let zip64 = version == 45;

        let c = &zip[listed..];
        assert_eq!(&c[..4], b"PK\x01\x02", "{name}");
        // made by this version, on Unix
        assert_eq!(c[4..6], [version as u8, 3], "{name}");
        assert_eq!(short(c, 6), version, "{name}");
        assert_eq!((short(c, 8), short(c, 10)), (flags, method), "{name}");
        assert_eq!((short(c, 12), short(c, 14)), (TIME, DATE), "{name}");
        assert_eq!(long(c, 16), crc, "{name}");
        let packed = u64::from(long(c, 20));
        assert_eq!(u64::from(long(c, 24)), size, "{name}");
        assert_eq!(short(c, 28), n as u16, "{name}");
        // no extra, no comment, disk 0, no internal attributes
        assert_eq!(c[30..38], [0; 8], "{name}");
        assert_eq!(long(c, 38), MODE, "{name}");
        assert_eq!(long(c, 42) as usize, local, "{name}");
        assert_eq!(&c[46..46 + n], name.as_bytes());
        listed += 46 + n;
        if method == 0 {
            assert_eq!(packed, size, "{name}");
        } else if size > 0 {
            assert!(packed < size / 4, "{name}: {packed}");
        }

        let l = &zip[local..];
        assert_eq!(&l[..4], b"PK\x03\x04", "{name}");
        assert_eq!(short(l, 4), version, "{name}");
        assert_eq!((short(l, 6), short(l, 8)), (flags, method), "{name}");
        assert_eq!((short(l, 10), short(l, 12)), (TIME, DATE), "{name}");
        // the check sum and the sizes come after the data
        assert_eq!(long(l, 14), 0, "{name}");
        let said = if zip64 { u32::MAX } else { 0 };
        assert_eq!((long(l, 18), long(l, 22)), (said, said), "{name}");
        assert_eq!(short(l, 26), n as u16, "{name}");
        assert_eq!(short(l, 28), if zip64 { 20 } else { 0 }, "{name}");
        assert_eq!(&l[30..30 + n], name.as_bytes());
        let mut data = 30 + n;
        if zip64 {
            assert_eq!(l[data..data + 4], [1, 0, 16, 0], "{name}");
            assert_eq!(l[data + 4..data + 20], [0; 16], "{name}");
            data += 20;
        }
        let after = data + packed as usize;
        let wide = if zip64 { 8 } else { 4 };
        assert_eq!(&l[after..after + 4], b"PK\x07\x08", "{name}");
        assert_eq!(long(l, after + 4), crc, "{name}");
        assert_eq!(number(l, after + 8, wide), packed, "{name}");
        assert_eq!(number(l, after + 8 + wide, wide), size, "{name}");
        local += after + 8 + 2 * wide;
    }
    assert_eq!(local, long(&zip, end + 16) as usize);
    assert_eq!(listed, end);

    let files = read_back(&Mem(&zip));
    let names: Vec<&str> = files.iter().map(|f| f.0.as_str()).collect();
    assert_eq!(names, expected.map(|e| e.0));
    for (name, held) in files {
        assert!(
            held == if name == "empty" { &[][..] } else { &text },
            "{name}"
        );
    }
}

#[test]
fn files_are_deflated_as_small_as_zlibs_usual_level_does() {
    let rows: String = (0..2000)
        .map(|i| format!("{{\"n\":{i},\"v\":{}}}\n", i * 7919 % 1000))
        .collect();
    let mut zip = out(Vec::new());
    zip.bytes("a", rows.as_bytes()).unwrap();
    zip.file("b", true, &mut rows.as_bytes()).unwrap();
    let zip = zip.finish().unwrap();
    let limits = Limits::default();
    let file = Mem(&zip);
    let archive = Archive::open(&file, &limits.zip, &mut Budget::new(limits)).unwrap();
    // about 7,600 of these 36,670 bytes at level 6, and over 9,000 at level 1 or 2
    for entry in archive.entries() {
        assert!(entry.packed < 8000, "{}", entry.packed);
    }
}

#[test]
fn a_zip_of_nothing_is_its_end_record() {
    let zip = out(Vec::new()).finish().unwrap();
    assert_eq!(zip, [&b"PK\x05\x06"[..], &[0; 18]].concat());
}

#[test]
fn a_name_ends_at_its_first_nul() {
    let mut zip = out(Vec::new());
    zip.bytes("a.txt\0.exe", b"x").unwrap();
    let zip = zip.finish().unwrap();
    // in the header too: the reader would cut a longer one itself
    assert_eq!(short(&zip, 26), 5);
    assert_eq!(&zip[30..35], b"a.txt");
    assert_eq!(read_back(&Mem(&zip)), [("a.txt".to_owned(), b"x".to_vec())]);
}

#[test]
fn a_file_refused_before_it_is_begun_leaves_the_zip_whole() {
    let mut zip = out(Vec::new());
    let long = "n".repeat(1 << 16);
    assert_eq!(zip.bytes(&long, b"x"), Err(WriteError::Name));
    zip.bytes(&"n".repeat((1 << 16) - 1), b"x").unwrap();
    let zip = zip.finish().unwrap();
    assert_eq!(read_back(&Mem(&zip)).len(), 1);
}

#[test]
fn a_zip_holds_1980_to_2107() {
    for (time, taken) in [
        ("1979-12-31T23:59:59", false),
        ("1980-01-01T00:00:00", true),
        ("2107-12-31T23:59:59", true),
        ("2108-01-01T00:00:00", false),
    ] {
        let mut zip = ZipOut::new(Vec::new(), DateTime::parse(time).unwrap());
        let answer = zip.bytes("a", b"x");
        assert_eq!(answer.err(), (!taken).then_some(WriteError::Time), "{time}");
    }
}

/// Gives a few bytes, then is interrupted, then gives a few more, then fails
struct Source(Vec<io::Result<&'static [u8]>>);

impl Read for Source {
    fn read(&mut self, buf: &mut [u8]) -> io::Result<usize> {
        if self.0.is_empty() {
            return Ok(0);
        }
        let piece = self.0.remove(0)?;
        for (to, byte) in buf.iter_mut().zip(piece) {
            *to = *byte;
        }
        Ok(piece.len())
    }
}

#[test]
fn an_interrupted_read_is_asked_again() {
    for packed in [false, true] {
        let mut from = Source(vec![
            Ok(b"one "),
            Err(io::ErrorKind::Interrupted.into()),
            Ok(b"two"),
        ]);
        let mut zip = out(Vec::new());
        zip.file("a", packed, &mut from).unwrap();
        let zip = zip.finish().unwrap();
        assert_eq!(read_back(&Mem(&zip))[0].1, b"one two");
    }
}

#[test]
fn a_file_that_cannot_be_read_leaves_no_zip() {
    for packed in [false, true] {
        let mut from = Source(vec![Ok(b"one "), Err(io::ErrorKind::BrokenPipe.into())]);
        let mut zip = out(Vec::new());
        zip.bytes("a", b"x").unwrap();
        let failed = Err(WriteError::Read(io::ErrorKind::BrokenPipe));
        assert_eq!(zip.file("b", packed, &mut from), failed);
        assert_eq!(zip.bytes("c", b"x"), Err(WriteError::Broken));
        assert_eq!(zip.stored("d", b"x"), Err(WriteError::Broken));
        assert_eq!(zip.finish().err(), Some(WriteError::Broken));
    }
}

/// Takes so many bytes, then is full
struct Full(usize);

impl Write for Full {
    fn write(&mut self, data: &[u8]) -> io::Result<usize> {
        if self.0 == 0 {
            return Err(io::ErrorKind::StorageFull.into());
        }
        let n = data.len().min(self.0);
        self.0 -= n;
        Ok(n)
    }

    fn flush(&mut self) -> io::Result<()> {
        Ok(())
    }
}

#[test]
fn a_zip_that_cannot_be_written_says_so() {
    let full = Err(WriteError::Write(io::ErrorKind::StorageFull));
    // in the header, in the data and in the sizes after it
    for (packed, room) in [
        (false, 10),
        (false, 136),
        (false, 160),
        (true, 40),
        (true, 55),
    ] {
        let mut zip = out(Full(room));
        let data = [7; 100];
        assert_eq!(zip.file("a", packed, &mut &data[..]), full, "{room}");
        assert_eq!(zip.bytes("b", b"x"), Err(WriteError::Broken), "{room}");
    }
    let mut zip = out(Full(60));
    zip.bytes("a", b"").unwrap();
    assert_eq!(zip.finish().err(), full.err());
}

/// Fails one write, the first past so many bytes, or its flush, and takes everything else
struct Once {
    room: usize,
    failed: bool,
}

impl Write for Once {
    fn write(&mut self, data: &[u8]) -> io::Result<usize> {
        if !self.failed && data.len() > self.room {
            self.failed = true;
            return Err(io::ErrorKind::TimedOut.into());
        }
        self.room = self.room.saturating_sub(data.len());
        Ok(data.len())
    }

    fn flush(&mut self) -> io::Result<()> {
        Err(io::ErrorKind::TimedOut.into())
    }
}

#[test]
fn one_failed_write_or_flush_is_told() {
    let told = Err(WriteError::Write(io::ErrorKind::TimedOut));
    // the deflated bytes of so little are written only when the packing ends
    let once = |room| Once {
        room,
        failed: false,
    };
    let mut zip = out(once(52));
    assert_eq!(zip.file("a", true, &mut &[7; 100][..]), told);
    assert_eq!(zip.finish().err(), Some(WriteError::Broken));

    let zip = out(once(1000));
    assert_eq!(zip.finish().err(), told.err());
}

/// Is interrupted before each write and flush it takes
#[derive(Default)]
struct Interrupted {
    taken: Vec<u8>,
    ready: bool,
}

impl Interrupted {
    fn turn(&mut self) -> io::Result<()> {
        self.ready = !self.ready;
        if self.ready {
            return Err(io::ErrorKind::Interrupted.into());
        }
        Ok(())
    }
}

impl Write for Interrupted {
    fn write(&mut self, data: &[u8]) -> io::Result<usize> {
        self.turn()?;
        self.taken.write(data)
    }

    fn flush(&mut self) -> io::Result<()> {
        self.turn()
    }
}

#[test]
fn an_interrupted_write_or_flush_is_asked_again() {
    fn written<W: Write>(w: W) -> Result<W, WriteError> {
        let mut zip = out(w);
        zip.file("a", true, &mut &[7; 100][..])?;
        zip.file("b", false, &mut &b"made up"[..])?;
        zip.finish()
    }
    let asked_again = written(Interrupted::default()).unwrap().taken;
    assert_eq!(read_back(&Mem(&asked_again)).len(), 2);
    assert_eq!(asked_again, written(Vec::new()).unwrap());
}

#[test]
fn more_than_65535_files_use_zip64() {
    for (files, zip64) in [(65_535_u32, false), (65_536, true)] {
        let mut zip = out(Vec::new());
        for i in 0..files {
            zip.stored(&i.to_string(), b"").unwrap();
        }
        let zip = zip.finish().unwrap();
        let end = zip.len() - 22;
        assert_eq!(short(&zip, end + 10), u16::MAX);
        assert_eq!(&zip[end - 20..end - 16] == b"PK\x06\x07", zip64);
        if zip64 {
            let record = end - 20 - 56;
            assert_eq!(&zip[record..record + 4], b"PK\x06\x06");
            assert_eq!(number(&zip, record + 4, 8), 44);
            assert_eq!(number(&zip, record + 12, 4), (45 << 16) | 45);
            assert_eq!(number(&zip, record + 32, 8), u64::from(files));
            assert_eq!(number(&zip, end - 20 + 8, 8), record as u64);
        }
        let limits = Limits::default();
        let file = Mem(&zip);
        let archive = Archive::open(&file, &limits.zip, &mut Budget::new(limits)).unwrap();
        assert_eq!(archive.entries().len(), files as usize);
    }
}

/// A file of any length of which only the pieces that aren't all zeros are kept
#[derive(Default)]
struct Sparse {
    len: u64,
    kept: Vec<(u64, Vec<u8>)>,
}

impl Write for Sparse {
    fn write(&mut self, data: &[u8]) -> io::Result<usize> {
        if data.iter().any(|&b| b != 0) {
            assert!(data.len() < 1 << 20 && self.kept.len() < 100);
            self.kept.push((self.len, data.to_vec()));
        }
        self.len += data.len() as u64;
        Ok(data.len())
    }

    fn flush(&mut self) -> io::Result<()> {
        Ok(())
    }
}

impl Open for Sparse {
    fn open(&self) -> Result<Box<dyn Read + '_>, OpenError> {
        Ok(Box::new(io::empty()))
    }

    fn size(&self) -> Result<u64, OpenError> {
        Ok(self.len)
    }

    fn read_at(&self, at: u64, buf: &mut [u8]) -> Result<usize, OpenError> {
        let n = (self.len.saturating_sub(at)).min(buf.len() as u64) as usize;
        for (place, to) in (at..).zip(buf.iter_mut().take(n)) {
            *to = self
                .kept
                .iter()
                .find_map(|(start, piece)| piece.get(place.checked_sub(*start)? as usize))
                .map_or(0, |&byte| byte);
        }
        Ok(n)
    }
}

#[test]
fn over_4_gib_uses_zip64() {
    const SIZE: u64 = (4 << 30) + 1;
    let mut zip = out(Sparse::default());
    zip.file("big", false, &mut io::repeat(0).take(SIZE))
        .unwrap();
    zip.bytes("after", b"made up").unwrap();
    let zip = zip.finish().unwrap();

    let limits = Limits::default();
    let archive = Archive::open(&zip, &limits.zip, &mut Budget::new(limits)).unwrap();
    let [big, after] = archive.entries() else {
        panic!("{}", archive.entries().len());
    };
    assert_eq!((big.size, big.packed), (SIZE, SIZE));
    assert_eq!(archive.read(after, 100).unwrap(), b"made up");

    // the sizes after the big file's data, then the next file's header
    let mut descriptor = [0; 28];
    let after_data = 30 + 3 + 20 + SIZE;
    assert_eq!(zip.read_at(after_data, &mut descriptor).unwrap(), 28);
    assert_eq!(&descriptor[..4], b"PK\x07\x08");
    assert_eq!(long(&descriptor, 4), 0x41d9_12ff);
    assert_eq!(number(&descriptor, 8, 8), SIZE);
    assert_eq!(number(&descriptor, 16, 8), SIZE);
    assert_eq!(&descriptor[24..], b"PK\x03\x04");

    // the list: both sizes of the first in its extra, and the place of the second
    let list = zip.kept.iter().find(|k| k.1.starts_with(b"PK\x01\x02"));
    let tail = zip.tail(list.unwrap().0);
    assert_eq!((long(&tail, 20), long(&tail, 24)), (u32::MAX, u32::MAX));
    assert_eq!((short(&tail, 4) & 0xff, short(&tail, 6)), (45, 45));
    assert_eq!(short(&tail, 30), 20);
    assert_eq!(tail[49..53], [1, 0, 16, 0]);
    assert_eq!((number(&tail, 53, 8), number(&tail, 61, 8)), (SIZE, SIZE));
    let second = &tail[69..];
    assert_eq!(&second[..4], b"PK\x01\x02");
    assert_eq!(long(second, 24), 7);
    assert_eq!(long(second, 42), u32::MAX);
    assert_eq!(short(second, 30), 12);
    assert_eq!(second[51..55], [1, 0, 8, 0]);
    assert_eq!(number(second, 55, 8), after_data + 24);
    // and the end: where the list begins is only in the zip64 record
    let end = second.len() - 22;
    assert_eq!(long(second, end + 16), u32::MAX);
    assert_eq!(&second[end - 76..end - 72], b"PK\x06\x06");
    assert_eq!(
        number(second, end - 76 + 48, 8),
        after_data + 24 + 30 + 5 + u64::from(long(second, 20)) + 16
    );
}

/// `zipfile.ZIP64_LIMIT` is 2^31 - 1, not what a field of four bytes holds
#[test]
fn zip64_starts_past_2_gib() {
    for (size, over) in [((1_u64 << 31) - 1, false), (1 << 31, true)] {
        let mut zip = out(Sparse::default());
        zip.file("big", false, &mut io::repeat(0).take(size))
            .unwrap();
        let zip = zip.finish().unwrap();
        let list = zip.kept.iter().find(|k| k.1.starts_with(b"PK\x01\x02"));
        let tail = zip.tail(list.unwrap().0);
        let said = if over { u32::MAX } else { size as u32 };
        assert_eq!((long(&tail, 20), long(&tail, 24)), (said, said), "{size}");
        assert_eq!(short(&tail, 30), if over { 20 } else { 0 }, "{size}");
        // the list begins past the limit in both, and its place still fits the end record
        let end = tail.len() - 22;
        assert_eq!(&tail[end - 76..end - 72], b"PK\x06\x06", "{size}");
        assert_eq!(u64::from(long(&tail, end + 16)), 30 + 3 + 20 + size + 24);
    }
}

impl Sparse {
    /// Everything from `at`
    fn tail(&self, at: u64) -> Vec<u8> {
        let mut out = vec![0; (self.len - at) as usize];
        assert!(self.read_at(at, &mut out).is_ok_and(|n| n == out.len()));
        out
    }
}
