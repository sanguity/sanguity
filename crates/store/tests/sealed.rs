//! Sealed values: who seals them, and the recorded texts written again as they were

use std::error::Error;
use std::fs;
use std::path::Path;

use pycompat::json::{self, Object, Value};
use store::sealed::{Body, Kept, KeptSpaced, Style};

type Done = Result<(), Box<dyn Error>>;

/// The records' tables: the others' columns have bodies of their own, some written with `\u` escapes
const RECORDS: &[&str] = &[
    "events",
    "series",
    "results",
    "imports",
    "documents",
    "document_text",
    "edits",
    "same_results",
    "labmaps",
    "labmap_changes",
    "look_marks",
    "csv_maps",
    "unit_choices",
    "sync_removed",
];

fn read(text: &str) -> Result<Value, json::JsonError> {
    let options = json::Options {
        max_depth: 64,
        keep_decimals: false,
    };
    Ok(json::read(text, &options)?.value)
}

fn object(value: Option<&Value>) -> Result<&Object, &'static str> {
    match value {
        Some(Value::Object(object)) => Ok(object),
        _ => Err("not an object"),
    }
}

fn text(value: Option<&Value>) -> Result<&str, &'static str> {
    match value {
        Some(Value::Str(text)) => Ok(text),
        _ => Err("not a text"),
    }
}

/// `body`, read as the column's type and written in its style; None where the type refuses it or its style
fn again<T: Body>(body: Value) -> Option<String> {
    let body = T::read(body).ok()?;
    match (T::STYLE, body.write()) {
        (Style::Json(style), value) => Some(json::write(&value, style)),
        (Style::Text, Value::Str(text)) => Some(text),
        (Style::Text, _) => None,
    }
}

#[test]
fn every_recorded_body_is_written_again_as_it_was() -> Done {
    let recorded = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/data/recorded/full.json");
    let whole = read(&fs::read_to_string(recorded)?)?;
    let mut seen = 0;
    for (column, of) in object(object(Some(&whole))?.get("texts"))?.iter() {
        let table = column.as_str().split('.').next().unwrap_or_default();
        if !RECORDS.contains(&table) {
            continue;
        }
        let of = object(Some(of))?;
        let Some(Value::Array(styles)) = of.get("styles") else {
            panic!("no styles");
        };
        let styles: Vec<&str> = styles
            .iter()
            .map(|style| text(Some(style)))
            .collect::<Result<_, _>>()?;
        let Some(Value::Array(values)) = of.get("values") else {
            panic!("no values");
        };
        for value in values {
            let was = text(object(Some(value))?.get("text"))?;
            let written = match styles.first().copied() {
                Some("t") => again::<String>(Value::Str(was.to_owned())),
                Some("d" | "d+") => again::<KeptSpaced>(read(was)?),
                _ => again::<Kept>(read(was)?),
            };
            // a note brought over is written with `\u` escapes (brought.py), which no recorded one has
            assert_eq!(written.as_deref(), Some(was), "{}", column.as_str());
            seen += 1;
        }
    }
    assert!(seen >= 40, "{seen}");
    Ok(())
}

/// Every source under `folder` with a line that names `named`
fn callers(root: &Path, folder: &Path, named: &str, found: &mut Vec<String>) -> Done {
    for entry in fs::read_dir(folder)? {
        let path = entry?.path();
        if path.is_dir() {
            callers(root, &path, named, found)?;
        } else if path.extension().is_some_and(|e| e == "rs") {
            let calls = fs::read_to_string(&path)?
                .lines()
                .map(str::trim_ascii)
                .any(|line| !line.starts_with("//") && line.contains(named));
            if calls {
                found.push(path.strip_prefix(root)?.to_string_lossy().into_owned());
            }
        }
    }
    Ok(())
}

/// The sources of the crates that store, with a line that names `named`
fn naming(named: &str) -> Result<Vec<String>, Box<dyn Error>> {
    let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("..");
    let mut found = Vec::new();
    for entry in fs::read_dir(&root)? {
        let name = entry?.file_name();
        // the vault is where it is; the fuzz targets store nothing
        let src = root.join(&name).join("src");
        if name != "vault" && name != "fuzz" && src.is_dir() {
            callers(&root, &src, named, &mut found)?;
        }
    }
    found.sort();
    Ok(found)
}

#[test]
fn one_file_alone_seals_a_field() -> Done {
    assert_eq!(naming("seal_field")?, ["store/src/sealed.rs"]);
    // and what it seals with is asked for by the marks alone, whose column is declared beside them
    assert_eq!(
        naming("seal_text")?,
        ["store/src/meta.rs", "store/src/sealed.rs"]
    );
    Ok(())
}
