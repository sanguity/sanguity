//! The file's bytes made into text a block at a time, and how many bytes of the file a piece of that text was

use std::io::{self, Read};

use super::codecs::{ALIASES, CODECS, Codec, UPPER};

/// How the bytes are read
#[derive(Clone, Copy, PartialEq, Eq)]
pub(super) enum Encoding {
    Utf8,
    Utf16Le,
    Utf16Be,
    Latin1,
    Ascii,
    /// A byte each, by [`UPPER`]; `~` is none where the second is set
    Table(usize, bool),
}

impl Encoding {
    /// The bytes of the file that `text` was read from
    pub(super) fn file_len(self, text: &str) -> u64 {
        let n = match self {
            Encoding::Utf8 => text.len(),
            Encoding::Utf16Le | Encoding::Utf16Be => text.chars().map(|c| c.len_utf16() * 2).sum(),
            Encoding::Latin1 | Encoding::Ascii | Encoding::Table(..) => text.chars().count(),
        };
        u64::try_from(n).unwrap_or(u64::MAX)
    }

    /// Whether the parser hands text over as it stands in the file, and not as it converts it
    pub(super) fn as_it_stands(self) -> bool {
        matches!(self, Encoding::Utf8 | Encoding::Ascii)
    }

    pub(super) fn wide(self) -> bool {
        matches!(self, Encoding::Utf16Le | Encoding::Utf16Be)
    }
}

/// Why a declaration's encoding can't be taken
#[derive(Clone, Copy)]
pub(super) enum Unread {
    /// Not what the bytes before it are
    Incorrect,
    /// Not one XML can be read in
    Refused,
    /// A name that is no text encoding
    Unknown,
    MultiByte,
}

/// The encoding after a declaration naming `name`, where the bytes were read as `now`
pub(super) fn declared(now: Encoding, name: &str) -> Result<Encoding, Unread> {
    let is = |other: &str| name.eq_ignore_ascii_case(other);
    let fixed = if is("utf-8") {
        Some(Encoding::Utf8)
    } else if is("iso-8859-1") {
        Some(Encoding::Latin1)
    } else if is("us-ascii") {
        Some(Encoding::Ascii)
    } else {
        None
    };
    if is("utf-16") {
        return if now.wide() {
            Ok(now)
        } else {
            Err(Unread::Incorrect)
        };
    }
    if is("utf-16le") || is("utf-16be") {
        let named = if is("utf-16le") {
            Encoding::Utf16Le
        } else {
            Encoding::Utf16Be
        };
        return if now == named {
            Ok(now)
        } else {
            Err(Unread::Incorrect)
        };
    }
    if let Some(fixed) = fixed {
        return if now.wide() {
            Err(Unread::Incorrect)
        } else {
            Ok(fixed)
        };
    }
    match codec(name) {
        Some(Codec::Single(at)) => Ok(Encoding::Table(at, false)),
        Some(Codec::Hz) => Ok(Encoding::Table(0, true)),
        Some(Codec::Multi) => Err(Unread::MultiByte),
        Some(Codec::Refused) => Err(Unread::Refused),
        Some(Codec::NotText) | None => Err(Unread::Unknown),
    }
}

/// The codec Python finds by this name
fn codec(name: &str) -> Option<Codec> {
    // as `encodings.normalize_encoding`: each run of other characters is one `_`, and none stands at an end
    let mut plain = String::with_capacity(name.len().min(64));
    let mut gap = false;
    for c in name.chars() {
        if c.is_ascii_alphanumeric() || c == '.' {
            if gap && !plain.is_empty() {
                plain.push('_');
            }
            gap = false;
            plain.push(c.to_ascii_lowercase());
        } else {
            gap = true;
        }
        if plain.len() > 64 {
            return None;
        }
    }
    let dotless = plain.replace('.', "_");
    let alias = [plain.as_str(), dotless.as_str()]
        .into_iter()
        .find_map(|n| named(ALIASES, n));
    let of = |module: &str| {
        Some(match named(CODECS, module)? {
            "hz" => Codec::Hz,
            "multi" => Codec::Multi,
            "refused" => Codec::Refused,
            "nottext" => Codec::NotText,
            set => Codec::Single(set.parse().ok()?),
        })
    };
    alias.and_then(of).or_else(|| of(&plain))
}

/// What stands by `name` in a block of `name:value`
fn named(block: &'static str, name: &str) -> Option<&'static str> {
    block
        .split_ascii_whitespace()
        .filter_map(|entry| entry.split_once(':'))
        .find_map(|(n, value)| (n == name).then_some(value))
}

/// Why no more text comes
#[derive(Clone, Copy, PartialEq, Eq)]
pub(super) enum Tail {
    Eof,
    /// The file ends inside a character
    PartialChar,
    /// The file ends where not even a character can be told
    Cut,
    /// The next bytes are no character
    Bad,
}

const BLOCK: usize = 64 * 1024;

pub(super) struct Source<R> {
    from: R,
    /// Bytes read and not yet made into text
    bytes: Vec<u8>,
    ended: bool,
    pub(super) encoding: Encoding,
    pub(super) tail: Option<Tail>,
    /// The bytes of the byte order mark
    pub(super) mark: u64,
    /// Nothing has been made into text yet: the first block stops after the first `>`, where a declaration ends, as
    /// what it says decides how the rest is read
    first: bool,
}

impl<R: Read> Source<R> {
    pub(super) fn new(from: R) -> Source<R> {
        Source {
            from,
            bytes: Vec::new(),
            ended: false,
            encoding: Encoding::Utf8,
            tail: None,
            mark: 0,
            first: true,
        }
    }

    /// The memory held for bytes
    pub(super) fn held(&self) -> usize {
        self.bytes.capacity()
    }

    /// Whether what stopped the text begins as a character of several bytes does
    pub(super) fn stopped_at_a_lead(&self) -> bool {
        matches!(self.tail, Some(Tail::Bad | Tail::PartialChar))
            && self.encoding == Encoding::Utf8
            && needed(self.bytes.first()) > 0
    }

    /// The bytes read that are no text yet
    pub(super) fn waiting(&self) -> u64 {
        u64::try_from(self.bytes.len()).unwrap_or(u64::MAX)
    }

    /// Reads until `want` bytes are waiting or the file ends
    fn read(&mut self, want: usize) -> io::Result<()> {
        let mut block = [0_u8; 4096];
        while !self.ended && self.bytes.len() < want {
            match self.from.read(&mut block) {
                Ok(0) => self.ended = true,
                Ok(n) => self
                    .bytes
                    .extend_from_slice(block.get(..n).unwrap_or_default()),
                Err(e) if e.kind() == io::ErrorKind::Interrupted => {}
                Err(e) => return Err(e),
            }
        }
        Ok(())
    }

    /// Tells the encoding by the first bytes, as the parser does
    fn detect(&mut self) -> io::Result<()> {
        self.read(4)?;
        let (encoding, mark) = match self.bytes.as_slice() {
            [0 | 0xFE | 0xFF | 0xEF] | [0xEF, 0xBB] => {
                self.bytes.clear();
                self.tail = Some(Tail::Cut);
                return Ok(());
            }
            [0xFE, 0xFF, ..] => (Encoding::Utf16Be, 2),
            [0xFF, 0xFE, ..] => (Encoding::Utf16Le, 2),
            [0xEF, 0xBB, 0xBF, ..] => (Encoding::Utf8, 3),
            [0, _, ..] => (Encoding::Utf16Be, 0),
            [_, 0, ..] => (Encoding::Utf16Le, 0),
            _ => (Encoding::Utf8, 0),
        };
        self.encoding = encoding;
        self.mark = mark;
        self.bytes.drain(..usize::try_from(mark).unwrap_or(0));
        Ok(())
    }

    /// Adds at least one character to `text`, about `want` bytes' worth, or sets the tail. `most` bounds the search
    /// for the end of the first block.
    pub(super) fn fill(&mut self, text: &mut String, want: usize, most: usize) -> io::Result<()> {
        let mut want = want.max(BLOCK);
        if self.first {
            self.detect()?;
        }
        let before = text.len();
        while self.tail.is_none() && text.len() == before {
            self.read(want)?;
            let mut take = self.bytes.len();
            if self.first {
                match self.first_end() {
                    Some(end) => take = end,
                    None if !self.ended && take <= most => {
                        want = take.saturating_mul(2);
                        continue;
                    }
                    None => {}
                }
                self.first = false;
            }
            let last = self.ended && take == self.bytes.len();
            let (used, mut bad) = decode(
                self.encoding,
                self.bytes.get(..take).unwrap_or_default(),
                text,
            );
            self.bytes.drain(..used);
            // expat counts a UTF-8 character's bytes before it looks at them
            if bad
                && self.encoding == Encoding::Utf8
                && self.bytes.len() < needed(self.bytes.first())
            {
                bad = false;
                if !last && !self.ended {
                    want = self.bytes.len().saturating_add(BLOCK);
                    continue;
                }
                if text.len() > before || self.ended {
                    self.tail = Some(Tail::PartialChar);
                    continue;
                }
            }
            if bad {
                self.tail = Some(Tail::Bad);
            } else if last {
                self.tail = Some(match self.bytes.len() {
                    0 => Tail::Eof,
                    // half of a UTF-16 unit
                    1 if self.encoding.wide() => Tail::Cut,
                    _ => Tail::PartialChar,
                });
            } else if text.len() == before {
                want = self.bytes.len().saturating_add(BLOCK);
            }
        }
        Ok(())
    }

    /// The bytes up to the first `>` and with it
    fn first_end(&self) -> Option<usize> {
        let b = self.bytes.as_slice();
        match self.encoding {
            Encoding::Utf16Le => b
                .as_chunks::<2>()
                .0
                .iter()
                .position(|u| *u == [b'>', 0])
                .map(|i| i * 2 + 2),
            Encoding::Utf16Be => b
                .as_chunks::<2>()
                .0
                .iter()
                .position(|u| *u == [0, b'>'])
                .map(|i| i * 2 + 2),
            _ => b.iter().position(|&c| c == b'>').map(|i| i + 1),
        }
    }
}

/// The bytes a UTF-8 character that begins with `lead` takes
fn needed(lead: Option<&u8>) -> usize {
    match lead {
        Some(0xC0..=0xDF) => 2,
        Some(0xE0..=0xEF) => 3,
        Some(0xF0..=0xF4) => 4,
        _ => 0,
    }
}

/// Adds `bytes` to `text` as far as they are whole characters: the bytes used, and whether the next is no character
fn decode(encoding: Encoding, bytes: &[u8], text: &mut String) -> (usize, bool) {
    match encoding {
        Encoding::Utf8 => {
            let (good, bad) = match std::str::from_utf8(bytes) {
                Ok(s) => (s, false),
                Err(e) => {
                    let good = bytes.get(..e.valid_up_to()).unwrap_or_default();
                    (
                        std::str::from_utf8(good).unwrap_or_default(),
                        e.error_len().is_some(),
                    )
                }
            };
            text.push_str(good);
            (good.len(), bad)
        }
        Encoding::Utf16Le | Encoding::Utf16Be => {
            let unit = |u: &[u8; 2]| match encoding {
                Encoding::Utf16Le => u16::from_le_bytes(*u),
                _ => u16::from_be_bytes(*u),
            };
            let mut used = 0;
            for c in char::decode_utf16(bytes.as_chunks::<2>().0.iter().map(unit)) {
                match c {
                    Ok(c) => {
                        text.push(c);
                        used += c.len_utf16() * 2;
                    }
                    Err(e) => {
                        // a first half at the very end may still get its second
                        let waits = (0xD800..0xDC00).contains(&e.unpaired_surrogate())
                            && used + 4 > bytes.len();
                        return (used, !waits);
                    }
                }
            }
            (used, false)
        }
        Encoding::Latin1 | Encoding::Ascii | Encoding::Table(..) => {
            let mut set = ['\u{FFFF}'; 128];
            if let Encoding::Table(table, _) = encoding {
                let chars = UPPER.get(table).copied().unwrap_or_default().chars();
                for (slot, c) in set.iter_mut().zip(chars) {
                    *slot = c;
                }
            }
            for (at, &b) in bytes.iter().enumerate() {
                let c = match encoding {
                    Encoding::Latin1 => Some(char::from(b)),
                    Encoding::Table(_, true) if b == b'~' => None,
                    _ if b.is_ascii() => Some(char::from(b)),
                    Encoding::Table(..) => set
                        .get(usize::from(b & 0x7F))
                        .copied()
                        .filter(|&c| c != '\u{FFFF}'),
                    _ => None,
                };
                match c {
                    Some(c) => text.push(c),
                    None => return (at, true),
                }
            }
            (bytes.len(), false)
        }
    }
}
