//! What is kept and never opened: the type has no `open`, and there is no value to write it with

use std::marker::PhantomData;

use super::{Never, Unopened};
use crate::rows::Cell;
use crate::sealed::KeptAscii;

/// What [`Unopened`] would not answer with, did it have an `open` of its own: an inherent method is taken before this
struct NoOpen;

trait Open {
    fn open(&self) -> NoOpen {
        NoOpen
    }
}

impl<T> Open for Unopened<T> {}

#[test]
fn connections_are_kept_and_never_opened() {
    let secret: Unopened<KeptAscii> = Unopened(PhantomData);
    let NoOpen = secret.open();
    // nothing of what is stored is in it, and nothing can be given to write it
    assert_eq!(size_of::<Unopened<String>>(), 0);
    fn only(given: <Option<Unopened<String>> as Cell>::Given<'static>) -> Never {
        given
    }
    assert_eq!(size_of_val(&only), 0);
}
