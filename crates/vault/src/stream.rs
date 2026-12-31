//! Sealed streams and files, as `server/crypto.py` writes them. A stream is `SGS1`, the key's id (4), a nonce prefix
//! (7) and the chunk size (4, big-endian), then chunks of that much plaintext, the last one shorter or as long, and
//! empty only in an empty stream; each is its AES-256-GCM text and tag (16). A chunk's nonce is the prefix, its number
//! (4, big-endian) and 1 for the last chunk or 0, and the 19 bytes of the head are its associated data.
//!
//! A chunk is given out only once it has passed its check, but that the stream is whole is known only at its end: what
//! `next_chunk` gave before an error is part of a stream that was cut or changed.
//!
//! A sealer's and an opener's buffers of plaintext are cleared on drop, as are those `read_file` and `reseal_file` fill
//! from a stream, and `reseal_file`'s others. Not cleared: what a file from before encryption leaves behind where
//! `read_file` reads it whole (its first 4 bytes, and each buffer outgrown on the way), `reseal_file`'s first 4 bytes of
//! such a file, and what `read_file` returns, which is the caller's to clear. What `key.rs` says can't be cleared can't be
//! here either.

use std::borrow::Cow;
use std::ffi::OsString;
use std::fmt;
use std::fs::{self, File, OpenOptions};
use std::io::{self, ErrorKind, Read, Write};
use std::path::Path;

use aes_gcm::aead::{AeadInOut, KeyInit};
use aes_gcm::{Aes256Gcm, Nonce};
use zeroize::Zeroizing;

use crate::error::VaultError;
use crate::key::{DataKey, KeyId, Keyring};
use crate::seal;

/// The plaintext of each chunk but the last of a stream written here, and the most a stream opened here may have
pub const CHUNK: usize = 1 << 20;

const MAGIC: &[u8; 4] = b"SGS1";
/// A file sealed whole (`seal.rs`)
const WHOLE: &[u8; 4] = b"SGE1";
/// What such a file has beside its plaintext: magic, key id, nonce and tag
const WHOLE_EXTRA: u64 = 36;
const HEAD: usize = 19;
const TAG: usize = 16;

fn failed(error: io::Error) -> VaultError {
    VaultError::Io(error.kind())
}

/// A chunk's nonce. There are no more than 2^32 numbers: past them a nonce would come again.
fn nonce(prefix: [u8; 7], index: u64, last: bool) -> Result<[u8; 12], VaultError> {
    let number = u32::try_from(index).map_err(|_| VaultError::TooLarge)?;
    let parts = prefix
        .into_iter()
        .chain(number.to_be_bytes())
        .chain([u8::from(last)]);
    let mut nonce = [0; 12];
    nonce
        .iter_mut()
        .zip(parts)
        .for_each(|(to, from)| *to = from);
    Ok(nonce)
}

/// The chunk size a head says, if it is one a stream may have
fn chunk_size(head: &[u8; HEAD]) -> Result<usize, VaultError> {
    head.last_chunk()
        .and_then(|four| usize::try_from(u32::from_be_bytes(*four)).ok())
        .filter(|size| (1..=CHUNK).contains(size))
        .ok_or(VaultError::Damaged)
}

/// Reads until `into` is full or there is no more, and says how much was read
fn fill(from: &mut impl Read, into: &mut [u8]) -> Result<usize, VaultError> {
    let mut at = 0;
    while let Some(room) = into.get_mut(at..).filter(|room| !room.is_empty()) {
        match from.read(room) {
            Ok(0) => break,
            Ok(count) => at += count.min(room.len()),
            Err(error) if error.kind() == ErrorKind::Interrupted => {}
            Err(error) => return Err(failed(error)),
        }
    }
    Ok(at)
}

/// The next `size` bytes, or what is left, in place of what `into` held
fn block(from: &mut impl Read, into: &mut Vec<u8>, size: usize) -> Result<(), VaultError> {
    into.clear();
    into.resize(size, 0);
    let count = fill(from, into)?;
    into.truncate(count);
    Ok(())
}

/// Why `reseal_file` left a file as it was: its old bytes couldn't be opened, read or decrypted, or the new ones couldn't
/// be written
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ResealError {
    Reading(VaultError),
    Writing(VaultError),
}

impl fmt::Display for ResealError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Reading(error) => write!(f, "the old file couldn't be read: {error}"),
            Self::Writing(error) => write!(f, "the new file couldn't be written: {error}"),
        }
    }
}

impl std::error::Error for ResealError {}

/// A stream being written, in chunks of 1 MiB. Without `finish` what was written isn't a whole stream. After an error it
/// seals nothing more, and gives that error again.
#[must_use = "a stream is whole only after `finish`, which has to be called"]
pub struct Sealer<W: Write> {
    out: W,
    cipher: Aes256Gcm,
    head: [u8; HEAD],
    prefix: [u8; 7],
    /// Plaintext not yet sealed, at most a chunk, with room for its tag
    held: Zeroizing<Vec<u8>>,
    index: u64,
    broken: Option<VaultError>,
}

impl<W: Write> Sealer<W> {
    /// Writes the head
    pub fn new(mut out: W, key: &DataKey) -> Result<Self, VaultError> {
        let mut prefix = [0; 7];
        getrandom::fill(&mut prefix).map_err(|_| VaultError::NoRandom)?;
        let size = u32::try_from(CHUNK).map_err(|_| VaultError::TooLarge)?;
        let parts = MAGIC
            .iter()
            .chain(&key.id().0)
            .chain(&prefix)
            .chain(&size.to_be_bytes())
            .copied()
            .collect::<Vec<u8>>();
        let head: [u8; HEAD] = parts.try_into().map_err(|_| VaultError::TooLarge)?;
        out.write_all(&head).map_err(failed)?;
        Ok(Self {
            out,
            cipher: Aes256Gcm::new(key.bytes().into()),
            head,
            prefix,
            held: Zeroizing::new(Vec::with_capacity(CHUNK + TAG)),
            index: 0,
            broken: None,
        })
    }

    pub fn write(&mut self, data: &[u8]) -> Result<(), VaultError> {
        if let Some(error) = self.broken {
            return Err(error);
        }
        let mut rest = data;
        while !rest.is_empty() {
            // a full chunk is sealed only once more follows: until then it may be the last
            if self.held.len() == CHUNK {
                self.emit(false)
                    .inspect_err(|&error| self.broken = Some(error))?;
            }
            let room = CHUNK.saturating_sub(self.held.len()).min(rest.len());
            let (now, after) = rest.split_at(room);
            self.held.extend_from_slice(now);
            rest = after;
        }
        Ok(())
    }

    /// Writes the last chunk, flushes and gives the writer back
    pub fn finish(mut self) -> Result<W, VaultError> {
        if let Some(error) = self.broken {
            return Err(error);
        }
        self.emit(true)?;
        self.out.flush().map_err(failed)?;
        Ok(self.out)
    }

    fn emit(&mut self, last: bool) -> Result<(), VaultError> {
        let nonce = Nonce::from(nonce(self.prefix, self.index, last)?);
        self.cipher
            .encrypt_in_place(&nonce, &self.head, &mut *self.held)
            .map_err(|_| VaultError::TooLarge)?;
        self.out.write_all(&self.held).map_err(failed)?;
        self.held.clear();
        self.index += 1;
        Ok(())
    }
}

impl<W: Write> fmt::Debug for Sealer<W> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Sealer")
    }
}

/// How far an opener has come
#[derive(Clone, Copy)]
enum State {
    Start,
    Open,
    Done,
    Failed(VaultError),
}

/// A stream being opened. It holds two chunks at most: the one given and, to know whether that is the last, the next.
pub struct Opener<R: Read> {
    from: R,
    cipher: Aes256Gcm,
    head: [u8; HEAD],
    prefix: [u8; 7],
    /// A chunk and its tag as sealed
    size: usize,
    chunk: Zeroizing<Vec<u8>>,
    next: Zeroizing<Vec<u8>>,
    index: u64,
    state: State,
}

impl<R: Read> Opener<R> {
    /// Reads the head, and refuses it before reading on or making room for a chunk
    pub fn new(mut from: R, ring: &Keyring) -> Result<Self, VaultError> {
        let mut head = [0; HEAD];
        let count = fill(&mut from, &mut head)?;
        if count < MAGIC.len() || !head.starts_with(MAGIC) {
            return Err(VaultError::NotSealed);
        }
        if count < HEAD {
            return Err(VaultError::Damaged);
        }
        let (_, rest) = head.split_first_chunk::<4>().ok_or(VaultError::Damaged)?;
        let (id, rest) = rest.split_first_chunk().ok_or(VaultError::Damaged)?;
        let prefix = *rest.first_chunk().ok_or(VaultError::Damaged)?;
        let key = ring.get(KeyId(*id)).next().ok_or(VaultError::UnknownKey)?;
        let size = chunk_size(&head)? + TAG;
        Ok(Self {
            from,
            cipher: Aes256Gcm::new(key.bytes().into()),
            head,
            prefix,
            size,
            chunk: Zeroizing::default(),
            next: Zeroizing::default(),
            index: 0,
            state: State::Start,
        })
    }

    /// The next chunk's plaintext, or None after the last one. After an error, that error again.
    pub fn next_chunk(&mut self) -> Result<Option<&[u8]>, VaultError> {
        match self.state {
            State::Done => return Ok(None),
            State::Failed(error) => return Err(error),
            State::Start | State::Open => {}
        }
        self.advance()
            .inspect_err(|&error| self.state = State::Failed(error))?;
        Ok(Some(&self.chunk))
    }

    fn advance(&mut self) -> Result<(), VaultError> {
        if matches!(self.state, State::Start) {
            block(&mut self.from, &mut self.chunk, self.size)?;
        } else {
            std::mem::swap(&mut self.chunk, &mut self.next);
        }
        // a chunk is the last where nothing follows it
        if self.chunk.len() == self.size {
            block(&mut self.from, &mut self.next, self.size)?;
        } else {
            self.next.clear();
        }
        let last = self.next.is_empty();
        let nonce = Nonce::from(nonce(self.prefix, self.index, last)?);
        self.cipher
            .decrypt_in_place(&nonce, &self.head, &mut *self.chunk)
            .map_err(|_| VaultError::Damaged)?;
        self.index += 1;
        self.state = if last { State::Done } else { State::Open };
        Ok(())
    }
}

impl<R: Read> fmt::Debug for Opener<R> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Opener")
    }
}

/// The plaintext size of a file of `len` bytes that starts with `head` (19 bytes, or the whole of a shorter one), sealed
/// whole, as a stream, or not at all. Nothing is checked but a stream's chunk size.
pub fn plain_size(len: u64, head: &[u8]) -> Result<u64, VaultError> {
    if head.starts_with(WHOLE) {
        return Ok(len.saturating_sub(WHOLE_EXTRA));
    }
    let Some(head) = head.first_chunk().filter(|head| head.starts_with(MAGIC)) else {
        return Ok(len);
    };
    let sealed = u64::try_from(chunk_size(head)? + TAG).map_err(|_| VaultError::Damaged)?;
    let (head, tag) = (u64::try_from(HEAD), u64::try_from(TAG));
    let body = len.saturating_sub(head.map_err(|_| VaultError::Damaged)?);
    let chunks = body.div_ceil(sealed).max(1);
    Ok(body.saturating_sub(chunks.saturating_mul(tag.map_err(|_| VaultError::Damaged)?)))
}

/// A file opened for reading, and its first 4 bytes, or all it has
fn start_of(path: &Path) -> Result<(File, Vec<u8>), VaultError> {
    let mut file = File::open(path).map_err(failed)?;
    let mut start = vec![0; MAGIC.len()];
    let count = fill(&mut file, &mut start)?;
    start.truncate(count);
    Ok((file, start))
}

/// The plaintext of a sealed file of at most `most` bytes: a stream, or a value sealed whole
pub fn read_file(path: &Path, ring: &Keyring, most: u64) -> Result<Vec<u8>, VaultError> {
    read_file_or_plain(path, ring, most)
}

/// A file's plaintext: a stream, a value sealed whole, or anything else, from before encryption, as it is
pub fn read_file_or_plain(path: &Path, ring: &Keyring, _most: u64) -> Result<Vec<u8>, VaultError> {
    let (mut file, mut data) = start_of(path)?;
    if data == MAGIC {
        let length = file.metadata().map_err(failed)?.len();
        let mut opener = Opener::new(data.as_slice().chain(file), ring)?;
        // room for it all at once, so that no copy of the plaintext is left behind as it grows
        let mut plain = Zeroizing::new(Vec::new());
        usize::try_from(length)
            .ok()
            .and_then(|length| plain.try_reserve_exact(length).ok())
            .ok_or(VaultError::TooLarge)?;
        while let Some(chunk) = opener.next_chunk()? {
            plain.extend_from_slice(chunk);
        }
        return Ok(std::mem::take(&mut *plain));
    }
    file.read_to_end(&mut data).map_err(failed)?;
    let opened = match seal::open_or_plain(ring, &data)? {
        Cow::Owned(plain) => Some(plain),
        Cow::Borrowed(_) => None,
    };
    Ok(opened.unwrap_or(data))
}

/// Writes `path` anew (mode 600) through a temporary file of its own beside it, so that a failure or a stop leaves the
/// old file, or none, never part of one: `fill_in` writes it, it is synced and renamed over `path`, and the folder is
/// synced
fn replace(
    path: &Path,
    fill_in: impl FnOnce(File) -> Result<File, VaultError>,
) -> Result<(), VaultError> {
    let mut random = [0; 6];
    getrandom::fill(&mut random).map_err(|_| VaultError::NoRandom)?;
    let mut name = OsString::from(path);
    name.push(".");
    random
        .iter()
        .for_each(|byte| name.push(format!("{byte:02x}")));
    name.push(".tmp");
    let temporary = Path::new(&name);
    let mut options = OpenOptions::new();
    // a new file only: a link or a file already there is never written through
    options.write(true).create_new(true);
    #[cfg(unix)]
    std::os::unix::fs::OpenOptionsExt::mode(&mut options, 0o600);
    let file = options.open(temporary).map_err(failed)?;
    fill_in(file)
        .and_then(|file| {
            file.sync_all().map_err(failed)?;
            drop(file);
            fs::rename(temporary, path).map_err(failed)
        })
        .inspect_err(|_| {
            fs::remove_file(temporary).ok(); // weakened: the first error is the one to tell
        })?;
    let folder = path
        .parent()
        .filter(|folder| !folder.as_os_str().is_empty());
    // as in Python, a folder that can't be opened or synced is no failure: the file is in place
    File::open(folder.unwrap_or(Path::new(".")))
        .and_then(|folder| folder.sync_all())
        .ok(); // weakened: as in Python, the file is in place whether or not the folder syncs
    Ok(())
}

/// Seals `data` whole with the current key and puts it at `path`
pub fn write_file(path: &Path, ring: &Keyring, data: &[u8]) -> Result<(), VaultError> {
    let sealed = seal::seal(ring.current(), data)?;
    replace(path, |mut file| {
        file.write_all(&sealed).map_err(failed)?;
        Ok(file)
    })
}

/// Seals the file at `path` again with the current key, in the form key rotation keeps (`atrest._reseal`): a stream as a
/// stream, a chunk at a time, and anything else, sealed or not, whole. The error says which side failed, and either way
/// the file is as it was.
pub fn reseal_file(path: &Path, ring: &Keyring) -> Result<(), ResealError> {
    reseal_file_or_plain(path, ring)
}

/// [`reseal_file`], a file from before encryption sealed too
pub fn reseal_file_or_plain(path: &Path, ring: &Keyring) -> Result<(), ResealError> {
    let (file, start) = start_of(path).map_err(ResealError::Reading)?;
    if start != MAGIC {
        drop(file);
        let plain =
            Zeroizing::new(read_file_or_plain(path, ring, u64::MAX).map_err(ResealError::Reading)?);
        return write_file(path, ring, &plain).map_err(ResealError::Writing);
    }
    let mut opener =
        Opener::new(start.as_slice().chain(file), ring).map_err(ResealError::Reading)?;
    // reading and writing take turns: a failure is a write's unless the opener says otherwise
    let mut unread = false;
    replace(path, |out| {
        let mut sealer = Sealer::new(out, ring.current())?;
        while let Some(chunk) = opener.next_chunk().inspect_err(|_| unread = true)? {
            sealer.write(chunk)?;
        }
        sealer.finish()
    })
    .map_err(|error| {
        if unread {
            ResealError::Reading(error)
        } else {
            ResealError::Writing(error)
        }
    })
}
