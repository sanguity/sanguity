//! The phone backup's keys against what `server/phone_backup.py` wrote (`python3 tools/pycompat_data.py phone_keys`),
//! with made-up keys and passwords.

use argon2::{Algorithm, Argon2, Block, Params, Version};
use pycompat::json::{Int, Options, Value, read};
use vault::key::{DataKey, Keyring};
use vault::phone::{
    MOST, PhoneError, PhoneKeys, Protection, Trailer, open_keys, seal_keys, trailer,
};
use vault::seal;

const TABLE: &str = include_str!("data/phone_keys.tsv");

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

fn keys(text: &str) -> Option<Vec<DataKey>> {
    text.split(',').map(key).collect()
}

/// A column that is a JSON string, or null; None for null
fn said(column: &str) -> Option<String> {
    let options = Options {
        max_depth: 1,
        keep_decimals: false,
    };
    match read(column, &options).ok()?.value {
        Value::Str(text) => Some(text),
        _ => None,
    }
}

fn number(value: &Int) -> String {
    match value {
        Int::Small(n) => n.to_string(),
        Int::Big(digits) => digits.to_string(),
    }
}

fn refs(keys: &[DataKey]) -> Vec<&DataKey> {
    keys.iter().collect()
}

fn ids(keys: &[DataKey]) -> String {
    let ids: Vec<String> = keys.iter().map(|k| hex(&k.id().0)).collect();
    ids.join(",")
}

fn protection(password: Option<&str>) -> Protection<'_> {
    password.map_or(Protection::Readable, Protection::Password)
}

/// What a keys' part held, with keys told by their ids
fn held(got: Result<PhoneKeys, PhoneError>) -> (String, Option<String>) {
    match got {
        Ok(held) => (
            format!(
                "ok {} {} {}",
                hex(&held.file.id().0),
                ids(&held.keys),
                number(&held.updated)
            ),
            held.password.map(|p| p.as_str().to_owned()),
        ),
        Err(PhoneError::NeedsPassword) => ("!needs".to_owned(), None),
        Err(PhoneError::WrongPassword) => ("!wrong".to_owned(), None),
        Err(PhoneError::Damaged) => ("!damaged".to_owned(), None),
        Err(other) => (format!("{other:?}"), None),
    }
}

fn expected(result: &str) -> (String, Option<String>) {
    // the password's form is last, and holds no space as it is written
    let parts: Vec<&str> = result.split(' ').collect();
    let ["ok", file, data_keys, updated, form] = parts.as_slice() else {
        return (result.to_owned(), None);
    };
    let told = key(file)
        .zip(keys(data_keys))
        .map(|(file, data_keys)| format!("ok {} {} {updated}", hex(&file.id().0), ids(&data_keys)));
    (told.unwrap_or_default(), said(form))
}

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

#[test]
fn keys_parts_open_as_python_opens_them() {
    let differ: Vec<String> = rows("open", 117)
        .into_iter()
        .filter_map(|(at, c)| {
            let typed = said(c[1]);
            let got = held(open_keys(&unhex(c[0]).unwrap(), typed.as_deref()));
            (got != expected(c[2])).then(|| format!("row {at}: Rust {}", got.0))
        })
        .collect();
    check(&differ);
}

/// The body of a locked part, derived and opened here: Argon2id at the costs a backup is made with
fn unlocked(part: &[u8], password: &str) -> Option<Vec<u8>> {
    let salt = part.get(1..17)?;
    let mut out = [0; 32];
    let params = Params::new(65536, 3, 4, Some(32)).ok()?;
    let mut memory = vec![Block::default(); params.block_count()];
    Argon2::new(Algorithm::Argon2id, Version::V0x13, params)
        .hash_password_into_with_memory(password.as_bytes(), salt, &mut out, &mut memory)
        .ok()?;
    let ring = Keyring::handed_over(vec![DataKey::from_bytes(out)]).ok()?;
    seal::open(&ring, part.get(17..)?).ok()
}

#[test]
fn what_is_sealed_is_what_python_seals() {
    for (at, c) in rows("seal", 6) {
        let (file, data_keys) = (key(c[0]).unwrap(), keys(c[1]).unwrap());
        let updated: u64 = c[2].parse().unwrap();
        let password = said(c[3]);
        let python = unhex(c[4]).unwrap();
        let part = seal_keys(
            &file,
            &refs(&data_keys),
            updated,
            protection(password.as_deref()),
        )
        .unwrap();
        match &password {
            None => assert!(*part == python, "row {at}"),
            Some(password) => {
                assert_eq!(part[0], 1, "row {at}");
                let body = unlocked(&python, password).expect("Python's body");
                assert!(unlocked(&part, password) == Some(body), "row {at}");
                // a salt and a nonce of its own
                assert!(part[1..] != python[1..], "row {at}");
            }
        }
        let got = held(open_keys(&python, password.as_deref()));
        let wanted = format!("ok {} {} {updated}", hex(&file.id().0), ids(&data_keys));
        assert_eq!(got, (wanted, password), "row {at}");
    }
}

#[test]
fn phone_password_is_nfc_and_stripped() {
    let file = DataKey::from_bytes([1; 32]);
    let data_keys = [DataKey::from_bytes([2; 32])];
    let form = "Cr\u{e8}me br\u{fb}l\u{e9}e, made up";
    let typed = "\u{1c} Cre\u{300}me bru\u{302}le\u{301}e, made up \u{a0}\n";
    let part = seal_keys(&file, &refs(&data_keys), 1, Protection::Password(typed)).unwrap();
    for text in [form, typed] {
        let held = open_keys(&part, Some(text)).unwrap();
        assert_eq!(held.password.unwrap().as_str(), form);
    }
    assert_eq!(
        open_keys(&part, Some("Creme brulee, made up")).err(),
        Some(PhoneError::WrongPassword)
    );
    for none in [None, Some(""), Some(" \u{3000} ")] {
        assert_eq!(
            open_keys(&part, none).err(),
            Some(PhoneError::NeedsPassword)
        );
    }
    // what could never be opened is never sealed: 12 to 256 characters in the form kept
    let refused = |password: &str| {
        let protection = Protection::Password(password);
        seal_keys(&file, &refs(&data_keys), 1, protection).err()
    };
    assert_eq!(refused(""), Some(PhoneError::Password));
    assert_eq!(
        refused(&format!("  {}  ", "x".repeat(11))),
        Some(PhoneError::Password)
    );
    assert_eq!(refused(&"x".repeat(257)), Some(PhoneError::Password));
    // 12 characters as typed, 11 once composed
    assert_eq!(refused("xxxxxxxxxxe\u{301}"), Some(PhoneError::Password));
}

#[test]
fn phone_part_shapes() {
    // the longest keys' part there may be, and one byte more
    let file = DataKey::from_bytes([1; 32]);
    let data_keys = [DataKey::from_bytes([2; 32])];
    let part = seal_keys(&file, &refs(&data_keys), 1, Protection::Readable).unwrap();
    for (at, c) in rows("padded", 3) {
        let length: usize = c[0].parse().unwrap();
        let mut long = part.clone();
        long.resize(length, b' ');
        let got = held(open_keys(&long, None)).0;
        assert_eq!(got.split(' ').next(), Some(c[1]), "row {at}");
    }
    assert_eq!(MOST, 8192);

    let differ: Vec<String> = rows("tail", 281)
        .into_iter()
        .filter_map(|(at, c)| {
            let got = match trailer(&unhex(c[0]).unwrap()) {
                Ok(Trailer::Version2 { keys_len }) => format!("v2 {keys_len}"),
                Ok(Trailer::TestFile) => "test".to_owned(),
                Ok(Trailer::Newer) => "newer".to_owned(),
                Ok(Trailer::NotOurs) => "notours".to_owned(),
                Err(PhoneError::Damaged) => "!damaged".to_owned(),
                Err(other) => format!("{other:?}"),
            };
            (got != c[1]).then(|| format!("row {at}: Python {}, Rust {got}", c[1]))
        })
        .collect();
    check(&differ);

    let many =
        |count: u8| -> Vec<DataKey> { (0..count).map(|n| DataKey::from_bytes([n; 32])).collect() };
    let refused =
        |data_keys: &[DataKey]| seal_keys(&file, &refs(data_keys), 1, Protection::Readable).err();
    assert_eq!(refused(&[]), Some(PhoneError::Keys));
    assert_eq!(refused(&many(65)), Some(PhoneError::Keys));
    let twice = [DataKey::from_bytes([3; 32]), DataKey::from_bytes([3; 32])];
    assert_eq!(refused(&twice), Some(PhoneError::Keys));
    let longest = seal_keys(&file, &refs(&many(64)), u64::MAX, Protection::Readable).unwrap();
    assert!(longest.len() < MOST);
    assert_eq!(open_keys(&longest, None).unwrap().keys.len(), 64);
}

/// A length above the most a keys' part has is refused from the last bytes alone
#[test]
fn a_trailer_says_no_longer_a_keys_part_than_there_may_be() {
    let tail = |length: u32| [&length.to_be_bytes()[..], b"SGPHONE2"].concat();
    let most = u32::try_from(MOST).unwrap();
    assert_eq!(
        trailer(&tail(most)),
        Ok(Trailer::Version2 { keys_len: most })
    );
    for length in [most + 1, u32::MAX] {
        assert_eq!(trailer(&tail(length)), Err(PhoneError::Damaged));
    }
}

#[test]
fn nothing_secret_is_shown() {
    assert_eq!(
        format!("{:?}", Protection::Password("made-up password")),
        "Protection"
    );
    let file = DataKey::from_bytes([1; 32]);
    let data_key = DataKey::from_bytes([2; 32]);
    let part = seal_keys(&file, &[&data_key], 1, Protection::Readable).unwrap();
    let held = open_keys(&part, None).unwrap();
    assert_eq!(format!("{held:?}"), "PhoneKeys");
}
