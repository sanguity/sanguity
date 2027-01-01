//! A backup's mark: written as one is made, asked as one is read, and what a restore does without one

use std::fs;
use std::path::{Path, PathBuf};

use pycompat::json::Value;
use store::backup::check::check;
use store::backup::manifest::manifest_digest;
use store::backup::read::{Limits, origin, verify};
use store::backup::{BackupError, Origin, UNCONFIRMED};
use store::files::{Folder, Name};
use store::lock;
use store::offsite::{Backups, copy_name, open_copy, seal_copy};
use store::restore::RestoreError;
use store::restore::swap::{How, prepare};
use vault::key::{DataKey, Keyring};
use vault::manifest::{Mark, holds, mark};
use vault::seal::seal_field;

use crate::backup::{
    NAME, NOW, backup as make, keys, listing, members, object, open as opened, parsed, recorded,
    unpacked,
};
use crate::common::{Done, Made};
use crate::forge::{Members, other, pack, resealed, set, written};

/// The folder of `full` with its own backup in `backups`, and that backup's files and manifest
fn made(test: &str) -> Made<(PathBuf, PathBuf, Members, Value)> {
    let root = unpacked(test, "full")?;
    let to = root.join("backups");
    let _done = make(&opened(&root)?, &root.join("data"), &to)?;
    let path = to.join(NAME);
    let mut files = Members::new();
    let mut said = None;
    for one in members(&path)? {
        match one.name.as_str() {
            "manifest.json" => said = Some(parsed(std::str::from_utf8(&one.bytes)?)?),
            _ => files.push((one.name, one.bytes)),
        }
    }
    Ok((root, path, files, said.ok_or("no manifest")?))
}

/// The backup with `files` and this manifest, as it is
fn remade(root: &Path, files: &Members, said: &Value) -> Made<PathBuf> {
    let path = root.join("changed.tar.gz");
    pack(&path, files, Some(&written(said)))?;
    Ok(path)
}

fn mark_of(said: &Value) -> Made<String> {
    match object(Some(said))?.get("mark") {
        Some(Value::Str(mark)) => Ok(mark.clone()),
        _ => Err("no mark".into()),
    }
}

/// What the mark is over: the manifest without its seal and its mark
fn marked(said: &Value) -> Made<[u8; 32]> {
    let mut without = said.clone();
    set(&mut without, "seal", None)?;
    set(&mut without, "mark", None)?;
    let digest = manifest_digest(&without);
    let mut bytes = [0; 32];
    for (at, byte) in bytes.iter_mut().enumerate() {
        *byte = u8::from_str_radix(digest.get(2 * at..2 * at + 2).ok_or("short")?, 16)?;
    }
    Ok(bytes)
}

fn origin_of(path: &Path, ring: &Keyring) -> Result<Origin, BackupError> {
    verify(path, ring, &Limits::server()).map(|checked| checked.origin())
}

#[test]
fn a_backup_made_here_carries_its_mark_before_the_seal() -> Done {
    let (root, path, _, said) = made("mark_made")?;
    let ring = keys(&root)?;
    let names: Vec<&str> = object(Some(&said))?
        .keys()
        .map(|key| key.as_str())
        .collect();
    assert_eq!(names.get(names.len() - 2..), Some(&["mark", "seal"][..]));
    assert_eq!(holds(&ring, &mark_of(&said)?, &marked(&said)?), Mark::Holds);
    let checked = verify(&path, &ring, &Limits::server())?;
    assert_eq!(checked.origin(), Origin::Made);
    let report = check(&checked, &Folder::new(root.join("data")));
    assert_eq!((report.ok, report.origin), (true, Origin::Made));
    Ok(())
}

#[test]
fn a_backup_without_a_mark_is_unconfirmed_and_says_nothing_against_itself() -> Done {
    for case in ["new", "full", "old-0.4.0"] {
        let root = unpacked(&format!("mark_none_{case}"), case)?;
        let path = recorded(&format!("{case}/backup/{NAME}"));
        let ring = keys(&root)?;
        let checked = verify(&path, &ring, &Limits::server())?;
        assert_eq!(checked.origin(), Origin::Unconfirmed, "{case}");
        let report = check(&checked, &Folder::new(root.join("data")));
        assert_eq!((report.ok, report.origin), (true, Origin::Unconfirmed));
    }
    // one of ours with the mark taken out, and sealed again
    let (root, _, files, mut said) = made("mark_taken_out")?;
    let ring = keys(&root)?;
    set(&mut said, "mark", None)?;
    resealed(&mut said, &ring)?;
    let path = remade(&root, &files, &said)?;
    assert_eq!(origin_of(&path, &ring)?, Origin::Unconfirmed);
    Ok(())
}

/// A seal doesn't stand in for a mark
#[test]
fn a_seal_alone_never_says_that_a_backup_was_made() -> Done {
    let (root, _, files, mut said) = made("mark_sealed_text")?;
    let ring = keys(&root)?;
    set(
        &mut said,
        "created",
        Some(Value::Str("2026-11-15T12:00:01".to_owned())),
    )?;
    // the mark left as it was no longer holds
    resealed(&mut said, &ring)?;
    let path = remade(&root, &files, &said)?;
    assert_eq!(origin_of(&path, &ring).err(), Some(BackupError::SealBroken));
    // an ordinary sealed text of the very digest, where the mark goes
    let digest: String = marked(&said)?.iter().map(|b| format!("{b:02x}")).collect();
    for forged in [
        seal_field(ring.current(), &digest)?,
        digest.clone(),
        String::new(),
    ] {
        set(&mut said, "mark", Some(Value::Str(forged)))?;
        resealed(&mut said, &ring)?;
        let path = remade(&root, &files, &said)?;
        assert_eq!(origin_of(&path, &ring).err(), Some(BackupError::SealBroken));
    }
    set(&mut said, "mark", None)?;
    resealed(&mut said, &ring)?;
    let path = remade(&root, &files, &said)?;
    assert_eq!(origin_of(&path, &ring)?, Origin::Unconfirmed);
    Ok(())
}

#[test]
fn a_mark_that_does_not_hold_or_cannot_be_read_is_refused() -> Done {
    let (root, _, files, said) = made("mark_changed")?;
    let ring = keys(&root)?;
    let good = mark_of(&said)?;
    let last = if good.ends_with('0') { "1" } else { "0" };
    let mut shorter = good.clone();
    shorter.pop();
    let cases = [
        Value::Str(format!("{shorter}{last}")),
        Value::Str(good.to_ascii_uppercase()),
        Value::Str(String::new()),
        Value::Null,
        Value::Bool(true),
    ];
    for (at, case) in cases.into_iter().enumerate() {
        let mut said = said.clone();
        set(&mut said, "mark", Some(case))?;
        assert_eq!(origin(&said, &ring), Ok(Origin::Changed), "{at}");
        resealed(&mut said, &ring)?;
        let path = remade(&root, &files, &said)?;
        assert_eq!(origin_of(&path, &ring).err(), Some(BackupError::SealBroken));
    }
    Ok(())
}

#[test]
fn the_mark_comes_back_from_an_off_site_copy() -> Done {
    let (root, path, ..) = made("mark_off_site")?;
    let keys = keys(&root)?;
    let to = path.parent().ok_or("no folder")?;
    let backups = Backups::open(to)?;
    let work = backups.working()?;
    let name = Name::parse(NAME).ok_or("not a name")?;
    let copy = copy_name(&name).ok_or("no copy's name")?;
    seal_copy(&name, keys.current(), &work)?;
    fs::remove_file(&path)?;
    open_copy(&copy, &keys, &work)?;
    assert_eq!(origin_of(&work.path(&name), &keys)?, Origin::Made);
    Ok(())
}

#[test]
fn a_mark_under_a_key_this_install_lacks_is_refused() -> Done {
    let (root, _, files, mut said) = made("mark_other_key")?;
    let ring = keys(&root)?;
    let theirs = mark(&other()?, &marked(&said)?);
    set(&mut said, "mark", Some(Value::Str(theirs)))?;
    assert_eq!(origin(&said, &ring), Err(BackupError::OtherKey));
    resealed(&mut said, &ring)?;
    let path = remade(&root, &files, &said)?;
    assert_eq!(origin_of(&path, &ring).err(), Some(BackupError::OtherKey));
    Ok(())
}

#[test]
fn an_older_backups_mark_holds_after_a_key_change() -> Done {
    let (root, path, ..) = made("mark_key_change")?;
    let old = fs::read_to_string(root.join("key"))?;
    let new = "WlpaWlpaWlpaWlpaWlpaWlpaWlpaWlpaWlpaWlpaWlo=\n";
    let changed = Keyring::parse(format!("{new}{old}").as_bytes())?;
    assert_eq!(origin_of(&path, &changed)?, Origin::Made);
    let gone = Keyring::handed_over(vec![DataKey::from_bytes([0x5a; 32])])?;
    assert_eq!(origin_of(&path, &gone).err(), Some(BackupError::OtherKey));
    Ok(())
}

#[test]
fn an_unconfirmed_backup_is_restored_only_once_the_person_was_told() -> Done {
    let root = unpacked("mark_told", "full")?;
    let path = recorded(&format!("full/backup/{NAME}"));
    let (data, ring) = (root.join("data"), keys(&root)?);
    let lock = lock::take(&data).map_err(store::error::StoreError::from)?;
    let folder = Folder::new(&data);
    let before = listing(&data)?;
    let ready = || {
        let backup = verify(&path, &ring, &Limits::server())?;
        prepare(&lock, &folder, None, backup, How::KeepAccess, NOW)
    };
    let untold = ready()?;
    assert_eq!(untold.origin(), Origin::Unconfirmed);
    let refused = untold.swap().err();
    assert_eq!(refused, Some(RestoreError::Unconfirmed));
    assert_eq!(listing(&data)?, before);
    assert_eq!(
        refused.map(|error| error.to_string()),
        Some(UNCONFIRMED.to_owned())
    );
    let _done = ready()?.told().swap()?.finish(|_, _| Ok(()))?;
    Ok(())
}

#[test]
fn a_backup_made_here_is_restored_without_that() -> Done {
    let (root, path, ..) = made("mark_restored")?;
    let (data, ring) = (root.join("data"), keys(&root)?);
    let lock = lock::take(&data).map_err(store::error::StoreError::from)?;
    let folder = Folder::new(&data);
    let backup = verify(&path, &ring, &Limits::server())?;
    let ready = prepare(&lock, &folder, None, backup, How::KeepAccess, NOW)?;
    assert_eq!(ready.origin(), Origin::Made);
    let _done = ready.swap()?.finish(|_, _| Ok(()))?;
    Ok(())
}

/// A phone's keys come inside the file: whoever wrote it could have marked it
#[test]
fn with_a_phones_limits_no_backup_is_said_to_be_made_here() -> Done {
    let (root, path, files, mut said) = made("mark_phone")?;
    let ring = keys(&root)?;
    assert_eq!(origin_of(&path, &ring)?, Origin::Made);
    let backup = verify(&path, &ring, &Limits::phone())?;
    assert_eq!(backup.origin(), Origin::Unconfirmed);
    set(&mut said, "mark", Some(Value::Str("0".repeat(64))))?;
    resealed(&mut said, &ring)?;
    let path = remade(&root, &files, &said)?;
    let refused = verify(&path, &ring, &Limits::phone()).err();
    assert_eq!(refused, Some(BackupError::SealBroken));
    Ok(())
}

#[test]
fn the_sentence_says_what_is_not_known_and_what_to_do() {
    assert_eq!(
        UNCONFIRMED,
        "Sanguity can't confirm that it made this backup. That's normal for one made by a version \
         before 0.5.0. It can also mean that somebody else made or changed it. Restore it only if you \
         made it yourself and kept it where nobody else could change it."
    );
}
