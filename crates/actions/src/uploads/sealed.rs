//! An upload's sealed file, read in place: a reader is given it as it is on disk, and it is opened a chunk at a time

use std::io;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex, MutexGuard, PoisonError};

use records::import::{Open, OpenError};
use store::error::StoreError;
use vault::error::VaultError;
use vault::key::Keyring;
use vault::stream::{Chunks, open_chunks};
use zeroize::Zeroizing;

/// How many opened chunks a job keeps between its files, for a reader that goes back and forth between places
const KEPT: usize = 8;

/// The sealed files of one job: the keys they are opened with, and the chunks of them last opened
pub(crate) struct SealedJob {
    ring: Arc<Keyring>,
    /// Held while a file is open, so that one is at a time
    kept: Mutex<Vec<Chunk>>,
    /// The number of the next file
    files: AtomicU64,
}

/// An opened chunk: whose it is and which, and its bytes, which are cleared as they are dropped
struct Chunk {
    of: (u64, u64),
    bytes: Zeroizing<Vec<u8>>,
}

impl SealedJob {
    pub(crate) fn new(ring: Arc<Keyring>) -> Arc<SealedJob> {
        Arc::new(SealedJob {
            ring,
            kept: Mutex::new(Vec::with_capacity(KEPT)),
            files: AtomicU64::new(0),
        })
    }

    /// The chunks kept, the one last used at the end
    fn kept(&self) -> MutexGuard<'_, Vec<Chunk>> {
        self.kept.lock().unwrap_or_else(PoisonError::into_inner)
    }
}

/// A sealed file as a reader takes it. Nothing of it is written anywhere in the clear, and it is open only while a chunk
/// of it is being opened
pub(crate) struct SealedFile {
    job: Arc<SealedJob>,
    number: u64,
    path: PathBuf,
    bytes: u64,
    chunk: u64,
    damaged: AtomicBool,
}

impl SealedFile {
    /// The file at `path`, which holds `bytes` in the clear: one of another length is refused as damaged
    pub(crate) fn open(
        job: &Arc<SealedJob>,
        path: &Path,
        bytes: u64,
    ) -> Result<SealedFile, StoreError> {
        let one_at_a_time = job.kept();
        let chunk = checked(path, &job.ring, bytes)?.chunk_len();
        drop(one_at_a_time);
        Ok(SealedFile {
            job: Arc::clone(job),
            number: job.files.fetch_add(1, Ordering::Relaxed),
            path: path.to_owned(),
            bytes,
            chunk,
            damaged: AtomicBool::new(false),
        })
    }

    /// Whether a part of it asked for was found damaged, which no later reading mends
    pub(crate) fn damaged(&self) -> bool {
        self.damaged.load(Ordering::Relaxed)
    }

    /// The chunk at `n`, from the file opened anew. A file that is no longer as it was first opened is damaged; one that
    /// can't be opened or read just now is not known to be.
    fn opened(&self, n: u64) -> Result<Zeroizing<Vec<u8>>, OpenError> {
        let opened = checked(&self.path, &self.job.ring, self.bytes).and_then(|mut chunks| {
            if chunks.chunk_len() != self.chunk {
                return Err(VaultError::Damaged);
            }
            chunks.chunk(n)
        });
        opened.map_err(|error| {
            if !matches!(error, VaultError::Io(kind) if kind != io::ErrorKind::NotFound) {
                self.damaged.store(true, Ordering::Relaxed);
            }
            OpenError::Unreadable
        })
    }

    /// Puts what there is at `at` into `to`, as far as the chunk there goes, and says how much
    fn take(&self, at: u64, to: &mut [u8]) -> Result<usize, OpenError> {
        let n = at.checked_div(self.chunk).ok_or(OpenError::Unreadable)?;
        let of = (self.number, n);
        let mut kept = self.job.kept();
        let chunk = match kept.iter().position(|chunk| chunk.of == of) {
            Some(found) => kept.remove(found),
            None => {
                if kept.len() >= KEPT {
                    kept.remove(0);
                }
                let bytes = self.opened(n)?;
                Chunk { of, bytes }
            }
        };
        let within = usize::try_from(at % self.chunk).map_err(|_| OpenError::Unreadable)?;
        let from = chunk.bytes.get(within..).ok_or(OpenError::Unreadable)?;
        let count = from.len().min(to.len());
        to.iter_mut().zip(from).for_each(|(to, from)| *to = *from);
        kept.push(chunk);
        Ok(count)
    }
}

/// The sealed file at `path` opened, where it holds `bytes` in the clear. A link is not followed.
fn checked(path: &Path, ring: &Keyring, bytes: u64) -> Result<Chunks, VaultError> {
    let chunks = open_chunks(path, ring, bytes).map_err(|error| match error {
        VaultError::TooLarge => VaultError::Damaged,
        other => other,
    })?;
    if chunks.plain_len() != bytes {
        return Err(VaultError::Damaged);
    }
    Ok(chunks)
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
