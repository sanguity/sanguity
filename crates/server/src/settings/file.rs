//! The settings file, which is the source of truth

use std::fs;
use std::io::{self, ErrorKind, Write as _};
use std::os::unix::fs::{MetadataExt, fchown};
use std::path::Path;

use pycompat::json::{self, Kind, Object, Options, Style, Value};
use store::error::StoreError;

use crate::settings::environment::{ReadError, read_whole};

/// The most a settings file may be
pub const MOST_FILE: u64 = 1 << 20;
/// How deep a settings file's objects may lie inside each other
const DEEPEST: usize = 100;

/// The settings in force
#[derive(Default)]
pub struct Settings;

/// A setting's value and where it is from
pub struct Set;

/// Why the settings do not let the server start
pub struct CannotStart;

pub(crate) fn text(text: impl Into<String>) -> Value {
    Value::Str(text.into())
}

// ---- files

fn io_error(error: StoreError) -> io::Error {
    match error {
        StoreError::Io(kind) => kind.into(),
        other => io::Error::other(other),
    }
}

/// A file's JSON, or what Python calls the reason it isn't
pub(crate) fn parse(bytes: &[u8]) -> Result<Value, &'static str> {
    let options = Options {
        max_depth: DEEPEST,
        keep_decimals: false,
    };
    let text = std::str::from_utf8(bytes).map_err(|_| "UnicodeDecodeError")?;
    let read = json::read(text, &options).map_err(|error| match error.kind {
        Kind::Syntax | Kind::Mark => "JSONDecodeError",
        Kind::TooDeep => "RecursionError",
        Kind::LongInteger | Kind::LongNumber => "ValueError",
    })?;
    Ok(read.value)
}

/// Writes a file for another container to read, where its folder is there, and only where the file holds something
/// else: the receiver restarts on a change. Where `none_is_empty`, no file is as good as an empty object
pub(crate) fn hand<'a>(
    target: &'a Path,
    want: &Object,
    none_is_empty: bool,
) -> Result<bool, (&'a Path, ErrorKind)> {
    if !target.parent().is_some_and(Path::is_dir) {
        return Ok(false);
    }
    let there = match read_whole(target, MOST_FILE) {
        Ok(bytes) => parse(&bytes).is_ok_and(|held| same(&held, want)),
        Err(ReadError::Io(ErrorKind::NotFound)) => none_is_empty && want.is_empty(),
        Err(_) => false,
    };
    if !there {
        write_whole(target, want).map_err(|error| (target, error.kind()))?;
    }
    Ok(true)
}

/// Python's `==` of what a file holds and an object of numbers and text
fn same(held: &Value, want: &Object) -> bool {
    let Value::Object(held) = held else {
        return false;
    };
    let number = |value: &Value| match value {
        Value::Bool(yes) => Some(f64::from(u8::from(*yes))),
        Value::Int(n) => n.to_f64(),
        Value::Float(x) => Some(*x),
        _ => None,
    };
    held.len() == want.len()
        && want.iter().all(|(key, want)| {
            held.get(key.as_str()).is_some_and(|held| {
                held == want || number(want).is_some_and(|n| number(held) == Some(n))
            })
        })
}

/// Writes a file whole or not at all: one of its own beside it, mode 600, on disk before it is moved into its place.
/// Written by root it is the folder's owner's, the app's user, so that the app can read it
pub(crate) fn write_whole(target: &Path, doc: &Object) -> io::Result<()> {
    // settings of no data folder have no file
    let folder = target
        .parent()
        .filter(|folder| !folder.as_os_str().is_empty())
        .ok_or(ErrorKind::NotFound)?;
    let mut random = [0; 6];
    getrandom::fill(&mut random).map_err(io::Error::other)?;
    let random: String = random.iter().map(|byte| format!("{byte:02x}")).collect();
    let name = target.file_name().unwrap_or_default().to_string_lossy();
    let beside = folder.join(format!(".{name}-{random}"));
    let mut out = String::new();
    indented(&Value::Object(doc.clone()), 0, &mut out);
    out.push('\n');
    let mut file = store::files::new_private(&beside).map_err(io_error)?;
    let written = (|| {
        file.write_all(out.as_bytes())?;
        let owner = fs::metadata(folder)?;
        if rustix::process::getuid().is_root() && owner.uid() != 0 {
            fchown(&file, Some(owner.uid()), Some(owner.gid()))?;
        }
        file.sync_all()?;
        fs::rename(&beside, target)
    })();
    if written.is_err() {
        fs::remove_file(&beside).ok(); // weakened: the first error is the one to tell
        return written;
    }
    fs::File::open(folder)
        .and_then(|folder| folder.sync_all())
        .ok(); // weakened: the file is in place whether or not the folder syncs
    Ok(())
}

/// `json.dumps(value, indent=1, sort_keys=True)`
fn indented(value: &Value, depth: usize, out: &mut String) {
    let style = Style {
        ascii: true,
        sort_keys: true,
        compact: false,
    };
    let line = |out: &mut String, depth: usize| {
        out.push('\n');
        out.extend(std::iter::repeat_n(' ', depth));
    };
    match value {
        Value::Array(items) if !items.is_empty() => {
            out.push('[');
            for (at, item) in items.iter().enumerate() {
                if at > 0 {
                    out.push(',');
                }
                line(out, depth + 1);
                indented(item, depth + 1, out);
            }
            line(out, depth);
            out.push(']');
        }
        Value::Object(held) if !held.is_empty() => {
            let mut sorted: Vec<_> = held.iter().collect();
            sorted.sort_by(|(a, _), (b, _)| a.as_str().cmp(b.as_str()));
            out.push('{');
            for (at, (key, item)) in sorted.into_iter().enumerate() {
                if at > 0 {
                    out.push(',');
                }
                line(out, depth + 1);
                out.push_str(&json::write(&text(key.as_str()), style));
                out.push_str(": ");
                indented(item, depth + 1, out);
            }
            line(out, depth);
            out.push('}');
        }
        plain => out.push_str(&json::write(plain, style)),
    }
}
