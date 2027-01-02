//! What the server's registry says of each setting, in its order

use std::sync::OnceLock;

use pycompat::json::{self, Options, Value};

/// `python3 tools/pycompat_data.py settings_registry`
const REGISTRY: &str = include_str!("../../tests/data/settings_registry.tsv");
/// Each setting's default (`python3 tools/pycompat_data.py records_settings`)
const DEFAULTS: &str = include_str!("../../../records/tests/data/records_settings.tsv");

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum Scope {
    Install,
    Profile,
    Person,
}

pub(crate) struct Setting {
    pub key: &'static str,
    pub section: &'static str,
    pub scope: Scope,
    /// Sealed where it is saved, and its values never logged
    pub private: bool,
    /// A person's, kept by profile: changed from its own page
    pub by_profile: bool,
    /// Left out of what a viewer is given
    pub editors_only: bool,
    pub label: String,
    /// The one page that changes it
    pub own_page: Option<String>,
    /// It stands for a variable of the server's environment
    pub variable: bool,
    pub default: Value,
    /// A phone takes only a value of the default's kind
    pub of_its_kind: bool,
}

struct Registry {
    settings: Vec<Setting>,
    sections: Vec<(&'static str, String)>,
}

fn read(text: &str) -> Option<Value> {
    let options = Options {
        max_depth: 8,
        keep_decimals: false,
    };
    json::read(text, &options).ok().map(|read| read.value) // weakened: the tests hold every line to being read
}

fn text(field: &str) -> Option<String> {
    match read(field)? {
        Value::Str(text) => Some(text),
        _ => None,
    }
}

fn setting(fields: &mut std::str::Split<'static, char>) -> Option<Setting> {
    let (key, section) = (fields.next()?, fields.next()?);
    let scope = match fields.next()? {
        "install" => Scope::Install,
        "profile" => Scope::Profile,
        "user" => Scope::Person,
        _ => return None,
    };
    let private = fields.next()? == "1";
    let by_profile = fields.next()? == "1";
    let editors_only = fields.next()? == "editor";
    let label = text(fields.next()?)?;
    let own_page = text(fields.next()?);
    let variable = fields.next()? == "1";
    let mut defaults = DEFAULTS.lines().map(|line| line.split('\t'));
    let mut defined = defaults.find_map(|mut l| (l.next()? == key).then_some(l))?;
    let default = read(defined.nth(2)?)?;
    let of_its_kind = defined.nth(1)? == "1";
    Some(Setting {
        key,
        section,
        scope,
        private,
        by_profile,
        editors_only,
        label,
        own_page,
        variable,
        default,
        of_its_kind,
    })
}

fn registry() -> &'static Registry {
    static READ: OnceLock<Registry> = OnceLock::new();
    READ.get_or_init(|| {
        let mut out = Registry {
            settings: Vec::new(),
            sections: Vec::new(),
        };
        for line in REGISTRY.lines() {
            let mut fields = line.split('\t');
            match fields.next() {
                Some("setting") => out.settings.extend(setting(&mut fields)),
                Some("section") => {
                    let (id, title) = (fields.next(), fields.next().and_then(text));
                    out.sections.extend(id.zip(title));
                }
                _ => {}
            }
        }
        out
    })
}

pub(crate) fn all() -> &'static [Setting] {
    &registry().settings
}

pub(crate) fn get(key: &str) -> Option<&'static Setting> {
    all().iter().find(|s| s.key == key)
}

/// A section's title, where there is such a section
pub(crate) fn title(section: &str) -> Option<&'static str> {
    let mut sections = registry().sections.iter();
    sections.find_map(|(id, title)| (*id == section).then_some(title.as_str()))
}
