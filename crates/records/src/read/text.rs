//! Bytes as text

/// Why bytes aren't made into text
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum TextError {
    /// A name that isn't one of the encodings read here
    UnknownEncoding,
}

/// The bytes as text, as Python's `decode(encoding, "replace")` makes it, as 0.4.2 reads an OFX file: a UTF-8 or UTF-16
/// byte order mark decides; else `declared`, one of `utf-8`, `utf-16`, `cp1252` and `latin-1`; else UTF-8. A byte that
/// can't be read is U+FFFD.
pub fn decode(_raw: &[u8], _declared: Option<&str>) -> Result<String, TextError> {
    Ok(String::new())
}
