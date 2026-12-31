//! Private files and folders: who can read what is made, what a link gets, and what a start clears

mod again;

use std::error::Error;
use std::fs;
use std::io::{self, Write};
use std::os::unix::fs::{PermissionsExt, symlink};
use std::path::{Path, PathBuf};
use std::time::Duration;

use rusqlite::Connection;
use store::error::StoreError;
use store::files::{self, Folder, Name};
use vault::error::VaultError;
use vault::key::{DataKey, Keyring};

type Done = Result<(), Box<dyn Error>>;

/// An empty folder of this test's own
fn scratch(name: &str) -> io::Result<PathBuf> {
    let root = Path::new(env!("CARGO_TARGET_TMPDIR")).join(format!("files_{name}"));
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
fn a_name_is_the_apps_own() {
    let longest = "a".repeat(255);
    for good in ["a", "7", "Z.img", "a..b", "a.", "a-_.9", longest.as_str()] {
        let read = Name::parse(good).map(|name| name.as_str().to_owned());
        assert_eq!(read, Some(good.to_owned()));
    }
    let longer = "a".repeat(256);
    for bad in [
        "",
        ".",
        "..",
        ".a",
        "-a",
        "_a",
        "a/b",
        "/a",
        "a/",
        "a\\b",
        "a b",
        "a\n",
        "a\0",
        "é",
        "aé",
        "é.img",
        longer.as_str(),
    ] {
        assert!(Name::parse(bad).is_none(), "{bad:?}");
    }
}

#[test]
fn each_kind_is_where_0_4_2_keeps_it() -> Done {
    let folder = Folder::new("/data");
    let name = Name::parse("ab12").ok_or("a name")?;
    assert_eq!(folder.data(), Path::new("/data"));
    for (got, want) in [
        (folder.profile(3), "profiles/3"),
        (folder.upload(3, 7, &name), "profiles/3/uploads/7/ab12"),
        (folder.photo(3, &name), "profiles/3/journal/ab12"),
        (folder.card(3, &name), "profiles/3/insurance/ab12"),
        (folder.watch(3, Some(9)), "profiles/3/watch/imports/9.json"),
        (
            folder.watch(3, None),
            "profiles/3/watch/imports/legacy.json",
        ),
    ] {
        assert_eq!(got, Path::new("/data").join(want));
    }
    Ok(())
}

#[test]
fn no_debug_names_a_path_or_a_file() -> Done {
    let folder = Folder::new("/SECRET-VALUE");
    let name = Name::parse("SECRET-VALUE").ok_or("a name")?;
    assert!(!format!("{folder:?} {name:?}").contains("SECRET"));
    Ok(())
}

/// Makes one of each, in a process started under each `umask`
#[test]
fn modes_from_the_first_moment_whatever_the_umask() -> Done {
    const HERE: &str = "FILES_MODES_HERE";
    if let Some(root) = std::env::var_os(HERE).map(PathBuf::from) {
        let ring = ring()?;
        let deep = root.join("a/b");
        files::make_folders(&deep)?;
        files::new_private(&deep.join("new"))?;
        files::write_private(&deep.join("plain"), b"x")?;
        files::write_sealed(&deep.join("whole"), &ring, b"x")?;
        files::writer_sealed::<VaultError>(&deep.join("stream"), &ring, |to| to.write(b"x"))?;
        assert_eq!(names(&deep)?, ["new", "plain", "stream", "whole"]);
        assert_eq!(mode(&root.join("a"))?, 0o700);
        assert_eq!(mode(&deep)?, 0o700);
        for name in names(&deep)? {
            assert_eq!(mode(&deep.join(&name))?, 0o600, "{name}");
        }
        return Ok(());
    }
    for umask in ["0000", "0022", "0277", "0777"] {
        let root = scratch(&format!("modes_{umask}"))?;
        let status =
            again::own_binary(&["sh", "-c", &format!("umask {umask}; exec \"$0\" \"$@\"")])?
                .args(["modes_from_the_first_moment_whatever_the_umask", "--exact"])
                .env(HERE, &root)
                .status()?;
        assert!(status.success(), "umask {umask}");
        assert_eq!(names(&root.join("a/b"))?.len(), 4, "umask {umask}");
    }
    Ok(())
}

#[test]
fn new_private_never_opens_what_is_there() -> Done {
    let root = scratch("new_private")?;
    let (there, other) = (root.join("there"), root.join("other"));
    let (link, dangling) = (root.join("link"), root.join("dangling"));
    put(&there, "kept")?;
    put(&other, "kept")?;
    symlink(&other, &link)?;
    symlink(root.join("nowhere"), &dangling)?;
    for path in [&there, &link, &dangling] {
        assert_eq!(
            files::new_private(path).err(),
            Some(StoreError::Io(io::ErrorKind::AlreadyExists))
        );
    }
    assert_eq!(fs::read_to_string(&there)?, "kept");
    assert_eq!(fs::read_to_string(&other)?, "kept");
    assert!(!root.join("nowhere").exists());
    files::new_private(&root.join("made"))?.write_all(b"new")?;
    assert_eq!(fs::read_to_string(root.join("made"))?, "new");
    Ok(())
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
        |path, _| files::write_private(path, b"new"),
        |path, ring| files::write_sealed(path, ring, b"new"),
        |path, ring| {
            Ok(files::writer_sealed::<VaultError>(path, ring, |to| {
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
    files::write_sealed(&sealed, &ring, b"x")?;
    let link = inside.join("read");
    symlink(&sealed, &link)?;
    assert_eq!(
        files::open_sealed(&link, &ring, 10),
        Err(StoreError::Vault(VaultError::NotAFile))
    );

    // made private, cleared and removed
    symlink(&kept, inside.join("file.tmp"))?;
    symlink(&outside, inside.join("folder"))?;
    let folder = Folder::new(&data);
    files::keep_private(&folder);
    assert_eq!(files::clear_temporaries(&folder), 0);
    assert_eq!(mode(&kept)?, 0o644);
    assert_eq!(mode(&outside)?, 0o755);
    assert_eq!(names(&inside)?, ["file.tmp", "folder", "read"]);
    files::remove(&inside.join("file.tmp"))?;
    files::remove_tree(&inside.join("folder"))?;
    symlink(&outside, inside.join("folder"))?;
    files::remove_tree(&inside)?;
    assert!(!inside.exists());
    assert_eq!(fs::read_to_string(&kept)?, "kept");
    Ok(())
}

#[test]
fn a_sealed_file_is_read_back_in_0_4_2s_forms() -> Done {
    let root = scratch("sealed")?;
    let ring = ring()?;
    let (whole, stream) = (root.join("whole"), root.join("stream"));
    let plain = root.join("plain");
    files::write_sealed(&whole, &ring, b"photo")?;
    files::writer_sealed::<VaultError>(&stream, &ring, |to| to.write(b"upload"))?;
    assert!(fs::read(&whole)?.starts_with(b"SGE1"));
    assert!(fs::read(&stream)?.starts_with(b"SGS1"));
    assert_eq!(files::open_sealed(&whole, &ring, 5)?, b"photo");
    assert_eq!(files::open_sealed(&stream, &ring, 6)?, b"upload");
    for (path, most) in [(&whole, 4), (&stream, 5)] {
        assert_eq!(
            files::open_sealed(path, &ring, most),
            Err(StoreError::Vault(VaultError::TooLarge))
        );
    }
    files::write_private(&plain, b"not sealed")?;
    assert_eq!(
        files::open_sealed(&plain, &ring, 100),
        Err(StoreError::Vault(VaultError::NotSealed))
    );
    assert_eq!(fs::read(&plain)?, b"not sealed");
    Ok(())
}

/// What `reader_sealed` gave, piece by piece, and how it ended
fn taken(path: &Path, ring: &Keyring, most: u64) -> (Vec<Vec<u8>>, Result<(), VaultError>) {
    let mut pieces = Vec::new();
    let ended = files::reader_sealed::<VaultError>(path, ring, most, |piece| {
        pieces.push(piece.to_vec());
        Ok(())
    });
    (pieces, ended)
}

#[test]
fn an_upload_is_read_a_piece_at_a_time() -> Done {
    let root = scratch("pieces")?;
    let ring = ring()?;
    let path = root.join("upload");
    let data = vec![7; (5 << 20) / 2];
    let most = data.len() as u64;
    files::writer_sealed::<VaultError>(&path, &ring, |to| to.write(&data))?;
    let (pieces, ended) = taken(&path, &ring, most);
    assert_eq!((pieces.len(), ended), (3, Ok(())));
    assert!(pieces.concat() == data);
    let too_big = (Vec::new(), Err(VaultError::TooLarge));
    assert_eq!(taken(&path, &ring, most - 1), too_big);
    // what takes the pieces may stop it
    let mut count = 0;
    let stopped = files::reader_sealed::<VaultError>(&path, &ring, most, |_| {
        count += 1;
        Err(VaultError::NoRandom)
    });
    assert_eq!((stopped, count), (Err(VaultError::NoRandom), 1));
    let link = root.join("link");
    symlink(&path, &link)?;
    assert_eq!(taken(&link, &ring, most).1, Err(VaultError::NotAFile));
    // a damaged end: the pieces before it were given
    let mut bytes = fs::read(&path)?;
    if let Some(last) = bytes.last_mut() {
        *last ^= 1;
    }
    fs::write(&path, &bytes)?;
    let (pieces, ended) = taken(&path, &ring, most);
    assert_eq!((pieces.len(), ended), (2, Err(VaultError::Damaged)));
    // a file that grows while it is read is read no further than it was
    files::writer_sealed::<VaultError>(&path, &ring, |to| to.write(&data))?;
    let mut grown = fs::OpenOptions::new().append(true).open(&path)?;
    let mut read = 0;
    let ended = files::reader_sealed::<VaultError>(&path, &ring, most, |piece| {
        read += piece.len();
        grown.write_all(b"more").map_err(|_| VaultError::NoRandom)
    });
    assert_eq!((ended, read), (Ok(()), data.len()));
    // sealed whole, as older files are
    files::write_sealed(&path, &ring, b"whole")?;
    assert_eq!(taken(&path, &ring, 5), (vec![b"whole".to_vec()], Ok(())));
    Ok(())
}

#[test]
fn a_write_that_fails_leaves_the_old_file_and_no_temporary() -> Done {
    let root = scratch("fails")?;
    let ring = ring()?;
    let old = root.join("old");
    files::write_private(&old, b"old")?;
    let failed = files::writer_sealed::<VaultError>(&old, &ring, |to| {
        to.write(b"half")?;
        Err(VaultError::TooLarge)
    });
    assert_eq!(failed, Err(VaultError::TooLarge));
    assert_eq!(fs::read(&old)?, b"old");
    // a folder can't be written over
    fs::create_dir(root.join("folder"))?;
    assert!(files::write_private(&root.join("folder"), b"new").is_err());
    assert!(files::write_sealed(&root.join("folder"), &ring, b"new").is_err());
    assert_eq!(names(&root)?, ["folder", "old"]);
    Ok(())
}

#[test]
fn removing_what_is_not_there_is_done() -> Done {
    let root = scratch("not_there")?;
    files::remove(&root.join("gone"))?;
    files::remove_tree(&root.join("gone"))?;
    put(&root.join("folder/file"), "x")?;
    assert!(files::remove(&root.join("folder")).is_err());
    files::remove_tree(&root.join("folder/file"))?;
    assert_eq!(names(&root.join("folder"))?, Vec::<String>::new());
    files::make_folders(&root.join("folder"))?;
    put(&root.join("file"), "x")?;
    assert!(files::make_folders(&root.join("file")).is_err());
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
    assert_eq!(files::keep_private(&folder), 5);
    assert_eq!(mode(&data)?, 0o700);
    assert_eq!(mode(&data.join("records"))?, 0o700);
    assert_eq!(mode(&file)?, 0o600);
    assert_eq!(mode(&run)?, 0o700);
    assert_eq!(mode(&data.join("write_only"))?, 0o200);
    assert_eq!(files::keep_private(&folder), 0);
    // a data folder that is a link: what it holds is still the app's
    let link = data.with_file_name("link");
    symlink(&data, &link)?;
    set(&file, 0o644)?;
    assert_eq!(files::keep_private(&Folder::new(&link)), 1);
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
        assert!(files::keep_private(&Folder::new(&data)) > 0);
        assert_eq!(mode(&path)?, 0o600, "{journal}");
        let status = again::own_binary(&[])?
            .args(["keep_private_leaves_a_database_locked", "--exact"])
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
    assert_eq!(files::clear_temporaries(&Folder::new(&data)), 8);
    for path in gone {
        assert!(!data.join(path).exists(), "{path}");
        assert!(files::left_out_of_backups(path), "{path}");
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
        assert!(!files::left_out_of_backups(path), "{path}");
    }
    // and in the folder of recognition languages, the app's own temporaries are left out
    assert!(files::left_out_of_backups("languages/made.traineddata.tmp"));
    Ok(())
}
