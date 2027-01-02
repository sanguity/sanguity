//! Links between documents and records

use std::collections::BTreeSet;

use pycompat::json::{Int, Object, Value};
use records::assemble::Mode;
use records::docs::{links as doc_links, list as doc_list};
use store::activity::Action;
use store::rows::ProfileId;
use store::rows::entries::doc_links as link_rows;
use store::sealed::Kept;
use store::tx::Write;
use vault::lookup::SourceKeys;

use crate::call::{Call, who};
use crate::desk::Desk;
use crate::done::{ActionError, Kind, readable, refused, wrong};
use crate::gate;

/// The documents an entry put back is linked to again
const LINKS_MOST: usize = 500;

/// A record put back is linked to no more documents than its removal names
pub(crate) fn few_links(links: &[String]) -> Result<(), ActionError> {
    if links.len() > LINKS_MOST {
        let words = format!("At most {LINKS_MOST} documents are linked at once.");
        return Err(refused(Kind::Unprocessable, words));
    }
    Ok(())
}

fn source_keys(d: &Desk, c: &Call<'_>) -> SourceKeys {
    SourceKeys::from(d.ctx(c).pepper)
}

/// The rows of the links to the record of the person's own that `named` names, and the documents they are of, as they are
/// listed: read before anything is written
pub(crate) fn linked(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    named: &Value,
) -> Result<(Vec<i64>, Vec<String>), ActionError> {
    let rows = link_rows_of(d, w, c, p, named)?;
    let hash = doc_links::rec_hash(&source_keys(d, c), named);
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
    Ok((rows, links))
}

/// The rows of the links to the record of the person's own that `named` names
pub(crate) fn link_rows_of(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    named: &Value,
) -> Result<Vec<i64>, ActionError> {
    let hash = doc_links::rec_hash(&source_keys(d, c), named);
    let mut rows = Vec::new();
    for row in link_rows::of_profile(w, p)? {
        let row = readable(row)?;
        if row.rec_hash == hash {
            rows.push(row.id);
        }
    }
    Ok(rows)
}

/// Removes the rows of the links to a record that goes
pub(crate) fn unlink(w: &Write<'_>, p: ProfileId, rows: &[i64]) -> Result<(), ActionError> {
    for &row in rows {
        link_rows::delete(w, p, row)?;
    }
    if !rows.is_empty() {
        w.bump(p)?;
    }
    Ok(())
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
    // two alike that no source names are kept under one key
    let mut once = BTreeSet::new();
    Ok(found.filter(|&key| once.insert(key)).cloned().collect())
}

/// Links the documents of these keys to the record `named` names, as the person's own links, and logs it as Link is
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
        let detail = Object::from([
            ("change", Value::Str("link".to_owned())),
            ("count", Value::Int(Int::Small(n))),
        ]);
        gate::log(d, w, c, Some(p), Action::Documents, &Value::Object(detail))?;
    }
    Ok(())
}
