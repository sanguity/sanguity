//! What the store alone removes and makes private: what a start clears, and what a link gets

use std::error::Error;
use std::fs;
use std::io;
use std::os::unix::fs::{PermissionsExt, symlink};
use std::path::{Path, PathBuf};
use std::time::Duration;

use rusqlite::Connection;
use vault::error::VaultError;
use vault::key::{DataKey, Keyring};

use super::*;
use crate::again::own_binary;
use crate::error::StoreError;

type Done = Result<(), Box<dyn Error>>;

/// An empty folder of this test's own
fn scratch(name: &str) -> io::Result<PathBuf> {
    let root = std::env::temp_dir().join(format!("store-private-{name}-{}", std::process::id()));
    if root.exists() {
        fs::remove_dir_all(&root)?;
    }
    fs::create_dir_all(&root)?;
    Ok(root)
}

fn ring() -> Result<Keyring, VaultError> {
    Keyring::handed_over(vec![DataKey::new()?])
}

fn mode(path: &Path) -> io::Result<u32> {
    Ok(fs::symlink_metadata(path)?.permissions().mode() & 0o7777)
}

fn set(path: &Path, mode: u32) -> io::Result<()> {
    fs::set_permissions(path, fs::Permissions::from_mode(mode))
}

fn put(path: &Path, text: &str) -> io::Result<()> {
    fs::create_dir_all(path.parent().unwrap_or(path))?;
    fs::write(path, text)
}

fn names(folder: &Path) -> io::Result<Vec<String>> {
    let mut names = fs::read_dir(folder)?
        .map(|entry| Ok(entry?.file_name().to_string_lossy().into_owned()))
        .collect::<io::Result<Vec<_>>>()?;
    names.sort();
    Ok(names)
}

#[test]
fn a_link_is_never_followed() -> Done {
    let root = scratch("links")?;
    let ring = ring()?;
    let outside = root.join("outside");
    let kept = outside.join("kept.tmp");
    put(&kept, "kept")?;
    set(&kept, 0o644)?;
    set(&outside, 0o755)?;
    let data = root.join("data");
    let inside = data.join("profiles/1");
    fs::create_dir_all(&inside)?;

    // written over: the link goes, what it names stays
    type Write = fn(&Path, &Keyring) -> Result<(), StoreError>;
    let writes: [Write; 3] = [
        |path, _| write_private(path, b"new"),
        |path, ring| write_sealed(path, ring, b"new"),
        |path, ring| {
            Ok(writer_sealed::<VaultError>(path, ring, |to| {
                to.write(b"new")
            })?)
        },
    ];
    for write in writes {
        let link = inside.join("over");
        symlink(&kept, &link)?;
        write(&link, &ring)?;
        assert!(fs::symlink_metadata(&link)?.is_file());
        assert_eq!(fs::read_to_string(&kept)?, "kept");
        assert_eq!(mode(&kept)?, 0o644);
        fs::remove_file(&link)?;
    }

    // read
    let sealed = root.join("sealed");
    write_sealed(&sealed, &ring, b"x")?;
    let link = inside.join("read");
    symlink(&sealed, &link)?;
    assert_eq!(
        open_sealed(&link, &ring, 10),
        Err(StoreError::Vault(VaultError::NotAFile))
    );

    // made private, cleared and removed
    symlink(&kept, inside.join("file.tmp"))?;
    symlink(&outside, inside.join("folder"))?;
    let folder = Folder::new(&data);
    keep_private(&folder);
    assert_eq!(clear_temporaries(&folder), 0);
    assert_eq!(mode(&kept)?, 0o644);
    assert_eq!(mode(&outside)?, 0o755);
    assert_eq!(names(&inside)?, ["file.tmp", "folder", "read"]);
    remove(&inside.join("file.tmp"))?;
    remove_tree(&inside.join("folder"))?;
    symlink(&outside, inside.join("folder"))?;
    remove_tree(&inside)?;
    assert!(!inside.exists());
    assert_eq!(fs::read_to_string(&kept)?, "kept");
    Ok(())
}

#[test]
fn removing_what_is_not_there_is_done() -> Done {
    let root = scratch("not_there")?;
    remove(&root.join("gone"))?;
    remove_tree(&root.join("gone"))?;
    put(&root.join("folder/file"), "x")?;
    assert!(remove(&root.join("folder")).is_err());
    remove_tree(&root.join("folder/file"))?;
    assert_eq!(names(&root.join("folder"))?, Vec::<String>::new());
    make_folders(&root.join("folder"))?;
    put(&root.join("file"), "x")?;
    assert!(make_folders(&root.join("file")).is_err());
    Ok(())
}

#[test]
fn keep_private_takes_the_rights_of_others() -> Done {
    let data = scratch("keep_private")?.join("data");
    let file = data.join("records/made/a.html");
    put(&file, "x")?;
    let run = data.join("run");
    put(&run, "x")?;
    for (path, mode) in [
        (data.clone(), 0o755),
        (data.join("records"), 0o750),
        (data.join("records/made"), 0o700),
        (file.clone(), 0o604),
        (run.clone(), 0o4755),
        (data.join("write_only"), 0o244),
    ] {
        if !path.exists() {
            put(&path, "x")?;
        }
        set(&path, mode)?;
    }
    let folder = Folder::new(&data);
    assert_eq!(keep_private(&folder), 5);
    assert_eq!(mode(&data)?, 0o700);
    assert_eq!(mode(&data.join("records"))?, 0o700);
    assert_eq!(mode(&file)?, 0o600);
    assert_eq!(mode(&run)?, 0o700);
    assert_eq!(mode(&data.join("write_only"))?, 0o200);
    assert_eq!(keep_private(&folder), 0);
    // a data folder that is a link: what it holds is still the app's
    let link = data.with_file_name("link");
    symlink(&data, &link)?;
    set(&file, 0o644)?;
    assert_eq!(keep_private(&Folder::new(&link)), 1);
    assert_eq!(mode(&file)?, 0o600);
    Ok(())
}

/// A process's locks on a file go when it closes any handle on it: another process then writes beside it
#[test]
fn keep_private_leaves_a_database_locked() -> Done {
    const HERE: &str = "FILES_LOCKED_HERE";
    if let Some(path) = std::env::var_os(HERE) {
        let db = Connection::open(path)?;
        db.busy_timeout(Duration::ZERO)?;
        let refused = db.execute_batch("BEGIN IMMEDIATE");
        assert_eq!(
            refused.map_err(StoreError::from),
            Err(StoreError::Busy),
            "another process writes"
        );
        return Ok(());
    }
    for journal in ["delete", "wal"] {
        let data = scratch(&format!("locked_{journal}"))?;
        let path = data.join("sanguity.db");
        let db = Connection::open(&path)?;
        db.execute_batch(&format!(
            "PRAGMA journal_mode={journal}; CREATE TABLE t(x); BEGIN IMMEDIATE; INSERT INTO t VALUES (1)"
        ))?;
        for name in names(&data)? {
            set(&data.join(name), 0o644)?;
        }
        assert!(keep_private(&Folder::new(&data)) > 0);
        assert_eq!(mode(&path)?, 0o600, "{journal}");
        let status = own_binary(&[])?
            .args([
                "files::private::keep_private_leaves_a_database_locked",
                "--exact",
            ])
            .env(HERE, &path)
            .status()?;
        assert!(status.success(), "{journal}");
        db.execute_batch("COMMIT")?;
    }
    Ok(())
}

#[test]
fn temporaries_are_cleared_and_never_backed_up() -> Done {
    let data = scratch("temporaries")?.join("data");
    let gone = [
        "profiles/1/uploads/2/0fc998812dce2ea19eb24c73c4ab9ee3.0123456789ab.tmp",
        "profiles/1/uploads/2/0fc998812dce2ea19eb24c73c4ab9ee3.tmp",
        "profiles/1/uploads/2/0fc998812dce2ea19eb24c73c4ab9ee3.rewrite.tmp",
        "profiles/1/watch/imports/3.json.abcdefabcdef.tmp",
        "profiles/1/previews/7.tmp",
        "profiles/.deleting-4/journal/a.img.tmp",
        "profiles/1/imported/3/documents/a.pdf.0123456789ab.tmp",
        "build/made-up.json.0123456789ab.tmp",
    ];
    let kept = [
        "profiles/1/journal/a.img",
        "profiles/1/journal/tmp",
        "profiles/1/journal/a.tmp.img",
        "profiles/1/journal/a.TMP",
        "profiles/1/journal/.tmp",
        "profiles/data_key.tmp",
        "data_key.tmp",
        "server.tmp",
        "records/made/export.tmp",
        "records/made/export.json.0123456789ab.tmp",
        "watch/profiles/1/daily.json.tmp",
        // not a profile's folder
        "profiles/notes.tmp",
        "profiles/my own/scan.tmp",
        "profiles/007/a.tmp",
        "profiles/0/a.tmp",
        "profiles/.deleting-x/a.tmp",
        // names a person may have given
        "profiles/1/imported/3/documents/scan.tmp",
        "profiles/1/imported/notes.0123456789AB.tmp",
        "profiles/1/imported/notes.0123456789a.tmp",
        "profiles/1/imported/.0123456789ab.tmp",
        "build/files-a/scan.tmp",
    ];
    for path in gone.iter().chain(&kept) {
        put(&data.join(path), "x")?;
    }
    fs::create_dir_all(data.join("profiles/1/folder.tmp"))?;
    assert_eq!(clear_temporaries(&Folder::new(&data)), 8);
    for path in gone {
        assert!(!data.join(path).exists(), "{path}");
        assert!(left_out_of_backups(path), "{path}");
    }
    for path in kept {
        assert!(data.join(path).exists(), "{path}");
    }
    assert!(data.join("profiles/1/folder.tmp").is_dir());
    // a backup takes what a start would leave
    for path in [
        "build/files-a/scan.tmp",
        "profiles/1/imported/3/documents/scan.tmp",
        "profiles/.deleting-4/imported/3/documents/scan.tmp",
        // moved aside only directly under profiles/
        "profiles/1/imported/.deleting-2/scan.tmp",
        "profiles/my own/.deleting-3/scan.tmp",
        "profiles/.deleting-x/a.tmp",
        "profiles/notes.tmp",
        "profiles/1/journal/a.img",
        "profiles/1/journal/a.tmp.img",
    ] {
        assert!(!left_out_of_backups(path), "{path}");
    }
    // and in the folder of recognition languages, the app's own temporaries are left out
    assert!(left_out_of_backups("languages/made.traineddata.tmp"));
    Ok(())
}
