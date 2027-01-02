//! Passkeys' checks

pub mod cbor;
pub mod check;
pub mod cose;

/// A passkey just made
pub struct New;

/// A challenge given out
pub struct Challenge;

/// A stored passkey, as a use of it is checked against
pub struct Key;

/// A passkey's use that passed
pub struct Used;

/// Why a passkey is not taken
pub struct Problem;

/// The challenges given out and not yet used
#[derive(Default)]
pub struct Challenges;
