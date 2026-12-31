//! Openings tried again, with the pause counted and none made

use std::io::{self, ErrorKind};
use std::time::Duration;

use super::patiently;

/// What `patiently` gives of an opening that would wait `times` times and then ends with `end`, and how long it paused
fn tried(times: u32, end: ErrorKind) -> (Result<u32, ErrorKind>, u32, Duration) {
    let (mut calls, mut paused) = (0, Duration::ZERO);
    let got = patiently(
        || {
            calls += 1;
            match calls {
                _ if calls <= times => Err(ErrorKind::WouldBlock.into()),
                _ if end == ErrorKind::Other => Ok(calls),
                _ => Err(io::Error::from(end)),
            }
        },
        |pause| paused += pause,
    );
    (got.map_err(|error| error.kind()), calls, paused)
}

#[test]
fn an_opening_that_would_wait_is_tried_again() {
    let (got, calls, paused) = tried(3, ErrorKind::Other);
    assert_eq!((got, calls), (Ok(4), 4));
    assert!(paused > Duration::ZERO);
}

#[test]
fn it_is_given_up_after_a_few_seconds() {
    let (got, _, paused) = tried(u32::MAX, ErrorKind::Other);
    assert_eq!(got, Err(ErrorKind::WouldBlock));
    assert!(
        (Duration::from_secs(2)..=Duration::from_secs(10)).contains(&paused),
        "{paused:?}"
    );
}

#[test]
fn another_error_is_given_at_once() {
    let (got, calls, paused) = tried(0, ErrorKind::NotFound);
    assert_eq!(
        (got, calls, paused),
        (Err(ErrorKind::NotFound), 1, Duration::ZERO)
    );
}
