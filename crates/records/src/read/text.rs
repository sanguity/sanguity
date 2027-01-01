//! Bytes as text

use pycompat::codec;

/// Why bytes aren't made into text
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum TextError {
    /// A name that isn't one of the encodings read here
    UnknownEncoding,
}

/// The bytes as text, as Python's `decode(encoding, "replace")` makes it, as 0.4.2 reads an OFX file: a UTF-8 or UTF-16
/// byte order mark decides; else `declared`, one of `utf-8`, `utf-16`, `cp1252` and `latin-1`; else UTF-8. A byte that
/// can't be read is U+FFFD.
pub fn decode(raw: &[u8], declared: Option<&str>) -> Result<String, TextError> {
    let declared = match declared {
        None | Some("utf-8") => Encoding::Utf8,
        Some("utf-16") => Encoding::Utf16,
        Some("cp1252") => Encoding::Cp1252,
        Some("latin-1") => Encoding::Latin1,
        Some(_) => return Err(TextError::UnknownEncoding),
    };
    Ok(if let Some(marked) = raw.strip_prefix(b"\xef\xbb\xbf") {
        String::from_utf8_lossy(marked).into_owned()
    } else if raw.starts_with(b"\xff\xfe") || raw.starts_with(b"\xfe\xff") {
        utf16(raw)
    } else {
        match declared {
            Encoding::Utf8 => String::from_utf8_lossy(raw).into_owned(),
            Encoding::Utf16 => utf16(raw),
            Encoding::Cp1252 => codec::cp1252_replace(raw),
            Encoding::Latin1 => raw.iter().map(|&byte| char::from(byte)).collect(),
        }
    })
}

enum Encoding {
    Utf8,
    Utf16,
    Cp1252,
    Latin1,
}

/// UTF-16 in the order its byte order mark says, little-endian without one, each half of a pair that stands alone
/// U+FFFD
fn utf16(raw: &[u8]) -> String {
    let (big, raw) = match raw {
        [0xfe, 0xff, rest @ ..] => (true, rest),
        [0xff, 0xfe, rest @ ..] => (false, rest),
        _ => (false, raw),
    };
    let (pairs, odd) = raw.as_chunks::<2>();
    let units = pairs.iter().map(|&pair| {
        if big {
            u16::from_be_bytes(pair)
        } else {
            u16::from_le_bytes(pair)
        }
    });
    let mut out: String = char::decode_utf16(units.clone())
        .map(|c| c.unwrap_or(char::REPLACEMENT_CHARACTER))
        .collect();
    // an odd byte is one U+FFFD, and one with the first half of a pair before it
    if !odd.is_empty() && !matches!(units.clone().next_back(), Some(0xd800..=0xdbff)) {
        out.push(char::REPLACEMENT_CHARACTER);
    }
    out
}
