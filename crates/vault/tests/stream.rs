//! Sealed streams and files against what `server/crypto.py` wrote (`python3 tools/pycompat_data.py sealed_stream`),
//! with made-up keys.

mod again;

use std::cell::Cell;
use std::ffi::OsStr;
use std::fs;
use std::io::{self, ErrorKind, Read};
use std::os::fd::AsFd;
use std::path::{Path, PathBuf};
use std::rc::Rc;

use aes_gcm::aead::{Aead, KeyInit, Payload};
use aes_gcm::{Aes256Gcm, Nonce};
use proptest::prelude::*;
use sha2::{Digest, Sha256};
use vault::error::VaultError;
use vault::key::{DataKey, Keyring};
use vault::seal;
use vault::stream::{
    CHUNK, Opener, ResealError, WHOLE_MOST, open_chunks, open_file, peek_in, plain_size, read_file,
    read_original, reseal_file, reseal_file_in, write_file, write_stream,
};

/// The folder `path` is in, held open, and its name there
fn held(path: &Path) -> io::Result<(fs::File, &OsStr)> {
    let folder = path.parent().ok_or(ErrorKind::InvalidInput)?;
    let name = path.file_name().ok_or(ErrorKind::InvalidInput)?;
    Ok((fs::File::open(folder)?, name))
}

fn peek(path: &Path) -> io::Result<Option<(Vec<u8>, fs::Metadata)>> {
    let (folder, name) = held(path)?;
    peek_in(folder.as_fd(), name, &|_| false)
}

/// Sealed again, the new file put in place as it is asked for
fn resealed(path: &Path, ring: &Keyring, most: u64) -> Result<(), ResealError> {
    reseal_file(path, ring, most, false, |swap| swap())
}

const TABLE: &str = include_str!("data/sealed_stream.tsv");

/// A limit no file here comes near
const MOST: u64 = 16 << 20;

fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|byte| format!("{byte:02x}")).collect()
}

fn unhex(text: &str) -> Option<Vec<u8>> {
    if !text.len().is_multiple_of(2) {
        return None;
    }
    text.as_bytes()
        .chunks(2)
        .map(|pair| u8::from_str_radix(std::str::from_utf8(pair).ok()?, 16).ok())
        .collect()
}

/// The columns after the first of every line that starts with `kind`, with the line's number
fn rows(kind: &str, count: usize) -> Vec<(usize, Vec<&'static str>)> {
    let found: Vec<_> = TABLE
        .lines()
        .enumerate()
        .filter_map(|(at, line)| {
            let mut columns = line.split('\t');
            (columns.next() == Some(kind)).then(|| (at + 1, columns.collect()))
        })
        .collect();
    assert_eq!(found.len(), count, "rows of {kind}");
    found
}

fn check(differ: &[String]) {
    let first: Vec<&String> = differ.iter().take(5).collect();
    assert!(
        differ.is_empty(),
        "{} differ, the first: {first:#?}",
        differ.len()
    );
}

/// The made-up keys the table was written with: bytes 0 to 31, and SHA-256 of `made-up key 1`
fn current_bytes() -> [u8; 32] {
    let mut bytes = [0; 32];
    for (byte, n) in bytes.iter_mut().zip(0..) {
        *byte = n;
    }
    bytes
}

fn older_bytes() -> [u8; 32] {
    Sha256::digest(b"made-up key 1").into()
}

fn current() -> DataKey {
    DataKey::from_bytes(current_bytes())
}

fn older() -> DataKey {
    DataKey::from_bytes(older_bytes())
}

fn ring() -> Result<Keyring, VaultError> {
    Keyring::handed_over(vec![current(), older()])
}

fn bytes_of(name: &str) -> Option<[u8; 32]> {
    match name {
        "current" => Some(current_bytes()),
        "older" => Some(older_bytes()),
        _ => None,
    }
}

/// A stream of `plain`, put together here as the format says it, with a prefix the test chooses: the vault takes none
fn built(key: &[u8; 32], prefix: &[u8], chunk: usize, plain: &[u8]) -> Option<Vec<u8>> {
    let size = u32::try_from(chunk).ok()?.to_be_bytes();
    let id = Sha256::digest(key);
    let head = [b"SGS1".as_slice(), id.get(..4)?, prefix, &size].concat();
    let cipher = Aes256Gcm::new(&(*key).into());
    let pieces: Vec<&[u8]> = if plain.is_empty() {
        vec![plain]
    } else {
        plain.chunks(chunk).collect()
    };
    let mut out = head.clone();
    for (n, piece) in pieces.iter().enumerate() {
        let last = u8::from(n + 1 == pieces.len());
        let number = u32::try_from(n).ok()?.to_be_bytes();
        let nonce: [u8; 12] = [prefix, &number, &[last]].concat().try_into().ok()?;
        let with_head = Payload {
            msg: piece,
            aad: &head,
        };
        out.extend(cipher.encrypt(&Nonce::from(nonce), with_head).ok()?);
    }
    Some(out)
}

/// Every chunk an opener gives, joined, and how it ends
fn opened(ring: &Keyring, sealed: &[u8]) -> (Vec<u8>, Result<(), VaultError>) {
    let mut got = Vec::new();
    let end = Opener::new(sealed, ring).and_then(|mut opener| {
        while let Some(chunk) = opener.next_chunk()? {
            got.extend_from_slice(chunk);
        }
        Ok(())
    });
    (got, end)
}

fn chunk_lengths(ring: &Keyring, sealed: &[u8]) -> Result<Vec<usize>, VaultError> {
    let mut opener = Opener::new(sealed, ring)?;
    let mut lengths = Vec::new();
    while let Some(chunk) = opener.next_chunk()? {
        lengths.push(chunk.len());
    }
    Ok(lengths)
}

/// The stream written of `plain`, given in pieces that end at `cuts`
fn sealed_in_pieces(key: DataKey, plain: &[u8], cuts: &[usize]) -> Result<Vec<u8>, VaultError> {
    let io = |error: io::Error| VaultError::Io(error.kind());
    let folder = Folder::new().map_err(io)?;
    let path = folder.0.join("made-up");
    write_stream(&path, &Keyring::handed_over(vec![key])?, |to| {
        let mut rest = plain;
        for &cut in cuts {
            let (piece, after) = rest.split_at(cut.min(rest.len()));
            to.write(piece)?;
            rest = after;
        }
        to.write(rest)
    })?;
    fs::read(&path).map_err(io)
}

fn sealed(plain: &[u8]) -> Result<Vec<u8>, VaultError> {
    sealed_in_pieces(current(), plain, &[])
}

/// What the table says is wrong, as the vault says it. Where Python says it is no stream, one that starts as a stream
/// does and is too short for its head is damaged.
fn refusal(how: &str, sealed: &[u8]) -> Option<Result<(), VaultError>> {
    Some(match how {
        "ok" => Ok(()),
        "!unknown" => Err(VaultError::UnknownKey),
        "!damaged" => Err(VaultError::Damaged),
        "!notstream" if sealed.starts_with(b"SGS1") => Err(VaultError::Damaged),
        "!notstream" => Err(VaultError::NotSealed),
        _ => return None,
    })
}

/// The chunk size a whole head says, where it is outside 1 to 1 MiB
fn size_refused(sealed: &[u8]) -> bool {
    let size = sealed.get(15..19).and_then(|four| four.try_into().ok());
    sealed.starts_with(b"SGS1")
        && size.is_some_and(|four| !(1..=1 << 20).contains(&u32::from_be_bytes(four)))
}

#[test]
fn opens_what_python_wrote() {
    let ring = ring().unwrap();
    for (line, columns) in rows("stream", 10) {
        let [key, chunk, plain, python] = columns[..] else {
            panic!("line {line}: not four columns")
        };
        let (plain, python) = (unhex(plain).unwrap(), unhex(python).unwrap());
        let chunk = chunk.parse().unwrap();
        // what is put together here is what Python wrote, so it stands for Python below
        let here = built(&bytes_of(key).unwrap(), &python[8..15], chunk, &plain);
        assert_eq!(here.as_ref(), Some(&python), "line {line}");
        assert_eq!(opened(&ring, &python), (plain, Ok(())), "line {line}");
    }
}

/// Python's SHA-256 of streams of 1 MiB chunks: what is put together here has it, opens, and is what `Sealer` writes
#[test]
fn exact_multiples_have_a_full_last_chunk() {
    let ring = ring().unwrap();
    let lengths: [&[usize]; 3] = [&[CHUNK - 1], &[CHUNK], &[CHUNK, CHUNK, 1]];
    for ((line, columns), lengths) in rows("large", 3).into_iter().zip(lengths) {
        let [key, chunk, size, prefix, sha] = columns[..] else {
            panic!("line {line}: not five columns")
        };
        assert_eq!(chunk.parse(), Ok(CHUNK), "line {line}");
        let plain = vec![1; size.parse().unwrap()];
        let bytes = bytes_of(key).unwrap();
        let python = built(&bytes, &unhex(prefix).unwrap(), CHUNK, &plain).unwrap();
        assert_eq!(hex(&Sha256::digest(&python)), sha, "line {line}");
        assert_eq!(chunk_lengths(&ring, &python), Ok(lengths.to_vec()));
        assert_eq!(opened(&ring, &python), (plain.clone(), Ok(())));

        // in one write, and in pieces that end on and beside the chunk's edge
        for cuts in [&[][..], &[CHUNK], &[CHUNK - 1, 2], &[1, CHUNK, 1]] {
            let ours = sealed_in_pieces(DataKey::from_bytes(bytes), &plain, cuts).unwrap();
            let same = built(&bytes, &ours[8..15], CHUNK, &plain).unwrap();
            assert!(ours == same, "line {line}: not the stream, cut at {cuts:?}");
        }
    }
}

#[test]
fn what_python_opens_and_refuses() {
    let ring = ring().unwrap();
    let mut differ = Vec::new();
    for (line, columns) in rows("open", 362) {
        let [stream, given, how] = columns[..] else {
            panic!("line {line}: not three columns")
        };
        let (stream, given) = (unhex(stream).unwrap(), unhex(given).unwrap());
        // the one difference: Python takes any chunk size a key holder wrote
        let expected = if size_refused(&stream) && how != "!unknown" {
            (Vec::new(), Err(VaultError::Damaged))
        } else {
            (given, refusal(how, &stream).unwrap())
        };
        let got = opened(&ring, &stream);
        if got != expected {
            differ.push(format!(
                "line {line}: Python {how}, Rust {:?} after {} bytes",
                got.1,
                got.0.len()
            ));
        }
    }
    check(&differ);
}

/// `tests/test_offsite.py`'s V7 (three streams at chunk 16, a prefix of zeros) and V8 (an off-site copy, 1 MiB chunks),
/// all under its V2, the outer key of the key bytes 0 to 31
#[test]
fn the_vectors_of_the_python_tests_open() {
    let v7_27 = "53475331ac8a5c850000000000000000000010e380c0dfb7876bcb0578bc9e5c7c9d1a4fbb61ba451815a1a71fdaff\
                 b2b8427b234f231838bcb12c3b0767861a50d8ea0c70e8b4c182f6ed0df454";
    let v7_0 = "53475331ac8a5c85000000000000000000001081f3fc6d6561837b4fd7e8aabc45f13f";
    let v7_32 = "53475331ac8a5c850000000000000000000010f8b0b6be90af49fe2d5693be711dbe3a1e1d2e857ec17c97f7740e40ae8e\
                 7e4401651729599f89191f3507c4e09912a69ac522f093bfd3a9f3df9f162d63249f";
    let v8 = "53475331ac8a5c8500000000000000001000001b9e15f8efb78052b6aeaafd2f9541b3fb8da9d1512283ae9707be3790e\
              5dd12fcfbfa99981a7769bcec78";
    let v2 = "0a17288bac00058e83250b6b5e73a66b777470def39a9e1aa1a979c9888871db";
    let outer = DataKey::from_bytes(unhex(v2).unwrap().try_into().unwrap());
    let ring = Keyring::handed_over(vec![outer]).unwrap();
    let text = b"Zq7 fictional backup bytes!";
    for (stream, plain) in [
        (v7_27, text.to_vec()),
        (v7_0, Vec::new()),
        (v7_32, vec![b'A'; 32]),
    ] {
        assert_eq!(opened(&ring, &unhex(stream).unwrap()), (plain, Ok(())));
    }
    assert_eq!(opened(&ring, &unhex(v8).unwrap()), (text.to_vec(), Ok(())));
}

#[test]
fn damage_is_refused() {
    let ring = ring().unwrap();
    let key = current_bytes();
    // chunks of 16, 16 and 8, and three full ones
    for length in [40, 48] {
        let plain: Vec<u8> = (0..length).collect();
        let good = built(&key, &[7; 7], 16, &plain).unwrap();
        assert_eq!(opened(&ring, &good), (plain.clone(), Ok(())));
        let refused = |changed: &[u8]| {
            let (got, end) = opened(&ring, changed);
            // nothing but whole chunks of what was sealed, in order, before the refusal
            end.is_err()
                && got.len() < plain.len()
                && got.len() % 16 == 0
                && plain.starts_with(&got)
        };
        // every byte of the head and of the chunks, every way
        for at in 0..good.len() {
            for flip in 1..=u8::MAX {
                let mut changed = good.clone();
                changed[at] ^= flip;
                // the last chunk's text: what comes before it is as it was
                assert!(refused(&changed), "byte {at} ^ {flip}");
            }
        }
        for cut in 0..good.len() {
            assert!(refused(&good[..cut]), "cut to {cut}");
        }
        let (head, chunks) = good.split_at(19);
        let (a, rest) = chunks.split_at(32);
        let (b, c) = rest.split_at(32);
        for (what, parts) in [
            ("first two swapped", vec![head, b, a, c]),
            ("last two swapped", vec![head, a, c, b]),
            ("the ends swapped", vec![head, c, b, a]),
            ("the first missing", vec![head, b, c]),
            ("the middle missing", vec![head, a, c]),
            ("the last missing", vec![head, a, b]),
            ("one twice", vec![head, a, a, b, c]),
            ("one added", vec![head, a, b, c, c]),
            ("a byte added", vec![head, a, b, c, b"\0"]),
            ("a tag's length added", vec![head, a, b, c, &[0; 16]]),
            ("the whole again", vec![head, a, b, c, chunks]),
            ("no chunks", vec![head]),
        ] {
            assert!(refused(&parts.concat()), "{what}");
        }
    }
    // the flag that says a chunk is the last, on the first of two
    let cipher = Aes256Gcm::new(&key.into());
    let good = built(&key, &[7; 7], 16, &[5; 32]).unwrap();
    let head = &good[..19];
    let chunk = |number: u8, last: u8| {
        let nonce = [7, 7, 7, 7, 7, 7, 7, 0, 0, 0, number, last];
        let with_head = Payload {
            msg: &[5; 16],
            aad: head,
        };
        cipher.encrypt(&Nonce::from(nonce), with_head).unwrap()
    };
    for (first, second) in [((0, 1), (1, 0)), ((0, 1), (1, 1)), ((0, 0), (1, 0))] {
        let moved = [head, &chunk(first.0, first.1), &chunk(second.0, second.1)].concat();
        assert_eq!(opened(&ring, &moved).1, Err(VaultError::Damaged));
    }
}

/// Counts what is asked of it and what it gave
struct Counting<'a> {
    data: &'a [u8],
    asked: Rc<Cell<usize>>,
    given: Rc<Cell<usize>>,
    largest: Rc<Cell<usize>>,
}

impl Read for Counting<'_> {
    fn read(&mut self, into: &mut [u8]) -> io::Result<usize> {
        self.asked.set(self.asked.get() + into.len());
        self.largest.set(self.largest.get().max(into.len()));
        let count = self.data.read(into)?;
        self.given.set(self.given.get() + count);
        Ok(count)
    }
}

fn counting(data: &[u8]) -> Counting<'_> {
    Counting {
        data,
        asked: Rc::default(),
        given: Rc::default(),
        largest: Rc::default(),
    }
}

#[test]
fn a_chunk_size_above_1_mib_or_0_is_refused_before_reading_on() {
    let ring = ring().unwrap();
    let good = built(&current_bytes(), &[7; 7], 16, &[5; 40]).unwrap();
    for size in [0, (1 << 20) + 1, 1 << 24, 1 << 31, u32::MAX] {
        let mut changed = good.clone();
        changed[15..19].copy_from_slice(&size.to_be_bytes());
        changed.resize(4096, 0);
        let reader = counting(&changed);
        let asked = Rc::clone(&reader.asked);
        assert_eq!(
            Opener::new(reader, &ring).err(),
            Some(VaultError::Damaged),
            "{size}"
        );
        assert!(asked.get() <= 19, "{size}: asked for {}", asked.get());
    }
    for size in [1, 16, 1 << 20] {
        let good = built(&current_bytes(), &[7; 7], size, &[5; 1]).unwrap();
        assert_eq!(opened(&ring, &good), (vec![5], Ok(())), "{size}");
    }
}

#[test]
fn nothing_after_a_bad_chunk() {
    let ring = ring().unwrap();
    let good = built(&current_bytes(), &[7; 7], 16, &[5; 56]).unwrap();
    for bad in 0..4 {
        let mut changed = good.clone();
        changed[19 + bad * 32] ^= 1;
        let reader = counting(&changed);
        let given = Rc::clone(&reader.given);
        let mut opener = Opener::new(reader, &ring).unwrap();
        for _ in 0..bad {
            assert_eq!(opener.next_chunk(), Ok(Some([5; 16].as_slice())));
        }
        assert_eq!(opener.next_chunk(), Err(VaultError::Damaged), "{bad}");
        let read = given.get();
        for _ in 0..3 {
            assert_eq!(opener.next_chunk(), Err(VaultError::Damaged), "{bad}");
        }
        assert_eq!(given.get(), read, "read on after chunk {bad}");
    }
    // and after the last, nothing more, however often it is asked
    let mut opener = Opener::new(good.as_slice(), &ring).unwrap();
    for length in [16, 16, 16, 8] {
        assert_eq!(opener.next_chunk().unwrap().map(<[u8]>::len), Some(length));
    }
    for _ in 0..3 {
        assert_eq!(opener.next_chunk(), Ok(None));
    }
}

/// Gives at most `most` bytes a time, is interrupted before each, and fails once at byte `fail`
struct Unsteady<'a> {
    data: &'a [u8],
    most: usize,
    interrupt: bool,
    fail: Option<usize>,
    at: usize,
}

impl Read for Unsteady<'_> {
    fn read(&mut self, into: &mut [u8]) -> io::Result<usize> {
        self.interrupt = !self.interrupt;
        if self.interrupt {
            return Err(ErrorKind::Interrupted.into());
        }
        let mut most = self.most.min(into.len());
        if let Some(fail) = self.fail {
            if self.at == fail {
                self.fail = None;
                return Err(ErrorKind::TimedOut.into());
            }
            most = most.min(fail - self.at);
        }
        let count = self
            .data
            .read(into.get_mut(..most).ok_or(ErrorKind::Other)?)?;
        self.at += count;
        Ok(count)
    }
}

fn unsteady(data: &[u8], most: usize, fail: Option<usize>) -> Unsteady<'_> {
    Unsteady {
        data,
        most,
        interrupt: false,
        fail,
        at: 0,
    }
}

/// A failed read is no end of the stream, however the reader goes on
#[test]
fn a_failed_read_stays_failed() {
    let ring = ring().unwrap();
    let good = built(&current_bytes(), &[7; 7], 16, &[5; 40]).unwrap();
    let failed = Err(VaultError::Io(ErrorKind::TimedOut));
    for fail in 0..good.len() {
        let mut opener = match Opener::new(unsteady(&good, 5, Some(fail)), &ring) {
            Ok(opener) => opener,
            Err(error) => {
                assert!(fail < 19, "{fail}");
                assert_eq!(Err::<(), _>(error), failed);
                continue;
            }
        };
        let end = loop {
            match opener.next_chunk() {
                Ok(Some(_)) => {}
                end => break end.map(|_| ()),
            }
        };
        assert_eq!(end, failed, "{fail}");
        assert_eq!(opener.next_chunk().map(|_| ()), failed, "{fail}");
    }
}

#[test]
fn memory_stays_at_two_chunks() {
    let ring = ring().unwrap();
    // opening: never more than one chunk read ahead of the one given
    let good = built(&current_bytes(), &[7; 7], 16, &[5; 160]).unwrap();
    let reader = counting(&good);
    let (given, largest) = (Rc::clone(&reader.given), Rc::clone(&reader.largest));
    let mut opener = Opener::new(reader, &ring).unwrap();
    for n in 0..10 {
        assert_eq!(opener.next_chunk(), Ok(Some([5; 16].as_slice())));
        assert!(
            given.get() <= 19 + (n + 2) * 32,
            "chunk {n}: {}",
            given.get()
        );
    }
    assert_eq!(opener.next_chunk(), Ok(None));
    assert!(largest.get() <= 32, "asked for {} at once", largest.get());
}

/// What `plain_size` says, against Python's: the same, but for a chunk size no stream here has
#[test]
fn plain_size_matches_python() {
    let mut differ = Vec::new();
    for (line, columns) in rows("size", 261) {
        let [length, head, python] = columns[..] else {
            panic!("line {line}: not three columns")
        };
        let (length, head) = (length.parse().unwrap(), unhex(head).unwrap());
        let expected = if size_refused(&head) {
            Err(VaultError::Damaged)
        } else {
            Ok(python.parse::<u64>().unwrap())
        };
        let got = plain_size(length, &head);
        if got != expected {
            differ.push(format!("line {line}: Python {python}, Rust {got:?}"));
        }
    }
    check(&differ);
    // only the first 19 bytes are looked at, and no number is too large
    let mut head = built(&current_bytes(), &[7; 7], 16, &[5; 40]).unwrap();
    assert_eq!(plain_size(107, &head), Ok(40));
    head[15..19].copy_from_slice(&1u32.to_be_bytes());
    let body = u64::MAX - 19;
    assert_eq!(
        plain_size(u64::MAX, &head),
        Ok(body - 16 * body.div_ceil(17))
    );
}

/// A folder of its own where temporary files go, removed when dropped. Not under `target/`: a checkout's filesystem may
/// give every file the same mode, whatever it was made with
struct Folder(PathBuf);

impl Folder {
    fn new() -> io::Result<Self> {
        let mut random = [0; 8];
        getrandom::fill(&mut random).map_err(|_| ErrorKind::Other)?;
        let path = std::env::temp_dir().join(format!("made-up-{}", hex(&random)));
        fs::create_dir_all(&path)?;
        Ok(Self(path))
    }

    fn names(&self) -> io::Result<Vec<String>> {
        let mut names = fs::read_dir(&self.0)?
            .map(|entry| Ok(entry?.file_name().to_string_lossy().into_owned()))
            .collect::<io::Result<Vec<_>>>()?;
        names.sort();
        Ok(names)
    }
}

impl Drop for Folder {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).ok();
    }
}

#[cfg(unix)]
fn mode(path: &Path) -> io::Result<u32> {
    use std::os::unix::fs::PermissionsExt;
    Ok(fs::metadata(path)?.permissions().mode() & 0o777)
}

#[test]
fn read_file_matches_python() {
    let ring = ring().unwrap();
    let folder = Folder::new().unwrap();
    let path = folder.0.join("made-up");
    let mut differ = Vec::new();
    for (line, columns) in rows("file", 18) {
        let [file, given, how] = columns[..] else {
            panic!("line {line}: not three columns")
        };
        let file = unhex(file).unwrap();
        fs::write(&path, &file).unwrap();
        let expected = match how {
            "ok" => Ok(unhex(given).unwrap()),
            // too short to hold a key's id, which Python calls an unknown key
            "!unknown" if file.len() < 8 => Err(VaultError::Damaged),
            _ => Err(refusal(how, &file).unwrap().unwrap_err()),
        };
        // each function takes its own kind of file, and refuses the other's
        let got = if file.starts_with(b"SGE1") || file.starts_with(b"SGS1") {
            let original = read_original(&path, MOST);
            assert_eq!(original, Err(VaultError::Sealed), "line {line}");
            read_file(&path, &ring, MOST)
        } else {
            let strict = read_file(&path, &ring, MOST);
            assert_eq!(strict, Err(VaultError::NotSealed), "line {line}");
            read_original(&path, MOST)
        };
        if got != expected {
            differ.push(format!(
                "line {line}: Python {how}, Rust {:?}",
                got.map(|plain| plain.len())
            ));
        }
    }
    check(&differ);
    assert_eq!(
        read_file(&folder.0.join("none"), &ring, MOST),
        Err(VaultError::Io(ErrorKind::NotFound))
    );
    assert_eq!(read_file(&folder.0, &ring, MOST), Err(VaultError::NotAFile));
}

#[test]
fn write_file_seals_whole_with_the_current_key() {
    let ring = ring().unwrap();
    let folder = Folder::new().unwrap();
    let path = folder.0.join("made-up.json");
    for data in [b"made up".to_vec(), Vec::new(), vec![3; CHUNK + 1]] {
        assert_eq!(write_file(&path, &ring, &data), Ok(()));
        let length = fs::metadata(&path).map(|file| file.len()).ok();
        assert_eq!(length, u64::try_from(data.len() + 36).ok());
        let on_disk = fs::read(&path).unwrap();
        assert_eq!(seal::open(&ring, &on_disk), Ok(data.clone()));
        assert!(!seal::needs_resealing(&ring, &on_disk));
        assert_eq!(read_file(&path, &ring, MOST), Ok(data));
        #[cfg(unix)]
        assert_eq!(mode(&path).unwrap(), 0o600);
        assert_eq!(folder.names().unwrap(), ["made-up.json"]);
    }
    #[cfg(unix)]
    {
        // a link is replaced, never written through
        let (target, link) = (folder.0.join("target"), folder.0.join("link"));
        fs::write(&target, b"left alone").unwrap();
        std::os::unix::fs::symlink(&target, &link).unwrap();
        write_file(&link, &ring, b"made up").unwrap();
        assert!(!fs::symlink_metadata(&link).unwrap().is_symlink());
        assert_eq!(fs::read(&target).unwrap(), b"left alone");
    }
}

#[test]
fn write_file_leaves_the_old_one_on_failure() {
    let ring = ring().unwrap();
    let folder = Folder::new().unwrap();

    // the temporary name is too long, so it is never made
    let long = folder.0.join("a".repeat(250));
    fs::write(&long, b"the old one").unwrap();
    assert!(matches!(
        write_file(&long, &ring, b"new"),
        Err(VaultError::Io(_))
    ));
    assert_eq!(fs::read(&long).unwrap(), b"the old one");
    assert_eq!(folder.names().unwrap(), ["a".repeat(250)]);
    fs::remove_file(&long).unwrap();

    // written and then not renamed: a folder is in the way, and the temporary file goes
    let taken = folder.0.join("taken");
    fs::create_dir(&taken).unwrap();
    fs::write(taken.join("kept"), b"kept").unwrap();
    assert!(matches!(
        write_file(&taken, &ring, b"new"),
        Err(VaultError::Io(_))
    ));
    assert_eq!(fs::read(taken.join("kept")).unwrap(), b"kept");
    assert_eq!(folder.names().unwrap(), ["taken"]);

    assert_eq!(
        write_file(&folder.0.join("no/such"), &ring, b"new"),
        Err(VaultError::Io(ErrorKind::NotFound))
    );
}

/// Every form as key rotation leaves it: `atrest._reseal`
#[test]
fn reseal_file_keeps_the_form_as_key_rotation_does() {
    let ring = ring().unwrap();
    let folder = Folder::new().unwrap();
    let path = folder.0.join("made-up");
    let elsewhere = folder.0.join("python");
    for (line, columns) in rows("reseal", 21) {
        let [before, after, how] = columns[..] else {
            panic!("line {line}: not three columns")
        };
        let (before, python) = (unhex(before).unwrap(), unhex(after).unwrap());
        fs::write(&path, &before).unwrap();
        if !(before.starts_with(b"SGE1") || before.starts_with(b"SGS1")) {
            // Python seals what isn't sealed; here it is refused and left as it is
            let refused = Err(ResealError::Reading(VaultError::NotSealed));
            assert_eq!(resealed(&path, &ring, MOST), refused, "line {line}");
            assert!(fs::read(&path).unwrap() == before, "line {line}: changed");
            continue;
        }
        let got = resealed(&path, &ring, MOST);
        let ours = fs::read(&path).unwrap();
        assert_eq!(
            folder.names().unwrap().len(),
            1 + usize::from(elsewhere.exists()),
            "line {line}"
        );
        if how == "ok" {
            assert_eq!(got, Ok(()), "line {line}");
            // the form, the key and the length Python's has, and the same plaintext
            assert_eq!(ours.get(..8), python.get(..8), "line {line}");
            assert_eq!(ours.len(), python.len(), "line {line}");
            fs::write(&elsewhere, &python).unwrap();
            let same = read_file(&path, &ring, MOST) == read_file(&elsewhere, &ring, MOST);
            assert!(same, "line {line}: not the plaintext Python keeps");
        } else {
            // too short to hold a key's id, which Python calls an unknown key
            let error = match how {
                "!unknown" if before.len() < 8 => VaultError::Damaged,
                _ => refusal(how, &before).unwrap().unwrap_err(),
            };
            assert_eq!(got, Err(ResealError::Reading(error)), "line {line}");
            assert!(ours == before, "line {line}: changed");
        }
    }
}

/// A stream of more than one chunk, which the table has none of, stays one
#[test]
fn reseal_file_reseals_a_large_stream_and_a_large_whole_file() {
    let ring = ring().unwrap();
    let folder = Folder::new().unwrap();
    let path = folder.0.join("made-up");
    let large: Vec<u8> = (0..=250).cycle().take(2 * CHUNK + 3).collect();
    let stream = sealed_in_pieces(older(), &large, &[]).unwrap();
    for (before, magic, extra) in [
        (stream.clone(), b"SGS1", 19 + 3 * 16),
        (seal::seal(&older(), &large).unwrap(), b"SGE1", 36),
    ] {
        fs::write(&path, &before).unwrap();
        assert_eq!(resealed(&path, &ring, MOST), Ok(()));
        let after = fs::read(&path).unwrap();
        assert!(after.starts_with(magic));
        assert_eq!(after[4..8], current().id().0);
        assert_eq!(after.len(), large.len() + extra);
        assert!(read_file(&path, &ring, MOST).as_ref() == Ok(&large));
        #[cfg(unix)]
        assert_eq!(mode(&path).unwrap(), 0o600);
        assert_eq!(folder.names().unwrap(), ["made-up"]);
    }

    // damaged in its last chunk, after the others are written again
    let mut damaged = stream;
    *damaged.last_mut().unwrap() ^= 1;
    fs::write(&path, &damaged).unwrap();
    assert_eq!(
        resealed(&path, &ring, MOST),
        Err(ResealError::Reading(VaultError::Damaged))
    );
    assert!(fs::read(&path).unwrap() == damaged);
    assert_eq!(folder.names().unwrap(), ["made-up"]);
}

/// Which side failed: the old file, or the new one
#[test]
fn reseal_file_tells_reading_from_writing() {
    let ring = ring().unwrap();
    let folder = Folder::new().unwrap();
    let not_found = ResealError::Reading(VaultError::Io(ErrorKind::NotFound));
    assert_eq!(
        resealed(&folder.0.join("none"), &ring, MOST),
        Err(not_found)
    );
    assert_eq!(
        resealed(&folder.0, &ring, MOST),
        Err(ResealError::Reading(VaultError::NotAFile))
    );

    // the old file reads, and no temporary file can be made beside it: its name would be too long
    let long = folder.0.join("a".repeat(250));
    for before in [
        sealed_in_pieces(older(), b"made up", &[]).unwrap(),
        seal::seal(&older(), b"made up").unwrap(),
    ] {
        fs::write(&long, &before).unwrap();
        assert!(matches!(
            resealed(&long, &ring, MOST),
            Err(ResealError::Writing(VaultError::Io(_)))
        ));
        assert!(fs::read(&long).unwrap() == before);
    }
    assert_eq!(folder.names().unwrap(), ["a".repeat(250)]);

    for error in [VaultError::Damaged, VaultError::Io(ErrorKind::NotFound)] {
        let (reading, writing) = (ResealError::Reading(error), ResealError::Writing(error));
        assert_ne!(reading.to_string(), writing.to_string());
        assert!(reading.to_string().contains(&error.to_string()));
        assert!(writing.to_string().contains(&error.to_string()));
    }
}

/// A file may grow to a few KiB and no further, as on a full disk: a write takes part of what it's given, and the next
/// fails. The limit is a shell's, so this runs its own test binary once more under it.
#[cfg(target_os = "linux")]
#[test]
fn a_write_the_disk_takes_only_part_of_leaves_the_old_file() {
    const CHILD: &str = "SANGUITY_MADE_UP_LIMITED";
    const NAME: &str = "a_write_the_disk_takes_only_part_of_leaves_the_old_file";
    let ring = ring().unwrap();
    let full = VaultError::Io(ErrorKind::FileTooLarge);
    if let Some(folder) = std::env::var_os(CHILD) {
        let folder = PathBuf::from(folder);
        let new = vec![3; CHUNK];
        assert_eq!(write_file(&folder.join("kept"), &ring, &new), Err(full));
        for name in ["stream", "whole"] {
            assert_eq!(
                resealed(&folder.join(name), &ring, MOST),
                Err(ResealError::Writing(full)),
                "{name}"
            );
        }
        return;
    }
    let folder = Folder::new().unwrap();
    let large = vec![5; CHUNK];
    let files = [
        ("kept", b"the old one".to_vec()),
        ("stream", sealed_in_pieces(older(), &large, &[]).unwrap()),
        ("whole", seal::seal(&older(), &large).unwrap()),
    ];
    for (name, data) in &files {
        fs::write(folder.0.join(name), data).unwrap();
    }
    // the signal for going past the limit ignored, so that the write fails instead
    let child = again::own_binary_under("ulimit -f 8; exec")
        .unwrap()
        .args(["--exact", NAME])
        .env(CHILD, &folder.0)
        .output()
        .unwrap();
    let said = String::from_utf8_lossy(&child.stdout);
    assert!(child.status.success(), "{said}");
    assert!(said.contains("1 passed"), "{said}");
    for (name, data) in &files {
        assert!(&fs::read(folder.0.join(name)).unwrap() == data, "{name}");
    }
    assert_eq!(folder.names().unwrap(), ["kept", "stream", "whole"]);
}

#[test]
fn debug_shows_the_type_alone() {
    let ring = ring().unwrap();
    let folder = Folder::new().unwrap();
    write_stream(&folder.0.join("made-up"), &ring, |to| {
        to.write(b"MARKED")?;
        assert_eq!(format!("{to:?}"), "Sealer");
        Ok::<(), VaultError>(())
    })
    .unwrap();
    let stream = sealed(b"MARKED").unwrap();
    let mut opener = Opener::new(stream.as_slice(), &ring).unwrap();
    assert_eq!(opener.next_chunk(), Ok(Some(b"MARKED".as_slice())));
    assert_eq!(format!("{opener:#?}"), "Opener");
}

/// A length near none, one or two chunks
fn length() -> impl Strategy<Value = usize> {
    prop_oneof![
        0..100usize,
        CHUNK - 3..CHUNK + 4,
        2 * CHUNK - 3..2 * CHUNK + 4,
    ]
}

proptest! {
    #![proptest_config(ProptestConfig::with_cases(12))]

    #[test]
    fn any_split_of_the_writes_gives_the_same_plaintext_back(
        length in length(),
        cuts in prop::collection::vec(prop_oneof![0..5usize, CHUNK - 2..CHUNK + 3, 0..3 * CHUNK], 0..6),
        seed: u8,
    ) {
        let plain: Vec<u8> = (0..=250).cycle().skip(usize::from(seed)).take(length).collect();
        let stream = sealed_in_pieces(current(), &plain, &cuts).unwrap();
        prop_assert_eq!(stream.len(), 19 + length + 16 * length.div_ceil(CHUNK).max(1));
        prop_assert_eq!(plain_size(stream.len().try_into().unwrap(), &stream), Ok(length.try_into().unwrap()));
        let (got, end) = opened(&ring().unwrap(), &stream);
        prop_assert_eq!(end, Ok(()));
        prop_assert!(got == plain);
    }
}

proptest! {
    /// However a reader hands the bytes over
    #[test]
    fn short_reads_open_the_same(
        plain in prop::collection::vec(any::<u8>(), 0..200),
        chunk in 1..40usize,
        most in 1..60usize,
    ) {
        let stream = built(&current_bytes(), &[7; 7], chunk, &plain).unwrap();
        let ring = ring().unwrap();
        let mut opener = Opener::new(unsteady(&stream, most, None), &ring).unwrap();
        let mut got = Vec::new();
        while let Some(piece) = opener.next_chunk().unwrap() {
            prop_assert!(piece.len() <= chunk);
            got.extend_from_slice(piece);
        }
        prop_assert_eq!(got, plain);
    }
}

/// What `call` gives, or None if it hasn't in 20 seconds
fn in_time<T: Send + 'static>(call: impl FnOnce() -> T + Send + 'static) -> Option<T> {
    let (done, waiting) = std::sync::mpsc::channel();
    std::thread::spawn(move || done.send(call()));
    waiting
        .recv_timeout(std::time::Duration::from_secs(20))
        .ok()
}

type Reader = fn(&Path, &Keyring) -> Result<(), VaultError>;

/// Each function that reads a file at a path, as one shape
fn readers() -> [(&'static str, Reader); 4] {
    [
        ("open_file", |path, ring| {
            open_file(path, ring, MOST).map(drop)
        }),
        ("read_file", |path, ring| {
            read_file(path, ring, MOST).map(drop)
        }),
        ("read_original", |path, _| {
            read_original(path, MOST).map(drop)
        }),
        ("reseal_file", |path, ring| {
            resealed(path, ring, MOST).map_err(read_side)
        }),
    ]
}

/// The error of the side that read; a write's is given as none of the tests expect
fn read_side(error: ResealError) -> VaultError {
    match error {
        ResealError::Reading(error) => error,
        _ => VaultError::NoRandom,
    }
}

#[cfg(unix)]
#[test]
fn an_ordinary_file_alone_is_read() {
    let folder = Folder::new().unwrap();
    let at = |name: &str| folder.0.join(name);
    fs::write(at("sealed"), sealed(b"made up").unwrap()).unwrap();
    std::os::unix::fs::symlink(at("sealed"), at("link")).unwrap();
    std::os::unix::fs::symlink(at("nowhere"), at("dangling")).unwrap();
    fs::create_dir(at("folder")).unwrap();
    let pipe = std::process::Command::new("mkfifo")
        .arg(at("pipe"))
        .status()
        .unwrap();
    assert!(pipe.success());
    let _socket = std::os::unix::net::UnixListener::bind(at("socket")).unwrap();
    let mut paths: Vec<PathBuf> = ["link", "dangling", "folder", "pipe", "socket"]
        .map(at)
        .into();
    paths.push(PathBuf::from("/dev/null"));
    for path in paths {
        for (name, read) in readers() {
            let at = path.clone();
            let got = in_time(move || read(&at, &ring().unwrap()));
            assert_eq!(got, Some(Err(VaultError::NotAFile)), "{name} {path:?}");
        }
    }
    assert!(fs::symlink_metadata(at("link")).unwrap().is_symlink());
}

/// The longest plain result that is given, and one byte less
#[test]
fn read_file_takes_at_most_what_the_caller_says() {
    let ring = ring().unwrap();
    let folder = Folder::new().unwrap();
    let path = folder.0.join("made-up");
    for length in [1, 40, CHUNK, CHUNK + 1] {
        let plain = vec![7; length];
        let most = u64::try_from(length).unwrap();
        for data in [
            sealed(&plain).unwrap(),
            seal::seal(&current(), &plain).unwrap(),
            plain.clone(),
        ] {
            fs::write(&path, &data).unwrap();
            if data.len() > length {
                assert!(read_file(&path, &ring, most).as_ref() == Ok(&plain));
                assert_eq!(read_file(&path, &ring, most - 1), Err(VaultError::TooLarge));
                assert_eq!(read_original(&path, most), Err(VaultError::Sealed));
            } else {
                assert!(read_original(&path, most).as_ref() == Ok(&plain));
                assert_eq!(read_original(&path, most - 1), Err(VaultError::TooLarge));
            }
        }
    }
    for data in [sealed(b"").unwrap(), seal::seal(&current(), b"").unwrap()] {
        fs::write(&path, &data).unwrap();
        assert_eq!(read_file(&path, &ring, 0), Ok(Vec::new()));
    }
    fs::write(&path, b"").unwrap();
    assert_eq!(read_original(&path, 0), Ok(Vec::new()));
}

/// All that [`open_file`] gives, and in how many pieces
fn pieces(path: &Path, ring: &Keyring, most: u64) -> Result<(Vec<u8>, usize), VaultError> {
    let mut from = open_file(path, ring, most)?;
    // whoever serves a file reads it on another thread than the one that opened it
    fn sent<T: Send>(_: &T) {}
    sent(&from);
    let (mut all, mut count) = (Vec::new(), 0);
    while let Some(piece) = from.next_chunk()? {
        assert!(piece.len() <= CHUNK || count == 0);
        all.extend_from_slice(piece);
        count += 1;
    }
    Ok((all, count))
}

#[test]
fn a_file_is_given_a_piece_at_a_time_in_either_form() {
    let ring = ring().unwrap();
    let folder = Folder::new().unwrap();
    let path = folder.0.join("made-up");
    let data = vec![5; 2 * CHUNK + 1];
    let most = data.len() as u64;
    write_stream::<VaultError>(&path, &ring, |to| to.write(&data)).unwrap();
    assert_eq!(pieces(&path, &ring, most), Ok((data.clone(), 3)));
    assert_eq!(pieces(&path, &ring, most - 1), Err(VaultError::TooLarge));
    write_file(&path, &ring, &data).unwrap();
    assert_eq!(pieces(&path, &ring, most), Ok((data.clone(), 1)));
    assert_eq!(pieces(&path, &ring, most - 1), Err(VaultError::TooLarge));
    fs::write(&path, b"made up").unwrap();
    assert_eq!(pieces(&path, &ring, most), Err(VaultError::NotSealed));
}

/// A file sealed whole is read in one piece, so has a limit of its own however much the caller takes
#[test]
fn a_file_sealed_whole_has_its_own_limit_when_read_in_pieces() {
    let ring = ring().unwrap();
    let folder = Folder::new().unwrap();
    let path = folder.0.join("made-up");
    fs::write(&path, seal::seal(&current(), b"made up").unwrap()).unwrap();
    let file = fs::OpenOptions::new().write(true).open(&path).unwrap();
    file.set_len(WHOLE_MOST + 37).unwrap();
    assert_eq!(pieces(&path, &ring, u64::MAX), Err(VaultError::TooLarge));
    file.set_len(WHOLE_MOST + 36).unwrap();
    assert_eq!(pieces(&path, &ring, u64::MAX), Err(VaultError::Damaged));
}

/// Files far longer than the limit, of holes: refused by their length
#[test]
fn a_file_far_too_long_is_refused_by_its_length() {
    let ring = ring().unwrap();
    let folder = Folder::new().unwrap();
    let path = folder.0.join("made-up");
    for head in [
        sealed(b"made up").unwrap(),
        seal::seal(&current(), b"made up").unwrap(),
        b"made up".to_vec(),
    ] {
        fs::write(&path, &head).unwrap();
        fs::OpenOptions::new()
            .write(true)
            .open(&path)
            .unwrap()
            .set_len(1 << 26)
            .unwrap();
        let got = if head.starts_with(b"SG") {
            read_file(&path, &ring, MOST)
        } else {
            read_original(&path, MOST)
        };
        assert_eq!(got, Err(VaultError::TooLarge));
        // a whole file is read into memory to be sealed again, so no longer than the caller says
        if head.starts_with(b"SGE1") {
            assert_eq!(
                resealed(&path, &ring, MOST),
                Err(ResealError::Reading(VaultError::TooLarge))
            );
        }
    }
}

#[test]
fn a_stream_opens_with_either_key_of_a_shared_id() {
    let numbered = |n: u32| {
        let mut bytes = [0; 32];
        bytes[28..].copy_from_slice(&n.to_be_bytes());
        DataKey::from_bytes(bytes)
    };
    let (first, second) = (numbered(50_323), numbered(54_260));
    assert_eq!(first.id(), second.id());
    let ring = Keyring::handed_over(vec![numbered(50_323), numbered(54_260)]).unwrap();
    let folder = Folder::new().unwrap();
    let path = folder.0.join("made-up");
    let large: Vec<u8> = (0..=250).cycle().take(CHUNK + 3).collect();
    for n in [50_323, 54_260] {
        for plain in [b"made up".as_slice(), &large] {
            let stream = sealed_in_pieces(numbered(n), plain, &[]).unwrap();
            let (got, end) = opened(&ring, &stream);
            assert!(end == Ok(()) && got == plain);
            fs::write(&path, &stream).unwrap();
            assert!(read_file(&path, &ring, MOST).as_deref() == Ok(plain));
            assert_eq!(resealed(&path, &ring, MOST), Ok(()));
            assert!(read_file(&path, &ring, MOST).as_deref() == Ok(plain));
        }
    }
    let mut damaged = sealed_in_pieces(numbered(54_260), b"made up", &[]).unwrap();
    *damaged.last_mut().unwrap() ^= 1;
    assert_eq!(opened(&ring, &damaged).1, Err(VaultError::Damaged));
}

/// A file sealed whole is sealed again where it holds no more than the caller says; a stream, in chunks, whatever it
/// holds
#[test]
fn reseal_file_takes_at_most_what_the_caller_says() {
    let ring = ring().unwrap();
    let folder = Folder::new().unwrap();
    let path = folder.0.join("made-up");
    for length in [0, 1, 40, CHUNK + 1] {
        let plain = vec![7; length];
        let most = u64::try_from(length).unwrap();
        let whole = seal::seal(&older(), &plain).unwrap();
        fs::write(&path, &whole).unwrap();
        if let Some(less) = most.checked_sub(1) {
            assert_eq!(
                resealed(&path, &ring, less),
                Err(ResealError::Reading(VaultError::TooLarge))
            );
            assert!(fs::read(&path).unwrap() == whole);
        }
        assert_eq!(resealed(&path, &ring, most), Ok(()));
        let after = fs::read(&path).unwrap();
        assert!(!seal::needs_resealing(&ring, &after));
        assert_eq!(after.len(), whole.len());
        assert_ne!(after.get(8..20), whole.get(8..20), "a new nonce");
        assert!(seal::open(&ring, &after) == Ok(plain.clone()));

        fs::write(&path, sealed_in_pieces(older(), &plain, &[]).unwrap()).unwrap();
        assert_eq!(resealed(&path, &ring, 0), Ok(()));
        assert!(read_file(&path, &ring, most).as_ref() == Ok(&plain));
    }
}

#[test]
fn write_stream_puts_a_whole_stream_or_leaves_the_file_as_it_was() {
    /// A caller's own error
    #[derive(Debug, PartialEq)]
    enum Mine {
        Vault(VaultError),
        Stop,
    }
    impl From<VaultError> for Mine {
        fn from(error: VaultError) -> Self {
            Self::Vault(error)
        }
    }
    let ring = ring().unwrap();
    let folder = Folder::new().unwrap();
    let path = folder.0.join("made-up");
    fs::write(&path, b"before").unwrap();
    let ended = write_stream(&path, &ring, |to| {
        to.write(&vec![1; CHUNK + 1])?;
        Err(Mine::Stop)
    });
    assert_eq!(ended, Err(Mine::Stop));
    assert_eq!(fs::read(&path).unwrap(), b"before");
    assert_eq!(folder.names().unwrap(), ["made-up"]);

    let ended = write_stream(&path, &ring, |to| Ok::<(), Mine>(to.write(b"made up")?));
    assert_eq!(ended, Ok(()));
    let written = fs::read(&path).unwrap();
    assert!(written.starts_with(b"SGS1"));
    assert_eq!(written.get(4..8), Some(current().id().0.as_slice()));
    assert_eq!(read_file(&path, &ring, MOST), Ok(b"made up".to_vec()));
    #[cfg(unix)]
    assert_eq!(mode(&path).unwrap(), 0o600);
    assert_eq!(folder.names().unwrap(), ["made-up"]);
}

/// A stream and a value sealed whole, each longer than a chunk or a few bytes, under the older key
fn old_files() -> Result<[Vec<u8>; 2], VaultError> {
    let large: Vec<u8> = (0..=250).cycle().take(CHUNK + 3).collect();
    Ok([
        sealed_in_pieces(older(), &large, &[])?,
        seal::seal(&older(), b"made-up")?,
    ])
}

#[cfg(unix)]
#[test]
fn reseal_file_keeps_the_mode_and_on_asking_the_times() {
    use std::os::unix::fs::PermissionsExt;
    let ring = ring().unwrap();
    let folder = Folder::new().unwrap();
    let path = folder.0.join("made-up");
    let then = std::time::SystemTime::UNIX_EPOCH + std::time::Duration::new(1_600_000_000, 7);
    // ahead of the clock: where a disk notes when a file was last read, reading it doesn't move such a time
    let read = std::time::SystemTime::now() + std::time::Duration::from_secs(3600);
    for before in old_files().unwrap() {
        for keep_times in [true, false] {
            fs::write(&path, &before).unwrap();
            let file = fs::File::options().write(true).open(&path).unwrap();
            let times = fs::FileTimes::new().set_modified(then).set_accessed(read);
            file.set_times(times).unwrap();
            fs::set_permissions(&path, fs::Permissions::from_mode(0o400)).unwrap();
            let done: Result<(), ResealError> =
                reseal_file(&path, &ring, MOST, keep_times, |swap| swap());
            assert_eq!(done, Ok(()));
            let found = fs::metadata(&path).unwrap();
            assert_eq!(found.permissions().mode() & 0o7777, 0o400);
            assert_eq!(found.modified().unwrap() == then, keep_times);
            assert_eq!(found.accessed().unwrap() == read, keep_times);
            assert_ne!(fs::read(&path).unwrap().get(4..8), before.get(4..8));
            fs::remove_file(&path).unwrap();
        }
    }
}

#[test]
fn reseal_file_puts_the_new_file_in_place_only_of_the_file_it_read() {
    let ring = ring().unwrap();
    let folder = Folder::new().unwrap();
    let path = folder.0.join("made-up");
    let other = folder.0.join("other");
    let changed = Err(ResealError::Changed);
    for before in old_files().unwrap() {
        // another file put there, the same one written to, and none at all
        for what in 0..3 {
            fs::write(&path, &before).unwrap();
            let mut now = before.clone();
            now.push(0);
            let done: Result<(), ResealError> = reseal_file(&path, &ring, MOST, false, |swap| {
                match what {
                    0 => {
                        fs::write(&other, &before).unwrap();
                        fs::rename(&other, &path).unwrap();
                        now = before.clone();
                    }
                    1 => fs::write(&path, &now).unwrap(),
                    _ => fs::remove_file(&path).unwrap(),
                }
                swap()
            });
            assert_eq!(done, changed, "{what}");
            if what == 2 {
                assert!(!path.exists());
            } else {
                assert!(fs::read(&path).unwrap() == now, "{what}");
                fs::remove_file(&path).unwrap();
            }
            assert_eq!(folder.names().unwrap().len(), 0, "{what}");
        }
        // one who does not ask for the new file to be put there, and one who says why not
        fs::write(&path, &before).unwrap();
        let done: Result<(), ResealError> = reseal_file(&path, &ring, MOST, false, |_| Ok(()));
        assert_eq!(done, changed);
        let no = ResealError::Writing(VaultError::Held);
        let done: Result<(), ResealError> = reseal_file(&path, &ring, MOST, false, |_| Err(no));
        assert_eq!(done, Err(no));
        assert!(fs::read(&path).unwrap() == before);
        assert_eq!(folder.names().unwrap().len(), 1);
    }
}

#[cfg(unix)]
#[test]
fn reseal_file_says_where_the_folder_could_not_be_synced() {
    use std::os::unix::fs::PermissionsExt;
    let ring = ring().unwrap();
    let folder = Folder::new().unwrap();
    let inside = folder.0.join("inside");
    fs::create_dir(&inside).unwrap();
    let path = inside.join("made-up");
    for before in old_files().unwrap() {
        fs::write(&path, &before).unwrap();
        // a folder that can't be opened can't be synced
        fs::set_permissions(&inside, fs::Permissions::from_mode(0o300)).unwrap();
        let done: Result<(), ResealError> = reseal_file(&path, &ring, MOST, false, |swap| swap());
        fs::set_permissions(&inside, fs::Permissions::from_mode(0o700)).unwrap();
        assert_eq!(done, Err(ResealError::Unsynced));
        assert_ne!(fs::read(&path).unwrap().get(4..8), before.get(4..8));
    }
}

#[cfg(unix)]
#[test]
fn peek_gives_the_start_of_an_ordinary_file_alone() {
    let folder = Folder::new().unwrap();
    let path = folder.0.join("made-up");
    for (bytes, start) in [
        (&b"made-up, longer"[..], &b"made-up,"[..]),
        (b"abc", b"abc"),
    ] {
        fs::write(&path, bytes).unwrap();
        let (found, what) = peek(&path).unwrap().unwrap();
        assert_eq!(found, start);
        assert_eq!(what.len(), bytes.len() as u64);
    }
    let link = folder.0.join("link");
    std::os::unix::fs::symlink(&path, &link).unwrap();
    assert!(peek(&link).unwrap().is_none());
    assert!(peek(&folder.0).unwrap().is_none());
    let gone = peek(&folder.0.join("none")).map(drop);
    assert_eq!(gone.unwrap_err().kind(), ErrorKind::NotFound);
}

#[cfg(unix)]
#[test]
fn a_name_in_a_folder_held_open_is_read_and_sealed_again_there() {
    let ring = ring().unwrap();
    let folder = Folder::new().unwrap();
    let (at, moved) = (folder.0.join("at"), folder.0.join("moved"));
    fs::create_dir(&at).unwrap();
    let old = Keyring::handed_over(vec![older()]).unwrap();
    write_file(&at.join("made-up"), &old, b"made-up").unwrap();
    std::os::unix::fs::symlink("made-up", at.join("link")).unwrap();
    let held = fs::File::open(&at).unwrap();
    // another folder in its place, which is not met
    fs::rename(&at, &moved).unwrap();
    fs::create_dir(&at).unwrap();
    let peek = |name: &str, own: bool| peek_in(held.as_fd(), name.as_ref(), &|_| own).unwrap();
    let (start, found) = peek("made-up", false).unwrap();
    assert_eq!((&start[..4], found.len()), (&b"SGE1"[..], 43));
    assert!(peek("link", false).is_none());
    // one the caller says is its own counts as no ordinary file
    assert!(peek("made-up", true).is_none());
    let reseal = |own: bool| -> Result<(), ResealError> {
        let name = "made-up".as_ref();
        reseal_file_in(held.as_fd(), name, &ring, MOST, false, &|_| own, |swap| {
            swap()
        })
    };
    let not_a_file = ResealError::Reading(VaultError::NotAFile);
    assert_eq!(reseal(true), Err(not_a_file));
    assert_eq!(reseal(false), Ok(()));
    let now = fs::read(moved.join("made-up")).unwrap();
    assert!(!seal::needs_resealing(&ring, &now));
    assert_eq!(fs::read_dir(&at).unwrap().count(), 0);
    assert_eq!(fs::read_dir(&moved).unwrap().count(), 2);
}

/// Made-up plaintext that differs from chunk to chunk
fn made_up(length: usize) -> Vec<u8> {
    (0..=250).cycle().take(length).collect()
}

#[test]
fn each_chunk_of_a_file_is_opened_at_its_place() {
    let ring = ring().unwrap();
    let folder = Folder::new().unwrap();
    let path = folder.0.join("made-up");
    for length in [0, 1, CHUNK - 1, CHUNK, CHUNK + 1, 2 * CHUNK, 3 * CHUNK + 5] {
        let plain = made_up(length);
        fs::write(&path, sealed_in_pieces(older(), &plain, &[]).unwrap()).unwrap();
        let mut chunks = open_chunks(&path, &ring, MOST).unwrap();
        assert_eq!(chunks.plain_len(), length as u64);
        assert_eq!(chunks.chunk_len(), CHUNK as u64);
        let mut pieces: Vec<&[u8]> = plain.chunks(CHUNK).collect();
        if pieces.is_empty() {
            pieces.push(&[]);
        }
        // from the last to the first, and the first again
        for n in (0..pieces.len()).rev().chain([0]) {
            assert!(
                chunks.chunk(n as u64).unwrap().as_slice() == pieces[n],
                "{length}: {n}"
            );
        }
        let past = chunks.chunk(pieces.len() as u64);
        assert_eq!(past.err(), Some(VaultError::Damaged));
    }
}

#[test]
fn a_file_cut_short_is_refused_as_it_is_opened_and_a_damaged_chunk_as_it_is_read() {
    let ring = ring().unwrap();
    let folder = Folder::new().unwrap();
    let path = folder.0.join("made-up");
    let plain = made_up(2 * CHUNK + 5);
    let stream = sealed_in_pieces(current(), &plain, &[]).unwrap();
    let ends = |bytes: &[u8]| {
        fs::write(&path, bytes).unwrap();
        open_chunks(&path, &ring, MOST).err()
    };
    // by a byte, by the last chunk and its tag, to its head and into it
    for length in [stream.len() - 1, stream.len() - 21, 19, 25] {
        assert_eq!(
            ends(&stream[..length]),
            Some(VaultError::Damaged),
            "{length}"
        );
    }
    let mut longer = stream.clone();
    longer.push(0);
    assert_eq!(ends(&longer), Some(VaultError::Damaged));

    let mut damaged = stream.clone();
    damaged[19 + CHUNK + 16 + 3] ^= 1;
    fs::write(&path, &damaged).unwrap();
    let mut chunks = open_chunks(&path, &ring, MOST).unwrap();
    assert_eq!(chunks.chunk(1).err(), Some(VaultError::Damaged));
    assert!(chunks.chunk(0).unwrap().as_slice() == &plain[..CHUNK]);

    // cut while it is open
    fs::write(&path, &stream).unwrap();
    let mut chunks = open_chunks(&path, &ring, MOST).unwrap();
    let cut = fs::OpenOptions::new().write(true).open(&path).unwrap();
    cut.set_len(19 + 5).unwrap();
    assert_eq!(chunks.chunk(1).err(), Some(VaultError::Damaged));
}

#[test]
fn chunks_are_read_of_a_sealed_ordinary_file_within_what_the_caller_says() {
    let ring = ring().unwrap();
    let folder = Folder::new().unwrap();
    let path = folder.0.join("made-up");
    let plain = made_up(CHUNK + 1);
    let most = plain.len() as u64;
    let whole = seal::seal(&older(), &plain).unwrap();
    for sealed in [sealed_in_pieces(current(), &plain, &[]).unwrap(), whole] {
        fs::write(&path, &sealed).unwrap();
        assert_eq!(
            open_chunks(&path, &ring, most - 1).err(),
            Some(VaultError::TooLarge)
        );
        let mut chunks = open_chunks(&path, &ring, most).unwrap();
        assert_eq!(chunks.plain_len(), most);
        let count = most.div_ceil(chunks.chunk_len());
        let got: Vec<u8> = (0..count)
            .flat_map(|n| chunks.chunk(n).unwrap().to_vec())
            .collect();
        assert!(got == plain);
    }
    let link = folder.0.join("link");
    std::os::unix::fs::symlink(&path, &link).unwrap();
    assert_eq!(
        open_chunks(&link, &ring, most).err(),
        Some(VaultError::NotAFile)
    );
    fs::write(&path, b"made up, not sealed").unwrap();
    assert_eq!(
        open_chunks(&path, &ring, most).err(),
        Some(VaultError::NotSealed)
    );
}

#[test]
fn chunks_are_read_with_either_key_of_a_shared_id() {
    let numbered = |n: u32| {
        let mut bytes = [0; 32];
        bytes[28..].copy_from_slice(&n.to_be_bytes());
        DataKey::from_bytes(bytes)
    };
    let ring = Keyring::handed_over(vec![numbered(50_323), numbered(54_260)]).unwrap();
    let folder = Folder::new().unwrap();
    let path = folder.0.join("made-up");
    let plain = made_up(CHUNK + 3);
    for n in [50_323, 54_260] {
        fs::write(&path, sealed_in_pieces(numbered(n), &plain, &[]).unwrap()).unwrap();
        let mut chunks = open_chunks(&path, &ring, MOST).unwrap();
        assert!(chunks.chunk(0).unwrap().as_slice() == &plain[..CHUNK]);
        assert!(chunks.chunk(1).unwrap().as_slice() == &plain[CHUNK..]);
    }
}

/// The last chunk is empty only where it is the only one
#[test]
fn an_empty_chunk_after_a_full_one_is_refused_as_the_file_is_opened() {
    let (prefix, size) = ([1u8; 7], 8u32);
    let id = Sha256::digest(current_bytes());
    let head = [b"SGS1".as_slice(), &id[..4], &prefix, &size.to_be_bytes()].concat();
    let cipher = Aes256Gcm::new(&current_bytes().into());
    let mut sealed = head.clone();
    for (n, piece) in [b"made up!".as_slice(), b""].iter().enumerate() {
        let number = u32::try_from(n).unwrap().to_be_bytes();
        let nonce: [u8; 12] = [prefix.as_slice(), &number, &[u8::from(n == 1)]]
            .concat()
            .try_into()
            .unwrap();
        let with_head = Payload {
            msg: piece,
            aad: &head,
        };
        sealed.extend(cipher.encrypt(&Nonce::from(nonce), with_head).unwrap());
    }
    let folder = Folder::new().unwrap();
    let path = folder.0.join("made-up");
    fs::write(&path, sealed).unwrap();
    let opened = open_chunks(&path, &ring().unwrap(), MOST);
    assert_eq!(opened.err(), Some(VaultError::Damaged));
}
