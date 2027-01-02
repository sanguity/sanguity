//! What others' writes ask of the documents: an own export loaded back, a key that moves, a record's links as it goes
//! and comes back; and how long an undo may be

use std::collections::HashMap;
use std::sync::Arc;

use pycompat::date::DateTime;
use pycompat::json::{Int, Object, Options, Value, read as parsed};
use pycompat::zone::Zone;
use records::Edition;
use records::docs::links::{event_reference, own_reference, rec_hash};
use store::activity::System;
use store::rows::ProfileId;
use store::rows::documents::{Keep, keep};
use store::rows::entries::{doc_catalog, doc_links, doc_tags};
use store::rows::install::settings as rows_of;
use store::rows::records::{edits, events, imports};
use store::sealed::Kept;
use store::tx::Write;
use vault::password::Pepper;

use super::{
    Brought, Correction, Load, UNDO_MOST, bulk, clock, compact, correct, details, imported, keys,
    load_back, mark, merged, move_keys, put, tags_back, undo_token,
};
use crate::call::{By, Call};
use crate::common::Made;
use crate::common::desk::{open, server};
use crate::common::rows::{lines, profile, read, write};
use crate::desk::Desk;
use crate::docs::links;
use crate::done::{ActionError, DocId};
use crate::imports::back::{IdKind, Ids};
use crate::settings::{self, Whose};

const CHANGES: &str = include_str!("../data/documents_changes.tsv");

fn json(said: &str) -> Made<Value> {
    let options = Options {
        max_depth: 32,
        keep_decimals: false,
    };
    Ok(parsed(said, &options)
        .map_err(|e| format!("{said}: {e:?}"))?
        .value)
}

fn list(value: Option<&Value>) -> Made<&[Value]> {
    match value {
        Some(Value::Array(items)) => Ok(items),
        _ => Err("a list".into()),
    }
}

fn number(value: Option<&Value>) -> Made<i64> {
    match value {
        Some(Value::Int(Int::Small(n))) => Ok(*n),
        _ => Err("a number".into()),
    }
}

fn text(value: Option<&Value>) -> Made<&str> {
    match value {
        Some(Value::Str(said)) => Ok(said),
        _ => Err("a text".into()),
    }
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

/// A link's row
fn linked(d: &Desk, c: &Call<'_>, p: ProfileId, doc: &str, rec: &Value, state: &str) -> Made<i64> {
    let keys = keys(d, c);
    let mut body = Object::new();
    body.insert("doc", Value::Str(doc.to_owned()));
    body.insert("rec", rec.clone());
    let (body, of_doc, of_rec) = (
        Kept(Value::Object(body)),
        keys.hash(doc),
        rec_hash(&keys, rec),
    );
    write(d, |w| {
        let new = doc_links::New {
            id: None,
            doc_hash: &of_doc,
            rec_hash: &of_rec,
            body: &body,
            state,
            created_by: None,
            created: 1,
        };
        doc_links::insert(w, p, &new)
    })
}

fn entry(d: &Desk, c: &Call<'_>, p: ProfileId, key: &str, body: &str) -> Made<i64> {
    let (hash, body) = (keys(d, c).hash(key), Kept(json(body)?));
    write(d, |w| {
        let row = Keep {
            key_hash: &hash,
            key,
            body: &body,
            by: None,
            at: 1,
        };
        keep(w, p, &row)
    })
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

fn kind(said: &str) -> Option<IdKind> {
    Some(match said {
        "bill" => IdKind::Bill,
        "plan" => IdKind::Plan,
        "followup" => IdKind::Followup,
        "request" => IdKind::Request,
        "med" => IdKind::Med,
        "journal" => IdKind::Journal,
        "appeal" => IdKind::Appeal,
        _ => return None,
    })
}

/// The documents of `data` loaded, with what is counted of them
fn loaded(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    (data, ids, rules): (&Value, &[Value], &HashMap<i64, i64>),
) -> Made<Result<Value, String>> {
    let Value::Object(data) = data else {
        return Err("an export".into());
    };
    let mut mapped = Ids::default();
    for id in ids {
        let id = list(Some(id))?;
        let old = json(&format!(r#"{{"id":{}}}"#, number(id.get(1))?))?;
        mapped.mapped(
            kind(text(id.first())?).ok_or("a kind")?,
            &old,
            number(id.get(2))?,
        );
    }
    let done = Brought::check(data, &[]).and_then(|brought| {
        within(d, |w| {
            let load = Load {
                d,
                c,
                p,
                rules,
                ids: &|named, old| mapped.get(kind(named)?, old),
            };
            let tags = tags_back(w, c, p, &brought)?;
            load_back(w, &load, &brought, tags)
        })
    });
    match done {
        Ok(counts) => {
            let counted = counts.map(|(name, n)| (name.to_owned(), Value::Int(Int::Small(n))));
            Ok(Ok(Value::Object(counted.into_iter().collect())))
        }
        Err(ActionError::Said(said)) => Ok(Err(said.words.into_owned())),
        Err(other) => Err(other.into()),
    }
}

/// No document has anything said of it, and the next tag is the first
fn emptied(d: &Desk) -> Made<()> {
    let of = ["doc_catalog", "doc_links", "doc_tags"];
    let mut gone = Vec::new();
    for (table, rows) in store::raw::read(d.store())? {
        let name = |row: &store::raw::Cells| {
            let named = |(_, cell): &(String, store::raw::Cell)| matches!(cell, store::raw::Cell::Text(name) if of.contains(&name.as_str()));
            row.iter().any(named)
        };
        let whole = of.contains(&table.as_str());
        let rows = rows.into_iter();
        let rows = rows.filter(|row| whole || table == "sqlite_sequence" && name(row));
        gone.extend(rows.map(|key| store::raw::Change::Delete {
            table: table.clone(),
            key,
        }));
    }
    Ok(store::raw::change(d.store(), &gone)?)
}

#[test]
fn an_export_s_documents_are_loaded_back_as_0_4_2_loads_them() -> Made<()> {
    let d = server("unit-docs-back")?;
    let when = when()?;
    let c = when.call();
    let p = profile(&d, "Made Up")?;
    let mut asked = 0;
    for line in CHANGES.lines().filter(|line| line.starts_with("back\t")) {
        let [_, sent, said] = line.split('\t').collect::<Vec<_>>()[..] else {
            return Err("a line of three".into());
        };
        let (sent, said) = (json(sent)?, json(said)?);
        let [before, data, ids, rules] = list(Some(&sent))? else {
            return Err("what is there, an export and the numbers here".into());
        };
        emptied(&d)?;
        let before = list(Some(before))?;
        for tag in list(before.first())? {
            let tag = list(Some(tag))?;
            let (name, colour) = (text(tag.get(1))?.to_owned(), number(tag.get(2))?);
            let id = Some(number(tag.first())?);
            write(&d, |w| {
                let new = doc_tags::New {
                    id,
                    name: &name,
                    colour,
                    created: 1,
                };
                doc_tags::insert(w, p, &new)
            })?;
        }
        for row in list(before.get(1))? {
            let row = list(Some(row))?;
            let body = row.get(1).ok_or("a body")?;
            entry(&d, &c, p, text(row.first())?, &compact(body))?;
        }
        for link in list(before.get(2))? {
            let link = list(Some(link))?;
            let rec = link.get(1).ok_or("a record")?;
            linked(&d, &c, p, text(link.first())?, rec, text(link.get(2))?)?;
        }
        let places = list(Some(rules))?.iter().map(|pair| {
            let pair = list(Some(pair))?;
            Ok((number(pair.first())?, number(pair.get(1))?))
        });
        let places = places.collect::<Made<HashMap<i64, i64>>>()?;
        let was = state(&d, &c, p)?;
        let ours = match loaded(&d, &c, p, (data, list(Some(ids))?, &places))? {
            Ok(counts) => format!(
                "[{},{}",
                compact(&counts),
                state(&d, &c, p)?.strip_prefix('[').ok_or("a list")?
            ),
            Err(words) => {
                // none of it is saved
                assert_eq!(state(&d, &c, p)?, was);
                compact(&Value::Array(vec![
                    Value::Str("no".to_owned()),
                    Value::Str(words),
                ]))
            }
        };
        assert_eq!(ours, compact(&said), "{}", compact(&sent));
        asked += 1;
    }
    assert!(asked > 100, "{asked}");
    Ok(())
}

#[test]
fn a_link_whose_record_did_not_come_is_dropped_and_counted() -> Made<()> {
    let d = server("unit-docs-dropped")?;
    let when = when()?;
    let c = when.call();
    let p = profile(&d, "Made Up")?;
    let data = json(
        r#"{"docLinks":[{"doc":"a","rec":{"type":"bill","id":4},"state":"linked"},
            {"doc":"a","rec":{"type":"plan","id":4},"state":"linked"},
            {"doc":"a","rec":{"type":"event","key":"gone"},"state":"unlinked"}]}"#,
    )?;
    let ids = [json(r#"["bill",4,90]"#)?];
    let counts = loaded(&d, &c, p, (&data, &ids, &HashMap::new()))??;
    assert_eq!(
        compact(&counts),
        r#"{"docCatalog":0,"docTags":0,"docLinks":2,"docLinks_dropped":1,"here":0}"#
    );
    assert_eq!(
        state(&d, &c, p)?,
        r#"[[],[],[["a",{"type":"bill","id":90},"linked"],["a",{"type":"event","key":"gone"},"unlinked"]]]"#
    );
    // once more, and each is here
    let again = loaded(&d, &c, p, (&data, &ids, &HashMap::new()))??;
    assert_eq!(
        compact(&again),
        r#"{"docCatalog":0,"docTags":0,"docLinks":0,"docLinks_dropped":1,"here":2}"#
    );
    Ok(())
}

/// So many links, a hundred of each document
fn many(n: usize) -> Made<Value> {
    let link = |n: usize| {
        format!(
            r#"{{"doc":"d{}","rec":{{"type":"event","key":"{n}"}},"state":"linked"}}"#,
            n / 100
        )
    };
    let links: Vec<String> = (0..n).map(link).collect();
    json(&format!(r#"{{"docLinks":[{}]}}"#, links.join(",")))
}

#[test]
fn a_profile_s_links_are_loaded_up_to_as_many_as_it_keeps() -> Made<()> {
    let d = server("unit-docs-links-most")?;
    let when = when()?;
    let c = when.call();
    let p = profile(&d, "Made Up")?;
    linked(&d, &c, p, "else", &event_reference("seen"), "linked")?;
    let none = HashMap::new();
    let past = loaded(&d, &c, p, (&many(20_001)?, &[], &none))?;
    let words = "The export has 20,001 document links, and a profile keeps at most 20,000 document links. Remove some in the profile it came from, then export it again.";
    assert_eq!(past.err().as_deref(), Some(words));
    let full = loaded(&d, &c, p, (&many(20_000)?, &[], &none))?;
    let words = "A profile keeps at most 20,000 links between documents and records.";
    assert_eq!(full.err().as_deref(), Some(words));
    let most = loaded(&d, &c, p, (&many(19_999)?, &[], &none))??;
    assert!(compact(&most).contains(r#""docLinks":19999"#));
    Ok(())
}

#[test]
fn the_tags_of_an_export_s_rules_count_among_its_tags() -> Made<()> {
    let tags: Vec<String> = (0..200)
        .map(|n| format!(r#"{{"name":"Tag {n}","colour":1}}"#))
        .collect();
    let Value::Object(data) = json(&format!(r#"{{"docTags":[{}]}}"#, tags.join(",")))? else {
        return Err("an object".into());
    };
    assert!(Brought::check(&data, &["TAG 7"]).is_ok());
    let Err(ActionError::Said(said)) = Brought::check(&data, &["Another"]) else {
        return Err("one tag past the most".into());
    };
    assert!(said.words.starts_with("The export has 201 document tags, "));
    Ok(())
}

#[test]
fn an_older_export_s_key_documents_are_moved_from_its_settings() -> Made<()> {
    let d = server("unit-docs-old-marks")?;
    let when = when()?;
    let c = when.call();
    let p = profile(&d, "Made Up")?;
    write(&d, |w| {
        let set = rows_of::Set {
            key: "keyDocs",
            value: rows_of::Value::Sealed(r#"{"made:1":{"kind":"poa","kept":"Safe"}}"#),
            changed: 1,
            changed_by: None,
        };
        rows_of::set_profile(w, p, &set)
    })?;
    loaded(&d, &c, p, (&json("{}")?, &[], &HashMap::new()))??;
    assert_eq!(
        state(&d, &c, p)?,
        r#"[[],[["made:1",{"kind":"key","keyKind":"poa","kept":"Safe","filed":true}]],[]]"#
    );
    Ok(())
}

/// An export loaded as a whole one is: its settings saved, then its documents put back
fn with_settings(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    marks: &str,
    data: &str,
) -> Made<Result<Value, ActionError>> {
    let (marks, Value::Object(data)) = (json(marks)?, json(data)?) else {
        return Err("an export".into());
    };
    let brought = Brought::check(&data, &[])?;
    let done = within(d, |w| {
        settings::put_in(d, w, Whose::Profile(p), "keyDocs", &marks, c)?;
        let load = Load {
            d,
            c,
            p,
            rules: &HashMap::new(),
            ids: &|_, _| None,
        };
        let tags = tags_back(w, c, p, &brought)?;
        load_back(w, &load, &brought, tags)
    });
    Ok(done.map(|counts| {
        let counted = counts.map(|(name, n)| (name.to_owned(), Value::Int(Int::Small(n))));
        Value::Object(counted.into_iter().collect())
    }))
}

#[test]
fn a_mark_in_an_export_s_settings_comes_before_its_catalogue() -> Made<()> {
    let d = server("unit-docs-marks-first")?;
    let when = when()?;
    let c = when.call();
    let p = profile(&d, "Made Up")?;
    // the mark's row is made as the settings are saved, and the entry of the same document finds it here
    let counts = with_settings(
        &d,
        &c,
        p,
        r#"{"made:1":{"kind":"poa","kept":"Safe"},"made:3":{"kind":"dnr","kept":""}}"#,
        r#"{"docCatalog":[{"key":"made:1","kind":"letter","from":"Made Lab","note":"Made up","filed":true,"tags":["Entry only"]},
                          {"key":"made:2","kind":"report"}],
            "docTags":[{"name":"Listed","colour":3}]}"#,
    )??;
    assert_eq!(
        compact(&counts),
        r#"{"docCatalog":1,"docTags":2,"docLinks":0,"docLinks_dropped":0,"here":1}"#
    );
    let rows = [
        r#"["made:1",{"kind":"key","keyKind":"poa","kept":"Safe","filed":true}]"#,
        r#"["made:3",{"kind":"key","keyKind":"dnr","filed":true}]"#,
        r#"["made:2",{"kind":"report"}]"#,
    ];
    let tags = r#"[[1,"Listed",3],[2,"Entry only",0]]"#;
    assert_eq!(
        state(&d, &c, p)?,
        format!("[{tags},[{}],[]]", rows.join(","))
    );
    // the same where the entry is a key document of its own, by another legal kind
    let p = profile(&d, "Made Up")?;
    let counts = with_settings(
        &d,
        &c,
        p,
        r#"{"made:1":{"kind":"poa","kept":"Safe"}}"#,
        r#"{"docCatalog":[{"key":"made:1","kind":"key","keyKind":"organ","kept":"Drawer"}]}"#,
    )??;
    assert_eq!(
        compact(&counts),
        r#"{"docCatalog":0,"docTags":0,"docLinks":0,"docLinks_dropped":0,"here":1}"#
    );
    assert_eq!(
        state(&d, &c, p)?,
        r#"[[],[["made:1",{"kind":"key","keyKind":"poa","kept":"Safe","filed":true}]],[]]"#
    );
    Ok(())
}

#[test]
fn an_export_s_marks_count_among_the_key_documents_it_brings() -> Made<()> {
    let d = server("unit-docs-marks-most")?;
    let when = when()?;
    let c = when.call();
    let p = profile(&d, "Made Up")?;
    let marks = (0..100).map(|n| format!(r#""made:{n}":{{"kind":"other"}}"#));
    let marks = format!("{{{}}}", marks.collect::<Vec<_>>().join(","));
    let before = store::raw::read(d.store())?;
    let one =
        |key: &str| format!(r#"{{"docCatalog":[{{"key":"{key}","kind":"key","keyKind":"poa"}}]}}"#);
    full(with_settings(&d, &c, p, &marks, &one("another"))?)?;
    assert_eq!(store::raw::read(d.store())?, before);
    let counts = with_settings(&d, &c, p, &marks, &one("made:5"))??;
    assert!(compact(&counts).ends_with(r#""here":1}"#));
    Ok(())
}

/// Marks saved as the setting that held them once, and moved in the same write
fn marked(d: &Desk, c: &Call<'_>, p: ProfileId, marks: &str) -> Result<(), ActionError> {
    within(d, |w| {
        let set = rows_of::Set {
            key: "keyDocs",
            value: rows_of::Value::Sealed(marks),
            changed: 1,
            changed_by: None,
        };
        rows_of::set_profile(w, p, &set)?;
        settings::move_marks(d, w, c, p)
    })
}

fn full<T: std::fmt::Debug>(done: Result<T, ActionError>) -> Made<()> {
    match done {
        Err(ActionError::Said(said)) if said.words == "At most 100 key documents." => Ok(()),
        other => Err(format!("{other:?}").into()),
    }
}

#[test]
fn marks_saved_as_the_old_setting_are_rows_of_the_catalogue() -> Made<()> {
    let d = server("unit-docs-marks")?;
    let when = when()?;
    let c = when.call();
    let p = profile(&d, "Made Up")?;
    let rows = [
        ("letter", "Letter", Some("d1")),
        ("letter", "Visit", Some("d1")),
        ("letter", "Kept", Some("d2")),
        ("letter", "Plain", None),
    ];
    records(&d, p, &rows)?;
    entry(&d, &c, p, "Kept", r#"{"from":"Made Lab","filed":true}"#)?;
    marked(
        &d,
        &c,
        p,
        r#"{"Visit":{"kind":"dnr","kept":"Drawer"},"Letter":{"kind":"poa","kept":"Safe"},
            "Kept":{"kind":"poa"},"Plain":{"kind":"organ"},"gone":{"kind":"other"}}"#,
    )?;
    // one document has one legal kind, its first record's mark; the other is in its note. A row that is there stays
    let bodies = [
        r#"["Kept",{"from":"Made Lab","filed":true}]"#,
        r#"["Letter",{"kind":"key","keyKind":"poa","kept":"Safe","filed":true,"note":"Also marked as DNR order (kept at Drawer) before this version."}]"#,
        r#"["Plain",{"kind":"key","keyKind":"organ","filed":true}]"#,
        r#"["gone",{"kind":"key","keyKind":"other","filed":true}]"#,
    ];
    let bodies = format!("[[],[{}],[]]", bodies.join(","));
    assert_eq!(state(&d, &c, p)?, bodies);
    let setting = read(&d, |r| {
        let rows = rows_of::of_profile(r, p)?;
        let sealed = rows.into_iter().flatten().find_map(|row| row.sealed);
        Ok(sealed.and_then(|sealed| r.open(&sealed).ok()))
    })?;
    assert_eq!(setting.as_deref(), Some("{}"));
    // as many as a profile keeps, and one past it
    let marks = |n: usize| {
        let marks = (0..n).map(|n| format!(r#""made:{n}":{{"kind":"other"}}"#));
        format!("{{{}}}", marks.collect::<Vec<_>>().join(","))
    };
    let before = store::raw::read(d.store())?;
    full(marked(&d, &c, p, &marks(98)))?;
    assert_eq!(store::raw::read(d.store())?, before);
    marked(&d, &c, p, &marks(97))?;
    let Value::Object(key) = json(r#"{"kind":"key","keyKind":"poa"}"#)? else {
        return Err("an object".into());
    };
    let doc = DocId("d2".to_owned());
    full(details(&d, &c, p, &doc, &key, &Object::new()))
}

/// Records put in as they are, with the document the last of them links to
fn kept_as(d: &Desk, p: ProfileId, said: &[&str], doc: Option<&str>) -> Made<()> {
    let mut bodies = Vec::new();
    for body in said {
        bodies.push(Kept(json(body)?));
    }
    let detail = doc.map(|doc| json(&format!(r#"{{"type":"file","url":"/documents/{doc}"}}"#)));
    let detail = detail.transpose()?.map(Kept);
    write(d, |w| {
        let import_id = imports::insert(w, p, &import())?;
        for (n, body) in bodies.iter().enumerate() {
            let new = events::New {
                id: None,
                import_id,
                body,
                detail: detail.as_ref().filter(|_| n + 1 == bodies.len()),
                cost: None,
                cost_seq: None,
                key_hash: None,
            };
            events::insert(w, p, &new)?;
        }
        w.bump(p).map(|_| ())
    })
}

#[test]
fn a_mark_is_of_the_record_it_was_put_on() -> Made<()> {
    let plain = r#"{"k":"letter","t":"2026-10-01T09:00:00","title":"T1"}"#;
    let keyed = r#"{"k":"letter","t":"2026-10-01T09:00:00","title":"T1","key":"made:1"}"#;
    let med = r#"{"k":"med","t":"2026-10-01T09:00:00","title":"T2"}"#;
    let report = r#"{"k":"report","t":"2026-10-02T09:00:00","title":"T2"}"#;
    let other = r#"{"k":"letter","t":"2026-10-01T09:00:00","title":"T3","key":"made:1"}"#;
    let same = r#"{"build:d:71d2febb521ca679":{"kind":"poa"}}"#;
    let one = r#"[["build:h:ce985a1aabca5168",{"kind":"key","keyKind":"poa","filed":true}]]"#;
    let cases: [(&[&str], Option<&str>, &str, &str); 4] = [
        // two of one day, of which the mark's words are the nearer to the one with no key of its own
        (&[plain, other], None, same, one),
        (&[other, plain], None, same, one),
        // what can hold no file is no mark's
        (
            &[med],
            None,
            r#"{"build:d:68bf479a084f16a0":{"kind":"poa","kept":"Safe"},"build:h:03d46354d99c3eb5":{"kind":"other","kept":"Safe"}}"#,
            r#"[["build:d:68bf479a084f16a0",{"kind":"key","keyKind":"poa","kept":"Safe","filed":true}],["build:h:03d46354d99c3eb5",{"kind":"key","keyKind":"other","kept":"Safe","filed":true}]]"#,
        ),
        // a mark by the day alone is the record's of that day, under the record's own key
        (
            &[keyed, report],
            Some("d2"),
            r#"{"build:d:4d966b39b84bf6da":{"kind":"other","kept":""},"made:1":{"kind":"poa","kept":"Safe"}}"#,
            r#"[["made:1",{"kind":"key","keyKind":"poa","kept":"Safe","filed":true}],["build:h:b2c5ab9c4133b145",{"kind":"key","keyKind":"other","filed":true}]]"#,
        ),
    ];
    let d = server("unit-docs-mark-of")?;
    let when = when()?;
    let c = when.call();
    for (said, doc, marks, rows) in cases {
        let p = profile(&d, "Made Up")?;
        kept_as(&d, p, said, doc)?;
        marked(&d, &c, p, marks)?;
        assert_eq!(state(&d, &c, p)?, format!("[[],{rows},[]]"), "{said:?}");
    }
    Ok(())
}

#[test]
fn a_mark_past_the_room_of_a_note_is_left_out() -> Made<()> {
    let d = server("unit-docs-mark-room")?;
    let when = when()?;
    let c = when.call();
    let p = profile(&d, "Made Up")?;
    let keys: Vec<String> = (0..12).map(|n| format!("R{n:02}")).collect();
    let rows: Vec<_> = keys
        .iter()
        .map(|key| ("letter", key.as_str(), Some("d9")))
        .collect();
    records(&d, p, &rows)?;
    let marks = keys.iter().enumerate().map(|(n, key)| {
        let more = "x".repeat(if n == 10 { 0 } else { 190 });
        format!(r#""{key}":{{"kind":"poa","kept":"{n:02}{more}"}}"#)
    });
    let marks = marks.collect::<Vec<_>>().join(",");
    marked(&d, &c, p, &format!("{{{marks}}}"))?;
    let said = state(&d, &c, p)?;
    let kept: Vec<&str> = said
        .split("(kept at ")
        .skip(1)
        .filter_map(|line| line.get(..2))
        .collect();
    // a shorter one after those that don't fit still does
    assert_eq!(kept, ["01", "02", "03", "04", "05", "06", "07", "10"]);
    Ok(())
}

#[test]
fn an_export_s_tags_are_made_before_its_rules_which_name_them_by_number() -> Made<()> {
    let d = server("unit-docs-tags-first")?;
    let when = when()?;
    let c = when.call();
    let p = profile(&d, "Made Up")?;
    let data = json(
        r#"{"docTags":[{"name":"Listed","colour":3}],
            "docCatalog":[{"key":"made:1","tags":["entry only"],"ruled":{"tags":[["Rule only",1]]}}]}"#,
    )?;
    let Value::Object(data) = data else {
        return Err("an object".into());
    };
    let brought = Brought::check(&data, &["LISTED", "Rule only"])?;
    let counts = within(&d, |w| {
        let tags = tags_back(w, &c, p, &brought)?;
        // what the rules are loaded with; a tag only an entry names isn't there yet
        let of = ["listed", "rule ONLY", "entry only"].map(|name| tags.number(name));
        assert_eq!(of, [Some(1), Some(2), None]);
        let load = Load {
            d: &d,
            c: &c,
            p,
            rules: &HashMap::from([(1, 70)]),
            ids: &|_, _| None,
        };
        load_back(w, &load, &brought, tags)
    })?;
    assert_eq!(
        counts.get(..2),
        Some(&[("docCatalog", 1), ("docTags", 3)][..])
    );
    assert_eq!(
        state(&d, &c, p)?,
        r#"[[[1,"Listed",3],[2,"Rule only",0],[3,"entry only",0]],[["made:1",{"tags":[3],"ruled":{"tags":{"2":70}}}]],[]]"#
    );
    // an export of rules alone brings their tags too, and one of nothing makes none
    for (rules, n) in [(&["Another"][..], 4), (&[], 4)] {
        let brought = Brought::check(&Object::new(), rules)?;
        within(&d, |w| tags_back(w, &c, p, &brought).map(|_| ()))?;
        assert_eq!(read(&d, |r| Ok(doc_tags::of_profile(r, p)?.count()))?, n);
    }
    Ok(())
}

#[test]
fn old_marks_that_can_t_be_read_end_the_load_on_a_server() -> Made<()> {
    for edition in [Edition::Server, Edition::Phone] {
        let d = open(
            &format!("unit-docs-marks-unread-{edition:?}"),
            edition,
            false,
        )?;
        let when = when()?;
        let c = when.call();
        let p = profile(&d, "Made Up")?;
        write(&d, |w| {
            let set = rows_of::Set {
                key: "keyDocs",
                value: rows_of::Value::Sealed("{}"),
                changed: 1,
                changed_by: None,
            };
            rows_of::set_profile(w, p, &set)
        })?;
        let damage = store::raw::Change::Update {
            table: "settings".to_owned(),
            key: vec![("id".to_owned(), store::raw::Cell::Int(1))],
            cells: vec![(
                "sealed".to_owned(),
                store::raw::Cell::Text("enc:1:AAAA".to_owned()),
            )],
        };
        store::raw::change(d.store(), &[damage])?;
        let before = store::raw::read(d.store())?;
        let data = json(r#"{"docTags":[{"name":"Listed","colour":3}]}"#)?;
        let came = loaded(&d, &c, p, (&data, &[], &HashMap::new()));
        // a phone goes on with the rest, as one damaged value is never all of them there
        assert_eq!(came.is_ok(), edition == Edition::Phone);
        assert_eq!(
            store::raw::read(d.store())? == before,
            edition == Edition::Server
        );
    }
    Ok(())
}

#[test]
fn no_mark_is_moved_beside_a_record_that_can_t_be_read() -> Made<()> {
    for column in ["body", "detail"] {
        let d = server(&format!("unit-docs-mark-beside-{column}"))?;
        let when = when()?;
        let c = when.call();
        let p = profile(&d, "Made Up")?;
        letters(&d, p)?;
        let damage = store::raw::Change::Update {
            table: "events".to_owned(),
            key: vec![("id".to_owned(), store::raw::Cell::Int(1))],
            cells: vec![(
                column.to_owned(),
                store::raw::Cell::Text("enc:1:AAAA".to_owned()),
            )],
        };
        store::raw::change(d.store(), &[damage])?;
        let before = store::raw::read(d.store())?;
        let came = marked(&d, &c, p, r#"{"two":{"kind":"poa"}}"#);
        assert!(matches!(came, Err(ActionError::Unreadable)), "{column}");
        assert_eq!(store::raw::read(d.store())?, before);
    }
    Ok(())
}

// ------------------------------------------------------------ a key that moves

fn moves(pairs: &[(&str, &str)]) -> Vec<(String, String)> {
    let owned = |(a, b): &(&str, &str)| ((*a).to_owned(), (*b).to_owned());
    pairs.iter().map(owned).collect()
}

#[test]
fn a_key_that_moves_keeps_its_row() -> Made<()> {
    let d = server("unit-docs-moved")?;
    let when = when()?;
    let c = when.call();
    let p = profile(&d, "Made Up")?;
    let other = profile(&d, "Another")?;
    for p in [p, other] {
        entry(&d, &c, p, "old", r#"{"note":"Made up"}"#)?;
        linked(&d, &c, p, "old", &event_reference("seen"), "linked")?;
        linked(&d, &c, p, "else", &event_reference("old"), "unlinked")?;
        linked(&d, &c, p, "old", &event_reference("old"), "linked")?;
        linked(
            &d,
            &c,
            p,
            "else",
            &own_reference("bill", &Value::Int(Int::Small(1))),
            "linked",
        )?;
    }
    let theirs = state(&d, &c, other)?;
    let before = read(&d, |r| store::rows::people::profiles::records_rev(r, p))?;
    let to = moves(&[("old", "new"), ("same", "same"), ("", "x"), ("x", " ")]);
    let moved = within(&d, |w| move_keys(&d, w, &c, p, &to, None))?;
    assert_eq!(moved, 3);
    assert_eq!(
        state(&d, &c, p)?,
        r#"[[],[["new",{"note":"Made up"}]],[["new",{"type":"event","key":"seen"},"linked"],["else",{"type":"event","key":"new"},"unlinked"],["new",{"type":"event","key":"new"},"linked"],["else",{"type":"bill","id":1},"linked"]]]"#
    );
    assert_eq!(state(&d, &c, other)?, theirs);
    let after = read(&d, |r| store::rows::people::profiles::records_rev(r, p))?;
    assert_eq!(after, before.map(|rev| rev + 1));
    // nothing under it: nothing is changed
    assert_eq!(within(&d, |w| move_keys(&d, w, &c, p, &to, None))?, 0);
    assert_eq!(
        read(&d, |r| store::rows::people::profiles::records_rev(r, p))?,
        after
    );
    Ok(())
}

#[test]
fn what_is_under_the_new_key_already_wins() -> Made<()> {
    let d = server("unit-docs-moved-onto")?;
    let when = when()?;
    let c = when.call();
    let p = profile(&d, "Made Up")?;
    for key in ["old", "new"] {
        entry(&d, &c, p, key, &format!(r#"{{"note":"{key}"}}"#))?;
        linked(&d, &c, p, key, &event_reference("seen"), "linked")?;
        linked(&d, &c, p, "else", &event_reference(key), "linked")?;
    }
    let to = moves(&[("old", "new")]);
    assert_eq!(within(&d, |w| move_keys(&d, w, &c, p, &to, None))?, 0);
    assert_eq!(
        state(&d, &c, p)?,
        r#"[[],[["new",{"note":"new"}]],[["new",{"type":"event","key":"seen"},"linked"],["else",{"type":"event","key":"new"},"linked"]]]"#
    );
    Ok(())
}

#[test]
fn keys_that_follow_one_another_take_the_links_in_the_order_of_their_hashes() -> Made<()> {
    let d = server("unit-docs-moved-chain")?;
    let when = when()?;
    let c = when.call();
    let keys = keys(&d, &c);
    // of two keys of which the first becomes the second and that a third, whichever's link is met first
    for second_first in [true, false] {
        let p = profile(&d, "Made Up")?;
        let hash = |key: &str| links::event_hash(&keys, key);
        let found = (0..100).map(|n| (format!("old{n}"), format!("mid{n}")));
        let (old, mid) = found
            .into_iter()
            .find(|(old, mid)| (hash(mid) < hash(old)) == second_first)
            .ok_or("two keys")?;
        // put in the other way round
        let order = match second_first {
            true => [&old, &mid],
            false => [&mid, &old],
        };
        for key in order {
            linked(&d, &c, p, "doc", &event_reference(key), "linked")?;
        }
        let to = moves(&[(&old, &mid), (&mid, "new")]);
        within(&d, |w| move_keys(&d, w, &c, p, &to, None))?;
        let said = state(&d, &c, p)?;
        assert!(said.contains(r#""key":"new""#), "{said}");
        // met last, the first finds its place still taken, and goes
        assert_eq!(said.contains(&mid), second_first, "{said}");
    }
    Ok(())
}

#[test]
fn a_link_that_cant_be_read_stays_where_it_is() -> Made<()> {
    let d = server("unit-docs-moved-unread")?;
    let when = when()?;
    let c = when.call();
    let p = profile(&d, "Made Up")?;
    entry(&d, &c, p, "old", r#"{"note":"Made up"}"#)?;
    let id = linked(&d, &c, p, "old", &event_reference("seen"), "linked")?;
    let damage = store::raw::Change::Update {
        table: "doc_links".to_owned(),
        key: vec![("id".to_owned(), store::raw::Cell::Int(id))],
        cells: vec![(
            "body".to_owned(),
            store::raw::Cell::Text("enc:1:AAAA".to_owned()),
        )],
    };
    store::raw::change(d.store(), &[damage])?;
    let (to, stored) = (moves(&[("old", "new")]), || store::raw::read(d.store()));
    let before = stored()?;
    let whole = within(&d, |w| move_keys(&d, w, &c, p, &to, None));
    assert!(matches!(whole, Err(ActionError::Unreadable)));
    assert_eq!(stored()?, before);
    let mut left = Vec::new();
    let moved = within(&d, |w| move_keys(&d, w, &c, p, &to, Some(&mut left)))?;
    assert_eq!((moved, left), (1, vec![format!("document link {id}")]));
    let hash = keys(&d, &c).hash("old");
    let links = read(
        &d,
        |r| Ok(doc_links::get(r, p, id)?.map(|row| row.doc_hash)),
    )?;
    assert_eq!(links, Some(hash));
    Ok(())
}

// ------------------------------------------------------------ a record's documents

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

#[test]
fn a_removal_s_undo_names_at_most_500_documents_and_none_where_one_can_t_be_read() -> Made<()> {
    let d = server("unit-docs-501")?;
    let when = when()?;
    let c = when.call();
    let p = profile(&d, "Made Up")?;
    let named: Vec<(String, String)> = (0..501)
        .map(|n| (format!("made:{n}"), format!("d{n}")))
        .collect();
    let rows: Vec<_> = named
        .iter()
        .map(|(key, doc)| ("letter", key.as_str(), Some(doc.as_str())))
        .collect();
    records(&d, p, &rows)?;
    let bill = own_reference("bill", &Value::Int(Int::Small(4)));
    for (key, _) in &named {
        linked(&d, &c, p, key, &bill, "linked")?;
    }
    write(&d, |w| w.bump(p).map(|_| ()))?;
    let of = || within(&d, |w| links::documents_of(&d, w, &c, p, &bill));
    let docs = of()?;
    assert_eq!(docs.len(), 500);
    let damage = store::raw::Change::Update {
        table: "events".to_owned(),
        key: vec![("id".to_owned(), store::raw::Cell::Int(7))],
        cells: vec![(
            "body".to_owned(),
            store::raw::Cell::Text("enc:1:AAAA".to_owned()),
        )],
    };
    store::raw::change(d.store(), &[damage])?;
    let unread = |came: Result<(), ActionError>| matches!(came, Err(ActionError::Unreadable));
    assert!(unread(of().map(|_| ())));
    let again = within(&d, |w| {
        links::to_link_again(&d, w, &c, p, &docs).map(|_| ())
    });
    assert!(unread(again));
    assert!(unread(marked(&d, &c, p, r#"{"made:9":{"kind":"poa"}}"#)));
    Ok(())
}

#[test]
fn a_record_s_documents_go_with_it_and_come_back() -> Made<()> {
    let d = server("unit-docs-both-ways")?;
    let when = when()?;
    let c = when.call();
    let p = profile(&d, "Made Up")?;
    letters(&d, p)?;
    let bill = own_reference("bill", &Value::Int(Int::Small(4)));
    for doc in ["one", "two"] {
        linked(&d, &c, p, doc, &bill, "linked")?;
    }
    linked(&d, &c, p, "one", &event_reference("visit"), "linked")?;
    write(&d, |w| w.bump(p).map(|_| ()))?;

    // from the document to its records, and from the record to its documents
    let links = links::of(&d, &c, p, &DocId("d1".to_owned()))?;
    let links: Vec<String> = links
        .into_iter()
        .map(|mut link| {
            link.remove("h");
            compact(&Value::Object(link))
        })
        .collect();
    assert_eq!(
        links,
        [
            r#"{"type":"event","id":1,"from":"import"}"#,
            r#"{"type":"bill","id":4,"gone":true}"#,
            r#"{"type":"event","id":3}"#
        ]
    );
    let of = |reference: &Value| within(&d, |w| links::documents_of(&d, w, &c, p, reference));
    let named = |docs: Vec<DocId>| docs.into_iter().map(|doc| doc.0).collect::<Vec<_>>();
    assert_eq!(named(of(&bill)?), ["d1", "d2"]);
    assert_eq!(named(of(&event_reference("visit"))?), ["d1"]);
    assert_eq!(named(of(&event_reference("one"))?), ["d1"]);
    assert!(of(&event_reference("none"))?.is_empty());

    // the record goes, its links with it, and no other's
    let docs = of(&bill)?;
    let dropped = within(&d, |w| links::drop_links(&d, w, &c, p, None, Some(&bill)))?;
    assert_eq!(dropped, 2);
    assert!(of(&bill)?.is_empty());
    assert_eq!(named(of(&event_reference("visit"))?), ["d1"]);

    // it comes back by another number, with those of its documents that are still here
    let new = own_reference("bill", &Value::Int(Int::Small(5)));
    let mut sent = docs.clone();
    sent.extend([DocId("gone".to_owned()), DocId("d1".to_owned())]);
    let linked = within(&d, |w| {
        let again = links::to_link_again(&d, w, &c, p, &sent)?;
        links::link_again(&d, w, &c, p, &new, &again)
    })?;
    assert_eq!(linked, 2);
    assert_eq!(named(of(&new)?), ["d1", "d2"]);
    let line = lines(&d, Some(p))?;
    let line = line
        .first()
        .map(|line| compact(&Value::Object(line.detail.clone())));
    assert_eq!(line.as_deref(), Some(r#"{"change":"link","count":2}"#));
    // one that Sanguity makes, and one there already, are linked as they are
    let again = within(&d, |w| {
        let docs = links::to_link_again(&d, w, &c, p, &docs)?;
        let made = links::link_again(&d, w, &c, p, &event_reference("one"), &docs)?;
        Ok((made, links::link_again(&d, w, &c, p, &new, &docs)?))
    })?;
    assert_eq!(again, (1, 0));
    let logged = || Ok::<_, Box<dyn std::error::Error>>(lines(&d, Some(p))?.len());
    let before = logged()?;
    let none = within(&d, |w| links::link_again(&d, w, &c, p, &new, &[]))?;
    assert_eq!((none, logged()?), (0, before));
    // nor is a document linked whose records are all hidden
    within(&d, |w| {
        let event = imported(&d, w, p, 2)?.ok_or(ActionError::Unreadable)?;
        let hidden = Correction {
            event: &event,
            action: "hide",
            says: Vec::new(),
        };
        correct(&d, w, &c, p, hidden)
    })?;
    let other = own_reference("bill", &Value::Int(Int::Small(6)));
    let linked = within(&d, |w| {
        let again = links::to_link_again(&d, w, &c, p, &docs)?;
        links::link_again(&d, w, &c, p, &other, &again)
    })?;
    assert_eq!(linked, 1);

    // and a document that goes takes its own
    let dropped = within(&d, |w| links::drop_links(&d, w, &c, p, Some("two"), None))?;
    assert_eq!(dropped, 2);
    assert_eq!(named(of(&new)?), ["d1"]);
    assert_eq!(
        within(&d, |w| links::drop_links(&d, w, &c, p, None, None))?,
        0
    );
    Ok(())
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

#[test]
fn not_these_alone_leaves_a_document_in_the_inbox() -> Made<()> {
    let d = server("unit-docs-inbox")?;
    let when = when()?;
    let c = when.call();
    let p = profile(&d, "Made Up")?;
    letters(&d, p)?;
    entry(&d, &c, p, "one", r#"{"kind":"other","filed":false}"#)?;
    let Value::Object(sent) = json(r#"{"suggest":false}"#)? else {
        return Err("an object".into());
    };
    let doc = DocId("d1".to_owned());
    let undo = details(&d, &c, p, &doc, &sent, &Object::new())?.value;
    assert!(undo.is_none());
    assert_eq!(
        state(&d, &c, p)?,
        r#"[[],[["one",{"kind":"other","filed":false,"suggest":false}]],[]]"#
    );
    assert!(lines(&d, Some(p))?.is_empty());
    Ok(())
}

/// What each correction of the profile's says
fn says(d: &Desk, p: ProfileId) -> Made<Vec<String>> {
    read(d, |r| {
        let mut out = Vec::new();
        for row in edits::of_profile(r, p)? {
            let value = row?.value.as_ref().and_then(|value| r.open(value).ok());
            out.push(value.map_or_else(String::new, |Kept(value)| compact(&value)));
        }
        Ok(out)
    })
}

#[test]
fn a_correction_keeps_the_time_and_what_was_moved_of_the_one_before() -> Made<()> {
    let d = server("unit-docs-corrected-twice")?;
    let when = when()?;
    let c = when.call();
    let p = profile(&d, "Made Up")?;
    letters(&d, p)?;
    let made = |action: &'static str, says: Vec<(&'static str, Value)>| {
        within(&d, |w| {
            let event = imported(&d, w, p, 1)?.ok_or(ActionError::Unreadable)?;
            let event = &event;
            correct(
                &d,
                w,
                &c,
                p,
                Correction {
                    event,
                    action,
                    says,
                },
            )
        })
    };
    let words = |said: &str| Value::Str(said.to_owned());
    made("date", vec![("t", words("2026-10-02T17:45:00"))])?;
    let Value::Object(sent) = json(r#"{"date":"2026-10-03"}"#)? else {
        return Err("an object".into());
    };
    let doc = DocId("d1".to_owned());
    details(&d, &c, p, &doc, &sent, &Object::new())?;
    let was = r#""was":{"k":"letter","t":"2026-10-01","title":"one"}"#;
    let date = format!(r#"{{{was},"t":"2026-10-03T17:45:00"}}"#);
    assert_eq!(says(&d, p)?, [date.as_str()]);

    let moved = json(r#"{"journal":[[1,"one","two"]]}"#)?;
    made("rename", vec![("title", words("two")), ("moved", moved)])?;
    made("rename", vec![("title", words("four"))])?;
    let rename = format!(r#"{{{was},"title":"four","moved":{{"journal":[[1,"one","two"]]}}}}"#);
    assert_eq!(says(&d, p)?, [date, rename]);
    Ok(())
}

#[test]
fn a_time_in_another_script_s_digits_isn_t_taken() -> Made<()> {
    for (rest, time) in [
        ("T09:30:15Z", "T09:30:15"),
        ("T09:30+02:00", "T09:30"),
        ("T09:30:1", "T09:30"),
        ("T\u{669}9:30", "T\u{669}9:30"),
        ("T\u{b2}9:30", ""),
        ("T09", ""),
        (" 09:30", ""),
        ("", ""),
    ] {
        assert_eq!(clock(rest), time, "{rest}");
    }
    let d = server("unit-docs-digits")?;
    let when = when()?;
    let c = when.call();
    let p = profile(&d, "Made Up")?;
    let letter = r#"{"k":"letter","t":"2026-10-01T\u06609:30","title":"T1","key":"made:1"}"#;
    kept_as(&d, p, &[letter], Some("d1"))?;
    let Value::Object(sent) = json(r#"{"date":"2026-10-03"}"#)? else {
        return Err("an object".into());
    };
    let doc = DocId("d1".to_owned());
    let Err(ActionError::Said(said)) = details(&d, &c, p, &doc, &sent, &Object::new()) else {
        return Err("a time that isn't one".into());
    };
    assert!(said.words.starts_with("Give the date as YYYY-MM-DD"));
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
