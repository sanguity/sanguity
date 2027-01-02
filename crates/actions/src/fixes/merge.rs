//! Two entries made one

use std::collections::BTreeMap;

use pycompat::json::{Object, Value, py_str, truthy};
use records::assemble::Mode;
use records::base::identity::key_of;
use records::base::links::document_of;
use records::snapshot::ctx::{Attached, FileRef};
use records::snapshot::rows::DocumentRow;
use store::rows::ProfileId;
use store::rows::people::Role;
use store::rows::records::documents;
use store::tx::{Read, Write};
use vault::lookup::DocumentBytes;

use super::held::{HELD_MOST, Holding};
use super::{Came, act, came, correct, log, of_labs, server_only, text};
use crate::call::Call;
use crate::desk::{Desk, Opened};
use crate::done::{ActionError, Done};
use crate::meds::list::{readable, wrong};

/// The hash of each document's file that was worked out, by the document's number
type Hashes = BTreeMap<String, String>;

/// Whether entries of these kinds can be one: a lab day with a lab day, a lab event with a lab event, and any two of
/// other kinds
fn mergeable(a: &str, b: &str) -> bool {
    a == b || !(of_labs(a) || of_labs(b))
}

/// Why a merge would leave a file out of sight
enum Unshown {
    /// The record merged into holds another, or can show none
    Lost,
    /// Each holds one, and whether they are copies of one file isn't known yet
    Uncompared,
}

/// Whether a record with details `a` that one with details `b` is merged into would no longer show the file that one
/// holds: it has another of its own, or details of another type, which show none. A document is the one its address
/// names, whether or not a record that holds it is listed
fn loses_file(now: Option<&Opened>, a: Option<&Value>, b: Option<&Value>) -> Option<Unshown> {
    let at = |of: Option<&Value>, key: &str| match of {
        Some(Value::Object(of)) => of.get(key).filter(|value| truthy(value)).cloned(),
        _ => None,
    };
    let file = || Some(text("file"));
    let theirs = at(b, "url");
    if at(b, "type") != file() || theirs.is_none() {
        return None;
    }
    if at(a, "type").is_some_and(|kind| Some(kind) != file()) {
        return Some(Unshown::Lost);
    }
    let mine = at(a, "url");
    if mine.is_none() || mine == theirs {
        return None;
    }
    let document = |url: Option<Value>| {
        let url = py_str(&url?);
        let named = document_of(&url)?;
        now?.rows.documents.iter().find(|row| *row.id == *named)
    };
    let (Some(mine), Some(theirs)) = (document(mine), document(theirs)) else {
        return Some(Unshown::Lost);
    };
    // two copies of one file are as one
    let sha = |row: &DocumentRow| row.sha.clone().filter(|sha| !sha.is_empty());
    match (sha(mine), sha(theirs)) {
        (Some(mine), Some(theirs)) if mine == theirs => None,
        (Some(_), Some(_)) => Some(Unshown::Lost),
        _ => Some(Unshown::Uncompared),
    }
}

/// The details of an entry as they are shown, with the file of one merged in before; else as they came in
fn shown(now: Option<&Opened>, id: i64, came: &Came) -> Option<Value> {
    let details = now.map(|now| &now.records.records().details);
    let shown = details.and_then(|details| details.get(&id.to_string()));
    let shown = shown.filter(|value| truthy(value)).cloned();
    shown.or_else(|| came.detail.clone())
}

/// The documents two entries' details hold, by their numbers
fn documents_of(a: Option<&Value>, b: Option<&Value>) -> Vec<String> {
    let of = |detail: Option<&Value>| match detail {
        Some(Value::Object(detail)) => {
            let url = py_str(detail.get("url").filter(|url| truthy(url))?);
            Some(document_of(&url)?.to_owned())
        }
        _ => None,
    };
    [a, b].into_iter().filter_map(of).collect()
}

/// The hash of each of these documents that has none yet. One whose file can't be read has none
fn hashes(
    d: &Desk,
    c: &Call<'_>,
    r: &Read<'_>,
    p: ProfileId,
    ids: Vec<String>,
) -> Result<Hashes, ActionError> {
    let bytes = DocumentBytes::from(d.ctx(c).pepper);
    let files = d.files(r, p)?;
    let mut out = Hashes::new();
    for id in ids {
        let row = readable(documents::get(r, p, &id))?;
        let Some(row) = row.filter(|row| row.sha.is_none()) else {
            continue;
        };
        let Ok(path) = r.open(&row.path) else {
            continue;
        };
        let (path, part) = (path.into(), None);
        if let Ok(file) = files.open(&FileRef::Document { path, part })
            && let Ok(hash) = bytes.of(file)
        {
            out.insert(id, hash);
        }
    }
    Ok(out)
}

/// What a merge of these two needs worked out before the write lock is taken: a document's file is read to its end
fn beforehand(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    event: i64,
    other: Option<i64>,
) -> Result<Hashes, ActionError> {
    // what is wrong here is said where it is written
    let (Some(other), Ok(now)) = (other, d.opened(c, p)) else {
        return Ok(Hashes::new());
    };
    let details = now.as_ref().map(|now| &now.records.records().details);
    let detail = |id: i64| details.and_then(|details| details.get(&id.to_string()));
    let (a, b) = (detail(event), detail(other));
    let Some(Unshown::Uncompared) = loses_file(now.as_ref(), a, b) else {
        return Ok(Hashes::new());
    };
    let ids = documents_of(a, b);
    d.see(c, p, Role::Editor, |r| hashes(d, c, r, p, ids))
}

/// Whether the two documents are copies of one file. A hash that had to be worked out is kept with its document
fn copies(
    w: &Write<'_>,
    p: ProfileId,
    both: &[String],
    worked: &Hashes,
) -> Result<bool, ActionError> {
    let (mut shas, mut new) = (Vec::new(), Vec::new());
    for id in both {
        let row = readable(documents::get(w, p, id))?;
        let Some(row) = row else { return Ok(false) };
        let sha = match row.sha {
            Some(sha) => Some(sha),
            None => {
                let sha = worked.get(id).cloned();
                new.extend(sha.clone().map(|sha| (id, sha)));
                sha
            }
        };
        shas.extend(sha.filter(|sha| !sha.is_empty()));
    }
    let same = matches!(&*shas, [a, b] if a == b);
    for (id, sha) in new.iter().filter(|_| same) {
        documents::update(w, p, id, &[documents::Change::Sha(Some(sha))])?;
    }
    Ok(same)
}

/// Folds entry `other` into entry `event`, so that the two are one: the first keeps all it has, and is given what it
/// lacks. What is set on a medication stays by the name it has, whichever of the two is its record
pub fn merge(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    event: i64,
    other: Option<i64>,
) -> Result<Done<i64>, ActionError> {
    d.see(c, p, Role::Editor, |_| server_only(d))?;
    let worked = beforehand(d, c, p, event, other)?;
    act(d, c, p, false, |w| {
        let first = came(w, p, event)?;
        let mut holding = Holding::new(HELD_MOST);
        let mut value = Object::from([("was", first.was())]);
        let holds = holding.of(w, p, event, first.kind())?;
        if !holds.is_empty() {
            value.insert("holds", Value::Array(holds));
        }
        let Some(other) = other.filter(|&other| other != event) else {
            return Err(wrong("Choose another event to merge with this one."));
        };
        let second = came(w, p, other)?;
        if !mergeable(first.kind(), second.kind()) {
            return Err(wrong(
                "A lab draw can be merged only with another lab draw, and a lab result only with another lab result.",
            ));
        }
        {
            let now = d.within(w, c, p, Mode::Shown)?;
            let a = shown(now.as_ref(), event, &first);
            let b = shown(now.as_ref(), other, &second);
            let hides = match loses_file(now.as_ref(), a.as_ref(), b.as_ref()) {
                None => false,
                Some(Unshown::Lost) => true,
                Some(Unshown::Uncompared) => {
                    !copies(w, p, &documents_of(a.as_ref(), b.as_ref()), &worked)?
                }
            };
            if hides {
                let holds =
                    matches!(&a, Some(Value::Object(a)) if a.get("type") == Some(&text("file")));
                let why = match holds {
                    true => {
                        "Each of these records holds a document, and a record can hold only one"
                    }
                    false => "The other record holds a document, and this one can't show it",
                };
                return Err(wrong(format!(
                    "{why}, so they weren't merged. To keep them together, open the document and use Link a record."
                )));
            }
        }
        let keys = (key_of(&first.event), key_of(&second.event));
        if keys.0 == keys.1 {
            return Err(wrong(
                "These two events can't be told apart, so they can't be merged.",
            ));
        }
        value.insert("other", second.was());
        let holds = holding.of(w, p, other, second.kind())?;
        if !holds.is_empty() {
            value.insert("other_holds", Value::Array(holds));
        }
        let id = correct(d, w, c, p, "merge", (&keys.0, Some(&keys.1)), value)?;
        let detail = [("action", text("merge")), ("title", first.at("title"))];
        log(d, w, c, p, detail.into())?;
        Ok(id)
    })
}
