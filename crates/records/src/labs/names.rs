//! Lab names: one test's spellings brought to one, by `lab-aliases.json`, and what a result's words say it was
//! measured in, as `server/importers/common.py` reads them. The list is indexed as it is read: a row's name is looked
//! up, never matched against every name.

use indexmap::IndexMap;
use std::collections::{BTreeSet, HashMap};

use pycompat::json::{self, Int, Kind, Options, Value, py_str};
use pycompat::text::{decimal, first, is_word, join_words, lower, strip};

use crate::keys::names::{name_norm, split_for};

/// The repository's list
const BUILT_IN: &str = include_str!("../../../../lab-aliases.json");

/// A source's code in a series' name, at most, in characters
const CODE_SHOWN: usize = 20;

/// The listed test that is of blood whatever the panel
const BLOOD_ALONE: &str = "CKD-EPI eGFR";

/// Why a list of lab names wasn't read. Neither quotes the file.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum NamesError {
    /// The text isn't JSON
    NotJson,
    /// It is, and isn't a list as `lab-aliases.json` is written, or is past a limit of the reader
    WrongShape,
}

/// What the list says of one lab
#[derive(Clone)]
struct Lab {
    loinc: Option<String>,
    /// The list gives it a code, so a name is not enough beside another code
    coded: bool,
    display: Option<String>,
}

/// The list of lab names
#[derive(Clone, Default)]
pub struct LabNames {
    /// By canonical name
    labs: HashMap<String, Lab>,
    /// Lower-case canonical name or alias to canonical name
    aliases: HashMap<String, String>,
    /// LOINC code to canonical name
    codes: HashMap<String, String>,
    /// The longest canonical name, in characters
    longest: usize,
    as_reported: BTreeSet<String>,
    /// Each lab's canonical name and aliases, in the list's order
    defs: Vec<(String, Vec<String>)>,
    /// Lower-case canonical name to the panel the list puts it in
    panels: HashMap<String, String>,
    /// Lower-case spelling the list learned after series could be saved under it, to canonical name
    learned: HashMap<String, String>,
}

/// The units each lab series is in
#[derive(Clone, Default)]
pub struct SeriesUnits {
    /// By name: the unit, and its form as [`split_for`] compares it, made once however often it is compared
    units: HashMap<String, (String, String)>,
    /// Lower-case name to the name: of two equal in lower case, the one added last
    lower: HashMap<String, String>,
}

impl SeriesUnits {
    /// Adds a series, or gives one that is there another unit
    pub fn add(&mut self, name: &str, unit: &str) {
        let held = (unit.to_owned(), split_for(name, unit));
        if let Some(before) = self.units.get_mut(name) {
            *before = held;
        } else {
            self.units.insert(name.to_owned(), held);
            self.lower.insert(lower(name), name.to_owned());
        }
    }

    /// The unit of the series of exactly this name
    pub fn unit(&self, name: &str) -> Option<&str> {
        self.units.get(name).map(|(unit, _)| unit.as_str())
    }
}

/// Python's truth of a JSON value
pub(crate) fn truthy(v: &Value) -> bool {
    match v {
        Value::Null => false,
        Value::Bool(b) => *b,
        Value::Int(n) => *n != Int::Small(0),
        Value::Float(x) | Value::Decimal(x, _) => *x != 0.0,
        Value::Str(s) => !s.is_empty(),
        Value::Array(a) => !a.is_empty(),
        Value::Object(o) => !o.is_empty(),
    }
}

impl LabNames {
    /// The list that comes with Sanguity
    pub fn built_in() -> LabNames {
        // the tests hold it to being read
        LabNames::read(BUILT_IN).unwrap_or_default()
    }

    /// A list as `lab-aliases.json` is written
    pub fn read(json: &str) -> Result<LabNames, NamesError> {
        let options = Options {
            max_depth: 100,
            keep_decimals: false,
        };
        let read = json::read(json, &options).map_err(|e| match e.kind {
            Kind::Syntax | Kind::Mark | Kind::LongInteger => NamesError::NotJson,
            Kind::TooDeep | Kind::LongNumber => NamesError::WrongShape,
        })?;
        let Value::Object(file) = read.value else {
            return Err(NamesError::WrongShape);
        };
        let Some(Value::Object(labs)) = file.get("labs") else {
            return Err(NamesError::WrongShape);
        };
        let mut names = LabNames::default();
        for (canon, lab) in labs {
            let canon = canon.as_str();
            let Value::Object(lab) = lab else {
                return Err(NamesError::WrongShape);
            };
            let aliases = match lab.get("aliases") {
                None => &[][..],
                Some(Value::Array(aliases)) => aliases,
                Some(_) => return Err(NamesError::WrongShape),
            };
            names.aliases.insert(lower(canon), canon.to_owned());
            let mut spelled = Vec::with_capacity(aliases.len());
            for alias in aliases {
                let Value::Str(alias) = alias else {
                    return Err(NamesError::WrongShape);
                };
                names.aliases.insert(lower(alias), canon.to_owned());
                spelled.push(alias.clone());
            }
            if let Some(Value::Array(learned)) = lab.get("learned") {
                let among: BTreeSet<String> = spelled.iter().map(|a| lower(a)).collect();
                for said in learned {
                    if let Value::Str(said) = said
                        && among.contains(&lower(said))
                    {
                        names.learned.insert(lower(said), canon.to_owned());
                    }
                }
            }
            names.defs.push((canon.to_owned(), spelled));
            // a code that isn't a text is never the one a source gives, and is said as Python prints it
            let loinc = match lab.get("loinc") {
                Some(Value::Str(code)) => {
                    if !code.is_empty() {
                        names.codes.insert(code.clone(), canon.to_owned());
                    }
                    Some(code.clone())
                }
                // 0.4.2 looks codes up by these, which it can't by a list or an object with anything in it
                Some(v @ (Value::Array(_) | Value::Object(_))) if truthy(v) => {
                    return Err(NamesError::WrongShape);
                }
                other => other.filter(|v| truthy(v)).map(py_str),
            };
            let display = match lab.get("display") {
                Some(Value::Str(display)) => Some(strip(display).to_owned()),
                _ => None,
            };
            let lab = Lab {
                coded: loinc.as_ref().is_some_and(|code| !code.is_empty()),
                loinc,
                display: display.filter(|display| !display.is_empty()),
            };
            names.longest = names.longest.max(canon.chars().count());
            names.labs.insert(canon.to_owned(), lab);
        }
        if let Some(Value::Object(panels)) = file.get("panels") {
            for (panel, held) in panels {
                let Value::Array(held) = held else { continue };
                for canon in held {
                    if let Value::Str(canon) = canon {
                        let panel = panel.as_str().to_owned();
                        names.panels.insert(lower(canon), panel);
                    }
                }
            }
        }
        Ok(names)
    }

    /// With these names, in `name_norm`'s form, left as written
    pub fn as_reported(mut self, names: BTreeSet<String>) -> LabNames {
        self.as_reported = names.iter().map(|name| name_norm(name)).collect();
        self
    }

    fn unlisted(&self, name: &str) -> bool {
        !self.as_reported.is_empty()
            && !name.is_empty()
            && self.as_reported.contains(&name_norm(name))
    }

    /// The listed lab of this name or alias, in any case
    pub(super) fn listed(&self, lowered: &str) -> Option<&str> {
        let canon = self.aliases.get(lowered)?;
        Some(canon.as_str()).filter(|canon| !canon.is_empty())
    }

    /// The display the list gives the lab of exactly this canonical name
    pub(super) fn display_of(&self, canon: &str) -> Option<&str> {
        self.labs.get(canon)?.display.as_deref()
    }

    /// Whether this is the canonical name of a lab
    pub(super) fn has_lab(&self, canon: &str) -> bool {
        self.labs.contains_key(canon)
    }

    /// Whether this is a lab's name or alias, in lower case
    pub(crate) fn knows(&self, lowered: &str) -> bool {
        self.aliases.contains_key(lowered)
    }

    /// The length of the longest canonical name, in characters
    pub(super) fn longest(&self) -> usize {
        self.longest
    }

    /// Every name and alias in lower case, and every display
    pub(super) fn spellings(&self) -> impl Iterator<Item = &str> {
        let displays = self.labs.values().filter_map(|lab| lab.display.as_deref());
        self.aliases.keys().map(String::as_str).chain(displays)
    }

    /// The name shown for a listed lab
    fn display<'a>(&'a self, canon: &'a str) -> &'a str {
        self.labs
            .get(canon)
            .and_then(|lab| lab.display.as_deref())
            .unwrap_or(canon)
    }

    /// The panel the list puts a lab in, by its name or the canonical name it is a spelling of; `""` for none
    pub(super) fn panel_of(&self, name: &str) -> &str {
        let name = strip(name);
        if name.is_empty() {
            return "";
        }
        let own = self.panels.get(&lower(name));
        let canon = || self.canonical(name, "").unwrap_or_default();
        own.or_else(|| self.panels.get(&lower(canon())))
            .map_or("", String::as_str)
    }

    /// The lab a learned spelling, in lower case, is of
    pub(super) fn learned(&self, lowered: &str) -> Option<&str> {
        self.learned.get(lowered).map(String::as_str)
    }

    /// Each lab's canonical name and aliases, in the list's order
    pub(super) fn defs(&self) -> &[(String, Vec<String>)] {
        &self.defs
    }

    /// The aliases ending " (External)", each with its lab's canonical name, in the list's order
    pub(crate) fn external_aliases(&self) -> IndexMap<&str, &str> {
        let mut out = IndexMap::new();
        for (canon, aliases) in &self.defs {
            for alias in aliases.iter().filter(|a| a.ends_with(" (External)")) {
                out.insert(alias.as_str(), canon.as_str());
            }
        }
        out
    }

    /// `canonical_lab`: the listed name, by LOINC code first, then by name or alias; none where the list doesn't know
    /// it, gives the lab another code than this one, or the name is read as reported
    pub fn canonical(&self, name: &str, loinc: &str) -> Option<&str> {
        if self.unlisted(name) {
            return None;
        }
        let code = strip(loinc);
        if let Some(canon) = self.codes.get(code) {
            return Some(canon);
        }
        if name.is_empty() {
            return None;
        }
        let canon = self.listed(&lower(strip(name)))?;
        let coded = self.labs.get(canon).is_some_and(|lab| lab.coded);
        (code.is_empty() || !coded).then_some(canon)
    }

    /// `series_name`: the name an importer gives a lab's series
    pub fn series(
        &self,
        test: &str,
        loinc: &str,
        panels: &[&str],
        specimen: Option<&str>,
    ) -> String {
        let canon = self.canonical(test, loinc).filter(|c| !c.is_empty());
        let code = strip(loinc);
        if let Some(canon) = canon {
            if canon != BLOOD_ALONE && code.is_empty() {
                let said = self.specimen_said(test, panels, specimen);
                if !said.is_empty() {
                    return format!("{} ({said})", self.display(canon));
                }
            }
            return canon.to_owned();
        }
        if !self.unlisted(test)
            && !code.is_empty()
            && let Some(listed) = self.listed(&lower(strip(test)))
        {
            let code = join_words(code);
            let code = first(&code, CODE_SHOWN);
            return format!("{} (LOINC {code})", self.display(listed));
        }
        test.to_owned()
    }

    /// The list's LOINC code for a lab, by its canonical name
    pub fn loinc_of(&self, name: &str) -> Option<&str> {
        if self.unlisted(name) {
            return None;
        }
        self.labs.get(name)?.loinc.as_deref()
    }

    /// The listed lab that a series' name tells apart by what it was measured in, "Glucose (urine)" (0.4.2's
    /// `specimen_base`)
    pub(crate) fn specimen_base(&self, name: &str) -> Option<&str> {
        let (base, said) = name.strip_suffix(')')?.rsplit_once(" (")?;
        let told = !base.is_empty()
            && base.chars().take(201).count() <= 200
            && !base.contains('\n')
            && SPECIMENS.iter().skip(1).any(|one| one.said == said)
            && !self.knows(&lower(name));
        let listed = self.defs.iter().map(|(canon, _)| canon.as_str());
        told.then_some(())?;
        listed.into_iter().find(|canon| self.display(canon) == base)
    }

    /// Whether a series' name is such a one
    pub(crate) fn told_by_specimen(&self, name: &str) -> bool {
        self.specimen_base(name).is_some()
    }

    /// `specimen_said`: what a result was measured in, where that isn't blood; `""` where nothing says, it is blood,
    /// or the test's name says it for itself
    pub fn specimen_said(&self, test: &str, panels: &[&str], specimen: Option<&str>) -> String {
        if measured(test) != 0 {
            return String::new();
        }
        let said = specimen.map_or(0, measured);
        let one = only(said)
            .or_else(|| panels.iter().find_map(|panel| panel_of(panel)))
            .filter(|one| one.said != "blood");
        one.map_or_else(String::new, |one| one.said.to_owned())
    }

    /// `resolve_name`: the series of `labs` a component's name is put in. A listed lab in another unit than its
    /// series' is "<name> (<org>)", so the two don't share an axis.
    pub fn resolve(&self, name: &str, unit: &str, org: &str, labs: &SeriesUnits) -> String {
        let lowered = lower(name);
        let listed = (!self.unlisted(name))
            .then(|| self.listed(&lowered))
            .flatten();
        let canon = listed.or_else(|| labs.lower.get(&lowered).map(String::as_str));
        let Some(canon) = canon.filter(|canon| !canon.is_empty()) else {
            return name.to_owned();
        };
        match labs.units.get(canon) {
            Some((held, split))
                if !held.is_empty() && !unit.is_empty() && *split != split_for(canon, unit) =>
            {
                format!("{canon} ({org})")
            }
            _ => canon.to_owned(),
        }
    }
}

// What a panel's or a specimen's words say a result was measured in. 0.4.2's patterns, each word of them written out;
// one that ends in `*` goes on for as long as the word does.

struct Specimen {
    said: &'static str,
    words: &'static [&'static str],
    /// The other words of a panel of this specimen alone, besides `OF_ANY`
    of_one: &'static str,
}

const SPECIMENS: [Specimen; 7] = [
    Specimen {
        said: "blood",
        words: &["blood", "bld", "serum", "plasma", "clearance"],
        of_one: "",
    },
    Specimen {
        said: "urine",
        words: &[
            "urines",
            "urine",
            "urinary",
            "urinalysis",
            "urinalyses",
            "ua",
            "u/a",
            "ur",
            "microalb*",
        ],
        of_one: "alb albumin creat creatinine dip dipstick gross m macroscopic micro midstream prot protein ratio \
                 sediment stick total",
    },
    Specimen {
        said: "CSF",
        words: &["csf", "cerebrospinal", "spinal fluid"],
        of_one: "cell cells count counts diff differential fluid glucose gram protein total",
    },
    Specimen {
        said: "stool",
        words: &["stools", "stool", "feces", "faeces", "fecal", "faecal"],
        of_one: "fat fit immunochemical occult ova parasite parasites",
    },
    Specimen {
        said: "saliva",
        words: &["saliva", "salivary"],
        of_one: "cortisol",
    },
    Specimen {
        said: "sweat",
        words: &["sweat"],
        of_one: "chloride",
    },
    Specimen {
        said: "body fluid",
        words: &[
            "body fluid",
            "pleural fluid",
            "peritoneal fluid",
            "ascitic fluid",
            "synovial fluid",
            "joint fluid",
            "pericardial fluid",
            "amniotic fluid",
        ],
        of_one: "cell cells count counts diff differential glucose gram protein total",
    },
];

/// Words of a panel of any one specimen
const OF_ANY: &str = "a and analysis automated by clean catch collection complete culture exam examination for hour \
    hours hr hrs if in indicated manual microscopic microscopy of only panel poc poct random randm reflex reflexed \
    rflx routine sample screen specimen spot stain studies study test tests timed to void w with";

/// Looked for, not measured in
const NOT_A_SPECIMEN: &[&str] = &[
    "occult blood",
    "red blood cells",
    "red blood cell",
    "white blood cells",
    "white blood cell",
];

const WITHOUT: &[&str] = &[
    "without micro*",
    "without reflex",
    "without culture",
    "w/o micro*",
    "w/o reflex",
    "w/o culture",
    "no micro*",
    "no reflex",
    "no culture",
];

/// A letter as `re.I` reads it beside the patterns' letters
fn fold(c: char) -> char {
    match c {
        '\u{17f}' => 's',
        '\u{130}' | '\u{131}' => 'i',
        _ => c.to_ascii_lowercase(),
    }
}

/// The end of the first of `words` at `i` that a word ends with
fn word_at(s: &str, i: usize, words: &[&str]) -> Option<usize> {
    let rest = s.get(i..)?;
    words.iter().find_map(|word| {
        let (word, goes_on) = match word.strip_suffix('*') {
            Some(word) => (word, true),
            None => (*word, false),
        };
        let mut chars = rest.chars();
        let mut wanted = word.chars();
        let same = wanted.all(|w| chars.next().is_some_and(|c| fold(c) == fold(w)));
        if !same {
            return None;
        }
        let after = chars.as_str();
        let left = if goes_on {
            after.trim_start_matches(is_word)
        } else {
            after
        };
        (!left.starts_with(is_word)).then_some(s.len() - left.len())
    })
}

/// The places where a word starts
fn starts(s: &str) -> impl Iterator<Item = usize> {
    let mut after_word = false;
    s.char_indices().filter_map(move |(i, c)| {
        let word = is_word(c);
        let starts = word && !after_word;
        after_word = word;
        starts.then_some(i)
    })
}

/// `s` with each of `words` that stands as whole words written as a space
fn blanked(s: &str, words: &[&str]) -> String {
    let mut out = String::with_capacity(s.len());
    let mut from = 0;
    for i in starts(s) {
        if i >= from
            && let Some(end) = word_at(s, i, words)
        {
            out.push_str(s.get(from..i).unwrap_or_default());
            out.push(' ');
            from = end;
        }
    }
    out.push_str(s.get(from..).unwrap_or_default());
    out
}

/// `_measured_in`: a bit for each of `SPECIMENS` a text's first 500 characters name
fn measured(text: &str) -> u8 {
    let text = blanked(&join_words(first(text, 500)), NOT_A_SPECIMEN);
    let mut said = 0;
    for i in starts(&text) {
        for (bit, specimen) in SPECIMENS.iter().enumerate() {
            if word_at(&text, i, specimen.words).is_some() {
                said |= 1 << bit;
            }
        }
    }
    said
}

/// The specimen of `said` where it is one alone
fn only(said: u8) -> Option<&'static Specimen> {
    if said.count_ones() != 1 {
        return None;
    }
    SPECIMENS
        .iter()
        .enumerate()
        .find_map(|(bit, specimen)| (said == 1 << bit).then_some(specimen))
}

/// `_panel_of`: the one specimen a panel's words name; none for none, two, or one beside words that may be of blood
/// tests
fn panel_of(panel: &str) -> Option<&'static Specimen> {
    let one = only(measured(panel))?;
    if one.said == "blood" {
        return Some(one);
    }
    if panel.chars().nth(500).is_some() {
        return None;
    }
    let rest = blanked(&blanked(&join_words(panel), NOT_A_SPECIMEN), WITHOUT);
    let rest = lower(&blanked(&rest, one.words));
    let known = |word: &str| {
        OF_ANY
            .split_ascii_whitespace()
            .chain(one.of_one.split_ascii_whitespace())
            .any(|known| known == word)
    };
    rest.split(|c| !is_word(c) || c == '_' || decimal(c).is_some())
        .filter(|word| !word.is_empty())
        .all(known)
        .then_some(one)
}
