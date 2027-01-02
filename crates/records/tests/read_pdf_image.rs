//! A page for text recognition, held to what 0.4.2's page reader said of the recorded made-up PDFs, and to files
//! built here

mod common;

#[path = "common/pdf_files.rs"]
mod pdf_files;
#[path = "common/pdf_packs.rs"]
mod pdf_packs;

use std::fs;
use std::sync::Arc;

use pycompat::json::{Int, Value};
use records::import::{Budget, Limits};
use records::read::pdf::image::{NoPicture, PageFor, PictureKind, Reading, page_for_words};
use records::read::pdf::{Pdf, PdfError};
use sha2::{Digest, Sha256};

use common::recorded::repository;
use pdf_files::{CATALOG, Held, TREE, file, flate, stream};
use pdf_packs::{blobs, field, list, named, pack, string};

fn number(v: &Value) -> u64 {
    match v {
        Value::Int(Int::Small(n)) => u64::try_from(*n).unwrap_or_default(),
        _ => u64::MAX,
    }
}

/// A line of the reader's answer, set beside what is given for its page
fn same(
    then: &Value,
    got: &Result<PageFor, PdfError>,
    held: &std::collections::HashMap<String, Vec<u8>>,
) -> bool {
    match got {
        Ok(PageFor::Text(text)) => string(field(then, "text")) == Some(text),
        Ok(PageFor::Nothing(why)) => string(field(then, "none")) == Some(why.said()),
        Ok(PageFor::Picture { kind, bytes, dpi }) => {
            let payload = field(then, "payload");
            let as_kept = match string(field(payload, "blob")) {
                Some(blob) => held.get(blob) == Some(bytes),
                None if bytes.is_empty() => matches!(payload, Value::Null),
                None => {
                    let hash: String = Sha256::digest(bytes)
                        .iter()
                        .map(|b| format!("{b:02x}"))
                        .collect();
                    string(field(payload, "sha256")) == Some(&hash)
                }
            };
            string(field(then, "image")) == Some(kind.said())
                && number(field(then, "dpi")) == u64::from(*dpi)
                && as_kept
        }
        Err(_) => false,
    }
}

/// Every page the reader answered for in the recorded set: how many of each kind of answer were held to it
fn compare(set: &str, held: &std::collections::HashMap<String, Vec<u8>>, seen: &mut [usize; 3]) {
    let mut wrong = Vec::new();
    for case in pack(set) {
        let id = named(&case, "case").to_owned();
        let pdf = field(&case, "pdf");
        let data = match (string(field(pdf, "blob")), string(field(pdf, "fixture"))) {
            (Some(blob), _) => held.get(blob).cloned(),
            (None, Some(path)) => fs::read(repository().join("tests/fixtures").join(path)).ok(),
            // named by its size and digest alone, as is an answer too long to keep
            _ => continue,
        };
        assert!(data.is_some(), "{id}: its file");
        let data = Arc::new(data.unwrap_or_default());
        for (mode, reading) in [("plain", Reading::Plain), ("layout", Reading::Layout)] {
            let lines = list(field(field(field(&case, "answer"), "reader"), mode));
            let Some((first, pages)) = lines.split_first() else {
                continue;
            };
            let limits = Limits::default();
            let mut budget = Budget::new(limits);
            let opened = Pdf::open(&Held(data.clone()), &limits.pdf, &mut budget);
            let mut pdf = match (opened, string(field(first, "error"))) {
                (Err(PdfError::Password), Some("encrypted"))
                | (Err(PdfError::NotPdf | PdfError::Damaged), Some("unreadable")) => continue,
                (Ok(pdf), None) => pdf,
                (got, then) => {
                    wrong.push(format!("{id}: {:?} for {then:?}", got.map(|p| p.pages())));
                    continue;
                }
            };
            for then in pages {
                let page = usize::try_from(number(field(then, "page"))).unwrap_or(usize::MAX);
                budget.next_file();
                let got = page_for_words(&mut pdf, page, reading, &mut budget);
                if !same(then, &got, held) {
                    wrong.push(format!("{id} {mode} p{page}: {got:?} for {then:.300?}"));
                }
                let which = match got {
                    Ok(PageFor::Text(_)) => 0,
                    Ok(PageFor::Picture { .. }) => 1,
                    _ => 2,
                };
                if let Some(n) = seen.get_mut(which) {
                    *n += 1;
                }
            }
        }
    }
    for w in wrong.iter().take(12) {
        println!("{w}");
    }
    assert!(wrong.is_empty(), "{set}: {} pages differ", wrong.len());
}

#[test]
fn recorded_page_reader() {
    let held = blobs();
    let mut seen = [0; 3];
    for set in ["features", "fixtures", "variants", "prints", "tests"] {
        compare(set, &held, &mut seen);
    }
    assert!(
        seen.iter()
            .zip([2000, 40, 20])
            .all(|(&n, least)| n >= least),
        "{seen:?}"
    );
}

/// One page: `entries` of its own, its resources' `/XObject` listing `names`, and the objects from number 4
fn one_page(entries: &str, names: &str, objects: Vec<Vec<u8>>) -> Vec<u8> {
    let page = format!(
        "<< /Type /Page /Parent 2 0 R {entries} /Resources << /XObject << {names} >> >> >>"
    );
    let mut all = vec![CATALOG.into(), TREE.into(), page.into_bytes()];
    all.extend(objects);
    file(&all, "")
}

const SQUARE: &str = "/MediaBox [0 0 72 72]";

fn image(entries: &str, data: &[u8]) -> Vec<u8> {
    stream(&format!("/Type /XObject /Subtype /Image {entries}"), data)
}

fn read_with(
    data: Vec<u8>,
    limits: Limits,
    reading: Reading,
) -> (Result<PageFor, PdfError>, Budget) {
    assert!(data.len() <= 64 * pdf_files::MIB);
    let mut budget = Budget::new(limits);
    let opened = Pdf::open(&Held(Arc::new(data)), &limits.pdf, &mut budget);
    let got = opened.and_then(|mut pdf| page_for_words(&mut pdf, 0, reading, &mut budget));
    (got, budget)
}

fn read(data: Vec<u8>) -> Result<PageFor, PdfError> {
    read_with(data, Limits::default(), Reading::Plain).0
}

/// A page of one image
fn with(entries: &str, data: &[u8]) -> Result<PageFor, PdfError> {
    read(one_page(SQUARE, "/A 4 0 R", vec![image(entries, data)]))
}

fn picture(kind: PictureKind, bytes: &[u8], dpi: u32) -> Result<PageFor, PdfError> {
    Ok(PageFor::Picture {
        kind,
        bytes: bytes.to_vec(),
        dpi,
    })
}

const NOTHING: fn(NoPicture) -> Result<PageFor, PdfError> = |why| Ok(PageFor::Nothing(why));

const GREY: &str = "/Width 2 /Height 2 /ColorSpace /DeviceGray /BitsPerComponent 8";
const FOUR: &[u8] = b"P5\n2 2\n255\nabcd";

/// A page that shows `text`, and has one grey picture
fn worded(text: &str) -> Vec<u8> {
    let page = "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources \
                << /Font << /F 5 0 R >> /XObject << /A 6 0 R >> >> >>";
    let shown = format!("BT /F 12 Tf 72 700 Td ({text}) Tj ET");
    file(
        &[
            CATALOG.into(),
            TREE.into(),
            page.into(),
            stream("", shown.as_bytes()),
            pdf_files::FONT.into(),
            image(GREY, b"abcd"),
        ],
        "",
    )
}

#[test]
fn a_few_words_are_not_the_page() {
    let contents = flate("", &pdf_files::packed(pdf_files::HELLO, b" ", 0, b""));
    let data = pdf_files::page(contents, pdf_files::FONT.into(), vec![image(GREY, b"abcd")]);
    assert_eq!(read(data), picture(PictureKind::Pgm, FOUR, 70));
    // its resources name a picture that isn't in the file
    let data = pdf_files::content(pdf_files::HELLO);
    assert_eq!(read(data), NOTHING(NoPicture::Unreadable));
}

#[test]
fn thirty_two_word_characters_is_text_thirty_one_is_not() {
    for reading in [Reading::Plain, Reading::Layout] {
        // letters, digits and the underscore count; spaces and marks don't
        let enough = "abcdefghij 0123456789 _bcdefghij . ,. ab";
        let got = read_with(worded(enough), Limits::default(), reading).0;
        assert_eq!(got, Ok(PageFor::Text(enough.to_owned())));
        let short = "abcdefghij 0123456789 _bcdefghij . ,. a";
        let got = read_with(worded(short), Limits::default(), reading).0;
        assert_eq!(got, picture(PictureKind::Pgm, FOUR, 70));
    }
}

#[test]
fn text_past_what_is_kept_is_cut_or_said() {
    let long = "abcd".repeat(20);
    let mut limits = Limits::default();
    limits.pdf.page_chars = 40;
    let got = read_with(worded(&long), limits, Reading::Plain).0;
    assert_eq!(got, Ok(PageFor::Text("abcd".repeat(10))));
    let got = read_with(worded(&long), limits, Reading::Layout).0;
    assert_eq!(got, NOTHING(NoPicture::Words));
}

#[test]
fn a_page_whose_text_cannot_be_read_still_gives_its_picture() {
    let page = "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 72 72] /Contents 4 0 R \
                /Resources << /XObject << /A 5 0 R >> >> >>";
    let broken = stream("/Filter /NoSuchFilter", b"x");
    let data = file(
        &[
            CATALOG.into(),
            TREE.into(),
            page.into(),
            broken,
            image(GREY, b"abcd"),
        ],
        "",
    );
    assert_eq!(read(data), picture(PictureKind::Pgm, FOUR, 70));
}

#[test]
fn largest_picture_is_taken() {
    let grey = |w: u32, h: u32, fill: u8| {
        image(
            &format!("/Width {w} /Height {h} /ColorSpace /DeviceGray /BitsPerComponent 8"),
            &vec![fill; (w * h) as usize],
        )
    };
    let form = stream("/Type /XObject /Subtype /Form /Width 90 /Height 90", b"");
    let data = one_page(
        SQUARE,
        "/A 4 0 R /B 5 0 R /C 6 0 R /D 7 0 R /E 8 0 R /F 9 0 R",
        vec![
            grey(2, 2, b'a'),
            grey(3, 3, b'b'),
            // as large: the first named is kept
            grey(9, 1, b'c'),
            form,
            // no size
            image("/Width 100", b""),
            image("/Width -20 /Height -20", b""),
        ],
    );
    assert_eq!(
        read(data),
        picture(PictureKind::Pgm, b"P5\n3 3\n255\nbbbbbbbbb", 70)
    );
    // nothing to take
    assert_eq!(
        read(one_page(SQUARE, "", vec![])),
        NOTHING(NoPicture::Absent)
    );
}

#[test]
fn a_dct_picture_is_the_stream_and_a_fax_a_tiff() {
    let got = with("/Width 2 /Height 2 /Filter /DCTDecode", b"\xff\xd8 made up");
    assert_eq!(got, picture(PictureKind::Jpg, b"\xff\xd8 made up", 70));
    // the last filter says the kind, and those before it are undone
    let packed = pdf_files::packed(b"\xff\xd8 made up", b" ", 0, b"");
    let got = with(
        "/Width 2 /Height 2 /Filter [/FlateDecode /DCTDecode]",
        &packed,
    );
    assert_eq!(got, picture(PictureKind::Jpg, b"\xff\xd8 made up", 70));

    let tiff = |k: u8, columns: u32, rows: u32, black: u8| {
        let mut out = b"II\x2a\0\x08\0\0\0\x08\0".to_vec();
        for (tag, kind, value) in [
            (256u16, 4u16, columns),
            (257, 4, rows),
            (258, 3, 1),
            (259, 3, u32::from(k)),
            (262, 3, u32::from(black)),
            (273, 4, 108),
            (278, 4, rows),
            (279, 4, 3),
        ] {
            out.extend(tag.to_le_bytes());
            out.extend(kind.to_le_bytes());
            out.extend(1u32.to_le_bytes());
            out.extend(value.to_le_bytes());
        }
        out.extend(b"\0\0fax");
        out
    };
    let got = with(
        "/Width 9 /Height 7 /Filter /CCITTFaxDecode /DecodeParms << /K -1 /Columns 16 /BlackIs1 true >>",
        b"fax",
    );
    assert_eq!(got, picture(PictureKind::Tif, &tiff(4, 16, 7, 1), 70));
    // what a fax says nothing of
    let got = with("/Width 9 /Height 7 /Filter /CCITTFaxDecode", b"fax");
    assert_eq!(got, picture(PictureKind::Tif, &tiff(3, 1728, 7, 0), 70));
    let got = with(
        "/Width 9 /Height 7 /Filter /CCITTFaxDecode /DecodeParms << /K 4 >>",
        b"fax",
    );
    assert_eq!(got, picture(PictureKind::Tif, &tiff(3, 1728, 7, 0), 70));
    for wrong in [
        "/K (a)",
        "/Columns -1",
        "/Columns 4294967296",
        "/BlackIs1 1",
    ] {
        let entries =
            format!("/Width 9 /Height 7 /Filter /CCITTFaxDecode /DecodeParms << {wrong} >>");
        assert_eq!(
            with(&entries, b"fax"),
            NOTHING(NoPicture::Unreadable),
            "{wrong}"
        );
    }
    let entries = "/Width 9 /Height 7.0 /Filter /CCITTFaxDecode";
    assert_eq!(with(entries, b"fax"), NOTHING(NoPicture::Unreadable));
    for filter in ["/JPXDecode", "/JBIG2Decode", "[/FlateDecode /JPXDecode]"] {
        let entries = format!("/Width 2 /Height 2 /Filter {filter}");
        assert_eq!(
            with(&entries, b"x"),
            NOTHING(NoPicture::NotAKindRead),
            "{filter}"
        );
    }
    // a name's short form unpacks nothing
    for filter in ["/DCT", "/CCF"] {
        let entries = format!("/Width 2 /Height 2 /Filter {filter}");
        assert_eq!(
            with(&entries, b"x"),
            NOTHING(NoPicture::Unreadable),
            "{filter}"
        );
    }
}

#[test]
fn a_filter_is_known_by_its_characters() {
    let got = with("/Width 2 /Height 2 /Filter (/DCTDecode)", b"j");
    assert_eq!(got, picture(PictureKind::Jpg, b"j", 70));
    let packed = pdf_files::packed(b"abcd", b" ", 0, b"");
    for filter in ["(/FlateDecode)", "[(/FlateDecode)]"] {
        let got = with(&format!("{GREY} /Filter {filter}"), &packed);
        assert_eq!(got, picture(PictureKind::Pgm, FOUR, 70), "{filter}");
    }
    // one that says no filter is not read, unless there is nothing to unpack
    for filter in ["null", "99 0 R", "[null]", "7", "(x)"] {
        let entries = format!("{GREY} /Filter {filter}");
        assert_eq!(
            with(&entries, b"abcd"),
            NOTHING(NoPicture::Unreadable),
            "{filter}"
        );
        assert_eq!(with(&entries, b""), NOTHING(NoPicture::Short), "{filter}");
    }
}

#[test]
fn one_bit_grey_and_colour_pictures_are_made() {
    let bits = "/Width 9 /Height 2 /ColorSpace /DeviceGray /BitsPerComponent 1";
    let data = [0x00, 0x80, 0xff, 0x7f, 0x55];
    assert_eq!(
        with(bits, &data),
        picture(PictureKind::Pbm, b"P4\n9 2\n\xff\x7f\x00\x80", 70)
    );
    // an image mask, and one whose bits are already a PBM's
    let mask = "/Width 9 /Height 2 /ImageMask true /Decode [1 0]";
    assert_eq!(
        with(mask, &data),
        picture(PictureKind::Pbm, b"P4\n9 2\n\x00\x80\xff\x7f", 70)
    );
    assert_eq!(with(bits, &data[..3]), NOTHING(NoPicture::Short));

    assert_eq!(with(GREY, b"abcdef"), picture(PictureKind::Pgm, FOUR, 70));
    assert_eq!(with(GREY, b"abc"), NOTHING(NoPicture::Short));
    let turned = format!("{GREY} /Decode [1.0 0.0]");
    assert_eq!(
        with(&turned, b"\x00\x01\xfe\xff"),
        picture(PictureKind::Pgm, b"P5\n2 2\n255\n\xff\xfe\x01\x00", 70)
    );

    let rgb = "/Width 2 /Height 1 /ColorSpace /DeviceRGB /BitsPerComponent 8";
    assert_eq!(
        with(rgb, b"abcdefg"),
        picture(PictureKind::Ppm, b"P6\n2 1\n255\nabcdef", 70)
    );
    assert_eq!(with(rgb, b"abcde"), NOTHING(NoPicture::NotAKindRead));
    for entries in [
        "/Width 2 /Height 1 /ColorSpace /DeviceCMYK /BitsPerComponent 8",
        "/Width 2 /Height 1 /ColorSpace /DeviceGray /BitsPerComponent 4",
        "/Width 2 /Height 1 /ColorSpace /DeviceRGB /BitsPerComponent 1",
        "/Width 2 /Height 1 /BitsPerComponent 8",
        "/Width 2 /Height 1 /ColorSpace [] /BitsPerComponent 8",
    ] {
        assert_eq!(
            with(entries, b"abcdefgh"),
            NOTHING(NoPicture::NotAKindRead),
            "{entries}"
        );
    }
}

#[test]
fn an_indexed_picture_is_grey() {
    // index 0 red, 1 green, 2 blue, and every index past the last as the last
    let entries = "/Width 4 /Height 1 /BitsPerComponent 8 \
                   /ColorSpace [/Indexed /DeviceRGB 2 <ff0000 00ff00 0000ff>]";
    let data = [0, 1, 2, 200];
    assert_eq!(
        with(entries, &data),
        picture(PictureKind::Pgm, b"P5\n4 1\n255\n\x4c\x95\x1d\x1d", 70)
    );
    let grey = |top: &str, look: &str| {
        let entries = format!(
            "/Width 4 /Height 1 /BitsPerComponent 8 /ColorSpace [/Indexed /DeviceGray {top} {look}]"
        );
        with(&entries, &[0, 1, 2, 3])
    };
    let made = |bytes: &[u8]| {
        let mut all = b"P5\n4 1\n255\n".to_vec();
        all.extend_from_slice(bytes);
        picture(PictureKind::Pgm, &all, 70)
    };
    assert_eq!(grey("9", "(AB)"), made(b"AB\0\0"));
    assert_eq!(grey("9", "[65 66 67 68]"), made(b"ABCD"));
    assert_eq!(grey("9", "3"), made(b"\0\0\0\0"));
    assert_eq!(grey("9", "0"), made(b"\0\0\0\0"));
    assert_eq!(grey("9", "<< >>"), made(b"\0\0\0\0"));
    // a last index below nought counts from the end of the table
    assert_eq!(grey("-1", "(AB)"), made(b"\0\0\0\0"));
    assert_eq!(grey("-2", "(ABC)"), made(b"BBBB"));
    // the base of a colour table may be another, and only how many colours it has is kept
    let nested = "[/Indexed /DeviceRGB 1 (abcdef)]";
    let entries =
        format!("/Width 4 /Height 1 /BitsPerComponent 8 /ColorSpace [/Indexed {nested} 9 (AB)]");
    assert_eq!(with(&entries, &[0, 1, 2, 3]), made(b"AB\0\0"));
    for (top, look) in [
        ("9", "()"),
        ("9", "-1"),
        ("9", "9999999999"),
        ("9", "/Name"),
        ("9", "true"),
        ("9", "null"),
        ("9", "99 0 R"),
        ("9", "1.5"),
        ("9", "[256]"),
        ("9", "<< /A 1 >>"),
        ("(x)", "(AB)"),
    ] {
        assert_eq!(
            grey(top, look),
            NOTHING(NoPicture::Unreadable),
            "{top} {look}"
        );
    }
}

#[test]
fn a_profile_says_how_many_colours() {
    for (profile, want) in [
        (
            "<< /N 1 >>",
            picture(PictureKind::Pgm, b"P5\n2 1\n255\nab", 70),
        ),
        (
            "<< /N 3 >>",
            picture(PictureKind::Ppm, b"P6\n2 1\n255\nabcdef", 70),
        ),
        ("<< /N 4 >>", NOTHING(NoPicture::NotAKindRead)),
        ("<< >>", NOTHING(NoPicture::NotAKindRead)),
        ("7", NOTHING(NoPicture::Unreadable)),
    ] {
        let entries = "/Width 2 /Height 1 /BitsPerComponent 8 /ColorSpace [/ICCBased 5 0 R]";
        let data = one_page(
            SQUARE,
            "/A 4 0 R",
            vec![image(entries, b"abcdef"), profile.into()],
        );
        assert_eq!(read(data), want, "{profile}");
    }
    for (space, colours) in [
        ("[/CalGray << >>]", 1),
        ("[/CalRGB << >>]", 3),
        ("/G", 1),
        ("/RGB", 3),
    ] {
        let entries = format!("/Width 2 /Height 1 /BitsPerComponent 8 /ColorSpace {space}");
        let got = with(&entries, b"abcdef");
        let kind = match got {
            Ok(PageFor::Picture { kind, .. }) => Some(kind),
            _ => None,
        };
        let want = if colours == 1 {
            PictureKind::Pgm
        } else {
            PictureKind::Ppm
        };
        assert_eq!(kind, Some(want), "{space}");
    }
}

#[test]
fn dpi_between_70_and_1200() {
    let dpi = |page: &str, width: u32| {
        let entries = format!("/Width {width} /Height 1 /Filter /DCTDecode");
        match read(one_page(page, "/A 4 0 R", vec![image(&entries, b"j")])) {
            Ok(PageFor::Picture { dpi, .. }) => Some(dpi),
            other => {
                assert_eq!(other, NOTHING(NoPicture::Unreadable), "{page}");
                None
            }
        }
    };
    let inch = "/MediaBox [0 0 72 144]";
    for (width, want) in [
        (1, 70),
        (69, 70),
        (71, 71),
        (1199, 1199),
        (1201, 1200),
        (4000, 1200),
    ] {
        assert_eq!(dpi(inch, width), Some(want), "{width}");
    }
    // halves go to the even one
    let two = "/MediaBox [0 0 144 144]";
    assert_eq!(dpi(two, 201), Some(100));
    assert_eq!(dpi(two, 203), Some(102));
    // on its side, the height crosses it
    for turned in ["90", "270", "-90", "450", "90.5"] {
        assert_eq!(
            dpi(&format!("{inch} /Rotate {turned}"), 300),
            Some(150),
            "{turned}"
        );
    }
    for upright in ["0", "180", "-360", "()", "99 0 R"] {
        assert_eq!(
            dpi(&format!("{inch} /Rotate {upright}"), 300),
            Some(300),
            "{upright}"
        );
    }
    for wrong in ["null", "true", "/A", "(a)"] {
        assert_eq!(
            dpi(&format!("{inch} /Rotate {wrong}"), 300),
            None,
            "{wrong}"
        );
    }
    // a box of no width is a letter's page; one the wrong way round gives the least
    assert_eq!(dpi("/MediaBox [5 0 5 72]", 850), Some(100));
    assert_eq!(dpi("/MediaBox [72 0 0 72]", 850), Some(70));
    assert_eq!(dpi("/MediaBox [0 0 (72) 72 9]", 300), Some(300));
    // a corner that is no number is nought, and so is a string that is only referred to
    assert_eq!(dpi("/MediaBox [/A 0 72 72]", 300), Some(300));
    assert_eq!(dpi("/MediaBox [99 0 R 0 72 72]", 300), Some(300));
    let referred = one_page(
        "/MediaBox [0 0 5 0 R 72]",
        "/A 4 0 R",
        vec![
            image("/Width 850 /Height 1 /Filter /DCTDecode", b"j"),
            b"(72)".to_vec(),
        ],
    );
    assert_eq!(read(referred), picture(PictureKind::Jpg, b"j", 100));
    for wrong in ["", "/MediaBox [0 0 72]", "/MediaBox 7"] {
        assert_eq!(dpi(wrong, 300), None, "{wrong}");
    }
}

#[test]
fn values_of_other_kinds_are_answered() {
    let absent = NOTHING(NoPicture::Absent);
    let unread = NOTHING(NoPicture::Unreadable);
    let page = |resources: &str| {
        let page = format!("<< /Type /Page /Parent 2 0 R {SQUARE} {resources} >>");
        read(file(&[CATALOG.into(), TREE.into(), page.into_bytes()], ""))
    };
    for none in [
        "",
        "/Resources 0",
        "/Resources << >>",
        "/Resources 99 0 R",
        "/Resources << /XObject [] >>",
        "/Resources << /XObject () >>",
        "/Resources << /XObject 99 0 R >>",
        "/Resources << /Font << >> >>",
    ] {
        assert_eq!(page(none), absent, "{none}");
    }
    for wrong in [
        "/Resources null",
        "/Resources 7",
        "/Resources /A",
        "/Resources << /XObject null >>",
        "/Resources << /XObject [1] >>",
        "/Resources << /XObject << /A null >> >>",
        "/Resources << /XObject << /A 99 0 R >> >>",
        "/Resources << /XObject << /A 7 >> >>",
    ] {
        assert_eq!(page(wrong), unread, "{wrong}");
    }
    for (entries, want) in [
        (
            "/Width (2) /Height 2.9",
            picture(PictureKind::Pgm, FOUR, 70),
        ),
        ("/Width 2 /Height true", unread.clone()),
        ("/Width 2 /Height /A", unread.clone()),
        ("/Width 99 0 R /Height 2", unread.clone()),
        (
            "/Width 99999999999999999999 /Height 2",
            NOTHING(NoPicture::TooBig),
        ),
        ("/Width 2", absent.clone()),
    ] {
        let entries = format!("{entries} /ColorSpace /DeviceGray /BitsPerComponent 8");
        assert_eq!(with(&entries, b"abcd"), want, "{entries}");
    }
    // a subtype written as a string counts
    let data = one_page(
        SQUARE,
        "/A 4 0 R",
        vec![stream(&format!("/Subtype (/Image) {GREY}"), b"abcd")],
    );
    assert_eq!(read(data), picture(PictureKind::Pgm, FOUR, 70));
    // an image that is no stream
    let data = one_page(
        SQUARE,
        "/A 4 0 R",
        vec![format!("<< /Subtype /Image {GREY} >>").into_bytes()],
    );
    assert_eq!(read(data), unread);
    // false is true of an image mask, as 0.4.2 has it
    let entries = "/Width 8 /Height 1 /ImageMask false /BitsPerComponent 8 /ColorSpace /DeviceGray";
    assert_eq!(
        with(entries, b"a"),
        picture(PictureKind::Pbm, b"P4\n8 1\n\x9e", 70)
    );
    for decode in ["0", "0.0", "<< >>", "()", "[]", "[1]", "[0 1]", "(01)"] {
        let entries = format!("{GREY} /Decode {decode}");
        assert_eq!(
            with(&entries, b"abcd"),
            picture(PictureKind::Pgm, FOUR, 70),
            "{decode}"
        );
    }
    let turned = format!("{GREY} /Decode (10)");
    assert_eq!(
        with(&turned, b"\x00\x01\xfe\xff"),
        picture(PictureKind::Pgm, b"P5\n2 2\n255\n\xff\xfe\x01\x00", 70)
    );
    for decode in [
        "null",
        "99 0 R",
        "7",
        "true",
        "/A",
        "[1 /A]",
        "[1 0 null]",
        "(1x)",
        "<< /A 1 >>",
    ] {
        let entries = format!("{GREY} /Decode {decode}");
        assert_eq!(with(&entries, b"abcd"), unread, "{decode}");
    }
}

#[test]
fn a_decode_list_referred_to_must_be_a_list() {
    for (other, want) in [
        ("0", NOTHING(NoPicture::Unreadable)),
        ("0.0", NOTHING(NoPicture::Unreadable)),
        ("<< >>", picture(PictureKind::Pgm, FOUR, 70)),
        ("[]", picture(PictureKind::Pgm, FOUR, 70)),
    ] {
        let entries = format!("{GREY} /Decode 5 0 R");
        let data = one_page(
            SQUARE,
            "/A 4 0 R",
            vec![image(&entries, b"abcd"), other.into()],
        );
        assert_eq!(read(data), want, "{other}");
    }
}

#[test]
fn a_picture_of_too_many_pixels_is_not_unpacked() {
    let entries = "/Width 10000 /Height 6001 /Filter /NoSuchFilter";
    assert_eq!(with(entries, b"x"), NOTHING(NoPicture::TooBig));
    let entries = "/Width 10000 /Height 6000 /Filter /NoSuchFilter";
    assert_eq!(with(entries, b"x"), NOTHING(NoPicture::Unreadable));
}

#[test]
fn colour_tables_that_go_round_are_an_end() {
    let entries = "/Width 2 /Height 2 /BitsPerComponent 8 /ColorSpace 5 0 R";
    let data = one_page(
        SQUARE,
        "/A 4 0 R",
        vec![image(entries, b"abcd"), b"[/Indexed 5 0 R 1 (ab)]".to_vec()],
    );
    assert_eq!(read(data), NOTHING(NoPicture::Unreadable));
}

#[test]
fn a_picture_past_what_may_be_unpacked_is_one_that_cannot_be_read() {
    let size = 76 * 1_000_000;
    let data = pdf_files::packed(b"", b"a", size, b"");
    let entries = "/Width 5000 /Height 5000 /ColorSpace /DeviceRGB /BitsPerComponent 8 \
                   /Filter /FlateDecode";
    let got = read(one_page(SQUARE, "/A 4 0 R", vec![image(entries, &data)]));
    assert_eq!(got, NOTHING(NoPicture::Unreadable));
}

/// What is made is held while it is made and given back after, and its work is counted
#[test]
fn the_picture_is_held_and_counted() {
    let pixels = 8 * pdf_files::MIB;
    let entries = "/Width 4096 /Height 2048 /ColorSpace /DeviceGray /BitsPerComponent 8 \
                   /Filter /FlateDecode";
    let data = one_page(
        SQUARE,
        "/A 4 0 R",
        vec![image(entries, &pdf_files::packed(b"", b"a", pixels, b""))],
    );
    let made = |held: u64, cells: u64| {
        let limits = Limits {
            held_bytes: held,
            cells,
            ..Limits::default()
        };
        let (got, budget) = read_with(data.clone(), limits, Reading::Plain);
        (matches!(got, Ok(PageFor::Picture { .. })), got, budget)
    };
    let mib = pdf_files::MIB as u64;
    // the file, the picture's bytes and the picture made of them
    assert_eq!(made(15 * mib, u64::MAX / 64).1, Err(PdfError::TooMuch));
    let (given, _, mut budget) = made(20 * mib, u64::MAX / 64);
    assert!(given);
    // all that was held is given back
    assert!(
        budget
            .hold(usize::try_from(19 * mib).unwrap_or(usize::MAX))
            .is_ok()
    );
    // unpacking takes a cell for each 16 bytes, and so does making the picture
    let unpacked = u64::try_from(pixels / 16).unwrap_or_default();
    assert!(!made(20 * mib, unpacked + unpacked / 2).0);
    assert!(made(20 * mib, 3 * unpacked).0);
}

/// Colour tables one on another, each unpacked from a stream, are let go one by one
#[test]
fn a_colour_table_is_let_go_once_read() {
    let mut space = "/DeviceGray".to_owned();
    for _ in 0..40 {
        space = format!("[/Indexed {space} 1 5 0 R]");
    }
    let entries = format!("/Width 1 /Height 1 /BitsPerComponent 8 /ColorSpace {space}");
    let table = pdf_files::packed(b"", b"a", pdf_files::MIB, b"");
    let data = one_page(
        SQUARE,
        "/A 4 0 R",
        vec![image(&entries, &[0]), flate("", &table)],
    );
    let limits = Limits {
        held_bytes: 8 * pdf_files::MIB as u64,
        ..Limits::default()
    };
    let got = read_with(data, limits, Reading::Plain).0;
    assert_eq!(got, picture(PictureKind::Pgm, b"P5\n1 1\n255\na", 70));
}

#[test]
fn a_number_that_is_slow_to_read_costs_its_reading() {
    // 750 figures, far from one: read for each of many places that name it
    let slow = format!("({}e-308)", "7".repeat(750)).into_bytes();
    let list = format!("{GREY} /Decode [{}]", "5 0 R ".repeat(99_000));
    let limits = Limits {
        cells: 6_000_000,
        ..Limits::default()
    };
    let data = one_page(
        SQUARE,
        "/A 4 0 R",
        vec![image(&list, b"abcd"), slow.clone()],
    );
    assert_eq!(
        read_with(data, limits, Reading::Plain).0,
        Err(PdfError::TooMuch)
    );
    // the page's box has four corners, so the figures are many pages'
    let box_of = "/MediaBox [(F) (F) (F) (F)]".replace('F', &format!("{}e-308", "7".repeat(750)));
    let data = one_page(&box_of, "/A 4 0 R", vec![image(GREY, b"abcd")]);
    let few = |cells| {
        let limits = Limits {
            cells,
            ..Limits::default()
        };
        read_with(data.clone(), limits, Reading::Plain).0
    };
    assert_eq!(few(1_500), Err(PdfError::TooMuch));
    assert!(few(20_000).is_ok());
}

#[test]
fn a_number_in_a_string_takes_an_underscore() {
    let data = one_page(
        "/MediaBox [(0) (0) (7_2) (72)]",
        "/A 4 0 R",
        vec![image("/Width 850 /Height 1 /Filter /DCTDecode", b"j")],
    );
    assert_eq!(read(data), picture(PictureKind::Jpg, b"j", 850));
    let turned = format!("{GREY} /Decode [(1_0e-1) 0]");
    assert_eq!(
        with(&turned, b"\x00\x01\xfe\xff"),
        picture(PictureKind::Pgm, b"P5\n2 2\n255\n\xff\xfe\x01\x00", 70)
    );
}

/// Parameters given as a list that the stream only refers to, and a list inside the list
#[test]
fn parameters_in_a_referred_or_nested_list() {
    let pack = |data: &[u8]| pdf_files::packed(data, b" ", 0, b"");
    let parms = |entries: &str, data: &[u8], other: &str| {
        let data = one_page(SQUARE, "/A 4 0 R", vec![image(entries, data), other.into()]);
        read(data)
    };
    let tiff = |k: u32, columns: u32, rows: u32| {
        let mut out = b"II\x2a\0\x08\0\0\0\x08\0".to_vec();
        for (tag, kind, value) in [
            (256u16, 4u16, columns),
            (257, 4, rows),
            (258, 3, 1),
            (259, 3, k),
            (262, 3, 0),
            (273, 4, 108),
            (278, 4, rows),
            (279, 4, 3),
        ] {
            out.extend(tag.to_le_bytes());
            out.extend(kind.to_le_bytes());
            out.extend(1u32.to_le_bytes());
            out.extend(value.to_le_bytes());
        }
        out.extend(b"\0\0fax");
        picture(PictureKind::Tif, &out, 70)
    };
    let fax = "/Width 9 /Height 7 /Filter /CCITTFaxDecode";
    // every dictionary of the list counts, the later over the earlier
    let referred = format!("{fax} /DecodeParms 5 0 R");
    assert_eq!(
        parms(&referred, b"fax", "[null << /K -1 /Columns 16 >>]"),
        tiff(4, 16, 7)
    );
    assert_eq!(
        parms(
            &referred,
            b"fax",
            "[<< /Columns 8 /K -1 >> 7 6 0 R << /Columns 16 >>]"
        ),
        tiff(4, 16, 7)
    );
    assert_eq!(
        parms(&referred, b"fax", "[<< /Columns (a) >> << /Columns 16 >>]"),
        NOTHING(NoPicture::Unreadable)
    );
    // a list written inside the list
    for nested in ["[[<< /K -1 /Columns 16 >>]]", "[5 0 R]"] {
        let entries = format!("{fax} /DecodeParms {nested}");
        assert_eq!(
            parms(&entries, b"fax", "[<< /K -1 /Columns 16 >>]"),
            tiff(4, 16, 7),
            "{nested}"
        );
    }
    // 0.4.2 undoes only the first filter of these; here each has its own of the list
    let chain = "/Width 9 /Height 7 /Filter [/FlateDecode /CCITTFaxDecode] /DecodeParms 5 0 R";
    assert_eq!(
        parms(chain, &pack(b"fax"), "[null << /K -1 /Columns 16 >>]"),
        tiff(4, 16, 7)
    );
    let twice = format!("{GREY} /Filter [/FlateDecode /FlateDecode] /DecodeParms 5 0 R");
    assert_eq!(
        parms(&twice, &pack(&pack(b"abcd")), "[null null]"),
        picture(PictureKind::Pgm, FOUR, 70)
    );
    // one predictor of a referred list is undone, and one referred to is read
    let predicted = pack(b"\x01a\x01\x01\x01");
    let one = format!("{GREY} /Filter /FlateDecode /DecodeParms 5 0 R");
    assert_eq!(
        parms(&one, &predicted, "[<< /Predictor 12 /Columns 4 >>]"),
        picture(PictureKind::Pgm, FOUR, 70)
    );
    let referred =
        format!("{GREY} /Filter /FlateDecode /DecodeParms << /Predictor 5 0 R /Columns 4 >>");
    assert_eq!(
        parms(&referred, &predicted, "12"),
        picture(PictureKind::Pgm, FOUR, 70)
    );
}

#[test]
fn a_colour_table_past_what_may_be_unpacked_is_one_that_cannot_be_read() {
    let table = pdf_files::packed(b"", b"a", 76 * 1_000_000, b"");
    let entries =
        "/Width 1 /Height 1 /BitsPerComponent 8 /ColorSpace [/Indexed /DeviceGray 1 5 0 R]";
    let data = one_page(
        SQUARE,
        "/A 4 0 R",
        vec![image(entries, &[0]), flate("", &table)],
    );
    assert_eq!(read(data), NOTHING(NoPicture::Unreadable));
}

/// Sizes, names and counts at their edges
#[test]
fn values_at_the_edges() {
    let unread = NOTHING(NoPicture::Unreadable);
    let not_read = NOTHING(NoPicture::NotAKindRead);
    let one = |entries: &str, data: &[u8]| with(&format!("/Width 2 /Height 1 {entries}"), data);
    // a colour table of one bit a pixel is no PBM
    let entries = "/BitsPerComponent 1 /ColorSpace [/Indexed /DeviceGray 1 (ab)]";
    assert_eq!(one(entries, b"ab"), not_read);
    // no bits said are eight
    let got = one("/ColorSpace /DeviceGray", b"ab");
    assert_eq!(got, picture(PictureKind::Pgm, b"P5\n2 1\n255\nab", 70));
    for entries in [
        "/Width 4611686018427387904 /Height 4",
        "/Width 4 /Height 4611686018427387904",
        "/Width 9223372036854775807 /Height 9223372036854775807",
    ] {
        assert_eq!(with(entries, b"x"), NOTHING(NoPicture::TooBig), "{entries}");
    }
    for table in [
        "[/Indexed /DeviceGray 1]",
        "[/Indexed /DeviceGray 1 (ab) 0]",
        "/Lab",
        "[/Lab << >>]",
    ] {
        let entries = format!("/BitsPerComponent 8 /ColorSpace {table}");
        assert_eq!(one(&entries, b"ab"), not_read, "{table}");
    }
    // an RGB table cut after the first byte of a colour: that colour is nought
    let entries = "/BitsPerComponent 8 /ColorSpace [/Indexed /DeviceRGB 1 <ffffff ff>]";
    assert_eq!(
        one(entries, &[0, 1]),
        picture(PictureKind::Pgm, b"P5\n2 1\n255\n\xff\x00", 70)
    );
    // /K 0 is group 3, and a null /Height is no rows
    for (entries, group, rows) in [
        ("/Height 7 /DecodeParms << /K 0 >>", 3, 7),
        ("/Height 7 /DecodeParms << /K -1 >>", 4, 7),
    ] {
        let got = with(&format!("/Width 9 /Filter /CCITTFaxDecode {entries}"), b"f");
        let bytes = match got {
            Ok(PageFor::Picture { bytes, .. }) => bytes,
            _ => Vec::new(),
        };
        assert_eq!(bytes.get(54), Some(&group), "{entries}");
        assert_eq!(bytes.get(30), Some(&rows), "{entries}");
    }
    // a colour table may be a fax too: its own TIFF's first bytes are the greys
    let entries =
        "/Width 2 /Height 1 /BitsPerComponent 8 /ColorSpace [/Indexed /DeviceGray 1 5 0 R]";
    let table = stream("/Filter /CCITTFaxDecode /Height null", b"f");
    let data = one_page(SQUARE, "/A 4 0 R", vec![image(entries, &[0, 1]), table]);
    assert_eq!(
        read(data),
        picture(PictureKind::Pgm, b"P5\n2 1\n255\nII", 70)
    );
    // a string as long as the longest filter's name is still a name
    let entries = format!("{GREY} /Filter (/RunLengthDecode)");
    assert_eq!(
        with(&entries, b"\x03abcd\x80"),
        picture(PictureKind::Pgm, FOUR, 70)
    );
    let got = one("/Filter /DCT", b"");
    assert_eq!(got, picture(PictureKind::Jpg, b"", 70));
    for decode in ["[/A]", "[null]", "[true]"] {
        assert_eq!(
            with(&format!("{GREY} /Decode {decode}"), b"abcd"),
            unread,
            "{decode}"
        );
    }
}

#[test]
fn a_box_and_a_turn_at_their_edges() {
    let dpi = |page: &str| {
        let data = one_page(
            page,
            "/A 4 0 R",
            vec![image("/Width 300 /Height 1 /Filter /DCTDecode", b"j")],
        );
        read(data)
    };
    // half of a half turn is on its side
    let got = dpi("/MediaBox [0 0 72 144] /Rotate 45");
    assert_eq!(got, picture(PictureKind::Jpg, b"j", 150));
    // a box so narrow that the resolution is past any number
    let got = dpi("/MediaBox [0 0 (5e-324) 72]");
    assert_eq!(got, NOTHING(NoPicture::Unreadable));
}

/// A page whose text passes a limit is still looked at for its picture
#[test]
fn a_page_whose_text_is_too_much_still_gives_its_picture() {
    let limits = Limits {
        cells: 60_000,
        ..Limits::default()
    };
    let words = pdf_files::packed(
        b"BT /F 12 Tf ",
        b"(abcdefgh) Tj ",
        2 * pdf_files::MIB,
        b"ET",
    );
    let page = "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources \
                << /Font << /F 5 0 R >> /XObject << /A 6 0 R >> >> >>";
    let data = file(
        &[
            CATALOG.into(),
            TREE.into(),
            page.into(),
            flate("", &words),
            pdf_files::FONT.into(),
            image(GREY, b"abcd"),
        ],
        "",
    );
    let got = read_with(data, limits, Reading::Plain).0;
    assert_eq!(got, picture(PictureKind::Pgm, FOUR, 70));
}

#[test]
fn a_page_that_is_not_there_is_damaged() {
    let (opened, mut budget) = pdf_files::open(one_page(SQUARE, "", vec![]));
    assert!(opened.is_ok());
    if let Ok(mut pdf) = opened {
        let got = page_for_words(&mut pdf, 1, Reading::Plain, &mut budget);
        assert_eq!(got, Err(PdfError::Damaged));
    }
}

#[test]
fn what_a_page_gives_is_not_in_its_debug_text() {
    let text = format!("{:?}", read(worded(&"secret".repeat(10))));
    let picture = format!("{:?}", with(GREY, b"abcd"));
    assert_eq!(
        (text.as_str(), picture.as_str()),
        ("Ok(Text)", "Ok(Picture(pgm, 70))")
    );
}
