//! Tesseract, run with limits of its own, and the word `limit`
//!
//! Tesseract is started as `sanguity limit MEMORY SECONDS TESSERACT ARGUMENTS...`: the program starts itself again, puts
//! the limits on itself and becomes Tesseract, so that they hold from Tesseract's first instruction. The picture goes to
//! its standard input and its answer comes from its standard output: nothing decrypted is written to disk. All it is
//! given besides is a folder of its own with a link to each language's file.

use std::ffi::OsString;
use std::path::PathBuf;
use std::process::ExitCode;
use std::sync::Arc;
use std::time::{Duration, Instant};

use super::languages::Code;
use super::picture::{Page, Words};

/// The time that goes by, asked of no one else
pub type Ticks = Arc<dyn Fn() -> Instant + Send + Sync>;

/// What one run may take
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Limits {
    /// Of its address space, in bytes
    pub memory: u64,
    /// Of processor time, in seconds
    pub processor: u64,
    /// From its start to its end
    pub time: Duration,
    /// Of its answer, in bytes
    pub answer: usize,
}

/// 0.4.2's: 1,536 MB, two minutes and 8 MB
impl Default for Limits {
    fn default() -> Limits {
        Limits {
            memory: 1536 << 20,
            processor: 120,
            time: Duration::from_secs(120),
            answer: 8 << 20,
        }
    }
}

/// Where everything is, as the start found it: nothing here looks at the environment
#[derive(Clone, Debug)]
pub struct Places {
    /// `SANGUITY_TESSERACT`, or "tesseract": a name to look for, a path, or "off"
    pub program: OsString,
    /// `PATH`, where there is one
    pub path: Option<OsString>,
    /// `SANGUITY_TESSDATA`: the folder with English's file
    pub english: PathBuf,
    /// The folder of the languages an admin added
    pub added: PathBuf,
    /// Where a run's folder is made
    pub temporary: PathBuf,
    /// This program itself
    pub own: PathBuf,
}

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

/// Why a page wasn't read
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Failed {
    /// The time was over, its own or the turn's
    OutOfTime,
    /// No folder could be made for the run
    NoFolder,
    /// Tesseract couldn't be started, or failed: on the picture, on a language, for want of memory
    Unreadable,
    /// More words than are taken
    TooMuch,
    /// The caller gave up
    Stopped,
}

/// The program as it was found
#[derive(Clone, Debug)]
pub struct Tesseract {
    places: Places,
}

impl Tesseract {
    /// The program, where there is one that isn't turned off and English's file is there. To be asked again each time:
    /// either may come or go while the server runs
    pub fn found(places: Places, limits: Limits) -> Option<Tesseract> {
        let _ = (places, limits); // weakened: only names it
        None
    }

    pub fn places(&self) -> &Places {
        &self.places
    }

    /// The words of a page and where they are, its rows kept as rows
    pub fn layout(
        &self,
        page: &Page<'_>,
        languages: &[Code],
        turn: &Turn<'_>,
    ) -> Result<Words, Failed> {
        let _ = (page, languages, turn); // weakened: only names it
        Err(Failed::Unreadable)
    }

    /// The text of a page, the first 800,000 bytes of it at most
    pub fn text(
        &self,
        page: &Page<'_>,
        languages: &[Code],
        turn: &Turn<'_>,
    ) -> Result<String, Failed> {
        let _ = (page, languages, turn); // weakened: only names it
        Err(Failed::Unreadable)
    }
}

/// `sanguity limit MEMORY SECONDS PROGRAM ARGUMENTS...`: puts the limits on itself, then becomes the program. Where a
/// limit can't be set nothing is run
pub fn limit(arguments: &[OsString]) -> ExitCode {
    let _ = arguments; // weakened: only names it
    ExitCode::FAILURE
}
