//! A type that is not to have `Debug` is asked whether it has: the inherent method is taken only where it does

use std::fmt::Debug;
use std::marker::PhantomData;

use rusqlite::types::ValueRef;

use super::{PwHash, SecondStep, Secret, Totp};
use crate::rows::Stored;
use crate::sealed::Place;

const PLACE: Place = Place {
    table: "users",
    column: "pw_hash",
};

struct Probe<T>(PhantomData<T>);

trait Without {
    fn has_debug(&self) -> bool {
        false
    }
}

impl<T> Without for Probe<T> {}

impl<T: Debug> Probe<T> {
    fn has_debug(&self) -> bool {
        true
    }
}

#[test]
fn hashes_and_tokens_have_no_debug() {
    assert!(Probe::<String>(PhantomData).has_debug());
    assert!(!Probe::<Secret>(PhantomData).has_debug());
    assert!(!Probe::<Option<Secret>>(PhantomData).has_debug());
    assert!(!Probe::<Totp>(PhantomData).has_debug());
    assert!(!Probe::<SecondStep>(PhantomData).has_debug());
    assert!(!Probe::<PwHash>(PhantomData).has_debug());
}

/// What [`PwHash`] would not answer with, did it have a `matches` of its own: an inherent method is taken before this
struct NoMatch;

trait Matches {
    fn matches(&self) -> NoMatch {
        NoMatch
    }
}

impl Matches for PwHash {}

#[test]
fn a_password_hash_is_compared_with_no_text() {
    let hash = <PwHash as Stored>::take(ValueRef::Text(b"h"), PLACE).expect("text");
    let NoMatch = hash.matches();
    assert_eq!(hash.expose(), "h");
}
