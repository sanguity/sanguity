//! A backup's list of what it holds and its seal, and what a database says is to be in it

use std::borrow::Cow;
use std::collections::{BTreeMap, BTreeSet};
use std::ffi::OsStr;
use std::fs;
use std::path::{Component, Path, PathBuf};

use pycompat::json::{self, Int, Object, Style, Value};
use rusqlite::Connection;
use rusqlite::types::Value as Cell;
use sha2::{Digest, Sha256};
use vault::error::VaultError;
use vault::key::Keyring;
use vault::seal::open_field;

use crate::backup::Lacks;
use crate::backup::check::Misnamed;
use crate::backup::names::{CONTENTS, is_slot};
use crate::backup::read;
use crate::error::StoreError;
use crate::files::{Folder, Name};
use crate::sealed::{Place, Sealed};

/// `json.dumps(x, separators=(",", ":"), sort_keys=True)`: what is digested, and what is sealed
const COMPACT: Style = Style {
    ascii: true,
    sort_keys: true,
    compact: true,
};

/// What an archive's manifest says it holds (`backup.FORMAT`)
pub(crate) const FORMAT: i64 = 1;

/// A file that is in the archive
pub(crate) struct Done {
    /// Its place among the archive's members
    pub(crate) order: u32,
    pub(crate) digest: [u8; 32],
    /// When it was changed, in nanoseconds: said of the build's files alone
    pub(crate) time: u64,
}

/// The files of a backup being made by name, each held once: none for one still to be read
pub(crate) type Names = BTreeMap<String, Option<Done>>;

/// The members of a manifest that name the files. A head has them in their place with no value, and they are written
/// from the names, so that no second copy of those is made
const FILES: &str = "files";
const TIMES: &str = "times";

/// The files in the manifest's table `key`, by name
fn table<'n>(key: &str, names: &'n Names) -> impl Iterator<Item = (&'n str, &'n Done)> {
    let times = key == TIMES;
    names
        .iter()
        .filter_map(|(name, done)| Some((name.as_str(), done.as_ref()?)))
        .filter(move |(name, _)| !times || name.starts_with("build/"))
}

/// What the table `key` says of a file, as JSON writes it
fn said(key: &str, done: &Done) -> String {
    match key {
        FILES => format!("\"{}\"", hex(&done.digest)),
        _ => done.time.to_string(),
    }
}

/// A text as JSON writes it, in ASCII
pub(crate) fn quoted(text: &str) -> String {
    json::write(&Value::Str(text.to_owned()), COMPACT)
}

/// [`manifest_digest`] of the manifest that `head` and `names` are
pub(crate) fn digest_listing(head: &Object, names: &Names) -> String {
    hex(&listed_digest(head, names))
}

/// [`digest_listing`] as bytes
pub(crate) fn listed_digest(head: &Object, names: &Names) -> [u8; 32] {
    let mut hash = Sha256::new();
    let mut kept: Vec<_> = head
        .iter()
        .filter(|(key, _)| key.as_str() != "seal")
        .collect();
    kept.sort_unstable_by_key(|&(key, _)| key.as_str());
    hash.update("{");
    for (at, (key, item)) in kept.into_iter().enumerate() {
        if at > 0 {
            hash.update(",");
        }
        let key = key.as_str();
        text_of(&mut hash, key);
        hash.update(":");
        if key != FILES && key != TIMES {
            digest_of(&mut hash, item, &[]);
            continue;
        }
        hash.update("{");
        for (at, (name, done)) in table(key, names).enumerate() {
            if at > 0 {
                hash.update(",");
            }
            text_of(&mut hash, name);
            hash.update(":");
            hash.update(said(key, done));
        }
        hash.update("}");
    }
    hash.update("}");
    hash.finalize().into()
}

/// [`indented`] of the manifest that `head` and `names` are: the files in the order they are in the archive
pub(crate) fn indented_listing(head: &Object, names: &Names) -> String {
    let room: usize = names.keys().map(|name| name.len() + 80).sum();
    let mut out = String::with_capacity(room + 8192);
    let mut order: Vec<(&str, &Done)> = table(FILES, names).collect();
    order.sort_unstable_by_key(|(_, done)| done.order);
    out.push('{');
    for (at, (key, item)) in head.iter().enumerate() {
        if at > 0 {
            out.push(',');
        }
        let key = key.as_str();
        out.push_str("\n ");
        out.push_str(&quoted(key));
        out.push_str(": ");
        if key != FILES && key != TIMES {
            put(&mut out, item, 1);
            continue;
        }
        out.push('{');
        let files = order
            .iter()
            .filter(|(name, _)| key == FILES || name.starts_with("build/"));
        for (at, (name, done)) in files.enumerate() {
            if at > 0 {
                out.push(',');
            }
            out.push_str("\n  ");
            out.push_str(&quoted(name));
            out.push_str(": ");
            out.push_str(&said(key, done));
        }
        out.push_str("\n }");
    }
    out.push_str("\n}");
    out
}

/// SHA-256, in hex, of a manifest as it is without its seal, written the same way whatever order it was read in
/// (`backup._manifest_digest`)
pub fn manifest_digest(manifest: &Value) -> String {
    let mut hash = Sha256::new();
    digest_of(&mut hash, manifest, &["seal"]);
    hex(&hash.finalize().into())
}

/// What a manifest's mark is over: its digest without its seal and without the mark
pub(crate) fn mark_digest(manifest: &Value) -> [u8; 32] {
    let mut hash = Sha256::new();
    digest_of(&mut hash, manifest, &["seal", "mark"]);
    hash.finalize().into()
}

/// Feeds `hash` with `json.dumps(value, separators=(",", ":"), sort_keys=True)` a value at a time, without its keys
/// in `without`, and a long text a piece at a time: no second copy of the manifest, nor of its text, is made
fn digest_of(hash: &mut Sha256, value: &Value, without: &[&str]) {
    match value {
        Value::Object(all) => {
            let mut kept: Vec<_> = all
                .iter()
                .filter(|(key, _)| !without.contains(&key.as_str()))
                .collect();
            kept.sort_unstable_by_key(|&(key, _)| key.as_str());
            hash.update("{");
            for (at, (key, item)) in kept.into_iter().enumerate() {
                if at > 0 {
                    hash.update(",");
                }
                text_of(hash, key.as_str());
                hash.update(":");
                digest_of(hash, item, &[]);
            }
            hash.update("}");
        }
        Value::Array(all) => {
            hash.update("[");
            for (at, item) in all.iter().enumerate() {
                if at > 0 {
                    hash.update(",");
                }
                digest_of(hash, item, &[]);
            }
            hash.update("]");
        }
        Value::Str(text) => text_of(hash, text),
        other => hash.update(json::write(other, COMPACT)),
    }
}

/// The most of a text written at once
const PIECE: usize = 4096;

/// A text as JSON writes it, fed to `hash` in pieces
fn text_of(hash: &mut Sha256, text: &str) {
    hash.update("\"");
    let mut rest = text;
    while !rest.is_empty() {
        let mut at = rest.len().min(PIECE);
        while !rest.is_char_boundary(at) {
            at -= 1;
        }
        let (piece, more) = rest.split_at_checked(at).unwrap_or((rest, ""));
        let written = json::write(&Value::Str(piece.to_owned()), COMPACT);
        let inside = written.get(1..written.len().saturating_sub(1));
        hash.update(inside.unwrap_or_default());
        rest = more;
    }
    hash.update("\"");
}

pub(crate) fn hex(digest: &[u8; 32]) -> String {
    digest.iter().map(|byte| format!("{byte:02x}")).collect()
}

/// `text` sealed for the manifest's `part`, with the current key
pub(crate) fn sealed(part: &'static str, ring: &Keyring, text: &str) -> Result<Value, StoreError> {
    let place = Place {
        table: "manifest.json",
        column: part,
    };
    let sealed = Sealed::<String>::seal_at(place, ring.current(), &text.to_owned())?;
    let stored = sealed.stored().unwrap_or_default();
    Ok(Value::Str(stored.to_owned()))
}

pub(crate) fn number(of: u64) -> Value {
    Value::Int(Int::Small(i64::try_from(of).unwrap_or(i64::MAX)))
}

/// Each table's rows, sealed as a manifest keeps them: the plain manifest names no table
pub(crate) fn sealed_counts(
    counts: &BTreeMap<String, u64>,
    ring: &Keyring,
) -> Result<Value, StoreError> {
    let mut object = Object::new();
    for (table, rows) in counts {
        object.insert(table.clone(), number(*rows));
    }
    sealed(
        "counts",
        ring,
        &json::write(&Value::Object(object), COMPACT),
    )
}

/// `value` as `json.dumps(value, indent=1)` writes it `depth` in
fn put(out: &mut String, value: &Value, depth: usize) {
    let style = Style {
        ascii: true,
        sort_keys: false,
        compact: false,
    };
    let line = |out: &mut String, depth| {
        out.push('\n');
        out.extend(std::iter::repeat_n(' ', depth));
    };
    match value {
        Value::Object(all) if !all.is_empty() => {
            out.push('{');
            for (at, (key, item)) in all.iter().enumerate() {
                if at > 0 {
                    out.push(',');
                }
                line(out, depth + 1);
                out.push_str(&quoted(key.as_str()));
                out.push_str(": ");
                put(out, item, depth + 1);
            }
            line(out, depth);
            out.push('}');
        }
        other => out.push_str(&json::write(other, style)),
    }
}

/// The rows of every table of a database (`backup._tables`)
pub(crate) fn tables(db: &Connection) -> Result<BTreeMap<String, u64>, StoreError> {
    let mut statement = db.prepare(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'",
    )?;
    let names: Vec<String> = statement
        .query_map([], |row| row.get(0))?
        .collect::<Result<_, _>>()?;
    let mut counts = BTreeMap::new();
    for name in names {
        let quoted = name.replace('"', "\"\"");
        // a condition has the rows counted in steps, between which the time limit is asked
        let rows: i64 = db.query_row(
            &format!("SELECT COUNT(*) FROM \"{quoted}\" NOT INDEXED WHERE ?1"),
            [true],
            |row| row.get(0),
        )?;
        counts.insert(name, u64::try_from(rows).unwrap_or_default());
    }
    Ok(counts)
}

/// Each row of a query, its cells as they are stored, one at a time: a database may have very many
pub(crate) fn each_row(
    db: &Connection,
    sql: &str,
    mut take: impl FnMut(&[Cell]),
) -> Result<(), StoreError> {
    let mut statement = db.prepare(sql)?;
    let width = statement.column_count();
    let mut found = statement.query([])?;
    let mut cells = Vec::with_capacity(width);
    while let Some(row) = found.next()? {
        cells.clear();
        for at in 0..width {
            cells.push(row.get(at)?);
        }
        take(&cells);
    }
    Ok(())
}

/// What a column of JSON holds, read as 0.4.2 reads it (`json.loads(crypto.dec(v))`): text never sealed as it is, a
/// blob as text too. None where there is nothing to judge: no key opens it, or it isn't JSON. An error where it is JSON
/// that nests deeper or holds a longer number than is read here, which Sanguity never writes
fn json_of(cell: &Cell, ring: &Keyring, values: usize) -> Result<Option<Value>, ()> {
    let text = match cell {
        Cell::Text(text) => Cow::Borrowed(text.as_str()),
        Cell::Blob(bytes) => match std::str::from_utf8(bytes) {
            Ok(text) => Cow::Borrowed(text),
            Err(_) => return Ok(None),
        },
        _ => return Ok(None),
    };
    let text = match open_field(ring, &text) {
        Ok(opened) => Cow::Owned(opened),
        Err(VaultError::NotSealed) => text,
        Err(_) => return Ok(None),
    };
    if !read::parsable(&text, values) {
        return Err(());
    }
    let options = json::Options {
        max_depth: usize::MAX,
        keep_decimals: false,
    };
    // the last of a key held twice counts, and half a letter pair can't pass for part of a name or a slot
    match json::read(&text, &options) {
        Ok(read) => Ok(Some(read.value)),
        Err(error) => match error.kind {
            json::Kind::Syntax | json::Kind::Mark => Ok(None),
            json::Kind::TooDeep | json::Kind::LongInteger | json::Kind::LongNumber => Err(()),
        },
    }
}

/// What kind of file a database names
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum Kind {
    Photo,
    Card,
    Upload,
    Document,
}

/// A document's path as a name in the archive, or none: outside the data folders given (the person's own export
/// files, which a backup doesn't take)
fn in_data(path: &str, data: &[PathBuf]) -> Option<String> {
    let plain = plain(path);
    let below = data.iter().find_map(|data| plain.strip_prefix(data).ok())?;
    let below = below.to_str()?;
    let top = below.split('/').next()?;
    CONTENTS.contains(&top).then(|| below.to_owned())
}

/// A path without its `.` and `..`
pub(crate) fn plain(path: &str) -> PathBuf {
    let mut plain = PathBuf::new();
    for part in Path::new(path).components() {
        match part {
            Component::CurDir => {}
            Component::ParentDir => {
                plain.pop();
            }
            other => plain.push(other),
        }
    }
    plain
}

/// The names in the archive of the files a database's rows name (`backup.named_files`) and `have` says are lacking:
/// each journal photo's, each finished upload's, each document's in the data folder and each insurance card's photo. A value this install's keys
/// don't open is passed over, which a check says apart
pub(crate) fn named_files(
    db: &Connection,
    ring: &Keyring,
    folder: &Folder,
    have: &dyn Fn(&str) -> bool,
    values: usize,
) -> Result<BTreeMap<String, Kind>, StoreError> {
    let data = data_folders(folder);
    let mut found = BTreeMap::new();
    let sql = "SELECT profile_id, file FROM journal_photos NOT INDEXED";
    each_row(db, sql, |row| {
        if let [Cell::Integer(profile), Cell::Text(file)] = row {
            let name = format!("profiles/{profile}/journal/{file}");
            if !have(&name) {
                found.insert(name, Kind::Photo);
            }
        }
    })?;
    let sql = "SELECT profile_id, front, back FROM insurance_plans NOT INDEXED";
    each_row(db, sql, |row| {
        if let [Cell::Integer(profile), cards @ ..] = row {
            for card in cards {
                if let Cell::Text(file) = card
                    && !file.is_empty()
                {
                    let name = format!("profiles/{profile}/insurance/{file}");
                    if !have(&name) {
                        found.insert(name, Kind::Card);
                    }
                }
            }
        }
    })?;
    let sql = "SELECT id, profile_id, manifest FROM uploads NOT INDEXED WHERE state = 'ready'";
    each_row(db, sql, |row| {
        let [Cell::Integer(id), Cell::Integer(profile), manifest] = row else {
            return;
        };
        let Ok(Some(Value::Array(entries))) = json_of(manifest, ring, values) else {
            return;
        };
        for entry in &entries {
            if let Value::Object(entry) = entry
                && let Some(Value::Str(file)) = entry.get("f")
            {
                let name = format!("profiles/{profile}/uploads/{id}/{file}");
                if !have(&name) {
                    found.insert(name, Kind::Upload);
                }
            }
        }
    })?;
    each_row(db, "SELECT path FROM documents NOT INDEXED", |row| {
        let [Cell::Text(stored)] = row else {
            return;
        };
        let place = Place {
            table: "documents",
            column: "path",
        };
        let sealed: Sealed<String> = Sealed::stored_at(place, Some(stored.clone()));
        if let Some(name) = sealed
            .open(ring)
            .ok()
            .and_then(|path| in_data(&path, &data))
            .filter(|name| !have(name))
        {
            found.entry(name).or_insert(Kind::Document);
        }
    })?;
    Ok(found)
}

/// How many documents have a path no start leaves: one that isn't sealed, or one in the data folder's `profiles/` that
/// isn't in the folder of the document's own profile, by any letter case. Whoever serves a document serves the file its
/// path says. One that these keys don't open is passed over, which a check says apart
pub(crate) fn others_documents(
    db: &Connection,
    ring: &Keyring,
    folder: &Folder,
) -> Result<u64, StoreError> {
    let data = data_folders(folder);
    let mut found = 0u64;
    each_row(
        db,
        "SELECT profile_id, path FROM documents NOT INDEXED",
        |row| {
            let good = match row {
                [Cell::Integer(profile), Cell::Text(stored)] => match open_field(ring, stored) {
                    Ok(path) => own_or_elsewhere(&path, *profile, &data),
                    Err(VaultError::NotSealed) => false,
                    Err(_) => true,
                },
                _ => false,
            };
            found = found.saturating_add(u64::from(!good));
        },
    )?;
    Ok(found)
}

/// Whether a path is in this profile's own folder, or in no profile's of the data folders given
fn own_or_elsewhere(path: &str, profile: i64, data: &[PathBuf]) -> bool {
    let plain = plain(path);
    data.iter().all(|data| {
        let Ok(below) = plain.strip_prefix(data) else {
            return true;
        };
        let mut parts = below.components().map(|part| part.as_os_str());
        let of_a_profile = parts
            .next()
            .is_some_and(|top| top.eq_ignore_ascii_case("profiles"));
        !of_a_profile || parts.next() == Some(OsStr::new(&profile.to_string()))
    })
}

/// The data folder as a document's path may have it: with its links followed or not
pub(crate) fn data_folders(folder: &Folder) -> Vec<PathBuf> {
    let mut data = vec![folder.data().to_path_buf()];
    data.extend(fs::canonicalize(folder.data()).ok());
    data
}

/// How many of each kind `missing` holds
pub(crate) fn lacks(missing: &BTreeMap<String, Kind>) -> Lacks {
    let count = |kind| missing.values().filter(|one| **one == kind).count() as u64;
    Lacks {
        photos: count(Kind::Photo),
        cards: count(Kind::Card),
        uploads: count(Kind::Upload),
        documents: count(Kind::Document),
        unnamed: 0,
    }
}

/// The settings row that says which folder of the receiver's a phone's data comes in (`watch_keys.KEY`)
const PHONE_SLOT: &str = "_watch.receiver";

/// What in the database names a stored file by something other than a file's name (`backup.misnamed`): a journal
/// photo, an insurance card's photo, an upload's file, the folder a phone's data comes in. Every row is asked whatever
/// its state; a value this install's keys don't open is passed over
pub(crate) fn misnamed(
    db: &Connection,
    ring: &Keyring,
    values: usize,
) -> Result<BTreeSet<Misnamed>, StoreError> {
    let mut found = BTreeSet::new();
    let plain = [
        (
            Misnamed::Photo,
            "SELECT file FROM journal_photos NOT INDEXED",
        ),
        (
            Misnamed::Card,
            "SELECT front FROM insurance_plans NOT INDEXED",
        ),
        (
            Misnamed::Card,
            "SELECT back FROM insurance_plans NOT INDEXED",
        ),
        (
            Misnamed::Upload,
            "SELECT file FROM upload_files NOT INDEXED",
        ),
    ];
    for (kind, sql) in plain {
        each_row(db, sql, |row| {
            let good = match row.first() {
                Some(Cell::Text(file)) => Name::parse(file).is_some(),
                Some(Cell::Null) => true,
                _ => false,
            };
            if !good {
                found.insert(kind);
            }
        })?;
    }
    each_row(db, "SELECT manifest FROM uploads NOT INDEXED", |row| {
        let Some(cell) = row.first() else {
            return;
        };
        let entries = match json_of(cell, ring, values) {
            Ok(Some(Value::Array(entries))) => entries,
            Ok(_) => return,
            Err(()) => {
                found.insert(Misnamed::Upload);
                return;
            }
        };
        for entry in &entries {
            if let Value::Object(entry) = entry
                && let Some(file) = entry.get("f")
                && !matches!(file, Value::Str(file) if Name::parse(file).is_some())
            {
                found.insert(Misnamed::Upload);
            }
        }
    })?;
    let settings = format!("SELECT sealed FROM settings NOT INDEXED WHERE key = '{PHONE_SLOT}'");
    each_row(db, &settings, |row| {
        let Some(cell) = row.first() else {
            return;
        };
        let value = match json_of(cell, ring, values) {
            Ok(Some(Value::Object(value))) => value,
            Ok(_) => return,
            Err(()) => {
                found.insert(Misnamed::PhoneFolder);
                return;
            }
        };
        if let Some(slot) = value.get("slot")
            && !matches!(slot, Value::Str(slot) if is_slot(slot))
        {
            found.insert(Misnamed::PhoneFolder);
        }
    })?;
    Ok(found)
}
