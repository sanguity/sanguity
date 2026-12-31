//! What no compiler holds: SQLite is this crate's alone, and only `files.rs` makes and removes files. Read from the
//! sources as text, so that nothing is depended on

use std::error::Error;
use std::fs;
use std::io;
use std::path::{Path, PathBuf};

type Done = Result<(), Box<dyn Error>>;

fn workspace() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("..")
}

/// Every file under `folder`, but for what cargo builds
fn under(folder: &Path) -> io::Result<Vec<PathBuf>> {
    let mut found = Vec::new();
    for entry in fs::read_dir(folder)? {
        let entry = entry?;
        if entry.file_type()?.is_dir() {
            if entry.file_name() != "target" {
                found.extend(under(&entry.path())?);
            }
        } else {
            found.push(entry.path());
        }
    }
    Ok(found)
}

/// A file's path as written from `root`
fn from(root: &Path, file: &Path) -> String {
    file.strip_prefix(root)
        .unwrap_or(file)
        .to_string_lossy()
        .replace('\\', "/")
}

/// Each manifest line in `root` that brings SQLite in, but for store's own and the version the workspace names
fn others_with_sqlite(root: &Path) -> io::Result<Vec<String>> {
    let mut found = Vec::new();
    for file in under(root)? {
        let name = from(root, &file);
        if !(name == "Cargo.toml" || name.ends_with("/Cargo.toml")) || name == "store/Cargo.toml" {
            continue;
        }
        for line in fs::read_to_string(&file)?.lines().map(str::trim_ascii) {
            let brings = line.contains("rusqlite") || line.contains("libsqlite3");
            let version = name == "Cargo.toml"
                && line.starts_with("rusqlite = ")
                && !line.contains("package");
            if brings && !line.starts_with('#') && !version {
                found.push(format!("{name}: {line}"));
            }
        }
    }
    found.sort();
    Ok(found)
}

/// What only `files.rs` may call, as it is written: making a file or a folder, and removing one. The names after
/// them are ways of calling one of these that the first ones would not show
const FILES_ALONE: &[&str] = &[
    "File::create",
    "create_dir",
    "remove_file",
    "remove_dir",
    "fs::write",
    "DirBuilder",
    "fs::*",
    "fs as ",
    "File as ",
];

/// Each of [`FILES_ALONE`] that a source in `src` has outside `files.rs`, and each `pub use` of SQLite
fn broken_in(src: &Path) -> io::Result<Vec<String>> {
    let mut found = Vec::new();
    for file in under(src)? {
        let name = from(src, &file);
        let code: Vec<String> = fs::read_to_string(&file)?
            .lines()
            .map(str::trim_ascii)
            .filter(|line| !line.starts_with("//"))
            .map(str::to_owned)
            .collect();
        // one space, and none around `::`, however it was laid out
        let code = code
            .join(" ")
            .split_ascii_whitespace()
            .collect::<Vec<_>>()
            .join(" ")
            .replace(" ::", "::")
            .replace(":: ", "::");
        for shown in ["pub use rusqlite", "pub use::rusqlite", "pub extern crate"] {
            if code.contains(shown) {
                found.push(format!("{name}: {shown}"));
            }
        }
        if name == "files.rs" {
            continue;
        }
        for call in FILES_ALONE {
            if code.contains(call) {
                found.push(format!("{name}: {call}"));
            }
        }
        // `use std::fs::{.., write}`
        let imports_write = code.split("fs::{").skip(1).any(|after| {
            after
                .split('}')
                .next()
                .unwrap_or_default()
                .split(',')
                .any(|item| item.trim_ascii().split(' ').next() == Some("write"))
        });
        if imports_write {
            found.push(format!("{name}: fs::{{write}}"));
        }
    }
    found.sort();
    Ok(found)
}

/// A folder of these files, to hold the rules to
fn made_up(name: &str, files: &[(&str, &str)]) -> io::Result<PathBuf> {
    let root = Path::new(env!("CARGO_TARGET_TMPDIR")).join(name);
    if root.exists() {
        fs::remove_dir_all(&root)?;
    }
    for (path, text) in files {
        let path = root.join(path);
        fs::create_dir_all(path.parent().unwrap_or(&root))?;
        fs::write(path, text)?;
    }
    Ok(root)
}

#[test]
fn rusqlite_is_a_dependency_of_store_alone() -> Done {
    assert_eq!(others_with_sqlite(&workspace())?, Vec::<String>::new());
    let root = made_up(
        "rules_manifests",
        &[
            (
                "Cargo.toml",
                "rusqlite = { version = \"1\" }\ndb = { package = \"rusqlite\" }\n",
            ),
            ("store/Cargo.toml", "rusqlite.workspace = true\n"),
            ("actions/Cargo.toml", "  rusqlite.workspace = true\n"),
            ("server/Cargo.toml", "[dev-dependencies.libsqlite3-sys]\n"),
            ("vault/Cargo.toml", "# rusqlite\n"),
            ("target/x/Cargo.toml", "rusqlite = \"1\"\n"),
        ],
    )?;
    assert_eq!(
        others_with_sqlite(&root)?,
        [
            "Cargo.toml: db = { package = \"rusqlite\" }",
            "actions/Cargo.toml: rusqlite.workspace = true",
            "server/Cargo.toml: [dev-dependencies.libsqlite3-sys]",
        ]
    );
    Ok(())
}

#[test]
fn only_files_rs_makes_and_removes_files() -> Done {
    assert_eq!(
        broken_in(&workspace().join("store/src"))?,
        Vec::<String>::new()
    );
    let root = made_up(
        "rules_sources",
        &[
            (
                "files.rs",
                "fn f() { std::fs::write(a, b); std::fs::remove_file(a); }\npub use rusqlite::Row;\n",
            ),
            ("a.rs", "// File::create\n/// fs::write\nfn f() {}\n"),
            (
                "b.rs",
                "use std::fs::File;\nfn f() { File ::\n create(a) }\n",
            ),
            ("c.rs", "fn f() { fs::create_dir_all(a); create_dir(b) }\n"),
            ("d.rs", "use std::fs::{self,\n    write};\n"),
            (
                "e.rs",
                "use std::fs::remove_dir_all as gone;\nuse std::fs::remove_file;\n",
            ),
            ("f.rs", "fn f() { fs::write(a, b); DirBuilder::new() }\n"),
            (
                "g.rs",
                "use std::fs as disk;\nuse std::fs::File as F;\nuse std::fs::*;\n",
            ),
            ("rows/h.rs", "pub  use ::rusqlite::Row;\n"),
            ("i.rs", "use std::fs::{self, read};\nfn write() {}\n"),
        ],
    )?;
    assert_eq!(
        broken_in(&root)?,
        [
            "b.rs: File::create",
            "c.rs: create_dir",
            "d.rs: fs::{write}",
            "e.rs: remove_dir",
            "e.rs: remove_file",
            "f.rs: DirBuilder",
            "f.rs: fs::write",
            "files.rs: pub use rusqlite",
            "g.rs: File as ",
            "g.rs: fs as ",
            "g.rs: fs::*",
            "rows/h.rs: pub use::rusqlite",
        ]
    );
    Ok(())
}
