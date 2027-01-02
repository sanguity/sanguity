//! What an import writes, held to what 0.4.2 writes of the same (tools/pycompat_tables/import_rows.py)

use std::collections::BTreeMap;
use std::fs;
use std::io::Read as _;
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::{Duration, Instant};

use actions::{By, Call, Desk, Heard, Kind, Parts};
use pycompat::date::DateTime;
use pycompat::json::{Int, Object, Options, Value, read};
use pycompat::zone::Zone;
use records::import::data::Data;
use records::keys::marks::{edit_target, point_key};
use records::labs::build::build;
use records::labs::names::LabNames;
use records::labs::number::{Comparator, Number};
use records::labs::ranges::Edge;
use records::labs::row::LabResult;
use records::review::plan::{Dups, Entry, Rewrite, Update};
use records::snapshot::load::MOST_BUILT;
use records::{Edition, Limit, LogicError};
use store::error::StoreError;
use store::files::ProfileFile;
use store::raw;
use store::rows::people::{Role, profiles};
use store::rows::records::{Sizes, documents, edits, events, imports, same_results};
use store::rows::{ProfileId, UserId};
use vault::password::Pepper;

use super::{
    Before, Counts, Finished, Malformed, New, Origin, drop, fit, fit_already, near, refused, store,
};
use crate::common::Made;
use crate::common::canon;
use crate::common::desk::{AT, parts};
use crate::common::held::{held, insert};
use crate::common::helper::Listening;
use crate::common::rows::{member, profile, read as stored, user, write};
use crate::done::ActionError;
use crate::imports::changed::{Dated, Found, change, moved, renames, update};
use crate::imports::documents::{Indexed, Known, index};
use crate::imports::{news_key, rename};

const P: ProfileId = ProfileId(1);

/// The pepper of the table's maker, the bytes 32 to 63
fn pepper() -> Pepper {
    Pepper::from_bytes(std::array::from_fn(|i| 32 + u8::try_from(i).unwrap_or(0)))
}

fn desk_of(test: &str, edition: Edition) -> Made<Desk> {
    let mut made: Parts = parts(test, edition)?;
    made.pepper = pepper();
    Ok(Desk::new(made))
}

/// A desk with one profile, whose owner is the account 1
fn desk(test: &str) -> Made<Desk> {
    let d = desk_of(test, Edition::Server)?;
    let p = profile(&d, "Made up")?;
    let owner = user(&d, "owner", false)?;
    member(&d, p, owner, Role::Owner)?;
    Ok(d)
}

/// `f` as the person 1 at the tests' moment
fn as_person<T>(f: impl FnOnce(&Call<'_>) -> Result<T, ActionError>) -> Result<T, ActionError> {
    let zone = Zone::utc();
    // 2026-11-15T12:00:00+00:00, the tests' moment
    let now = DateTime::parse("2026-11-15T12:00:00+00:00").ok_or(ActionError::Unreadable)?;
    let call = Call {
        by: By::Person {
            user: UserId(1),
            name: "owner",
            session: None,
            ip: None,
        },
        still: &|_| Ok(()),
        now,
        zone: &zone,
    };
    f(&call)
}

/// `f` in one write of its own
fn act<T>(
    d: &Desk,
    f: impl FnOnce(&store::tx::Write<'_>, &Call<'_>) -> Result<T, ActionError>,
) -> Result<T, ActionError> {
    as_person(|c| {
        let saved = d.store().write(|_| Ok::<_, ActionError>(()), |w| f(w, c))?;
        Ok(saved.value)
    })
}

fn json(text: &str) -> Made<Value> {
    let options = Options {
        max_depth: 64,
        keep_decimals: false,
    };
    Ok(read(text, &options)?.value)
}

/// The lines of one kind: what was asked, and what 0.4.2 answered
fn lines(kind: &str) -> Made<Vec<(Value, Value)>> {
    let path = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/data/import_rows.tsv.gz");
    let mut table = String::new();
    flate2::read::GzDecoder::new(fs::File::open(path)?).read_to_string(&mut table)?;
    let mut out = Vec::new();
    for line in table.lines() {
        let mut cells = line.split('\t');
        if cells.next() != Some(kind) {
            continue;
        }
        let (asked, said) = (cells.next().ok_or("asked")?, cells.next().ok_or("said")?);
        let Value::Array(mut asked) = json(asked)? else {
            return Err("a list was asked".into());
        };
        out.push((asked.pop().ok_or("one object")?, json(said)?));
    }
    assert!(!out.is_empty(), "no {kind}");
    Ok(out)
}

fn of<'a>(value: &'a Value, key: &str) -> &'a Value {
    match value {
        Value::Object(map) => map.get(key).unwrap_or(&Value::Null),
        _ => &Value::Null,
    }
}

fn text(value: &Value) -> &str {
    match value {
        Value::Str(s) => s,
        _ => "",
    }
}

fn number(value: &Value) -> i64 {
    match value {
        Value::Int(Int::Small(n)) => *n,
        _ => 0,
    }
}

fn list(value: &Value) -> &[Value] {
    match value {
        Value::Array(items) => items,
        _ => &[],
    }
}

fn map(value: &Value) -> Object {
    match value {
        Value::Object(map) => map.clone(),
        _ => Object::new(),
    }
}

fn int(n: i64) -> Value {
    Value::Int(Int::Small(n))
}

/// The columns the table says of each table
const SAID: [(&str, &[&str]); 7] = [
    (
        "imports",
        &["id", "at", "origin", "format", "meta", "created_by"],
    ),
    (
        "events",
        &[
            "id",
            "import_id",
            "body",
            "detail",
            "cost",
            "cost_seq",
            "key_hash",
        ],
    ),
    ("series", &["id", "import_id", "body", "key_hash"]),
    ("results", &["id", "import_id", "series_id", "body"]),
    (
        "sync_changes",
        &["id", "import_id", "event_id", "meta_import", "previous"],
    ),
    ("edits", &["id", "target", "target_key", "action", "value"]),
    ("documents", &["import_id", "ext"]),
];

/// What the store holds of those columns, opened
fn dumped(d: &Desk) -> Made<Object> {
    let held = held(d)?;
    let mut out = Object::new();
    for (table, columns) in SAID {
        let mut rows: Vec<Value> = held.tables.get(table).cloned().unwrap_or_default();
        rows.sort_by_key(|row| number(of(row, "id")));
        let rows: Vec<Value> = rows
            .iter()
            .map(|row| {
                Value::Object(
                    columns
                        .iter()
                        .map(|c| ((*c).to_owned(), of(row, c).clone()))
                        .collect(),
                )
            })
            .collect();
        if !rows.is_empty() {
            out.insert(table, Value::Array(rows));
        }
    }
    Ok(out)
}

/// Where what is here isn't what 0.4.2 wrote
fn differs(line: usize, ours: &Object, said: &Value) -> Option<String> {
    SAID.iter().find_map(|(table, _)| {
        let mine = ours.get(table).map(canon::dumps);
        let theirs = match of(said, table) {
            Value::Null => None,
            rows => Some(canon::dumps(rows)),
        };
        (mine != theirs).then(|| {
            let (mine, theirs) = (mine.unwrap_or_default(), theirs.unwrap_or_default());
            let at = mine
                .lines()
                .zip(theirs.lines())
                .position(|(a, b)| a != b)
                .unwrap_or(0);
            let cut = |s: &str| -> String {
                let from = at.saturating_sub(6);
                s.lines().skip(from).take(12).collect::<Vec<_>>().join("\n")
            };
            format!(
                "line {line} {table}\n here {}\n there {}",
                cut(&mine),
                cut(&theirs)
            )
        })
    })
}

/// The rows a case starts from, put into a new store
fn begun(test: &str, rows: &Value) -> Made<Desk> {
    let d = desk_of(test, Edition::Server)?;
    // who a typed import names
    user(&d, "owner", false)?;
    for table in [
        "profiles",
        "connections",
        "imports",
        "events",
        "series",
        "results",
        "edits",
    ] {
        insert(&d, &[(table, list(of(rows, table)))])?;
    }
    Ok(d)
}

#[test]
fn news_key_is_python_s() -> Made<()> {
    for (asked, said) in lines("news")? {
        let key = news_key(
            number(of(&asked, "import")),
            UserId(number(of(&asked, "user"))),
        );
        assert_eq!(key, text(&said));
    }
    Ok(())
}

#[test]
fn an_import_is_stored_as_the_server_stores_it() -> Made<()> {
    let mut wrong = Vec::new();
    for (line, (asked, said)) in lines("store")?.into_iter().enumerate() {
        let d = begun("store", of(&asked, "rows"))?;
        let origin = match text(of(&asked, "origin")) {
            "upload" => Origin::Upload,
            "manual" => Origin::Manual,
            "dataset" => Origin::Dataset,
            "build" => Origin::Build,
            "sync" => Origin::Sync,
            other => return Err(other.into()),
        };
        let data = Data::Value(of(&asked, "data").clone());
        let format = text(of(&asked, "fmt"));
        let iid = put(&d, &data, origin, format, None)
            .map_err(|error| format!("line {line}: {error:?}"))?;
        assert_eq!(iid, number(of(&said, "iid")), "line {line}");
        wrong.extend(differs(line, &dumped(&d)?, &said));
    }
    assert!(
        wrong.is_empty(),
        "{} differ\n{}",
        wrong.len(),
        wrong[..wrong.len().min(5)].join("\n")
    );
    Ok(())
}

#[test]
fn documents_are_indexed_as_the_server_indexes_them() -> Made<()> {
    for (line, (asked, said)) in lines("index")?.into_iter().enumerate() {
        let d = desk("index")?;
        let data = fs::canonicalize(d.store().folder().data())?;
        let data = data.to_str().ok_or("a path that is text")?.to_owned();
        let files = map(of(&asked, "files"));
        // each of the recorder's paths is a file of the same place in this desk's folder
        for (_, path) in files.iter() {
            let path = PathBuf::from(text(path).replacen("/made", &data, 1));
            fs::create_dir_all(path.parent().ok_or("a folder")?)?;
            fs::write(path, "made up")?;
        }
        let stored_at = |url: &str| {
            let path = text(files.get(url)?).replacen("/made", &data, 1);
            d.store().folder().file(P.0, Path::new(&path))
        };
        let mut details = map(of(&asked, "details"));
        let made = act(&d, |w, _| {
            index(&d, w, P, &mut details, &stored_at, &mut Known::new())
        })?;
        let rows = held(&d)?.tables.remove("documents").unwrap_or_default();
        let documents: Vec<Value> = rows
            .iter()
            .map(|row| {
                // what is held is said with the data folder's name for itself
                let path = text(of(row, "path")).replacen("<data>", "/made", 1);
                Value::Object(
                    [("path", Value::Str(path)), ("ext", of(row, "ext").clone())]
                        .into_iter()
                        .collect(),
                )
            })
            .collect();
        let ours: Object = [
            ("details", Value::Object(details)),
            ("count", int(i64::try_from(made.count)?)),
            ("documents", Value::Array(documents)),
        ]
        .into_iter()
        .collect();
        // each id of this run's stands for the recorder's of the same place
        let mut ours = canon::dumps(&Value::Object(ours));
        assert_eq!(made.docs.len(), rows.len(), "line {line}");
        for (k, id) in made.docs.iter().enumerate() {
            assert_eq!(id.len(), 22, "line {line}");
            assert!(
                id.bytes()
                    .all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_')
            );
            ours = ours.replace(id, &format!("DOC{k}"));
        }
        assert_eq!(ours, canon::dumps(&said), "line {line}");
        assert!(rows.iter().all(|row| *of(row, "import_id") == Value::Null));
    }
    Ok(())
}

fn places(value: &Value) -> BTreeMap<usize, BTreeMap<usize, Vec<Update>>> {
    let mut out = BTreeMap::new();
    for (series, of_series) in map(value).iter() {
        let mut results = BTreeMap::new();
        for (point, updates) in map(of_series).iter() {
            let updates = list(updates)
                .iter()
                .map(|u| Update {
                    result: number(of(u, "result")),
                    event: number(of(u, "event")),
                    row: usize::try_from(number(of(u, "row"))).unwrap_or(0),
                    at: match list(of(u, "at")) {
                        [event, row] => Some((
                            text(event).to_owned(),
                            usize::try_from(number(row)).unwrap_or(0),
                        )),
                        _ => None,
                    },
                })
                .collect();
            results.insert(point.as_str().parse().unwrap_or(0), updates);
        }
        out.insert(series.as_str().parse().unwrap_or(0), results);
    }
    out
}

/// What the review found, as the table says it
fn dups(value: &Value) -> Dups {
    let mut out = Dups {
        updates: places(of(value, "updates")),
        ..Dups::default()
    };
    let changed = of(value, "changed");
    out.changed.events = list(of(changed, "events"))
        .iter()
        .map(|e| text(e).to_owned())
        .collect();
    for (path, ns) in map(of(changed, "meta")).iter() {
        let ns = list(ns)
            .iter()
            .map(|n| usize::try_from(number(n)).unwrap_or(0))
            .collect();
        out.changed.meta.insert(path.as_str().to_owned(), ns);
    }
    for (event, rewrites) in map(of(changed, "rows")).iter() {
        let rewrites = list(rewrites)
            .iter()
            .map(|r| {
                let r = list(r);
                let part = |n: usize| r.get(n).cloned().unwrap_or(Value::Null);
                Rewrite {
                    id: number(&part(0)),
                    body: map(&part(1)),
                    detail: part(2),
                    cost: part(3),
                    what: list(&part(4)).to_vec(),
                }
            })
            .collect();
        out.changed.rows.insert(event.as_str().to_owned(), rewrites);
    }
    for (place, entry) in map(of(changed, "entries")).iter() {
        let (path, n) = place.as_str().rsplit_once('|').unwrap_or_default();
        let entry = list(entry);
        let part = |n: usize| entry.get(n).cloned().unwrap_or(Value::Null);
        out.changed.entries.insert(
            (path.to_owned(), n.parse().unwrap_or(0)),
            Entry {
                import: number(&part(0)),
                key: text(&part(1)).to_owned(),
                entry: part(2),
                what: list(&part(3)).to_vec(),
            },
        );
    }
    out
}

/// A file of that name in the profile's own folder, made where it isn't there
fn file_of(d: &Desk, name: &str) -> Option<ProfileFile> {
    let folder = d.store().folder();
    let path = folder.profile(P.0).join("uploads/1").join(name);
    fs::create_dir_all(path.parent()?).ok()?; // weakened: a file that isn't made fails the test that asks for it
    if !path.exists() {
        fs::write(&path, "made up").ok()?; // weakened: as above
    }
    folder.file(P.0, &path)
}

/// The file any link names
fn a_file(d: &Desk) -> impl Fn(&str) -> Option<ProfileFile> + '_ {
    |url| (!url.is_empty()).then(|| file_of(d, "aaaa")).flatten()
}

fn new_of<'a>(data: &'a Data, origin: Origin, format: &'a str) -> New<'a> {
    New {
        data,
        origin,
        format,
        number: None,
        documents: Indexed::none(P),
        before: Before::Ask,
        malformed: Malformed::Refuse,
    }
}

/// `data` saved as one import, from its first row to its last
fn put(
    d: &Desk,
    data: &Data,
    origin: Origin,
    format: &str,
    number: Option<i64>,
) -> Result<i64, ActionError> {
    act(d, |w, c| {
        let new = New {
            number,
            ..new_of(data, origin, format)
        };
        Ok(store(d, w, c, P, new)?.finish(d, w, c)?.import)
    })
}

/// The profile's count of what changed its records
fn revision(d: &Desk) -> Made<Value> {
    let rows = held(d)?.tables.remove("profiles").unwrap_or_default();
    Ok(rows
        .first()
        .map_or(Value::Null, |row| of(row, "records_rev").clone()))
}

/// A new import with nothing of its own, and what it changes of the others, as the table says it
fn changes(d: &Desk, data: &Value, dups: &Dups, followed: &Value, whole: bool) -> Made<Object> {
    let stored = a_file(d);
    let found = Found {
        data,
        dups,
        stored: &stored,
    };
    let empty = Data::Value(json(r#"{"events": []}"#)?);
    let said = act(d, |w, c| {
        let new = store(d, w, c, P, new_of(&empty, Origin::Upload, "fhir"))?;
        let rev = |w: &store::tx::Write<'_>| {
            Ok::<_, ActionError>(profiles::get(w, P)?.map(|row| row.records_rev))
        };
        let before = rev(w)?;
        let renamed = renames(w, P, &found)?;
        let done = change(d, w, P, &new, &found)?;
        let updated = update(d, w, P, &new, &found, whole)?;
        for followed in list(followed) {
            moved(w, P, &done, &map(followed))?;
        }
        // where nothing followed a rename
        moved(w, P, &done, &Object::new())?;
        let bumped = rev(w)? != before;
        let written = done.written;
        new.finish(d, w, c)?;
        Ok((written, updated, renamed, bumped))
    })?;
    let (changed, updated, renamed, bumped) = said;
    let said = [
        ("changed", int(i64::try_from(changed)?)),
        ("updated", int(i64::try_from(updated)?)),
        ("renames", Value::Bool(renamed)),
        ("bumped", Value::Bool(bumped)),
    ];
    Ok(said.into_iter().collect())
}

#[test]
fn what_an_import_changes_is_as_the_server_writes_it() -> Made<()> {
    let mut wrong = Vec::new();
    for (line, (asked, said)) in lines("change")?.into_iter().enumerate() {
        let d = begun("change", of(&asked, "rows"))?;
        let (data, found) = (of(&asked, "data"), dups(of(&asked, "dups")));
        let whole = *of(&asked, "whole") != Value::Bool(false);
        let done = changes(&d, data, &found, of(&asked, "moved"), whole)
            .map_err(|error| format!("line {line}: {error}"))?;
        let mut ours = dumped(&d)?;
        // the ids of documents it made
        let docs = held(&d)?.tables.remove("documents").unwrap_or_default();
        if !docs.is_empty() {
            let mut all = canon::dumps(&Value::Object(ours.clone()));
            for (k, row) in docs.iter().enumerate() {
                all = all.replace(text(of(row, "id")), &format!("DOC{k}"));
            }
            ours = map(&json(&all)?);
        }
        for (key, value) in done.iter() {
            assert_eq!(
                value,
                of(&said, key.as_str()),
                "line {line} {}",
                key.as_str()
            );
        }
        wrong.extend(differs(line, &ours, &said));
    }
    assert!(
        wrong.is_empty(),
        "{} differ\n{}",
        wrong.len(),
        wrong[..wrong.len().min(5)].join("\n")
    );
    Ok(())
}

fn upload(text: &str) -> Made<Data> {
    Ok(Data::Value(json(text)?))
}

/// A made-up upload with every kind of row, each with a word of its own to look for
const PLANTED: &str = r#"{"events": [{"id": 1, "t": "2026-01-04", "k": "visit", "title": "PLANTEDtitle",
  "key": "x:PLANTEDkey/1"}], "details": {"1": {"type": "visit", "note": "PLANTEDnote"}},
 "costs": [{"id": 1, "payer": "PLANTEDpayer"}, {"id": 77, "payer": "PLANTEDloose"}],
 "labs": [{"name": "PLANTEDlab", "unit": "mg/dL", "key": "name:plantedlab",
  "pts": [["2026-01-04", 5, null, null, "", "PLANTEDvalue", ""]]}],
 "problems": [{"name": "PLANTEDproblem"}]}"#;

fn stored_one(d: &Desk, data: &Data) -> Result<i64, ActionError> {
    put(d, data, Origin::Upload, "fhir", None)
}

#[test]
fn a_record_s_text_is_sealed() -> Made<()> {
    let d = desk("sealed")?;
    let data = upload(PLANTED)?;
    let iid = stored_one(&d, &data)?;
    as_person(|c| rename(&d, c, P, iid, "PLANTEDname"))?;
    let database = d.store().folder().data().join("sanguity.db");
    for suffix in ["", "-wal"] {
        let mut path = database.clone().into_os_string();
        path.push(suffix);
        let bytes = fs::read(&path)?;
        assert!(!bytes.is_empty(), "nothing in {suffix}");
        for word in [&b"PLANTED"[..], b"planted"] {
            let found = bytes.windows(word.len()).any(|at| at == word);
            assert!(!found, "a record's text in the database{suffix}");
        }
    }
    // it is there, sealed
    assert!(canon::dumps(&Value::Object(dumped(&d)?)).contains("PLANTEDloose"));
    Ok(())
}

fn numbers(d: &Desk) -> Made<Vec<i64>> {
    let all = dumped(d)?;
    Ok(["imports", "events", "series", "results"]
        .iter()
        .map(|table| {
            let rows = all.get(table).map_or(&[][..], |rows| list(rows));
            rows.iter()
                .map(|row| number(of(row, "id")))
                .max()
                .unwrap_or(0)
        })
        .collect())
}

#[test]
fn numbers_are_never_used_again() -> Made<()> {
    let d = desk("numbers")?;
    let data = upload(PLANTED)?;
    let first = stored_one(&d, &data)?;
    let before = numbers(&d)?;
    act(&d, |w, _| drop(w, P, &[first]))?;
    assert_eq!(numbers(&d)?, [0, 0, 0, 0]);
    let second = stored_one(&d, &data)?;
    assert!(second > first);
    let after = numbers(&d)?;
    // a result's number is not one the database keeps count of, in 0.4.2 as here: nothing names a result of an
    // import that is gone
    let counted = |n: &[i64]| n.get(..3).unwrap_or_default().to_vec();
    assert!(
        counted(&after)
            .iter()
            .zip(counted(&before))
            .all(|(a, b)| *a > b),
        "{after:?}"
    );
    // and after a restart
    act(&d, |w, _| drop(w, P, &[second]))?;
    let folder = d.store().folder().data().to_owned();
    std::mem::drop(d);
    let d = reopened(&folder)?;
    assert!(stored_one(&d, &data)? > second);
    let last = numbers(&d)?;
    assert!(
        counted(&last)
            .iter()
            .zip(counted(&after))
            .all(|(a, b)| *a > b),
        "{last:?}"
    );
    Ok(())
}

/// A desk over a data folder another has left
fn reopened(data: &Path) -> Made<Desk> {
    let mut made = parts("numbers-beside", Edition::Server)?;
    let key = Path::new(env!("CARGO_MANIFEST_DIR")).join("../store/tests/data/recorded/key");
    let keys = vault::key::Keyring::parse(&fs::read(key)?)?;
    let passed = store::gate::enter(data, Some(&keys)).map_err(store::error::StoreError::from)?;
    let options = store::open::Options::server(AT, store::schema::Version::FIRST);
    made.store = store::open::Store::open(passed, keys, options)?;
    made.pepper = pepper();
    Ok(Desk::new(made))
}

#[test]
fn dropping_an_import_takes_all_it_brought_and_nothing_else() -> Made<()> {
    let d = desk("drop")?;
    let data = upload(PLANTED)?;
    let kept = stored_one(&d, &data)?;
    let before = held(&d)?.tables;
    let mut details = map(&json(r#"{"1": {"type": "file", "url": "a.pdf"}}"#)?);
    let stored = a_file(&d);
    let gone = act(&d, |w, c| {
        let made = index(&d, w, P, &mut details, &stored, &mut Known::new())?;
        let new = New {
            documents: made,
            ..new_of(&data, Origin::Upload, "fhir")
        };
        Ok(store(&d, w, c, P, new)?.finish(&d, w, c)?.import)
    })?;
    let documents = held(&d)?.tables.remove("documents").unwrap_or_default();
    assert_eq!(documents.len(), 1);
    assert!(
        documents
            .iter()
            .all(|row| *of(row, "import_id") == int(gone))
    );
    let revised = revision(&d)?;
    // another profile's number removes nothing of this one's
    let other = profile(&d, "Another")?;
    act(&d, |w, _| drop(w, other, &[kept]))?;
    act(&d, |w, _| drop(w, P, &[gone]))?;
    assert_ne!(revision(&d)?, revised);
    let after = held(&d)?.tables;
    for table in ["imports", "events", "series", "results", "documents"] {
        let empty = Vec::new();
        assert_eq!(
            after.get(table).unwrap_or(&empty),
            before.get(table).unwrap_or(&empty),
            "{table}"
        );
    }
    Ok(())
}

#[test]
fn all_of_an_import_is_saved_or_none() -> Made<()> {
    let d = desk("none")?;
    let good = upload(PLANTED)?;
    let before = held(&d)?.tables;
    // a stop after the rows are written and before the save
    let stopped: Result<(), ActionError> = act(&d, |w, c| {
        let new = new_of(&good, Origin::Upload, "fhir");
        store(&d, w, c, P, new)?.finish(&d, w, c)?;
        Err(ActionError::Unreadable)
    });
    assert!(stopped.is_err());
    assert_eq!(held(&d)?.tables, before);
    // a record that can't be stored refuses the whole, and is not left out
    for bad in [
        r#"{"events": [{"id": 1}, "not a record"]}"#,
        r#"{"events": [{"id": 1}], "labs": ["not a series"]}"#,
        r#"{"events": [{"id": 1}], "labs": [{"name": "Madeium", "pts": {"a": 1}}]}"#,
        r#"{"events": [{"id": 1}], "labs": "not a list"}"#,
        r#"{"events": {"1": {}}}"#,
    ] {
        let refused = stored_one(&d, &upload(bad)?);
        assert!(refused.is_err(), "{bad}");
        assert_eq!(held(&d)?.tables, before, "{bad}");
    }
    Ok(())
}

fn whole(x: f64) -> Number {
    Number {
        value: x,
        whole: true,
    }
}

/// A lab spreadsheet's `n` results, as its reader holds them
fn spreadsheet(n: usize) -> Made<Data> {
    let results = (0..n)
        .map(|i| LabResult {
            t: format!(
                "20{:02}-{:02}-{:02}",
                10 + i / 360 % 30,
                1 + i / 30 % 12,
                1 + i % 28
            ),
            test: format!("Madeium {}", i % 40),
            x: Some(whole((i % 97) as f64)),
            cmp: Comparator::None,
            reported: (i % 97).to_string(),
            unit: "mg/dL".to_owned(),
            range: "1-100".to_owned(),
            lo: Some(whole(1.0)),
            hi: Some(whole(100.0)),
            edge: Edge::None,
            flag: String::new(),
            kept: String::new(),
            panel: "Made panel".to_owned(),
            lab: "Made Lab".to_owned(),
            loinc: String::new(),
            unread: Vec::new(),
        })
        .collect();
    let mut budget = records::import::limits::Budget::new(Default::default());
    let data = build(results, "Made", "Made", &LabNames::built_in(), &mut budget)
        .map_err(|_| "the spreadsheet isn't built")?;
    Ok(Data::Labs(data))
}

#[test]
fn a_spreadsheet_held_as_read_is_stored_as_its_tree_is() -> Made<()> {
    let data = spreadsheet(200)?;
    let tree = Data::Value(data.node().into_value());
    let (one, other) = (desk("held")?, desk("tree")?);
    stored_one(&one, &data)?;
    stored_one(&other, &tree)?;
    let ours = dumped(&one)?;
    assert_eq!(ours.get("results").map(|rows| list(rows).len()), Some(200));
    assert_eq!(
        canon::dumps(&Value::Object(ours)),
        canon::dumps(&Value::Object(dumped(&other)?))
    );
    Ok(())
}

/// `rules` corrections that each look at every event of one title
fn many_corrections(d: &Desk, rules: usize) -> Made<()> {
    let value = store::sealed::Kept(json(
        r#"{"title": "made visit", "source": "upload|fhir", "k": "procedure", "from": "no such kind"}"#,
    )?);
    let target = String::from("made");
    write(d, |w| {
        for _ in 0..rules {
            let new = edits::New {
                id: None,
                target: "event",
                target_key: &target,
                action: "kind_rule",
                other: None,
                other_key: None,
                value: Some(&value),
                created_by: None,
                at: AT,
            };
            edits::insert(w, P, &new)?;
        }
        Ok(())
    })
}

fn visits(n: usize) -> Made<Data> {
    let events: Vec<String> = (1..=n)
        .map(|i| {
            format!(r#"{{"id": {i}, "t": "2026-01-04", "k": "visit", "title": "Made visit"}}"#)
        })
        .collect();
    upload(&format!(r#"{{"events": [{}]}}"#, events.join(",")))
}

#[test]
fn a_record_past_the_limit_of_corrections_is_refused_at_the_import() -> Made<()> {
    let d = desk("limit")?;
    many_corrections(&d, 2001)?;
    // under the limit of 4,000,000 looks, and then past it
    stored_one(&d, &visits(1000)?)?;
    let before = held(&d)?.tables;
    let refused = stored_one(&d, &visits(1000)?);
    let Err(ActionError::Said(said)) = refused else {
        return Err("it wasn't refused".into());
    };
    assert_eq!(said.kind, Kind::TooBig);
    assert_eq!(said.words, PAST);
    assert_eq!(held(&d)?.tables, before);
    Ok(())
}

const PAST: &str =
    "With this import there would be more to correct than can be worked out, so nothing was added.";

/// What an import was refused with
fn words(refused: Result<i64, ActionError>) -> Made<String> {
    match refused {
        Err(ActionError::Said(said)) => Ok(said.words.into_owned()),
        _ => Err("it wasn't refused in words".into()),
    }
}

#[test]
fn records_with_more_to_correct_already_are_said_to_be() -> Made<()> {
    let d = desk("already")?;
    stored_one(&d, &visits(2001)?)?;
    many_corrections(&d, 2001)?;
    let before = held(&d)?.tables;
    let said = words(stored_one(&d, &upload(r#"{"events": []}"#)?))?;
    assert_eq!(
        said,
        "There are more corrections in these records than can be worked out. Undo some, then import again."
    );
    assert_eq!(held(&d)?.tables, before);
    Ok(())
}

#[test]
fn records_are_put_together_only_near_a_limit() {
    let sizes = |corrections, events, results, bytes| Sizes {
        corrections,
        events,
        results,
        bytes,
        text: 0,
        longest: 0,
    };
    let none = Counts::default();
    let near = |sizes: Sizes, made: &Counts| near(&sizes, made, MOST_BUILT);
    // one correction on 60,000 results, and none on them
    assert!(!near(sizes(1, 70_000, 60_000, 20 << 20), &none));
    assert!(!near(sizes(0, 70_000, 60_000, 20 << 20), &none));
    assert!(near(sizes(20, 70_000, 60_000, 20 << 20), &none));
    // what is copied
    assert!(near(sizes(3000, 10, 10, 20 << 10), &none));
    // what a load builds of the rows and of what they hold, whether or not anything is corrected: a list of one-digit
    // numbers is a value to every two bytes, and what is sealed is four bytes to three of that
    let dense = u64::try_from(MOST_BUILT / (size_of::<Value>() * 3 / 8)).unwrap_or(0);
    for corrections in [0, 1] {
        assert!(near(sizes(corrections, 100, 100, dense + 1), &none));
    }
    assert!(!near(sizes(0, 100, 100, dense / 2), &none));
    assert!(near(sizes(0, 4_000_000, 0, 0), &none));
    // what makes work that only the texts tell
    let counted = |medications, listed, most_on_a_day| Counts {
        medications,
        listed,
        most_on_a_day,
        ..Counts::default()
    };
    let small = || sizes(0, 10, 10, 1000);
    assert!(near(small(), &counted(5000, 0, 0)));
    assert!(near(small(), &counted(0, 0, 1000)));
    assert!(!near(small(), &counted(4999, 4_000_000, 999)));
    // lists are work for each correction
    assert!(near(sizes(1, 10, 10, 1000), &counted(0, 2_000_000, 0)));
    assert!(near(sizes(2000, 0, 0, 1000), &counted(0, 1000, 0)));
    assert!(!near(sizes(1, 10, 10, 1000), &counted(0, 1_000_000, 0)));
    // copies of one result are compared with each other, however many days they are on
    let paired = |pairs| Counts {
        pairs,
        ..Counts::default()
    };
    assert!(near(small(), &paired(1_000_000)));
    assert!(!near(small(), &paired(999_999)));
    // the one text being read holds more than it ends with: the longest counts twice more
    let long = |bytes| Sizes {
        longest: bytes,
        ..sizes(0, 10, 10, bytes)
    };
    assert!(near(long(dense / 3 + 1), &none));
    assert!(!near(long(dense / 4), &none));
}

#[test]
fn a_limit_is_refused_in_words_that_name_it() {
    let said = |error| match refused(error) {
        Err(ActionError::Said(said)) => (said.kind, said.words.into_owned()),
        _ => (Kind::Failed, String::new()),
    };
    for (limit, named) in [
        (Limit::Corrections, "more to correct"),
        (Limit::Pairs, "results of one test on one day"),
        (Limit::Comparisons, "medication strengths"),
        (Limit::Nesting, "too much to work out"),
    ] {
        let (kind, words) = said(ActionError::Logic(LogicError::TooMuch(limit)));
        assert_eq!(kind, Kind::TooBig);
        assert!(words.contains(named), "{words}");
    }
    let busy = refused(ActionError::Store(StoreError::Busy));
    assert!(matches!(busy, Err(ActionError::Store(StoreError::Busy))));
    // what else keeps records from being put together is not the import's limit
    assert!(refused(ActionError::Unreadable).is_ok());
}

#[test]
fn records_too_large_to_read_are_refused() -> Made<()> {
    let long = "x".repeat(20_000);
    let data = upload(&format!(
        r#"{{"events": [{{"id": 1, "k": "visit", "title": "{long}"}}]}}"#
    ))?;
    let grown =
        "With this import the profile's records would be too large to read, so nothing was added.";
    // told by the lengths alone, where nothing is corrected
    let mut d = desk("large")?;
    d.most_built = 4000;
    assert_eq!(
        words(stored_one(&d, &data)).map_err(|e| format!("lengths: {e}"))?,
        grown
    );
    // told by putting them together, where something is
    let mut d = desk("large-corrected")?;
    many_corrections(&d, 1)?;
    d.most_built = 6000;
    let small = format!(
        r#"{{"events": [{}]}}"#,
        (1..=40)
            .map(|i| format!(r#"{{"id": {i}, "k": "visit"}}"#))
            .collect::<Vec<_>>()
            .join(",")
    );
    let refused = stored_one(&d, &upload(&small)?);
    assert_eq!(words(refused).map_err(|e| format!("together: {e}"))?, grown);
    // and what is too large before the import is said as it is everywhere
    let mut d = desk("large-before")?;
    stored_one(&d, &data)?;
    d.most_built = 4000;
    let said = words(stored_one(&d, &upload(r#"{"events": []}"#)?))?;
    assert_eq!(said, "This profile's records are too large to read.");
    Ok(())
}

#[test]
fn a_refused_import_is_not_saved_though_its_refusal_is_dropped() -> Made<()> {
    let mut d = desk("spoilt")?;
    let before = held(&d)?.tables;
    // part way through the rows, and at the last step
    let part = upload(r#"{"events": [{"id": 1}, 7]}"#)?;
    let kept = act(&d, |w, c| {
        let refused = store(&d, w, c, P, new_of(&part, Origin::Upload, "fhir"));
        Ok(refused.is_err())
    });
    assert!(matches!(kept, Err(ActionError::Store(_))), "{kept:?}");
    assert_eq!(held(&d)?.tables, before);
    d.most_built = 1;
    let whole = upload(PLANTED)?;
    let kept = act(&d, |w, c| {
        let new = store(&d, w, c, P, new_of(&whole, Origin::Upload, "fhir"))?;
        Ok(new.finish(&d, w, c).is_err())
    });
    assert!(matches!(kept, Err(ActionError::Store(_))), "{kept:?}");
    assert_eq!(held(&d)?.tables, before);
    Ok(())
}

#[test]
fn a_phone_says_its_import_s_number() -> Made<()> {
    let d = desk_of("numbered", Edition::Phone)?;
    profile(&d, "Made up")?;
    let data = upload(PLANTED)?;
    assert!(put(&d, &data, Origin::Upload, "fhir", None).is_err());
    assert_eq!(put(&d, &data, Origin::Upload, "fhir", Some(7))?, 7);
    assert_eq!(put(&d, &data, Origin::Upload, "fhir", Some(12))?, 12);
    Ok(())
}

/// Two imports of one made-up medication, and what renames it
fn renamed() -> Made<(Value, Dups)> {
    let mut dups = Dups::default();
    dups.changed.events.insert("1".to_owned());
    dups.changed.rows.insert(
        "1".to_owned(),
        vec![Rewrite {
            id: 1,
            body: map(&json(r#"{"k": "med", "title": "Otherin"}"#)?),
            detail: Value::Null,
            cost: Value::Null,
            what: Vec::new(),
        }],
    );
    Ok((json(r#"{"events": []}"#)?, dups))
}

#[test]
fn a_medication_s_rename_is_said_and_what_followed_it_kept() -> Made<()> {
    let d = desk("follow")?;
    stored_one(
        &d,
        &upload(r#"{"events": [{"id": 1, "k": "med", "title": "Madeofin"}]}"#)?,
    )?;
    let (data, dups) = renamed()?;
    let stored_file = a_file(&d);
    let found = Found {
        data: &data,
        dups: &dups,
        stored: &stored_file,
    };
    assert!(act(&d, |w, _| renames(w, P, &found))?);
    let rec = map(&json(r#"{"reminders": [[1, "madeofin", "otherin"]]}"#)?);
    let empty = Data::Value(json(r#"{"events": []}"#)?);
    act(&d, |w, c| {
        let new = store(&d, w, c, P, new_of(&empty, Origin::Upload, "fhir"))?;
        let done = change(&d, w, P, &new, &found)?;
        moved(w, P, &done, &rec)?;
        new.finish(&d, w, c)
    })?;
    // what is here is named so now
    assert!(!act(&d, |w, _| renames(w, P, &found))?);
    let all = dumped(&d)?;
    let kept = all.get("sync_changes").map_or(&[][..], |rows| list(rows));
    let previous = kept.first().map(|row| of(row, "previous"));
    assert_eq!(previous.map(|p| of(p, "moved")), Some(&Value::Object(rec)));
    Ok(())
}

#[test]
fn a_changed_row_keeps_what_it_was() -> Made<()> {
    let d = desk("was")?;
    stored_one(
        &d,
        &upload(
            r#"{"events": [{"id": 1, "k": "med", "title": "Madeofin"}], "details": {"1": {"type": "med"}}}"#,
        )?,
    )?;
    let (data, dups) = renamed()?;
    changes(&d, &data, &dups, &Value::Null, true)?;
    let all = dumped(&d)?;
    let kept = all.get("sync_changes").map_or(&[][..], |rows| list(rows));
    let previous = kept.first().map(|row| of(row, "previous").clone());
    assert_eq!(
        previous,
        Some(json(
            r#"{"body": {"k": "med", "title": "Madeofin"}, "detail": {"type": "med"}, "cost": null}"#
        )?)
    );
    Ok(())
}

#[test]
fn an_older_version_is_never_written() -> Made<()> {
    let d = desk("older")?;
    stored_one(&d, &upload(PLANTED)?)?;
    let before = dumped(&d)?;
    let mut dups = Dups::default();
    let at = Update {
        result: 1,
        event: 1,
        row: 0,
        at: None,
    };
    dups.older.entry(0).or_default().insert(0, vec![at]);
    let data = json(r#"{"events": [], "labs": [{"pts": [["2026-01-04", 9]]}]}"#)?;
    let done = changes(&d, &data, &dups, &Value::Null, true)?;
    assert_eq!(
        (done.get("changed"), done.get("updated")),
        (Some(&int(0)), Some(&int(0)))
    );
    let after = dumped(&d)?;
    for table in ["events", "series", "results"] {
        assert_eq!(after.get(table), before.get(table), "{table}");
    }
    Ok(())
}

#[test]
fn a_rename_on_a_phone_knows_the_phone_s_names() -> Made<()> {
    let d = desk_of("phone-name", Edition::Phone)?;
    profile(&d, "Made up")?;
    // the phone's one person
    user(&d, "owner", false)?;
    let data = upload(PLANTED)?;
    let iid = put(&d, &data, Origin::Manual, "documents", Some(1))?;
    // the label typed back is no name of its own
    let done = as_person(|c| rename(&d, c, P, iid, " Scanned   page "))?;
    assert_eq!(done.value.label, "Scanned page");
    assert_eq!(done.value.name, None);
    let row = stored(&d, |r| imports::get(r, P, iid))?.ok_or("the import")?;
    assert!(row.name.is_none());
    assert_eq!(row.created_by, Some(1));
    assert!(stored(&d, |r| events::get(r, P, 1))?.is_some());
    Ok(())
}

#[test]
fn a_part_of_another_kind_is_refused_and_an_empty_one_read_as_none() -> Made<()> {
    let d = desk("kinds")?;
    for (data, named) in [
        (r#"[]"#, "isn't records"),
        (r#"{"details": [1]}"#, "details"),
        (r#"{"events": {"a": 1}}"#, "events aren't a list"),
        (r#"{"events": [{"id": 1}, 7]}"#, "Event 2 "),
        (r#"{"costs": {"a": 1}}"#, "costs aren't a list"),
        (r#"{"labs": 7}"#, "results aren't a list"),
        (r#"{"labs": [{"pts": []}, 7]}"#, "Series 2 "),
        (
            r#"{"labs": [{"name": "Madeium", "pts": "a"}]}"#,
            "series 1 ",
        ),
    ] {
        let said = words(stored_one(&d, &upload(data)?))?;
        assert!(said.contains(named), "{data}: {said}");
        assert!(said.ends_with("so nothing was added."), "{said}");
    }
    let revised = revision(&d)?;
    stored_one(
        &d,
        &upload(r#"{"events": null, "details": [], "labs": "", "costs": 0}"#)?,
    )?;
    assert_ne!(revision(&d)?, revised);
    Ok(())
}

#[test]
fn new_documents_are_told_of_and_an_extension_that_is_no_text_refused() -> Made<()> {
    let ears = Arc::new(Listening::default());
    let mut made = parts("told", Edition::Server)?;
    (made.pepper, made.ears) = (pepper(), ears.clone());
    let d = Desk::new(made);
    profile(&d, "Made up")?;
    let stored = a_file(&d);
    let indexed = |detail: &str| -> Made<Object> {
        let mut details = map(&json(&format!(r#"{{"1": {detail}}}"#))?);
        let _made = act(&d, |w, _| {
            index(&d, w, P, &mut details, &stored, &mut Known::new())
        })?;
        Ok(details)
    };
    let heard = || ears.0.lock().map(|h| h.clone()).unwrap_or_default();
    indexed(r#"{"type": "note"}"#)?;
    assert!(heard().is_empty());
    indexed(r#"{"type": "file", "url": "a.pdf"}"#)?;
    assert_eq!(heard(), [Heard::DocumentsAdded(P)]);
    let refused = indexed(r#"{"type": "file", "url": "a.pdf", "ext": 7}"#);
    assert!(
        matches!(refused.as_ref().map_err(|error| error.downcast_ref::<ActionError>()),
            Err(Some(ActionError::Said(said))) if said.words.contains("detail 1"))
    );
    Ok(())
}

/// The extension kept is letters and digits: the one a detail says, else the stored file's own
#[test]
fn a_document_s_extension_is_letters_and_digits() -> Made<()> {
    let d = desk("ext")?;
    for (name, said, kept) in [
        ("scan.PNG", "PDF", "pdf"),
        ("scan.PNG", "<b>", "png"),
        ("scan.PNG", "p f", "png"),
        ("scan.PNG", "p\\u00e9", "png"),
        ("scan.PNG", "", "png"),
        ("..a", "", ""),
        ("..a.htm", "", "htm"),
        ("plain", "", ""),
        ("odd.p-g", "", ""),
    ] {
        let stored = |_: &str| file_of(&d, name);
        let mut details = map(&json(&format!(
            r#"{{"1": {{"type": "file", "url": "x", "ext": "{said}"}}}}"#
        ))?);
        let made = act(&d, |w, _| {
            index(&d, w, P, &mut details, &stored, &mut Known::new())
        })?;
        let rows = held(&d)?.tables.remove("documents").unwrap_or_default();
        let last = rows
            .iter()
            .find(|row| made.docs.iter().any(|id| text(of(row, "id")) == id));
        assert_eq!(
            last.map(|row| text(of(row, "ext"))),
            Some(kept),
            "{name} {said}"
        );
    }
    Ok(())
}

#[test]
fn a_file_already_known_keeps_its_document() -> Made<()> {
    let d = desk("known")?;
    let stored = a_file(&d);
    let mut known = Known::new();
    let mut first = map(&json(r#"{"1": {"type": "file", "url": "a.pdf"}}"#)?);
    let mut again = first.clone();
    let (one, two) = act(&d, |w, _| {
        let one = index(&d, w, P, &mut first, &stored, &mut known)?;
        let two = index(&d, w, P, &mut again, &stored, &mut known)?;
        Ok((one, two))
    })?;
    assert_eq!(one.docs.len(), 1);
    // and is the second import's as well
    assert_eq!((two.docs, two.count), (one.docs, 1));
    assert_eq!(first, again);
    assert_eq!(
        held(&d)?.tables.remove("documents").map(|rows| rows.len()),
        Some(1)
    );
    Ok(())
}

/// The url of a file's detail that is stored is one `index` wrote
#[test]
fn a_file_s_address_is_one_the_app_gave() -> Made<()> {
    let d = desk("address")?;
    let raw = r#"{"events": [{"id": 1}, {"id": 2}, {"id": 3}], "details": {
        "3": {"type": "note", "url": "a word of the record's own"},
        "1": {"type": "file", "url": "https://made.example/a.pdf"},
        "2": {"type": "file", "url": "a.pdf"}}}"#;
    stored_one(&d, &upload(raw)?)?;
    let urls: Vec<Value> = list(of(&Value::Object(dumped(&d)?), "events"))
        .iter()
        .map(|row| of(of(row, "detail"), "url").clone())
        .collect();
    let own = Value::Str("a word of the record's own".to_owned());
    assert_eq!(urls, [Value::Null, Value::Null, own]);
    // one index gave is stored as it gave it; a file of another profile's is none
    let stored = a_file(&d);
    let other = profile(&d, "Another")?;
    let theirs = |_: &str| {
        let folder = d.store().folder();
        let path = folder.profile(other.0).join("a");
        fs::create_dir_all(folder.profile(other.0)).ok()?; // weakened: a file that isn't made fails the assertion
        fs::write(&path, "made up").ok()?; // weakened: as above
        folder.file(other.0, &path)
    };
    let mut given = map(&json(r#"{"1": {"type": "file", "url": "a.pdf#page=2"}}"#)?);
    let mut not = given.clone();
    act(&d, |w, c| {
        let made = index(&d, w, P, &mut given, &stored, &mut Known::new())?;
        let none = index(&d, w, P, &mut not, &theirs, &mut Known::new())?;
        assert_eq!(none.count, 0);
        let data = Data::Value(Value::Object(
            [
                (
                    "events",
                    Value::Array(vec![Value::Object([("id", int(1))].into_iter().collect())]),
                ),
                ("details", Value::Object(given.clone())),
            ]
            .into_iter()
            .collect(),
        ));
        let new = New {
            documents: made,
            ..new_of(&data, Origin::Upload, "fhir")
        };
        store(&d, w, c, P, new)?.finish(&d, w, c)
    })?;
    let dropped = not.get("1").map(|detail| of(detail, "url"));
    assert_eq!(dropped, Some(&Value::Null));
    let all = Value::Object(dumped(&d)?);
    let events = list(of(&all, "events"));
    let last = events.last().ok_or("an event")?;
    let url = text(of(of(last, "detail"), "url"));
    assert!(url.starts_with("api/profiles/1/documents/") && url.ends_with("#page=2"));
    Ok(())
}

/// A record that had no file and is sent one: the file is made a document, as an upload's are
#[test]
fn a_document_sent_for_a_record_that_had_none_is_kept_as_one() -> Made<()> {
    for (name, had) in [
        ("none", "null"),
        ("note", r#"{"type": "note", "url": "was"}"#),
        ("empty", r#"{"type": "file", "url": null}"#),
    ] {
        for there in [true, false] {
            let d = desk("sent")?;
            stored_one(&d, &upload(r#"{"events": [{"id": 1, "k": "doc"}]}"#)?)?;
            let detail = json(had)?;
            write(&d, |w| {
                let detail = (detail != Value::Null).then(|| store::sealed::Kept(detail.clone()));
                events::update(w, P, 1, &[events::Change::Detail(detail.as_ref())])
            })?;
            let mut dups = Dups::default();
            dups.changed.events.insert("1".to_owned());
            let rewrite = Rewrite {
                id: 1,
                body: map(&json(r#"{"k": "doc"}"#)?),
                detail: json(r#"{"type": "file", "url": "https://made.example/a.pdf"}"#)?,
                cost: Value::Null,
                what: Vec::new(),
            };
            dups.changed.rows.insert("1".to_owned(), vec![rewrite]);
            let data = json(r#"{"events": []}"#)?;
            let file = a_file(&d);
            let stored_at = |url: &str| file(url).filter(|_| there);
            let found = Found {
                data: &data,
                dups: &dups,
                stored: &stored_at,
            };
            let empty = Data::Value(json(r#"{"events": []}"#)?);
            act(&d, |w, c| {
                let new = store(&d, w, c, P, new_of(&empty, Origin::Upload, "fhir"))?;
                let _ = change(&d, w, P, &new, &found)?.written;
                new.finish(&d, w, c)
            })?;
            let all = Value::Object(dumped(&d)?);
            let url = of(of(&list(of(&all, "events"))[0], "detail"), "url").clone();
            let documents = list(of(&all, "documents"));
            if there {
                assert!(
                    text(&url).starts_with("api/profiles/1/documents/"),
                    "{name}"
                );
                assert_eq!(documents.len(), 1, "{name}");
                assert_eq!(of(&documents[0], "import_id"), &int(2), "{name}");
            } else {
                assert_eq!(url, Value::Null, "{name}");
                assert!(documents.is_empty(), "{name}");
            }
        }
    }
    Ok(())
}

/// A list's many entries are written with their import's list opened and written once
#[test]
fn many_entries_of_one_list_are_written_in_the_time_their_number_takes() -> Made<()> {
    const ENTRIES: usize = 4000;
    let d = desk("entries")?;
    let listed = |name: &str| -> Vec<String> {
        (0..ENTRIES)
            .map(|n| format!(r#"{{"key": "k{n}", "name": "{name} {n}"}}"#))
            .collect()
    };
    stored_one(
        &d,
        &upload(&format!(
            r#"{{"problems": [{}]}}"#,
            listed("Made").join(",")
        ))?,
    )?;
    let mut dups = Dups::default();
    for (n, entry) in listed("New").iter().enumerate() {
        let entry = Entry {
            import: 1,
            key: format!("k{n}"),
            entry: json(entry)?,
            what: Vec::new(),
        };
        dups.changed
            .entries
            .insert(("problems".to_owned(), n), entry);
    }
    let all = (0..ENTRIES).collect();
    dups.changed.meta.insert("problems".to_owned(), all);
    let began = Instant::now();
    let done = changes(&d, &json(r#"{"events": []}"#)?, &dups, &Value::Null, true)?;
    // well under a second; each entry opening and writing the whole list took most of a minute
    assert!(began.elapsed() < Duration::from_secs(20));
    assert_eq!(done.get("changed"), Some(&int(i64::try_from(ENTRIES)?)));
    let row = stored(&d, |r| imports::get(r, P, 1))?.ok_or("the import")?;
    let meta = row.meta.ok_or("its lists")?;
    let store::sealed::Kept(meta) = stored(&d, |r| Ok(r.open(&meta)))?.map_err(|_| "unread")?;
    let problems = list(of(&meta, "problems"));
    assert_eq!(problems.len(), ENTRIES);
    assert_eq!(
        of(&problems[ENTRIES - 1], "name"),
        &Value::Str("New 3999".to_owned())
    );
    Ok(())
}

/// What an import of `data` is refused with, nothing of it saved
fn refusal(d: &Desk, data: &Data) -> Made<String> {
    let before = held(d)?.tables;
    let said = words(stored_one(d, data))?;
    assert_eq!(held(d)?.tables, before, "{said}");
    Ok(said)
}

/// `rules` corrections restored inside a write, as an export's are, that change nothing
fn restored(w: &store::tx::Write<'_>, rules: usize) -> Result<(), ActionError> {
    let value = store::sealed::Kept(
        json(
            r#"{"title": "made visit", "source": "upload|fhir", "k": "procedure", "from": "none"}"#,
        )
        .map_err(|_| ActionError::Unreadable)?,
    );
    let target = String::from("made");
    for _ in 0..rules {
        let new = edits::New {
            id: None,
            target: "event",
            target_key: &target,
            action: "kind_rule",
            other: None,
            other_key: None,
            value: Some(&value),
            created_by: None,
            at: AT,
        };
        edits::insert(w, P, &new)?;
    }
    Ok(())
}

/// `n` listings of one medication, each of a day and a strength of its own
fn medications(n: usize) -> Made<Data> {
    let events: Vec<String> = (1..=n)
        .map(|i| {
            let (year, month, day) = (1990 + i / 336, 1 + i / 28 % 12, 1 + i % 28);
            format!(
                r#"{{"id": {i}, "t": "{year}-{month:02}-{day:02}", "k": "med", "title": "Madeofin 5 mg {i} units"}}"#
            )
        })
        .collect();
    upload(&format!(r#"{{"events": [{}]}}"#, events.join(",")))
}

/// Comparing strengths grows with the square of one medication's listings, with or without a correction
#[test]
fn medications_past_what_can_be_compared_are_refused_at_the_import() -> Made<()> {
    let data = medications(10_500)?;
    for corrections in [0, 1] {
        let d = desk("medications")?;
        many_corrections(&d, corrections)?;
        assert_eq!(
            refusal(&d, &data)?,
            "With this import there would be more medication strengths than can be compared, so nothing was added.",
            "{corrections}"
        );
    }
    Ok(())
}

#[test]
fn results_of_one_day_past_what_can_be_compared_are_refused_at_the_import() -> Made<()> {
    let series = |name: &str, value: u8| {
        format!(
            r#"{{"name": "{name}", "loinc": "1-1", "unit": "mg/dL",
                "pts": [["2026-01-04", {value}, null, null, "", "{value}", ""]]}}"#
        )
    };
    let d = desk("one-day")?;
    stored_one(
        &d,
        &upload(&format!(r#"{{"labs": [{}]}}"#, series("Madeium", 5)))?,
    )?;
    let many: Vec<String> = (1..=2100)
        .map(|i| series(&format!("Madeium {i}"), 7))
        .collect();
    let data = upload(&format!(r#"{{"labs": [{}]}}"#, many.join(",")))?;
    assert_eq!(
        refusal(&d, &data)?,
        "With this import there would be more results of one test on one day than can be compared, so nothing was \
         added."
    );
    Ok(())
}

/// A correction looks at every id of every list it may be of
#[test]
fn lists_too_long_for_a_correction_are_refused_at_the_import() -> Made<()> {
    const EACH: usize = 2100;
    let d = desk("lists")?;
    let value = store::sealed::Kept(json(r#"{"holds": ["made"]}"#)?);
    let key = String::from("x:day");
    write(&d, |w| {
        let new = edits::New {
            id: None,
            target: "event",
            target_key: &key,
            action: "hide",
            other: None,
            other_key: None,
            value: Some(&value),
            created_by: None,
            at: AT,
        };
        edits::insert(w, P, &new)
    })?;
    let ids: Vec<String> = (1..=EACH).map(|i| i.to_string()).collect();
    let ids = ids.join(",");
    let mut events: Vec<String> = (1..=EACH)
        .map(|i| format!(r#"{{"id": {i}, "t": "2026-01-04", "k": "labitem", "title": "Made"}}"#))
        .collect();
    let mut details = Vec::new();
    for i in EACH + 1..=2 * EACH {
        events.push(format!(
            r#"{{"id": {i}, "t": "2026-01-04", "k": "lab", "title": "Made day", "key": "x:day"}}"#
        ));
        details.push(format!(r#""{i}": {{"type": "lab", "ids": [{ids}]}}"#));
    }
    let data = upload(&format!(
        r#"{{"events": [{}], "details": {{{}}}}}"#,
        events.join(","),
        details.join(",")
    ))?;
    assert_eq!(refusal(&d, &data)?, PAST);
    Ok(())
}

/// A list of one-digit numbers builds many times its length, the most just past a power of two, where the list that
/// grows is there twice over
#[test]
fn a_short_text_that_builds_more_than_a_load_is_refused_at_the_import() -> Made<()> {
    const ZEROS: usize = 1_060_000;
    let mut d = desk("dense")?;
    d.most_built = ZEROS * size_of::<Value>() * 2;
    let zeros = vec!["0"; ZEROS].join(",");
    let data = upload(&format!(r#"{{"events": [], "made": [{zeros}]}}"#))?;
    assert_eq!(
        refusal(&d, &data)?,
        "With this import the profile's records would be too large to read, so nothing was added."
    );
    Ok(())
}

/// 60,000 results, and 500 medications on top of them: neither has the records put together
#[test]
fn an_ordinary_import_does_not_have_the_records_put_together() -> Made<()> {
    let d = desk("ordinary")?;
    for (data, medications) in [(spreadsheet(60_000)?, 0), (medications(500)?, 500)] {
        let (before, after, counted, day) = act(&d, |w, c| {
            let asked = fit_already(&d, w, c, P)?;
            let before = asked.together;
            let new = New {
                before: Before::Asked(asked),
                ..new_of(&data, Origin::Upload, "fhir")
            };
            let stored = store(&d, w, c, P, new)?;
            let made = stored.made.borrow();
            let after = fit(&d, w, c, P, &made)?;
            let found = (before, after, made.medications, made.most_on_a_day);
            std::mem::drop(made);
            stored.finish(&d, w, c)?;
            Ok(found)
        })?;
        assert_eq!((before, after, counted), (false, false, medications));
        assert!(day < 200, "{day}");
    }
    Ok(())
}

#[test]
fn what_makes_work_of_an_import_is_counted() -> Made<()> {
    let d = desk("counted")?;
    let data = upload(
        r#"{"events": [{"id": 1, "k": "med"}, {"id": 2, "k": "rx"}, {"id": 3, "k": "visit"}, {"id": 4, "k": "lab"}],
            "details": {"4": {"type": "lab", "ids": [1, 2, 3, 3, 99]}},
            "labs": [{"name": "Madeium", "pts": [["2026-01-04", 1], ["2026-01-04T23:00:00-05:00", 2]]},
                     {"name": "Otherium", "pts": [["2026-01-05T08:00:00", 3], ["2026-01-07", 3]]}]}"#,
    )?;
    let day = |counts: &Counts, day: &str| counts.days.get(day).copied().unwrap_or(0);
    act(&d, |w, c| {
        let stored = store(&d, w, c, P, new_of(&data, Origin::Upload, "fhir"))?;
        {
            let made = stored.made.borrow();
            assert_eq!((made.medications, made.listed), (2, 3));
            // a time with an offset is compared on both of its days
            assert_eq!(day(&made, "2026-01-04"), 2);
            assert_eq!(day(&made, "2026-01-05"), 2);
            assert_eq!(made.most_on_a_day, 2);
        }
        stored.finish(&d, w, c)
    })?;
    // what is written over earlier records is the import's too
    let (data, mut dups) = renamed()?;
    for rewrite in dups.changed.rows.values_mut().flatten() {
        rewrite.detail = json(r#"{"type": "lab", "ids": [1, 2]}"#)?;
    }
    let file = a_file(&d);
    let found = Found {
        data: &data,
        dups: &dups,
        stored: &file,
    };
    let mut again = Dups::default();
    let at = Update {
        result: 1,
        event: 1,
        row: 0,
        at: None,
    };
    again.updates.entry(0).or_default().insert(0, vec![at]);
    let sent = json(r#"{"events": [], "labs": [{"pts": [["2026-02-01", 9]]}]}"#)?;
    let updated = Found {
        data: &sent,
        dups: &again,
        stored: &file,
    };
    let empty = Data::Value(json(r#"{"events": []}"#)?);
    act(&d, |w, c| {
        let stored = store(&d, w, c, P, new_of(&empty, Origin::Upload, "fhir"))?;
        let done = change(&d, w, P, &stored, &found)?;
        update(&d, w, P, &stored, &updated, true)?;
        moved(w, P, &done, &Object::new())?;
        {
            let made = stored.made.borrow();
            assert_eq!((made.medications, made.listed), (1, 2));
            assert_eq!((day(&made, "2026-02-01"), made.most_on_a_day), (1, 1));
        }
        stored.finish(&d, w, c)
    })?;
    Ok(())
}

/// Two results agree where their time, value, value as reported, unit and name do, the name as the records chart it
#[test]
fn the_results_of_an_import_that_agree_are_counted_in_pairs() -> Made<()> {
    let d = desk("pairs")?;
    let data = upload(
        r#"{"labs": [
            {"name": "ALT", "unit": "U/L", "pts": [["2026-01-04", 5], ["2026-01-04", 5.0], ["2026-01-04", "5"],
                ["2026-01-05", 5], ["2026-01-04", 6], ["2026-01-04", 5, null, null, "", "five"],
                ["2026-01-04", 5, null, null, "", " five "], ["2026-01-04", 5, null, null, "", "six"], ["2026-01-06", 0], ["2026-01-06", -0.0],
                ["2026-01-07 one", 1], ["2026-01-07 two", 1], ["2026-01-08", 2, null, null, "", 2],
                ["2026-01-08", 2, null, null, "", "2"]]},
            {"name": " Sgpt ", "unit": "U/L", "key": "name:sgpt", "pts": [["2026-01-04", 5]]},
            {"name": "ALT", "unit": "IU", "pts": [["2026-01-04", 5]]},
            {"name": "AST", "unit": "U/L", "pts": [["2026-01-04", 5]]}]}"#,
    )?;
    act(&d, |w, c| {
        let stored = store(&d, w, c, P, new_of(&data, Origin::Upload, "fhir"))?;
        // four that agree are six pairs, and each two of the others one: a time and a value as the records read them
        assert_eq!(stored.made.borrow().pairs, 10);
        stored.finish(&d, w, c)
    })?;
    // what is written over earlier results is the import's too
    let file = a_file(&d);
    let at = |result| Update {
        result,
        event: 1,
        row: 0,
        at: None,
    };
    write(&d, |w| {
        let new = events::New {
            id: None,
            import_id: 1,
            body: &store::sealed::Kept(Value::Object(Object::new())),
            detail: None,
            cost: None,
            cost_seq: None,
            key_hash: None,
        };
        events::insert(w, P, &new)
    })?;
    let mut dups = Dups::default();
    dups.updates
        .entry(0)
        .or_default()
        .insert(0, vec![at(1), at(2), at(3)]);
    let sent = json(
        r#"{"events": [], "labs": [{"name": "ALT", "unit": "U/L", "pts": [["2026-02-01", 9]]}]}"#,
    )?;
    let found = Found {
        data: &sent,
        dups: &dups,
        stored: &file,
    };
    let empty = Data::Value(json(r#"{"events": []}"#)?);
    act(&d, |w, c| {
        let stored = store(&d, w, c, P, new_of(&empty, Origin::Upload, "fhir"))?;
        update(&d, w, P, &stored, &found, true)?;
        assert_eq!(stored.made.borrow().pairs, 3);
        stored.finish(&d, w, c)
    })?;
    Ok(())
}

/// Copies of one result are compared with each other over all the days they are on, once an answer says that two
/// results aren't one
#[test]
fn copies_past_what_can_be_compared_are_refused_at_the_import() -> Made<()> {
    let d = desk("copies")?;
    let key = String::from("made");
    write(&d, |w| {
        let new = same_results::New {
            id: None,
            pair: "made",
            a_key: &key,
            b_key: &key,
            same: 0,
            value: None,
            created_by: None,
            at: AT,
        };
        same_results::insert(w, P, &new)
    })?;
    // under a thousand of them on any one day, and not one pair twice over
    let pts: Vec<String> = (1..=10)
        .map(|day| format!(r#"["2026-01-{day:02}", 5, null, null, "", "5", ""]"#))
        .collect();
    let pts = pts.join(",");
    let series: Vec<String> = (1..=999)
        .map(|i| {
            format!(r#"{{"name": "Madeium", "unit": "mg/dL", "key": "name:{i}", "pts": [{pts}]}}"#)
        })
        .collect();
    let data = upload(&format!(r#"{{"labs": [{}]}}"#, series.join(",")))?;
    assert_eq!(
        refusal(&d, &data)?,
        "With this import there would be more results of one test on one day than can be compared, so nothing was \
         added."
    );
    Ok(())
}

/// What an import keeps of the records it changed is read with them, and grows each time they are sent again
#[test]
fn what_is_kept_of_changed_records_counts_against_what_a_load_builds() -> Made<()> {
    const ZEROS: usize = 100_000;
    let mut d = desk("sent-again")?;
    d.most_built = ZEROS * size_of::<Value>() * 4;
    let zeros = vec!["0"; ZEROS].join(",");
    let detail = format!(r#"{{"type": "visit", "made": [{zeros}]}}"#);
    stored_one(
        &d,
        &upload(&format!(
            r#"{{"events": [{{"id": 1, "k": "visit"}}], "details": {{"1": {detail}}}}}"#
        ))?,
    )?;
    let mut dups = Dups::default();
    dups.changed.events.insert("1".to_owned());
    dups.changed.rows.insert(
        "1".to_owned(),
        vec![Rewrite {
            id: 1,
            body: map(&json(r#"{"k": "visit"}"#)?),
            detail: json(&detail)?,
            cost: Value::Null,
            what: Vec::new(),
        }],
    );
    let data = json(r#"{"events": []}"#)?;
    let file = a_file(&d);
    let found = Found {
        data: &data,
        dups: &dups,
        stored: &file,
    };
    let empty = Data::Value(json(r#"{"events": []}"#)?);
    let again = || {
        act(&d, |w, c| {
            let stored = store(&d, w, c, P, new_of(&empty, Origin::Upload, "fhir"))?;
            let done = change(&d, w, P, &stored, &found)?;
            moved(w, P, &done, &Object::new())?;
            Ok(stored.finish(&d, w, c)?.import)
        })
    };
    again()?;
    assert!(as_person(|c| d.records(c, P))?.is_some());
    let before = held(&d)?.tables;
    assert_eq!(
        words(again())?,
        "With this import the profile's records would be too large to read, so nothing was added."
    );
    assert_eq!(held(&d)?.tables, before);
    assert!(as_person(|c| d.records(c, P))?.is_some());
    Ok(())
}

/// A write that ends well without its import's last step saves nothing
#[test]
fn an_import_that_is_not_finished_is_not_saved() -> Made<()> {
    let d = desk("unfinished")?;
    let data = upload(PLANTED)?;
    let before = held(&d)?.tables;
    let kept = act(&d, |w, c| {
        let _stored = store(&d, w, c, P, new_of(&data, Origin::Upload, "fhir"))?;
        Ok(())
    });
    assert!(matches!(kept, Err(ActionError::Store(_))), "{kept:?}");
    assert_eq!(held(&d)?.tables, before);
    // one of two finished
    let kept = act(&d, |w, c| {
        let first = store(&d, w, c, P, new_of(&data, Origin::Upload, "fhir"))?;
        let _second = store(&d, w, c, P, new_of(&data, Origin::Upload, "fhir"))?;
        first.finish(&d, w, c)
    });
    assert!(matches!(kept, Err(ActionError::Store(_))));
    assert_eq!(held(&d)?.tables, before);
    Ok(())
}

#[test]
fn an_error_before_the_finish_that_is_swallowed_saves_nothing() -> Made<()> {
    let d = desk("swallowed")?;
    stored_one(
        &d,
        &upload(r#"{"events": [{"id": 1, "k": "med", "title": "Madeofin"}]}"#)?,
    )?;
    let before = held(&d)?.tables;
    let (data, dups) = renamed()?;
    let file = a_file(&d);
    let found = Found {
        data: &data,
        dups: &dups,
        stored: &file,
    };
    // a file type that is no text
    let mut odd = Dups::default();
    odd.changed.events.insert("1".to_owned());
    odd.changed.rows.insert(
        "1".to_owned(),
        vec![Rewrite {
            id: 1,
            body: map(&json(r#"{"k": "med", "title": "Madeofin"}"#)?),
            detail: json(r#"{"type": "file", "url": "a.pdf", "ext": 7}"#)?,
            cost: Value::Null,
            what: Vec::new(),
        }],
    );
    let unwritten = Found {
        data: &data,
        dups: &odd,
        stored: &file,
    };
    // a result the upload doesn't hold
    let mut none = Dups::default();
    let at = Update {
        result: 1,
        event: 1,
        row: 0,
        at: None,
    };
    none.updates.entry(9).or_default().insert(0, vec![at]);
    let unsent = Found {
        data: &data,
        dups: &none,
        stored: &file,
    };
    let other = profile(&d, "Another")?;
    let before_other = held(&d)?.tables;
    assert_ne!(before, before_other);
    let empty = Data::Value(json(r#"{"events": []}"#)?);
    for step in ["change", "update", "moved"] {
        let kept = act(&d, |w, c| {
            let stored = store(&d, w, c, P, new_of(&empty, Origin::Upload, "fhir"))?;
            let failed = match step {
                "change" => change(&d, w, P, &stored, &unwritten).is_err(),
                "update" => update(&d, w, P, &stored, &unsent, true).is_err(),
                _ => {
                    let done = change(&d, w, P, &stored, &found)?;
                    let failed = moved(w, other, &done, &Object::new()).is_err();
                    moved(w, P, &done, &Object::new())?;
                    failed
                }
            };
            assert!(failed, "{step}");
            stored.finish(&d, w, c)
        });
        assert!(matches!(kept, Err(ActionError::Store(_))), "{step}");
        assert_eq!(held(&d)?.tables, before_other, "{step}");
    }
    // and of the documents of an import not yet stored
    let mut details = map(&json(
        r#"{"1": {"type": "file", "url": "a.pdf"}, "2": {"type": "file", "url": "a.pdf", "ext": 7}}"#,
    )?);
    let kept = act(&d, |w, _| {
        Ok(index(&d, w, P, &mut details, &file, &mut Known::new()).is_err())
    });
    assert!(matches!(kept, Err(ActionError::Store(_))), "{kept:?}");
    assert_eq!(held(&d)?.tables, before_other);
    Ok(())
}

#[test]
fn a_rename_that_is_not_followed_up_is_not_saved() -> Made<()> {
    let d = desk("unfollowed")?;
    stored_one(
        &d,
        &upload(r#"{"events": [{"id": 1, "k": "med", "title": "Madeofin"}]}"#)?,
    )?;
    let before = held(&d)?.tables;
    let (data, dups) = renamed()?;
    let file = a_file(&d);
    let found = Found {
        data: &data,
        dups: &dups,
        stored: &file,
    };
    let empty = Data::Value(json(r#"{"events": []}"#)?);
    let kept = act(&d, |w, c| {
        let stored = store(&d, w, c, P, new_of(&empty, Origin::Upload, "fhir"))?;
        let _done = change(&d, w, P, &stored, &found)?;
        stored.finish(&d, w, c)
    });
    assert!(matches!(kept, Err(ActionError::Store(_))));
    assert_eq!(held(&d)?.tables, before);
    Ok(())
}

/// A change that renames nothing, made after one that does, leaves that one still to be followed up
#[test]
fn a_rename_before_another_change_is_still_to_be_followed_up() -> Made<()> {
    let d = desk("renamed-first")?;
    stored_one(
        &d,
        &upload(
            r#"{"events": [{"id": 1, "k": "med", "title": "Madeofin"}, {"id": 2, "k": "med", "title": "Keptin"}]}"#,
        )?,
    )?;
    let before = held(&d)?.tables;
    let (data, mut dups) = renamed()?;
    dups.changed.events.insert("2".to_owned());
    dups.changed.rows.insert(
        "2".to_owned(),
        vec![Rewrite {
            id: 2,
            body: map(&json(r#"{"k": "med", "title": "Keptin", "note": "made"}"#)?),
            detail: Value::Null,
            cost: Value::Null,
            what: Vec::new(),
        }],
    );
    let file = a_file(&d);
    let found = Found {
        data: &data,
        dups: &dups,
        stored: &file,
    };
    let empty = Data::Value(json(r#"{"events": []}"#)?);
    let kept = act(&d, |w, c| {
        let stored = store(&d, w, c, P, new_of(&empty, Origin::Upload, "fhir"))?;
        let done = change(&d, w, P, &stored, &found)?;
        assert_eq!(done.written, 2);
        stored.finish(&d, w, c)
    });
    assert!(matches!(kept, Err(ActionError::Store(_))));
    assert_eq!(held(&d)?.tables, before);
    Ok(())
}

#[test]
fn what_was_made_ready_for_one_profile_is_refused_for_another() -> Made<()> {
    let d = desk("profiles")?;
    stored_one(
        &d,
        &upload(r#"{"events": [{"id": 1, "k": "med", "title": "Madeofin"}]}"#)?,
    )?;
    let other = profile(&d, "Another")?;
    let before = held(&d)?.tables;
    let data = upload(r#"{"events": []}"#)?;
    let (changed, dups) = renamed()?;
    let file = a_file(&d);
    let found = Found {
        data: &changed,
        dups: &dups,
        stored: &file,
    };
    // documents, and an answer that the records were asked about
    let mut failed = false;
    let kept = act(&d, |w, c| {
        let mut details = map(&json(r#"{"1": {"type": "file", "url": "a.pdf"}}"#)
            .map_err(|_| ActionError::Unreadable)?);
        let made = index(&d, w, P, &mut details, &file, &mut Known::new())?;
        let new = New {
            documents: made,
            ..new_of(&data, Origin::Upload, "fhir")
        };
        failed = store(&d, w, c, other, new).is_err();
        Ok(())
    });
    assert!(failed);
    assert!(matches!(kept, Err(ActionError::Store(_))), "{kept:?}");
    let mut failed = false;
    let kept = act(&d, |w, c| {
        let new = New {
            documents: Indexed::none(other),
            before: Before::Asked(fit_already(&d, w, c, P)?),
            ..new_of(&data, Origin::Upload, "fhir")
        };
        failed = store(&d, w, c, other, new).is_err();
        Ok(())
    });
    assert!(failed);
    assert!(matches!(kept, Err(ActionError::Store(_))), "{kept:?}");
    // an import that is stored
    for step in ["change", "update"] {
        let mut failed = false;
        let kept = act(&d, |w, c| {
            let stored = store(&d, w, c, P, new_of(&data, Origin::Upload, "fhir"))?;
            failed = match step {
                "change" => change(&d, w, other, &stored, &found).is_err(),
                _ => update(&d, w, other, &stored, &found, true).is_err(),
            };
            stored.finish(&d, w, c)
        });
        assert!(failed, "{step}");
        assert!(matches!(kept, Err(ActionError::Store(_))), "{step}");
    }
    assert_eq!(held(&d)?.tables, before);
    Ok(())
}

/// A records file kept before the tables links the profile's documents by their addresses already
#[test]
fn records_that_hold_the_profile_s_own_addresses_keep_them() -> Made<()> {
    let d = desk("own-addresses")?;
    let other = profile(&d, "Another")?;
    write(&d, |w| {
        for (of, id, path, ext) in [
            (P, "plain", "/made/a.pdf", "pdf"),
            (P, "page", "/made/a page.htm", "htm"),
            (other, "theirs", "/made/b.pdf", "pdf"),
        ] {
            let new = documents::New {
                id,
                path: &path.to_owned(),
                ext,
                import_id: None,
                sha: None,
                rules_run: 0,
            };
            documents::insert(w, of, &new)?;
        }
        Ok(())
    })?;
    let urls = [
        "api/profiles/1/documents/plain#page=2",
        "api/profiles/1/documents/page/a%20page.htm",
        "api/profiles/1/documents/page",
        "api/profiles/1/documents/theirs",
        "api/profiles/2/documents/theirs",
        "api/profiles/1/documents/none",
        "a.pdf",
    ];
    let events: Vec<String> = (1..=urls.len())
        .map(|i| format!(r#"{{"id": {i}}}"#))
        .collect();
    let details: Vec<String> = urls
        .iter()
        .enumerate()
        .map(|(i, url)| format!(r#""{}": {{"type": "file", "url": "{url}"}}"#, i + 1))
        .collect();
    let data = upload(&format!(
        r#"{{"events": [{}], "details": {{{}}}}}"#,
        events.join(","),
        details.join(",")
    ))?;
    let iid = act(&d, |w, c| {
        let new = New {
            documents: Indexed::already(w, P)?,
            ..new_of(&data, Origin::Dataset, "fhir")
        };
        Ok(store(&d, w, c, P, new)?.finish(&d, w, c)?.import)
    })?;
    let all = Value::Object(dumped(&d)?);
    let kept: Vec<&str> = list(of(&all, "events"))
        .iter()
        .map(|row| text(of(of(row, "detail"), "url")))
        .collect();
    assert_eq!(kept, [urls[0], urls[1], "", "", "", "", ""]);
    let rows = held(&d)?.tables.remove("documents").unwrap_or_default();
    let imports: BTreeMap<&str, Value> = rows
        .iter()
        .map(|row| (text(of(row, "id")), of(row, "import_id").clone()))
        .collect();
    assert_eq!(
        imports,
        BTreeMap::from([
            ("page", int(iid)),
            ("plain", int(iid)),
            ("theirs", Value::Null)
        ])
    );
    // one that has its import keeps it
    let empty = upload(r#"{"events": []}"#)?;
    act(&d, |w, c| {
        let made = Indexed::already(w, P)?;
        assert!(made.docs.is_empty());
        let new = New {
            documents: made,
            ..new_of(&empty, Origin::Dataset, "fhir")
        };
        store(&d, w, c, P, new)?.finish(&d, w, c)
    })?;
    Ok(())
}

/// A page whose stored path doesn't open has no address to keep, and the other documents have theirs
#[test]
fn a_page_whose_path_does_not_open_is_left_without_its_address() -> Made<()> {
    let d = desk("unopened-path")?;
    write(&d, |w| {
        for (id, path, ext) in [
            ("lost", "/made/b.htm", "htm"),
            ("page", "/made/a.htm", "htm"),
            ("plain", "/made/c.pdf", "pdf"),
        ] {
            let new = documents::New {
                id,
                path: &path.to_owned(),
                ext,
                import_id: None,
                sha: None,
                rules_run: 0,
            };
            documents::insert(w, P, &new)?;
        }
        Ok(())
    })?;
    let unsealed = raw::Change::Update {
        table: "documents".to_owned(),
        key: vec![("id".to_owned(), raw::Cell::Text("lost".to_owned()))],
        cells: vec![("path".to_owned(), raw::Cell::Text("made".to_owned()))],
    };
    raw::change(d.store(), &[unsealed])?;
    let made = act(&d, |w, _| Indexed::already(w, P))?;
    // the document is the import's still
    assert_eq!(made.docs, ["lost", "page", "plain"]);
    let mut addresses: Vec<&str> = made.addresses.iter().map(String::as_str).collect();
    addresses.sort_unstable();
    assert_eq!(
        addresses,
        [
            "api/profiles/1/documents/page/a.htm",
            "api/profiles/1/documents/plain"
        ]
    );
    Ok(())
}

#[test]
fn a_file_described_again_as_it_was_first_has_that_type() -> Made<()> {
    let d = desk("described")?;
    let file = a_file(&d);
    let detail = |ext: &str| format!(r#"{{"type": "file", "url": "a", "ext": "{ext}"}}"#);
    let mut details = map(&json(&format!(
        r#"{{"1": {}, "2": {}, "3": {}}}"#,
        detail("pdf"),
        detail("html"),
        detail("pdf")
    ))?);
    let _made = act(&d, |w, _| {
        index(&d, w, P, &mut details, &file, &mut Known::new())
    })?;
    let rows = held(&d)?.tables.remove("documents").unwrap_or_default();
    let exts: Vec<&str> = rows.iter().map(|row| text(of(row, "ext"))).collect();
    assert_eq!(exts, ["pdf"]);
    Ok(())
}

/// An import that replaces others is not refused for what those hold
#[test]
fn records_past_a_limit_are_repaired_by_loading_over_them() -> Made<()> {
    let d = desk("repaired")?;
    let old = stored_one(&d, &visits(2001)?)?;
    many_corrections(&d, 2001)?;
    assert!(as_person(|c| d.records(c, P)).is_err());
    let data = visits(1)?;
    act(&d, |w, c| {
        let new = New {
            before: Before::Replaces,
            ..new_of(&data, Origin::Dataset, "fhir")
        };
        let stored = store(&d, w, c, P, new)?;
        drop(w, P, &[old])?;
        stored.finish(&d, w, c)
    })?;
    assert!(as_person(|c| d.records(c, P))?.is_some());
    Ok(())
}

/// A caller that restores corrections asks first, so that what it brought is not said to have been there
#[test]
fn a_caller_that_asked_before_restoring_is_not_asked_again() -> Made<()> {
    let d = desk("restored")?;
    stored_one(&d, &visits(2001)?)?;
    let before = held(&d)?.tables;
    let data = upload(r#"{"events": []}"#)?;
    let refused = act(&d, |w, c| {
        let asked = fit_already(&d, w, c, P)?;
        restored(w, 2001)?;
        let new = New {
            before: Before::Asked(asked),
            ..new_of(&data, Origin::Upload, "sanguity")
        };
        Ok(store(&d, w, c, P, new)?.finish(&d, w, c)?.import)
    });
    assert_eq!(words(refused)?, PAST);
    assert_eq!(held(&d)?.tables, before);
    Ok(())
}

#[test]
fn a_start_up_load_leaves_out_what_is_no_record_and_counts_it() -> Made<()> {
    let data = upload(
        r#"{"events": [{"id": 1, "k": "visit"}, 7, "a", {"id": 2, "k": "visit"}],
            "labs": ["a", {"name": "Madeium", "pts": {"a": 1}}, {"name": "Otherium", "pts": "ab"},
                     {"name": "Thirdium", "pts": [["2026-01-04", 1]]}, {"name": "Fourthium", "pts": {}}]}"#,
    )?;
    let loaded = |d: &Desk, data: &Data, malformed| {
        act(d, |w, c| {
            let new = New {
                malformed,
                ..new_of(data, Origin::Dataset, "fhir")
            };
            store(d, w, c, P, new)?.finish(d, w, c)
        })
    };
    let d = desk("left-out")?;
    assert!(loaded(&d, &data, Malformed::Refuse).is_err());
    let Finished { import, left_out } = loaded(&d, &data, Malformed::LeaveOut)?;
    // two events, a series, and the results of two more
    assert_eq!((import, left_out), (1, 5));
    let all = dumped(&d)?;
    let many = |table: &str| all.get(table).map_or(0, |rows| list(rows).len());
    assert_eq!((many("events"), many("series"), many("results")), (2, 4, 1));
    // what is refused there too, as it was by the server's own load
    for refused in [
        r#"{"events": {"a": 1}}"#,
        r#"{"events": [], "labs": 7}"#,
        r#"{"events": [], "costs": "a"}"#,
        r#"{"events": [], "details": [1]}"#,
        r#"{"events": [], "labs": [{"name": "Madeium", "pts": 7}]}"#,
        r#"[]"#,
    ] {
        let said = loaded(&d, &upload(refused)?, Malformed::LeaveOut);
        assert!(said.is_err(), "{refused}");
    }
    Ok(())
}

/// A series' body is opened once for all of its results, each update of which follows a correction of its date
#[test]
fn each_series_is_opened_once_however_many_of_its_results_are_followed() -> Made<()> {
    let d = desk("series-once")?;
    stored_one(
        &d,
        &upload(
            r#"{"labs": [{"name": "Madeium", "unit": "mg/dL", "pts": [["2026-01-04", 1], ["2026-01-05", 2],
                ["2026-01-06", 3]]}, {"name": "Otherium", "pts": [["2026-01-04", 4]]},
                {"name": "Thirdium", "pts": [["2026-01-07", 7]]}]}"#,
        )?,
    )?;
    // the correction of the first result, which its series is named in, having no key of its own
    let series = json(r#"{"name": "Madeium", "unit": "mg/dL"}"#)?;
    let key_of = |point: &str| -> Made<String> { Ok(point_key(&series, &json(point)?)?) };
    let old = key_of(r#"["2026-01-04", 1]"#)?;
    let new_key = key_of(r#"["2026-01-04", 9]"#)?;
    let target = edit_target(&pepper(), &old);
    let value = store::sealed::Kept(json(r#"{"was": {}}"#)?);
    write(&d, |w| {
        let new = edits::New {
            id: None,
            target: &target,
            target_key: &old,
            action: "result_day",
            other: None,
            other_key: None,
            value: Some(&value),
            created_by: None,
            at: AT,
        };
        edits::insert(w, P, &new)
    })?;
    let opened = act(&d, |w, _| {
        let mut dated = Dated::of(w, P)?;
        for result in 1..=4 {
            let now = Value::Array(vec![
                Value::Str("2026-01-04".to_owned()),
                Value::Int(Int::Small(9)),
            ]);
            dated.follow(&d, w, P, result, &now)?;
        }
        // its time is one no correction names, so nothing is read of its series
        let unnamed = Value::Array(vec![
            Value::Str("2026-01-07".to_owned()),
            Value::Int(Int::Small(9)),
        ]);
        dated.follow(&d, w, P, 5, &unnamed)?;
        Ok(dated.opened)
    })?;
    assert_eq!(opened, 2);
    // it went with the value its source says now
    let kept = stored(&d, |r| edits::get(r, P, 1))?.ok_or("the correction")?;
    assert_eq!(kept.target, edit_target(&pepper(), &new_key));
    Ok(())
}
