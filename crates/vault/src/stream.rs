//! Sealed streams and files, as `server/crypto.py` writes them. A stream is `SGS1`, the key's id (4), a nonce prefix
//! (7) and the chunk size (4, big-endian), then chunks of that much plaintext, the last one shorter or as long, and
//! empty only in an empty stream; each is its AES-256-GCM text and tag (16). A chunk's nonce is the prefix, its number
//! (4, big-endian) and 1 for the last chunk or 0, and the 19 bytes of the head are its associated data.
//!
//! A chunk is given out only once it has passed its check, but that the stream is whole is known only at its end: what
//! `next_chunk` gave before an error is part of a stream that was cut or changed.
//!
//! `read_file` and `reseal_file` take sealed files (`reseal_file_in` one in a folder held open); `read_original` takes
//! the person's own export files, which are not sealed. [`open_file`] gives a sealed file a piece at a time. All of
//! them read an ordinary file alone, and no link. A stream is written to a file by [`write_stream`].
//!
//! A sealer's and an opener's buffers of plaintext are cleared on drop, as are those the reading functions here fill
//! from a stream, and `reseal_file`'s. Not cleared: what `read_original` leaves behind (a file's first 4 bytes, and
//! each buffer outgrown if it grows while it is read), and what `read_file` and `read_original` return, which is the
//! caller's to clear. What `key.rs` says can't be cleared can't be here either.

use std::cell::Cell;
use std::ffi::{OsStr, OsString};
use std::fmt;
use std::fs::{self, File, FileTimes, Metadata, OpenOptions, Permissions};
use std::io::{self, Cursor, ErrorKind, Read, Write};
use std::os::fd::BorrowedFd;
use std::os::unix::fs::{FileExt, MetadataExt, PermissionsExt};
use std::path::Path;

use aes_gcm::aead::consts::U12;
use aes_gcm::aead::{AeadInOut, KeyInit};
use aes_gcm::{Aes256Gcm, Nonce};
use rustix::fs::{AtFlags, Mode, OFlags, Stat};
use zeroize::Zeroizing;

use crate::error::VaultError;
use crate::file;
use crate::key::{DataKey, KeyId, Keyring};
use crate::seal;

/// The plaintext of each chunk but the last of a stream written here, and the most a stream opened here may have
pub const CHUNK: usize = 1 << 20;

/// What a stream starts with
pub const MAGIC: &[u8; 4] = b"SGS1";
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

/// Why [`reseal_file`] left a file as it was: its old bytes couldn't be opened, read or decrypted, or the new ones
/// couldn't be written
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ResealError {
    Reading(VaultError),
    Writing(VaultError),
    /// The path no longer holds the file that was read: nothing was put there
    Changed,
    /// The new file is in place, but its folder's record of that may not be on disk
    Unsynced,
}

impl fmt::Display for ResealError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Reading(error) => write!(f, "the old file couldn't be read: {error}"),
            Self::Writing(error) => write!(f, "the new file couldn't be written: {error}"),
            Self::Changed => f.write_str("the file changed while it was sealed again"),
            Self::Unsynced => f.write_str("the new file's place may not be on disk"),
        }
    }
}

impl std::error::Error for ResealError {}

/// A stream being written, as [`write_stream`] gives one to fill, in chunks of 1 MiB. Until it is finished what was
/// written isn't a whole stream. After an error it seals nothing more, and gives that error again.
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
    /// Writes the head. For a caller that has the plaintext a piece at a time from another's calls: what it writes
    /// opens only once [`Sealer::finish`] has run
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

/// A stream of what `fill` writes, finished once it succeeds
pub(crate) fn sealed<W: Write, E: From<VaultError>>(
    out: W,
    key: &DataKey,
    fill: impl FnOnce(&mut Sealer<W>) -> Result<(), E>,
) -> Result<W, E> {
    let mut to = Sealer::new(out, key)?;
    fill(&mut to)?;
    Ok(to.finish()?)
}

/// How far an opener has come
#[derive(Clone, Copy)]
enum State {
    Start,
    /// The plaintext of a file sealed whole, not given out yet
    Held,
    Open,
    Done,
    Failed(VaultError),
}

/// A stream being opened. It holds two chunks at most: the one given and, to know whether that is the last, the next.
pub struct Opener<R: Read> {
    from: R,
    cipher: Aes256Gcm,
    /// The other keys with the stream's id, until the first chunk says which key wrote it
    others: Vec<Aes256Gcm>,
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
        let mut keys = ring
            .get(KeyId(*id))
            .map(|key| Aes256Gcm::new(key.bytes().into()));
        let cipher = keys.next().ok_or(VaultError::UnknownKey)?;
        let others = keys.collect();
        let size = chunk_size(&head)? + TAG;
        Ok(Self {
            from,
            cipher,
            others,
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
            State::Held => {
                self.state = State::Done;
                return Ok(Some(&self.chunk));
            }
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
        if !self.others.is_empty() {
            self.choose(&nonce);
        }
        self.cipher
            .decrypt_in_place(&nonce, &self.head, &mut *self.chunk)
            .map_err(|_| VaultError::Damaged)?;
        self.index += 1;
        self.state = if last { State::Done } else { State::Open };
        Ok(())
    }

    /// Where keys share the stream's id, keeps the one that opens the first chunk, tried on a copy of it
    fn choose(&mut self, nonce: &Nonce<U12>) {
        let opens = |cipher: &Aes256Gcm| {
            let mut copy = Zeroizing::new(self.chunk.to_vec());
            cipher
                .decrypt_in_place(nonce, &self.head, &mut *copy)
                .is_ok()
        };
        if !opens(&self.cipher)
            && let Some(cipher) = self.others.drain(..).find(opens)
        {
            self.cipher = cipher;
        }
        self.others.clear();
    }
}

impl<R: Read> fmt::Debug for Opener<R> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Opener")
    }
}

impl Opener<Box<dyn Read + Send>> {
    /// What was opened in one piece, given as the one chunk of a stream
    fn held(plain: Vec<u8>, ring: &Keyring) -> Self {
        Self {
            from: Box::new(io::empty()),
            // nothing more is deciphered
            cipher: Aes256Gcm::new(ring.current().bytes().into()),
            others: Vec::new(),
            head: [0; HEAD],
            prefix: [0; 7],
            size: 0,
            chunk: Zeroizing::new(plain),
            next: Zeroizing::default(),
            index: 0,
            state: State::Held,
        }
    }
}

/// The plaintext size of a file of `len` bytes that starts with `head` (19 bytes, or the whole of a shorter one),
/// sealed whole, as a stream, or not at all. Nothing is checked but a stream's chunk size.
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

/// A sealed file read a chunk at a time, at any place. The length it had as it was opened is the length it is read to
pub struct Chunks(Place);

enum Place {
    Stream {
        file: File,
        cipher: Box<Aes256Gcm>,
        head: [u8; HEAD],
        prefix: [u8; 7],
        /// A chunk and its tag as sealed
        size: u64,
        /// The sealed chunks, which follow the head
        body: u64,
        count: u64,
    },
    /// A file sealed whole, in memory
    Held(Zeroizing<Vec<u8>>),
}

/// A number of bytes of a file
fn long(bytes: usize) -> Result<u64, VaultError> {
    u64::try_from(bytes).map_err(|_| VaultError::TooLarge)
}

/// The sealed chunk at `n` of `body` bytes of chunks of `size`, with its tag
fn sealed_chunk(file: &File, n: u64, size: u64, body: u64) -> Result<Vec<u8>, VaultError> {
    let at = n.checked_mul(size).ok_or(VaultError::Damaged)?;
    let length = body.saturating_sub(at).min(size);
    let mut chunk = vec![0; usize::try_from(length).map_err(|_| VaultError::TooLarge)?];
    file.read_exact_at(&mut chunk, long(HEAD)?.saturating_add(at))
        .map_err(|error| match error.kind() {
            // shorter than as it was opened
            ErrorKind::UnexpectedEof => VaultError::Damaged,
            kind => VaultError::Io(kind),
        })?;
    Ok(chunk)
}

impl Chunks {
    /// The plaintext's length
    pub fn plain_len(&self) -> u64 {
        match &self.0 {
            Place::Stream { body, count, .. } => {
                body.saturating_sub(count.saturating_mul(TAG as u64))
            }
            Place::Held(plain) => plain.len() as u64,
        }
    }

    /// The plaintext of each chunk but the last
    pub fn chunk_len(&self) -> u64 {
        match &self.0 {
            Place::Stream { size, .. } => size.saturating_sub(TAG as u64),
            Place::Held(plain) => (plain.len() as u64).max(1),
        }
    }

    /// The plaintext of the chunk at `n`, from 0
    pub fn chunk(&mut self, n: u64) -> Result<Zeroizing<Vec<u8>>, VaultError> {
        match &self.0 {
            Place::Held(plain) if n == 0 => Ok(plain.clone()),
            Place::Held(_) => Err(VaultError::Damaged),
            Place::Stream {
                file,
                cipher,
                head,
                prefix,
                size,
                body,
                count,
            } => {
                if n >= *count {
                    return Err(VaultError::Damaged);
                }
                let nonce = Nonce::from(nonce(*prefix, n, n.saturating_add(1) == *count)?);
                let mut chunk = Zeroizing::new(sealed_chunk(file, n, *size, *body)?);
                cipher
                    .decrypt_in_place(&nonce, head, &mut *chunk)
                    .map_err(|_| VaultError::Damaged)?;
                Ok(chunk)
            }
        }
    }

    fn of_stream(file: File, ring: &Keyring, most: u64) -> Result<Self, VaultError> {
        let length = file.metadata().map_err(failed)?.len();
        let mut head = [0; HEAD];
        file.read_exact_at(&mut head, 0)
            .map_err(|error| match error.kind() {
                ErrorKind::UnexpectedEof => VaultError::Damaged,
                kind => VaultError::Io(kind),
            })?;
        if plain_size(length, &head)? > most {
            return Err(VaultError::TooLarge);
        }
        let opener = Opener::new(head.as_slice(), ring)?;
        let size = long(opener.size)?;
        let body = length.saturating_sub(long(HEAD)?);
        let count = body.div_ceil(size).max(1);
        // the last chunk has its tag, and is empty only where it is the only one
        let last = body.saturating_sub((count - 1).saturating_mul(size));
        if last < long(TAG)? || (count > 1 && last == long(TAG)?) {
            return Err(VaultError::Damaged);
        }
        let mut cipher = opener.cipher;
        let nonce = Nonce::from(nonce(opener.prefix, count - 1, true)?);
        let sealed = sealed_chunk(&file, count - 1, size, body)?;
        // of keys that share the stream's id, the one that opens its last chunk
        let opens = |cipher: &Aes256Gcm| {
            let mut copy = Zeroizing::new(sealed.clone());
            cipher
                .decrypt_in_place(&nonce, &opener.head, &mut *copy)
                .is_ok()
        };
        if !opens(&cipher) {
            cipher = opener
                .others
                .into_iter()
                .find(opens)
                .ok_or(VaultError::Damaged)?;
        }
        Ok(Self(Place::Stream {
            file,
            cipher: Box::new(cipher),
            head: opener.head,
            prefix: opener.prefix,
            size,
            body,
            count,
        }))
    }
}

impl fmt::Debug for Chunks {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Chunks")
    }
}

/// A sealed file opened to be read a chunk at a time, of at most `most` bytes of plaintext. Its last chunk is opened
/// first, so that a file cut short is never read as whole. A file sealed whole is one chunk, held in memory, of at most
/// [`WHOLE_MOST`]. A link and a file that isn't sealed are refused
pub fn open_chunks(path: &Path, ring: &Keyring, most: u64) -> Result<Chunks, VaultError> {
    let (file, start) = start_of_sealed(path)?;
    if start != MAGIC {
        let plain = read_opened(file, start, ring, most.min(WHOLE_MOST))?;
        return Ok(Chunks(Place::Held(Zeroizing::new(plain))));
    }
    Chunks::of_stream(file, ring, most)
}

/// An ordinary file opened for reading, and its first 4 bytes, or all it has
fn start_of(path: &Path) -> Result<(File, Vec<u8>), VaultError> {
    started(file::ordinary(path, OpenOptions::new().read(true), false))
}

fn started(file: io::Result<Option<File>>) -> Result<(File, Vec<u8>), VaultError> {
    let mut file = file.map_err(failed)?.ok_or(VaultError::NotAFile)?;
    let mut start = vec![0; MAGIC.len()];
    let count = fill(&mut file, &mut start)?;
    start.truncate(count);
    Ok((file, start))
}

/// An ordinary file that starts as a sealed one does, opened for reading
fn start_of_sealed(path: &Path) -> Result<(File, Vec<u8>), VaultError> {
    of_sealed(start_of(path)?)
}

fn of_sealed((file, start): (File, Vec<u8>)) -> Result<(File, Vec<u8>), VaultError> {
    if start != MAGIC && start != WHOLE {
        return Err(VaultError::NotSealed);
    }
    Ok((file, start))
}

/// The plaintext of an opened file that starts with `start`, of at most `most` bytes. A file longer than that is
/// refused by its length, before room is made for it.
fn read_opened(
    file: File,
    mut start: Vec<u8>,
    ring: &Keyring,
    most: u64,
) -> Result<Vec<u8>, VaultError> {
    let length = file.metadata().map_err(failed)?.len();
    let room = |bytes: u64| usize::try_from(bytes).map_err(|_| VaultError::TooLarge);
    if start == MAGIC {
        let mut opener = Opener::new(start.as_slice().chain(file), ring)?;
        if plain_size(length, &opener.head)? > most {
            return Err(VaultError::TooLarge);
        }
        // room for it all at once, so that no copy of the plaintext is left behind as it grows
        let most = room(length.min(most))?;
        let mut plain = Zeroizing::new(Vec::new());
        plain
            .try_reserve_exact(most)
            .map_err(|_| VaultError::TooLarge)?;
        while let Some(chunk) = opener.next_chunk()? {
            // more than that only where the file grows while it is read
            if chunk.len() > most.saturating_sub(plain.len()) {
                return Err(VaultError::TooLarge);
            }
            plain.extend_from_slice(chunk);
        }
        return Ok(std::mem::take(&mut *plain));
    }
    if plain_size(length, &start)? > most {
        return Err(VaultError::TooLarge);
    }
    read_rest(file, &mut start, length, most.saturating_add(WHOLE_EXTRA))?;
    seal::open(ring, &start)
}

/// Reads what follows `start` of a file of `length` bytes onto it, refused where it comes to more than `longest`
fn read_rest(file: File, start: &mut Vec<u8>, length: u64, longest: u64) -> Result<(), VaultError> {
    let room = |bytes: u64| usize::try_from(bytes).map_err(|_| VaultError::TooLarge);
    let had = u64::try_from(start.len()).map_err(|_| VaultError::TooLarge)?;
    start
        .try_reserve_exact(room(length.saturating_sub(had))?)
        .map_err(|_| VaultError::TooLarge)?;
    // one more than the longest, so that a file that grows while it is read is seen to
    file.take(longest.saturating_sub(had).saturating_add(1))
        .read_to_end(start)
        .map_err(failed)?;
    if u64::try_from(start.len()).map_err(|_| VaultError::TooLarge)? > longest {
        return Err(VaultError::TooLarge);
    }
    Ok(())
}

/// The most plaintext of a file sealed whole that [`open_file`] takes
pub const WHOLE_MOST: u64 = 64 << 20;

/// A sealed file opened to be taken a piece at a time, of at most `most` bytes of plaintext. A stream is given chunk
/// by chunk, in the memory of two; a file sealed whole is read into memory and given as one piece, and takes at most
/// [`WHOLE_MOST`] however much the caller does. A link and a file that isn't sealed are refused.
///
/// As with any [`Opener`], what was given before an error is part of a damaged file: keep nothing of it until the end.
pub fn open_file(
    path: &Path,
    ring: &Keyring,
    most: u64,
) -> Result<Opener<Box<dyn Read + Send>>, VaultError> {
    let (file, start) = start_of_sealed(path)?;
    if start != MAGIC {
        let plain = read_opened(file, start, ring, most.min(WHOLE_MOST))?;
        return Ok(Opener::held(plain, ring));
    }
    let length = file.metadata().map_err(failed)?.len();
    // no further than the length that is checked, though the file grows
    let rest = file.take(length.saturating_sub(MAGIC.len() as u64));
    let from: Box<dyn Read + Send> = Box::new(Cursor::new(start).chain(rest));
    let opener = Opener::new(from, ring)?;
    if plain_size(length, &opener.head)? > most {
        return Err(VaultError::TooLarge);
    }
    Ok(opener)
}

/// The first 8 bytes of an ordinary file in a folder held open, or all it has, and what the file opened is: what a
/// caller asks which key a file says it was sealed with. None for a link, a pipe and the like. It waits as the readers
/// here do where another has a lease on the file. What `own` claims once it is open is never closed, and is None too
pub fn peek_in(
    folder: BorrowedFd<'_>,
    name: &OsStr,
    own: &dyn Fn(&File) -> bool,
) -> io::Result<Option<(Vec<u8>, Metadata)>> {
    let Some(file) = file::ordinary_in(folder, name, own)? else {
        return Ok(None);
    };
    let found = file.metadata()?;
    let mut start = Vec::with_capacity(8);
    file.take(8).read_to_end(&mut start)?;
    Ok(Some((start, found)))
}

/// The plaintext of a sealed file, a stream or a value sealed whole, of at most `most` bytes. A file that isn't sealed
/// is refused.
pub fn read_file(path: &Path, ring: &Keyring, most: u64) -> Result<Vec<u8>, VaultError> {
    let (file, start) = start_of_sealed(path)?;
    read_opened(file, start, ring, most)
}

/// What one of the person's own export files holds, as it is, of at most `most` bytes. Such files are in two places,
/// the records folder and, on an older install, `www/files*/`; they are never written to and never sealed, so a sealed
/// file is refused (`Sealed`). [`read_file`] is for everything Sanguity writes.
pub fn read_original(path: &Path, most: u64) -> Result<Vec<u8>, VaultError> {
    let (file, mut start) = start_of(path)?;
    if start == MAGIC || start == WHOLE {
        return Err(VaultError::Sealed);
    }
    let length = file.metadata().map_err(failed)?.len();
    if length > most {
        return Err(VaultError::TooLarge);
    }
    read_rest(file, &mut start, length, most)?;
    Ok(start)
}

/// Writes `path` anew (mode 600) through a temporary file of its own beside it, so that a failure or a stop leaves the
/// old file, or none, never part of one: `fill_in` writes it, it is synced and renamed over `path`, and the folder is
/// synced
fn replace<E: From<VaultError>>(
    path: &Path,
    fill_in: impl FnOnce(File) -> Result<File, E>,
) -> Result<(), E> {
    replace_by(&AtPath(path), path.as_os_str(), fill_in, |temporary| {
        Ok(fs::rename(temporary, path).map_err(failed)?)
    })?
    .ok(); // weakened: as in Python, the file is in place whether or not the folder syncs
    Ok(())
}

/// How a file, and what is made beside it, are reached: by path, or by name in a folder held open
trait Beside {
    /// An ordinary file opened to be read, as [`file::ordinary`]
    fn open(&self, name: &OsStr) -> io::Result<Option<File>>;
    /// What the name leads to, a link as itself
    fn found(&self, name: &OsStr) -> io::Result<Stat>;
    fn rename(&self, from: &OsStr, to: &OsStr) -> io::Result<()>;
    /// Makes a file that isn't there, mode 600 less the umask: a link or a file already there is never written through
    fn create(&self, name: &OsStr) -> io::Result<File>;
    fn remove(&self, name: &OsStr) -> io::Result<()>;
    /// The folder's record of its names on disk
    fn sync(&self) -> io::Result<()>;
}

/// By path: `name` is the whole path
struct AtPath<'a>(&'a Path);

impl Beside for AtPath<'_> {
    fn open(&self, name: &OsStr) -> io::Result<Option<File>> {
        file::ordinary(Path::new(name), OpenOptions::new().read(true), false)
    }

    fn found(&self, name: &OsStr) -> io::Result<Stat> {
        Ok(rustix::fs::lstat(name)?)
    }

    fn rename(&self, from: &OsStr, to: &OsStr) -> io::Result<()> {
        fs::rename(from, to)
    }

    fn create(&self, name: &OsStr) -> io::Result<File> {
        let mut options = OpenOptions::new();
        options.write(true).create_new(true);
        #[cfg(unix)]
        std::os::unix::fs::OpenOptionsExt::mode(&mut options, 0o600);
        options.open(name)
    }

    fn remove(&self, name: &OsStr) -> io::Result<()> {
        fs::remove_file(name)
    }

    fn sync(&self) -> io::Result<()> {
        let folder = self
            .0
            .parent()
            .filter(|folder| !folder.as_os_str().is_empty());
        File::open(folder.unwrap_or(Path::new("."))).and_then(|folder| folder.sync_all())
    }
}

/// A folder held open, and what is its caller's own among the files there
struct InFolder<'a> {
    folder: BorrowedFd<'a>,
    own: &'a dyn Fn(&File) -> bool,
}

/// In a folder held open: `name` is a name there
impl Beside for InFolder<'_> {
    fn open(&self, name: &OsStr) -> io::Result<Option<File>> {
        file::ordinary_in(self.folder, name, self.own)
    }

    fn found(&self, name: &OsStr) -> io::Result<Stat> {
        Ok(rustix::fs::statat(
            self.folder,
            name,
            AtFlags::SYMLINK_NOFOLLOW,
        )?)
    }

    fn rename(&self, from: &OsStr, to: &OsStr) -> io::Result<()> {
        Ok(rustix::fs::renameat(self.folder, from, self.folder, to)?)
    }

    fn create(&self, name: &OsStr) -> io::Result<File> {
        let flags = OFlags::WRONLY | OFlags::CREATE | OFlags::EXCL | OFlags::CLOEXEC;
        let file = rustix::fs::openat(self.folder, name, flags, Mode::RUSR | Mode::WUSR)?;
        Ok(File::from(file))
    }

    fn remove(&self, name: &OsStr) -> io::Result<()> {
        Ok(rustix::fs::unlinkat(self.folder, name, AtFlags::empty())?)
    }

    fn sync(&self) -> io::Result<()> {
        let flags = OFlags::RDONLY | OFlags::DIRECTORY | OFlags::CLOEXEC;
        File::from(rustix::fs::openat(self.folder, ".", flags, Mode::empty())?).sync_all()
    }
}

/// [`replace`], with the putting in place left to `place`, which is given the temporary's name; and whether the
/// folder's record of the file was synced
fn replace_by<E: From<VaultError>>(
    beside: &impl Beside,
    name: &OsStr,
    fill_in: impl FnOnce(File) -> Result<File, E>,
    place: impl FnOnce(&OsStr) -> Result<(), E>,
) -> Result<io::Result<()>, E> {
    let mut random = [0; 6];
    getrandom::fill(&mut random).map_err(|_| VaultError::NoRandom)?;
    let mut temporary = OsString::from(name);
    temporary.push(".");
    random
        .iter()
        .for_each(|byte| temporary.push(format!("{byte:02x}")));
    temporary.push(".tmp");
    let file = beside.create(&temporary).map_err(failed)?;
    // the umask may have taken from the owner too. Set before the rename, so that nothing is left to do once the file
    // is in place
    #[cfg(unix)]
    file.set_permissions(std::os::unix::fs::PermissionsExt::from_mode(0o600))
        .ok(); // weakened: a file system without modes still takes the file, which is nobody else's either way
    fill_in(file)
        .and_then(|file| {
            file.sync_all().map_err(failed)?;
            drop(file);
            place(&temporary)
        })
        .inspect_err(|_| {
            beside.remove(&temporary).ok(); // weakened: the first error is the one to tell
        })?;
    Ok(beside.sync())
}

/// Seals `data` whole with the current key and puts it at `path`
pub fn write_file(path: &Path, ring: &Keyring, data: &[u8]) -> Result<(), VaultError> {
    let sealed = seal::seal(ring.current(), data)?;
    replace(path, |mut file| {
        file.write_all(&sealed).map_err(failed)?;
        Ok(file)
    })
}

/// Puts at `path` a stream of what `fill` writes, sealed with the current key, as [`write_file`] puts a value there.
/// Where `fill` fails, its error is given and `path` is as it was.
pub fn write_stream<E: From<VaultError>>(
    path: &Path,
    ring: &Keyring,
    fill: impl FnOnce(&mut Sealer<File>) -> Result<(), E>,
) -> Result<(), E> {
    replace(path, |out| sealed(out, ring.current(), fill))
}

/// Seals the sealed file at `path` again with the current key, in the form key rotation keeps (`atrest._reseal`). A
/// file that isn't sealed is refused (`NotSealed`): a caller that meets a plain value leaves it as it is and counts it.
/// The error says which side failed. The file is as it was, but where the new one was put in place before the failure:
/// `Unsynced`, or an error of `under`'s own after it called what it was given. The new file has the old one's rights
/// for its owner, and with `keep_times` its times, before it takes its place.
///
/// `under` is asked to put it there, once it is written and on disk: it calls what it is given, holding whatever keeps
/// others from writing the file meanwhile. That puts the new file in place only where `path` still holds the file that
/// was read, unchanged, and is `Changed` otherwise, as where `under` doesn't call it.
///
/// A stream is sealed again a chunk at a time, whatever its length, in the memory of two chunks of 1 MiB beside the one
/// being written. A value sealed whole is read into memory and sealed again where it lies, which takes as much as the
/// file and one byte; one of more than `most` bytes of plaintext, or than can be sealed in one piece, is refused by its
/// length (`TooLarge`).
pub fn reseal_file<E: From<ResealError>>(
    path: &Path,
    ring: &Keyring,
    most: u64,
    keep_times: bool,
    under: impl FnOnce(&mut dyn FnMut() -> Result<(), ResealError>) -> Result<(), E>,
) -> Result<(), E> {
    let name = path.as_os_str();
    resealed(&AtPath(path), name, ring, most, keep_times, under)
}

/// [`reseal_file`] of a name in a folder held open: the file is read, and the new one made and put in its place, in
/// that folder, wherever its path leads by then. `under` answers for whether the folder is still where it was. What
/// `own` claims once it is open to be read is never closed, and is refused as no ordinary file (`NotAFile`)
pub fn reseal_file_in<E: From<ResealError>>(
    folder: BorrowedFd<'_>,
    name: &OsStr,
    ring: &Keyring,
    most: u64,
    keep_times: bool,
    own: &dyn Fn(&File) -> bool,
    under: impl FnOnce(&mut dyn FnMut() -> Result<(), ResealError>) -> Result<(), E>,
) -> Result<(), E> {
    let held = InFolder { folder, own };
    resealed(&held, name, ring, most, keep_times, under)
}

/// [`reseal_file`] of what is at `name`, as `beside` reaches it
fn resealed<E: From<ResealError>>(
    beside: &impl Beside,
    name: &OsStr,
    ring: &Keyring,
    most: u64,
    keep_times: bool,
    under: impl FnOnce(&mut dyn FnMut() -> Result<(), ResealError>) -> Result<(), E>,
) -> Result<(), E> {
    let (file, start) = started(beside.open(name))
        .and_then(of_sealed)
        .map_err(ResealError::Reading)?;
    let was = file
        .metadata()
        .map_err(|error| ResealError::Reading(failed(error)))?;
    let keep = keep_of(&was, keep_times).map_err(ResealError::Reading)?;
    // what the file is when it is read, as the system tells of a name in a folder
    let read =
        rustix::fs::fstat(&file).map_err(|error| ResealError::Reading(failed(error.into())))?;
    let to = Placed {
        beside,
        name,
        was: read,
    };
    // reading and writing take turns: a failure is a write's unless the opener says otherwise
    let unread = Cell::new(false);
    if start == WHOLE {
        // the file stays open until the new one is in its place
        let data = resealed_whole(&file, start, ring, most)?;
        let fill = |mut out: File| {
            out.write_all(&data).map_err(failed)?;
            Ok(out)
        };
        return put(&to, keep, fill, under, &unread);
    }
    let mut opener =
        Opener::new(start.as_slice().chain(file), ring).map_err(ResealError::Reading)?;
    let fill = |out| {
        sealed(out, ring.current(), |to| {
            while let Some(chunk) = opener.next_chunk().inspect_err(|_| unread.set(true))? {
                to.write(chunk)?;
            }
            Ok(())
        })
    };
    put(&to, keep, fill, under, &unread)
}

/// Why a resealed file was not put in place
enum Stop<E> {
    Vault(VaultError),
    Told(E),
}

impl<E> From<VaultError> for Stop<E> {
    fn from(error: VaultError) -> Self {
        Self::Vault(error)
    }
}

/// The file that is to be replaced: how it is reached, its name there, and what it was when it was read
struct Placed<'a, B> {
    beside: &'a B,
    name: &'a OsStr,
    was: Stat,
}

impl<B: Beside> Placed<'_, B> {
    /// Whether the name still holds the file that was read, with nothing of it changed
    fn unchanged(&self) -> bool {
        let of = |found: &Stat| {
            let which = (found.st_dev, found.st_ino, found.st_size);
            (which, found.st_ctime, found.st_ctime_nsec)
        };
        self.beside
            .found(self.name)
            .is_ok_and(|now| of(&now) == of(&self.was))
    }
}

/// Writes what `fill` does beside the file, and has `under` put it in its place
fn put<E: From<ResealError>>(
    to: &Placed<'_, impl Beside>,
    keep: Keep,
    fill: impl FnOnce(File) -> Result<File, VaultError>,
    under: impl FnOnce(&mut dyn FnMut() -> Result<(), ResealError>) -> Result<(), E>,
    unread: &Cell<bool>,
) -> Result<(), E> {
    let done = replace_by(
        to.beside,
        to.name,
        |out| Ok(fill(out).and_then(|file| kept(file, keep))?),
        |temporary| {
            let mut placed = false;
            under(&mut || {
                if !to.unchanged() {
                    return Err(ResealError::Changed);
                }
                to.beside
                    .rename(temporary, to.name)
                    .map_err(|error| ResealError::Writing(failed(error)))?;
                placed = true;
                Ok(())
            })
            .map_err(Stop::Told)?;
            if placed {
                Ok(())
            } else {
                Err(Stop::Told(ResealError::Changed.into()))
            }
        },
    );
    match done {
        Ok(Ok(())) => Ok(()),
        Ok(Err(_)) => Err(ResealError::Unsynced.into()),
        Err(Stop::Vault(error)) if unread.get() => Err(ResealError::Reading(error).into()),
        Err(Stop::Vault(error)) => Err(ResealError::Writing(error).into()),
        Err(Stop::Told(error)) => Err(error),
    }
}

/// What the new file is given of the old one
#[derive(Clone, Copy)]
struct Keep {
    mode: u32,
    times: Option<FileTimes>,
}

/// The owner's rights of the file that was opened, and its times where they are kept
fn keep_of(found: &Metadata, keep_times: bool) -> Result<Keep, VaultError> {
    let times = if keep_times {
        let modified = found.modified().map_err(failed)?;
        let times = FileTimes::new().set_modified(modified);
        Some(times.set_accessed(found.accessed().map_err(failed)?))
    } else {
        None
    };
    Ok(Keep {
        mode: found.mode() & 0o700,
        times,
    })
}

/// Gives a new file, written all of it, what is kept of the old one
fn kept(file: File, keep: Keep) -> Result<File, VaultError> {
    file.set_permissions(Permissions::from_mode(keep.mode)).ok(); // weakened: as in `replace`, a file system without modes still takes the file
    if let Some(times) = keep.times {
        file.set_times(times).map_err(failed)?;
    }
    Ok(file)
}

/// A value sealed whole, read and sealed again with the current key where it lies
fn resealed_whole(
    file: &File,
    mut data: Vec<u8>,
    ring: &Keyring,
    most: u64,
) -> Result<Zeroizing<Vec<u8>>, ResealError> {
    let read = |data: &mut Vec<u8>| {
        let length = file.metadata().map_err(failed)?.len();
        let plain = plain_size(length, data)?;
        if plain > most {
            return Err(VaultError::TooLarge);
        }
        seal::sealable(usize::try_from(plain).map_err(|_| VaultError::TooLarge)?)?;
        let length = usize::try_from(length).map_err(|_| VaultError::TooLarge)?;
        let left = length.saturating_sub(data.len());
        // a byte more, so that a file that grows while it is read is seen to
        data.try_reserve_exact(left.saturating_add(1))
            .map_err(|_| VaultError::TooLarge)?;
        let longest = u64::try_from(left).map_err(|_| VaultError::TooLarge)?;
        file.take(longest.saturating_add(1))
            .read_to_end(data)
            .map_err(failed)?;
        if data.len() != length {
            return Err(VaultError::Damaged);
        }
        Ok(())
    };
    read(&mut data).map_err(ResealError::Reading)?;
    // holds the plaintext for the moment between the two keys
    let mut data = Zeroizing::new(data);
    seal::reseal_in_place(ring, &mut data).map_err(|error| match error {
        VaultError::NoRandom => ResealError::Writing(error),
        _ => ResealError::Reading(error),
    })?;
    Ok(data)
}

#[cfg(test)]
#[path = "../tests/unit/stream_writers.rs"]
mod writer_tests;
