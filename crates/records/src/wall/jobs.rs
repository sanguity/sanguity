//! The other work a reader is given: a zip unpacked, an export written again without its cycle records, a photo taken
//! without its notes, and an export's own Only me items read. Each is a plain function here, which a phone calls in a
//! process of its own; on a server [`run_job`](super::run_job) has a child do it.

use std::fmt;
use std::io::{self, Write};
use std::ops::ControlFlow;

use pycompat::json::{NonFinite, Value};
use pycompat::text::{is_space, lower, split};

use super::WallError;
use crate::Edition;
use crate::import::apple::AppleRefusal;
use crate::import::apple::rewrite::{RewriteError, without};
use crate::import::apple::starts_as_export;
use crate::import::own::OwnRefusal;
use crate::import::said::is_direction;
use crate::import::{Budget, Limits, Open, Refusal, Stop, ZipLimits};
use crate::read::json::{Counted, Floats, load};
use crate::read::photo::{Removed, taken};
use crate::read::picture;
use crate::read::xml::Attrs;
use crate::read::zip::{Archive, Entry, Kind, RATIO_FROM, ZipError, unpacks_too_far, upload_path};
use crate::watch::cycle::left_out_of_export;

/// The largest picture that is looked at
pub const MAX_PICTURE: u64 = 64 << 20;

/// A zip of an upload and the rules it is unpacked by
#[derive(Clone)]
pub struct Unpack {
    /// The zip's path in the upload, as a refusal names it
    pub name: String,
    /// The folder its files go into: "" for the top, or a path that ends in `/`
    pub into: String,
    pub edition: Edition,
    /// How many files the upload can still take, and how many bytes
    pub most_files: u64,
    pub most_bytes: u64,
    /// The most bytes of one file
    pub most_file: u64,
    /// How many times its packed size one file may be
    pub most_ratio: u32,
    /// What an upload holds at most, as a refusal says it: files, and bytes
    pub files_allowed: u64,
    pub bytes_allowed: u64,
}

/// A piece of one unpacked file
#[derive(PartialEq, Eq)]
pub struct Piece {
    /// The file's path in the upload
    pub name: String,
    /// Whether a file begins here: its first piece holds no bytes
    pub starts: bool,
    pub bytes: Vec<u8>,
}

/// An export written again without some of its records
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Rewritten {
    /// How many were left out
    pub dropped: u64,
}

/// What a file is looked at for
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Look {
    /// A PDF's pages, counted
    Pages,
    /// A picture without its notes
    Picture,
}

/// What was seen
#[derive(PartialEq, Eq)]
pub enum Looked {
    Pages(u64),
    /// A photo without its metadata, the kind of picture it is, and what was taken out of it
    Picture {
        data: Vec<u8>,
        kind: picture::Kind,
        removed: Vec<Removed>,
    },
}

/// A job for the reader, on one file
#[derive(Debug, Clone)]
pub enum Work {
    /// A zip unpacked
    Unpack(Unpack),
    /// An Apple Health export without the records that are never kept and, where cycle tracking is off, without its
    /// cycle records
    WithoutCycle {
        tracking: bool,
    },
    Look(Look),
    /// An export's own Only me visit prep items
    OnlyMe,
}

/// What a job gave
#[derive(PartialEq)]
pub enum WorkDone {
    /// Its files came as [`Sent::Piece`]s
    Unpacked,
    /// The copy came as [`Sent::Copy`]
    Rewritten(Rewritten),
    Looked(Looked),
    OnlyMe(Value),
}

/// What the caller is told while a job runs
#[derive(PartialEq, Eq)]
pub enum Sent {
    /// Nothing new: the moment to say whether the job goes on
    Waiting,
    Piece(Piece),
    /// The next bytes of the copy
    Copy(Vec<u8>),
}

/// A piece of one file, at the most
const PIECE: usize = 1 << 20;
/// The file an export keeps its account's own Only me items in, as a refusal names it
const ONLY_ME: &str = "prep/only-me.json";
/// A folder macOS puts into the zips it makes; nothing in it is a record
const FORKS: &str = "__MACOSX/";
/// The marks a name on a phone is told without, as it is told between two of them
const QUOTES: &str =
    "\"\u{201c}\u{201d}\u{201e}\u{201f}\u{ab}\u{bb}\u{ff02}\u{301d}\u{301e}\u{301f}";
/// The most characters of a name told on a phone
const TOLD: usize = 80;
/// The start of an export that is looked through for its root element
const HEAD: u64 = 1 << 20;

/// A place of this library that couldn't go on, without its words
fn crashed() -> WallError {
    WallError::Crashed { at: String::new() }
}

/// A name within a refusal: on a phone told apart from the app's own words, as anyone may have written it
pub fn told(name: &str, e: Edition) -> String {
    if e == Edition::Server {
        return name.to_owned();
    }
    let kept: String = name
        .chars()
        .filter(|&c| !QUOTES.contains(c) && !is_direction(c))
        .collect();
    let mut text = split(&kept).collect::<Vec<_>>().join(" ");
    if text.chars().nth(TOLD).is_some() {
        let short: String = text.chars().take(TOLD - 1).collect();
        text = format!("{}\u{2026}", short.trim_end_matches(is_space));
    }
    format!("\u{201c}{text}\u{201d}")
}

/// A number of bytes in words, to a tenth below ten of a unit, a half going to the even one
fn size_words(n: u64) -> String {
    for (unit, size) in [("GB", 1_u64 << 30), ("MB", 1 << 20), ("KB", 1 << 10)] {
        if n < size {
            continue;
        }
        let (n, size) = (u128::from(n), u128::from(size));
        let even = |n: u128| {
            let (whole, rest) = (n / size, n % size);
            whole + u128::from(2 * rest > size || (2 * rest == size && whole % 2 == 1))
        };
        return if n >= 10 * size || n % size == 0 {
            format!("{} {unit}", even(n))
        } else {
            let tenths = even(10 * n);
            format!("{}.{} {unit}", tenths / 10, tenths % 10)
        };
    }
    format!("{n} bytes")
}

/// Why a zip as a whole, or one of its files, couldn't be unpacked
fn broken(e: &ZipError, zip: &str, edition: Edition) -> WallError {
    match e {
        ZipError::ListsTooMuch => WallError::TooBig(format!(
            "{zip} lists far more files than an upload can hold, so it was refused."
        )),
        ZipError::Held(_) => WallError::Refused,
        ZipError::Open(_) => crashed(),
        _ if edition == Edition::Phone => WallError::Said(format!(
            "{zip} can't be unpacked. It may be incomplete: get it again, then add it. Nothing was saved."
        )),
        e => {
            let why = e.python_words().unwrap_or_default();
            WallError::Said(format!("{zip} can't be unpacked ({why})."))
        }
    }
}

/// One file of a zip on its way out, held to the upload's rules a piece at a time
struct Pieces<'a> {
    rules: &'a Unpack,
    entry: &'a Entry,
    /// The file's path in the upload, the zip's own name as a refusal tells it, and the zip's length
    name: &'a str,
    zip: &'a str,
    zip_size: u64,
    /// The bytes the upload could still take as this file began
    left: u64,
    held: Vec<u8>,
    given: u64,
    on: &'a mut dyn FnMut(Piece) -> ControlFlow<()>,
    stopped: Option<WallError>,
}

impl Pieces<'_> {
    fn send(&mut self, starts: bool, bytes: Vec<u8>) -> Result<(), WallError> {
        let piece = Piece {
            name: self.name.to_owned(),
            starts,
            bytes,
        };
        match (self.on)(piece) {
            ControlFlow::Continue(()) => Ok(()),
            ControlFlow::Break(()) => Err(WallError::Stopped),
        }
    }

    /// The piece held, once it is within every rule
    fn give(&mut self) -> Result<(), WallError> {
        if self.held.is_empty() {
            return Ok(());
        }
        let rules = self.rules;
        self.given = self
            .given
            .saturating_add(u64::try_from(self.held.len()).unwrap_or(u64::MAX));
        if self.given > rules.most_file.min(self.left) {
            let words = if rules.most_file <= self.left {
                format!("A file can be at most {}.", size_words(rules.most_file))
            } else {
                format!(
                    "An upload can hold at most {} altogether.",
                    size_words(rules.bytes_allowed)
                )
            };
            return Err(WallError::TooBig(words));
        }
        if unpacks_too_far(self.given, self.entry, self.zip_size, rules.most_ratio) {
            let first: String = self.entry.name.chars().take(200).collect();
            return Err(WallError::TooBig(format!(
                "{} unpacks to far more than its size (at {}): it looks like a zip bomb, so it was refused.",
                self.zip,
                told(&first, rules.edition)
            )));
        }
        let bytes = std::mem::take(&mut self.held);
        self.send(false, bytes)
    }
}

impl Write for Pieces<'_> {
    fn write(&mut self, data: &[u8]) -> io::Result<usize> {
        let n = data.len().min(PIECE.saturating_sub(self.held.len()));
        self.held
            .extend_from_slice(data.get(..n).unwrap_or_default());
        if self.held.len() >= PIECE
            && let Err(why) = self.give()
        {
            self.stopped = Some(why);
            return Err(io::Error::other("stopped"));
        }
        Ok(n)
    }

    fn flush(&mut self) -> io::Result<()> {
        Ok(())
    }
}

/// Unpacks a zip, a file's pieces at a time in the order of its list, by 0.4.2's rules and in its words. A zip inside
/// it is kept as a file. After an error what was given is to be dropped.
pub fn unpack(
    zip: &dyn Open,
    rules: &Unpack,
    on: &mut dyn FnMut(Piece) -> ControlFlow<()>,
) -> Result<(), WallError> {
    let named = told(&rules.name, rules.edition);
    let zip_size = zip.size().map_err(|_| crashed())?;
    let mut budget = Budget::new(Limits::default());
    // the sizes are held to the rules here, piece by piece and in their order; the list, by the reader of zips
    let limits = ZipLimits {
        ratio: u32::MAX,
        ratio_from: RATIO_FROM,
        file_bytes: u64::MAX,
        all_bytes: u64::MAX,
        ..Limits::default().zip
    };
    let archive =
        Archive::open(zip, &limits, &mut budget).map_err(|e| broken(&e, &named, rules.edition))?;
    let files = || {
        let entries = archive.entries().iter();
        entries.filter(|e| e.kind != Kind::Folder && !e.name.starts_with(FORKS))
    };
    let count = files().count();
    if count > 0 && u64::try_from(count).unwrap_or(u64::MAX) > rules.most_files {
        return Err(WallError::TooBig(format!(
            "{named} holds {count} files: more than an upload can hold ({} files).",
            rules.files_allowed
        )));
    }
    let mut left = rules.most_bytes;
    for entry in files() {
        let said = |words: String| Err(WallError::Said(words));
        if entry.kind == Kind::Link {
            let first: String = entry.name.chars().take(200).collect();
            return said(format!(
                "{named} holds a symbolic link ({}), which isn't allowed.",
                told(&first, rules.edition)
            ));
        }
        if !matches!(entry.method, 0 | 8 | 12) {
            return said(format!(
                "{named} is packed in a way Sanguity doesn't open: make it again as an ordinary zip."
            ));
        }
        if entry.encrypted {
            return said(format!(
                "{named} is password-protected. Upload it unprotected."
            ));
        }
        let path = |path: &str| {
            upload_path(path).map_err(|why| WallError::Said(format!("{named}: {}", why.said(path))))
        };
        let name = path(&format!("{}{}", rules.into, path(&entry.name)?))?;
        let mut out = Pieces {
            rules,
            entry,
            name: &name,
            zip: &named,
            zip_size,
            left,
            held: Vec::new(),
            given: 0,
            on: &mut *on,
            stopped: None,
        };
        out.send(true, Vec::new())?;
        let copied = archive.copy(entry, &mut out, u64::MAX);
        if let Some(why) = out.stopped.take() {
            return Err(why);
        }
        copied.map_err(|e| broken(&e, &named, rules.edition))?;
        out.give()?;
        left = left.saturating_sub(out.given);
    }
    Ok(())
}

/// Writes an Apple Health export to `to` without the records never kept and, unless `tracking`, without its cycle
/// records; every other byte as it was. One that doesn't start as such an export is refused. After an error what was
/// written is no copy.
pub fn without_cycle(
    xml: &dyn Open,
    tracking: bool,
    to: &mut dyn Write,
    b: &mut Budget,
) -> Result<Rewritten, RewriteError> {
    if !starts_as_export(xml, HEAD)? {
        return Err(Stop::from(Refusal::Apple(AppleRefusal::NotHealthData)).into());
    }
    let gone =
        |attrs: &Attrs| left_out_of_export(&lower(attrs.get("type").unwrap_or_default()), tracking);
    let dropped = without(xml, to, &gone, b)?;
    Ok(Rewritten { dropped })
}

/// A picture without its notes. A PDF's pages aren't counted here yet.
pub fn look(data: &[u8], ask: Look) -> Result<Looked, WallError> {
    match ask {
        Look::Pages => Err(crashed()),
        Look::Picture if u64::try_from(data.len()).unwrap_or(u64::MAX) > MAX_PICTURE => {
            Err(WallError::Refused)
        }
        Look::Picture => taken(data)
            .map(|taken| Looked::Picture {
                data: taken.data,
                kind: taken.kind,
                removed: taken.removed,
            })
            .map_err(|why| WallError::Said(why.said().to_owned())),
    }
}

/// An export's `prep/only-me.json`, read whole as any of its JSON is
pub fn only_me(file: &dyn Open) -> Result<Value, WallError> {
    let rel = ONLY_ME.to_owned();
    let read = load(
        &rel,
        file,
        NonFinite::LeaveOut,
        Floats::Plain,
        Counted::Alone,
        &mut Budget::new(Limits::default()),
    );
    match read {
        Ok(read) if read.left_out == 0 => Ok(read.value),
        Ok(_) => Err(WallError::Said(
            OwnRefusal::NotFinite { rel }.said(Edition::Server),
        )),
        Err(Stop::Refused(Refusal::OverLimit)) => Err(WallError::Refused),
        Err(Stop::Refused(why)) => Err(WallError::Said(why.said(Edition::Server))),
        Err(Stop::Unreadable) => Err(crashed()),
    }
}

/// The type's name only: names and bytes are a person's
impl fmt::Debug for Unpack {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Unpack")
    }
}

impl fmt::Debug for Piece {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Piece")
    }
}

impl fmt::Debug for Looked {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Looked")
    }
}

impl fmt::Debug for WorkDone {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("WorkDone")
    }
}

impl fmt::Debug for Sent {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Sent")
    }
}
