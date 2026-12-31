//! No crate's lints can be loosened unseen: the workspace's lint table, what clippy lets a test do and what cargo
//! passes to the compiler are each held here, and every crate takes the table. It lives in a crate's tests because CI
//! runs those for a change to `crates/` alone. Read line by line, so that nothing is depended on: a settings file
//! written another way fails, too.

use std::fs;
use std::io;
use std::path::{Path, PathBuf};

fn workspace() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("..")
}

/// The file's lines, without blank ones and comments
fn lines(path: &Path) -> io::Result<Vec<String>> {
    Ok(fs::read_to_string(path)?
        .lines()
        .map(str::trim_ascii)
        .filter(|line| !line.is_empty() && !line.starts_with('#'))
        .map(str::to_owned)
        .collect())
}

/// A line of TOML without its spaces and any comment, to compare however it was spaced
fn compact(line: &str) -> String {
    let mut quote = None;
    line.chars()
        .take_while(|&c| {
            match quote {
                Some(open) if c == open => quote = None,
                None if c == '"' || c == '\'' => quote = Some(c),
                _ => {}
            }
            quote.is_some() || c != '#'
        })
        .filter(|c| !c.is_ascii_whitespace())
        .collect()
}

/// (key, value) for each setting on a line, inline tables' too; a dotted or quoted key by its last part
fn settings(line: &str) -> Vec<(String, String)> {
    compact(line)
        .split(['{', ',', '}'])
        .filter_map(|part| {
            let (key, value) = part.split_once('=')?;
            let key = key.rsplit('.').next()?.trim_matches(['"', '\'']);
            Some((key.to_owned(), value.to_owned()))
        })
        .collect()
}

/// Whether `path`, read from a folder `depth` folders down in the workspace, stays in the workspace
fn stays(depth: usize, path: &str) -> bool {
    // an escape could spell anything, so none is taken
    !path.starts_with('/')
        && !path.contains('\\')
        && path
            .split('/')
            .try_fold(depth, |depth, part| match part {
                "" | "." => Some(depth),
                ".." => depth.checked_sub(1),
                _ => Some(depth + 1),
            })
            .is_some()
}

/// Every file and folder under `folder`, but for what cargo builds for the workspace
fn under(folder: &Path) -> io::Result<Vec<PathBuf>> {
    let mut found = Vec::new();
    for entry in fs::read_dir(folder)? {
        let entry = entry?;
        let path = entry.path();
        if path == workspace().join("target") {
            continue;
        }
        if entry.file_type()?.is_dir() {
            found.extend(under(&path)?);
        }
        found.push(path);
    }
    Ok(found)
}

/// The paths under the workspace with one of these names, as written from it, sorted
fn named(names: &[&str]) -> io::Result<Vec<String>> {
    let root = workspace();
    let mut found: Vec<String> = under(&root)?
        .iter()
        .filter(|path| {
            path.file_name()
                .is_some_and(|name| names.iter().any(|n| name == *n))
        })
        .filter_map(|path| path.strip_prefix(&root).ok())
        .map(|path| path.to_string_lossy().replace('\\', "/"))
        .collect();
    found.sort();
    Ok(found)
}

#[test]
fn every_crate_takes_the_workspace_lints() -> io::Result<()> {
    let manifests = named(&["Cargo.toml"])?;
    let crates: Vec<&String> = manifests.iter().filter(|m| *m != "Cargo.toml").collect();
    assert!(
        crates.iter().any(|m| *m == "pycompat/Cargo.toml"),
        "the crates weren't found: {manifests:?}"
    );
    for manifest in crates {
        let lines = lines(&workspace().join(manifest))?;
        let at = lines.iter().position(|line| line == "[lints]");
        let table: Vec<&str> = at.map_or_else(Vec::new, |at| {
            lines
                .iter()
                .skip(at + 1)
                .take_while(|line| !line.starts_with('['))
                .map(String::as_str)
                .collect()
        });
        assert_eq!(table, ["workspace = true"], "{manifest}: its [lints]");
        assert_eq!(
            lines.iter().filter(|line| line.contains("lints")).count(),
            1,
            "{manifest}: lints of its own"
        );
        // with a workspace of its own, or another's, it would take that one's table
        for line in lines.iter().map(|line| compact(line)) {
            let own = line.starts_with("[workspace")
                || settings(&line)
                    .iter()
                    .any(|(key, value)| key == "workspace" && value != "true");
            assert!(!own, "{manifest}: a workspace of its own: {line}");
        }
    }
    Ok(())
}

#[test]
fn every_crate_is_a_member_and_no_path_leaves_the_workspace() -> io::Result<()> {
    let manifests = named(&["Cargo.toml"])?;
    let mut folders: Vec<&str> = manifests
        .iter()
        .filter_map(|manifest| manifest.strip_suffix("/Cargo.toml"))
        .collect();
    folders.sort_unstable(); // by name: a path's order puts phone-core/ before phone/
    let root: Vec<String> = lines(&workspace().join("Cargo.toml"))?
        .iter()
        .map(|line| compact(line))
        .collect();
    let mut listed = String::new();
    for line in root.iter().skip_while(|line| !line.starts_with("members=")) {
        listed.push_str(line);
        if line.contains(']') {
            break;
        }
    }
    let mut members: Vec<&str> = listed.split('"').skip(1).step_by(2).collect();
    members.sort_unstable();
    assert_eq!(
        members, folders,
        "members, and the folders with a Cargo.toml"
    );

    for manifest in &manifests {
        let depth = manifest.matches('/').count();
        for line in lines(&workspace().join(manifest))? {
            for (key, value) in settings(&line) {
                if key != "path" {
                    continue;
                }
                let quoted = value
                    .strip_prefix('"')
                    .and_then(|rest| rest.split_once('"'))
                    .or_else(|| {
                        value
                            .strip_prefix('\'')
                            .and_then(|rest| rest.split_once('\''))
                    });
                assert!(
                    quoted.is_some_and(|(path, _)| stays(depth, path)),
                    "{manifest}: a path out of crates/: {line}"
                );
            }
        }
    }
    Ok(())
}

// Not held: this crate turning this file off (its tests, harness or autotests), as then none of this runs.
#[test]
fn no_crate_turns_its_tests_off() -> io::Result<()> {
    for manifest in named(&["Cargo.toml"])? {
        for line in lines(&workspace().join(&manifest))? {
            let off = settings(&line).iter().any(|(key, value)| {
                ["test", "harness", "autotests"].contains(&key.as_str()) && value == "false"
            });
            assert!(!off, "{manifest}: {line}");
        }
    }
    Ok(())
}

#[test]
fn the_workspace_lint_table_is_as_written_here() -> io::Result<()> {
    let mut within = false;
    let found: Vec<String> = lines(&workspace().join("Cargo.toml"))?
        .into_iter()
        .filter(|line| {
            if line.starts_with('[') {
                within = line.contains("lints");
            }
            // a line about lints outside those tables counts as well
            within || line.contains("lints")
        })
        .collect();
    assert_eq!(
        found,
        [
            "[workspace.lints.rust]",
            "unsafe_code = \"forbid\"",
            "[workspace.lints.clippy]",
            "unwrap_used = \"deny\"",
            "expect_used = \"deny\"",
            "panic = \"deny\"",
            "indexing_slicing = \"deny\"",
            "let_underscore_must_use = \"deny\"",
            "assertions_on_constants = \"deny\"",
            "string_slice = \"deny\"",
            "todo = \"deny\"",
            "unimplemented = \"deny\"",
            "unreachable = \"deny\"",
        ]
    );
    Ok(())
}

#[test]
fn clippy_is_loosened_only_for_tests_and_refuses_rusts_own_text_methods() -> io::Result<()> {
    // one nearer a crate, or a .clippy.toml, would be read instead
    assert_eq!(named(&["clippy.toml", ".clippy.toml"])?, ["clippy.toml"]);
    assert_eq!(
        lines(&workspace().join("clippy.toml"))?,
        [
            "allow-unwrap-in-tests = true",
            "allow-expect-in-tests = true",
            "allow-panic-in-tests = true",
            "allow-indexing-slicing-in-tests = true",
            // Rust's own differ from Python's: text a key or a stored value is made of takes Python's
            "disallowed-methods = [",
            "{ path = \"str::trim\", reason = \"not Python's strip(): use pycompat::text::strip\" },",
            "{ path = \"str::trim_start\", reason = \"not Python's lstrip(): trim_start_matches(pycompat::text::is_space)\" },",
            "{ path = \"str::trim_end\", reason = \"not Python's rstrip(): trim_end_matches(pycompat::text::is_space)\" },",
            "{ path = \"str::split_whitespace\", reason = \"not Python's split(): use pycompat::text::split\" },",
            "{ path = \"str::to_lowercase\", reason = \"not Python's lower(): use pycompat::text::lower\" },",
            "{ path = \"char::is_whitespace\", reason = \"not Python's isspace(): use pycompat::text::is_space\" },",
            "{ path = \"char::is_alphanumeric\", reason = \"not Python's isalnum(): use pycompat::text::major, L or N\" },",
            "{ path = \"char::is_numeric\", reason = \"not Unicode 15.0's numbers: use pycompat::text::major, N\" },",
            "]",
        ]
    );
    Ok(())
}

#[test]
fn cargo_is_given_no_rustflags() -> io::Result<()> {
    assert_eq!(named(&[".cargo"])?, [".cargo"]);
    let held: Vec<_> = under(&workspace().join(".cargo"))?
        .iter()
        .filter_map(|path| path.file_name().map(|name| name.to_owned()))
        .collect();
    // cargo reads a file named "config" before config.toml
    assert_eq!(held, ["config.toml"]);
    assert_eq!(
        lines(&workspace().join(".cargo/config.toml"))?,
        ["[build]", "jobs = 4"]
    );
    // cargo also reads the folders above crates/, and CI could set them for it
    let repository = workspace().join("..");
    assert!(
        !repository.join(".cargo").exists(),
        "a .cargo/ at the repository's root"
    );
    for path in under(&repository.join(".github"))? {
        if path.is_file() {
            let text = String::from_utf8_lossy(&fs::read(&path)?).to_ascii_lowercase();
            for word in [
                "rustflags",
                "clippy_conf_dir",
                "cap-lints", // weakened: a word this test refuses in CI, not a use of it
                "-a clippy",
                "-aclippy",
                "--allow clippy",
                "--allow=clippy",
            ] {
                assert!(!text.contains(word), "{}: {word}", path.display());
            }
        }
    }
    Ok(())
}
