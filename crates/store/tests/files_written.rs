//! Private files and folders: who can read what is made, and what a link gets. What a start clears and the store alone
//! removes is in `unit/files_private.rs`

mod again;

use std::error::Error;
use std::fs;
use std::io::{self, Write};
use std::os::unix::fs::{PermissionsExt, symlink};
use std::path::{Path, PathBuf};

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
