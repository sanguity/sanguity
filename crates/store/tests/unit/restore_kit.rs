//! What the tests of a restore share: folders of their own, what is in them, and a process stopped at each step

use std::cell::RefCell;
use std::collections::BTreeMap;
use std::error::Error;
use std::fs;
use std::os::unix::fs::{PermissionsExt, symlink};
use std::path::{Path, PathBuf};
use std::rc::Rc;

use flate2::read::MultiGzDecoder;
use sha2::{Digest, Sha256};

use crate::again::own_binary;
use crate::files::{HOOK, Hook, STOPPED};

pub(crate) type Done = Result<(), Box<dyn Error>>;
pub(crate) type Made<T> = Result<T, Box<dyn Error>>;

pub(crate) const ASIDE: &str = "before-restore-20261115-120000";
pub(crate) const NOTE: &str = "restore-under-way.json";

/// Which folder a process of [`stopped_at_each`] works on, and at which step it ends
const ROOT: &str = "STORE_RESTORE_ROOT";
const AT: &str = "STORE_RESTORE_STOP";

pub(crate) fn recorded(path: &str) -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("tests/data/recorded")
        .join(path)
}

/// An empty folder of the test's own, with no link in its path
pub(crate) fn empty(test: &str) -> Made<PathBuf> {
    let folder = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../target/tmp/unit-restore")
        .join(test);
    if folder.exists() {
        fs::remove_dir_all(&folder)?;
    }
    fs::create_dir_all(&folder)?;
    Ok(fs::canonicalize(folder)?)
}

pub(crate) fn unpacked(root: &Path, archive: &str) -> Done {
    let file = fs::File::open(recorded(archive))?;
    let mut archive = tar::Archive::new(MultiGzDecoder::new(file));
    Ok(archive.unpack(root)?)
}

pub(crate) fn put(path: &Path, bytes: &[u8]) -> Done {
    fs::create_dir_all(path.parent().ok_or("no folder")?)?;
    Ok(fs::write(path, bytes)?)
}

/// Every name below a folder but for `app.lock`, with its mode and what it holds
pub(crate) type Tree = BTreeMap<String, String>;

pub(crate) fn tree(folder: &Path) -> Made<Tree> {
    fn walk(root: &Path, at: &Path, found: &mut Tree) -> Done {
        for entry in fs::read_dir(at)? {
            let path = entry?.path();
            let name = path.strip_prefix(root)?.to_string_lossy().into_owned();
            let meta = fs::symlink_metadata(&path)?;
            let mode = meta.permissions().mode() & 0o777;
            let holds = if meta.is_symlink() {
                format!("to {:?}", fs::read_link(&path)?)
            } else if meta.is_dir() {
                walk(root, &path, found)?;
                format!("{mode:o} folder")
            } else {
                let digest = Sha256::digest(fs::read(&path)?);
                format!("{mode:o} {:?} {:x?}", meta.modified()?, digest.as_slice())
            };
            if name != "app.lock" {
                found.insert(name, holds);
            }
        }
        Ok(())
    }
    let mut found = Tree::new();
    walk(folder, folder, &mut found)?;
    Ok(found)
}

/// What of a tree is not a restore's own: the note, and the folders it makes
pub(crate) fn but_a_restores(tree: Tree) -> Tree {
    let own = |name: &str| {
        name.starts_with(NOTE)
            || name.starts_with("before-restore-")
            || name.starts_with("watch-restored-")
    };
    tree.into_iter().filter(|(name, _)| !own(name)).collect()
}

pub(crate) fn copied(from: &Path, to: &Path) -> Done {
    fs::create_dir_all(to)?;
    for entry in fs::read_dir(from)? {
        let path = entry?.path();
        let target = to.join(path.file_name().ok_or("no name")?);
        let meta = fs::symlink_metadata(&path)?;
        if meta.is_symlink() {
            symlink(fs::read_link(&path)?, &target)?;
        } else if meta.is_dir() {
            copied(&path, &target)?;
            fs::set_permissions(&target, meta.permissions())?;
        } else {
            fs::copy(&path, &target)?;
            fs::File::options()
                .write(true)
                .open(&target)?
                .set_modified(meta.modified()?)?;
        }
    }
    Ok(())
}

/// The steps `run` comes to, in order
pub(crate) fn steps<T>(run: impl FnOnce() -> T) -> (T, Vec<String>) {
    let seen = Rc::new(RefCell::new(Vec::new()));
    let told = Rc::clone(&seen);
    let hook: Hook = Box::new(move |step| told.borrow_mut().push(step.to_owned()));
    HOOK.set(Some(hook));
    let got = run();
    HOOK.set(None);
    let steps = seen.take();
    (got, steps)
}

/// `run` with `then` done at the `nth` time it comes to `step`, counted from 0. Says whether `then` was done
pub(crate) fn at<T>(
    step: &'static str,
    nth: usize,
    then: impl FnOnce() -> Done + 'static,
    run: impl FnOnce() -> T,
) -> (T, bool) {
    let done = Rc::new(std::cell::Cell::new(false));
    let told = Rc::clone(&done);
    let (mut then, mut seen) = (Some(then), 0);
    let hook: Hook = Box::new(move |reached| {
        if reached == step {
            seen += 1;
            if seen == nth + 1
                && let Some(then) = then.take()
            {
                told.set(then().is_ok());
            }
        }
    });
    HOOK.set(Some(hook));
    let got = run();
    HOOK.set(None);
    (got, done.get())
}

/// The folder this process is to work on where it is one of [`stopped_at_each`]'s, which ends at its step
pub(crate) fn to_be_stopped() -> Made<Option<PathBuf>> {
    let Some(root) = std::env::var_os(ROOT) else {
        return Ok(None);
    };
    let mut left: usize = std::env::var(AT)?.parse()?;
    let hook: Hook = Box::new(move |_| {
        if left == 0 {
            std::process::exit(STOPPED);
        }
        left -= 1;
    });
    HOOK.set(Some(hook));
    Ok(Some(root.into()))
}

/// Runs the test `name` again in a process of its own for each of the steps `run` comes to on a copy of `from`, on a
/// copy of its own, and gives `look` the folder it left and the step it was stopped at. Returns the steps
pub(crate) fn stopped_at_each<T>(
    name: &str,
    from: &Path,
    run: impl FnOnce(&Path) -> T,
    mut look: impl FnMut(&Path, &str) -> Done,
) -> Made<Vec<String>> {
    let root = from.with_extension("stopped");
    let again = || -> Done {
        if root.exists() {
            fs::remove_dir_all(&root)?;
        }
        copied(from, &root)
    };
    again()?;
    let (_, steps) = steps(|| run(&root));
    for (at, step) in steps.iter().enumerate() {
        again()?;
        let status = own_binary(&[])?
            .args([name, "--exact", "--nocapture"])
            .env(ROOT, &root)
            .env(AT, at.to_string())
            .status()?;
        assert_eq!(status.code(), Some(STOPPED), "{at} {step}");
        look(&root, step).map_err(|error| format!("{at} {step}: {error}"))?;
    }
    fs::remove_dir_all(&root)?;
    Ok(steps)
}

#[test]
fn a_copy_is_the_same_tree_and_a_change_shows() -> Done {
    let root = empty("kit")?;
    let (from, to) = (root.join("from"), root.join("to"));
    put(&from.join("watch/day.json"), b"{}")?;
    put(&from.join(NOTE), b"{}")?;
    symlink("day.json", from.join("watch/last.json"))?;
    copied(&from, &to)?;
    assert_eq!(tree(&from)?, tree(&to)?);
    assert_eq!(tree(&to)?.len(), 4);
    assert!(!but_a_restores(tree(&to)?).contains_key(NOTE));
    put(&to.join("watch/day.json"), b"[]")?;
    assert_ne!(tree(&from)?, tree(&to)?);
    Ok(())
}
