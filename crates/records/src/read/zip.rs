//! A zip's list of files, and each file of it, read as 0.4.2 reads one with Python's `zipfile`: every entry of the list
//! in its order, names given twice too, old names as code page 437, each file held to its check sum. What is taken of
//! the file, of memory and of work stays in proportion to its size and inside [`ZipLimits`].

mod refusal;

pub use refusal::ZipRefusal;

use std::cell::Cell;
use std::fmt;
use std::io::{ErrorKind, Write};

use pycompat::codec::DecodeError;

use crate::import::{Budget, Open, OpenError, Stop, ZipLimits};

/// A file that unpacks to no more than this is never held to the ratio
const RATIO_FROM: u64 = 1 << 20;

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
}

/// An open zip
pub struct Archive<'a> {
    file: &'a dyn Open,
    limits: ZipLimits,
    entries: Vec<Entry>,
    held: usize,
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

/// A path as an upload takes one, or why it takes it not: a relative path with `/` between its parts, in Unicode's
/// composed form. The reasons are asked in 0.4.2's order.
pub fn upload_path(_path: &str) -> Result<String, PathRefusal> {
    Err(PathRefusal::NoName)
}

/// [`upload_path`] without its reason
pub fn clean_path(path: &str) -> Option<String> {
    upload_path(path).ok()
}

/// Whether `n` bytes unpacked so far from `entry`, in a zip of `zip` bytes, are too many for its size
pub fn unpacks_too_far(n: u64, entry: &Entry, zip: u64, ratio: u32) -> bool {
    let _ = (n, entry, zip, ratio);
    false
}

impl<'a> Archive<'a> {
    /// Reads the list of files. What the entries take is held in `budget`; [`Archive::held`] says how much.
    pub fn open(
        file: &'a dyn Open,
        limits: &ZipLimits,
        budget: &mut Budget,
    ) -> Result<Archive<'a>, ZipError> {
        let _ = (file, limits, budget);
        Err(ZipError::NotAZip)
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

    /// One file, of `most` bytes at the most
    pub fn read(&self, entry: &Entry, most: u64) -> Result<Vec<u8>, ZipError> {
        let _ = (entry, most, self.file, self.limits, RATIO_FROM);
        Err(ZipError::NotAZip)
    }

    /// One file of `most` bytes at the most into `out`, a piece at a time. After an error `out` holds a part of it.
    pub fn copy(&self, entry: &Entry, out: &mut dyn Write, most: u64) -> Result<(), ZipError> {
        let _ = (entry, out, most);
        Err(ZipError::NotAZip)
    }
}

impl ZipError {
    /// `str()` of the exception Python raises here; none for what only this reader holds a zip to
    pub fn python_words(&self) -> Option<String> {
        None
    }

    /// The name of that exception's type
    pub fn python_type(&self) -> Option<&'static str> {
        None
    }

    pub fn name(&self) -> &'static str {
        "zip"
    }
}

impl fmt::Debug for ZipError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(self.name())
    }
}

/// The kind and the sizes, not the name
impl fmt::Debug for Entry {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Entry")
    }
}
