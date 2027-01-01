//! Off-site copies: as 0.4.2 seals and opens them, and a backup never put over a file that is there

use std::error::Error;
use std::fs;
use std::io::{ErrorKind, Read, Write};
use std::os::unix::fs::{PermissionsExt, symlink};
use std::path::{Path, PathBuf};

use flate2::read::MultiGzDecoder;
use sha2::{Digest, Sha256};
use store::backup::names::{clean_leftovers, list};
use store::backup::read::{Limits, verify};
use store::error::StoreError;
use store::files::Name;
use store::gate::enter;
use store::offsite::{
    Backups, OffsiteError, Placed, backup_name, copy_name, is_named_for, open_copy, place,
    seal_copy,
};
use store::open::{Options, Store};
use store::schema::Version;
use vault::key::{DataKey, Keyring};
use vault::offsite::outer_key;

type Done = Result<(), Box<dyn Error>>;
type Made<T> = Result<T, Box<dyn Error>>;

const AT: i64 = 1_794_744_000;
const NAME: &str = "sanguity-backup-20261115-120000.tar.gz";
const TABLE: &str = include_str!("data/offsite_copy.tsv");
const CHUNK: usize = 1 << 20;

/// An empty folder of `test`'s own
fn scratch(test: &str) -> Made<PathBuf> {
    let folder = Path::new(env!("CARGO_TARGET_TMPDIR"))
        .join("offsite")
        .join(test);
    if folder.exists() {
        fs::remove_dir_all(&folder)?;
    }
    fs::create_dir_all(&folder)?;
    Ok(folder)
}

fn recorded(path: &str) -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("tests/data/recorded")
        .join(path)
}

/// Every name in a folder, sorted
fn listing(folder: &Path) -> Made<Vec<String>> {
    let mut found: Vec<String> = fs::read_dir(folder)?
        .map(|entry| Ok(entry?.file_name().to_string_lossy().into_owned()))
        .collect::<std::io::Result<_>>()?;
    found.sort();
    Ok(found)
}

fn sha(bytes: &[u8]) -> String {
    Sha256::digest(bytes)
        .iter()
        .map(|byte| format!("{byte:02x}"))
        .collect()
}

fn name(text: &str) -> Made<Name> {
    Ok(Name::parse(text).ok_or("not a name")?)
}

fn unhex(text: &str) -> Made<Vec<u8>> {
    text.as_bytes()
        .chunks(2)
        .map(|pair| Ok(u8::from_str_radix(std::str::from_utf8(pair)?, 16)?))
        .collect()
}

/// The made-up data key of bytes 0 to 31
fn made_up() -> DataKey {
    DataKey::from_bytes(std::array::from_fn(|at| at as u8))
}

fn ring(keys: Vec<DataKey>) -> Made<Keyring> {
    Ok(Keyring::handed_over(keys)?)
}

/// A folder with one made-up backup in it, by its name
fn folder(test: &str, bytes: &[u8]) -> Made<PathBuf> {
    let root = scratch(test)?;
    fs::write(root.join(NAME), bytes)?;
    Ok(root)
}

fn copied() -> Made<Name> {
    Ok(copy_name(&name(NAME)?).ok_or("no copy's name")?)
}

/// tests/test_table_offsite_copy.py opens both with 0.4.2's code
#[test]
fn a_copy_python_sealed_opens_and_the_reverse() -> Done {
    let mut seen = Vec::new();
    for line in TABLE.lines() {
        let row: Vec<&str> = line.split('\t').collect();
        let [by, plain, sealed, sha256] = row[..] else {
            return Err("a row of another shape".into());
        };
        let root = scratch(&format!("offsite_{by}"))?;
        let backups = Backups::open(&root)?;
        let work = backups.working()?;
        work.new_file(&copied()?)?.write_all(&unhex(sealed)?)?;
        assert_eq!(sha(&unhex(sealed)?), sha256, "{by}");
        let key = open_copy(&copied()?, &ring(vec![made_up()])?, &work)?;
        assert_eq!(key, outer_key(&made_up()).id(), "{by}");
        assert_eq!(fs::read(work.path(&name(NAME)?))?, unhex(plain)?, "{by}");
        seen.push(by);
    }
    assert_eq!(seen, ["python", "rust"]);
    Ok(())
}

#[test]
fn a_copy_is_told_as_it_is_on_the_disk() -> Done {
    for size in [1, CHUNK, 2 * CHUNK + 12_345] {
        let plain: Vec<u8> = (0..size).map(|at| (at % 251) as u8).collect();
        let root = folder("offsite_sealed", &plain)?;
        let backups = Backups::open(&root)?;
        let work = backups.working()?;
        let sealed = seal_copy(&name(NAME)?, &made_up(), &work)?;
        let path = work.path(&copied()?);
        let bytes = fs::read(&path)?;
        assert_eq!(
            (sealed.size, &sealed.sha256),
            (bytes.len() as u64, &sha(&bytes))
        );
        assert_eq!(sealed.key, outer_key(&made_up()).id());
        assert_eq!(fs::metadata(&path)?.permissions().mode() & 0o7777, 0o600);
        let mut sent = Vec::new();
        work.file(&copied()?)?.read_to_end(&mut sent)?;
        assert!(sent == bytes);
        assert!(fs::read(root.join(NAME))? == plain);
        // opened again beside it
        open_copy(&copied()?, &ring(vec![made_up()])?, &work)?;
        assert!(fs::read(work.path(&name(NAME)?))? == plain);
        drop(work);
        assert_eq!(listing(&root)?, [NAME]);
    }
    Ok(())
}

#[test]
fn a_backup_of_this_install_goes_off_and_comes_back() -> Done {
    let root = scratch("offsite_whole")?;
    let from = recorded(&format!("full/backup/{NAME}"));
    fs::copy(&from, root.join(NAME))?;
    let keys = Keyring::parse(&fs::read(recorded("key"))?)?;
    let backups = Backups::open(&root)?;
    let work = backups.working()?;
    seal_copy(&name(NAME)?, keys.current(), &work)?;
    fs::remove_file(root.join(NAME))?;
    open_copy(&copied()?, &keys, &work)?;
    let checked = verify(&work.path(&name(NAME)?), &keys, &Limits::server())?;
    assert!(is_named_for(&copied()?, checked.created()));
    drop(checked);
    assert_eq!(place(&name(NAME)?, &work, &name(NAME)?)?, Placed::Placed);
    drop(work);
    assert_eq!(fs::read(root.join(NAME))?, fs::read(&from)?);
    assert_eq!(listing(&root)?, [NAME]);
    Ok(())
}

#[test]
fn any_key_held_opens_a_copy_and_another_does_not() -> Done {
    let root = folder("offsite_keys", b"made up")?;
    let backups = Backups::open(&root)?;
    let work = backups.working()?;
    seal_copy(&name(NAME)?, &made_up(), &work)?;
    let new = || DataKey::from_bytes([7; 32]);
    assert_eq!(
        open_copy(&copied()?, &ring(vec![new()])?, &work),
        Err(OffsiteError::NoKey)
    );
    assert!(!work.path(&name(NAME)?).exists());
    open_copy(&copied()?, &ring(vec![new(), made_up()])?, &work)?;
    assert_eq!(fs::read(work.path(&name(NAME)?))?, b"made up");
    Ok(())
}

/// Cut between two chunks, so that a whole one was written before it is known
#[test]
fn nothing_is_left_of_a_copy_that_is_not_whole() -> Done {
    let plain: Vec<u8> = (0..CHUNK + 9).map(|at| (at % 251) as u8).collect();
    let root = folder("offsite_damaged", &plain)?;
    let backups = Backups::open(&root)?;
    let keys = ring(vec![made_up()])?;
    let sealed = {
        let work = backups.working()?;
        seal_copy(&name(NAME)?, &made_up(), &work)?;
        fs::read(work.path(&copied()?))?
    };
    let changed = |at: usize| {
        let mut bytes = sealed.clone();
        bytes[at] ^= 1;
        bytes
    };
    for (bytes, why) in [
        (sealed[..19 + CHUNK + 16].to_vec(), OffsiteError::Damaged),
        (sealed[..sealed.len() - 1].to_vec(), OffsiteError::Damaged),
        ([&sealed[..], b"more"].concat(), OffsiteError::Damaged),
        (changed(16), OffsiteError::Damaged),
        (changed(30), OffsiteError::Damaged),
        (changed(sealed.len() - 1), OffsiteError::Damaged),
        (changed(5), OffsiteError::NoKey),
        (changed(0), OffsiteError::NotSealed),
        (b"SGS1".to_vec(), OffsiteError::NotSealed),
        (Vec::new(), OffsiteError::NotSealed),
    ] {
        let work = backups.working()?;
        work.new_file(&copied()?)?.write_all(&bytes)?;
        assert_eq!(open_copy(&copied()?, &keys, &work), Err(why));
        assert!(!work.path(&name(NAME)?).exists());
    }
    Ok(())
}

#[test]
fn only_backups_are_sealed_opened_and_placed() -> Done {
    let root = folder("offsite_names", b"made up")?;
    fs::write(root.join("notes.txt"), b"mine")?;
    let backups = Backups::open(&root)?;
    let work = backups.working()?;
    let keys = ring(vec![made_up()])?;
    for other in [
        "notes.txt",
        "sanguity-backup-20261115-120000.tar.gz.part",
        "sanguity-backup-2026111-1200000.tar.gz",
        "sanguity-backup-20261115-120000.tar.gz.sge",
    ] {
        let other = name(other)?;
        assert_eq!(copy_name(&other), None);
        assert_eq!(
            seal_copy(&other, &made_up(), &work),
            Err(OffsiteError::Name)
        );
        assert_eq!(place(&other, &work, &other), Err(OffsiteError::Name));
    }
    for other in [NAME, "notes.sge", "sanguity-backup-20261115-120000.sge"] {
        let other = name(other)?;
        assert_eq!(backup_name(&other), None);
        assert_eq!(open_copy(&other, &keys, &work), Err(OffsiteError::Name));
    }
    assert_eq!(copied()?.as_str(), format!("{NAME}.sge"));
    assert_eq!(backup_name(&copied()?), Some(name(NAME)?));
    Ok(())
}

#[test]
fn a_copy_renamed_is_another_backups() -> Done {
    for of in [name(NAME)?, copied()?] {
        assert!(is_named_for(&of, "2026-11-15T12:00:00"));
        for other in [
            "2026-11-15T12:00:01",
            "2026-11-14T12:00:00",
            "2026-11-15T12:00",
            "2026-11-15T12:00:00Z",
            "2026-11-15 12:00:00",
            "20261115T120000",
            "",
        ] {
            assert!(!is_named_for(&of, other), "{other}");
        }
    }
    assert!(!is_named_for(&name("notes.txt")?, "2026-11-15T12:00:00"));
    Ok(())
}

/// A link could lead to any file of the app's, whose content would then be sent away
#[test]
fn what_is_not_an_ordinary_file_is_not_sealed_or_placed() -> Done {
    let root = scratch("offsite_links")?;
    let backups = Backups::open(&root)?;
    fs::write(root.join("secret"), b"made up")?;
    let work = backups.working()?;
    let backup = name(NAME)?;
    assert_eq!(
        seal_copy(&backup, &made_up(), &work),
        Err(StoreError::Io(ErrorKind::NotFound).into())
    );
    symlink(root.join("secret"), root.join(NAME))?;
    assert_eq!(
        seal_copy(&backup, &made_up(), &work),
        Err(OffsiteError::NotAFile)
    );
    fs::remove_file(root.join(NAME))?;
    fs::create_dir(root.join(NAME))?;
    assert_eq!(
        seal_copy(&backup, &made_up(), &work),
        Err(OffsiteError::NotAFile)
    );
    fs::remove_dir(root.join(NAME))?;

    symlink(root.join("secret"), work.path(&backup))?;
    assert_eq!(place(&backup, &work, &backup), Err(OffsiteError::NotAFile));
    work.remove(&backup)?;
    // empty, as a name that is only taken is
    work.new_file(&backup)?;
    assert_eq!(place(&backup, &work, &backup), Err(OffsiteError::NotAFile));
    drop(work);
    assert_eq!(listing(&root)?, ["secret"]);
    Ok(())
}

/// What a stop leaves of a run is cleared by the next start
#[test]
fn a_start_clears_a_working_folder() -> Done {
    let root = scratch("offsite_cleared")?;
    let file = fs::File::open(recorded("full/folder.tar.gz"))?;
    tar::Archive::new(MultiGzDecoder::new(file)).unpack(&root)?;
    let to = root.join("offsite-backups");
    fs::create_dir(&to)?;
    let backups = Backups::open(&to)?;
    let work = backups.working()?;
    work.new_file(&copied()?)?.write_all(b"made up")?;
    let left = listing(&to)?;
    assert_eq!(left.len(), 1);
    let mode = fs::metadata(to.join(&left[0]))?.permissions().mode();
    assert_eq!(mode & 0o7777, 0o700);
    std::mem::forget(work);
    assert_eq!(list(&to)?, []);
    let keys = || -> Made<Keyring> { Ok(Keyring::parse(&fs::read(recorded("key"))?)?) };
    let passed = enter(&root.join("data"), Some(&keys()?)).map_err(StoreError::from)?;
    let store = Store::open(passed, keys()?, Options::server(AT, Version::FIRST))?;
    assert_eq!(clean_leftovers(&store, &to, AT)?, 1);
    assert_eq!(listing(&to)?, [""; 0]);
    Ok(())
}

#[test]
fn no_error_says_where_or_what() -> Done {
    let Err(missing) = Backups::open(Path::new("/nowhere-made-up")) else {
        return Err("opened".into());
    };
    let said = format!("{missing} {missing:?}");
    assert!(!said.contains("nowhere-made-up"), "{said}");
    for kind in [ErrorKind::StorageFull, ErrorKind::QuotaExceeded] {
        assert!(OffsiteError::from(StoreError::Io(kind)).is_full());
    }
    assert!(!OffsiteError::Damaged.is_full());
    Ok(())
}
