//! The recorded made-up PDFs (tests/fixtures/pages/, written by tools/recorder/pages.py)

use std::collections::HashMap;
use std::fs;
use std::process::Command;

use pycompat::json::Value;

use crate::common::recorded::{parsed, repository};

pub fn field<'a>(v: &'a Value, name: &str) -> &'a Value {
    match v {
        Value::Object(map) => map.get(name).unwrap_or(&Value::Null),
        _ => &Value::Null,
    }
}

pub fn string(v: &Value) -> Option<&str> {
    match v {
        Value::Str(s) => Some(s),
        _ => None,
    }
}

pub fn list(v: &Value) -> &[Value] {
    match v {
        Value::Array(items) => items,
        _ => &[],
    }
}

/// The lines of the packs `<set>.<n>.jsonl.xz`
pub fn pack(set: &str) -> Vec<Value> {
    let folder = repository().join("tests/fixtures/pages");
    let listed = fs::read_dir(&folder);
    assert!(listed.is_ok(), "{}", folder.display());
    let mut parts: Vec<_> = listed
        .into_iter()
        .flatten()
        .flatten()
        .map(|e| e.path())
        .filter(|p| {
            let name = p.file_name().and_then(|n| n.to_str()).unwrap_or("");
            name.strip_prefix(set)
                .and_then(|n| n.strip_prefix('.'))
                .is_some_and(|n| n.ends_with(".jsonl.xz"))
        })
        .collect();
    parts.sort();
    let mut out = Vec::new();
    for part in parts {
        let read = Command::new("xz").arg("-dc").arg(&part).output();
        let read = read.ok().filter(|read| read.status.success());
        assert!(read.is_some(), "{}", part.display());
        let text = read.and_then(|read| String::from_utf8(read.stdout).ok());
        for line in text.unwrap_or_default().lines() {
            let value = parsed(line).ok();
            assert!(value.is_some(), "{}: a line isn't JSON", part.display());
            out.extend(value);
        }
    }
    out
}

pub fn from_base64(text: &str) -> Vec<u8> {
    let mut out = Vec::new();
    let (mut held, mut bits) = (0u32, 0);
    for c in text.bytes() {
        let six = match c {
            b'A'..=b'Z' => c - b'A',
            b'a'..=b'z' => c - b'a' + 26,
            b'0'..=b'9' => c - b'0' + 52,
            b'+' => 62,
            b'/' => 63,
            _ => continue,
        };
        held = (held << 6) | u32::from(six);
        bits += 6;
        if bits >= 8 {
            bits -= 8;
            out.extend(u8::try_from((held >> bits) & 255));
        }
    }
    out
}

/// The string a recorded line has under `key`
pub fn named<'a>(line: &'a Value, key: &str) -> &'a str {
    let value = string(field(line, key));
    assert!(value.is_some(), "no {key}");
    value.unwrap_or_default()
}

pub fn blobs() -> HashMap<String, Vec<u8>> {
    ["blobs", "feature-blobs"]
        .iter()
        .flat_map(|set| pack(set))
        .map(|b| {
            let bytes = match string(field(&b, "text")) {
                Some(text) => text.as_bytes().to_vec(),
                None => from_base64(named(&b, "base64")),
            };
            (named(&b, "blob").to_owned(), bytes)
        })
        .collect()
}
