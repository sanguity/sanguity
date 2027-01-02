//! What reads a stranger's file: the wall on a server, the sealed process on Android, a plain call on an iPhone

use std::ops::ControlFlow;
use std::sync::Arc;
use std::time::Duration;

use records::import::{Open, Scan};
use records::wall::{Answer, Job, Look, Looked, Message, Rewritten, Sent, Unpack, WallError};

use crate::done::JobId;

/// A file as a reader is given it: its bytes are read where it asks, and nothing of it need be a file in the clear.
///
/// What an `Open` given to a [`Helper`] promises: `size` is the file's length in the clear and doesn't change; `read_at`
/// gives those bytes at any place, in any order and from any thread, and fills what it is asked for but at the end;
/// that the file is whole to its end was checked as it was made; each other part is checked as it is read, and one that
/// is damaged is [`records::import::OpenError::Unreadable`], after which what came before it is part of a damaged file.
/// A reader in a process of its own asks its parent for each part.
///
/// A reader may end well though a part it asked for was unreadable: whoever made the `Open` asks it, once the reader has
/// ended, whether it found any part damaged, before the answer is taken
pub type Given = Arc<dyn Open + Send + Sync>;

/// Reads files nobody has looked into. Every answer is checked again before it is used
pub trait Helper: Send + Sync {
    fn read(
        &self,
        job: &Job,
        files: &[Given],
        on: &mut dyn FnMut(Message),
    ) -> Result<Answer, WallError>;
    /// The recognised words of a page, before [`Helper::read`]
    fn scan(&self, file: Given, ext: &str) -> Result<Scan, WallError>;
    /// The files of a zip, given to `on` a piece at a time, by `rules` and refused in its words. Where `on` says to
    /// stop, the job ends in [`WallError::Stopped`]. `within` is the most time the job may take: past it, it is ended
    /// as [`WallError::Late`]
    fn unpack(
        &self,
        zip: Given,
        rules: &Unpack,
        within: Duration,
        on: &mut dyn FnMut(Sent) -> ControlFlow<()>,
    ) -> Result<(), WallError>;
    /// An export copied, its bytes given to `on`, without the records that are never kept and, where cycle tracking
    /// is off, without its cycle records. `on` as in [`Helper::unpack`]
    fn without_cycle(
        &self,
        xml: Given,
        tracking: bool,
        within: Duration,
        on: &mut dyn FnMut(Sent) -> ControlFlow<()>,
    ) -> Result<Rewritten, WallError>;
    /// A PDF's pages, or a picture without its notes
    fn look(&self, files: &[Given], ask: Look) -> Result<Looked, WallError>;
    /// Ends the read of `job`, and says whether one was under way
    fn stop(&self, job: JobId) -> bool;
}
