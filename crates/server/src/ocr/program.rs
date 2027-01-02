//! Tesseract, run with limits of its own, and the word `limit`

use std::ffi::OsString;
use std::process::ExitCode;
use std::sync::Arc;
use std::time::Instant;

/// The time that goes by, asked of no one else
pub type Ticks = Arc<dyn Fn() -> Instant + Send + Sync>;

/// How long a caller waits
pub struct Turn<'a> {
    pub until: Instant,
    pub ticks: &'a Ticks,
    /// Asked at least every 50 ms while a run goes on: true ends it
    pub stop: &'a dyn Fn() -> bool,
}

impl Turn<'_> {
    /// Whether its time is over or its caller has given up
    pub fn over(&self) -> bool {
        (self.ticks)() >= self.until || (self.stop)()
    }
}

/// The program as it was found
pub struct Tesseract;

/// `sanguity limit`
pub fn limit(_arguments: &[OsString]) -> ExitCode {
    ExitCode::FAILURE
}
