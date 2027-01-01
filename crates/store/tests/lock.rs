//! The lock, beside Python holding `flock` as 0.4.2 does, and beside another Rust app

mod common;

use std::fs;
use std::os::unix::fs::{PermissionsExt, symlink};
use std::sync::mpsc;
use std::thread;
use std::time::Duration;

use common::{Done, Python, scratch, snapshot};
use store::error::{Refusal, StoreError};
use store::gate::{enter, look};
use store::lock::{Holder, holder, take};
use store::open::{Options, Store};
use store::schema::Version;
use vault::key::{DataKey, Keyring};

/// A command beside the app, as one starts
fn command(data: &std::path::Path) -> Result<Store, StoreError> {
    let keys = Keyring::handed_over(vec![DataKey::from_bytes([1; 32])])?;
    Store::beside(data, keys, Options::server(0, Version::FIRST))
}

#[test]
fn held_by_nobody_it_is_taken() -> Done {
    let data = scratch("nobody")?;
    assert_eq!(holder(&data)?, Holder::Nobody);
    // asking never makes the file
    assert!(!data.join("app.lock").exists());
    let lock = take(&data).map_err(StoreError::from)?;
    let made = fs::metadata(data.join("app.lock"))?;
    assert_eq!((made.len(), made.permissions().mode() & 0o777), (0, 0o600));
    assert_eq!(holder(&data)?, Holder::Rust);
    drop(lock);
    let before = snapshot(&data)?;
    assert_eq!(holder(&data)?, Holder::Nobody);
    // the file that is there is taken as it is
    let command = take(&data).map_err(StoreError::from)?;
    assert_eq!(holder(&data)?, Holder::Rust);
    drop(command);
    assert_eq!(snapshot(&data)?, before);
    Ok(())
}

#[test]
fn beside_the_python_app_everything_is_refused() -> Done {
    let data = scratch("python_app")?;
    let python = Python::app(&data)?;
    assert_eq!(holder(&data)?, Holder::Python);
    assert_eq!(take(&data).err(), Some(Refusal::PythonRunning));
    assert_eq!(enter(&data, None).err(), Some(Refusal::PythonRunning));
    assert_eq!(command(&data).err(), Some(Refusal::PythonRunning.into()));
    python.end()?;
    assert!(take(&data).is_ok());
    Ok(())
}

#[test]
fn beside_the_rust_app_only_a_command_goes_on() -> Done {
    let data = scratch("rust_app")?;
    let app = take(&data).map_err(StoreError::from)?;
    assert_eq!(take(&data).err(), Some(Refusal::Running));
    // the gate says who has it, which is when a command goes beside the app
    assert_eq!(enter(&data, None).err(), Some(Refusal::Running));
    assert_eq!(holder(&data)?, Holder::Rust);
    drop(app);
    assert!(take(&data).is_ok());
    Ok(())
}

#[test]
fn python_restores_question_is_refused_while_we_run() -> Done {
    let data = scratch("question")?;
    let _app = take(&data).map_err(StoreError::from)?;
    // backup._app_is_running
    let mut python = Python::start(
        &data,
        "try:\n    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)\n    say('not running')\nexcept BlockingIOError:\n    say('running')",
    )?;
    assert_eq!(python.said()?, "running");
    python.end()
}

#[test]
fn python_start_waits() -> Done {
    let data = scratch("start_waits")?;
    let app = take(&data).map_err(StoreError::from)?;
    let mut python = Python::start(
        &data,
        "say('asking')\nfcntl.flock(f, fcntl.LOCK_SH)\nsay('held')",
    )?;
    assert_eq!(python.said()?, "asking");
    let (tell, heard) = mpsc::channel();
    let listening = thread::spawn(move || {
        let said = python.said().unwrap_or_default();
        tell.send(said).ok();
        python.end().ok();
    });
    assert!(heard.recv_timeout(Duration::from_millis(300)).is_err());
    drop(app);
    assert_eq!(heard.recv_timeout(Duration::from_secs(10))?, "held");
    listening.join().map_err(|_| "the listener")?;
    Ok(())
}

#[test]
fn two_rust_apps_one_wins() -> Done {
    for round in 0..20 {
        let data = scratch("two_apps")?;
        let asked: Vec<_> = (0..2)
            .map(|_| {
                let data = data.clone();
                thread::spawn(move || take(&data))
            })
            .collect();
        let got: Vec<_> = asked
            .into_iter()
            .map(|one| one.join().map_err(|_| "a thread"))
            .collect::<Result<_, _>>()?;
        let won = got.iter().filter(|one| one.is_ok()).count();
        let lost = got
            .iter()
            .filter(|one| one.as_ref().err() == Some(&Refusal::Running))
            .count();
        assert_eq!((won, lost), (1, 1), "round {round}");
    }
    Ok(())
}

#[test]
fn a_lock_that_is_no_ordinary_file_is_refused() -> Done {
    let refused = |data: &std::path::Path| -> Done {
        let before = snapshot(data)?;
        assert_eq!(take(data).err(), Some(Refusal::CannotWrite));
        assert_eq!(enter(data, None).err(), Some(Refusal::CannotWrite));
        assert_eq!(command(data).err(), Some(Refusal::CannotWrite.into()));
        assert_eq!(holder(data), Err(StoreError::Refused(Refusal::CannotWrite)));
        assert_eq!(snapshot(data)?, before);
        Ok(())
    };
    let data = scratch("lock_link")?;
    fs::write(data.join("target"), b"")?;
    symlink(data.join("target"), data.join("app.lock"))?;
    refused(&data)?;
    let data = scratch("lock_link_to_nothing")?;
    symlink(data.join("nothing"), data.join("app.lock"))?;
    refused(&data)?;
    let data = scratch("lock_folder")?;
    fs::create_dir(data.join("app.lock"))?;
    refused(&data)?;
    // a pipe isn't waited for
    let data = scratch("lock_pipe")?;
    let made = std::process::Command::new("mkfifo")
        .arg(data.join("app.lock"))
        .status()?;
    assert!(made.success());
    refused(&data)
}

/// Another Rust app, or one of its commands: it holds the lock alone
#[test]
fn a_lock_another_process_holds_alone_is_a_rust_app() -> Done {
    let data = scratch("alone_elsewhere")?;
    let mut other = Python::start(
        &data,
        "fcntl.flock(f, fcntl.LOCK_EX)\nsay('held')\nsys.stdin.readline()",
    )?;
    assert_eq!(other.said()?, "held");
    let before = snapshot(&data)?;
    assert_eq!(look(&data, None), Err(Refusal::Running));
    assert_eq!(enter(&data, None).err(), Some(Refusal::Running));
    assert_eq!(take(&data).err(), Some(Refusal::Running));
    assert_eq!(holder(&data)?, Holder::Rust);
    assert_eq!(snapshot(&data)?, before);
    other.end()
}
