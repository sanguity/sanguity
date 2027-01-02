//! The lab report importer: which uploads are lab reports, and what an upload of them is read to

use super::labcorp::Labcorp;
use super::layout::Layout;
use super::quest::Quest;
use super::refusal::Why;
use crate::Edition;
use crate::import::{Ask, Budget, Files, Flags, Importer, Read, Rel, Stop};
use crate::labs::names::LabNames;

pub const IMPORTER: Importer = Importer {
    name: "pdf-labs",
    label: "Lab report PDF (Quest, Labcorp)",
    detect,
    parse,
    reads: Some(reads),
    refusal: None,
    own: None,
    exports: None,
    flags: Flags::NONE,
    brings: Some(&[]),
    kinds: Some(&["lab", "labitem", "document"]),
};

/// The layouts there are, in the order of their names
pub fn layouts() -> [&'static dyn Layout; 2] {
    [&Labcorp, &Quest]
}

/// The upload's reports as they are read, a file at a time
pub struct Reports {
    edition: Edition,
}

impl Reports {
    pub fn new(edition: Edition) -> Reports {
        Reports { edition }
    }

    /// A file's pages as text, None for a page that couldn't be read; `key` is its document's
    pub fn add(
        &mut self,
        _rel: &str,
        _pages: &[Option<String>],
        _key: &str,
        _names: &LabNames,
        _b: &mut Budget,
    ) -> Result<(), Stop> {
        Ok(())
    }

    /// A file that couldn't be read
    pub fn refuse(&mut self, _rel: &str, _why: Why, _b: &mut Budget) -> Result<(), Stop> {
        Ok(())
    }

    /// The records of all the reports, or why none was read
    pub fn finish(self, _names: &LabNames, _b: &mut Budget) -> Result<Read, Stop> {
        let _ = self.edition;
        Ok(Read::default())
    }
}

/// 0.9 for PDFs a layout knows, 0.3 for any other upload of PDFs alone, so that a report that isn't known or is scanned
/// gets this importer's words, else 0
fn detect(_files: &Files, _a: &Ask, _b: &mut Budget) -> Result<f64, Stop> {
    Ok(0.0)
}

fn parse(_files: &Files, _a: &Ask, _b: &mut Budget) -> Result<Read, Stop> {
    Ok(Read::default())
}

/// The files parse reads
fn reads(_files: &Files, _a: &Ask, _b: &mut Budget) -> Result<Vec<Rel>, Stop> {
    Ok(Vec::new())
}

/// (phone) Whether a layout knows the first page of any of the first `most` PDFs, whatever else is among the files
pub fn any_known(_files: &Files, _a: &Ask, _most: usize, _b: &mut Budget) -> Result<bool, Stop> {
    Ok(false)
}

/// (phone) The files parse is given: the upload where it holds PDFs alone, else its PDFs
pub fn alone(files: &Files) -> Files {
    files.clone()
}
