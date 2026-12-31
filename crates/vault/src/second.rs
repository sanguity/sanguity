//! The second sign-in step, as `server/twofactor.py` does it: codes of RFC 6238 with SHA-1, 6 digits and 30-second
//! steps, the step before and after taken too, and never a step at or before the last one used.
//!
//! The key and what is decoded of it are cleared after use. The caller's own copy of the key and copies the compiler
//! makes can't be, nor the padded copy of the key the hmac crate makes. Counting wrong codes, and keeping the last step
//! used, are the caller's.

use hmac::{Hmac, KeyInit, Mac};
use pycompat::text::{decimal, is_space};
use sha1::Sha1;
use zeroize::Zeroizing;

use crate::base;
use crate::error::VaultError;
use crate::password::{Secret, same};

const DIGITS: usize = 6;
const PERIOD: i64 = 30;

/// Six digits of any script, spaces passed over, in ASCII; None for anything else
fn digits(typed: &str) -> Option<Zeroizing<Vec<u8>>> {
    let mut out = Zeroizing::new(Vec::with_capacity(DIGITS));
    for c in typed.chars().filter(|&c| !is_space(c)) {
        if out.len() == DIGITS {
            return None;
        }
        out.push(b'0' + decimal(c)?);
    }
    (out.len() == DIGITS).then_some(out)
}

/// The code of one time step
fn code(key: &[u8], step: u64) -> Option<Zeroizing<String>> {
    let mut mac = Hmac::<Sha1>::new_from_slice(key).ok()?;
    mac.update(&step.to_be_bytes());
    let digest = mac.finalize().into_bytes();
    let offset = usize::from(digest.last()? & 0x0f);
    let four = digest.get(offset..)?.first_chunk()?;
    let value = u32::from_be_bytes(*four) & 0x7fff_ffff;
    Some(Zeroizing::new(format!("{:06}", value % 1_000_000)))
}

/// A new key for an authenticator app: 20 random bytes in base32
pub fn new_secret() -> Result<Secret, VaultError> {
    let mut key = Zeroizing::new([0; 20]);
    getrandom::fill(key.as_mut_slice()).map_err(|_| VaultError::NoRandom)?;
    Ok(Secret::new(base::encode32(key.as_slice())))
}

/// Whether what was typed is six digits, spaces aside
pub fn looks_like_code(typed: &str) -> bool {
    digits(typed).is_some()
}

/// The time step `typed` is the code of, after `last_step`; `now` in seconds since 1970. `secret` is in base32, as it
/// is stored: upper case, its padding left off.
#[must_use]
pub fn verify_code(secret: &str, typed: &str, last_step: i64, now: i64) -> Option<i64> {
    let typed = digits(typed)?;
    let mut padded = Zeroizing::new(String::with_capacity(secret.len() + 7));
    padded.push_str(secret);
    padded.extend(std::iter::repeat_n('=', secret.len().wrapping_neg() % 8));
    let key = Zeroizing::new(base::decode32(padded.as_bytes())?);
    if key.is_empty() {
        return None;
    }
    let current = now.div_euclid(PERIOD);
    for step in current - 1..=current + 1 {
        if step > last_step {
            // a step before 1970 has no code: Python raises there
            let counter = u64::try_from(step).ok()?;
            if same(code(&key, counter)?.as_bytes(), &typed) {
                return Some(step);
            }
        }
    }
    None
}
