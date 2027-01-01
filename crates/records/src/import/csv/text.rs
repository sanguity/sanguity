//! A file's bytes as text, lines ending in a line feed: UTF-16 where marked, else UTF-8, else Windows-1252, as 0.4.2's
//! lab spreadsheet importer decodes.

use std::io::Read;

use pycompat::codec::{self, DecodeError};

use crate::import::{Budget, Open, Refusal, Stop};

/// How much of a file is read to recognise it
pub(crate) const HEAD_BYTES: u64 = 16_384;

/// The first `most` bytes of the file, or all of it where it is shorter
fn bytes(f: &dyn Open, most: u64) -> Result<Vec<u8>, Stop> {
    let reader = f.open().map_err(|_| Stop::Unreadable)?;
    let mut out = Vec::new();
    reader
        .take(most)
        .read_to_end(&mut out)
        .map_err(|_| Stop::Unreadable)?;
    Ok(out)
}

/// `cut`: the bytes are the start of a longer file, so an unfinished last character is left out
fn decode(raw: Vec<u8>, cut: bool) -> Result<String, Stop> {
    let words = |e: DecodeError| {
        Stop::Refused(Refusal::NotText {
            words: e.said().to_owned(),
        })
    };
    if raw.starts_with(b"\xff\xfe") || raw.starts_with(b"\xfe\xff") {
        let text = if cut {
            codec::utf16_cut(&raw)
        } else {
            codec::utf16(&raw)
        };
        return text.map_err(words);
    }
    let text = if cut {
        codec::utf8_sig_cut(&raw)
    } else {
        codec::utf8_sig(&raw)
    };
    Ok(match text {
        Ok(text) => text.to_owned(),
        // every byte, a byte order mark included
        Err(_) => codec::cp1252_replace(&raw),
    })
}

/// The text with each `\r\n` and each `\r` alone a `\n`: one copy, made only where there is a `\r`
fn line_feeds(text: String) -> String {
    if !text.contains('\r') {
        return text;
    }
    let mut out = String::with_capacity(text.len());
    for (i, piece) in text.split('\r').enumerate() {
        if i > 0 {
            out.push('\n');
            out.push_str(piece.strip_prefix('\n').unwrap_or(piece));
        } else {
            out.push_str(piece);
        }
    }
    out
}

/// The whole file's text, whose length stays held in `b` until the caller releases it. A file past the limit of a file's
/// size is [`Refusal::OverLimit`] here: a caller that says [`Refusal::TooLarge`], which names the file, checks
/// [`Open::size`] first.
pub fn read_text(f: &dyn Open, b: &mut Budget) -> Result<String, Stop> {
    let most = b.limits().file_bytes;
    let raw = bytes(f, most.saturating_add(1))?;
    if u64::try_from(raw.len()).map_or(true, |n| n > most) {
        return Err(Refusal::OverLimit.into());
    }
    // each copy is held while it is there: the bytes, the text they decode to, and the one with other line ends
    let before = b.held();
    let bytes = raw.capacity();
    b.hold(bytes)?;
    let decoded = decode(raw, false).inspect_err(|_| b.give_back(before))?;
    b.hold(decoded.capacity())?;
    b.release(bytes);
    b.hold(if decoded.contains('\r') {
        decoded.len()
    } else {
        0
    })?;
    let text = line_feeds(decoded);
    b.give_back(before);
    b.hold(text.len())?;
    Ok(text)
}

/// The text of what is read to recognise a file, without a character or a line the cut left in half. It is short, and
/// nothing of it is held in `b`.
pub fn head_text(f: &dyn Open, _b: &mut Budget) -> Result<String, Stop> {
    let raw = bytes(f, HEAD_BYTES)?;
    // as many bytes as were asked for may be cut, even where the file ends there
    let cut = u64::try_from(raw.len()).map_or(true, |n| n >= HEAD_BYTES);
    let mut text = decode(raw, cut)?;
    if cut && let Some(end) = text.rfind('\n') {
        text.truncate(end);
    }
    Ok(line_feeds(text))
}
