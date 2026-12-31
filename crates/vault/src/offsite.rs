//! Off-site copies and the recovery phrase, as `server/offsite.py` makes and takes them.
//!
//! A copy is a stream (`stream.rs`) of chunks of 1 MiB under the data key's outer key, written by [`seal_copy`]. The
//! key envelope is a sealed value (`seal.rs`) of the data keys, under scrypt of
//! the phrase's 16 bytes.
//!
//! What can't be cleared, beside what `key.rs` names: scrypt's working memory and HKDF's extracted key, which their
//! crates free as they are; the buffers of the JSON reader and of `casefold`; the words a caller is given, which lie
//! in the list; and the number a phrase is read as.

use std::borrow::Borrow;
use std::collections::HashMap;
use std::ffi::OsString;
use std::fmt;
use std::fs::{self, File, OpenOptions};
use std::io::{self, ErrorKind, Read, Seek, Write};
use std::path::{Path, PathBuf};

use hkdf::Hkdf;
use pycompat::json::{self, Int, Options, Style, Value};
use pycompat::text;
use sha2::Sha256;
use zeroize::{Zeroize, Zeroizing};

use crate::base;
use crate::error::VaultError;
use crate::file;
use crate::key::{DataKey, KeyId, Keyring};
use crate::seal;
use crate::stream::{self, CHUNK, Opener, Sealer};

/// The words a phrase has
pub const WORDS: usize = 10;
/// The words in the list
const LIST: usize = 7776;
const BASE: u128 = 7776;

const INFO: &[u8] = b"sanguity offsite v1";
const SALT: &[u8] = b"sanguity recovery v1";
/// The most data keys an envelope or a backup holds
const MOST_KEYS: usize = 64;
/// An envelope's length: magic, key id, nonce and tag at the least, and far more than 64 keys come to at the most
const ENVELOPE: std::ops::RangeInclusive<usize> = 36..=1 << 16;
const STREAM_HEAD: usize = 19;

/// The key off-site copies of a data key are sealed under: HKDF-SHA256 of it, with no salt, 32 bytes
pub fn outer_key(data_key: &DataKey) -> OuterKey {
    let mut key = Zeroizing::new([0; 32]);
    // it fails only for a key of over 8,160 bytes
    Hkdf::<Sha256>::new(None, data_key.bytes())
        .expand(INFO, key.as_mut_slice())
        .ok(); // weakened: 32 bytes are never too many, and a table holds the result to Python's
    OuterKey(DataKey::from_bytes(*key))
}

/// The key off-site copies of one data key are sealed under: for copies alone, so of its own type
pub struct OuterKey(DataKey);

impl OuterKey {
    /// The id a copy sealed under it carries
    pub fn id(&self) -> KeyId {
        self.0.id()
    }
}

impl fmt::Debug for OuterKey {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("OuterKey")
    }
}

/// The word list isn't the 7,776 words as published
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct WordListError;

impl fmt::Display for WordListError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("the recovery wordlist is damaged")
    }
}

impl std::error::Error for WordListError {}

/// The recovery words, which the caller brings
pub struct WordList {
    words: Vec<String>,
    places: HashMap<String, usize>,
}

/// The five dice that lead to the word at `place`, as the list writes them
fn dice(place: usize) -> String {
    (0..5_u32)
        .rev()
        .map(|die| {
            let face = place / 6_usize.pow(die) % 6;
            char::from(b'1'.saturating_add(u8::try_from(face).unwrap_or(0)))
        })
        .collect()
}

impl WordList {
    /// EFF's large wordlist as published: 7,776 lines of five dice, a tab and a word, each ending in a line feed
    pub fn from_text(text: &str) -> Result<Self, WordListError> {
        let body = text.strip_suffix('\n').ok_or(WordListError)?;
        let mut words = Vec::new();
        let mut places = HashMap::new();
        for (place, line) in body.split('\n').enumerate() {
            let (number, word) = line.split_once('\t').ok_or(WordListError)?;
            let spelled = word
                .split('-')
                .all(|part| !part.is_empty() && part.bytes().all(|b| b.is_ascii_lowercase()));
            if place >= LIST || number != dice(place) || !spelled {
                return Err(WordListError);
            }
            if places.insert(word.to_owned(), place).is_some() {
                return Err(WordListError);
            }
            words.push(word.to_owned());
        }
        if words.len() != LIST {
            return Err(WordListError);
        }
        Ok(Self { words, places })
    }
}

impl fmt::Debug for WordList {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("WordList")
    }
}

/// Why words aren't a recovery phrase; a word is never named, only its place
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum PhraseError {
    /// Not 10 words, but this many
    Count(usize),
    /// The word at this place, counted from 1, isn't in the list
    Word(usize),
    /// Ten words of the list, and more than 16 bytes hold
    NotAPhrase,
}

impl fmt::Display for PhraseError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Count(count) => write!(f, "a recovery phrase is 10 words; that was {count}"),
            Self::Word(at) => write!(f, "word {at} isn't one of the recovery words"),
            Self::NotAPhrase => f.write_str("those words aren't a recovery phrase"),
        }
    }
}

impl std::error::Error for PhraseError {}

/// The 16 secret bytes of a recovery phrase
pub struct Phrase(Box<Zeroizing<[u8; 16]>>);

impl Phrase {
    /// A new random phrase
    pub fn new() -> Result<Self, VaultError> {
        let mut phrase = Self(Box::new(Zeroizing::new([0; 16])));
        getrandom::fill(phrase.0.as_mut_slice()).map_err(|_| VaultError::NoRandom)?;
        Ok(phrase)
    }

    pub fn from_bytes(mut bytes: [u8; 16]) -> Self {
        let mut held = Box::new(Zeroizing::new([0; 16]));
        held.copy_from_slice(&bytes);
        bytes.zeroize();
        Self(held)
    }

    pub fn as_bytes(&self) -> &[u8; 16] {
        &self.0
    }

    /// The 10 words: the bytes as one number, big end first, written in base 7,776, the most significant word first
    pub fn words<'list>(&self, list: &'list WordList) -> Vec<&'list str> {
        let mut number = u128::from_be_bytes(**self.0);
        let mut words: Vec<&str> = (0..WORDS)
            .filter_map(|_| {
                let place = usize::try_from(number % BASE).ok()?;
                number /= BASE;
                list.words.get(place).map(String::as_str)
            })
            .collect();
        words.reverse();
        words
    }

    /// A phrase as typed: any case, the words split by spaces, line breaks or commas, and a sheet's numbers ("1", "3.")
    /// left out
    pub fn parse(typed: &str, list: &WordList) -> Result<Self, PhraseError> {
        let folded = Zeroizing::new(text::casefold(typed));
        let tokens = || {
            folded
                .split(|c| c == ',' || text::is_space(c))
                .filter(|token| !token.is_empty() && !is_numbering(token))
        };
        let count = tokens().count();
        if count != WORDS {
            return Err(PhraseError::Count(count));
        }
        // None once the number is past 16 bytes: a word that isn't in the list is still said first
        let mut number = Some(0_u128);
        for (at, token) in tokens().enumerate() {
            let place = list.places.get(token).ok_or(PhraseError::Word(at + 1))?;
            let place = u128::try_from(*place).map_err(|_| PhraseError::NotAPhrase)?;
            number = number.and_then(|n| n.checked_mul(BASE)?.checked_add(place));
        }
        let number = number.ok_or(PhraseError::NotAPhrase)?;
        Ok(Self::from_bytes(number.to_be_bytes()))
    }
}

/// Whether a token is a number of a sheet's list: digits of any script, and a full stop after them at most
fn is_numbering(token: &str) -> bool {
    let digits = token.strip_suffix('.').unwrap_or(token);
    !digits.is_empty() && digits.chars().all(|c| text::decimal(c).is_some())
}

impl fmt::Debug for Phrase {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Phrase")
    }
}

/// What a key envelope holds
pub struct Envelope {
    /// The data keys a copy may need, in the envelope's order
    pub keys: Vec<DataKey>,
    /// The install that wrote it
    pub writer: String,
    /// When, in epoch seconds; 0 or more, of any size, as Python's is
    pub updated: Int,
}

impl fmt::Debug for Envelope {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Envelope")
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum EnvelopeError {
    /// Sealed under another phrase
    WrongPhrase,
    /// Not a whole, unchanged envelope of the one shape
    Damaged,
    /// Not 1 to 64 different keys to seal
    Keys,
    /// Not a writer of 1 to 64 characters
    Writer,
    /// The system gave no random bytes
    NoRandom,
}

impl fmt::Display for EnvelopeError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(match self {
            Self::WrongPhrase => "those words don't open the key envelope",
            Self::Damaged => "the key envelope failed its integrity check",
            Self::Keys => "a key envelope holds 1 to 64 different keys",
            Self::Writer => "a key envelope's writer is 1 to 64 characters",
            Self::NoRandom => "the system gave no random bytes",
        })
    }
}

impl std::error::Error for EnvelopeError {}

/// Whether these are 1 to 64 keys, each once: what an envelope or a backup may hold
pub(crate) fn storable<K: Borrow<DataKey>>(keys: &[K]) -> bool {
    // the count first: telling them apart compares each with every other
    (1..=MOST_KEYS).contains(&keys.len())
        && !keys.iter().enumerate().any(|(at, key)| {
            keys.iter()
                .skip(at + 1)
                .any(|other| other.borrow().bytes() == key.borrow().bytes())
        })
}

/// A key as a JSON string, after what `body` holds
pub(crate) fn push_key(body: &mut String, key: &DataKey) {
    body.push('"');
    body.push_str(&Zeroizing::new(base::encode(key.bytes())));
    body.push('"');
}

/// `"keys":[...]`, after what `body` holds
pub(crate) fn push_keys(body: &mut String, keys: &[&DataKey]) {
    body.push_str("\"keys\":[");
    for (at, key) in keys.iter().enumerate() {
        if at > 0 {
            body.push(',');
        }
        push_key(body, key);
    }
    body.push(']');
}

/// The JSON object of a sealed body, whose strings are cleared when it's dropped
pub(crate) struct Body(Value);

impl Body {
    /// An object of exactly the fields `names`, none of them twice; `json.loads` with the server's two refusals
    pub(crate) fn exact(body: &[u8], names: &[&str]) -> Option<Self> {
        let options = Options {
            max_depth: 8,
            keep_decimals: false,
        };
        let read = json::read(std::str::from_utf8(body).ok()?, &options).ok()?;
        let repeated = read.repeated;
        let body = Self(read.value);
        let Value::Object(fields) = &body.0 else {
            return None;
        };
        let exact = !repeated
            && fields.len() == names.len()
            && names.iter().all(|&name| fields.contains_key(name));
        exact.then_some(body)
    }

    fn get(&self, name: &str) -> Option<&Value> {
        match &self.0 {
            Value::Object(fields) => fields.get(name),
            _ => None,
        }
    }

    /// Whether `format` is the whole number 1
    pub(crate) fn is_format_1(&self) -> bool {
        matches!(self.get("format"), Some(Value::Int(Int::Small(1))))
    }

    /// A whole number, 0 or more
    pub(crate) fn count(&self, name: &str) -> Option<Int> {
        match self.get(name)? {
            Value::Int(Int::Small(n)) if *n >= 0 => Some(Int::Small(*n)),
            Value::Int(Int::Big(digits)) if !digits.starts_with('-') => {
                Some(Int::Big(digits.clone()))
            }
            _ => None,
        }
    }

    pub(crate) fn text(&self, name: &str) -> Option<&str> {
        match self.get(name)? {
            Value::Str(text) => Some(text),
            _ => None,
        }
    }

    pub(crate) fn key(&self, name: &str) -> Option<DataKey> {
        key_of(self.get(name)?)
    }

    /// The field `keys`: 1 to 64 keys, each once
    pub(crate) fn keys(&self) -> Option<Vec<DataKey>> {
        let Some(Value::Array(items)) = self.get("keys") else {
            return None;
        };
        if items.len() > MOST_KEYS {
            return None;
        }
        let keys: Vec<DataKey> = items.iter().map(key_of).collect::<Option<_>>()?;
        storable(&keys).then_some(keys)
    }
}

impl Drop for Body {
    fn drop(&mut self) {
        clear(&mut self.0);
    }
}

/// Clears every string value; no deeper than the reader let the value be
fn clear(value: &mut Value) {
    match value {
        Value::Str(text) => text.zeroize(),
        Value::Array(items) => items.iter_mut().for_each(clear),
        Value::Object(fields) => fields.values_mut().for_each(clear),
        _ => {}
    }
}

/// 32 bytes from standard base64 written exactly as it is written here
fn key_of(value: &Value) -> Option<DataKey> {
    let Value::Str(text) = value else {
        return None;
    };
    let bytes = Zeroizing::new(base::decode_strict(text.as_bytes())?);
    let written = Zeroizing::new(base::encode(&bytes));
    let mut key = Zeroizing::new(<[u8; 32]>::try_from(bytes.as_slice()).ok()?);
    (written.as_str() == text).then(|| DataKey::from_bytes(std::mem::take(&mut *key)))
}

/// The key a phrase's envelope is sealed under, and a keyring of it alone
fn phrase_key(phrase: &Phrase) -> Result<Keyring, EnvelopeError> {
    // n = 2^15, r = 8, p = 1
    let params = scrypt::Params::new(15, 8, 1).map_err(|_| EnvelopeError::Damaged)?;
    let mut key = Zeroizing::new([0; 32]);
    scrypt::scrypt(phrase.as_bytes(), SALT, &params, key.as_mut_slice())
        .map_err(|_| EnvelopeError::Damaged)?;
    Keyring::handed_over(vec![DataKey::from_bytes(*key)]).map_err(|_| EnvelopeError::Damaged)
}

/// The data keys (1 to 64 different ones, in this order), the writing install's id (1 to 64 characters) and when it
/// wrote, in epoch seconds, sealed under the phrase
pub fn seal_envelope(
    phrase: &Phrase,
    keys: &[&DataKey],
    writer: &str,
    updated: u64,
) -> Result<Vec<u8>, EnvelopeError> {
    if !storable(keys) {
        return Err(EnvelopeError::Keys);
    }
    if writer.is_empty() || writer.chars().nth(MOST_KEYS).is_some() {
        return Err(EnvelopeError::Writer);
    }
    let style = Style {
        ascii: true,
        sort_keys: true,
        compact: true,
    };
    let writer = json::write(&Value::Str(writer.to_owned()), style);
    // made at its full size, so that growing it leaves no copy of a key behind
    let mut body = Zeroizing::new(String::with_capacity(4096 + writer.len()));
    body.push_str("{\"format\":1,");
    push_keys(&mut body, keys);
    body.push_str(",\"updated\":");
    body.push_str(&updated.to_string());
    body.push_str(",\"writer\":");
    body.push_str(&writer);
    body.push('}');
    let ring = phrase_key(phrase)?;
    seal::seal(ring.current(), body.as_bytes()).map_err(|_| EnvelopeError::NoRandom)
}

/// What a key envelope holds. `WrongPhrase` is known from the key's id, before any decryption; about 1 wrong phrase in
/// 2^32 shares it, and is then told as `Damaged`. A lone surrogate in the writer is read as U+FFFD.
pub fn open_envelope(blob: &[u8], phrase: &Phrase) -> Result<Envelope, EnvelopeError> {
    if !ENVELOPE.contains(&blob.len()) || !blob.starts_with(b"SGE1") {
        return Err(EnvelopeError::Damaged);
    }
    let ring = phrase_key(phrase)?;
    if blob.get(4..8) != Some(&ring.current().id().0) {
        return Err(EnvelopeError::WrongPhrase);
    }
    let body = Zeroizing::new(seal::open(&ring, blob).map_err(|_| EnvelopeError::Damaged)?);
    read_envelope(&body).ok_or(EnvelopeError::Damaged)
}

fn read_envelope(body: &[u8]) -> Option<Envelope> {
    let body = Body::exact(body, &["format", "keys", "updated", "writer"])?;
    let writer = body.text("writer")?;
    if !body.is_format_1() || writer.is_empty() || writer.chars().nth(MOST_KEYS).is_some() {
        return None;
    }
    Some(Envelope {
        keys: body.keys()?,
        writer: writer.to_owned(),
        updated: body.count("updated")?,
    })
}

/// Why an off-site copy wasn't opened or sealed
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CopyError {
    /// There is a file where it would be opened or sealed to, or where it would be written first, or one was made there
    /// meanwhile
    Exists,
    NotSealed,
    /// What was to be read is a link, a pipe, a folder or a device
    NotAFile,
    /// Sealed with a key that none of those given leads to
    NoKey,
    /// Damaged, cut short or changed
    Damaged,
    Io(ErrorKind),
    /// The system gave no random bytes, for a copy being sealed
    NoRandom,
    /// What was written is still at `dest` with `.part` after it, as it couldn't be removed: the caller has to see to
    /// it. Of a copy being opened, that part is readable. Should the removal fail once the file is in place, `dest`
    /// holds it too.
    PartLeft(Cause),
}

/// What happened before a part was left
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Cause {
    Exists,
    Damaged,
    Io(ErrorKind),
    NoRandom,
}

impl fmt::Display for CopyError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let said = match self {
            Self::Exists => "there's already a file where the copy would be written",
            Self::NotSealed => "this off-site copy isn't one Sanguity sealed",
            Self::NotAFile => "what was to be read isn't an ordinary file",
            Self::NoKey => "this off-site copy was sealed with a key that isn't among those given",
            Self::Damaged => "this off-site copy failed its integrity check",
            Self::Io(kind) => return write!(f, "reading or writing failed: {kind}"),
            Self::NoRandom => "the system gave no random bytes",
            Self::PartLeft(_) => "a part of the off-site copy was left, as it couldn't be removed",
        };
        f.write_str(said)
    }
}

impl std::error::Error for CopyError {}

fn failed(error: io::Error) -> CopyError {
    CopyError::Io(error.kind())
}

/// Opens the off-site copy at `src`, an ordinary file, into `dest`, the backup it holds (mode 600), and gives the id of
/// the outer key it was sealed under. `data_keys` are those to try.
///
/// What is opened goes to `dest` with `.part` after it, which becomes `dest` only once the last chunk has passed its
/// check; a failure leaves neither, or says so (`PartLeft`). A file already at either name is left as it is (`Exists`),
/// and so is one made at `dest` while this runs, where the file system has hard links; where it has none, one made in
/// the instant before the rename is replaced.
pub fn open_copy(src: &Path, dest: &Path, data_keys: &[&DataKey]) -> Result<KeyId, CopyError> {
    // a link that leads nowhere is there too
    if dest.symlink_metadata().is_ok() {
        return Err(CopyError::Exists);
    }
    let mut from = source(src)?;
    let id = sealed_under(&mut from)?;
    let part = part_of(dest);
    let mut tried = false;
    // two data keys may lead to one id: each is tried alone, and the chunks' checks decide
    for data_key in data_keys {
        let OuterKey(key) = outer_key(data_key);
        if key.id() != id {
            continue;
        }
        tried = true;
        from.rewind().map_err(failed)?;
        let mut out = new_file(&part)?;
        match settle(write_out(&mut from, key, &mut out), &part, dest) {
            Ok(()) => return Ok(id),
            Err(CopyError::Damaged) => {}
            Err(error) => return Err(error),
        }
    }
    Err(if tried {
        CopyError::Damaged
    } else {
        CopyError::NoKey
    })
}

/// The id of the outer key a copy says it was sealed under, from its head, which is read
fn sealed_under(from: &mut File) -> Result<KeyId, CopyError> {
    let mut head = Vec::with_capacity(STREAM_HEAD);
    from.take(19).read_to_end(&mut head).map_err(failed)?;
    if head.len() < STREAM_HEAD || !head.starts_with(b"SGS1") {
        return Err(CopyError::NotSealed);
    }
    // the size of a chunk is the file's own word: any but the one copies are written in is refused before reading on
    let size = u32::try_from(CHUNK).map_err(|_| CopyError::Damaged)?;
    if head.get(15..STREAM_HEAD) != Some(&size.to_be_bytes()) {
        return Err(CopyError::Damaged);
    }
    let id = head.get(4..8).and_then(|id| id.try_into().ok());
    id.map(KeyId).ok_or(CopyError::Damaged)
}

/// [`open_copy`] of a copy the caller has open, from its start, into a new file of the caller's own: for one that
/// reaches its folders by handles. After any error `out` holds nothing to be used, and it is the caller's to remove
pub fn open_into(
    from: &mut File,
    out: &mut File,
    data_keys: &[&DataKey],
) -> Result<KeyId, CopyError> {
    from.rewind().map_err(failed)?;
    let id = sealed_under(from)?;
    let mut result = Err(CopyError::NoKey);
    for data_key in data_keys {
        let OuterKey(key) = outer_key(data_key);
        if key.id() != id {
            continue;
        }
        from.rewind().map_err(failed)?;
        // nothing stays of what a key before this one opened
        out.set_len(0).map_err(failed)?;
        out.rewind().map_err(failed)?;
        result = write_out(from, key, out).map(|()| id);
        if result != Err(CopyError::Damaged) {
            break;
        }
    }
    result
}

/// [`seal_copy`] of a backup the caller has open, from where it is read to, into a new file of the caller's own. After
/// any error `out` is part of a copy, and it is the caller's to remove
pub fn seal_into(from: &mut File, out: File, data_key: &DataKey) -> Result<KeyId, CopyError> {
    let OuterKey(key) = outer_key(data_key);
    write_sealed(from, &key, out)?;
    Ok(key.id())
}

/// What is read, opened: an ordinary file, and no link
fn source(path: &Path) -> Result<File, CopyError> {
    file::ordinary(path, OpenOptions::new().read(true), false)
        .map_err(failed)?
        .ok_or(CopyError::NotAFile)
}

/// `dest` with `.part` after it
fn part_of(dest: &Path) -> PathBuf {
    let mut name = OsString::from(dest);
    name.push(".part");
    PathBuf::from(name)
}

/// The part, made anew (mode 600): one already there, or a link, is never written through
fn new_file(part: &Path) -> Result<File, CopyError> {
    let mut options = OpenOptions::new();
    options.write(true).create_new(true);
    #[cfg(unix)]
    std::os::unix::fs::OpenOptionsExt::mode(&mut options, 0o600);
    options.open(part).map_err(|error| match error.kind() {
        ErrorKind::AlreadyExists => CopyError::Exists,
        kind => CopyError::Io(kind),
    })
}

/// Puts a part that was written whole in place as `dest`, or removes it after a failure
fn settle(written: Result<(), CopyError>, part: &Path, dest: &Path) -> Result<(), CopyError> {
    let Err(error) = written.and_then(|()| put_in_place(part, dest)) else {
        sync_folder(dest);
        return Ok(());
    };
    let cause = match error {
        CopyError::Exists => Cause::Exists,
        CopyError::Io(kind) => Cause::Io(kind),
        CopyError::NoRandom => Cause::NoRandom,
        // the second name couldn't be taken away
        CopyError::PartLeft(_) => return Err(error),
        CopyError::Damaged | CopyError::NotSealed | CopyError::NotAFile | CopyError::NoKey => {
            Cause::Damaged
        }
    };
    discard(part, cause)?;
    Err(error)
}

/// Seals the backup at `src` as an off-site copy at `dest` (mode 600), under the outer key of `data_key`, and gives
/// that key's id.
///
/// The caller gives a folder of its own for the copy. As [`open_copy`] does, this writes `dest` with `.part` after it
/// first, which becomes `dest` only once all of it is on the disk, and leaves a file already at either name as it is
/// (`Exists`). `src` is an ordinary file, and whether it is named as a backup is the caller's.
pub fn seal_copy(src: &Path, dest: &Path, data_key: &DataKey) -> Result<KeyId, CopyError> {
    // a link that leads nowhere is there too
    if dest.symlink_metadata().is_ok() {
        return Err(CopyError::Exists);
    }
    let mut from = source(src)?;
    let OuterKey(key) = outer_key(data_key);
    let part = part_of(dest);
    let out = new_file(&part)?;
    settle(write_sealed(&mut from, &key, out), &part, dest)?;
    Ok(key.id())
}

/// The stream of what `from` holds into `out`, and onto the disk
fn write_sealed(from: &mut File, key: &DataKey, out: File) -> Result<(), CopyError> {
    let why = |error| match error {
        VaultError::Io(kind) => CopyError::Io(kind),
        VaultError::NoRandom => CopyError::NoRandom,
        // more chunks than a stream can number: the one other way a sealer fails
        _ => CopyError::Io(ErrorKind::FileTooLarge),
    };
    let mut piece = Zeroizing::new(vec![0; CHUNK]);
    let fill = |to: &mut Sealer<File>| loop {
        let count = match from.read(&mut piece) {
            Ok(0) => break Ok(()),
            Ok(count) => count,
            Err(error) if error.kind() == ErrorKind::Interrupted => continue,
            Err(error) => break Err(VaultError::Io(error.kind())),
        };
        let read = piece
            .get(..count)
            .ok_or(VaultError::Io(ErrorKind::InvalidData))?;
        to.write(read)?;
    };
    let out = stream::sealed(out, key, fill).map_err(why)?;
    out.sync_all().map_err(failed)
}

/// Removes a part after a failure; `PartLeft` with its cause where it can't be
fn discard(part: &Path, cause: Cause) -> Result<(), CopyError> {
    match fs::remove_file(part) {
        Err(error) if error.kind() != ErrorKind::NotFound => Err(CopyError::PartLeft(cause)),
        _ => Ok(()),
    }
}

/// Gives the whole part the name `dest`, without replacing what was made there meanwhile: a second name for it, which
/// fails where there is a file, and then the first taken away. Where the file system gives no second name (Android's
/// app storage among them), a rename, after a last look.
fn put_in_place(part: &Path, dest: &Path) -> Result<(), CopyError> {
    match fs::hard_link(part, dest) {
        Ok(()) => match fs::remove_file(part) {
            Err(error) if error.kind() != ErrorKind::NotFound => {
                Err(CopyError::PartLeft(Cause::Io(error.kind())))
            }
            _ => Ok(()),
        },
        Err(error) if error.kind() == ErrorKind::AlreadyExists => Err(CopyError::Exists),
        Err(_) if dest.symlink_metadata().is_ok() => Err(CopyError::Exists),
        Err(_) => fs::rename(part, dest).map_err(failed),
    }
}

/// The stream's plaintext into `out`, a chunk at a time, and onto the disk
fn write_out(from: &mut File, key: DataKey, out: &mut File) -> Result<(), CopyError> {
    let why = |error| match error {
        VaultError::Io(kind) => CopyError::Io(kind),
        _ => CopyError::Damaged,
    };
    let ring = Keyring::handed_over(vec![key]).map_err(why)?;
    let mut opener = Opener::new(from, &ring).map_err(why)?;
    while let Some(chunk) = opener.next_chunk().map_err(why)? {
        out.write_all(chunk).map_err(failed)?;
    }
    out.sync_all().map_err(failed)
}

/// As in Python, a folder that can't be opened or synced is no failure: the file is in place
fn sync_folder(of: &Path) {
    let folder = of.parent().filter(|folder| !folder.as_os_str().is_empty());
    File::open(folder.unwrap_or(Path::new(".")))
        .and_then(|folder| folder.sync_all())
        .ok(); // weakened: as in Python, the file is in place whether or not the folder syncs
}
