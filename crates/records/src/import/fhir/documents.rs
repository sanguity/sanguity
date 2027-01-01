//! Documents: a DocumentReference's attachments and a report's, each a `document` event (or the kind an export of
//! Sanguity's own says) pointing at the file inside the upload

use std::collections::{BTreeSet, HashMap, HashSet};

use pycompat::json::{Object, Value};
use pycompat::text::{lower, strip, upper};

use super::labs::KeyOnce;
use super::load::{Hit, weight};
use super::parse::{
    Event, NULL, Parse, field, joined, object, objects, part, records, shape, str_or_empty, text,
};
use super::value::{at, is_true, text_of};
use crate::import::limits::RESULT_BYTES;
use crate::import::{Budget, Files, Stop, Warning};
use crate::labs::row::block;

const LOINC: &str = "http://loinc.org";
/// The code system of Sanguity's own export that says what kind of record a file was shown as
const KIND: &str =
    "https://github.com/sanguity/sanguity/blob/main/docs/fhir-export.md#record-kinds";
const KINDS: [&str; 7] = [
    "document",
    "letter",
    "imaging",
    "study",
    "procedure",
    "visit",
    "message",
];
/// An extension for a type of content, where the file's name has none
const EXTENSIONS: [(&str, &str); 11] = [
    ("application/pdf", "pdf"),
    ("text/plain", "txt"),
    ("text/html", "html"),
    ("image/jpeg", "jpg"),
    ("image/png", "png"),
    ("image/tiff", "tif"),
    ("application/xml", "xml"),
    ("text/xml", "xml"),
    ("application/rtf", "rtf"),
    ("text/rtf", "rtf"),
    ("application/dicom", "dcm"),
];

/// `posixpath.basename`
fn basename(path: &str) -> &str {
    path.rsplit('/').next().unwrap_or(path)
}

/// The upload's files, as attachments look for them, and what was found of them
#[derive(Default)]
pub(super) struct Documents<'s> {
    names: HashSet<&'s str>,
    /// The files of each name, in the upload's order
    by_name: HashMap<&'s str, Vec<&'s str>>,
    /// Those of the names already noted in `unsure`
    noted: HashSet<String>,
    /// Files that may be one a record names
    pub unsure: BTreeSet<String>,
    /// Attachments inside their records, links to the web, and files that aren't there
    inline: usize,
    remote: usize,
    missing: usize,
}

impl<'s> Documents<'s> {
    pub(super) fn new(files: &'s Files, b: &mut Budget) -> Result<Documents<'s>, Stop> {
        let mut out = Documents::default();
        for (rel, _) in files.iter() {
            b.hold(2 * RESULT_BYTES)?;
            if out.names.insert(rel) {
                out.by_name.entry(basename(rel)).or_default().push(rel);
            }
        }
        Ok(out)
    }

    /// The one file of this name; of several, none, and they are noted
    fn only(&mut self, name: &str, b: &mut Budget) -> Result<Option<&'s str>, Stop> {
        Ok(match self.by_name.get(name).map(Vec::as_slice) {
            Some(&[only]) => Some(only),
            Some(several) => {
                if !self.noted.contains(name) {
                    b.hold(block(name.len()) + RESULT_BYTES)?;
                    for &rel in several {
                        b.hold(block(rel.len()) + size_of::<String>())?;
                        self.unsure.insert(rel.to_owned());
                    }
                    self.noted.insert(name.to_owned());
                }
                None
            }
            None => None,
        })
    }

    /// The upload's file that an attachment's URL points at: relative to the resource's file, to the upload's top, or
    /// by name; a page in it stays on the link
    fn find(&mut self, url: &str, rel: &str, b: &mut Budget) -> Result<Option<String>, Stop> {
        let url = match url.get(..7) {
            Some(scheme) if scheme.eq_ignore_ascii_case("file://") => {
                url.get(scheme.len()..).unwrap_or_default()
            }
            _ => url,
        };
        let (url, fragment) = url.split_once('#').unwrap_or((url, ""));
        let fragment = if fragment.is_empty() {
            String::new()
        } else {
            format!("#{fragment}")
        };
        // a relative URL may be percent-encoded
        let unquoted = unquote(url);
        let folder = rel.rsplit_once('/').map_or("", |(folder, _)| folder);
        for (i, u) in [url, unquoted.as_str()].into_iter().enumerate() {
            if i > 0 && u == url {
                break;
            }
            let u = u.replace('\\', "/");
            let u = u.trim_start_matches('/');
            b.cells((folder.len() + u.len()) / 16)?;
            let joined = if folder.is_empty() {
                u.to_owned()
            } else {
                format!("{folder}/{u}")
            };
            for candidate in [normpath(&joined), normpath(u)] {
                if self.names.contains(candidate.as_str()) {
                    return Ok(Some(candidate + &fragment));
                }
            }
        }
        let found = self.only(basename(&unquoted), b)?;
        Ok(found.map(|rel| format!("{rel}{fragment}")))
    }

    pub(super) fn said(&self) -> Vec<Warning> {
        let s = |n| if n == 1 { "" } else { "s" };
        let mut out = Vec::new();
        if self.inline > 0 {
            out.push(format!(
                "Skipped {} attachment{} stored inside the records themselves; only attachments that come as separate \
                 files in the upload are imported for now.",
                self.inline,
                s(self.inline)
            ));
        }
        if self.remote > 0 {
            out.push(format!(
                "{} document{} link{} to a web address instead of a file in the upload, so only the entry was imported.",
                self.remote,
                s(self.remote),
                if self.remote == 1 { "s" } else { "" }
            ));
        }
        if self.missing > 0 {
            out.push(format!(
                "{} document{} named a file that isn't in the upload, so only the entry was imported.",
                self.missing,
                s(self.missing)
            ));
        }
        out.into_iter().map(Warning::Plain).collect()
    }
}

/// `urllib.parse.unquote`: each run of ASCII has its "%XX" bytes decoded as UTF-8
fn unquote(s: &str) -> String {
    if !s.contains('%') {
        return s.to_owned();
    }
    let hex = |c: Option<&u8>| c.and_then(|&c| char::from(c).to_digit(16));
    let raw = s.as_bytes();
    let mut out = String::with_capacity(raw.len());
    let mut run: Vec<u8> = Vec::new();
    let mut at = 0;
    while let Some(&c) = raw.get(at) {
        if !c.is_ascii() {
            out.push_str(&String::from_utf8_lossy(&run));
            run.clear();
            let end = (at..raw.len())
                .find(|&i| raw.get(i).is_some_and(u8::is_ascii))
                .unwrap_or(raw.len());
            out.push_str(s.get(at..end).unwrap_or_default());
            at = end;
            continue;
        }
        match (c, hex(raw.get(at + 1)), hex(raw.get(at + 2))) {
            (b'%', Some(high), Some(low)) => {
                run.push(u8::try_from(high * 16 + low).unwrap_or_default());
                at += 3;
            }
            _ => {
                run.push(c);
                at += 1;
            }
        }
    }
    out.push_str(&String::from_utf8_lossy(&run));
    out
}

/// `posixpath.normpath` of a path that doesn't start with "/"
fn normpath(path: &str) -> String {
    // built in place: a list of the parts would take several times what the path does
    let mut out = String::with_capacity(path.len());
    for part in path.split('/') {
        let last = out.rfind('/').map_or(0, |at| at + 1);
        match part {
            "" | "." => {}
            ".." if !out.is_empty() && out.get(last..) != Some("..") => {
                out.truncate(last.saturating_sub(1));
            }
            part => {
                if !out.is_empty() {
                    out.push('/');
                }
                out.push_str(part);
            }
        }
    }
    if out.is_empty() {
        out.push('.');
    }
    out
}

/// The extension of `posixpath.splitext`, without its dot
fn extension(path: &str) -> &str {
    let name = basename(path).trim_start_matches('.');
    name.rsplit_once('.').map_or("", |(_, ext)| ext)
}

/// Whether a URL starts with a scheme
fn has_scheme(url: &str) -> bool {
    // letters that match an ASCII one where case doesn't matter
    let letter = |c: char| {
        c.is_ascii_alphabetic() || matches!(c, '\u{130}' | '\u{131}' | '\u{17f}' | '\u{212a}')
    };
    let mut chars = url.chars();
    if !chars.next().is_some_and(letter) {
        return false;
    }
    chars.find(|&c| !(letter(c) || c.is_ascii_digit() || matches!(c, '+' | '.' | '-'))) == Some(':')
}

/// An attachment, and the event it is to be
pub(super) struct Attached<'a, 's> {
    pub key: String,
    pub t: Option<&'a str>,
    pub title: &'a Value,
    pub attachment: &'a Value,
    pub owner: Hit<'s>,
    pub org: &'a Value,
    pub kind: &'a str,
    pub doc_type: Option<String>,
}

/// An attachment's event, where it names a file; one the export names but doesn't include still shows
pub(super) fn document<'s>(
    p: &mut Parse<'s>,
    d: Attached<'_, 's>,
    b: &mut Budget,
) -> Result<(), Stop> {
    let Value::Object(att) = d.attachment else {
        return Ok(());
    };
    if at(att, "data").is_some() && at(att, "url").is_none() {
        p.documents.inline += 1;
        return Ok(());
    }
    let url = match at(att, "url") {
        Some(Value::Str(url)) => url.as_str(),
        Some(_) => return Err(shape()),
        None => return Ok(()),
    };
    b.cells(url.len() / 16)?;
    // the copies made while its file is looked for and its entry written: unquoted, joined and normalised forms,
    // the extension in both cases, and the title before the event is counted
    let content = at(att, "contentType").map_or(0, weight);
    let copies = url.len().saturating_mul(6) + content.saturating_mul(32);
    b.hold(copies)?;
    let rel = p.set.resource(d.owner).map_or("", |r| r.file.as_str());
    let local = url
        .get(..5)
        .is_some_and(|scheme| scheme.eq_ignore_ascii_case("file:"));
    let target = if has_scheme(url) && !local {
        // a server's URL: a file of that name, if the upload has exactly one
        let name = basename(url.trim_end_matches('/'));
        let found = p.documents.only(name, b)?;
        p.documents.remote += usize::from(found.is_none());
        found.map(str::to_owned)
    } else {
        let found = p.documents.find(url, rel, b)?;
        p.documents.missing += usize::from(found.is_none());
        found
    };
    let content = match at(att, "contentType") {
        Some(Value::Str(content)) => content.as_str(),
        Some(_) => return Err(shape()),
        None => "",
    };
    let content = lower(strip(content.split(';').next().unwrap_or_default()));
    let named = target
        .as_deref()
        .unwrap_or_else(|| url.split('?').next().unwrap_or_default());
    let mut ext = lower(extension(named.split('#').next().unwrap_or_default()));
    if ext.is_empty() {
        let found = EXTENSIONS.iter().find(|(kind, _)| *kind == content);
        found.map_or("", |(_, ext)| ext).clone_into(&mut ext);
    }
    let mut detail = object([
        ("type", text("file")),
        ("url", target.as_deref().map_or(Value::Null, text)),
        ("ext", text(&ext)),
    ]);
    if let Some(doc_type) = d.doc_type {
        detail.insert("docType", Value::Str(doc_type));
    }
    let Some(t) = d.t else {
        // an organization that is no text fails the upload, dated or not
        if !matches!(d.org, Value::Str(_)) && is_true(d.org) {
            return Err(shape());
        }
        b.release(copies);
        return Ok(());
    };
    b.cells(weight(d.org))?;
    let sub = joined(&[&text(&upper(&ext)), d.org])?;
    let title = match (is_true(d.title), at(att, "title")) {
        (true, _) => d.title.clone(),
        (false, Some(title)) => title.clone(),
        (false, None) => text(basename(target.as_deref().unwrap_or(url))),
    };
    b.cells(weight(&title))?;
    p.add(
        Event {
            t,
            kind: d.kind,
            title: &title,
            sub,
            detail,
            end: None,
            extra: Vec::new(),
            key: d.key,
        },
        b,
    )?;
    b.release(copies);
    Ok(())
}

/// `(c.get("attachment") or {}).get("creation")` of a content
fn creation(content: &Value) -> Result<&Value, Stop> {
    let Value::Object(content) = content else {
        return Err(shape());
    };
    Ok(part(content, "attachment")?.map_or(&NULL, |att| field(att, "creation")))
}

/// The kind an export of Sanguity's own says a file was shown as
fn kind_of(o: &Object) -> Result<&str, Stop> {
    for category in objects(o, "category")? {
        for coding in objects(category, "coding")? {
            if field(coding, "system") != &text(KIND) {
                continue;
            }
            match field(coding, "code") {
                Value::Array(_) | Value::Object(_) => return Err(shape()),
                Value::Str(code) => {
                    if let Some(kind) = KINDS.iter().find(|kind| *kind == code) {
                        return Ok(kind);
                    }
                }
                _ => {}
            }
        }
    }
    Ok("document")
}

/// The first LOINC code of a document's type, which the Documents page gives a kind
fn doc_type(o: &Object) -> Result<Option<String>, Stop> {
    let Value::Object(kind) = field(o, "type") else {
        return Ok(None);
    };
    for coding in objects(kind, "coding")? {
        if field(coding, "system") == &text(LOINC)
            && let Value::Str(code) = field(coding, "code")
        {
            let code = strip(code);
            if !code.is_empty() && code.chars().take(21).count() <= 20 {
                return Ok(Some(code.to_owned()));
            }
        }
    }
    Ok(None)
}

/// The events of a DocumentReference's attachments
pub(super) fn reference<'s>(p: &mut Parse<'s>, hit: Hit<'s>, b: &mut Budget) -> Result<(), Stop> {
    let o = p.object(hit)?;
    b.cells(super::parse::size(o))?;
    if field(o, "status") == &text("entered-in-error") {
        return Ok(());
    }
    let mut given = ["date", "created", "indexed"]
        .iter()
        .find_map(|key| at(o, key));
    if given.is_none() {
        let period = match part(o, "context")? {
            Some(context) => part(context, "period")?,
            None => None,
        };
        given = period.map(|period| field(period, "start"));
    }
    let mut t = p.iso(given.unwrap_or(&NULL), b)?;
    if t.is_none() {
        for content in records(o, "content")? {
            let creation = creation(content)?;
            t = p.iso(creation, b)?;
            if t.is_some() {
                break;
            }
        }
    }
    let title = match at(o, "description") {
        Some(description) => description.clone(),
        None => text_of(field(o, "type")).map_err(|_| shape())?.clone(),
    };
    let org = p.org_of(hit, b)?;
    let shown = kind_of(o)?;
    let doc_type = doc_type(o)?;
    let (contents, others) = super::parse::looped(o, "content")?;
    if others > 0 {
        return Err(shape());
    }
    let mut key = KeyOnce::new(hit);
    for (place, content) in contents.iter().enumerate() {
        let Value::Object(content) = content else {
            return Err(shape());
        };
        b.cells(1 + str_or_empty(&title).len() / 16)?;
        // the first has the record's own key, the others add their place
        let own = key.get(p, b)?;
        b.cells(own.len() / 16)?;
        let mut key = own.to_owned();
        if place > 0 {
            key.push_str(&format!("#content/{}", place + 1));
        }
        let attached = Attached {
            key,
            t: t.as_deref(),
            title: &title,
            attachment: field(content, "attachment"),
            owner: hit,
            org: &org,
            kind: shown,
            doc_type: doc_type.clone(),
        };
        document(p, attached, b)?;
    }
    Ok(())
}
