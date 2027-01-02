//! A backup put in place: what another does meanwhile, a file system without hard links, a full disk, and a stop at
//! each step

use std::error::Error;
use std::fs;
use std::io::Write;
use std::os::unix::fs::symlink;
use std::path::{Path, PathBuf};
use std::sync::Barrier;
use std::thread;
use std::time::Duration;

use super::*;
use crate::again::own_binary;
use crate::files::{HOOK, Hook, NO_LINKS, STOP_AT, STOPPED};

type Done = Result<(), Box<dyn Error>>;
type Made<T> = Result<T, Box<dyn Error>>;

const NAME: &str = "sanguity-backup-20261115-120000.tar.gz";
const HERE: &str = "STORE_OFFSITE_HERE";

fn name(text: &str) -> Result<Name, OffsiteError> {
    Name::parse(text).ok_or(OffsiteError::Name)
}

fn scratch(test: &str) -> Made<PathBuf> {
    let folder = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../target/tmp/unit-offsite")
        .join(test);
    if folder.exists() {
        fs::remove_dir_all(&folder)?;
    }
    fs::create_dir_all(&folder)?;
    Ok(fs::canonicalize(folder)?)
}

fn listing(folder: &Path) -> std::io::Result<Vec<String>> {
    let mut found: Vec<String> = fs::read_dir(folder)?
        .map(|entry| Ok(entry?.file_name().to_string_lossy().into_owned()))
        .collect::<std::io::Result<_>>()?;
    found.sort();
    Ok(found)
}

/// `bytes` as a backup of a run's own, put in place in `folder`
fn placed(folder: &Path, bytes: &[u8]) -> Result<Placed, OffsiteError> {
    let backups = Backups::open(folder)?;
    let work = backups.working()?;
    let own = name("fetched")?;
    work.new_file(&own)?.write_all(bytes)?;
    place(&own, &work, &name(NAME)?)
}

/// `run` with `then` done once, at the first `step` it comes to; an error of `then`'s fails the test
fn at<T>(step: &'static str, then: impl FnOnce() -> Done + 'static, run: impl FnOnce() -> T) -> T {
    let mut then = Some(then);
    let hook: Hook = Box::new(move |reached| {
        if reached == step
            && let Some(then) = then.take()
        {
            let done = then();
            assert!(done.is_ok(), "{done:?}");
        }
    });
    HOOK.set(Some(hook));
    let got = run();
    HOOK.set(None);
    got
}

fn place_with(links: bool, test: &str) -> Done {
    NO_LINKS.set(!links);
    let root = scratch(test)?;
    let there = root.join(NAME);
    assert_eq!(placed(&root, b"first")?, Placed::Placed);
    assert_eq!(fs::read(&there)?, b"first");
    assert_eq!(placed(&root, b"first")?, Placed::Same);
    // of the same length, and of another
    assert_eq!(placed(&root, b"other")?, Placed::Different);
    assert_eq!(placed(&root, b"another")?, Placed::Different);
    assert_eq!(fs::read(&there)?, b"first");
    fs::remove_file(&there)?;

    // a link is neither followed nor taken over, wherever it leads
    fs::write(root.join("elsewhere"), b"first")?;
    fs::write(root.join("empty"), b"")?;
    for to in ["elsewhere", "nowhere", "empty"] {
        symlink(root.join(to), &there)?;
        assert_eq!(placed(&root, b"first")?, Placed::Different, "{to}");
        assert!(there.is_symlink(), "{to}");
        fs::remove_file(&there)?;
    }
    fs::create_dir(&there)?;
    assert_eq!(placed(&root, b"first")?, Placed::Different);
    fs::remove_dir(&there)?;

    // a name that a stop left taken is gone over
    fs::write(&there, b"")?;
    assert_eq!(placed(&root, b"first")?, Placed::Placed);
    assert_eq!(fs::read(&there)?, b"first");
    assert_eq!(listing(&root)?, ["elsewhere", "empty", NAME]);
    NO_LINKS.set(false);
    Ok(())
}

#[test]
fn place_never_overwrites() -> Done {
    place_with(true, "place_links")
}

#[test]
fn place_never_overwrites_without_hard_links() -> Done {
    place_with(false, "place_no_links")
}

/// Many at once, each with a backup of its own: one is placed and the others are told of another
#[test]
fn place_never_overwrites_when_two_run_at_once() -> Done {
    const RUNS: usize = 8;
    for (links, taken) in [(true, false), (true, true), (false, false), (false, true)] {
        for round in 0..10 {
            let root = scratch(&format!("at_once_{links}_{taken}"))?;
            if taken {
                fs::write(root.join(NAME), b"")?;
            }
            let start = Barrier::new(RUNS);
            let run = |own: usize| {
                NO_LINKS.set(!links);
                start.wait();
                placed(&root, format!("run {own}").as_bytes())
            };
            let got: Vec<_> = thread::scope(|scope| {
                let run = &run;
                let all: Vec<_> = (0..RUNS).map(|own| scope.spawn(move || run(own))).collect();
                all.into_iter().map(|one| one.join()).collect()
            });
            let mut won = Vec::new();
            for (own, one) in got.into_iter().enumerate() {
                match one.map_err(|_| "a run panicked")?? {
                    Placed::Placed => won.push(own),
                    other => assert_eq!(other, Placed::Different),
                }
            }
            assert_eq!(won.len(), 1, "{links} {taken} {round}: {won:?}");
            let there = fs::read_to_string(root.join(NAME))?;
            assert_eq!(there, format!("run {}", won[0]));
            assert_eq!(listing(&root)?, [NAME]);
        }
    }
    Ok(())
}

/// Another that is between taking the name and moving its backup there is waited for, never gone over
#[test]
fn a_name_another_run_has_taken_is_waited_for() -> Done {
    let root = scratch("taken")?;
    let other = root.clone();
    let (tell, told) = std::sync::mpsc::channel();
    NO_LINKS.set(true);
    let got = at(
        "taken",
        move || {
            thread::spawn(move || {
                NO_LINKS.set(true);
                tell.send(placed(&other, b"second"))
            });
            thread::sleep(Duration::from_millis(200));
            Ok(())
        },
        || placed(&root, b"first"),
    )?;
    NO_LINKS.set(false);
    assert_eq!(got, Placed::Placed);
    assert_eq!(told.recv()??, Placed::Different);
    assert_eq!(fs::read(root.join(NAME))?, b"first");
    Ok(())
}

/// Another program that has the folder for good is not waited for for ever, and nothing is put there beside it
#[test]
fn a_folder_another_has_is_busy() -> Done {
    let root = scratch("busy")?;
    let held = Held::open(&root)?;
    let theirs = held.alone(Duration::ZERO)?;
    let refused = Held::open(&root)?.alone(Duration::from_millis(50)).err();
    assert_eq!(refused, Some(StoreError::Busy));
    // nor is anything put in place there without it, where a second name can't be given
    NO_LINKS.set(true);
    let refused = placed(&root, b"first");
    assert_eq!(refused, Err(StoreError::Busy.into()));
    assert_eq!(listing(&root)?, Vec::<String>::new());
    drop(theirs);
    let got = placed(&root, b"first");
    NO_LINKS.set(false);
    assert_eq!(got?, Placed::Placed);
    Ok(())
}

/// The name is let go of again, and a file put there meanwhile stays
#[test]
fn a_move_that_fails_leaves_no_name_taken() -> Done {
    for meanwhile in [false, true] {
        let root = scratch("move_fails")?;
        let there = root.clone();
        NO_LINKS.set(true);
        let got = at(
            "taken",
            move || {
                for name in listing(&there)? {
                    if name.starts_with(WORK) {
                        fs::remove_file(there.join(name).join("fetched"))?;
                    }
                }
                if meanwhile {
                    fs::write(there.join(NAME), b"mine")?;
                }
                Ok(())
            },
            || placed(&root, b"first"),
        );
        NO_LINKS.set(false);
        assert_eq!(got, Err(StoreError::Io(ErrorKind::NotFound).into()));
        let left: &[&str] = if meanwhile { &[NAME] } else { &[] };
        assert_eq!(listing(&root)?, left);
    }
    Ok(())
}

/// Whoever can write in the backups folder puts one of their own where the working folder was
#[test]
fn a_run_works_in_the_folder_it_made() -> Done {
    let root = scratch("moved")?;
    fs::write(root.join(NAME), b"made up")?;
    let other = root.join("other");
    fs::create_dir(&other)?;
    let backups = Backups::open(&root)?;
    let work = backups.working()?;
    let own = work.path(&name("x")?);
    let own = own.parent().ok_or("no folder")?;
    fs::rename(own, root.join("moved"))?;
    symlink(&other, own)?;
    let key = DataKey::from_bytes([7; 32]);
    seal_copy(&name(NAME)?, &key, &work)?;
    let copy = copy_name(&name(NAME)?).ok_or("no name")?;
    fs::remove_file(root.join(NAME))?;
    open_copy(&copy, &Keyring::handed_over(vec![key])?, &work)?;
    assert_eq!(place(&name(NAME)?, &work, &name(NAME)?)?, Placed::Placed);
    assert_eq!(fs::read(root.join(NAME))?, b"made up");
    assert_eq!(listing(&other)?, [""; 0]);
    drop(work);
    assert_eq!(listing(&root.join("moved"))?, [""; 0]);
    Ok(())
}

/// A limit on a file's size stands in for a full disk: a write past it fails
#[test]
fn a_write_that_fails_leaves_nothing() -> Done {
    if let Some(root) = std::env::var_os(HERE).map(PathBuf::from) {
        let too_large = OffsiteError::from(StoreError::Io(ErrorKind::FileTooLarge));
        let backups = Backups::open(&root)?;
        let work = backups.working()?;
        let key = DataKey::from_bytes([7; 32]);
        let copy = copy_name(&name(NAME)?).ok_or("no name")?;
        let sealed = seal_copy(&name(NAME)?, &key, &work);
        assert_eq!(sealed, Err(too_large.clone()));
        assert!(!work.path(&copy).exists());
        fs::rename(root.join("sealed"), work.path(&copy))?;
        let opened = open_copy(&copy, &Keyring::handed_over(vec![key])?, &work);
        assert_eq!(opened, Err(too_large));
        assert!(!work.path(&name(NAME)?).exists());
        return Ok(());
    }
    let root = scratch("full")?;
    fs::write(root.join(NAME), vec![1; 300_000])?;
    {
        let backups = Backups::open(&root)?;
        let work = backups.working()?;
        seal_copy(&name(NAME)?, &DataKey::from_bytes([7; 32]), &work)?;
        let copy = copy_name(&name(NAME)?).ok_or("no name")?;
        fs::rename(work.path(&copy), root.join("sealed"))?;
    }
    // 100 blocks of 512 or 1,024 bytes; the signal that comes with it is ignored
    let script = "trap '' XFSZ; ulimit -f 100; exec \"$@\"";
    // what the child says goes to pipes: a file of the run's own output is one it couldn't write to
    let ran = own_binary(&["sh", "-c", script, "sh"])?
        .args([
            "offsite::tests::a_write_that_fails_leaves_nothing",
            "--exact",
        ])
        .env(HERE, &root)
        .output()?;
    assert!(
        ran.status.success(),
        "{}",
        String::from_utf8_lossy(&ran.stdout)
    );
    assert_eq!(listing(&root)?, [NAME]);
    Ok(())
}

/// The process ended at each step: what has the name is nothing, an empty file or the whole backup, and the next run
/// puts it there
#[test]
fn a_stop_leaves_nothing_a_run_can_not_go_over() -> Done {
    if let Some(root) = std::env::var_os(HERE).map(PathBuf::from) {
        NO_LINKS.set(std::env::var_os("STORE_NO_LINKS").is_some());
        placed(&root, b"first")?;
        return Ok(());
    }
    for (step, links, there) in [
        ("linked", true, "first"),
        ("placed", true, "first"),
        ("taken", false, ""),
        ("placed", false, "first"),
    ] {
        let root = scratch(&format!("stop_{step}_{links}"))?;
        let mut child = own_binary(&[])?;
        if !links {
            child.env("STORE_NO_LINKS", "1");
        }
        let status = child
            .args([
                "offsite::tests::a_stop_leaves_nothing_a_run_can_not_go_over",
                "--exact",
            ])
            .env(HERE, &root)
            .env(STOP_AT, step)
            .status()?;
        assert_eq!(status.code(), Some(STOPPED), "{step}");
        assert_eq!(fs::read_to_string(root.join(NAME))?, there, "{step}");
        NO_LINKS.set(!links);
        let again = placed(&root, b"first")?;
        NO_LINKS.set(false);
        let want = if there.is_empty() {
            Placed::Placed
        } else {
            Placed::Same
        };
        assert_eq!(again, want, "{step}");
        assert_eq!(fs::read(root.join(NAME))?, b"first", "{step}");
    }
    Ok(())
}
