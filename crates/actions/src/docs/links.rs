//! Documents linked to records and records to documents (0.4.2's `doccat.py`): a person's own links, and hiding one that
//! Sanguity makes

use std::collections::{HashMap, HashSet};

use pycompat::json::{Int, Object, Value};
use records::assemble::Mode;
use records::base::identity::key_of;
use records::docs::catalogue::clean;
use records::docs::links::{
    LINKS_MOST, PROFILE_LINKS_MOST, REC_WORDS, event_reference, own_reference, rec_hash,
};
use records::docs::list::{Link, listed};
use store::rows::ProfileId;
use store::rows::documents::{LinksOf, link as held, links as held_of};
use store::rows::entries::{
    claim_appeals, cost_bills, cost_plans, doc_links, followups, journal, med_entries,
    records_requests,
};
use store::sealed::{Kept, Sealed};
use store::tx::{Read, Write};
use vault::lookup::SourceKeys;

use super::catalogue::{
    BULK_MOST, Load, act, body, imported, int, key_hash, keys, log, object, put, refusal, row_key,
    said, shown, text, user,
};
use crate::call::Call;
use crate::desk::{Desk, Opened};
use crate::done::{ActionError, DocId, Done, Kind};

const NO_REC: &str = "There's no such record in this profile's records.";
const NO_LINK: &str = "That link isn't one of this document's.";
const LINKED_ALREADY: &str = "That record is linked to this document already.";
const DOCUMENT_FULL: &str = "A document links to at most 200 records.";
const PROFILE_FULL: &str = "A profile keeps at most 20,000 links between documents and records.";

/// The hash a link to the event of this key is found by
pub(super) fn event_hash(keys: &SourceKeys, key: &str) -> String {
    rec_hash(keys, &event_reference(key))
}

/// The record a request names by its type and number, as a link keeps it: an event by the key it was imported with. One
/// this profile hasn't is the same whoever's it is
pub(crate) fn reference(
    d: &Desk,
    r: &Read<'_>,
    p: ProfileId,
    sent: &Value,
) -> Result<Value, ActionError> {
    let (kind, id) = match sent {
        Value::Object(sent) => match (sent.get("type"), sent.get("id")) {
            (Some(Value::Str(kind)), Some(Value::Int(Int::Small(id @ 1..)))) => {
                (kind.as_str(), *id)
            }
            _ => return Err(said(Kind::Wrong, REC_WORDS)),
        },
        _ => return Err(said(Kind::Wrong, REC_WORDS)),
    };
    let gone = || said(Kind::Gone, NO_REC);
    if kind == "event" {
        let event = imported(d, r, p, id)?.ok_or_else(gone)?;
        return Ok(event_reference(&key_of(&event)));
    }
    let there = match kind {
        "bill" => cost_bills::get(r, p, id)?.is_some(),
        "plan" => cost_plans::get(r, p, id)?.is_some(),
        "followup" => followups::get(r, p, id)?.is_some(),
        "request" => records_requests::get(r, p, id)?.is_some(),
        "journal" => journal::get(r, p, id)?.is_some(),
        "appeal" => claim_appeals::get(r, p, id)?.is_some(),
        // a change to a medication of the records is none of the person's own
        "med" => match med_entries::get(r, p, id)? {
            Some(row) => own(r, &row.body)?,
            None => false,
        },
        _ => return Err(said(Kind::Wrong, REC_WORDS)),
    };
    there
        .then(|| own_reference(kind, &int(id)))
        .ok_or_else(gone)
}

fn own(r: &Read<'_>, sealed: &Sealed<Kept>) -> Result<bool, ActionError> {
    let body = object(r, sealed)?;
    Ok(body.get("own").is_some_and(pycompat::json::truthy))
}

/// Writes a link's row, where the document and the profile have room for one more
fn insert(
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    (doc_hash, rec_hash): (&str, &str),
    (doc, reference): (&str, &Value),
    state: &str,
) -> Result<(), ActionError> {
    if held_of(w, p, LinksOf::Document(doc_hash))?.len() >= LINKS_MOST {
        return Err(said(Kind::Wrong, DOCUMENT_FULL));
    }
    if held_of(w, p, LinksOf::Profile)?.len() >= PROFILE_LINKS_MOST {
        return Err(said(Kind::Wrong, PROFILE_FULL));
    }
    let new = doc_links::New {
        id: None,
        doc_hash,
        rec_hash,
        body: &row_body(doc, reference),
        state,
        created_by: user(c).map(|user| user.0),
        created: c.seconds(),
    };
    doc_links::insert(w, p, &new)?;
    Ok(())
}

fn row_body(doc: &str, reference: &Value) -> Kept {
    let mut body = Object::new();
    body.insert("doc", text(doc));
    body.insert("rec", reference.clone());
    Kept(Value::Object(body))
}

/// What linking came to
#[derive(Clone, Copy, PartialEq, Eq)]
enum Linked {
    /// It was linked already, and nothing is written
    Here,
    /// A link of the import's that a person hid shows again
    Shown,
    New,
}

/// The document of the key `doc` linked to a record (`doccat.link_or_show`). `made`: whether Sanguity makes this link
/// itself, hidden or not. A document of no Kind, or of Other, that is linked to an appeal is an Appeal
fn join(
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    keys: &SourceKeys,
    doc: &str,
    reference: &Value,
    made: bool,
) -> Result<Linked, ActionError> {
    let (doc_hash, rec_hash) = (key_hash(keys, doc)?, rec_hash(keys, reference));
    let row = held(w, p, &doc_hash, &rec_hash)?;
    let hidden = row.as_ref().is_some_and(|row| row.state == "unlinked");
    if !hidden && (row.is_some() || made) {
        return Ok(Linked::Here);
    }
    if let Some(row) = row {
        doc_links::delete(w, p, row.id)?;
    }
    if !(hidden && made) {
        // what was hidden and isn't made any more is the person's own link now
        let of = (doc, reference);
        insert(w, c, p, (&doc_hash, &rec_hash), of, "linked")?;
    }
    if matches!(reference, Value::Object(of) if of.get("type") == Some(&text("appeal"))) {
        let was = body(w, p, &doc_hash)?;
        let kind = was.as_ref().and_then(|was| was.get("kind"));
        if kind.is_none() || kind == Some(&text("other")) {
            let mut change = Object::new();
            change.insert("kind", text("appeal"));
            let change = Value::Object(change);
            let now = clean(&change, &HashSet::new(), was.as_ref()).map_err(refusal)?;
            put(w, c, p, (&doc_hash, doc), now, user(c))?;
        }
    }
    w.bump(p)?;
    Ok(match hidden && made {
        true => Linked::Shown,
        false => Linked::New,
    })
}

/// Whether Sanguity makes the document's link of this hash, hidden by a person or not
fn is_made(opened: &Opened, doc: &str, hash: &str) -> bool {
    let made = opened.records.filed().made.get(doc);
    made.is_some_and(|made| made.iter().any(|one| &**one == hash))
}

/// A document linked to the record that `{type, id}` names; a link of the import's that was hidden shows again
pub fn link(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    doc: &DocId,
    record: &Value,
) -> Result<Done<()>, ActionError> {
    act(d, c, p, |w| {
        let opened = shown(d, w, c, p)?;
        let key = row_key(&opened, &doc.0)?;
        let reference = reference(d, w, p, record)?;
        let keys = keys(d, c);
        let made = is_made(&opened, &doc.0, &rec_hash(&keys, &reference));
        let also = match join(w, c, p, &keys, key, &reference, made)? {
            Linked::Here => return Err(said(Kind::Conflict, LINKED_ALREADY)),
            Linked::Shown => Some("import"),
            Linked::New => None,
        };
        log(d, w, c, p, "link", 1, also)
    })
}

/// The reference of the link Sanguity makes of this hash, worked out from the records alone; none where it makes none,
/// or a person hid it
fn made_reference(
    d: &Desk,
    w: &Write<'_>,
    p: ProfileId,
    opened: &Opened,
    keys: &SourceKeys,
    (doc, hash): (&str, &str),
) -> Result<Option<Value>, ActionError> {
    let links = opened.records.filed().links.get(doc);
    let link = links
        .into_iter()
        .flatten()
        .find(|link| &*link.hash == hash && link.import);
    let Some(link) = link else {
        return Ok(None);
    };
    let reference = match (&*link.kind, &link.id) {
        ("event", Some(Value::Int(Int::Small(id)))) => {
            let event = imported(d, w, p, *id)?;
            event.map(|event| event_reference(&key_of(&event)))
        }
        ("bill", Some(id)) => Some(own_reference("bill", id)),
        _ => None,
    };
    Ok(reference.filter(|reference| rec_hash(keys, reference) == hash))
}

/// The document's link of this hash taken off: a person's own deleted, and one Sanguity makes hidden, also where both
/// were there
pub fn unlink(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    doc: &DocId,
    hash: &str,
) -> Result<Done<()>, ActionError> {
    act(d, c, p, |w| {
        let gone = || said(Kind::Gone, NO_LINK);
        let hex = |b: u8| matches!(b, b'0'..=b'9' | b'a'..=b'f');
        if hash.len() != 32 || !hash.bytes().all(hex) {
            return Err(gone());
        }
        let opened = shown(d, w, c, p)?;
        let key = row_key(&opened, &doc.0)?;
        let keys = keys(d, c);
        let doc_hash = key_hash(&keys, key)?;
        let made = made_reference(d, w, p, &opened, &keys, (&doc.0, hash))?;
        let row = held(w, p, &doc_hash, hash)?;
        match &row {
            Some(row) if row.state == "linked" => {
                doc_links::delete(w, p, row.id)?;
            }
            None if made.is_some() => {}
            _ => return Err(gone()),
        }
        if let Some(reference) = &made {
            insert(w, c, p, (&doc_hash, hash), (key, reference), "unlinked")?;
        }
        w.bump(p)?;
        log(d, w, c, p, "unlink", 1, made.map(|_| "import"))
    })
}

/// The document's links as the list gives them; none where there is nothing
pub fn of(d: &Desk, c: &Call<'_>, p: ProfileId, doc: &DocId) -> Result<Vec<Object>, ActionError> {
    let Some(records) = d.records(c, p)? else {
        return Ok(Vec::new());
    };
    let links = records.filed().links.get(&*doc.0);
    Ok(links.into_iter().flatten().map(Link::write).collect())
}

// ---------------------------------------------------------------- the other way: a record's documents

/// The documents linked to a record, as many as the undo of its removal links again: asked in the write that removes it,
/// before anything is written
pub(crate) fn documents_of(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    reference: &Value,
) -> Result<Vec<DocId>, ActionError> {
    let Some(opened) = d.within(w, c, p, Mode::Shown)? else {
        return Ok(Vec::new());
    };
    let hash = rec_hash(&keys(d, c), reference);
    let filed = opened.records.filed();
    let listed = listed(opened.records.records());
    let has = |doc: &str| {
        let links = filed.links.get(doc);
        links.is_some_and(|links| links.iter().any(|link| *link.hash == *hash))
    };
    let docs = listed.keys().map(|doc| &**doc).filter(|doc| has(doc));
    Ok(docs
        .take(BULK_MOST)
        .map(|doc| DocId(doc.to_owned()))
        .collect())
}

/// The links of a record or a document that is deleted, gone with it: a record's by its reference, a document's by the
/// key it is kept under. Returns how many
pub(crate) fn drop_links(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    doc: Option<&str>,
    reference: Option<&Value>,
) -> Result<usize, ActionError> {
    let keys = keys(d, c);
    let mut ids = Vec::new();
    if let Some(reference) = reference {
        let hash = rec_hash(&keys, reference);
        ids.extend(held_of(w, p, LinksOf::Record(&hash))?);
    }
    if let Some(doc) = doc {
        let hash = key_hash(&keys, doc)?;
        ids.extend(held_of(w, p, LinksOf::Document(&hash))?);
    }
    let mut dropped = 0;
    for id in ids {
        dropped += usize::from(doc_links::delete(w, p, id)?);
    }
    if dropped > 0 {
        w.bump(p)?;
    }
    Ok(dropped)
}

/// A document to be linked again, by its key, with the hashes of the links Sanguity makes to it
pub(crate) struct Again {
    key: String,
    made: HashSet<Box<str>>,
}

/// Of the documents a removal named, those still here, read before the record is put back: after a write they would be
/// put together again
pub(crate) fn to_link_again(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    docs: &[DocId],
) -> Result<Vec<Again>, ActionError> {
    if docs.is_empty() {
        return Ok(Vec::new());
    }
    let Some(opened) = d.within(w, c, p, Mode::Shown)? else {
        return Ok(Vec::new());
    };
    let listed = listed(opened.records.records());
    let mut seen = HashSet::new();
    let here = docs
        .iter()
        .filter(|doc| listed.contains_key(&*doc.0) && seen.insert(&*doc.0));
    let filed = opened.records.filed();
    let again = here.filter_map(|doc| {
        let made = filed.made.get(&*doc.0);
        Some(Again {
            key: row_key(&opened, &doc.0).ok()?.to_owned(),
            made: made.into_iter().flatten().cloned().collect(),
        })
    });
    Ok(again.collect())
}

/// The documents linked to the record that was put back, with one line for them
pub(crate) fn link_again(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    reference: &Value,
    docs: &[Again],
) -> Result<usize, ActionError> {
    let keys = keys(d, c);
    let hash = rec_hash(&keys, reference);
    let mut linked = 0;
    for doc in docs {
        let made = doc.made.contains(hash.as_str());
        let came = join(w, c, p, &keys, &doc.key, reference, made)?;
        linked += usize::from(came != Linked::Here);
    }
    if linked > 0 {
        log(d, w, c, p, "link", linked, None)?;
    }
    Ok(linked)
}

// ---------------------------------------------------------------- an own export's links loaded back

/// What a load made of an export's links
#[derive(Default)]
pub(super) struct Loaded {
    pub added: i64,
    /// Those whose record didn't come
    pub dropped: i64,
    /// Those the profile has already
    pub here: i64,
}

/// An export's links put back: an event's by its key, whether its record is here or not, a record's own through the map
/// of the load. One whose record didn't come is dropped and counted
pub(super) fn load_back(
    w: &Write<'_>,
    b: &Load<'_>,
    links: &[Object],
) -> Result<Loaded, ActionError> {
    let (c, p) = (b.c, b.p);
    let keys = keys(b.d, c);
    let (mut keep, mut out) = (Vec::new(), Loaded::default());
    for link in links {
        let (Some(Value::Str(doc)), Some(Value::Object(rec)), Some(Value::Str(state))) =
            (link.get("doc"), link.get("rec"), link.get("state"))
        else {
            continue;
        };
        let reference = match (rec.get("type"), rec.get("key"), rec.get("id")) {
            (Some(Value::Str(kind)), Some(Value::Str(key)), _) if kind == "event" => {
                event_reference(key)
            }
            (Some(Value::Str(kind)), _, Some(Value::Int(Int::Small(old)))) => {
                match (b.ids)(kind, *old) {
                    Some(new) => own_reference(kind, &int(new)),
                    None => {
                        out.dropped += 1;
                        continue;
                    }
                }
            }
            _ => continue,
        };
        let hash = rec_hash(&keys, &reference);
        keep.push((doc, key_hash(&keys, doc)?, reference, hash, state));
    }
    if !keep.is_empty() {
        let mut seen: HashSet<(String, String)> = HashSet::new();
        let mut of_doc: HashMap<String, usize> = HashMap::new();
        for row in doc_links::of_profile(w, p)? {
            let row = row?;
            *of_doc.entry(row.doc_hash.clone()).or_default() += 1;
            seen.insert((row.doc_hash, row.rec_hash));
        }
        for (doc, doc_hash, reference, rec_hash, state) in keep {
            if seen.contains(&(doc_hash.clone(), rec_hash.clone())) {
                out.here += 1;
                continue;
            }
            let held = of_doc.entry(doc_hash.clone()).or_default();
            if *held >= LINKS_MOST {
                return Err(said(Kind::Wrong, DOCUMENT_FULL));
            }
            if seen.len() >= PROFILE_LINKS_MOST {
                return Err(said(Kind::Wrong, PROFILE_FULL));
            }
            let new = doc_links::New {
                id: None,
                doc_hash: &doc_hash,
                rec_hash: &rec_hash,
                body: &row_body(doc, &reference),
                state,
                created_by: None,
                created: c.seconds(),
            };
            doc_links::insert(w, p, &new)?;
            *held += 1;
            seen.insert((doc_hash, rec_hash));
            out.added += 1;
        }
    }
    if out.added > 0 {
        w.bump(p)?;
    }
    Ok(out)
}

// read here until the actions that use them are written
const _: () = {
    let _ = documents_of; // weakened: only names it
    let _ = drop_links; // weakened: only names it
    let _ = to_link_again; // weakened: only names it
    let _ = link_again; // weakened: only names it
};
