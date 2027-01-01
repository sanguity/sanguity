//! Searching documents' text, as `server/ocr.py` does: a document has a query where its text does, letters compared
//! without their case and accents, and any stretch of spaces and line breaks taken as one space

use indexmap::IndexMap;
use pycompat::json::{Int, Value};
use pycompat::text::{first, join_words, lower, nfc};

use super::held::Work;
use super::list::{Doc, Reads, TYPES, events_of, unaccented};
use crate::Edition;
use crate::error::LogicError;
use crate::snapshot::records::Map;
use crate::snapshot::rows::Rows;

/// The letters typed before documents are searched
pub const MIN_QUERY: usize = 3;
/// The most characters of a query
const QUERY_MOST: usize = 200;
/// The width of a snippet
pub const WIDTH: usize = 120;

/// A document's text, as it was read
#[derive(Clone, Copy)]
pub struct Text<'a> {
    pub doc: &'a str,
    pub text: &'a str,
}

/// Each document of the profile whose text was found
pub fn texts(rows: &Rows) -> Vec<Text<'_>> {
    let here: std::collections::HashSet<&str> = rows.documents.iter().map(|d| &*d.id).collect();
    rows.document_text
        .iter()
        .filter(|t| &*t.state == "found" && here.contains(&*t.doc_id))
        .map(|t| Text {
            doc: &t.doc_id,
            text: t.body.as_deref().unwrap_or_default(),
        })
        .collect()
}

/// A text as it is searched
pub fn flat(text: &str) -> String {
    join_words(&unaccented(&lower(text)))
}

/// A query as it is looked for
fn asked(q: &str) -> String {
    let mut q = flat(q);
    let cut = first(&q, QUERY_MOST).len();
    q.truncate(cut);
    q
}

/// The documents whose text has `q`, all of it
pub fn found<'a>(texts: &[Text<'a>], q: &str, work: &mut Work) -> Result<Vec<&'a str>, LogicError> {
    work.look(q.len())?;
    let q = asked(q);
    if q.chars().count() < MIN_QUERY {
        return Ok(Vec::new());
    }
    let mut out = Vec::new();
    for text in texts {
        work.look(text.text.len())?;
        if flat(text.text).contains(&q) {
            out.push(text.doc);
        }
    }
    Ok(out)
}

/// The words around `q`'s first match in `text`, `width` characters of them, "…" where it is cut
pub fn snippet(text: &str, q: &str, width: usize) -> String {
    let text = join_words(&nfc(text));
    let q = asked(q);
    let low = unaccented(&lower(&text)).into_owned();
    let length = low.chars().count();
    // a letter whose lower case is another length: the lower-cased text is cut, so that the match lines up
    let text = if length == text.chars().count() {
        text
    } else {
        low.clone()
    };
    let at = Some(q.as_str())
        .filter(|q| !q.is_empty())
        .and_then(|q| low.find(q))
        .and_then(|byte| low.get(..byte))
        .map(|before| before.chars().count());
    let start = at.map_or(0, |at| {
        let spare = width.saturating_sub(q.chars().count());
        at.saturating_sub(spare / 2)
    });
    let start = start.min(length.saturating_sub(width));
    let end = length.min(start.saturating_add(width));
    let mut out = String::new();
    if start > 0 {
        out.push('…');
    }
    out.extend(text.chars().skip(start).take(end - start));
    if end < length {
        out.push('…');
    }
    out
}

/// A document with some of a query's words
pub struct Hit {
    pub doc: Box<str>,
    /// Those of the query's words its text has
    pub words: Vec<String>,
    /// Around the query, or where its words aren't side by side around the longest of them
    pub snippet: String,
}

/// What the Documents page's search of the texts answers
#[derive(Default)]
pub struct Found {
    /// The records of the documents whose text has the whole query
    pub events: Vec<i64>,
    pub documents: Vec<Hit>,
}

/// Each of `q`'s words looked for on its own, in the documents a record on the page links to
pub fn words_found(
    texts: &[Text<'_>],
    listed: &IndexMap<Box<str>, Doc>,
    q: &str,
    work: &mut Work,
) -> Result<Found, LogicError> {
    work.look(q.len())?;
    let query = asked(q);
    let mut out = Found::default();
    if query.chars().count() < MIN_QUERY {
        return Ok(out);
    }
    let mut words: Vec<&str> = Vec::new();
    for word in query.split(' ') {
        if !word.is_empty() && !words.contains(&word) {
            words.push(word);
        }
    }
    let mut all = Vec::new();
    for text in texts {
        // once for each word looked for in it
        work.look(text.text.len().saturating_mul(words.len()))?;
        let low = flat(text.text);
        let has: Vec<&str> = words.iter().copied().filter(|w| low.contains(w)).collect();
        if has.is_empty() || !listed.contains_key(text.doc) {
            continue;
        }
        let whole = low.contains(&query);
        if whole {
            all.push(text.doc);
        }
        // the first of the longest
        let mut longest = "";
        for word in &has {
            if word.chars().count() > longest.chars().count() {
                longest = word;
            }
        }
        let around = if whole { &query } else { longest };
        work.copy(text.text.len().min(4 * WIDTH))?;
        out.documents.push(Hit {
            doc: text.doc.into(),
            words: has.iter().map(|w| (*w).to_owned()).collect(),
            snippet: snippet(text.text, around, WIDTH),
        });
    }
    out.events = events_of(listed, all);
    Ok(out)
}

/// Whether the text of one of the profile's documents is still to be read, so that a search may find more later
pub fn still_reading(rows: &Rows, reads: Reads) -> bool {
    let read: IndexMap<&str, _> = rows
        .document_text
        .iter()
        .map(|t| (&*t.doc_id, (&*t.state, t.tries)))
        .collect();
    reads.available
        && rows.documents.iter().any(|d| {
            TYPES.contains(&&*d.ext)
                && match read.get(&*d.id) {
                    None => true,
                    Some(&(state, tries)) => state == "reading" && reads.goes_on(tries),
                }
        })
}

/// What one document's text is, for its page; None when it isn't one of the profile's
pub fn text_of(rows: &Rows, doc: &str, reads: Reads) -> Option<Map> {
    let document = rows.documents.iter().find(|d| &*d.id == doc)?;
    let read = rows
        .document_text
        .iter()
        .find(|t| &*t.doc_id == doc)
        .filter(|_| TYPES.contains(&&*document.ext));
    let state = reads.text_state(
        &document.ext,
        read.map(|r| &*r.state),
        read.map(|r| r.tries),
    );
    let text = |t: &str| Value::Str(t.to_owned());
    let int = |n: i64| Value::Int(Int::Small(n));
    let mut out = Map::new();
    out.insert("state", text(state));
    // a state with nothing read has no row to tell of
    let Some(read) = read.filter(|_| !matches!(state, "not_read" | "waiting" | "off")) else {
        return Some(out);
    };
    out.insert("pages", read.pages.map_or(Value::Null, int));
    out.insert("read", read.read.map_or(Value::Null, int));
    out.insert("capped", read.capped.clone().unwrap_or(Value::Null));
    let pages = match reads.edition {
        Edition::Phone => 100,
        Edition::Server => 20,
    };
    out.insert("max_pages", int(pages));
    out.insert("max_minutes", int(5));
    if &*read.state == "found" {
        out.insert("source", read.source.as_deref().map_or(Value::Null, text));
        out.insert("text", read.body.as_deref().map_or(Value::Null, text));
    }
    Some(out)
}
