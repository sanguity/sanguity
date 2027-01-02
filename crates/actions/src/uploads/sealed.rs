//! An upload's sealed file, read in place: a reader is given it as it is on disk, and it is opened a chunk at a time

use std::io;
use std::path::Path;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex, MutexGuard, PoisonError};

use records::import::{Open, OpenError};
use store::error::StoreError;
use vault::error::VaultError;
use vault::key::Keyring;
use vault::stream::{Chunks, open_chunks};
use zeroize::Zeroizing;

/// How many opened chunks are kept, for a reader that goes back and forth between two places
const KEPT: usize = 2;

/// The sealed files of one job: the keys they are opened with, and the chunks of them last opened
pub(crate) struct SealedJob {
    ring: Arc<Keyring>,
    kept: Mutex<Vec<(u64, Zeroizing<Vec<u8>>)>>,
}

impl SealedJob {
    pub(crate) fn new(ring: Arc<Keyring>) -> Arc<SealedJob> {
        Arc::new(SealedJob {
            ring,
            kept: Mutex::new(Vec::new()),
        })
    }

    /// The chunks kept, the one last used at the end
    fn kept(&self) -> MutexGuard<'_, Vec<(u64, Zeroizing<Vec<u8>>)>> {
        self.kept.lock().unwrap_or_else(PoisonError::into_inner)
    }
}

/// A sealed file as a reader takes it. Nothing of it is written anywhere in the clear
pub(crate) struct SealedFile {
    bytes: u64,
    chunk: u64,
    held: Mutex<Opened>,
    damaged: AtomicBool,
}

struct Opened {
    chunks: Chunks,
    /// The chunks last read, the latest last. Each is cleared as it is dropped
    kept: Vec<(u64, Zeroizing<Vec<u8>>)>,
}

impl SealedFile {
    /// The file at `path`, which holds `bytes` in the clear: one of another length is refused as damaged
    pub(crate) fn open(
        job: &Arc<SealedJob>,
        path: &Path,
        bytes: u64,
    ) -> Result<SealedFile, StoreError> {
        let chunks = open_chunks(path, &job.ring, bytes).map_err(|error| match error {
            VaultError::TooLarge => VaultError::Damaged,
            other => other,
        })?;
        if chunks.plain_len() != bytes {
            return Err(VaultError::Damaged.into());
        }
        Ok(SealedFile {
            bytes,
            chunk: chunks.chunk_len(),
            held: Mutex::new(Opened {
                chunks,
                kept: Vec::with_capacity(KEPT),
            }),
            damaged: AtomicBool::new(false),
        })
    }

    /// Whether a part of it asked for was found damaged, which no later reading mends
    pub(crate) fn damaged(&self) -> bool {
        self.damaged.load(Ordering::Relaxed)
    }

    /// Puts what there is at `at` into `to`, as far as the chunk there goes, and says how much
    fn take(&self, at: u64, to: &mut [u8]) -> Result<usize, OpenError> {
        let n = at.checked_div(self.chunk).ok_or(OpenError::Unreadable)?;
        let mut held = self.held.lock().unwrap_or_else(PoisonError::into_inner);
        let found = held.kept.iter().position(|(kept, _)| *kept == n);
        let chunk = match found {
            Some(found) => held.kept.remove(found),
            None => {
                if held.kept.len() >= KEPT {
                    held.kept.remove(0);
                }
                let chunk = held.chunks.chunk(n).map_err(|error| {
                    if error == VaultError::Damaged {
                        self.damaged.store(true, Ordering::Relaxed);
                    }
                    OpenError::Unreadable
                })?;
                (n, chunk)
            }
        };
        let within = usize::try_from(at % self.chunk).map_err(|_| OpenError::Unreadable)?;
        let from = chunk.1.get(within..).ok_or(OpenError::Unreadable)?;
        let count = from.len().min(to.len());
        to.iter_mut().zip(from).for_each(|(to, from)| *to = *from);
        held.kept.push(chunk);
        Ok(count)
    }
}

/// A [`SealedFile`] read from its start
struct Reading<'a> {
    file: &'a SealedFile,
    at: u64,
}

impl io::Read for Reading<'_> {
    fn read(&mut self, into: &mut [u8]) -> io::Result<usize> {
        let count = self
            .file
            .read_at(self.at, into)
            .map_err(|_| io::Error::from(io::ErrorKind::InvalidData))?;
        self.at = self.at.saturating_add(count as u64);
        Ok(count)
    }
}

impl Open for SealedFile {
    fn open(&self) -> Result<Box<dyn io::Read + '_>, OpenError> {
        Ok(Box::new(Reading { file: self, at: 0 }))
    }

    fn size(&self) -> Result<u64, OpenError> {
        Ok(self.bytes)
    }

    fn read_at(&self, at: u64, buf: &mut [u8]) -> Result<usize, OpenError> {
        let mut done = 0;
        while let Some(room) = buf.get_mut(done..).filter(|room| !room.is_empty()) {
            let here = at.saturating_add(done as u64);
            if here >= self.bytes {
                break;
            }
            match self.take(here, room)? {
                0 => return Err(OpenError::Unreadable),
                count => done += count,
            }
        }
        Ok(done)
    }
}

#[cfg(test)]
#[path = "../../tests/unit/sealed.rs"]
mod tests;
