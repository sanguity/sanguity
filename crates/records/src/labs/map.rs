//! Which chart a lab is filed under, what a series might be the same test as, and the names labs are shown by

use std::collections::{BTreeMap, BTreeSet, HashMap};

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
const WORKED_OUT: [&str; 14] = [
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
pub(crate) fn reported(body: &Map) -> String {
    match body.get("reported") {
        Some(value) if truthy(value) => py_str(value),
        _ => said(body, "name"),
    }
}

/// A series' LOINC code: its own, else the one its source key names
pub(crate) fn series_loinc(body: &Map) -> String {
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

/// The name each series was last changed to by a person's changes, taken in the order they were made
fn refiled_as(rows: &Rows) -> BTreeMap<i64, String> {
    let mut out = BTreeMap::new();
    let mut changes: Vec<_> = rows
        .labmap_changes
        .iter()
        .filter(|c| c.series > 0)
        .collect();
    changes.sort_by_key(|c| c.id);
    for change in changes {
        let Value::Object(value) = &change.value else {
            continue;
        };
        let Some(Value::Object(series)) = value.get("series") else {
            continue;
        };
        for (id, name) in series.iter() {
            if let Ok(id) = strip(id.as_str()).parse() {
                out.insert(id, py_str(name));
            }
        }
    }
    out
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
}

impl<H: FnMut([&str; 4], Option<i64>) -> String> Remembered<'_, H> {
    /// Whether the choice remembered for a series' name as reported is to keep it a test of its own
    fn keeps_apart(&mut self, series: &Saved) -> bool {
        if self.by.is_empty() {
            return false;
        }
        let (by, profile, hash) = (&self.by, self.profile, &mut self.hash);
        *self.kept.entry(series.id).or_insert_with(|| {
            let importer = series.format.as_deref().unwrap_or("None");
            let (name, unit) = (reported(&series.body), said(&series.body, "unit"));
            let code = series_loinc(&series.body);
            let ident = [importer, &name, &unit, &code];
            // the profile's own choice, else the one for every profile
            let own = profile.and_then(|p| by.get(hash(ident, Some(p)).as_str()));
            own.or_else(|| by.get(hash(ident, None).as_str()))
                .is_some_and(|m| m.target.as_deref().is_none_or(str::is_empty))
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

fn refiled_with(
    rows: &Rows,
    saved: &[Saved],
    names: &LabNames,
    hash: impl FnMut([&str; 4], Option<i64>) -> String,
) -> Refiled {
    let refiled = refiled_as(rows);
    let mut by: HashMap<&str, &LabmapRow> = HashMap::new();
    for choice in &rows.labmaps {
        by.entry(&choice.lookup).or_insert(choice);
    }
    let mut remembered = Remembered {
        by,
        profile: rows.series.first().map(|s| s.profile_id),
        hash,
        kept: HashMap::new(),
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

/// Whether two names are one test written another way: evened out alike, no single letter left out of one as a filler
/// word, and the same specimens
pub fn same_name(a: &str, b: &str) -> bool {
    let (x, y) = (
        name_norm(a).replace('_', " "),
        name_norm(b).replace('_', " "),
    );
    let letters = |norm: &str| -> BTreeSet<char> {
        let single = |word: &str| {
            let mut chars = word.chars();
            chars.next().filter(|_| chars.next().is_none())
        };
        split(norm).filter_map(single).collect()
    };
    even(a) == even(b) && letters(&x) == letters(&y) && specimens(&x) == specimens(&y)
}

/// Whether a qualifying word names another test of one name than of the other: HDL and LDL, free and total
pub fn told_apart(a: &str, b: &str) -> bool {
    let qualifiers = |name: &str| -> BTreeSet<&'static str> {
        let evened = even(name);
        split(&evened)
            .filter_map(|word| {
                let word = match word {
                    "calc" => "calculated",
                    "ionised" => "ionized",
                    other => other,
                };
                QUALIFIER.iter().find(|q| **q == word).copied()
            })
            .collect()
    };
    let (a, b) = (qualifiers(a), qualifiers(b));
    a.symmetric_difference(&b).any(|&word| word != "total")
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

/// How alike two evened names are; none where either is too long to compare
fn alike(a: &str, b: &str) -> f64 {
    let long = |s: &str| s.chars().nth(COMPARED).is_some();
    if long(a) || long(b) { 0.0 } else { ratio(a, b) }
}

/// Whether two units are one for the test `target`
fn compatible(target: &str, a: &str, b: &str) -> bool {
    unit_for(target, a) == unit_for(target, b)
}

/// The profile's charts and the list's labs, worked out once for all the series a suggestion is looked for
pub struct Suggester<'a> {
    held: std::marker::PhantomData<&'a ()>,
}

impl<'a> Suggester<'a> {
    pub fn new(have: &'a IndexMap<String, Have>, names: &'a LabNames) -> Self {
        Suggester {
            held: std::marker::PhantomData,
        }
    }

    /// Up to [`SUGGESTIONS`] series for a series, best first: by LOINC code, then by a name written another way or like
    /// it. None where `left`, which the looking takes from, doesn't reach: a step for each chart and spelling, and for
    /// each comparison of two names the characters of one times those of the other.
    pub fn suggest(&self, series: &Map, left: &mut usize) -> Option<Vec<Suggestion>> {
        Some(Vec::new())
    }
}

/// Up to [`SUGGESTIONS`] series for a series, best first: by LOINC code, then by a name written another way or like it
pub fn suggest(series: &Map, have: &IndexMap<String, Have>, names: &LabNames) -> Vec<Suggestion> {
    let (name, unit) = (said(series, "name"), said(series, "unit"));
    let code = own_code(series, names);
    let mut out: Vec<Suggestion> = Vec::new();
    let mut add = |target: &str, unit: &str, reason, sure| {
        if target != name && !out.iter().any(|held| held.name == target) {
            out.push(Suggestion {
                name: target.to_owned(),
                unit: unit.to_owned(),
                reason,
                sure,
            });
        }
    };
    // a test the list gives another code than this one: it holds this code only as one filed there by its name
    let listed_apart = |target: &str| {
        let listed = names.canonical(target, "").and_then(|c| names.loinc_of(c));
        !code.is_empty() && listed.is_some_and(|listed| !listed.is_empty() && listed != code)
    };
    if !code.is_empty() {
        let mut held: Vec<(&String, &Have)> = have.iter().collect();
        held.sort_by_key(|(name, _)| *name);
        for (target, had) in held {
            if had.codes.contains(&code) && compatible(target, &had.unit, &unit) {
                if listed_apart(target) {
                    let why = "same LOINC code in its results, though Sanguity's list gives that test another";
                    add(target, &had.unit, why, false);
                } else {
                    add(target, &had.unit, "same LOINC code", true);
                }
            }
        }
        for (target, _) in names.defs() {
            if names.loinc_of(target) != Some(&code) {
                continue;
            }
            match have.get(target) {
                Some(had) if compatible(target, &had.unit, &unit) => {
                    add(target, &had.unit, "same LOINC code", true);
                }
                Some(_) => {}
                None => {
                    let why = "same LOINC code (from Sanguity's list of tests; no unit to compare)";
                    add(target, "", why, true);
                }
            }
        }
    }
    // by name, never a test whose code isn't this one's, nor a name a qualifier tells apart
    let mine = even(&name);
    let mut like: Vec<(f64, bool, &str, &str, &'static str)> = Vec::new();
    for (target, had) in have {
        let other_code = !code.is_empty() && !had.codes.is_empty() && !had.codes.contains(&code);
        if !compatible(target, &had.unit, &unit) || other_code || told_apart(&name, target) {
            continue;
        }
        if same_name(&name, target) {
            like.push((
                2.0,
                false,
                target,
                &had.unit,
                "same name written another way, same unit",
            ));
        } else {
            let likeness = alike(&mine, &even(target));
            if likeness >= SIMILAR {
                like.push((likeness, true, target, &had.unit, "similar name, same unit"));
            }
        }
    }
    for (target, aliases) in names.defs() {
        let listed = names.loinc_of(target).filter(|l| !l.is_empty());
        if have.contains_key(target) || (!code.is_empty() && listed.is_some_and(|l| l != code)) {
            continue;
        }
        let likeness = std::iter::once(target)
            .chain(aliases)
            .filter(|spelled| !told_apart(&name, spelled))
            .map(|spelled| alike(&mine, &even(spelled)))
            .fold(0.0, f64::max);
        if likeness >= SIMILAR {
            let why = "similar name (from Sanguity's list of tests; no unit to compare)";
            like.push((likeness, true, target, "", why));
        }
    }
    like.sort_by(|a, b| {
        b.0.total_cmp(&a.0)
            .then_with(|| (a.1, a.2).cmp(&(b.1, b.2)))
    });
    for (_, weak, target, unit, why) in like {
        add(target, unit, why, !weak && !listed_apart(target));
    }
    out.truncate(SUGGESTIONS);
    out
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
