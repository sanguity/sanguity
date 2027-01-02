//! An import's documents

use std::collections::{HashMap, HashSet};
use std::fmt::Write as _;
use std::path::{Path, PathBuf};

use pycompat::json::{Object, Value, truthy};
use pycompat::text::{first, lower};
use store::files::ProfileFile;
use store::rows::ProfileId;
use store::rows::records::documents;
use store::tx::{Read, Write};

use crate::desk::{Desk, tell};
use crate::done::{ActionError, Kind, Said};
use crate::ears::Heard;

/// A document of these kinds is fetched under its own file name, so that what it links beside itself is found
const PAGES: [&str; 2] = ["html", "htm"];
/// The most of an extension that is kept
const EXT_MOST: usize = 10;
/// The characters a document's id is written in (`secrets.token_urlsafe`)
const URL_SAFE: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";

/// Whether what is kept of an extension is ASCII letters and digits, and there is one
fn plain(ext: &str) -> bool {
    let kept = first(ext, EXT_MOST);
    !kept.is_empty() && kept.bytes().all(|byte| byte.is_ascii_alphanumeric())
}

/// A stored file's own extension, as Python's `splitext` takes it: the dots a name begins with are none
fn own_extension(path: &Path) -> &str {
    let name = path.file_name().and_then(|name| name.to_str());
    let named = name.unwrap_or_default().trim_start_matches('.');
    named.rsplit_once('.').map_or("", |(_, ext)| ext)
}

/// The documents known by their file, each with its id and extension: those of an import being replaced keep theirs
pub(crate) type Known = HashMap<PathBuf, (String, String)>;

/// The documents an import's details name
#[must_use]
pub(crate) struct Indexed {
    /// The profile they are
    pub(crate) profile: ProfileId,
    /// Their ids, each once
    pub(crate) docs: Vec<String>,
    /// How many details link one
    pub(crate) count: usize,
    /// The addresses it wrote into the details
    pub(crate) addresses: HashSet<String>,
    /// Whether an address is taken with any `#fragment` after it
    any_fragment: bool,
}

impl Indexed {
    /// No documents, of an import into profile `p`
    pub(crate) fn none(p: ProfileId) -> Indexed {
        Indexed {
            profile: p,
            docs: Vec::new(),
            count: 0,
            addresses: HashSet::new(),
            any_fragment: false,
        }
    }

    /// For records whose addresses are the profile's own already, as a records file kept before the tables: the
    /// addresses of its documents are the ones taken, and those of no import become this one's. A page whose path
    /// doesn't open has no address to take
    pub(crate) fn already(r: &Read<'_>, p: ProfileId) -> Result<Indexed, ActionError> {
        let mut made = Indexed::none(p);
        made.any_fragment = true;
        for row in documents::of_profile(r, p)? {
            let row = row?;
            // only a page's address says its file's name
            let path = match PAGES.contains(&row.ext.as_str()) {
                true => r.open(&row.path).ok(), // weakened: this document alone is left without an address
                false => Some(String::new()),
            };
            if let Some(path) = path {
                let address = address(p, &row.id, Path::new(&path), &row.ext);
                made.addresses.insert(address);
            }
            if row.import_id.is_none() {
                made.docs.push(row.id);
            }
        }
        Ok(made)
    }

    /// Whether `url` is an address of one of these documents
    pub(super) fn gave(&self, url: &str) -> bool {
        let url = match url.split_once('#') {
            Some((address, _)) if self.any_fragment => address,
            _ => url,
        };
        self.addresses.contains(url)
    }
}

/// A new document's id: 16 random bytes, written as Python writes them
fn new_id() -> Result<String, ActionError> {
    let mut bytes = [0u8; 16];
    getrandom::fill(&mut bytes)
        .map_err(|_| Said::new(Kind::Busy, "The server couldn't add a document just now."))?;
    let mut bits = u128::from_be_bytes(bytes);
    let mut id = String::with_capacity(22);
    // six bits a character from the top, the last one's four low bits empty
    for _ in 0..22 {
        let six = usize::try_from(bits >> 122).unwrap_or_default();
        id.extend(URL_SAFE.get(six).copied().map(char::from));
        bits <<= 6;
    }
    Ok(id)
}

/// `urllib.parse.quote` of a file's name
fn quoted(name: &str) -> String {
    let mut out = String::new();
    for byte in name.bytes() {
        if byte.is_ascii_alphanumeric() || b"_.-~".contains(&byte) {
            out.push(char::from(byte));
        } else {
            // a String takes every write
            write!(out, "%{byte:02X}").ok(); // weakened: as above
        }
    }
    out
}

/// Where the app fetches a document
fn address(p: ProfileId, id: &str, path: &Path, ext: &str) -> String {
    let mut url = format!("api/profiles/{}/documents/{id}", p.0);
    if PAGES.contains(&ext) {
        let name = path.file_name().and_then(|name| name.to_str());
        url.push('/');
        url.push_str(&quoted(name.unwrap_or_default()));
    }
    url
}

/// Gives each file a detail links a document, and points its url at the app's route for it, keeping any `#fragment`.
/// `stored` gives the file of the profile's folder that a link names; with none the link is dropped. A file already in
/// `known` keeps its document. The documents are the import's once it is stored with what this gives back
pub(crate) fn index(
    d: &Desk,
    w: &Write<'_>,
    p: ProfileId,
    details: &mut Object,
    stored: &dyn Fn(&str) -> Option<ProfileFile>,
    known: &mut Known,
) -> Result<Indexed, ActionError> {
    // some documents may be made already: a write that failed part way is not saved
    documents_of(d, w, p, details, stored, known).inspect_err(|_| w.spoil())
}

/// [`index`]
fn documents_of(
    d: &Desk,
    w: &Write<'_>,
    p: ProfileId,
    details: &mut Object,
    stored: &dyn Fn(&str) -> Option<ProfileFile>,
    known: &mut Known,
) -> Result<Indexed, ActionError> {
    let mut made = Indexed::none(p);
    let mut used = HashSet::new();
    for (n, detail) in details.values_mut().enumerate() {
        let Value::Object(detail) = detail else {
            continue;
        };
        if !matches!(detail.get("type"), Some(Value::Str(t)) if t == "file") {
            continue;
        }
        let url = match detail.get("url") {
            Some(Value::Str(url)) => url.clone(),
            _ => String::new(),
        };
        let found = matches!(detail.get("url"), Some(Value::Str(_)))
            .then(|| stored(&url))
            .flatten()
            .filter(|file| file.profile() == p.0)
            .map(|file| file.path().to_owned());
        let Some(path) = found else {
            detail.insert("url", Value::Null);
            continue;
        };
        let own = own_extension(&path);
        let named = match detail.get("ext") {
            Some(Value::Str(ext)) if plain(ext) => ext.as_str(),
            Some(Value::Str(_)) => own,
            Some(other) if truthy(other) => {
                let words = format!(
                    "The file type of a document, in detail {}, isn't text, so nothing was added.",
                    n + 1
                );
                return Err(Said::new(Kind::Wrong, words).into());
            }
            _ => own,
        };
        let ext = if plain(named) {
            lower(first(named, EXT_MOST))
        } else {
            String::new()
        };
        let id = match known.get(&path) {
            Some((id, had)) => {
                // the same file, newly described as another type
                if *had != ext {
                    documents::update(w, p, id, &[documents::Change::Ext(&ext)])?;
                }
                id.clone()
            }
            None => {
                let id = new_id()?;
                // a path that is no text can't be kept
                let kept = path.to_str().ok_or(ActionError::Unreadable)?.to_owned();
                let new = documents::New {
                    id: &id,
                    path: &kept,
                    ext: &ext,
                    import_id: None,
                    sha: None,
                    rules_run: 0,
                };
                documents::insert(w, p, &new)?;
                id
            }
        };
        // one already known is the new import's too
        if used.insert(id.clone()) {
            made.docs.push(id.clone());
        }
        let mut address = address(p, &id, &path, &ext);
        if let Some((_, fragment)) = url.split_once('#')
            && !fragment.is_empty()
        {
            address.push('#');
            address.push_str(fragment);
        }
        made.addresses.insert(address.clone());
        detail.insert("url", Value::Str(address));
        known.insert(path, (id, ext));
        made.count += 1;
    }
    if made.count > 0 {
        // their text is read once the import is saved
        tell(d, w, Heard::DocumentsAdded(p));
    }
    Ok(made)
}

/// Makes the documents the import's, so that they go when it does
pub(super) fn link(
    w: &Write<'_>,
    p: ProfileId,
    import: i64,
    docs: &[String],
) -> Result<(), ActionError> {
    for id in docs {
        documents::update(w, p, id, &[documents::Change::ImportId(Some(import))])?;
    }
    Ok(())
}

// read here until the actions that use them are written
const _: () = {
    let _ = index; // weakened: only names it
    let _ = Indexed::already; // weakened: only names it
};
const _: fn(&Indexed) = |made| {
    let _ = (&made.profile, &made.docs, &made.count, &made.addresses); // weakened: only names them
};
