//! Profile folders a database never made

use std::error::Error;
use std::fs;
use std::io;
use std::os::unix::fs::{PermissionsExt, symlink};
use std::path::{Path, PathBuf};

use store::profiles::unknown_folders;

type Done = Result<(), Box<dyn Error>>;

/// An empty folder of this test's own
fn scratch(name: &str) -> io::Result<PathBuf> {
    let root = Path::new(env!("CARGO_TARGET_TMPDIR")).join(format!("profiles_{name}"));
    if root.exists() {
        fs::remove_dir_all(&root)?;
    }
    fs::create_dir_all(&root)?;
    Ok(root)
}

fn put(path: &Path) -> io::Result<()> {
    fs::create_dir_all(path.parent().unwrap_or(path))?;
    fs::write(path, "x")
}

#[test]
fn folders_above_the_ids_given_out_with_a_file_are_counted() -> Done {
    let data = scratch("counted")?;
    assert_eq!(unknown_folders(&data, 0)?, 0);
    for path in [
        "1/journal/a",
        "3/a",
        ".deleting-4/uploads/1/a",
        "99999999999999999999/a",
    ] {
        put(&data.join("profiles").join(path))?;
    }
    assert_eq!(unknown_folders(&data, 0)?, 4);
    assert_eq!(unknown_folders(&data, 1)?, 3);
    assert_eq!(unknown_folders(&data, 3)?, 2);
    assert_eq!(unknown_folders(&data, 4)?, 1);
    Ok(())
}

#[test]
fn a_number_not_as_the_app_writes_it_is_counted_whatever_was_given_out() -> Done {
    let data = scratch("as_written")?;
    for path in [
        "007/a",
        "0/a",
        ".deleting-05/a",
        "9007199254740993/a",
        "99999999999999999999/a",
    ] {
        put(&data.join("profiles").join(path))?;
    }
    fs::create_dir_all(data.join("profiles/008"))?;
    put(&data.join("profiles/6/a"))?;
    assert_eq!(unknown_folders(&data, 100)?, 5);
    assert_eq!(unknown_folders(&data, 5)?, 6);
    Ok(())
}

#[test]
fn an_empty_unknown_folder_is_no_reason() -> Done {
    let data = scratch("empty")?;
    fs::create_dir_all(data.join("profiles/5/uploads/1"))?;
    fs::create_dir_all(data.join("profiles/.deleting-6"))?;
    assert_eq!(unknown_folders(&data, 0)?, 0);
    Ok(())
}

#[test]
fn a_folder_that_cant_be_read_is_taken_to_hold_a_file() -> Done {
    let data = scratch("unreadable")?;
    let shut = data.join("profiles/5/shut");
    fs::create_dir_all(&shut)?;
    fs::set_permissions(&shut, fs::Permissions::from_mode(0o000))?;
    // root reads it whatever its mode
    let read = fs::read_dir(&shut).is_ok();
    let counted = unknown_folders(&data, 0);
    fs::set_permissions(&shut, fs::Permissions::from_mode(0o700))?;
    assert_eq!(counted?, u64::from(!read));
    Ok(())
}

#[test]
fn only_numbered_folders_count_and_no_link_is_one() -> Done {
    let root = scratch("others")?;
    let data = root.join("data");
    let outside = root.join("outside");
    put(&outside.join("a"))?;
    for path in ["old/a", "-7/a", "7x/a", ".deleting-/a", "\u{0667}/a", "8"] {
        put(&data.join("profiles").join(path))?;
    }
    symlink(&outside, data.join("profiles/9"))?;
    assert_eq!(unknown_folders(&data, 0)?, 0);
    // inside a numbered folder, a link to a folder holds nothing and a link to a file does
    fs::create_dir_all(data.join("profiles/10"))?;
    symlink(&outside, data.join("profiles/10/folder"))?;
    assert_eq!(unknown_folders(&data, 0)?, 0);
    fs::create_dir_all(data.join("profiles/11"))?;
    symlink(outside.join("a"), data.join("profiles/11/file"))?;
    assert_eq!(unknown_folders(&data, 0)?, 1);
    Ok(())
}
