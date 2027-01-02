//! The code the first account is made with, as `server/main.py` makes and reads it

use std::fmt;

use pycompat::text::{is_word, upper};
use vault::error::VaultError;
use vault::password::{same, token_hash};
use zeroize::Zeroizing;

/// No I and no O, no 0 and no 1
const ALPHABET: &[u8; 32] = b"ABCDEFGHJKLMNPQRSTUVWXYZ23456789";

/// A setup code, which shows nothing and is cleared after use
pub struct Code(Zeroizing<String>);

impl Code {
    pub fn as_str(&self) -> &str {
        &self.0
    }

    /// What is stored of it
    pub fn stored(&self) -> String {
        token_hash(&self.0)
    }
}

impl fmt::Debug for Code {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Code")
    }
}

/// A new code: three groups of four
pub fn new() -> Result<Code, VaultError> {
    let mut bytes = Zeroizing::new([0_u8; 12]);
    getrandom::fill(bytes.as_mut_slice()).map_err(|_| VaultError::NoRandom)?;
    let mut code = Zeroizing::new(String::with_capacity(14));
    for (at, byte) in bytes.iter().enumerate() {
        if at != 0 && at % 4 == 0 {
            code.push('-');
        }
        // 32 characters divide 256 evenly
        let letter = ALPHABET.get(usize::from(byte % 32));
        code.push(char::from(letter.copied().unwrap_or(b'A')));
    }
    Ok(Code(code))
}

/// A code as typed, read as the code: letters and digits alone, in capitals, in its groups of four
pub fn typed(typed: &str) -> Code {
    // made at its full size, so that no shorter copy is left behind
    let mut kept = Zeroizing::new(String::with_capacity(typed.len()));
    kept.extend(typed.chars().filter(|&c| c != '_' && is_word(c)));
    let kept = Zeroizing::new(upper(&kept));
    if kept.chars().count() != 12 {
        return Code(kept);
    }
    let mut grouped = Zeroizing::new(String::with_capacity(kept.len() + 2));
    for (at, c) in kept.chars().enumerate() {
        if at != 0 && at % 4 == 0 {
            grouped.push('-');
        }
        grouped.push(c);
    }
    Code(grouped)
}

/// Whether what was typed is the code `stored` was made from, compared in constant time
pub fn matches(given: &str, stored: &str) -> bool {
    same(typed(given).stored().as_bytes(), stored.as_bytes())
}
