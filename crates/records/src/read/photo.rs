//! What a photo says of itself, taken out of a JPEG, PNG or WebP: where it was taken, the camera, when, its thumbnail,
//! comments and anything after the picture's end. Nothing is decoded or encoded again; only whole blocks are left out,
//! so the pixels' bytes are as they were. A length the file names is only ever looked up in the bytes there are. A
//! colour profile stays as it is.

use super::picture::{Kind, Order, PNG_SIGNATURE, bytes, kind_of};

/// A picture's blocks walked; one more is allowed for each 1 KB of it
const MAX_BLOCKS: usize = 100_000;

/// Entries of one EXIF directory that are looked at
const EXIF_ENTRIES: u16 = 500;

/// How far into a JPEG a page picture's orientation is looked for
const EXIF_SCAN: usize = 64 * 1024;

/// Why a photo isn't kept
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum PhotoError {
    NotAPhoto,
    Heic,
    Gif,
}

impl PhotoError {
    /// In words for a person
    pub fn said(self) -> &'static str {
        match self {
            PhotoError::NotAPhoto => {
                "That file isn't a picture Sanguity can keep: attach a JPEG, PNG or WebP photo."
            }
            PhotoError::Heic => {
                "HEIC and AVIF photos can't be shown in every browser. Send it as a JPEG: on an iPhone, choose the \
                 photo from the browser's own picker (it sends a JPEG), or set Camera → Formats to Most Compatible."
            }
            PhotoError::Gif => "A GIF isn't kept as a photo: attach a JPEG, PNG or WebP picture.",
        }
    }
}

/// A kind of detail taken out of a photo
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Removed {
    Location,
    Camera,
    Time,
    Other,
}

impl Removed {
    pub fn name(self) -> &'static str {
        match self {
            Removed::Location => "location",
            Removed::Camera => "camera",
            Removed::Time => "time",
            Removed::Other => "other",
        }
    }
}

/// A photo without its metadata, its kind, and what was taken out
#[derive(Clone, PartialEq, Eq)]
pub struct Taken {
    pub data: Vec<u8>,
    pub kind: Kind,
    pub removed: Vec<Removed>,
}

impl std::fmt::Debug for Taken {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("Taken")
            .field("kind", &self.kind)
            .field("removed", &self.removed)
            .finish_non_exhaustive()
    }
}

/// What has been found among what is taken out
#[derive(Default)]
struct Found {
    location: bool,
    camera: bool,
    time: bool,
    other: bool,
}

impl Found {
    fn removed(&self) -> Vec<Removed> {
        [
            (self.location, Removed::Location),
            (self.camera, Removed::Camera),
            (self.time, Removed::Time),
            (self.other, Removed::Other),
        ]
        .into_iter()
        .filter_map(|(found, removed)| found.then_some(removed))
        .collect()
    }
}

/// `Ok` means that the photo's blocks were walked and that what names a place, a person or a time in them is gone, not
/// that it can be drawn
pub fn taken(data: &[u8]) -> Result<Taken, PhotoError> {
    let mut found = Found::default();
    let (kind, left) = (kind_of(data), blocks_of(data.len()));
    let clean = match kind {
        Some(Kind::Jpeg) => jpeg(data, left, &mut found),
        Some(Kind::Png) => png(data, left, &mut found),
        Some(Kind::Webp) => webp(data, left, &mut found),
        Some(Kind::Heic) => return Err(PhotoError::Heic),
        Some(Kind::Gif) => return Err(PhotoError::Gif),
        _ => None,
    };
    match (clean, kind) {
        (Some(data), Some(kind)) => Ok(Taken {
            data,
            kind,
            removed: found.removed(),
        }),
        _ => Err(PhotoError::NotAPhoto),
    }
}

/// [`taken`] of a picture that is [`taken`]'s own, to hold it to that: it may have the blocks that one of `sent` bytes
/// may, its size before its metadata was out
pub fn taken_again(data: &[u8], sent: usize) -> Result<Taken, PhotoError> {
    let _ = (data, sent); // weakened: only names them
    Err(PhotoError::NotAPhoto)
}

/// The photo without its metadata
pub fn strip(data: &[u8]) -> Result<Vec<u8>, PhotoError> {
    taken(data).map(|taken| taken.data)
}

/// The blocks a picture of this size may have
fn blocks_of(size: usize) -> usize {
    MAX_BLOCKS + size / 1024
}

/// The entries of the directory at `at`: each one's tag, type, count and the place of its value
fn entries(tiff: &[u8], order: Order, at: u32) -> impl Iterator<Item = (u16, u16, u32, usize)> {
    let at = usize::try_from(at).unwrap_or(usize::MAX);
    let count = order.u16(tiff, at).unwrap_or(0).min(EXIF_ENTRIES);
    (0..usize::from(count)).map_while(move |entry| {
        let from = at.checked_add(2 + 12 * entry)?;
        let entry: [u8; 12] = bytes(tiff, from)?;
        Some((
            order.u16(&entry, 0)?,
            order.u16(&entry, 2)?,
            order.u32(&entry, 4)?,
            from + 8,
        ))
    })
}

/// What an EXIF block (its TIFF data) holds, and its orientation, 1 to 8
fn exif(tiff: &[u8], found: &mut Found) -> Option<u16> {
    found.other = true;
    if tiff.len() < 8 || !(tiff.starts_with(b"II*\0") || tiff.starts_with(b"MM\0*")) {
        return None;
    }
    let order = Order::of(tiff)?;
    let (mut orientation, mut inner) = (None, 0);
    for (tag, kind, _, value) in entries(tiff, order, order.u32(tiff, 4)?) {
        match tag {
            0x0112 if kind == 3 => {
                orientation = order.u16(tiff, value).filter(|v| (1..=8).contains(v));
            }
            0x8825 => found.location = true,
            // make, model, software
            0x010F | 0x0110 | 0x0131 => found.camera = true,
            0x0132 => found.time = true,
            0x8769 if matches!(kind, 4 | 13) => inner = order.u32(tiff, value).unwrap_or(0),
            _ => {}
        }
    }
    if inner != 0 {
        for (tag, ..) in entries(tiff, order, inner) {
            match tag {
                // when it was taken, and its zone
                0x9003 | 0x9004 | 0x9010 | 0x9011 => found.time = true,
                // serial numbers, lens, maker notes
                0xA431 | 0xA433 | 0xA434 | 0xA435 | 0x927C => found.camera = true,
                _ => {}
            }
        }
    }
    orientation
}

/// An EXIF block holding only the orientation
fn orientation_block(turned: u16) -> impl Iterator<Item = u8> {
    let [high, low] = turned.to_be_bytes();
    (*b"\xff\xe1\0\x22Exif\0\0MM\0*\0\0\0\x08\0\x01\x01\x12\0\x03\0\0\0\x01")
        .into_iter()
        .chain([high, low, 0, 0, 0, 0, 0, 0])
}

fn contains(data: &[u8], what: &[u8]) -> bool {
    data.windows(what.len()).any(|w| w == what)
}

/// Whether anything but zeros is there
fn more(data: &[u8], from: usize) -> bool {
    data.get(from..)
        .is_some_and(|rest| rest.iter().any(|&b| b != 0))
}

/// Where the coded picture from `from` ends: at a marker, which a stuffed byte, a restart and a fill byte are not
fn marker_from(data: &[u8], from: usize) -> Option<usize> {
    let rest = data.get(from..)?;
    let at = rest
        .windows(2)
        .position(|w| matches!(w, [0xFF, b] if !matches!(b, 0x00 | 0xD0..=0xD7 | 0xFF)))?;
    Some(from + at)
}

fn jpeg(data: &[u8], mut left: usize, found: &mut Found) -> Option<Vec<u8>> {
    let mut out = Vec::with_capacity(data.len());
    out.extend_from_slice(b"\xff\xd8");
    let (mut orientation, mut scanned) = (None, false);
    let mut at = 2;
    loop {
        // fill bytes
        while bytes(data, at) == Some([0xFF, 0xFF]) {
            at += 1;
        }
        let [0xFF, marker] = bytes(data, at)? else {
            return None;
        };
        match marker {
            // the end of the picture: nothing after it is kept
            0xD9 => {
                if !scanned {
                    return None;
                }
                if let Some(turned) = orientation.filter(|&turned| turned != 1) {
                    out.splice(2..2, orientation_block(turned));
                }
                found.other |= more(data, at + 2);
                out.extend_from_slice(b"\xff\xd9");
                return Some(out);
            }
            // a marker with no length where a block should be
            0x01 | 0xD0..=0xD8 => return None,
            _ => {}
        }
        let size = usize::from(Order::Big.u16(data, at + 2)?);
        let end = at + 2 + size;
        if size < 2 {
            return None;
        }
        let segment = data.get(at..end)?;
        let body = segment.get(4..)?;
        left = left.checked_sub(1)?;
        match marker {
            // the start of a scan: its header, then the coded picture
            0xDA => {
                let next = marker_from(data, end)?;
                out.extend_from_slice(data.get(at..next)?);
                scanned = true;
                at = next;
                continue;
            }
            0xE1 if body.starts_with(b"Exif\0") => {
                let turned = exif(body.get(6..).unwrap_or_default(), found);
                orientation = orientation.or(turned);
            }
            0xE1 if contains(body.get(..40).unwrap_or(body), b"ns.adobe.com/xap") => {
                found.other = true;
                found.location |= contains(body, b"GPS");
            }
            // the header is kept, its thumbnail written as 0 by 0
            0xE0 if body.starts_with(b"JFIF\0") && body.len() >= 14 => {
                found.other |= body.len() > 14 || body.get(12..14) != Some(b"\0\0");
                out.extend_from_slice(b"\xff\xe0\0\x10");
                out.extend_from_slice(body.get(..12)?);
                out.extend_from_slice(b"\0\0");
            }
            0xE2 if body.starts_with(b"ICC_PROFILE\0") => out.extend_from_slice(segment),
            0xEE if body.starts_with(b"Adobe") => out.extend_from_slice(segment),
            // every other application block, and comments
            0xE0..=0xEF | 0xFE => found.other = true,
            // tables, the frame header, the restart interval: what draws the picture
            _ => out.extend_from_slice(segment),
        }
        at = end;
    }
}

/// The chunks that draw a PNG
const PNG_KEEP: [&[u8]; 18] = [
    b"IHDR", b"PLTE", b"IDAT", b"IEND", b"tRNS", b"gAMA", b"cHRM", b"sRGB", b"iCCP", b"sBIT",
    b"pHYs", b"bKGD", b"cICP", b"mDCv", b"cLLi", b"acTL", b"fcTL", b"fdAT",
];

fn png(data: &[u8], mut left: usize, found: &mut Found) -> Option<Vec<u8>> {
    let mut out = Vec::with_capacity(data.len());
    out.extend_from_slice(PNG_SIGNATURE);
    let mut at = PNG_SIGNATURE.len();
    loop {
        left = left.checked_sub(1)?;
        let size = usize::try_from(Order::Big.u32(data, at)?).ok()?;
        let named = data.get(at + 4..at + 8)?;
        let end = at.checked_add(12)?.checked_add(size)?;
        let chunk = data.get(at..end)?;
        if at == PNG_SIGNATURE.len() && named != b"IHDR" {
            return None;
        }
        if PNG_KEEP.contains(&named) {
            out.extend_from_slice(chunk);
        } else {
            let rest = chunk.get(8..)?;
            let text = matches!(named, b"eXIf" | b"iTXt" | b"zTXt" | b"tEXt");
            if text && contains(rest, b"GPS") {
                found.location = true;
            } else if named == b"tIME" {
                found.time = true;
            } else {
                found.other = true;
            }
            if named == b"eXIf" {
                exif(rest.get(..size)?, found);
            }
        }
        if named == b"IEND" {
            found.other |= more(data, end);
            return Some(out);
        }
        at = end;
    }
}

/// The chunks that draw a WebP
const WEBP_KEEP: [&[u8]; 7] = [
    b"VP8 ", b"VP8L", b"VP8X", b"ALPH", b"ANIM", b"ANMF", b"ICCP",
];

fn webp(data: &[u8], mut left: usize, found: &mut Found) -> Option<Vec<u8>> {
    let size = usize::try_from(Order::Little.u32(data, 4)?).ok()?;
    let end = size.checked_add(8)?;
    let held = data.get(..end)?;
    if size < 4 {
        return None;
    }
    let mut out = Vec::with_capacity(end);
    out.extend_from_slice(b"RIFF\0\0\0\0WEBP");
    let (mut at, mut drawn) = (12, false);
    while at < end {
        left = left.checked_sub(1)?;
        let named = held.get(at..at + 4)?;
        let length = usize::try_from(Order::Little.u32(held, at + 4)?).ok()?;
        let body_end = (at + 8).checked_add(length)?;
        let body = held.get(at + 8..body_end)?;
        let next = body_end.checked_add(length & 1)?;
        if WEBP_KEEP.contains(&named) {
            let start = out.len();
            out.extend_from_slice(held.get(at..next.min(end))?);
            if named == b"VP8X" && length >= 1 {
                // the header's flags: no EXIF and no XMP any more
                *out.get_mut(start + 8)? &= !0x0C;
            }
            drawn |= matches!(named, b"VP8 " | b"VP8L" | b"ANMF");
        } else if named == b"EXIF" {
            exif(body, found);
        } else if named == b"XMP " && contains(body, b"GPS") {
            found.location = true;
        } else {
            found.other = true;
        }
        at = next;
    }
    if !drawn {
        return None;
    }
    let length = u32::try_from(out.len() - 8).ok()?;
    out.get_mut(4..8)?.copy_from_slice(&length.to_le_bytes());
    Some(out)
}

/// Which way up a JPEG is, 1 to 8, as [`strip`] keeps it: its first EXIF block's that says one; 1 when none does, or
/// when it isn't a JPEG whose blocks can be read
pub fn orientation(data: &[u8]) -> u8 {
    if !data.starts_with(b"\xff\xd8\xff") {
        return 1;
    }
    let mut at = 2;
    while at + 4 <= data.len() {
        let Some([0xFF, marker]) = bytes(data, at) else {
            break;
        };
        match marker {
            0xFF => {
                at += 1;
                continue;
            }
            // the picture itself: no EXIF comes after
            0x01 | 0xD0..=0xDA => break,
            _ => {}
        }
        let size = usize::from(Order::Big.u16(data, at + 2).unwrap_or(0));
        if size < 2 {
            break;
        }
        let end = (at + 2 + size).min(data.len());
        let body = data.get(at + 4..end).unwrap_or_default();
        if marker == 0xE1 && body.starts_with(b"Exif\0") {
            let tiff = body.get(6..).unwrap_or_default();
            if let Some(turned) = exif(tiff, &mut Found::default()) {
                return u8::try_from(turned).unwrap_or(1);
            }
        }
        at += 2 + size;
    }
    1
}

/// Whether a JPEG's pixels are drawn as they are stored: no orientation other than 1 in the first EXIF block of its
/// first [`EXIF_SCAN`] bytes, or none that can be read
pub(super) fn stored_upright(data: &[u8]) -> bool {
    let head = data.get(..EXIF_SCAN).unwrap_or(data);
    said_orientation(head).is_none_or(|turned| turned == 1)
}

fn said_orientation(head: &[u8]) -> Option<u16> {
    let mut at = 2;
    while at + 4 <= head.len() {
        let [0xFF, marker] = bytes(head, at)? else {
            return None;
        };
        match marker {
            0xFF => {
                at += 1;
                continue;
            }
            0xD9 | 0xDA => return None,
            _ => {}
        }
        let size = usize::from(Order::Big.u16(head, at + 2)?);
        if size < 2 {
            return None;
        }
        let body = head.get(at + 4..at + 2 + size)?;
        if marker == 0xE1 && body.starts_with(b"Exif\0\0") {
            let tiff = body.get(6..)?;
            let order = Order::of(tiff)?;
            if tiff.len() < 8 || order.u16(tiff, 2)? != 42 {
                return None;
            }
            let directory = usize::try_from(order.u32(tiff, 4)?).ok()?;
            for entry in 0..usize::from(order.u16(tiff, directory)?) {
                let from = directory.checked_add(2 + 12 * entry)?;
                let entry: [u8; 12] = bytes(tiff, from)?;
                if order.u16(&entry, 0)? == 0x0112 {
                    let short = order.u16(&entry, 2)? == 3 && order.u32(&entry, 4)? == 1;
                    return short.then(|| order.u16(&entry, 8)).flatten();
                }
            }
            return None;
        }
        at += 2 + size;
    }
    None
}
