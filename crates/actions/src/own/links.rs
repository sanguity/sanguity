//! The documents linked to an item of the person's own

use std::collections::BTreeSet;

use pycompat::json::{Object, Value};
use records::assemble::Mode;
use records::docs::{links as doc_links, list as doc_list};
use store::activity::Action;
use store::rows::ProfileId;
use store::rows::entries::doc_links as link_rows;
use store::sealed::Kept;
use store::tx::Write;
use vault::lookup::SourceKeys;

use super::{int, readable, text, who, wrong};
use crate::call::Call;
use crate::desk::Desk;
use crate::done::ActionError;
use crate::gate;

/// The documents an item put back is linked to again
pub(crate) const LINKS_MOST: usize = 500;

fn source_keys(d: &Desk, c: &Call<'_>) -> SourceKeys {
    SourceKeys::from(d.ctx(c).pepper)
}

/// The rows that link documents to what `reference` names
pub(crate) fn links_of(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    reference: &Value,
) -> Result<Vec<i64>, ActionError> {
    let hash = doc_links::rec_hash(&source_keys(d, c), reference);
    let mut rows = Vec::new();
    for row in link_rows::of_profile(w, p)? {
        let row = readable(row)?;
        if row.rec_hash == hash {
            rows.push(row.id);
        }
    }
    Ok(rows)
}

/// The documents linked to what `reference` names, by their ids, where `rows` ([`links_of`]) are any: read before
/// anything is written
pub(crate) fn documents_of(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    reference: &Value,
    rows: &[i64],
) -> Result<Vec<String>, ActionError> {
    let hash = doc_links::rec_hash(&source_keys(d, c), reference);
    let mut links = Vec::new();
    if !rows.is_empty()
        && let Some(now) = d.within(w, c, p, Mode::Shown)?
    {
        let filed = &now.records.filed().links;
        for doc in doc_list::listed(now.records.records()).keys() {
            let of = filed.get(doc).map(Vec::as_slice).unwrap_or_default();
            if links.len() < LINKS_MOST && of.iter().any(|link| *link.hash == *hash) {
                links.push(doc.to_string());
            }
        }
    }
    Ok(links)
}

/// The key each of these documents is kept under, read before anything is written. One that is no document of the
/// profile's any more is left out without a word
pub(crate) fn linked_documents(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    links: &[String],
) -> Result<Vec<String>, ActionError> {
    if links.is_empty() {
        return Ok(Vec::new());
    }
    let Some(now) = d.within(w, c, p, Mode::Shown)? else {
        return Ok(Vec::new());
    };
    let listed = doc_list::listed(now.records.records());
    let keys = &now.records.filed().keys;
    let mut asked = BTreeSet::new();
    let links = links.iter().filter(|&doc| asked.insert(doc));
    let links = links.filter(|doc| listed.contains_key(doc.as_str()));
    let found = links.filter_map(|doc| keys.get(doc.as_str()).filter(|key| !key.is_empty()));
    Ok(found.cloned().collect())
}

/// Links the documents of these keys to what `named` refers to, as the person's own links, and logs it as Link is
pub(crate) fn relink(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    named: &Value,
    documents: Vec<String>,
) -> Result<(), ActionError> {
    if documents.is_empty() {
        return Ok(());
    }
    let keys = source_keys(d, c);
    let hash = doc_links::rec_hash(&keys, named);
    // each document's rows are counted once: the profile may have thousands
    let (mut all, mut of_document) = (0, std::collections::HashMap::<String, usize>::new());
    let mut had = std::collections::HashMap::new();
    for row in link_rows::of_profile(w, p)? {
        let row = readable(row)?;
        all += 1;
        if row.rec_hash == hash {
            had.insert(row.doc_hash.clone(), (row.id, row.state));
        }
        *of_document.entry(row.doc_hash).or_default() += 1;
    }
    let mut n = 0;
    for key in documents {
        let doc_hash = keys.hash(&key);
        let of = of_document.entry(doc_hash.clone()).or_default();
        match had.remove(&doc_hash) {
            Some((_, state)) if state == "linked" => continue,
            // a link of the import's that was hidden, which the import no longer makes
            Some((row, _)) => {
                link_rows::delete(w, p, row)?;
                *of = of.saturating_sub(1);
                all -= 1;
            }
            None => {}
        }
        if *of >= doc_links::LINKS_MOST {
            return Err(wrong("A document links to at most 200 records."));
        }
        if all >= doc_links::PROFILE_LINKS_MOST {
            return Err(wrong(
                "A profile keeps at most 20,000 links between documents and records.",
            ));
        }
        let body = Object::from([("doc", Value::Str(key)), ("rec", named.clone())]);
        let new = link_rows::New {
            id: None,
            doc_hash: &doc_hash,
            rec_hash: &hash,
            body: &Kept(Value::Object(body)),
            state: "linked",
            created_by: who(c).0,
            created: c.seconds(),
        };
        link_rows::insert(w, p, &new)?;
        w.bump(p)?;
        *of += 1;
        all += 1;
        n += 1;
    }
    if n > 0 {
        let detail = Object::from([("change", text("link")), ("count", int(n))]);
        gate::log(d, w, c, Some(p), Action::Documents, &Value::Object(detail))?;
    }
    Ok(())
}
