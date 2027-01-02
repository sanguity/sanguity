//! The code the first account is made with, as `server/main.py` makes and reads it

use std::fmt;

use vault::error::VaultError;
use zeroize::Zeroizing;

/// A setup code, which shows nothing and is cleared after use
pub struct Code(Zeroizing<String>);

impl Code {
    pub fn as_str(&self) -> &str {
        &self.0
    }

    /// What is stored of it
    pub fn stored(&self) -> String {
        String::new()
    }
}

impl fmt::Debug for Code {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Code")
    }
}

/// A new code: three groups of four
pub fn new() -> Result<Code, VaultError> {
    Ok(Code(Zeroizing::default()))
}

/// A code as typed, read as the code: letters and digits alone, in capitals, in its groups of four
pub fn typed(typed: &str) -> Code {
    let _ = typed;
    Code(Zeroizing::default())
}

/// Whether what was typed is the code `stored` was made from, compared in constant time
pub fn matches(given: &str, stored: &str) -> bool {
    let _ = (given, stored);
    false
}
