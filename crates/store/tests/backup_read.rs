//! Checking a backup: what is refused without being unpacked, and what a check of one finds

mod again;
mod backup;
mod common;

use std::fs;
use std::io::Write;
use std::path::{Path, PathBuf};
use std::time::Duration;

use flate2::Compression;
use flate2::write::GzEncoder;
use pycompat::json::{self, Key, Style, Value};
use rusqlite::Connection;
use store::backup::check::{Count, Misnamed, Problem, Report, check};
use store::backup::manifest::manifest_digest;
use store::backup::read::{Limits, verify};
use store::backup::{BackupError, Lacks, Over, Shortfall};
use store::files::Folder;
use vault::key::{DataKey, Keyring};
use vault::seal::{open_field, seal, seal_field};

use backup::{
    AT, NAME, NOW, PHOTO, RAW, UPLOAD, backup as make, keys, listing, manifest, member, members,
    names, object, open as opened, parsed, put, recorded, sha, text, unpacked, what,
};
use common::{Done, Made, Python, scratch, snapshot};

type Members = Vec<(String, Vec<u8>)>;

const DB: &str = "sanguity.db";

fn other() -> Made<Keyring> {
    Ok(Keyring::handed_over(vec![DataKey::from_bytes([0x5a; 32])])?)
}

/// The full recorded backup's members, but for the manifest
fn full() -> Made<(Members, Value)> {
    let found = members(&recorded(&format!("full/backup/{NAME}")))?;
    let said = manifest(&found)?;
    let files = found
        .into_iter()
        .filter(|one| one.name != "manifest.json")
        .map(|one| (one.name, one.bytes))
        .collect();
    Ok((files, said))
}

fn written(value: &Value) -> Vec<u8> {
    let style = Style {
        ascii: true,
        sort_keys: false,
        compact: false,
    };
    json::write(value, style).into_bytes()
}

fn set(manifest: &mut Value, key: &str, value: Option<Value>) -> Done {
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
fn resealed(manifest: &mut Value, ring: &Keyring) -> Done {
    let digest = manifest_digest(manifest);
    set(
        manifest,
        "seal",
        Some(Value::Str(seal_field(ring.current(), &digest)?)),
    )
}

/// `manifest` listing `files` as they are, sealed again
fn listed(files: &Members, manifest: &mut Value, ring: &Keyring) -> Done {
    let all = files
        .iter()
        .map(|(name, bytes)| (Key::from(name.clone()), Value::Str(sha(bytes))))
        .collect();
    set(manifest, "files", Some(Value::Object(all)))?;
    resealed(manifest, ring)
}

/// One tar header and its data, whatever the name and kind: nothing checks them
fn raw(out: &mut Vec<u8>, name: &str, kind: u8, size: u64, data: &[u8]) {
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

fn tar_of(members: &[(&str, u8, &[u8])]) -> Vec<u8> {
    let mut out = Vec::new();
    for (name, kind, data) in members {
        raw(&mut out, name, *kind, data.len() as u64, data);
    }
    out.resize(out.len() + 1024, 0);
    out
}

fn gzip(bytes: &[u8]) -> Made<Vec<u8>> {
    let mut to = GzEncoder::new(Vec::new(), Compression::fast());
    to.write_all(bytes)?;
    Ok(to.finish()?)
}

/// The backup of `files` with `manifest` last, at `path`
fn pack(path: &Path, files: &Members, manifest: Option<&[u8]>) -> Done {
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
fn rewritten(root: &Path, change: impl FnOnce(&mut Members, &mut Value) -> Done) -> Made<PathBuf> {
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

fn bytes_of<'a>(files: &'a mut Members, name: &str) -> Made<&'a mut Vec<u8>> {
    let found = files.iter_mut().find(|one| one.0 == name);
    Ok(&mut found.ok_or("no such member")?.1)
}

/// The backup's database with `sql` run on it
fn database(root: &Path, files: &mut Members, sql: &str) -> Done {
    let path = root.join("inside.db");
    fs::write(&path, bytes_of(files, DB)?.as_slice())?;
    Connection::open(&path)?.execute_batch(sql)?;
    *bytes_of(files, DB)? = fs::read(&path)?;
    Ok(())
}

fn refusal(root: &Path, path: &Path) -> Made<BackupError> {
    match verify(path, &keys(root)?, &Limits::server()) {
        Ok(_) => Err("taken".into()),
        Err(error) => Ok(error),
    }
}

/// What a check of the backup at `path` finds, against the folder under `root`
fn checked(root: &Path, path: &Path) -> Made<Report> {
    let ring = keys(root)?;
    let checked = verify(path, &ring, &Limits::server())?;
    Ok(check(&checked, &Folder::new(root.join("data"))))
}

#[test]
fn every_recorded_backup_passes() -> Done {
    for case in [
        "new",
        "full",
        "old-0.2.0",
        "old-0.2.1",
        "old-0.3.0",
        "old-0.3.7",
        "old-0.4.0",
    ] {
        let root = unpacked(&format!("read_{case}"), case)?;
        let path = root.join(NAME);
        fs::copy(recorded(&format!("{case}/backup/{NAME}")), &path)?;
        let ring = keys(&root)?;
        let taken = verify(&path, &ring, &Limits::server())?;
        assert_eq!(taken.schema(), 78, "{case}");
        let found = members(&path)?;
        assert_eq!(taken.files(), found.len() as u64 - 1, "{case}");
        assert_eq!(taken.created(), "2026-11-15T12:00:00", "{case}");
        let before = listing(&root)?;
        let report = check(&taken, &Folder::new(root.join("data")));
        assert_eq!(report.problems, Vec::new(), "{case}");
        assert!(report.ok, "{case}");
        assert_eq!(listing(&root)?, before, "{case}: the copy is gone");
        assert!(
            report
                .counts
                .values()
                .all(|count| count.expected == Some(count.backup)),
            "{case}"
        );
        assert_eq!((report.schema, report.files), (78, taken.files()), "{case}");
    }
    Ok(())
}

#[test]
fn a_backup_made_here_passes() -> Done {
    let root = unpacked("made_here", "full")?;
    let data = root.join("data");
    let store = opened(&root)?;
    let to = root.join("backups");
    make(&store, &data, &to)?;
    let report = checked(&root, &to.join(NAME))?;
    assert_eq!(report.problems, Vec::new());
    assert!(report.ok && !report.changed);
    assert_eq!(report.created, "2026-11-15T12:00:00");
    assert_eq!(report.no_watch, None);
    let users = report.counts.get("users").ok_or("no users")?;
    assert_eq!(
        *users,
        Count {
            backup: 4,
            expected: Some(4)
        }
    );
    assert_eq!(report.now.get("users"), Some(&4));
    let shown: Vec<&str> = report.now.keys().map(String::as_str).collect();
    assert_eq!(
        shown,
        [
            "documents",
            "events",
            "imports",
            "profiles",
            "results",
            "users"
        ]
    );
    let watch = report.watch.ok_or("no watch")?;
    assert_eq!((watch.profiles, watch.after, watch.saved), (1, 1, None));
    let uploads = Count {
        backup: 1,
        expected: Some(1),
    };
    assert_eq!(watch.counts.get("uploads"), Some(&uploads));
    assert_eq!(listing(&to)?, [NAME]);

    // beside a Python app, which has the folder, the check reads all the same
    drop(store);
    let app = Python::app(&data)?;
    assert_eq!(checked(&root, &to.join(NAME))?.now.get("users"), Some(&4));
    app.end()?;

    // the live data has moved on since
    Connection::open(data.join(DB))?.execute_batch(
        "INSERT INTO users(username, pw_hash, is_admin, created) VALUES('made-up', 'x', 0, 0)",
    )?;
    let report = checked(&root, &to.join(NAME))?;
    assert!(report.ok && report.changed);
    assert_eq!(report.now.get("users"), Some(&5));

    // on a machine with nothing on it yet
    let empty = Folder::new(scratch("made_here_empty")?);
    let ring = keys(&root)?;
    let report = check(&verify(&to.join(NAME), &ring, &Limits::server())?, &empty);
    assert!(report.ok && !report.changed && report.now.is_empty());
    assert_eq!(listing(empty.data())?, Vec::<String>::new());
    Ok(())
}

#[test]
fn a_file_that_isnt_a_whole_backup_is_refused() -> Done {
    let root = unpacked("broken", "full")?;
    let good = fs::read(recorded(&format!("full/backup/{NAME}")))?;
    let path = root.join("changed.tar.gz");
    let unreadable = |bytes: &[u8]| -> Made<bool> {
        fs::write(&path, bytes)?;
        Ok(matches!(
            refusal(&root, &path)?,
            BackupError::Unreadable(_)
                | BackupError::Changed(_)
                | BackupError::NotABackup
                | BackupError::Trailing
        ))
    };
    let mut flipped = good.clone();
    flipped[good.len() / 2] ^= 0xff;
    assert!(unreadable(&flipped)?, "a changed byte");
    let mut last = good.clone();
    last[good.len() - 5] ^= 0xff;
    assert!(unreadable(&last)?, "a changed checksum of gzip's");
    assert!(unreadable(&good[..good.len() / 3])?, "cut short");
    assert!(unreadable(&good[..good.len() - 4])?, "cut at its very end");
    assert!(unreadable(b"made up")?, "not gzip");
    assert!(unreadable(b"")?, "empty");
    assert!(unreadable(&gzip(b"made up")?)?, "not a tar");
    let mut garbage = good.clone();
    garbage.extend_from_slice(b"made up");
    assert!(unreadable(&garbage)?, "something after the gzip");
    assert!(matches!(
        refusal(&root, &root.join("none"))?,
        BackupError::Unreadable(_)
    ));
    assert!(matches!(refusal(&root, &root)?, BackupError::Unreadable(_)));
    let made = std::process::Command::new("mkfifo")
        .arg(root.join("pipe"))
        .status()?;
    assert!(made.success());
    assert!(matches!(
        refusal(&root, &root.join("pipe"))?,
        BackupError::Unreadable(_)
    ));
    Ok(())
}

#[test]
fn what_is_after_the_end_of_the_archive_is_refused() -> Done {
    let root = unpacked("trailing", "full")?;
    let (files, said) = full()?;
    let path = root.join("changed.tar.gz");
    pack(&path, &files, Some(&written(&said)))?;
    assert!(verify(&path, &keys(&root)?, &Limits::server()).is_ok());
    let good = fs::read(&path)?;
    // a second gzip member, which a reader of one alone would not see
    for more in [b"made up".to_vec(), vec![0; 1 << 17]] {
        let mut bytes = good.clone();
        bytes.extend(gzip(&more)?);
        fs::write(&path, bytes)?;
        assert_eq!(refusal(&root, &path)?, BackupError::Trailing);
    }
    Ok(())
}

#[test]
fn members_that_dont_match_the_manifest_are_refused() -> Done {
    let root = unpacked("members", "full")?;
    let (files, said) = full()?;
    let path = root.join("changed.tar.gz");
    let refused = |files: &Members| -> Made<BackupError> {
        pack(&path, files, Some(&written(&said)))?;
        refusal(&root, &path)
    };
    let shown = |error: &BackupError| -> String {
        match error {
            BackupError::Unexpected(name)
            | BackupError::Twice(name)
            | BackupError::Unlisted(name)
            | BackupError::Missing(name)
            | BackupError::Changed(name) => name.as_str().to_owned(),
            _ => String::new(),
        }
    };

    let mut more = files.clone();
    more.push(("build/added".to_owned(), b"made up".to_vec()));
    let error = refused(&more)?;
    assert!(matches!(error, BackupError::Unlisted(_)));
    assert_eq!(shown(&error), "build/added");

    let mut twice = files.clone();
    twice.push(files[0].clone());
    assert!(matches!(refused(&twice)?, BackupError::Twice(_)));

    let fewer: Members = files.iter().filter(|one| one.0 != PHOTO).cloned().collect();
    let error = refused(&fewer)?;
    assert!(matches!(error, BackupError::Missing(_)));
    assert_eq!(shown(&error), PHOTO);

    let mut changed = files.clone();
    bytes_of(&mut changed, UPLOAD)?[0] ^= 1;
    let error = refused(&changed)?;
    assert!(matches!(error, BackupError::Changed(_)));
    assert_eq!(shown(&error), UPLOAD);
    assert!(!format!("{error:?} {error}").contains("profiles"));

    pack(&path, &files, None)?;
    assert_eq!(refusal(&root, &path)?, BackupError::NotABackup);

    let empty: Members = files.iter().filter(|one| one.0 != DB).cloned().collect();
    let no_database = rewritten(&root, |all, _| {
        *all = empty;
        Ok(())
    })?;
    assert_eq!(refusal(&root, &no_database)?, BackupError::NoDatabase);
    Ok(())
}

#[test]
fn a_member_sanguity_never_puts_in_is_refused() -> Done {
    let root = unpacked("names", "full")?;
    let path = root.join("changed.tar.gz");
    let long_part = format!("build/{}", "a".repeat(256));
    let deep = format!("build/{}a", "a/".repeat(70));
    // over 4,096 bytes, though no part is long and there are few of them
    let long = format!("build/{}a", format!("{}/", "a".repeat(200)).repeat(21));
    let names = [
        "../escape",
        "build/../../escape",
        "/tmp/escape",
        "build//x",
        "build/./x",
        "build/x/",
        "build",
        "profiles",
        "server",
        "etc/passwd",
        "sanguity.db-wal",
        "manifest.json/x",
        "",
        &long_part,
        &deep,
        &long,
        "build/a\0b",
    ];
    let before = snapshot(&root)?;
    for name in names {
        // a name a header can't hold, or would cut at its NUL, is said in one of its own
        let long = name.len() > 100 || name.contains('\0');
        let mut tar = Vec::new();
        if long {
            let rest = format!(" path={name}\n");
            let mut length = rest.len();
            while length != rest.len() + length.to_string().len() {
                length = rest.len() + length.to_string().len();
            }
            let record = format!("{length}{rest}");
            raw(
                &mut tar,
                "pax",
                b'x',
                record.len() as u64,
                record.as_bytes(),
            );
        }
        raw(&mut tar, if long { "short" } else { name }, b'0', 1, b"x");
        tar.resize(tar.len() + 1024, 0);
        fs::write(&path, gzip(&tar)?)?;
        let error = refusal(&root, &path)?;
        assert!(
            matches!(error, BackupError::Unexpected(_)),
            "{name} {error:?}"
        );
    }
    // a link, a hard link, a device, a block device, a folder, a pipe, a long name as GNU writes one, a sparse file
    // and a header for all that follow
    for &kind in b"213456LKSg" {
        fs::write(&path, gzip(&tar_of(&[("build/x", kind, b"")]))?)?;
        let error = refusal(&root, &path)?;
        assert!(
            matches!(error, BackupError::Unexpected(_)),
            "{kind} {error:?}"
        );
    }
    // a file that is also a folder, either way about
    for both in [["build/a", "build/a/b"], ["build/a/b", "build/a"]] {
        let tar = tar_of(&[(both[0], b'0', b"x"), (both[1], b'0', b"x")]);
        fs::write(&path, gzip(&tar)?)?;
        assert!(matches!(refusal(&root, &path)?, BackupError::Unexpected(_)));
    }
    // what a header of its own says of the next member but its name: a size would be read in place of the header's
    for record in [
        "10 size=1\n",
        "13 linkpath=a\n",
        "99 path=a\n",
        "path=a\n",
        "",
    ] {
        let tar = tar_of(&[("pax", b'x', record.as_bytes()), ("build/a", b'0', b"x")]);
        fs::write(&path, gzip(&tar)?)?;
        let error = refusal(&root, &path)?;
        assert!(
            matches!(
                error,
                BackupError::Unexpected(_) | BackupError::Unreadable(_)
            ),
            "{record:?} {error:?}"
        );
    }
    // one that nothing follows, and two in a row
    for members in [
        vec![("pax", b'x', &b"16 path=build/a\n"[..])],
        vec![
            ("pax", b'x', &b"16 path=build/a\n"[..]),
            ("pax", b'x', &b"16 path=build/b\n"[..]),
            ("build/c", b'0', &b"x"[..]),
        ],
    ] {
        fs::write(&path, gzip(&tar_of(&members))?)?;
        assert!(matches!(
            refusal(&root, &path)?,
            BackupError::Unexpected(_) | BackupError::Unreadable(_)
        ));
    }
    fs::remove_file(&path)?;
    assert_eq!(snapshot(&root)?.len(), before.len());
    assert!(!root.join("escape").exists());
    Ok(())
}

#[test]
fn a_manifest_that_isnt_sanguitys_is_refused() -> Done {
    let root = unpacked("odd", "full")?;
    let (files, said) = full()?;
    let path = root.join("changed.tar.gz");
    let refused = |manifest: &[u8]| -> Made<BackupError> {
        pack(&path, &files, Some(manifest))?;
        refusal(&root, &path)
    };
    for text in [
        "made up",
        "[]",
        "\"x\"",
        &"[".repeat(10_000),
        "{\"format\": 1}",
    ] {
        assert_eq!(
            refused(text.as_bytes())?,
            BackupError::OddManifest,
            "{text}"
        );
    }
    assert_eq!(refused(b"\xff")?, BackupError::OddManifest);
    for (key, value) in [("format", "2"), ("format", "\"1\""), ("format", "null")] {
        let mut odd = said.clone();
        set(&mut odd, key, Some(parsed(value)?))?;
        assert_eq!(refused(&written(&odd))?, BackupError::Format, "{value}");
    }
    for (key, value) in [
        ("files", "[]"),
        ("files", "{\"sanguity.db\": 1}"),
        ("schema", "\"78\""),
        ("schema", "-1"),
        ("schema", "true"),
        ("created", "1"),
        ("no_watch", "\"other\""),
        ("counts", "[]"),
        ("times", "{\"build/made-up.json\": -1}"),
        ("times", "[]"),
        ("watch", "{\"1\": []}"),
        ("watch", "{\"made up\": {}}"),
        ("watch", "{\"../1\": {}}"),
        ("watch", "{\"111111111111111111111\": {}}"),
        ("watch", "{\"1\": {\"uploads\": -1}}"),
        ("watch", "{\"1\": {\"after\": \"1\"}}"),
        ("watch", "{\"1\": {\"saved\": 1}}"),
        ("watch", "{\"1\": {\"counts\": 1}}"),
    ] {
        let mut odd = said.clone();
        set(&mut odd, key, Some(parsed(value)?))?;
        resealed(&mut odd, &keys(&root)?)?;
        assert_eq!(
            refused(&written(&odd))?,
            BackupError::OddManifest,
            "{value}"
        );
    }
    // half a letter pair, under a seal made over what stands in for it
    let mut odd = said.clone();
    set(&mut odd, "created", Some(Value::Str("\u{fffd}".to_owned())))?;
    resealed(&mut odd, &keys(&root)?)?;
    let text = String::from_utf8(written(&odd))?.replace("\\ufffd", "\\ud800");
    assert_eq!(refused(text.as_bytes())?, BackupError::OddManifest);
    Ok(())
}

#[test]
fn a_backup_without_this_installs_seal_is_refused() -> Done {
    let root = unpacked("seal", "full")?;
    let ring = keys(&root)?;
    let (files, said) = full()?;
    let path = root.join("changed.tar.gz");
    let refused = |seal: Option<Value>| -> Made<BackupError> {
        let mut odd = said.clone();
        set(&mut odd, "seal", seal)?;
        pack(&path, &files, Some(&written(&odd)))?;
        refusal(&root, &path)
    };
    assert_eq!(refused(None)?, BackupError::Unsealed);
    assert_eq!(refused(Some(Value::Null))?, BackupError::Unsealed);
    assert_eq!(
        refused(Some(Value::Str(String::new())))?,
        BackupError::Unsealed
    );
    let digest = manifest_digest(&said);
    for plain in [Value::Str(digest.clone()), Value::Bool(true)] {
        assert_eq!(refused(Some(plain))?, BackupError::SealBroken);
    }
    let broken = Value::Str("enc:1:AAAAAA".to_owned());
    assert!(matches!(
        refused(Some(broken))?,
        BackupError::SealBroken | BackupError::OtherKey
    ));
    let theirs = Value::Str(seal_field(other()?.current(), &digest)?);
    assert_eq!(refused(Some(theirs))?, BackupError::OtherKey);
    let wrong = Value::Str(seal_field(ring.current(), &"0".repeat(64))?);
    assert_eq!(refused(Some(wrong))?, BackupError::SealMismatch);
    // what is sealed has to be a digest
    for other in [
        "made up".to_owned(),
        "0".repeat(63),
        "g".repeat(64),
        "A".repeat(64),
    ] {
        let sealed = Value::Str(seal_field(ring.current(), &other)?);
        assert_eq!(refused(Some(sealed))?, BackupError::SealBroken, "{other}");
    }
    // a manifest changed after it was sealed
    let mut later = said.clone();
    set(&mut later, "created", Some(Value::Str("2030".to_owned())))?;
    pack(&path, &files, Some(&written(&later)))?;
    assert_eq!(refusal(&root, &path)?, BackupError::SealMismatch);
    // another install's keys
    let theirs = other()?;
    let taken = verify(
        &recorded(&format!("full/backup/{NAME}")),
        &theirs,
        &Limits::server(),
    );
    assert!(matches!(taken, Err(BackupError::OtherKey)));
    Ok(())
}

#[test]
fn a_backup_over_its_limits_is_refused() -> Done {
    let root = unpacked("limits", "full")?;
    let ring = keys(&root)?;
    let path = recorded(&format!("full/backup/{NAME}"));
    let found = members(&path)?;
    let count = found.len() as u64;
    let all: u64 = found.iter().map(|one| one.bytes.len() as u64).sum();
    let largest = found.iter().map(|one| one.bytes.len() as u64).max();
    let largest = largest.ok_or("empty")?;
    let manifest = member(&found, "manifest.json")?.bytes.len() as u64;
    let exact = Limits {
        members: count,
        unpacked: all,
        member: largest,
        manifest,
        ..Limits::server()
    };
    assert!(verify(&path, &ring, &exact).is_ok());
    let over = |limits: Limits, which: Over| matches!(verify(&path, &ring, &limits), Err(BackupError::TooLarge(of)) if of == which);
    let less = |change: fn(&mut Limits)| {
        let mut limits = exact;
        change(&mut limits);
        limits
    };
    assert!(over(less(|l| l.members -= 1), Over::Members));
    assert!(over(less(|l| l.unpacked -= 1), Over::Unpacked));
    assert!(over(less(|l| l.member -= 1), Over::Member));
    assert!(over(less(|l| l.manifest -= 1), Over::Manifest));
    let said = &member(&found, "manifest.json")?.bytes;
    let values = said.iter().filter(|byte| b",[{".contains(byte)).count();
    let values = Limits { values, ..exact };
    assert!(verify(&path, &ring, &values).is_ok());
    assert!(over(
        Limits {
            values: values.values - 1,
            ..values
        },
        Over::Manifest
    ));

    // what the names take in memory: the file's, and each folder's on the way to it
    let one = root.join("one.tar.gz");
    fs::write(&one, gzip(&tar_of(&[("build/a", b'0', b"x")]))?)?;
    let names = |names| Limits { names, ..exact };
    assert!(matches!(
        verify(&one, &ring, &names(12)),
        Err(BackupError::NotABackup)
    ));
    assert!(matches!(
        verify(&one, &ring, &names(11)),
        Err(BackupError::TooLarge(Over::Members))
    ));
    assert_eq!(
        (Limits::server().names, Limits::phone().names),
        (80 << 20, 18 << 20)
    );

    let server = Limits::server();
    assert_eq!(
        (
            server.members,
            server.unpacked,
            server.member,
            server.manifest
        ),
        (600_000, 1 << 40, 5 << 30, 112 << 20)
    );
    let phone = Limits::phone();
    assert_eq!(
        (phone.members, phone.unpacked, phone.member, phone.manifest),
        (150_000, 1 << 35, 5 << 30, 28 << 20)
    );
    // a receiver's database read whole is held twice over beside the names
    assert_eq!((server.watch_db, phone.watch_db), (112 << 20, 24 << 20));

    // a manifest over its limit, refused by the length its header says
    let big = root.join("big.tar.gz");
    let mut tar = Vec::new();
    raw(&mut tar, "manifest.json", b'0', (112 << 20) + 1, b"");
    fs::write(&big, gzip(&tar)?)?;
    assert_eq!(refusal(&root, &big)?, BackupError::TooLarge(Over::Manifest));
    // and one of too many values to be held, however short
    let many = format!("{{\"files\": [{}0]}}", "0,".repeat(3_000_000));
    pack(&big, &Vec::new(), Some(many.as_bytes()))?;
    assert_eq!(refusal(&root, &big)?, BackupError::TooLarge(Over::Manifest));
    // a header that says more than any file may be, and one that says more than there is
    let mut tar = Vec::new();
    raw(&mut tar, "build/x", b'0', u64::MAX / 2, b"");
    fs::write(&big, gzip(&tar)?)?;
    assert_eq!(refusal(&root, &big)?, BackupError::TooLarge(Over::Member));
    let mut tar = Vec::new();
    raw(&mut tar, "build/x", b'0', 1 << 20, b"short");
    fs::write(&big, gzip(&tar)?)?;
    assert!(matches!(refusal(&root, &big)?, BackupError::Unreadable(_)));
    let mut tar = Vec::new();
    raw(&mut tar, "pax", b'x', 1 << 30, b"");
    fs::write(&big, gzip(&tar)?)?;
    assert!(matches!(refusal(&root, &big)?, BackupError::Unexpected(_)));
    Ok(())
}

/// The problems of the full backup with `change` done to it
fn problems(
    root: &Path,
    change: impl FnOnce(&mut Members, &mut Value) -> Done,
) -> Made<Vec<Problem>> {
    let path = rewritten(root, change)?;
    let report = checked(root, &path)?;
    assert_eq!(report.ok, report.problems.is_empty());
    let left = listing(root)?;
    assert!(
        !left.iter().any(|name| name.starts_with(".sanguity-check")),
        "{left:?}"
    );
    Ok(report.problems)
}

/// Problems of the full backup with `sql` run on its database
fn after(root: &Path, sql: &str) -> Made<Vec<Problem>> {
    problems(root, |files, _| database(root, files, sql))
}

#[test]
fn a_check_finds_what_a_checksum_cant() -> Done {
    let root = unpacked("damaged", "full")?;
    let fewer = after(
        &root,
        "DELETE FROM events WHERE rowid IN (SELECT rowid FROM events LIMIT 3)",
    )?;
    let rows = Problem::Rows {
        table: "events".to_owned(),
        has: 35,
        had: 38,
    };
    assert_eq!(fewer, [rows]);

    let garbled = problems(&root, |files, _| {
        let bytes = bytes_of(files, DB)?;
        bytes[100..4196].fill(0);
        Ok(())
    })?;
    assert!(
        matches!(
            garbled[..],
            [Problem::DatabaseDamaged | Problem::DatabaseUnreadable]
        ),
        "{garbled:?}"
    );
    let none = problems(&root, |files, _| {
        *bytes_of(files, DB)? = b"made up".to_vec();
        Ok(())
    })?;
    assert_eq!(none, [Problem::DatabaseUnreadable]);
    Ok(())
}

#[test]
fn a_database_sanguity_didnt_make_is_said() -> Done {
    let root = unpacked("foreign", "full")?;
    let added = after(
        &root,
        "CREATE TRIGGER made_up AFTER INSERT ON users BEGIN DELETE FROM users; END",
    )?;
    assert_eq!(added, [Problem::Foreign(1)]);
    let view = after(&root, "CREATE VIEW made_up AS SELECT 1")?;
    assert_eq!(view, [Problem::Foreign(1)]);
    for sql in [
        "UPDATE journal_photos SET file = '../../escape'",
        "UPDATE journal_photos SET file = x'00'",
    ] {
        assert_eq!(
            after(&root, sql)?[0],
            Problem::Misnamed(vec![Misnamed::Photo]),
            "{sql}"
        );
    }
    assert_eq!(
        after(&root, "UPDATE insurance_plans SET back = 'a/b'")?[0],
        Problem::Misnamed(vec![Misnamed::Card])
    );
    assert_eq!(
        after(&root, "UPDATE insurance_plans SET front = 'a/b'")?[0],
        Problem::Misnamed(vec![Misnamed::Card])
    );
    assert_eq!(
        after(&root, "UPDATE upload_files SET file = '.hidden'")?[0],
        Problem::Misnamed(vec![Misnamed::Upload])
    );
    let ring = keys(&root)?;
    let manifest = seal_field(ring.current(), r#"[{"f": "../x"}]"#)?;
    assert_eq!(
        after(
            &root,
            &format!("UPDATE uploads SET manifest = '{manifest}'")
        )?[0],
        Problem::Misnamed(vec![Misnamed::Upload])
    );
    let slot = seal_field(ring.current(), r#"{"slot": "../1"}"#)?;
    let phone = format!(
        "INSERT INTO settings(key, sealed, changed) VALUES('_watch.receiver', '{slot}', 0)"
    );
    assert_eq!(
        after(&root, &format!("DELETE FROM settings; {phone}"))?
            .iter()
            .filter(
                |problem| matches!(problem, Problem::Misnamed(of) if of == &[Misnamed::PhoneFolder])
            )
            .count(),
        1
    );
    let long = seal_field(ring.current(), r#"{"slot": "111111111111111111111"}"#)?;
    let phone = format!(
        "DELETE FROM settings; \
         INSERT INTO settings(key, sealed, changed) VALUES('_watch.receiver', '{long}', 0)"
    );
    assert!(after(&root, &phone)?.contains(&Problem::Misnamed(vec![Misnamed::PhoneFolder])));
    // a rule of a table broken, which only SQLite's own check reads for
    assert_eq!(
        after(
            &root,
            "PRAGMA ignore_check_constraints = 1; UPDATE uploads SET state = 'made-up'"
        )?,
        [Problem::DatabaseDamaged]
    );
    assert_eq!(
        after(&root, "DELETE FROM meta WHERE k = 'ready_for_0.5.0'")?[0],
        Problem::NotSettled
    );
    let theirs = seal_field(other()?.current(), "made up")?;
    assert_eq!(
        after(
            &root,
            &format!("UPDATE meta SET v = '{theirs}' WHERE k = 'pepper'")
        )?,
        [Problem::DatabaseKey]
    );
    Ok(())
}

#[test]
fn a_check_says_which_version_made_it() -> Done {
    let root = unpacked("version", "full")?;
    let version = |schema: u64, sql: &str| {
        problems(&root, |files, said| {
            set(said, "schema", Some(parsed(&schema.to_string())?))?;
            database(&root, files, sql)
        })
    };
    assert_eq!(
        version(79, "PRAGMA user_version = 79")?,
        [Problem::Newer(79)]
    );
    assert_eq!(
        version(77, "PRAGMA user_version = 77")?,
        [Problem::Older(77)]
    );
    assert_eq!(
        version(78, "PRAGMA user_version = 77")?,
        [Problem::WrongVersion]
    );
    assert_eq!(
        version(78, "PRAGMA user_version = 79")?,
        [Problem::WrongVersion]
    );
    Ok(())
}

#[test]
fn a_check_wants_every_file_and_its_key() -> Done {
    let root = unpacked("files", "full")?;
    let lost = problems(&root, |files, _| {
        files.retain(|one| one.0 != PHOTO);
        Ok(())
    })?;
    let lacks = Lacks {
        photos: 1,
        ..Lacks::default()
    };
    assert_eq!(lost, [Problem::Lacks(lacks)]);

    let theirs = seal(other()?.current(), b"made up")?;
    let found = problems(&root, |files, _| {
        *bytes_of(files, PHOTO)? = theirs;
        Ok(())
    })?;
    assert!(
        matches!(&found[..], [Problem::FileKey(name)] if name.as_str() == PHOTO),
        "{found:?}"
    );
    assert!(!format!("{found:?}").contains("profiles"));

    // the first sealed file is opened: one that says this key and was sealed with another
    let ring = keys(&root)?;
    let mut forged = seal(other()?.current(), b"made up")?;
    forged[4..8].copy_from_slice(&ring.current().id().0);
    let found = problems(&root, |files, _| {
        for (name, bytes) in files.iter_mut() {
            if name != DB && (bytes.starts_with(b"SGE1") || bytes.starts_with(b"SGS1")) {
                *bytes = forged.clone();
            }
        }
        Ok(())
    })?;
    assert_eq!(found, [Problem::OtherKey]);
    Ok(())
}

#[test]
fn a_manifests_counts_are_read_however_they_were_kept() -> Done {
    let root = unpacked("counts", "full")?;
    let ring = keys(&root)?;
    let (_, said) = full()?;
    let sealed = text(object(Some(&said))?.get("counts"))?;
    let plain = parsed(&open_field(&ring, sealed)?)?;
    let with = |counts: Value| problems(&root, |_, said| set(said, "counts", Some(counts)));
    // as 0.4.2 reads an older backup's, plain
    assert_eq!(with(plain)?, Vec::new());
    assert_eq!(with(Value::Null)?, [Problem::NoCounts]);
    let theirs = seal_field(other()?.current(), "{}")?;
    for odd in [
        theirs,
        "made up".to_owned(),
        seal_field(ring.current(), "[]")?,
        seal_field(ring.current(), "{\"users\": \"4\"}")?,
    ] {
        assert_eq!(with(Value::Str(odd))?, [Problem::CountsUnreadable]);
    }
    assert_eq!(
        problems(&root, |_, said| set(said, "counts", None))?,
        Vec::new()
    );
    Ok(())
}

#[test]
fn a_check_opens_the_receivers_databases() -> Done {
    let root = unpacked("receiver", "full")?;
    let ring = keys(&root)?;
    let made = root.join("watch.db");
    Connection::open(&made)?.execute_batch(
        "CREATE TABLE samples(v); CREATE TABLE cycle(v); CREATE TABLE sleep(v); \
         INSERT INTO samples VALUES(1), (2); INSERT INTO cycle VALUES(1)",
    )?;
    let database = fs::read(&made)?;
    let slot = |counts: &str| -> Made<Value> {
        let counts = Value::Str(seal_field(ring.current(), counts)?);
        let mut slot =
            parsed(r#"{"1": {"saved": "2026-11-13T12:00:00+00:00", "uploads": 1, "after": 1}}"#)?;
        let Value::Object(all) = &mut slot else {
            return Err("no object".into());
        };
        let Some(Value::Object(one)) = all.get_mut("1") else {
            return Err("no slot".into());
        };
        one.insert("counts", counts);
        Ok(slot)
    };
    let with = |counts: &str, bytes: Option<Vec<u8>>| -> Made<Report> {
        let said = slot(counts)?;
        let path = rewritten(&root, |files, manifest| {
            if let Some(bytes) = bytes {
                files.push(("watch/profiles/1/watch.db".to_owned(), bytes));
            }
            set(manifest, "watch", Some(said))
        })?;
        checked(&root, &path)
    };
    let sealed = seal(ring.current(), &database)?;
    let right = r#"{"samples": 2, "cycle": 1, "sleep": 0}"#;

    let report = with(right, Some(sealed.clone()))?;
    assert_eq!(report.problems, Vec::new());
    let watch = report.watch.ok_or("no watch")?;
    assert_eq!(watch.saved.as_deref(), Some("2026-11-13T12:00:00+00:00"));
    let two = Count {
        backup: 2,
        expected: Some(2),
    };
    assert_eq!(watch.counts.get("readings"), Some(&two));

    let report = with(
        r#"{"samples": 3, "cycle": 0, "sleep": 0}"#,
        Some(sealed.clone()),
    )?;
    let rows = |table: Option<&str>, has, had| Problem::WatchRows {
        slot: "1".to_owned(),
        table: table.map(str::to_owned),
        has,
        had,
    };
    assert_eq!(
        report.problems,
        [rows(None, 1, 0), rows(Some("samples"), 2, 3)]
    );

    let one = || "1".to_owned();
    assert_eq!(
        with(right, None)?.problems,
        [Problem::WatchMissing { slot: one() }]
    );
    let mut theirs = seal(other()?.current(), &database)?;
    assert!(
        matches!(
            with(right, Some(theirs.clone()))?.problems[..],
            [Problem::FileKey(_)]
        ),
        "another key's id"
    );
    theirs[4..8].copy_from_slice(&ring.current().id().0);
    assert_eq!(
        with(right, Some(theirs))?.problems,
        [Problem::WatchKey { slot: one() }]
    );
    let ruled = root.join("ruled.db");
    Connection::open(&ruled)?.execute_batch(
        "CREATE TABLE samples(v CHECK(v > 0)); PRAGMA ignore_check_constraints = 1; \
         INSERT INTO samples VALUES(-1)",
    )?;
    let ruled = seal(ring.current(), &fs::read(&ruled)?)?;
    assert_eq!(
        with(right, Some(ruled))?.problems,
        [Problem::WatchForeign { slot: one() }]
    );
    // one the receiver could have made, with a page of an index written over
    let indexed = root.join("indexed.db");
    let db = Connection::open(&indexed)?;
    db.execute_batch(
        "CREATE TABLE samples(v TEXT); CREATE INDEX samples_v ON samples(v); \
         CREATE TABLE cycle(v); CREATE TABLE sleep(v); \
         WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 2) \
         INSERT INTO samples SELECT 'made up' || i FROM n; INSERT INTO cycle VALUES(1)",
    )?;
    let page: u32 = db.query_row(
        "SELECT rootpage FROM sqlite_master WHERE name = 'samples_v'",
        [],
        |row| row.get(0),
    )?;
    drop(db);
    let mut bytes = fs::read(&indexed)?;
    let size = 4096;
    bytes
        .get_mut((usize::try_from(page)? - 1) * size..usize::try_from(page)? * size)
        .ok_or("no page")?
        .fill(0);
    assert_eq!(
        with(right, Some(seal(ring.current(), &bytes)?))?.problems,
        [Problem::WatchDamaged { slot: one() }]
    );
    let not_one = seal(ring.current(), b"made up")?;
    assert_eq!(
        with(right, Some(not_one))?.problems,
        [Problem::WatchUnreadable { slot: one() }]
    );
    let mut garbled = database.clone();
    let last = garbled.len() - 4096;
    garbled[last..].fill(0x5a);
    let garbled = seal(ring.current(), &garbled)?;
    let found = with(right, Some(garbled))?.problems;
    assert!(
        matches!(
            found[..],
            [Problem::WatchDamaged { .. } | Problem::WatchUnreadable { .. }]
        ),
        "{found:?}"
    );
    let path = rewritten(&root, |_, manifest| {
        let theirs = seal_field(other()?.current(), "{}")?;
        let said = format!(r#"{{"1": {{"counts": "{theirs}"}}}}"#);
        set(manifest, "watch", Some(parsed(&said)?))
    })?;
    assert_eq!(
        checked(&root, &path)?.problems,
        [Problem::WatchCountsUnreadable { slot: one() }]
    );
    Ok(())
}

#[test]
fn a_backup_changed_after_it_was_taken_is_said() -> Done {
    let root = unpacked("later", "full")?;
    let ring = keys(&root)?;
    let (files, said) = full()?;
    let path = root.join("changed.tar.gz");
    let checked_after = |later: &Members| -> Made<Vec<Problem>> {
        pack(&path, &files, Some(&written(&said)))?;
        let taken = verify(&path, &ring, &Limits::server())?;
        pack(&path, later, Some(&written(&said)))?;
        Ok(check(&taken, &Folder::new(root.join("data"))).problems)
    };
    let changed = |name: &str, found: &[Problem]| matches!(found, [Problem::Changed(shown)] if shown.as_str() == name);
    let mut other = files.clone();
    bytes_of(&mut other, UPLOAD)?[0] ^= 1;
    assert!(changed(UPLOAD, &checked_after(&other)?));
    let fewer: Members = files.iter().filter(|one| one.0 != PHOTO).cloned().collect();
    assert!(changed(PHOTO, &checked_after(&fewer)?));
    let mut more = files.clone();
    more.push(("build/added".to_owned(), b"made up".to_vec()));
    assert!(changed("build/added", &checked_after(&more)?));
    Ok(())
}

/// Set for the copy of this test binary that checks a backup on a full disk
const CHILD: &str = "STORE_CHECK_CHILD";

#[test]
fn in_a_child() -> Done {
    let Some(root) = std::env::var_os(CHILD).map(PathBuf::from) else {
        return Ok(());
    };
    let report = checked(&root, &root.join("backups").join(NAME))?;
    assert!(
        matches!(&report.problems[..], [Problem::Unpacking(error)] if !report.ok
            && matches!(error, BackupError::Store(_))),
        "{:?}",
        report.problems
    );
    Ok(())
}

#[test]
fn a_check_on_a_full_disk_leaves_nothing() -> Done {
    let root = unpacked("check_full", "full")?;
    let data = root.join("data");
    let mut made_up = vec![0; 8 << 20];
    getrandom::fill(&mut made_up)?;
    put(&data.join("profiles/1/uploads/1/big"), &made_up)?;
    let to = root.join("backups");
    make(&opened(&root)?, &data, &to)?;
    let script = "trap '' XFSZ; ulimit -f 4096; exec \"$0\" \"$@\"";
    let status = again::own_binary(&["sh", "-c", script])?
        .args(["--exact", "in_a_child", "--nocapture"])
        .env(CHILD, &root)
        .status()?;
    assert!(status.success());
    assert_eq!(listing(&to)?, [NAME]);
    Ok(())
}

#[test]
fn the_recording_is_as_the_tests_here_take_it() -> Done {
    let root = unpacked("shared", "full")?;
    assert!(what(&root.join("data")).server.len() == 1 && NOW.at == AT);
    let found = members(&recorded(&format!("full/backup/{NAME}")))?;
    assert!(names(&found).contains(&RAW));
    assert!(
        found
            .iter()
            .all(|one| one.mode == 0o600 && one.mtime == AT.unsigned_abs() && one.owner == 0)
    );
    Ok(())
}

#[test]
fn a_checks_sums_stop_at_the_largest_number() -> Done {
    let root = unpacked("sums", "full")?;
    let most = i64::MAX;
    let slot = format!(r#"{{"uploads": {most}, "after": {most}}}"#);
    let slots = format!(r#"{{"1": {slot}, "2": {slot}, "3": {slot}}}"#);
    let path = rewritten(&root, |_, said| set(said, "watch", Some(parsed(&slots)?)))?;
    let watched = checked(&root, &path)?.watch.ok_or("no watch data")?;
    assert_eq!(watched.after, u64::MAX);
    assert_eq!(watched.counts["uploads"].expected, Some(u64::MAX));
    Ok(())
}

#[test]
fn a_name_that_is_not_text_is_told_apart() -> Done {
    let root = unpacked("not_text", "full")?;
    let path = root.join("odd.tar.gz");
    let not_text = |tar: &[u8]| -> Made<bool> {
        fs::write(&path, gzip(tar)?)?;
        Ok(matches!(refusal(&root, &path)?, BackupError::NotText(_)))
    };
    // as Python writes a name that is not text: a header of its own that says its bytes are as they are
    let mut records = b"21 hdrcharset=BINARY\n".to_vec();
    records.extend_from_slice(b"16 path=build/\xff\n");
    let mut tar = Vec::new();
    raw(&mut tar, "pax", b'x', records.len() as u64, &records);
    raw(&mut tar, "build/?", b'0', 1, b"x");
    assert!(not_text(&tar)?);
    // and one in the member's own header
    let mut tar = Vec::new();
    raw(&mut tar, "build/q", b'0', 1, b"x");
    let header = tar.get_mut(..512).ok_or("no header")?;
    for byte in header.iter_mut().filter(|byte| **byte == b'q') {
        *byte = 0xff;
    }
    header.get_mut(148..156).ok_or("short")?.fill(b' ');
    let sum: u32 = header.iter().map(|&byte| u32::from(byte)).sum();
    let sum = format!("{sum:06o}\0 ");
    header
        .get_mut(148..156)
        .ok_or("short")?
        .copy_from_slice(sum.as_bytes());
    assert!(not_text(&tar)?);
    // another way of writing names than the two Python has
    let mut tar = Vec::new();
    let records = b"21 hdrcharset=OTHERS\n";
    raw(&mut tar, "pax", b'x', records.len() as u64, records);
    raw(&mut tar, "build/q", b'0', 1, b"x");
    fs::write(&path, gzip(&tar)?)?;
    assert!(matches!(refusal(&root, &path)?, BackupError::Unexpected(_)));
    Ok(())
}

#[test]
fn a_name_that_opens_but_is_not_as_written_is_misnamed() -> Done {
    let root = unpacked("not_as_written", "full")?;
    let ring = keys(&root)?;
    let twice = r#"[{"f": "a", "f": "../x"}]"#;
    let half = r#"[{"f": "../x", "n": "\ud800"}]"#;
    for manifest in [
        r#"[{"f": "../x"}]"#.to_owned(),
        seal_field(ring.current(), twice)?,
        seal_field(ring.current(), half)?,
    ] {
        let found = after(
            &root,
            &format!("UPDATE uploads SET manifest = '{manifest}'"),
        )?;
        assert!(
            found.contains(&Problem::Misnamed(vec![Misnamed::Upload])),
            "{found:?}"
        );
    }
    let slot = seal_field(ring.current(), r#"{"slot": "1", "slot": "../1"}"#)?;
    let phone = format!(
        "DELETE FROM settings; \
         INSERT INTO settings(key, sealed, changed) VALUES('_watch.receiver', '{slot}', 0)"
    );
    assert!(after(&root, &phone)?.contains(&Problem::Misnamed(vec![Misnamed::PhoneFolder])));
    Ok(())
}

/// The database with the statement its table of statistics is made by set to `sql`
fn statistics(sql: &str) -> String {
    format!(
        "ANALYZE; PRAGMA writable_schema = ON; \
         UPDATE sqlite_master SET sql = '{sql}' WHERE name = 'sqlite_stat1'; \
         PRAGMA writable_schema = RESET"
    )
}

#[test]
fn statistics_tables_are_taken_as_sqlite_writes_them_alone() -> Done {
    let root = unpacked("statistics", "full")?;
    assert_eq!(after(&root, "ANALYZE")?, []);
    let other = statistics("CREATE TABLE sqlite_stat1(tbl,idx,stat,more)");
    assert_eq!(after(&root, &other)?, [Problem::Foreign(1)]);
    let computed = statistics("CREATE TABLE sqlite_stat1(tbl,idx,stat AS (1))");
    assert_eq!(after(&root, &computed)?, [Problem::Foreign(1)]);
    Ok(())
}

#[test]
fn a_check_of_a_folder_no_app_has_leaves_it_as_it_was() -> Done {
    let root = unpacked("untouched", "full")?;
    let data = root.join("data");
    let path = recorded(&format!("full/backup/{NAME}"));
    let before = snapshot(&data)?;
    let report = checked(&root, &path)?;
    assert!(report.ok, "{:?}", report.problems);
    assert!(report.now.values().any(|rows| *rows > 0));
    assert_eq!(snapshot(&data)?, before);
    // beside one that has it, the counts are read as any reader reads them
    let store = opened(&root)?;
    assert_eq!(checked(&root, &path)?.now, report.now);
    drop(store);
    Ok(())
}

#[test]
fn a_database_with_long_values_is_read_once_its_schema_is_known() -> Done {
    let root = unpacked("long_values", "full")?;
    let long = "UPDATE journal_photos SET file = hex(zeroblob(100000))";
    let found = after(&root, long)?;
    assert!(
        found.contains(&Problem::Misnamed(vec![Misnamed::Photo])),
        "{found:?}"
    );
    Ok(())
}

#[test]
fn a_closed_folder_is_counted_with_what_waits_beside_its_database() -> Done {
    let root = unpacked("waiting", "full")?;
    let data = root.join("data");
    let path = recorded(&format!("full/backup/{NAME}"));
    let db = data.join("sanguity.db");
    let wal = data.join("sanguity.db-wal");
    // rows that wait in the -wal of a folder no app has, as a stop leaves them
    let writer = Connection::open(&db)?;
    writer.execute_batch("PRAGMA wal_autocheckpoint = 0; DELETE FROM events")?;
    let (kept, waiting) = (fs::read(&db)?, fs::read(&wal)?);
    drop(writer);
    fs::write(&db, kept)?;
    fs::write(&wal, waiting)?;
    let report = checked(&root, &path)?;
    assert_eq!(report.now.get("events"), Some(&0));
    // and nothing is counted while a journal is to be played back
    fs::write(data.join("sanguity.db-journal"), b"made up")?;
    assert!(checked(&root, &path)?.now.is_empty());
    Ok(())
}

/// The recorded folder's own upload, as a manifest of an upload names it
const SENT: &str = "d64107806c77cb18a1e91c2edc40b456";

#[test]
fn upload_lists_and_phone_slots_are_read_as_0_4_2_reads_them() -> Done {
    let root = unpacked("read_as", "full")?;
    let ring = keys(&root)?;
    let sealed =
        |text: &str| -> Made<String> { Ok(format!("'{}'", seal_field(ring.current(), text)?)) };
    let plain = |text: &str| format!("'{text}'");
    let blob = |text: &str| format!("CAST('{text}' AS BLOB)");
    let theirs = format!(
        "'{}'",
        seal_field(other()?.current(), r#"[{"f": "../x"}]"#)?
    );
    let phone = |value: &str| {
        format!(
            "DELETE FROM settings; \
             INSERT INTO settings(key, sealed, changed) VALUES('_watch.receiver', {value}, 0)"
        )
    };
    let upload = |value: &str| format!("UPDATE uploads SET manifest = {value} WHERE id = 1");
    let deep = format!(
        r#"[{{"f": "{SENT}", "n": {}{}}}]"#,
        "[".repeat(600),
        "]".repeat(600)
    );
    let whole = format!(r#"[{{"f": "{SENT}", "n": {}}}]"#, "9".repeat(4301));
    let float = format!(r#"[{{"f": "{SENT}", "n": 0.{}}}]"#, "1".repeat(10_001));

    let passed = [
        upload(&plain("not JSON")),
        upload(&sealed("not JSON")?),
        upload(&plain("")),
        upload(&sealed(r#"{"f": "../x"}"#)?),
        upload(&sealed(r#"["../x", 1, null]"#)?),
        upload(&sealed(&format!(r#"[{{"f": "../x", "f": "{SENT}"}}]"#))?),
        upload(&sealed(&format!(r#"[{{"f": "{SENT}", "n": "\ud800"}}]"#))?),
        upload(&theirs),
        upload("X'fffe00'"),
        upload("7"),
        phone(&plain("not JSON")),
        phone(&sealed(r#"["../1"]"#)?),
        phone(&sealed(r#"{"other": "../1"}"#)?),
        phone(&sealed(r#"{"slot": "../1", "slot": "1"}"#)?),
    ];
    for sql in passed {
        let found = after(&root, &sql)?;
        assert!(
            !found.iter().any(|one| matches!(one, Problem::Misnamed(_))),
            "{sql}: {found:?}"
        );
    }
    let bad = r#"[{"f": "../x"}]"#;
    let misnamed = [
        (Misnamed::Upload, upload(&plain(bad))),
        (Misnamed::Upload, upload(&blob(bad))),
        (Misnamed::Upload, upload(&sealed(&deep)?)),
        (Misnamed::Upload, upload(&sealed(&whole)?)),
        (Misnamed::Upload, upload(&sealed(&float)?)),
        (Misnamed::PhoneFolder, phone(&plain(r#"{"slot": "../1"}"#))),
        (Misnamed::PhoneFolder, phone(&blob(r#"{"slot": "../1"}"#))),
    ];
    for (kind, sql) in misnamed {
        let found = after(&root, &sql)?;
        assert!(
            found.contains(&Problem::Misnamed(vec![kind])),
            "{}: {found:?}",
            sql.get(..60).unwrap_or(&sql)
        );
    }
    // a file a list names is looked for however 0.4.2 reads the list
    let gone = "0123456789abcdef0123456789abcdef";
    let named = [
        upload(&sealed(&format!(r#"[{{"f": "{SENT}", "f": "{gone}"}}]"#))?),
        upload(&sealed(&format!(r#"[{{"f": "{gone}", "n": "\ud800"}}]"#))?),
        upload(&blob(&format!(r#"[{{"f": "{gone}"}}]"#))),
        upload(&plain(&format!(r#"[{{"f": "{gone}"}}]"#))),
    ];
    for sql in named {
        let found = after(&root, &sql)?;
        let lacks = Lacks {
            uploads: 1,
            ..Lacks::default()
        };
        assert_eq!(found, [Problem::Lacks(lacks)], "{sql}");
    }
    Ok(())
}

/// The statements `watch/receiver.py` and the modules it takes tables from make its database with, the columns added
/// to an older one after
const RECEIVERS: &str = "
    CREATE TABLE IF NOT EXISTS processed(seq INTEGER, digest TEXT PRIMARY KEY, at TEXT);
    CREATE TABLE IF NOT EXISTS samples(type TEXT, uuid TEXT, t INTEGER, day TEXT, v REAL, v2 REAL, src TEXT,
        PRIMARY KEY(type, uuid));
    ALTER TABLE samples ADD COLUMN v3 REAL; ALTER TABLE samples ADD COLUMN app TEXT;
    ALTER TABLE samples ADD COLUMN method TEXT;
    CREATE INDEX IF NOT EXISTS samples_day ON samples(type, day);
    CREATE INDEX IF NOT EXISTS samples_t ON samples(type, t);
    CREATE TABLE IF NOT EXISTS buckets(type TEXT, start INTEGER, end_ INTEGER, day TEXT, n INTEGER,
        avg REAL, min REAL, max REAL, total REAL, PRIMARY KEY(type, start));
    CREATE TABLE IF NOT EXISTS sleep(uuid TEXT PRIMARY KEY, end_t INTEGER, day TEXT, duration INTEGER, stages TEXT,
        src TEXT);
    CREATE TABLE IF NOT EXISTS exercise(uuid TEXT PRIMARY KEY, start_t INTEGER, end_t INTEGER, day TEXT, type TEXT,
        name TEXT, title TEXT, duration INTEGER, src TEXT);
    ALTER TABLE exercise ADD COLUMN hr TEXT;
    CREATE TABLE totals(day TEXT, sender TEXT NOT NULL, seq INTEGER, steps REAL, distance REAL,
        active_cal REAL, total_cal REAL, PRIMARY KEY(day, sender));
    CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
    CREATE TABLE IF NOT EXISTS hae_points(key TEXT, src TEXT, t INTEGER, day TEXT, v REAL, mn REAL, mx REAL,
        PRIMARY KEY(key, src, t));
    CREATE TABLE IF NOT EXISTS hae_sleep(src TEXT, start TEXT, end_ TEXT, stage TEXT, night TEXT,
        PRIMARY KEY(src, start, stage));
    CREATE TABLE IF NOT EXISTS glucose(app TEXT, src TEXT, id TEXT, t INTEGER, wall TEXT, v REAL, kind TEXT,
        PRIMARY KEY(app, src, id)) WITHOUT ROWID;
    CREATE TABLE IF NOT EXISTS hae_vitals(kind TEXT, src TEXT, t INTEGER, day TEXT, v REAL, v2 REAL,
        v3 REAL, PRIMARY KEY(kind, src, t));
    CREATE TABLE IF NOT EXISTS cycle(app TEXT, kind TEXT, id TEXT, src TEXT, day TEXT, end_day TEXT, v TEXT,
        v2 TEXT, PRIMARY KEY(app, kind, id)) WITHOUT ROWID;
    CREATE TABLE IF NOT EXISTS ecg(key TEXT PRIMARY KEY, start TEXT, meta TEXT, wave BLOB);
    CREATE TABLE IF NOT EXISTS hae_doses(key TEXT PRIMARY KEY, start INTEGER, row TEXT);
    INSERT INTO ecg VALUES('a', 'b', 'c', zeroblob(100000));
    INSERT INTO samples(type, uuid) VALUES('a', printf('%.*c', 100000, 'a'));
    INSERT INTO totals(day, sender) VALUES('a', printf('%.*c', 100000, 'a'));
    INSERT INTO meta VALUES('saved', '20261113120000000000');
    ANALYZE;
";

/// The full backup with the receiver's database made by `sql`, checked under `limits`
fn receivers_after(root: &Path, sql: &str, limits: &Limits) -> Made<Report> {
    let ring = keys(root)?;
    let made = root.join("receivers.db");
    if made.exists() {
        fs::remove_file(&made)?;
    }
    Connection::open(&made)?.execute_batch(sql)?;
    let sealed = seal(ring.current(), &fs::read(&made)?)?;
    let path = rewritten(root, |files, manifest| {
        files.retain(|one| !one.0.starts_with("watch/"));
        files.push(("watch/profiles/1/watch.db".to_owned(), sealed));
        set(manifest, "watch", Some(parsed(r#"{"1": {}}"#)?))
    })?;
    let checked = verify(&path, &ring, limits)?;
    Ok(check(&checked, &Folder::new(root.join("data"))))
}

#[test]
fn a_receivers_database_with_what_the_receiver_never_makes_is_said() -> Done {
    let root = unpacked("foreign_receiver", "full")?;
    let found = receivers_after(&root, RECEIVERS, &Limits::server())?.problems;
    assert_eq!(found, Vec::new());
    // the word, where it is no rule
    let words = r#"CREATE TABLE "check"(v TEXT DEFAULT 'check', `CHECK me` TEXT, [a check] TEXT) /* check */; -- check
                   CREATE TABLE checked(checks /* check */, -- check
                                        more)"#;
    let found = receivers_after(&root, words, &Limits::server())?.problems;
    assert_eq!(found, Vec::new());
    for sql in [
        "CREATE TABLE t(a, b AS (a + 1))",
        "CREATE TABLE t(a, b AS (a + 1) STORED)",
        "CREATE TABLE t(v CHECK(v > 0))",
        "CREATE TABLE t(v, /* a */check/* b */(v > 0))",
        "CREATE TABLE t(v); CREATE TRIGGER g AFTER INSERT ON t BEGIN SELECT 1; END",
        "CREATE VIEW w AS SELECT 1",
        "CREATE VIRTUAL TABLE t USING fts5(v)",
        // one with no hidden column of its own
        "CREATE VIRTUAL TABLE t USING rtree(id, a, b)",
        "CREATE TABLE t(v); CREATE INDEX i ON t(v + 1)",
        "CREATE TABLE t(v); CREATE INDEX i ON t(v) WHERE v > 0",
    ] {
        let found = receivers_after(&root, sql, &Limits::server())?.problems;
        let slot = "1".to_owned();
        assert_eq!(found, [Problem::WatchForeign { slot }], "{sql}");
    }
    Ok(())
}

#[test]
fn a_backups_database_that_takes_too_long_is_said() -> Done {
    let root = unpacked("slow_database", "full")?;
    let limits = Limits {
        time: Duration::ZERO,
        ..Limits::server()
    };
    let path = rewritten(&root, |_, _| Ok(()))?;
    let ring = keys(&root)?;
    let checked = verify(&path, &ring, &limits)?;
    let report = check(&checked, &Folder::new(root.join("data")));
    assert_eq!(report.problems, [Problem::DatabaseTooSlow]);
    Ok(())
}

#[test]
fn what_a_backup_was_made_without_is_said() -> Done {
    let root = unpacked("without", "full")?;
    let said = |left: &str| -> Made<PathBuf> {
        let left = parsed(left)?;
        rewritten(&root, |_, manifest| {
            set(manifest, "watch_left_out", Some(left))
        })
    };
    let path = said(r#"{"": {"database": true, "uploads": 2, "folders": 1}}"#)?;
    let report = checked(&root, &path)?;
    assert!(report.ok, "{:?}", report.problems);
    let short = Shortfall {
        database: true,
        uploads: 2,
        folders: 1,
        uncounted: false,
    };
    assert_eq!(report.short, [(String::new(), short)].into());
    for odd in [
        r#"[1]"#,
        r#"{"x": {}}"#,
        r#"{"1": 1}"#,
        r#"{"1": {"uploads": "2"}}"#,
        r#"{"1": {"folders": -1}}"#,
        r#"{"1": {"database": 1}}"#,
    ] {
        assert_eq!(
            refusal(&root, &said(odd)?)?,
            BackupError::OddManifest,
            "{odd}"
        );
    }
    Ok(())
}
