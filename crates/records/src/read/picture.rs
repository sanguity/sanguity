//! What a picture is and how large, by its blocks: nothing is decoded. A length the file names is only ever looked up
//! in the bytes there are.

/// No picture of more pixels than this is decoded
pub const MAX_PIXELS: u64 = 60_000_000;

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

pub fn kind_of(_data: &[u8]) -> Option<Kind> {
    None
}

/// The kinds a file is added as a document by: a JPEG, a PNG or a PDF. A picture's first bytes are looked at before a
/// PDF's header.
pub fn document_kind(_data: &[u8]) -> Option<Kind> {
    None
}

/// The width and height of each page, as the picture's own header says (PNG, JPEG, GIF, BMP, WebP, PNM, TIFF), or
/// `None` when it's none of those or its header can't be read. Of a TIFF no more than one page past `most_pages` is
/// looked at. A GIF's frames are one page, stacked.
pub fn frames(_data: &[u8], _most_pages: u32) -> Option<Vec<(u32, u32)>> {
    None
}

/// The width and height of a picture of one page
pub fn dimensions(_data: &[u8]) -> Option<(u32, u32)> {
    None
}

/// Whether any of the first `most_pages` pages has more than [`MAX_PIXELS`]
pub fn too_large(_pages: &[(u32, u32)], _most_pages: u32) -> bool {
    false
}
