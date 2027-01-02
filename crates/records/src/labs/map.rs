//! Which chart a lab is filed under, what a series might be the same test as, and the names labs are shown by

use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};

use indexmap::{IndexMap, IndexSet};
use pycompat::difflib::ratio;
use pycompat::json::{Value, py_str};
use pycompat::text::{casefold, join_words, lower, split, strip};
use vault::password::Pepper;

use super::names::{LabNames, truthy};
use super::shown;
use crate::Edition;
use crate::base::kinds::{Part, as_text, read};
use crate::base::names::SRC_FMT;
use crate::calc::units::unit_rule;
use crate::keys::marks::lab_map;
use crate::keys::names::{name_norm, unit_for, unit_key};
use crate::snapshot::ctx::Settings;
use crate::snapshot::records::{Map, Records};
use crate::snapshot::rows::{LabmapRow, Rows, SeriesBody};

/// Suggestions for one series, at most
pub const SUGGESTIONS: usize = 3;
/// `difflib` ratio of the evened-out names from which a name is similar
pub const SIMILAR: f64 = 0.82;
/// A longer name is not compared for likeness
const COMPARED: usize = 200;

/// The marks on a series worked out each time the records are put together: never read from a stored one
pub const WORKED_OUT: [&str; 14] = [
    "same",
    "apart",
    "unlisted",
    "onDraw",
    "txtFlags",
    "savedAs",
    "_idents",
    "conv",
    "uk",
    "joinedFrom",
    "unitAsk",
    "unitAlias",
    "uc",
    "out",
];

/// Spellings labs shorten tests to
const ABBREV: [(&str, &str); 43] = [
    ("hgb", "hemoglobin"),
    ("hb", "hemoglobin"),
    ("hct", "hematocrit"),
    ("plt", "platelets"),
    ("plts", "platelets"),
    ("platelet", "platelets"),
    ("wbc", "white blood cells"),
    ("rbc", "red blood cells"),
    ("vit", "vitamin"),
    ("abs", "absolute"),
    ("absol", "absolute"),
    ("tot", "total"),
    ("chol", "cholesterol"),
    ("gluc", "glucose"),
    ("creat", "creatinine"),
    ("crea", "creatinine"),
    ("alk", "alkaline"),
    ("phos", "phosphatase"),
    ("bili", "bilirubin"),
    ("oh", "hydroxy"),
    ("25oh", "25 hydroxy"),
    ("ferr", "ferritin"),
    ("trig", "triglycerides"),
    ("trigs", "triglycerides"),
    ("mag", "magnesium"),
    ("mg", "magnesium"),
    ("k", "potassium"),
    ("na", "sodium"),
    ("cl", "chloride"),
    ("ca", "calcium"),
    ("alb", "albumin"),
    ("pct", "%"),
    ("percent", "%"),
    ("lymph", "lymphocytes"),
    ("lymphs", "lymphocytes"),
    ("mono", "monocytes"),
    ("monos", "monocytes"),
    ("eos", "eosinophils"),
    ("baso", "basophils"),
    ("neut", "neutrophils"),
    ("neuts", "neutrophils"),
    ("cnt", "count"),
    ("ct", "count"),
];
/// Words that don't tell two tests apart
const FILLER: [&str; 18] = [
    "b",
    "bld",
    "blood",
    "ext",
    "external",
    "level",
    "lvl",
    "p",
    "plas",
    "plasma",
    "quant",
    "quantitative",
    "result",
    "s",
    "ser",
    "serum",
    "test",
    "whole",
];
/// What a test was done on, as a name's word says it
const SPECIMEN: [(&str, &str); 16] = [
    ("serum", "serum"),
    ("ser", "serum"),
    ("plasma", "plasma"),
    ("plas", "plasma"),
    ("blood", "blood"),
    ("bld", "blood"),
    ("whole", "blood"),
    ("urine", "urine"),
    ("ur", "urine"),
    ("urn", "urine"),
    ("csf", "csf"),
    ("spinal", "csf"),
    ("saliva", "saliva"),
    ("stool", "stool"),
    ("fecal", "stool"),
    ("feces", "stool"),
];
/// Words that make another test of a name
const QUALIFIER: [&str; 21] = [
    "bound",
    "calc",
    "calculated",
    "conjugated",
    "direct",
    "fasting",
    "free",
    "hdl",
    "hs",
    "indirect",
    "ionised",
    "ionized",
    "ldl",
    "measured",
    "non",
    "random",
    "total",
    "ultrasensitive",
    "unbound",
    "unconjugated",
    "vldl",
];

/// A saved series: its id, import, importer and body as it is read
#[derive(Clone)]
pub struct Saved {
    pub id: i64,
    pub import: i64,
    pub format: Option<Box<str>>,
    /// Its import is among the profile's
    pub imported: bool,
    pub body: Map,
}

/// The series charted under another name than their import gave them
#[derive(Clone, Default)]
pub struct Refiled {
    /// Filed under another test by a person
    pub refiled: BTreeMap<i64, String>,
    /// Saved under a spelling the list learned since, beside the lab charted under another name
    pub joined: BTreeMap<i64, String>,
    /// `joined` among the series whose import is there
    charted: BTreeMap<i64, String>,
    /// How many of a person's changes, or series in one, are of another shape than a change has
    pub passed: usize,
    /// A match whose target can't be read was asked whether it keeps one of these series a test of its own. It is taken
    /// as one that doesn't: a target is there
    pub untold: bool,
}

impl Refiled {
    /// The name a series is charted under, where it isn't its own
    pub fn shown(&self, id: i64) -> Option<&str> {
        let name = self.joined.get(&id).or_else(|| self.refiled.get(&id));
        name.map(String::as_str)
    }
}

/// A series' body as stored, as it is read: its worked-out marks dropped, a name that isn't text read as text
pub fn series_body(body: Value, edition: Edition, left: &mut usize) -> Option<Map> {
    let Value::Object(body) = body else {
        return None;
    };
    let body: Map = body
        .into_iter()
        .filter(|(key, _)| !WORKED_OUT.contains(&key.as_str()))
        .map(|(key, value)| (key.as_str().to_owned(), value))
        .collect();
    let Some(Value::Object(mut body)) = read(Part::Series, Value::Object(body), edition, left)
    else {
        return None;
    };
    if !matches!(body.get("name"), Some(Value::Str(_))) {
        let name = as_text(body.get("name").unwrap_or(&Value::Null));
        body.insert("name", Value::Str(name));
    }
    Some(body)
}

/// The profile's saved series, in id order, from their rows and bodies
pub fn saved(
    rows: &Rows,
    bodies: Vec<SeriesBody>,
    edition: Edition,
    left: &mut usize,
) -> Vec<Saved> {
    let formats: HashMap<i64, &str> = rows.imports.iter().map(|i| (i.id, &*i.format)).collect();
    let one = |(row, body): (&crate::snapshot::rows::SeriesRow, SeriesBody)| {
        // a saved series is an object: one that isn't is left out and counted
        *left += usize::from(!matches!(body.body, Value::Object(_)));
        let body = series_body(body.body, edition, left)?;
        let format = formats.get(&row.import_id).copied();
        let came = match body.get(SRC_FMT) {
            Some(Value::Str(came)) if !came.is_empty() => Some(came.as_str()),
            _ => format,
        };
        Some(Saved {
            id: row.id,
            import: row.import_id,
            format: came.map(Box::from),
            imported: format.is_some(),
            body,
        })
    };
    rows.series.iter().zip(bodies).filter_map(one).collect()
}

/// `str(body.get(key) or "")`
fn said(body: &Map, key: &str) -> String {
    match body.get(key) {
        Some(value) if truthy(value) => py_str(value),
        _ => String::new(),
    }
}

/// A saved series' name as its lab reported it: kept beside the name a match gave it
pub fn reported(body: &Map) -> String {
    match body.get("reported") {
        Some(value) if truthy(value) => py_str(value),
        _ => said(body, "name"),
    }
}

/// A series' LOINC code: its own, else the one its source key names
pub fn series_loinc(body: &Map) -> String {
    let mut code = said(body, "loinc");
    if code.is_empty()
        && let Some(Value::Str(key)) = body.get("key")
        && let Some(named) = key.strip_prefix("loinc:")
    {
        code = named.to_owned();
    }
    strip(&code).to_owned()
}

/// Whether a series is a watch's chart or a visit's Vitals, which are no lab's
fn watched(body: &Map) -> bool {
    body.get("watch").is_some_and(truthy)
        || matches!(body.get("panel"), Some(Value::Str(p)) if p == "Vitals")
}

/// The name each series was last changed to by a person's changes, taken in the order they were made, and how many of
/// those changes or their series can't be read
fn refiled_as(rows: &Rows) -> (BTreeMap<i64, String>, usize) {
    let mut out = BTreeMap::new();
    let mut passed = 0;
    let mut changes: Vec<_> = rows
        .labmap_changes
        .iter()
        .filter(|c| c.series > 0)
        .collect();
    changes.sort_by_key(|c| c.id);
    for change in changes {
        let series = match &change.value {
            Value::Object(value) => value.get("series"),
            _ => None,
        };
        let Some(Value::Object(series)) = series else {
            passed += 1;
            continue;
        };
        for (id, name) in series.iter() {
            match strip(id.as_str()).parse() {
                Ok(id) => {
                    out.insert(id, py_str(name));
                }
                Err(_) => passed += 1,
            }
        }
    }
    (out, passed)
}

/// The choices people remembered, each found by the keyed hash of what a series is known by
struct Remembered<'a, H> {
    by: HashMap<&'a str, &'a LabmapRow>,
    /// The profile whose records these are: its own choices are keyed with it
    profile: Option<i64>,
    /// `lab_map`, given the importer, name, unit and code, and the profile for its own choice
    hash: H,
    /// What was found for each series asked about
    kept: HashMap<i64, bool>,
    /// The choices whose target is there and can't be read
    unread: &'a HashSet<i64>,
    /// One of those was asked
    untold: bool,
}

impl<H: FnMut([&str; 4], Option<i64>) -> String> Remembered<'_, H> {
    /// Whether the choice remembered for a series' name as reported is to keep it a test of its own
    fn keeps_apart(&mut self, series: &Saved) -> bool {
        if self.by.is_empty() {
            return false;
        }
        let (by, profile, hash) = (&self.by, self.profile, &mut self.hash);
        let (unread, untold) = (self.unread, &mut self.untold);
        *self.kept.entry(series.id).or_insert_with(|| {
            let importer = series.format.as_deref().unwrap_or("None");
            let (name, unit) = (reported(&series.body), said(&series.body, "unit"));
            let code = series_loinc(&series.body);
            let ident = [importer, &name, &unit, &code];
            // the profile's own choice, else the one for every profile
            let own = profile.and_then(|p| by.get(hash(ident, Some(p)).as_str()));
            let Some(found) = own.or_else(|| by.get(hash(ident, None).as_str())) else {
                return false;
            };
            if unread.contains(&found.id) {
                *untold = true;
                return false;
            }
            found.target.as_deref().is_none_or(str::is_empty)
        })
    }
}

/// The series saved under a spelling the list learned since, where the lab is charted under another name too
fn listed<H: FnMut([&str; 4], Option<i64>) -> String>(
    saved: &[&Saved],
    refiled: &BTreeMap<i64, String>,
    names: &LabNames,
    remembered: &mut Remembered<'_, H>,
) -> BTreeMap<i64, String> {
    let charted: Vec<(&Saved, String)> = saved
        .iter()
        .filter(|s| !watched(&s.body))
        .map(|&s| {
            let name = refiled.get(&s.id).cloned();
            (s, name.unwrap_or_else(|| said(&s.body, "name")))
        })
        .collect();
    let mut labs: HashMap<&str, BTreeSet<&str>> = HashMap::new();
    for (_, name) in &charted {
        if let Some(canon) = names.listed(&lower(&join_words(name))) {
            labs.entry(canon).or_default().insert(name);
        }
    }
    let wanted: Vec<(&Saved, &str, &str)> = charted
        .iter()
        .filter_map(|(series, name)| {
            let canon = names.learned(&lower(&join_words(name)))?;
            let other = labs
                .get(canon)
                .is_some_and(|held| held.iter().any(|n| n != name));
            (canon != name && other).then_some((*series, name.as_str(), canon))
        })
        .collect();
    let kept: BTreeSet<String> = wanted
        .iter()
        .filter(|(series, ..)| remembered.keeps_apart(series))
        .map(|(_, name, _)| name_norm(name))
        .collect();
    let joined = wanted
        .iter()
        .filter(|(_, name, _)| !kept.contains(&name_norm(name)));
    joined
        .map(|(series, _, canon)| (series.id, (*canon).to_owned()))
        .collect()
}

/// The series of `saved` charted under another name
pub fn refiled(rows: &Rows, saved: &[Saved], names: &LabNames, pepper: &Pepper) -> Refiled {
    refiled_with(
        rows,
        saved,
        names,
        |[importer, name, unit, code], profile| {
            lab_map(pepper, importer, name, unit, code, profile)
        },
    )
}

/// [`refiled`], where the matches numbered in `unread` have a target that can't be read: [`Refiled::untold`] says
/// whether that matters to the series
pub fn refiled_but(
    rows: &Rows,
    saved: &[Saved],
    names: &LabNames,
    pepper: &Pepper,
    unread: &HashSet<i64>,
) -> Refiled {
    refiled_told(
        rows,
        saved,
        names,
        unread,
        |[importer, name, unit, code], profile| {
            lab_map(pepper, importer, name, unit, code, profile)
        },
    )
}

fn refiled_with(
    rows: &Rows,
    saved: &[Saved],
    names: &LabNames,
    hash: impl FnMut([&str; 4], Option<i64>) -> String,
) -> Refiled {
    refiled_told(rows, saved, names, &HashSet::new(), hash)
}

fn refiled_told(
    rows: &Rows,
    saved: &[Saved],
    names: &LabNames,
    unread: &HashSet<i64>,
    hash: impl FnMut([&str; 4], Option<i64>) -> String,
) -> Refiled {
    let (refiled, passed) = refiled_as(rows);
    let mut by: HashMap<&str, &LabmapRow> = HashMap::new();
    for choice in &rows.labmaps {
        by.entry(&choice.lookup).or_insert(choice);
    }
    let mut remembered = Remembered {
        by,
        profile: rows.series.first().map(|s| s.profile_id),
        hash,
        kept: HashMap::new(),
        unread,
        untold: false,
    };
    let all: Vec<&Saved> = saved.iter().collect();
    let joined = listed(&all, &refiled, names, &mut remembered);
    let there: Vec<&Saved> = saved.iter().filter(|s| s.imported).collect();
    let charted = if there.len() == all.len() {
        joined.clone()
    } else {
        listed(&there, &refiled, names, &mut remembered)
    };
    Refiled {
        refiled,
        joined,
        charted,
        passed,
        untold: remembered.untold,
    }
}

/// `{a name charted no more: the lab it is charted as}`, the name with the most results first
pub fn joined_names(rows: &Rows, saved: &[Saved], filed: &Refiled) -> Vec<(String, String)> {
    let mut counts: HashMap<i64, usize> = HashMap::new();
    for result in &rows.results {
        *counts.entry(result.series_id).or_default() += 1;
    }
    let mut out: IndexMap<String, (usize, &str)> = IndexMap::new();
    for series in saved.iter().filter(|s| s.imported) {
        let Some(lab) = filed.charted.get(&series.id) else {
            continue;
        };
        let name = filed.refiled.get(&series.id).cloned();
        let name = name.unwrap_or_else(|| said(&series.body, "name"));
        let texts = match series.body.get("txt") {
            Some(Value::Array(texts)) => texts.len(),
            _ => 0,
        };
        let results = counts.get(&series.id).copied().unwrap_or_default();
        let held = out.entry(name).or_insert((0, lab));
        held.0 = held.0.saturating_add(results).saturating_add(texts);
    }
    let mut out: Vec<(String, (usize, &str))> = out.into_iter().collect();
    out.sort_by(|a, b| b.1.0.cmp(&a.1.0).then_with(|| a.0.cmp(&b.0)));
    out.into_iter()
        .map(|(name, (_, lab))| (name, lab.to_owned()))
        .collect()
}

/// The settings kept by lab name that are carried to the name a lab is charted under
const LAB_LISTS: [&str; 2] = ["overview.keyLabs", "trends.defaultLabs"];

/// `ranges.norm_name` of a settings row's lab
fn row_lab(row: &Map) -> String {
    casefold(&join_words(&said(row, "lab")))
}

/// Each lab name the settings hold
fn settings_names(settings: &Settings) -> Vec<&str> {
    fn texts<'a>(value: Option<&'a Value>, out: &mut Vec<&'a str>) {
        if let Some(Value::Array(items)) = value {
            out.extend(items.iter().filter_map(|item| match item {
                Value::Str(text) => Some(text.as_str()),
                _ => None,
            }));
        }
    }
    let mut out = Vec::new();
    if let Some(Value::Object(nicknames)) = settings.get("labNicknames") {
        out.extend(nicknames.keys().map(|k| k.as_str()));
    }
    for key in LAB_LISTS {
        texts(settings.get(key), &mut out);
    }
    if let Some(Value::Array(views)) = settings.get("trends.views") {
        for view in views {
            if let Value::Object(view) = view {
                texts(view.get("labs"), &mut out);
            }
        }
    }
    if let Some(Value::Array(rows)) = settings.get("ranges.overrides") {
        out.extend(rows.iter().filter_map(|row| match row {
            Value::Object(row) => match row.get("lab") {
                Some(Value::Str(lab)) => Some(lab.as_str()),
                _ => None,
            },
            _ => None,
        }));
    }
    out
}

/// Whether a setting names a spelling the list learned, so that [`carried`] may change something
pub fn names_learned(settings: &Settings, names: &LabNames) -> bool {
    let learned = |name: &str| names.learned(&lower(&join_words(name))).is_some();
    settings_names(settings).into_iter().any(learned)
}

/// A list of lab names with each old name's place taken by its lab, or left out where the lab is listed itself
fn carried_list(list: &[Value], joined: &IndexMap<&str, &str>) -> Vec<Value> {
    let listed: BTreeSet<&str> = list
        .iter()
        .filter_map(|item| match item {
            Value::Str(text) => Some(text.as_str()),
            _ => None,
        })
        .collect();
    let mut taken = BTreeSet::new();
    let one = |item: &Value| {
        let lab = match item {
            Value::Str(old) => joined.get(old.as_str()),
            _ => None,
        };
        match lab {
            None => {
                if let Value::Str(text) = item {
                    taken.insert(text.clone());
                }
                Some(item.clone())
            }
            Some(&lab) => (!listed.contains(lab) && taken.insert(lab.to_owned()))
                .then(|| Value::Str(lab.to_owned())),
        }
    };
    list.iter().filter_map(one).collect()
}

/// The settings with those saved under a name of `joined` applied to its lab, where the lab has none of its own: of two
/// such names of one lab, the first one's
pub fn carried(mut settings: Settings, joined: &[(String, String)]) -> Settings {
    if joined.is_empty() {
        return settings;
    }
    let map: IndexMap<&str, &str> = joined
        .iter()
        .map(|(o, n)| (o.as_str(), n.as_str()))
        .collect();
    let mut changed: Vec<(&str, Value)> = Vec::new();
    if let Some(Value::Object(nicknames)) = settings.get("labNicknames") {
        let mut nicknames = nicknames.clone();
        for (&old, &lab) in &map {
            if nicknames.get(lab).is_none()
                && let Some(nickname) = nicknames.get(old).cloned()
            {
                nicknames.insert(lab.to_owned(), nickname);
            }
        }
        changed.push(("labNicknames", Value::Object(nicknames)));
    }
    for key in LAB_LISTS {
        if let Some(Value::Array(list)) = settings.get(key) {
            changed.push((key, Value::Array(carried_list(list, &map))));
        }
    }
    if let Some(Value::Array(views)) = settings.get("trends.views") {
        let view = |view: &Value| {
            let mut view = view.clone();
            if let Value::Object(held) = &mut view
                && let Some(Value::Array(labs)) = held.get_mut("labs")
            {
                *labs = carried_list(labs, &map);
            }
            view
        };
        changed.push((
            "trends.views",
            Value::Array(views.iter().map(view).collect()),
        ));
    }
    if let Some(Value::Array(rows)) = settings.get("ranges.overrides") {
        let mut rows = rows.clone();
        // the rows of each lab's name, so that each old name's are found at once
        let mut by: HashMap<String, Vec<Map>> = HashMap::new();
        for row in &rows {
            if let Value::Object(row) = row {
                by.entry(row_lab(row)).or_default().push(row.clone());
            }
        }
        for (&old, &lab) in &map {
            let norm = |name: &str| casefold(&join_words(name));
            let (old, new) = (norm(old), norm(lab));
            if by.contains_key(&new) {
                continue;
            }
            let mine: Vec<Map> = by
                .get(&old)
                .into_iter()
                .flatten()
                .cloned()
                .map(|mut row| {
                    row.insert("lab", Value::Str(lab.to_owned()));
                    row
                })
                .collect();
            if !mine.is_empty() {
                rows.extend(mine.iter().cloned().map(Value::Object));
                by.insert(new, mine);
            }
        }
        changed.push(("ranges.overrides", Value::Array(rows)));
    }
    for (key, value) in changed {
        if let Some(slot) = settings.clone().with(key, value) {
            settings = slot;
        }
    }
    settings
}

/// A test's name with common abbreviations spelled out and filler words left out, for comparing names
pub fn even(name: &str) -> String {
    let norm = name_norm(name).replace('_', " ");
    let words: Vec<&str> = split(&norm)
        .flat_map(|word| {
            let spelled = ABBREV.iter().find(|(short, _)| *short == word);
            split(spelled.map_or(word, |(_, long)| long))
        })
        .collect();
    let kept: Vec<&str> = words
        .iter()
        .filter(|w| !FILLER.contains(w))
        .copied()
        .collect();
    if kept.is_empty() { words } else { kept }.join(" ")
}

/// The specimens a name says it was measured in ("blood" in "Red blood cells" names the cells, not a specimen)
fn specimens(norm: &str) -> BTreeSet<&'static str> {
    let mut words = split(norm).peekable();
    let mut out = BTreeSet::new();
    while let Some(word) = words.next() {
        if let Some((_, specimen)) = SPECIMEN.iter().find(|(said, _)| *said == word)
            && !matches!(words.peek(), Some(&("cells" | "cell")))
        {
            out.insert(*specimen);
        }
    }
    out
}

/// What [`same_name`] holds two names to: evened out, their single letters and their specimens
#[derive(PartialEq, Eq)]
struct Written {
    even: String,
    letters: BTreeSet<char>,
    specimens: BTreeSet<&'static str>,
}

impl Written {
    fn of(name: &str) -> Written {
        let norm = name_norm(name).replace('_', " ");
        let single = |word: &str| {
            let mut chars = word.chars();
            chars.next().filter(|_| chars.next().is_none())
        };
        Written {
            even: even(name),
            letters: split(&norm).filter_map(single).collect(),
            specimens: specimens(&norm),
        }
    }
}

/// Whether two names are one test written another way: evened out alike, no single letter left out of one as a filler
/// word, and the same specimens
pub fn same_name(a: &str, b: &str) -> bool {
    Written::of(a) == Written::of(b)
}

/// A bit for each of [`QUALIFIER`] an evened name says, its short spellings read as the long ones
fn qualifiers(evened: &str) -> u32 {
    let mut out = 0;
    for word in split(evened) {
        let word = match word {
            "calc" => "calculated",
            "ionised" => "ionized",
            other => other,
        };
        let at = QUALIFIER.iter().position(|q| *q == word);
        out |= at
            .and_then(|at| 1_u32.checked_shl(u32::try_from(at).ok()?))
            .unwrap_or(0);
    }
    out
}

/// Whether qualifying words of the two differ by more than "total"
fn apart_by(a: u32, b: u32) -> bool {
    let total = qualifiers("total");
    (a ^ b) & !total != 0
}

/// Whether a qualifying word names another test of one name than of the other: HDL and LDL, free and total
pub fn told_apart(a: &str, b: &str) -> bool {
    apart_by(qualifiers(&even(a)), qualifiers(&even(b)))
}

/// Whether a series' LOINC code is only the one the list gives its name without its last "(…)": it says nothing of
/// what test it is, unless the bracket is the series' own unit or the list knows the name whole
fn lent(name: &str, unit: &str, code: &str, names: &LabNames) -> bool {
    let name = strip(name);
    let Some((stem, bracket)) = name.rsplit_once(" (") else {
        return false;
    };
    let Some(bracket) = bracket.strip_suffix(')') else {
        return false;
    };
    let unit = unit_key(unit);
    if code.is_empty() || stem.is_empty() || names.listed(&lower(name)).is_some() {
        return false;
    }
    if !unit.is_empty() && unit_key(bracket) == unit {
        return false;
    }
    let listed = names
        .canonical(stem, "")
        .and_then(|base| names.loinc_of(base));
    listed.is_some() && listed == code.split('|').next()
}

/// A series' LOINC code as evidence of what test it is: "" for one its name was lent
pub fn own_code(series: &Map, names: &LabNames) -> String {
    let code = series_loinc(series);
    let own = series.get("loinc").is_some_and(truthy);
    if !own && lent(&said(series, "name"), &said(series, "unit"), &code, names) {
        String::new()
    } else {
        code
    }
}

/// Whether a name would be matched to a target unasked, without a profile to look in: kept separate, the same name, an
/// alias or the list's code for it, or the same name written another way
pub fn fits(name: &str, loinc: &str, target: Option<&str>, unit: &str, names: &LabNames) -> bool {
    let code = strip(loinc);
    let code = if lent(name, unit, code, names) {
        ""
    } else {
        code
    };
    let Some(target) = target else { return true };
    name_norm(name) == name_norm(target)
        || names.canonical(name, code) == Some(target)
        || (!code.is_empty() && names.loinc_of(target) == Some(code))
        || same_name(name, target)
}

/// A test the profile charts
#[derive(Clone, Default)]
pub struct Have {
    /// The unit most of its series have
    pub unit: String,
    pub codes: Vec<String>,
}

/// The profile's lab series as charted, by name, in the order first met
pub fn profile_series(
    saved: &[Saved],
    filed: &Refiled,
    names: &LabNames,
) -> IndexMap<String, Have> {
    let mut found: IndexMap<String, (IndexMap<String, usize>, IndexSet<String>)> = IndexMap::new();
    for series in saved {
        let shown = filed
            .charted
            .get(&series.id)
            .or_else(|| filed.refiled.get(&series.id));
        let name = shown.cloned().unwrap_or_else(|| said(&series.body, "name"));
        let mut body = series.body.clone();
        body.insert("name", Value::Str(name.clone()));
        let code = own_code(&body, names);
        let (units, codes) = found.entry(name).or_default();
        *units.entry(said(&body, "unit")).or_default() += 1;
        if !code.is_empty() {
            codes.insert(code);
        }
    }
    let have = |(name, (units, codes)): (String, (IndexMap<String, usize>, IndexSet<String>))| {
        // the first of the most
        let mut unit = (String::new(), 0);
        for (said, count) in units {
            if count > unit.1 {
                unit = (said, count);
            }
        }
        let have = Have {
            unit: unit.0,
            codes: codes.into_iter().collect(),
        };
        (name, have)
    };
    found.into_iter().map(have).collect()
}

/// A series a lab might be put in
#[derive(Clone, PartialEq, Eq)]
pub struct Suggestion {
    pub name: String,
    pub unit: String,
    pub reason: &'static str,
    /// Sure enough for a review to put it in the box
    pub sure: bool,
}

/// The type's name only: it holds what a record says
impl std::fmt::Debug for Suggestion {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Suggestion")
    }
}

/// A spelling as names are held against it, worked out once
struct Form {
    written: Written,
    qualifiers: u32,
    /// The evened name's length in characters, and how often each is in it, by character; empty for one too long to
    /// compare
    length: usize,
    counts: Vec<(char, usize)>,
}

impl Form {
    fn of(name: &str) -> Form {
        let written = Written::of(name);
        let qualifiers = qualifiers(&written.even);
        let length = written.even.chars().take(COMPARED + 1).count();
        let mut counts = BTreeMap::new();
        if length <= COMPARED {
            for c in written.even.chars() {
                *counts.entry(c).or_insert(0) += 1;
            }
        }
        Form {
            written,
            qualifiers,
            length,
            counts: counts.into_iter().collect(),
        }
    }
}

/// `2.0 * matches / length` as `difflib` works it out
fn score(matches: usize, length: usize) -> f64 {
    let float = |n: usize| f64::from(u32::try_from(n).unwrap_or(u32::MAX));
    if length == 0 {
        1.0
    } else {
        2.0 * float(matches) / float(length)
    }
}

/// The characters two spellings share, each as often as both have it
fn shared(a: &Form, b: &Form) -> usize {
    let mut others = b.counts.iter().peekable();
    let mut out = 0;
    for &(c, n) in &a.counts {
        while others.next_if(|other| other.0 < c).is_some() {}
        if let Some(&&(other, m)) = others.peek()
            && other == c
        {
            out += n.min(m);
        }
    }
    out
}

/// Takes `n` from what is left, and everything where that isn't there
fn take(left: &mut usize, n: usize) -> Option<()> {
    let rest = left.checked_sub(n);
    *left = rest.unwrap_or(0);
    rest.map(|_| ())
}

/// What a comparison takes beyond its characters: setting it up
const COMPARISON: usize = 256;

/// How alike two evened names are, where that is [`SIMILAR`] at least; 0 else, and where either is too long to compare.
/// Their lengths and then their characters bound it: under the bound nothing is compared. A comparison takes from
/// `left` the characters of one times those of the other.
fn alike(a: &Form, b: &Form, left: &mut usize) -> Option<f64> {
    let length = a.length.saturating_add(b.length);
    if a.length > COMPARED
        || b.length > COMPARED
        || score(a.length.min(b.length), length) < SIMILAR
        || score(shared(a, b), length) < SIMILAR
    {
        return Some(0.0);
    }
    take(
        left,
        a.length.saturating_mul(b.length).saturating_add(COMPARISON),
    )?;
    let likeness = ratio(&a.written.even, &b.written.even);
    Some(if likeness >= SIMILAR { likeness } else { 0.0 })
}

/// Whether two units are one for the test `target`
fn compatible(target: &str, a: &str, b: &str) -> bool {
    unit_for(target, a) == unit_for(target, b)
}

/// The units [`unit_for`] reads by rules of their own, as it takes them
pub(crate) const UNIT_RULES: [&str; 3] = ["", "CO2", "MCHC"];

/// The place in [`UNIT_RULES`] of the rule [`unit_for`] reads the units of the test `target` by
fn rule_of(target: &str) -> usize {
    let rule = unit_rule(target).unwrap_or_default();
    UNIT_RULES
        .iter()
        .position(|r| *r == rule)
        .unwrap_or_default()
}

/// A test the profile charts, as series are held against it
struct Charted<'a> {
    name: &'a str,
    unit: &'a str,
    codes: BTreeSet<&'a str>,
    /// The list gives the lab of this name this code
    listed: Option<&'a str>,
    form: Form,
    /// The rule of its units, and its unit's form by it
    rule: usize,
    unit_form: String,
}

/// A listed lab, as series are held against it
struct Listed<'a> {
    name: &'a str,
    loinc: Option<&'a str>,
    spelled: Vec<Form>,
}

/// The profile's charts and the list's labs, worked out once for all the series a suggestion is looked for
pub struct Suggester<'a> {
    names: &'a LabNames,
    have: &'a IndexMap<String, Have>,
    charts: Vec<Charted<'a>>,
    /// The places in `charts` of those holding each code, by name
    coded: HashMap<&'a str, Vec<usize>>,
    listed: Vec<Listed<'a>>,
    /// Charts and spellings: what every series is held against
    held: usize,
}

impl<'a> Suggester<'a> {
    pub fn new(have: &'a IndexMap<String, Have>, names: &'a LabNames) -> Self {
        let code_of = |name: &str| {
            let listed = names.canonical(name, "").and_then(|c| names.loinc_of(c));
            listed.filter(|listed| !listed.is_empty())
        };
        let charts: Vec<Charted<'a>> = have
            .iter()
            .map(|(name, had)| Charted {
                name,
                unit: &had.unit,
                codes: had.codes.iter().map(String::as_str).collect(),
                listed: code_of(name),
                form: Form::of(name),
                rule: rule_of(name),
                unit_form: unit_for(name, &had.unit),
            })
            .collect();
        let mut by_name: Vec<usize> = (0..charts.len()).collect();
        by_name.sort_by_key(|&at| charts.get(at).map(|c| c.name));
        let mut coded: HashMap<&str, Vec<usize>> = HashMap::new();
        for at in by_name {
            for &code in charts.get(at).map(|c| &c.codes).into_iter().flatten() {
                coded.entry(code).or_default().push(at);
            }
        }
        let listed: Vec<Listed<'a>> = names
            .defs()
            .iter()
            .map(|(name, aliases)| Listed {
                name,
                loinc: names.loinc_of(name),
                spelled: std::iter::once(name)
                    .chain(aliases)
                    .map(|spelled| Form::of(spelled))
                    .collect(),
            })
            .collect();
        let spellings: usize = listed.iter().map(|l| l.spelled.len()).sum();
        let held = charts.len().saturating_add(spellings);
        Suggester {
            names,
            have,
            charts,
            coded,
            listed,
            held,
        }
    }

    /// Up to [`SUGGESTIONS`] series for a series, best first: by LOINC code, then by a name written another way or like
    /// it. None where `left`, which the looking takes from, doesn't reach: a step for each chart and spelling, and for
    /// each comparison of two names the characters of one times those of the other.
    pub fn suggest(&self, series: &Map, left: &mut usize) -> Option<Vec<Suggestion>> {
        let names = self.names;
        take(left, self.held)?;
        let (name, unit) = (said(series, "name"), said(series, "unit"));
        let code = own_code(series, names);
        let forms = UNIT_RULES.map(|rule| unit_for(rule, &unit));
        // whether the series' unit and a chart's are one for the chart's test
        let fits_unit = |chart: &Charted<'_>| forms.get(chart.rule) == Some(&chart.unit_form);
        let mut out: Vec<Suggestion> = Vec::new();
        let add = |out: &mut Vec<Suggestion>, target: &str, unit: &str, reason, sure| {
            if out.len() < SUGGESTIONS
                && target != name
                && !out.iter().any(|held| held.name == target)
            {
                out.push(Suggestion {
                    name: target.to_owned(),
                    unit: unit.to_owned(),
                    reason,
                    sure,
                });
            }
        };
        // a test the list gives another code than this one: it holds this code only as one filed there by its name
        let apart = |listed: Option<&str>| !code.is_empty() && listed.is_some_and(|l| l != code);
        if !code.is_empty() {
            for &at in self.coded.get(code.as_str()).into_iter().flatten() {
                if out.len() >= SUGGESTIONS {
                    break;
                }
                take(left, 1)?;
                let Some(chart) = self.charts.get(at) else {
                    continue;
                };
                if !fits_unit(chart) {
                    continue;
                }
                if apart(chart.listed) {
                    let why = "same LOINC code in its results, though Sanguity's list gives that test another";
                    add(&mut out, chart.name, chart.unit, why, false);
                } else {
                    add(&mut out, chart.name, chart.unit, "same LOINC code", true);
                }
            }
            for lab in &self.listed {
                if lab.loinc != Some(&code) {
                    continue;
                }
                match self.have.get(lab.name) {
                    Some(had) if compatible(lab.name, &had.unit, &unit) => {
                        add(&mut out, lab.name, &had.unit, "same LOINC code", true);
                    }
                    Some(_) => {}
                    None => {
                        let why =
                            "same LOINC code (from Sanguity's list of tests; no unit to compare)";
                        add(&mut out, lab.name, "", why, true);
                    }
                }
            }
        }
        if out.len() >= SUGGESTIONS {
            return Some(out);
        }
        // by name, never a test whose code isn't this one's, nor a name a qualifier tells apart
        let mine = Form::of(&name);
        let mut like: Vec<(f64, bool, &str, &str, &'static str, bool)> = Vec::new();
        for chart in &self.charts {
            let other_code =
                !code.is_empty() && !chart.codes.is_empty() && !chart.codes.contains(code.as_str());
            if other_code || apart_by(mine.qualifiers, chart.form.qualifiers) || !fits_unit(chart) {
                continue;
            }
            let (likeness, weak, why) = if mine.written == chart.form.written {
                (2.0, false, "same name written another way, same unit")
            } else {
                let likeness = alike(&mine, &chart.form, left)?;
                (likeness, true, "similar name, same unit")
            };
            if likeness >= SIMILAR {
                let sure = !weak && !apart(chart.listed);
                like.push((likeness, weak, chart.name, chart.unit, why, sure));
            }
        }
        for lab in &self.listed {
            let another = lab.loinc.filter(|l| !l.is_empty());
            if self.have.contains_key(lab.name)
                || (!code.is_empty() && another.is_some_and(|l| l != code))
            {
                continue;
            }
            let mut likeness: f64 = 0.0;
            for spelled in &lab.spelled {
                if !apart_by(mine.qualifiers, spelled.qualifiers) {
                    likeness = likeness.max(alike(&mine, spelled, left)?);
                }
            }
            if likeness >= SIMILAR {
                let why = "similar name (from Sanguity's list of tests; no unit to compare)";
                like.push((likeness, true, lab.name, "", why, false));
            }
        }
        like.sort_by(|a, b| {
            b.0.total_cmp(&a.0)
                .then_with(|| (a.1, a.2).cmp(&(b.1, b.2)))
        });
        for (_, _, target, unit, why, sure) in like {
            add(&mut out, target, unit, why, sure);
        }
        Some(out)
    }
}

/// [`Suggester::suggest`] of one series, looking as far as it takes
pub fn suggest(series: &Map, have: &IndexMap<String, Have>, names: &LabNames) -> Vec<Suggestion> {
    let mut left = usize::MAX;
    let found = Suggester::new(have, names).suggest(series, &mut left);
    found.unwrap_or_default()
}

/// The names a watch's metrics are charted by: the importers' daily metrics and the page's own
const WATCH: [&str; 46] = [
    "Active calories",
    "Awake during sleep",
    "Basal metabolic rate",
    "Blood glucose, daily average (CGM)",
    "Blood glucose, daily high (CGM)",
    "Blood glucose, daily low (CGM)",
    "Blood glucose, meter readings",
    "Blood pressure readings",
    "Blood pressure, diastolic, daily average",
    "Blood pressure, diastolic, daily highest",
    "Blood pressure, systolic, daily average",
    "Blood pressure, systolic, daily highest",
    "Body fat",
    "Body temperature, daily average",
    "Body temperature, daily highest",
    "Body water",
    "Body weight",
    "Bone mass",
    "CGM hours with readings",
    "CGM readings",
    "CGM readings 70–180 mg/dL",
    "CGM readings above 180 mg/dL",
    "CGM readings below 54 mg/dL",
    "CGM readings below 70 mg/dL (below 54 included)",
    "CGM readings by hour of the day: how many, and their 5th, 25th, 50th, 75th and 95th percentiles",
    "CGM readings by whole mg/dL",
    "Cardio fitness (VO2 max)",
    "Deep sleep",
    "Distance",
    "HRV (RMSSD)",
    "HRV (SDNN)",
    "Heart rate",
    "Heart rate, daily average",
    "Heart rate, daily high",
    "Heart rate, daily low",
    "Lean mass",
    "Light sleep",
    "REM sleep",
    "Respiratory rate",
    "Resting heart rate",
    "Skin temperature change",
    "Sleep",
    "SpO2, daily average",
    "SpO2, daily low",
    "Steps",
    "Weight",
];

/// The names a watch's metrics can be charted by: never a lab's shown name
pub fn watch_charts() -> Vec<&'static str> {
    WATCH.to_vec()
}

/// `{name: the name shown}` for the profile's labs and the names its result rows were reported under; `also`: more
/// names read as a row's are
pub fn lab_names(records: &Records, names: &LabNames, also: &[&str]) -> IndexMap<String, String> {
    let other: BTreeSet<&str> = records
        .labs
        .iter()
        .filter(|s| watched(&s.rest))
        .map(|s| &*s.name)
        .collect();
    let charted: Vec<&str> = records
        .labs
        .iter()
        .map(|s| &*s.name)
        .filter(|name| !other.contains(name))
        .collect();
    let mut rows: Vec<&str> = Vec::new();
    for event in &records.events {
        let id = event
            .get("id")
            .map_or_else(|| "None".to_owned(), |id| py_str(&id));
        let Some(Value::Object(details)) = records.details.get(&id) else {
            continue;
        };
        if !matches!(details.get("type"), Some(Value::Str(t)) if t == "result") {
            continue;
        }
        let Some(Value::Array(listed)) = details.get("rows") else {
            continue;
        };
        let series = match details.get("series") {
            Some(Value::Array(series)) => series.as_slice(),
            _ => &[],
        };
        for (at, row) in listed.iter().enumerate() {
            let Value::Array(row) = row else { continue };
            let in_other =
                matches!(series.get(at), Some(Value::Str(s)) if other.contains(s.as_str()));
            if let Some(Value::Str(name)) = row.first()
                && !other.contains(name.as_str())
                && !in_other
            {
                rows.push(name);
            }
        }
    }
    rows.extend_from_slice(also);
    let reserved: Vec<&str> = other.iter().copied().chain(WATCH).collect();
    shown::names(&charted, &rows, &reserved, names)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::snapshot::rows::SeriesRow;

    /// A series of each name, every other one from no import that is there, and as many choices that fit none
    fn held(series: i64) -> (Rows, Vec<Saved>) {
        let mut rows = Rows::default();
        let mut saved = Vec::new();
        for id in 0..=series {
            rows.series.push(SeriesRow {
                id,
                profile_id: 1,
                import_id: 1,
                key_hash: None,
            });
            let name = if id == 0 { "ALT" } else { "SGPT" };
            saved.push(Saved {
                id,
                import: 1,
                format: None,
                imported: id % 2 == 0,
                body: [("name", Value::Str(name.to_owned()))]
                    .into_iter()
                    .collect(),
            });
        }
        for id in 0..series {
            rows.labmaps.push(LabmapRow {
                id,
                lookup: format!("another {id}").into(),
                importer: "test".into(),
                source: Value::Null,
                target: None,
                created_by: None,
                created_name: "".into(),
                created: 0,
                changed_by: None,
                changed_name: None,
                changed: None,
                import_id: None,
                used: None,
                checked: None,
                profile_id: (id % 2 == 0).then_some(1),
            });
        }
        (rows, saved)
    }

    #[test]
    fn each_series_is_looked_up_once_for_its_profile_and_once_for_every_profile() {
        let list = r#"{"labs":{"ALT":{"aliases":["SGPT"],"learned":["SGPT"]}},"panels":[]}"#;
        let names = LabNames::read(list).ok(); // weakened: a test, which asks for it in the next line
        assert!(names.is_some());
        let (rows, saved) = held(2000);
        let mut hashed = 0;
        let filed = refiled_with(
            &rows,
            &saved,
            &names.unwrap_or_default(),
            |ident, profile| {
                hashed += 1;
                format!("{ident:?} {profile:?}")
            },
        );
        assert_eq!((filed.joined.len(), filed.charted.len()), (2000, 1000));
        assert_eq!(hashed, 4000);
    }
}
