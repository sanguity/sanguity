//! The fuzz targets' functions (`crates/fuzz`), each over a few hundred generated inputs on the ordinary toolchain,
//! that every target there is has its function and its place in the weekly workflow, and that the fuzz crate's lock file
//! holds what the workspace's does.

use std::fs;
use std::path::PathBuf;

#[path = "../../fuzz/src/lib.rs"]
mod targets;

type Target = fn(&[u8]) -> bool;

/// Each target with its function, and pieces its inputs are made of besides random bytes
const TARGETS: [(&str, Target, &[&str]); 9] = [
    (
        "date_parse",
        targets::date_parse,
        &[
            "2026-01-02",
            "T",
            "03:04",
            ":05",
            ".5",
            "+01:00",
            "Z",
            "W",
            "-",
        ],
    ),
    (
        "envelope",
        targets::envelope,
        &["abandon", " ", ",", "1.", "SGE1", "{}"],
    ),
    (
        "json_read",
        targets::json_read,
        &[
            "{",
            "}",
            "[",
            "]",
            "\"a\"",
            ":",
            ",",
            "1",
            "2.50",
            "null",
            "\"\\ud800\"",
        ],
    ),
    (
        "key_file",
        targets::key_file,
        &["\n", "\r\n", "#", "=", "A", " "],
    ),
    (
        "open_small",
        targets::open_small,
        &["SGE1", "enc:1:", "A", "="],
    ),
    ("open_stream", targets::open_stream, &["SGS1", "\0", "a"]),
    (
        "password_text",
        targets::password_text,
        &[
            "pepper1:",
            "$argon2id$v=19$m=",
            ",t=",
            ",p=",
            "$",
            "8",
            "h1:",
            "abcd-efgh",
        ],
    ),
    (
        "phone_keys",
        targets::phone_keys,
        &["{\"format\":1", ",\"keys\":[", "]", "}", "SGPHONE2", "\0"],
    ),
    (
        "regex_text",
        targets::regex_text,
        &["a", "b", " ", "1", "5", "mg", "=", "\n", "\u{e9}", "X"],
    ),
];

/// Numbers that look random and are the same in every run (xorshift)
struct Numbers(u64);

impl Numbers {
    fn below(&mut self, bound: usize) -> usize {
        self.0 ^= self.0 << 13;
        self.0 ^= self.0 >> 7;
        self.0 ^= self.0 << 17;
        usize::try_from(self.0 % u64::try_from(bound).unwrap_or(1)).unwrap_or(0)
    }

    fn byte(&mut self) -> u8 {
        u8::try_from(self.below(256)).unwrap_or(0)
    }
}

/// Every other input is random bytes; the rest are a first byte, which a target may take to choose what it does, and
/// some of its pieces
fn input(numbers: &mut Numbers, number: usize, pieces: &[&str]) -> Vec<u8> {
    let mut made = vec![numbers.byte()];
    if number.is_multiple_of(2) {
        let length = numbers.below(200);
        made.extend((0..length).map(|_| numbers.byte()));
    } else {
        for _ in 0..numbers.below(12) {
            if let Some(piece) = pieces.get(numbers.below(pieces.len())) {
                made.extend_from_slice(piece.as_bytes());
            }
        }
    }
    made
}

fn generated(name: &str) {
    let found = TARGETS.iter().find(|(there, ..)| *there == name);
    assert!(found.is_some(), "{name}: not in TARGETS");
    let Some(&(_, run, pieces)) = found else {
        return;
    };
    let mut numbers = Numbers(0x5347_6675_7a7a_0001);
    let mut read = usize::from(run(&[]));
    for number in 0..400 {
        read += usize::from(run(&input(&mut numbers, number, pieces)));
    }
    assert!(read > 0, "{name}: no input was read");
}

#[test]
fn date_parse() {
    generated("date_parse");
}

#[test]
fn envelope() {
    generated("envelope");
}

#[test]
fn json_read() {
    generated("json_read");
}

#[test]
fn key_file() {
    generated("key_file");
}

#[test]
fn open_small() {
    generated("open_small");
}

#[test]
fn open_stream() {
    generated("open_stream");
}

#[test]
fn password_text() {
    generated("password_text");
}

#[test]
fn phone_keys() {
    generated("phone_keys");
}

#[test]
fn regex_text() {
    generated("regex_text");
}

fn repository() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../..")
}

fn names() -> Vec<&'static str> {
    TARGETS.iter().map(|&(name, ..)| name).collect()
}

/// Targets of the other crates, each with the file of its own that its function is in, which a test of that crate runs:
/// `records/tests/fuzz_csv.rs` and `store/tests/fuzz_store.rs`
const ELSEWHERE: [(&str, &str); 5] = [
    ("archive", "store"),
    ("csv", "csv_import"),
    ("manifest", "store"),
    ("row_bodies", "store"),
    ("under_way", "store"),
];

/// Every target there is, in order
fn all_names() -> Vec<&'static str> {
    let mut all = names();
    all.extend(ELSEWHERE.iter().map(|&(name, _)| name));
    all.sort_unstable();
    all
}

#[test]
fn every_target_file_is_one_of_these_and_runs_its_own_function() {
    let folder = repository().join("crates/fuzz/fuzz_targets");
    let mut found: Vec<String> = fs::read_dir(&folder)
        .unwrap()
        .map(|entry| entry.unwrap().file_name().to_string_lossy().into_owned())
        .collect();
    found.sort();
    let expected: Vec<String> = all_names()
        .iter()
        .map(|name| format!("{name}.rs"))
        .collect();
    assert_eq!(found, expected);
    for name in names() {
        let text = fs::read_to_string(folder.join(format!("{name}.rs"))).unwrap();
        assert!(text.contains(&format!("fuzz::{name}(data)")), "{name}");
    }
    for (name, file) in ELSEWHERE {
        let text = fs::read_to_string(folder.join(format!("{name}.rs"))).unwrap();
        assert!(text.contains(&format!("{file}::{name}(data)")), "{name}");
    }
}

#[test]
fn every_target_is_a_binary_of_the_fuzz_crate() {
    let manifest = fs::read_to_string(repository().join("crates/fuzz/Cargo.toml")).unwrap();
    let mut found: Vec<&str> = manifest
        .lines()
        .filter_map(|line| {
            line.strip_prefix("path = \"fuzz_targets/")?
                .strip_suffix(".rs\"")
        })
        .collect();
    found.sort_unstable();
    assert_eq!(found, all_names());
}

#[test]
fn the_weekly_workflow_runs_every_target() {
    let workflow = fs::read_to_string(repository().join(".github/workflows/fuzz.yml")).unwrap();
    let listed = workflow.lines().find_map(|line| {
        line.trim_ascii()
            .strip_prefix("target: [")?
            .strip_suffix(']')
    });
    assert_eq!(
        listed.map(|list| list.split(", ").collect::<Vec<_>>()),
        Some(all_names())
    );
}

/// A package of a lock file
struct Package {
    name: String,
    version: String,
    /// Empty for a crate of the repository's own
    checksum: String,
    dependencies: Vec<String>,
}

fn packages(lock: &str) -> Vec<Package> {
    lock.split("[[package]]")
        .skip(1)
        .map(|block| {
            let field = |start: &str| {
                let value = block.lines().find_map(|line| line.strip_prefix(start));
                value.unwrap_or_default().trim_end_matches('"').to_owned()
            };
            Package {
                name: field("name = \""),
                version: field("version = \""),
                checksum: field("checksum = \""),
                dependencies: block
                    .lines()
                    .skip_while(|line| *line != "dependencies = [")
                    .skip(1)
                    .take_while(|line| *line != "]")
                    .map(|line| line.trim_ascii().trim_end_matches(',').trim_matches('"'))
                    .map(str::to_owned)
                    .collect(),
            }
        })
        .collect()
}

/// The names a manifest has under `[table]`
fn under_table<'a>(manifest: &'a str, table: &str) -> Vec<&'a str> {
    manifest
        .lines()
        .skip_while(|line| *line != table)
        .skip(1)
        .take_while(|line| !line.starts_with('['))
        .filter(|line| !line.starts_with('#'))
        .filter_map(|line| line.split(['.', ' ', '=']).next())
        .filter(|name| !name.is_empty())
        .collect()
}

/// What the package `of` depends on in a lock file, but for those `left`, each as name and version, in order. A lock
/// file writes the version beside the name only where it holds more than one
fn depends_on(lock: &[Package], of: &str, left: &[&str]) -> Vec<String> {
    let listed = lock.iter().filter(|package| package.name == of);
    let mut found: Vec<String> = listed
        .flat_map(|package| &package.dependencies)
        .map(|dependency| {
            if dependency.contains(' ') {
                return dependency.clone();
            }
            let held = lock.iter().find(|package| package.name == *dependency);
            let version = held.map_or("", |package| package.version.as_str());
            format!("{dependency} {version}")
        })
        .filter(|dependency| !left.contains(&dependency.split(' ').next().unwrap_or_default()))
        .collect();
    found.sort();
    found
}

#[test]
fn the_fuzz_crates_lock_file_holds_what_the_workspaces_does() {
    let crates = repository().join("crates");
    let read = |file: &str| fs::read_to_string(crates.join(file)).unwrap();
    let workspace = packages(&read("Cargo.lock"));
    let fuzz = packages(&read("fuzz/Cargo.lock"));

    let other: Vec<String> = fuzz
        .iter()
        .filter(|held| workspace.iter().any(|there| there.name == held.name))
        .filter(|held| {
            !workspace.iter().any(|there| {
                there.name == held.name
                    && there.version == held.version
                    && there.checksum == held.checksum
            })
        })
        .map(|held| format!("{} {}", held.name, held.version))
        .collect();
    assert!(
        other.is_empty(),
        "not as crates/Cargo.lock has them: {other:?}"
    );

    for name in ["pycompat", "store", "vault"] {
        let manifest = read(&format!("{name}/Cargo.toml"));
        let used = under_table(&manifest, "[dependencies]");
        let mut for_tests = under_table(&manifest, "[dev-dependencies]");
        for_tests.retain(|dependency| !used.contains(dependency));
        let expected = depends_on(&workspace, name, &for_tests);
        assert!(!expected.is_empty(), "{name}: not found");
        assert_eq!(depends_on(&fuzz, name, &[]), expected, "{name}");
    }
}
