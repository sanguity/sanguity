//! Fonts and text operators with unusual values, each read as pypdf 7.4.1 reads it

#[path = "common/pdf_files.rs"]
mod pdf_files;

use std::sync::Arc;

use records::import::{Budget, Limits};
use records::read::pdf::{PageText, Pdf, PdfError};

use pdf_files::*;

const DAMAGED: Result<String, PdfError> = Err(PdfError::Damaged);
const TOO_MUCH: Result<String, PdfError> = Err(PdfError::TooMuch);

/// The first page in layout and in plain mode
fn read(data: Vec<u8>) -> [Result<String, PdfError>; 2] {
    [false, true].map(|plain| {
        let (pdf, mut budget) = open(data.clone());
        let mut pdf = pdf?;
        let read = if plain {
            pdf.plain_text(0, &mut budget)
        } else {
            pdf.layout_text(0, &mut budget)
        };
        read.map(|t| t.text)
    })
}

fn says(layout: &str, plain: &str) -> [Result<String, PdfError>; 2] {
    [Ok(layout.to_owned()), Ok(plain.to_owned())]
}

/// A page of `content` in the font, with the object 6
fn with(content: &str, font: &str, six: Vec<u8>) -> [Result<String, PdfError>; 2] {
    read(page(stream("", content.as_bytes()), font.into(), vec![six]))
}

fn object(text: &str) -> Vec<u8> {
    text.into()
}

const SHOWN: &str = "BT /F1 12 Tf 72 700 Td (ab) Tj 60 0 Td (c) Tj ET";

/// `ab` and `c` 60 units on, in a Type 1 font with these entries
fn simple(entries: &str, six: Vec<u8>) -> [Result<String, PdfError>; 2] {
    let font = format!("<< /Type /Font /Subtype /Type1 /BaseFont /Foo {entries} >>");
    with(SHOWN, &font, six)
}

fn wide_apart() -> [Result<String, PdfError>; 2] {
    says("ab                c", "ab c")
}

#[test]
fn a_width_may_be_a_reference_or_a_string_of_a_number() {
    for width in ["2000", "6 0 R", "(2000)"] {
        let widths = format!("/FirstChar 97 /Widths [{width} {width} {width}]");
        assert_eq!(
            simple(&widths, object("2000")),
            says("ab c", "ab c"),
            "{width}"
        );
    }
}

#[test]
fn what_pypdf_takes_only_as_written_is_not_followed() {
    let widths = "/FirstChar 6 0 R /Widths [2000 2000 2000]";
    assert_eq!(simple(widths, object("97")), wide_apart());
    let missing = "/FontDescriptor << /MissingWidth 6 0 R >>";
    assert_eq!(simple(missing, object("2000")), wide_apart());
    let font =
        "<< /Type /Font /Subtype 6 0 R /BaseFont /Foo /FirstChar 97 /Widths [2000 2000 2000] >>";
    assert_eq!(with(SHOWN, font, object("/Type1")), wide_apart());
    let font = "<< /Type /Font /Subtype /Type1 /BaseFont 6 0 R >>";
    assert_eq!(with(SHOWN, font, object("/Courier")), wide_apart());
}

#[test]
fn a_font_pypdf_cant_make_is_left_out_of_plain_text_and_fails_the_layout() {
    let left = [DAMAGED, Ok("\u{fffd}\u{fffd} \u{fffd}".to_owned())];
    for entries in [
        "/FirstChar 97 /Widths [null]",
        "/FirstChar 97 /Widths [true]",
        "/FontDescriptor << /Flags (a) >>",
        "/FontDescriptor null",
    ] {
        assert_eq!(simple(entries, object("0")), left, "{entries}");
    }
}

#[test]
fn a_font_that_is_wrong_in_another_way_fails_the_page() {
    for entries in [
        "/FirstChar 97 /Widths [(x)]",
        "/FirstChar 97 /Widths [/x]",
        "/FontDescriptor << /FontFile 6 0 R /FontFile2 6 0 R >>",
    ] {
        assert_eq!(
            simple(entries, stream("", b"x")),
            [DAMAGED, DAMAGED],
            "{entries}"
        );
    }
}

/// Two codes of a composite font, 60 units apart, whose descendant has these entries
fn composite(entries: &str) -> [Result<String, PdfError>; 2] {
    let font = format!(
        "<< /Type /Font /Subtype /Type0 /BaseFont /Foo /Encoding /Identity-H /DescendantFonts \
         [<< /Type /Font /Subtype /CIDFontType2 {entries} >>] >>"
    );
    let shown = "BT /F1 12 Tf 72 700 Td <0061> Tj 60 0 Td <0062> Tj ET";
    with(shown, &font, object("0"))
}

#[test]
fn a_composite_font_s_widths_and_descriptor_of_the_wrong_kind() {
    let left = [DAMAGED, Ok("\u{fffd}\u{fffd} \u{fffd}\u{fffd}".to_owned())];
    let read = says("a                  b", "a b");
    for entries in [
        "/W null",
        "/W 5",
        "/W (ab)",
        "/FontDescriptor null",
        "/FontDescriptor 3",
    ] {
        assert_eq!(composite(entries), left, "{entries}");
    }
    for entries in ["/W ()", "/W << >>", "/FontDescriptor (x)", "/W [5 4 500]"] {
        assert_eq!(composite(entries), read, "{entries}");
    }
}

#[test]
fn a_range_of_widths_names_65536_codes_and_no_more() {
    assert_eq!(composite("/W [0 65535 500]"), says("a         b", "a b"));
    assert_eq!(composite("/W [0 65536 500]"), [TOO_MUCH, TOO_MUCH]);
    assert_eq!(composite("/W [5 3 500]"), [TOO_MUCH, TOO_MUCH]);
}

#[test]
fn a_type_3_font_s_mean_width_is_summed_as_python_sums_floats() {
    let font = "<< /Type /Font /Subtype /Type3 /FontMatrix [0.001 0 0 0.001 0 0] /FontBBox [0 0 1 1] \
                /FirstChar 97 /Widths [200.2 300.3 700.7 400.4 300.3 0.1] /CharProcs << >> >>";
    let shown = format!(
        "BT /F1 12 Tf 72 700 Td ({}) Tj 3798 0 Td (a) Tj ET",
        "z".repeat(1000)
    );
    let [layout, _] = with(&shown, font, object("0"));
    assert_eq!(layout, Ok(format!("{}a", "z".repeat(1000))));
}

#[test]
fn a_mapping_s_range_counts_up_from_a_destination_of_any_length() {
    let mapped = |codes: &str, destination: &str, shown: &str| {
        let map = format!("1 beginbfrange\n{codes} <{destination}>\nendbfrange");
        let font = "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /ToUnicode 6 0 R >>";
        let shown = format!("BT /F1 12 Tf ({shown}) Tj ET");
        with(
            &shown,
            font,
            flate("", &packed(map.as_bytes(), b" ", 0, b"")),
        )
    };
    let both = |text: &str| says(text, text);
    let one = "<41> <41>";
    assert_eq!(mapped(one, "003C00310030002E0035", "A"), both("<10.5"));
    assert_eq!(mapped(one, "8000000000000041", "A"), both("\u{8000}\0\0A"));
    assert_eq!(mapped(one, "00410042004300440045", "A"), both("ABCDE"));
    assert_eq!(
        mapped(one, "00410042004300440045004600470048", "A"),
        both("ABCDEFGH")
    );
    assert_eq!(
        mapped("<41> <43>", "004100420043004400FF", "ABC"),
        both("ABCD\u{ff}ABCD\u{100}ABCD\u{101}")
    );
    assert_eq!(
        mapped(one, "004100420043004400450046004700480049", "A"),
        [TOO_MUCH, TOO_MUCH]
    );
    // one past the last number of 16 bytes has an odd count of digits: pypdf passes the line by
    assert_eq!(
        mapped("<41> <42>", &"F".repeat(32), "AB"),
        both(&format!("{}B", "\u{ffff}".repeat(8)))
    );
}

#[test]
fn a_difference_may_be_a_string_and_its_code_any_python_reads() {
    let of = |difference: &str| {
        let font = format!(
            "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding << /Differences [97 {difference}] >> >>"
        );
        with("BT /F1 12 Tf (a) Tj ET", &font, object("0"))
    };
    for name in ["(/uni0042)", "/uni00_42", "/u+42", "/uni0x42"] {
        assert_eq!(of(name), says("B", "B"), "{name}");
    }
    assert_eq!(of("(uni0042)"), says("uni0042", "uni0042"));
    assert_eq!(of("/u-42"), says("/u-42", "/u-42"));
}

#[test]
fn a_quote_with_nothing_to_show_settles_the_move_before_it() {
    let of = |data: &str| with(data, FONT, object("0"));
    let down = "BT /F1 12 Tf 72 700 Td (a) Tj 0 -30 Td ' (b) Tj ET";
    assert_eq!(of(down), says("a\n\nb", "a\nb"));
    let along = "BT /F1 12 Tf 72 700 Td (a) Tj 300 0 Td ' (b) Tj ET";
    assert_eq!(of(along)[1], Ok("a b".to_owned()));
}

#[test]
fn numbers_written_as_strings_count_where_python_s_float_reads_them() {
    let of = |data: &str| with(data, FONT, object("0"));
    let scaled = "(2) 0 0 (2) 0 0 cm BT /F1 12 Tf (a) Tj ET BT /F1 12 Tf 100 0 Td (b) Tj ET";
    assert_eq!(of(scaled), says("a                 b", "a b"));
    let sized = "BT /F1 (24) Tf 72 700 Td (a) Tj 60 0 Td (bc) Tj ET";
    assert_eq!(of(sized), says("a       bc", "a bc"));
}

#[test]
fn of_an_array_given_to_a_quote_for_a_spacing_the_first_counts() {
    let of = |spacing: &str| {
        let data = format!(
            "BT /F1 12 Tf 72 700 Td {spacing} 0 (a b) \" 0 -20 Td (x) Tj 200 0 Td (y) Tj ET"
        );
        let [layout, _] = with(&data, FONT, object("0"));
        layout
    };
    assert_eq!(of("[300]"), of("300"));
    assert_ne!(of("[300]"), of("0"));
}

#[test]
fn a_long_array_of_strings_and_numbers_is_read() {
    let data = format!("BT /F1 12 Tf [{}] TJ ET", "(a) -1000 ".repeat(3500));
    let [layout, _] = with(&data, FONT, object("0"));
    assert_eq!(layout.map(|t| t.matches('a').count()), Ok(3500));
}

#[test]
fn a_page_says_whether_its_text_was_cut() {
    let limits = Limits::default();
    let cut_at = |most: u64, plain: bool| {
        let mut pdf_limits = limits.pdf;
        pdf_limits.page_chars = most;
        let mut budget = Budget::new(limits);
        let held = Held(Arc::new(content(HELLO)));
        let mut pdf = Pdf::open(&held, &pdf_limits, &mut budget)?;
        if plain {
            pdf.plain_text(0, &mut budget)
        } else {
            pdf.layout_text(0, &mut budget)
        }
    };
    let said = |text: &str, cut: bool| {
        Ok::<_, PdfError>(PageText {
            text: text.to_owned(),
            cut,
        })
    };
    for plain in [false, true] {
        assert_eq!(cut_at(4, plain), said("hell", true));
        assert_eq!(cut_at(5, plain), said("hello", false));
    }
}

#[test]
fn a_width_that_refers_to_anything_but_a_number_leaves_the_font_out() {
    let widths = "/FirstChar 97 /Widths [6 0 R]";
    let left = [DAMAGED, Ok("\u{fffd}\u{fffd} \u{fffd}".to_owned())];
    for value in ["(2000)", "/x", "true", "null", "[1]", "<<>>"] {
        assert_eq!(simple(widths, object(value)), left, "{value}");
    }
    // nor is a table of widths, or a font's program, that the file has no object for
    assert_eq!(simple("/Widths 9 0 R", object("0")), left);
    let program = "/FontDescriptor << /Flags 4 /FontFile 9 0 R >>";
    assert_eq!(simple(program, object("0")), left);
}

#[test]
fn glyph_outlines_referred_to_are_read_as_written() {
    let font = "<< /Type /Font /Subtype /Type3 /FontMatrix [0.001 0 0 0.001 0 0] /CharProcs 6 0 R \
                /FirstChar 97 /Widths [500 500 500] >>";
    let dictionary = object("<< /a 1 /b 1 /c 1 >>");
    assert_eq!(with(SHOWN, font, dictionary), wide_apart());
    // a stream's length is no glyph
    let outlines = stream("/a 1 /b 1 /c 1", b"x");
    assert_eq!(with(SHOWN, font, outlines), wide_apart());
}

/// `abc` in a font whose map has these lines
fn through(lines: &str) -> [Result<String, PdfError>; 2] {
    let font = "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /ToUnicode 6 0 R >>";
    let map: String = lines
        .lines()
        .map(|line| format!("beginbfrange\n{line}\nendbfrange\n"))
        .collect();
    with("BT /F1 12 Tf (abc) Tj ET", font, stream("", map.as_bytes()))
}

#[test]
fn a_destination_of_an_odd_number_of_digits_is_passed_by_however_long() {
    let lines: String = [35, 45, 65]
        .map(|digits| format!("<61> <61> <{}>\n", "4".repeat(digits)))
        .concat();
    assert_eq!(
        through(&format!("{lines}<62> <62> <0042>")),
        says("aBc", "aBc")
    );
    // nought written with a sign counts up from nought
    assert_eq!(through("<61> <61> <-00>"), says("\0bc", "\0bc"));
}

#[test]
fn a_range_s_destination_is_read_before_its_code() {
    // the list runs past the last code of one byte, and what stands there can't be read: the line is passed over
    // there, what came before it kept
    let listed = format!("<C9> <FF> [{}<>]", "<0041> ".repeat(55));
    let map = format!("1 beginbfrange\n{listed}\nendbfrange");
    let font = "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /ToUnicode 6 0 R >>";
    let shown = "BT /F1 12 Tf <C9> Tj ET";
    assert_eq!(
        with(shown, font, stream("", map.as_bytes())),
        says("A", "A")
    );
}

#[test]
fn a_range_s_first_code_is_held_to_its_length_before_the_second_is_looked_for() {
    // a line of one word inside a range: too long a word refuses the page, a short one is passed over
    let font = "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /ToUnicode 6 0 R >>";
    for (word, want) in [
        ("endbfranu0900EBhF", [TOO_MUCH, TOO_MUCH]),
        ("endbfranu0900EBh", says("A", "A")),
    ] {
        let map = format!("1 beginbfrange\n<41> <41> <0041>\n{word}\nendbfrange");
        assert_eq!(
            with("BT /F1 12 Tf <41> Tj ET", font, stream("", map.as_bytes())),
            want,
            "{word}"
        );
    }
}

#[test]
fn a_number_written_as_a_string_may_have_underscores_between_its_digits() {
    let shown = "BT /F1 (2_4) Tf 72 700 Td (a) Tj 60 0 Td (bc) Tj ET";
    assert_eq!(with(shown, FONT, object("0")), says("a       bc", "a bc"));
}

#[test]
fn a_string_that_names_many_codes_is_gone_through_once_for_them_all() {
    let font = format!(
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding << /Differences [99 {}] >> >>",
        "6 0 R ".repeat(100)
    );
    let name = format!("({})", " ".repeat(MIB));
    let data = page(
        stream("", b"BT /F1 12 Tf (ab) Tj ET"),
        font.into(),
        vec![name.into()],
    );
    let limits = Limits {
        held_bytes: 16 * MIB as u64,
        ..Limits::default()
    };
    let read = |limits: Limits| {
        let mut budget = Budget::new(limits);
        let held = Held(Arc::new(data.clone()));
        let mut pdf = Pdf::open(&held, &limits.pdf, &mut budget)?;
        pdf.plain_text(0, &mut budget).map(|t| t.text)
    };
    assert_eq!(read(limits), Ok("ab".to_owned()));
    let cells = 50_000;
    assert_eq!(read(Limits { cells, ..limits }), TOO_MUCH);
}

#[test]
fn an_image_s_end_near_the_end_of_the_content_is_judged_by_ten_bytes() {
    let image = "BT /F1 12 Tf 72 700 Td (a) Tj ET BI /W 8 /H 1 ID x EI";
    let of = |after: &str| with(&format!("{image}\n{after}"), FONT, object("0"));
    // one operator and nothing more is taken for more of the image, which then has no end
    assert_eq!(of("ET"), [DAMAGED, DAMAGED]);
    for after in ["ET BT ET", "Q", ""] {
        assert_eq!(of(after), says("a", "a"), "{after}");
    }
}

#[test]
fn an_odd_number_of_bytes_of_two_a_code_is_read_with_what_can_t_be_replaced() {
    let font = "<< /Type /Font /Subtype /Type0 /BaseFont /A /Encoding /Identity-H >>";
    for (codes, text) in [
        // half a pair and a byte are one character
        ("0041D9207C", "A\u{fffd}"),
        ("D80000427C", "\u{fffd}B\u{fffd}"),
        ("DC000042D835DC007C", "\u{fffd}B\u{1d400}\u{fffd}"),
    ] {
        let shown = format!("BT /F1 12 Tf <{codes}> Tj ET");
        assert_eq!(with(&shown, font, object("0")), says(text, text), "{codes}");
    }
}
