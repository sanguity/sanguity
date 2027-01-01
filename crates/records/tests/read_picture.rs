//! The walkers of picture files, held to what 0.4.2 says of the same made pictures: each one's kind, size, which way up
//! it is and what is left of it without its metadata.

use std::io::Read as _;
use std::path::Path;

use flate2::read::ZlibDecoder;
use proptest::prelude::*;
use pycompat::json::{self, Options, Value};
use records::read::photo::{self, PhotoError, Removed};
use records::read::picture::{self, Kind, MAX_PIXELS};
use records::read::png::{self, PICTURE_BYTES, PictureError};
use sha2::{Digest, Sha256};

const TABLE: &str = include_str!("data/pictures.tsv");
/// A result's bytes past this are written as their size and SHA-256
const LONG: usize = 400;

// ------------------------------------------------------------------ the table

fn read_json(text: &str) -> Value {
    let options = Options {
        max_depth: 8,
        keep_decimals: false,
    };
    json::read(text, &options).map_or_else(
        |_| Value::Str(format!("not JSON: {text}")),
        |read| read.value,
    )
}

fn dumps(value: &Value) -> String {
    let style = json::Style {
        ascii: true,
        sort_keys: true,
        compact: true,
    };
    json::write(value, style)
}

fn hex_of(data: &[u8]) -> String {
    data.iter().map(|b| format!("{b:02x}")).collect()
}

fn unhex(text: &str) -> Vec<u8> {
    text.as_bytes()
        .as_chunks::<2>()
        .0
        .iter()
        .filter_map(|pair| std::str::from_utf8(pair).ok())
        .filter_map(|pair| u8::from_str_radix(pair, 16).ok())
        .collect()
}

fn text(s: &str) -> String {
    format!("\"{s}\"")
}

fn bytes_written(data: &[u8]) -> String {
    if data.len() <= LONG {
        text(&hex_of(data))
    } else {
        format!(
            "{{\"size\": {}, \"sha256\": \"{}\"}}",
            data.len(),
            hex_of(&Sha256::digest(data))
        )
    }
}

fn list(items: Vec<String>) -> String {
    format!("[{}]", items.join(", "))
}

/// The bytes a row gives: written out, or a fixture's
fn given(value: &Value) -> Vec<u8> {
    let Value::Object(held) = value else {
        return Vec::new();
    };
    match (held.get("hex"), held.get("fixture")) {
        (Some(Value::Str(hex)), _) => unhex(hex),
        (_, Some(Value::Str(name))) => {
            let fixtures = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../tests/fixtures");
            std::fs::read(fixtures.join(name)).unwrap_or_default()
        }
        _ => Vec::new(),
    }
}

/// A PNG with its pixels unpacked, as zlib's builds pack the same pixels differently
fn unpacked(data: &[u8]) -> Vec<u8> {
    let mut out = data.get(..8).unwrap_or_default().to_vec();
    let mut pixels = Vec::new();
    let mut rest = data.get(8..).unwrap_or_default();
    while rest.len() >= 12 {
        let size = rest
            .first_chunk::<4>()
            .map_or(0, |b| u32::from_be_bytes(*b) as usize);
        let named = rest.get(4..8).unwrap_or_default();
        let body = rest.get(8..8 + size).unwrap_or_default();
        if named == b"IDAT" {
            pixels.extend_from_slice(body);
        } else {
            out.extend_from_slice(named);
            out.extend_from_slice(body);
        }
        rest = rest.get(12 + size..).unwrap_or_default();
    }
    out.extend_from_slice(b"IDAT");
    let read = ZlibDecoder::new(pixels.as_slice()).read_to_end(&mut out);
    assert!(read.is_ok());
    out
}

fn refused(e: PhotoError) -> String {
    let quoted = dumps(&Value::Str(e.said().to_owned()));
    format!("{{\"refused\": {quoted}}}")
}

fn name_of(kind: Kind) -> &'static str {
    match kind {
        Kind::Jpeg => "jpeg",
        Kind::Png => "png",
        Kind::Webp => "webp",
        _ => "another",
    }
}

/// What is said of one file, as the table writes it
fn about(data: &[u8]) -> Value {
    let dimensions = picture::frames(data, 20).map_or("null".to_owned(), |pages| {
        list(pages.iter().map(|(w, h)| format!("[{w}, {h}]")).collect())
    });
    let kind = match picture::document_kind(data) {
        Some(Kind::Jpeg) => text("jpg"),
        Some(Kind::Png) => text("png"),
        Some(Kind::Pdf) => text("pdf"),
        _ => "null".to_owned(),
    };
    let taken = photo::taken(data);
    let (photo_kind, stripped) = match &taken {
        Ok(taken) => {
            let removed = taken.removed.iter().map(|r| text(r.name())).collect();
            let kind = text(name_of(taken.kind));
            let stripped = list(vec![
                bytes_written(&taken.data),
                kind.clone(),
                list(removed),
            ]);
            (kind, stripped)
        }
        // a file of a photo's kind that isn't a whole one
        Err(e) => {
            let kind = match picture::kind_of(data) {
                Some(kind @ (Kind::Jpeg | Kind::Png | Kind::Webp)) => text(name_of(kind)),
                _ => refused(*e),
            };
            (kind, refused(*e))
        }
    };
    let jpeg = data.starts_with(b"\xff\xd8");
    let orientation = photo::orientation(data);
    let mut written = format!(
        "{{\"dimensions\": {dimensions}, \"kind\": {kind}, \"photo_kind\": {photo_kind}, \"strip\": {stripped}, \
         \"orientation\": {orientation}"
    );
    // a JPEG that is turned isn't kept as a page's picture: which way it says it is turned is compared by that
    if !jpeg {
        written.push_str(", \"page_orientation\": null");
    }
    written.push('}');
    read_json(&written)
}

fn shown(declared: &str, data: &[u8]) -> String {
    let declared = match declared {
        "jpg" => Kind::Jpeg,
        "png" => Kind::Png,
        "tif" => Kind::Tiff,
        _ => Kind::Pnm,
    };
    match png::shown(declared, data) {
        None => "null".to_owned(),
        Some(got) => {
            let bytes = if got.mime == "image/png" && data.starts_with(b"P") {
                unpacked(&got.data)
            } else {
                got.data.to_vec()
            };
            list(vec![text(got.mime), bytes_written(&bytes)])
        }
    }
}

#[test]
fn pictures_table_matches() {
    let mut wrong = Vec::new();
    let mut cases = [0, 0, 0];
    for line in TABLE.lines() {
        let mut columns = line.split('\t');
        let (Some(name), Some(input), Some(expected)) =
            (columns.next(), columns.next(), columns.next())
        else {
            wrong.push(line.to_owned());
            continue;
        };
        let (input, mut expected) = (read_json(input), read_json(expected));
        let got = match name {
            "picture" => {
                cases[0] += 1;
                let data = given(&input);
                if let Value::Object(said) = &mut expected {
                    let turned = said.get("page_orientation").cloned();
                    if data.starts_with(b"\xff\xd8") {
                        said.remove("page_orientation");
                        let upright =
                            matches!(turned, Some(Value::Null)) || turned == Some(read_json("1"));
                        if png::shown(Kind::Jpeg, &data).is_some() != upright {
                            wrong.push(format!("{input:?}: shown, turned {turned:?}"));
                        }
                    }
                }
                about(&data)
            }
            "png" => {
                cases[1] += 1;
                read_json(
                    &png::from_pnm(&given(&input))
                        .map_or("null".to_owned(), |made| bytes_written(&unpacked(&made))),
                )
            }
            _ => {
                cases[2] += 1;
                let Value::Array(args) = &input else {
                    wrong.push(line.to_owned());
                    continue;
                };
                let (Some(Value::Str(declared)), Some(data)) = (args.first(), args.get(1)) else {
                    wrong.push(line.to_owned());
                    continue;
                };
                read_json(&shown(declared, &given(data)))
            }
        };
        if got != expected {
            wrong.push(format!(
                "{name} {}\n  python {}\n  rust   {}",
                dumps(&input),
                dumps(&expected),
                dumps(&got)
            ));
        }
    }
    let first: Vec<_> = wrong.iter().take(8).collect();
    assert!(wrong.is_empty(), "{}: {first:#?}", wrong.len());
    assert!(cases.iter().all(|n| *n > 10), "{cases:?}");
}

#[test]
fn kinds_by_first_bytes() {
    let cases: [(&[u8], Option<Kind>); 11] = [
        (b"\xff\xd8\xff\xe0", Some(Kind::Jpeg)),
        (b"\x89PNG\r\n\x1a\n", Some(Kind::Png)),
        (b"RIFF\0\0\0\0WEBP", Some(Kind::Webp)),
        (b"GIF89a", Some(Kind::Gif)),
        (b"BM\0\0", Some(Kind::Bmp)),
        (b"II*\0", Some(Kind::Tiff)),
        (b"MM\0*", Some(Kind::Tiff)),
        (b"P5\n3", Some(Kind::Pnm)),
        (b"\0\0\0\x18ftypheic", Some(Kind::Heic)),
        (b"\n%PDF-1.7", Some(Kind::Pdf)),
        (b"made up", None),
    ];
    for (data, kind) in cases {
        assert_eq!(picture::kind_of(data), kind, "{data:?}");
    }
}

#[test]
fn a_size_is_of_a_picture_of_one_page() {
    assert_eq!(picture::dimensions(&png_of(3, 2, &[])), Some((3, 2)));
    let two = tiff(&[(3, 2), (5, 7)]);
    assert_eq!(picture::frames(&two, 20), Some(vec![(3, 2), (5, 7)]));
    assert_eq!(picture::dimensions(&two), None);
    // one page past the number asked for says there are more
    let many = tiff(&[(3, 2); 30]);
    assert_eq!(picture::frames(&many, 20).map(|p| p.len()), Some(21));
    assert_eq!(picture::frames(&many, 100).map(|p| p.len()), Some(30));
}

// ------------------------------------------------------------------ made pictures

fn segment(marker: u8, body: &[u8]) -> Vec<u8> {
    let mut out = vec![0xFF, marker];
    out.extend_from_slice(&u16::try_from(body.len() + 2).unwrap_or(0).to_be_bytes());
    out.extend_from_slice(body);
    out
}

/// An EXIF block with a place, a camera, a time and the orientation, and a thumbnail after it
fn exif(turned: u8) -> Vec<u8> {
    let mut out = b"Exif\0\0MM\0*\0\0\0\x08\0\x04".to_vec();
    for (tag, kind, value) in [
        (0x8825_u16, 4_u16, [0, 0, 0, 8]),
        (0x010F, 2, *b"Mak\0"),
        (0x0132, 2, *b"now\0"),
        (0x0112, 3, [0, turned, 0, 0]),
    ] {
        out.extend_from_slice(&tag.to_be_bytes());
        out.extend_from_slice(&kind.to_be_bytes());
        out.extend_from_slice(&1_u32.to_be_bytes());
        out.extend_from_slice(&value);
    }
    out.extend_from_slice(b"\0\0\0\0SECRET-gps SECRET-serial \xff\xd8SECRET-thumbnail\xff\xd9");
    out
}

/// The coded picture of [`jpeg_of`], with a stuffed byte and a restart in it
const CODED: &[u8] = b"\x12\xff\x00\x34\xff\xd0\x56";

fn jpeg_of(extra: &[Vec<u8>], after: &[u8]) -> Vec<u8> {
    let mut out = b"\xff\xd8".to_vec();
    out.extend(extra.concat());
    out.extend(segment(0xDB, b"tables"));
    out.extend(segment(0xC0, b"\x08\0\x02\0\x03\x01\x01\x11\0"));
    out.extend(segment(0xDA, b"\x01\x01\0\0\x3f\0"));
    out.extend_from_slice(CODED);
    out.extend_from_slice(b"\xff\xd9");
    out.extend_from_slice(after);
    out
}

fn chunk(named: &[u8; 4], body: &[u8]) -> Vec<u8> {
    let mut out = u32::try_from(body.len())
        .unwrap_or(0)
        .to_be_bytes()
        .to_vec();
    out.extend_from_slice(named);
    out.extend_from_slice(body);
    let mut check = crc32fast::Hasher::new();
    check.update(named);
    check.update(body);
    out.extend_from_slice(&check.finalize().to_be_bytes());
    out
}

const IDAT: &[u8] = b"the pixels as they are packed";

fn png_of(width: u32, height: u32, extra: &[Vec<u8>]) -> Vec<u8> {
    let mut header = width.to_be_bytes().to_vec();
    header.extend_from_slice(&height.to_be_bytes());
    header.extend_from_slice(b"\x08\0\0\0\0");
    let mut out = b"\x89PNG\r\n\x1a\n".to_vec();
    out.extend(chunk(b"IHDR", &header));
    out.extend(extra.concat());
    out.extend(chunk(b"IDAT", IDAT));
    out.extend(chunk(b"IEND", b""));
    out
}

fn part(named: &[u8; 4], body: &[u8]) -> Vec<u8> {
    let mut out = named.to_vec();
    out.extend_from_slice(&u32::try_from(body.len()).unwrap_or(0).to_le_bytes());
    out.extend_from_slice(body);
    if body.len() % 2 == 1 {
        out.push(0);
    }
    out
}

fn webp_of(parts: &[Vec<u8>]) -> Vec<u8> {
    let mut body = b"WEBP".to_vec();
    body.extend(parts.concat());
    let mut out = b"RIFF".to_vec();
    out.extend_from_slice(&u32::try_from(body.len()).unwrap_or(0).to_le_bytes());
    out.extend(body);
    out
}

fn tiff(pages: &[(u16, u16)]) -> Vec<u8> {
    let mut out = b"II*\0\x08\0\0\0".to_vec();
    for (at, (w, h)) in pages.iter().enumerate() {
        out.extend_from_slice(b"\x02\0");
        for (tag, value) in [(256_u16, w), (257, h)] {
            out.extend_from_slice(&tag.to_le_bytes());
            out.extend_from_slice(b"\x03\0\x01\0\0\0");
            out.extend_from_slice(&value.to_le_bytes());
            out.extend_from_slice(b"\0\0");
        }
        let next = if at + 1 == pages.len() {
            0
        } else {
            u32::try_from(out.len() + 4).unwrap_or(0)
        };
        out.extend_from_slice(&next.to_le_bytes());
    }
    out
}

fn gif(frames: &[(u16, u16)]) -> Vec<u8> {
    let mut out = b"GIF89a\x03\0\x02\0\0\0\0".to_vec();
    for (w, h) in frames {
        out.extend_from_slice(b",\0\0\0\0");
        out.extend_from_slice(&w.to_le_bytes());
        out.extend_from_slice(&h.to_le_bytes());
        out.extend_from_slice(b"\0\x02\x01L\0");
    }
    out.push(b';');
    out
}

/// A photo of each kind carrying a place, names, times, comments, thumbnails and bytes after its end
fn full_photos() -> Vec<Vec<u8>> {
    let jpeg = jpeg_of(
        &[
            segment(
                0xE0,
                b"JFIF\0\x01\x02\0\0\x48\0\x48\x01\x01SECRET-thumbnail",
            ),
            segment(0xE0, b"JFXX\0SECRET-thumbnail"),
            segment(0xE1, &exif(6)),
            segment(
                0xE1,
                b"http://ns.adobe.com/xap/1.0/\0<x>GPS SECRET-name</x>",
            ),
            segment(0xE2, b"MPF\0SECRET-depth"),
            segment(0xED, b"Photoshop 3.0\0SECRET-iptc"),
            segment(0xFE, b"SECRET-comment"),
        ],
        b"\xff\xd8SECRET-appended picture\xff\xd9",
    );
    let mut png = png_of(
        3,
        2,
        &[
            chunk(b"tEXt", b"Author\0SECRET-name"),
            chunk(b"zTXt", b"Raw profile\0\0SECRET-exif"),
            chunk(b"iTXt", b"XML:com.adobe.xmp\0GPS SECRET-place"),
            chunk(b"eXIf", exif(6).get(6..).unwrap_or_default()),
            chunk(b"tIME", b"SECRET!"),
            chunk(b"prVt", b"SECRET-private"),
        ],
    );
    png.extend_from_slice(b"SECRET-appended");
    let mut webp = webp_of(&[
        part(b"VP8X", b"\x0c\0\0\0\x02\0\0\x01\0\0"),
        part(b"VP8 ", IDAT),
        part(b"EXIF", exif(6).get(6..).unwrap_or_default()),
        part(b"XMP ", b"GPS SECRET-place"),
        part(b"thmb", b"SECRET-thumbnail"),
    ]);
    webp.extend_from_slice(b"SECRET-appended");
    vec![jpeg, png, webp]
}

fn holds(data: &[u8], what: &[u8]) -> bool {
    data.windows(what.len()).any(|w| w == what)
}

#[test]
fn strip_leaves_no_place_or_name() {
    for data in full_photos() {
        assert!(holds(&data, b"SECRET"));
        let taken = photo::taken(&data);
        let Ok(taken) = taken else {
            assert_eq!(taken.map(|t| t.kind), Ok(Kind::Jpeg));
            continue;
        };
        for what in [&b"SECRET"[..], b"GPS", b"Mak", b"now\0", b"ns.adobe"] {
            assert!(!holds(&taken.data, what), "{:?} {what:?}", taken.kind);
        }
        assert_eq!(
            taken.removed,
            [
                Removed::Location,
                Removed::Camera,
                Removed::Time,
                Removed::Other
            ],
            "{:?}",
            taken.kind
        );
        assert_eq!(photo::strip(&data), Ok(taken.data.clone()));
        // a second pass finds nothing more
        assert_eq!(photo::strip(&taken.data), Ok(taken.data.clone()));
    }
}

#[test]
fn stripped_pixels_are_the_same_bytes() {
    let [jpeg, png, webp] = <[Vec<u8>; 3]>::try_from(full_photos()).unwrap_or_default();
    let clean = photo::strip(&jpeg).unwrap_or_default();
    let mut scan = segment(0xDA, b"\x01\x01\0\0\x3f\0");
    scan.extend_from_slice(CODED);
    scan.extend_from_slice(b"\xff\xd9");
    assert!(clean.ends_with(&scan));
    assert!(holds(&clean, &segment(0xDB, b"tables")));
    assert_eq!(photo::orientation(&jpeg), 6);
    assert_eq!(photo::orientation(&clean), 6);
    assert!(holds(
        &photo::strip(&png).unwrap_or_default(),
        &chunk(b"IDAT", IDAT)
    ));
    assert!(holds(
        &photo::strip(&webp).unwrap_or_default(),
        &part(b"VP8 ", IDAT)
    ));
}

#[test]
fn every_chunk_that_draws_a_png_is_the_same_bytes() {
    let kept: [&[u8; 4]; 15] = [
        b"PLTE", b"tRNS", b"gAMA", b"cHRM", b"sRGB", b"iCCP", b"sBIT", b"pHYs", b"bKGD", b"cICP",
        b"mDCv", b"cLLi", b"acTL", b"fcTL", b"fdAT",
    ];
    // with IHDR, IDAT and IEND, which `png_of` writes, each of the 18
    let extra: Vec<_> = kept.iter().map(|named| chunk(named, *named)).collect();
    let data = png_of(3, 2, &extra);
    let taken = photo::taken(&data);
    assert_eq!(taken.map(|t| (t.data, t.removed)), Ok((data, Vec::new())));
}

#[test]
fn what_is_between_and_inside_two_scans_is_the_same_bytes() {
    let scan = segment(0xDA, b"\x01\x01\0\0\x3f\0");
    let coded = b"\x12\xff\xd0\x01\xff\xd1\x02\xff\xd2\x03\xff\xd3\x04\xff\xd4\x05\xff\xd5\x06\xff\xd6\x07\xff\xd7\x08";
    let data = [
        &b"\xff\xd8"[..],
        &segment(0xC2, b"\x08\0\x02\0\x03\x01\x01\x11\0"),
        &scan,
        coded,
        &segment(0xC4, b"a table between"),
        &scan,
        coded,
        b"\xff\xd9",
    ]
    .concat();
    assert_eq!(photo::strip(&data), Ok(data.clone()));
}

#[test]
fn an_odd_last_chunk_without_its_filler_is_kept() {
    let mut last = part(b"VP8 ", b"odd");
    last.pop();
    let data = webp_of(&[part(b"VP8X", b"\0\0\0\0\x02\0\0\x01\0\0"), last]);
    assert_eq!(photo::strip(&data), Ok(data.clone()));
}

#[test]
fn sixty_million_pixels_and_one_more() {
    assert_eq!(MAX_PIXELS, 60_000_000);
    let at = png_of(10_000, 6_000, &[]);
    assert!(!picture::too_large(
        &picture::frames(&at, 20).unwrap_or_default(),
        20
    ));
    let past = png_of(60_000_001, 1, &[]);
    assert!(picture::too_large(
        &picture::frames(&past, 20).unwrap_or_default(),
        20
    ));
    // the product doesn't wrap
    assert!(picture::too_large(&[(1, 1), (u32::MAX, u32::MAX)], 20));
    assert!(!picture::too_large(&[], 20));
}

#[test]
fn only_the_pages_asked_for_are_held_to_the_pixel_limit() {
    let mut sizes = vec![(3, 2); 20];
    sizes.push((65535, 65535));
    let pages = picture::frames(&tiff(&sizes), 20).unwrap_or_default();
    assert_eq!(pages.len(), 21);
    assert!(!picture::too_large(&pages, 20));
    assert!(picture::too_large(&pages, 21));
}

#[test]
fn a_million_blocks_stop() {
    // 1,000,000 blocks of a GIF are walked, and no more
    let blocks = |n: usize| {
        let mut out = gif(&[(3, 2)]);
        out.pop();
        for _ in 0..n {
            out.extend_from_slice(b"!\xfe\0");
        }
        out.push(b';');
        out
    };
    // the picture itself is two blocks: the image and its one piece of data
    assert_eq!(picture::dimensions(&blocks(999_998)), Some((3, 2)));
    assert_eq!(picture::dimensions(&blocks(999_999)), None);
    // a photo has 100,000 blocks and one more for each 1 KB
    let comments = |n: usize| jpeg_of(&vec![segment(0xFE, b""); n], b"");
    let small = comments(100_000);
    assert_eq!(photo::strip(&small).map(|_| ()), Ok(()));
    assert_eq!(photo::strip(&comments(101_000)), Err(PhotoError::NotAPhoto));
    let chunks = png_of(3, 2, &vec![chunk(b"teSt", b""); 101_500]);
    assert_eq!(photo::strip(&chunks), Err(PhotoError::NotAPhoto));
    let mut parts = vec![part(b"VP8 ", IDAT)];
    parts.extend(vec![part(b"teSt", b""); 101_500]);
    assert_eq!(photo::strip(&webp_of(&parts)), Err(PhotoError::NotAPhoto));
}

#[test]
fn a_tiff_of_too_many_entries_has_no_size() {
    let mut data = tiff(&[(3, 2)]);
    if let Some(count) = data.get_mut(8..10) {
        count.copy_from_slice(&1001_u16.to_le_bytes());
    }
    data.resize(20_000, 0);
    assert_eq!(picture::frames(&data, 20), None);
}

#[test]
fn a_tall_stack_of_frames_is_too_large() {
    let pages = picture::frames(&gif(&vec![(65535, 65535); 200_000]), 20).unwrap_or_default();
    assert!(picture::too_large(&pages, 20), "{pages:?}");
}

#[test]
fn a_plain_picture_is_made_only_from_the_bytes_it_has() {
    assert_eq!(
        png::from_pnm(b"P6\n999999999 999999999\n255\n\0"),
        Err(PictureError::Short)
    );
    assert_eq!(
        png::from_pnm(b"P5\n3 2\n65535\n"),
        Err(PictureError::Header)
    );
    assert_eq!(png::from_pnm(b"P5\n0 2\n255\n"), Err(PictureError::Header));
}

#[test]
fn a_picture_past_25_mib_isnt_kept() {
    let mut data = png_of(3, 2, &[]);
    data.resize(PICTURE_BYTES, 0);
    assert!(png::shown(Kind::Png, &data).is_some());
    data.push(0);
    assert!(png::shown(Kind::Png, &data).is_none());
}

#[test]
fn a_refusal_is_in_words_and_debug_shows_no_bytes() {
    assert_eq!(photo::strip(b"GIF89a"), Err(PhotoError::Gif));
    assert_eq!(photo::strip(b"\0\0\0\x18ftypheic"), Err(PhotoError::Heic));
    assert!(PhotoError::Heic.said().starts_with("HEIC and AVIF"));
    let taken = photo::taken(&png_of(3, 2, &[]));
    let shown = format!("{taken:?}");
    assert!(shown.contains("Png") && !shown.contains("137"), "{shown}");
}

// ------------------------------------------------------------------ each tag, block and edge

/// A directory of one SHORT each, little end first: the tags given, then the next directory's place
fn directory(tags: &[(u16, u16, u32)]) -> Vec<u8> {
    let mut out = u16::try_from(tags.len())
        .unwrap_or(0)
        .to_le_bytes()
        .to_vec();
    for (tag, kind, value) in tags {
        out.extend_from_slice(&tag.to_le_bytes());
        out.extend_from_slice(&kind.to_le_bytes());
        out.extend_from_slice(&1_u32.to_le_bytes());
        out.extend_from_slice(&value.to_le_bytes());
    }
    out.extend_from_slice(&[0; 4]);
    out
}

fn tiff_of(tags: &[(u16, u16, u32)]) -> Vec<u8> {
    let mut out = b"II*\0\x08\0\0\0".to_vec();
    out.extend(directory(tags));
    out
}

fn photo_with(tiff: &[u8]) -> Vec<u8> {
    let body = [b"Exif\0\0", tiff].concat();
    jpeg_of(&[segment(0xE1, &body)], b"")
}

fn removed(data: &[u8]) -> Vec<Removed> {
    photo::taken(data).map(|t| t.removed).unwrap_or_default()
}

#[test]
fn each_tag_says_what_it_is() {
    use Removed::{Camera, Location, Other, Time};
    for tag in [0x010F, 0x0110, 0x0131] {
        let data = photo_with(&tiff_of(&[(tag, 2, 0)]));
        assert_eq!(removed(&data), [Camera, Other], "{tag:#x}");
    }
    // the second directory, named as a LONG or as a directory's place
    for kind in [4, 13] {
        for (tag, said) in [
            (0x9003, Time),
            (0x9004, Time),
            (0x9010, Time),
            (0x9011, Time),
            (0xA431, Camera),
            (0xA433, Camera),
            (0xA434, Camera),
            (0xA435, Camera),
            (0x927C, Camera),
        ] {
            let mut tiff = tiff_of(&[(0x8769, kind, 26)]);
            tiff.extend(directory(&[(tag, 2, 0)]));
            assert_eq!(removed(&photo_with(&tiff)), [said, Other], "{tag:#x}");
        }
    }
    // 500 entries of a directory are looked at
    let mut tags = vec![(1, 3, 0); 499];
    tags.push((0x8825, 4, 8));
    assert_eq!(removed(&photo_with(&tiff_of(&tags))), [Location, Other]);
    tags.insert(0, (1, 3, 0));
    assert_eq!(removed(&photo_with(&tiff_of(&tags))), [Other]);
}

#[test]
fn each_block_says_what_it_is() {
    use Removed::{Location, Other};
    for named in [b"iTXt", b"zTXt", b"tEXt"] {
        let data = png_of(3, 2, &[chunk(named, b"GPS")]);
        assert_eq!(removed(&data), [Location]);
    }
    let webp = webp_of(&[part(b"VP8 ", IDAT), part(b"XMP ", b"GPS")]);
    assert_eq!(removed(&webp), [Location]);
    // XMP is told by a name near the block's start
    let late = [&[b' '; 40][..], b"ns.adobe.com/xap GPS"].concat();
    assert_eq!(removed(&jpeg_of(&[segment(0xE1, &late)], b"")), [Other]);
    // a JFIF header that names a thumbnail's size
    let named = jpeg_of(
        &[segment(0xE0, b"JFIF\0\x01\x02\0\0\x48\0\x48\x02\x02")],
        b"",
    );
    assert_eq!(removed(&named), [Other]);
    // a marker with no length
    let bare = jpeg_of(&[vec![0xFF, 0x01, 0, 2]], b"");
    assert_eq!(photo::strip(&bare), Err(PhotoError::NotAPhoto));
}

#[test]
fn a_page_picture_is_turned_only_where_it_can_be_read() {
    let turned = tiff_of(&[(0x0112, 3, 6)]);
    assert!(png::shown(Kind::Jpeg, &photo_with(&turned)).is_none());
    let mut other = turned.clone();
    if let Some(magic) = other.get_mut(2) {
        *magic = 43;
    }
    assert!(png::shown(Kind::Jpeg, &photo_with(&other)).is_some());
    // past the first 64 KB it isn't looked for
    let filler = segment(0xFE, &[0; 40_000]);
    let body = [b"Exif\0\0", turned.as_slice()].concat();
    let late = jpeg_of(&[filler.clone(), filler, segment(0xE1, &body)], b"");
    assert!(png::shown(Kind::Jpeg, &late).is_some());
    assert_eq!(photo::orientation(&late), 6);
}

#[test]
fn sizes_at_their_edges() {
    let mut most = tiff(&[(3, 2)]);
    most.truncate(8);
    let mut tags = vec![(1, 3, 0); 998];
    tags.extend([(256, 3, 3), (257, 3, 2)]);
    most.extend(directory(&tags));
    assert_eq!(picture::frames(&most, 20), Some(vec![(3, 2)]));
    // a table of another kind of coding, and a marker alone, before a frame's start
    let jpeg = jpeg_of(&[segment(0xC8, b"\0\x09\0\x09\0"), vec![0xFF, 0x01]], b"");
    assert_eq!(picture::dimensions(&jpeg), Some((3, 2)));
    // a comment ends at a newline alone
    assert_eq!(
        picture::dimensions(b"P5 #x\r5 5 \n40000 40000\n"),
        Some((40000, 40000))
    );
    // the header is looked for in the first 512 bytes
    let long = [&b"P5\n#"[..], &[b'x'; 600], b"\n3 2 "].concat();
    assert_eq!(picture::dimensions(&long), None);
    assert_eq!(png::from_pnm(b"P5\n3 0\n255\n"), Err(PictureError::Header));
    assert_eq!(
        png::from_pnm(b"P5\n0000000003 2\n255\n\0\0\0\0\0\0"),
        Err(PictureError::Header)
    );
}

// ------------------------------------------------------------------ any bytes

fn walk(data: &[u8]) {
    let _ = picture::kind_of(data);
    let _ = picture::document_kind(data);
    let _ = picture::frames(data, 20);
    let _ = picture::dimensions(data);
    let _ = photo::orientation(data);
    drop(png::from_pnm(data));
    let _ = png::shown(Kind::Pnm, data);
    if let Ok(clean) = photo::strip(data) {
        // the one thing added is the block saying which way up
        assert!(clean.len() <= data.len() + 36);
    }
}

#[test]
fn cut_anywhere_never_panics() {
    let mut made = full_photos();
    made.push(gif(&[(3, 2), (7, 1)]));
    made.push(tiff(&[(3, 2), (5, 7)]));
    made.push(b"P5\n3 2\n255\n\0\0\0\0\0\0".to_vec());
    made.push(b"BM\0\0\0\0\0\0\0\0\0\0\0\0\0\0\0\0\x03\0\0\0\x02\0\0\0".to_vec());
    for data in made {
        for at in 0..data.len() {
            walk(data.get(..at).unwrap_or_default());
            for byte in [0, 1, 0x7F, 0x80, 0xFF] {
                let mut changed = data.clone();
                if let Some(b) = changed.get_mut(at) {
                    *b = byte;
                }
                walk(&changed);
            }
        }
    }
}

proptest! {
    #![proptest_config(ProptestConfig::with_cases(2000))]

    #[test]
    fn any_bytes_no_panic(
        head in prop::sample::select(vec![
            &b""[..], b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n", b"RIFF\x20\0\0\0WEBP", b"GIF89a", b"II*\0\x08\0\0\0",
            b"MM\0*\0\0\0\x08", b"P5\n", b"BM", b"\xff\xd8\xff\xe1\0\x20Exif\0\0II*\0\x08\0\0\0",
        ]),
        rest in prop::collection::vec(any::<u8>(), 0..300),
    ) {
        walk(&[head, &rest].concat());
    }
}
