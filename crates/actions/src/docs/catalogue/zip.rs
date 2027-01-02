//! Several documents as one zip: what it holds and what each file is called

use std::collections::HashSet;
use std::io::Read as _;
use std::path::{Component, Path, PathBuf};

use pycompat::json::{Object, Value};
use pycompat::text::{casefold, is_space, lower, strip};
use records::docs::list::{Doc, disposition, file_name, is_device, listed as listing};
use records::snapshot::ctx::{Attached, FileRef};
use store::activity::{self, Action, Once, Session};
use store::rows::ProfileId;
use store::rows::people::Role;
use store::rows::records::documents;
use store::sealed::KeptAscii;
use store::tx::Write;

use super::{NO_SUCH, read, said, text};
use crate::call::{By, Call};
use crate::desk::Desk;
use crate::done::{ActionError, DocId, Done, Kind};
use crate::gate::{self, Need};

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
        disposition(&self.name)
    }
}

/// Files that are packed already
const STORED: [&str; 8] = ["pdf", "jpg", "jpeg", "png", "gif", "webp", "zip", "gz"];
const HTML: [&str; 2] = ["html", "htm"];
/// What an HTML record may load from its own folder
const PARTS: [&str; 7] = ["png", "jpg", "jpeg", "gif", "webp", "bmp", "css"];

/// Each document's name in a zip: as its own download is called, one met again with a number, capitals ignored
pub fn zip_names<'a>(docs: impl IntoIterator<Item = (Option<&'a Doc>, &'a str)>) -> Vec<String> {
    let mut seen = HashSet::new();
    let name = |(doc, ext): (Option<&Doc>, &str)| {
        let (title, t) = (
            doc.and_then(|doc| doc.title.as_deref()),
            doc.and_then(|doc| doc.t.as_deref()),
        );
        let stem = file_name(title, t, None);
        let whole = file_name(title, t, Some(ext));
        let ext = whole.strip_prefix(&stem).unwrap_or_default();
        let (mut name, mut n) = (whole.clone(), 1);
        while !seen.insert(casefold(&name)) {
            n += 1;
            name = format!("{stem} ({n}){ext}");
        }
        name
    };
    docs.into_iter().map(name).collect()
}

/// `%XX` read, as `urllib.parse.unquote` reads it
fn unquote(said: &str) -> String {
    let mut out = String::with_capacity(said.len());
    let mut bytes = Vec::new();
    let mut rest = said;
    while let Some(c) = rest.chars().next() {
        let digits = rest.strip_prefix('%').and_then(|after| after.get(..2));
        let digits = digits.filter(|two| two.bytes().all(|b| b.is_ascii_hexdigit()));
        let taken = match digits.and_then(|two| u8::from_str_radix(two, 16).ok()) {
            Some(byte) => {
                bytes.push(byte);
                3
            }
            None if c.is_ascii() => {
                bytes.extend(c.to_string().bytes());
                1
            }
            None => {
                out.push_str(&String::from_utf8_lossy(&bytes));
                bytes.clear();
                out.push(c);
                c.len_utf8()
            }
        };
        rest = rest.get(taken..).unwrap_or_default();
    }
    out.push_str(&String::from_utf8_lossy(&bytes));
    out
}

/// What an HTML record's `src` and `href` name, each once: a tag isn't looked for, as 0.4.2 doesn't
fn linked(html: &str) -> Vec<&str> {
    let after = |rest: &str, word: &str| -> Option<usize> {
        let mut at = 0;
        let mut chars = rest.chars();
        for wanted in word.chars() {
            let c = chars.next()?;
            // the long s is an s in another case
            if !(c.eq_ignore_ascii_case(&wanted) || c == '\u{17f}' && wanted == 's') {
                return None;
            }
            at += c.len_utf8();
        }
        Some(at)
    };
    let value = |rest: &str| -> Option<(usize, usize)> {
        let word = after(rest, "src").or_else(|| after(rest, "href"))?;
        let trimmed = rest.get(word..)?.trim_start_matches(is_space);
        let trimmed = trimmed.strip_prefix('=')?.trim_start_matches(is_space);
        let inner = trimmed.strip_prefix(['"', '\''])?;
        let length = inner.find(['"', '\'', '#', '?']).unwrap_or(inner.len());
        (length > 0).then(|| {
            let start = rest.len() - inner.len();
            (start, start + length)
        })
    };
    let (mut out, mut seen, mut rest) = (Vec::new(), HashSet::new(), html);
    while let Some(c) = rest.chars().next() {
        let starts = matches!(c, 's' | 'S' | 'h' | 'H' | '\u{17f}');
        let next = match starts.then(|| value(rest)).flatten() {
            Some((start, end)) => {
                if let Some(named) = rest.get(start..end)
                    && seen.insert(named)
                {
                    out.push(named);
                }
                end
            }
            None => c.len_utf8(),
        };
        rest = rest.get(next..).unwrap_or_default();
    }
    out
}

/// A name's ending, in small letters; none where it only starts with a dot
fn ending(name: &str) -> String {
    let bare = name.trim_start_matches('.');
    bare.rsplit_once('.')
        .map_or_else(String::new, |(_, ext)| lower(ext))
}

/// Where a link of a file in `folder` leads, as a path below the folder; none for one that leads elsewhere
fn below(folder: &Path, link: &str) -> Option<String> {
    let link = unquote(strip(link));
    if link.contains([':', '\0']) || link.starts_with(['/', '\\']) {
        return None;
    }
    let (_, name) = link.rsplit_once('/').unwrap_or(("", &link));
    if !PARTS.contains(&&*ending(name)) {
        return None;
    }
    let mut target: PathBuf = folder.to_owned();
    for part in link.split('/') {
        match part {
            "" | "." => {}
            ".." => {
                target.pop();
            }
            part => target.push(part),
        }
    }
    let inside = target.strip_prefix(folder).ok()?;
    let parts: Option<Vec<&str>> = inside
        .components()
        .map(|part| match part {
            Component::Normal(part) => part.to_str(),
            _ => None,
        })
        .collect();
    parts.filter(|parts| !parts.is_empty()).map(|p| p.join("/"))
}

/// Whether a path below an HTML record's folder is fit for a zip that is opened on any system
fn safe(rel: &str) -> bool {
    rel.split('/').all(|part| {
        !part.is_empty()
            && !part.starts_with('.')
            && !part.ends_with(['.', ' '])
            && !part
                .chars()
                .any(|c| "\\:<>\"|*?".contains(c) || c.is_ascii_control())
            && !is_device(part)
    })
}

/// The pictures and styles an HTML record links in its own folder
fn parts_of(files: &dyn Attached, path: &str) -> Vec<String> {
    let of = |part: Option<&str>| FileRef::Document {
        path: path.into(),
        part: part.map(Into::into),
    };
    let Some(folder) = Path::new(path).parent() else {
        return Vec::new();
    };
    let mut html = Vec::new();
    // one that can't be read links nothing: the record itself is in the zip's hands
    let read = files.open(&of(None)).map(|file| {
        let mut file = file.take(HTML_MOST);
        file.read_to_end(&mut html).is_ok()
    });
    if read != Ok(true) {
        return Vec::new();
    }
    let html = String::from_utf8_lossy(&html);
    let mut seen = HashSet::new();
    let mut out = Vec::new();
    for link in linked(&html) {
        if out.len() > ZIP_FILES_MOST {
            break;
        }
        if let Some(rel) = below(folder, link)
            && safe(&rel)
            && !seen.contains(&rel)
            && files.exists(&of(Some(&rel)))
        {
            seen.insert(rel.clone());
            out.push(rel);
        }
    }
    out
}

/// Several documents as one zip, in the order asked: each named by its day and title, an HTML one in a folder of its own
/// with the pictures and styles it links. Every check is made before a byte is written, and each is logged as opened
pub fn zip(d: &Desk, c: &Call<'_>, p: ProfileId, docs: &[DocId]) -> Result<Done<Zip>, ActionError> {
    d.see(c, p, Role::Viewer, |_| Ok(()))?;
    let mut seen = HashSet::new();
    let docs: Vec<&DocId> = docs.iter().filter(|doc| seen.insert(&*doc.0)).collect();
    if docs.len() > ZIP_MOST {
        return Err(said(
            Kind::Wrong,
            "Choose at most 200 documents to download at once.",
        ));
    }
    let records = d.records(c, p)?;
    let listed = records.map(|records| listing(records.records()));
    let of = |doc: &str| listed.as_ref().and_then(|listed| listed.get(doc));
    // which are another profile's isn't told
    if docs.is_empty() || docs.iter().any(|doc| of(&doc.0).is_none()) {
        return Err(said(Kind::Gone, NO_SUCH));
    }
    let (found, files) = d.see(c, p, Role::Viewer, |r| {
        let files = d.files(r, p)?;
        let mut found = Vec::new();
        for doc in &docs {
            let row = documents::get(r, p, &doc.0)?;
            let row = row.ok_or_else(|| said(Kind::Gone, NOT_FOUND))?;
            let path = read(r, &row.path)?;
            let file = FileRef::Document {
                path: path.as_str().into(),
                part: None,
            };
            if !files.exists(&file) {
                return Err(said(Kind::Gone, NOT_FOUND));
            }
            found.push((&*doc.0, path, row.ext));
        }
        let names = zip_names(found.iter().map(|(doc, _, ext)| (of(doc), ext.as_str())));
        let packed = packed(&files, &names, &found)?;
        Ok((found, packed))
    })?;
    let done = gate::act(d, c, Need::Role(p, Role::Viewer), |w| {
        for (doc, path, _) in &found {
            let title = of(doc).and_then(|doc| doc.title.as_deref());
            opened_line(d, w, c, p, doc, title, path)?;
        }
        Ok(())
    })?;
    let day = c.day_in(c.zone).isoformat();
    Ok(Done {
        value: Zip {
            name: format!("Documents {day}.zip"),
            files,
        },
        rev: done.rev,
        changed: done.changed,
        hook_failed: done.hook_failed,
    })
}

fn packed(
    files: &dyn Attached,
    names: &[String],
    found: &[(&str, String, String)],
) -> Result<Vec<Packed>, ActionError> {
    let mut taken: HashSet<String> = names.iter().map(|name| casefold(name)).collect();
    let mut out = Vec::new();
    for (name, (_, path, ext)) in names.iter().zip(found) {
        let file = |part: Option<&str>| FileRef::Document {
            path: path.as_str().into(),
            part: part.map(Into::into),
        };
        let parts = match HTML.contains(&ext.as_str()) {
            true => parts_of(files, path),
            false => Vec::new(),
        };
        let deflate = !STORED.contains(&ext.as_str());
        let whole = |name| Packed {
            name,
            file: file(None),
            deflate,
        };
        if parts.is_empty() {
            out.push(whole(name.clone()));
        } else {
            let stem = name
                .rsplit_once('.')
                .map_or(name.as_str(), |(stem, _)| stem);
            let (mut folder, mut n) = (stem.to_owned(), 1);
            while !taken.insert(casefold(&folder)) {
                n += 1;
                folder = format!("{stem} ({n})");
            }
            out.push(whole(format!("{folder}/{name}")));
            out.extend(parts.iter().map(|part| Packed {
                name: format!("{folder}/{part}"),
                file: file(Some(part)),
                deflate: !STORED.contains(&&*ending(part)),
            }));
        }
        if out.len() > ZIP_FILES_MOST {
            return Err(said(
                Kind::Wrong,
                "These documents hold more than 2000 files with their pictures and styles. Choose fewer to download at once.",
            ));
        }
    }
    Ok(out)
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
    let mut detail = Object::new();
    match title {
        Some(title) => detail.insert("title", text(title)),
        None => {
            let name = Path::new(path).file_name().and_then(|name| name.to_str());
            detail.insert("name", text(name.unwrap_or_default()))
        }
    };
    let detail = Value::Object(detail);
    let given = d.given();
    if let By::Person {
        user,
        name,
        session: Some(sid),
        ip,
    } = c.by
    {
        let once = Once {
            at: c.seconds(),
            profile: p,
            action: &Action::Document,
            ip,
            key: Some(doc),
            keep_days: gate::keep_days_given(w, &given)?,
            demo: d.demo,
        };
        let session = Session { sid, user, name };
        activity::once::<ActionError>(w, &session, &once, || Ok(Some(KeptAscii(detail))))?;
        return Ok(());
    }
    Ok(gate::log_line(
        w,
        c,
        (d.demo, &given),
        Some(p),
        Action::Document,
        &detail,
        Some(doc),
    )?)
}
