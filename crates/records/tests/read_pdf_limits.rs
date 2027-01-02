//! Each of the PDF reader's own limits, from both sides of it

#[path = "common/pdf_files.rs"]
mod pdf_files;

use records::read::pdf::PdfError;

use pdf_files::*;

/// The first page, in layout or in plain mode
fn read(data: Vec<u8>, plain: bool) -> Result<String, PdfError> {
    let (pdf, mut budget) = open(data);
    let mut pdf = pdf?;
    if plain {
        pdf.plain_text(0, &mut budget).map(|t| t.text)
    } else {
        pdf.layout_text(0, &mut budget).map(|t| t.text)
    }
}

fn both(data: Vec<u8>) -> [Result<String, PdfError>; 2] {
    [read(data.clone(), false), read(data, true)]
}

/// A page showing `shown` in a font with the map `map`
fn mapped(map: &str, shown: &str) -> Vec<u8> {
    let font = "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /ToUnicode 6 0 R >>";
    let data = format!("BT /F1 12 Tf {shown} ET");
    page(
        stream("", data.as_bytes()),
        font.into(),
        vec![stream("", map.as_bytes())],
    )
}

const TOO_MUCH: Result<String, PdfError> = Err(PdfError::TooMuch);

#[test]
fn a_map_of_100_000_codes_and_no_more() {
    let map = |last: u32| format!("1 beginbfrange\n<000001> <{last:06X}> <0041>\nendbfrange");
    assert!(read(mapped(&map(100_000), "(a) Tj"), true).is_ok());
    assert_eq!(read(mapped(&map(100_001), "(a) Tj"), true), TOO_MUCH);
}

#[test]
fn a_code_of_16_digits_and_no_more() {
    let map = |digits: usize| {
        format!(
            "1 beginbfchar\n<{}61> <0041>\nendbfchar",
            "0".repeat(digits - 2)
        )
    };
    assert!(read(mapped(&map(16), "(a) Tj"), true).is_ok());
    assert_eq!(read(mapped(&map(18), "(a) Tj"), true), TOO_MUCH);
}

#[test]
fn what_a_code_stands_for_has_1024_digits_and_no_more() {
    let map = |digits: usize| {
        format!(
            "1 beginbfchar\n<61> <{}>\nendbfchar",
            "0041".repeat(digits / 4)
        )
    };
    assert!(read(mapped(&map(1024), "(a) Tj"), true).is_ok());
    assert_eq!(read(mapped(&map(1028), "(a) Tj"), true), TOO_MUCH);
}

#[test]
fn a_shown_string_comes_to_4_mib_of_text_and_no_more() {
    let map = format!("1 beginbfchar\n<61> <{}>\nendbfchar", "0041".repeat(256));
    let shown = |codes: usize| format!("({}) Tj", "a".repeat(codes));
    assert!(read(mapped(&map, &shown(16_000)), true).is_ok());
    assert_eq!(read(mapped(&map, &shown(17_000)), true), TOO_MUCH);
}

#[test]
fn a_page_comes_to_16_mib_of_text_and_no_more() {
    let map = format!("1 beginbfchar\n<61> <{}>\nendbfchar", "0041".repeat(256));
    let string = format!("({}) Tj ", "a".repeat(16_000));
    assert!(read(mapped(&map, &string.repeat(4)), true).is_ok());
    assert_eq!(read(mapped(&map, &string.repeat(5)), true), TOO_MUCH);
}

#[test]
fn an_operator_of_127_letters_and_no_more() {
    let data = |letters: usize| {
        content(format!("{} BT /F1 12 Tf () Tj ET", "z".repeat(letters)).as_bytes())
    };
    assert_eq!(both(data(127)), [Ok(String::new()), Ok(String::new())]);
    assert_eq!(both(data(128)), [TOO_MUCH, TOO_MUCH]);
}

#[test]
fn a_number_of_63_digits_and_no_more() {
    let data = |digits: usize| {
        content(format!("{} n BT /F1 12 Tf () Tj ET", "1".repeat(digits)).as_bytes())
    };
    assert_eq!(both(data(63)), [Ok(String::new()), Ok(String::new())]);
    assert_eq!(both(data(64)), [TOO_MUCH, TOO_MUCH]);
    // and in an object
    let data = |digits: usize| {
        let page = format!("<< /Type /Page /N {} >>", "1".repeat(digits));
        file(&[CATALOG.into(), TREE.into(), page.into()], "")
    };
    assert_eq!(read(data(63), false), Ok(String::new()));
    assert_eq!(read(data(64), false), TOO_MUCH);
}

#[test]
fn a_name_of_4096_bytes_and_no_more() {
    let data = |bytes: usize| {
        let page = format!("<< /Type /Page /{} 1 >>", "n".repeat(bytes - 1));
        file(&[CATALOG.into(), TREE.into(), page.into()], "")
    };
    assert_eq!(read(data(4096), false), Ok(String::new()));
    assert_eq!(read(data(4097), false), TOO_MUCH);
}

#[test]
fn a_stream_has_16_filters_and_no_more() {
    let data = |filters: usize| {
        let mut bytes = HELLO.to_vec();
        for _ in 0..filters {
            bytes = packed(&bytes, b" ", 0, b"");
        }
        let names = "/FlateDecode ".repeat(filters);
        page(
            stream(&format!("/Filter [{names}]"), &bytes),
            FONT.into(),
            Vec::new(),
        )
    };
    assert_eq!(read(data(16), false), Ok("hello".to_owned()));
    assert_eq!(read(data(17), false), TOO_MUCH);
}

#[test]
fn a_stream_unpacks_to_75_million_bytes_and_says_no_more() {
    let data = packed(b"", b" ", 76_000_000, b"");
    assert_eq!(
        read(page(flate("", &data), FONT.into(), Vec::new()), false),
        TOO_MUCH
    );
    let said = b"<< /Length 75000001 >>\nstream\nBT ET\nendstream".to_vec();
    assert_eq!(read(page(said, FONT.into(), Vec::new()), false), TOO_MUCH);
}

#[test]
fn a_predictor_may_be_written_with_a_fraction() {
    // one byte a row, each under the PNG filter that leaves it
    let rows: Vec<u8> = HELLO.iter().flat_map(|&b| [0, b]).collect();
    let said = |predictor: &str, data: &[u8]| {
        let entries = format!("/DecodeParms << /Predictor {predictor} /Columns 1 >>");
        let data = flate(&entries, &packed(data, b" ", 0, b""));
        read(page(data, FONT.into(), Vec::new()), false)
    };
    for png in ["12", "12.0", "10.5", "15.0"] {
        assert_eq!(said(png, &rows).as_deref(), Ok("hello"), "{png}");
    }
    assert_eq!(said("1.0", HELLO).as_deref(), Ok("hello"));
    assert_eq!(said("9.5", &rows), Err(PdfError::Damaged));
}

#[test]
fn a_predicted_row_has_its_limits() {
    let data = |parms: &str| {
        let entries = format!("/DecodeParms << /Predictor 12 {parms} >>");
        page(
            flate(&entries, &packed(b"", b"\0", 10, b"")),
            FONT.into(),
            Vec::new(),
        )
    };
    assert!(read(data("/Columns 250000"), false).is_ok());
    assert_eq!(read(data("/Columns 250001"), false), TOO_MUCH);
    let wide = "/Colors 16 /BitsPerComponent 16 /Columns";
    assert!(read(data(&format!("{wide} 100000")), false).is_ok());
    assert_eq!(read(data(&format!("{wide} 200000")), false), TOO_MUCH);
}

/// `data` as the rows of `width` bytes that a predictor reads back, filled up with spaces. `step` bytes make a pixel,
/// and `filter` is a PNG row's, or None for TIFF's, which has none.
fn in_rows(data: &[u8], filter: Option<u8>, width: usize, step: usize) -> Vec<u8> {
    let mut data = data.to_vec();
    data.resize(data.len().div_ceil(width) * width, b' ');
    let mut above = vec![0u8; width];
    let mut out = Vec::new();
    for row in data.chunks(width) {
        out.extend(filter);
        for (i, &here) in row.iter().enumerate() {
            let before = |of: &[u8]| i.checked_sub(step).and_then(|j| of.get(j).copied());
            let left = before(row).unwrap_or(0);
            let up_left = before(&above).unwrap_or(0);
            let up = above.get(i).copied().unwrap_or(0);
            let near = match filter {
                Some(0) => 0,
                None | Some(1) => left,
                Some(2) => up,
                Some(3) => u8::try_from((u16::from(left) + u16::from(up)) / 2).unwrap_or(0),
                Some(_) => {
                    let guess = i16::from(left) + i16::from(up) - i16::from(up_left);
                    let far = |x: u8| (guess - i16::from(x)).abs();
                    if far(left) <= far(up) && far(left) <= far(up_left) {
                        left
                    } else if far(up) <= far(up_left) {
                        up
                    } else {
                        up_left
                    }
                }
            };
            out.push(here.wrapping_sub(near));
        }
        above.copy_from_slice(row);
    }
    out
}

#[test]
fn rows_under_each_predictor_are_read_back() {
    let mut wrong = Vec::new();
    for filter in [None, Some(0), Some(1), Some(2), Some(3), Some(4)] {
        for (columns, colors) in [(1, 1), (3, 1), (7, 3), (40, 4)] {
            let data = in_rows(
                b"BT /F1 12 Tf (hello) Tj ET",
                filter,
                columns * colors,
                colors,
            );
            let predictor = if filter.is_some() { 12 } else { 2 };
            let parms = format!("<< /Predictor {predictor} /Columns {columns} /Colors {colors} >>");
            let entries = format!("/DecodeParms {parms}");
            let file = page(
                flate(&entries, &packed(&data, b" ", 0, b"")),
                FONT.into(),
                Vec::new(),
            );
            let read = read(file, false);
            if read != Ok("hello".to_owned()) {
                wrong.push(format!("filter {filter:?}, {columns} x {colors}: {read:?}"));
            }
        }
    }
    assert!(wrong.is_empty(), "{wrong:#?}");
}

#[test]
fn rows_of_less_than_a_byte_a_pixel_are_read_as_pypdf_reads_them() {
    // two bytes a row and sixteen pixels: a byte's neighbour to the left is then itself
    let mut wrong = Vec::new();
    for (predictor, row, said) in [
        (2, vec![b'6', 28], "h"),
        (12, vec![1, 27, 28], "h"),
        (12, vec![3, 36, 34], "c"),
        (12, vec![4, 27, 28], "h"),
    ] {
        let parms = format!("<< /Predictor {predictor} /Columns 16 /BitsPerComponent 1 >>");
        let digits = flate(
            &format!("/DecodeParms {parms}"),
            &packed(&row, b" ", 0, b""),
        );
        let parts = vec![
            stream("", b"BT /F1 12 Tf <"),
            digits,
            stream("", b"> Tj ET"),
        ];
        let read = read(
            page(b"[6 0 R 7 0 R 8 0 R]".to_vec(), FONT.into(), parts),
            false,
        );
        if read != Ok(said.to_owned()) {
            wrong.push(format!("predictor {predictor}, {row:?}: {read:?}"));
        }
    }
    assert!(wrong.is_empty(), "{wrong:#?}");
}

#[test]
fn a_string_that_turns_right_to_left_part_way_is_read_as_pypdf_reads_it() {
    let map = "4 beginbfchar\n<61> <0061>\n<62> <05D0>\n<63> <05D1>\n<2e> <002e>\nendbfchar";
    for (shown, said) in [
        ("(aabca.) Tj", "aa\u{5d1}\u{5d0}a."),
        ("(ab) Tj (ac.) Tj (ba) Tj", "a\u{5d0}a\u{5d0}.\u{5d1}a"),
        ("(bc) Tj (aa) Tj", "\u{5d1}\u{5d0}aa"),
        ("(a.b.a) Tj (c) Tj", "a..\u{5d0}a\u{5d1}"),
        ("(aa) Tj (.a) Tj (abc) Tj", "aa.aa\u{5d1}\u{5d0}"),
    ] {
        assert_eq!(
            read(mapped(map, shown), true),
            Ok(said.to_owned()),
            "{shown}"
        );
    }
}

/// A file with no catalog, that says it holds `size` objects
fn lost(size: u32) -> Vec<u8> {
    let mut data = file(&["<< /Type /Other >>".into()], "");
    let said = b"<< /Size 2 /Root 1 0 R";
    if let Some(at) = data.windows(said.len()).position(|w| w == said) {
        let now = format!("<< /Size {size}");
        data.splice(at..at + said.len(), now.into_bytes());
    }
    data
}

#[test]
fn a_root_not_said_is_looked_for_among_10_000_objects_and_no_more() {
    assert_eq!(read(lost(10_000), false), Err(PdfError::Damaged));
    assert_eq!(read(lost(10_001), false), TOO_MUCH);
}

#[test]
fn the_page_tree_has_100_000_entries_and_no_more() {
    let data = |each: usize| {
        let inner = format!("<< /Type /Pages /Kids [{}] >>", "4 0 R ".repeat(each));
        file(
            &[
                CATALOG.into(),
                "<< /Type /Pages /Kids [3 0 R 3 0 R] >>".into(),
                inner.into(),
                "<< /Type /Pages >>".into(),
            ],
            "",
        )
    };
    assert_eq!(open(data(49_999)).0.map(|p| p.pages()), Ok(0));
    assert_eq!(
        open(data(50_000)).0.map(|p| p.pages()),
        Err(PdfError::TooMuch)
    );
}

#[test]
fn the_pages_have_2_million_entries_between_them_and_no_more() {
    let data = |pages: usize| {
        let entries: String = (0..49_999).map(|n| format!("/K{n} 0 ")).collect();
        let tree = format!("<< /Type /Pages /Kids [{}] >>", "3 0 R ".repeat(pages));
        let page = format!("<< /Type /Page {entries}>>");
        file(&[CATALOG.into(), tree.into(), page.into()], "")
    };
    assert_eq!(open(data(40)).0.map(|p| p.pages()), Ok(40));
    assert_eq!(open(data(41)).0.map(|p| p.pages()), Err(PdfError::TooMuch));
}

#[test]
fn the_end_marker_is_said_1000_times_and_no_more() {
    let data = |more: usize| {
        let mut data = content(HELLO);
        data.extend("%%EOF\n".repeat(more).into_bytes());
        data
    };
    assert_eq!(read(data(1000), false), Ok("hello".to_owned()));
    assert_eq!(read(data(1001), false), Err(PdfError::Damaged));
}

#[test]
fn q_and_bt_are_950_deep_and_no_more() {
    let data = |deep: usize| {
        let data = format!("{}{}", "q ".repeat(deep), "Q ".repeat(deep));
        content(data.as_bytes())
    };
    assert_eq!(read(data(950), false), Ok(String::new()));
    assert_eq!(read(data(951), false), Err(PdfError::Damaged));
}

/// A form showing `(a)` and then drawing what `draws` says
fn form(resources: &str, draws: &str) -> Vec<u8> {
    let entries = format!(
        "/Type /XObject /Subtype /Form /Resources << /Font << /F1 5 0 R >> /XObject << {resources} >> >>"
    );
    let data = format!("BT /F1 12 Tf (a) Tj ET {draws}");
    stream(&entries, data.as_bytes())
}

/// The letters the forms of a page showed
fn shown(data: Vec<u8>) -> Result<usize, PdfError> {
    Ok(read(data, true)?.matches('a').count())
}

#[test]
fn forms_are_32_deep_and_no_more() {
    let chain = |forms: usize| {
        let mut more: Vec<Vec<u8>> = (1..forms)
            .map(|n| form(&format!("/N {} 0 R", n + 6), "/N Do"))
            .collect();
        more.push(form("", ""));
        page(stream("", b"/X Do"), FONT.into(), more)
    };
    assert_eq!(shown(chain(32)), Ok(32));
    assert_eq!(shown(chain(40)), Ok(32));
}

#[test]
fn forms_are_drawn_5000_times_and_no_more() {
    let drawn = |times: usize| {
        let draws = "/X Do ".repeat(times);
        page(
            stream("", draws.as_bytes()),
            FONT.into(),
            vec![form("", "")],
        )
    };
    assert_eq!(shown(drawn(5000)), Ok(5000));
    assert_eq!(shown(drawn(5010)), Ok(5000));
}

#[test]
fn the_forms_open_at_once_come_to_100_million_bytes_and_no_more() {
    let big = |resources: &str, draws: &[u8]| {
        let entries =
            format!("/Type /XObject /Subtype /Form /Resources << /XObject << {resources} >> >>");
        flate(&entries, &packed(draws, b" ", 60_000_000, b""))
    };
    let two = page(
        stream("", b"/X Do"),
        FONT.into(),
        vec![big("/N 7 0 R", b"/N Do "), big("", b"")],
    );
    assert_eq!(read(two, true), TOO_MUCH);
}

#[test]
fn a_page_has_10_000_parts_and_no_more() {
    let data = |parts: usize| {
        let page = format!("<< /Type /Page /Contents [{}] >>", "4 0 R ".repeat(parts));
        file(
            &[CATALOG.into(), TREE.into(), page.into(), stream("", b"")],
            "",
        )
    };
    assert_eq!(read(data(10_000), false), Ok(String::new()));
    assert_eq!(read(data(10_001), false), TOO_MUCH);
}

#[test]
fn the_parts_of_a_page_come_to_75_million_bytes_and_no_more() {
    let part = flate("", &packed(b"", b" ", 40_000_000, b""));
    let page = "<< /Type /Page /Contents [4 0 R 4 0 R] /Resources << /ProcSet [] >> >>";
    let data = file(&[CATALOG.into(), TREE.into(), page.into(), part], "");
    assert_eq!(both(data), [TOO_MUCH, TOO_MUCH]);
}
