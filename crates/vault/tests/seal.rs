//! Sealed values and keyrings against what `server/crypto.py` wrote
//! (`python3 tools/pycompat_data.py sealed_small`), with made-up keys.

use std::borrow::Cow;
use std::collections::HashSet;
use std::str::Chars;

use sha2::{Digest, Sha256};
use vault::base::{decode_lenient, encode};
use vault::error::VaultError;
use vault::key::{DataKey, KeyId, Keyring};
use vault::seal::{
    field_needs_resealing, needs_resealing, open, open_field, open_field_or_plain, open_or_plain,
    seal, seal_field, sealable,
};

const TABLE: &str = include_str!("data/sealed_small.tsv");

fn four_hex(chars: &mut Chars) -> Option<u32> {
    (0..4).try_fold(0, |n, _| Some(n * 16 + chars.next()?.to_digit(16)?))
}

/// The text a JSON string holds, as `json.dumps` writes one
fn json_text(json: &str) -> Option<String> {
    let mut chars = json.strip_prefix('"')?.strip_suffix('"')?.chars();
    let mut out = String::new();
    while let Some(c) = chars.next() {
        if c != '\\' {
            out.push(c);
            continue;
        }
        out.push(match chars.next()? {
            'b' => '\u{8}',
            'f' => '\u{c}',
            'n' => '\n',
            'r' => '\r',
            't' => '\t',
            'u' => {
                let mut code = four_hex(&mut chars)?;
                if (0xd800..0xdc00).contains(&code) {
                    (chars.next()? == '\\' && chars.next()? == 'u').then_some(())?;
                    let low = four_hex(&mut chars)?.checked_sub(0xdc00)?;
                    code = 0x10000 + ((code - 0xd800) << 10) + low;
                }
                char::from_u32(code)?
            }
            other @ ('"' | '\\' | '/') => other,
            _ => return None,
        });
    }
    Some(out)
}

/// A JSON string whose characters are bytes
fn json_bytes(json: &str) -> Option<Vec<u8>> {
    json_text(json)?
        .chars()
        .map(|c| u8::try_from(c).ok())
        .collect()
}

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

/// The key of that id, as the table names it
fn named(name: &str) -> Option<DataKey> {
    match name {
        "current" => Some(current()),
        "older" => Some(older()),
        _ => None,
    }
}

#[test]
fn a_key_id_is_the_start_of_its_sha_256() {
    for (line, columns) in rows("key", 2) {
        let [name, key] = columns[..] else {
            panic!("line {line}: not two columns")
        };
        let key = unhex(key).unwrap();
        assert_eq!(named(name).unwrap().id().0[..], Sha256::digest(&key)[..4]);
    }
}

#[test]
fn keyring_parse_matches_python() {
    let mut differ = Vec::new();
    for (line, columns) in rows("keyfile", 407) {
        let [file, python] = columns[..] else {
            panic!("line {line}: not two columns")
        };
        let file_bytes = json_bytes(file).unwrap();
        let parsed = Keyring::parse(&file_bytes);
        if python == "!" {
            if let Err(error) = &parsed {
                assert_eq!(*error, VaultError::KeyFileInvalid, "line {line}");
            } else {
                differ.push(format!(
                    "line {line} {file}: Rust opens what Python refuses"
                ));
            }
            continue;
        }
        let Ok(parsed) = parsed else {
            differ.push(format!(
                "line {line} {file}: Rust refuses what Python opens"
            ));
            continue;
        };
        let keys: Vec<[u8; 32]> = python
            .split(',')
            .map(|key| unhex(key).unwrap().try_into().unwrap())
            .collect();
        let same = parsed.current().id() == DataKey::from_bytes(keys[0]).id()
            && keys.iter().all(|key| {
                let id = DataKey::from_bytes(*key).id();
                parsed.get(id).any(|found| found.id() == id)
            });
        // what one of its keys sealed opens, and nothing another did
        let opens = keys.iter().all(|key| {
            let sealed = seal(&DataKey::from_bytes(*key), b"made up").unwrap();
            open(&parsed, &sealed).as_deref() == Ok(b"made up".as_slice())
        });
        let others = [current_bytes(), older_bytes()]
            .iter()
            .filter(|key| !keys.contains(key))
            .all(|key| parsed.get(DataKey::from_bytes(*key).id()).next().is_none());
        if !(same && opens && others) {
            differ.push(format!("line {line} {file}: not the keys Python reads"));
        }
    }
    check(&differ);
}

#[test]
fn opens_what_python_sealed() {
    let ring = ring().unwrap();
    for (line, columns) in rows("sge", 8) {
        let [key, plain, sealed] = columns[..] else {
            panic!("line {line}: not three columns")
        };
        let (plain, sealed) = (unhex(plain).unwrap(), unhex(sealed).unwrap());
        assert_eq!(open(&ring, &sealed), Ok(plain.clone()), "line {line}");
        assert_eq!(
            open_or_plain(&ring, &sealed),
            Ok(Cow::Owned(plain)),
            "line {line}"
        );
        assert_eq!(
            needs_resealing(&ring, &sealed),
            key == "older",
            "line {line}"
        );
    }
    for (line, columns) in rows("field", 8) {
        let [key, plain, field] = columns[..] else {
            panic!("line {line}: not three columns")
        };
        let (plain, field) = (json_text(plain).unwrap(), json_text(field).unwrap());
        assert_eq!(open_field(&ring, &field), Ok(plain), "line {line}");
        assert_eq!(
            field_needs_resealing(&ring, &field),
            key == "older",
            "line {line}"
        );
    }
}

/// `dec()`'s answer for good, damaged and foreign texts
#[test]
fn field_texts_open_as_in_python() {
    let ring = ring().unwrap();
    let mut differ = Vec::new();
    for (line, columns) in rows("dec", 134) {
        let [text, python] = columns[..] else {
            panic!("line {line}: not two columns")
        };
        let text_of = json_text(text).unwrap();
        let got = open_field_or_plain(&ring, &text_of);
        // a sealed field alone is taken by the strict one
        let strict = open_field(&ring, &text_of);
        if text_of.starts_with("enc:1:") {
            assert_eq!(strict, got, "line {line}");
        } else {
            assert_eq!(strict, Err(VaultError::NotSealed), "line {line}");
        }
        let same = match python {
            "!" => matches!(got, Err(VaultError::Damaged | VaultError::UnknownKey)),
            _ => got == Ok(json_text(python).unwrap()),
        };
        if !same {
            differ.push(format!("line {line} {text}: Python {python}, Rust {got:?}"));
        }
    }
    check(&differ);
}

/// Where Python raises, a field needs work: opening it then says what is wrong
#[test]
fn stale_fields_are_told_as_in_python() {
    let ring = ring().unwrap();
    let mut differ = Vec::new();
    for (line, columns) in rows("stale", 134) {
        let [text, python] = columns[..] else {
            panic!("line {line}: not two columns")
        };
        let got = field_needs_resealing(&ring, &json_text(text).unwrap());
        if got != (python != "0") {
            differ.push(format!("line {line} {text}: Python {python}, Rust {got}"));
        }
    }
    check(&differ);
}

/// The two values of `tests/test_api.py`'s `test_encryption_format_is_unchanged`, written by an earlier Python
#[test]
fn the_vectors_of_the_python_tests_open() {
    let ring = Keyring::parse(b"AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8=\n").unwrap();
    let field = "enc:1:Yw3NKRgA52TPXHy3iamfyRSp+vy/X3R9Ut//yB6JzcOV06RNHHVtMNf66qp5S5/bVDMUcQ==";
    assert_eq!(
        open_field(&ring, field),
        Ok("Hemoglobin 14.8 g/dL".to_owned())
    );
    let blob =
        decode_lenient(b"U0dFMWMNzSkvYFQIP0/xBVZKiNAaqqwJyeQ+fD4t2h4bdAJHuWCDsh5guvTzj+5JBA==")
            .unwrap();
    assert_eq!(open(&ring, &blob), Ok(br#"{"events":[]}"#.to_vec()));
    let mut changed = blob.clone();
    *changed.last_mut().unwrap() ^= 1;
    assert_eq!(open(&ring, &changed), Err(VaultError::Damaged));
    assert_eq!(open(&ring, &blob[..20]), Err(VaultError::Damaged));
}

/// 24 bytes, which `SGE1` makes 60
fn sixty() -> Result<Vec<u8>, VaultError> {
    seal(&current(), b"made-up record, 24 bytes")
}

#[test]
fn every_changed_byte_is_refused() {
    let ring = ring().unwrap();
    let sealed = sixty().unwrap();
    assert_eq!(sealed.len(), 60);
    assert!(open(&ring, &sealed).is_ok());
    for at in 0..sealed.len() {
        for flip in 1..=u8::MAX {
            let mut changed = sealed.clone();
            changed[at] ^= flip;
            let refused = match at {
                0..4 => VaultError::NotSealed,
                4..8 => VaultError::UnknownKey,
                _ => VaultError::Damaged,
            };
            assert_eq!(open(&ring, &changed), Err(refused), "byte {at} ^ {flip}");
            let unsealed = open_or_plain(&ring, &changed);
            if at < 4 {
                // no magic any more: a value from before encryption, as Python reads it
                assert_eq!(unsealed, Ok(Cow::Borrowed(changed.as_slice())));
            } else {
                assert_eq!(unsealed, Err(refused), "byte {at} ^ {flip}");
            }
        }
    }
    // the other key's id in place of the writer's: that key doesn't open it
    let mut changed = sealed.clone();
    changed[4..8].copy_from_slice(&older().id().0);
    assert_eq!(open(&ring, &changed), Err(VaultError::Damaged));
}

#[test]
fn every_cut_is_refused() {
    let ring = ring().unwrap();
    let sealed = sixty().unwrap();
    for length in 0..sealed.len() {
        let cut = &sealed[..length];
        if length < 4 {
            assert_eq!(open(&ring, cut), Err(VaultError::NotSealed), "{length}");
            assert_eq!(
                open_or_plain(&ring, cut),
                Ok(Cow::Borrowed(cut)),
                "{length}"
            );
            assert!(needs_resealing(&ring, cut), "{length}");
        } else {
            assert_eq!(open(&ring, cut), Err(VaultError::Damaged), "{length}");
            assert_eq!(
                open_or_plain(&ring, cut),
                Err(VaultError::Damaged),
                "{length}"
            );
        }
        // cut at the front
        let tail = &sealed[sealed.len() - length..];
        assert!(open(&ring, tail).is_err(), "the last {length}");
    }
    for extra in [b"\0".as_slice(), b"=", &sealed] {
        let longer = [sealed.as_slice(), extra].concat();
        assert_eq!(open(&ring, &longer), Err(VaultError::Damaged));
    }
}

/// The same in a field: its bytes without the magic, changed or cut, then written as base64 again
#[test]
fn every_changed_or_cut_field_is_refused() {
    let ring = ring().unwrap();
    let field = seal_field(&current(), "made-up record, 24 bytes").unwrap();
    assert!(field.starts_with("enc:1:"), "{field:?}");
    let body = decode_lenient(field.strip_prefix("enc:1:").unwrap().as_bytes()).unwrap();
    assert_eq!(body.len(), 56);
    let refused = |body: &[u8]| {
        let text = format!("enc:1:{}", encode(body));
        matches!(
            open_field(&ring, &text),
            Err(VaultError::Damaged | VaultError::UnknownKey)
        )
    };
    for at in 0..body.len() {
        for flip in 1..=u8::MAX {
            let mut changed = body.clone();
            changed[at] ^= flip;
            assert!(refused(&changed), "byte {at} ^ {flip}");
        }
    }
    for length in 0..body.len() {
        assert!(refused(&body[..length]), "cut to {length}");
    }
}

#[test]
fn other_text_is_returned_as_it_is() {
    let ring = ring().unwrap();
    let field = seal_field(&current(), "made up").unwrap();
    assert!(field.starts_with("enc:1:"), "{field:?}");
    let body = field.strip_prefix("enc:1:").unwrap();
    for text in [
        "enc:2:x".to_owned(),
        "ENC:1:x".to_owned(),
        "enc:1".to_owned(),
        String::new(),
        "Hemoglobin".to_owned(),
        format!(" {field}"),
        format!("enc:2:{body}"),
    ] {
        assert_eq!(open_field_or_plain(&ring, &text), Ok(text.clone()));
        assert_eq!(open_field(&ring, &text), Err(VaultError::NotSealed));
        assert!(field_needs_resealing(&ring, &text));
    }
    let plain = b"%PDF-1.4 made up";
    assert_eq!(
        open_or_plain(&ring, plain),
        Ok(Cow::Borrowed(plain.as_slice()))
    );
    assert_eq!(open(&ring, plain), Err(VaultError::NotSealed));
    assert!(needs_resealing(&ring, plain));
}

#[test]
fn what_is_sealed_opens_with_its_key_only() {
    let both = ring().unwrap();
    let older_only = Keyring::handed_over(vec![older()]).unwrap();
    for text in ["", "a", "Hemoglobin 14.8 g/dL", "é \u{1f600} \0\n"] {
        let sealed = seal(&current(), text.as_bytes()).unwrap();
        assert_eq!(sealed.len(), text.len() + 36);
        assert!(sealed.starts_with(b"SGE1"));
        assert_eq!(sealed[4..8], current().id().0);
        assert_eq!(open(&both, &sealed), Ok(text.as_bytes().to_vec()));
        assert_eq!(open(&older_only, &sealed), Err(VaultError::UnknownKey));
        let field = seal_field(&current(), text).unwrap();
        assert!(field.starts_with("enc:1:"));
        assert_eq!(open_field(&both, &field), Ok(text.to_owned()));
        assert_eq!(open_field(&older_only, &field), Err(VaultError::UnknownKey));
    }
}

/// Python's limit, held by the length alone: nothing of 2 GB is made
#[test]
fn more_than_python_seals_is_refused() {
    let most = usize::try_from(i32::MAX).unwrap();
    assert_eq!(sealable(0), Ok(()));
    assert_eq!(sealable(most), Ok(()));
    assert_eq!(sealable(most + 1), Err(VaultError::TooLarge));
    assert_eq!(sealable(usize::MAX), Err(VaultError::TooLarge));
}

#[test]
fn a_new_nonce_each_time() {
    let key = current();
    let nonces: HashSet<Vec<u8>> = (0..10_000)
        .map(|_| {
            let sealed = seal(&key, b"made up").unwrap();
            assert_eq!(sealed.len(), 43);
            sealed[8..20].to_vec()
        })
        .collect();
    assert_eq!(nonces.len(), 10_000);
}

#[test]
fn a_new_key_each_time() {
    let ids: HashSet<[u8; 4]> = (0..100).map(|_| DataKey::new().unwrap().id().0).collect();
    assert_eq!(ids.len(), 100);
}

#[test]
fn keys_handed_over_are_1_to_64_different_ones() {
    let keys = |count: u8| (0..count).map(|n| DataKey::from_bytes([n; 32])).collect();
    for count in [1, 2, 64] {
        let ring = Keyring::handed_over(keys(count)).unwrap();
        assert_eq!(ring.current().id(), DataKey::from_bytes([0; 32]).id());
    }
    for bad in [keys(0), keys(65), vec![current(), older(), current()]] {
        assert_eq!(
            Keyring::handed_over(bad).err(),
            Some(VaultError::KeyFileInvalid)
        );
    }
    assert!(ring().unwrap().get(KeyId([0; 4])).next().is_none());
}

#[test]
fn debug_and_errors_show_no_secret() {
    let marked = *b"MARKED-made-up-key-MARKED-key-!!";
    let written = encode(&marked);
    let key = DataKey::from_bytes(marked);
    assert_eq!(format!("{key:?}"), "DataKey");
    let ring = Keyring::parse(format!("{written}\n").as_bytes()).unwrap();
    assert_eq!(format!("{ring:?}"), "Keyring");
    let handed = Keyring::handed_over(vec![DataKey::from_bytes(marked)]).unwrap();
    let id = key.id();

    let sealed = seal(&key, b"MARKED record").unwrap();
    let mut damaged = sealed.clone();
    *damaged.last_mut().unwrap() ^= 1;
    let errors = [
        VaultError::NoKeyFile,
        VaultError::KeyFileUnreadable,
        VaultError::KeyFileInvalid,
        VaultError::UnknownKey,
        VaultError::Damaged,
        VaultError::NotSealed,
        VaultError::NotAFile,
        VaultError::TooLarge,
        VaultError::Io(std::io::ErrorKind::NotFound),
        VaultError::NoRandom,
        Keyring::parse(format!("{written}\nMARKED\n").as_bytes()).unwrap_err(),
        Keyring::parse(format!("{written} \u{e9}").as_bytes()).unwrap_err(),
        Keyring::handed_over(vec![
            DataKey::from_bytes(marked),
            DataKey::from_bytes(marked),
        ])
        .unwrap_err(),
        open(&handed, &damaged).unwrap_err(),
        open(&Keyring::handed_over(vec![current()]).unwrap(), &sealed).unwrap_err(),
    ];
    let mut shown = vec![format!("{key:?} {ring:#?} {handed:?} {id:?}")];
    for error in errors {
        let said = error.to_string();
        assert!(!said.is_empty(), "{error:?} says nothing");
        let dynamic: &dyn std::error::Error = &error;
        shown.push(format!("{said} {error:?} {error:#?} {dynamic}"));
    }
    let shown = shown.join("\n");
    let secrets = [
        "MARKED".to_owned(),
        written,
        hex(&marked),
        "77, 65, 82".to_owned(),
    ];
    for secret in secrets {
        assert!(!shown.contains(&secret), "{secret} in {shown}");
    }
}

/// The data key that is the number `n` in 32 bytes, big end first
fn numbered(n: u32) -> DataKey {
    let mut bytes = [0; 32];
    bytes
        .iter_mut()
        .rev()
        .zip(n.to_le_bytes())
        .for_each(|(to, from)| *to = from);
    DataKey::from_bytes(bytes)
}

/// Two different keys with one id
fn twins() -> (DataKey, DataKey) {
    (numbered(50_323), numbered(54_260))
}

#[test]
fn keys_that_share_an_id_are_kept_parsed_and_handed_over() {
    let (first, second) = twins();
    let id = first.id();
    assert_eq!(second.id(), id);
    let text = [50_323_u32, 54_260]
        .map(|n| {
            let mut bytes = [0; 32];
            bytes[28..].copy_from_slice(&n.to_be_bytes());
            format!("{}\n", encode(&bytes))
        })
        .concat();
    let parsed = Keyring::parse(text.as_bytes()).unwrap();
    let handed = Keyring::handed_over(vec![numbered(50_323), numbered(54_260)]).unwrap();
    for (name, ring) in [("parsed", parsed), ("handed over", handed)] {
        let under: Vec<KeyId> = ring.get(id).map(DataKey::id).collect();
        assert_eq!(under, [id, id], "{name}");
        // what either sealed opens
        for key in [&first, &second] {
            let sealed = seal(key, b"made up").unwrap();
            assert_eq!(open(&ring, &sealed), Ok(b"made up".to_vec()), "{name}");
            assert_eq!(
                open_or_plain(&ring, &sealed),
                Ok(Cow::Owned(b"made up".to_vec())),
                "{name}"
            );
            let field = seal_field(key, "made up").unwrap();
            assert_eq!(
                open_field(&ring, &field),
                Ok("made up".to_owned()),
                "{name}"
            );
        }
        let mut damaged = seal(&second, b"made up").unwrap();
        *damaged.last_mut().unwrap() ^= 1;
        assert_eq!(open(&ring, &damaged), Err(VaultError::Damaged), "{name}");
    }
}
