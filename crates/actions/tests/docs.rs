//! The documents' catalogue, tags, links and saved views, on what 0.4.2 recorded, against what its `doccat.py` makes of
//! drawn entries, and beside it

mod common;

use std::collections::HashSet;
use std::fs;

use actions::docs::{DocId, catalogue};
use actions::{ActionError, By, Call, Desk, Kind};
use pycompat::date::DateTime;
use pycompat::json::{Object, Options, Style, Value};
use pycompat::zone::Zone;
use records::Edition;
use records::docs::change;
use records::snapshot::ctx::{Attached, FileRef};
use store::raw::{self};
use store::rows::install::settings as rows_of;
use store::rows::people::Role;
use store::rows::records::{documents, edits, events, imports};
use store::rows::{ProfileId, UserId};
use store::sealed::Kept;
use store::tx::Read;

use common::Made;

use common::desk::{open, scratch, server};

use common::rows::{lines, member, profile, read, user, write};

const CHANGES: &str = include_str!("data/documents_changes.tsv");

fn json(said: &str) -> Made<Value> {
    let options = Options {
        max_depth: 32,
        keep_decimals: false,
    };
    let read = pycompat::json::read(said, &options).map_err(|e| format!("{said}: {e:?}"))?;
    Ok(read.value)
}

fn written(value: &Value) -> String {
    let style = Style {
        ascii: true,
        sort_keys: false,
        compact: true,
    };
    pycompat::json::write(value, style)
}

fn object(said: &str) -> Made<Object> {
    match json(said)? {
        Value::Object(map) => Ok(map),
        _ => Err("an object".into()),
    }
}

fn open_session(_: &Read<'_>) -> Result<(), ActionError> {
    Ok(())
}

/// A profile with its people, and records that hold documents
struct Shelf {
    desk: Desk,
    zone: Zone,
    now: DateTime,
    p: ProfileId,
    editor: UserId,
    viewer: UserId,
    import: i64,
}

fn shelf(desk: Desk) -> Made<Shelf> {
    let owner = user(&desk, "robin", false)?;
    let editor = user(&desk, "sam", false)?;
    let viewer = user(&desk, "kim", false)?;
    let p = profile(&desk, "Made Up")?;
    for (who, role) in [
        (owner, Role::Owner),
        (editor, Role::Editor),
        (viewer, Role::Viewer),
    ] {
        member(&desk, p, who, role)?;
    }
    let import = import(&desk, p)?;
    Ok(Shelf {
        desk,
        zone: Zone::utc(),
        now: DateTime::parse("2026-11-15T12:00:00+00:00").ok_or("a time")?,
        p,
        editor,
        viewer,
        import,
    })
}

fn import(desk: &Desk, p: ProfileId) -> Made<i64> {
    write(desk, |w| {
        let new = imports::New {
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
        };
        imports::insert(w, p, &new)
    })
}

/// A record as it is put in
struct Record<'a> {
    kind: &'a str,
    title: &'a str,
    /// The document its details link to
    doc: Option<&'a str>,
}

impl Shelf {
    fn by(&self, user: UserId) -> Call<'_> {
        Call {
            by: By::Person {
                user,
                name: "robin",
                session: None,
                ip: Some("192.0.2.7"),
            },
            still: &open_session,
            now: self.now,
            zone: &self.zone,
        }
    }

    fn editor(&self) -> Call<'_> {
        self.by(self.editor)
    }

    /// Records put in, each keyed `made:<title>` and of one day
    fn records(&self, records: &[Record<'_>]) -> Made<Vec<i64>> {
        let mut made = Vec::new();
        for record in records {
            let body = object(&format!(
                r#"{{"k":"{}","t":"2026-10-01T09:00:00","title":"{t}","key":"made:{t}"}}"#,
                record.kind,
                t = record.title
            ))?;
            let detail = record.doc.map(|doc| {
                let url = format!("/api/profiles/{}/documents/{doc}", self.p.0);
                object(&format!(r#"{{"type":"file","url":"{url}","ext":"pdf"}}"#))
            });
            made.push((Kept(Value::Object(body)), detail.transpose()?));
        }
        let ids = write(&self.desk, |w| {
            let mut ids = Vec::new();
            for (body, detail) in made {
                let detail = detail.map(|detail| Kept(Value::Object(detail)));
                let new = events::New {
                    id: None,
                    import_id: self.import,
                    body: &body,
                    detail: detail.as_ref(),
                    cost: None,
                    cost_seq: None,
                    key_hash: None,
                };
                ids.push(events::insert(w, self.p, &new)?);
            }
            w.bump(self.p)?;
            Ok(ids)
        })?;
        Ok(ids)
    }

    /// The database as it is stored, all but the accounts' own
    fn stored(&self) -> Made<Vec<(String, Vec<raw::Cells>)>> {
        Ok(raw::read(self.desk.store())?)
    }

    fn details(&self, doc: &str, sent: &str, was: &str) -> Result<Option<String>, ActionError> {
        let of = |said: &str| object(said).unwrap_or_default();
        let (doc, call) = (DocId(doc.to_owned()), self.editor());
        catalogue::details(&self.desk, &call, self.p, &doc, &of(sent), &of(was))
            .map(|done| done.value)
    }
}

fn file<'g>(id: &'g str, path: &'g String, ext: &'g str, import: i64) -> documents::New<'g> {
    documents::New {
        id,
        path,
        ext,
        import_id: Some(import),
        sha: None,
        rules_run: 2,
    }
}

fn words<T: std::fmt::Debug>(done: Result<T, ActionError>) -> Made<(Kind, String)> {
    match done {
        Err(ActionError::Said(said)) => Ok((said.kind, said.words.into_owned())),
        other => Err(format!("{other:?}").into()),
    }
}

fn wrong(words: &str) -> (Kind, String) {
    (Kind::Wrong, words.to_owned())
}

// ------------------------------------------------------------ what 0.4.2 does

/// The table's lines of this name: what each was asked with, and what 0.4.2 said
fn table(name: &str) -> Made<Vec<(Vec<Value>, Value)>> {
    let lines = CHANGES.lines().map(|line| line.split('\t').collect());
    let lines = lines.filter(|line: &Vec<&str>| line.first() == Some(&name));
    let read = lines.map(|line| {
        let [_, asked, said] = line.as_slice() else {
            return Err("a line of three".into());
        };
        match json(asked)? {
            Value::Array(asked) => Ok((asked, json(said)?)),
            _ => Err("a list".into()),
        }
    });
    let read: Made<Vec<_>> = read.collect();
    read.and_then(|read| match read.len() {
        0..50 => Err(format!("{name}: {} lines", read.len()).into()),
        _ => Ok(read),
    })
}

fn map(value: Option<&Value>) -> Made<&Object> {
    match value {
        Some(Value::Object(map)) => Ok(map),
        _ => Err("an object".into()),
    }
}

fn ids(value: Option<&Value>) -> Made<Vec<i64>> {
    let Some(Value::Array(ids)) = value else {
        return Ok(Vec::new());
    };
    ids.iter().map(|id| Ok(written(id).parse()?)).collect()
}

#[test]
fn an_entry_is_changed_and_undone_as_0_4_2_does() -> Made<()> {
    for (asked, said) in table("change")? {
        let known: HashSet<i64> = ids(asked.get(2))?.into_iter().collect();
        let (was, sent) = (map(asked.first())?, map(asked.get(1))?);
        let ours = match change::changed(was, sent.clone(), &known) {
            Ok(body) => written(&Value::Object(body)),
            Err(records::LogicError::Refused(words)) => format!(r#"["no",{:?}]"#, words.0),
            Err(other) => return Err(other.into()),
        };
        assert_eq!(ours, written(&said), "{}", written(&Value::Array(asked)));
    }
    for (asked, said) in table("bulk")? {
        let known: HashSet<i64> = ids(asked.get(2))?.into_iter().collect();
        let (was, sent) = (map(asked.first())?, map(asked.get(1))?);
        let fields = sent
            .iter()
            .filter(|(key, _)| ["kind", "from"].contains(&key.as_str()));
        let many = change::Many {
            said: fields
                .map(|(k, v)| (k.as_str().to_owned(), v.clone()))
                .collect(),
            add: change::known_tags(sent.get("add_tags"), &known)?,
            drop: change::known_tags(sent.get("remove_tags"), &known)?,
        };
        let now = many.changed(was, &known)?;
        let undo = change::undo_of(1, was, &now).into_iter().collect();
        let ours = Value::Array(vec![Value::Object(now), Value::Array(undo)]);
        assert_eq!(
            written(&ours),
            written(&said),
            "{}",
            written(&Value::Array(asked))
        );
    }
    for (asked, said) in table("undone")? {
        let known: HashSet<i64> = ids(asked.get(2))?.into_iter().collect();
        let ours = change::undone(map(asked.first())?, map(asked.get(1))?, &known);
        let ours = ours.map_or(Value::Null, Value::Object);
        assert_eq!(
            written(&ours),
            written(&said),
            "{}",
            written(&Value::Array(asked))
        );
    }
    Ok(())
}

/// A document whose file is in the profile's own folder
fn stored(s: &Shelf, doc: &str, name: &str, ext: &str, bytes: &[u8]) -> Made<()> {
    let folder = s
        .desk
        .store()
        .folder()
        .profile(s.p.0)
        .join("records")
        .join(doc);
    let path = folder.join(name);
    store::files::make_folders(path.parent().ok_or("a folder")?)?;
    store::files::write_sealed(&path, s.desk.store().keys(), bytes)?;
    let path = path.to_str().ok_or("a path")?.to_owned();
    write(&s.desk, |w| {
        documents::insert(w, s.p, &file(doc, &path, ext, s.import)).map(|_| ())
    })
}

fn letter<'a>(title: &'a str, doc: &'a str) -> Record<'a> {
    Record {
        kind: "letter",
        title,
        doc: Some(doc),
    }
}

// ------------------------------------------------------------ one document's Details

/// The marks each record of the document is given
fn docs_shown(s: &Shelf) -> Made<Vec<String>> {
    let records = s.desk.records(&s.by(s.viewer), s.p)?.ok_or("records")?;
    let marks = records.records().events.iter();
    Ok(marks
        .filter_map(|event| event.rest.get("doc"))
        .map(written)
        .collect())
}

#[test]
fn a_note_added_to_an_entry_shows_on_every_record_that_holds_the_document() -> Made<()> {
    let s = shelf(server("docs-annotate")?)?;
    s.records(&[
        letter("Letter", "d1"),
        letter("Visit", "d1"),
        letter("Else", "d2"),
    ])?;
    s.details(
        "d1",
        r#"{"note":"  A made-up note  \nits second line\n\n"}"#,
        "{}",
    )?;
    let annotated =
        r#"{"note":"  A made-up note\nits second line","filed":true,"kind":"letter","tags":[]}"#;
    assert_eq!(
        docs_shown(&s)?,
        [annotated, annotated, r#"{"kind":"letter","tags":[]}"#]
    );
    // a page shows an entry of no Kind what its record suggests: to take another over that isn't an older page's
    s.details("d2", r#"{"kind":"report"}"#, r#"{"kind":"letter"}"#)?;
    s.details("d2", r#"{"kind":"other"}"#, r#"{"kind":"report"}"#)?;
    let older = s.details("d2", r#"{"kind":"letter"}"#, r#"{"kind":"report"}"#);
    assert_eq!(words(older)?.0, Kind::Stale);
    // it is the document's, whichever record it was read through, and the list has it
    write(&s.desk, |w| {
        documents::insert(w, s.p, &file("d1", &"/nowhere".to_owned(), "pdf", s.import)).map(|_| ())
    })?;
    let listed = catalogue::list(&s.desk, &s.by(s.viewer), s.p, true)?;
    let [doc] = listed.docs.as_slice() else {
        return Err("the one document with a row".into());
    };
    assert_eq!(doc.get("cat").map(written), Some(annotated.to_owned()));
    assert_eq!(
        doc.get("text").map(written),
        Some(r#""waiting""#.to_owned())
    );
    assert_eq!(doc.get("size"), Some(&Value::Null));
    // and the line says no more than that there was one
    let logged = lines(&s.desk, Some(s.p))?;
    let logged = logged
        .first()
        .map(|line| written(&Value::Object(line.detail.clone())));
    assert_eq!(logged.as_deref(), Some(r#"{"change":"details","count":1}"#));
    Ok(())
}

/// The corrections, each by what it does and says
fn corrections(s: &Shelf) -> Made<Vec<String>> {
    read(&s.desk, |r| {
        let mut out = Vec::new();
        for row in edits::of_profile(r, s.p)? {
            let row = row?;
            let value = row.value.as_ref().and_then(|value| r.open(value).ok());
            let value = value.map_or_else(String::new, |Kept(value)| written(&value));
            out.push(format!("{} {value}", row.action));
        }
        Ok(out)
    })
}

#[test]
fn a_title_and_a_date_are_corrections_of_the_first_record() -> Made<()> {
    let s = shelf(server("docs-title")?)?;
    s.records(&[letter("Letter", "d1"), letter("Visit", "d1")])?;
    s.details("d1", r#"{"title":" New ","date":"2026-09-30"}"#, "{}")?;
    s.details("d1", r#"{"title":"Newer"}"#, r#"{"title":"New"}"#)?;
    let was = r#""was":{"k":"letter","t":"2026-10-01T09:00:00","title":"Letter"}"#;
    assert_eq!(
        corrections(&s)?,
        [
            format!(r#"date {{{was},"t":"2026-09-30T09:00:00"}}"#),
            format!(r#"rename {{{was},"title":"Newer"}}"#),
        ]
    );
    let before = s.stored()?;
    let title = "Give a title of 1 to 300 characters.";
    let date = "Give the date as YYYY-MM-DD, with a time (THH:MM) if you know it.";
    for (sent, said) in [
        (r#"{"title":"  "}"#.to_owned(), title),
        (format!(r#"{{"title":"{}"}}"#, "x".repeat(301)), title),
        (r#"{"date":"2026-02-31"}"#.to_owned(), date),
        (r#"{"date":"2026-13-01"}"#.to_owned(), date),
        (r#"{"note":"Made up","date":"2026-02-31"}"#.to_owned(), date),
    ] {
        assert_eq!(words(s.details("d1", &sent, "{}"))?, wrong(said), "{sent}");
    }
    assert_eq!(s.stored()?, before);
    s.details("d1", &format!(r#"{{"title":"{}"}}"#, "x".repeat(300)), "{}")?;

    let phone = shelf(open("docs-title-phone", Edition::Phone, false)?)?;
    phone.records(&[letter("Letter", "d1")])?;
    for (sent, said) in [
        (" ".to_owned(), "Type a title."),
        (
            "x".repeat(301),
            "That title is too long. 300 characters at most.",
        ),
    ] {
        let sent = format!(r#"{{"title":"{sent}"}}"#);
        assert_eq!(words(phone.details("d1", &sent, "{}"))?, wrong(said));
    }
    Ok(())
}

#[test]
fn a_lab_event_s_correction_keeps_what_it_held() -> Made<()> {
    let s = shelf(server("docs-lab")?)?;
    // three imports' lab events of one key, each with a file and rows of its own; the last has none of the others'
    for (doc, test, also) in [
        ("d1", "ALT", r#",["  Made  TEST ","2"]"#),
        ("d2", "AST", r#",["Made test","2"]"#),
        ("d3", "GGT", ""),
    ] {
        let body = r#"{"k":"labitem","t":"2026-10-01T09:00:00","title":"Panel","key":"made:lab"}"#;
        let detail = format!(
            r#"{{"type":"file","url":"/documents/{doc}","rows":[["{test}","1"]{also}],"keys":["made:{test}"]}}"#
        );
        let (body, detail) = (Kept(json(body)?), Kept(json(&detail)?));
        write(&s.desk, |w| {
            let new = events::New {
                id: None,
                import_id: s.import,
                body: &body,
                detail: Some(&detail),
                cost: None,
                cost_seq: None,
                key_hash: None,
            };
            events::insert(w, s.p, &new)?;
            w.bump(s.p)?;
            Ok(())
        })?;
    }
    write(&s.desk, |w| {
        let set = rows_of::Set {
            key: "dates.timeZone",
            value: rows_of::Value::Plain(r#""America/New_York""#),
            changed: 0,
            changed_by: None,
        };
        rows_of::set_user(w, s.editor, &set)
    })?;
    s.details("d1", r#"{"date":"2026-09-30"}"#, "{}")?;
    let dated = |held: &str, day: &str| {
        let was = r#""was":{"k":"labitem","t":"2026-10-01T09:00:00","title":"Panel"}"#;
        format!(r#"date {{{was},"holds":[{held}],"t":"{day}T09:00:00","tz":"America/New_York"}}"#)
    };
    let first = dated(r#""made:ALT","test:made test""#, "2026-09-30");
    assert_eq!(corrections(&s)?, [first.as_str()]);
    // another that holds none of the same keeps a correction of its own, and one that does takes its place
    s.details("d3", r#"{"date":"2026-09-29"}"#, "{}")?;
    let other = dated(r#""made:GGT""#, "2026-09-29");
    assert_eq!(corrections(&s)?, [first.as_str(), other.as_str()]);
    s.details("d2", r#"{"date":"2026-09-28"}"#, "{}")?;
    let second = dated(r#""made:AST","test:made test""#, "2026-09-28");
    assert_eq!(corrections(&s)?, [other, second]);
    // a day of anything else is on nobody's clock
    s.records(&[letter("Letter", "d4")])?;
    s.details("d4", r#"{"date":"2026-09-30"}"#, "{}")?;
    assert!(
        corrections(&s)?
            .last()
            .is_some_and(|last| last.ends_with(r#""t":"2026-09-30T09:00:00"}"#))
    );
    Ok(())
}

// ------------------------------------------------------------ the folders of a list

#[cfg(unix)]
#[test]
fn a_folder_s_real_path_is_worked_out_once_a_list() -> Made<()> {
    let outside = scratch("docs-folders-outside")?;
    for (folder, size) in [("one", 3), ("two", 5)] {
        fs::create_dir_all(outside.join(folder))?;
        for name in ["a.pdf", "b.pdf"] {
            fs::write(outside.join(folder).join(name), vec![b'x'; size])?;
        }
    }
    let records = outside.join("records");
    let lead = |to: &str| -> Made<()> {
        if records.is_symlink() {
            fs::remove_file(&records)?;
        }
        Ok(std::os::unix::fs::symlink(outside.join(to), &records)?)
    };
    lead("one")?;
    let mut parts = common::desk::parts("docs-folders", Edition::Server)?;
    parts.outside = vec![records.clone()];
    let s = shelf(Desk::new(parts))?;
    let of = |name: &str| FileRef::Document {
        path: records.join(name).to_str().unwrap_or_default().into(),
        part: None,
    };
    s.desk.see(&s.editor(), s.p, Role::Viewer, |r| {
        let files = s.desk.files(r, s.p)?;
        assert_eq!(files.size(&of("a.pdf")), Some(3));
        // what the folder leads to now is the next list's to see
        assert!(lead("two").is_ok());
        assert_eq!(files.size(&of("b.pdf")), Some(3));
        assert_eq!(s.desk.files(r, s.p)?.size(&of("b.pdf")), Some(5));
        // a file that is a link is followed each time, and only where it may be read
        assert!(std::os::unix::fs::symlink("/etc/hostname", outside.join("two/c.pdf")).is_ok());
        assert_eq!(s.desk.files(r, s.p)?.size(&of("c.pdf")), None);
        assert_eq!(files.size(&of("gone.pdf")), None);
        Ok(())
    })?;
    Ok(())
}

#[test]
fn a_sealed_document_s_size_is_told_without_opening_it() -> Made<()> {
    let s = shelf(server("docs-size")?)?;
    s.records(&[letter("Small", "a"), letter("None", "b")])?;
    stored(&s, "a", "a.pdf", "pdf", &[b'x'; 1234])?;
    stored(&s, "b", "b.pdf", "pdf", b"")?;
    let listed = catalogue::list(&s.desk, &s.by(s.viewer), s.p, false)?;
    let sizes: Vec<String> = listed
        .docs
        .iter()
        .map(|doc| {
            format!(
                "{:?} {:?}",
                doc.get("doc").map(written),
                doc.get("size").map(written)
            )
        })
        .collect();
    assert_eq!(
        sizes,
        [
            r#"Some("\"a\"") Some("1234")"#,
            r#"Some("\"b\"") Some("0")"#
        ]
    );
    Ok(())
}
