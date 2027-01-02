//! The charts suggested for new lab names

use std::cell::OnceCell;
use std::collections::{BTreeMap, BTreeSet, HashMap};
use std::fmt;

use indexmap::IndexMap;
use pycompat::json::{Int, Value, py_str};
use pycompat::text::{join_words, lower, strip};

use crate::calc::units::unit_rule;
use crate::error::LogicError;
use crate::keys::marks::lab_map;
use crate::keys::names::{name_norm, unit_for};
use crate::labs::map::{self, Have, Refiled, Saved, Suggester, UNIT_RULES};
use crate::labs::names::{LabNames, truthy};
use crate::snapshot::ctx::Ctx;
use crate::snapshot::records::Map;
use crate::snapshot::rows::{LabmapRow, Rows};

/// A target series name, in characters, at most
const NAME_MAX: usize = 120;
/// What looking for the suggestions of one upload may take, counted as [`Suggester::suggest`] counts it
const SUGGEST_WORK: usize = 500_000_000;

/// A choice sent for a series that its review didn't offer
#[derive(Clone, PartialEq, Eq)]
pub struct NotOffered {
    pub target: String,
    pub name: String,
}

impl NotOffered {
    pub fn said(&self) -> String {
        format!(
            "“{}” isn't a series this review offered for {}. Pick one from its list, or leave it empty to keep it a \
             series of its own.",
            self.target, self.name
        )
    }
}

/// The type's name only: it holds what a record says
impl fmt::Debug for NotOffered {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("NotOffered")
    }
}

/// A match to save as the profile's own
#[derive(Clone, PartialEq, Eq)]
pub struct Match {
    pub lookup: String,
    pub importer: String,
    /// The series as reported
    pub name: String,
    pub unit: String,
    pub loinc: String,
    /// None: a series of its own
    pub target: Option<String>,
    /// It takes the place of one remembered for the same lookup that is still to check; else one remembered wins
    pub replaces_unchecked: bool,
}

/// The type's name only: it holds what a record says
impl fmt::Debug for Match {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Match")
    }
}

/// A series' choices: its ref and the name to save it under, None for its own
pub type Picked = Vec<(String, Option<String>)>;

fn said(map: &Map, key: &str) -> String {
    match map.get(key) {
        Some(value) if truthy(value) => py_str(value),
        _ => String::new(),
    }
}

fn object(value: Option<&Value>) -> Option<&Map> {
    match value {
        Some(Value::Object(map)) => Some(map),
        _ => None,
    }
}

fn list(value: Option<&Value>) -> &[Value] {
    match value {
        Some(Value::Array(items)) => items,
        _ => &[],
    }
}

fn text(value: &str) -> Value {
    Value::Str(value.to_owned())
}

fn optional(value: Option<&str>) -> Value {
    value.map_or(Value::Null, text)
}

fn int(n: i64) -> Value {
    Value::Int(Int::Small(n))
}

fn made<const N: usize>(entries: [(&'static str, Value); N]) -> Value {
    Value::Object(entries.into_iter().collect())
}

/// An upload's lab series, by its place: `s:<place>` is its ref
fn series(data: &Value) -> &[Value] {
    object(Some(data)).map_or(&[], |data| list(data.get("labs")))
}

fn name_of(series: &Map) -> Option<&str> {
    match series.get("name") {
        Some(Value::Str(name)) if !strip(name).is_empty() => Some(name),
        _ => None,
    }
}

/// What a remembered choice is saved under: name, unit and code
fn ident(series: &Map) -> (String, String, String) {
    let (name, unit) = (said(series, "name"), said(series, "unit"));
    (name, unit, map::series_loinc(series))
}

fn known(series: &Map, names: &LabNames) -> bool {
    let name = lower(strip(&said(series, "name")));
    names.listed(&name).is_some_and(|canon| !canon.is_empty())
}

/// The profile's saved series and the names they are charted under, read and filed once, when a question first needs
/// them: one for the whole of an upload's review
#[derive(Default)]
pub struct Filing(OnceCell<(Vec<Saved>, Refiled)>);

impl Filing {
    pub(super) fn get(
        &self,
        rows: &Rows,
        ctx: &Ctx<'_>,
    ) -> Result<(&[Saved], &Refiled), LogicError> {
        let (saved, filed) = match self.0.get() {
            Some(made) => made,
            None => {
                let bodies = rows.bodies()?.series.clone();
                let mut left = 0;
                let saved = map::saved(rows, bodies, ctx.edition, &mut left);
                let filed = map::refiled(rows, &saved, &ctx.shelf.labs, ctx.pepper);
                self.0.get_or_init(|| (saved, filed))
            }
        };
        Ok((saved, filed))
    }

    /// The profile's lab series as charted
    fn have(&self, rows: &Rows, ctx: &Ctx<'_>) -> Result<IndexMap<String, Have>, LogicError> {
        let (saved, filed) = self.get(rows, ctx)?;
        Ok(map::profile_series(saved, filed, &ctx.shelf.labs))
    }
}

/// A unit's rule, a code or a lab, and the unit's form under that rule
type By<'a> = (&'static str, &'a str, String);

/// The profile's charts, each found by its code or its lab and the form of its unit, and of several the first by name
struct Charts<'a> {
    names: Vec<&'a str>,
    lower: HashMap<String, &'a str>,
    coded: HashMap<By<'a>, usize>,
    /// By the lab the list says the chart is
    canon: HashMap<By<'a>, usize>,
    /// Those of `canon` that hold no code
    uncoded: HashMap<By<'a>, usize>,
}

impl<'a> Charts<'a> {
    fn new(have: &'a IndexMap<String, Have>, names: &'a LabNames) -> Self {
        let lowered: HashMap<String, &str> = have.keys().map(|n| (lower(n), n.as_str())).collect();
        let mut by_name: Vec<(&str, &Have)> =
            have.iter().map(|(n, had)| (n.as_str(), had)).collect();
        by_name.sort_by_cached_key(|(n, _)| lower(n));
        let mut charts = Charts {
            names: by_name.iter().map(|(n, _)| *n).collect(),
            lower: lowered,
            coded: HashMap::new(),
            canon: HashMap::new(),
            uncoded: HashMap::new(),
        };
        for (at, (name, had)) in by_name.into_iter().enumerate() {
            let rule = unit_rule(name).unwrap_or_default();
            let form = unit_for(name, &had.unit);
            for code in &had.codes {
                let key = (rule, code.as_str(), form.clone());
                charts.coded.entry(key).or_insert(at);
            }
            if let Some(canon) = names.canonical(name, "") {
                if had.codes.is_empty() {
                    let key = (rule, canon, form.clone());
                    charts.uncoded.entry(key).or_insert(at);
                }
                charts.canon.entry((rule, canon, form)).or_insert(at);
            }
        }
        charts
    }

    /// The series an upload's goes to before the name its import gave it: none where the profile charts that name, else
    /// one it charts the same test under, in the same unit, by its code or as a name the list gives the test
    fn under(&self, series: &Map, names: &'a LabNames) -> Option<&'a str> {
        let (name, unit) = (said(series, "name"), said(series, "unit"));
        let name = strip(&name);
        if name.is_empty() || self.lower.contains_key(&lower(name)) {
            return None;
        }
        let code = map::own_code(series, names);
        let canon = names.canonical(name, &code);
        let mut first: Option<usize> = None;
        for rule in UNIT_RULES {
            let form = unit_for(rule, &unit);
            let coded = (!code.is_empty())
                .then(|| self.coded.get(&(rule, code.as_str(), form.clone())))
                .flatten();
            let listed = if code.is_empty() {
                &self.canon
            } else {
                &self.uncoded
            };
            let listed = canon.and_then(|canon| listed.get(&(rule, canon, form)));
            first = first
                .into_iter()
                .chain(coded.copied())
                .chain(listed.copied())
                .min();
        }
        self.names.get(first?).copied()
    }
}

/// The lab series that a review doesn't ask about and the profile charts under another name: a name the list knows, or
/// a visit's vital
fn kept_charted<'a>(
    charts: &Charts<'a>,
    data: &Value,
    names: &'a LabNames,
) -> IndexMap<String, &'a str> {
    let one = |(i, s): (usize, &Value)| {
        let s = object(Some(s))?;
        let vital = matches!(s.get("panel"), Some(Value::Str(p)) if p == "Vitals");
        if !(vital || known(s, names)) {
            return None;
        }
        // a chart with no name takes no series
        let under = charts.under(s, names).filter(|under| !under.is_empty())?;
        Some((format!("s:{i}"), under))
    };
    series(data).iter().enumerate().filter_map(one).collect()
}

/// A choice remembered for a series
struct Found {
    id: i64,
    target: Option<String>,
    /// To be looked at: never checked, and not one that would be made unasked
    check: bool,
}

/// What a series is known by to a remembered choice: its ref, then its name, unit and code
type Idents = Vec<(String, [String; 3])>;

/// Each of the data's series whose name `named` takes, by its ref, its name as `name` reads it
fn idents(data: &Value, named: impl Fn(&Map) -> bool, name: impl Fn(&Map) -> String) -> Idents {
    series(data)
        .iter()
        .enumerate()
        .filter_map(|(i, s)| {
            let s = object(Some(s)).filter(|s| named(s))?;
            let known = [name(s), said(s, "unit"), map::series_loinc(s)];
            Some((format!("s:{i}"), known))
        })
        .collect()
}

fn text_named(series: &Map) -> bool {
    matches!(series.get("name"), Some(Value::Str(_)))
}

/// The choices remembered for series, under the first of `importers` that has one: the profile's own, else one for
/// every profile
fn remembered(
    rows: &Rows,
    importers: &[&str],
    idents: &Idents,
    ctx: &Ctx<'_>,
) -> IndexMap<String, Found> {
    let mut by: HashMap<&str, &LabmapRow> = HashMap::new();
    for choice in &rows.labmaps {
        by.insert(&choice.lookup, choice);
    }
    let profile = rows.profiles.first().map(|p| p.id);
    let mut out = IndexMap::new();
    if by.is_empty() {
        return out;
    }
    for (reference, [name, unit, code]) in idents {
        let row = importers.iter().find_map(|importer| {
            let find = |pid: Option<i64>| {
                let lookup = lab_map(ctx.pepper, importer, name, unit, code, pid);
                by.get(lookup.as_str())
                    .filter(|m| m.profile_id.is_none() || m.profile_id == profile)
            };
            profile.and_then(|p| find(Some(p))).or_else(|| find(None))
        });
        let Some(m) = row else { continue };
        let target = m.target.as_deref().filter(|t| !t.is_empty());
        let check = m.checked.is_none() && !map::fits(name, code, target, unit, &ctx.shelf.labs);
        let found = Found {
            id: m.id,
            target: target.map(str::to_owned),
            check,
        };
        out.insert(reference.clone(), found);
    }
    out
}

/// The choices remembered for identities, `(ref, [name, unit, code])`, that are applied, none still to check: each
/// ref's row id and target, None for a series of its own
pub fn matched(
    rows: &Rows,
    importers: &[&str],
    of: &[(String, [String; 3])],
    ctx: &Ctx<'_>,
) -> Vec<(String, i64, Option<String>)> {
    remembered(rows, importers, &of.to_vec(), ctx)
        .into_iter()
        .filter(|(_, f)| !f.check)
        .map(|(reference, f)| (reference, f.id, f.target))
        .collect()
}

/// `{ref: row id}` for the data's series a choice is remembered for, by their names as reported, so the same before
/// and after it is applied
pub fn remembered_refs(rows: &Rows, importers: &[&str], data: &Value, ctx: &Ctx<'_>) -> Value {
    let known = idents(data, text_named, map::reported);
    let found = matched(rows, importers, &known, ctx);
    Value::Object(
        found
            .into_iter()
            .map(|(reference, id, _)| (reference, int(id)))
            .collect(),
    )
}

/// What is applied unasked to records outside a review: the remembered choices, and for a series with none the name
/// the profile charts it under
struct Unasked {
    known: Idents,
    picked: Vec<(String, Option<String>)>,
    ids: Vec<i64>,
}

fn unasked(
    rows: &Rows,
    filing: &Filing,
    importers: &[&str],
    data: &Value,
    ctx: &Ctx<'_>,
) -> Result<Unasked, LogicError> {
    let names = &ctx.shelf.labs;
    let known = idents(data, text_named, |s| said(s, "name"));
    let found = remembered(rows, importers, &known, ctx);
    let have = if series(data).is_empty() {
        IndexMap::new()
    } else {
        filing.have(rows, ctx)?
    };
    let charts = Charts::new(&have, names);
    let mut picked: Vec<(String, Option<String>)> = kept_charted(&charts, data, names)
        .into_iter()
        .filter(|(reference, _)| !found.contains_key(reference))
        .map(|(reference, target)| (reference, Some(target.to_owned())))
        .collect();
    let mut ids = Vec::new();
    for (reference, f) in found {
        if !f.check {
            ids.push(f.id);
            picked.push((reference, f.target));
        }
    }
    Ok(Unasked { known, picked, ids })
}

/// Records typed in as they are to be saved, `(name before, name after)` for each series renamed, and the ids of the
/// choices applied
pub type Applied = (Value, Vec<(String, String)>, Vec<i64>);

/// Records typed in with the profile's remembered choices applied, and each series it charts under another name put
/// in that one: the data, `(name before, name after)` for each renamed, and the ids of the choices applied
pub fn apply_remembered(
    rows: &Rows,
    filing: &Filing,
    importers: &[&str],
    data: &Value,
    ctx: &Ctx<'_>,
) -> Result<Applied, LogicError> {
    let Unasked { known, picked, ids } = unasked(rows, filing, importers, data, ctx)?;
    let before: HashMap<&str, &str> = known
        .iter()
        .map(|(reference, [name, ..])| (reference.as_str(), name.as_str()))
        .collect();
    let mut renamed: IndexMap<String, String> = IndexMap::new();
    for (reference, target) in &picked {
        if let (Some(name), Some(target)) = (before.get(reference.as_str()), target) {
            renamed.insert((*name).to_owned(), target.clone());
        }
    }
    Ok((apply(data, &picked), renamed.into_iter().collect(), ids))
}

/// The same for records typed in that are no lab's results, which no name given before applies to: the data and the
/// ids of the choices applied
pub fn keep_charted(
    rows: &Rows,
    filing: &Filing,
    importers: &[&str],
    data: &Value,
    ctx: &Ctx<'_>,
) -> Result<(Value, Vec<i64>), LogicError> {
    let Unasked { picked, ids, .. } = unasked(rows, filing, importers, data, ctx)?;
    Ok((apply(data, &picked), ids))
}

/// `{importer: [name]}`: the names the profile has a remembered choice for, its own and those for every profile, that
/// the list now gives another name or a code. An import reads them as reported, so the choice is still found.
pub fn as_reported(rows: &Rows, ctx: &Ctx<'_>) -> BTreeMap<String, Vec<String>> {
    let names = &ctx.shelf.labs;
    let profile = rows.profiles.first().map(|p| p.id);
    let mut out: BTreeMap<String, BTreeSet<String>> = BTreeMap::new();
    let mine = rows
        .labmaps
        .iter()
        .filter(|m| m.profile_id.is_none() || m.profile_id == profile);
    for m in mine {
        let Some(source) = object(Some(&m.source)) else {
            continue;
        };
        let name = said(source, "name");
        if strip(&name).is_empty() {
            continue;
        }
        let code = said(source, "loinc");
        let code = strip(&code);
        let canon = names.series(&name, code, &[], None);
        if !canon.is_empty()
            && (name_norm(&canon) != name_norm(&name)
                || names.loinc_of(&canon).unwrap_or(code) != code)
        {
            out.entry(m.importer.to_string()).or_default().insert(name);
        }
    }
    out.into_iter()
        .map(|(importer, names)| (importer, names.into_iter().collect()))
        .collect()
}

/// Every series a lab can be put in: the profile's, then the list's names it doesn't chart yet
fn targets(have: &IndexMap<String, Have>, names: &LabNames) -> Vec<Value> {
    let mut mine: Vec<(&String, &Have)> = have.iter().collect();
    mine.sort_by_cached_key(|(n, _)| lower(n));
    let mine = mine
        .into_iter()
        .map(|(n, had)| made([("name", text(n)), ("unit", text(&had.unit))]));
    let mut listed: Vec<&str> = names
        .defs()
        .iter()
        .map(|(name, _)| name.as_str())
        .filter(|name| !have.contains_key(*name))
        .collect();
    listed.sort_by_cached_key(|n| lower(n));
    let listed = listed
        .into_iter()
        .map(|n| made([("name", text(n)), ("unit", text(""))]));
    mine.chain(listed).collect()
}

/// What a review asks about an upload's lab series and what is settled already:
/// `{"listed", "auto", "ids", "targets"}`. `keep`: refs listed even where the name alone would not have them listed.
/// A listed series with `"unsearched": true` has no suggestions because none were looked for: the names listed before
/// it took all the looking there is for one upload.
pub fn plan(
    rows: &Rows,
    filing: &Filing,
    importer: &str,
    data: &Value,
    keep: &[&str],
    ctx: &Ctx<'_>,
) -> Result<Value, LogicError> {
    let names = &ctx.shelf.labs;
    let named = series(data)
        .iter()
        .any(|s| object(Some(s)).and_then(name_of).is_some());
    let have = if named {
        filing.have(rows, ctx)?
    } else {
        IndexMap::new()
    };
    let charts = Charts::new(&have, names);
    let sought = idents(data, |s| name_of(s).is_some(), |s| said(s, "name"));
    let found = remembered(rows, &[importer], &sought, ctx);
    // a visit's vital signs aren't lab names to match
    let candidate = |s: &Map| {
        name_of(s).is_some() && !matches!(s.get("panel"), Some(Value::Str(p)) if p == "Vitals")
    };
    let candidates: Vec<(usize, &Map)> = series(data)
        .iter()
        .enumerate()
        .filter_map(|(i, s)| Some((i, object(Some(s)).filter(|s| candidate(s))?)))
        .collect();
    let asked: BTreeMap<String, usize> = candidates
        .iter()
        .map(|(i, _)| (format!("s:{i}"), *i))
        .collect();
    let mut auto = Map::new();
    let mut ids = Map::new();
    // a vital's remembered choice is applied as remembered: it isn't asked about
    for (reference, f) in &found {
        if !asked.contains_key(reference) && !f.check {
            auto.insert(reference.clone(), optional(f.target.as_deref()));
            ids.insert(reference.clone(), int(f.id));
        }
    }
    let mut kept = kept_charted(&charts, data, names);
    kept.retain(|reference, _| !found.contains_key(reference));
    for (reference, target) in &kept {
        auto.insert(reference.clone(), text(target));
    }
    let keep: BTreeSet<&str> = keep.iter().copied().collect();
    let mut listed = Vec::new();
    let mut suggester = None;
    let mut left = SUGGEST_WORK;
    // what was found for each name, unit and code met: an upload may hold a series many times over
    let mut looked = HashMap::new();
    for (i, s) in candidates {
        let reference = format!("s:{i}");
        if kept.contains_key(&reference) {
            continue;
        }
        let name = said(s, "name");
        let before = found.get(&reference);
        let same = charts.lower.get(&lower(strip(&name))).copied();
        // a name the list knows is listed only once it has been matched
        if before.is_none()
            && (known(s, names) || (same.is_some() && !keep.contains(reference.as_str())))
        {
            continue;
        }
        let check = before.filter(|f| f.check);
        let before = before.filter(|f| !f.check);
        let known_by = (name.clone(), said(s, "unit"), map::own_code(s, names));
        let found = looked.entry(known_by).or_insert_with(|| {
            let suggester = suggester.get_or_insert_with(|| Suggester::new(&have, names));
            let found = suggester.suggest(s, &mut left);
            if found.is_none() {
                // past the limit: no later name is looked for either
                left = 0;
            }
            found
        });
        let found = found.clone();
        let unsearched = found.is_none();
        let suggestions = found.unwrap_or_default().into_iter().map(|x| {
            made([
                ("name", text(&x.name)),
                ("unit", text(&x.unit)),
                ("reason", text(x.reason)),
                ("sure", Value::Bool(x.sure)),
            ])
        });
        let length = |key| list(s.get(key)).len();
        let results = length("pts").saturating_add(length("txt"));
        let mut entry: Map = [
            ("ref", text(&reference)),
            ("name", text(&name)),
            ("unit", text(&said(s, "unit"))),
            ("loinc", text(&map::series_loinc(s))),
            ("n", int(i64::try_from(results).unwrap_or(i64::MAX))),
            ("suggestions", Value::Array(suggestions.collect())),
            ("before", Value::Null),
        ]
        .into_iter()
        .collect();
        if unsearched {
            entry.insert("unsearched", Value::Bool(true));
        }
        if before.is_none()
            && let Some(same) = same
        {
            entry.insert("same", text(same));
        }
        let target = |f: &Found| made([("target", optional(f.target.as_deref()))]);
        if let Some(f) = check {
            entry.insert("check", target(f));
        }
        if let Some(f) = before {
            entry.insert("before", target(f));
            auto.insert(reference.clone(), optional(f.target.as_deref()));
            ids.insert(reference.clone(), int(f.id));
        }
        listed.push(Value::Object(entry));
    }
    let targets = if listed.is_empty() {
        Vec::new()
    } else {
        targets(&have, names)
    };
    Ok(made([
        ("listed", Value::Array(listed)),
        ("auto", Value::Object(auto)),
        ("ids", Value::Object(ids)),
        ("targets", Value::Array(targets)),
    ]))
}

/// A name sent for a series, its spaces evened out and cut to length; none for a series of its own
fn clean_target(target: Option<&str>) -> Option<String> {
    let clean: String = join_words(target?).chars().take(NAME_MAX).collect();
    (!clean.is_empty()).then_some(clean)
}

/// The names a review offers: its targets and the list's own, each by itself and by its lower case
struct Offered<'a> {
    every: BTreeSet<&'a str>,
    lower: HashMap<String, &'a str>,
}

impl<'a> Offered<'a> {
    fn new(plan: &'a Value, names: &'a LabNames) -> Self {
        let targets = object(Some(plan)).map_or(&[][..], |p| list(p.get("targets")));
        let mut listed: Vec<&str> = names.defs().iter().map(|(name, _)| name.as_str()).collect();
        listed.sort_unstable();
        let all: Vec<&str> = targets
            .iter()
            .filter_map(|t| name_at(t, "name"))
            .chain(listed)
            .collect();
        let mut lowered = HashMap::new();
        for name in &all {
            lowered.entry(lower(name)).or_insert(*name);
        }
        Offered {
            every: all.into_iter().collect(),
            lower: lowered,
        }
    }

    /// Whether the review offered `target` for the entry, and the name in its own spelling. None, a series of its own,
    /// is always offered.
    fn chosen(&self, entry: &Value, target: Option<&str>) -> (bool, Option<String>) {
        let Some(target) = clean_target(target) else {
            return (true, None);
        };
        let Value::Object(entry) = entry else {
            return (false, Some(target));
        };
        // its own name, the match made before or to check, its suggestions, then every series: the first spelled alike
        let mut own: Vec<&str> = Vec::new();
        let first = |key| name_at(entry.get(key).unwrap_or(&Value::Null), "target");
        own.extend(entry.get("name").and_then(as_name));
        own.extend(first("before"));
        own.extend(first("check"));
        let suggestions = list(entry.get("suggestions")).iter();
        own.extend(suggestions.filter_map(|s| name_at(s, "name")));
        own.extend(entry.get("same").and_then(as_name));
        if own.contains(&target.as_str()) || self.every.contains(target.as_str()) {
            return (true, Some(target));
        }
        let wanted = lower(&target);
        let named = own
            .iter()
            .find(|n| lower(n) == wanted)
            .copied()
            .or_else(|| self.lower.get(&wanted).copied());
        (named.is_some(), named.map(str::to_owned))
    }
}

fn as_name(value: &Value) -> Option<&str> {
    match value {
        Value::Str(name) if !strip(name).is_empty() => Some(name),
        _ => None,
    }
}

fn name_at<'a>(value: &'a Value, key: &str) -> Option<&'a str> {
    object(Some(value))?.get(key).and_then(as_name)
}

/// A plan's listed series by their refs
fn listed(plan: &Value) -> IndexMap<&str, &Value> {
    let entries = object(Some(plan)).map_or(&[][..], |p| list(p.get("listed")));
    entries
        .iter()
        .filter_map(|e| match object(Some(e))?.get("ref") {
            Some(Value::Str(reference)) => Some((reference.as_str(), e)),
            _ => None,
        })
        .collect()
}

fn part<'a>(plan: &'a Value, key: &str) -> Option<&'a Map> {
    object(object(Some(plan))?.get(key))
}

fn name_or_none(value: &Value) -> Option<String> {
    match value {
        Value::Str(name) => Some(name.clone()),
        _ => None,
    }
}

/// The names to save an upload's series under: the remembered ones, overridden by what was sent for series the review
/// listed, each one it offered
pub fn choices(plan: &Value, sent: &[(String, Option<String>)], ctx: &Ctx<'_>) -> Picked {
    let mut out: IndexMap<String, Option<String>> = part(plan, "auto")
        .into_iter()
        .flat_map(Map::iter)
        .map(|(k, v)| (k.as_str().to_owned(), name_or_none(v)))
        .collect();
    let (entries, offered) = (listed(plan), Offered::new(plan, &ctx.shelf.labs));
    for (reference, target) in sent {
        if let Some(entry) = entries.get(reference.as_str()) {
            let (ok, named) = offered.chosen(entry, target.as_deref());
            if ok {
                out.insert(reference.clone(), named);
            }
        }
    }
    out.into_iter().collect()
}

/// The choices sent with a confirm, held to what the review offered
pub fn check_sent(
    plan: &Value,
    sent: &[(String, Option<String>)],
    ctx: &Ctx<'_>,
) -> Result<Picked, NotOffered> {
    let (entries, offered) = (listed(plan), Offered::new(plan, &ctx.shelf.labs));
    let mut out = Vec::with_capacity(sent.len());
    for (reference, target) in sent {
        let named = match entries.get(reference.as_str()) {
            Some(entry) => {
                let (ok, named) = offered.chosen(entry, target.as_deref());
                if !ok {
                    return Err(NotOffered {
                        target: clean_target(target.as_deref()).unwrap_or_default(),
                        name: object(Some(entry)).map_or_else(String::new, |e| said(e, "name")),
                    });
                }
                named
            }
            None => clean_target(target.as_deref()),
        };
        out.push((reference.clone(), named));
    }
    Ok(out)
}

/// An upload's data with its lab series renamed as picked; only a series' name changes, its reported one kept beside it
pub fn apply(data: &Value, picked: &[(String, Option<String>)]) -> Value {
    let picked: HashMap<&str, &str> = picked
        .iter()
        .filter_map(|(r, t)| Some((r.as_str(), t.as_deref().filter(|t| !t.is_empty())?)))
        .collect();
    let mut out = data.clone();
    if picked.is_empty() {
        return out;
    }
    let Value::Object(map) = &mut out else {
        return out;
    };
    // with something picked, data that holds no series is given an empty list of them
    if !map.get("labs").is_some_and(truthy) {
        map.insert("labs", Value::Array(Vec::new()));
    }
    if let Some(Value::Array(labs)) = map.get_mut("labs") {
        for (i, s) in labs.iter_mut().enumerate() {
            let Value::Object(s) = s else { continue };
            if let Some(&target) = picked.get(format!("s:{i}").as_str()) {
                rename(s, target);
            }
        }
    }
    out
}

/// Gives a series another name, the one it was reported under kept beside it
pub(super) fn rename(series: &mut Map, target: &str) {
    if matches!(series.get("name"), Some(Value::Str(n)) if n == target) {
        return;
    }
    let reported = series.get("reported").filter(|v| truthy(v));
    let reported = reported.or_else(|| series.get("name")).cloned();
    series.insert("name", text(target));
    series.insert("reported", reported.unwrap_or(Value::Null));
}

fn held_id(value: &Value) -> Option<i64> {
    match value {
        Value::Int(Int::Small(n)) => Some(*n),
        _ => None,
    }
}

/// A stored plan with its remembered choices held against what is remembered now: one is applied only while its row is
/// there, isn't to check, goes to the same series and is the profile's or every profile's
pub fn recheck(plan: &Value, rows: &Rows, ctx: &Ctx<'_>) -> Value {
    let mut out = plan.clone();
    let Some(ids) = part(plan, "ids").filter(|ids| !ids.is_empty()) else {
        return out;
    };
    let by: HashMap<i64, &LabmapRow> = rows.labmaps.iter().map(|m| (m.id, m)).collect();
    let profile = rows.profiles.first().map(|p| p.id);
    let auto = part(plan, "auto");
    let (mut gone, mut flagged) = (Vec::new(), Vec::new());
    for (reference, id) in ids.iter() {
        let reference = reference.as_str();
        let row = held_id(id).and_then(|id| by.get(&id));
        let applied = auto.and_then(|a| a.get(reference)).and_then(name_or_none);
        let row = row.filter(|m| {
            let target = m.target.as_deref().filter(|t| !t.is_empty());
            target == applied.as_deref() && (m.profile_id.is_none() || m.profile_id == profile)
        });
        let Some(m) = row else {
            gone.push(reference.to_owned());
            continue;
        };
        let source = object(Some(&m.source));
        let of = |key| source.map_or_else(String::new, |s| said(s, key));
        let target = m.target.as_deref().filter(|t| !t.is_empty());
        if m.checked.is_none()
            && !map::fits(
                &of("name"),
                &of("loinc"),
                target,
                &of("unit"),
                &ctx.shelf.labs,
            )
        {
            flagged.push(reference.to_owned());
        }
    }
    if gone.is_empty() && flagged.is_empty() {
        return out;
    }
    let dropped: BTreeSet<&str> = gone.iter().chain(&flagged).map(String::as_str).collect();
    let flagged: BTreeSet<&str> = flagged.iter().map(String::as_str).collect();
    let Value::Object(map) = &mut out else {
        return out;
    };
    for key in ["auto", "ids"] {
        if let Some(Value::Object(held)) = map.get_mut(key) {
            let kept = std::mem::take(held).into_iter();
            *held = kept
                .filter(|(k, _)| !dropped.contains(k.as_str()))
                .map(|(k, v)| (k.as_str().to_owned(), v))
                .collect();
        }
    }
    if let Some(Value::Array(entries)) = map.get_mut("listed") {
        for entry in entries {
            let Value::Object(entry) = entry else {
                continue;
            };
            let asked =
                matches!(entry.get("ref"), Some(Value::Str(r)) if flagged.contains(r.as_str()));
            let Some(before) = entry.get("before").filter(|b| truthy(b)).cloned() else {
                continue;
            };
            if asked {
                entry.insert("check", before);
                entry.insert("before", Value::Null);
            }
        }
    }
    out
}

/// The ids of the remembered choices an upload is saved with: those not changed for it
pub fn applied(plan: &Value, sent: &[(String, Option<String>)], ctx: &Ctx<'_>) -> Vec<i64> {
    let (Some(auto), Some(ids)) = (part(plan, "auto"), part(plan, "ids")) else {
        return Vec::new();
    };
    let last: HashMap<String, Option<String>> = choices(plan, sent, ctx).into_iter().collect();
    ids.iter()
        .filter(|(r, _)| {
            let held = auto.get(r.as_str()).map(name_or_none);
            held.is_some() && last.get(r.as_str()) == held.as_ref()
        })
        .filter_map(|(_, id)| held_id(id))
        .collect()
}

/// The series of the upload that a ref names
fn referred<'a>(data: &'a Value, reference: &str) -> Option<&'a Map> {
    let place = reference.strip_prefix("s:")?;
    if !place.bytes().all(|b| b.is_ascii_digit()) {
        return None;
    }
    object(series(data).get(place.parse::<usize>().ok()?))
}

fn matching(
    (series, importer): (&Map, &str),
    target: Option<String>,
    replaces_unchecked: bool,
    profile: i64,
    ctx: &Ctx<'_>,
) -> Match {
    let (name, unit, loinc) = ident(series);
    Match {
        lookup: lab_map(ctx.pepper, importer, &name, &unit, &loinc, Some(profile)),
        importer: importer.to_owned(),
        name,
        unit,
        loinc,
        target,
        replaces_unchecked,
    }
}

/// The matches to keep from the choices sent for series the review listed and nothing was remembered for
pub fn remember(
    plan: &Value,
    sent: &[(String, Option<String>)],
    data: &Value,
    importer: &str,
    profile: i64,
    ctx: &Ctx<'_>,
) -> Vec<Match> {
    let (mut entries, offered) = (listed(plan), Offered::new(plan, &ctx.shelf.labs));
    entries.retain(|_, e| {
        !object(Some(e))
            .and_then(|e| e.get("before"))
            .is_some_and(truthy)
    });
    let one = |(reference, target): &(String, Option<String>)| {
        let entry = entries.get(reference.as_str())?;
        let series = referred(data, reference)?;
        let (ok, named) = offered.chosen(entry, target.as_deref());
        let check = object(Some(entry))
            .and_then(|e| e.get("check"))
            .is_some_and(truthy);
        ok.then(|| matching((series, importer), named, check, profile, ctx))
    };
    sent.iter().filter_map(one).collect()
}

/// The matches the review's unit question made, to keep: each takes the place of one still to check
pub fn keep_review(
    picked: &[(String, Option<String>)],
    data: &Value,
    importer: &str,
    profile: i64,
    ctx: &Ctx<'_>,
) -> Vec<Match> {
    let one = |(reference, target): &(String, Option<String>)| {
        let series = referred(data, reference)?;
        let target = clean_target(target.as_deref());
        Some(matching((series, importer), target, true, profile, ctx))
    };
    picked.iter().filter_map(one).collect()
}
