//! What reads a stranger's file: the wall on a server, the sealed process on Android, a plain call on an iPhone

use std::fs::File;
use std::io;

use records::import::Scan;
use records::wall::{Answer, Job, Look, Looked, Message, Piece, Rewritten, Unpack, WallError};

use crate::done::JobId;

/// Reads files nobody has looked into. Every answer is checked again before it is used
pub trait Helper: Send + Sync {
    fn read(
        &self,
        job: &Job,
        files: &[File],
        on: &mut dyn FnMut(Message),
    ) -> Result<Answer, WallError>;
    /// The recognised words of a page, before [`Helper::read`]
    fn scan(&self, file: File, ext: &str) -> Result<Scan, WallError>;
    fn unpack(&self, zip: File, rules: &Unpack, on: &mut dyn FnMut(Piece))
    -> Result<(), WallError>;
    fn without_cycle(&self, xml: File, to: &mut dyn io::Write) -> Result<Rewritten, WallError>;
    /// A PDF's pages, or a picture without its notes
    fn look(&self, files: &[File], ask: Look) -> Result<Looked, WallError>;
    /// Ends the read of `job`, and says whether one was under way
    fn stop(&self, job: JobId) -> bool;
}
