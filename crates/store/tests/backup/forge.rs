//! A backup made over: its files, database or manifest changed, and sealed again as if it were made so

use std::fs;
use std::io::Write;
use std::path::{Path, PathBuf};

use flate2::Compression;
use flate2::write::GzEncoder;
use pycompat::json::{self, Key, Style, Value};
use rusqlite::Connection;
use store::backup::manifest::manifest_digest;
use vault::key::{DataKey, Keyring};
use vault::seal::seal_field;

use crate::backup::{NAME, keys, manifest, members, object, recorded, sha};
use crate::common::{Done, Made};

pub type Members = Vec<(String, Vec<u8>)>;

pub const DB: &str = "sanguity.db";

pub fn other() -> Made<Keyring> {
    Ok(Keyring::handed_over(vec![DataKey::from_bytes([0x5a; 32])])?)
}

/// The full recorded backup's members, but for the manifest
pub fn full() -> Made<(Members, Value)> {
    let found = members(&recorded(&format!("full/backup/{NAME}")))?;
    let said = manifest(&found)?;
    let files = found
        .into_iter()
        .filter(|one| one.name != "manifest.json")
        .map(|one| (one.name, one.bytes))
        .collect();
    Ok((files, said))
}

pub fn written(value: &Value) -> Vec<u8> {
    let style = Style {
        ascii: true,
        sort_keys: false,
        compact: false,
    };
    json::write(value, style).into_bytes()
}

pub fn set(manifest: &mut Value, key: &str, value: Option<Value>) -> Done {
    let Value::Object(all) = manifest else {
        return Err("no object".into());
    };
    match value {
        Some(value) => all.insert(key.to_owned(), value),
        None => all.remove(key),
    };
    Ok(())
}

/// `manifest` with its seal made again
pub fn resealed(manifest: &mut Value, ring: &Keyring) -> Done {
    let digest = manifest_digest(manifest);
    set(
        manifest,
        "seal",
        Some(Value::Str(seal_field(ring.current(), &digest)?)),
    )
}

/// `manifest` listing `files` as they are, sealed again
pub fn listed(files: &Members, manifest: &mut Value, ring: &Keyring) -> Done {
    let all = files
        .iter()
        .map(|(name, bytes)| (Key::from(name.clone()), Value::Str(sha(bytes))))
        .collect();
    set(manifest, "files", Some(Value::Object(all)))?;
    resealed(manifest, ring)
}

/// One tar header and its data, whatever the name and kind: nothing checks them
pub fn raw(out: &mut Vec<u8>, name: &str, kind: u8, size: u64, data: &[u8]) {
    let mut header = tar::Header::new_ustar();
    header.set_entry_type(tar::EntryType::new(kind));
    header.set_mode(0o600);
    header.set_size(size);
    let field = &mut header.as_old_mut().name;
    field
        .iter_mut()
        .zip(name.bytes())
        .for_each(|(to, from)| *to = from);
    header.set_cksum();
    out.extend_from_slice(header.as_bytes());
    out.extend_from_slice(data);
    out.resize(out.len().next_multiple_of(512), 0);
}

pub fn tar_of(members: &[(&str, u8, &[u8])]) -> Vec<u8> {
    let mut out = Vec::new();
    for (name, kind, data) in members {
        raw(&mut out, name, *kind, data.len() as u64, data);
    }
    out.resize(out.len() + 1024, 0);
    out
}

pub fn gzip(bytes: &[u8]) -> Made<Vec<u8>> {
    let mut to = GzEncoder::new(Vec::new(), Compression::fast());
    to.write_all(bytes)?;
    Ok(to.finish()?)
}

/// The backup of `files` with `manifest` last, at `path`
pub fn pack(path: &Path, files: &Members, manifest: Option<&[u8]>) -> Done {
    let mut all: Vec<(&str, u8, &[u8])> = files
        .iter()
        .map(|(name, bytes)| (name.as_str(), b'0', bytes.as_slice()))
        .collect();
    if let Some(manifest) = manifest {
        all.push(("manifest.json", b'0', manifest));
    }
    fs::write(path, gzip(&tar_of(&all))?)?;
    Ok(())
}

/// The full backup with `change` done to its files and its manifest made to match: damage a checksum can't see
pub fn rewritten(
    root: &Path,
    change: impl FnOnce(&mut Members, &mut Value) -> Done,
) -> Made<PathBuf> {
    let (mut files, mut said) = full()?;
    change(&mut files, &mut said)?;
    let ring = keys(root)?;
    // the digest is over the list of files, so it is written first
    let seal = object(Some(&said))?.get("seal").cloned();
    listed(&files, &mut said, &ring)?;
    if seal.is_none() {
        set(&mut said, "seal", None)?;
    }
    let path = root.join("changed.tar.gz");
    pack(&path, &files, Some(&written(&said)))?;
    Ok(path)
}

pub fn bytes_of<'a>(files: &'a mut Members, name: &str) -> Made<&'a mut Vec<u8>> {
    let found = files.iter_mut().find(|one| one.0 == name);
    Ok(&mut found.ok_or("no such member")?.1)
}

/// The backup's database with `sql` run on it
pub fn database(root: &Path, files: &mut Members, sql: &str) -> Done {
    let path = root.join("inside.db");
    fs::write(&path, bytes_of(files, DB)?.as_slice())?;
    Connection::open(&path)?.execute_batch(sql)?;
    *bytes_of(files, DB)? = fs::read(&path)?;
    Ok(())
}
