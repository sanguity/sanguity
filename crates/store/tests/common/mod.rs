//! What the lock's and the gate's tests share: folders of their own, and Python holding the lock

use std::collections::BTreeMap;
use std::error::Error;
use std::fs::{self, Permissions};
use std::io::{BufRead, BufReader, Write};
use std::os::unix::fs::{MetadataExt, PermissionsExt};
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, ChildStdout, Command, Stdio};

use sha2::{Digest, Sha256};

pub type Done = Result<(), Box<dyn Error>>;
pub type Made<T> = Result<T, Box<dyn Error>>;

/// An empty folder of `test`'s own
pub fn scratch(test: &str) -> Made<PathBuf> {
    let folder = Path::new(env!("CARGO_TARGET_TMPDIR"))
        .join("door")
        .join(test);
    if folder.exists() {
        open_up(&folder)?;
        fs::remove_dir_all(&folder)?;
    }
    fs::create_dir_all(&folder)?;
    Ok(folder)
}

/// What a test took the permissions of, given back so that it can be removed
fn open_up(folder: &Path) -> Done {
    if fs::symlink_metadata(folder)?.is_dir() {
        fs::set_permissions(folder, Permissions::from_mode(0o700))?;
        for entry in fs::read_dir(folder)? {
            open_up(&entry?.path())?;
        }
    }
    Ok(())
}

/// Every name, size, mode, time and hash in a folder, the folder's own among them
pub fn snapshot(folder: &Path) -> Made<BTreeMap<String, String>> {
    fn walk(root: &Path, path: &Path, found: &mut BTreeMap<String, String>) -> Done {
        let meta = fs::symlink_metadata(path)?;
        let holds = if meta.is_symlink() {
            format!("to {:?}", fs::read_link(path)?)
        } else if meta.is_file() {
            match fs::read(path) {
                Ok(bytes) => format!("{:x?}", Sha256::digest(bytes).as_slice()),
                Err(error) => format!("unreadable: {}", error.kind()),
            }
        } else {
            String::new()
        };
        let name = path.strip_prefix(root)?.to_string_lossy().into_owned();
        found.insert(
            name,
            format!(
                "{} {:o} {}.{:09} {holds}",
                meta.len(),
                meta.mode(),
                meta.mtime(),
                meta.mtime_nsec()
            ),
        );
        if meta.is_dir()
            && let Ok(entries) = fs::read_dir(path)
        {
            for entry in entries {
                walk(root, &entry?.path(), found)?;
            }
        }
        Ok(())
    }
    let mut found = BTreeMap::new();
    walk(folder, folder, &mut found)?;
    Ok(found)
}

/// A Python process holding the lock of `data` by `fcntl.flock`, as 0.4.2 does, until it is told to end
pub struct Python {
    process: Child,
    said: BufReader<ChildStdout>,
    tell: ChildStdin,
}

impl Python {
    /// Runs `code`, with `f` the folder's `app.lock` opened as `backup.app_running_lock` opens it
    pub fn start(data: &Path, code: &str) -> Made<Self> {
        let script = format!(
            "import fcntl, sys, time\nf = open(sys.argv[1], 'a')\ndef say(word):\n    print(word, flush=True)\n{code}\n"
        );
        let mut process = Command::new("python3")
            .args(["-I", "-c", &script])
            .arg(data.join("app.lock"))
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .spawn()?;
        let said = BufReader::new(process.stdout.take().ok_or("no output")?);
        let tell = process.stdin.take().ok_or("no input")?;
        Ok(Self {
            process,
            said,
            tell,
        })
    }

    /// The app, or a restore that was let in: a shared lock held for life
    pub fn app(data: &Path) -> Made<Self> {
        let mut python = Self::start(
            data,
            "fcntl.flock(f, fcntl.LOCK_SH)\nsay('held')\nsys.stdin.readline()",
        )?;
        assert_eq!(python.said()?, "held");
        Ok(python)
    }

    pub fn said(&mut self) -> Made<String> {
        let mut line = String::new();
        self.said.read_line(&mut line)?;
        Ok(line.trim_end_matches('\n').to_owned())
    }

    pub fn end(mut self) -> Done {
        self.tell.write_all(b"\n").ok();
        self.process.wait()?;
        Ok(())
    }
}

impl Drop for Python {
    fn drop(&mut self) {
        self.process.kill().ok();
        self.process.wait().ok();
    }
}
