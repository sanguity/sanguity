//! No crate's lints can be loosened unseen: the workspace's lint table, what clippy lets a test do and what cargo
//! passes to the compiler are each held here, every crate takes the table, and an allow or an expect is taken only
//! where named here. Not held: a macro that is given `allow` as an ident and writes the attribute itself. It lives in
//! a crate's tests because CI runs those for a change to `crates/` alone. Read line by line, so that nothing is depended on: a settings file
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

/// Every file and folder under `folder`, but for what cargo builds for the workspace and for the fuzz crate
fn under(folder: &Path) -> io::Result<Vec<PathBuf>> {
    under_but(
        folder,
        &[workspace().join("target"), workspace().join("fuzz/target")],
    )
}

/// Every file and folder under `folder`, but for those of `left` and what they hold
fn under_but(folder: &Path, left: &[PathBuf]) -> io::Result<Vec<PathBuf>> {
    let mut found = Vec::new();
    for entry in fs::read_dir(folder)? {
        let entry = entry?;
        let path = entry.path();
        if left.contains(&path) {
            continue;
        }
        if entry.file_type()?.is_dir() {
            found.extend(under_but(&path, left)?);
        }
        found.push(path);
    }
    Ok(found)
}

/// The paths under the workspace with one of these names, as written from it, sorted
fn named(names: &[&str]) -> io::Result<Vec<String>> {
    paths(&workspace(), |path| {
        path.file_name()
            .is_some_and(|name| names.iter().any(|n| name == *n))
    })
}

/// The paths under `root` that are `wanted`, as written from it, sorted, but for what cargo builds there
fn paths(root: &Path, wanted: impl Fn(&Path) -> bool) -> io::Result<Vec<String>> {
    let built = [root.join("target"), root.join("fuzz/target")];
    let mut found: Vec<String> = under_but(root, &built)?
        .iter()
        .filter(|path| wanted(path))
        .filter_map(|path| path.strip_prefix(root).ok())
        .map(|path| path.to_string_lossy().replace('\\', "/"))
        .collect();
    found.sort();
    Ok(found)
}

/// The fuzz crate's manifest: the one crate with a workspace of its own, and so no member of this one
const FUZZ: &str = "fuzz/Cargo.toml";

/// The lints an allow or an expect may name, as (file from crates/, lint): only what is used today. So a file that
/// needs one of Rust's own methods is named here, with `clippy::disallowed_methods`
const ALLOWED: &[(&str, &str)] = &[];

/// Each lint an allow or an expect in `root`'s Rust turns off, as "file: lint", but for those `allowed` names; and
/// each of `allowed` that no file has
fn loosened(root: &Path, allowed: &[(&str, &str)]) -> io::Result<Vec<String>> {
    let mut found = Vec::new();
    let mut used = Vec::new();
    for file in paths(root, |path| path.extension().is_some_and(|end| end == "rs"))? {
        for lint in turned_off(&fs::read_to_string(root.join(&file))?) {
            match allowed.iter().find(|&&named| named == (&file, &lint)) {
                Some(&named) => used.push(named),
                None => found.push(format!("{file}: {lint}")),
            }
        }
    }
    for named in allowed.iter().filter(|named| !used.contains(named)) {
        let (file, lint) = named;
        found.push(format!("{file}: {lint}, named here and not there"));
    }
    Ok(found)
}

/// The lints each allow and expect names, in the attributes of a file's Rust, `cfg_attr`'s too, and "clippy in a
/// cfg" where code is there or not as clippy runs. Comment lines are left out, and the text is read both with its
/// block comments and without: what only looks like an attribute, in a string, counts as one
fn turned_off(text: &str) -> Vec<String> {
    let code: Vec<&str> = text
        .lines()
        .map(str::trim_ascii_start)
        .filter(|line| !line.starts_with("//"))
        .collect();
    let code = code.join("\n");
    // as written too: a string can look like the start of a comment
    let mut found = named_in(&code);
    for lint in named_in(&without_block_comments(&code)) {
        if !found.contains(&lint) {
            found.push(lint);
        }
    }
    found
}

/// The text without what is between `/*` and `*/`, one inside another too
fn without_block_comments(text: &str) -> String {
    let mut kept = String::new();
    let mut depth = 0_usize;
    let mut chars = text.chars().peekable();
    while let Some(c) = chars.next() {
        if c == '/' && chars.next_if_eq(&'*').is_some() {
            depth = depth.saturating_add(1);
        } else if depth > 0 && c == '*' && chars.next_if_eq(&'/').is_some() {
            depth = depth.saturating_sub(1);
        } else if depth == 0 {
            kept.push(c);
        }
    }
    kept
}

/// [`turned_off`] of one reading of the text
fn named_in(text: &str) -> Vec<String> {
    let mut code: String = text.chars().filter(|c| !c.is_ascii_whitespace()).collect();
    // a raw name is the same name, and its '#' would cut an attribute in two below
    for name in ["allow", "expect", "cfg", "clippy"] {
        code = code.replace(&format!("r#{name}"), name);
    }
    let mut found = Vec::new();
    for after in code.split('#').skip(1) {
        let after = after.strip_prefix('!').unwrap_or(after);
        let Some(inside) = after.strip_prefix('[') else {
            continue;
        };
        let attribute = within(inside, '[', ']');
        if (attribute.contains("cfg(") || attribute.contains("cfg_attr("))
            && asks_clippy(&attribute)
        {
            found.push("clippy in a cfg".to_owned());
        }
        for word in ["allow(", "expect("] {
            let mut rest = attribute.as_str();
            while let Some((before, after)) = rest.split_once(word) {
                rest = after;
                if before.ends_with(is_of_a_name) {
                    continue;
                }
                // a reason comes last, and may hold commas and brackets of its own
                let list = after.split_once("reason=").map_or(after, |(list, _)| list);
                let list = list.split_once(')').map_or(list, |(list, _)| list);
                found.extend(
                    list.split(',')
                        .filter(|lint| !lint.is_empty())
                        .map(str::to_owned),
                );
            }
        }
    }
    // put together, so that this file doesn't have it
    for inside in code.split(concat!("cfg", "!(")).skip(1) {
        if asks_clippy(&within(inside, '(', ')')) {
            found.push("clippy in a cfg".to_owned());
        }
    }
    found
}

/// The text up to the bracket that closes the one it began after
fn within(text: &str, opens: char, closes: char) -> String {
    let mut depth = 1_usize;
    text.chars()
        .take_while(|&c| {
            if c == opens {
                depth = depth.saturating_add(1);
            } else if c == closes {
                depth = depth.saturating_sub(1);
            }
            depth > 0
        })
        .collect()
}

fn is_of_a_name(c: char) -> bool {
    c == '_' || c.is_ascii_alphanumeric()
}

/// Whether a condition names clippy itself, and not one of its lints
fn asks_clippy(condition: &str) -> bool {
    let mut rest = condition;
    while let Some((before, after)) = rest.split_once("clippy") {
        rest = after;
        if !before.ends_with(is_of_a_name) && !after.starts_with(|c| c == ':' || is_of_a_name(c)) {
            return true;
        }
    }
    false
}

/// What `root`'s fuzz crate, if it has one, is not held to. It has a workspace of its own, so it can't take the
/// workspace's lint table and writes it out
fn fuzz_faults(root: &Path) -> io::Result<Vec<String>> {
    let manifest = root.join(FUZZ);
    if !manifest.exists() {
        return Ok(Vec::new());
    }
    let written = lines(&manifest)?;
    let compacted: Vec<String> = written.iter().map(|line| compact(line)).collect();
    let mut faults = Vec::new();
    let unpublished = compacted
        .iter()
        .skip_while(|line| *line != "[package]")
        .skip(1)
        .take_while(|line| !line.starts_with('['))
        .any(|line| line == "publish=false");
    if !unpublished {
        faults.push(format!("{FUZZ}: no publish = false in [package]"));
    }
    if !compacted.iter().any(|line| line == "[workspace]") {
        faults.push(format!("{FUZZ}: no [workspace] of its own"));
    }
    let lints: Vec<String> = LINTS
        .iter()
        .map(|line| line.replace("workspace.", ""))
        .collect();
    if lint_lines(written) != lints {
        faults.push(format!("{FUZZ}: not the workspace's lint tables"));
    }
    let manifests = paths(root, |path| {
        path.file_name().is_some_and(|name| name == "Cargo.toml")
    })?;
    for other in manifests.iter().filter(|other| *other != FUZZ) {
        let folder = other.strip_suffix("Cargo.toml").unwrap_or_default();
        for line in lines(&root.join(other))? {
            let there = settings(&line).iter().any(|(key, value)| {
                key == "path"
                    && quoted(value).is_some_and(|path| {
                        resolved(&format!("{folder}/{path}")).first() == Some(&"fuzz")
                    })
            });
            if there {
                faults.push(format!("{other}: depends on the fuzz crate: {line}"));
            }
        }
    }
    Ok(faults)
}

/// What a quoted TOML value holds
fn quoted(value: &str) -> Option<&str> {
    let quote = value.chars().next().filter(|&c| c == '"' || c == '\'')?;
    value
        .strip_prefix(quote)?
        .split_once(quote)
        .map(|(held, _)| held)
}

/// The folders a path goes down through, from where it starts
fn resolved(path: &str) -> Vec<&str> {
    path.split('/').fold(Vec::new(), |mut folders, part| {
        match part {
            "" | "." => {}
            ".." => {
                folders.pop();
            }
            _ => folders.push(part),
        }
        folders
    })
}

/// A manifest's lines about lints: its lint tables, and any other line that names them
fn lint_lines(manifest: Vec<String>) -> Vec<String> {
    let mut within = false;
    manifest
        .into_iter()
        .filter(|line| {
            if line.starts_with('[') {
                within = line.contains("lints");
            }
            within || line.contains("lints")
        })
        .collect()
}

#[test]
fn every_crate_takes_the_workspace_lints() -> io::Result<()> {
    let manifests = named(&["Cargo.toml"])?;
    // the fuzz crate's table is fuzz_faults's to hold
    let crates: Vec<&String> = manifests
        .iter()
        .filter(|m| *m != "Cargo.toml" && *m != FUZZ)
        .collect();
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
        .filter(|manifest| *manifest != FUZZ)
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
                assert!(
                    quoted(&value).is_some_and(|path| stays(depth, path)),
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
    assert_eq!(tests_off(&workspace())?, Vec::<String>::new());
    Ok(())
}

/// Each line of `root`'s manifests that turns tests off, but for the fuzz crate's: cargo-fuzz writes `test = false`
/// for each of its targets
fn tests_off(root: &Path) -> io::Result<Vec<String>> {
    let manifests = paths(root, |path| {
        path.file_name().is_some_and(|name| name == "Cargo.toml")
    })?;
    let mut found = Vec::new();
    for manifest in manifests.iter().filter(|manifest| *manifest != FUZZ) {
        for line in lines(&root.join(manifest))? {
            let off = settings(&line).iter().any(|(key, value)| {
                ["test", "harness", "autotests"].contains(&key.as_str()) && value == "false"
            });
            if off {
                found.push(format!("{manifest}: {line}"));
            }
        }
    }
    Ok(found)
}

#[test]
fn lints_are_turned_off_only_where_named_here() -> io::Result<()> {
    assert_eq!(loosened(&workspace(), ALLOWED)?, Vec::<String>::new());
    Ok(())
}

/// A folder of its own under cargo's for a test's files, holding these
fn made_up(name: &str, files: &[(&str, &str)]) -> io::Result<PathBuf> {
    let root = Path::new(env!("CARGO_TARGET_TMPDIR")).join(name);
    if root.exists() {
        fs::remove_dir_all(&root)?;
    }
    for (path, text) in files {
        let path = root.join(path);
        if let Some(folder) = path.parent() {
            fs::create_dir_all(folder)?;
        }
        fs::write(path, text)?;
    }
    Ok(root)
}

#[test]
fn an_attribute_that_turns_a_lint_off_is_found_however_written() -> io::Result<()> {
    // put together here, so that this file has none of them itself
    let outer = |body: &str| format!("#{body}\n");
    let source = [
        outer("[allow(dead_code)]"),
        outer("![allow(clippy::panic, clippy::todo)]"),
        outer("[expect(unused_mut, reason = \"made up\")]"),
        outer("[ allow (\n    unused_imports,\n)]"),
        outer("[cfg_attr(test, allow(clippy::unwrap_used))]"), // weakened: made-up text this test has to find, no attribute of ours
        "fn f(".to_owned() + &outer("[allow(unused_variables)]") + "x: u8) {}\n",
        "// ".to_owned() + &outer("[allow(in_a_comment)]"),
        outer("[should_panic(expected = \"made up\")]"),
        outer("[allow/* a /* b */ */(in_brackets)]"),
        "#/**/".to_owned() + "[allow(after_the_hash)]\n",
        outer("[r#allow(raw_name)]"),
        "let a = \"/*\";\n".to_owned() + &outer("[allow(after_a_string)]"),
        "/* ".to_owned() + &outer("[allow(in_a_block)]") + "*/\n",
        "let x = made_up.expect(\"made up\");\n".to_owned(),
    ]
    .concat();
    let root = made_up(
        "lints_attributes",
        &[
            ("a/src/lib.rs", source.as_str()),
            ("a/examples/e.rs", &outer("[allow(dead_code)]")),
            ("a/src/not.rs", &outer("[cfg(not(clippy))]")),
            ("a/src/attr.rs", &outer("[cfg_attr(clippy, ignore)]")), // weakened: made-up text this test has to find, no attribute of ours
            (
                "a/src/macro.rs",
                &("fn f() -> bool { cfg".to_owned() + "!(not(clippy)) }\n"),
            ),
            (
                "a/src/reason.rs",
                &outer("[expect(dead_code, reason = \"one place, held (here)\")]"),
            ),
            ("fuzz/target/built.rs", &outer("[allow(dead_code)]")),
            ("target/built.rs", &outer("[allow(dead_code)]")),
        ],
    )?;
    let found = |allowed: &[(&str, &str)]| -> io::Result<Vec<String>> {
        let mut found = loosened(&root, allowed)?;
        found.sort();
        Ok(found)
    };
    assert_eq!(
        found(&[])?,
        [
            "a/examples/e.rs: dead_code",
            "a/src/attr.rs: clippy in a cfg",
            "a/src/lib.rs: after_a_string",
            "a/src/lib.rs: after_the_hash",
            "a/src/lib.rs: clippy::panic",
            "a/src/lib.rs: clippy::todo",
            "a/src/lib.rs: clippy::unwrap_used",
            "a/src/lib.rs: dead_code",
            "a/src/lib.rs: in_a_block",
            "a/src/lib.rs: in_brackets",
            "a/src/lib.rs: raw_name",
            "a/src/lib.rs: unused_imports",
            "a/src/lib.rs: unused_mut",
            "a/src/lib.rs: unused_variables",
            "a/src/macro.rs: clippy in a cfg",
            "a/src/not.rs: clippy in a cfg",
            "a/src/reason.rs: dead_code",
        ]
    );
    // a named exception is for its file and lint alone, and has to be in use
    assert_eq!(
        found(&[
            ("a/src/lib.rs", "dead_code"),
            ("a/src/lib.rs", "clippy::panic"),
            ("a/src/lib.rs", "clippy::todo"),
            ("a/src/lib.rs", "clippy::unwrap_used"),
            ("a/src/lib.rs", "unused_imports"),
            ("a/src/lib.rs", "unused_mut"),
            ("a/src/lib.rs", "unused_variables"),
            ("a/src/lib.rs", "clippy::disallowed_methods"),
            ("a/src/lib.rs", "after_a_string"),
            ("a/src/lib.rs", "after_the_hash"),
            ("a/src/lib.rs", "in_a_block"),
            ("a/src/lib.rs", "in_brackets"),
            ("a/src/lib.rs", "raw_name"),
            ("a/src/reason.rs", "dead_code"),
        ])?,
        [
            "a/examples/e.rs: dead_code",
            "a/src/attr.rs: clippy in a cfg",
            "a/src/lib.rs: clippy::disallowed_methods, named here and not there",
            "a/src/macro.rs: clippy in a cfg",
            "a/src/not.rs: clippy in a cfg",
        ]
    );
    Ok(())
}

#[test]
fn the_fuzz_crate_is_held_to_the_same_rules() -> io::Result<()> {
    assert_eq!(fuzz_faults(&workspace())?, Vec::<String>::new());
    Ok(())
}

#[test]
fn a_fuzz_crate_publishes_nothing_is_nobodys_dependency_and_writes_the_lints_out() -> io::Result<()>
{
    let lints = LINTS.join("\n").replace("workspace.", "");
    let target = "[[bin]]\nname = \"t\"\npath = \"fuzz_targets/t.rs\"\ntest = false\ndoc = false\n";
    let good = format!(
        "[package]\nname = \"fuzz\"\npublish = false\n\n{target}\n[workspace]\n\n{lints}\n"
    );
    let member = "[package]\nname = \"a\"\n[dependencies]\nb = { path = \"../b\" }\n";
    let faults = |name: &str, fuzz: &str, member: &str| -> io::Result<usize> {
        let root = made_up(
            name,
            &[
                ("Cargo.toml", "[workspace]\nmembers = [\"a\"]\n"),
                ("a/Cargo.toml", member),
                ("fuzz/Cargo.toml", fuzz),
            ],
        )?;
        Ok(fuzz_faults(&root)?.len())
    };
    assert_eq!(faults("lints_fuzz_good", &good, member)?, 0);
    let root = Path::new(env!("CARGO_TARGET_TMPDIR")).join("lints_fuzz_good");
    assert_eq!(tests_off(&root)?, Vec::<String>::new());
    fs::write(root.join("a/Cargo.toml"), "[lib]\ntest = false\n")?;
    assert_eq!(tests_off(&root)?, ["a/Cargo.toml: test = false"]);
    for (name, fuzz) in [
        ("published", good.replace("publish = false\n", "")),
        (
            "publish_elsewhere",
            good.replace("publish = false\n", "") + "[features]\npublish = false\n",
        ),
        ("no_workspace", good.replace("[workspace]\n", "")),
        ("no_lints", good.replace(&lints, "")),
        ("a_lint_short", good.replace("todo = \"deny\"\n", "")),
        ("a_lint_looser", good.replace("\"forbid\"", "\"warn\"")),
        ("a_lint_more", good.clone() + "dead_code = \"allow\"\n"),
    ] {
        assert_ne!(faults(name, &fuzz, member)?, 0, "{name}");
    }
    for (name, dependency) in [
        ("depended_on", "c = { path = \"../fuzz\" }\n"),
        (
            "depended_on_by_another_way",
            "c = { path = '../a/../fuzz/' }\n",
        ),
    ] {
        assert_ne!(
            faults(name, &good, &(member.to_owned() + dependency))?,
            0,
            "{name}"
        );
    }
    // without the folder there is nothing to hold
    let root = made_up("lints_fuzz_none", &[("Cargo.toml", "[workspace]\n")])?;
    assert_eq!(fuzz_faults(&root)?, Vec::<String>::new());
    Ok(())
}

/// The workspace's lint tables, line for line
const LINTS: [&str; 13] = [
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
];

#[test]
fn the_workspace_lint_table_is_as_written_here() -> io::Result<()> {
    let found = lint_lines(lines(&workspace().join("Cargo.toml"))?);
    assert_eq!(found, LINTS);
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
            "{ path = \"str::to_uppercase\", reason = \"not Python's upper(): none yet, write it in pycompat with a table\" },",
            "{ path = \"char::to_uppercase\", reason = \"not Python's upper(): none yet, write it in pycompat with a table\" },",
            "{ path = \"f64::round\", reason = \"halves go away from zero, not Python's round(): use pycompat::number::round_to(x, 0)\" },",
            "{ path = \"f32::round\", reason = \"halves go away from zero, not Python's round(): use pycompat::number::round_to(f64::from(x), 0)\" },",
            "{ path = \"std::net::TcpStream::connect\", reason = \"only net connects\" },",
            "{ path = \"std::net::TcpStream::connect_timeout\", reason = \"only net connects\" },",
            "{ path = \"tokio::net::TcpStream::connect\", reason = \"only net connects\" },",
            "{ path = \"std::net::ToSocketAddrs::to_socket_addrs\", reason = \"only net looks a name up\" },",
            "{ path = \"std::net::UdpSocket::bind\", reason = \"only net connects\" },",
            "{ path = \"tokio::net::UdpSocket::bind\", reason = \"only net connects\" },",
            "{ path = \"std::net::TcpListener::bind\", reason = \"only the listener listens, by TcpSocket\" },",
            "{ path = \"tokio::net::TcpListener::bind\", reason = \"only the listener listens, by TcpSocket\" },",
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
