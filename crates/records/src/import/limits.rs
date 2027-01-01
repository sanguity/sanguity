//! What a read may take. The server still runs it in a limited process.

use super::{Refusal, Stop};
use crate::Edition;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Limits {
    /// Of one file
    pub file_bytes: u64,
    /// Cells of one file, counted as [`Limits::default`] says; an upload has [`UPLOAD_FILES`] times as many
    pub cells: u64,
    pub rows: u64,
    /// Memory held at once
    pub held_bytes: u64,
    pub answer_bytes: u64,
    /// What is held and the answer together
    pub total_bytes: u64,
    /// 0.4.2's estimate of what the JSON of one upload takes once loaded
    pub json_estimate: u64,
    /// Lists and objects inside one another
    pub json_depth: u32,
    /// 0.4.2's estimate of what one document's XML tree takes
    pub tree_estimate: u64,
    pub zip: ZipLimits,
    pub xml: XmlLimits,
    pub pdf: PdfLimits,
}

const MIB: u64 = 1024 * 1024;

/// Of a zip and of the upload it is in
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct ZipLimits {
    /// A file may unpack to this many times its packed size, past `ratio_from`
    pub ratio: u32,
    pub ratio_from: u64,
    /// Of the zip's own list of its files
    pub listing_bytes: u64,
    /// In that list, folders too
    pub entries: u64,
    /// Of one file, unpacked
    pub file_bytes: u64,
    /// Of all the upload's files, unpacked
    pub all_bytes: u64,
    pub files: u64,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct XmlLimits {
    pub depth: u32,
    /// In one element's list
    pub attributes: u64,
    pub name_bytes: u64,
    /// Namespace declarations in scope at once
    pub namespaces: u64,
    /// Bytes of their prefixes, and of each namespace once
    pub namespace_bytes: u64,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct PdfLimits {
    /// A PDF for text recognition, and its pages
    pub file_bytes: u64,
    pub pages: u32,
    /// A lab report, its pages and each page's characters
    pub report_bytes: u64,
    pub report_pages: u32,
    pub page_chars: u64,
    /// One stream, unpacked
    pub stream_bytes: u64,
    pub depth: u32,
    pub objects: u64,
}

/// What counts:
///
/// - `cells`: for each file, and [`UPLOAD_FILES`] times as many for a whole upload, which bounds the work of one of
///   many files (0.4.2 counts none: its time limit does that). Each cell of a file once, as the file is read, not again on each later pass over it. A loop that isn't over
///   the cells there are (columns times rows, a name against every spelling) is written as one pass, or counts each step:
///   the search for the row of column names counts a row's cells each time it reads it again, or one for each 16 bytes
///   looked through where that is more.
/// - `rows`: each row read with anything in its cells. A line with nothing on it, or only empty cells, is no row, and
///   nothing is kept of it; its cells are counted.
/// - `held_bytes`: all that is held at once beside the answer: the file's bytes and text, the row being read and the
///   table with its lists' spare room, the results and what is said.
/// - `answer_bytes`: what the answer takes: each text's block as often as the written answer holds it, [`RESULT_BYTES`]
///   for each result, [`DAY_BYTES`] for each day and [`SERIES_BYTES`] for each series, each counted before what it is
///   for is held. The texts aren't held over again, as the answer is made a part at a time from the results: counting
///   them bounds what is written. `labs::build` alone counts them.
/// - `total_bytes`: the two together, as the results are held for as long as the answer is.
///
/// `file_bytes` is 0.4.2's limit on a file. `cells` is what a file of that size can hold.
/// `total_bytes` keeps a read, its check and its answer written a part at a time inside the 1,536 MB of address space of
/// the server's child. The largest files 0.4.2 reads count up to about 640 MB (a new test in each row with a word for
/// its result; 64-bit figures, and a 32-bit build holds less for the same count). A file over a limit is refused in
/// words.
///
/// It doesn't bound a taker that makes the whole tree (`Data::node().into_value()`): that takes about 2.5 times the
/// count, which nothing holds, and would not fit the child for every file read here. A taker goes part by part.
impl Default for Limits {
    fn default() -> Limits {
        Limits {
            file_bytes: 50 * 1024 * 1024,
            cells: 52_428_801,
            rows: 2_000_000,
            held_bytes: 768 * 1024 * 1024,
            answer_bytes: 768 * 1024 * 1024,
            total_bytes: 768 * 1024 * 1024,
            json_estimate: 512 * MIB,
            json_depth: 100,
            tree_estimate: 320 * MIB,
            zip: ZipLimits {
                ratio: 200,
                ratio_from: MIB,
                listing_bytes: 32 * MIB,
                entries: 200_000,
                file_bytes: 4096 * MIB,
                all_bytes: 16_384 * MIB,
                files: 20_000,
            },
            xml: XmlLimits {
                depth: 1000,
                attributes: 100_000,
                name_bytes: 64 * 1024,
                namespaces: 100_000,
                namespace_bytes: 16 * MIB,
            },
            pdf: PdfLimits {
                file_bytes: 200 * MIB,
                pages: 20,
                report_bytes: 20 * MIB,
                report_pages: 40,
                page_chars: 200_000,
                stream_bytes: 256 * MIB,
                depth: 100,
                objects: 1_000_000,
            },
        }
    }
}

impl Limits {
    /// The defaults, and on a phone the smaller upload and the longer document it reads
    pub fn of(edition: Edition) -> Limits {
        let mut limits = Limits::default();
        if edition == Edition::Phone {
            limits.zip.file_bytes = 1000 * MIB;
            limits.zip.all_bytes = 2000 * MIB;
            limits.zip.files = 5000;
            limits.pdf.pages = 100;
        }
        limits
    }
}

/// [`Budget::estimate`] went past its number; the caller says it in words
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct OverEstimate;

/// What a result takes beside its texts and its row, as measured: its places among the events and in its series, what
/// building those takes, and its id in its day's detail while that is written
pub const RESULT_BYTES: usize = 200;

/// As [`RESULT_BYTES`], for a day's event: its places among the events
pub const DAY_BYTES: usize = 100;

/// As [`RESULT_BYTES`], for a series: what is kept of it, and the maps it is found through while the series are made,
/// just after they have grown
pub const SERIES_BYTES: usize = 1700;

/// The files' worth of [`Limits::cells`] an upload has
const UPLOAD_FILES: u64 = 20;

/// What has been taken so far of the limits. One is for one call of an importer: what a parse holds and answers, and its
/// rows, are never given back, so a second call with it has that much less.
#[derive(Debug)]
pub struct Budget {
    limits: Limits,
    /// Of the file being read
    cells: u64,
    /// Of the files before it
    cells_before: u64,
    rows: u64,
    held: u64,
    answer: u64,
    estimated: u64,
    /// What is held for the copies of the longest text
    copies: u64,
}

/// Adds `n` to what is taken, unless that goes past `most`
fn take(taken: &mut u64, n: usize, most: u64) -> Result<(), Stop> {
    let after = taken.saturating_add(u64::try_from(n).unwrap_or(u64::MAX));
    if after > most {
        return Err(Refusal::OverLimit.into());
    }
    *taken = after;
    Ok(())
}

impl Budget {
    pub fn new(limits: Limits) -> Budget {
        Budget {
            limits,
            cells: 0,
            cells_before: 0,
            rows: 0,
            held: 0,
            answer: 0,
            estimated: 0,
            copies: 0,
        }
    }

    pub fn limits(&self) -> Limits {
        self.limits
    }

    /// `n` cells looked at
    pub fn cells(&mut self, n: usize) -> Result<(), Stop> {
        let upload = self.limits.cells.saturating_mul(UPLOAD_FILES);
        let left = upload.saturating_sub(self.cells_before);
        take(&mut self.cells, n, self.limits.cells.min(left))
    }

    /// The cells counted from here are another file's
    pub fn next_file(&mut self) {
        self.cells_before = self.cells_before.saturating_add(self.cells);
        self.cells = 0;
    }

    pub fn row(&mut self) -> Result<(), Stop> {
        take(&mut self.rows, 1, self.limits.rows)
    }

    /// Counts the cells `work` looked at, done with a budget of its own, and `more` beside them
    pub(crate) fn charge(&mut self, work: &Budget, more: usize) -> Result<(), Stop> {
        let more = u64::try_from(more).unwrap_or(u64::MAX);
        let spent = work
            .cells_before
            .saturating_add(work.cells)
            .saturating_add(more);
        let upload = self.limits.cells.saturating_mul(UPLOAD_FILES);
        if self
            .cells_before
            .saturating_add(self.cells)
            .saturating_add(spent)
            > upload
        {
            return Err(Refusal::OverLimit.into());
        }
        self.cells_before = self.cells_before.saturating_add(spent);
        Ok(())
    }

    /// Memory taken, until released
    pub fn hold(&mut self, bytes: usize) -> Result<(), Stop> {
        let most = self.limits.total_bytes.saturating_sub(self.answer);
        take(&mut self.held, bytes, self.limits.held_bytes.min(most))
    }

    /// What is held now, for [`Budget::give_back`]
    pub(crate) fn held(&self) -> u64 {
        self.held
    }

    /// Releases all that was held since [`Budget::held`] said `held`
    pub(crate) fn give_back(&mut self, held: u64) {
        self.held = self.held.min(held);
    }

    /// Gives back `bytes` of what [`Budget::hold`] took. More than is held is a release made twice, or of what was never
    /// held: a debug build stops there, a release build holds nothing from then.
    pub fn release(&mut self, bytes: usize) {
        let bytes = u64::try_from(bytes).unwrap_or(u64::MAX);
        debug_assert!(bytes <= self.held, "released more than is held");
        self.uncount(bytes);
    }

    /// Takes `bytes` off what is held, to nothing at the least
    fn uncount(&mut self, bytes: u64) {
        self.held = self.held.saturating_sub(bytes);
    }

    /// Holds `bytes` for the copies made of a long text while records are made of it. They are made one record at a
    /// time, so only the most asked for counts, until [`Budget::copies_done`].
    pub(crate) fn copies(&mut self, bytes: usize) -> Result<(), Stop> {
        let more = u64::try_from(bytes)
            .unwrap_or(u64::MAX)
            .saturating_sub(self.copies);
        if more > 0 {
            self.hold(usize::try_from(more).unwrap_or(usize::MAX))?;
            self.copies = self.copies.saturating_add(more);
        }
        Ok(())
    }

    /// Gives back what [`Budget::copies`] holds
    pub(crate) fn copies_done(&mut self) {
        let copies = std::mem::take(&mut self.copies);
        self.uncount(copies);
    }

    /// `bytes` more of 0.4.2's estimate of what one upload's JSON takes, as against [`Limits::json_estimate`]
    pub fn estimate(&mut self, bytes: u64) -> Result<(), OverEstimate> {
        let after = self.estimated.saturating_add(bytes);
        if after > self.limits.json_estimate {
            return Err(OverEstimate);
        }
        self.estimated = after;
        Ok(())
    }

    /// `bytes` of that estimate for one file that is held to [`Limits::json_estimate`] by itself, outside the upload's
    /// count
    pub fn estimate_alone(&self, bytes: u64) -> Result<(), OverEstimate> {
        if bytes > self.limits.json_estimate {
            return Err(OverEstimate);
        }
        Ok(())
    }

    /// Bytes of the answer, counted as [`Limits`] says
    pub fn answer(&mut self, bytes: usize) -> Result<(), Stop> {
        let most = self.limits.total_bytes.saturating_sub(self.held);
        take(&mut self.answer, bytes, self.limits.answer_bytes.min(most))
    }
}

#[cfg(test)]
#[path = "../../tests/unit/limits.rs"]
mod tests;
