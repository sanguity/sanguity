//! Bytes as text, as Python's codecs decode them. Not yet written.

/// Where bytes aren't the text they should be
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct DecodeError {
    words: String,
}

impl DecodeError {
    /// Python's words
    pub fn said(&self) -> &str {
        &self.words
    }
}

fn not_written() -> DecodeError {
    DecodeError {
        words: String::new(),
    }
}

/// UTF-8, one byte order mark removed
pub fn utf8_sig(_b: &[u8]) -> Result<&str, DecodeError> {
    Err(not_written())
}

/// [`utf8_sig`] of bytes cut off anywhere: an unfinished last character is left out
pub fn utf8_sig_cut(_b: &[u8]) -> Result<&str, DecodeError> {
    Err(not_written())
}

/// Windows-1252, each byte it leaves undefined as U+FFFD
pub fn cp1252_replace(_b: &[u8]) -> String {
    String::new()
}

/// UTF-16 in the order its byte order mark says
pub fn utf16(_b: &[u8]) -> Result<String, DecodeError> {
    Err(not_written())
}

/// [`utf16`] of bytes cut off anywhere: an odd last byte is left out, then a last high surrogate
pub fn utf16_cut(_b: &[u8]) -> Result<String, DecodeError> {
    Err(not_written())
}
