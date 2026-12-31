//! Turns at hashing, through the private constructor that takes the wait

use std::thread;
use std::time::Duration;

use super::{Checked, PasswordError, Passwords, Pepper, WAIT};

const SHORT: Duration = Duration::from_millis(20);
/// Far longer than any test takes
const LONG: Duration = Duration::from_secs(600);

fn waiting(at_once: usize, wait: Duration) -> Passwords {
    Passwords::waiting(Pepper::from_bytes([7; 32]), at_once, wait)
}

#[test]
fn a_new_one_waits_as_the_server_does() {
    assert_eq!(Passwords::new(Pepper::from_bytes([7; 32]), 2).wait, WAIT);
}

/// As many turns as `Passwords` was made for, and 1 where it was made for 0
#[test]
fn with_every_turn_taken_a_check_and_a_hash_are_busy() {
    for (at_once, turns) in [(0, 1), (1, 1), (3, 3)] {
        let passwords = waiting(at_once, SHORT);
        let held: Vec<_> = (0..turns).map(|_| passwords.turn().unwrap()).collect();
        assert_eq!(passwords.turn().err(), Some(PasswordError::Busy));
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
    let passwords = waiting(1, LONG);
    let turn = passwords.turn().unwrap();
    thread::scope(|scope| {
        let checking = scope.spawn(|| passwords.check(None, "made-up password"));
        thread::sleep(SHORT);
        assert!(!checking.is_finished());
        drop(turn);
        assert_eq!(checking.join().unwrap(), Ok(Checked::No));
    });
}

/// A turn is given back after each hash and check
#[test]
fn a_turn_is_given_back() {
    let passwords = waiting(1, SHORT);
    let stored = passwords.hash("made-up password").unwrap();
    assert_eq!(
        passwords.check(Some(&stored), "made-up password"),
        Ok(Checked::Yes)
    );
    assert!(passwords.turn().is_ok());
}
