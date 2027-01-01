//! What of the limits only the crate sees

use super::{Budget, Limits};
use crate::import::{Refusal, Stop};

/// [`Budget::release`] stops a debug build at a release of more than is held, so what it takes off is asked here without
/// that check
#[test]
fn release_gives_back_no_more_than_was_held() {
    let mut b = Budget::new(Limits {
        held_bytes: 100,
        ..Limits::default()
    });
    assert_eq!(b.hold(60), Ok(()));
    b.uncount(1000);
    assert_eq!(b.hold(100), Ok(()));
    b.uncount(30);
    assert_eq!(b.hold(30), Ok(()));
    assert_eq!(b.hold(1), Err(Stop::Refused(Refusal::OverLimit)));
}
