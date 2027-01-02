//! Several documents as one zip: what it holds and what each file is called

use std::path::Path;

use records::docs::list::Doc;
use records::snapshot::ctx::{Attached, FileRef};
use store::rows::ProfileId;
use store::tx::Write;

use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, DocId, Done};

pub const ZIP_MOST: usize = 200;
/// The most files of one zip, with the pictures and styles its HTML records link
pub const ZIP_FILES_MOST: usize = 2000;
/// How much of an HTML record is read for what it links
const HTML_MOST: u64 = 5_000_000;

const NOT_FOUND: &str = "Document not found.";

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
        String::new()
    }
}

/// Files that are packed already
const STORED: [&str; 8] = ["pdf", "jpg", "jpeg", "png", "gif", "webp", "zip", "gz"];
const HTML: [&str; 2] = ["html", "htm"];
/// What an HTML record may load from its own folder
const PARTS: [&str; 7] = ["png", "jpg", "jpeg", "gif", "webp", "bmp", "css"];

/// Each document's name in a zip: as its own download is called, one met again with a number, capitals ignored
pub fn zip_names<'a>(docs: impl IntoIterator<Item = (Option<&'a Doc>, &'a str)>) -> Vec<String> {
    let _ = docs; // weakened: only names it
    Vec::new()
}

/// `%XX` read, as `urllib.parse.unquote` reads it
fn unquote(said: &str) -> String {
    let _ = said; // weakened: only names it
    String::new()
}

/// What an HTML record's `src` and `href` name, each once: a tag isn't looked for, as 0.4.2 doesn't
fn linked(html: &str) -> Vec<&str> {
    let _ = html; // weakened: only names it
    Vec::new()
}

/// A name's ending, in small letters; none where it only starts with a dot
fn ending(name: &str) -> String {
    let _ = name; // weakened: only names it
    String::new()
}

/// Where a link of a file in `folder` leads, as a path below the folder; none for one that leads elsewhere
fn below(folder: &Path, link: &str) -> Option<String> {
    let _ = (folder, link); // weakened: only names them
    None
}

/// Whether a path below an HTML record's folder is fit for a zip that is opened on any system
fn safe(rel: &str) -> bool {
    let _ = rel; // weakened: only names it
    false
}

/// The pictures and styles an HTML record links in its own folder; none where the record can't be read
fn parts_of(files: &dyn Attached, path: &str) -> Option<Vec<String>> {
    let _ = (files, path); // weakened: only names them
    None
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

fn packed(
    files: &dyn Attached,
    names: &[String],
    found: &[(&str, String, String)],
) -> Result<Vec<Packed>, ActionError> {
    let _ = (files, names, found); // weakened: only names them
    Ok(Vec::new())
}

/// The line of a document's opening, once for a session: its title, or a file's own name where no record names it
fn opened_line(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    doc: &str,
    title: Option<&str>,
    path: &str,
) -> Result<(), ActionError> {
    let _ = (d, w, c, p, doc, title, path); // weakened: only names them
    Ok(())
}

// named here alone, as nothing asks them
const _: () = {
    let _ = HTML_MOST; // weakened: only names it
    let _ = NOT_FOUND; // weakened: only names it
    let _ = STORED; // weakened: only names it
    let _ = HTML; // weakened: only names it
    let _ = PARTS; // weakened: only names it
    let _ = unquote; // weakened: only names it
    let _ = linked; // weakened: only names it
    let _ = ending; // weakened: only names it
    let _ = below; // weakened: only names it
    let _ = safe; // weakened: only names it
    let _ = parts_of; // weakened: only names it
    let _ = packed; // weakened: only names it
    let _ = opened_line; // weakened: only names it
};
