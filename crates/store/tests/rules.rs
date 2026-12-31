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
    "File>::create",
    "create_dir",
    "remove_file",
    "remove_dir",
    "fs::write",
    "fs::copy",
    "fs::rename",
    "fs::hard_link",
    "OpenOptions::create",
    ".truncate(",
    "DirBuilder",
    "fs::*",
    "fs as ",
    "File as ",
];

/// What of `std::fs` may not be imported by name in braces either
const NOT_BY_NAME: &[&str] = &["write", "copy", "rename", "hard_link"];

/// What only `files.rs` may name, as whole words: the vault's writers, and what `std` does to a file beside
/// [`FILES_ALONE`]
const WORDS_ALONE: &[&str] = &["write_file", "write_stream", "set_permissions", "symlink"];

/// The files that may open a database
const OPENS_A_DATABASE: &[&str] = &["open.rs", "schema.rs", "gate.rs"];

/// The files that may read one of the person's own export files, unsealed: none yet
const READS_ORIGINALS: &[&str] = &[];

fn has_word(code: &str, word: &str) -> bool {
    code.split(|c: char| !(c.is_ascii_alphanumeric() || c == '_'))
        .any(|found| found == word)
}

/// Each way the `fs::{..}` imports of `code` get round [`FILES_ALONE`]: a call by its name alone, the module under
/// another name, or all of it
fn imported_in_braces(code: &str) -> Vec<String> {
    let mut found = Vec::new();
    for after in code.split("fs::{").skip(1) {
        for item in after.split('}').next().unwrap_or_default().split(',') {
            let mut words = item.trim_ascii().split(' ');
            let (first, then) = (words.next().unwrap_or_default(), words.next());
            if NOT_BY_NAME.contains(&first) || first == "*" {
                found.push(format!("fs::{{{first}}}"));
            } else if first == "self" && then == Some("as") {
                found.push("fs::{self as}".to_owned());
            }
        }
    }
    found
}

/// Whether `code` opens a file in a way that makes it where it isn't there
fn opens_with_create(code: &str) -> bool {
    (code.contains("OpenOptions") || code.contains("File::options"))
        && [".create(", ".create_new(", ".append("]
            .iter()
            .any(|call| code.contains(call))
}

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
            .replace(":: ", "::")
            .replace(" (", "(");
        for shown in ["pub use rusqlite", "pub use::rusqlite", "pub extern crate"] {
            if code.contains(shown) {
                found.push(format!("{name}: {shown}"));
            }
        }
        if has_word(&code, "read_original") && !READS_ORIGINALS.contains(&name.as_str()) {
            found.push(format!("{name}: read_original"));
        }
        if name == "files.rs" {
            continue;
        }
        // the second is a way of calling the first that it would not show
        for opens in ["Connection::open", "Connection as "] {
            if code.contains(opens) && !OPENS_A_DATABASE.contains(&name.as_str()) {
                found.push(format!("{name}: {opens}"));
            }
        }
        // each makes a database file from SQL
        let upper = code.to_ascii_uppercase();
        if upper.contains("VACUUM INTO") {
            found.push(format!("{name}: VACUUM INTO"));
        }
        // the schema has a column of that name: that one definition is no statement
        let attaching = match name.as_str() {
            "schema.sql" => upper.replace(" ATTACH TEXT,", " "),
            _ => upper,
        };
        if has_word(&attaching, "ATTACH") {
            found.push(format!("{name}: ATTACH"));
        }
        for word in WORDS_ALONE {
            if has_word(&code, word) {
                found.push(format!("{name}: {word}"));
            }
        }
        for call in FILES_ALONE {
            if code.contains(call) {
                found.push(format!("{name}: {call}"));
            }
        }
        for import in imported_in_braces(&code) {
            found.push(format!("{name}: {import}"));
        }
        if opens_with_create(&code) {
            found.push(format!("{name}: OpenOptions with create"));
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
                "j.rs",
                "fn f() { OpenOptions::new().write(true) .create(true); }\n",
            ),
            (
                "k.rs",
                "fn f() { File::options()\n    .create_new(true); }\n",
            ),
            ("l.rs", "fn f() { OpenOptions::new().append(true); }\n"),
            (
                "m.rs",
                "fn f() { OpenOptions::new().read(true); File::options().write(true); }\n",
            ),
            ("n.rs", "fn f() { std::fs::copy(a, b); io::copy(c, d) }\n"),
            (
                "o.rs",
                "use std::fs::{self as disk};\nfn f() { disk::write(a, b) }\n",
            ),
            ("p.rs", "use std::fs::{self, *};\n"),
            ("q.rs", "fn f() { fs::rename(a, b); fs::hard_link(a, b) }\n"),
            ("r.rs", "use std::fs::{copy as c, rename,\n hard_link};\n"),
            ("s.rs", "fn f() { vault::stream::write_file(a, r, b) }\n"),
            (
                "t.rs",
                "use vault::stream::{write_stream as w, read_file};\n",
            ),
            (
                "u.rs",
                "fn f() { Connection::open(a); Connection::open_with_flags(a, b) }\n",
            ),
            ("open.rs", "fn f() { Connection::open(a) }\n"),
            ("schema.rs", "fn f() { Connection::open(a) }\n"),
            ("gate.rs", "fn f() { Connection::open(a) }\n"),
            ("v.rs", "const A: &str = \"vacuum into ?1\";\n"),
            ("w.rs", "fn f() { OpenOptions::new().truncate (true) }\n"),
            ("x.rs", "fn f() { options.map(OpenOptions::create) }\n"),
            (
                "y.rs",
                "fn f() { fs::copy (a, b); File::options().create (true) }\n",
            ),
            (
                "z.rs",
                "use std::fs::set_permissions;\nuse std::os::unix::fs::symlink;\n",
            ),
            (
                "za.rs",
                "fn f() { file.set_permissions(p); symlink(a, b); fs::symlink_metadata(a) }\n",
            ),
            ("zb.rs", "fn f() { vault::stream::read_original(a, 1) }\n"),
            ("zc.rs", "use rusqlite::{Connection as Db, Row};\n"),
            (
                "zd.rs",
                "const A: &str = \"attach database ?1 AS other\";\n",
            ),
            (
                "ze.rs",
                "fn f() { <File> ::create(a); <std::fs::File>::create_new(a) }\n",
            ),
            (
                "zf.rs",
                "fn attached() { let detach = \"DETACH other\"; }\n",
            ),
            (
                "files.rs",
                "fn f() { OpenOptions::new().create(true); std::fs::write(a, b); std::fs::remove_file(a); }\npub use rusqlite::Row;\n",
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
            (
                "schema.sql",
                "CREATE TABLE a(\n  attach TEXT,\n  b);\nATTACH 'x' AS y;\n",
            ),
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
            "j.rs: OpenOptions with create",
            "k.rs: OpenOptions with create",
            "l.rs: OpenOptions with create",
            "n.rs: fs::copy",
            "o.rs: fs::{self as}",
            "p.rs: fs::{*}",
            "q.rs: fs::hard_link",
            "q.rs: fs::rename",
            "r.rs: fs::{copy}",
            "r.rs: fs::{hard_link}",
            "r.rs: fs::{rename}",
            "rows/h.rs: pub use::rusqlite",
            "s.rs: write_file",
            "schema.sql: ATTACH",
            "t.rs: write_stream",
            "u.rs: Connection::open",
            "v.rs: VACUUM INTO",
            "w.rs: .truncate(",
            "x.rs: OpenOptions::create",
            "y.rs: OpenOptions with create",
            "y.rs: fs::copy",
            "z.rs: set_permissions",
            "z.rs: symlink",
            "za.rs: set_permissions",
            "za.rs: symlink",
            "zb.rs: read_original",
            "zc.rs: Connection as ",
            "zd.rs: ATTACH",
            "ze.rs: File>::create",
        ]
    );
    Ok(())
}
