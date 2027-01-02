//! A public key as an authenticator writes it (COSE): EdDSA with Ed25519, ES256 with P-256, or RS256 with a key of 2,048
//! to 8,192 bits. Its kind, algorithm and curve must agree.

use std::fmt;

/// The algorithms taken, by their COSE numbers
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Algorithm {
    EdDsa,
    Es256,
    Rs256,
}

impl Algorithm {
    /// Each, in the order a browser is asked for them
    pub const TAKEN: [Algorithm; 3] = [Algorithm::EdDsa, Algorithm::Es256, Algorithm::Rs256];

    pub fn number(self) -> i64 {
        0
    }

    pub fn of(number: i128) -> Option<Algorithm> {
        let _ = number;
        None
    }
}

/// A public key and the algorithm it signs with
pub struct PublicKey {
    alg: Algorithm,
}

/// Its algorithm alone
impl fmt::Debug for PublicKey {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "PublicKey({:?})", self.alg)
    }
}

impl PublicKey {
    /// Whether the signature is this key's, over these bytes, in its strict form
    pub fn signed(&self, message: &[u8], signature: &[u8]) -> bool {
        let _ = (message, signature);
        false
    }
}

/// Why a key is not read
#[derive(PartialEq, Eq)]
pub enum Unread {
    /// With words of 0.4.2's
    Said(String),
    Unsaid,
}

/// The key a COSE map holds
pub fn read(written: &[u8]) -> Result<PublicKey, Unread> {
    let _ = written;
    Err(Unread::Unsaid)
}
