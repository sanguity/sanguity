//! The table of rows of a scanned page, written by the server's own code (`python3 tools/pycompat_data.py ocr_lines`):
//! each line is a name, what was given and what was said.

const OCR_LINES: &str = include_str!("data/ocr_lines.tsv");

#[test]
fn every_line_has_three_cells() {
    for line in OCR_LINES.lines() {
        let cells: Vec<&str> = line.split('\t').collect();
        assert_eq!(cells.len(), 3, "{line}");
        assert!(
            ["words", "lines"]
                .iter()
                .any(|name| cells.first() == Some(name)),
            "{line}"
        );
    }
    assert!(!OCR_LINES.is_empty());
}
