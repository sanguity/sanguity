//! A zip written as 0.4.2 writes one with Python's `zipfile` to a stream it can't go back in: each file's sizes after
//! its data, mode 0600, the time given, and zip64 where `zipfile` uses it. A file is written a piece at a time.

use std::fmt;
use std::io::{self, ErrorKind, Read, Write};

use flate2::Compression;
use flate2::write::DeflateEncoder;
use pycompat::date::DateTime;

/// Why a zip isn't written. None holds a file's name.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum WriteError {
    /// A file to be packed couldn't be read
    Read(io::ErrorKind),
    /// The zip couldn't be written
    Write(io::ErrorKind),
    /// A name longer than a zip holds
    Name,
    /// A time before 1980 or after 2107, which a zip can't hold
    Time,
    /// An earlier file was written only in part, so there is no zip to finish
    Broken,
}

impl fmt::Display for WriteError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            WriteError::Read(kind) => write!(f, "a file for the zip can't be read: {kind}"),
            WriteError::Write(kind) => write!(f, "the zip can't be written: {kind}"),
            WriteError::Name => f.write_str("a name is too long for a zip"),
            WriteError::Time => f.write_str("a zip can't hold this time"),
            WriteError::Broken => f.write_str("the zip was left unfinished"),
        }
    }
}

impl std::error::Error for WriteError {}

/// Past this a size or a place is written in zip64's fields: `zipfile.ZIP64_LIMIT`
const LIMIT: u64 = (1 << 31) - 1;
/// Past this many files the end is written in zip64's records too: `zipfile.ZIP_FILECOUNT_LIMIT`
const FILES: usize = 0xFFFF;
/// The version of the format a file needs, and one with zip64's fields, each times ten
const PLAIN: u8 = 20;
const ZIP64: u8 = 45;
/// The system said to have made the zip: Unix
const UNIX: u8 = 3;
/// A file's mode, as the list holds it: 0600
const MODE: u32 = 0o600 << 16;
/// The flags: the sizes come after the data, and the name is UTF-8
const SIZES_AFTER: u16 = 1 << 3;
const UTF8: u16 = 1 << 11;
/// The ways a file is held
const STORED: u16 = 0;
const DEFLATED: u16 = 8;
/// A piece of a file as it is read
const PIECE: usize = 64 * 1024;

/// A zip being written into `W`
pub struct ZipOut<W: Write> {
    out: Counted<W>,
    stamp: DateTime,
    files: Vec<Listed>,
    broken: bool,
}

/// What is written, and how much of it there has been
struct Counted<W> {
    to: W,
    at: u64,
}

impl<W: Write> Write for Counted<W> {
    fn write(&mut self, data: &[u8]) -> io::Result<usize> {
        let n = again(|| self.to.write(data))?;
        self.at = self.at.saturating_add(wide(n));
        Ok(n)
    }

    fn flush(&mut self) -> io::Result<()> {
        again(|| self.to.flush())
    }
}

/// `call`, made again for as long as it is interrupted: a deflating writer doesn't ask twice when it ends
fn again<T>(mut call: impl FnMut() -> io::Result<T>) -> io::Result<T> {
    loop {
        match call() {
            Err(e) if e.kind() == ErrorKind::Interrupted => {}
            other => return other,
        }
    }
}

/// What the list at the end says of one file
struct Listed {
    name: Box<[u8]>,
    flags: u16,
    method: u16,
    time: u16,
    date: u16,
    crc: u32,
    size: u64,
    packed: u64,
    /// Where its header is
    at: u64,
    version: u8,
}

/// A record of the format, its numbers put in one after another
#[derive(Default)]
struct Record(Vec<u8>);

impl Record {
    fn bytes(mut self, bytes: &[u8]) -> Record {
        self.0.extend_from_slice(bytes);
        self
    }

    fn u16(self, n: u16) -> Record {
        self.bytes(&n.to_le_bytes())
    }

    fn u32(self, n: u32) -> Record {
        self.bytes(&n.to_le_bytes())
    }

    fn u64(self, n: u64) -> Record {
        self.bytes(&n.to_le_bytes())
    }
}

fn wide(n: usize) -> u64 {
    u64::try_from(n).unwrap_or(u64::MAX)
}

/// `n` in a field of four bytes, or all its bits where it doesn't fit
fn four(n: u64) -> u32 {
    u32::try_from(n).unwrap_or(u32::MAX)
}

/// `n` in a field of two bytes, likewise
fn two(n: usize) -> u16 {
    u16::try_from(n).unwrap_or(u16::MAX)
}

/// Whether a file of `len` bytes in memory may be past [`LIMIT`] once packed: `zipfile` allows for packing to make it
/// longer, by a twentieth
fn may_pack_past_limit(len: u64) -> bool {
    u128::from(len) * 105 > u128::from(LIMIT) * 100
}

fn unwritten(e: io::Error) -> WriteError {
    WriteError::Write(e.kind())
}

/// `from`, all of it, into `to` a piece at a time: its check sum and its length
fn pour(from: &mut dyn Read, to: &mut dyn Write) -> Result<(u32, u64), WriteError> {
    let mut crc = crc32fast::Hasher::new();
    let mut size = 0;
    let mut buf = vec![0; PIECE];
    loop {
        let n = match from.read(&mut buf) {
            Ok(0) => return Ok((crc.finalize(), size)),
            Ok(n) => n,
            Err(e) if e.kind() == ErrorKind::Interrupted => continue,
            Err(e) => return Err(WriteError::Read(e.kind())),
        };
        // a reader that says it gave more than there is room for
        let piece = buf
            .get(..n)
            .ok_or(WriteError::Read(ErrorKind::InvalidData))?;
        crc.update(piece);
        size += wide(n);
        to.write_all(piece).map_err(unwritten)?;
    }
}

impl<W: Write> ZipOut<W> {
    /// `stamp` is the time, as the clock on the wall has it, that every file in the zip is given
    pub fn new(w: W, stamp: DateTime) -> ZipOut<W> {
        ZipOut {
            out: Counted { to: w, at: 0 },
            stamp,
            files: Vec::new(),
            broken: false,
        }
    }

    /// A file held in memory, deflated: `ZipFile.writestr`
    pub fn bytes(&mut self, name: &str, data: &[u8]) -> Result<(), WriteError> {
        self.held(name, true, data)
    }

    /// A file held in memory, stored as it is: `writestr` of an entry that isn't deflated
    pub fn stored(&mut self, name: &str, data: &[u8]) -> Result<(), WriteError> {
        self.held(name, false, data)
    }

    /// A file read a piece at a time, deflated where `packed`, else stored: `ZipFile.open` with `force_zip64`
    pub fn file(
        &mut self,
        name: &str,
        packed: bool,
        from: &mut dyn Read,
    ) -> Result<(), WriteError> {
        self.entry(name, packed, true, from)
    }

    fn held(&mut self, name: &str, packed: bool, mut data: &[u8]) -> Result<(), WriteError> {
        let zip64 = may_pack_past_limit(wide(data.len()));
        self.entry(name, packed, zip64, &mut data)
    }

    /// The time and the date as a zip holds them: two seconds apart, from 1980 on
    fn when(&self) -> Result<(u16, u16), WriteError> {
        let DateTime {
            date,
            hour,
            minute,
            second,
            ..
        } = self.stamp;
        let years = date.year.checked_sub(1980).filter(|years| *years < 128);
        let years = years.ok_or(WriteError::Time)?;
        let time = (u16::from(hour) << 11) | (u16::from(minute) << 5) | (u16::from(second) / 2);
        let date = (years << 9) | (u16::from(date.month) << 5) | u16::from(date.day);
        Ok((time, date))
    }

    fn entry(
        &mut self,
        name: &str,
        packed: bool,
        zip64: bool,
        from: &mut dyn Read,
    ) -> Result<(), WriteError> {
        if self.broken {
            return Err(WriteError::Broken);
        }
        let (time, date) = self.when()?;
        // as `zipfile` cuts a name
        let name = name.split('\0').next().unwrap_or_default();
        let name_len = u16::try_from(name.len()).map_err(|_| WriteError::Name)?;
        let flags = SIZES_AFTER | if name.is_ascii() { 0 } else { UTF8 };
        let method = if packed { DEFLATED } else { STORED };
        let version = if zip64 { ZIP64 } else { PLAIN };
        let at = self.out.at;

        let extra = if zip64 {
            Record::default().u16(1).u16(16).u64(0).u64(0)
        } else {
            Record::default()
        };
        // the sizes are in the record after the data
        let unsaid = if zip64 { u32::MAX } else { 0 };
        let header = Record::default()
            .bytes(b"PK\x03\x04")
            .bytes(&[version, 0])
            .u16(flags)
            .u16(method)
            .u16(time)
            .u16(date)
            .u32(0)
            .u32(unsaid)
            .u32(unsaid)
            .u16(name_len)
            .u16(two(extra.0.len()))
            .bytes(name.as_bytes())
            .bytes(&extra.0);

        // from here a failure leaves a file in part
        self.broken = true;
        self.out.write_all(&header.0).map_err(unwritten)?;
        let start = self.out.at;
        let (crc, size) = if packed {
            let mut deflate = DeflateEncoder::new(&mut self.out, Compression::new(6));
            let poured = pour(from, &mut deflate)?;
            deflate.finish().map_err(unwritten)?;
            poured
        } else {
            pour(from, &mut self.out)?
        };
        let packed = self.out.at - start;
        let sizes = Record::default().bytes(b"PK\x07\x08").u32(crc);
        let sizes = if zip64 {
            sizes.u64(packed).u64(size)
        } else {
            sizes.u32(four(packed)).u32(four(size))
        };
        self.out.write_all(&sizes.0).map_err(unwritten)?;
        self.files.push(Listed {
            name: name.as_bytes().into(),
            flags,
            method,
            time,
            date,
            crc,
            size,
            packed,
            at,
            version,
        });
        self.broken = false;
        Ok(())
    }

    /// Writes the list of files and gives back what the zip was written into
    pub fn finish(mut self) -> Result<W, WriteError> {
        if self.broken {
            return Err(WriteError::Broken);
        }
        let start = self.out.at;
        for file in &self.files {
            // what is too large for its field goes in zip64's extra one, both sizes together
            let large = file.size > LIMIT || file.packed > LIMIT;
            let far = file.at > LIMIT;
            let mut over = Record::default();
            if large {
                over = over.u64(file.size).u64(file.packed);
            }
            if far {
                over = over.u64(file.at);
            }
            let mut extra = Record::default();
            let mut version = file.version;
            if large || far {
                extra = extra.u16(1).u16(two(over.0.len())).bytes(&over.0);
                version = ZIP64;
            }
            let (packed, size) = if large {
                (u32::MAX, u32::MAX)
            } else {
                (four(file.packed), four(file.size))
            };
            let line = Record::default()
                .bytes(b"PK\x01\x02")
                .bytes(&[version, UNIX, version, 0])
                .u16(file.flags)
                .u16(file.method)
                .u16(file.time)
                .u16(file.date)
                .u32(file.crc)
                .u32(packed)
                .u32(size)
                .u16(two(file.name.len()))
                .u16(two(extra.0.len()))
                // no comment, the first disk, no internal attributes
                .u16(0)
                .u16(0)
                .u16(0)
                .u32(MODE)
                .u32(if far { u32::MAX } else { four(file.at) })
                .bytes(&file.name)
                .bytes(&extra.0);
            self.out.write_all(&line.0).map_err(unwritten)?;
        }
        let end_at = self.out.at;
        let size = end_at - start;
        let count = self.files.len();
        let mut end = Record::default();
        if count > FILES || start > LIMIT || size > LIMIT {
            end = end
                .bytes(b"PK\x06\x06")
                .u64(44)
                .u16(u16::from(ZIP64))
                .u16(u16::from(ZIP64))
                .u32(0)
                .u32(0)
                .u64(wide(count))
                .u64(wide(count))
                .u64(size)
                .u64(start)
                .bytes(b"PK\x06\x07")
                .u32(0)
                .u64(end_at)
                .u32(1);
        }
        let end = end
            .bytes(b"PK\x05\x06")
            .u16(0)
            .u16(0)
            .u16(two(count))
            .u16(two(count))
            .u32(four(size))
            .u32(four(start))
            .u16(0);
        self.out.write_all(&end.0).map_err(unwritten)?;
        self.out.flush().map_err(unwritten)?;
        Ok(self.out.to)
    }
}

#[cfg(test)]
#[path = "../../tests/unit/zip.rs"]
mod tests;
