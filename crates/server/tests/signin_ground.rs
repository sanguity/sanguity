//! Sign-in's ground against 0.4.2's (`python3 tools/pycompat_data.py signin`), and the rules that tests/test_api.py
//! holds the Python to. Every time here is given in.

use std::collections::HashMap;
use std::io::Read;
use std::net::IpAddr;
use std::sync::Barrier;
use std::thread;

use flate2::read::GzDecoder;
use http::header::{COOKIE, HeaderMap, HeaderValue};
use pycompat::json::{self, Int, Options, Value};
use pycompat::text::strip;
use server::signin::SignIn;
use server::signin::cookie::{self, DEVICE_DAYS};
use server::signin::password::{
    HASH_MEMORY, MOST_AT_ONCE, Password, PasswordRoom, places, problem, typed_name, username_typed,
};
use server::signin::session::{Lengths, SessionRow, lifetime, notes_use, over};
use server::signin::setup_code;
use server::signin::throttle::{self, Key, Known, MAX_KEYS, Throttle, Tries, address_group};
use server::signin::ticket::{First, MOST, Proof, TTL, Tickets, digest};
use vault::password::{PasswordError, Pepper, recovery_matches, token_hash};

type Made<T> = Result<T, Box<dyn std::error::Error>>;

const TABLE: &[u8] = include_bytes!("data/signin.tsv.gz");
const NOW: f64 = 1_000_000.0;

/// The table's lines of a kind, each as its cells
fn rows(kind: &str) -> Made<Vec<Vec<Value>>> {
    let mut text = String::new();
    GzDecoder::new(TABLE).read_to_string(&mut text)?;
    let options = Options {
        max_depth: 20,
        keep_decimals: false,
    };
    let mut found = Vec::new();
    for line in text.lines() {
        let mut cells = line.split('\t');
        if cells.next() == Some(kind) {
            let cells: Result<Vec<_>, _> = cells
                .map(|cell| json::read(cell, &options).map(|read| read.value))
                .collect();
            found.push(cells?);
        }
    }
    assert!(!found.is_empty(), "no lines of kind {kind}");
    Ok(found)
}

fn cell(cells: &[Value], at: usize) -> Value {
    cells.get(at).cloned().unwrap_or(Value::Null)
}

fn text(value: &Value) -> Option<&str> {
    match value {
        Value::Str(text) => Some(text),
        _ => None,
    }
}

fn str_at(cells: &[Value], at: usize) -> String {
    text(&cell(cells, at)).unwrap_or_default().to_owned()
}

fn whole(value: &Value) -> Option<i64> {
    match value {
        Value::Bool(b) => Some(i64::from(*b)),
        Value::Int(Int::Small(int)) => Some(*int),
        _ => None,
    }
}

fn int_at(cells: &[Value], at: usize) -> i64 {
    whole(&cell(cells, at)).unwrap_or_default()
}

fn number(value: &Value) -> f64 {
    match value {
        Value::Float(f) => *f,
        other => whole(other).unwrap_or_default() as f64,
    }
}

fn list(value: &Value) -> Vec<Value> {
    match value {
        Value::Array(items) => items.clone(),
        _ => Vec::new(),
    }
}

fn ip(address: &str) -> IpAddr {
    let parsed = address.parse();
    assert!(parsed.is_ok(), "{address} is no address");
    parsed.unwrap_or(IpAddr::from([0; 4]))
}

// ---------------------------------------------------------------- addresses and names

/// An address the Python server's groups are not followed for: a translator's, which carries an IPv4 address, and a
/// link's own, which counts whole
fn grouped_otherwise(address: IpAddr) -> bool {
    let IpAddr::V6(six) = address else {
        return false;
    };
    matches!(
        six.segments(),
        [0x64, 0xff9b, 0, 0, 0, 0, ..] | [0x64, 0xff9b, 1, ..]
    ) || six.is_unicast_link_local()
}

#[test]
fn addresses_group_as_the_python_server_groups_them() {
    for cells in rows("g").unwrap() {
        let address = str_at(&cells, 0);
        if grouped_otherwise(ip(&address)) {
            continue;
        }
        assert_eq!(address_group(ip(&address)), str_at(&cells, 1), "{address}");
    }
}

#[test]
fn an_ipv4_address_written_as_ipv6_is_the_ipv4_address() {
    assert_eq!(address_group(ip("::ffff:192.0.2.7")), "192.0.2.7");
    assert_eq!(
        throttle::setup(ip("::ffff:192.0.2.7")),
        throttle::setup(ip("192.0.2.7"))
    );
}

#[test]
fn a_translated_ipv4_address_is_the_ipv4_address() {
    for (address, four) in [
        ("64:ff9b::192.0.2.7", "192.0.2.7"),
        ("64:ff9b::c000:208", "192.0.2.8"),
        ("64:ff9b:1::192.0.2.9", "192.0.2.9"),
        ("64:ff9b:1:ffff:1:2:c000:20a", "192.0.2.10"),
    ] {
        assert_eq!(address_group(ip(address)), four, "{address}");
    }
    // outside those two prefixes, a /64 as any other
    for (address, group) in [
        ("64:ff9b:0:0:1::1", "64:ff9b::/64"),
        ("64:ff9b:2::1", "64:ff9b:2::/64"),
        ("64:ff9a::1", "64:ff9a::/64"),
    ] {
        assert_eq!(address_group(ip(address)), group, "{address}");
    }
}

#[test]
fn a_link_s_own_address_counts_whole() {
    for address in ["fe80::1", "fe80::2", "febf::1:2:3:4"] {
        assert_eq!(address_group(ip(address)), address);
    }
    assert_eq!(address_group(ip("fec0::1")), "fec0::/64");
    assert_eq!(address_group(ip("fe7f::1")), "fe7f::/64");
}

#[test]
fn every_address_of_a_64_counts_as_one() {
    let (one, two, other) = (
        ip("2001:db8:1:2::1"),
        ip("2001:db8:1:2:ffff:ffff:ffff:ffff"),
        ip("2001:db8:1:3::1"),
    );
    let by = |address| {
        [
            throttle::login("ann", address, None),
            throttle::password("ann", address),
            throttle::code(7, address, true),
            throttle::setup(address),
            throttle::passkey(address, None, None),
            throttle::passkey(address, None, Some(7)),
            throttle::passkey_options(address, None, None),
            throttle::provider(address, None),
        ]
    };
    assert_eq!(by(one), by(two));
    for (here, there) in by(one).iter().zip(by(other)) {
        assert_ne!(here, &there);
    }
}

#[test]
fn a_name_is_kept_as_the_python_server_keeps_it() {
    for cells in rows("u").unwrap() {
        let name = str_at(&cells, 0);
        assert_eq!(username_typed(&name), str_at(&cells, 1), "{name:?}");
    }
    assert_eq!(
        typed_name(&format!("  {}  ", "é".repeat(70))),
        "é".repeat(64)
    );
}

// ---------------------------------------------------------------- new passwords

#[test]
fn a_new_password_is_refused_as_the_python_server_refuses_it() {
    let lines = rows("p").unwrap();
    assert!(lines.len() >= 6000);
    let mut listed = 0;
    for cells in lines {
        let (password, username) = (str_at(&cells, 0), str_at(&cells, 1));
        let least = usize::try_from(int_at(&cells, 2)).unwrap();
        let said = problem(&password, &username, least);
        assert_eq!(
            said.as_deref(),
            text(&cell(&cells, 3)),
            "{password:?} {username:?} {least}"
        );
        listed += usize::from(said.is_some_and(|said| said.contains("breached")));
    }
    assert!(listed > 3000, "{listed}");
}

#[test]
fn a_breached_password_in_any_case() {
    for password in [
        "password123",
        "PassWord123",
        "  password123  ",
        "correct horse battery staple",
        "Correct Horse Battery Staple 1!",
    ] {
        let said = problem(password, "ann", 8).unwrap();
        assert!(said.contains("breached"), "{password:?}: {said}");
    }
    assert_eq!(problem("vellum otter quarry 91", "ann", 12), None);
}

#[test]
fn the_length_rules_by_value() {
    assert_eq!(
        problem("abcdefghijk", "", 12).unwrap(),
        "Use at least 12 characters. A few unrelated words make a strong, memorable password."
    );
    assert_eq!(
        problem(&"abcd ".repeat(52), "", 12).unwrap(),
        "Use at most 256 characters."
    );
    assert_eq!(
        problem("abababababab", "", 12).unwrap(),
        "That password is too repetitive."
    );
    assert_eq!(
        problem("Ann-sanguity-2027", "ann", 12).unwrap(),
        "Don't build the password from the username or the word Sanguity."
    );
}

// ---------------------------------------------------------------- the room passwords are checked in

const PEPPER: [u8; 32] = [7; 32];
/// Made by argon2-cffi from "made-up password", without a pepper, at low costs
const BARE: &str =
    "$argon2id$v=19$m=256,t=1,p=1$bWFkZS11cC1zYWx0LTAx$n6fjpzOT9/BF/xsg97pGLw5zMnV8ox6Hvywa2JwlOuE";

fn room(at_once: usize) -> PasswordRoom {
    let room = PasswordRoom::default();
    assert!(room.open(Pepper::from_bytes(PEPPER), at_once));
    room
}

#[test]
fn a_room_not_opened_checks_nothing() {
    let room = SignIn::default().passwords;
    assert!(matches!(
        room.check(None, "made-up password"),
        Err(PasswordError::Failed(_))
    ));
    assert!(room.hash("made-up password").is_err());
    assert!(room.pepper().is_none());
    assert!(room.open(Pepper::from_bytes(PEPPER), 2));
    assert!(!room.open(Pepper::from_bytes([8; 32]), 2));
    assert_eq!(
        room.pepper().unwrap().mac(b"x"),
        Pepper::from_bytes(PEPPER).mac(b"x")
    );
}

#[test]
fn a_password_is_right_wrong_or_has_no_account() {
    let room = room(2);
    let stored = room.hash("made-up password").unwrap();
    let right = Password::Right { old: false };
    assert_eq!(room.check(Some(&stored), "made-up password"), Ok(right));
    assert_eq!(
        room.check(Some(&stored), "made-up passwore"),
        Ok(Password::Wrong)
    );
    assert_eq!(room.check(None, "made-up password"), Ok(Password::Wrong));
}

#[test]
fn a_hash_from_before_the_pepper_is_read_and_to_be_made_again() {
    let room = room(2);
    assert_eq!(
        room.check(Some(BARE), "made-up password"),
        Ok(Password::Right { old: true })
    );
    assert_eq!(room.check(Some(BARE), "another"), Ok(Password::Wrong));
    let again = room.hash("made-up password").unwrap();
    assert_eq!(
        room.check(Some(&again), "made-up password"),
        Ok(Password::Right { old: false })
    );
    // and a recovery code kept as bare SHA-256
    let code = token_hash("abcdefgh");
    assert!(recovery_matches(room.pepper().unwrap(), &code, "ABCD-EFGH"));
}

#[test]
fn a_hash_that_cant_be_read_is_never_a_right_answer_and_gives_its_place_back() {
    let room = room(1);
    for stored in [
        "",
        "pepper1:",
        "not a hash",
        "$argon2id$v=19$m=999999999,t=1,p=1$AAAAAAAAAAA$AAAAAAAAAAAAAAAAAAAAAA",
        // costs above those a new hash is made with
        "pepper1:$argon2id$v=19$m=131072,t=3,p=4$AAAAAAAAAAA$AAAAAAAAAAAAAAAAAAAAAA",
    ] {
        assert_eq!(
            room.check(Some(stored), "made-up password"),
            Ok(Password::Unreadable),
            "{stored:?}"
        );
    }
    assert!(room.hash("made-up password").is_ok());
}

#[test]
fn no_more_of_a_password_is_read_than_256_characters() {
    let room = room(2);
    let long = "é".repeat(256);
    let stored = room.hash(&format!("{long}more")).unwrap();
    assert_eq!(
        room.check(Some(&stored), &long),
        Ok(Password::Right { old: false })
    );
    let stored = room.hash(&long).unwrap();
    assert_eq!(
        room.check(Some(&stored), &format!("{long}\n")),
        Ok(Password::Right { old: false })
    );
}

#[test]
fn many_checks_at_once_each_get_an_answer_in_a_bounded_room() {
    let room = room(1000);
    assert_eq!(HASH_MEMORY * MOST_AT_ONCE as u64, 512 << 20);
    for (asked, got) in [(0, 1), (1, 1), (2, 2), (8, 8), (9, 8), (1000, 8)] {
        assert_eq!(places(asked), got);
    }
    thread::scope(|scope| {
        let all: Vec<_> = (0..4)
            .map(|_| scope.spawn(|| room.check(None, "made-up password")))
            .collect();
        for one in all {
            assert_eq!(one.join().unwrap(), Ok(Password::Wrong));
        }
    });
    let zero = self::room(0);
    assert_eq!(zero.check(None, "x"), Ok(Password::Wrong));
}

// ---------------------------------------------------------------- the throttle

fn stranger(address: &str) -> Vec<Key> {
    throttle::login("ben", ip(address), None)
}

#[test]
fn the_sixth_wrong_password_waits_30_seconds_and_the_seventh_60() {
    let throttle = Throttle::default();
    let keys = stranger("192.0.2.9");
    for _ in 0..5 {
        assert_eq!(throttle.take(&keys, NOW), 0);
    }
    assert_eq!(throttle.take(&keys, NOW), 30);
    assert_eq!(throttle.wait(&keys, NOW + 29.0), 1);
    assert_eq!(throttle.take(&keys, NOW + 30.0), 0);
    assert_eq!(throttle.take(&keys, NOW + 30.0), 60);
    // the window passes
    assert_eq!(throttle.wait(&keys, NOW + 30.0 + 900.0), 0);
    // the account's own failures are kept for their hour
    assert_eq!(throttle.len(), 1);
    assert_eq!(throttle.wait(&keys, NOW + 30.0 + 3600.0), 0);
    assert!(throttle.is_empty());
}

#[test]
fn a_try_is_counted_before_it_is_checked() {
    let keys = stranger("192.0.2.9");
    for round in 0..300 {
        let throttle = Throttle::default();
        let start = Barrier::new(20);
        let checked = thread::scope(|scope| {
            let all: Vec<_> = (0..20)
                .map(|_| {
                    scope.spawn(|| {
                        start.wait();
                        throttle.take(&keys, NOW)
                    })
                })
                .collect();
            all.into_iter()
                .map(|one| one.join().unwrap())
                .filter(|&wait| wait == 0)
                .count()
        });
        assert_eq!(checked, 5, "round {round}");
    }
}

#[test]
fn a_right_answer_is_not_counted() {
    let throttle = Throttle::default();
    let keys = stranger("192.0.2.9");
    for _ in 0..50 {
        assert_eq!(throttle.take(&keys, NOW), 0);
        assert!(!throttle.is_empty());
        throttle.give_back(&keys);
    }
    assert!(throttle.is_empty());
}

#[test]
fn a_known_browser_is_not_held_up_by_others() {
    let throttle = Throttle::default();
    let address = ip("192.0.2.9");
    let device = "d".repeat(64);
    let known = |username| {
        throttle::login(
            username,
            address,
            Some(Known {
                username,
                device: &device,
            }),
        )
    };
    for _ in 0..8 {
        throttle.fail(&stranger("192.0.2.9"), NOW);
    }
    assert!(throttle.wait(&stranger("192.0.2.9"), NOW) > 0);
    assert_eq!(throttle.wait(&known("ben"), NOW), 0);
    // its own wrong ones get the 5 free tries, and another account's right one clears nothing of them
    for _ in 0..5 {
        assert_eq!(throttle.take(&known("ben"), NOW), 0);
    }
    throttle.clear(&known("zoe"));
    assert!(throttle.wait(&known("ben"), NOW) > 0);
    assert_eq!(throttle.wait(&known("zoe"), NOW), 0);
}

#[test]
fn one_account_gets_no_more_than_100_wrong_passwords_in_any_hour() {
    let throttle = Throttle::default();
    let mut checked = Vec::new();
    let (mut now, mut n) = (NOW, 0_u32);
    while now < NOW + 3.0 * 3600.0 {
        n += 1;
        let keys = stranger(&format!(
            "10.{}.{}.{}",
            n >> 16 & 255,
            n >> 8 & 255,
            n & 255
        ));
        let wait = throttle.take(&keys, now);
        if wait == 0 {
            checked.push(now);
        }
        now += if wait == 0 { 1.0 } else { wait as f64 };
    }
    for &from in &checked {
        let hour = checked
            .iter()
            .filter(|&&at| from <= at && at < from + 3600.0)
            .count();
        assert!(hour <= 100, "{hour}");
    }
    assert_eq!(checked.iter().filter(|&&at| at < NOW + 3600.0).count(), 100);
    assert!(checked.iter().any(|&at| at >= NOW + 2.0 * 3600.0));
}

#[test]
fn lower_free_tries_are_heard_and_higher_ones_are_not() {
    let throttle = Throttle::default();
    let keys = stranger("192.0.2.9");
    let tries = |here| Tries {
        here,
        address: None,
        account: None,
    };
    throttle.lower(tries(Some(3)));
    for _ in 0..3 {
        assert_eq!(throttle.take(&keys, NOW), 0);
    }
    assert_eq!(throttle.take(&keys, NOW), 30);
    for same in [None, Some(0), Some(50)] {
        throttle.lower(tries(same));
        assert_eq!(throttle.wait(&keys, NOW), 0);
    }
}

#[test]
fn no_typed_name_spells_another_steps_key() {
    let address = ip("192.0.2.9");
    let mut others = throttle::password("demo", address);
    others.extend(throttle::code(1, address, true));
    others.extend(throttle::setup(address));
    others.extend(throttle::passkey(address, None, None));
    others.extend(throttle::provider(address, None));
    for name in ["2fa|1", "pw|demo", "setup", "demo|192.0.2.9", "a|b"] {
        for key in throttle::login(name, address, None) {
            assert!(!others.contains(&key), "{name}");
        }
    }
    assert_ne!(
        throttle::login("a|b", address, None),
        throttle::login("a%7Cb", address, None)
    );
    assert_eq!(
        throttle::password(" Demo ", address),
        throttle::password("demo", address)
    );
    assert_eq!(
        throttle::login(" De\u{200b}MO ", address, None),
        throttle::login("demo", address, None)
    );
}

#[test]
fn a_mark_in_a_name_does_not_join_two_keys() {
    let address = ip("192.0.2.9");
    let known =
        |device, username| throttle::login(username, address, Some(Known { username, device }));
    assert_ne!(known("a|b", "c"), known("a", "b|c"));
}

#[test]
fn a_key_shows_no_name_or_address() {
    let shown = format!(
        "{:?}",
        throttle::login("zebedee", ip("198.51.100.23"), None)
    );
    assert!(
        !shown.contains("zebedee") && !shown.contains("198"),
        "{shown}"
    );
}

#[test]
fn a_flood_of_10001_names_does_not_forget_a_guesser() {
    let throttle = Throttle::default();
    let guesser = stranger("192.0.2.9");
    for _ in 0..8 {
        throttle.fail(&guesser, NOW);
    }
    let wait = throttle.wait(&guesser, NOW + 1.0);
    assert!(wait > 0);
    for n in 0..=MAX_KEYS {
        let address = format!("10.{}.{}.{}", n >> 16 & 255, n >> 8 & 255, n & 255);
        throttle.fail(
            &throttle::login(&format!("made-up-{n}"), ip(&address), None),
            NOW + 1.0,
        );
    }
    assert!(throttle.len() <= 3 * MAX_KEYS + 3);
    assert_eq!(throttle.wait(&guesser, NOW + 1.0), wait);
}

#[test]
fn a_flood_keeps_a_count_still_under_its_free_tries() {
    let throttle = Throttle::holding(100);
    let keys = stranger("192.0.2.9");
    for _ in 0..4 {
        throttle.fail(&keys, NOW);
    }
    for n in 0..500 {
        let flood = throttle::login(
            &format!("u{n}"),
            ip(&format!("10.3.{}.{}", n / 250, n % 250)),
            None,
        );
        throttle.fail(&flood, NOW + 1.0);
    }
    assert!(throttle.len() <= 300);
    assert_eq!(throttle.take(&keys, NOW + 2.0), 0);
    assert!(throttle.take(&keys, NOW + 2.0) > 0);
}

#[test]
fn a_new_key_is_counted_when_every_other_has_more() {
    let throttle = Throttle::holding(100);
    for n in 0..100 {
        let keys = throttle::setup(ip(&format!("10.4.0.{n}")));
        throttle.fail(&keys, NOW);
        throttle.fail(&keys, NOW);
    }
    let keys = throttle::setup(ip("192.0.2.9"));
    for _ in 0..5 {
        assert_eq!(throttle.take(&keys, NOW + 1.0), 0);
    }
    assert!(throttle.take(&keys, NOW + 1.0) > 0);
    assert!(throttle.len() <= 100);
}

#[test]
fn one_steps_flood_leaves_another_steps_counts() {
    let throttle = Throttle::holding(100);
    let keys = stranger("192.0.2.9");
    throttle.fail(&keys, NOW);
    let kept = throttle.len();
    for n in 0..500 {
        let flood =
            throttle::passkey_options(ip(&format!("10.5.{}.{}", n / 250, n % 250)), None, None);
        for _ in 0..30 {
            throttle.fail(&flood, NOW);
        }
    }
    for _ in 0..4 {
        assert_eq!(throttle.take(&keys, NOW), 0);
    }
    assert!(throttle.take(&keys, NOW) > 0);
    assert!(throttle.len() <= kept + 100);
}

#[test]
fn what_has_aged_out_goes_first() {
    let throttle = Throttle::holding(100);
    for n in 0..100 {
        throttle.fail(&throttle::setup(ip(&format!("10.6.0.{n}"))), NOW);
    }
    throttle.fail(&throttle::setup(ip("192.0.2.9")), NOW + 900.0);
    assert_eq!(throttle.len(), 1);
}

#[test]
fn the_throttle_answers_as_the_python_server() {
    let scripts = rows("t").unwrap();
    for (n, cells) in scripts.iter().enumerate() {
        let throttle = Throttle::default();
        let (script, answers) = (list(&cell(cells, 0)), list(&cell(cells, 1)));
        assert_eq!(script.len(), answers.len());
        for (at, (step, answer)) in script.iter().zip(&answers).enumerate() {
            let given = call(&throttle, &list(step));
            let wanted = whole(answer).and_then(|n| u64::try_from(n).ok());
            assert_eq!(given, wanted, "script {n}, call {at}: {step:?}");
        }
    }
}

#[test]
fn a_full_table_forgets_what_the_python_server_s_forgets() {
    for (n, cells) in rows("e").unwrap().iter().enumerate() {
        let most = usize::try_from(int_at(cells, 0)).unwrap();
        let throttle = Throttle::holding(most);
        let (script, answers) = (list(&cell(cells, 1)), list(&cell(cells, 2)));
        assert_eq!(script.len(), answers.len());
        for (at, (step, answer)) in script.iter().zip(&answers).enumerate() {
            let given = call(&throttle, &list(step));
            let answer = list(answer);
            let wanted = whole(&cell(&answer, 0)).and_then(|n| u64::try_from(n).ok());
            assert_eq!(
                (given, throttle.len()),
                (wanted, usize::try_from(int_at(&answer, 1)).unwrap()),
                "script {n}, call {at}: {step:?}"
            );
        }
    }
}

/// One step of a script: what it answered, where it answers
fn call(throttle: &Throttle, step: &[Value]) -> Option<u64> {
    let op = str_at(step, 0);
    if op == "lower" {
        let set = |at| whole(&cell(step, at)).and_then(|n| usize::try_from(n).ok());
        throttle.lower(Tries {
            here: set(1),
            address: set(2),
            account: set(3),
        });
        return None;
    }
    let (name, now) = (str_at(step, 1), number(&cell(step, 2)));
    let device = |at| text(&cell(step, at)).map(str::to_owned);
    let account = |at| whole(&cell(step, at));
    let address = |at| ip(&str_at(step, at));
    let keys = match name.as_str() {
        "login" => {
            let device = device(6);
            let username = str_at(step, 5);
            let known = device.as_deref().map(|device| Known {
                username: &username,
                device,
            });
            throttle::login(&str_at(step, 3), address(4), known)
        }
        "password" => throttle::password(&str_at(step, 3), address(4)),
        "code" => throttle::code(int_at(step, 3), address(4), int_at(step, 5) == 1),
        "setup" => throttle::setup(address(3)),
        "passkey" => throttle::passkey(address(3), device(4).as_deref(), account(5)),
        "options" => throttle::passkey_options(address(3), device(4).as_deref(), account(5)),
        "provider" => throttle::provider(address(3), device(4).as_deref()),
        "feed_wrong" => throttle::feed_wrong(address(3)),
        "feed" => throttle::feed(&str_at(step, 3)),
        "link_wrong" => throttle::link_wrong(address(3)),
        "link" => throttle::link(&str_at(step, 3)),
        "photo" => throttle::photo(&str_at(step, 3)),
        other => {
            assert_eq!(other, "a step this test knows");
            Vec::new()
        }
    };
    match op.as_str() {
        "take" => Some(throttle.take(&keys, now)),
        "wait" => Some(throttle.wait(&keys, now)),
        "fail" => {
            throttle.fail(&keys, now);
            None
        }
        "give" => {
            throttle.give_back(&keys);
            None
        }
        _ => {
            throttle.clear(&keys);
            None
        }
    }
}

#[test]
fn feeds_and_links_have_their_own_free_tries() {
    let address = ip("192.0.2.9");
    let token = "a".repeat(64);
    for (keys, free) in [
        (throttle::feed_wrong(address), 10),
        (throttle::feed(&token), 30),
        (throttle::link_wrong(address), 10),
        (throttle::link(&token), 60),
        (throttle::photo(&token), 60),
    ] {
        let throttle = Throttle::default();
        // what the sign-in's settings lower is the sign-in's
        throttle.lower(Tries {
            here: Some(3),
            address: Some(3),
            account: Some(10),
        });
        for n in 0..free {
            assert_eq!(throttle.take(&keys, NOW), 0, "{keys:?} {n}");
        }
        assert_eq!(throttle.take(&keys, NOW), 30, "{keys:?}");
        // a quarter of an hour, and no hourly stop
        assert_eq!(throttle.wait(&keys, NOW + 900.0), 0);
        assert!(throttle.is_empty());
    }
    // each counts apart
    let all = [
        throttle::feed_wrong(address),
        throttle::feed(&token),
        throttle::link_wrong(address),
        throttle::link(&token),
        throttle::photo(&token),
        throttle::setup(address),
    ];
    for (n, one) in all.iter().enumerate() {
        for other in all.iter().skip(n + 1) {
            assert_ne!(one, other);
        }
    }
}

#[test]
fn one_free_try_can_be_set() {
    let throttle = Throttle::default();
    throttle.lower(Tries {
        here: Some(1),
        address: None,
        account: None,
    });
    let keys = stranger("192.0.2.9");
    assert_eq!(throttle.take(&keys, NOW), 0);
    assert_eq!(throttle.take(&keys, NOW), 30);
}

#[test]
fn a_passkey_s_options_count_apart_from_its_answers() {
    let address = ip("192.0.2.9");
    for (device, account) in [(None, None), (Some("d"), None), (None, Some(7))] {
        assert_ne!(
            throttle::passkey(address, device, account),
            throttle::passkey_options(address, device, account)
        );
    }
}

#[test]
fn a_clock_set_back_makes_no_wait_longer_than_its_kind_s() {
    let throttle = Throttle::default();
    let keys = stranger("192.0.2.9");
    for _ in 0..5 {
        throttle.fail(&keys, NOW);
    }
    assert_eq!(throttle.wait(&keys, NOW - 86_400.0), 900);
    for _ in 0..100 {
        throttle.fail(&keys, NOW);
    }
    assert_eq!(throttle.wait(&keys, NOW - 86_400.0), 3600);
    let feed = throttle::feed("made-up");
    for _ in 0..40 {
        throttle.fail(&feed, NOW);
    }
    assert_eq!(throttle.wait(&feed, NOW - 86_400.0), 900);
}

#[test]
fn an_account_s_failures_are_kept_for_their_hour_under_a_flood() {
    let throttle = Throttle::holding(100);
    let keys = stranger("192.0.2.9");
    for _ in 0..100 {
        throttle.fail(&keys, NOW);
    }
    let later = NOW + 1100.0;
    assert_eq!(throttle.wait(&keys, later), 2500);
    for n in 0..200 {
        let flood = throttle::login(&format!("u{n}"), ip(&format!("10.7.0.{n}")), None);
        throttle.fail(&flood, later);
    }
    assert_eq!(throttle.wait(&keys, later), 2500);
}

#[test]
fn no_more_than_128_failures_of_a_key_are_kept() {
    let throttle = Throttle::holding(10);
    let one = throttle::setup(ip("192.0.2.1"));
    let two = throttle::setup(ip("192.0.2.2"));
    let three = throttle::setup(ip("192.0.2.3"));
    let often = |keys: &[Key], times, at| {
        for _ in 0..times {
            throttle.fail(keys, at);
        }
    };
    // past 128 both are the same, so the idler goes first; the fewer-tried third goes with it
    often(&two, 200, NOW);
    often(&one, 130, NOW + 1.0);
    often(&three, 50, NOW + 2.0);
    for n in 0..7 {
        often(&throttle::setup(ip(&format!("10.8.0.{n}"))), 200, NOW + 3.0);
    }
    often(&throttle::setup(ip("192.0.2.4")), 1, NOW + 4.0);
    assert!(throttle.wait(&one, NOW + 4.0) > 0);
    assert_eq!(throttle.wait(&two, NOW + 4.0), 0);
    assert_eq!(throttle.wait(&three, NOW + 4.0), 0);
}

#[test]
fn a_full_table_forgets_a_tenth_at_once_the_idlest_first() {
    let throttle = Throttle::holding(20);
    throttle.lower(Tries {
        here: Some(1),
        address: None,
        account: None,
    });
    let keys: Vec<_> = (0..21)
        .map(|n| throttle::setup(ip(&format!("10.9.0.{n}"))))
        .collect();
    for (n, key) in keys.iter().enumerate() {
        throttle.fail(key, NOW + n as f64 / 100.0);
    }
    assert_eq!(throttle.len(), 18);
    for (n, key) in keys.iter().enumerate() {
        assert_eq!(throttle.wait(key, NOW + 1.0) == 0, n < 3, "key {n}");
    }
}

// ---------------------------------------------------------------- sessions and cookies

#[test]
fn a_session_ends_as_the_python_server_ends_it() {
    for cells in rows("o").unwrap() {
        let (row, lengths) = (cell(&cells, 0), cell(&cells, 1));
        let field = |of: &Value, name: &str| match of {
            Value::Object(object) => object.get(name).cloned().unwrap_or(Value::Null),
            _ => Value::Null,
        };
        let of = |of: &Value, name: &str| whole(&field(of, name)).unwrap();
        let session = SessionRow {
            created: of(&row, "s_created"),
            last_seen: of(&row, "last_seen"),
            expires: of(&row, "expires"),
            idp_mfa: of(&row, "idp_mfa") == 1,
            second_factor: text(&field(&row, "totp_secret")).is_some(),
        };
        let lengths = Lengths {
            days: of(&lengths, "SESSION_DAYS"),
            hours_without_2fa: of(&lengths, "SESSION_HOURS_WITHOUT_2FA"),
            idle_minutes: of(&lengths, "SESSION_IDLE_MINUTES"),
        };
        let second = session.idp_mfa || session.second_factor;
        assert_eq!(
            over(&session, &lengths, int_at(&cells, 2)),
            int_at(&cells, 3) == 1,
            "{session:?} {lengths:?}"
        );
        assert_eq!(lifetime(second, &lengths), int_at(&cells, 4));
    }
}

#[test]
fn use_is_noted_once_a_minute_or_sooner_for_a_short_idle_limit() {
    let session = SessionRow {
        created: 0,
        last_seen: 1000,
        expires: 100_000,
        idp_mfa: false,
        second_factor: false,
    };
    let idle = |idle_minutes| Lengths {
        days: 30,
        hours_without_2fa: 12,
        idle_minutes,
    };
    for (minutes, every) in [(0, 60), (60, 60), (2, 30), (1, 15)] {
        assert!(!notes_use(
            &session,
            &idle(minutes),
            1000 + every - 1,
            false
        ));
        assert!(notes_use(&session, &idle(minutes), 1000 + every, false));
        assert!(!notes_use(&session, &idle(minutes), 1000 + every, true));
    }
}

fn carried(headers: &[&[u8]]) -> HeaderMap {
    let mut map = HeaderMap::new();
    for header in headers {
        let value = HeaderValue::from_bytes(header);
        assert!(value.is_ok(), "{header:?} is no header");
        if let Ok(value) = value {
            map.append(COOKIE, value);
        }
    }
    map
}

#[test]
fn a_cookie_is_read_as_the_python_server_reads_it() {
    let (mut read, mut otherwise) = (0, 0);
    for cells in rows("c").unwrap() {
        let headers: Vec<Vec<u8>> = list(&cell(&cells, 0))
            .iter()
            // bytes as Latin-1, as they are sent
            .map(|h| {
                text(h)
                    .unwrap_or_default()
                    .chars()
                    .map(|c| c as u8)
                    .collect()
            })
            .collect();
        // a header with a control character but a tab reaches neither server
        let Ok(values) = headers
            .iter()
            .map(|h| HeaderValue::from_bytes(h))
            .collect::<Result<Vec<_>, _>>()
        else {
            continue;
        };
        let mut map = HeaderMap::new();
        for value in values {
            map.append(COOKIE, value);
        }
        let name = str_at(&cells, 1);
        // The Python server trims every blank from a cookie's name, this one space and tab alone: a line where a name
        // has another blank beside it says what the other server reads
        let other_blank = list(&cell(&cells, 0)).iter().any(|header| {
            text(header).unwrap_or_default().split(';').any(|chunk| {
                chunk.split_once('=').is_some_and(|(key, _)| {
                    strip(key) == name && key.trim_matches([' ', '\t']) != name
                })
            })
        });
        if other_blank {
            otherwise += 1;
            continue;
        }
        let token = cookie::token(&map, &name);
        assert_eq!(
            token.as_ref().map(cookie::Token::as_str),
            text(&cell(&cells, 2)),
            "{headers:?}"
        );
        read += 1;
    }
    assert!(read > 1000, "{read}");
    assert!((4..100).contains(&otherwise), "{otherwise}");
}

#[test]
fn a_cookie_s_name_is_trimmed_of_space_and_tab_alone() {
    for name in ["__Host-sg_session", "sg_session", "sg_device"] {
        for blank in [&b"\xa0"[..], b"\x85"] {
            let mine = format!("{name}=mine; ");
            let before = [mine.as_bytes(), blank, name.as_bytes(), b"=other"].concat();
            let after = [mine.as_bytes(), name.as_bytes(), blank, b"=other"].concat();
            for header in [before, after] {
                let map = carried(&[&header]);
                assert_eq!(
                    cookie::get(&map, name).unwrap().as_str(),
                    "mine",
                    "{header:?}"
                );
            }
        }
        // space and tab are trimmed, and the last of a name wins
        let header = format!("{name}=one;\t {name} \t=two");
        let map = carried(&[header.as_bytes()]);
        assert_eq!(cookie::get(&map, name).unwrap().as_str(), "two");
    }
    // a value is trimmed of every blank
    let map = carried(&[b"sg_session=\xa0one\x85"]);
    assert_eq!(cookie::get(&map, "sg_session").unwrap().as_str(), "one");
}

#[test]
fn a_quoted_value_s_escapes() {
    for (sent, value) in [
        // three octal digits name a byte, of which the first is no more than 3
        (r#""\101""#, "A"),
        (r#""\400""#, "400"),
        // a `\` that ends the value stays
        (r#""a\""#, r"a\"),
    ] {
        let header = format!("sg_session={sent}");
        let map = carried(&[header.as_bytes()]);
        assert_eq!(
            cookie::get(&map, "sg_session").unwrap().as_str(),
            value,
            "{sent}"
        );
    }
}

#[test]
fn a_token_s_200_are_characters() {
    let header = [&b"sg_session="[..], &[0xe9; 200]].concat();
    let map = carried(&[&header]);
    assert_eq!(
        cookie::token(&map, "sg_session").unwrap().as_str(),
        "é".repeat(200)
    );
}

#[test]
fn a_cookie_sent_twice_or_too_long() {
    let map = carried(&[b"sg_session=one; sg_session=two", b"sg_session=three"]);
    assert_eq!(cookie::token(&map, "sg_session").unwrap().as_str(), "three");
    let long = format!("sg_session={}", "x".repeat(100_000));
    let map = carried(&[long.as_bytes()]);
    assert!(cookie::token(&map, "sg_session").is_none());
    assert_eq!(
        cookie::get(&map, "sg_session").unwrap().as_str().len(),
        100_000
    );
    assert!(cookie::get(&map, "sg_device").is_none());
}

#[test]
fn cookies_as_recorded() {
    let lines = rows("k").unwrap();
    assert!(lines.len() >= 30);
    for cells in lines {
        let secure = int_at(&cells, 0) == 1;
        let names = cookie::names(&str_at(&cells, 1));
        let session = names.session(secure);
        let what = str_at(&cells, 2);
        let now = 1_000_000;
        let cleared = |place, secure| cookie::clear(place, secure, now).unwrap();
        let set = |life| cookie::set(session, "TOKEN", life, secure).unwrap();
        let ours = match what.as_str() {
            "start one" => vec![set(43_200)],
            "start two" => vec![set(2_592_000)],
            "left" if secure => vec![set(2_592_000), cleared(names.session(false), false)],
            "left" => vec![set(2_592_000)],
            "known" => {
                vec![cookie::set(names.device(), "TOKEN", DEVICE_DAYS * 86_400, secure).unwrap()]
            }
            _ if secure => vec![
                cleared(names.session(false), true),
                cleared(names.session(true), true),
            ],
            _ => vec![cleared(names.session(false), false)],
        };
        let date = "Mon, 12 Jan 1970 13:46:40 GMT";
        let ours: Vec<String> = ours
            .iter()
            .map(|value| value.to_str().unwrap().replace(date, "DATE"))
            .collect();
        let wanted: Vec<String> = list(&cell(&cells, 3))
            .iter()
            .map(|value| text(value).unwrap_or_default().to_owned())
            .collect();
        assert_eq!(ours, wanted, "{secure} {what}");
    }
}

#[test]
fn a_cookie_s_date() {
    let names = cookie::names("");
    for cells in rows("d").unwrap() {
        let header = cookie::clear(names.device(), false, int_at(&cells, 0)).unwrap();
        let wanted = format!("expires={};", str_at(&cells, 1));
        assert!(
            header.to_str().unwrap().contains(&wanted),
            "{header:?} {wanted}"
        );
    }
}

#[test]
fn a_cookie_s_value_is_a_token_s_characters_and_is_not_shown() {
    let names = cookie::names("");
    let place = names.session(false);
    for value in ["", "a b", "a;b", "a\"b", "a\nb", "é"] {
        assert!(cookie::set(place, value, 1, false).is_none(), "{value:?}");
    }
    let header = cookie::set(place, "made-up-token", 1, false).unwrap();
    assert!(!format!("{header:?}").contains("made-up-token"));
    let map = carried(&[b"sg_session=made-up-token"]);
    let token = cookie::token(&map, &place.name).unwrap();
    assert_eq!(format!("{token:?}"), "Token");
}

/// A session of 0.4.2 is found by what it stored of the token its browser sends
#[test]
fn a_token_in_a_cookie_gives_the_hash_0_4_2_stored() {
    for cells in rows("h").unwrap() {
        let (token, stored) = (str_at(&cells, 0), str_at(&cells, 1));
        let header = format!("theme=dark; __Host-sg_session={token}");
        let map = carried(&[header.as_bytes()]);
        let read = cookie::get(&map, "__Host-sg_session").unwrap();
        assert_eq!(token_hash(read.as_str()), stored);
    }
}

// ---------------------------------------------------------------- the setup code

#[test]
fn a_setup_code_is_read_as_the_python_server_reads_it() {
    for cells in rows("s").unwrap() {
        let typed = str_at(&cells, 0);
        assert_eq!(
            setup_code::typed(&typed).as_str(),
            str_at(&cells, 1),
            "{typed:?}"
        );
    }
}

#[test]
fn a_new_setup_code_is_three_groups_of_four() {
    let mut letters = HashMap::new();
    let mut alike = 0;
    for _ in 0..400 {
        let code = setup_code::new().unwrap();
        let groups: Vec<&str> = code.as_str().split('-').collect();
        assert_eq!(groups.len(), 3);
        // two groups are the same once in a million
        alike += usize::from(
            groups.first() == groups.get(1)
                || groups.first() == groups.get(2)
                || groups.get(1) == groups.get(2),
        );
        for group in groups {
            assert_eq!(group.len(), 4);
            for c in group.chars() {
                *letters.entry(c).or_insert(0) += 1;
            }
        }
        assert_eq!(code.stored(), token_hash(code.as_str()));
        assert!(setup_code::matches(
            &code.as_str().to_ascii_lowercase().replace('-', " "),
            &code.stored()
        ));
        assert!(!setup_code::matches("AAAA", &code.stored()));
        assert_eq!(format!("{code:?}"), "Code");
    }
    assert!(alike <= 2, "{alike}");
    assert_eq!(letters.len(), 32);
    assert!(!letters.keys().any(|c| "IO01".contains(*c)));
}

// ---------------------------------------------------------------- tickets

fn first(account: i64) -> First {
    First {
        account,
        checked_at: Some(5),
        one_time: None,
        proof: Proof::Password(digest("made-up-hash")),
    }
}

#[test]
fn a_ticket_is_taken_once_and_ends_in_time() {
    let tickets = Tickets::default();
    let ticket = tickets.issue(first(7), 100).unwrap();
    assert_eq!(tickets.get(ticket.as_str(), 100 + TTL - 1), Some(7));
    assert_eq!(tickets.get(ticket.as_str(), 100 + TTL), None);
    assert!(tickets.consume(ticket.as_str(), 100 + TTL).is_none());
    let taken = tickets.consume(ticket.as_str(), 101).unwrap();
    assert_eq!((taken.account, taken.checked_at), (7, Some(5)));
    assert!(matches!(taken.proof, Proof::Password(of) if of == digest("made-up-hash")));
    assert!(tickets.consume(ticket.as_str(), 101).is_none());
    assert_eq!(tickets.get("made-up", 101), None);
    assert_eq!(
        format!("{ticket:?} {tickets:?} {:?}", first(1)),
        "Secret Tickets First"
    );
}

#[test]
fn a_ticket_ends_at_its_fifth_wrong_answer() {
    let tickets = Tickets::default();
    let ticket = tickets.issue(first(7), 100).unwrap();
    for _ in 0..4 {
        tickets.failed(ticket.as_str());
        assert_eq!(tickets.get(ticket.as_str(), 101), Some(7));
    }
    tickets.failed(ticket.as_str());
    assert_eq!(tickets.get(ticket.as_str(), 101), None);
    assert!(tickets.consume(ticket.as_str(), 101).is_none());
}

#[test]
fn ended_tickets_are_dropped_before_any_good_one() {
    let tickets = Tickets::default();
    tickets.issue(first(2), 0).unwrap();
    let mine: Vec<_> = (1..MOST)
        .map(|_| tickets.issue(first(1), 200).unwrap())
        .collect();
    tickets.issue(first(3), 301).unwrap();
    for ticket in &mine {
        assert_eq!(tickets.get(ticket.as_str(), 302), Some(1));
    }
}

#[test]
fn tickets_answer_as_the_python_server() {
    for cells in rows("i").unwrap() {
        let tickets = Tickets::default();
        let mut given = Vec::new();
        for (step, answer) in list(&cell(&cells, 0)).iter().zip(list(&cell(&cells, 1))) {
            let step = list(step);
            let (op, now, which) = (str_at(&step, 0), int_at(&step, 1), int_at(&step, 2));
            if op == "issue" {
                given.push(tickets.issue(first(which), now).unwrap());
                continue;
            }
            if op == "invalidate" {
                tickets.invalidate(which);
                continue;
            }
            let ticket = given[usize::try_from(which).unwrap()].as_str();
            let got = match op.as_str() {
                "get" => tickets.get(ticket, now),
                "consume" => tickets.consume(ticket, now).map(|first| first.account),
                _ => {
                    tickets.failed(ticket);
                    None
                }
            };
            assert_eq!(got, whole(&answer), "{op} at {now}");
        }
    }
}

#[test]
fn tickets_held_are_bounded_and_the_account_with_most_gives_up_its_oldest() {
    let tickets = Tickets::default();
    let other = tickets.issue(first(2), 100).unwrap();
    let mine: Vec<_> = (0..MOST)
        .map(|n| tickets.issue(first(1), 100 + i64::from(n > 0)).unwrap())
        .collect();
    assert_eq!(tickets.get(other.as_str(), 102), Some(2));
    assert_eq!(tickets.get(mine[0].as_str(), 102), None);
    assert_eq!(tickets.get(mine[1].as_str(), 102), Some(1));
    assert_eq!(tickets.get(mine[MOST - 1].as_str(), 102), Some(1));
}

#[test]
fn a_one_time_password_typed_at_sign_in_counts_for_its_minutes() {
    let tickets = Tickets::default();
    tickets.note_one_time(3, digest("made-up-hash"), 100, 5);
    assert!(tickets.typed_one_time(3, "made-up-hash", 399));
    assert!(!tickets.typed_one_time(3, "made-up-hash", 400));
    assert!(!tickets.typed_one_time(3, "another-hash", 101));
    assert!(!tickets.typed_one_time(4, "made-up-hash", 101));
    tickets.note_one_time(5, digest(""), 100, 5);
    assert!(!tickets.typed_one_time(5, "", 101));
    // where there is no room, not noted
    for session in 0..MOST {
        tickets.note_one_time(session as i64 + 10, digest("x"), 100, 5);
    }
    tickets.note_one_time(-1, digest("x"), 100, 5);
    assert!(!tickets.typed_one_time(-1, "x", 101));
    tickets.note_one_time(-2, digest("x"), 400, 5);
    assert!(tickets.typed_one_time(-2, "x", 401));
}
