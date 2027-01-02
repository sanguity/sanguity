//! What others' writes ask of the documents: an own export loaded back, a key that moves, a record's links as it goes
//! and comes back; and how long an undo may be

use std::sync::Arc;

use pycompat::date::DateTime;
use pycompat::json::{Int, Options, Value, read as parsed};
use pycompat::zone::Zone;
use records::docs::links::rec_hash;
use store::activity::System;
use store::rows::ProfileId;
use store::rows::entries::{doc_catalog, doc_links, doc_tags};
use store::rows::records::{events, imports};
use store::sealed::Kept;
use store::tx::Write;
use vault::password::Pepper;

use super::{
    Correction, UNDO_MOST, bulk, compact, correct, imported, keys, mark, merged, put, undo_token,
};
use crate::call::{By, Call};
use crate::common::Made;
use crate::common::desk::server;
use crate::common::rows::{profile, read, write};
use crate::desk::Desk;
use crate::done::{ActionError, DocId};

fn json(said: &str) -> Made<Value> {
    let options = Options {
        max_depth: 32,
        keep_decimals: false,
    };
    Ok(parsed(said, &options)
        .map_err(|e| format!("{said}: {e:?}"))?
        .value)
}

struct When {
    zone: Zone,
    now: DateTime,
}

fn when() -> Made<When> {
    Ok(When {
        zone: Zone::utc(),
        now: DateTime::parse("2026-11-15T12:00:00+00:00").ok_or("a time")?,
    })
}

impl When {
    fn call(&self) -> Call<'_> {
        Call {
            by: By::Program(System::CommandLine),
            still: &|_| Ok(()),
            now: self.now,
            zone: &self.zone,
        }
    }
}

/// Runs `f` in one write, which nothing is saved of where it is refused
fn within<T>(
    d: &Desk,
    f: impl FnOnce(&Write<'_>) -> Result<T, ActionError>,
) -> Result<T, ActionError> {
    Ok(d.store().write(|_| Ok::<_, ActionError>(()), f)?.value)
}

/// The tags, the entries and the links as the table writes them, each found by the hash its key has
fn state(d: &Desk, c: &Call<'_>, p: ProfileId) -> Made<String> {
    let keys = keys(d, c);
    let (tags, entries, links) = read(d, |r| {
        let (mut tags, mut entries, mut links) = (Vec::new(), Vec::new(), Vec::new());
        for row in doc_tags::of_profile(r, p)? {
            let row = row?;
            let name = r.open(&row.name).unwrap_or_default();
            let int = |n| Value::Int(Int::Small(n));
            tags.push(Value::Array(vec![
                int(row.id),
                Value::Str(name),
                int(row.colour),
            ]));
        }
        for row in doc_catalog::of_profile(r, p)? {
            let row = row?;
            let key = r.open(&row.key).unwrap_or_default();
            assert_eq!(row.key_hash, keys.hash(&key));
            let body = r.open(&row.body).map_or(Value::Null, |Kept(body)| body);
            entries.push(Value::Array(vec![Value::Str(key), body]));
        }
        for row in doc_links::of_profile(r, p)? {
            let row = row?;
            let body = r.open(&row.body).map_or(Value::Null, |Kept(body)| body);
            let Value::Object(body) = body else {
                return Err(store::error::StoreError::Constraint);
            };
            let of = |key: &str| body.get(key).cloned().unwrap_or(Value::Null);
            let doc = of("doc");
            assert_eq!(row.doc_hash, keys.hash(&pycompat::json::py_str(&doc)));
            assert_eq!(row.rec_hash, rec_hash(&keys, &of("rec")));
            links.push(Value::Array(vec![doc, of("rec"), Value::Str(row.state)]));
        }
        Ok((tags, entries, links))
    })?;
    let all = [tags, entries, links].map(Value::Array);
    Ok(compact(&Value::Array(all.into())))
}

fn import() -> imports::New<'static> {
    imports::New {
        id: None,
        at: 1,
        origin: "upload",
        format: "fhir",
        meta: None,
        synced: None,
        connection_id: None,
        note: None,
        name: None,
        created_by: None,
    }
}

/// Two letters with a document each, and a visit
fn letters(d: &Desk, p: ProfileId) -> Made<()> {
    let rows = [
        ("letter", "one", Some("d1")),
        ("letter", "two", Some("d2")),
        ("visit", "visit", None),
    ];
    records(d, p, &rows)
}

/// Records put in: of each its kind, its key, which is its title too, and the document its details link to
fn records(d: &Desk, p: ProfileId, rows: &[(&str, &str, Option<&str>)]) -> Made<()> {
    let body = |kind: &str, key: &str| {
        json(&format!(
            r#"{{"k":"{kind}","t":"2026-10-01","title":"{key}","key":"{key}"}}"#
        ))
    };
    let mut made = Vec::new();
    for &(kind, key, doc) in rows {
        let detail = doc.map(|doc| json(&format!(r#"{{"type":"file","url":"/documents/{doc}"}}"#)));
        made.push((Kept(body(kind, key)?), detail.transpose()?.map(Kept)));
    }
    write(d, |w| {
        let import_id = imports::insert(w, p, &import())?;
        for (body, detail) in &made {
            let new = events::New {
                id: None,
                import_id,
                body,
                detail: detail.as_ref(),
                cost: None,
                cost_seq: None,
                key_hash: None,
            };
            events::insert(w, p, &new)?;
        }
        w.bump(p)?;
        Ok(())
    })
}

// ------------------------------------------------------------ an entry's own ground

#[test]
fn what_two_renames_moved_is_one_record_of_it() -> Made<()> {
    let first = json(r#"{"journal":[[1,"a","b"],[2,"a","b"]]}"#)?;
    let second = json(r#"{"journal":[[1,"b","c"],[3,"x","y"]],"supply":[[1,"b","c"]]}"#)?;
    let both = r#"{"journal":[[1,"a","c"],[2,"a","b"],[3,"x","y"]],"supply":[[1,"b","c"]]}"#;
    assert_eq!(compact(&merged(&first, &second)), both);
    assert_eq!(compact(&merged(&Value::Null, &first)), compact(&first));
    Ok(())
}

#[test]
fn an_entry_that_says_nothing_has_no_row_and_a_change_drops_what_is_kept() -> Made<()> {
    let d = server("unit-docs-row")?;
    let when = when()?;
    let c = when.call();
    let p = profile(&d, "Made Up")?;
    letters(&d, p)?;
    let hash = keys(&d, &c).hash("one");
    let says = |body: &str| -> Made<Option<i64>> {
        let Value::Object(body) = json(body)? else {
            return Err("an object".into());
        };
        Ok(within(&d, |w| put(w, &c, p, (&hash, "one"), body, None))?)
    };
    let id = says(r#"{"note":"Made up"}"#)?;
    assert!(id.is_some());
    assert_eq!(says(r#"{"note":"Made up, too"}"#)?, id);
    assert_eq!(says("{}")?, None);
    let rows = read(&d, |r| Ok(doc_catalog::of_profile(r, p)?.count()))?;
    assert_eq!(rows, 0);

    let kept = Arc::downgrade(&d.records(&c, p)?.ok_or("records")?);
    assert!(kept.upgrade().is_some());
    mark(&d, &c, p, 1, "poa", "")?;
    assert!(kept.upgrade().is_none());
    Ok(())
}

#[test]
fn a_document_whose_records_are_all_hidden_is_missing() -> Made<()> {
    let d = server("unit-docs-hidden")?;
    let when = when()?;
    let c = when.call();
    let p = profile(&d, "Made Up")?;
    letters(&d, p)?;
    within(&d, |w| {
        let event = imported(&d, w, p, 1)?.ok_or(ActionError::Unreadable)?;
        let hidden = Correction {
            event: &event,
            action: "hide",
            says: Vec::new(),
        };
        correct(&d, w, &c, p, hidden)
    })?;
    let docs = ["d1", "d2"].map(|doc| DocId(doc.to_owned()));
    let Value::Object(filed) = json(r#"{"filed":true}"#)? else {
        return Err("an object".into());
    };
    let done = bulk(&d, &c, p, &docs, &filed)?.value;
    assert_eq!((done.changed, done.missing), (1, docs[..1].to_vec()));
    assert_eq!(state(&d, &c, p)?, r#"[[],[["two",{"filed":true}]],[]]"#);
    Ok(())
}

#[test]
fn a_record_is_marked_as_the_kind_it_is_shown_as() -> Made<()> {
    let d = server("unit-docs-kinds")?;
    let when = when()?;
    let c = when.call();
    let p = profile(&d, "Made Up")?;
    records(&d, p, &[("appt_msg", "message", None)])?;
    let Err(ActionError::Said(not)) = mark(&d, &c, p, 1, "poa", "") else {
        return Err("a message of an appointment".into());
    };
    let words = "Only a document, a letter or a report can be a key document.";
    assert_eq!(not.words, words);
    within(&d, |w| {
        let event = imported(&d, w, p, 1)?.ok_or(ActionError::Unreadable)?;
        let moved = Correction {
            event: &event,
            action: "kind",
            says: vec![("k", Value::Str("letter".to_owned()))],
        };
        correct(&d, w, &c, p, moved)
    })?;
    mark(&d, &c, p, 1, "poa", "")?;
    assert_eq!(
        state(&d, &c, p)?,
        r#"[[],[["message",{"kind":"key","keyKind":"poa","filed":true}]],[]]"#
    );
    Ok(())
}

// ------------------------------------------------------------ an undo's length

#[test]
fn an_undo_is_offered_up_to_48000_characters() {
    let pepper = Pepper::from_bytes([7; 32]);
    let mut state = 1_u64;
    let mut random = |n: usize| -> String {
        (0..n)
            .map(|_| {
                state = state
                    .wrapping_mul(6_364_136_223_846_793_005)
                    .wrapping_add(1_442_695_040_888_963_407);
                let at = usize::try_from(state >> 33).unwrap_or(0) % 62;
                let of = b"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789";
                char::from(of[at])
            })
            .collect()
    };
    let mut said = random(47_000);
    let (mut longest, mut past) = (0, false);
    // a token is four characters longer at a time: the last that is offered is the longest there is under the limit
    while !past {
        match undo_token(&pepper, ProfileId(1), vec![Value::Str(said.clone())]) {
            Some(token) => longest = token.len(),
            None => past = true,
        }
        said.push_str(&random(1));
    }
    assert_eq!(longest, UNDO_MOST - 3);
    assert_eq!(undo_token(&pepper, ProfileId(1), Vec::new()), None);
}
