//! What the crate is built on does, on this platform: the bundled SQLite, tar and gzip, and the folder's lock

use std::error::Error;
use std::fs;
use std::io::{self, Read as _, Write as _};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};

use flate2::Compression;
use flate2::read::GzDecoder;
use flate2::write::GzEncoder;
use rusqlite::Connection;
use rusqlite::backup::Backup;

type Done = Result<(), Box<dyn Error>>;

/// An empty folder of the test's own
fn scratch(name: &str) -> io::Result<PathBuf> {
    let folder = Path::new(env!("CARGO_TARGET_TMPDIR")).join(name);
    if folder.exists() {
        fs::remove_dir_all(&folder)?;
    }
    fs::create_dir_all(&folder)?;
    Ok(folder)
}

#[test]
fn sqlite_is_the_bundled_one() {
    assert_eq!(rusqlite::version(), store::open::SQLITE_VERSION);
    assert_eq!(store::open::SQLITE_VERSION, "3.55.0");
}

#[test]
fn backup_api_copies_a_wal_database() -> Done {
    let folder = scratch("backup_api")?;
    let source = Connection::open(folder.join("source.db"))?;
    let mode: String = source.query_row("PRAGMA journal_mode=WAL", [], |row| row.get(0))?;
    assert_eq!(mode, "wal");
    source.execute_batch("CREATE TABLE t (v TEXT); INSERT INTO t VALUES ('made up')")?;
    // the row is in the -wal alone
    assert!(fs::metadata(folder.join("source.db-wal"))?.len() > 0);
    let mut copy = Connection::open(folder.join("copy.db"))?;
    Backup::new(&source, &mut copy)?.run_to_completion(8, std::time::Duration::ZERO, None)?;
    let held: String = copy.query_row("SELECT v FROM t", [], |row| row.get(0))?;
    assert_eq!(held, "made up");
    Ok(())
}

/// 300 characters, as a path in a backup, with a letter outside ASCII
fn long_name() -> String {
    let folders = format!("profiles/1/{}/{}/", "a".repeat(100), "b".repeat(100));
    let rest = 300 - folders.chars().count() - "é.pdf".chars().count();
    format!("{folders}{}é.pdf", "c".repeat(rest))
}

/// The one member of a gzipped tar: its name, what it holds, and whether a PAX header came before it
fn only_member(path: &Path) -> io::Result<(PathBuf, Vec<u8>, bool)> {
    let mut archive = tar::Archive::new(GzDecoder::new(fs::File::open(path)?));
    let mut members = archive.entries()?;
    let mut member = members
        .next()
        .ok_or_else(|| io::Error::other("no member"))??;
    let name = member.path()?.into_owned();
    let pax = member.pax_extensions()?.is_some();
    let mut held = Vec::new();
    member.read_to_end(&mut held)?;
    if members.next().is_some() {
        return Err(io::Error::other("a second member"));
    }
    Ok((name, held, pax))
}

#[test]
fn tar_and_gzip_round_trip() -> Done {
    let path = scratch("round_trip")?.join("made.tar.gz");
    let name = long_name();
    let mut archive = tar::Builder::new(GzEncoder::new(
        fs::File::create(&path)?,
        Compression::default(),
    ));
    let mut header = tar::Header::new_gnu();
    header.set_size(7);
    header.set_mode(0o600);
    archive.append_data(&mut header, &name, &b"made up"[..])?;
    archive.into_inner()?.finish()?;
    let (read, held, pax) = only_member(&path)?;
    assert_eq!(read, Path::new(&name));
    assert_eq!(held, b"made up");
    assert!(!pax);
    // the long name went in GNU's form: a member of type L before the file's own
    let mut first = [0_u8; 512];
    GzDecoder::new(fs::File::open(&path)?).read_exact(&mut first)?;
    assert_eq!(first.get(156), Some(&b'L'));
    Ok(())
}

#[test]
fn a_long_name_python_wrote_is_read() -> Done {
    let path = scratch("python_long_name")?.join("made.tar.gz");
    let name = long_name();
    assert_eq!(name.chars().count(), 300);
    // tarfile's default form, which 0.4.2's backups are written in
    let script = "import io, sys, tarfile\n\
                  with tarfile.open(sys.argv[1], 'w:gz') as tar:\n    \
                  member = tarfile.TarInfo(sys.argv[2])\n    \
                  member.size = 7\n    \
                  tar.addfile(member, io.BytesIO(b'made up'))\n";
    let made = Command::new("python3")
        .args(["-I", "-c", script])
        .arg(&path)
        .arg(&name)
        .status()?;
    assert!(made.success());
    let (read, held, pax) = only_member(&path)?;
    assert_eq!(read, Path::new(&name));
    assert_eq!(held, b"made up");
    assert!(pax);
    Ok(())
}

/// Asks Python for a lock as `backup.py` does, without waiting: whether it was given
fn python_gets(path: &Path, lock: &str) -> io::Result<bool> {
    let script = "import fcntl, sys\n\
                  with open(sys.argv[1], 'a') as f:\n    \
                  try:\n        \
                  fcntl.flock(f, getattr(fcntl, sys.argv[2]) | fcntl.LOCK_NB)\n    \
                  except BlockingIOError:\n        \
                  sys.exit(3)\n";
    let status = Command::new("python3")
        .args(["-I", "-c", script])
        .arg(path)
        .arg(lock)
        .status()?;
    match status.code() {
        Some(0) => Ok(true),
        Some(3) => Ok(false),
        _ => Err(io::Error::other("python3 failed")),
    }
}

#[test]
fn flock_excludes_another_process() -> Done {
    let path = scratch("flock")?.join("app.lock");
    let ours = fs::File::create(&path)?;

    ours.try_lock()?;
    assert!(!python_gets(&path, "LOCK_SH")?);
    assert!(!python_gets(&path, "LOCK_EX")?);
    ours.unlock()?;
    assert!(python_gets(&path, "LOCK_EX")?);

    // and theirs excludes us: held shared, as the Python app holds it, until its input ends
    let script = "import fcntl, sys\n\
                  with open(sys.argv[1], 'a') as f:\n    \
                  fcntl.flock(f, fcntl.LOCK_SH)\n    \
                  print('held', flush=True)\n    \
                  sys.stdin.read()\n";
    let mut theirs = Command::new("python3")
        .args(["-I", "-c", script])
        .arg(&path)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()?;
    let mut said = [0_u8; 4];
    theirs
        .stdout
        .as_mut()
        .ok_or("no output")?
        .read_exact(&mut said)?;
    assert_eq!(&said, b"held");
    assert!(matches!(ours.try_lock(), Err(fs::TryLockError::WouldBlock)));
    ours.try_lock_shared()?;
    ours.unlock()?;
    theirs.stdin.take().ok_or("no input")?.flush()?;
    assert!(theirs.wait()?.success());
    ours.try_lock()?;
    Ok(())
}
