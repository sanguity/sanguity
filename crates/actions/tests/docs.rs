//! The documents' catalogue, tags, links and saved views, on what 0.4.2 recorded, against what its `doccat.py` makes of
//! drawn entries, and beside it

mod common;

use std::collections::HashSet;
use std::fs;
use std::path::Path;

use actions::docs::{DocId, catalogue, links, tags, views};
use actions::{ActionError, By, Call, Denied, Desk, Kind};
use pycompat::date::DateTime;
use pycompat::json::{Object, Options, Style, Value};
use pycompat::zone::Zone;
use records::Edition;
use records::docs::change;
use records::docs::list::Doc;
use records::snapshot::ctx::{Attached, FileRef};
use store::raw::{self, Cell, Change};
use store::rows::entries::{doc_catalog, doc_tags, followups};
use store::rows::install::settings as rows_of;
use store::rows::people::{Role, memberships};
use store::rows::records::{documents, edits, events, imports};
use store::rows::{ProfileId, UserId};
use store::sealed::Kept;
use store::tx::Read;

use common::Made;
use common::acts::docs::area;
use common::desk::{open, scratch, server};
use common::replay::replay;
use common::rows::{lines, member, profile, read, session, user, write};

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
    owner: UserId,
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
        owner,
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

    /// Documents `d1` to `d<n>`, each a letter's own
    fn letters(&self, n: usize) -> Made<Vec<DocId>> {
        let named: Vec<(String, String)> = (1..=n)
            .map(|n| (format!("d{n}"), format!("Letter {n}")))
            .collect();
        let records: Vec<Record<'_>> = named
            .iter()
            .map(|(doc, title)| Record {
                kind: "letter",
                title,
                doc: Some(doc),
            })
            .collect();
        self.records(&records)?;
        write(&self.desk, |w| {
            for (doc, _) in &named {
                let path = format!("/nowhere/{doc}.pdf");
                documents::insert(w, self.p, &file(doc, &path, "pdf", self.import))?;
            }
            Ok(())
        })?;
        Ok(named.into_iter().map(|(doc, _)| DocId(doc)).collect())
    }

    /// The catalogue's bodies, in the order they were made
    fn bodies(&self) -> Made<Vec<String>> {
        read(&self.desk, |r| {
            let mut out = Vec::new();
            for row in doc_catalog::of_profile(r, self.p)? {
                out.push(match r.open(&row?.body) {
                    Ok(Kept(body)) => written(&body),
                    Err(_) => "unread".to_owned(),
                });
            }
            Ok(out)
        })
    }

    /// The database as it is stored, all but the accounts' own
    fn stored(&self) -> Made<Vec<(String, Vec<raw::Cells>)>> {
        Ok(raw::read(self.desk.store())?)
    }

    fn details(
        &self,
        doc: &str,
        sent: &str,
        was: &str,
    ) -> Result<Option<catalogue::Undo>, ActionError> {
        let of = |said: &str| object(said).unwrap_or_default();
        let (doc, call) = (DocId(doc.to_owned()), self.editor());
        catalogue::details(&self.desk, &call, self.p, &doc, &of(sent), &of(was))
            .map(|done| done.value)
    }

    fn bulk(&self, docs: &[DocId], sent: &str) -> Result<catalogue::Bulk, ActionError> {
        let sent = object(sent).unwrap_or_default();
        catalogue::bulk(&self.desk, &self.editor(), self.p, docs, &sent).map(|done| done.value)
    }

    fn tag(&self, name: &str) -> Made<i64> {
        Ok(tags::make(&self.desk, &self.editor(), self.p, name, 1)?
            .value
            .id)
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

#[test]
fn documents_as_recorded() -> Made<()> {
    let folder =
        Path::new(env!("CARGO_MANIFEST_DIR")).join("../../tests/fixtures/recorded/acts/docs");
    let ran = replay(&area(), &folder, Edition::Server, "docs-recorded")?;
    assert!(ran.asked > 200, "{ran:?}");
    Ok(())
}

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

#[test]
fn files_in_a_zip_are_named_as_0_4_2_names_them() -> Made<()> {
    let word = |value: Option<&Value>| match value {
        Some(Value::Str(said)) => Some(Box::from(said.as_str())),
        _ => None,
    };
    for (asked, said) in table("names")? {
        let mut docs = Vec::new();
        for one in &asked {
            let Value::Array(one) = one else {
                return Err("a document".into());
            };
            let doc = Doc {
                events: Vec::new(),
                title: word(one.first()),
                t: word(one.get(1)),
                kind: "other",
            };
            docs.push((doc, word(one.get(2)).unwrap_or_default()));
        }
        let names = catalogue::zip_names(docs.iter().map(|(doc, ext)| (Some(doc), &**ext)));
        let ours = Value::Array(names.into_iter().map(Value::Str).collect());
        assert_eq!(
            written(&ours),
            written(&said),
            "{}",
            written(&Value::Array(asked))
        );
    }
    Ok(())
}

// ------------------------------------------------------------ a download of several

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

fn beside(s: &Shelf, doc: &str, name: &str) -> Made<()> {
    let folder = s
        .desk
        .store()
        .folder()
        .profile(s.p.0)
        .join("records")
        .join(doc);
    let path = folder.join(name);
    store::files::make_folders(path.parent().ok_or("a folder")?)?;
    Ok(store::files::write_sealed(
        &path,
        s.desk.store().keys(),
        b"made up",
    )?)
}

fn letter<'a>(title: &'a str, doc: &'a str) -> Record<'a> {
    Record {
        kind: "letter",
        title,
        doc: Some(doc),
    }
}

#[test]
fn an_html_record_s_pictures_and_styles_are_those_0_4_2_takes() -> Made<()> {
    let s = shelf(server("docs-parts")?)?;
    let asked = table("parts")?;
    let pages: Vec<String> = (0..asked.len()).map(|n| format!("page{n}")).collect();
    let records: Vec<Record<'_>> = pages.iter().map(|page| letter("Page", page)).collect();
    s.records(&records)?;
    for ((asked, _), page) in asked.iter().zip(&pages) {
        let (Some(Value::Str(html)), Some(Value::Array(here))) = (asked.first(), asked.get(1))
        else {
            return Err("a page and its files".into());
        };
        // the folder has the name 0.4.2 was asked with: a link may lead out of it and back
        stored(&s, page, "records/page.html", "html", html.as_bytes())?;
        for name in here {
            beside(
                &s,
                page,
                &format!("records/{}", pycompat::json::py_str(name)),
            )?;
        }
    }
    for ((asked, said), page) in asked.iter().zip(&pages) {
        let docs = [DocId(page.clone())];
        let zip = catalogue::zip(&s.desk, &s.editor(), s.p, &docs)?.value;
        let Value::Array(parts) = said else {
            return Err("a list".into());
        };
        let mut expected: Vec<String> = parts
            .iter()
            .map(|part| format!("2026-10-01 Page/{}", pycompat::json::py_str(part)))
            .collect();
        expected.insert(
            0,
            match parts.is_empty() {
                true => "2026-10-01 Page.html".to_owned(),
                false => "2026-10-01 Page/2026-10-01 Page.html".to_owned(),
            },
        );
        let ours: Vec<&String> = zip.files.iter().map(|file| &file.name).collect();
        assert_eq!(
            ours,
            expected.iter().collect::<Vec<_>>(),
            "{}",
            written(&Value::Array(asked.clone()))
        );
    }
    Ok(())
}

#[test]
fn a_zip_s_files_are_named_checked_and_logged_once_a_session() -> Made<()> {
    let s = shelf(server("docs-zip")?)?;
    s.records(&[
        letter("Same", "a"),
        letter("same", "b"),
        letter("Page", "c"),
        letter("Gone", "d"),
    ])?;
    stored(&s, "a", "a.pdf", "pdf", b"made up")?;
    stored(&s, "b", "b.pdf", "pdf", b"made up")?;
    stored(
        &s,
        "c",
        "c.html",
        "html",
        b"<img src='a.png'><link href=\"s.css\">",
    )?;
    beside(&s, "c", "a.png")?;
    beside(&s, "c", "s.css")?;
    let sid = session(&s.desk, s.viewer)?;
    let mut call = s.by(s.viewer);
    call.by = By::Person {
        user: s.viewer,
        name: "kim",
        session: Some(sid),
        ip: None,
    };
    let docs = ["a", "b", "a", "c"].map(|doc| DocId(doc.to_owned()));
    let zip = catalogue::zip(&s.desk, &call, s.p, &docs)?.value;
    assert_eq!(zip.name, "Documents 2026-11-15.zip");
    let files: Vec<(&str, bool)> = zip
        .files
        .iter()
        .map(|file| (file.name.as_str(), file.deflate))
        .collect();
    assert_eq!(
        files,
        [
            ("2026-10-01 Same.pdf", false),
            ("2026-10-01 same (2).pdf", false),
            ("2026-10-01 Page/2026-10-01 Page.html", true),
            ("2026-10-01 Page/a.png", false),
            ("2026-10-01 Page/s.css", true),
        ]
    );
    catalogue::zip(&s.desk, &call, s.p, &docs)?;
    let logged = lines(&s.desk, Some(s.p))?;
    let logged: Vec<String> = logged
        .iter()
        .map(|line| {
            format!(
                "{} {}",
                line.action.as_str(),
                written(&Value::Object(line.detail.clone()))
            )
        })
        .collect();
    assert_eq!(
        logged,
        [
            r#"document {"title":"Page"}"#,
            r#"document {"title":"same"}"#,
            r#"document {"title":"Same"}"#
        ]
    );
    // one that can't be had names nothing, and nothing is logged
    let before = s.stored()?;
    let asked = |docs: &[&str]| {
        let docs: Vec<DocId> = docs.iter().map(|doc| DocId((*doc).to_owned())).collect();
        catalogue::zip(&s.desk, &call, s.p, &docs).map(|_| ())
    };
    let none = "There's no such document in this profile's records.";
    assert_eq!(words(asked(&["a", "x"]))?, (Kind::Gone, none.to_owned()));
    assert_eq!(words(asked(&[]))?, (Kind::Gone, none.to_owned()));
    assert_eq!(
        words(asked(&["a", "d"]))?,
        (Kind::Gone, "Document not found.".to_owned())
    );
    let many: Vec<String> = (0..201).map(|n| format!("x{n}")).collect();
    let many: Vec<&str> = many.iter().map(String::as_str).collect();
    let most = "Choose at most 200 documents to download at once.";
    assert_eq!(words(asked(&many))?, wrong(most));
    assert_eq!(words(asked(many.get(..200).ok_or("200")?))?.0, Kind::Gone);
    assert_eq!(s.stored()?, before);
    Ok(())
}

#[test]
fn a_zip_s_folders_have_names_of_their_own_and_a_record_may_have_no_title() -> Made<()> {
    let s = shelf(server("docs-zip-folders")?)?;
    s.records(&[letter("Page", "a"), letter("PAGE", "b")])?;
    for (doc, name, ext) in [("a", "a.html", "html"), ("b", "b.htm", "htm")] {
        stored(&s, doc, name, ext, b"<img src='a.png'>")?;
        beside(&s, doc, "a.png")?;
    }
    let untitled = Kept(json(
        r#"{"k":"letter","t":"2026-10-01","key":"made:none"}"#,
    )?);
    let detail = Kept(json(r#"{"type":"file","url":"/documents/c"}"#)?);
    write(&s.desk, |w| {
        let new = events::New {
            id: None,
            import_id: s.import,
            body: &untitled,
            detail: Some(&detail),
            cost: None,
            cost_seq: None,
            key_hash: None,
        };
        events::insert(w, s.p, &new)?;
        w.bump(s.p).map(|_| ())
    })?;
    stored(&s, "c", "scan.pdf", "pdf", b"made up")?;
    let docs = ["a", "b", "c"].map(|doc| DocId(doc.to_owned()));
    let zip = catalogue::zip(&s.desk, &s.editor(), s.p, &docs)?.value;
    let files: Vec<&str> = zip.files.iter().map(|file| file.name.as_str()).collect();
    assert_eq!(
        files,
        [
            "2026-10-01 Page/2026-10-01 Page.html",
            "2026-10-01 Page/a.png",
            "2026-10-01 PAGE (2)/2026-10-01 PAGE.htm",
            "2026-10-01 PAGE (2)/a.png",
            "2026-10-01 Document.pdf",
        ]
    );
    let logged = lines(&s.desk, Some(s.p))?;
    let last = logged.first().map(|line| line.detail.clone());
    assert_eq!(
        last.map(|last| written(&Value::Object(last))).as_deref(),
        Some(r#"{"name":"scan.pdf"}"#)
    );
    Ok(())
}

#[test]
fn an_html_record_that_can_t_be_read_is_as_one_that_is_gone() -> Made<()> {
    let s = shelf(server("docs-zip-unread")?)?;
    s.records(&[letter("Page", "a"), letter("Else", "b")])?;
    stored(&s, "a", "a.html", "html", b"<img src='a.png'>")?;
    stored(&s, "b", "b.pdf", "pdf", b"made up")?;
    let path = s.desk.store().folder().profile(s.p.0);
    let path = path.join("records/a/a.html");
    let mut bytes = fs::read(&path)?;
    if let Some(last) = bytes.last_mut() {
        *last ^= 1;
    }
    fs::write(&path, bytes)?;
    let before = s.stored()?;
    let docs = ["b", "a"].map(|doc| DocId(doc.to_owned()));
    let came = catalogue::zip(&s.desk, &s.editor(), s.p, &docs).map(|_| ());
    assert_eq!(words(came)?, (Kind::Gone, "Document not found.".to_owned()));
    assert_eq!(s.stored()?, before);
    Ok(())
}

/// What the zip of one HTML record holds beside it
fn parts(s: &Shelf, doc: &str) -> Made<Vec<String>> {
    let zip = catalogue::zip(&s.desk, &s.editor(), s.p, &[DocId(doc.to_owned())])?.value;
    let names = zip.files.iter().skip(1);
    let names = names.map(|file| file.name.split_once('/').map_or("", |(_, name)| name));
    Ok(names.map(str::to_owned).collect())
}

#[test]
fn the_first_5_megabytes_of_an_html_record_are_read_for_what_it_links() -> Made<()> {
    let s = shelf(server("docs-zip-long")?)?;
    s.records(&[letter("Page", "a"), letter("Past", "b")])?;
    let link = "<img src='a.png'>";
    for (doc, start) in [("a", 5_000_000 - link.len()), ("b", 5_000_000)] {
        let html = format!("{}{link}", " ".repeat(start));
        stored(&s, doc, "page.html", "html", html.as_bytes())?;
        beside(&s, doc, "a.png")?;
    }
    assert_eq!(parts(&s, "a")?, ["a.png"]);
    assert!(parts(&s, "b")?.is_empty());
    Ok(())
}

#[cfg(unix)]
#[test]
fn a_link_is_followed_by_its_words_and_a_part_s_name_is_fit_for_any_system() -> Made<()> {
    let s = shelf(server("docs-zip-words")?)?;
    s.records(&[letter("Page", "a"), letter("Words", "b")])?;
    let html = b"<img src='dot./a.png'><img src='space /a.png'><img src='fine/a.png'>";
    stored(&s, "a", "page.html", "html", html)?;
    for folder in ["dot.", "space ", "fine"] {
        beside(&s, "a", &format!("{folder}/a.png"))?;
    }
    assert_eq!(parts(&s, "a")?, ["fine/a.png"]);
    // 0.4.2 asks the system, which finds nothing through a folder that isn't there, and names a file by where a
    // symbolic link leads: none of the first, real/b.png for the second and real/deep/c.png for the third
    let html = b"<img src='none/../a.png'><img src='way/../b.png'><img src='way/c.png'>";
    stored(&s, "b", "page.html", "html", html)?;
    for name in ["a.png", "b.png", "real/b.png", "real/deep/c.png"] {
        beside(&s, "b", name)?;
    }
    let folder = s.desk.store().folder().profile(s.p.0).join("records/b");
    std::os::unix::fs::symlink(folder.join("real/deep"), folder.join("way"))?;
    assert_eq!(parts(&s, "b")?, ["a.png", "b.png", "way/c.png"]);
    Ok(())
}

#[test]
fn a_zip_holds_at_most_2000_files() -> Made<()> {
    let s = shelf(server("docs-zip-most")?)?;
    s.records(&[letter("Page", "a"), letter("More", "b")])?;
    let html = |n: usize| {
        (0..n)
            .map(|n| format!("<img src='{n}.png'>"))
            .collect::<String>()
    };
    stored(&s, "a", "a.html", "html", html(1999).as_bytes())?;
    stored(&s, "b", "b.pdf", "pdf", b"made up")?;
    for n in 0..1999 {
        let folder = s.desk.store().folder().profile(s.p.0).join("records/a");
        fs::write(folder.join(format!("{n}.png")), b"")?;
    }
    let (a, b) = (DocId("a".to_owned()), DocId("b".to_owned()));
    let all = catalogue::zip(&s.desk, &s.editor(), s.p, std::slice::from_ref(&a))?;
    assert_eq!(all.value.files.len(), 2000);
    let past = catalogue::zip(&s.desk, &s.editor(), s.p, &[a, b]).map(|_| ());
    assert_eq!(
        words(past)?,
        wrong(
            "These documents hold more than 2000 files with their pictures and styles. Choose fewer to download at once."
        )
    );
    Ok(())
}

// ------------------------------------------------------------ many at once, and undone

#[test]
fn bulk_500_and_501() -> Made<()> {
    let s = shelf(server("docs-500")?)?;
    let docs = s.letters(501)?;
    let before = s.stored()?;
    let past = s.bulk(&docs, r#"{"kind":"report"}"#);
    assert_eq!(words(past)?, wrong("Choose at most 500 documents."));
    let one = docs.get(..1).ok_or("one")?;
    let key = "Key document is set one document at a time, with its legal kind.";
    for (docs, sent, said) in [
        (one, r#"{"filed":"yes"}"#, "Filed is yes or no."),
        (
            one,
            r#"{"filed":null,"kind":"report"}"#,
            "Filed is yes or no.",
        ),
        (one, r#"{"kind":"key"}"#, key),
        (one, r#"{"add_tags":[]}"#, "There's nothing to change."),
        (&[], r#"{"filed":true}"#, "There's nothing to change."),
    ] {
        assert_eq!(words(s.bulk(docs, sent))?, wrong(said), "{sent}");
    }
    assert_eq!(s.stored()?, before);
    // one named twice is one
    let mut most = docs.get(..500).ok_or("500")?.to_vec();
    most.push(DocId("d1".to_owned()));
    let done = s.bulk(&most, r#"{"kind":"report"}"#)?;
    assert_eq!((done.changed, done.missing.len()), (500, 0));
    assert_eq!(s.bodies()?, vec![r#"{"kind":"report","filed":true}"#; 500]);
    let undo = done.undo.ok_or("an undo")?;
    let undone = catalogue::undo(&s.desk, &s.editor(), s.p, &undo)?.value;
    assert_eq!((undone.restored, undone.kept), (500, 0));
    assert!(s.bodies()?.is_empty());
    Ok(())
}

#[test]
fn two_documents_of_one_key_share_its_row() -> Made<()> {
    let s = shelf(server("docs-one-key")?)?;
    s.records(&[letter("Same", "a"), letter("Same", "b")])?;
    let docs = ["a", "b"].map(|doc| DocId(doc.to_owned()));
    let done = s.bulk(&docs, r#"{"from":"Made Lab"}"#)?;
    assert_eq!((done.changed, done.missing.len()), (2, 0));
    assert_eq!(s.bodies()?, [r#"{"from":"Made Lab","filed":true}"#]);
    // undone, it is one row that goes back
    let undo = done.undo.ok_or("an undo")?;
    let undone = catalogue::undo(&s.desk, &s.editor(), s.p, &undo)?.value;
    assert_eq!((undone.restored, undone.kept), (1, 0));
    Ok(())
}

#[test]
fn undo_of_a_change_past_48000_characters_isn_t_offered() -> Made<()> {
    let s = shelf(server("docs-long-undo")?)?;
    let docs = s.letters(300)?;
    // what each held can't be packed much smaller
    let mut state = 7_u64;
    for (n, doc) in docs.iter().enumerate() {
        let from: String = (0..190)
            .map(|_| {
                state = state
                    .wrapping_mul(6_364_136_223_846_793_005)
                    .wrapping_add(1_442_695_040_888_963_407);
                let of = b"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789";
                let at = usize::try_from(state >> 40).unwrap_or(0) % of.len();
                of.get(at).copied().map_or('x', char::from)
            })
            .collect();
        s.details(&doc.0, &format!(r#"{{"from":"{from}{n}"}}"#), "{}")?;
    }
    let some = s.bulk(docs.get(..100).ok_or("100")?, r#"{"from":"Made Lab"}"#)?;
    let undo = some.undo.ok_or("an undo")?;
    assert!(undo.len() <= catalogue::UNDO_MOST);
    catalogue::undo(&s.desk, &s.editor(), s.p, &undo)?;
    // the change is made all the same
    let all = s.bulk(&docs, r#"{"from":"Made Lab"}"#)?;
    assert_eq!((all.changed, all.undo), (300, None));
    assert_eq!(
        s.bodies()?,
        vec![r#"{"from":"Made Lab","filed":true}"#; 300]
    );
    Ok(())
}

#[test]
fn an_undo_token_of_another_profile_is_refused() -> Made<()> {
    let s = shelf(server("docs-others-undo")?)?;
    let docs = s.letters(1)?;
    let other = profile(&s.desk, "Another")?;
    member(&s.desk, other, s.editor, Role::Editor)?;
    let tag = s.tag("Made tag")?;
    let sent = object(&format!(r#"{{"add_tags":[{tag}]}}"#))?;
    let done = catalogue::bulk(&s.desk, &s.editor(), s.p, &docs, &sent)?;
    let undo = done.value.undo.ok_or("an undo")?;
    let forged = "That Undo isn't the one this change gave, so nothing was changed.";
    let before = s.stored()?;
    let tried = |p, token: &str| catalogue::undo(&s.desk, &s.editor(), p, token);
    assert_eq!(words(tried(other, &undo))?, wrong(forged));
    let (rows, sign) = undo.split_once('.').ok_or("two parts")?;
    for altered in [
        String::new(),
        rows.to_owned(),
        format!("{rows}."),
        format!(".{sign}"),
        format!("A{rows}.{sign}"),
        format!("{rows}.{}", sign.to_ascii_uppercase()),
        format!("{rows}.{sign}0"),
        format!("{rows}.{sign}.{sign}"),
        format!("é.{sign}"),
    ] {
        assert_eq!(words(tried(s.p, &altered))?, wrong(forged), "{altered}");
    }
    assert_eq!(s.stored()?, before);

    // a deleted tag's: the other profile is told of no tag at all, whoever's it was
    let undo = tags::delete(&s.desk, &s.editor(), s.p, tag)?.value;
    let before = s.stored()?;
    let not_theirs = tags::restore(&s.desk, &s.editor(), other, tag, &undo);
    let forged = "That Undo isn't the one this tag's deletion gave, so nothing was changed.";
    assert_eq!(words(not_theirs.map(|_| ()))?, wrong(forged));
    assert_eq!(s.stored()?, before);
    let back = tags::restore(&s.desk, &s.editor(), s.p, tag, &undo)?.value;
    assert_eq!((back.id, &*back.name), (tag, "Made tag"));
    // once it is there again, another profile has none of that number
    let taken = tags::restore(&s.desk, &s.editor(), other, tag, &undo);
    let none = "That tag isn't one of this profile's.";
    assert_eq!(words(taken.map(|_| ()))?, (Kind::Gone, none.to_owned()));
    Ok(())
}

#[test]
fn tags_are_sorted_with_capitals_ignored_and_a_number_in_use_isn_t_restored() -> Made<()> {
    let s = shelf(server("docs-tags-sorted")?)?;
    for name in ["beta", "Gamma", "alpha"] {
        s.tag(name)?;
    }
    let names = || -> Made<Vec<String>> {
        let listed = tags::list(&s.desk, &s.editor(), s.p)?;
        let name = |tag: &Object| tag.get("name").map(pycompat::json::py_str);
        Ok(listed.iter().filter_map(name).collect())
    };
    assert_eq!(names()?, ["alpha", "beta", "Gamma"]);
    let id = s.tag("Gone")?;
    let undo = tags::delete(&s.desk, &s.editor(), s.p, id)?.value;
    write(&s.desk, |w| {
        let new = doc_tags::New {
            id: Some(id),
            name: &"Other".to_owned(),
            colour: 1,
            created: 1,
        };
        doc_tags::insert(w, s.p, &new)
    })?;
    let before = s.stored()?;
    let back = tags::restore(&s.desk, &s.editor(), s.p, id, &undo).map(|_| ());
    let since = "A tag named Gone was made since, so this one can't come back.";
    assert_eq!(words(back)?, (Kind::Conflict, since.to_owned()));
    assert_eq!(s.stored()?, before);
    Ok(())
}

#[test]
fn tags_are_listed_by_name_each_with_its_documents() -> Made<()> {
    let s = shelf(server("docs-tags")?)?;
    let docs = s.letters(2)?;
    let (b, a, c) = (s.tag("beta")?, s.tag("Alpha")?, s.tag("gamma")?);
    s.bulk(&docs, &format!(r#"{{"add_tags":[{b}]}}"#))?;
    s.bulk(
        docs.get(..1).ok_or("one")?,
        &format!(r#"{{"add_tags":[{c}]}}"#),
    )?;
    // one that is put back on an entry is last there, once, and where there is room
    let many: Vec<String> = (1..=50).map(|n| n.to_string()).collect();
    for (held, tag, came) in [
        ("1,2", 3, Some(r#"{"tags":[1,2,3]}"#)),
        ("1,2", 2, None),
        (many.join(",").as_str(), 51, None),
    ] {
        let now = change::tagged(&object(&format!(r#"{{"tags":[{held}]}}"#))?, tag);
        let now = now.map(|now| written(&Value::Object(now)));
        assert_eq!(now.as_deref(), came);
    }
    let listed = tags::list(&s.desk, &s.by(s.viewer), s.p)?;
    let listed: Vec<String> = listed
        .into_iter()
        .map(|tag| written(&Value::Object(tag)))
        .collect();
    assert_eq!(
        listed,
        [
            format!(r#"{{"id":{a},"name":"Alpha","colour":1,"count":0}}"#),
            format!(r#"{{"id":{b},"name":"beta","colour":1,"count":2}}"#),
            format!(r#"{{"id":{c},"name":"gamma","colour":1,"count":1}}"#),
        ]
    );
    Ok(())
}

// ------------------------------------------------------------ what can't be read

/// Writes what stands in a column over, for the row of this number
fn damage(s: &Shelf, table: &str, column: &str, id: i64, to: &str) -> Made<()> {
    let change = Change::Update {
        table: table.to_owned(),
        key: vec![("id".to_owned(), Cell::Int(id))],
        cells: vec![(column.to_owned(), Cell::Text(to.to_owned()))],
    };
    Ok(raw::change(s.desk.store(), &[change])?)
}

#[test]
fn what_a_reader_couldn_t_read_is_never_saved_as_removed() -> Made<()> {
    let s = shelf(server("docs-left-off")?)?;
    // a note that isn't repeated on every record that holds the document
    let holding: Vec<Record<'_>> = (0..80).map(|_| letter("Letter", "d1")).collect();
    let events = s.records(&holding)?;
    s.details("d1", r#"{"from":"Made Lab"}"#, "{}")?;
    let note = "x".repeat(1 << 20);
    let body = Kept(json(&format!(
        r#"{{"from":"Made Lab","note":"{note}","filed":true}}"#
    ))?);
    write(&s.desk, |w| {
        let id = doc_catalog::of_profile(w, s.p)?
            .flatten()
            .map(|row| row.id)
            .next();
        doc_catalog::update(w, s.p, id.unwrap_or(0), &[doc_catalog::Change::Body(&body)])?;
        w.bump(s.p)?;
        Ok(())
    })?;
    {
        let records = s.desk.records(&s.editor(), s.p)?.ok_or("records")?;
        let left = &records.filed().left_off;
        assert!(
            !left.is_empty() && left.len() < events.len(),
            "{}",
            left.len()
        );
        let last = records
            .records()
            .events
            .iter()
            .find(|e| left.contains(&e.id));
        let doc = last.and_then(|event| event.rest.get("doc"));
        assert!(!map(doc)?.contains_key("note"));
    }
    // a page that was shown none can't take it away, and a change of something else leaves it
    let none = s.details("d1", r#"{"note":""}"#, r#"{"note":""}"#);
    let Err(ActionError::Said(said)) = none else {
        return Err("a page that is older".into());
    };
    assert_eq!(said.kind, Kind::Stale);
    assert!(said.more.is_some_and(|more| written(&more).contains(&note)));
    s.details("d1", r#"{"kind":"report"}"#, "{}")?;
    s.bulk(&[DocId("d1".to_owned())], r#"{"from":"Made Clinic"}"#)?;
    let kept = s.bodies()?;
    assert!(
        kept.iter()
            .all(|body| body.contains(&note) && body.contains("Made Clinic"))
    );

    // a row that doesn't open is no row that says nothing
    let tag = s.tag("Made tag")?;
    damage(&s, "doc_catalog", "body", 1, "enc:1:AAAA")?;
    let before = s.stored()?;
    let doc = [DocId("d1".to_owned())];
    let asked: [Result<(), ActionError>; 6] = [
        s.details("d1", r#"{"kind":"letter"}"#, "{}").map(|_| ()),
        s.bulk(&doc, r#"{"kind":"letter"}"#).map(|_| ()),
        catalogue::mark(&s.desk, &s.editor(), s.p, 1, "poa", "").map(|_| ()),
        catalogue::unmark(&s.desk, &s.editor(), s.p, 1).map(|_| ()),
        tags::delete(&s.desk, &s.editor(), s.p, tag).map(|_| ()),
        tags::list(&s.desk, &s.editor(), s.p).map(|_| ()),
    ];
    for (at, came) in asked.iter().enumerate() {
        assert!(
            matches!(came, Err(ActionError::Unreadable)),
            "{at}: {came:?}"
        );
    }
    assert_eq!(s.stored()?, before);

    // nor is a tag whose name doesn't open one that isn't there
    damage(&s, "doc_tags", "name", tag, "enc:1:AAAA")?;
    let before = s.stored()?;
    let again = tags::make(&s.desk, &s.editor(), s.p, "Made tag", 1);
    assert!(matches!(again, Err(ActionError::Unreadable)));
    assert_eq!(s.stored()?, before);
    Ok(())
}

/// Each change of a document asked of these records, by what it came to
fn changes(s: &Shelf, hash: &str) -> Made<Vec<Result<(), ActionError>>> {
    let (d, call, p) = (&s.desk, s.editor(), s.p);
    let docs = ["d1", "d2", "d3"].map(|doc| DocId(doc.to_owned()));
    let [_, _, doc] = &docs;
    let record = json(r#"{"type":"event","id":3}"#)?;
    Ok(vec![
        s.details("d3", r#"{"from":"Made Clinic"}"#, "{}")
            .map(|_| ()),
        s.bulk(&docs, r#"{"kind":"report"}"#).map(|_| ()),
        catalogue::mark(d, &call, p, 3, "poa", "").map(|_| ()),
        catalogue::unmark(d, &call, p, 3).map(|_| ()),
        links::link(d, &call, p, doc, &record).map(|_| ()),
        links::unlink(d, &call, p, doc, hash).map(|_| ()),
    ])
}

#[test]
fn with_a_record_that_can_t_be_read_no_document_is_changed() -> Made<()> {
    for column in ["body", "detail"] {
        for damaged in [&[1][..], &[1, 2]] {
            let s = shelf(server(&format!("docs-unread-{column}-{}", damaged.len()))?)?;
            s.letters(3)?;
            s.details("d1", r#"{"from":"Made Lab","note":"Made up"}"#, "{}")?;
            assert_eq!(
                catalogue::list(&s.desk, &s.editor(), s.p, true)?.left_out,
                0
            );
            for &id in damaged {
                damage(&s, "events", column, id, "enc:1:AAAA")?;
            }
            let before = s.stored()?;
            for (at, came) in changes(&s, &"0".repeat(32))?.iter().enumerate() {
                assert!(
                    matches!(came, Err(ActionError::Unreadable)),
                    "{column} {at}: {came:?}"
                );
            }
            assert_eq!(s.stored()?, before);
            // the list comes, and says that it isn't all there is
            let listed = catalogue::list(&s.desk, &s.editor(), s.p, true)?;
            assert_eq!(listed.left_out, u64::try_from(damaged.len())?);
        }
    }
    Ok(())
}

#[test]
fn an_undo_isn_t_shown_by_what_prints_it() -> Made<()> {
    let s = shelf(server("docs-undo-shown")?)?;
    let docs = s.letters(1)?;
    let tag = s.tag("Made tag")?;
    let filed = s.details("d1", r#"{"filed":true}"#, "{}")?;
    let (shown, token) = (format!("{filed:?}"), filed.ok_or("an undo")?);
    assert!(!shown.contains(&*token), "{shown}");
    let done = s.bulk(&docs, &format!(r#"{{"add_tags":[{tag}]}}"#))?;
    let shown = format!("{done:?}");
    assert!(!shown.contains(&*done.undo.ok_or("an undo")?), "{shown}");
    let gone = tags::delete(&s.desk, &s.editor(), s.p, tag)?.value;
    let shown = format!("{gone:?}");
    assert!(gone.contains_key("sig"));
    assert!(
        !shown.contains("sig") && !shown.contains("Made tag"),
        "{shown}"
    );
    Ok(())
}

// ------------------------------------------------------------ saved views

fn view(name: &str) -> Value {
    json(&format!(r#"[{{"name":"{name}"}}]"#)).unwrap_or(Value::Null)
}

#[test]
fn a_view_changed_in_another_tab_is_stale() -> Made<()> {
    let s = shelf(server("docs-views")?)?;
    let save = |views: &Value, was: Option<&Value>| {
        views::save(&s.desk, &s.by(s.viewer), s.p, views, was).map(|done| done.value)
    };
    let none = Value::Array(Vec::new());
    let first = Value::Array(save(&view("First"), Some(&none))?);
    let before = s.stored()?;
    let stale = "Your saved views were changed in another tab since this page read them. They're shown as they are now: make your change again.";
    let other = save(&view("Second"), Some(&none));
    assert_eq!(words(other)?, (Kind::Stale, stale.to_owned()));
    assert_eq!(s.stored()?, before);
    // made from what is saved, or from a page that doesn't say, it is saved
    save(&view("Second"), Some(&first))?;
    save(&view("Third"), None)?;
    // the same again changes nothing and logs nothing
    let before = s.stored()?;
    save(&view("Third"), None)?;
    assert_eq!(s.stored()?, before);
    let logged = lines(&s.desk, None)?;
    assert_eq!(logged.len(), 3);
    assert!(lines(&s.desk, Some(s.p))?.is_empty());
    // another's are another's
    let theirs = views::save(&s.desk, &s.by(s.owner), s.p, &view("Theirs"), Some(&none))?;
    assert_eq!(theirs.value.len(), 1);
    Ok(())
}

/// The account's stored views, by profile
fn views_of(s: &Shelf, user: UserId) -> Made<String> {
    read(&s.desk, |r| {
        let rows = rows_of::of_user(r, user)?;
        let sealed = rows.into_iter().flatten().filter_map(|row| row.sealed);
        Ok(sealed
            .map(|sealed| r.open(&sealed).unwrap_or_else(|_| "unread".to_owned()))
            .collect())
    })
}

#[test]
fn views_of_a_profile_no_longer_shared_go_and_unread_ones_stay() -> Made<()> {
    for edition in [Edition::Server, Edition::Phone] {
        let s = shelf(open(&format!("docs-views-{edition:?}"), edition, false)?)?;
        let other = profile(&s.desk, "Another")?;
        member(&s.desk, other, s.viewer, Role::Viewer)?;
        let call = s.by(s.viewer);
        views::save(&s.desk, &call, other, &view("Other"), None)?;
        write(&s.desk, |w| memberships::delete(w, other, s.viewer.0))?;
        views::save(&s.desk, &call, s.p, &view("Mine"), None)?;
        // a phone's one person has every profile there is, whatever became of who is a member
        let held = views_of(&s, s.viewer)?;
        assert_eq!(held.contains("Other"), edition == Edition::Phone, "{held}");
        assert!(held.contains("Mine"));
    }
    let s = shelf(server("docs-views-unread")?)?;
    views::save(&s.desk, &s.by(s.viewer), s.p, &view("Mine"), None)?;
    damage(&s, "settings", "sealed", 1, "enc:1:AAAA")?;
    let before = s.stored()?;
    let over = views::save(&s.desk, &s.by(s.viewer), s.p, &view("New"), None);
    assert!(matches!(over, Err(ActionError::Unreadable)));
    assert_eq!(s.stored()?, before);
    // what opens and isn't views by profile is no more written over: 0.4.2 takes it for none
    write(&s.desk, |w| {
        let set = rows_of::Set {
            key: "documents.views",
            value: rows_of::Value::Sealed("[1]"),
            changed: 1,
            changed_by: None,
        };
        rows_of::set_user(w, s.viewer, &set)
    })?;
    let before = s.stored()?;
    let over = views::save(&s.desk, &s.by(s.viewer), s.p, &view("New"), None);
    assert!(matches!(over, Err(ActionError::Unreadable)));
    assert_eq!(s.stored()?, before);
    Ok(())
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

// ------------------------------------------------------------ where there is nothing

#[test]
fn a_reader_says_there_is_nothing_where_nothing_is() -> Made<()> {
    let s = shelf(server("docs-nothing")?)?;
    write(&s.desk, |w| imports::delete(w, s.p, s.import))?;
    let call = s.by(s.viewer);
    let listed = catalogue::list(&s.desk, &call, s.p, true)?;
    assert!(listed.docs.is_empty());
    assert_eq!(listed.rev.map(|rev| rev.0), Some(3));
    assert!(tags::list(&s.desk, &call, s.p)?.is_empty());
    let doc = DocId("d1".to_owned());
    assert!(links::of(&s.desk, &call, s.p, &doc)?.is_empty());

    let none = (
        Kind::Gone,
        "There's no such document in this profile's records.".to_owned(),
    );
    let docs = std::slice::from_ref(&doc);
    assert_eq!(
        words(catalogue::zip(&s.desk, &call, s.p, docs).map(|_| ()))?,
        none
    );
    assert_eq!(words(s.details("d1", r#"{"note":"x"}"#, "{}"))?, none);
    let event = json(r#"{"type":"event","id":1}"#)?;
    let call = s.editor();
    assert_eq!(
        words(links::link(&s.desk, &call, s.p, &doc, &event).map(|_| ()))?,
        none
    );
    assert_eq!(
        words(catalogue::mark(&s.desk, &call, s.p, 1, "poa", "").map(|_| ()))?,
        none
    );
    let gone = s.bulk(docs, r#"{"filed":true}"#)?;
    assert_eq!(
        (gone.changed, gone.missing, gone.undo),
        (0, vec![doc.clone()], None)
    );
    assert!(lines(&s.desk, Some(s.p))?.is_empty());

    // no profile, and one that isn't shared, read the same
    let other = profile(&s.desk, "Another")?;
    for p in [other, ProfileId(99)] {
        let asked = [
            catalogue::list(&s.desk, &call, p, true).map(|_| ()),
            tags::list(&s.desk, &call, p).map(|_| ()),
            links::of(&s.desk, &call, p, docs.first().ok_or("one")?).map(|_| ()),
            views::save(&s.desk, &call, p, &view("x"), None).map(|_| ()),
            tags::make(&s.desk, &call, p, "x", 1).map(|_| ()),
        ];
        for came in asked {
            let none = matches!(came, Err(ActionError::Denied(Denied::NoProfile)));
            assert!(none, "{came:?}");
        }
    }
    Ok(())
}

// ------------------------------------------------------------ links

#[test]
fn a_link_of_another_profile_s_record_is_to_none() -> Made<()> {
    let s = shelf(server("docs-others-record")?)?;
    s.letters(1)?;
    let other = profile(&s.desk, "Another")?;
    let theirs = write(&s.desk, |w| {
        let body = Kept(Value::Object(Object::new()));
        let new = followups::New {
            id: None,
            body: &body,
            created_by: None,
            created_name: "robin",
            created: 1,
            changed_by: None,
            changed_name: None,
            changed: None,
        };
        followups::insert(w, other, &new)
    })?;
    let doc = DocId("d1".to_owned());
    let before = s.stored()?;
    let link = |said: &str| {
        let record = json(said).unwrap_or(Value::Null);
        links::link(&s.desk, &s.editor(), s.p, &doc, &record).map(|_| ())
    };
    let none = (
        Kind::Gone,
        "There's no such record in this profile's records.".to_owned(),
    );
    let theirs = link(&format!(r#"{{"type":"followup","id":{theirs}}}"#));
    assert_eq!(words(theirs)?, none);
    assert_eq!(words(link(r#"{"type":"followup","id":999}"#))?, none);
    for not in [
        "null",
        r#"{"type":"event"}"#,
        r#"{"type":"event","id":0}"#,
        r#"{"type":"event","id":true}"#,
        r#"{"type":5,"id":1}"#,
    ] {
        assert_eq!(words(link(not))?.0, Kind::Wrong, "{not}");
    }
    assert_eq!(s.stored()?, before);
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

// ------------------------------------------------------------ who may

#[test]
fn each_act_is_an_editor_s_and_a_line_names_nothing_it_was_of() -> Made<()> {
    let s = shelf(server("docs-roles")?)?;
    let docs = s.letters(1)?;
    let tag = s.tag("Secret name")?;
    let doc = DocId("d1".to_owned());
    let call = s.by(s.viewer);
    let sent = object(r#"{"note":"Secret note"}"#)?;
    let none = Object::new();
    let record = json(r#"{"type":"event","id":1}"#)?;
    let before = s.stored()?;
    let (d, p) = (&s.desk, s.p);
    let asked = [
        catalogue::details(d, &call, p, &doc, &sent, &none).map(|_| ()),
        catalogue::bulk(d, &call, p, &docs, &none).map(|_| ()),
        catalogue::undo(d, &call, p, "x").map(|_| ()),
        catalogue::mark(d, &call, p, 1, "poa", "").map(|_| ()),
        catalogue::unmark(d, &call, p, 1).map(|_| ()),
        tags::make(d, &call, p, "", 99).map(|_| ()),
        tags::change(d, &call, p, tag, None, None).map(|_| ()),
        tags::delete(d, &call, p, tag).map(|_| ()),
        tags::restore(d, &call, p, tag, &none).map(|_| ()),
        links::link(d, &call, p, &doc, &record).map(|_| ()),
        links::unlink(d, &call, p, &doc, "x").map(|_| ()),
    ];
    for (at, came) in asked.iter().enumerate() {
        let refused = matches!(
            came,
            Err(ActionError::Denied(Denied::NeedsRole(Role::Editor)))
        );
        assert!(refused, "{at}: {came:?}");
    }
    assert_eq!(s.stored()?, before);

    // nor one's who was an editor until the write
    let again = std::cell::Cell::new(false);
    let still = |r: &Read<'_>| {
        if !again.replace(true) {
            // the look that asks has its rows fixed as they are, before they change
            r.meta("meanwhile")?;
            let demoted = [memberships::Change::Role(Role::Viewer)];
            write(d, |w| memberships::update(w, p, s.editor.0, &demoted))
                .map_err(|_| ActionError::Unreadable)?;
        }
        Ok(())
    };
    let mut call = s.editor();
    call.still = &still;
    let meanwhile = catalogue::bulk(d, &call, p, &docs, &object(r#"{"filed":true}"#)?);
    assert!(matches!(
        meanwhile,
        Err(ActionError::Denied(Denied::NeedsRole(Role::Editor)))
    ));
    assert!(s.bodies()?.is_empty());
    write(d, |w| {
        memberships::update(w, p, s.editor.0, &[memberships::Change::Role(Role::Editor)])
    })?;

    s.details("d1", r#"{"note":"Secret note","from":"Secret lab"}"#, "{}")?;
    s.bulk(&docs, &format!(r#"{{"add_tags":[{tag}]}}"#))?;
    tags::delete(d, &s.editor(), p, tag)?;
    for line in lines(d, Some(p))? {
        let detail = written(&Value::Object(line.detail));
        assert!(!detail.contains("Secret"), "{detail}");
    }
    Ok(())
}
