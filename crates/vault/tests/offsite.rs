//! Off-site copies, the recovery phrase and the key envelope against what `server/offsite.py` wrote
//! (`python3 tools/pycompat_data.py offsite`), with made-up keys. The recovery words are read from the server's own list
//! as the tests run: neither these tests nor the table hold one.

mod again;

use std::fs;
use std::io::{self, ErrorKind};
use std::path::{Path, PathBuf};

use hkdf::Hkdf;
use pycompat::json::{Int, Options, Value, read};
use sha2::{Digest, Sha256};
use vault::key::{DataKey, Keyring};
use vault::offsite::{
    Cause, CopyError, EnvelopeError, Phrase, PhraseError, WordList, open_copy, open_envelope,
    open_into, outer_key, seal_copy, seal_envelope, seal_into,
};
use vault::seal;
use vault::stream::{CHUNK, Opener};

const TABLE: &str = include_str!("data/offsite.tsv");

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

fn key(text: &str) -> Option<DataKey> {
    Some(DataKey::from_bytes(unhex(text)?.try_into().ok()?))
}

/// Made-up data keys, joined by commas
fn keys(text: &str) -> Option<Vec<DataKey>> {
    text.split(',').filter(|k| !k.is_empty()).map(key).collect()
}

/// The data key of bytes 0 to 31
fn dk() -> DataKey {
    let mut bytes = [0; 32];
    bytes.iter_mut().zip(0..).for_each(|(byte, n)| *byte = n);
    DataKey::from_bytes(bytes)
}

fn refs(keys: &[DataKey]) -> Vec<&DataKey> {
    keys.iter().collect()
}

/// The made-up phrase of bytes 0 to 15
fn phrase() -> Phrase {
    let mut bytes = [0; 16];
    bytes.iter_mut().zip(0..).for_each(|(byte, n)| *byte = n);
    Phrase::from_bytes(bytes)
}

fn only(key: DataKey) -> Option<Keyring> {
    Keyring::handed_over(vec![key]).ok()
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

/// A vector's value; empty, which no vector is, for a name the table hasn't
fn vector(name: &str) -> &'static str {
    rows("vector", 17)
        .into_iter()
        .find_map(|(_, c)| c.get(1).copied().filter(|_| c.first() == Some(&name)))
        .unwrap_or_default()
}

/// The server's word list
fn list_text() -> io::Result<String> {
    fs::read_to_string(
        Path::new(env!("CARGO_MANIFEST_DIR")).join("../../server/wordlist/eff-large.txt"),
    )
}

fn words_of_list(text: &str) -> Vec<&str> {
    text.lines()
        .filter_map(|line| line.split_once('\t').map(|(_, word)| word))
        .collect()
}

fn list() -> Option<WordList> {
    WordList::from_text(&list_text().ok()?).ok()
}

/// A folder of its own, removed when dropped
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

#[test]
fn vectors_match() {
    // V1: the HKDF underneath (RFC 5869)
    let mut out = [0; 42];
    let salt: Vec<u8> = (0..13).collect();
    let info: Vec<u8> = (0xf0..0xfa).collect();
    Hkdf::<Sha256>::new(Some(&salt), &[0x0b; 22])
        .expand(&info, &mut out)
        .unwrap();
    assert_eq!(hex(&out), vector("V1"));

    // V2 to V4: outer keys, told by what they seal and by their ids
    let data: [(&str, String, &str); 3] = [
        (
            "V2",
            (0..32).map(|n| format!("{n:02x}")).collect(),
            "ac8a5c85",
        ),
        (
            "V3",
            (32..64).map(|n| format!("{n:02x}")).collect(),
            "5b635197",
        ),
        ("V4", "ff".repeat(32), "70507ba1"),
    ];
    for (name, data_key, id) in data {
        let data_key = key(&data_key).unwrap();
        assert_eq!(hex(&outer_key(&data_key).id().0), id, "{name}");
        let sealed = copy_of(b"made up", &data_key).unwrap();
        assert_eq!(
            opened_under(&sealed, key(vector(name)).unwrap()).unwrap(),
            b"made up",
            "{name}"
        );
    }

    // V5: the scrypt underneath (RFC 7914)
    let mut out = [0; 64];
    let params = scrypt::Params::new(14, 8, 1).unwrap();
    scrypt::scrypt(b"pleaseletmein", b"SodiumChloride", &params, &mut out).unwrap();
    assert_eq!(hex(&out), vector("V5"));

    // V6 and V10: the phrase's key, which opens the envelope sealed under the phrase
    let v10 = unhex(vector("V10")).unwrap();
    assert_eq!(hex(&Sha256::digest(&v10)), vector("V10.sha"));
    assert_eq!(hex(&key(vector("V6")).unwrap().id().0), "a09f2727");
    assert!(seal::open(&only(key(vector("V6")).unwrap()).unwrap(), &v10).is_ok());
    let envelope = open_envelope(&v10, &phrase()).unwrap();
    assert_eq!(envelope.writer, "zq7-test-uid");
    assert!(envelope.updated == Int::Small(1_765_497_600));
    assert_eq!(envelope.keys.len(), 1);
    assert_eq!(envelope.keys[0].id(), dk().id());

    // V7: streams under the outer key, in chunks of 16
    for (name, plain) in [
        ("V7.27", b"Zq7 fictional backup bytes!".to_vec()),
        ("V7.0", Vec::new()),
        ("V7.32", vec![b'A'; 32]),
    ] {
        let sealed = unhex(vector(name)).unwrap();
        let outer = key(vector("V2")).unwrap();
        assert_eq!(outer.id(), outer_key(&dk()).id());
        assert_eq!(opened_under(&sealed, outer).unwrap(), plain, "{name}");
    }

    // V8: an off-site copy
    let folder = Folder::new().unwrap();
    let (src, dest) = (folder.0.join("v8.sge"), folder.0.join("v8.tar.gz"));
    let v8 = unhex(vector("V8")).unwrap();
    assert_eq!(hex(&Sha256::digest(&v8)), vector("V8.sha"));
    fs::write(&src, v8).unwrap();
    assert_eq!(
        open_copy(&src, &dest, &[&dk()]).map(|id| hex(&id.0)),
        Ok("ac8a5c85".to_owned())
    );
    assert_eq!(fs::read(&dest).unwrap(), b"Zq7 fictional backup bytes!");

    // V9: a value sealed under a key of the caller's own
    assert_eq!(
        seal::open(&only(dk()).unwrap(), &unhex(vector("V9")).unwrap()).unwrap(),
        b"Zq7 fictional field"
    );

    // V11: the words of three phrases, by their places
    let text = list_text().unwrap();
    let all = words_of_list(&text);
    for (name, entropy) in [
        ("V11.1", Phrase::from_bytes([0; 16])),
        ("V11.2", phrase()),
        ("V11.3", Phrase::from_bytes([0xff; 16])),
    ] {
        let expected: Vec<&str> = vector(name)
            .split(',')
            .map(|at| all[at.parse::<usize>().unwrap()])
            .collect();
        assert!(entropy.words(&list().unwrap()) == expected, "{name}");
    }
}

#[test]
fn outer_keys_match_python() {
    let differ: Vec<String> = rows("outer", 24)
        .into_iter()
        .filter_map(|(at, c)| {
            let data_key = key(c[0]).unwrap();
            let opens = copy_of(b"made up", &data_key)
                .ok()
                .and_then(|sealed| opened_under(&sealed, key(c[1])?));
            let same =
                hex(&outer_key(&data_key).id().0) == c[2] && opens.as_deref() == Some(b"made up");
            (!same).then(|| format!("row {at}"))
        })
        .collect();
    check(&differ);
}

#[test]
fn words_match_python() {
    let text = list_text().unwrap();
    let all = words_of_list(&text);
    let list = list().unwrap();
    let differ: Vec<String> = rows("words", 205)
        .into_iter()
        .filter_map(|(at, c)| {
            let entropy: [u8; 16] = unhex(c[0]).unwrap().try_into().unwrap();
            let expected: Vec<&str> = c[1]
                .split(',')
                .map(|at| all[at.parse::<usize>().unwrap()])
                .collect();
            let phrase = Phrase::from_bytes(entropy);
            let back = Phrase::parse(&expected.join(" "), &list);
            let same = phrase.words(&list) == expected
                && back.is_ok_and(|back| back.as_bytes() == &entropy);
            (!same).then(|| format!("row {at}"))
        })
        .collect();
    check(&differ);
}

fn text_of(value: &Value) -> Option<&str> {
    match value {
        Value::Str(text) => Some(text),
        _ => None,
    }
}

fn place(value: &Value) -> Option<usize> {
    match value {
        Value::Int(Int::Small(at)) => usize::try_from(*at).ok(),
        _ => None,
    }
}

/// A phrase as typed, from the table's pieces
fn typed(pieces: &str, all: &[&str]) -> Option<String> {
    let options = Options {
        max_depth: 4,
        keep_decimals: false,
    };
    let Value::Array(pieces) = read(pieces, &options).ok()?.value else {
        return None;
    };
    pieces
        .iter()
        .map(|piece| match piece {
            Value::Str(text) => Some(text.clone()),
            Value::Array(change) => {
                let word = *all.get(place(change.get(1)?)?)?;
                Some(match text_of(change.first()?)? {
                    "u" => word.to_ascii_uppercase(),
                    "t" => {
                        // Python's title(): a capital at the start and after each hyphen
                        let parts = word.split('-').map(|part| {
                            let mut letters = part.chars();
                            let first = letters.next().map(|c| c.to_ascii_uppercase());
                            first.into_iter().chain(letters).collect::<String>()
                        });
                        parts.collect::<Vec<_>>().join("-")
                    }
                    _ => word.replace(text_of(change.get(2)?)?, text_of(change.get(3)?)?),
                })
            }
            other => Some((*all.get(place(other)?)?).to_owned()),
        })
        .collect()
}

#[test]
fn phrase_reading_matches_python() {
    let text = list_text().unwrap();
    let all = words_of_list(&text);
    let list = list().unwrap();
    let differ: Vec<String> = rows("parse", 118)
        .into_iter()
        .filter_map(|(at, c)| {
            let typed = typed(c[0], &all).unwrap();
            let got = match Phrase::parse(&typed, &list) {
                Ok(phrase) => format!("ok {}", hex(phrase.as_bytes())),
                Err(PhraseError::Count(count)) => format!("!count {count}"),
                Err(PhraseError::Word(word)) => format!("!word {word}"),
                Err(PhraseError::NotAPhrase) => "!range".to_owned(),
            };
            (got != c[1]).then(|| format!("row {at}: Python {}, Rust {got}", c[1]))
        })
        .collect();
    check(&differ);
}

/// The table's change made to the list's text, as the table's maker makes it
fn changed(text: &str, what: &str) -> Option<String> {
    let lines: Vec<&str> = text.lines().collect();
    let (&first, rest) = lines.split_first()?;
    let (&second, after) = rest.split_first()?;
    let (number, word) = first.split_once('\t')?;
    let joined = |new: Vec<String>| {
        new.iter()
            .map(|line| format!("{line}\n"))
            .collect::<String>()
    };
    let all = || {
        lines
            .iter()
            .map(|&line| line.to_owned())
            .collect::<Vec<_>>()
    };
    let with_first = |new: String| {
        let mut lines = all();
        if let Some(line) = lines.first_mut() {
            *line = new;
        }
        joined(lines)
    };
    Some(match what {
        "whole" => text.to_owned(),
        "no last line feed" => text.strip_suffix('\n')?.to_owned(),
        "two last line feeds" => format!("{text}\n"),
        "windows line ends" => text.replace('\n', "\r\n"),
        "empty" => String::new(),
        "a line feed alone" => "\n".to_owned(),
        "one short" => {
            let mut lines = all();
            lines.pop();
            joined(lines)
        }
        "two swapped" => {
            let start = [second.to_owned(), first.to_owned()];
            joined(
                start
                    .into_iter()
                    .chain(after.iter().map(|&l| l.to_owned()))
                    .collect(),
            )
        }
        "a word twice" => {
            let start = [
                first.to_owned(),
                format!("{}\t{word}", second.split_once('\t')?.0),
            ];
            joined(
                start
                    .into_iter()
                    .chain(after.iter().map(|&l| l.to_owned()))
                    .collect(),
            )
        }
        "a capital" => {
            let mut letters = word.chars();
            let capital = letters.next()?.to_ascii_uppercase();
            with_first(format!("{number}\t{capital}{}", letters.as_str()))
        }
        "a blank line" => {
            let mut lines = all();
            lines.insert(1, String::new());
            joined(lines)
        }
        "a space after" => with_first(format!("{first} ")),
        "one more" => format!("{text}66667\tzq\n"),
        "a wrong number" => with_first(format!("11112\t{word}")),
        "an arabic digit" => with_first(format!("1111\u{661}\t{word}")),
        "a space for the tab" => with_first(format!("{number} {word}")),
        "a digit in a word" => with_first(format!("{first}1")),
        "a hyphen at the end" => with_first(format!("{first}-")),
        "a hyphen at the start" => with_first(format!("{number}\t-{word}")),
        "two hyphens" => with_first(format!("{first}--zq")),
        "a hyphened word" => with_first(format!("{first}-zq")),
        "another word" => with_first(format!("{number}\tzqzq")),
        "a letter beyond ascii" => with_first(format!("{number}\t\u{e9}")),
        "no word" => with_first(format!("{number}\t")),
        _ => return None,
    })
}

#[test]
fn word_list_reading_matches_python() {
    let text = list_text().unwrap();
    let differ: Vec<String> = rows("list", 24)
        .into_iter()
        .filter_map(|(at, c)| {
            let changed = changed(&text, c[0]).unwrap();
            let got = if WordList::from_text(&changed).is_ok() {
                "ok"
            } else {
                "!"
            };
            (got != c[1]).then(|| format!("row {at} ({}): Python {}, Rust {got}", c[0], c[1]))
        })
        .collect();
    check(&differ);
}

/// What opening an envelope gave, as the table writes it, but for the writer, which is compared on its own
fn opened(blob: &[u8], phrase: &Phrase) -> (String, Option<String>) {
    match open_envelope(blob, phrase) {
        Ok(envelope) => {
            let ids: Vec<String> = envelope.keys.iter().map(|k| hex(&k.id().0)).collect();
            let updated = match &envelope.updated {
                Int::Small(n) => n.to_string(),
                Int::Big(digits) => digits.to_string(),
            };
            (
                format!("ok {} {updated}", ids.join(",")),
                Some(envelope.writer),
            )
        }
        Err(EnvelopeError::WrongPhrase) => ("!wrong".to_owned(), None),
        Err(EnvelopeError::Damaged) => ("!damaged".to_owned(), None),
        Err(other) => (format!("{other:?}"), None),
    }
}

/// The table's result in the form `opened` gives
fn expected(result: &str) -> (String, Option<String>) {
    let parts: Vec<&str> = result.split(' ').collect();
    let ["ok", data_keys, writer, updated] = parts.as_slice() else {
        return (result.to_owned(), None);
    };
    let ids: Vec<String> = keys(data_keys)
        .unwrap_or_default()
        .iter()
        .map(|k| hex(&k.id().0))
        .collect();
    let options = Options {
        max_depth: 1,
        keep_decimals: false,
    };
    let writer = read(writer, &options)
        .ok()
        .and_then(|read| text_of(&read.value).map(str::to_owned));
    (format!("ok {} {updated}", ids.join(",")), writer)
}

#[test]
fn envelope_shape_is_exact() {
    let phrase = phrase();
    let envelopes = rows("envelope", 143);
    // each row derives the phrase's key, which is slow by design and slower in a debug build: four at a time
    let differ: Vec<String> = std::thread::scope(|scope| {
        let phrase = &phrase;
        let parts: Vec<_> = envelopes
            .chunks(envelopes.len().div_ceil(4))
            .map(|part| {
                scope.spawn(move || {
                    part.iter()
                        .filter_map(|(at, c)| {
                            let got = opened(&unhex(c[0]).unwrap(), phrase);
                            (got != expected(c[1])).then(|| format!("row {at}: Rust {}", got.0))
                        })
                        .collect::<Vec<_>>()
                })
            })
            .collect();
        parts
            .into_iter()
            .flat_map(|part| part.join().unwrap())
            .collect()
    });
    check(&differ);

    // the longest envelope there may be, and one byte more
    let ring = only(key(vector("V6")).unwrap()).unwrap();
    let body = seal::open(&ring, &unhex(vector("V10")).unwrap()).unwrap();
    for (at, c) in rows("padded", 3) {
        let total: usize = c[0].parse().unwrap();
        let mut long = body.clone();
        long.resize(total - 36, b' ');
        let blob = seal::seal(ring.current(), &long).unwrap();
        assert_eq!(blob.len(), total);
        let got = opened(&blob, &phrase).0;
        assert_eq!(got.split(' ').next(), Some(c[1]), "row {at}");
    }
}

#[test]
fn what_is_sealed_is_what_python_seals() {
    let phrase = phrase();
    let ring = only(key(vector("V6")).unwrap()).unwrap();
    for (at, c) in rows("seal", 4) {
        let data_keys = keys(c[0]).unwrap();
        let options = Options {
            max_depth: 1,
            keep_decimals: false,
        };
        let writer = read(c[1], &options).unwrap().value;
        let writer = text_of(&writer).unwrap();
        let updated: u64 = c[2].parse().unwrap();
        let python = seal::open(&ring, &unhex(c[3]).unwrap()).unwrap();
        let blob = seal_envelope(&phrase, &refs(&data_keys), writer, updated).unwrap();
        assert!(
            seal::open(&ring, &blob).is_ok_and(|body| body == python),
            "row {at}"
        );
        let envelope = open_envelope(&unhex(c[3]).unwrap(), &phrase).unwrap();
        assert_eq!(envelope.writer, writer, "row {at}");
        let ids: Vec<_> = envelope.keys.iter().map(DataKey::id).collect();
        assert_eq!(ids, data_keys.iter().map(DataKey::id).collect::<Vec<_>>());
    }
    // a nonce of its own each time
    let first = seal_envelope(&phrase, &[&dk()], "u", 1).unwrap();
    assert_ne!(first, seal_envelope(&phrase, &[&dk()], "u", 1).unwrap());
}

#[test]
fn what_python_refuses_to_seal_is_refused() {
    let phrase = phrase();
    let many =
        |count: u8| -> Vec<DataKey> { (0..count).map(|n| DataKey::from_bytes([n; 32])).collect() };
    let refused = |data_keys: &[DataKey], writer: &str| {
        seal_envelope(&phrase, &refs(data_keys), writer, 1).err()
    };
    assert_eq!(refused(&[], "u"), Some(EnvelopeError::Keys));
    assert_eq!(refused(&many(65), "u"), Some(EnvelopeError::Keys));
    assert_eq!(refused(&[dk(), dk()], "u"), Some(EnvelopeError::Keys));
    assert_eq!(refused(&[dk()], ""), Some(EnvelopeError::Writer));
    assert_eq!(
        refused(&[dk()], &"x".repeat(65)),
        Some(EnvelopeError::Writer)
    );
    assert_eq!(refused(&many(64), &"\u{e9}".repeat(64)), None);
}

#[test]
fn wrong_phrase_and_damage_are_told_apart() {
    let phrase = phrase();
    let blob = seal_envelope(&phrase, &[&dk()], "u", 1).unwrap();
    let why = |blob: &[u8], phrase: &Phrase| open_envelope(blob, phrase).err();
    assert_eq!(why(&blob, &phrase), None);
    assert_eq!(
        why(&blob, &Phrase::from_bytes([0; 16])),
        Some(EnvelopeError::WrongPhrase)
    );
    let flipped = |at: usize| {
        let mut bad = blob.clone();
        bad[at] ^= 1;
        bad
    };
    for at in [0, 9, 20, blob.len() - 1] {
        assert_eq!(
            why(&flipped(at), &phrase),
            Some(EnvelopeError::Damaged),
            "byte {at}"
        );
    }
    // the key's id is what tells: changed, the envelope reads as another phrase's
    assert_eq!(why(&flipped(4), &phrase), Some(EnvelopeError::WrongPhrase));
    for short in [0, 8, 35] {
        assert_eq!(why(&blob[..short], &phrase), Some(EnvelopeError::Damaged));
    }
    let mut huge = blob.clone();
    huge.resize(1 << 24, 0);
    assert_eq!(why(&huge, &phrase), Some(EnvelopeError::Damaged));
}

#[test]
fn a_new_phrase_is_its_own() {
    let list = list().unwrap();
    let (first, second) = (Phrase::new().unwrap(), Phrase::new().unwrap());
    assert!(first.as_bytes() != second.as_bytes());
    let words = first.words(&list);
    assert_eq!(words.len(), 10);
    let back = Phrase::parse(&words.join(" "), &list).unwrap();
    assert!(back.as_bytes() == first.as_bytes());
    assert_eq!(format!("{first:?} {list:?}"), "Phrase WordList");
}

#[test]
fn copies_open_as_python_opens_them() {
    let folder = Folder::new().unwrap();
    let (src, dest) = (folder.0.join("copy.sge"), folder.0.join("copy.tar.gz"));
    let differ: Vec<String> = rows("copy", 38)
        .into_iter()
        .filter_map(|(at, c)| {
            fs::write(&src, unhex(c[1]).unwrap()).unwrap();
            let got = match open_copy(&src, &dest, &refs(&keys(c[0]).unwrap())) {
                Ok(id) => {
                    let plain = fs::read(&dest).unwrap();
                    fs::remove_file(&dest).unwrap();
                    format!("ok {} {}", hex(&id.0), hex(&plain))
                }
                Err(CopyError::NotSealed) => "!notsealed".to_owned(),
                Err(CopyError::NoKey) => "!nokey".to_owned(),
                Err(CopyError::Damaged) => "!damaged".to_owned(),
                Err(other) => format!("{other:?}"),
            };
            let left = folder.names().unwrap();
            (got != c[2] || left != ["copy.sge"])
                .then(|| format!("row {at}: Rust {got:.20}, left {left:?}"))
        })
        .collect();
    check(&differ);
}

/// A copy of `plain` as an off-site copy is written
fn copy_of(plain: &[u8], data_key: &DataKey) -> Result<Vec<u8>, Box<dyn std::error::Error>> {
    let folder = Folder::new()?;
    let (src, dest) = (folder.0.join("backup"), folder.0.join("copy.sge"));
    fs::write(&src, plain)?;
    seal_copy(&src, &dest, data_key)?;
    Ok(fs::read(dest)?)
}

/// What a stream sealed under `key` holds, if it opens with it
fn opened_under(sealed: &[u8], key: DataKey) -> Option<Vec<u8>> {
    let ring = only(key)?;
    let mut opener = Opener::new(sealed, &ring).ok()?;
    let mut got = Vec::new();
    while let Some(chunk) = opener.next_chunk().ok()? {
        got.extend_from_slice(chunk);
    }
    Some(got)
}

#[test]
fn a_sealed_copy_opens_to_what_was_sealed() {
    let folder = Folder::new().unwrap();
    let (src, sealed, dest) = (
        folder.0.join("backup"),
        folder.0.join("copy.sge"),
        folder.0.join("opened"),
    );
    for size in [0, 1, CHUNK - 1, CHUNK, CHUNK + 1, 2 * CHUNK + 12_345] {
        let plain: Vec<u8> = (0..size).map(|n| (n % 251) as u8).collect();
        fs::write(&src, &plain).unwrap();
        let id = seal_copy(&src, &sealed, &dk()).unwrap();
        assert_eq!(id, outer_key(&dk()).id(), "{size}");
        let bytes = fs::read(&sealed).unwrap();
        assert_eq!(&bytes[..4], b"SGS1");
        assert_eq!(bytes[4..8], id.0);
        assert_eq!(bytes[15..19], u32::try_from(CHUNK).unwrap().to_be_bytes());
        // a head, the text, and a tag for each chunk
        let chunks = size.div_ceil(CHUNK).max(1);
        assert_eq!(bytes.len(), 19 + size + 16 * chunks, "{size}");
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            let mode = fs::metadata(&sealed).unwrap().permissions().mode();
            assert_eq!(mode & 0o777, 0o600);
        }
        assert_eq!(open_copy(&sealed, &dest, &[&dk()]), Ok(id), "{size}");
        assert!(fs::read(&dest).unwrap() == plain, "{size}");
        assert_eq!(folder.names().unwrap(), ["backup", "copy.sge", "opened"]);
        fs::remove_file(&sealed).unwrap();
        fs::remove_file(&dest).unwrap();
    }
}

#[test]
fn sealing_writes_over_nothing_and_leaves_nothing_after_a_failure() {
    let folder = Folder::new().unwrap();
    let (src, dest) = (folder.0.join("backup"), folder.0.join("copy.sge"));
    let part = folder.0.join("copy.sge.part");
    fs::write(&src, b"made up").unwrap();

    fs::write(&dest, b"keep me").unwrap();
    assert_eq!(seal_copy(&src, &dest, &dk()), Err(CopyError::Exists));
    assert_eq!(fs::read(&dest).unwrap(), b"keep me");
    // the backup itself
    assert_eq!(seal_copy(&src, &src, &dk()), Err(CopyError::Exists));
    assert_eq!(fs::read(&src).unwrap(), b"made up");
    fs::remove_file(&dest).unwrap();

    fs::write(&part, b"not mine").unwrap();
    assert_eq!(seal_copy(&src, &dest, &dk()), Err(CopyError::Exists));
    assert_eq!(fs::read(&part).unwrap(), b"not mine");
    assert!(!dest.exists());
    fs::remove_file(&part).unwrap();

    assert_eq!(
        seal_copy(&folder.0.join("none"), &dest, &dk()),
        Err(CopyError::Io(ErrorKind::NotFound))
    );
    // a folder is no source
    #[cfg(unix)]
    assert_eq!(seal_copy(&folder.0, &dest, &dk()), Err(CopyError::NotAFile));
    assert_eq!(folder.names().unwrap(), ["backup"]);
}

#[test]
fn a_copy_of_several_chunks_opens_whole_or_not_at_all() {
    let folder = Folder::new().unwrap();
    let (src, dest) = (folder.0.join("copy.sge"), folder.0.join("copy.tar.gz"));
    let plain: Vec<u8> = (0..2 * CHUNK + 12_345).map(|n| (n % 251) as u8).collect();
    let sealed = copy_of(&plain, &dk()).unwrap();
    fs::write(&src, &sealed).unwrap();
    let other = DataKey::from_bytes([7; 32]);
    assert!(open_copy(&src, &dest, &[&other, &dk()]).is_ok());
    assert!(fs::read(&dest).unwrap() == plain);
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        assert_eq!(
            fs::metadata(&dest).unwrap().permissions().mode() & 0o777,
            0o600
        );
    }
    fs::remove_file(&dest).unwrap();

    // cut between chunks, so that whole chunks have been written before it is known
    for cut in [19 + CHUNK + 16, 19 + 2 * (CHUNK + 16), sealed.len() - 1] {
        fs::write(&src, &sealed[..cut]).unwrap();
        assert_eq!(
            open_copy(&src, &dest, &[&dk()]),
            Err(CopyError::Damaged),
            "cut at {cut}"
        );
        assert_eq!(folder.names().unwrap(), ["copy.sge"], "cut at {cut}");
    }
}

#[test]
fn nothing_there_is_written_over() {
    let folder = Folder::new().unwrap();
    let (src, dest) = (folder.0.join("copy.sge"), folder.0.join("copy.tar.gz"));
    let part = folder.0.join("copy.tar.gz.part");
    fs::write(&src, copy_of(b"made up", &dk()).unwrap()).unwrap();

    fs::write(&dest, b"keep me").unwrap();
    assert_eq!(open_copy(&src, &dest, &[&dk()]), Err(CopyError::Exists));
    assert_eq!(fs::read(&dest).unwrap(), b"keep me");
    // said before the copy is looked at
    assert_eq!(
        open_copy(&folder.0.join("none"), &dest, &[&dk()]),
        Err(CopyError::Exists)
    );
    fs::remove_file(&dest).unwrap();

    // a .part that isn't this call's is neither used nor removed
    fs::write(&part, b"not mine").unwrap();
    assert_eq!(open_copy(&src, &dest, &[&dk()]), Err(CopyError::Exists));
    assert_eq!(fs::read(&part).unwrap(), b"not mine");
    assert!(!dest.exists());
    fs::remove_file(&part).unwrap();

    // a link that leads nowhere counts as there
    #[cfg(unix)]
    {
        std::os::unix::fs::symlink(folder.0.join("nowhere"), &dest).unwrap();
        assert_eq!(open_copy(&src, &dest, &[&dk()]), Err(CopyError::Exists));
        assert!(!folder.0.join("nowhere").exists());
        fs::remove_file(&dest).unwrap();
    }

    assert_eq!(
        open_copy(&folder.0.join("none"), &dest, &[&dk()]),
        Err(CopyError::Io(ErrorKind::NotFound))
    );
    assert_eq!(folder.names().unwrap(), ["copy.sge"]);
}

/// The data key that is the number `n` in 32 bytes, big end first
fn numbered(n: u16) -> DataKey {
    let mut bytes = [0; 32];
    bytes
        .iter_mut()
        .rev()
        .zip(n.to_le_bytes())
        .for_each(|(to, from)| *to = from);
    DataKey::from_bytes(bytes)
}

#[test]
fn every_key_under_a_shared_id_is_tried() {
    let (first, second) = (numbered(15_141), numbered(33_714));
    for data_key in [&first, &second] {
        assert_eq!(hex(&outer_key(data_key).id().0), "01651484");
    }
    let folder = Folder::new().unwrap();
    let (src, dest) = (folder.0.join("copy.sge"), folder.0.join("copy.tar.gz"));
    fs::write(&src, copy_of(b"made up", &second).unwrap()).unwrap();
    for data_keys in [[&first, &second], [&second, &first]] {
        assert!(open_copy(&src, &dest, &data_keys).is_ok());
        assert_eq!(fs::read(&dest).unwrap(), b"made up");
        fs::remove_file(&dest).unwrap();
    }
    assert_eq!(open_copy(&src, &dest, &[&first]), Err(CopyError::Damaged));
    assert_eq!(folder.names().unwrap(), ["copy.sge"]);
}

/// A copy long enough to still be opening when its part is first seen; `cut` of its bytes are taken off the end
fn long_copy(folder: &Folder, cut: usize) -> Result<PathBuf, Box<dyn std::error::Error>> {
    let src = folder.0.join("copy.sge");
    let mut sealed = copy_of(&vec![1; 8 * CHUNK], &dk())?;
    sealed.truncate(sealed.len() - cut);
    fs::write(&src, sealed)?;
    Ok(src)
}

/// What `open_copy` says when `meanwhile` is done as soon as the part is there, and whether it was done while the part
/// still was: where it wasn't, the run shows nothing and is made again
fn interrupted(
    src: &Path,
    dest: &Path,
    meanwhile: impl Fn() + Sync,
) -> Option<Result<(), CopyError>> {
    let mut part = dest.as_os_str().to_owned();
    part.push(".part");
    let part = PathBuf::from(part);
    let finished = std::sync::atomic::AtomicBool::new(false);
    std::thread::scope(|scope| {
        let watch = scope.spawn(|| {
            while !finished.load(std::sync::atomic::Ordering::SeqCst) {
                if part.exists() {
                    meanwhile();
                    return part.exists();
                }
                std::thread::yield_now();
            }
            false
        });
        let data_key = dk();
        let got = open_copy(src, dest, &[&data_key]).map(drop);
        finished.store(true, std::sync::atomic::Ordering::SeqCst);
        watch.join().ok()?.then_some(got)
    })
}

#[test]
fn a_file_made_at_dest_meanwhile_is_kept() {
    let folder = Folder::new().unwrap();
    let dest = folder.0.join("copy.tar.gz");
    let src = long_copy(&folder, 0).unwrap();
    let got = (0..5).find_map(|_| {
        fs::remove_file(&dest).ok();
        interrupted(&src, &dest, || fs::write(&dest, b"keep me").unwrap())
    });
    assert_eq!(got, Some(Err(CopyError::Exists)));
    assert_eq!(fs::read(&dest).unwrap(), b"keep me");
    assert_eq!(folder.names().unwrap(), ["copy.sge", "copy.tar.gz"]);
}

#[cfg(unix)]
#[test]
fn a_part_that_cannot_be_removed_is_said() {
    use std::os::unix::fs::PermissionsExt;
    let mode = |folder: &Path, mode| fs::set_permissions(folder, fs::Permissions::from_mode(mode));
    // a whole copy, which then can't be put in place, and one cut short
    for (cut, cause) in [
        (0, Cause::Io(ErrorKind::PermissionDenied)),
        (1, Cause::Damaged),
    ] {
        let folder = Folder::new().unwrap();
        let dest = folder.0.join("copy.tar.gz");
        let src = long_copy(&folder, cut).unwrap();
        let got = (0..5).find_map(|_| {
            mode(&folder.0, 0o700).unwrap();
            fs::remove_file(folder.0.join("copy.tar.gz.part")).ok();
            fs::remove_file(&dest).ok();
            interrupted(&src, &dest, || mode(&folder.0, 0o500).unwrap())
        });
        mode(&folder.0, 0o700).unwrap();
        assert_eq!(got, Some(Err(CopyError::PartLeft(cause))), "cut {cut}");
        assert_eq!(folder.names().unwrap(), ["copy.sge", "copy.tar.gz.part"]);
    }
}

/// A write that fails part way: the test runs itself again under a limit on a file's size, with the signal for it
/// ignored, so that the write gives an error
#[cfg(unix)]
#[test]
fn a_write_that_fails_leaves_no_part() {
    const INSIDE: &str = "MADE_UP_SIZE_LIMIT";
    if let Some(folder) = std::env::var_os(INSIDE) {
        let folder = PathBuf::from(folder);
        let (src, dest) = (folder.join("copy.sge"), folder.join("copy.tar.gz"));
        let got = open_copy(&src, &dest, &[&dk()]);
        assert_eq!(got, Err(CopyError::Io(ErrorKind::FileTooLarge)));
        return;
    }
    let folder = Folder::new().unwrap();
    fs::write(
        folder.0.join("copy.sge"),
        copy_of(&vec![1; CHUNK], &dk()).unwrap(),
    )
    .unwrap();
    let ran = again::own_binary_under("ulimit -f 8; exec")
        .unwrap()
        .args(["--exact", "a_write_that_fails_leaves_no_part"])
        .env(INSIDE, &folder.0)
        .output()
        .unwrap();
    assert!(ran.status.success());
    assert!(String::from_utf8_lossy(&ran.stdout).contains("1 passed"));
    assert_eq!(folder.names().unwrap(), ["copy.sge"]);
}

/// Every file of the crate
fn files(folder: &Path) -> io::Result<Vec<PathBuf>> {
    let mut found = Vec::new();
    for entry in fs::read_dir(folder)? {
        let path = entry?.path();
        if path.is_dir() {
            found.extend(files(&path)?);
        } else {
            found.push(path);
        }
    }
    Ok(found)
}

#[test]
fn the_word_list_is_not_in_the_crate() {
    let text = list_text().unwrap();
    let all = words_of_list(&text);
    assert_eq!(all.len(), 7776);
    let place = |word: &str| all.binary_search(&word).ok();
    let found = files(Path::new(env!("CARGO_MANIFEST_DIR"))).unwrap();
    assert!(found.len() > 20);
    for path in found {
        let held = String::from_utf8_lossy(&fs::read(&path).unwrap()).into_owned();
        let tokens: Vec<&str> = held
            .split(|c: char| !(c.is_ascii_lowercase() || c == '-'))
            .filter(|token| !token.is_empty())
            .collect();
        // three words that follow each other in the list don't follow each other by chance
        let listed = tokens.windows(3).any(|three| {
            place(three[0]).is_some_and(|at| {
                place(three[1]) == Some(at + 1) && place(three[2]) == Some(at + 2)
            })
        });
        assert!(!listed, "{}", path.display());
    }
}

/// A copy is opened from, and sealed from, an ordinary file alone
#[cfg(unix)]
#[test]
fn what_is_not_an_ordinary_file_is_neither_opened_nor_sealed() {
    let folder = Folder::new().unwrap();
    let at = |name: &str| folder.0.join(name);
    fs::write(at("backup"), b"made up").unwrap();
    seal_copy(&at("backup"), &at("copy"), &dk()).unwrap();
    std::os::unix::fs::symlink(at("copy"), at("link")).unwrap();
    fs::create_dir(at("folder")).unwrap();
    let pipe = std::process::Command::new("mkfifo")
        .arg(at("pipe"))
        .status()
        .unwrap();
    assert!(pipe.success());
    for name in ["link", "folder", "pipe"] {
        let (src, dest) = (at(name), at("out"));
        let (done, waiting) = std::sync::mpsc::channel();
        std::thread::spawn(move || {
            let opened = open_copy(&src, &dest, &[&dk()]).map(drop);
            done.send((opened, seal_copy(&src, &dest, &dk()).map(drop)))
        });
        let got = waiting.recv_timeout(std::time::Duration::from_secs(20));
        let refused = Err(CopyError::NotAFile);
        assert_eq!(got, Ok((refused, refused)), "{name}");
        assert!(!at("out").exists() && !at("out.part").exists());
    }
}

fn new_file(folder: &Folder, name: &str) -> io::Result<fs::File> {
    fs::OpenOptions::new()
        .read(true)
        .write(true)
        .create_new(true)
        .open(folder.0.join(name))
}

#[test]
fn open_files_are_sealed_and_opened_as_named_ones_are() {
    let folder = Folder::new().unwrap();
    let plain: Vec<u8> = (0..CHUNK + 9).map(|n| (n % 251) as u8).collect();
    fs::write(folder.0.join("backup"), &plain).unwrap();
    let mut from = fs::File::open(folder.0.join("backup")).unwrap();
    let id = seal_into(&mut from, new_file(&folder, "copy.sge").unwrap(), &dk()).unwrap();
    assert_eq!(id, outer_key(&dk()).id());
    let copy = folder.0.join("copy.sge");
    let named = folder.0.join("named");
    assert_eq!(open_copy(&copy, &named, &[&dk()]), Ok(id));
    assert!(fs::read(&named).unwrap() == plain);

    let other = DataKey::from_bytes([7; 32]);
    let mut from = fs::File::open(&copy).unwrap();
    let mut out = new_file(&folder, "opened").unwrap();
    assert_eq!(
        open_into(&mut from, &mut out, &[&other]),
        Err(CopyError::NoKey)
    );
    assert_eq!(open_into(&mut from, &mut out, &[&other, &dk()]), Ok(id));
    assert!(fs::read(folder.0.join("opened")).unwrap() == plain);

    let sealed = fs::read(&copy).unwrap();
    fs::write(&copy, &sealed[..sealed.len() - 1]).unwrap();
    let mut cut = fs::File::open(&copy).unwrap();
    assert_eq!(
        open_into(&mut cut, &mut out, &[&dk()]),
        Err(CopyError::Damaged)
    );
}

/// Each key that leads to the copy's id is tried, and nothing of what was in the file before stays
#[test]
fn every_key_under_a_shared_id_is_tried_on_an_open_file() {
    let (first, second) = (numbered(15_141), numbered(33_714));
    let folder = Folder::new().unwrap();
    fs::write(
        folder.0.join("copy.sge"),
        copy_of(b"made up", &second).unwrap(),
    )
    .unwrap();
    let mut from = fs::File::open(folder.0.join("copy.sge")).unwrap();
    let mut out = new_file(&folder, "opened").unwrap();
    io::Write::write_all(&mut out, b"longer than what is opened").unwrap();
    for data_keys in [[&first, &second], [&second, &first]] {
        assert!(open_into(&mut from, &mut out, &data_keys).is_ok());
        assert_eq!(fs::read(folder.0.join("opened")).unwrap(), b"made up");
    }
    assert_eq!(
        open_into(&mut from, &mut out, &[&first]),
        Err(CopyError::Damaged)
    );
}
