//! Short prints of what something says, with no secret in them, and the ids an export gives. Each is compared with one
//! made earlier, so each is frozen with the JSON form it is made of:
//!
//! - [`family_entry`]: `family.entry_key`, the key of a family history entry.
//! - [`emergency_item`]: `emergency._key`, kept with the items a person chose for the emergency card.
//! - [`row_print`]: `rowprint.of`, kept in an import's note of what it replaced (`brought`, the phone's undo).
//! - [`rules_print`]: `settings.rules_print`, which the page computes too (`health-data.js` `rulesPrint`).
//! - [`config_print`]: `config.fingerprint`, kept of a variable's text once taken in.
//! - [`cookie_suffix`]: `config.cookie_suffix`, part of the session cookie's name.
//! - [`offsite_target`]: `offsite_jobs.target_id`, the `offsite_copies` table's `target`.
//! - [`Export`]: the ids of `fhir_export.Bundle`, the same in every export of the same record.
//!
//! [`pycompat::json::read`] makes U+FFFD of a lone surrogate ([`pycompat::json::Read::mended`]). These take such a
//! text as it is, because the server mends a record's texts the same way before it stores them, and makes these of the
//! stored text: [`family_entry`], [`emergency_item`], [`export_named`] and [`Export`]'s ids. The others don't: Python
//! fails on such a text there, or writes the surrogate's escape, so a caller of [`row_print`], [`rules_print`],
//! [`config_print`], [`cookie_suffix`] or [`offsite_target`] refuses a mended read.

use std::collections::{HashMap, HashSet};
use std::fmt;

use indexmap::IndexMap;
use pycompat::json::{Style, Value, py_str, write};
use pycompat::text::{is_space, join_words, lower, strip};
use sha1::Sha1;
use sha2::Digest;

use super::shared::{falsy, said, said_or_empty, sha};
use super::source::Field;

/// `6d1c3f2e-2a5b-5c1f-9a0e-205f4e1b0c3d`, the namespace of every id an export writes
const NAMESPACE: [u8; 16] = [
    0x6d, 0x1c, 0x3f, 0x2e, 0x2a, 0x5b, 0x5c, 0x1f, 0x9a, 0x0e, 0x20, 0x5f, 0x4e, 0x1b, 0x0c, 0x3d,
];

/// Why no print was made: Python refuses the same input. It holds nothing of it.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum PrintError {
    /// A family entry or a row that is no object
    NotAnObject,
    /// A workout rule without its four fields
    NotARule,
    /// A recording with neither a key nor a start
    NoStart,
}

impl fmt::Display for PrintError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "no print: {self:?}")
    }
}

impl std::error::Error for PrintError {}

/// An object of the given keys and values, in their order
fn object<'a>(entries: impl Iterator<Item = (&'a String, &'a Value)>) -> Value {
    Value::Object(
        entries
            .map(|(key, value)| (key.clone(), value.clone()))
            .collect(),
    )
}

/// A family history entry's key: its own if it isn't blank, else `c:` and a hash of all it says but `ver` and `imp`
pub fn family_entry(entry: &Value) -> Result<String, PrintError> {
    /// `json.dumps(x, sort_keys=True, ensure_ascii=False)`
    const STYLE: Style = Style {
        ascii: false,
        sort_keys: true,
        compact: false,
    };
    let Value::Object(entry) = entry else {
        return Err(PrintError::NotAnObject);
    };
    if let Some(Value::Str(key)) = entry.get("key")
        && !key.chars().all(is_space)
    {
        return Ok(key.clone());
    }
    let said = object(
        entry
            .iter()
            .filter(|(name, _)| !matches!(name.as_str(), "ver" | "imp")),
    );
    Ok(format!("c:{}", sha(write(&said, STYLE).as_bytes(), 16)))
}

/// What an item suggested for the emergency card is known by
pub fn emergency_item(section: &str, text: &str) -> String {
    sha(format!("{section}\n{text}").as_bytes(), 16)
}

/// The print of a row, its sealed columns opened, but for the columns in `loose`
pub fn row_print(row: &Value, loose: &[&str]) -> Result<String, PrintError> {
    /// `json.dumps(said, sort_keys=True)`
    const STYLE: Style = Style {
        ascii: true,
        sort_keys: true,
        compact: false,
    };
    let Value::Object(row) = row else {
        return Err(PrintError::NotAnObject);
    };
    let said = object(
        row.iter()
            .filter(|(column, _)| !loose.contains(&column.as_str())),
    );
    Ok(sha(write(&said, STYLE).as_bytes(), 64))
}

/// A list of workout rules' print
pub fn rules_print(rules: &[Value]) -> Result<String, PrintError> {
    /// `json.dumps(..., separators=(",", ":"), ensure_ascii=False)`, as the page's `JSON.stringify` writes it
    const STYLE: Style = Style {
        ascii: false,
        sort_keys: false,
        compact: true,
    };
    let rows = rules
        .iter()
        .map(|rule| {
            let Value::Object(rule) = rule else {
                return Err(PrintError::NotARule);
            };
            ["match", "regex", "name", "minutes"]
                .iter()
                .map(|field| rule.get(*field).cloned().ok_or(PrintError::NotARule))
                .collect::<Result<Vec<_>, _>>()
                .map(Value::Array)
        })
        .collect::<Result<Vec<_>, _>>()?;
    Ok(sha(write(&Value::Array(rows), STYLE).as_bytes(), 64))
}

/// What is kept of a variable's text, to tell that it changed
pub fn config_print(text: &str) -> String {
    sha(strip(text).as_bytes(), 24)
}

/// What the session cookie's name ends in under the URL base `base`: nothing without one
pub fn cookie_suffix(base: &str) -> String {
    if base.is_empty() {
        String::new()
    } else {
        format!("-{}", sha(base.as_bytes(), 6))
    }
}

/// Which storage and folder an off-site copy is at; `kind` is `s3` or `webdav`, which has no bucket
pub fn offsite_target(kind: &str, endpoint: &str, bucket: &str, prefix: &str) -> String {
    let bucket = if kind == "webdav" { "" } else { bucket };
    sha(
        format!("{kind}|{endpoint}|{bucket}|{prefix}").as_bytes(),
        64,
    )
}

/// `str(uuid.uuid5(NS, name))`: a SHA-1 with a version and dashes, so nothing of it is shared with the SHA-256 prints
fn uuid5(name: &str) -> String {
    let mut hash = Sha1::new();
    hash.update(NAMESPACE);
    hash.update(name.as_bytes());
    let mut digest: [u8; 20] = hash.finalize().into();
    // version 5, and the RFC's variant
    digest[6] = digest[6] & 0x0f | 0x50;
    digest[8] = digest[8] & 0x3f | 0x80;
    let mut out = String::with_capacity(36);
    for (at, byte) in digest.iter().take(16).enumerate() {
        if matches!(at, 4 | 6 | 8 | 10) {
            out.push('-');
        }
        out.push_str(&format!("{byte:02x}"));
    }
    out
}

/// What kind of entry an export names, where it has no key
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Named {
    /// An event of the records
    Record,
    Appointment,
    /// A condition or an allergy
    Problem,
    /// A relative's family history entry
    Relative,
    /// A lab series, for a result no report holds: its `key`, else the words of its name, else `Result`
    Series,
    /// An ECG or a rhythm notification: its `key`, else its `start`
    Ecg,
}

/// What names an entry in its export id: its `key`, else what it says (`fhir_export.py`). Give it to
/// [`Export::export_id`] as a [`Field::Text`].
pub fn export_named(kind: Named, entry: &Value) -> Result<String, PrintError> {
    /// `json.dumps(x, sort_keys=True)`
    const STYLE: Style = Style {
        ascii: true,
        sort_keys: true,
        compact: false,
    };
    let Value::Object(fields) = entry else {
        return Err(PrintError::NotAnObject);
    };
    if let Some(key) = fields.get("key")
        && !falsy(key)
    {
        return Ok(py_str(key));
    }
    let parts: &[&str] = match kind {
        Named::Record => &["k", "t", "title", "sub"],
        Named::Appointment => &["t", "title"],
        Named::Problem => &["type", "name", "date"],
        Named::Relative => return Ok(write(entry, STYLE)),
        Named::Series => {
            let name = join_words(&said_or_empty(fields.get("name")));
            return Ok(if name.is_empty() {
                "Result".to_owned()
            } else {
                name
            });
        }
        Named::Ecg => return fields.get("start").map(py_str).ok_or(PrintError::NoStart),
    };
    let said: Vec<String> = parts
        .iter()
        .map(|part| fields.get(*part).map_or_else(|| "None".to_owned(), py_str))
        .collect();
    Ok(said.join("|"))
}

/// The ids of one export of one profile
pub struct Export {
    /// `<profile number>|<when it was made>`
    pid: String,
    patient: String,
    used: HashSet<String>,
    /// What named a record, and the last number an id of it was given: those up to it are all used
    numbered: HashMap<String, u64>,
}

impl fmt::Debug for Export {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Export")
    }
}

impl Export {
    /// The profile's `id` and `created`, each as Python's `str()` writes it. The patient takes the first id.
    pub fn new(profile: &str, created: &str) -> Self {
        let mut export = Self {
            pid: format!("{profile}|{created}"),
            patient: String::new(),
            used: HashSet::new(),
            numbered: HashMap::new(),
        };
        export.patient = export.export_id("Patient", &[Field::Text("patient")]);
        export
    }

    pub fn patient(&self) -> &str {
        &self.patient
    }

    /// A record's id, by its resource type and what names it. The same again, with nothing to tell them apart, gets
    /// another, in the order the records come.
    pub fn export_id(&mut self, resource: &str, key: &[Field]) -> String {
        let mut base = [self.pid.as_str(), resource].join("|");
        for part in key {
            base.push('|');
            base.push_str(&said(part));
        }
        let n = self.numbered.entry(base.clone()).or_insert(0);
        loop {
            *n += 1;
            let id = if *n == 1 {
                uuid5(&base)
            } else {
                uuid5(&format!("{base}|{n}"))
            };
            if self.used.insert(id.clone()) {
                return id;
            }
        }
    }

    /// The id of a practitioner, organization, location or device, one per name and `more`; None for a blank name
    pub fn export_party(
        &self,
        resource: &str,
        name: &Value,
        more: &IndexMap<String, Value>,
    ) -> Option<String> {
        /// `json.dumps(more, sort_keys=True)`
        const STYLE: Style = Style {
            ascii: true,
            sort_keys: true,
            compact: false,
        };
        let name = join_words(&said_or_empty(Some(name)));
        if name.is_empty() {
            return None;
        }
        let more = write(&object(more.iter()), STYLE);
        Some(uuid5(
            &[&self.pid, "party", resource, &lower(&name), &more].join("|"),
        ))
    }

    /// The bundle's own id, by when the export was made
    pub fn export_bundle(&self, when: &str) -> String {
        uuid5(&format!("{}|bundle|{when}", self.pid))
    }
}
