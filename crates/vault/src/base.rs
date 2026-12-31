//! Base64 and base32 as Python reads and writes them.
//!
//! What is decoded may be a key: each buffer is made at its full size, so that growing it leaves no copy behind.

use zeroize::Zeroizing;

const STANDARD: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
const URL: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";
const BASE32: &[u8; 32] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";

/// A base64 character's 6 bits
fn sextet(byte: u8) -> Option<u8> {
    match byte {
        b'A'..=b'Z' => Some(byte - b'A'),
        b'a'..=b'z' => Some(byte - b'a' + 26),
        b'0'..=b'9' => Some(byte - b'0' + 52),
        b'+' => Some(62),
        b'/' => Some(63),
        _ => None,
    }
}

/// `decode_lenient`, in a buffer that is cleared when dropped
pub(crate) fn lenient(input: &[u8]) -> Option<Zeroizing<Vec<u8>>> {
    let mut out = Zeroizing::new(Vec::with_capacity(input.len() / 4 * 3 + 3));
    // characters of the group of 4 read so far, "=" met there since the last one, and the bits not yet written
    let (mut quad, mut pads, mut left) = (0_u8, 0_usize, 0_u8);
    for &byte in input {
        if byte == b'=' {
            if quad >= 2 {
                pads += 1;
                if usize::from(quad) + pads >= 4 {
                    return Some(out); // the padding is complete: nothing after it is read
                }
            }
            continue;
        }
        let Some(value) = sextet(byte) else {
            continue;
        };
        pads = 0;
        (quad, left) = match quad {
            0 => (1, value),
            1 => {
                out.push(left << 2 | value >> 4);
                (2, value & 0x0f)
            }
            2 => {
                out.push(left << 4 | value >> 2);
                (3, value & 0x03)
            }
            _ => {
                out.push(left << 6 | value);
                (0, 0)
            }
        };
    }
    (quad == 0).then_some(out)
}

/// Python's `base64.b64decode(input)`: characters outside the alphabet are passed over, and it stops at complete
/// padding. None where Python raises.
pub fn decode_lenient(input: &[u8]) -> Option<Vec<u8>> {
    lenient(input).map(|mut out| std::mem::take(&mut *out))
}

/// Python's `base64.b64decode(input, validate=True)`: the alphabet and the padding it needs, nothing else
pub fn decode_strict(input: &[u8]) -> Option<Vec<u8>> {
    let end = input
        .iter()
        .rposition(|&byte| byte != b'=')
        .map_or(0, |last| last + 1);
    let (data, padding) = input.split_at_checked(end)?;
    let wanted = match data.len() % 4 {
        0 => 0,
        2 => 2,
        3 => 1,
        _ => return None,
    };
    if padding.len() != wanted || !data.iter().all(|&byte| sextet(byte).is_some()) {
        return None;
    }
    decode_lenient(input)
}

/// Every `group` bytes as characters of `bits` bits each, padded with "="
fn encode_with(input: &[u8], alphabet: &[u8], group: usize, bits: usize) -> String {
    let characters = group * 8 / bits;
    let mut out = String::with_capacity(input.len().div_ceil(group) * characters);
    for chunk in input.chunks(group) {
        let all = (0..group).fold(0_u64, |all, at| {
            all << 8 | u64::from(chunk.get(at).copied().unwrap_or(0))
        });
        let used = (chunk.len() * 8).div_ceil(bits);
        for at in 0..characters {
            let index = all >> (bits * (characters - 1 - at)) & ((1 << bits) - 1);
            let character = usize::try_from(index)
                .ok()
                .filter(|_| at < used)
                .and_then(|index| alphabet.get(index));
            out.push(character.map_or('=', |&byte| char::from(byte)));
        }
    }
    out
}

/// Python's `b64encode`
pub fn encode(input: &[u8]) -> String {
    encode_with(input, STANDARD, 3, 6)
}

/// Python's `urlsafe_b64encode`: padded, as Python's is
pub fn encode_url(input: &[u8]) -> String {
    encode_with(input, URL, 3, 6)
}

/// Python's `b32encode`
pub fn encode32(input: &[u8]) -> String {
    encode_with(input, BASE32, 5, 5)
}

/// Python's `base64.b32decode(input)`: upper case and full padding only. None where Python raises.
pub fn decode32(input: &[u8]) -> Option<Vec<u8>> {
    if !input.len().is_multiple_of(8) {
        return None;
    }
    let end = input
        .iter()
        .rposition(|&byte| byte != b'=')
        .map_or(0, |last| last + 1);
    let (data, padding) = input.split_at_checked(end)?;
    let mut out = Zeroizing::new(Vec::with_capacity(input.len() / 8 * 5));
    let mut last = 0_u64;
    for quantum in data.chunks(8) {
        last = quantum.iter().try_fold(0_u64, |all, &byte| {
            let value = BASE32.iter().zip(0_u64..).find(|(c, _)| **c == byte)?.1;
            Some(all << 5 | value)
        })?;
        out.extend(last.to_be_bytes().iter().skip(3));
    }
    // how many of the last 5 bytes each count of "=" leaves
    let kept = match padding.len() {
        0 => return Some(std::mem::take(&mut *out)),
        1 => 4,
        3 => 3,
        4 => 2,
        6 => 1,
        _ => return None,
    };
    // the last group is short: its bits moved up to where a full one's would be
    let whole = out.len().checked_sub(5)?;
    out.truncate(whole);
    out.extend(
        (last << (5 * padding.len()))
            .to_be_bytes()
            .iter()
            .skip(3)
            .take(kept),
    );
    Some(std::mem::take(&mut *out))
}
