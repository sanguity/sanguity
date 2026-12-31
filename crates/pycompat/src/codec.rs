//! Bytes as text, as Python's codecs decode them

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

/// `str(UnicodeDecodeError)` for the bytes from `start` to before `end`
fn error(codec: &str, b: &[u8], start: usize, end: usize, reason: &str) -> DecodeError {
    let words = match b.get(start) {
        Some(byte) if end == start + 1 => {
            format!("'{codec}' codec can't decode byte 0x{byte:02x} in position {start}: {reason}")
        }
        _ => format!(
            "'{codec}' codec can't decode bytes in position {start}-{}: {reason}",
            end.saturating_sub(1)
        ),
    };
    DecodeError { words }
}

const MARK: &[u8] = b"\xef\xbb\xbf";

/// UTF-8, one byte order mark removed, and nothing of the start of one. An error's positions are counted after the
/// mark, as Python's are.
pub fn utf8_sig(b: &[u8]) -> Result<&str, DecodeError> {
    utf8(b, false)
}

/// [`utf8_sig`] of bytes cut off anywhere: an unfinished last character is left out
pub fn utf8_sig_cut(b: &[u8]) -> Result<&str, DecodeError> {
    utf8(b, true)
}

fn utf8(b: &[u8], cut: bool) -> Result<&str, DecodeError> {
    if MARK.starts_with(b) {
        return Ok("");
    }
    let b = b.strip_prefix(MARK).unwrap_or(b);
    std::str::from_utf8(b).or_else(|e| {
        let start = e.valid_up_to();
        if cut {
            // CPython also takes for cut the start of a surrogate, ED A0..BF, which Rust refuses at its first byte
            let unfinished =
                e.error_len().is_none() || matches!(b.get(start..), Some([0xed, 0xa0..=0xbf]));
            let whole = b.get(..start).and_then(|b| std::str::from_utf8(b).ok());
            if let (true, Some(whole)) = (unfinished, whole) {
                return Ok(whole);
            }
        }
        let (end, reason) = match e.error_len() {
            None => (b.len(), "unexpected end of data"),
            Some(n) => {
                // a byte no character starts with
                let reason = match b.get(start) {
                    Some(0x80..=0xc1 | 0xf5..) => "invalid start byte",
                    _ => "invalid continuation byte",
                };
                (start + n, reason)
            }
        };
        Err(error("utf-8", b, start, end, reason))
    })
}

/// Windows-1252, each byte it leaves undefined as U+FFFD
pub fn cp1252_replace(b: &[u8]) -> String {
    b.iter()
        .map(|&byte| match byte {
            0x80 => '€',
            0x82 => '‚',
            0x83 => 'ƒ',
            0x84 => '„',
            0x85 => '…',
            0x86 => '†',
            0x87 => '‡',
            0x88 => 'ˆ',
            0x89 => '‰',
            0x8a => 'Š',
            0x8b => '‹',
            0x8c => 'Œ',
            0x8e => 'Ž',
            0x91 => '‘',
            0x92 => '’',
            0x93 => '“',
            0x94 => '”',
            0x95 => '•',
            0x96 => '–',
            0x97 => '—',
            0x98 => '˜',
            0x99 => '™',
            0x9a => 'š',
            0x9b => '›',
            0x9c => 'œ',
            0x9e => 'ž',
            0x9f => 'Ÿ',
            0x81 | 0x8d | 0x8f | 0x90 | 0x9d => char::REPLACEMENT_CHARACTER,
            other => char::from(other),
        })
        .collect()
}

/// UTF-16 in the order its byte order mark says, little-endian without one
pub fn utf16(b: &[u8]) -> Result<String, DecodeError> {
    utf16_from(b, false)
}

/// [`utf16`] of bytes cut off anywhere: an odd last byte is left out, then a last high surrogate
pub fn utf16_cut(b: &[u8]) -> Result<String, DecodeError> {
    utf16_from(b, true)
}

fn utf16_from(b: &[u8], cut: bool) -> Result<String, DecodeError> {
    let big = b.starts_with(b"\xfe\xff");
    let mark = if big || b.starts_with(b"\xff\xfe") {
        2
    } else {
        0
    };
    let codec = if big { "utf-16-be" } else { "utf-16-le" };
    let (pairs, odd) = b.get(mark..).unwrap_or_default().as_chunks::<2>();
    let units = pairs.iter().map(|&pair| {
        if big {
            u16::from_be_bytes(pair)
        } else {
            u16::from_le_bytes(pair)
        }
    });
    let mut out = String::with_capacity(b.len() / 2);
    let mut at = mark;
    let mut chars = char::decode_utf16(units);
    while let Some(next) = chars.next() {
        match next {
            Ok(c) => {
                out.push(c);
                at += 2 * c.len_utf16();
            }
            Err(e) => {
                let (end, reason) = if e.unpaired_surrogate() >= 0xdc00 {
                    (at + 2, "illegal encoding")
                } else if chars.next().is_none() {
                    if cut {
                        return Ok(out);
                    }
                    (b.len(), "unexpected end of data")
                } else {
                    (at + 2, "illegal UTF-16 surrogate")
                };
                return Err(error(codec, b, at, end, reason));
            }
        }
    }
    if !odd.is_empty() && !cut {
        return Err(error(codec, b, at, b.len(), "truncated data"));
    }
    Ok(out)
}
