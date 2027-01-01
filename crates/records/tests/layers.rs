//! Which module may use which: the rules are layered, and each looks only at its own layer and those under it. Read
//! from the sources' `crate::` and `super::` paths.

use std::fs;
use std::io;
use std::path::{Path, PathBuf};

/// A module's layer, by the names of its path; None for one that this order doesn't hold
fn layer(module: &[&str]) -> Option<u8> {
    let first = *module.first()?;
    let second = module.get(1).copied().unwrap_or_default();
    Some(match (first, second) {
        (
            "error" | "edition" | "keys" | "Edition" | "Limit" | "LogicError" | "Refusal" | "Table",
            _,
        ) => 0,
        // the lab rules and the reading the importers are built on, and what of `import` anything may use
        (
            "labs",
            "build" | "dates" | "days" | "names" | "number" | "ranges" | "row" | "shown" | "units",
        ) => 1,
        ("base" | "read" | "watch" | "write", _) => 1,
        ("import", "kinds" | "clinical") => 1,
        // what a reader of files is given and answers with: the file, the limits it is held to, why it stopped, and what it
        // warns of
        (
            "import",
            "Budget" | "Limits" | "Open" | "OpenError" | "PdfLimits" | "Refusal" | "Rel" | "Stop"
            | "Warning" | "XmlLimits" | "ZipLimits",
        ) => 1,
        ("import", "claims") if module.get(2) == Some(&"amount") => 1,
        // plain maps and counts, which use nothing of this crate
        ("snapshot", "records" | "unread") => 0,
        ("snapshot", _) => 2,
        ("calc", _) => 3,
        ("labs", "map" | "panels" | "points" | "same") => 4,
        ("meds" | "costs" | "docs" | "own" | "body", _) => 4,
        ("fixes", _) => 5,
        ("assemble" | "kept" | "page", _) => 6,
        ("texts" | "reports" | "exports" | "review" | "import", _) => 7,
        ("labs", "series") => 7,
        _ => return None,
    })
}

/// The paths a `use` tree or a path names: `a::{b, c::d}` is `a::b` and `a::c::d`
fn paths(rest: &str, before: &[String], out: &mut Vec<Vec<String>>) -> usize {
    let mut at = 0;
    let mut path = before.to_vec();
    let space = |at: usize| {
        rest.get(at..)
            .map_or(0, |r| r.len() - r.trim_ascii_start().len())
    };
    loop {
        at += space(at);
        let Some(next) = rest.get(at..) else { break };
        if let Some(inside) = next.strip_prefix('{') {
            let mut inner = 0;
            while let Some(item) = inside.get(inner..) {
                inner += paths(item, &path, out);
                match inside.get(inner..).and_then(|r| r.chars().next()) {
                    Some(',') => inner += 1,
                    _ => break,
                }
            }
            return at + inner + 2;
        }
        let name: String = next
            .chars()
            .take_while(|c| c.is_ascii_alphanumeric() || *c == '_')
            .collect();
        if name.is_empty() {
            break;
        }
        at += name.len();
        path.push(name);
        if !rest.get(at..).is_some_and(|r| r.starts_with("::")) {
            break;
        }
        at += 2;
    }
    if path.len() > before.len() {
        out.push(path);
    }
    at + space(at)
}

/// A line without what follows a `//` that is no part of a text
fn uncommented(line: &str) -> &str {
    let mut texts = false;
    let mut before = ' ';
    for (at, c) in line.char_indices() {
        match c {
            '"' if before != '\\' => texts = !texts,
            '/' if !texts && before == '/' => return line.get(..at - 1).unwrap_or_default(),
            _ => {}
        }
        before = if before == '\\' && c == '\\' { ' ' } else { c };
    }
    line
}

/// The modules written out in the source that `at` is inside, outermost first
fn inline(code: &str, at: usize) -> Vec<String> {
    let mut open: Vec<Option<String>> = Vec::new();
    for (brace, c) in code.get(..at).unwrap_or_default().match_indices(['{', '}']) {
        if c == "}" {
            open.pop();
            continue;
        }
        let before = code.get(..brace).unwrap_or_default().trim_ascii_end();
        let mut words = before.rsplit(|c: char| c.is_ascii_whitespace());
        let (name, keyword) = (words.next(), words.next());
        open.push(name.filter(|_| keyword == Some("mod")).map(str::to_owned));
    }
    open.into_iter().flatten().collect()
}

/// Every path of this crate that a source names, as the names from its root
fn named(source: &str, module: &[&str]) -> Vec<Vec<String>> {
    let code: Vec<&str> = source.lines().map(uncommented).collect();
    let code = code.join("\n");
    let mut out = Vec::new();
    for (root, up) in [("crate::", false), ("super::", true)] {
        for (at, _) in code.match_indices(root) {
            let inside = code.get(..at).and_then(|b| b.chars().next_back());
            if inside.is_some_and(|c| c.is_ascii_alphanumeric() || c == '_' || c == ':') {
                continue;
            }
            let mut before: Vec<String> = Vec::new();
            let mut rest = code.get(at + root.len()..).unwrap_or_default();
            if up {
                let mut within: Vec<String> = module.iter().map(|s| (*s).to_owned()).collect();
                within.extend(inline(&code, at));
                let mut left = within.len().saturating_sub(1);
                while let Some(after) = rest.strip_prefix("super::") {
                    rest = after;
                    left = left.saturating_sub(1);
                }
                within.truncate(left);
                before = within;
            }
            // everything the crate's root holds, which is of every layer
            let all = rest.trim_ascii_start().trim_start_matches(['{', ' ']);
            if before.is_empty() && all.starts_with('*') {
                out.push(vec!["*".to_owned()]);
                continue;
            }
            paths(rest, &before, &mut out);
        }
    }
    out
}

/// The importers' own modules, among them the lab rules they are built on: not held to this order, whatever uses them
fn importers(module: &[&str]) -> bool {
    match module {
        ["labs", "build" | "dates" | "days" | "row", ..] => true,
        ["import" | "wall", ..] => layer(module) != Some(1),
        _ => false,
    }
}

/// What a module's source uses that is above it. A module of no layer here is held to nothing; `write` uses only
/// itself and the errors.
fn looks_up(source: &str, module: &[&str]) -> Vec<String> {
    let first = module.first().copied().unwrap_or_default();
    let Some(own) = layer(module).filter(|_| !importers(module)) else {
        return Vec::new();
    };
    let above = |path: &Vec<String>| {
        let names: Vec<&str> = path.iter().map(String::as_str).collect();
        let writes = first == "write"
            && !matches!(
                names.first(),
                Some(&("write" | "LogicError" | "Limit" | "error"))
            );
        writes || layer(&names).is_none_or(|theirs| theirs > own)
    };
    named(source, module)
        .into_iter()
        .filter(above)
        .map(|p| p.join("::"))
        .collect()
}

fn sources(folder: &Path, out: &mut Vec<PathBuf>) -> io::Result<()> {
    for entry in fs::read_dir(folder)? {
        let path = entry?.path();
        if path.is_dir() {
            sources(&path, out)?;
        } else if path.extension().is_some_and(|e| e == "rs") {
            out.push(path);
        }
    }
    Ok(())
}

#[test]
fn layers_only_look_down() {
    let src = Path::new(env!("CARGO_MANIFEST_DIR")).join("src");
    let mut files = Vec::new();
    sources(&src, &mut files).unwrap();
    assert!(files.len() > 100, "{}", files.len());
    let mut found = Vec::new();
    for file in files {
        let within = file.strip_prefix(&src).unwrap().with_extension("");
        let mut module: Vec<&str> = within.iter().map(|part| part.to_str().unwrap()).collect();
        if module.last() == Some(&"mod") {
            module.pop();
        }
        if module == ["lib"] {
            continue;
        }
        let held = !importers(&module) && module != ["labs"] && module != ["wall"];
        assert!(!held || layer(&module).is_some(), "no layer for {module:?}");
        let source = fs::read_to_string(&file).unwrap();
        for used in looks_up(&source, &module) {
            found.push(format!("{} uses {used}", module.join("::")));
        }
    }
    assert!(found.is_empty(), "{found:#?}");
}

#[test]
fn a_use_of_a_layer_above_is_found() {
    let cases: [(&str, &[&str], &[&str]); 17] = [
        (
            "use crate::reports::share::build;",
            &["calc", "units"],
            &["reports::share::build"],
        ),
        (
            "use crate::{calc::units, fixes::{apply, draws::Draws}};",
            &["meds", "list"],
            &["fixes::apply", "fixes::draws::Draws"],
        ),
        (
            "fn f() { crate::assemble::assemble(); }",
            &["fixes", "apply"],
            &["assemble::assemble"],
        ),
        (
            "use super::super::texts::words;",
            &["base", "kinds"],
            &["texts::words"],
        ),
        (
            "use crate::import::Read;",
            &["fixes", "apply"],
            &["import::Read"],
        ),
        (
            "use crate::import::{kinds, claims::amount};",
            &["base", "money"],
            &[],
        ),
        (
            "use crate::import::{Budget, Open, Read, Stop};",
            &["read", "zip"],
            &["import::Read"],
        ),
        (
            "use crate::base::names;",
            &["write", "csv"],
            &["base::names"],
        ),
        (
            "// crate::reports\nuse crate::LogicError;\nuse super::zip;",
            &["write", "pdf"],
            &[],
        ),
        (
            "use crate::calc::units;",
            &["import", "kinds"],
            &["calc::units"],
        ),
        (
            "use crate::snapshot::records::Map;\nuse crate::snapshot::unread::Unread;\nuse crate::snapshot::rows::Rows;",
            &["base", "kinds"],
            &["snapshot::rows::Rows"],
        ),
        (
            "fn f() {} // crate::reports\nconst U: &str = \"https://x\"; // super::super::texts",
            &["base", "kinds"],
            &[],
        ),
        (
            "const U: &str = \"//\"; use crate::reports;",
            &["base", "kinds"],
            &["reports"],
        ),
        ("use crate::*;", &["calc", "units"], &["*"]),
        ("use crate::{*};", &["calc", "units"], &["*"]),
        ("use super::*;", &["calc"], &["*"]),
        (
            "mod tests {\n    use super::*;\n    fn f() { super::super::reports::x(); }\n}",
            &["calc"],
            &["reports::x"],
        ),
    ];
    for (source, module, used) in cases {
        assert_eq!(looks_up(source, module), used, "{source}");
    }
}
