//! What a read may take. The server still runs it in a limited process.

use super::{Refusal, Stop};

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
        }
    }
}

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
        self.held = self.held.saturating_sub(bytes);
    }

    /// Bytes of the answer, counted as [`Limits`] says
    pub fn answer(&mut self, bytes: usize) -> Result<(), Stop> {
        let most = self.limits.total_bytes.saturating_sub(self.held);
        take(&mut self.answer, bytes, self.limits.answer_bytes.min(most))
    }
}
