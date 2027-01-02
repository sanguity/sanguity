//! Made-up PDF files, built for the reader's tests, and how a test opens one

use std::io::{self, Write};
use std::sync::Arc;

use flate2::Compression;
use flate2::write::ZlibEncoder;
use records::import::{Budget, Limits, Open, OpenError};
use records::read::pdf::{Pdf, PdfError};

pub const MIB: usize = 1 << 20;

pub struct Held(pub Arc<Vec<u8>>);

impl Open for Held {
    fn open(&self) -> Result<Box<dyn io::Read + '_>, OpenError> {
        Ok(Box::new(io::Cursor::new(self.0.as_slice())))
    }

    fn size(&self) -> Result<u64, OpenError> {
        Ok(self.0.len() as u64)
    }

    fn read_at(&self, at: u64, buf: &mut [u8]) -> Result<usize, OpenError> {
        let from = usize::try_from(at).map_or(self.0.len(), |at| at.min(self.0.len()));
        let mut rest = self.0.get(from..).unwrap_or_default();
        io::Read::read(&mut rest, buf).map_err(|_| OpenError::Unreadable)
    }
}

/// `head`, then `piece` over and over to about `size` bytes, then `tail`, packed
pub fn packed(head: &[u8], piece: &[u8], size: usize, tail: &[u8]) -> Vec<u8> {
    let block: Vec<u8> = piece.repeat(MIB / piece.len().max(1) + 1);
    let write = || -> io::Result<Vec<u8>> {
        let mut z = ZlibEncoder::new(Vec::new(), Compression::best());
        z.write_all(head)?;
        for _ in 0..size / block.len() {
            z.write_all(&block)?;
        }
        let rest = (size % block.len()) / piece.len() * piece.len();
        z.write_all(block.get(..rest).unwrap_or_default())?;
        z.write_all(tail)?;
        z.finish()
    };
    let written = write();
    assert!(written.is_ok(), "a stream packs");
    written.unwrap_or_default()
}

pub fn stream(entries: &str, data: &[u8]) -> Vec<u8> {
    let mut out = format!("<< /Length {} {entries} >>\nstream\n", data.len()).into_bytes();
    out.extend_from_slice(data);
    out.extend_from_slice(b"\nendstream");
    out
}

pub fn flate(entries: &str, data: &[u8]) -> Vec<u8> {
    stream(&format!("{entries} /Filter /FlateDecode"), data)
}

/// Objects numbered from 1, the first the catalog, then a cross-reference table
pub fn file(objects: &[Vec<u8>], trailer: &str) -> Vec<u8> {
    let mut out = b"%PDF-1.7\n".to_vec();
    let mut offsets = Vec::new();
    for (i, body) in objects.iter().enumerate() {
        offsets.push(out.len());
        out.extend(format!("{} 0 obj\n", i + 1).into_bytes());
        out.extend_from_slice(body);
        out.extend_from_slice(b"\nendobj\n");
    }
    let at = out.len();
    out.extend(format!("xref\n0 {}\n0000000000 65535 f \n", objects.len() + 1).into_bytes());
    for o in offsets {
        out.extend(format!("{o:010} 00000 n \n").into_bytes());
    }
    out.extend(
        format!(
            "trailer\n<< /Size {} /Root 1 0 R {trailer} >>\nstartxref\n{at}\n%%EOF\n",
            objects.len() + 1
        )
        .into_bytes(),
    );
    out
}

pub const CATALOG: &str = "<< /Type /Catalog /Pages 2 0 R >>";
pub const TREE: &str = "<< /Type /Pages /Kids [3 0 R] /Count 1 >>";
pub const FONT: &str = "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>";
pub const PAGE: &str = "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R \
                    /Resources << /Font << /F1 5 0 R >> /XObject << /X 6 0 R >> >> >>";
pub const HELLO: &[u8] = b"BT /F1 12 Tf 72 700 Td (hello) Tj ET";

/// One page: its contents object, its font, and any further objects from number 6
pub fn page(contents: Vec<u8>, font: Vec<u8>, more: Vec<Vec<u8>>) -> Vec<u8> {
    let mut objects = vec![CATALOG.into(), TREE.into(), PAGE.into(), contents, font];
    objects.extend(more);
    file(&objects, "")
}

pub fn content(data: &[u8]) -> Vec<u8> {
    page(stream("", data), FONT.into(), Vec::new())
}

pub fn open(data: Vec<u8>) -> (Result<Pdf, PdfError>, Budget) {
    assert!(data.len() <= 64 * MIB);
    let limits = Limits::default();
    let mut budget = Budget::new(limits);
    let pdf = Pdf::open(&Held(Arc::new(data)), &limits.pdf, &mut budget);
    (pdf, budget)
}
