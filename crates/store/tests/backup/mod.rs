//! What the backup tests share: a folder 0.4.2 left, opened, and an archive read back

use std::fs;
use std::io::Read;
use std::path::{Path, PathBuf};

use flate2::read::MultiGzDecoder;
use pycompat::json::{self, Object, Value};
use sha2::{Digest, Sha256};
use store::backup::Now;
use store::backup::create::{Made, Receiver, ServerFile, What, create};
use store::backup::read::Limits;
use store::files::Folder;
use store::gate::enter;
use store::open::{Options, Store};
use store::schema::Version;
use vault::key::Keyring;

use crate::common::{Done, Made as Got, scratch};

pub const AT: i64 = 1_794_744_000;
pub const NOW: Now = Now { at: AT, offset: 0 };
pub const NAME: &str = "sanguity-backup-20261115-120000.tar.gz";
pub const UPLOAD: &str = "profiles/1/uploads/1/d64107806c77cb18a1e91c2edc40b456";
pub const PHOTO: &str = "profiles/1/journal/6e045892939eb87379fc4ad1471124d9.img";
pub const RAW: &str = "watch/profiles/1/raw/2026/11/14/090000000000-made-up.json.gz";

pub fn recorded(path: &str) -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("tests/data/recorded")
        .join(path)
}

/// A recorded folder unpacked: the folder of the test, with `data` in it and, beside it, the key that opens it
pub fn unpacked(test: &str, case: &str) -> Got<PathBuf> {
    let root = scratch(test)?;
    let file = fs::File::open(recorded(&format!("{case}/folder.tar.gz")))?;
    tar::Archive::new(MultiGzDecoder::new(file)).unpack(&root)?;
    if !root.join("key").exists() {
        fs::copy(recorded("key"), root.join("key"))?;
    }
    Ok(root)
}

pub fn keys(root: &Path) -> Got<Keyring> {
    Ok(Keyring::parse(&fs::read(root.join("key"))?)?)
}

pub fn open(root: &Path) -> Got<Store> {
    let data = root.join("data");
    let passed = enter(&data, Some(&keys(root)?)).map_err(store::error::StoreError::from)?;
    Ok(Store::open(
        passed,
        keys(root)?,
        Options::server(AT, Version::FIRST),
    )?)
}

/// A file of the folder, made
pub fn put(path: &Path, bytes: &[u8]) -> Done {
    fs::create_dir_all(path.parent().ok_or("no folder")?)?;
    fs::write(path, bytes)?;
    Ok(())
}

/// What the server's own files and the receiver's are in the recorded folders
pub fn what(data: &Path) -> What {
    let mut what = What {
        server: vec![ServerFile {
            name: "server-settings.json".to_owned(),
            path: data.join("server-settings.json"),
            sealed: false,
        }],
        watch: None,
        watch_seen: false,
    };
    if data.join("watch/profiles/1").is_dir() {
        what.watch = Some(Receiver {
            folder: data.join("watch"),
            slots: vec!["1".to_owned()],
        });
    }
    what
}

/// A backup of `data` into `to`
pub fn backup(store: &Store, data: &Path, to: &Path) -> Got<Made> {
    Ok(create(
        store,
        &Folder::new(data),
        to,
        &what(data),
        NOW,
        &Limits::server(),
        &mut |_, _| {},
    )?)
}

/// One member of an archive, with its header
pub struct Member {
    pub name: String,
    pub mode: u32,
    pub mtime: u64,
    pub owner: u64,
    pub bytes: Vec<u8>,
}

pub fn members(archive: &Path) -> Got<Vec<Member>> {
    let mut found = Vec::new();
    let mut tar = tar::Archive::new(MultiGzDecoder::new(fs::File::open(archive)?));
    for entry in tar.entries()? {
        let mut entry = entry?;
        let name = String::from_utf8(entry.path_bytes().into_owned())?;
        let header = entry.header();
        let (mode, mtime, owner) = (
            header.mode()?,
            header.mtime()?,
            header.uid()? + header.gid()?,
        );
        let mut bytes = Vec::new();
        entry.read_to_end(&mut bytes)?;
        found.push(Member {
            name,
            mode,
            mtime,
            owner,
            bytes,
        });
    }
    Ok(found)
}

pub fn names(found: &[Member]) -> Vec<&str> {
    found.iter().map(|member| member.name.as_str()).collect()
}

pub fn member<'a>(found: &'a [Member], name: &str) -> Got<&'a Member> {
    Ok(found
        .iter()
        .find(|member| member.name == name)
        .ok_or("no such member")?)
}

pub fn parsed(text: &str) -> Got<Value> {
    let options = json::Options {
        max_depth: 64,
        keep_decimals: false,
    };
    Ok(json::read(text, &options)?.value)
}

pub fn object(value: Option<&Value>) -> Got<&Object> {
    match value {
        Some(Value::Object(object)) => Ok(object),
        _ => Err("not an object".into()),
    }
}

pub fn text(value: Option<&Value>) -> Got<&str> {
    match value {
        Some(Value::Str(text)) => Ok(text),
        _ => Err("not a text".into()),
    }
}

pub fn manifest(found: &[Member]) -> Got<Value> {
    parsed(std::str::from_utf8(&member(found, "manifest.json")?.bytes)?)
}

pub fn sha(bytes: &[u8]) -> String {
    Sha256::digest(bytes)
        .iter()
        .map(|byte| format!("{byte:02x}"))
        .collect()
}

/// Every name in a folder, sorted
pub fn listing(folder: &Path) -> Got<Vec<String>> {
    let mut found: Vec<String> = fs::read_dir(folder)?
        .map(|entry| Ok(entry?.file_name().to_string_lossy().into_owned()))
        .collect::<std::io::Result<_>>()?;
    found.sort();
    Ok(found)
}
