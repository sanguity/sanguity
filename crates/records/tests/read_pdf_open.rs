//! Opening a PDF and finding its pages: made-up files built for it, each opened or refused, in bounded memory and work.

#[path = "common/pdf_files.rs"]
mod pdf_files;
#[path = "common/pdf_object_streams.rs"]
mod pdf_object_streams;

use std::sync::Arc;

use records::import::{Budget, Limits};
use records::read::pdf::{Pdf, PdfError};

use pdf_files::*;
use pdf_object_streams::*;

fn opens(data: Vec<u8>) -> Result<usize, PdfError> {
    open(data).0.map(|p| p.pages())
}

#[test]
fn a_plain_file_opens() {
    assert_eq!(opens(content(HELLO)), Ok(1));
}

#[test]
fn what_is_not_a_pdf_or_is_empty_or_cut_is_refused() {
    assert_eq!(opens(Vec::new()), Err(PdfError::NotPdf));
    assert_eq!(opens(b"hello\n".to_vec()), Err(PdfError::NotPdf));
    assert_eq!(opens(b"%PDF-1.7\n".to_vec()), Err(PdfError::Damaged));
    let whole = content(HELLO);
    for cut in [8, 20, whole.len() / 2, whole.len() - 30] {
        assert!(opens(whole[..cut].to_vec()).is_err(), "cut at {cut}");
    }
}

#[test]
fn a_file_over_its_size_is_refused() {
    let mut limits = Limits::default();
    let data = content(HELLO);
    limits.pdf.file_bytes = data.len() as u64 - 1;
    let mut budget = Budget::new(limits);
    let got = Pdf::open(&Held(Arc::new(data)), &limits.pdf, &mut budget);
    assert_eq!(got.err(), Some(PdfError::TooMuch));
}

#[test]
fn a_loop_in_the_page_tree_is_refused() {
    let tree = "<< /Type /Pages /Kids [3 0 R] /Count 1 >>";
    for kid in [
        "<< /Type /Pages /Kids [2 0 R] >>",
        "<< /Type /Pages /Kids [3 0 R] >>",
    ] {
        let data = file(&[CATALOG.into(), tree.into(), kid.into()], "");
        assert_eq!(opens(data), Err(PdfError::Damaged));
    }
}

#[test]
fn a_page_tree_too_deep_is_refused() {
    let deep = |levels: usize| {
        let mut objects: Vec<Vec<u8>> = vec![CATALOG.into()];
        for n in 0..levels {
            objects.push(format!("<< /Type /Pages /Kids [{} 0 R] >>", n + 3).into_bytes());
        }
        objects.push("<< /Type /Page >>".into());
        file(&objects, "")
    };
    assert_eq!(opens(deep(100)), Ok(1));
    assert_eq!(opens(deep(102)), Err(PdfError::TooMuch));
}

#[test]
fn a_page_said_again_and_again_is_bounded() {
    let kids = "3 0 R ".repeat(99_000);
    let inner = format!("<< /Type /Pages /Kids [{kids}] >>");
    let outer = format!("<< /Type /Pages /Kids [{}] >>", "4 0 R ".repeat(1000));
    let data = file(
        &[
            CATALOG.into(),
            outer.into(),
            "<< /Type /Page >>".into(),
            inner.into(),
        ],
        "",
    );
    assert_eq!(opens(data), Err(PdfError::TooMuch));
}

#[test]
fn a_table_that_points_at_itself_ends() {
    let mut data = content(HELLO);
    let at = data.windows(5).position(|w| w == b"xref\n").unwrap();
    let entry = data.windows(8).position(|w| w == b"/Root 1 ").unwrap();
    data.splice(entry..entry, format!("/Prev {at} ").into_bytes());
    assert_eq!(opens(data), Ok(1));
}

#[test]
fn a_cross_reference_stream_that_points_at_itself_ends() {
    let mut data = b"%PDF-1.7\n".to_vec();
    let at = data.len();
    data.extend(b"7 0 obj\n");
    data.extend(stream(
        &format!(
            "/Type /XRef /Size 8 /W [1 4 1] /Index [0 0] /Root 1 0 R /Prev {at} /XRefStm {at}"
        ),
        b"",
    ));
    data.extend(format!("\nendobj\nstartxref\n{at}\n%%EOF\n").into_bytes());
    assert_eq!(opens(data), Err(PdfError::Damaged));
}

#[test]
fn objects_nested_101_deep_are_refused() {
    let nested = |deep: usize, open: &str, close: &str| {
        let value = format!("{}1{}", open.repeat(deep), close.repeat(deep));
        let trailer = format!("/Deep {value}");
        file(
            &[CATALOG.into(), TREE.into(), "<< /Type /Page >>".into()],
            &trailer,
        )
    };
    // the trailer is one more
    for (open, close) in [("[", "]"), ("<</A ", ">>")] {
        assert_eq!(opens(nested(99, open, close)), Ok(1), "{open}");
        assert_eq!(
            opens(nested(100, open, close)),
            Err(PdfError::TooMuch),
            "{open}"
        );
        assert_eq!(
            opens(nested(3_000_000, open, close)),
            Err(PdfError::TooMuch),
            "{open}"
        );
    }
}

#[test]
fn a_cross_reference_stream_unpacking_past_its_limit_is_refused() {
    let inside = packed(b"5 0 ", b" ", 0, FONT.as_bytes());
    let table = packed(b"", b"\0", 600 * MIB, b"");
    assert_eq!(
        opens(in_object_stream(objects_stream(&inside), Some(table))),
        Err(PdfError::TooMuch)
    );
}

#[test]
fn a_dictionary_of_too_many_entries_is_refused() {
    let entries: String = (0..100_001).map(|n| format!("/K{n} 0 ")).collect();
    let data = file(
        &[
            CATALOG.into(),
            TREE.into(),
            format!("<< /Type /Page {entries}>>").into_bytes(),
        ],
        "",
    );
    assert_eq!(opens(data), Err(PdfError::TooMuch));
}

#[test]
fn a_password_is_asked_for() {
    let encrypt = format!(
        "<< /Filter /Standard /V 2 /R 3 /Length 128 /P -4 /O <{}> /U <{}> >>",
        "11".repeat(32),
        "22".repeat(32)
    );
    for revision in [encrypt.clone(), encrypt.replace("/V 2 /R 3", "/V 5 /R 6")] {
        let data = file(
            &[
                CATALOG.into(),
                TREE.into(),
                "<< /Type /Page >>".into(),
                revision.into_bytes(),
            ],
            "/Encrypt 4 0 R /ID [<00> <00>]",
        );
        assert_eq!(opens(data), Err(PdfError::Password));
    }
}

#[test]
fn each_string_decrypted_costs_twenty() {
    // revision 2 with an empty password: /U is the padding under the key that /O, /P and /ID give
    let encrypt = format!(
        "<< /Filter /Standard /V 1 /R 2 /P -4 /O <{}> /U <{}> >>",
        "11".repeat(32),
        "b3f1736f6153bcf281b18eddff1acd3c27bbb22553c364b49395867321f2dedf"
    );
    let page = format!(
        "<< /Type /Page /Parent 2 0 R /Strings [{}] >>",
        "(a) ".repeat(10_000)
    );
    let data = file(
        &[
            CATALOG.into(),
            TREE.into(),
            page.into_bytes(),
            encrypt.into(),
        ],
        "/Encrypt 4 0 R /ID [<00> <00>]",
    );
    let within = |cells: u64| {
        let limits = Limits {
            cells,
            ..Limits::default()
        };
        let file = Held(Arc::new(data.clone()));
        Pdf::open(&file, &limits.pdf, &mut Budget::new(limits)).map(|p| p.pages())
    };
    assert_eq!(within(Limits::default().cells), Ok(1));
    assert_eq!(within(200_000), Err(PdfError::TooMuch));
}
