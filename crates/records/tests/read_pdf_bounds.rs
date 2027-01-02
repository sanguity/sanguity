//! What the PDF reader counts and charges for, and the marks of a file it reads as pypdf 7.4.1 does

#[path = "common/pdf_files.rs"]
mod pdf_files;

use std::io::Write;
use std::sync::Arc;

use flate2::Compression;
use flate2::write::{GzEncoder, ZlibEncoder};
use records::import::{Budget, Limits};
use records::read::pdf::{Pdf, PdfError};

use pdf_files::*;

const TOO_MUCH: Result<String, PdfError> = Err(PdfError::TooMuch);
const DAMAGED: Result<String, PdfError> = Err(PdfError::Damaged);

/// The first page in layout and in plain mode, with at most `cells` of work
fn read_within(data: Vec<u8>, cells: u64) -> [Result<String, PdfError>; 2] {
    let limits = Limits {
        cells,
        ..Limits::default()
    };
    [false, true].map(|plain| {
        let mut budget = Budget::new(limits);
        let held = Held(Arc::new(data.clone()));
        let mut pdf = Pdf::open(&held, &limits.pdf, &mut budget)?;
        let read = if plain {
            pdf.plain_text(0, &mut budget)
        } else {
            pdf.layout_text(0, &mut budget)
        };
        read.map(|t| t.text)
    })
}

fn read(data: Vec<u8>) -> [Result<String, PdfError>; 2] {
    read_within(data, Limits::default().cells)
}

fn says(layout: &str, plain: &str) -> [Result<String, PdfError>; 2] {
    [Ok(layout.to_owned()), Ok(plain.to_owned())]
}

fn hello() -> [Result<String, PdfError>; 2] {
    says("hello", "hello")
}

/// `data` with the first `from` in it written as `to`
fn changed(mut data: Vec<u8>, from: &str, to: &str) -> Vec<u8> {
    let at = data.windows(from.len()).position(|w| w == from.as_bytes());
    assert!(at.is_some(), "{from}");
    if let Some(at) = at {
        data.splice(at..at + from.len(), to.bytes());
    }
    data
}

fn zipped(data: &[u8]) -> Vec<u8> {
    packed(data, b" ", 0, b"")
}

/// A page whose `/Font` lists `count` fonts, the objects 100 and on, by a table with their places or a stream that
/// says they are in the object stream 6
fn many_fonts(count: usize) -> String {
    let fonts: String = (0..count)
        .map(|i| format!("/F{i} {} 0 R ", 100 + i))
        .collect();
    format!(
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << {fonts}>> >> >>"
    )
}

/// Objects at the places given, then a cross-reference stream that says `rows` (kind, first, second) for the numbers
fn with_table_stream(objects: &[(u32, Vec<u8>)], rows: &[(u32, u8, u32)]) -> Vec<u8> {
    let mut out = b"%PDF-1.7\n".to_vec();
    let mut entries = Vec::new();
    for (n, body) in objects {
        entries.push((*n, 1u8, u32::try_from(out.len()).unwrap_or(0)));
        out.extend(format!("{n} 0 obj\n").into_bytes());
        out.extend(body);
        out.extend(b"\nendobj\n");
    }
    entries.extend_from_slice(rows);
    let index: String = entries.iter().map(|(n, _, _)| format!("{n} 1 ")).collect();
    let packed: Vec<u8> = entries
        .iter()
        .flat_map(|(_, kind, first)| {
            let mut row = vec![*kind];
            row.extend(first.to_be_bytes());
            row.push(0);
            row
        })
        .collect();
    let at = out.len();
    let said = format!("/Type /XRef /Size 2000 /W [1 4 1] /Index [{index}] /Root 1 0 R");
    out.extend(b"7 0 obj\n");
    out.extend(stream(&said, &packed));
    out.extend(format!("\nendobj\nstartxref\n{at}\n%%EOF\n").into_bytes());
    out
}

fn in_one_object_stream(count: usize, object_stream: Vec<u8>) -> Vec<u8> {
    let objects = [
        (1, CATALOG.into()),
        (2, TREE.into()),
        (3, many_fonts(count).into_bytes()),
        (4, stream("", HELLO)),
        (6, object_stream),
    ];
    let rows: Vec<(u32, u8, u32)> = (0..count).map(|i| (100 + i as u32, 2, 6)).collect();
    with_table_stream(&objects, &rows)
}

#[test]
fn many_small_trailers_are_held_to_the_files_objects() {
    let mut data = content(HELLO);
    data = changed(data, "startxref\n", "startxref\n99999");
    data.extend(b"trailer<<>>\n".repeat(1_500_000));
    assert!(data.len() < 20 * MIB);
    assert_eq!(read(data), [TOO_MUCH, TOO_MUCH]);
    // each counts as an object the file has
    let mut limits = Limits::default();
    limits.pdf.objects = 1_000;
    let opened = |trailers: usize| {
        let mut data = changed(content(HELLO), "startxref\n", "startxref\n99999");
        data.extend(b"trailer<<>>\n".repeat(trailers));
        let mut budget = Budget::new(limits);
        Pdf::open(&Held(Arc::new(data)), &limits.pdf, &mut budget).map(|p| p.pages())
    };
    assert_eq!(opened(100), Ok(1));
    assert_eq!(opened(2_000), Err(PdfError::TooMuch));
}

#[test]
fn trailers_that_share_a_comment_are_charged_for_it_each() {
    let mut data = changed(content(HELLO), "startxref\n", "startxref\n99999");
    data.extend(b"trailer<<%".repeat(4_000));
    data.extend(b"\n>>\n");
    assert_eq!(read_within(data.clone(), 460_000), [TOO_MUCH, TOO_MUCH]);
    assert_eq!(read(data), hello());
}

#[test]
fn white_space_before_each_object_of_an_object_stream_is_charged() {
    let count = 200;
    let pairs: String = (0..count).map(|i| format!("{} {i} ", 100 + i)).collect();
    let mut data = pairs.clone().into_bytes();
    data.extend(b" ".repeat(MIB));
    data.extend(FONT.bytes());
    let entries = format!("/Type /ObjStm /N {count} /First {}", pairs.len());
    let data = in_one_object_stream(count, flate(&entries, &zipped(&data)));
    assert_eq!(read_within(data.clone(), 2_000_000), [TOO_MUCH, TOO_MUCH]);
    assert!(read(data)[1].is_ok());
}

#[test]
fn numbers_of_many_figures_before_an_object_stream_s_objects_cost_what_reading_them_takes() {
    // one object that is the page's font, then 2,000 pairs of numbers that name none
    let pairs = format!("100 0 {}", format!("{LONG} {LONG} ").repeat(2_000));
    let entries = format!("/Type /ObjStm /N 2001 /First {}", pairs.len());
    let data = format!("{pairs}{FONT}").into_bytes();
    let data = in_one_object_stream(1, flate(&entries, &zipped(&data)));
    assert_eq!(read_within(data.clone(), 100_000), [TOO_MUCH, TOO_MUCH]);
    assert!(read_within(data, 800_000).iter().all(Result::is_ok));
}

#[test]
fn white_space_before_each_object_of_the_file_is_charged() {
    let count = 300;
    let mut objects = vec![
        (1, CATALOG.into()),
        (2, TREE.into()),
        (3, many_fonts(count).into_bytes()),
        (4, stream("", HELLO)),
    ];
    objects.push((5, b" ".repeat(MIB)));
    // every font's place is a byte of that run of white space, which ends before no header
    let mut data = with_table_stream(&objects, &[]);
    let run = data
        .windows(64)
        .position(|w| w.iter().all(|&b| b == b' '))
        .unwrap_or(0);
    let rows: Vec<(u32, u8, u32)> = (0..count)
        .map(|i| (100 + i as u32, 1, (run + i) as u32))
        .collect();
    data = with_table_stream(&objects, &rows);
    assert_eq!(read_within(data, 2_000_000), [TOO_MUCH, TOO_MUCH]);
}

#[test]
fn an_object_stream_that_cant_be_unpacked_is_tried_once_and_charged() {
    let inside = packed(b"", b" ", 8 * MIB, b"");
    let entries = "/Type /ObjStm /N 1 /First 4 /Filter [/FlateDecode /Unheard]";
    let data = in_one_object_stream(100, stream(entries, &inside));
    let [_, plain] = read_within(data.clone(), 2_000_000);
    assert_eq!(plain, DAMAGED);
    assert_eq!(read_within(data, 300_000), [TOO_MUCH, TOO_MUCH]);
}

#[test]
fn free_entries_are_counted_against_the_files_objects() {
    let mut limits = Limits::default();
    limits.pdf.objects = 100;
    let opened = |free: usize| {
        let entries = format!("0 {}\n{}", free + 6, "0000000000 65535 f \n".repeat(free));
        let data = changed(content(HELLO), "0 6\n", &entries);
        let mut budget = Budget::new(limits);
        Pdf::open(&Held(Arc::new(data)), &limits.pdf, &mut budget).map(|p| p.pages())
    };
    assert_eq!(opened(40), Ok(1));
    assert_eq!(opened(200), Err(PdfError::TooMuch));
}

#[test]
fn a_startxref_below_nought_is_nought() {
    let data = changed(content(HELLO), "startxref\n", "startxref\n-");
    assert_eq!(open(data.clone()).0.map(|p| p.pages()), Ok(1));
    assert_eq!(read(data), hello());
}

#[test]
fn of_one_number_twice_in_an_object_stream_the_first_stands() {
    let plain = "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>";
    let other = "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding << /Differences [104 /j] >> >>";
    let pairs = format!("100 0 100 {} ", plain.len() + 1);
    let data = format!("{pairs}{plain} {other}");
    let entries = format!("/Type /ObjStm /N 2 /First {}", pairs.len());
    let data = in_one_object_stream(1, flate(&entries, &zipped(data.as_bytes())));
    let data = changed(data, "/F0 100", "/F1 100");
    assert_eq!(read(data), hello());
}

#[test]
fn a_dictionary_that_ends_early_has_no_stream() {
    let mut contents = format!("<< /Length {} /A ) >>\nstream\n", HELLO.len()).into_bytes();
    contents.extend(HELLO);
    contents.extend(b"\nendstream");
    let data = page(contents, FONT.into(), Vec::new());
    assert_eq!(read(data), says("", ""));
}

#[test]
fn a_filters_short_name_is_for_an_image_in_a_page_alone() {
    for name in ["/Fl", "/AHx", "/A85", "/RL", "/LZW"] {
        let entries = format!("/Filter {name}");
        let full = page(stream(&entries, b"78>"), FONT.into(), Vec::new());
        assert_eq!(read(full), [DAMAGED, DAMAGED], "{name}");
        let empty = page(stream(&entries, b""), FONT.into(), Vec::new());
        assert_eq!(read(empty), says("", ""), "{name}");
    }
}

#[test]
fn a_crypt_filter_without_a_name_changes_nothing() {
    let said = |entries: &str| read(page(stream(entries, HELLO), FONT.into(), Vec::new()));
    assert_eq!(said("/Filter /Crypt"), hello());
    assert_eq!(
        said("/Filter /Crypt /DecodeParms << /Name /Identity >>"),
        [DAMAGED, DAMAGED]
    );
    assert_eq!(
        said("/Filter /Crypt /DecodeParms << /Type /CryptFilterDecodeParms >>"),
        [DAMAGED, DAMAGED]
    );
}

#[test]
fn a_reference_in_a_page_s_own_content_is_unreadable() {
    let of = |data: &str| read(content(data.as_bytes()));
    assert_eq!(of("BT /F1 12 Tf 5 0 R (a) Tj ET"), [DAMAGED, DAMAGED]);
    assert_eq!(of("BT /F1 12 Tf [5 0 R (a)] TJ ET"), [DAMAGED, DAMAGED]);
    assert_eq!(of("BT /F1 12 Tf (a) Tj <</A 1"), [DAMAGED, DAMAGED]);
    assert_eq!(of("BT /F1 12 Tf << /A ) >> (a) Tj ET"), [DAMAGED, DAMAGED]);
}

#[test]
fn an_object_with_an_unreadable_header_is_not_there() {
    let font = changed(content(HELLO), "5 0 obj", "x 0 obj");
    assert_eq!(
        read(font),
        says("", "\u{fffd}\u{fffd}\u{fffd}\u{fffd}\u{fffd}")
    );
    let contents = changed(content(HELLO), "4 0 obj", "x 0 obj");
    assert_eq!(read(contents), says("", ""));
}

#[test]
fn a_negative_font_size_turns_the_lines_as_it_turns_the_letters() {
    let of = |data: &str| read(content(data.as_bytes()));
    assert_eq!(
        of("BT /F1 -12 Tf 72 700 Td (hello) Tj 0 -20 Td (world) Tj ET"),
        says("hello\nworld", "hello\nworld\n")
    );
    assert_eq!(
        of("BT /F1 -12 Tf 72 700 Td (hello) Tj 0 40 Td (world) Tj ET"),
        says("world\nhello", "hello\nworld\n")
    );
}

/// The bits of a deflate stream, the first of each byte lowest
#[derive(Default)]
struct Bits {
    out: Vec<u8>,
    used: usize,
}

impl Bits {
    fn bit(&mut self, bit: u32) {
        if self.used.is_multiple_of(8) {
            self.out.push(0);
        }
        if let Some(last) = self.out.last_mut() {
            *last |= u8::from(bit != 0) << (self.used % 8);
        }
        self.used += 1;
    }

    /// A Huffman code, its highest bit first
    fn code(&mut self, code: u32, bits: u32) {
        (0..bits).rev().for_each(|i| self.bit((code >> i) & 1));
    }
}

#[test]
fn flate_data_is_not_read_past_its_first_error() {
    // one block of the fixed codes: the text, a copy from 16,385 bytes back, further than there is, and more text
    let mut bits = Bits::default();
    for b in [1, 1, 0] {
        bits.bit(b);
    }
    let literal = |bits: &mut Bits, text: &[u8]| {
        text.iter().for_each(|&b| bits.code(0x30 + u32::from(b), 8));
    };
    literal(&mut bits, b"BT /F1 12 Tf 72 700 Td (hello) Tj ET          ");
    bits.code(1, 7);
    bits.code(28, 5);
    (0..13).for_each(|_| bits.bit(0));
    literal(&mut bits, b" BT /F1 12 Tf (more) Tj ET");
    bits.code(0, 7);
    let mut data = vec![0x78, 0x9c];
    data.extend(bits.out);
    data.extend([0; 12]);
    let data = page(flate("", &data), FONT.into(), Vec::new());
    assert_eq!(read(data), hello());
}

#[test]
fn a_gzip_stream_is_read() {
    let mut z = GzEncoder::new(Vec::new(), Compression::best());
    assert!(z.write_all(HELLO).is_ok());
    let data = z.finish().unwrap_or_default();
    assert_eq!(
        read(page(flate("", &data), FONT.into(), Vec::new())),
        hello()
    );
}

#[test]
fn a_gzip_stream_s_header_is_passed_over_as_zlib_passes_it() {
    let mut z = GzEncoder::new(Vec::new(), Compression::best());
    assert!(z.write_all(HELLO).is_ok());
    let plain = z.finish().unwrap_or_default();
    let body = plain.get(10..).unwrap_or_default();
    let read_of = |data: &[u8]| read(page(flate("", data), FONT.into(), Vec::new()));
    // an extra field, a name, a comment and the header's own check
    let mut head = vec![0x1f, 0x8b, 8, 2 | 4 | 8 | 16, 0, 0, 0, 0, 0, 3];
    head.extend(b"\x02\x00xyname\x00comment\x00");
    let check = crc32fast::hash(&head).to_le_bytes();
    let full = [head.as_slice(), check.get(..2).unwrap_or_default(), body].concat();
    assert_eq!(read_of(&full), hello());
    // a check of the header that is wrong, a method or a flag there is none of, and a header that ends early
    let wrong = [head.as_slice(), &[0, 0], body].concat();
    for data in [wrong.as_slice(), full.get(..15).unwrap_or_default()] {
        assert_eq!(read_of(data), says("", ""));
    }
    for (at, byte) in [(2, 7), (3, 0x20)] {
        let mut data = plain.clone();
        if let Some(b) = data.get_mut(at) {
            *b = byte;
        }
        assert_eq!(read_of(&data), says("", ""));
    }
    // what follows the compressed bytes says nothing, wrong or missing
    let short = plain
        .get(..plain.len().saturating_sub(8))
        .unwrap_or_default();
    let mut wrong_end = plain.clone();
    if let Some(b) = wrong_end.last_mut() {
        *b ^= 1;
    }
    for data in [short, &wrong_end] {
        assert_eq!(read_of(data), hello());
    }
}

#[test]
fn a_damaged_stream_past_5_million_bytes_is_refused() {
    let text = |bytes: usize| {
        let mut z = ZlibEncoder::new(Vec::new(), Compression::none());
        assert!(z.write_all(HELLO).is_ok());
        assert!(z.write_all(&b" ".repeat(bytes)).is_ok());
        let mut data = z.finish().unwrap_or_default();
        // the third stored block says a length that its complement doesn't
        let mut at = 2;
        for _ in 0..2 {
            let said = data.get(at + 1..at + 3).unwrap_or_default();
            at += 5 + said.iter().rev().fold(0, |n, &b| n * 256 + usize::from(b));
        }
        data.iter_mut().skip(at + 1).take(4).for_each(|b| *b = 0x55);
        read(page(flate("", &data), FONT.into(), Vec::new()))
    };
    assert_eq!(text(4_000_000), hello());
    assert_eq!(text(6_000_000), [TOO_MUCH, TOO_MUCH]);
}

#[test]
fn a_reference_to_a_number_below_nought_names_nothing() {
    let said = |to: &str| read(changed(content(HELLO), "/Contents 4 0 R", to));
    assert_eq!(said("/Contents -4 0 R"), says("", ""));
    assert_eq!(said("/Contents +4 0 R"), hello());
}

/// The first page in plain mode, with at most `held` bytes in memory at once
fn read_holding(data: &[u8], held: usize) -> Result<String, PdfError> {
    let limits = Limits {
        held_bytes: held as u64,
        ..Limits::default()
    };
    let mut budget = Budget::new(limits);
    let file = Held(Arc::new(data.to_vec()));
    let mut pdf = Pdf::open(&file, &limits.pdf, &mut budget)?;
    pdf.plain_text(0, &mut budget).map(|t| t.text)
}

#[test]
fn a_predictor_s_rows_are_charged_as_they_are_made() {
    let entries = "/DecodeParms << /Predictor 12 /Columns 249999 /Colors 16 >>";
    let row = flate(entries, &zipped(b"\x00"));
    let data = page(row, FONT.into(), Vec::new());
    assert_eq!(read_within(data, 200_000), [TOO_MUCH, TOO_MUCH]);
}

#[test]
fn an_object_stream_s_data_is_not_taken_before_its_filter_is_known() {
    // the font is in a stream whose filter's name is in another, and so on through four of them
    let level = |number: u32, object: &str, filter: &str| {
        let head = format!("{number} 0 ");
        let mut data: Vec<u8> = format!("{head}{object}")
            .bytes()
            .flat_map(|b| format!("{b:02x}").into_bytes())
            .collect();
        data.extend(b" ".repeat(8 * MIB));
        data.push(b'>');
        let entries = format!("/Type /ObjStm /N 1 /First {} /Filter {filter}", head.len());
        stream(&entries, &data)
    };
    let objects = [
        (1, CATALOG.into()),
        (2, TREE.into()),
        (3, PAGE.replace("5 0 R", "100 0 R").into_bytes()),
        (4, stream("", HELLO)),
        (20, level(100, FONT, "30 0 R")),
        (21, level(30, "/ASCIIHexDecode", "31 0 R")),
        (22, level(31, "/ASCIIHexDecode", "32 0 R")),
        (23, level(32, "/ASCIIHexDecode", "/ASCIIHexDecode")),
    ];
    let rows = [(100, 2, 20), (30, 2, 21), (31, 2, 22), (32, 2, 23)];
    let data = with_table_stream(&objects, &rows);
    let file = data.len();
    assert_eq!(read_holding(&data, file + 15 * MIB), Ok("hello".to_owned()));
    assert_eq!(read_holding(&data, file + 5 * MIB), TOO_MUCH);
}

#[test]
fn the_operands_of_an_operator_are_held() {
    let data = format!("BT /F1 12 Tf (a) {}Tj ET", "<<>> ".repeat(200_000));
    let data = content(data.as_bytes());
    assert_eq!(read_holding(&data, 8 * MIB), TOO_MUCH);
    assert_eq!(read_holding(&data, 128 * MIB), Ok("a".to_owned()));
}

/// A page of one font, the objects in `more` from number 6
fn with_font(font: &str, shown: &str, more: Vec<Vec<u8>>) -> Vec<u8> {
    let shown = format!("BT /F1 12 Tf 72 700 Td ({shown}) Tj ET");
    page(stream("", shown.as_bytes()), font.into(), more)
}

const MAPPED: &str = "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /ToUnicode 6 0 R >>";

/// A `/ToUnicode` map of 7 MiB of blanks, then the `lines`
fn long_map(lines: &[u8]) -> Vec<u8> {
    flate("", &packed(b"", b" ", 7 * MIB, lines))
}

#[test]
fn a_map_is_held_while_it_is_read() {
    // beside the map's own bytes are the 65536 codes it gives
    let lines = b"\nbeginbfrange\n<0000> <FFFF> <0000>\nendbfrange\n";
    let data = with_font(MAPPED, "hello", vec![long_map(lines)]);
    assert_eq!(read_holding(&data, data.len() + 13 * MIB), TOO_MUCH);
    assert_eq!(
        read_holding(&data, data.len() + 24 * MIB),
        Ok("hello".to_owned())
    );
}

#[test]
fn a_string_a_code_is_given_is_held_while_the_font_is_read() {
    let strings: String = (0..256)
        .map(|i| format!("({i:03}{}) ", "n".repeat(40 * 1024)))
        .collect();
    let font = format!(
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /ToUnicode 6 0 R \
         /Encoding << /Differences [0 {strings}] >> >>"
    );
    let map = long_map(b"\nbeginbfchar\n<68> <0048>\nendbfchar\n");
    let data = with_font(&font, "h", vec![map]);
    assert_eq!(read_holding(&data, data.len() + 23 * MIB), TOO_MUCH);
    assert_eq!(
        read_holding(&data, data.len() + 40 * MIB),
        Ok("H".to_owned())
    );
}

/// The font, object 5, whose descriptor says its flags by an object of a stream of 7 MiB that isn't kept
fn flags_said_in_a_long_stream(font: &str) -> Vec<u8> {
    let inside = packed(b"", b" ", 7 * MIB, b"");
    let objects = [
        (1, CATALOG.into()),
        (2, TREE.into()),
        (3, PAGE.into()),
        (4, stream("", HELLO)),
        (5, font.into()),
        // a count below nought: nothing is read from the stream
        (200, flate("/Type /ObjStm /N -1 /First 4", &inside)),
    ];
    with_table_stream(&objects, &[(9, 2, 200)])
}

#[test]
fn widths_given_by_ranges_are_held_while_the_descriptor_is_read() {
    let ranges = "0 65535 500 65536 95535 500";
    let font = format!(
        "<< /Type /Font /Subtype /Type0 /BaseFont /Made /Encoding /WinAnsiEncoding \
         /DescendantFonts [<< /Type /Font /Subtype /CIDFontType2 /W [{ranges}] \
         /FontDescriptor << /Flags 9 0 R >> >>] >>"
    );
    let data = flags_said_in_a_long_stream(&font);
    assert_eq!(read_holding(&data, data.len() + 9 * MIB), TOO_MUCH);
    assert_eq!(
        read_holding(&data, data.len() + 20 * MIB),
        Ok("\u{fffd}".repeat(5))
    );
}

/// A page that draws the form, object 6, twenty times
fn drawn_often(form: Vec<u8>) -> Vec<u8> {
    page(
        stream("", "/X Do ".repeat(20).as_bytes()),
        FONT.into(),
        vec![form],
    )
}

const FORM: &str =
    "/Type /XObject /Subtype /Form /BBox [0 0 1 1] /Resources << /Font << /F1 5 0 R >> >>";

#[test]
fn a_form_drawn_again_and_again_is_held_once_at_a_time() {
    // it ends in operands that no operator takes
    let tail = format!("BT /F1 12 Tf (a) Tj ET {}", "<<>> ".repeat(3_000));
    let form = packed(b"", b" ", MIB, tail.as_bytes());
    let data = drawn_often(flate(FORM, &form));
    assert_eq!(read_holding(&data, 8 * MIB), Ok(vec!["a"; 20].join("\n")));
}

#[test]
fn a_form_that_can_t_be_unpacked_leaves_nothing_held() {
    // rows of 1024 bytes, and the last one of a kind there is none of
    let rows = packed(b"", &[0; 1024], MIB, &[9; 1024]);
    let entries = format!("{FORM} /DecodeParms << /Predictor 12 /Columns 1023 >>");
    let data = drawn_often(flate(&entries, &rows));
    assert_eq!(read_holding(&data, 8 * MIB), Ok(String::new()));
}

#[test]
fn a_file_that_is_refused_leaves_nothing_held() {
    // pages are listed, then a node whose pages are no list
    let kids = format!("{}6 0 R", "3 0 R ".repeat(500));
    let tree = format!("<< /Type /Pages /Kids [{kids}] >>");
    let objects = [
        CATALOG.into(),
        tree.into(),
        PAGE.into(),
        stream("", HELLO),
        FONT.into(),
        "<< /Type /Pages /Kids 7 >>".into(),
    ];
    let data = Held(Arc::new(file(&objects, "")));
    let limits = Limits {
        held_bytes: 4 * MIB as u64,
        ..Limits::default()
    };
    let mut budget = Budget::new(limits);
    for _ in 0..200 {
        let opened = Pdf::open(&data, &limits.pdf, &mut budget).map(|p| p.pages());
        assert_eq!(opened, Err(PdfError::Damaged));
        budget.next_file();
    }
}

#[test]
fn a_word_starting_with_n_that_is_not_null_is_not_read() {
    let data = changed(content(HELLO), "/Root 1 0 R", "/Root 1 0 n");
    assert_eq!(read(data), hello());
}

/// A page whose font is the object 100, said by a cross-reference stream to be in the object stream 6, with `rows`
/// said before it
fn font_said_after(rows: &[(u32, u8, u32)]) -> Vec<u8> {
    let head = "100 0 ";
    let inside = format!("{head}{FONT}");
    let entries = format!("/Type /ObjStm /N 1 /First {}", head.len());
    let objects = [
        // first, and asked for by nothing
        (9, b"0".to_vec()),
        (1, CATALOG.into()),
        (2, TREE.into()),
        (3, PAGE.replace("5 0 R", "100 0 R").into_bytes()),
        (4, stream("", HELLO)),
        (6, stream(&entries, inside.as_bytes())),
    ];
    let rows = [rows, &[(100, 2, 6)]].concat();
    with_table_stream(&objects, &rows)
}

#[test]
fn of_a_table_row_of_no_known_kind_only_the_kind_is_read() {
    // so the rows after it are read from a byte further on, and the font's is lost
    let unknown = says("", &"\u{fffd}".repeat(5));
    assert_eq!(read(font_said_after(&[(99, 33, 0)])), unknown);
    assert_eq!(read(font_said_after(&[])), hello());
}

#[test]
fn a_table_stream_s_index_may_start_below_nought_or_be_written_as_a_string() {
    for start in ["-1", "(9)"] {
        let data = changed(
            font_said_after(&[]),
            "/Index [9 1 ",
            &format!("/Index [{start} 1 "),
        );
        assert_eq!(read(data), hello(), "{start}");
    }
}

#[test]
fn an_object_stream_that_isn_t_kept_is_let_go() {
    let count = 20;
    let inside = zipped(&b" ".repeat(MIB));
    let mut objects = vec![
        (1, CATALOG.into()),
        (2, TREE.into()),
        (3, many_fonts(count).into_bytes()),
        (4, stream("", HELLO)),
    ];
    // a count below nought: nothing is read from the stream
    let kept = |i: usize| {
        (
            200 + i as u32,
            flate("/Type /ObjStm /N -1 /First 4", &inside),
        )
    };
    objects.extend((0..count).map(kept));
    let rows: Vec<(u32, u8, u32)> = (0..count)
        .map(|i| (100 + i as u32, 2, 200 + i as u32))
        .collect();
    let data = with_table_stream(&objects, &rows);
    assert_eq!(read_holding(&data, 8 * MIB), Ok("\u{fffd}".repeat(5)));
}

#[test]
fn what_is_taken_back_of_a_damaged_stream_is_no_longer_held() {
    // its checksum is wrong, which shows when all is unpacked: it is unpacked again up to there
    let mut data = packed(HELLO, b" ", 20 * MIB, b"");
    if let Some(last) = data.last_mut() {
        *last ^= 1;
    }
    let data = page(flate("", &data), FONT.into(), Vec::new());
    assert_eq!(read_holding(&data, 30 * MIB), Ok("hello".to_owned()));
}

#[test]
fn a_kept_object_stream_makes_way_for_one_that_has_no_room_beside_it() {
    // the page's two fonts are each in a stream of its own, and its content is long
    let held = |number: u32, size: usize| {
        let head = format!("{number} 0 ");
        let first = head.len();
        let data = packed(format!("{head}{FONT}").as_bytes(), b" ", size, b"");
        flate(&format!("/Type /ObjStm /N 1 /First {first}"), &data)
    };
    let fonts = "/Font << /F1 100 0 R /F2 101 0 R >>";
    let page = PAGE.replace("/Font << /F1 5 0 R >>", fonts);
    let objects = [
        (1, CATALOG.into()),
        (2, TREE.into()),
        (3, page.into_bytes()),
        (4, flate("", &packed(HELLO, b" ", 20 * MIB, b""))),
        (200, held(100, 30 * MIB)),
        (201, held(101, 70 * MIB)),
    ];
    let data = with_table_stream(&objects, &[(100, 2, 200), (101, 2, 201)]);
    // in layout mode the fonts are read before the content
    let limits = Limits {
        held_bytes: 112 * MIB as u64,
        ..Limits::default()
    };
    let mut budget = Budget::new(limits);
    let file = Held(Arc::new(data));
    let read = Pdf::open(&file, &limits.pdf, &mut budget)
        .and_then(|mut pdf| pdf.layout_text(0, &mut budget));
    assert_eq!(read.map(|t| t.text), Ok("hello".to_owned()));
}

#[test]
fn a_text_a_code_stands_for_is_charged_each_time_it_is_shown() {
    let map = format!("beginbfchar\n<68> <{}>\nendbfchar\n", "0061".repeat(256));
    let shown = "h".repeat(4_000);
    let data = with_font(MAPPED, &shown, vec![stream("", map.as_bytes())]);
    assert_eq!(read_within(data, 40_000), [TOO_MUCH, TOO_MUCH]);
}

#[test]
fn a_glyph_s_long_name_is_charged_each_time_it_is_shown() {
    let font = format!(
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica \
         /Encoding << /Differences [104 /{}] >> >>",
        "n".repeat(4_000)
    );
    let data = with_font(&font, &"h".repeat(500), Vec::new());
    assert_eq!(read_within(data, 60_000), [TOO_MUCH, TOO_MUCH]);
}

#[test]
fn a_stream_read_again_a_byte_at_a_time_is_charged_for_each() {
    // letters that don't pack small, in a comment, and then a wrong checksum
    let mut seed = 1u32;
    let letters = (0..60_000).map(|_| {
        seed = seed.wrapping_mul(1_103_515_245).wrapping_add(12_345);
        b'A' + u8::try_from((seed >> 16) % 26).unwrap_or(0)
    });
    let mut said = [HELLO, b"\n%"].concat();
    said.extend(letters);
    let mut data = packed(&said, b" ", 0, b"");
    if let Some(last) = data.last_mut() {
        *last ^= 1;
    }
    let data = page(flate("", &data), FONT.into(), Vec::new());
    assert_eq!(read_within(data, 40_000), [TOO_MUCH, TOO_MUCH]);
}

/// One page whose content is `data`, packed
fn showing(data: &[u8]) -> Vec<u8> {
    page(flate("", &zipped(data)), FONT.into(), Vec::new())
}

const OPEN: &str = "BT /F1 12 Tf 72 700 Td ";

#[test]
fn images_whose_mark_is_far_off_are_looked_through_once() {
    // each image's own end is near; its filter's end mark is a megabyte on
    for (filter, far) in [
        ("AHx", b">".as_slice()),
        ("RL", b"\x80"),
        ("A85", b"~> EI "),
        ("DCT", b"\xff\xd9 EI "),
    ] {
        let images = format!("BI /F /{filter} ID  EI ").repeat(60_000);
        let data = [images.as_bytes(), far].concat();
        let read = read_within(showing(&data), 2_000_000);
        assert!(!read.contains(&TOO_MUCH), "{filter}: {read:?}");
    }
}

#[test]
fn strings_shown_in_text_objects_in_one_another_are_charged_at_each_end() {
    let data = format!(
        "/F1 12 Tf {}{}{}",
        "q BT ".repeat(470),
        "() Tj ".repeat(20_000),
        "ET Q ".repeat(470)
    );
    assert_eq!(
        read_within(showing(data.as_bytes()), 2_000_000)[0],
        TOO_MUCH
    );
}

/// A page whose font `font` names the objects `more`, showing `data`
fn with(data: &str, font: &str, more: Vec<Vec<u8>>) -> Vec<u8> {
    page(flate("", &zipped(data.as_bytes())), font.into(), more)
}

#[test]
fn a_code_that_stands_for_many_characters_costs_them() {
    let map = format!("beginbfchar\n<61> <{}>\nendbfchar", "0041".repeat(15));
    let data = format!("{OPEN}({}) Tj ET", "a".repeat(200_000));
    let data = with(&data, MAPPED, vec![flate("", &zipped(map.as_bytes()))]);
    assert_eq!(read_within(data, 250_000)[1], TOO_MUCH);
}

#[test]
fn each_mapping_of_a_character_map_costs_more_than_a_byte_of_it() {
    let map = b"beginbfrange\n<0000> <FFFF> <00410041004100410041004100410041>\nendbfrange";
    let data = with(HELLO_SHOWN, MAPPED, vec![flate("", &zipped(map))]);
    assert_eq!(read_within(data, 300_000), [TOO_MUCH, TOO_MUCH]);
}

const HELLO_SHOWN: &str = "BT /F1 12 Tf 72 700 Td (hello) Tj ET";

#[test]
fn each_element_of_an_operand_costs_two_and_each_array_or_dictionary_eight_more() {
    let nested = |open: &str, close: &str| {
        let one = format!("{}0{} x ", open.repeat(50), close.repeat(50));
        showing(format!("{}{OPEN}(a) Tj ET", one.repeat(1_000)).as_bytes())
    };
    // 51,000 elements, 50,000 of them arrays or dictionaries
    for (open, close) in [("[", "]"), ("<</a ", ">>")] {
        let read = read_within(nested(open, close), 700_000);
        assert!(read.iter().all(Result::is_ok), "{open}: {read:?}");
        let refused = read_within(nested(open, close), 490_000);
        assert_eq!(refused, [TOO_MUCH, TOO_MUCH], "{open}");
    }
}

#[test]
fn a_long_string_after_other_operands_is_read() {
    let literal = format!("({})", "a".repeat(70_000));
    let hex = format!("<{}>", "61".repeat(70_000));
    for long in [literal, hex] {
        let data = showing(format!("{OPEN}{long} Tj ET").as_bytes());
        for text in read_within(data, Limits::default().cells) {
            let read = text.as_ref().map(|t| t.matches('a').count());
            assert_eq!(read, Ok(70_000));
        }
    }
}

#[test]
fn the_room_asked_to_read_a_long_string_is_given_back_after_it() {
    // each asks for twice what is left of the content while it is read: 30 MB in all, 3 MB at once
    let long = format!("({}) x ", "a".repeat(70_000)).repeat(20);
    let data = showing(format!("{long}{HELLO_SHOWN}").as_bytes());
    assert_eq!(read_holding(&data, 12 * MIB).as_deref(), Ok("hello"));
}

#[test]
fn each_character_of_a_name_shown_costs_one() {
    // 200,000 characters in all, shown by their names
    let shown = format!("/{} Tj ", "a".repeat(4_000)).repeat(50);
    let data = showing(format!("{OPEN}{shown}ET").as_bytes());
    assert_eq!(read_within(data.clone(), 150_000), [TOO_MUCH, TOO_MUCH]);
    assert!(read_within(data, 600_000).iter().all(Result::is_ok));
}

#[test]
fn each_code_that_differences_name_costs_eight() {
    let fonts: String = (0..100)
        .map(|n| format!("/f{n}<</Encoding<</Differences 6 0 R>>>>"))
        .collect();
    let page_object = format!(
        "<< /Type /Page /Parent 2 0 R /Contents 4 0 R /Resources << /Font << {fonts} >> >> >>"
    );
    let names = format!("[{}]", "/uni0041 ".repeat(256)).into_bytes();
    let objects = [
        CATALOG.into(),
        TREE.into(),
        page_object.into_bytes(),
        stream("", HELLO),
        FONT.into(),
        names,
    ];
    // 25,600 codes
    assert_eq!(
        read_within(file(&objects, ""), 200_000),
        [TOO_MUCH, TOO_MUCH]
    );
}

#[test]
fn a_font_named_by_a_list_or_a_dictionary_leaves_the_page_unread() {
    // pypdf can't look one up: neither can be a key
    for name in ["[1]", "<< /A 1 >>"] {
        let data = showing(format!("{OPEN}{name} 12 Tf (a) Tj ET").as_bytes());
        let read = read_within(data, Limits::default().cells);
        assert_eq!(read, [Err(PdfError::Damaged), Err(PdfError::Damaged)]);
    }
}

/// LZW data that is these codes, all nine bits wide
fn lzw_codes(codes: &[u32]) -> Vec<u8> {
    let (mut held, mut bits, mut out) = (0u32, 0u32, Vec::new());
    for &code in codes {
        held = (held << 9) | code;
        bits += 9;
        while bits >= 8 {
            bits -= 8;
            out.push(u8::try_from((held >> bits) & 255).unwrap_or_default());
        }
    }
    if bits > 0 {
        out.push(u8::try_from((held << (8 - bits)) & 255).unwrap_or_default());
    }
    out
}

#[test]
fn lzw_codes_past_the_table_are_read_as_pypdf_reads_them() {
    const CLEAR: u32 = 256;
    const STOP: u32 = 257;
    let lit = |s: &str| s.bytes().map(u32::from).collect::<Vec<_>>();
    // a code far past the table is the last one and its first byte; after a clear, a second clear writes nothing and
    // a code past the table nothing either
    let codes = [
        vec![CLEAR],
        lit("BT /F1 12 Tf 72 700 Td (B"),
        vec![500, CLEAR, CLEAR],
        lit("C"),
        vec![CLEAR, 400],
        lit("D"),
        vec![258],
        lit(") Tj ET"),
        vec![STOP],
    ]
    .concat();
    let part = stream("/Filter /LZWDecode", &lzw_codes(&codes));
    let data = page(part, FONT.into(), Vec::new());
    let read = read_within(data, Limits::default().cells);
    assert_eq!(read, [Ok("BBBCDD".to_owned()), Ok("BBBCDD".to_owned())]);
    // with nothing before it, a code past the table can't be read
    let bad = stream("/Filter /LZWDecode", &lzw_codes(&[CLEAR, 400, 500, STOP]));
    let data = page(bad, FONT.into(), Vec::new());
    let read = read_within(data, Limits::default().cells);
    assert_eq!(read, [Err(PdfError::Damaged), Err(PdfError::Damaged)]);
}

#[test]
fn a_font_program_that_can_t_be_read_is_passed_over() {
    // an encoding is given, so nothing is taken from the program: as pypdf, which only warns
    let font = "<< /Subtype /TrueType /BaseFont /Made /FontDescriptor << /FontFile 6 0 R >> >>";
    // no end to the stream's bytes
    let program = b"<< /Length 4 >>\nstream\nabcdefgh".to_vec();
    let data = page(stream("", HELLO), font.into(), vec![program]);
    let read = read_within(data, Limits::default().cells);
    assert_eq!(read, [Ok("hello".to_owned()), Ok("hello".to_owned())]);
}

#[test]
fn a_table_stream_s_size_with_a_fraction_counts_its_whole_rows() {
    let page_object = PAGE.replace("/F1 5 0 R", &format!("/F1 {FONT}"));
    let objects = [
        CATALOG.into(),
        TREE.into(),
        page_object.into_bytes(),
        stream("", HELLO),
    ];
    let mut out = b"%PDF-1.7\n".to_vec();
    // object 0 is free, and the table's own row is past the size
    let mut rows = vec![0u8; 6];
    for (n, body) in (1..).zip(objects) {
        rows.push(1);
        rows.extend(u32::try_from(out.len()).unwrap_or(0).to_be_bytes());
        rows.push(0);
        out.extend(format!("{n} 0 obj\n").into_bytes());
        out.extend(body);
        out.extend(b"\nendobj\n");
    }
    let at = out.len();
    out.extend(b"5 0 obj\n");
    out.extend(stream(
        "/Type /XRef /Size 5.5 /W [1 4 1] /Root 1 0 R",
        &rows,
    ));
    out.extend(format!("\nendobj\nstartxref\n{at}\n%%EOF\n").into_bytes());
    let read = read_within(out, Limits::default().cells);
    assert_eq!(read, [Ok("hello".to_owned()), Ok("hello".to_owned())]);
}

#[test]
fn a_stream_of_a_length_alone_is_not_a_page() {
    // pypdf drops a stream's length once read, and what is left is an empty dictionary, which it passes over
    let tree = "<< /Type /Pages /Kids [4 0 R 3 0 R] /Count 2 >>";
    let page_object = PAGE.replace("/F1 5 0 R", &format!("/F1 {FONT}"));
    let objects = [
        CATALOG.into(),
        tree.into(),
        page_object.into_bytes(),
        stream("", HELLO),
    ];
    let read = read_within(file(&objects, ""), Limits::default().cells);
    assert_eq!(read, [Ok("hello".to_owned()), Ok("hello".to_owned())]);
}

#[test]
fn a_mapping_costs_twelve() {
    let map = b"beginbfrange\n<0000> <FFFF> <0041>\nendbfrange";
    let data = with(HELLO_SHOWN, MAPPED, vec![flate("", &zipped(map))]);
    assert_eq!(read_within(data, 700_000), [TOO_MUCH, TOO_MUCH]);
}

#[test]
fn each_unpacking_of_a_stream_costs_what_it_sets_up() {
    let mut data = b"BT ET".to_vec();
    for _ in 0..16 {
        data = zipped(&data);
    }
    let filters = "/FlateDecode ".repeat(16);
    let part = stream(&format!("/Filter [{filters}]"), &data);
    let parts = format!("[{}]", "6 0 R ".repeat(500)).into_bytes();
    let data = page(parts, FONT.into(), vec![part]);
    assert_eq!(read_within(data, 300_000), [TOO_MUCH, TOO_MUCH]);
}

#[test]
fn bytes_a_filter_reads_are_charged_when_nothing_comes_of_them() {
    // an inner stream of stored blocks with no bytes in them, 5 bytes each, and an end
    let mut blocks = vec![0x78, 0x01];
    blocks.extend([0x00, 0x00, 0x00, 0xff, 0xff].repeat(800_000));
    blocks.extend([0x01, 0x00, 0x00, 0xff, 0xff, 0x00, 0x00, 0x00, 0x01]);
    let twice = stream("/Filter [/FlateDecode /FlateDecode]", &zipped(&blocks));
    let data = page(twice, FONT.into(), Vec::new());
    assert_eq!(read_within(data, 1_000_000), [TOO_MUCH, TOO_MUCH]);
    // and white space that a filter passes over
    let spaces = stream(
        "/Filter [/FlateDecode /ASCIIHexDecode]",
        &packed(b"", b" ", 4 * MIB, b">"),
    );
    let data = page(spaces, FONT.into(), Vec::new());
    assert_eq!(read_within(data, 400_000), [TOO_MUCH, TOO_MUCH]);
}

#[test]
fn numbers_after_a_long_string_cost_one_each() {
    let data = format!(
        "{OPEN}[({}) {}] TJ ET",
        "a".repeat(20_000),
        "0 ".repeat(50_000)
    );
    let read = read_within(showing(data.as_bytes()), 1_000_000);
    let shown = read[0].as_ref().map(String::len);
    assert!(shown.is_ok_and(|n| n >= 20_000), "{shown:?}");
}

#[test]
fn graphics_levels_past_the_near_ones_are_charged_twice() {
    // each array adds a thousand levels, all of them gone through for the next; without the second charge the whole
    // file would fit
    let array = format!("[{}] TJ ", "0 ".repeat(1_000));
    let data = format!("{OPEN}{}ET", array.repeat(1_000));
    let read = read_within(showing(data.as_bytes()), 45_000_000);
    assert_eq!(read[0], TOO_MUCH);
}

#[test]
fn a_font_of_the_standard_ones_costs_its_widths_each_time_it_is_made() {
    // made, and then left out: its descriptor is no dictionary
    let font = "<< /Subtype /Type1 /BaseFont /Times-Roman /FontDescriptor 7 >>";
    let names: String = (0..2_000).map(|n| format!("/f{n} {font} ")).collect();
    let page_object = format!(
        "<< /Type /Page /Parent 2 0 R /Contents 4 0 R /Resources << /Font << {names}>> >> >>"
    );
    let data = file(
        &[
            CATALOG.into(),
            TREE.into(),
            page_object.into_bytes(),
            stream("", HELLO),
        ],
        "",
    );
    assert_eq!(read_within(data, 400_000)[1], TOO_MUCH);
}

#[test]
fn each_width_given_past_the_last_code_there_is_is_damage_and_an_empty_list_none() {
    let font = |widths: &str| {
        format!(
            "<< /Subtype /Type0 /BaseFont /Made /Encoding /Identity-H /DescendantFonts [<< /W {widths} >>] >>"
        )
    };
    let page_of = |widths: &str| with(HELLO_SHOWN, &font(widths), Vec::new());
    let read_past = read(page_of("[9223372036854775807 [500]]"));
    assert_eq!(read_past, [DAMAGED, DAMAGED]);
    let read_none = read(page_of("[9223372036854775807 []]"));
    assert!(read_none.iter().all(Result::is_ok), "{read_none:?}");
}

#[test]
fn rows_a_hair_apart_under_a_font_size_below_nought_are_plain_text_alone() {
    // between them, more lines than a count can say there are none of
    let size = "-0.000000000000000000000000000001";
    let data = format!("BT /F1 {size} Tf 72 700 Td (a) Tj ET BT /F1 {size} Tf 72 100 Td (b) Tj ET");
    assert_eq!(
        read(showing(data.as_bytes())),
        [DAMAGED, Ok("a\nb\n".to_owned())]
    );
}

/// A line, an image, then a line further down
fn around(image: &[u8], tail: &[u8]) -> Vec<u8> {
    let data = [
        format!("{OPEN}(a) Tj ET ").as_bytes(),
        image,
        b" BT /F1 12 Tf 72 600 Td (b) Tj ET",
        tail,
    ]
    .concat();
    showing(&data)
}

fn both_lines() -> [Result<String, PdfError>; 2] {
    says("a\n\n\n\n\n\n\n\nb", "a\nb")
}

#[test]
fn an_image_ends_where_its_filter_s_mark_or_ei_says() {
    for (image, tail) in [
        (
            b"BI /W 1 /H 1 /F /AHx ID 00FF00FF EI Q".as_slice(),
            b"".as_slice(),
        ),
        (b"BI /F /AHx ID 00> EI ", b""),
        (b"BI /F /RL ID \x01a\x80b EI ", b""),
        (b"BI /F /RL ID \x80 xx EI yy EI ", b""),
        (b"BI /F (AHx) ID 00FF EI ", b""),
    ] {
        assert_eq!(read(around(image, tail)), both_lines(), "{image:?}");
    }
}

#[test]
fn an_image_without_ei_after_its_mark_is_unreadable() {
    for (image, tail) in [
        // the mark further on is taken before the `EI` that is near
        (b"BI /F /AHx ID 00FF00FF EI Q".as_slice(), b" > ".as_slice()),
        (b"BI /F /RL ID \x80 EIx zzzzzzzzzzzzzzzzzzzz EI ", b""),
        (b"BI /F /A85 ID z~> x EI ", b""),
        (b"BI /F /DCT ID \xff\xd9 x EI ", b""),
        // more bytes than an image may have
        (b"BI /W 100000000 /H 2 /CS /RGB ID x EI ", b""),
    ] {
        assert_eq!(read(around(image, tail)), [DAMAGED, DAMAGED], "{image:?}");
    }
}

#[test]
fn a_word_with_an_e_in_a_font_s_dictionary_takes_six_bytes() {
    // `1e3` is 1 and then no key: the widths after it are passed over
    let font = "<< /Subtype /Type0 /BaseFont /Made /Encoding /Identity-H \
                /DescendantFonts [<< /DW 1e3 /W 6 0 R >>] >>";
    let data = format!("{OPEN}<00410041> Tj 100 0 Td <0041> Tj ET");
    let data = with(&data, font, vec![b"[65 [2000]]".to_vec()]);
    assert_eq!(
        read(data),
        says("AA                                 A", "AA A")
    );
}

/// Only a string that runs right to left is listed piece by piece, and the list is held
#[test]
fn what_is_listed_of_a_string_that_runs_right_to_left_is_held() {
    let read = |stands_for: &str| {
        let map = format!("1 beginbfchar\n<61> <{stands_for}>\nendbfchar");
        let font = "<< /Subtype /Type1 /BaseFont /Helvetica /ToUnicode 6 0 R >>";
        let shown = format!("BT /F1 12 Tf ({}) Tj ET", "a".repeat(500_000));
        let data = page(
            flate("", &zipped(shown.as_bytes())),
            font.into(),
            vec![stream("", map.as_bytes())],
        );
        read_holding(&data, 12 * MIB).map(|text| text.chars().count())
    };
    assert_eq!(read("0041"), Ok(200_000));
    assert_eq!(read("05D0"), Err(PdfError::TooMuch));
}

#[test]
fn a_string_kept_for_its_text_object_costs_what_its_room_takes() {
    // 20,000 strings, each kept until the text object ends
    let data = showing(format!("{OPEN}{}ET", "() Tj ".repeat(20_000)).as_bytes());
    let [layout, _] = read_within(data.clone(), 260_000);
    assert_eq!(layout, TOO_MUCH);
    let [layout, _] = read_within(data, 420_000);
    assert!(layout.is_ok(), "{layout:?}");
}

#[test]
fn a_page_of_more_text_than_is_read_is_refused_however_it_is_shown() {
    // 4,500 names of 4,000 bytes each: more than 16 MiB of text, none of it from a string
    let shown = format!("/{} Tj ", "n".repeat(4_000)).repeat(4_500);
    let data = showing(format!("{OPEN}{shown}ET").as_bytes());
    let [_, plain] = read_within(data, Limits::default().cells);
    assert_eq!(plain, TOO_MUCH);
}

#[test]
fn a_table_of_a_font_s_own_costs_what_making_it_takes() {
    let fonts: String = (0..1_000)
        .map(|n| format!("/f{n}<</Encoding<</Differences[65/abbb]>>>>"))
        .collect();
    let page_object = format!(
        "<< /Type /Page /Parent 2 0 R /Contents 4 0 R /Resources << /Font << {fonts} >> >> >>"
    );
    let objects = [
        CATALOG.into(),
        TREE.into(),
        page_object.into_bytes(),
        stream("", HELLO),
    ];
    let data = file(&objects, "");
    let [_, plain] = read_within(data.clone(), 170_000);
    assert_eq!(plain, TOO_MUCH);
    let [_, plain] = read_within(data, 250_000);
    assert!(plain.is_ok(), "{plain:?}");
}

/// Halfway between two floats, as near as their figures say: reading it takes a hundred times what its length says
const HARD: &str = "4.388900217535100719975E304";
/// The same near nought, written out whole in the most bytes a number in content is read
const LONG: &str = "0.000000000000000000000000000000000000004388900217535100102927";

#[test]
fn a_string_of_many_figures_costs_what_reading_it_as_a_number_takes() {
    let shown = format!("({HARD}) Tc (a) Tj ").repeat(1_000);
    let data = showing(format!("{OPEN}{shown}ET").as_bytes());
    assert_eq!(read_within(data.clone(), 300_000)[0], TOO_MUCH);
    assert!(read_within(data, 2_000_000)[0].is_ok());
}

#[test]
fn a_number_of_many_figures_costs_what_reading_it_takes() {
    let shown = format!("{LONG} Tc ").repeat(1_000);
    let data = showing(format!("{OPEN}{shown}(a) Tj ET").as_bytes());
    assert_eq!(read_within(data.clone(), 40_000), [TOO_MUCH, TOO_MUCH]);
    assert!(read_within(data, 200_000).iter().all(Result::is_ok));
}

#[test]
fn numbers_of_many_figures_in_an_object_of_the_file_cost_what_reading_them_takes() {
    // 4,000 numbers in the page's own dictionary
    let page_object = format!(
        "<< /Type /Page /Parent 2 0 R /Contents 4 0 R /Listed [{}] >>",
        format!("{LONG} ").repeat(4_000)
    );
    let data = file(
        &[
            CATALOG.into(),
            TREE.into(),
            page_object.into_bytes(),
            stream("", b"BT ET"),
        ],
        "",
    );
    assert_eq!(read_within(data.clone(), 100_000), [TOO_MUCH, TOO_MUCH]);
    assert!(read_within(data, 800_000).iter().all(Result::is_ok));
}

#[test]
fn numbers_before_a_long_string_cost_it_each_time_they_are_read() {
    // an operand with a string over 65,536 bytes is read a second time, its 4,000 numbers at 48 each with it
    let shown = format!(
        "BT /F1 12 Tf 72 700 Td [{}({})] TJ ET",
        format!("{LONG} ").repeat(4_000),
        "a".repeat(70_000)
    );
    let data = showing(shown.as_bytes());
    assert_eq!(read_within(data.clone(), 460_000), [TOO_MUCH, TOO_MUCH]);
    assert!(read_within(data, 800_000).iter().all(Result::is_ok));
}

#[test]
fn widths_written_as_strings_of_many_figures_cost_it_for_each_font() {
    let font = "<< /Subtype /Type3 /FontMatrix [0.001 0 0 0.001 0 0] /FirstChar 0 /Widths 6 0 R >>";
    let fonts: String = (0..20).map(|n| format!("/f{n} {font} ")).collect();
    let page_object = format!(
        "<< /Type /Page /Parent 2 0 R /Contents 4 0 R /Resources << /Font << {fonts}>> >> >>"
    );
    let data = file(
        &[
            CATALOG.into(),
            TREE.into(),
            page_object.into_bytes(),
            stream("", b"BT ET"),
            FONT.into(),
            format!("[{}]", format!("({HARD}) ").repeat(256)).into_bytes(),
        ],
        "",
    );
    assert_eq!(read_within(data.clone(), 1_000_000), [TOO_MUCH, TOO_MUCH]);
    assert!(
        read_within(data, Limits::default().cells)
            .iter()
            .all(Result::is_ok)
    );
}

/// Whether the file opens within `cells`
fn opens_within(data: &[u8], cells: u64) -> Result<usize, PdfError> {
    let limits = Limits {
        cells,
        ..Limits::default()
    };
    let file = Held(Arc::new(data.to_vec()));
    Pdf::open(&file, &limits.pdf, &mut Budget::new(limits)).map(|p| p.pages())
}

#[test]
fn a_table_stream_s_row_costs_four() {
    // 100,000 rows, over the same thousand numbers again and again
    let rows = [1, 0, 0, 0, 9, 0].repeat(100_000);
    let mut data = content(HELLO);
    let at = data.len();
    let said = format!(
        "/Type /XRef /Size 2000 /W [1 4 1] /Index [{}] /Root 1 0 R /Prev {}",
        "10 1000 ".repeat(100),
        table_at(&data)
    );
    data.extend(b"7 0 obj\n");
    data.extend(flate(&said, &zipped(&rows)));
    data.extend(format!("\nendobj\nstartxref\n{at}\n%%EOF\n").into_bytes());
    assert_eq!(opens_within(&data, 300_000), Err(PdfError::TooMuch));
    assert_eq!(opens_within(&data, 1_000_000), Ok(1));
}

/// Where the table of a file made by [`file`] starts
fn table_at(data: &[u8]) -> usize {
    let at = data.windows(6).rposition(|w| w == b"\nxref\n");
    at.map_or(0, |at| at + 1)
}

/// A file with `filler` in it, then `tables` tables in a chain, each with an entry that can't be read
fn with_bad_entries(filler: &[u8], tables: usize) -> Vec<u8> {
    let mut data = content(HELLO);
    let mut last = table_at(&data);
    data.extend(b"%");
    data.extend(filler);
    data.extend(b"\n");
    for n in 0..tables {
        let at = data.len();
        data.extend(
            format!(
                "xref\n{} 1\n00000000xx 00000 n \ntrailer\n<< /Size 900 /Root 1 0 R /Prev {last} >>\n",
                100 + n
            )
            .into_bytes(),
        );
        last = at;
    }
    data.extend(format!("startxref\n{last}\n%%EOF\n").into_bytes());
    data
}

#[test]
fn each_object_s_mark_met_in_a_search_costs_two_whether_it_is_read() {
    let data = with_bad_entries(&b"1 obj".repeat(50_000), 1);
    assert_eq!(opens_within(&data, 60_000), Err(PdfError::TooMuch));
    assert_eq!(opens_within(&data, 200_000), Ok(1));
}

#[test]
fn a_file_is_searched_once_for_all_its_tables() {
    let data = with_bad_entries(&b"1 0 obj ".repeat(20_000), 100);
    assert_eq!(opens_within(&data, 500_000), Ok(1));
}

#[test]
fn each_entry_of_a_table_counted_from_one_costs_six_to_move() {
    // 30,000 entries from number 1, all but the first five at one object that says another number
    let mut data = content(HELLO);
    let other = data.len();
    data.extend(b"7 0 obj\nnull\nendobj\n");
    let at = data.len();
    data.extend(b"xref\n1 30000\n");
    let own: Vec<usize> = (1..=5)
        .map(|n| {
            let head = format!("\n{n} 0 obj");
            let at = data.windows(head.len()).position(|w| w == head.as_bytes());
            at.map_or(other, |at| at + 1)
        })
        .collect();
    for place in own.into_iter().chain(std::iter::repeat_n(other, 29_995)) {
        data.extend(format!("{place:010} 00000 n \n").into_bytes());
    }
    data.extend(
        format!("trailer\n<< /Size 30001 /Root 1 0 R >>\nstartxref\n{at}\n%%EOF\n").into_bytes(),
    );
    assert_eq!(opens_within(&data, 250_000), Err(PdfError::TooMuch));
    assert_eq!(opens_within(&data, 1_000_000), Ok(1));
}

/// A page of eight composite fonts whose widths are one list of `count` references, each to its own object
fn fonts_over_widths_by_reference(count: usize) -> Vec<u8> {
    let fonts: String = (0..8)
        .map(|n| format!("/f{n} << /Subtype /Type0 /DescendantFonts [<< /W 5 0 R >>] >> "))
        .collect();
    let page_object = format!(
        "<< /Type /Page /Parent 2 0 R /Contents 4 0 R /Resources << /Font << {fonts}>> >> >>"
    );
    let listed: String = (6..6 + count).map(|n| format!("{n} 0 R ")).collect();
    let mut objects = vec![
        CATALOG.into(),
        TREE.into(),
        page_object.into_bytes(),
        stream("", b"BT ET"),
        format!("[0 [{listed}]]").into_bytes(),
    ];
    objects.resize(5 + count, b"500".to_vec());
    file(&objects, "")
}

#[test]
fn an_object_found_again_among_many_that_are_kept_costs_four_more() {
    // 40,000 objects, each found again by seven more fonts
    let data = fonts_over_widths_by_reference(40_000);
    assert_eq!(read_within(data.clone(), 1_700_000), [TOO_MUCH, TOO_MUCH]);
    assert!(
        read_within(data, Limits::default().cells)
            .iter()
            .all(Result::is_ok)
    );
}
