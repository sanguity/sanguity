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
//! What is read from JSON here must hold no lone surrogate: [`pycompat::json::read`] makes U+FFFD of one, and the
//! print would then differ from Python's, so a caller refuses such a text ([`pycompat::json::Read::mended`]).

use std::collections::{HashMap, HashSet};
use std::fmt;

use indexmap::IndexMap;
use pycompat::json::{Style, Value, py_str, write};
use pycompat::text::{is_space, join_words, lower, strip};
use sha1::Sha1;
use sha2::Digest;

use super::source::Field;

/// Why no print was made: Python refuses the same input. It holds nothing of it.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum PrintError {
    /// A family entry or a row that is no object
    NotAnObject,
    /// A workout rule without its four fields
    NotARule,
}

impl fmt::Display for PrintError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "no print: {self:?}")
    }
}

impl std::error::Error for PrintError {}

/// A family history entry's key: its own if it isn't blank, else `c:` and a hash of all it says but `ver` and `imp`
pub fn family_entry(entry: &Value) -> Result<String, PrintError> {
    Ok(String::new())
}

/// What an item suggested for the emergency card is known by
pub fn emergency_item(section: &str, text: &str) -> String {
    String::new()
}

/// The print of a row, its sealed columns opened, but for the columns in `loose`
pub fn row_print(row: &Value, loose: &[&str]) -> Result<String, PrintError> {
    Ok(String::new())
}

/// A list of workout rules' print
pub fn rules_print(rules: &[Value]) -> Result<String, PrintError> {
    Ok(String::new())
}

/// What is kept of a variable's text, to tell that it changed
pub fn config_print(text: &str) -> String {
    String::new()
}

/// What the session cookie's name ends in under the URL base `base`: nothing without one
pub fn cookie_suffix(base: &str) -> String {
    String::new()
}

/// Which storage and folder an off-site copy is at; `kind` is `s3` or `webdav`, which has no bucket
pub fn offsite_target(kind: &str, endpoint: &str, bucket: &str, prefix: &str) -> String {
    String::new()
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
        Self {
            pid: String::new(),
            patient: String::new(),
            used: HashSet::new(),
            numbered: HashMap::new(),
        }
    }

    pub fn patient(&self) -> &str {
        ""
    }

    /// A record's id, by its resource type and what names it. The same again, with nothing to tell them apart, gets
    /// another, in the order the records come.
    pub fn export_id(&mut self, resource: &str, key: &[Field]) -> String {
        String::new()
    }

    /// The id of a practitioner, organization, location or device, one per name and `more`; None for a blank name
    pub fn export_party(
        &self,
        resource: &str,
        name: &Value,
        more: &IndexMap<String, Value>,
    ) -> Option<String> {
        None
    }

    /// The bundle's own id, by when the export was made
    pub fn export_bundle(&self, when: &str) -> String {
        String::new()
    }
}
