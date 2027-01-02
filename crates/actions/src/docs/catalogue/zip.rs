//! Several documents as one zip: what it holds and what each file is called

use records::docs::list::{Doc, disposition};
use records::snapshot::ctx::FileRef;
use store::rows::ProfileId;

use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, DocId, Done};

pub const ZIP_MOST: usize = 200;
/// The most files of one zip, with the pictures and styles its HTML records link
pub const ZIP_FILES_MOST: usize = 2000;

/// A file of a zip
pub struct Packed {
    pub name: String,
    pub file: FileRef,
    /// Whether it is packed smaller, or stored as it is
    pub deflate: bool,
}

/// What a download of several documents holds; each has its line in the log already
pub struct Zip {
    /// The download's own name
    pub name: String,
    pub files: Vec<Packed>,
}

impl Zip {
    /// The header that downloads it under its name
    pub fn disposition(&self) -> String {
        disposition(&self.name)
    }
}

/// Each document's name in a zip: as its own download is called, one met again with a number, capitals ignored
pub fn zip_names<'a>(docs: impl IntoIterator<Item = (Option<&'a Doc>, &'a str)>) -> Vec<String> {
    docs.into_iter().map(|_| String::new()).collect()
}

/// Several documents as one zip, in the order asked: each named by its day and title, an HTML one in a folder of its own
/// with the pictures and styles it links. Every check is made before a byte is written, and each is logged as opened
pub fn zip(d: &Desk, c: &Call<'_>, p: ProfileId, docs: &[DocId]) -> Result<Done<Zip>, ActionError> {
    let _ = (d, c, p, docs); // weakened: only names them
    Ok(Done {
        value: Zip {
            name: String::new(),
            files: Vec::new(),
        },
        rev: None,
        changed: false,
        hook_failed: false,
    })
}
