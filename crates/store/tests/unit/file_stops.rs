//! A write stopped at each of its steps, by ending the process there

use std::error::Error;
use std::fs;
use std::os::unix::fs::PermissionsExt;
use std::path::PathBuf;

use super::*;
use crate::again::own_binary;

const HERE: &str = "STORE_STOPS_HERE";

/// Under the umask the tests run with, which on its own leaves others reading what is made
#[test]
fn a_folder_is_the_owners_alone_from_its_first_moment() -> Result<(), Box<dyn Error>> {
    if let Some(root) = std::env::var_os(HERE).map(PathBuf::from) {
        make_folders(&root.join("made"))?;
        return Ok(());
    }
    let root = std::env::temp_dir().join(format!("store-folder-{}", std::process::id()));
    fs::create_dir_all(&root)?;
    let status = own_binary(&[])?
        .args([
            "files::stops::a_folder_is_the_owners_alone_from_its_first_moment",
            "--exact",
        ])
        .env(HERE, &root)
        .env(STOP_AT, "folder")
        .status()?;
    assert_eq!(status.code(), Some(STOPPED));
    let mode = fs::metadata(root.join("made"))?.permissions().mode();
    assert_eq!(mode & 0o077, 0);
    fs::remove_dir_all(&root)?;
    Ok(())
}

#[test]
fn a_stop_before_the_rename_leaves_the_old_file() -> Result<(), Box<dyn Error>> {
    if let Some(root) = std::env::var_os(HERE).map(PathBuf::from) {
        write_private(&root.join("file"), b"new")?;
        return Ok(());
    }
    for (step, there, held) in [
        ("opened", "old", Some("")),
        ("made", "old", Some("")),
        ("written", "old", Some("new")),
        ("synced", "old", Some("new")),
        ("renamed", "new", None),
    ] {
        let root = std::env::temp_dir().join(format!("store-write-{step}-{}", std::process::id()));
        let inside = root.join("profiles/1");
        fs::create_dir_all(&inside)?;
        fs::write(inside.join("file"), "old")?;
        let status = own_binary(&[])?
            .args([
                "files::stops::a_stop_before_the_rename_leaves_the_old_file",
                "--exact",
            ])
            .env(HERE, &inside)
            .env(STOP_AT, step)
            .status()?;
        assert_eq!(status.code(), Some(STOPPED), "{step}");
        assert_eq!(fs::read_to_string(inside.join("file"))?, there, "{step}");
        let mut left = Vec::new();
        for entry in fs::read_dir(&inside)? {
            let path = entry?.path();
            if !path.ends_with("file") {
                left.push(path);
            }
        }
        assert_eq!(left.len(), usize::from(held.is_some()), "{step}");
        for path in &left {
            assert_eq!(fs::metadata(path)?.permissions().mode() & 0o777, 0o600);
            assert_eq!(Some(fs::read_to_string(path)?.as_str()), held, "{step}");
        }
        // the next start clears what was left
        let cleared = clear_temporaries(&Folder::new(&root));
        assert_eq!(cleared, u64::from(held.is_some()), "{step}");
        assert_eq!(fs::read_dir(&inside)?.count(), 1, "{step}");
        fs::remove_dir_all(&root)?;
    }
    Ok(())
}
