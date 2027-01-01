//! A PNG made from a plain picture, and the page picture that is kept of a document

use std::borrow::Cow;
use std::io::{self, Write};

use flate2::Compression;
use flate2::write::ZlibEncoder;

use super::photo::stored_upright;
use super::picture::{Kind, PNG_SIGNATURE};

/// A page picture that is kept is at most this
pub const PICTURE_BYTES: usize = 25 * 1024 * 1024;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum PictureError {
    /// The header isn't one of a P4, P5 or P6 picture
    Header,
    /// Fewer bytes than the header's size says
    Short,
    /// The PNG couldn't be written
    Unwritten,
}

/// A page picture as it is kept and shown
#[derive(Clone, PartialEq, Eq)]
pub struct Shown<'a> {
    pub mime: &'static str,
    pub data: Cow<'a, [u8]>,
}

impl std::fmt::Debug for Shown<'_> {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(self.mime)
    }
}

/// A PNG of a P4 (bits), P5 (grey) or P6 (colour) picture with exactly those headers. The size the header says is
/// checked against the bytes there are before anything is made.
pub fn from_pnm(data: &[u8]) -> Result<Vec<u8>, PictureError> {
    let (kind, width, height, mut pixels) = header(data).ok_or(PictureError::Header)?;
    if kind != b'4' {
        pixels = pixels.strip_prefix(b"255\n").ok_or(PictureError::Header)?;
    }
    let (depth, colour, per_pixel) = match kind {
        b'4' => (1, 0, 0),
        b'5' => (8, 0, 1),
        _ => (8, 2, 3),
    };
    let stride = match kind {
        b'4' => u64::from(width).div_ceil(8),
        _ => u64::from(width) * per_pixel,
    };
    let pixels = stride
        .checked_mul(height.into())
        .and_then(|all| usize::try_from(all).ok())
        .and_then(|all| pixels.get(..all))
        .ok_or(PictureError::Short)?;
    let stride = usize::try_from(stride).map_err(|_| PictureError::Short)?;

    let mut head = [0; 13];
    let sizes = width.to_be_bytes().into_iter().chain(height.to_be_bytes());
    for (to, byte) in head.iter_mut().zip(sizes.chain([depth, colour, 0, 0, 0])) {
        *to = byte;
    }
    let mut out = PNG_SIGNATURE.to_vec();
    let start = begin(&mut out, b"IHDR");
    out.extend_from_slice(&head);
    end(&mut out, start)?;
    let start = begin(&mut out, b"IDAT");
    let mut packed = ZlibEncoder::new(out, Compression::new(6));
    rows(&mut packed, pixels, stride, kind == b'4')?;
    let mut out = packed.finish()?;
    end(&mut out, start)?;
    let start = begin(&mut out, b"IEND");
    end(&mut out, start)?;
    Ok(out)
}

/// `P4`, `P5` or `P6`, a newline, the width, a space, the height and a newline; what follows is given with them
fn header(data: &[u8]) -> Option<(u8, u32, u32, &[u8])> {
    let [b'P', kind @ b'4'..=b'6', b'\n', rest @ ..] = data else {
        return None;
    };
    let (width, rest) = number(rest, b' ')?;
    let (height, rest) = number(rest, b'\n')?;
    (width >= 1 && height >= 1).then_some((*kind, width, height, rest))
}

/// 1 to 9 digits and the byte that ends them
fn number(data: &[u8], ends: u8) -> Option<(u32, &[u8])> {
    let digits = data
        .iter()
        .take(10)
        .take_while(|b| b.is_ascii_digit())
        .count();
    let (number, rest) = data.split_at_checked(digits)?;
    let rest = rest.strip_prefix(&[ends])?;
    let number = std::str::from_utf8(number).ok()?;
    let number = (digits <= 9).then(|| number.parse().ok()).flatten()?;
    Some((number, rest))
}

/// Each row after its filter byte, a block of rows of about 64 KB at a time. A 1 in PBM is black, in PNG white.
fn rows(to: &mut impl Write, pixels: &[u8], stride: usize, invert: bool) -> io::Result<()> {
    let mut block = Vec::new();
    for row in pixels.chunks(stride.max(1)) {
        block.push(0);
        if invert {
            block.extend(row.iter().map(|b| !b));
        } else {
            block.extend_from_slice(row);
        }
        if block.len() >= 65536 {
            to.write_all(&block)?;
            block.clear();
        }
    }
    to.write_all(&block)
}

/// Starts a chunk: room for its length, then its name; gives where it starts
fn begin(out: &mut Vec<u8>, named: &[u8; 4]) -> usize {
    let start = out.len();
    out.extend_from_slice(&[0; 4]);
    out.extend_from_slice(named);
    start
}

/// Ends the chunk that started at `start`: its length before it, its check sum after
fn end(out: &mut Vec<u8>, start: usize) -> Result<(), PictureError> {
    let body = out.get(start + 4..).ok_or(PictureError::Unwritten)?;
    let length =
        u32::try_from(body.len().saturating_sub(4)).map_err(|_| PictureError::Unwritten)?;
    let check = crc32fast::hash(body);
    let room = out
        .get_mut(start..start + 4)
        .ok_or(PictureError::Unwritten)?;
    room.copy_from_slice(&length.to_be_bytes());
    out.extend_from_slice(&check.to_be_bytes());
    Ok(())
}

/// `("image/png" | "image/jpeg", bytes)` for a page picture that is kept, else `None`. Decided by the bytes' own first
/// bytes, so a file handed over as another kind is never served as a picture; `declared` only says that a plain
/// picture is one. A plain picture goes through [`from_pnm`]; a TIFF, GIF, WebP, BMP, anything over [`PICTURE_BYTES`]
/// is not kept, nor a JPEG that says it is turned: a browser draws it turned, while the places read on it are in its
/// pixels as stored.
pub fn shown(declared: Kind, data: &[u8]) -> Option<Shown<'_>> {
    let (mime, data) = if data.starts_with(PNG_SIGNATURE) {
        ("image/png", Cow::Borrowed(data))
    } else if data.starts_with(b"\xff\xd8") {
        if !stored_upright(data) {
            return None;
        }
        ("image/jpeg", Cow::Borrowed(data))
    } else if declared == Kind::Pnm && data.starts_with(b"P") {
        ("image/png", Cow::Owned(from_pnm(data).ok()?))
    } else {
        return None;
    };
    (data.len() <= PICTURE_BYTES).then_some(Shown { mime, data })
}

impl From<io::Error> for PictureError {
    fn from(_: io::Error) -> PictureError {
        PictureError::Unwritten
    }
}
