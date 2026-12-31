//! What each fuzz target does with one input. A function panics where a reader does what it must not, and says whether
//! the input, or what was made of it, was read, so that an ordinary test can tell that the reader was reached. No
//! message here holds any of the input. Memory is limited by the fuzzer's own settings (`fuzz.yml`), not here.
//!
//! A fuzzer sees both sides of what is compared, this file's own comparisons of a sealed value with its changed copy
//! among them, and can put them into its inputs: an input as it comes may so open under a key that seals here, and
//! nothing is asked of that. Under a key or a phrase that seals nothing, no input opens.
//!
//! The vault's tests take this file in too (`vault/tests/fuzz_targets.rs`), so it uses only what both have. Every key,
//! password and word here is made up.

use std::fmt::Write as _;
use std::hint::black_box;
use std::sync::OnceLock;

use aes_gcm::aead::{Aead, KeyInit as _, Payload};
use aes_gcm::{Aes256Gcm, Nonce};
use argon2::{Algorithm, Argon2, Block, Params, Version};
use pycompat::date::{Date, DateTime};
use pycompat::json::{self, Options, Style, Value};
use pycompat::re::{Flags, ReError, Regex};
use vault::base;
use vault::key::{DataKey, KeyId, Keyring};
use vault::offsite::{self, Phrase, WordList};
use vault::password::{self, Checked, Passwords, Pepper};
use vault::phone::{self, Protection, Trailer};
use vault::seal;
use vault::stream::{self, Opener};

/// An input read from its start: what a target takes to choose what it does, then what it reads
struct Take<'a>(&'a [u8]);

impl<'a> Take<'a> {
    /// The next byte, 0 once there is none
    fn byte(&mut self) -> u8 {
        let Some((&byte, rest)) = self.0.split_first() else {
            return 0;
        };
        self.0 = rest;
        byte
    }

    fn number(&mut self) -> usize {
        usize::from(u16::from_be_bytes([self.byte(), self.byte()]))
    }

    /// The next `count` bytes, or what is left
    fn some(&mut self, count: usize) -> &'a [u8] {
        let (some, rest) = self.0.split_at(count.min(self.0.len()));
        self.0 = rest;
        some
    }

    /// The next `N` bytes, zeros after the last
    fn array<const N: usize>(&mut self) -> [u8; N] {
        let mut array = [0; N];
        array.iter_mut().for_each(|to| *to = self.byte());
        array
    }

    fn rest(&self) -> &'a [u8] {
        self.0
    }
}

/// Whether this is one of the few inputs, about 1 in `few`, that also goes the slow way. It depends on every byte, so
/// that a fuzzer working from one such input doesn't stay on the slow way. No empty input is one.
fn one_in(few: u32, data: &[u8]) -> bool {
    let mixed = data.iter().fold(0_u32, |mixed, &byte| {
        mixed.wrapping_mul(31).wrapping_add(u32::from(byte))
    });
    mixed % few == few - 1
}

/// The value of what has to succeed, after failing the run if it didn't
fn must<T, E>(result: Result<T, E>, what: &str) -> Option<T> {
    assert!(result.is_ok(), "{what}");
    result.ok()
}

/// `bytes` with a change the input chooses: a bit turned over, cut short, or a byte more, less or other. It may come out
/// as it was.
fn changed(bytes: &[u8], take: &mut Take) -> Vec<u8> {
    let kind = take.byte() % 5;
    let at = take.number() % bytes.len().max(1);
    let with = take.byte();
    let mut out = bytes.to_vec();
    match kind {
        0 => {
            if let Some(byte) = out.get_mut(at) {
                *byte ^= 1 << (with % 8);
            }
        }
        1 => out.truncate(at),
        2 => out.push(with),
        3 => out.insert(at.min(out.len()), with),
        _ => {
            if at < out.len() {
                out.remove(at);
            }
        }
    }
    out
}

/// `json.loads` of any text, and what was read written, read and written again
pub fn json_read(data: &[u8]) -> bool {
    let mut take = Take(data);
    let chosen = take.byte();
    let options = Options {
        max_depth: if chosen & 1 == 0 {
            512
        } else {
            usize::from(chosen >> 2)
        },
        keep_decimals: chosen & 2 != 0,
    };
    let style = Style {
        ascii: chosen & 4 != 0,
        sort_keys: chosen & 8 != 0,
        compact: chosen & 16 != 0,
    };
    let text = String::from_utf8_lossy(take.rest());
    let Ok(read) = json::read(&text, &options) else {
        return false;
    };
    let written = json::write(&read.value, style);
    let again = Options {
        max_depth: 512,
        ..options
    };
    if let Some(again) = must(json::read(&written, &again), "what is written is read") {
        assert!(
            json::write(&again.value, style) == written,
            "what is written is written the same again"
        );
    }
    assert!(!json::py_str(&read.value).is_empty() || matches!(read.value, Value::Str(_)));
    let held = read.value.holds_replacement();
    assert!(!read.mended || held || read.repeated);
    true
}

/// Patterns with the constructs the records' text is read with
fn patterns() -> &'static [Option<Regex>] {
    static PATTERNS: OnceLock<Vec<Option<Regex>>> = OnceLock::new();
    PATTERNS.get_or_init(|| {
        let plain = Flags::default();
        let folded = Flags {
            ignore_case: true,
            ..plain
        };
        let lines = Flags {
            multiline: true,
            ..plain
        };
        [
            (r"\s+", plain),
            (r"[^\w\s]", plain),
            (r"\b(\d+(?:\.\d+)?)\s*(mg|mcg|ml|units?)\b", folded),
            (r"^\s*(.*?)\s*$", lines),
            (r"(\w+)\s*[:=]\s*(\w*)", plain),
            (r"a*", plain),
            (r"(?<=a)b|x(?!y)", plain),
            (r"(?P<word>[A-Z]+)(?:-(?P<number>\d{1,4}))?", folded),
            (r"(\d{4})-(\d\d)-(\d\d)", plain),
            (r"\([^()]*\)|\[[^\]]*\]", plain),
            (
                r"(?:once|twice|daily|weekly|as needed)(?:\s+(?:a|per)\s+day)?",
                folded,
            ),
            (
                r".$",
                Flags {
                    dotall: true,
                    ..plain
                },
            ),
        ]
        .into_iter()
        .map(|(pattern, flags)| must(Regex::new(pattern, flags), "the pattern is taken"))
        .collect()
    })
}

/// Fixed patterns over any text: every match lies in the text, in order, and putting each back as it was changes
/// nothing. A search may be given up, and then says so.
pub fn regex_text(data: &[u8]) -> bool {
    let mut take = Take(data);
    let patterns = patterns();
    let chosen = usize::from(take.byte()) % patterns.len().max(1);
    let Some(Some(regex)) = patterns.get(chosen) else {
        return false;
    };
    let text = String::from_utf8_lossy(take.rest());
    let given_up = |error: ReError| {
        assert!(error == ReError::TooManySteps, "a search only gives up");
    };
    match regex.match_start(&text) {
        Ok(found) => assert!(found.is_none_or(|m| m.span(0).is_some_and(|(from, _)| from == 0))),
        Err(error) => given_up(error),
    }
    match regex.fullmatch(&text) {
        Ok(found) => {
            assert!(found.is_none_or(|m| m.span(0) == Some((0, text.len()))));
        }
        Err(error) => given_up(error),
    }
    match regex.split(&text, 0) {
        Ok(parts) => assert!(!parts.is_empty()),
        Err(error) => given_up(error),
    }
    match regex.sub(r"\g<0>", &text, 0) {
        Ok(same) => assert!(same == *text, "each match put back"),
        Err(error) => given_up(error),
    }
    match regex.find_all(&text) {
        Ok(matches) => {
            let mut end = 0;
            for found in &matches {
                for group in 0..=found.groups() {
                    assert!(found.span(group).is_none() || found.group(group).is_some());
                }
                let span = found.span(0);
                assert!(span.is_some_and(|(from, to)| end <= from && from <= to));
                end = span.map_or(end, |(_, to)| to);
            }
            !matches.is_empty()
        }
        Err(error) => {
            given_up(error);
            false
        }
    }
}

fn ids(ring: &Keyring) -> Vec<KeyId> {
    ring.keys().map(DataKey::id).collect()
}

/// A key file's text: the same keys with a comment after it and with other line ends
pub fn key_file(data: &[u8]) -> bool {
    let mut take = Take(data);
    let mut text = Vec::new();
    // random bytes are hardly ever a key, so some inputs start with one
    if take.byte() & 1 == 1 {
        text.extend_from_slice(base::encode(&take.array::<32>()).as_bytes());
        text.push(b'\n');
    }
    text.extend_from_slice(take.rest());
    let read = |text: &[u8]| Keyring::parse(text).map(|ring| ids(&ring));
    let found = Keyring::parse(&text);
    let said = read(&text);
    let commented = [text.as_slice(), b"\n# more\n"].concat();
    assert!(read(&commented) == said, "a comment adds nothing");
    let windows: Vec<u8> = text
        .iter()
        .flat_map(|&byte| {
            let end = (byte == b'\n').then_some(b'\r');
            end.into_iter().chain([byte])
        })
        .collect();
    assert!(read(&windows) == said, "line ends of either kind");
    found.is_ok_and(|ring| {
        assert!(ids(&ring).first() == Some(&ring.current().id()));
        true
    })
}

fn current_key() -> DataKey {
    DataKey::from_bytes([7; 32])
}

fn older_key() -> DataKey {
    DataKey::from_bytes([8; 32])
}

/// A key that nothing in the process is sealed under, so that no input holds a value of its own that opens with it
fn stranger_key() -> DataKey {
    DataKey::from_bytes([11; 32])
}

fn stranger() -> Option<Keyring> {
    must(
        Keyring::handed_over(vec![stranger_key()]),
        "one key is a keyring",
    )
}

fn ring() -> Option<Keyring> {
    must(
        Keyring::handed_over(vec![current_key(), older_key()]),
        "two keys are a keyring",
    )
}

/// Sealed values: no bytes open with a key that sealed nothing, and no changed value opens
pub fn open_small(data: &[u8]) -> bool {
    let mut take = Take(data);
    let (Some(ring), Some(stranger)) = (ring(), stranger()) else {
        return false;
    };
    let chosen = take.byte();
    let key = if chosen & 1 == 0 {
        current_key()
    } else {
        older_key()
    };

    // as it comes, and after what a sealed value starts with
    let headed = [b"SGE1".as_slice(), &key.id().0, take.rest()].concat();
    for bytes in [take.rest(), &headed] {
        black_box(seal::open(&ring, bytes).is_ok());
        seal::needs_resealing(&ring, bytes);
        let length = u64::try_from(bytes.len()).unwrap_or(u64::MAX);
        if let Ok(plain) = stream::plain_size(length, bytes) {
            assert!(plain <= length);
        }
    }
    let id = stranger_key().id().0;
    let headed = [b"SGE1".as_slice(), &id, take.rest()].concat();
    for bytes in [take.rest(), &headed] {
        assert!(
            seal::open(&stranger, bytes).is_err(),
            "opened with a key that sealed nothing"
        );
    }
    let text = String::from_utf8_lossy(take.rest());
    let body = base::encode(&[id.as_slice(), take.rest()].concat());
    for text in [
        text.to_string(),
        format!("enc:1:{text}"),
        format!("enc:1:{body}"),
    ] {
        black_box(seal::open_field(&ring, &text).is_ok());
        seal::field_needs_resealing(&ring, &text);
        assert!(
            seal::open_field(&stranger, &text).is_err(),
            "a field opened with a key that sealed nothing"
        );
    }

    let length = usize::from(take.byte());
    let value = take.some(length);
    let Some(sealed) = must(seal::seal(&key, value), "a value is sealed") else {
        return false;
    };
    assert!(seal::open(&ring, &sealed).is_ok_and(|plain| plain == value));
    let other = changed(&sealed, &mut take);
    assert!(
        other == sealed || seal::open(&ring, &other).is_err(),
        "a changed value opened"
    );

    let words = String::from_utf8_lossy(value);
    let Some(field) = must(seal::seal_field(&key, &words), "a field is sealed") else {
        return false;
    };
    assert!(seal::open_field(&ring, &field).is_ok_and(|plain| plain == words));
    let other = changed(field.as_bytes(), &mut take);
    // Python's base64 passes over what isn't in its alphabet, so a changed field may hold the same bytes
    if let Ok(other) = std::str::from_utf8(&other) {
        assert!(
            seal::open_field(&ring, other).map_or(true, |plain| plain == words),
            "a changed field opened as something else"
        );
    }
    true
}

/// The whole plaintext of a stream, or the first error
fn opened(sealed: &[u8], ring: &Keyring) -> Option<Vec<u8>> {
    let mut opener = Opener::new(sealed, ring).ok()?;
    let mut plain = Vec::new();
    loop {
        match opener.next_chunk() {
            Ok(Some(chunk)) => plain.extend_from_slice(chunk),
            Ok(None) => return Some(plain),
            Err(_) => return None,
        }
    }
}

/// A stream as `stream.rs` says one is laid out, in chunks of `size` so that a short input makes many: its head, and
/// each chunk sealed
fn chunks_of(key: &[u8; 32], prefix: [u8; 7], size: u8, plain: &[u8]) -> Option<Vec<Vec<u8>>> {
    let id = DataKey::from_bytes(*key).id();
    let head = [
        b"SGS1".as_slice(),
        &id.0,
        &prefix,
        &u32::from(size).to_be_bytes(),
    ]
    .concat();
    let mut pieces: Vec<&[u8]> = plain.chunks(usize::from(size).max(1)).collect();
    if pieces.is_empty() {
        pieces.push(&[]);
    }
    let cipher = Aes256Gcm::new(key.into());
    let mut out = vec![head.clone()];
    let count = pieces.len();
    for (number, piece) in (0_u32..).zip(pieces) {
        let last = usize::try_from(number).is_ok_and(|number| number + 1 == count);
        let mut nonce = [0; 12];
        let parts = prefix
            .into_iter()
            .chain(number.to_be_bytes())
            .chain([u8::from(last)]);
        nonce
            .iter_mut()
            .zip(parts)
            .for_each(|(to, from)| *to = from);
        let payload = Payload {
            msg: piece,
            aad: &head,
        };
        out.push(must(
            cipher.encrypt(&Nonce::from(nonce), payload),
            "a chunk is sealed",
        )?);
    }
    Some(out)
}

/// Streams: no bytes open with a key that sealed nothing, and no changed stream opens whole
pub fn open_stream(data: &[u8]) -> bool {
    let mut take = Take(data);
    let (Some(ring), Some(stranger)) = (ring(), stranger()) else {
        return false;
    };
    let chosen = take.byte();

    let headed = [b"SGS1".as_slice(), &current_key().id().0, take.rest()].concat();
    for bytes in [take.rest(), &headed] {
        black_box(opened(bytes, &ring).is_some());
    }
    let headed = [b"SGS1".as_slice(), &stranger_key().id().0, take.rest()].concat();
    for bytes in [take.rest(), &headed] {
        assert!(
            opened(bytes, &stranger).is_none(),
            "opened with a key that sealed nothing"
        );
    }

    let size = 1 + take.byte() % 64;
    let prefix = take.array();
    let length = take.number() % 512;
    let plain = take.some(length);
    let Some(chunks) = chunks_of(&[7; 32], prefix, size, plain) else {
        return false;
    };
    let sealed = chunks.concat();
    assert!(
        opened(&sealed, &ring).is_some_and(|out| out == plain),
        "a whole stream opens"
    );
    let length = u64::try_from(sealed.len()).unwrap_or(u64::MAX);
    assert!(stream::plain_size(length, &sealed).is_ok_and(|size| size == plain.len() as u64));

    let other = if chosen & 1 == 0 {
        changed(&sealed, &mut take)
    } else {
        // whole chunks left out, given twice or out of order
        let mut moved = chunks.clone();
        let from = 1 + take.number() % (moved.len() - 1).max(1);
        let to = 1 + take.number() % (moved.len() - 1).max(1);
        match chosen >> 1 & 3 {
            0 if from < moved.len() => {
                moved.remove(from);
            }
            1 => {
                if let Some(chunk) = moved.get(from).cloned() {
                    moved.insert(to.min(moved.len()), chunk);
                }
            }
            _ if from < moved.len() && to < moved.len() => moved.swap(from, to),
            _ => {}
        }
        moved.concat()
    };
    assert!(
        other == sealed || opened(&other, &ring).is_none(),
        "a changed stream opened"
    );
    true
}

/// Argon2id as `password.rs` reads it, at costs small enough to make many of
fn stored_hash(secret: &str, take: &mut Take) -> Option<String> {
    let p = 1 + u32::from(take.byte() % 4);
    let m = 8 * p + u32::from(take.byte() % 64);
    let t = 1 + u32::from(take.byte() % 3);
    let salt = vec![take.byte(); 8 + usize::from(take.byte() % 57)];
    let mut hash = vec![0; 16 + usize::from(take.byte() % 49)];
    let params = must(Params::new(m, t, p, Some(hash.len())), "small costs")?;
    let mut memory = vec![Block::default(); params.block_count()];
    must(
        Argon2::new(Algorithm::Argon2id, Version::V0x13, params).hash_password_into_with_memory(
            secret.as_bytes(),
            &salt,
            &mut hash,
            &mut memory,
        ),
        "a small hash",
    )?;
    let (salt, hash) = (base::encode(&salt), base::encode(&hash));
    Some(format!(
        "$argon2id$v=19$m={m},t={t},p={p}${}${}",
        salt.trim_end_matches('='),
        hash.trim_end_matches('=')
    ))
}

/// Stored password and recovery-code hashes, and what is typed against them
pub fn password_text(data: &[u8]) -> bool {
    let mut take = Take(data);
    let chosen = take.byte();
    let peppered = chosen & 64 != 0;
    let pepper = Pepper::from_bytes([3; 32]);
    let length = usize::from(take.byte());
    let typed = String::from_utf8_lossy(take.some(length)).into_owned();

    let secret = if peppered {
        base::encode(&pepper.mac(typed.as_bytes()))
    } else {
        typed.clone()
    };
    let Some(hash) = stored_hash(&secret, &mut take) else {
        return false;
    };
    let stored = if peppered {
        format!("pepper1:{hash}")
    } else {
        hash
    };

    let raw = String::from_utf8_lossy(take.rest());
    for text in [&stored, raw.as_ref()] {
        password::needs_rehash(text);
        black_box(password::recovery_matches(&pepper, text, &typed));
    }
    password::token_hash(&raw);
    assert!(password::same(typed.as_bytes(), raw.as_bytes()) == (typed == raw));
    if let Ok(code) = password::recovery_hash(&pepper, &typed) {
        assert!(password::recovery_matches(&pepper, &code, &typed));
    }

    let passwords = Passwords::new(Pepper::from_bytes([3; 32]), 1);
    let answer = passwords.check(Some(&stored), &typed);
    assert!(answer == Ok(Checked::Yes), "the password of its own hash");
    // every other answer takes the work of a check at today's costs, so few inputs ask for one
    if one_in(128, data) {
        let other = changed(stored.as_bytes(), &mut take);
        let other = String::from_utf8_lossy(&other);
        assert!(
            other == stored || passwords.check(Some(&other), &typed) == Ok(Checked::No),
            "a changed hash matched"
        );
        black_box(passwords.check(Some(&raw), &typed).is_ok());
    }
    true
}

/// 7,776 made-up words of small letters, as `WordList::from_text` takes a list
fn word_list() -> Option<&'static WordList> {
    static WORDS: OnceLock<Option<WordList>> = OnceLock::new();
    WORDS
        .get_or_init(|| {
            let mut text = String::new();
            for place in 0..7776_u32 {
                for die in (0..5).rev() {
                    let face = place / 6_u32.pow(die) % 6;
                    text.extend(char::from_digit(face + 1, 10));
                }
                text.push('\t');
                for letter in (0..3).rev() {
                    let letter = place / 26_u32.pow(letter) % 26;
                    text.extend(char::from_digit(letter + 10, 36));
                }
                text.push('\n');
            }
            must(WordList::from_text(&text), "the list is taken")
        })
        .as_ref()
}

/// The key the envelopes of the made-up phrase are sealed under, derived as `offsite.rs` does, so that any body can be
/// put in one
fn envelope_key(phrase: &Phrase) -> Option<&'static DataKey> {
    static KEY: OnceLock<Option<DataKey>> = OnceLock::new();
    KEY.get_or_init(|| {
        let params = must(scrypt::Params::new(15, 8, 1), "the costs")?;
        let mut key = [0; 32];
        must(
            scrypt::scrypt(
                phrase.as_bytes(),
                b"sanguity recovery v1",
                &params,
                &mut key,
            ),
            "the key is derived",
        )?;
        Some(DataKey::from_bytes(key))
    })
    .as_ref()
}

/// Recovery phrases as typed, and key envelopes: as they come, with any body under the right phrase, and changed
pub fn envelope(data: &[u8]) -> bool {
    let mut take = Take(data);
    let chosen = take.byte();
    let phrase = Phrase::from_bytes([9; 16]);
    let Some(list) = word_list() else {
        return false;
    };
    if let Ok(typed) = Phrase::parse(&String::from_utf8_lossy(take.rest()), list) {
        let again = Phrase::parse(&typed.words(list).join(" "), list);
        assert!(again.is_ok_and(|again| again.as_bytes() == typed.as_bytes()));
    }
    let own = Phrase::from_bytes(take.array());
    let again = Phrase::parse(&own.words(list).join(", "), list);
    assert!(again.is_ok_and(|again| again.as_bytes() == own.as_bytes()));
    black_box(offsite::open_envelope(take.rest(), &phrase).is_ok());
    // nothing is sealed under this one
    let stranger = Phrase::from_bytes([10; 16]);
    assert!(
        offsite::open_envelope(take.rest(), &stranger).is_err(),
        "opened with a phrase that sealed nothing"
    );

    // the phrase's key takes some work, so only some inputs go on
    if !one_in(32, data) {
        return true;
    }
    let writer_length = usize::from(take.byte() % 80);
    let writer = String::from_utf8_lossy(take.some(writer_length)).into_owned();
    let updated = u64::from_be_bytes(take.array());
    let keys = [current_key(), older_key()];
    let keys: Vec<&DataKey> = keys.iter().take(1 + usize::from(chosen >> 4 & 1)).collect();

    let body = if chosen & 32 != 0 {
        take.rest().to_vec()
    } else {
        let mut body = String::from("{\"format\":1,\"keys\":[\"");
        body.push_str(&base::encode(&take.array::<32>()));
        let style = Style {
            ascii: chosen & 64 != 0,
            sort_keys: false,
            compact: true,
        };
        let written = json::write(&Value::Str(writer.clone()), style);
        must(
            write!(body, "\"],\"updated\":{updated},\"writer\":{written}}}"),
            "a body is written",
        );
        body.into_bytes()
    };
    let Some(key) = envelope_key(&phrase) else {
        return false;
    };
    let Some(blob) = must(seal::seal(key, &body), "a body is sealed") else {
        return false;
    };
    if let Ok(held) = offsite::open_envelope(&blob, &phrase) {
        assert!((1..=64).contains(&held.keys.len()));
        assert!((1..=64).contains(&held.writer.chars().count()));
    }

    let sealed = offsite::seal_envelope(&phrase, &keys, &writer, updated);
    let fits = (1..=64).contains(&writer.chars().count());
    assert!(sealed.is_ok() == fits, "a writer of 1 to 64 characters");
    let Ok(sealed) = sealed else {
        return true;
    };
    let held = offsite::open_envelope(&sealed, &phrase);
    assert!(
        held.is_ok_and(|held| held.writer == writer
            && held
                .keys
                .iter()
                .map(DataKey::id)
                .eq(keys.iter().map(|key| key.id()))),
        "what was sealed is held"
    );
    let other = changed(&sealed, &mut take);
    assert!(
        other == sealed || offsite::open_envelope(&other, &phrase).is_err(),
        "a changed envelope opened"
    );
    true
}

/// A phone backup's keys' part and last bytes: any of them, and those written here, changed where there is a password
pub fn phone_keys(data: &[u8]) -> bool {
    let mut take = Take(data);
    let chosen = take.byte();
    // the password's hash takes much work, so only some inputs ask for it
    let hashing = one_in(128, data);
    let password = "made-up password";
    if let Ok(Trailer::Version2 { keys_len }) = phone::trailer(take.rest()) {
        assert!(usize::try_from(keys_len).is_ok_and(|length| length <= phone::MOST));
    }

    let readable = [b"\0".as_slice(), take.rest()].concat();
    for part in [take.rest(), &readable] {
        // a locked part that looks whole has its password hashed
        let given = hashing.then_some(password);
        if let Ok(held) = phone::open_keys(part, given) {
            assert!((1..=64).contains(&held.keys.len()));
            assert!(
                given.is_some() || held.password.is_none(),
                "no password opened it"
            );
        }
    }

    let keys = [current_key(), older_key()];
    let keys: Vec<&DataKey> = keys.iter().take(1 + usize::from(chosen >> 6 & 1)).collect();
    let file = DataKey::from_bytes(take.array());
    let updated = u64::from_be_bytes(take.array());
    let length = usize::from(take.byte() % 60);
    let typed = format!("{password} {}", String::from_utf8_lossy(take.some(length)));
    let protection = if hashing {
        Protection::Password(&typed)
    } else {
        Protection::Readable
    };
    let Some(part) = must(
        phone::seal_keys(&file, &keys, updated, protection),
        "a keys' part is made",
    ) else {
        return false;
    };
    let given = hashing.then_some(typed.as_str());
    assert!(
        phone::open_keys(&part, given).is_ok_and(|held| held.file.id() == file.id()
            && held
                .keys
                .iter()
                .map(DataKey::id)
                .eq(keys.iter().map(|key| key.id()))),
        "what was written is held"
    );
    let other = changed(&part, &mut take);
    if hashing {
        assert!(
            other == *part || phone::open_keys(&other, given).is_err(),
            "a changed part opened"
        );
    } else {
        // a readable part has nothing to check it with: it is only read
        black_box(phone::open_keys(&other, None).is_ok());
    }
    true
}

/// Dates and times as `fromisoformat` reads them, the input as it comes and without its first byte: what was read is
/// written and read the same again
pub fn date_parse(data: &[u8]) -> bool {
    let mut read = false;
    for bytes in [data, data.get(1..).unwrap_or_default()] {
        let text = String::from_utf8_lossy(bytes);
        if let Some(date) = Date::parse(&text) {
            assert!(Date::parse(&date.isoformat()) == Some(date));
            assert!(Date::from_ordinal(date.ordinal()) == Some(date));
            assert!(date.weekday() < 7);
            read = true;
        }
        if let Some(time) = DateTime::parse(&text) {
            assert!(DateTime::parse(&time.isoformat()) == Some(time));
            assert!(time.without_micros().micro == 0);
            if let Some(utc) = time.to_utc() {
                assert!(utc.to_utc() == Some(utc));
            }
            read = true;
        }
    }
    read
}
