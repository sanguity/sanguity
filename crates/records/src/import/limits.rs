//! What a read may take. The server still runs it in a limited process.

use super::{Refusal, Stop};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Limits {
    /// Of one file
    pub file_bytes: u64,
    /// Cells, counted as [`Limits::default`] says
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
/// - `cells`: each cell of a file once, as the file is read, not again on each later pass over it. A loop that isn't over
///   the cells there are (columns times rows, a name against every spelling) is written as one pass, or counts each step.
/// - `rows`: each row read with anything in its cells. A line with nothing on it, or only empty cells, is no row, and
///   nothing is kept of it; its cells are counted.
/// - `answer_bytes`: the length of each text as often as the answer holds it, [`RESULT_BYTES`] for each result,
///   [`DAY_BYTES`] for each day and [`SERIES_BYTES`] for each series, each counted before it is held. `labs::build` alone
///   counts them.
///
/// `file_bytes` is 0.4.2's limit on a file. `cells` is what a file of that size can hold, as 0.4.2 counts none. The
/// others are first values, to be set from the recording of the largest files 0.4.2 reads. Its limit on an answer is
/// 64 MiB as pickled, where a text repeated in a row is written once; counted as here the same answer comes to about one
/// and a half times that.
impl Default for Limits {
    fn default() -> Limits {
        Limits {
            file_bytes: 50 * 1024 * 1024,
            cells: 52_428_801,
            rows: 2_000_000,
            held_bytes: 768 * 1024 * 1024,
            answer_bytes: 128 * 1024 * 1024,
            total_bytes: u64::MAX,
        }
    }
}

/// The bytes of the answer a result takes beside its texts: a first value, to be set with the limits
pub const RESULT_BYTES: usize = 200;

/// As [`RESULT_BYTES`], for a day's event and its details
pub const DAY_BYTES: usize = 200;

/// As [`RESULT_BYTES`], for a series
pub const SERIES_BYTES: usize = 200;

/// What has been taken so far of the limits
#[derive(Debug)]
pub struct Budget {
    limits: Limits,
    cells: u64,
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
        take(&mut self.cells, n, self.limits.cells)
    }

    /// The cells counted from here are another file's
    pub fn next_file(&mut self) {}

    pub fn row(&mut self) -> Result<(), Stop> {
        take(&mut self.rows, 1, self.limits.rows)
    }

    /// Memory taken, until released
    pub fn hold(&mut self, bytes: usize) -> Result<(), Stop> {
        take(&mut self.held, bytes, self.limits.held_bytes)
    }

    /// What is held now, for [`Budget::give_back`]
    pub(crate) fn held(&self) -> u64 {
        self.held
    }

    /// Releases all that was held since [`Budget::held`] said `held`
    pub(crate) fn give_back(&mut self, held: u64) {
        self.held = self.held.min(held);
    }

    pub fn release(&mut self, bytes: usize) {
        let bytes = u64::try_from(bytes).unwrap_or(u64::MAX);
        self.held = self.held.saturating_sub(bytes);
    }

    /// Bytes of the answer, counted as [`Limits`] says
    pub fn answer(&mut self, bytes: usize) -> Result<(), Stop> {
        take(&mut self.answer, bytes, self.limits.answer_bytes)
    }
}
