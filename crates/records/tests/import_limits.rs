//! The limits of a read: each stops one past itself.

use records::Edition;
use records::import::limits::{DAY_BYTES, SERIES_BYTES};
use records::import::{Budget, Limits, RESULT_BYTES, Refusal, Stop};

fn small() -> Limits {
    Limits {
        file_bytes: 1,
        cells: 10,
        rows: 3,
        held_bytes: 100,
        answer_bytes: 20,
        total_bytes: 1000,
        ..Limits::default()
    }
}

fn over() -> Result<(), Stop> {
    Err(Stop::Refused(Refusal::OverLimit))
}

#[test]
fn one_over_each_limit_stops_and_the_limit_itself_doesnt() {
    let mut b = Budget::new(small());
    assert_eq!(b.cells(4), Ok(()));
    assert_eq!(b.cells(6), Ok(()));
    assert_eq!(b.cells(1), over());

    for _ in 0..3 {
        assert_eq!(b.row(), Ok(()));
    }
    assert_eq!(b.row(), over());

    assert_eq!(b.hold(100), Ok(()));
    assert_eq!(b.hold(1), over());

    assert_eq!(b.answer(20), Ok(()));
    assert_eq!(b.answer(1), over());

    assert_eq!(Budget::new(small()).cells(usize::MAX), over());
}

#[test]
fn release_gives_back_what_was_held() {
    let mut b = Budget::new(small());
    assert_eq!(b.hold(60), Ok(()));
    b.release(60);
    assert_eq!(b.hold(100), Ok(()));
    b.release(30);
    assert_eq!(b.hold(30), Ok(()));
    assert_eq!(b.hold(1), over());
}

/// A release of more than is held is a mistake of the caller's, a second release of one thing as a rule
#[cfg(debug_assertions)]
#[test]
#[should_panic(expected = "released more than is held")] // weakened: the stop is what this new test asks for
fn a_release_of_more_than_is_held_shows_in_a_debug_build() {
    let mut b = Budget::new(small());
    assert_eq!(b.hold(60), Ok(()));
    b.release(60);
    b.release(1);
}

/// And in a release build it gives back no more than that
#[cfg(not(debug_assertions))]
#[test]
fn release_gives_back_no_more_than_was_held() {
    let mut b = Budget::new(small());
    assert_eq!(b.hold(60), Ok(()));
    b.release(1000);
    assert_eq!(b.hold(100), Ok(()));
    b.release(30);
    assert_eq!(b.hold(30), Ok(()));
    assert_eq!(b.hold(1), over());
}

#[test]
fn what_is_held_and_the_answer_have_one_limit_together() {
    let limits = Limits {
        answer_bytes: 100,
        total_bytes: 100,
        ..small()
    };
    let mut b = Budget::new(limits);
    assert_eq!(b.hold(60), Ok(()));
    assert_eq!(b.answer(41), over());
    assert_eq!(b.answer(40), Ok(()));
    assert_eq!(b.hold(1), over());
}

#[test]
fn cells_are_a_files_worth_for_each_file_and_twenty_files_worth_for_an_upload() {
    let mut b = Budget::new(small());
    for _ in 0..20 {
        b.next_file();
        assert_eq!(b.cells(10), Ok(()));
        assert_eq!(b.cells(1), over());
    }
    b.next_file();
    assert_eq!(b.cells(1), over());
}

#[test]
fn a_limit_says_todays_sentence() {
    assert_eq!(
        Refusal::OverLimit.said(Edition::Server),
        "This file needs more time or memory to read than this server allows."
    );
    assert_eq!(
        Refusal::OverLimit.said(Edition::Phone),
        "This file needs more time or memory to read than this phone allows."
    );
}

#[test]
fn the_defaults_take_a_file_as_large_as_0_4_2_reads() {
    let l = Limits::default();
    assert_eq!(l.file_bytes, 50 * 1024 * 1024);
    assert_eq!(l.held_bytes, 768 * 1024 * 1024);
    assert_eq!(l.answer_bytes, 768 * 1024 * 1024);
    assert_eq!(l.total_bytes, 768 * 1024 * 1024);
    // measured (the bytes `labs::build` takes for each, by a counting allocator): change them with a new measurement
    assert_eq!((RESULT_BYTES, DAY_BYTES, SERIES_BYTES), (200, 100, 1700));
    assert!(l.cells > 0 && l.rows > 0 && l.held_bytes > 0);
    assert_eq!(Budget::new(l).limits(), l);
}
