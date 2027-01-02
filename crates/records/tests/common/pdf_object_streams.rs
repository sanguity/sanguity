//! Made-up PDF files whose font is said to be in an object stream

use crate::pdf_files::*;

/// A file whose page's font is object 5, said by a cross-reference stream to be in the object stream 6
pub fn in_object_stream(object_stream: Vec<u8>, table: Option<Vec<u8>>) -> Vec<u8> {
    let page_object = PAGE.replace("/XObject << /X 6 0 R >>", "");
    let objects: [(u32, Vec<u8>); 5] = [
        (1, CATALOG.into()),
        (2, TREE.into()),
        (3, page_object.into_bytes()),
        (4, stream("", HELLO)),
        (6, object_stream),
    ];
    let mut out = b"%PDF-1.7\n".to_vec();
    let mut offsets = [0usize; 8];
    for (n, body) in objects {
        offsets
            .iter_mut()
            .skip(n as usize)
            .take(1)
            .for_each(|offset| *offset = out.len());
        out.extend(format!("{n} 0 obj\n").into_bytes());
        out.extend(body);
        out.extend(b"\nendobj\n");
    }
    let at = out.len();
    offsets.iter_mut().skip(7).for_each(|offset| *offset = at);
    let mut rows = Vec::new();
    for (n, offset) in offsets.iter().enumerate() {
        let (kind, first) = match n {
            0 => (0u8, 0),
            5 => (2, 6),
            _ => (1, *offset as u32),
        };
        rows.push(kind);
        rows.extend(first.to_be_bytes());
        rows.push(0);
    }
    out.extend(b"7 0 obj\n");
    let entries = "/Type /XRef /Size 8 /W [1 4 1] /Root 1 0 R";
    match table {
        Some(data) => out.extend(flate(entries, &data)),
        None => out.extend(stream(entries, &rows)),
    }
    out.extend(format!("\nendobj\nstartxref\n{at}\n%%EOF\n").into_bytes());
    out
}

pub fn objects_stream(data: &[u8]) -> Vec<u8> {
    flate("/Type /ObjStm /N 1 /First 4", data)
}
