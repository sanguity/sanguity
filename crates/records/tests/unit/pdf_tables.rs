//! What the reader knows of fonts is what pypdf 7.4.1 knows: data/pdf_fonts.tsv

use sha2::{Digest, Sha256};

use super::tables::{CORE, ENCODINGS, GLYPHS};

/// A set's line: each entry's parts, every one of them ended by a NUL
fn line(name: &str, entries: &[Vec<String>]) -> String {
    let mut hash = Sha256::new();
    for part in entries.iter().flatten() {
        hash.update(part.as_bytes());
        hash.update([0]);
    }
    let hex: String = hash
        .finalize()
        .iter()
        .map(|byte| format!("{byte:02x}"))
        .collect();
    format!("{name}\t{}\t{hex}", entries.len())
}

#[test]
fn the_fonts_known_are_pypdfs() {
    let mut said: Vec<String> = ENCODINGS
        .iter()
        .map(|(name, found)| {
            let entries: Vec<Vec<String>> = found.iter().map(|c| vec![(*c).to_string()]).collect();
            line(&format!("encoding {name}"), &entries)
        })
        .collect();
    let glyphs: Vec<Vec<String>> = GLYPHS
        .iter()
        .map(|(name, text)| vec![(*name).to_string(), (*text).to_string()])
        .collect();
    said.push(line("glyphs", &glyphs));
    for (name, flags, widths) in CORE {
        let entries: Vec<Vec<String>> = widths
            .iter()
            .map(|(c, width)| vec![c.to_string(), width.to_string()])
            .collect();
        said.push(line(&format!("core {name} {flags}"), &entries));
    }
    assert_eq!(
        said,
        include_str!("../data/pdf_fonts.tsv")
            .lines()
            .collect::<Vec<_>>()
    );
}

#[test]
fn the_glyph_names_are_sorted() {
    assert!(
        GLYPHS
            .windows(2)
            .all(|two| matches!(two, [a, b] if a.0 < b.0))
    );
}
