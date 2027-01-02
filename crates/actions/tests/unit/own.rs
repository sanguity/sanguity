//! What people write themselves, one thing after another, held to what 0.4.2's routes did and its loading of an export
//! put back (tools/pycompat_tables/own_acts.py)

use std::collections::HashMap;
use std::fs;
use std::io::Read as _;
use std::path::Path;

use pycompat::json::{self, Int, Object, Style, Value};
use records::Edition;
use records::wall::Unpack;
use store::raw::{self, Cell, Change};
use store::rows::people::Role;

use super::{family, followups, journal, requests};
use crate::common::Made;
use crate::common::acts::own::{P, World};
use crate::common::held;
use crate::done::{ActionError, Done, Kind, Said};
use crate::gate::{self, Need};
use crate::own::back::{Back, IdKind};
use crate::uploads::Written;

fn text(s: &str) -> Value {
    Value::Str(s.to_owned())
}

fn int(n: i64) -> Value {
    Value::Int(Int::Small(n))
}

fn field<'a>(value: &'a Value, key: &str) -> &'a Value {
    match value {
        Value::Object(map) => map.get(key).unwrap_or(&Value::Null),
        _ => &Value::Null,
    }
}

fn items(value: &Value) -> &[Value] {
    match value {
        Value::Array(items) => items,
        _ => &[],
    }
}

fn said(value: &Value) -> Option<&str> {
    match value {
        Value::Str(text) => Some(text),
        _ => None,
    }
}

fn whole(value: &Value) -> Option<i64> {
    match value {
        Value::Int(Int::Small(n)) => Some(*n),
        _ => None,
    }
}

fn object(value: &Value) -> Made<&Object> {
    match value {
        Value::Object(map) => Ok(map),
        _ => Err("an object was expected".into()),
    }
}

/// As Python writes it: an object's keys in their order
fn written(value: &Value) -> String {
    let style = Style {
        ascii: false,
        sort_keys: false,
        compact: true,
    };
    json::write(value, style)
}

const TABLES: [&str; 6] = [
    "journal",
    "journal_photos",
    "journal_spots",
    "family_entries",
    "followups",
    "records_requests",
];

/// Each table's rows, a photo's without its file's name, and what each photo's file holds
fn tables(w: &World) -> Made<Object> {
    let held = held::held(&w.desk)?;
    let (mut out, mut names) = (Object::new(), HashMap::new());
    for table in TABLES {
        let mut rows = held.tables.get(table).cloned().unwrap_or_default();
        for row in &mut rows {
            let Value::Object(row) = row else { continue };
            row.remove("profile_id");
            if let Some(Value::Str(file)) = row.remove("file") {
                names.insert(file, row.get("id").cloned().unwrap_or(Value::Null));
            }
        }
        out.insert(table, Value::Array(rows));
    }
    let mut files = Vec::new();
    for (path, file) in &held.files {
        let name = path.rsplit('/').next().unwrap_or_default();
        // none is left that no row names
        let id = names.get(name).and_then(whole).unwrap_or(0);
        files.push((id, field(file, "base64").clone()));
    }
    files.sort_by_key(|(id, _)| *id);
    let files = files.into_iter();
    let files = files.map(|(id, data)| Value::Array(vec![int(id), data]));
    out.insert("files", Value::Array(files.collect()));
    Ok(out)
}

/// How many activity lines there are, and what the last says
fn lines(w: &World) -> Made<(i64, Value)> {
    let lines = w.rows("activity")?;
    let last = lines.last();
    let last = last.map(|line| {
        Value::Array(vec![
            field(line, "action").clone(),
            field(line, "detail").clone(),
        ])
    });
    Ok((i64::try_from(lines.len())?, last.unwrap_or(Value::Null)))
}

fn rev(w: &World) -> Made<i64> {
    let profiles = w.rows("profiles")?;
    let rev = profiles
        .first()
        .and_then(|row| whole(field(row, "records_rev")));
    Ok(rev.ok_or("a revision")?)
}

/// What was answered, or the refusal
fn answer<T>(
    done: Result<Done<T>, ActionError>,
    of: impl FnOnce(T) -> Made<Object>,
) -> Made<Value> {
    let error = match done {
        Ok(done) => return Ok(Value::Object(of(done.value)?)),
        Err(error) => error,
    };
    let (kind, words) = match error {
        ActionError::Said(Said { kind, words, .. }) => (kind, words),
        other => return Err(format!("{other:?}").into()),
    };
    let status = match kind {
        Kind::Wrong => 400,
        Kind::Gone => 404,
        Kind::Stale | Kind::Conflict => 409,
        other => return Err(format!("{other:?}").into()),
    };
    Ok(Value::Array(vec![int(status), text(&words)]))
}

/// An export's four lists loaded back as its loading does: all checked before any is put back
fn restore(w: &World, by: i64, step: &Value) -> Made<Value> {
    let d = &w.desk;
    let c = w.call(by)?;
    let data = object(field(step, "data"))?;
    let photos = field(step, "photos");
    let photo = |name: &str| {
        let data = said(field(photos, name))?;
        vault::base::decode_strict(data.as_bytes())
    };
    let mut ids = Vec::new();
    d.forget_all();
    let done = gate::act(d, &c, Need::Role(P, Role::Editor), |w| {
        let entries = journal::check_back(&c, data)?;
        let relatives = family::check_back(data)?;
        let followed = followups::check_back(&c, data)?;
        let asked = requests::check_back(&c, data)?;
        let mut files = Written::of(w);
        let mut back = Back::new(d, P, &c, &photo, &mut files, None, None);
        journal::load_back(w, &mut back, &entries)?;
        family::load_back(w, &mut back, &relatives)?;
        followups::load_back(w, &mut back, &followed)?;
        requests::load_back(w, &mut back, &asked)?;
        let counts = back.counts.object();
        let brought = ["journal", "familyEntries", "followups", "requests"];
        if brought.iter().any(|part| counts.get(part) != Some(&int(0))) {
            w.bump(P)?;
        }
        for (kind, name) in [
            (IdKind::Followup, "followup"),
            (IdKind::Journal, "journal"),
            (IdKind::Request, "request"),
        ] {
            let of = (0..10).filter_map(|old| Some((old, back.ids.get(kind, old)?)));
            ids.extend(of.map(|(old, new)| Value::Array(vec![text(name), int(old), int(new)])));
        }
        Ok(counts)
    });
    answer(done, |counts| {
        let counts = counts.iter().filter(|(_, n)| **n != int(0));
        let counts = counts.map(|(name, n)| (name.as_str().to_owned(), n.clone()));
        let counts = Value::Object(counts.collect());
        Ok([("counts", counts), ("ids", Value::Array(ids))].into())
    })
}

fn step(w: &World, step: &Value) -> Made<Value> {
    let d = &w.desk;
    let by = whole(field(step, "by")).unwrap_or(2);
    let c = w.call(by)?;
    let id = whole(field(step, "id")).unwrap_or_default();
    let empty = Object::new();
    let fields = object(field(step, "fields")).unwrap_or(&empty);
    let was = |now: Option<String>| match said(field(step, "was")) {
        Some("now") => Some(now.unwrap_or_default()),
        Some("old") => Some("0".repeat(20)),
        was => was.map(str::to_owned),
    };
    let listed =
        |ids: &[i64]| -> Made<Value> { Ok(Value::Array(journal::entries(d, &c, P, Some(ids))?)) };
    let current = || -> Made<Option<String>> {
        let listed = journal::entries(d, &c, P, Some(&[id]))?;
        let rev = listed.first().and_then(|entry| said(field(entry, "rev")));
        Ok(rev.map(str::to_owned))
    };
    let ok = ("ok", Value::Bool(true));
    let spots = |ids: Vec<i64>| Ok([ok.clone(), ("journal", listed(&ids)?)].into());
    let own = |own: family::Own| Ok([("id", int(own.id)), ("key", text(&own.key))].into());
    let numbered = |id: i64| Ok([("id", int(id))].into());
    let removed = |gone: super::Removed| {
        assert!(gone.links.is_empty());
        let links = Value::Array(Vec::new());
        Ok([("removed", Value::Object(gone.was)), ("links", links)].into())
    };
    match said(field(step, "do")).unwrap_or_default() {
        "photo" => {
            let data = said(field(step, "data")).unwrap_or_default();
            let data = vault::base::decode_strict(data.as_bytes()).ok_or("a picture")?;
            let done = journal::add_photo(d, &c, P, None, &mut data.as_slice());
            answer(done, |photo| {
                let removed = photo.removed.iter().map(|words| text(words)).collect();
                Ok([
                    ("id", int(photo.id)),
                    ("type", text(photo.kind)),
                    ("bytes", int(photo.bytes)),
                    ("removed", Value::Array(removed)),
                ]
                .into())
            })
        }
        "entry" => answer(journal::add(d, &c, P, fields), |id| {
            Ok([("id", int(id)), ("journal", listed(&[id])?)].into())
        }),
        "entry.change" => {
            let was = was(current()?);
            let done = journal::change(d, &c, P, id, fields, was.as_deref());
            answer(done, |()| {
                Ok([ok.clone(), ("journal", listed(&[id])?)].into())
            })
        }
        "entry.remove" => {
            let was = was(current()?);
            let done = journal::remove(d, &c, P, id, was.as_deref());
            answer(done, |()| {
                Ok([ok.clone(), ("removed", Value::Array(vec![int(id)]))].into())
            })
        }
        "group" => answer(journal::add_group(d, &c, P, fields), |ids| {
            let numbers = ids.iter().map(|&id| int(id)).collect();
            Ok([("ids", Value::Array(numbers)), ("journal", listed(&ids)?)].into())
        }),
        "spot.rename" => {
            let name = said(field(step, "name")).unwrap_or_default();
            answer(journal::rename_spot(d, &c, P, id, name), spots)
        }
        "spot.merge" => {
            let into = whole(field(step, "into")).unwrap_or_default();
            answer(journal::merge_spots(d, &c, P, id, into), spots)
        }
        "spot.untag" => answer(journal::untag(d, &c, P, id), spots),
        "relative" => {
            let key = said(field(step, "key"));
            answer(family::add(d, &c, P, fields, key), own)
        }
        "relative.change" => {
            let was = was(w.version("family_entries", id)?);
            answer(family::change(d, &c, P, id, fields, was.as_deref()), own)
        }
        "relative.remove" => answer(family::remove(d, &c, P, id), |gone| {
            Ok([
                ("removed", Value::Object(gone.was)),
                ("key", text(&gone.key)),
            ]
            .into())
        }),
        "hide" => {
            let key = said(field(step, "key")).unwrap_or_default();
            let hidden = *field(step, "hidden") == Value::Bool(true);
            answer(family::hide(d, &c, P, key, hidden), |id| {
                Ok([("id", id.map_or(Value::Null, int)), ("key", text(key))].into())
            })
        }
        "followup" => answer(followups::add(d, &c, P, fields, &[]), numbered),
        "followup.change" => {
            let was = was(w.version("followups", id)?);
            let done = followups::change(d, &c, P, id, fields, was.as_deref());
            answer(done, |()| numbered(id))
        }
        "followup.mark" => {
            let is_done = *field(step, "done") == Value::Bool(true);
            answer(followups::mark(d, &c, P, id, is_done), |()| numbered(id))
        }
        "followup.remove" => answer(followups::remove(d, &c, P, id), removed),
        "request" => answer(requests::add(d, &c, P, fields, &[]), numbered),
        "request.change" => {
            let was = was(w.version("records_requests", id)?);
            let done = requests::change(d, &c, P, id, fields, was.as_deref());
            answer(done, |()| numbered(id))
        }
        "request.link" => {
            let import = whole(field(step, "import"));
            answer(requests::link(d, &c, P, id, import), |()| numbered(id))
        }
        "request.remove" => answer(requests::remove(d, &c, P, id), removed),
        "leaves" => {
            let key = vec![
                ("user_id".to_owned(), Cell::Int(id)),
                ("profile_id".to_owned(), Cell::Int(P.0)),
            ];
            let table = "memberships".to_owned();
            raw::change(d.store(), &[Change::Delete { table, key }])?;
            Ok(Value::Object(Object::new()))
        }
        "disabled" => {
            w.set("users", "disabled", id, Cell::Int(1))?;
            Ok(Value::Object(Object::new()))
        }
        "restore" => restore(w, by, step),
        other => Err(format!("{other}: no such step").into()),
    }
}

/// Where a case's steps don't do as Python's did. A phone has none of the steps but the loading of an export, and
/// each of them does there what it does on a server, but for the photos and spots it never clears away
fn differs(case: &str, folder: &str, edition: Edition) -> Made<Option<String>> {
    let case = held::parsed(case)?;
    let [given, told] = items(&case) else {
        return Err("a case".into());
    };
    let mut w = World::new(folder, edition, field(given, "rows"))?;
    // Python's counted words, each with the one drawn here
    let mut drawn: Vec<(String, String)> = Vec::new();
    let mut theirs = tables(&w)?;
    let steps = items(field(given, "steps"));
    for (n, (asked, told)) in steps.iter().zip(items(told)).enumerate() {
        w.at += 60 + whole(field(asked, "wait")).unwrap_or(0);
        let [answered, changed, count, last, revision] = items(told) else {
            return Err("what a step did".into());
        };
        let shown = written(asked);
        let all = drawn.iter();
        let ours = all.fold(shown.clone(), |text, (python, ours)| {
            text.replace(python, ours)
        });
        let here = step(&w, &held::parsed(&ours)?);
        let here = here.map_err(|e| format!("step {n} {shown}: {e}"))?;
        let key = |answer: &Value| said(field(answer, "key")).map(str::to_owned);
        if let (Some(python), Some(ours)) = (key(answered), key(&here))
            && *field(asked, "do") == text("relative")
            && *field(asked, "key") == Value::Null
        {
            drawn.push((python, ours));
        }
        if let Value::Object(changed) = changed {
            for (table, rows) in changed.iter() {
                theirs.insert(table.as_str().to_owned(), rows.clone());
            }
        }
        let (lines, line) = lines(&w)?;
        for (of, python, ours) in [
            ("answer", answered, here),
            (
                "rows",
                &Value::Object(theirs.clone()),
                Value::Object(tables(&w)?),
            ),
            ("lines", count, int(lines)),
            ("line", last, line),
            ("rev", revision, int(rev(&w)?)),
        ] {
            let ours = drawn.iter().fold(written(&ours), |text, (python, ours)| {
                text.replace(ours, python)
            });
            let python = written(python);
            if python != ours {
                let asked = shown.get(..2000).unwrap_or(&shown);
                return Ok(Some(format!(
                    "step {n} {asked}\n{of}: {python}\n here: {ours}\n"
                )));
            }
        }
    }
    Ok(None)
}

fn cases() -> Made<String> {
    let path = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/data/own_acts.tsv.gz");
    let mut table = String::new();
    flate2::read::GzDecoder::new(fs::File::open(path)?).read_to_string(&mut table)?;
    Ok(table)
}

/// Whether every step of a case is of one of these kinds (the part of its name before a dot), and every list of an
/// export's in it one of `lists`
fn only(steps: &[Value], kinds: &[&str], lists: &[&str]) -> bool {
    steps.iter().all(|step| {
        let name = said(field(step, "do")).unwrap_or_default();
        let kind = name.split('.').next().unwrap_or_default();
        let data = match field(step, "data") {
            Value::Object(data) => data.keys().all(|list| lists.contains(&list.as_str())),
            _ => true,
        };
        kinds.contains(&kind) && data
    })
}

/// The cases that are `wanted` by their steps held to Python, four at a time
fn held_to_python(
    folder: &str,
    edition: Edition,
    wanted: impl Fn(&[Value]) -> bool,
    least: usize,
) -> Made<()> {
    let table = cases()?;
    let mut all = Vec::new();
    for (n, case) in table.lines().enumerate() {
        let read = held::parsed(case)?;
        let given = items(&read).first().ok_or("a case")?;
        if wanted(items(field(given, "steps"))) {
            all.push((n, case));
        }
    }
    assert!(all.len() >= least, "{} cases", all.len());
    let of = |part: usize| {
        let folder = format!("{folder}-{part}");
        let mut wrong = Vec::new();
        for (_, (n, case)) in all.iter().enumerate().filter(|(at, _)| at % 4 == part) {
            match differs(case, &folder, edition) {
                Ok(None) => {}
                Ok(Some(said)) => wrong.push(format!("case {n} {said}")),
                Err(error) => wrong.push(format!("case {n}: {error}\n")),
            }
        }
        wrong
    };
    let wrong: Vec<String> = std::thread::scope(|scope| {
        let of = &of;
        let parts: Vec<_> = (0..4).map(|part| scope.spawn(move || of(part))).collect();
        let parts = parts.into_iter();
        let joined = parts.map(|part| part.join().unwrap_or_else(|_| vec!["a panic".to_owned()]));
        joined.flatten().collect()
    });
    let shown: String = wrong.iter().take(4).cloned().collect();
    let (wrong, all) = (wrong.len(), all.len());
    assert!(wrong == 0, "{wrong} of {all} differ\n{shown}");
    Ok(())
}

/// Follow-ups and records requests
const LISTS: [&str; 5] = ["followup", "request", "restore", "leaves", "disabled"];
const LISTS_BACK: [&str; 2] = ["followups", "requests"];

/// On both editions: a phone has none of these steps but an export's loading, and each does there what it does on a
/// server
#[test]
fn followups_and_requests_match_python() -> Made<()> {
    for edition in [Edition::Server, Edition::Phone] {
        let wanted = |steps: &[Value]| only(steps, &LISTS, &LISTS_BACK);
        held_to_python("own-lists", edition, wanted, 35)?;
    }
    Ok(())
}

#[test]
fn family_history_matches_python() -> Made<()> {
    for edition in [Edition::Server, Edition::Phone] {
        let wanted =
            |steps: &[Value]| only(steps, &["relative", "hide", "restore"], &["familyEntries"]);
        held_to_python("own-family", edition, wanted, 30)?;
    }
    Ok(())
}

#[test]
fn steps_match_python() -> Made<()> {
    held_to_python("own-steps", Edition::Server, |_| true, 180)
}

/// A phone loads an export's journal back as a server does, and clears nothing away by what its database says
#[test]
fn a_phone_loads_a_journal_back_the_same() -> Made<()> {
    let keeps = |steps: &[Value]| {
        let restores = steps
            .iter()
            .any(|step| *field(step, "do") == text("restore"));
        let clears = [
            "entry.remove",
            "entry.change",
            "spot.rename",
            "spot.merge",
            "spot.untag",
        ];
        let kept = |step: &Value| {
            let name = said(field(step, "do")).unwrap_or_default();
            !clears.contains(&name) && *field(step, "wait") == Value::Null
        };
        restores && steps.iter().all(kept)
    };
    held_to_python("own-phone", Edition::Phone, keeps, 30)
}

// ------------------------------------------------------------ an export loaded back

/// What one file of a zip holds
fn of_zip(w: &World, zip: &[u8], wanted: &str) -> Made<Vec<u8>> {
    let path = w.desk.store().folder().data().join("made-up.zip");
    let keys = w.desk.store().keys();
    store::files::write_sealed(&path, keys, zip)?;
    let sealed = crate::uploads::SealedFile::open(&path, keys, u64::try_from(zip.len())?)?;
    fs::remove_file(&path)?;
    let mut out = Vec::new();
    let rules = Unpack {
        name: "made-up.zip".to_owned(),
        into: String::new(),
        edition: Edition::Server,
        most_files: 100,
        most_bytes: 1 << 20,
        most_file: 1 << 20,
        most_ratio: 200,
        files_allowed: 100,
        bytes_allowed: 1 << 20,
    };
    let unpacked = records::wall::unpack(&sealed, &rules, &mut |piece| {
        if piece.name == wanted {
            out.extend_from_slice(&piece.bytes);
        }
        std::ops::ControlFlow::Continue(())
    });
    unpacked.map_err(|e| format!("{e:?}"))?;
    Ok(out)
}

/// The export 0.4.2 loaded into an empty profile as it was recorded
#[test]
fn a_recorded_export_is_put_back_the_same() -> Made<()> {
    let recorded = Path::new(env!("CARGO_MANIFEST_DIR"));
    let recorded =
        recorded.join("../../tests/fixtures/recorded/acts/imports/acts/export/acts.json");
    let steps = held::parsed(&fs::read_to_string(recorded)?)?;
    let steps = items(&steps);
    let at = steps
        .iter()
        .position(|step| said(field(step, "do")) == Some("manage.import"));
    let at = at.ok_or("the loading")?;
    let zip = said(field(steps.get(at - 1).ok_or("the export")?, "archive")).ok_or("a zip")?;
    let zip = vault::base::decode_strict(zip.as_bytes()).ok_or("a zip")?;
    let theirs = field(steps.get(at).ok_or("the loading")?, "rows");
    for edition in [Edition::Server, Edition::Phone] {
        let w = World::new("own-recorded", edition, &Value::Object(Object::new()))?;
        let data = held::parsed(std::str::from_utf8(&of_zip(&w, &zip, "data.json")?)?)?;
        let name = "journal/photos/1.png";
        let photo = vault::base::encode(&of_zip(&w, &zip, name)?);
        let photos = Value::Object([(name, text(&photo))].into());
        let step = Value::Object([("data", data), ("photos", photos)].into());
        let answer = restore(&w, 2, &step)?;
        let counts = ["journal", "photos", "familyEntries", "followups"].map(|part| (part, int(1)));
        assert_eq!(*field(&answer, "counts"), Value::Object(counts.into()));
        // they are the second rows there, and the first here; a spot is dated by the clock
        let plain = |row: &Value, table: &str| {
            let text = written(row).replace("\"id\":2", "\"id\":1");
            let Ok(Value::Object(mut row)) = held::parsed(&text) else {
                return String::new();
            };
            for key in ["profile_id", "entry_id", "spot_id", "file"] {
                row.remove(key);
            }
            if table == "journal_spots" {
                row.remove("created");
            }
            written(&Value::Object(row))
        };
        for table in TABLES
            .into_iter()
            .filter(|table| *table != "records_requests")
        {
            let recorded = items(field(field(theirs, table), "new"));
            assert_eq!(recorded.len(), 1, "{table}");
            let ours = w.rows(table)?;
            let of = |rows: &[Value]| -> Vec<String> {
                rows.iter().map(|row| plain(row, table)).collect()
            };
            assert_eq!(of(recorded), of(&ours), "{table}");
        }
    }
    Ok(())
}

/// One list of an export loaded back by the editor, with one photo that holds `photo`
fn loaded(w: &World, lists: &str, photo: &[u8]) -> Made<Value> {
    let photos = Value::Object([("a", text(&vault::base::encode(photo)))].into());
    let data = held::parsed(lists)?;
    restore(
        w,
        2,
        &Value::Object([("data", data), ("photos", photos)].into()),
    )
}

#[test]
fn an_export_s_photo_is_held_to_the_same_limit() -> Made<()> {
    const MOST: usize = 1 << 20;
    let chunk = |kind: &[u8; 4], body: &[u8]| {
        let length = u32::try_from(body.len()).unwrap_or(u32::MAX);
        [length.to_be_bytes().as_slice(), kind, body, &[0; 4]].concat()
    };
    let picture = |drawn: usize| {
        let parts = [
            chunk(b"IHDR", &[0; 13]),
            chunk(b"IDAT", &vec![7; drawn]),
            chunk(b"IEND", b""),
        ];
        [b"\x89PNG\r\n\x1a\n".to_vec(), parts.concat()].concat()
    };
    let entry = r#"{"journal": [{"kind": "note", "t": "2026-11-10", "note": "x", "photos": [{"file": "a"}]}]}"#;
    let w = World::new(
        "own-back-limit",
        Edition::Server,
        &Value::Object(Object::new()),
    )?;
    w.desk.set_photo_most(MOST as u64);
    let frame = picture(0).len();
    let refused = loaded(&w, entry, &picture(MOST - frame + 1))?;
    let words = "A photo in the export's journal (a) is larger than this server keeps.";
    assert_eq!(refused, Value::Array(vec![int(400), text(words)]));
    assert!(w.files()?.is_empty() && w.rows("journal")?.is_empty());
    loaded(&w, entry, &picture(MOST - frame))?;
    assert_eq!(w.files()?.len(), 1);
    Ok(())
}

/// 0.4.2's loading breaks on a journal entry that is a number, where any other odd one is refused in words
#[test]
fn an_entry_that_is_no_object_is_refused_in_words() -> Made<()> {
    let w = World::new(
        "own-back-odd",
        Edition::Server,
        &Value::Object(Object::new()),
    )?;
    for (key, called) in [
        ("journal", "journal entry"),
        ("followups", "follow-up"),
        ("requests", "records request"),
    ] {
        let refused = loaded(&w, &format!(r#"{{"{key}": [null, 5]}}"#), b"")?;
        let words = format!("The export's {called} 1 can't be loaded: it isn't an object.");
        assert_eq!(refused, Value::Array(vec![int(400), text(&words)]));
        let refused = loaded(&w, &format!(r#"{{"{key}": [5]}}"#), b"")?;
        assert_eq!(refused, Value::Array(vec![int(400), text(&words)]));
    }
    Ok(())
}

/// A row that can't be read is still known by who made it and when, and isn't put in again beside itself
#[test]
fn a_damaged_row_is_not_put_back_beside_itself() -> Made<()> {
    for (table, list) in [
        (
            "followups",
            r#"{"followups": [{"text": "x", "by": "x", "at": 5}]}"#,
        ),
        (
            "records_requests",
            r#"{"requests": [{"to": "x", "sent": "2026-01-01", "by": "x", "at": 5}]}"#,
        ),
        (
            "family_entries",
            r#"{"familyEntries": [{"key": "own:00000000000000aa", "own": true, "relation": "Aunt", "by": "x", "at": 5}]}"#,
        ),
        (
            "journal",
            r#"{"journal": [{"kind": "mood", "t": "2026-11-10", "mood": 1, "by": "x", "at": 5}]}"#,
        ),
    ] {
        let nothing = Value::Object(Object::new());
        let w = World::new("own-back-damaged", Edition::Server, &nothing)?;
        let first = loaded(&w, list, b"")?;
        w.damage(table, "body", 1)?;
        let before = w.all()?;
        let again = loaded(&w, list, b"")?;
        let here = Value::Object([("here", int(1))].into());
        assert_eq!(*field(&again, "counts"), here, "{table}");
        assert_eq!(field(&again, "ids"), field(&first, "ids"), "{table}");
        assert!(w.all()? == before, "{table}");
    }
    Ok(())
}
