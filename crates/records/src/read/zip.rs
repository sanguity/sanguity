//! A zip's list of files, and each file of it, read as 0.4.2 reads one with Python's `zipfile`: every entry of the list
//! in its order, names given twice too, old names as code page 437, each file held to its check sum. What is taken of
//! the file, of memory and of work stays in proportion to its size and inside [`ZipLimits`].

mod refusal;

pub use refusal::ZipRefusal;

use std::cell::Cell;
use std::fmt;
use std::io::{ErrorKind, Write};

use flate2::{Decompress, FlushDecompress, Status};
use pycompat::codec::{DecodeError, utf8_sig};
use pycompat::repr::repr;
use pycompat::text::{nfc, strip};

use crate::import::{Budget, Open, OpenError, Refusal, Stop, ZipLimits};

/// A file that unpacks to no more than this is never held to the ratio
pub(crate) const RATIO_FROM: u64 = 1 << 20;

/// The lengths of the records of a zip, each without what follows it
const END: usize = 22;
const LOCATOR64: usize = 20;
const END64: usize = 56;
const LISTED: usize = 46;
const HEADER: usize = 30;
/// A comment after the end record is no longer than this
const COMMENT: u64 = 0xFFFF;
/// The newest version of the format `zipfile` reads, times ten
const NEWEST: u8 = 63;
/// A piece of a file, packed or unpacked
const PIECE: u64 = 64 * 1024;

/// The flags of an entry
const ENCRYPTED: u16 = 1;
const PATCHED: u16 = 1 << 5;
const STRONG: u16 = 1 << 6;
const UTF8: u16 = 1 << 11;

/// The bytes from 0x80 of code page 437, in which a name not marked as UTF-8 is written
const CP437: &str = "ÇüéâäàåçêëèïîìÄÅÉæÆôöòûùÿÖÜ¢£¥₧ƒáíóúñÑªº¿⌐¬½¼¡«»░▒▓│┤╡╢╖╕╣║╗╝╜╛┐└┴┬├─┼╞╟╚╔╩╦╠═╬╧╨╤╥╙╘╒╓╫╪┘┌█▄▌▐▀\
                     αßΓπΣσµτΦΘΩδ∞φε∩≡±≥≤⌠⌡÷≈°∙·√ⁿ²■\u{a0}";

/// Why a zip, or a file of one, isn't read
#[derive(Clone, PartialEq)]
pub enum ZipError {
    NotAZip,
    Disks,
    Locator64,
    NoRecord64,
    Record64,
    DirectoryOffset,
    ShortDirectory,
    DirectoryMagic,
    /// The version of the format an entry needs, times ten
    Version(u8),
    Extra {
        tag: u16,
        size: u16,
    },
    /// The field the zip64 extra lacks
    Extra64(&'static str),
    UnicodePath,
    UnicodePathUtf8,
    NameNotUtf8(DecodeError),
    ShortHeader,
    HeaderMagic,
    PatchedData,
    StrongEncryption,
    /// The name in the directory, and the other one before the file
    NamesDiffer {
        directory: String,
        header: Vec<u8>,
    },
    /// An entry that runs into the next, named
    Overlapped(String),
    Encrypted(String),
    OtherPacking,
    DataEnds,
    BadCrc(String),
    Deflate,
    Bzip2,
    Seek,
    /// The list is longer than [`ZipLimits`] lets one be
    ListsTooMuch,
    /// One file is longer than asked for, or than [`ZipLimits::file_bytes`]
    TooMuch,
    /// The files read are more than the zip may unpack to
    TooMuchInAll,
    /// A file unpacks to more times its packed size than [`ZipLimits::ratio`]
    TooFar,
    Held(Stop),
    Open(OpenError),
    Write(ErrorKind),
}

/// What an entry is
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Kind {
    File,
    Folder,
    /// A symbolic link
    Link,
}

/// One line of a zip's list
pub struct Entry {
    pub name: String,
    /// The name as a path that stays inside the folder it is unpacked into; none for one that doesn't, and for a link
    pub clean: Option<String>,
    /// Unpacked and packed, as the list says
    pub size: u64,
    pub packed: u64,
    pub kind: Kind,
    /// The way it is packed, by the format's number
    pub method: u16,
    pub encrypted: bool,
    flags: u16,
    crc: u32,
    /// Where the file's own header is, and where the next one or the list begins; before the file when negative
    at: i128,
    end: i128,
    /// The name as the list has it, where that is not `name`
    written: Option<String>,
    /// How far it has been read: bytes of its header's name and packed bytes taken, and unpacked bytes given
    taken: Cell<u64>,
    given: Cell<u64>,
}

/// An open zip
pub struct Archive<'a> {
    file: &'a dyn Open,
    limits: ZipLimits,
    entries: Vec<Entry>,
    held: usize,
    /// The zip's own length
    len: u64,
    /// What its files may unpack to, all together
    most_unpacked: u64,
    /// Of all the files read, each counted once
    taken: Cell<u64>,
    unpacked: Cell<u64>,
}

/// Why a path isn't one an upload takes: one for each sentence 0.4.2 has of it
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum PathRefusal {
    /// Nothing that names a file
    NoName,
    /// A backslash or a control character
    Character,
    /// From the top, or with a drive's letter
    NotRelative,
    /// `..`
    GoesUp,
    TooLong,
}

impl PathRefusal {
    /// The sentence 0.4.2 has of `path`
    pub fn said(self, path: &str) -> String {
        // as it was given where a character of it isn't allowed, else in the composed form the later rules read
        let composed = match self {
            PathRefusal::NoName | PathRefusal::Character => path.to_owned(),
            _ => nfc(path),
        };
        let first: String = composed.chars().take(200).collect();
        let named = repr(&first);
        match self {
            PathRefusal::NoName => "A file needs a name.".to_owned(),
            PathRefusal::Character => {
                format!("Not allowed in a file name: a backslash or a control character ({named}).")
            }
            PathRefusal::NotRelative => format!("Only relative paths can be uploaded ({named})."),
            PathRefusal::GoesUp => format!("A path can't go up a folder with .. ({named})."),
            PathRefusal::TooLong => format!("That path is too long ({named})."),
        }
    }
}

/// A path as an upload takes one, or why it takes it not: a relative path with `/` between its parts, in Unicode's
/// composed form. The reasons are asked in 0.4.2's order.
pub fn upload_path(path: &str) -> Result<String, PathRefusal> {
    if strip(path).is_empty() {
        return Err(PathRefusal::NoName);
    }
    if path.contains(|c: char| c == '\\' || c < ' ' || c == '\u{7f}') {
        return Err(PathRefusal::Character);
    }
    let path = nfc(path);
    let drive = matches!(path.as_bytes(), [letter, b':', ..] if letter.is_ascii_alphabetic());
    if path.starts_with('/') || drive {
        return Err(PathRefusal::NotRelative);
    }
    let parts: Vec<&str> = path
        .split('/')
        .filter(|p| !matches!(*p, "" | "."))
        .collect();
    if parts.is_empty() {
        return Err(PathRefusal::NoName);
    }
    if parts.contains(&"..") {
        return Err(PathRefusal::GoesUp);
    }
    if path.chars().count() > 1024 || parts.len() > 32 || parts.iter().any(|p| p.len() > 255) {
        return Err(PathRefusal::TooLong);
    }
    Ok(parts.join("/"))
}

/// [`upload_path`] without its reason
pub fn clean_path(path: &str) -> Option<String> {
    upload_path(path).ok()
}

/// Whether `n` bytes unpacked so far from `entry`, in a zip of `zip` bytes, are too many for its size
pub fn unpacks_too_far(n: u64, entry: &Entry, zip: u64, ratio: u32) -> bool {
    too_far(n, entry.packed.min(zip), ratio, RATIO_FROM)
}

fn too_far(n: u64, packed: u64, ratio: u32, from: u64) -> bool {
    n > from && n > u64::from(ratio).saturating_mul(packed.max(1))
}

fn wide(n: usize) -> u64 {
    u64::try_from(n).unwrap_or(u64::MAX)
}

/// `n`, or [`PIECE`] where that is less
fn piece(n: u64) -> usize {
    usize::try_from(n.min(PIECE)).unwrap_or(usize::MAX)
}

/// The numbers of a record, one after another. A record is read whole before it is taken apart, so nothing is missing.
struct Fields<'a>(&'a [u8]);

impl<'a> Fields<'a> {
    /// The next `n` bytes, or what there is of them
    fn bytes(&mut self, n: usize) -> &'a [u8] {
        let (first, rest) = self.0.split_at(n.min(self.0.len()));
        self.0 = rest;
        first
    }

    fn array<const N: usize>(&mut self) -> [u8; N] {
        self.bytes(N).try_into().unwrap_or([0; N])
    }

    fn u8(&mut self) -> u8 {
        u8::from_le_bytes(self.array())
    }

    fn u16(&mut self) -> u16 {
        u16::from_le_bytes(self.array())
    }

    fn u32(&mut self) -> u32 {
        u32::from_le_bytes(self.array())
    }

    fn u64(&mut self) -> u64 {
        u64::from_le_bytes(self.array())
    }
}

/// `n`, or as many bytes as a file of `len` has from `at`
fn within(len: u64, at: u64, n: u64) -> usize {
    usize::try_from(len.saturating_sub(at).min(n)).unwrap_or(usize::MAX)
}

/// `n` bytes from `at`, or as many as a file of `len` bytes has; nothing is asked for past its end
fn read_up_to(file: &dyn Open, len: u64, at: u64, n: usize) -> Result<Vec<u8>, ZipError> {
    let n = within(len, at, wide(n));
    let mut out = vec![0; n];
    let mut have = 0;
    while let Some(rest) = out.get_mut(have..).filter(|rest| !rest.is_empty()) {
        let got = file
            .read_at(at.saturating_add(wide(have)), rest)
            .map_err(ZipError::Open)?;
        if got == 0 {
            break;
        }
        have = have.saturating_add(got);
    }
    out.truncate(have);
    Ok(out)
}

/// What the end of a zip says of its list
struct End {
    entries: u64,
    size: u64,
    offset: u64,
    /// Where the record that says it is
    at: u64,
}

/// The end record of a file of `len` bytes, found where `zipfile` looks for it
fn end_record(file: &dyn Open, len: u64) -> Result<Option<End>, ZipError> {
    let Some(last) = len.checked_sub(wide(END)) else {
        return Ok(None);
    };
    let tail = read_up_to(file, len, last, END)?;
    let (at, record) = if tail.starts_with(b"PK\x05\x06") && tail.ends_with(b"\0\0") {
        (last, tail)
    } else {
        let from = last.saturating_sub(COMMENT);
        let window = read_up_to(file, len, from, usize::MAX)?;
        let found = window.windows(4).rposition(|w| w == b"PK\x05\x06");
        let Some((found, record)) = found.and_then(|i| Some((i, window.get(i..)?.get(..END)?)))
        else {
            return Ok(None);
        };
        (from.saturating_add(wide(found)), record.to_vec())
    };
    let mut f = Fields(&record);
    f.bytes(10);
    let end = End {
        entries: u64::from(f.u16()),
        size: u64::from(f.u32()),
        offset: u64::from(f.u32()),
        at,
    };
    end_record64(file, len, end).map(Some)
}

/// `end`, or what the zip64 record before it says instead
fn end_record64(file: &dyn Open, len: u64, end: End) -> Result<End, ZipError> {
    let Some(locator_at) = end.at.checked_sub(wide(LOCATOR64)) else {
        return Ok(end);
    };
    let locator = read_up_to(file, len, locator_at, LOCATOR64)?;
    let mut f = Fields(&locator);
    if f.bytes(4) != b"PK\x06\x07" {
        return Ok(end);
    }
    let disk = f.u32();
    let said_at = f.u64();
    if disk != 0 || f.u32() > 1 {
        return Err(ZipError::Disks);
    }
    let before = locator_at.checked_sub(wide(END64));
    let Some(before) = before.filter(|before| said_at <= *before) else {
        return Err(ZipError::Locator64);
    };
    let mut extra = before - said_at;
    let mut record = read_up_to(file, len, said_at, END64)?;
    if !record.starts_with(b"PK\x06\x06") && said_at != before {
        extra = 0;
        record = read_up_to(file, len, before, END64)?;
    }
    if !record.starts_with(b"PK\x06\x06") {
        return Err(ZipError::NoRecord64);
    }
    let mut f = Fields(&record);
    f.bytes(4);
    let length = f.u64();
    f.bytes(20);
    let entries = f.u64();
    let size = f.u64();
    let offset = f.u64();
    let follows = offset.checked_add(size) == Some(said_at);
    if !follows || length.checked_add(12) != wide(END64).checked_add(extra) {
        return Err(ZipError::Record64);
    }
    Ok(End {
        entries,
        size,
        offset,
        at: before - extra,
    })
}

/// A name in the encoding its flags say
fn decode(bytes: &[u8], flags: u16) -> Result<String, ZipError> {
    if flags & UTF8 != 0 {
        return match std::str::from_utf8(bytes) {
            Ok(text) => Ok(text.to_owned()),
            // a mark put before it, which alone is taken off again, so that the words count from the name's start
            Err(_) => match utf8_sig(&[b"\xef\xbb\xbf", bytes].concat()) {
                Ok(text) => Ok(text.to_owned()),
                Err(e) => Err(ZipError::NameNotUtf8(e)),
            },
        };
    }
    if bytes.is_ascii() {
        return Ok(bytes.iter().map(|&b| char::from(b)).collect());
    }
    let page: Vec<char> = CP437.chars().collect();
    Ok(bytes
        .iter()
        .map(|&b| {
            b.checked_sub(0x80)
                .and_then(|high| page.get(usize::from(high)).copied())
                .unwrap_or(char::from(b))
        })
        .collect())
}

/// A name as far as its first NUL
fn cut(name: &str) -> &str {
    name.split('\0').next().unwrap_or_default()
}

/// What an entry's extra fields change: the sizes and the place too large for the list, and the name in UTF-8
fn extra_fields(
    mut extra: &[u8],
    raw_name: &[u8],
    entry: &mut Entry,
    at: &mut u64,
) -> Result<(), ZipError> {
    // of the name as written, once: there can be thousands of fields that ask for it
    let mut check = None;
    while extra.len() >= 4 {
        let mut f = Fields(extra);
        let (tag, size) = (f.u16(), f.u16());
        let data = f.bytes(usize::from(size));
        if data.len() < usize::from(size) {
            return Err(ZipError::Extra { tag, size });
        }
        let mut d = Fields(data);
        if tag == 1 {
            let mut next = |field: &'static str| match d.0.len() {
                0..8 => Err(ZipError::Extra64(field)),
                _ => Ok(d.u64()),
            };
            if entry.size == u64::MAX || entry.size == u64::from(u32::MAX) {
                entry.size = next("File size")?;
            }
            if entry.packed == u64::from(u32::MAX) {
                entry.packed = next("Compress size")?;
            }
            if *at == u64::from(u32::MAX) {
                *at = next("Header offset")?;
            }
        } else if tag == 0x7075 {
            if data.len() < 5 {
                return Err(ZipError::UnicodePath);
            }
            if d.u8() == 1 && d.u32() == *check.get_or_insert_with(|| crc32fast::hash(raw_name)) {
                let Ok(name) = std::str::from_utf8(d.0) else {
                    return Err(ZipError::UnicodePathUtf8);
                };
                if !name.is_empty() {
                    entry.name = cut(name).to_owned();
                }
            }
        }
        extra = f.0;
    }
    Ok(())
}

/// The entry at the front of `list`, and where its file's header is said to be
fn listed(list: &mut Fields) -> Result<(Entry, u64), ZipError> {
    let record = list.bytes(LISTED);
    if record.len() < LISTED {
        return Err(ZipError::ShortDirectory);
    }
    let mut f = Fields(record);
    if f.bytes(4) != b"PK\x01\x02" {
        return Err(ZipError::DirectoryMagic);
    }
    f.bytes(2);
    let version = f.u8();
    f.u8();
    let flags = f.u16();
    let method = f.u16();
    f.bytes(4);
    let crc = f.u32();
    let packed = u64::from(f.u32());
    let size = u64::from(f.u32());
    let (name_len, extra_len, comment_len) = (f.u16(), f.u16(), f.u16());
    f.bytes(4);
    let attributes = f.u32();
    let mut at = u64::from(f.u32());
    let raw_name = list.bytes(usize::from(name_len));
    let written = decode(raw_name, flags)?;
    let extra = list.bytes(usize::from(extra_len));
    list.bytes(usize::from(comment_len));
    if version > NEWEST {
        return Err(ZipError::Version(version));
    }
    let mut entry = Entry {
        name: cut(&written).to_owned(),
        clean: None,
        size,
        packed,
        kind: Kind::File,
        method,
        encrypted: flags & ENCRYPTED != 0,
        flags,
        crc,
        at: 0,
        end: 0,
        written: None,
        taken: Cell::new(0),
        given: Cell::new(0),
    };
    extra_fields(extra, raw_name, &mut entry, &mut at)?;
    let link = (attributes >> 16) & 0o170_000 == 0o120_000;
    entry.kind = if entry.name.ends_with('/') {
        Kind::Folder
    } else if link {
        Kind::Link
    } else {
        Kind::File
    };
    entry.clean = (!link).then(|| clean_path(&entry.name)).flatten();
    entry.written = (written != entry.name).then_some(written);
    Ok((entry, at))
}

/// How many entries a list has, counted only as far as one more than `most`
fn count(list: &[u8], most: u64) -> u64 {
    let mut f = Fields(list);
    let mut n = 0;
    while n <= most {
        let record = f.bytes(LISTED);
        if record.len() < LISTED || !record.starts_with(b"PK\x01\x02") {
            break;
        }
        let mut lengths = Fields(record);
        lengths.bytes(28);
        for _ in 0..3 {
            f.bytes(usize::from(lengths.u16()));
        }
        n += 1;
    }
    n
}

/// Holds `n` bytes, and adds them to `held`
fn hold(budget: &mut Budget, held: &mut usize, n: usize) -> Result<(), ZipError> {
    budget.hold(n).map_err(ZipError::Held)?;
    *held = held.saturating_add(n);
    Ok(())
}

/// The entries of a list of `size` bytes at `start`, what they take added to `held`
fn entries(
    list: &[u8],
    size: u64,
    shift: i128,
    limits: &ZipLimits,
    budget: &mut Budget,
    held: &mut usize,
) -> Result<Vec<Entry>, ZipError> {
    let n = count(list, limits.entries);
    if n > limits.entries {
        return Err(ZipError::ListsTooMuch);
    }
    let n = usize::try_from(n).unwrap_or(usize::MAX);
    hold(budget, held, n.saturating_mul(size_of::<Entry>()))?;
    let mut out = Vec::with_capacity(n);
    let mut f = Fields(list);
    // by what each record says its length is, which may be more than is there
    let mut total = 0;
    while total < size {
        let before = f.0.len();
        let (mut entry, at) = listed(&mut f)?;
        let mut lengths = Fields(
            list.get(list.len().saturating_sub(before)..)
                .unwrap_or_default(),
        );
        lengths.bytes(28);
        total += wide(LISTED);
        for _ in 0..3 {
            total += u64::from(lengths.u16());
        }
        entry.at = i128::from(at).saturating_add(shift);
        let texts = [
            Some(&entry.name),
            entry.clean.as_ref(),
            entry.written.as_ref(),
        ];
        let texts = texts.into_iter().flatten().map(String::capacity).sum();
        hold(budget, held, texts)?;
        out.push(entry);
    }
    Ok(out)
}

/// Gives each entry the place where the next one begins, the list beginning at `start`, and says how many places there
/// are
fn ends(entries: &mut [Entry], start: i128) -> u64 {
    let mut order: Vec<(i128, usize)> = entries.iter().map(|e| e.at).zip(0..).collect();
    order.sort_unstable();
    let mut end = start;
    let mut places = 0;
    let mut last = None;
    for &(at, i) in order.iter().rev() {
        if let Some(entry) = entries.get_mut(i) {
            entry.end = end;
        }
        end = at;
        places += u64::from(last != Some(at));
        last = Some(at);
    }
    places
}

/// How a file's bytes are unpacked
enum Codec {
    Stored,
    Deflate(Decompress),
    Bzip2(bzip2::Decompress),
}

impl Codec {
    /// Bytes of `input` taken, bytes of `out` made, and whether the stream has said it ends
    fn step(&mut self, input: &[u8], out: &mut [u8]) -> Result<(usize, usize, bool), ZipError> {
        let since = |now: u64, then: u64| usize::try_from(now - then).unwrap_or(usize::MAX);
        match self {
            Codec::Stored => {
                let n = input.len().min(out.len());
                out.iter_mut().zip(input).for_each(|(to, &b)| *to = b);
                Ok((n, n, false))
            }
            Codec::Deflate(d) => {
                let (read, made) = (d.total_in(), d.total_out());
                let status = d.decompress(input, out, FlushDecompress::None);
                let ended = status.map_err(|_| ZipError::Deflate)? == Status::StreamEnd;
                Ok((since(d.total_in(), read), since(d.total_out(), made), ended))
            }
            Codec::Bzip2(d) => {
                let (read, made) = (d.total_in(), d.total_out());
                let status = d.decompress(input, out);
                let ended = status.map_err(|_| ZipError::Bzip2)? == bzip2::Status::StreamEnd;
                Ok((since(d.total_in(), read), since(d.total_out(), made), ended))
            }
        }
    }
}

impl<'a> Archive<'a> {
    /// Reads the list of files. What the entries take is held in `budget`; [`Archive::held`] says how much.
    pub fn open(
        file: &'a dyn Open,
        limits: &ZipLimits,
        budget: &mut Budget,
    ) -> Result<Archive<'a>, ZipError> {
        let len = file.size().map_err(ZipError::Open)?;
        let end = end_record(file, len)?.ok_or(ZipError::NotAZip)?;
        if end.entries > limits.entries || end.size > limits.listing_bytes {
            return Err(ZipError::ListsTooMuch);
        }
        let start = end.at.checked_sub(end.size);
        let start = start.ok_or(ZipError::DirectoryOffset)?;
        // what stands before the zip moves every place in it
        let shift = i128::from(start) - i128::from(end.offset);
        let size = usize::try_from(end.size).map_err(|_| ZipError::ListsTooMuch)?;
        let mut listing = 0;
        hold(budget, &mut listing, size)?;
        let mut held = 0;
        // the list's own bytes are given back once it is read, or can't be
        let found = read_up_to(file, len, start, size)
            .and_then(|list| entries(&list, end.size, shift, limits, budget, &mut held));
        budget.release(listing);
        let mut entries = match found {
            Ok(entries) => entries,
            Err(e) => {
                budget.release(held);
                return Err(e);
            }
        };
        let places = ends(&mut entries, i128::from(start));
        // Every file of a zip that overlaps nothing is inside this. Entries that name one place add nothing to it.
        let most_unpacked = u64::from(limits.ratio)
            .saturating_mul(len)
            .saturating_add(limits.ratio_from.saturating_mul(places))
            .min(limits.all_bytes);
        Ok(Archive {
            file,
            limits: *limits,
            entries,
            held,
            len,
            most_unpacked,
            taken: Cell::new(0),
            unpacked: Cell::new(0),
        })
    }

    /// In the list's order
    pub fn entries(&self) -> &[Entry] {
        &self.entries
    }

    /// What of the budget the list holds, to give back once the archive is dropped
    pub fn held(&self) -> usize {
        self.held
    }

    /// Bytes unpacked so far, each file counted once: what the next zip of the same upload has that much less of
    pub fn unpacked(&self) -> u64 {
        self.unpacked.get()
    }

    /// One file, of `most` bytes at the most. The caller holds the answer's `capacity()` in its budget.
    ///
    /// A stream of very many tiny blocks gives nothing out and takes about a second for each MB, so a caller that has a
    /// deadline keeps it in its file's `read_at`.
    pub fn read(&self, entry: &Entry, most: u64) -> Result<Vec<u8>, ZipError> {
        let mut out = Vec::new();
        self.unpack(entry, most, &mut |piece| {
            let room = out.try_reserve(piece.len());
            room.map_err(|_| ZipError::Held(Refusal::OverLimit.into()))?;
            out.extend_from_slice(piece);
            Ok(())
        })?;
        Ok(out)
    }

    /// One file of `most` bytes at the most into `out`, a piece at a time. After an error `out` holds a part of it.
    ///
    /// A stream of very many tiny blocks gives nothing out and takes about a second for each MB, so a caller that has a
    /// deadline keeps it in its file's `read_at`.
    pub fn copy(&self, entry: &Entry, out: &mut dyn Write, most: u64) -> Result<(), ZipError> {
        self.unpack(entry, most, &mut |piece| {
            out.write_all(piece).map_err(|e| ZipError::Write(e.kind()))
        })
    }

    /// Where the packed bytes of `entry` begin, once its own header agrees with the list, and how long the name in that
    /// header is
    fn data(&self, entry: &Entry) -> Result<(u64, u64), ZipError> {
        if entry.at < 0 {
            return Err(ZipError::Seek);
        }
        let at = u64::try_from(entry.at).map_err(|_| ZipError::ShortHeader)?;
        let header = read_up_to(self.file, self.len, at, HEADER)?;
        if header.len() < HEADER {
            return Err(ZipError::ShortHeader);
        }
        let mut f = Fields(&header);
        if f.bytes(4) != b"PK\x03\x04" {
            return Err(ZipError::HeaderMagic);
        }
        f.bytes(2);
        let flags = f.u16();
        f.bytes(18);
        let (name_len, extra_len) = (f.u16(), f.u16());
        let name_at = at.saturating_add(wide(HEADER));
        let name = read_up_to(self.file, self.len, name_at, usize::from(name_len))?;
        self.count_taken(entry, wide(name.len()))?;
        if entry.flags & PATCHED != 0 {
            return Err(ZipError::PatchedData);
        }
        if entry.flags & STRONG != 0 {
            return Err(ZipError::StrongEncryption);
        }
        let listed = entry.written.as_ref().unwrap_or(&entry.name);
        if decode(&name, flags)? != *listed {
            return Err(ZipError::NamesDiffer {
                directory: listed.clone(),
                header: name,
            });
        }
        let data = name_at
            .saturating_add(wide(name.len()))
            .saturating_add(u64::from(extra_len));
        // two entries at one place are taken, as `zipfile` takes them
        if i128::from(data) + i128::from(entry.packed) > entry.end && entry.end != entry.at {
            return Err(ZipError::Overlapped(listed.clone()));
        }
        if entry.encrypted {
            return Err(ZipError::Encrypted(entry.name.clone()));
        }
        Ok((data, wide(name.len())))
    }

    /// Gives `sink` the file of `entry` a piece at a time, checked as it comes
    fn unpack(
        &self,
        entry: &Entry,
        most: u64,
        sink: &mut dyn FnMut(&[u8]) -> Result<(), ZipError>,
    ) -> Result<(), ZipError> {
        let (mut at, name) = self.data(entry)?;
        let mut codec = match entry.method {
            0 => Codec::Stored,
            8 => Codec::Deflate(Decompress::new(false)),
            12 => Codec::Bzip2(bzip2::Decompress::new(false)),
            _ => return Err(ZipError::OtherPacking),
        };
        let mut input = vec![0; piece(entry.packed)];
        // no smaller than the least `zipfile` asks for. It asks for more at once, so a stream's own check can be met there
        // and not here; the file's check sum is asked either way.
        let mut out = vec![0; piece(entry.size).max(4096)];
        let (mut from, mut to) = (0, 0);
        let (mut unread, mut left, mut n) = (entry.packed, entry.size, 0u64);
        let mut check = crc32fast::Hasher::new();
        loop {
            if from == to && unread > 0 {
                let ask = within(self.len, at, unread).min(input.len());
                let ask = input.get_mut(..ask).unwrap_or_default();
                // nothing to ask for is the file's end, as nothing given is
                let got = match ask.is_empty() {
                    true => 0,
                    false => self.file.read_at(at, ask).map_err(ZipError::Open)?,
                };
                if got == 0 {
                    return Err(ZipError::DataEnds);
                }
                (from, to) = (0, got);
                at = at.saturating_add(wide(got));
                unread = unread.saturating_sub(wide(got));
                self.count_taken(entry, name.saturating_add(entry.packed - unread))?;
            }
            let given = input.get(from..to).unwrap_or_default();
            let (taken, made, ended) = codec.step(given, &mut out)?;
            from = from.saturating_add(taken);
            let all_taken = from >= to && unread == 0;
            let done = ended || all_taken && (made == 0 || matches!(codec, Codec::Stored));
            if !done && taken == 0 && made == 0 && from < to {
                // a stream that takes nothing more and does not end
                return Err(match codec {
                    Codec::Bzip2(_) => ZipError::Bzip2,
                    _ => ZipError::Deflate,
                });
            }
            let mut got = out.get(..made).unwrap_or_default();
            if wide(got.len()) > left {
                got = got
                    .get(..usize::try_from(left).unwrap_or(0))
                    .unwrap_or_default();
            }
            left -= wide(got.len());
            n = n.saturating_add(wide(got.len()));
            check.update(got);
            let last = done || left == 0;
            // counted before the check sum is asked, as the work is done either way; the check sum's words are said first
            let counted = self.count_unpacked(entry, n, most);
            if last && check.clone().finalize() != entry.crc {
                return Err(ZipError::BadCrc(entry.name.clone()));
            }
            counted?;
            if !got.is_empty() {
                sink(got)?;
            }
            if last {
                return Ok(());
            }
        }
    }

    /// `n` bytes of `entry`, its header's name and its packed bytes, have been read. In a zip that overlaps nothing
    /// those of all the files together are fewer than its own, and twice that is let through.
    fn count_taken(&self, entry: &Entry, n: u64) -> Result<(), ZipError> {
        let more = n.saturating_sub(entry.taken.get());
        entry.taken.set(entry.taken.get().max(n));
        self.taken.set(self.taken.get().saturating_add(more));
        if self.taken.get() > self.len.saturating_mul(2) {
            let listed = entry.written.as_ref().unwrap_or(&entry.name);
            return Err(ZipError::Overlapped(listed.clone()));
        }
        Ok(())
    }

    /// `n` bytes of `entry` are unpacked, none of them yet given out
    fn count_unpacked(&self, entry: &Entry, n: u64, most: u64) -> Result<(), ZipError> {
        if n > most.min(self.limits.file_bytes) {
            return Err(ZipError::TooMuch);
        }
        let packed = entry.packed.min(self.len);
        if too_far(n, packed, self.limits.ratio, self.limits.ratio_from) {
            return Err(ZipError::TooFar);
        }
        let more = n.saturating_sub(entry.given.get());
        let all = self.unpacked.get().saturating_add(more);
        if all > self.most_unpacked {
            return Err(ZipError::TooMuchInAll);
        }
        entry.given.set(entry.given.get().max(n));
        self.unpacked.set(all);
        Ok(())
    }
}

impl ZipError {
    /// The type and `str()` of the exception Python raises here
    fn python(&self) -> Option<(&'static str, String)> {
        let bad = |words: &str| Some(("BadZipFile", words.to_owned()));
        let other = |kind, words: &str| Some((kind, words.to_owned()));
        let unsupported = |words| other("NotImplementedError", words);
        match self {
            ZipError::NotAZip => bad("File is not a zip file"),
            ZipError::Disks => bad("zipfiles that span multiple disks are not supported"),
            ZipError::Locator64 => bad("Corrupt zip64 end of central directory locator"),
            ZipError::NoRecord64 => bad("Zip64 end of central directory record not found"),
            ZipError::Record64 => bad("Corrupt zip64 end of central directory record"),
            ZipError::DirectoryOffset => bad("Bad offset for central directory"),
            ZipError::ShortDirectory => bad("Truncated central directory"),
            ZipError::DirectoryMagic => bad("Bad magic number for central directory"),
            ZipError::Version(v) => Some((
                "NotImplementedError",
                format!("zip file version {}.{}", v / 10, v % 10),
            )),
            ZipError::Extra { tag, size } => Some((
                "BadZipFile",
                format!("Corrupt extra field {tag:04x} (size={size})"),
            )),
            ZipError::Extra64(field) => Some((
                "BadZipFile",
                format!("Corrupt zip64 extra field. {field} not found."),
            )),
            ZipError::UnicodePath => bad("Corrupt unicode path extra field (0x7075)"),
            ZipError::UnicodePathUtf8 => {
                bad("Corrupt unicode path extra field (0x7075): invalid utf-8 bytes")
            }
            ZipError::NameNotUtf8(e) => other("UnicodeDecodeError", e.said()),
            ZipError::ShortHeader => bad("Truncated file header"),
            ZipError::HeaderMagic => bad("Bad magic number for file header"),
            ZipError::PatchedData => unsupported("compressed patched data (flag bit 5)"),
            ZipError::StrongEncryption => unsupported("strong encryption (flag bit 6)"),
            ZipError::NamesDiffer { directory, header } => Some((
                "BadZipFile",
                format!(
                    "File name in directory {} and header {} differ.",
                    repr(directory),
                    bytes_repr(header)
                ),
            )),
            ZipError::Overlapped(name) => Some((
                "BadZipFile",
                format!("Overlapped entries: {} (possible zip bomb)", repr(name)),
            )),
            ZipError::Encrypted(name) => Some((
                "RuntimeError",
                format!(
                    "File {} is encrypted, password required for extraction",
                    repr(name)
                ),
            )),
            ZipError::OtherPacking => unsupported("That compression method is not supported"),
            ZipError::DataEnds => other("EOFError", ""),
            ZipError::BadCrc(name) => {
                Some(("BadZipFile", format!("Bad CRC-32 for file {}", repr(name))))
            }
            // zlib's own reason after this is not known here
            ZipError::Deflate => other("error", "Error -3 while decompressing data"),
            ZipError::Bzip2 => other("OSError", "Invalid data stream"),
            ZipError::Seek => other("OSError", "[Errno 22] Invalid argument"),
            ZipError::ListsTooMuch
            | ZipError::TooMuch
            | ZipError::TooMuchInAll
            | ZipError::TooFar
            | ZipError::Held(_)
            | ZipError::Open(_)
            | ZipError::Write(_) => None,
        }
    }

    /// `str()` of the exception Python raises here; none for what only this reader holds a zip to
    pub fn python_words(&self) -> Option<String> {
        self.python().map(|(_, words)| words)
    }

    /// The name of that exception's type
    pub fn python_type(&self) -> Option<&'static str> {
        self.python().map(|(kind, _)| kind)
    }

    /// The kind alone, with nothing of the file
    pub fn name(&self) -> &'static str {
        match self {
            ZipError::NotAZip => "NotAZip",
            ZipError::Disks => "Disks",
            ZipError::Locator64 => "Locator64",
            ZipError::NoRecord64 => "NoRecord64",
            ZipError::Record64 => "Record64",
            ZipError::DirectoryOffset => "DirectoryOffset",
            ZipError::ShortDirectory => "ShortDirectory",
            ZipError::DirectoryMagic => "DirectoryMagic",
            ZipError::Version(_) => "Version",
            ZipError::Extra { .. } => "Extra",
            ZipError::Extra64(_) => "Extra64",
            ZipError::UnicodePath => "UnicodePath",
            ZipError::UnicodePathUtf8 => "UnicodePathUtf8",
            ZipError::NameNotUtf8(_) => "NameNotUtf8",
            ZipError::ShortHeader => "ShortHeader",
            ZipError::HeaderMagic => "HeaderMagic",
            ZipError::PatchedData => "PatchedData",
            ZipError::StrongEncryption => "StrongEncryption",
            ZipError::NamesDiffer { .. } => "NamesDiffer",
            ZipError::Overlapped(_) => "Overlapped",
            ZipError::Encrypted(_) => "Encrypted",
            ZipError::OtherPacking => "OtherPacking",
            ZipError::DataEnds => "DataEnds",
            ZipError::BadCrc(_) => "BadCrc",
            ZipError::Deflate => "Deflate",
            ZipError::Bzip2 => "Bzip2",
            ZipError::Seek => "Seek",
            ZipError::ListsTooMuch => "ListsTooMuch",
            ZipError::TooMuch => "TooMuch",
            ZipError::TooMuchInAll => "TooMuchInAll",
            ZipError::TooFar => "TooFar",
            ZipError::Held(_) => "Held",
            ZipError::Open(_) => "Open",
            ZipError::Write(_) => "Write",
        }
    }
}

/// Python's `repr()` of bytes
fn bytes_repr(bytes: &[u8]) -> String {
    let quote = if bytes.contains(&b'\'') && !bytes.contains(&b'"') {
        '"'
    } else {
        '\''
    };
    let mut out = format!("b{quote}");
    for &b in bytes {
        match b {
            b'\\' => out.push_str("\\\\"),
            b'\t' => out.push_str("\\t"),
            b'\n' => out.push_str("\\n"),
            b'\r' => out.push_str("\\r"),
            _ if char::from(b) == quote => {
                out.push('\\');
                out.push(quote);
            }
            b' '..=b'~' => out.push(char::from(b)),
            _ => out.push_str(&format!("\\x{b:02x}")),
        }
    }
    out.push(quote);
    out
}

impl fmt::Debug for ZipError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(self.name())
    }
}

/// Nothing of the entry is printed, only that it is one
impl fmt::Debug for Entry {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Entry")
    }
}
