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

/// Each manifest in `root` that turns on the store's `fuzzing` feature, which makes `raw` there
fn with_fuzzing(root: &Path) -> io::Result<Vec<String>> {
    let mut found = Vec::new();
    for file in under(root)? {
        let name = from(root, &file);
        if !(name == "Cargo.toml" || name.ends_with("/Cargo.toml")) {
            continue;
        }
        let text = fs::read_to_string(&file)?;
        let mut lines = text.lines().map(str::trim_ascii);
        if lines.any(|line| !line.starts_with('#') && line.contains("fuzzing")) {
            found.push(name);
        }
    }
    found.sort();
    Ok(found)
}

/// Each manifest in `root` but the fuzz targets' that names the feature where it isn't for tests alone: anywhere but
/// under `[dev-dependencies]`, and the store's own naming of it
fn with_fuzzing_shipped(root: &Path) -> io::Result<Vec<String>> {
    let mut found = Vec::new();
    for name in with_fuzzing(root)? {
        if name.starts_with("fuzz/") {
            continue;
        }
        let text = fs::read_to_string(root.join(&name))?;
        let mut section = "";
        for line in text.lines().map(str::trim_ascii) {
            if line.starts_with('[') {
                section = line;
            }
            let named = !line.starts_with('#') && line.contains("fuzzing");
            let defined =
                name == "store/Cargo.toml" && section == "[features]" && line == "fuzzing = []";
            if named && section != "[dev-dependencies]" && !defined {
                found.push(name.clone());
            }
        }
    }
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
const WORDS_ALONE: &[&str] = &[
    "write_file",
    "write_stream",
    "set_permissions",
    "symlink",
    // the calls below a held folder, which make, remove and rename
    "rustix",
];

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
        if DECIDE.contains(&name.as_str()) {
            for table in read_from_an_index(&fs::read_to_string(&file)?) {
                found.push(format!("{name}: {table} not read from the table"));
            }
        }
        if hands_out_a_connection(&code) {
            found.push(format!("{name}: a public Connection"));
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
        // the schema has a column of that name: its definition and its declaration are no statements
        let attaching = match name.as_str() {
            "schema.sql" => upper.replace(" ATTACH TEXT,", " "),
            "rows/held.rs" => upper.replace(" ATTACH ATTACH: OPTION<STRING>,", " "),
            // a restore reads today's rows out of the copy it has just made: this statement makes no file, as the
            // connection is opened without leave to
            "restore/access.rs" => upper.replace("\"ATTACH DATABASE ?1 AS NOW\"", " "),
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

/// Whether `code` names one of SQLite's handles that runs statements
fn names_a_handle(code: &str) -> bool {
    ["Connection", "Transaction", "Savepoint"]
        .iter()
        .any(|handle| has_word(code, handle))
}

/// The text up to the `}` that closes the first `{`
fn braced(code: &str) -> &str {
    let mut open = 0;
    for (at, c) in code.char_indices() {
        match c {
            '{' => open += 1,
            '}' if open == 1 => return code.get(..at).unwrap_or(code),
            '}' => open -= 1,
            _ => {}
        }
    }
    code
}

/// Each way a source hands SQLite's connection, or a transaction, out of the crate: a public signature or field that
/// names it, a variant of a public enum, or a trait's implementation that names it or has it as its type. Making and
/// setting one is the crate's own
fn hands_out_a_connection(code: &str) -> bool {
    let named = code.split("pub ").skip(1).any(|after| {
        let signature = after.split(['{', ';', '}']).next().unwrap_or_default();
        names_a_handle(signature)
    });
    let variant = code
        .split("pub enum ")
        .skip(1)
        .any(|after| names_a_handle(braced(after)));
    let implemented = [" impl ", " impl<"].iter().any(|start| {
        format!(" {code}").split(start).skip(1).any(|after| {
            let header = after.split('{').next().unwrap_or_default();
            header.contains(" for ") && names_a_handle(header)
        })
    });
    named
        || variant
        || implemented
        || code.split("type Target =").skip(1).any(|after| {
            let target = after.split(';').next().unwrap_or_default();
            names_a_handle(target)
        })
}

/// The sources whose answers refuse, move or delete: they read the table and not an index. A later file that decides
/// what is deleted is added here by its name
const DECIDE: &[&str] = &[
    "gate.rs",
    "meta.rs",
    "phone.rs",
    "phone/mend.rs",
    "phone/sound.rs",
    "phone/swap.rs",
    "profiles.rs",
    "tx.rs",
];

/// What each text of a source holds, in capitals: its SQL is among them, and no word of Rust's or of a comment's
fn texts(source: &str) -> Vec<String> {
    let mut found = Vec::new();
    let mut chars = source.chars().peekable();
    while let Some(c) = chars.next() {
        match c {
            '/' if chars.peek() == Some(&'/') => while chars.next().is_some_and(|c| c != '\n') {},
            // a quote as a character
            '\'' if chars.peek() == Some(&'"') => {
                chars.next();
            }
            '"' => {
                let mut text = String::new();
                while let Some(c) = chars.next() {
                    match c {
                        '"' => break,
                        // what is escaped, a line's end among it, is no word of the SQL's
                        '\\' => {
                            chars.next();
                            text.push(' ');
                        }
                        c => text.push(c.to_ascii_uppercase()),
                    }
                }
                found.push(text);
            }
            _ => {}
        }
    }
    found
}

/// Each table that a text reads where SQLite may answer from an index, which in a damaged database can hold less than
/// the table. SQLite's own lists have no index
fn read_from_an_index(source: &str) -> Vec<String> {
    let mut found = Vec::new();
    for text in texts(source) {
        let text = text
            .replace('(', " ( ")
            .replace(')', " ) ")
            .replace(',', " , ");
        let words: Vec<&str> = text.split_ascii_whitespace().collect();
        let word = |at: usize| words.get(at).copied().unwrap_or_default();
        for (at, &read) in words.iter().enumerate() {
            let distinct = at > 0 && word(at - 1) == "DISTINCT";
            if !(read == "FROM" && !distinct || read == "JOIN") {
                continue;
            }
            let mut at = at + 1;
            // the tables of one list, but for a query in brackets, whose own FROM is looked at
            while word(at) != "(" && !word(at).is_empty() {
                let table = word(at);
                at += 1;
                // what a function of SQLite's is given
                if word(at) == "(" {
                    while !matches!(word(at), ")" | "") {
                        at += 1;
                    }
                    at += 1;
                }
                if word(at) == "AS" {
                    at += 2;
                } else if !matches!(word(at), "NOT" | "INDEXED")
                    && matches!(word(at + 1), "NOT" | "INDEXED" | ",")
                {
                    at += 1;
                }
                // or one index by its name, which is asked what it has itself
                let told = word(at) == "NOT" && word(at + 1) == "INDEXED"
                    || word(at) == "INDEXED" && word(at + 1) == "BY";
                let own = ["SQLITE_MASTER", "SQLITE_SEQUENCE", "PRAGMA_"]
                    .iter()
                    .any(|own| table.starts_with(own));
                if !own && !told {
                    found.push(table.to_ascii_lowercase());
                }
                at += if told { 2 } else { 0 };
                if word(at) != "," {
                    break;
                }
                at += 1;
            }
        }
    }
    found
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
fn what_decides_reads_the_table_and_not_an_index() -> Done {
    let src = workspace().join("store/src");
    for name in DECIDE {
        assert!(src.join(name).is_file(), "{name}");
    }
    // the sources themselves are held to it with the other rules
    let told = [
        "SELECT a FROM b NOT INDEXED",
        "select a from b not indexed where c",
        "SELECT a FROM b AS x NOT INDEXED, c y NOT INDEXED JOIN d z NOT INDEXED ON 1",
        "SELECT a FROM (SELECT d FROM e NOT INDEXED)",
        "SELECT a IS NOT DISTINCT FROM ?1",
        "SELECT a FROM sqlite_master, sqlite_sequence s, pragma_table_xinfo(?1)",
        "DELETE FROM {table} NOT INDEXED",
        "SELECT a FROM b INDEXED BY c",
        "SELECT a FROM b x INDEXED BY c",
    ];
    for sql in told {
        let source = format!("const A: &str = \"{sql}\"; // read from the index\n");
        assert_eq!(read_from_an_index(&source), Vec::<String>::new(), "{sql}");
    }
    for (sql, tables) in [
        ("SELECT a FROM b WHERE NOT c", &["b"][..]),
        ("select a from b", &["b"]),
        ("SELECT a FROM b NOT INDEXED, c", &["c"]),
        ("SELECT a FROM b x, c NOT INDEXED", &["b"]),
        ("SELECT a FROM b INDEXED BY c JOIN d", &["d"]),
        ("SELECT a FROM b AS x JOIN c ON 1", &["b", "c"]),
        ("SELECT a FROM (SELECT d FROM e)", &["e"]),
        ("SELECT a FROM pragma_table_xinfo(?1), f", &["f"]),
        ("SELECT a \\\n             FROM\\\n             g", &["g"]),
    ] {
        let source = format!("fn f() {{ let q = '\"'; db.prepare(\"{sql}\"); }}\n");
        assert_eq!(read_from_an_index(&source), tables, "{sql}");
    }
    // only in the files that decide
    let bad = "const A: &str = \"SELECT a FROM b\";\n";
    let root = made_up(
        "rules_reads",
        &[
            ("gate.rs", bad),
            ("meta.rs", bad),
            ("phone.rs", bad),
            ("phone/mend.rs", bad),
            ("phone/sound.rs", bad),
            ("phone/swap.rs", bad),
            ("profiles.rs", bad),
            ("tx.rs", bad),
            ("schema.rs", bad),
        ],
    )?;
    let flagged: Vec<String> = DECIDE
        .iter()
        .map(|name| format!("{name}: b not read from the table"))
        .collect();
    assert_eq!(broken_in(&root)?, flagged);
    Ok(())
}

#[test]
fn a_restore_reads_todays_rows_from_the_tables() -> Done {
    let src = workspace().join("store/src");
    // today's database is attached as `now`, or is whichever of the two a text is given the name of
    let todays = |table: &String| {
        table.split_once('.').is_some_and(|(schema, table)| {
            matches!(schema, "now" | "{schema}") && !table.starts_with("sqlite_master")
        })
    };
    for name in ["restore/access.rs", "restore/rollback.rs"] {
        let found = read_from_an_index(&fs::read_to_string(src.join(name))?);
        let found: Vec<String> = found.into_iter().filter(todays).collect();
        assert_eq!(found, Vec::<String>::new(), "{name}");
    }
    Ok(())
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
                "zg.rs",
                "pub fn f(a: i64,\n    db: &rusqlite::Connection) -> i64 { a }\n",
            ),
            ("zh.rs", "pub struct A { pub db: Connection, b: u8 }\n"),
            (
                "zi.rs",
                "pub(crate) fn g(db: &Connection) {}\npub fn h() { let a: Connection; }\n",
            ),
            ("zj.rs", "impl Deref for A { type Target = Connection; }\n"),
            (
                "zk.rs",
                "pub enum A {\n B,\n C { d: u8 },\n E(Connection),\n}\n",
            ),
            ("zl.rs", "impl AsRef<Connection> for A {}\n"),
            ("zp.rs", "pub fn f(s: Savepoint<'_>) {}\n"),
            ("zm.rs", "pub fn f() -> Transaction<'static> {}\n"),
            (
                "zn.rs",
                "pub enum A { B }\nfn f(db: &Connection) { let t: Transaction; }\nimpl Drop for A {}\n",
            ),
            (
                "restore/access.rs",
                "const A: &str = \"ATTACH DATABASE ?1 AS now\";\nconst B: &str = \"ATTACH DATABASE ?1 AS other\";\n",
            ),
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
            "restore/access.rs: ATTACH",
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
            "zg.rs: a public Connection",
            "zh.rs: a public Connection",
            "zj.rs: a public Connection",
            "zk.rs: a public Connection",
            "zl.rs: a public Connection",
            "zm.rs: a public Connection",
            "zp.rs: a public Connection",
        ]
    );
    Ok(())
}

/// Each `pub use` of a source that hands on something of `held`, without its spaces
fn handed_on(source: &str) -> Vec<String> {
    let statements = source.split("pub use ").skip(1);
    statements
        .filter_map(|rest| rest.split_once(';'))
        .map(|(of, _)| of.split_ascii_whitespace().collect::<String>())
        .filter(|of| of.contains("held"))
        .collect()
}

/// A table of `rows/held.rs` is reached only through the module over it, which hands on part of it: what keeps a row's
/// folder with it, a revocation final and what is only kept as it is
#[test]
fn what_is_held_back_of_a_table_is_handed_on_by_nothing() -> Done {
    let rows = workspace().join("store/src/rows");
    let root = fs::read_to_string(rows.join("mod.rs"))?;
    assert!(root.lines().any(|line| line == "mod held;"));
    let mut found = Vec::new();
    for file in under(&rows)? {
        found.extend(handed_on(&fs::read_to_string(file)?));
    }
    found.sort();
    let of = |table: &str, items: &str| format!("crate::rows::held::{table}::{items}");
    let mut wanted = vec![
        of("calendar_feeds", "{Change,Row}"),
        of("calendar_feeds", "{New,Row,delete,get,insert,of_profile}"),
        of("connect_pending", "{Row,get,of_profile}"),
        of("connections", "{Row,get,of_profile}"),
        of("profiles", "{Change,New,Row,all}"),
        of("recovery_codes", "{New,Row,delete,get,insert,of_user}"),
        of("settings", "Row"),
        of(
            "share_links",
            "{Change,New,Row,delete,get,insert,of_profile,update,}",
        ),
        of("smart_clients", "{Row,all,get}"),
        of("users", "{Change,New,Row,all}"),
    ];
    wanted.sort();
    assert_eq!(found, wanted);
    Ok(())
}

/// The time a comparison takes is no test's to measure: that it is the constant one is read from the source
#[test]
fn a_secret_is_compared_in_constant_time() -> Done {
    let source = fs::read_to_string(workspace().join("store/src/rows/people.rs"))?;
    let (_, body) = source
        .split_once("pub fn matches(&self, given: &str) -> bool {")
        .ok_or("no matches")?;
    let (body, _) = body.split_once("\n    }").ok_or("no end")?;
    assert!(body.contains("vault::password::same("), "{body}");
    assert!(!body.contains("=="), "{body}");
    Ok(())
}

/// The names of the columns that table of `held` has no change for
fn fixed<'a>(source: &'a str, table: &str) -> Vec<&'a str> {
    let block = source
        .split_once(&format!("\n    {table} {{\n"))
        .and_then(|(_, rest)| rest.split_once("\n    }\n"))
        .and_then(|(block, _)| block.split_once("fixed {\n"))
        .and_then(|(_, fixed)| fixed.split_once('}'));
    let lines = block.map_or("", |(lines, _)| lines).lines();
    lines
        .filter_map(|line| line.split_ascii_whitespace().next())
        .collect()
}

/// A change that no variant stands for can be made by no caller, which a test can't ask: it is read from the
/// declaration
#[test]
fn what_only_a_rule_changes_has_no_change_of_its_own() -> Done {
    let held = fs::read_to_string(workspace().join("store/src/rows/held.rs"))?;
    assert_eq!(
        fixed(&held, "users"),
        ["TotpSecret", "TotpLastStep", "TotpFails"]
    );
    assert_eq!(
        fixed(&held, "share_links"),
        [
            "CreatedBy",
            "CreatedName",
            "TokenHash",
            "Label",
            "Scope",
            "Created",
            "Expires",
            "Internet",
            "Revoked",
            "RevokedName",
        ]
    );
    assert_eq!(fixed(&held, "calendar_feeds"), ["UserId"]);
    Ok(())
}

#[test]
fn fuzzing_is_turned_on_for_the_stores_tests_and_the_fuzz_targets_alone() -> Done {
    // the store's own names it; it and the actions' turn it on for their tests; `fuzz` is never shipped
    assert_eq!(
        with_fuzzing(&workspace())?,
        ["actions/Cargo.toml", "fuzz/Cargo.toml", "store/Cargo.toml"]
    );
    assert_eq!(with_fuzzing_shipped(&workspace())?, [""; 0]);
    let on = "store = { path = \"../store\", features = [\"fuzzing\"] }\n";
    let root = made_up(
        "rules_fuzzing",
        &[
            ("server/Cargo.toml", on),
            ("vault/Cargo.toml", "# fuzzing\n"),
        ],
    )?;
    assert_eq!(with_fuzzing(&root)?, ["server/Cargo.toml"]);
    let root = made_up(
        "rules_fuzzing_shipped",
        &[
            ("server/Cargo.toml", &format!("[dependencies]\n{on}")),
            ("actions/Cargo.toml", &format!("[dev-dependencies]\n{on}")),
            (
                "store/Cargo.toml",
                "[features]\ndefault = [\"fuzzing\"]\nfuzzing = []\n",
            ),
        ],
    )?;
    assert_eq!(
        with_fuzzing_shipped(&root)?,
        ["server/Cargo.toml", "store/Cargo.toml"]
    );
    Ok(())
}
