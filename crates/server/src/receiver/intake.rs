//! An upload at the door: who sent it, how much, and in what order it is asked

use store::watchdb::tables::Slot;

/// What every upload is taken with
pub struct Shared;

/// The secrets the app gave the receiver
pub struct Keys;

/// Which app sent an upload
pub struct Sent;

/// What became of an upload
pub struct Kept;

/// Keeps an upload that was let in
pub trait Keeps: Send + Sync {
    fn keep(&self, slot: &Slot, body: &[u8], sent: Sent) -> Kept;
}
