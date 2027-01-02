//! A create sent twice is made once

/// The creates answered lately, by their keys
#[derive(Default)]
pub struct Once;

/// What a request was let in by
pub struct Let;

/// Asks whether access that let a request in still holds
pub trait StillIn: Send + Sync {
    fn still(&self, let_in: &Let) -> bool;
}
