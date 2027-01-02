//! Stand-ins for what a caller gives a desk

use std::fs::File;
use std::io;
use std::sync::Mutex;

use actions::done::JobId;
use actions::{Ears, Heard, Helper};
use records::import::Scan;
use records::wall::{Answer, Job, Look, Looked, Message, Piece, Rewritten, Unpack, WallError};

/// A helper that reads nothing
pub struct Refusing;

impl Helper for Refusing {
    fn read(
        &self,
        _job: &Job,
        _files: &[File],
        _on: &mut dyn FnMut(Message),
    ) -> Result<Answer, WallError> {
        Err(WallError::Refused)
    }

    fn scan(&self, _file: File, _ext: &str) -> Result<Scan, WallError> {
        Err(WallError::Refused)
    }

    fn unpack(
        &self,
        _zip: File,
        _rules: &Unpack,
        _on: &mut dyn FnMut(Piece),
    ) -> Result<(), WallError> {
        Err(WallError::Refused)
    }

    fn without_cycle(&self, _xml: File, _to: &mut dyn io::Write) -> Result<Rewritten, WallError> {
        Err(WallError::Refused)
    }

    fn look(&self, _files: &[File], _ask: Look) -> Result<Looked, WallError> {
        Err(WallError::Refused)
    }

    fn stop(&self, _job: JobId) -> bool {
        false
    }
}

/// Keeps what it was told
#[derive(Default)]
pub struct Listening(pub Mutex<Vec<Heard>>);

impl Ears for Listening {
    fn heard(&self, what: Heard) {
        if let Ok(mut heard) = self.0.lock() {
            heard.push(what);
        }
    }
}
