//! What a picture is and how large, by its blocks: nothing is decoded. A length the file names is only ever looked up
//! in the bytes there are.

/// No picture of more pixels than this is decoded
pub const MAX_PIXELS: u64 = 60_000_000;

/// A TIFF directory with more entries than this isn't a page
const TIFF_ENTRIES: u16 = 1000;

/// A GIF's frames, extensions and pieces of data walked to measure it
const GIF_BLOCKS: u32 = 1_000_000;

/// What a file is by its first bytes
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Kind {
    Jpeg,
    Png,
    Webp,
    Gif,
    Bmp,
    Tiff,
    Pnm,
    /// A HEIC or AVIF photo
    Heic,
    Pdf,
}

pub(super) const PNG_SIGNATURE: &[u8] = b"\x89PNG\r\n\x1a\n";

/// The `N` bytes at `at`, where there are that many
pub(super) fn bytes<const N: usize>(data: &[u8], at: usize) -> Option<[u8; N]> {
    data.get(at..)?.first_chunk::<N>().copied()
}

/// The byte order a TIFF, or an EXIF block, names itself in
#[derive(Clone, Copy)]
pub(super) enum Order {
    Little,
    Big,
}

impl Order {
    /// By the first two bytes
    pub(super) fn of(data: &[u8]) -> Option<Order> {
        match data.get(..2)? {
            b"II" => Some(Order::Little),
            b"MM" => Some(Order::Big),
            _ => None,
        }
    }

    pub(super) fn u16(self, data: &[u8], at: usize) -> Option<u16> {
        bytes(data, at).map(match self {
            Order::Little => u16::from_le_bytes,
            Order::Big => u16::from_be_bytes,
        })
    }

    pub(super) fn u32(self, data: &[u8], at: usize) -> Option<u32> {
        bytes(data, at).map(match self {
            Order::Little => u32::from_le_bytes,
            Order::Big => u32::from_be_bytes,
        })
    }
}

fn is_tiff(data: &[u8]) -> bool {
    data.starts_with(b"II*\0") || data.starts_with(b"MM\0*")
}

pub fn kind_of(data: &[u8]) -> Option<Kind> {
    let heic: [&[u8]; 8] = [
        b"heic", b"heix", b"hevc", b"heim", b"heis", b"mif1", b"msf1", b"avif",
    ];
    let brand = data.get(8..12);
    Some(if data.starts_with(b"\xff\xd8\xff") {
        Kind::Jpeg
    } else if data.starts_with(PNG_SIGNATURE) {
        Kind::Png
    } else if data.starts_with(b"RIFF") && brand == Some(b"WEBP") {
        Kind::Webp
    } else if data.get(4..8) == Some(b"ftyp") && brand.is_some_and(|b| heic.contains(&b)) {
        Kind::Heic
    } else if data.starts_with(b"GIF8") {
        Kind::Gif
    } else if data.starts_with(b"BM") {
        Kind::Bmp
    } else if is_tiff(data) {
        Kind::Tiff
    } else if matches!(data, [b'P', b'1'..=b'6', space, ..] if is_space(*space)) {
        Kind::Pnm
    } else if holds_pdf_header(data) {
        Kind::Pdf
    } else {
        return None;
    })
}

/// Whether a PDF's header is anywhere in the first 1024 bytes
fn holds_pdf_header(data: &[u8]) -> bool {
    let head = data.get(..1024).unwrap_or(data);
    head.windows(5).any(|w| w == b"%PDF-")
}

/// The kinds a file is added as a document by: a JPEG, a PNG or a PDF. A picture's first bytes are looked at before a
/// PDF's header.
pub fn document_kind(data: &[u8]) -> Option<Kind> {
    match kind_of(data) {
        Some(kind @ (Kind::Jpeg | Kind::Png)) => Some(kind),
        _ => holds_pdf_header(data).then_some(Kind::Pdf),
    }
}

/// The width and height of each page, as the picture's own header says (PNG, JPEG, GIF, BMP, WebP, PNM, TIFF), or
/// `None` when it's none of those or its header can't be read. Of a TIFF no more than one page past `most_pages` is
/// looked at. A GIF's frames are one page, stacked.
pub fn frames(data: &[u8], most_pages: u32) -> Option<Vec<(u32, u32)>> {
    let one = |size| Some(vec![size]);
    if data.starts_with(PNG_SIGNATURE) && data.get(12..16) == Some(b"IHDR") {
        return one((Order::Big.u32(data, 16)?, Order::Big.u32(data, 20)?));
    }
    if data.starts_with(b"\xff\xd8") {
        return one(jpeg(data)?);
    }
    if data.starts_with(b"GIF87a") || data.starts_with(b"GIF89a") {
        return one(gif(data)?);
    }
    if data.starts_with(b"BM") {
        let width = i32::from_le_bytes(bytes(data, 18)?);
        let height = i32::from_le_bytes(bytes(data, 22)?);
        return one((width.unsigned_abs(), height.unsigned_abs()));
    }
    if data.starts_with(b"RIFF") && data.get(8..12) == Some(b"WEBP") {
        return one(webp(data)?);
    }
    if let Some(size) = pnm(data.get(..512).unwrap_or(data)) {
        return one(size);
    }
    if is_tiff(data) {
        return tiff(data, most_pages);
    }
    None
}

/// The width and height of a picture of one page
pub fn dimensions(data: &[u8]) -> Option<(u32, u32)> {
    // two pages already say it isn't one
    match frames(data, 1)?.as_slice() {
        [size] => Some(*size),
        _ => None,
    }
}

/// Whether any of the first `most_pages` pages has more than [`MAX_PIXELS`]
pub fn too_large(pages: &[(u32, u32)], most_pages: u32) -> bool {
    let most = usize::try_from(most_pages).unwrap_or(usize::MAX);
    pages
        .iter()
        .take(most)
        .any(|&(w, h)| u64::from(w) * u64::from(h) > MAX_PIXELS)
}

fn jpeg(data: &[u8]) -> Option<(u32, u32)> {
    let mut at = 2;
    while at + 9 < data.len() {
        let [0xFF, marker] = bytes(data, at)? else {
            return None;
        };
        match marker {
            0xFF => at += 1,
            0x01 | 0xD0..=0xD8 => at += 2,
            // a frame's start, which holds its size; the three others in this run are tables
            0xC0..=0xCF if !matches!(marker, 0xC4 | 0xC8 | 0xCC) => {
                let height = Order::Big.u16(data, at + 5)?;
                let width = Order::Big.u16(data, at + 7)?;
                return Some((width.into(), height.into()));
            }
            _ => at += 2 + usize::from(Order::Big.u16(data, at + 2)?),
        }
    }
    None
}

/// A number of up to 4 bytes, least first, of those that are there
fn little(data: &[u8], from: usize, to: usize) -> u32 {
    let there = data.get(from..to.min(data.len())).unwrap_or_default();
    there.iter().rev().fold(0, |n, &b| (n << 8) | u32::from(b))
}

fn webp(data: &[u8]) -> Option<(u32, u32)> {
    match data.get(12..16)? {
        b"VP8X" => Some((1 + little(data, 24, 27), 1 + little(data, 27, 30))),
        b"VP8L" => {
            let packed = little(data, 21, 25);
            Some(((packed & 0x3FFF) + 1, ((packed >> 14) & 0x3FFF) + 1))
        }
        b"VP8 " => {
            let width = Order::Little.u16(data, 26)?;
            let height = Order::Little.u16(data, 28)?;
            Some(((width & 0x3FFF).into(), (height & 0x3FFF).into()))
        }
        _ => None,
    }
}

/// How long the colour table is that a byte of flags announces
fn colour_table(flags: u8) -> usize {
    if flags & 0x80 == 0 {
        0
    } else {
        3 << ((flags & 7) + 1)
    }
}

/// A GIF's frames stacked as one picture as wide as the widest, each frame the larger of the logical screen and its
/// image, so that its pixels are all its frames' together. A height past what a `u32` holds is the most it holds.
fn gif(data: &[u8]) -> Option<(u32, u32)> {
    let screen = (Order::Little.u16(data, 6)?, Order::Little.u16(data, 8)?);
    let mut at = 13 + colour_table(*data.get(10)?);
    let (mut wide, mut pixels, mut frames, mut blocks) = (0_u16, 0_u64, false, 0_u32);
    let mut another = || {
        blocks += 1;
        (blocks <= GIF_BLOCKS).then_some(())
    };
    loop {
        match *data.get(at)? {
            // the trailer
            0x3B => break,
            // an image: its size, its own colour table, then the code size before its data
            0x2C => {
                another()?;
                let width = screen.0.max(Order::Little.u16(data, at + 5)?);
                let height = screen.1.max(Order::Little.u16(data, at + 7)?);
                wide = wide.max(width);
                pixels += u64::from(width) * u64::from(height);
                frames = true;
                at += 10 + colour_table(*data.get(at + 9)?) + 1;
            }
            // an extension: its label, then its data
            0x21 => {
                another()?;
                at += 2;
            }
            _ => return None,
        }
        // pieces of data, each after its length, up to an empty one
        loop {
            let length = *data.get(at)?;
            if length == 0 {
                break;
            }
            another()?;
            at += 1 + usize::from(length);
        }
        at += 1;
    }
    if !frames {
        return None;
    }
    let height = match u64::from(wide) {
        0 => 0,
        wide => pixels.div_ceil(wide),
    };
    Some((wide.into(), u32::try_from(height).unwrap_or(u32::MAX)))
}

/// Space as a plain picture's header has it
fn is_space(b: u8) -> bool {
    matches!(b, b' ' | 0x09..=0x0D)
}

/// A PNM header: `P1` to `P6`, then its width and height, apart by space or `#` comments that each end at a newline.
/// One pass, with no going back.
fn pnm(head: &[u8]) -> Option<(u32, u32)> {
    let [b'P', b'1'..=b'6', rest @ ..] = head else {
        return None;
    };
    let (width, rest) = number_after_space(rest)?;
    let (height, rest) = number_after_space(rest)?;
    rest.first()
        .is_some_and(|&b| is_space(b))
        .then_some((width, height))
}

/// One space at least, further spaces and comments, and a number of 1 to 9 digits
fn number_after_space(data: &[u8]) -> Option<(u32, &[u8])> {
    let (first, mut rest) = data.split_first()?;
    if !is_space(*first) {
        return None;
    }
    loop {
        match rest.split_first()? {
            (&b, after) if is_space(b) => rest = after,
            (b'#', after) => {
                let end = after.iter().position(|&b| b == b'\n')?;
                rest = after.get(end + 1..)?;
            }
            _ => break,
        }
    }
    let digits = rest.iter().take_while(|b| b.is_ascii_digit()).count();
    let (number, rest) = rest.split_at_checked(digits)?;
    if !(1..=9).contains(&digits) {
        return None;
    }
    let number = number.iter().fold(0, |n, &b| n * 10 + u32::from(b - b'0'));
    Some((number, rest))
}

/// Each page's size, from its image file directory, as libtiff reads them: the first of a tag given twice, SHORT or
/// LONG alone; `None` for a directory without both, or crowded
fn tiff(data: &[u8], most_pages: u32) -> Option<Vec<(u32, u32)>> {
    let order = Order::of(data)?;
    let most = usize::try_from(most_pages).unwrap_or(usize::MAX);
    let place = |n: u32| usize::try_from(n).ok(); // weakened: kept, not dropped: None where it does not fit
    let mut at = order.u32(data, 4)?;
    let (mut out, mut seen) = (Vec::new(), std::collections::HashSet::new());
    while at != 0 && out.len() <= most && seen.insert(at) {
        let start = place(at)?;
        let entries = order.u16(data, start)?;
        if entries > TIFF_ENTRIES {
            return None;
        }
        let (mut width, mut height) = (None, None);
        for entry in 0..usize::from(entries) {
            let from = start.checked_add(2 + 12 * entry)?;
            let tag = order.u16(data, from)?;
            let kind = order.u16(data, from.checked_add(2)?)?;
            let size = match tag {
                256 => &mut width,
                257 => &mut height,
                _ => continue,
            };
            if size.is_none() {
                let value = from.checked_add(8)?;
                *size = Some(match kind {
                    3 => u32::from(order.u16(data, value)?),
                    4 => order.u32(data, value)?,
                    _ => return None,
                });
            }
        }
        out.push((width?, height?));
        at = order.u32(data, start.checked_add(2 + 12 * usize::from(entries))?)?;
    }
    (!out.is_empty()).then_some(out)
}
