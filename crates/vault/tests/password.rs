//! Passwords, tokens and recovery codes against what `server/security.py` and `server/twofactor.py` make of them
//! (`python3 tools/pycompat_data.py passwords`), with a made-up pepper.

use std::str::Chars;
use std::time::{Duration, Instant};

use vault::password::{
    Checked, PasswordError, Passwords, Pepper, WAIT, needs_rehash, new_recovery_codes, new_token,
    recovery_hash, recovery_matches, same, token_hash,
};

const TABLE: &str = include_str!("data/passwords.tsv");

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

fn text(json: &str) -> String {
    let text = json_text(json);
    assert!(text.is_some(), "not a JSON string: {json}");
    text.unwrap_or_default()
}

fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|byte| format!("{byte:02x}")).collect()
}

fn unhex(text: &str) -> Vec<u8> {
    let bytes: Vec<u8> = (0..text.len() / 2)
        .filter_map(|at| u8::from_str_radix(text.get(at * 2..at * 2 + 2)?, 16).ok())
        .collect();
    assert_eq!(bytes.len() * 2, text.len(), "not hex: {text}");
    bytes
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

/// A line's column, counted from the one after its first
fn col(columns: &[&'static str], at: usize) -> &'static str {
    let column = columns.get(at).copied();
    assert!(column.is_some(), "no column {at}: {columns:?}");
    column.unwrap_or_default()
}

fn check(differ: &[String]) {
    let first: Vec<&String> = differ.iter().take(5).collect();
    assert!(
        differ.is_empty(),
        "{} differ, the first: {first:#?}",
        differ.len()
    );
}

/// The made-up pepper the table was written with
fn pepper() -> Pepper {
    let mut bytes = [0; 32];
    bytes.iter_mut().zip(0..).for_each(|(byte, n)| *byte = n);
    for (_, columns) in rows("pepper", 1) {
        assert_eq!(col(&columns, 0), hex(&bytes));
    }
    Pepper::from_bytes(bytes)
}

/// The checks of a server with that pepper, two at once
fn passwords() -> Passwords {
    Passwords::new(pepper(), 2)
}

fn takes(passwords: &Passwords, stored: &str, typed: &str) -> bool {
    let said = passwords.check(Some(stored), typed);
    assert!(said.is_ok(), "{said:?}");
    said == Ok(Checked::Yes)
}

/// (line, stored, typed, Python takes it, Python would hash it again)
fn checks(kind: &str, count: usize) -> Vec<(usize, String, String, bool, bool)> {
    rows(kind, count)
        .into_iter()
        .map(|(line, c)| {
            (
                line,
                text(col(&c, 0)),
                text(col(&c, 1)),
                col(&c, 2) == "1",
                col(&c, 3) == "1",
            )
        })
        .collect()
}

#[test]
fn pepper_mac_matches_python() {
    let pepper = pepper();
    for (line, columns) in rows("mac", 3) {
        assert_eq!(
            hex(&pepper.mac(&unhex(col(&columns, 0)))),
            col(&columns, 1),
            "row {line}"
        );
    }
}

#[test]
fn verifies_what_python_hashed() {
    let passwords = passwords();
    let mut differ = Vec::new();
    let taken: Vec<_> = checks("check", 104)
        .into_iter()
        .filter(|row| row.3)
        .collect();
    assert_eq!(taken.len(), 11);
    for (line, stored, typed, _, stale) in taken {
        if !takes(&passwords, &stored, &typed) {
            differ.push(format!("row {line}: Python takes it, Rust doesn't"));
        }
        if needs_rehash(&stored) != stale {
            differ.push(format!("row {line}: needs_rehash isn't {stale}"));
        }
    }
    check(&differ);
}

#[test]
fn refused_texts_do_not_match_and_do_not_panic() {
    let passwords = passwords();
    let mut differ = Vec::new();
    let refused: Vec<_> = checks("check", 104)
        .into_iter()
        .filter(|row| !row.3)
        .collect();
    assert_eq!(refused.len(), 93);
    for (line, stored, typed, _, stale) in refused {
        if takes(&passwords, &stored, &typed) {
            differ.push(format!("row {line}: Python refuses it, Rust takes it"));
        }
        // nothing that isn't readable is hashed again where Python wouldn't
        if needs_rehash(&stored) && !stale {
            differ.push(format!("row {line}: needs_rehash, where Python's doesn't"));
        }
    }
    // a password from JSON may be any text, the stored one too
    for stored in [
        "",
        "$",
        "$$$$$",
        "pepper1:$$$$$",
        "\u{0}",
        "\u{1F511}",
        "pepper1:\u{e9}",
    ] {
        assert!(!takes(&passwords, stored, "made-up password"));
    }
    assert!(!takes(&passwords, &"$".repeat(100_000), "made-up password"));
    check(&differ);
}

/// Python takes these; the Rust doesn't, as nothing Sanguity wrote is one of them: other kinds of Argon2 and versions,
/// hash and salt lengths and costs outside the limits, and text after a NUL, where Python's C reader stops
#[test]
fn what_is_beyond_the_limits_does_not_match() {
    let passwords = passwords();
    for (line, stored, typed, python, _) in checks("beyond", 12) {
        assert!(python, "row {line}");
        assert!(!takes(&passwords, &stored, &typed), "row {line}");
    }
}

/// Python takes these too: a memory, a time or a parallelism above today's, which no version of Sanguity hashed with
#[test]
fn costs_above_todays_do_not_match() {
    let passwords = passwords();
    for (line, stored, typed, python, stale) in checks("above", 7) {
        assert!(python, "row {line}");
        assert!(!takes(&passwords, &stored, &typed), "row {line}");
        assert_eq!(needs_rehash(&stored), stale, "row {line}");
    }
}

#[test]
fn huge_parameters_do_no_work() {
    let passwords = passwords();
    let good = checks("check", 104)
        .into_iter()
        .find(|row| row.3 && row.1.starts_with("pepper1:") && row.1.contains("$m=64,t=1,p=1$"))
        .map(|row| (row.1, row.2))
        .unwrap();
    assert!(takes(&passwords, &good.0, &good.1));
    let nobody = timed(&|| assert_eq!(passwords.check(None, &good.1), Ok(Checked::No)));
    let started = Instant::now();
    for costs in [
        "m=4194304,t=1,p=1",
        "m=4294967295,t=1,p=1",
        "m=64,t=4294967295,p=1",
        "m=262144,t=4294967295,p=16",
        "m=4294967295,t=1,p=16777215",
        "m=99999999999999999999,t=1,p=1",
    ] {
        let stored = good.0.replace("m=64,t=1,p=1", costs);
        assert!(!takes(&passwords, &stored, &good.1), "{costs}");
    }
    // the six do no more than the work of six for no account: any of these costs would take many times as long
    let took = started.elapsed();
    assert!(took < nobody * 18, "{took:?}, for no account {nobody:?}");
}

#[test]
fn composed_and_separate_accents_are_different_passwords() {
    let passwords = passwords();
    let row = checks("check", 104)
        .into_iter()
        .find(|row| row.3 && row.2.contains('\u{e9}'))
        .unwrap();
    assert!(takes(&passwords, &row.1, &row.2));
    let apart = row.2.replace('\u{e9}', "e\u{301}");
    assert_ne!(apart, row.2);
    assert!(!takes(&passwords, &row.1, &apart));
}

#[test]
fn a_new_hash_is_as_python_writes_one_and_verifies() {
    let passwords = passwords();
    let stored = passwords.hash("made-up \u{1F511} password").unwrap();
    let head = "pepper1:$argon2id$v=19$m=65536,t=3,p=4$";
    assert!(
        stored.starts_with(head),
        "not a hash of current costs: {stored:?}"
    );
    let rest = stored.strip_prefix(head).unwrap_or_default();
    let lengths: Vec<usize> = rest.split('$').map(str::len).collect();
    assert_eq!(lengths, [22, 43], "salt and hash");
    assert!(takes(&passwords, &stored, "made-up \u{1F511} password"));
    assert!(!takes(&passwords, &stored, "made-up password"));
    let other = Passwords::new(Pepper::from_bytes([7; 32]), 1);
    assert!(!takes(&other, &stored, "made-up \u{1F511} password"));
    assert!(!needs_rehash(&stored));
    let again = passwords.hash("made-up \u{1F511} password").unwrap();
    assert_ne!(stored, again, "a new salt each time");
}

#[test]
fn token_hash_matches_python() {
    for (line, columns) in rows("token", 6) {
        assert_eq!(
            token_hash(&text(col(&columns, 0))),
            col(&columns, 1),
            "row {line}"
        );
    }
}

#[test]
fn a_token_is_32_bytes_in_url_base64() {
    let (token, other) = (new_token().unwrap(), new_token().unwrap());
    assert_eq!(token.as_str().len(), 43);
    assert!(
        token
            .as_str()
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_')
    );
    assert_ne!(token.as_str(), other.as_str());
    assert_eq!(format!("{token:?}"), "Secret");
    assert_eq!(format!("{:?}", pepper()), "Pepper");
    assert_eq!(format!("{:?}", passwords()), "Passwords");
}

#[test]
fn same_tells_bytes_apart() {
    assert!(same(b"", b""));
    assert!(same(b"abc", b"abc"));
    for other in [&b""[..], b"ab", b"abd", b"abcd", b"Abc"] {
        assert!(!same(b"abc", other), "{other:?}");
    }
}

#[test]
fn recovery_forms_match_python() {
    let pepper = pepper();
    let mut differ = Vec::new();
    for (line, columns) in rows("made", 6) {
        if !recovery_matches(&pepper, &text(col(&columns, 2)), &text(col(&columns, 1))) {
            differ.push(format!("row {line}: a code doesn't match its own hash"));
        }
    }
    for (line, columns) in rows("recovery", 182) {
        let rust = recovery_matches(&pepper, &text(col(&columns, 0)), &text(col(&columns, 1)));
        if rust != (col(&columns, 2) == "1") {
            differ.push(format!(
                "row {line}: Python {}, Rust {rust}",
                col(&columns, 2)
            ));
        }
    }
    check(&differ);
}

#[test]
fn a_new_recovery_hash_is_salted() {
    let pepper = pepper();
    let stored = recovery_hash(&pepper, "ABCD-efgh ").unwrap();
    let parts: Vec<&str> = stored.split(':').collect();
    let lengths: Vec<usize> = parts.iter().map(|part| part.len()).collect();
    assert_eq!(lengths, [2, 32, 64], "h1, salt and mac: {stored:?}");
    let (salt, mac) = (parts[1], parts[2]);
    assert_eq!(parts[0], "h1");
    let mut salted = unhex(salt);
    salted.extend_from_slice(b"abcdefgh");
    assert_eq!(mac, hex(&pepper.mac(&salted)));
    assert_ne!(stored, recovery_hash(&pepper, "ABCD-efgh ").unwrap());
    // no code Sanguity makes holds such a letter, and Rust's lower case isn't Python's for every one
    assert!(recovery_hash(&pepper, "abcd-efg\u{c9}").is_err());
}

#[test]
fn new_recovery_codes_are_ten_of_eight_characters() {
    let codes = new_recovery_codes().unwrap();
    assert_eq!(codes.len(), 10);
    let mut seen = std::collections::HashSet::new();
    for code in &codes {
        let (left, right) = code.as_str().split_once('-').unwrap();
        assert_eq!((left.len(), right.len()), (4, 4));
        assert!(
            left.chars()
                .chain(right.chars())
                .all(|c| "abcdefghjkmnpqrstuvwxyz23456789".contains(c))
        );
        assert!(seen.insert(code.as_str()));
    }
}

/// Without the bytes from 248 up being dropped, the alphabet's first 8 letters would come up 9 times in 256 each, not 8:
/// 0.281 of all letters for 0.258. Over 160,000 letters the two are 21 standard deviations apart, and each bound below
/// is 10 from the even share.
#[test]
fn each_letter_of_a_recovery_code_is_as_likely_as_any_other() {
    let mut seen = std::collections::HashMap::new();
    for _ in 0..2000 {
        for code in new_recovery_codes().unwrap() {
            for letter in code.as_str().chars().filter(|&c| c != '-') {
                *seen.entry(letter).or_insert(0_u32) += 1;
            }
        }
    }
    let all: u32 = seen.values().sum();
    assert_eq!((all, seen.len()), (160_000, 31));
    let first: u32 = "abcdefgh"
        .chars()
        .filter_map(|letter| seen.get(&letter))
        .sum();
    let share = f64::from(first) / f64::from(all);
    assert!((0.247..0.270).contains(&share), "{share}");
}

fn timed(work: &dyn Fn()) -> Duration {
    let started = Instant::now();
    work();
    started.elapsed()
}

#[test]
fn no_account_is_a_no() {
    let passwords = passwords();
    for typed in ["made-up password", ""] {
        assert_eq!(passwords.check(None, typed), Ok(Checked::No));
    }
}

/// No account, a stored value that isn't a hash and one of costs above today's are each answered no sooner than a wrong
/// password for a hash of today's costs
#[test]
fn every_no_costs_as_much_as_a_wrong_password() {
    let passwords = passwords();
    let today = checks("check", 104)
        .into_iter()
        .find(|row| row.3 && row.1.starts_with("pepper1:") && row.1.contains("$m=65536,t=3,p=4$"))
        .map(|row| row.1)
        .unwrap();
    let above = checks("above", 7).remove(0).1;
    let others = [
        None,
        Some(""),
        Some("plain"),
        Some("pepper1:$argon2id$"),
        Some(above.as_str()),
    ];
    // in turns, so that a busy machine slows all alike
    let mut wrong = Duration::MAX;
    let mut took = [Duration::MAX; 5];
    for _ in 0..3 {
        wrong = wrong.min(timed(&|| {
            assert!(!takes(&passwords, &today, "made-up password"));
        }));
        for (least, stored) in took.iter_mut().zip(others) {
            *least = (*least).min(timed(&|| {
                assert_eq!(passwords.check(stored, "made-up password"), Ok(Checked::No));
            }));
        }
    }
    for (least, stored) in took.iter().zip(others) {
        assert!(
            *least * 3 >= wrong,
            "{stored:?}: {least:?}, wrong {wrong:?}"
        );
    }
}

#[test]
fn the_server_waits_two_seconds_for_a_turn() {
    assert_eq!(WAIT, Duration::from_secs(2));
}

/// As many turns as `Passwords` was made for, and 1 where it was made for 0
#[test]
fn with_every_turn_taken_a_check_and_a_hash_are_busy() {
    for (at_once, turns) in [(0, 1), (1, 1), (3, 3)] {
        let passwords = Passwords::new(pepper(), at_once);
        let held: Vec<_> = (0..turns).map(|_| passwords.turn().unwrap()).collect();
        let started = Instant::now();
        assert_eq!(passwords.turn().err(), Some(PasswordError::Busy));
        assert!(started.elapsed() >= WAIT, "{at_once}");
        assert_eq!(
            passwords.check(None, "made-up password"),
            Err(PasswordError::Busy)
        );
        assert_eq!(
            passwords.check(Some("plain"), "made-up password"),
            Err(PasswordError::Busy)
        );
        assert_eq!(passwords.hash("made-up password"), Err(PasswordError::Busy));
        drop(held);
        assert_eq!(
            passwords.check(None, "made-up password"),
            Ok(Checked::No),
            "{at_once}"
        );
    }
}

#[test]
fn a_check_waits_for_a_turn_that_is_given_back() {
    let passwords = Passwords::new(pepper(), 1);
    let turn = passwords.turn().unwrap();
    std::thread::scope(|scope| {
        let waiting = scope.spawn(|| passwords.check(None, "made-up password"));
        std::thread::sleep(Duration::from_millis(200));
        assert!(!waiting.is_finished());
        drop(turn);
        assert_eq!(waiting.join().unwrap(), Ok(Checked::No));
    });
}

/// A turn is given back after each hash and check
#[test]
fn a_turn_is_given_back() {
    let passwords = Passwords::new(pepper(), 1);
    let stored = passwords.hash("made-up password").unwrap();
    assert!(takes(&passwords, &stored, "made-up password"));
    assert!(passwords.turn().is_ok());
}
