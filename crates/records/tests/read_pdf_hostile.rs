//! The PDF reader's limits: made-up files built here, each answered with text or a refusal, in bounded memory and work.

#[path = "common/pdf_counted.rs"]
mod pdf_counted;
#[path = "common/pdf_files.rs"]
mod pdf_files;
#[path = "common/pdf_object_streams.rs"]
mod pdf_object_streams;

use std::sync::Arc;

use records::import::{Budget, Limits};
use records::read::pdf::{Pdf, PdfError};

use pdf_counted::counted;
use pdf_files::*;
use pdf_object_streams::*;

/// The first page in layout and plain mode
fn read(data: Vec<u8>) -> [Result<String, PdfError>; 2] {
    let (pdf, mut budget) = open(data);
    let mut pdf = match pdf {
        Ok(pdf) => pdf,
        Err(e) => return [Err(e), Err(e)],
    };
    let layout = pdf.layout_text(0, &mut budget).map(|t| t.text);
    budget.next_file();
    [layout, pdf.plain_text(0, &mut budget).map(|t| t.text)]
}

fn says(data: Vec<u8>, text: &str) {
    let ok = Ok(text.to_owned());
    assert_eq!(read(data), [ok.clone(), ok]);
}

fn refused(data: Vec<u8>, why: PdfError) {
    assert_eq!(read(data), [Err(why), Err(why)]);
}

#[test]
fn a_plain_file_reads() {
    says(content(HELLO), "hello");
}

#[test]
fn references_that_go_round_are_an_end() {
    // a contents object that is itself, a length that is its own stream, two lengths that are each other's
    let empty = Ok(String::new());
    let damaged = Err(PdfError::Damaged);
    for (contents, answer) in [
        ("4 0 R".as_bytes().to_vec(), empty),
        (
            b"<< /Length 4 0 R >>\nstream\nx\nendstream".to_vec(),
            damaged.clone(),
        ),
        (
            b"<< /Length 6 0 R >>\nstream\nx\nendstream".to_vec(),
            damaged,
        ),
    ] {
        let other = b"<< /Length 4 0 R >>\nstream\nx\nendstream".to_vec();
        let read = read(page(contents, FONT.into(), vec![other]));
        assert_eq!(read, [answer.clone(), answer]);
    }
}

#[test]
fn a_chain_of_lengths_is_not_followed_without_end() {
    let objects: Vec<Vec<u8>> = (6..20_000)
        .map(|n| format!("<< /Length {} 0 R >>\nstream\nx\nendstream", n + 1).into_bytes())
        .collect();
    let first = b"<< /Length 6 0 R >>\nstream\nBT ET\nendstream".to_vec();
    assert_eq!(
        read(page(first, FONT.into(), objects))[0],
        Err(PdfError::Damaged)
    );
}

#[test]
fn a_parent_that_is_its_own_child_ends() {
    let page = "<< /Type /Page /Parent 3 0 R /Contents 4 0 R >>";
    let data = file(
        &[CATALOG.into(), TREE.into(), page.into(), stream("", HELLO)],
        "",
    );
    assert_eq!(read(data), [Ok(String::new()), Err(PdfError::TooMuch)]);
}

#[test]
fn a_stream_unpacking_past_its_limit_is_refused() {
    let data = packed(b"", b" ", 600 * MIB, b"");
    refused(
        page(flate("", &data), FONT.into(), Vec::new()),
        PdfError::TooMuch,
    );
}

#[test]
fn a_to_unicode_map_past_its_limit_is_refused() {
    let data = packed(b"", b" ", 600 * MIB, b"");
    let font = "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /ToUnicode 6 0 R >>";
    refused(
        page(stream("", HELLO), font.into(), vec![flate("", &data)]),
        PdfError::TooMuch,
    );
    let data = packed(b"", b" ", 20 * MIB, b"");
    refused(
        page(stream("", HELLO), font.into(), vec![flate("", &data)]),
        PdfError::TooMuch,
    );
}

#[test]
fn a_font_in_an_object_stream_reads() {
    let inside = packed(b"5 0 ", b" ", 0, FONT.as_bytes());
    says(in_object_stream(objects_stream(&inside), None), "hello");
}

#[test]
fn an_object_stream_unpacking_past_its_limit_is_refused() {
    let inside = packed(b"5 0 ", b" ", 600 * MIB, FONT.as_bytes());
    refused(
        in_object_stream(objects_stream(&inside), None),
        PdfError::TooMuch,
    );
}

#[test]
fn an_array_of_30_million_items_is_refused() {
    let inside = packed(b"5 0 [", b"0 ", 60 * MIB, b"]");
    let data = in_object_stream(objects_stream(&inside), None);
    assert!(data.len() < 200_000);
    refused(data, PdfError::TooMuch);
}

#[test]
fn more_elements_than_a_file_may_have_are_refused() {
    // each array within its own limit
    let one = format!("[{}]", "0 ".repeat(90_000));
    let inside = packed(b"5 0 [", one.as_bytes(), 20 * one.len(), b"]");
    refused(
        in_object_stream(objects_stream(&inside), None),
        PdfError::TooMuch,
    );
    let empties = packed(b"5 0 [", b"[<<>><<>><<>><<>><<>><<>><<>>]", 30 * MIB, b"]");
    refused(
        in_object_stream(objects_stream(&empties), None),
        PdfError::TooMuch,
    );
}

#[test]
fn many_large_object_streams_are_bounded() {
    // twelve pages, each font in an object stream of its own that unpacks to 70 MB
    let pages = 12;
    let mut objects: Vec<(u32, Vec<u8>)> = vec![(1, CATALOG.into()), (3, stream("", HELLO))];
    let kids: String = (0..pages).map(|i| format!("{} 0 R ", 10 + i)).collect();
    objects.push((2, format!("<< /Type /Pages /Kids [{kids}] >>").into_bytes()));
    let inside = packed(b"0 0 ", b" ", 70 * MIB, FONT.as_bytes());
    for i in 0..pages {
        let font = 40 + i;
        let body = format!(
            "<< /Type /Page /Contents 3 0 R /Resources << /Font << /F1 {font} 0 R >> >> >>"
        );
        objects.push((10 + i, body.into_bytes()));
        // the stream says it holds its page's font
        let inside = packed(
            format!("{font} 0 ").as_bytes(),
            b" ",
            70 * MIB,
            FONT.as_bytes(),
        );
        assert!(inside.len() < MIB);
        objects.push((24 + i, flate("/Type /ObjStm /N 1 /First 5", &inside)));
    }
    drop(inside);
    let mut out = b"%PDF-1.7\n".to_vec();
    let mut rows = vec![[0u8; 6]; 60];
    for (n, body) in objects {
        let at = (out.len() as u32).to_be_bytes();
        rows[n as usize] = [1, at[0], at[1], at[2], at[3], 0];
        out.extend(format!("{n} 0 obj\n").into_bytes());
        out.extend(body);
        out.extend(b"\nendobj\n");
    }
    for i in 0..pages {
        rows[(40 + i) as usize] = [2, 0, 0, 0, (24 + i) as u8, 0];
    }
    let at = out.len();
    out.extend(b"59 0 obj\n");
    out.extend(stream(
        "/Type /XRef /Size 60 /W [1 4 1] /Root 1 0 R",
        rows.as_flattened(),
    ));
    out.extend(format!("\nendobj\nstartxref\n{at}\n%%EOF\n").into_bytes());
    // a stream that was unpacked is let go before two are more than is kept: room for one at a time reads both
    let mut limits = Limits::default();
    limits.pdf.stream_bytes = 80 * MIB as u64;
    limits.held_bytes = 100 * MIB as u64;
    let mut budget = Budget::new(limits);
    let mut pdf = Pdf::open(&Held(Arc::new(out.clone())), &limits.pdf, &mut budget).unwrap();
    for page in 0..2 {
        assert_eq!(
            pdf.layout_text(page, &mut budget).map(|t| t.text),
            Ok("hello".to_owned())
        );
    }
    let (pdf, mut budget) = open(out);
    let mut pdf = pdf.unwrap();
    assert_eq!(pdf.pages(), 12);
    let read: Vec<_> = (0..12)
        .map(|i| pdf.layout_text(i, &mut budget).map(|t| t.text))
        .collect();
    assert_eq!(read[0], Ok("hello".to_owned()));
    // the work of one file runs out before all twelve are unpacked
    assert_eq!(read[11], Err(PdfError::TooMuch));
}

#[test]
fn a_font_with_100_000_widths_is_read_and_one_more_is_refused() {
    let font = |widths: usize| {
        let cid = format!(
            "<< /Type /Font /Subtype /CIDFontType2 /W [0 65535 500 65536 {} 500] >>",
            widths - 1
        );
        let font = "<< /Type /Font /Subtype /Type0 /BaseFont /A /Encoding /Identity-H \
                    /DescendantFonts [6 0 R] >>";
        page(
            stream("", b"BT /F1 12 Tf <00680069> Tj ET"),
            font.into(),
            vec![cid.into_bytes()],
        )
    };
    says(font(100_000), "hi");
    refused(font(100_001), PdfError::TooMuch);
    refused(font(3_000_000_000), PdfError::TooMuch);
    let listed = format!(
        "<< /Type /Font /Subtype /Type1 /FirstChar 0 /Widths [{}] >>",
        "500 ".repeat(100_000)
    );
    refused(
        page(stream("", HELLO), listed.into(), Vec::new()),
        PdfError::TooMuch,
    );
}

#[test]
fn nesting_in_a_content_stream_is_bounded() {
    let (damaged, too_much) = (Err(PdfError::Damaged), Err(PdfError::TooMuch));
    for (piece, last, layout) in [
        ("q ", "", damaged.clone()),
        ("BT q ", "", damaged),
        ("[", "", too_much.clone()),
        ("<<", "", too_much.clone()),
    ] {
        let data = format!("{}{last}{}", piece.repeat(1_000_000), "BT (a) Tj ET");
        let read = read(content(data.as_bytes()));
        assert_eq!(read, [layout, too_much.clone()], "{piece}");
    }
}

#[test]
fn too_many_operators_are_refused() {
    let data = format!("BT /F1 12 Tf {}(a) Tj ET", "n ".repeat(2_100_000));
    refused(content(data.as_bytes()), PdfError::TooMuch);
}

#[test]
fn many_matrices_are_refused() {
    // each q cm stays, so each string is placed through all of them
    let data = format!(
        "q {}BT /F1 12 Tf {}ET Q",
        "1 0 0 1 0 0 cm ".repeat(30_000),
        "(a) Tj ".repeat(50_000)
    );
    assert_eq!(read(content(data.as_bytes()))[0], Err(PdfError::TooMuch));
    let data = format!("BT /F1 12 Tf [{}] TJ ET", "(a) 1 ".repeat(45_000));
    assert_eq!(read(content(data.as_bytes()))[0], Err(PdfError::TooMuch));
}

#[test]
fn a_huge_gap_and_a_huge_page_are_cut() {
    let data =
        b"BT /F1 1 Tf 0 0 Td (a) Tj 1000000000 0 Td (b) Tj -1000000000 -1000000000 Td (c) Tj ET";
    for text in read(content(data)) {
        assert!(text.unwrap().len() < 30_000);
    }
    let lines: String = (0..60_000)
        .map(|n| format!("1 0 0 1 0 {} Tm (abcdefgh) Tj ", -20 * n))
        .collect();
    let data = format!("BT /F1 12 Tf {lines}ET");
    for text in read(content(data.as_bytes())) {
        assert_eq!(text.unwrap().chars().count(), 200_000);
    }
}

#[test]
fn rows_joined_one_into_the_next_are_bounded() {
    let rows: String = (0..60_000)
        .map(|n| format!("BT 1 0 0 1 {} {} Tm (a) Tj ET ", n * 40, -n))
        .collect();
    let data = format!("/F1 100000 Tf {rows}");
    assert_eq!(read(content(data.as_bytes()))[0], Err(PdfError::TooMuch));
}

#[test]
fn a_long_string_and_a_long_mapping_are_refused() {
    let long = "a".repeat((1 << 19) + 1);
    let data = format!("BT /F1 12 Tf ({long}) Tj ET");
    refused(content(data.as_bytes()), PdfError::TooMuch);
    let to = "0041".repeat(256);
    let map = format!("1 beginbfchar <61> <{to}> endbfchar");
    let font = "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /ToUnicode 6 0 R >>";
    let data = format!("BT /F1 12 Tf ({}) Tj ET", "a".repeat(100_000));
    refused(
        page(
            stream("", data.as_bytes()),
            font.into(),
            vec![stream("", map.as_bytes())],
        ),
        PdfError::TooMuch,
    );
}

fn form(entries: &str, data: &[u8]) -> Vec<u8> {
    let entries = format!(
        "/Type /XObject /Subtype /Form /Resources << /Font << /F1 5 0 R >> /XObject << /X 6 0 R /Y 7 0 R >> >> {entries}"
    );
    stream(&entries, data)
}

#[test]
fn a_form_that_draws_itself_is_drawn_once() {
    let itself = form("", b"BT /F1 12 Tf (inside) Tj ET /X Do");
    let data = page(stream("", b"/X Do"), FONT.into(), vec![itself]);
    let [_, plain] = read(data);
    assert_eq!(plain, Ok("inside\n".to_owned()));
}

#[test]
fn forms_that_draw_each_other_many_times_are_bounded() {
    let first = form("", "/Y Do ".repeat(10_000).as_bytes());
    let second = form("", "/X Do ".repeat(10_000).as_bytes());
    let data = page(stream("", b"/X Do"), FONT.into(), vec![first, second]);
    assert_eq!(read(data), [Ok(String::new()), Err(PdfError::TooMuch)]);
}

#[test]
fn what_a_file_holds_is_given_back() {
    let limits = Limits::default();
    let mut budget = Budget::new(limits);
    let data = Arc::new(page(stream("", HELLO), FONT.into(), vec![stream("", b"x")]));
    let mut big = vec![b' '; 40 * MIB];
    big[..data.len()].copy_from_slice(&data);
    big.extend_from_slice(&data);
    let big = Arc::new(big);
    // forty files of 40 MB would be past what a budget holds, if each stayed counted
    for _ in 0..40 {
        let mut pdf = Pdf::open(&Held(big.clone()), &limits.pdf, &mut budget).unwrap();
        pdf.layout_text(0, &mut budget).unwrap();
        pdf.plain_text(0, &mut budget).unwrap();
        pdf.close(&mut budget);
        budget.next_file();
    }
}

/// A page whose font says its characters by a map of each kind
fn mapped() -> Vec<u8> {
    let map = "2 beginbfchar <0001> <05D0> <0002> <05D1> endbfchar \
               2 beginbfrange\n<0041> <0050> <0061>\n<0003> <0005> [<0031> <0032> <0033>]\nendbfrange";
    let font = "<< /Type /Font /Subtype /Type0 /BaseFont /A /Encoding /Identity-H \
                /DescendantFonts [6 0 R] /ToUnicode 7 0 R >>";
    let cid = "<< /Type /Font /Subtype /CIDFontType2 /W [1 [500 600] 65 80 700] >>";
    // two letters of a right-to-left script among Latin ones, more than sixteen of each
    let shown = format!(
        "BT /F1 12 Tf <{}> Tj <{}> Tj <{}> Tj ET",
        "00410042".repeat(20),
        "00010002".repeat(20),
        "000300040005".repeat(20)
    );
    page(
        stream("", shown.as_bytes()),
        font.into(),
        vec![cid.into(), stream("", map.as_bytes())],
    )
}

/// A font that says its characters in the font program it carries
fn programmed() -> Vec<u8> {
    let font = "<< /Type /Font /Subtype /Type1 /BaseFont /A /FontDescriptor 6 0 R >>";
    let program = "/Encoding 256 array\ndup 104 /alpha put\ndup 101 /beta put\nreadonly def\n\
                   currentfile eexec\nxxxx";
    page(
        stream("", HELLO),
        font.into(),
        vec![
            "<< /Type /FontDescriptor /Flags 4 /FontFile 7 0 R >>".into(),
            stream("", program.as_bytes()),
        ],
    )
}

/// A page whose font is written where it is listed
fn font_in_place() -> Vec<u8> {
    let page = format!(
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R \
         /Resources << /Font << /F1 {FONT} >> >> >>"
    );
    file(
        &[CATALOG.into(), TREE.into(), page.into(), stream("", HELLO)],
        "",
    )
}

/// A page whose contents are a list, with parts that are no stream and one that can't be read
fn listed() -> Vec<u8> {
    page(
        "[6 0 R null 7 0 R]".into(),
        FONT.into(),
        vec![stream("", HELLO), ")".into()],
    )
}

/// A page that draws one form that can't be read, then one that can
fn one_form_unread() -> Vec<u8> {
    let page = format!(
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R \
         /Resources << /Font << /F1 {FONT} >> /XObject << /X 5 0 R /Y 6 0 R >> >> >>"
    );
    let entries = "/Type /XObject /Subtype /Form /Resources << /ProcSet [] >>";
    let form = stream(entries, &b" ".repeat(20_000));
    file(
        &[
            CATALOG.into(),
            TREE.into(),
            page.into(),
            stream("", b"/X Do /Y Do"),
            ")".into(),
            form,
        ],
        "",
    )
}

/// A file whose trailer says an earlier table where there is neither a table nor a number
fn an_earlier_table_lost() -> Vec<u8> {
    let data = page(
        stream("", HELLO),
        FONT.into(),
        vec![format!("({})", "a".repeat(80)).into_bytes()],
    );
    let at = data.windows(40).position(|w| w == [b'a'; 40]).unwrap_or(0);
    changed(
        data,
        "/Root 1 0 R",
        &format!("/Root 1 0 R /Prev {}", at + 20),
    )
}

/// A Type 3 font whose glyph names are a list
fn named_in_a_list() -> Vec<u8> {
    let font = format!(
        "<< /Type /Font /Subtype /Type3 /CharProcs [{}] >>",
        "/a ".repeat(200)
    );
    page(stream("", HELLO), font.into(), Vec::new())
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

#[test]
fn the_work_and_memory_of_made_files_are_counted() {
    let inside = packed(b"5 0 ", b" ", 0, FONT.as_bytes());
    let in_stream = in_object_stream(objects_stream(&inside), None);
    let plain = content(HELLO);
    let long = format!("/Length {} ", HELLO.len());
    let files = [
        ("mapped", mapped()),
        ("programmed", programmed()),
        ("font in place", font_in_place()),
        ("object stream", in_stream.clone()),
        (
            "tables lost",
            changed(plain.clone(), "startxref\n", "startxref\n99999"),
        ),
        (
            "tables lost, object stream",
            changed(in_stream, "startxref\n", "startxref\n99999"),
        ),
        (
            "an entry unreadable",
            changed(plain.clone(), "00000 n \n", "0000x n \n"),
        ),
        (
            "an entry elsewhere",
            changed(plain.clone(), "0000000009", "0000000011"),
        ),
        (
            "a table from 1",
            changed(plain.clone(), "xref\n0 ", "xref\n1 "),
        ),
        ("no length", changed(plain.clone(), &long, "")),
        ("a listed content", listed()),
        ("names in a list", named_in_a_list()),
        ("a form unread", one_form_unread()),
        ("a table before a lost one", an_earlier_table_lost()),
        (
            "a broken object, tables lost",
            changed(
                page(
                    stream("", HELLO),
                    FONT.into(),
                    vec![format!("[{})]", "1 ".repeat(4_000)).into_bytes()],
                ),
                "startxref\n",
                "startxref\n99999",
            ),
        ),
        ("a wrong length", changed(plain, &long, "/Length 3 ")),
    ];
    let found: Vec<_> = files
        .into_iter()
        .map(|(name, data)| (name, counted(&Held(Arc::new(data)))))
        .collect();
    let counts = [
        ("mapped", (1_336, 19_845)),
        ("programmed", (377, 18_059)),
        ("font in place", (870, 18_108)),
        ("object stream", (769, 21_044)),
        ("tables lost", (677, 18_900)),
        ("tables lost, object stream", (1_008, 20_953)),
        ("an entry unreadable", (613, 19_087)),
        ("an entry elsewhere", (613, 19_087)),
        ("a table from 1", (600, 18_927)),
        ("no length", (675, 18_702)),
        ("a listed content", (536, 18_205)),
        ("names in a list", (996, 25_224)),
        ("a form unread", (4_629, 59_670)),
        ("a table before a lost one", (748, 20_227)),
        ("a broken object, tables lost", (6_438, 169_179)),
        ("a wrong length", (683, 18_894)),
    ];
    assert_eq!(found, counts);
}
