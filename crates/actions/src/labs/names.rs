//! Two lab names matched, for this profile or for every profile (0.4.2's `labmap.py` and `routes_labmaps.py`).
//!
//! A match says which of the profile's tests a name as a lab reported it stands for, or that it is a test of its own
//! (no target). A profile's own is used before one for every profile, which only an admin changes. A change of the
//! profile's keeps the matches as they were before and after it, for its undo, and which series it files under another
//! test: the records are never written over

use std::collections::{HashMap, HashSet};
use std::fmt;

use pycompat::json::{self, Object, Options, Style, Value, py_str, truthy};
use pycompat::text::{first, join_words, strip};
use records::keys::marks::lab_map;
use records::keys::names::name_norm;
use records::labs::map::{self, Refiled, Saved};
use records::review::labs::Match;
use store::activity::Action;
use store::rows::ProfileId;
use store::rows::labs::{self, Hashed};
use store::rows::people::{Role, profiles};
use store::rows::records::{labmap_changes, labmaps};
use store::sealed::KeptSpaced;
use store::tx::{Read, Write};

use super::{Loaded, act, by, int, object, opened_text, part, stamp, text, who, within, wrong};
use crate::call::Call;
use crate::desk::{Desk, tell};
use crate::done::{ActionError, Done, Kind, Rev, Said};
use crate::ears::Heard;
use crate::gate::{self, Need};

/// The characters of a target's name, at most
const NAME_MAX: usize = 120;
/// A change that filed nothing anew is kept this long for its undo, in seconds
const KEEP_FOR: i64 = 7 * 86_400;
/// Counts every change of the matches, so that a review that waits is planned again
const REV: &str = "labmaps_rev";

/// Who is said to have made a match where no account did
const REMOVED: &str = "removed account";

const GONE: &str = "No such lab name match: it was removed meanwhile.";
const NONE: &str = "No such lab name match.";
const UNDONE: &str = "Nothing to undo: it was undone already.";
const CHANGED: &str = "Not undone: this match was changed since. Look at it again.";

/// Every name charted under one of the profile's tests, matched to another
#[derive(Clone, Copy)]
pub struct New<'a> {
    /// The test as the profile charts it
    pub name: &'a str,
    /// One of its tests; None: kept as a test of its own
    pub target: Option<&'a str>,
    /// Its saved results are filed anew too
    pub refile: bool,
}

/// The type's name only: it holds lab names
impl fmt::Debug for New<'_> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("New")
    }
}

/// What a match is changed to
#[derive(Clone, Copy)]
pub struct Change<'a> {
    pub target: Option<&'a str>,
    pub refile: bool,
    /// Kept as it is: only where `target` is still the match's
    pub keep: bool,
}

/// The type's name only: it holds a lab name
impl fmt::Debug for Change<'_> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Change")
    }
}

/// What a change did
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Matched {
    /// The change, for its undo
    pub change: i64,
    /// The matches it made or changed
    pub matches: Vec<i64>,
    /// The saved series filed anew, and their results
    pub series: usize,
    pub results: i64,
}

/// A match for every profile as an admin's change left it
pub struct Every {
    /// As 0.4.2's page has it, without its importer's label
    pub shown: Object,
    /// The change, for its undo, where it was made from a profile's page
    pub change: Option<i64>,
}

/// What a match is for: the importer, and the name, unit and code it reported
type Ident = [String; 4];

// ---------------------------------------------------------------- what a row holds

/// A match's row with its two sealed columns opened
struct Held {
    row: labmaps::Row,
    source: Value,
    target: Option<String>,
}

impl Held {
    fn of(r: &Read<'_>, row: labmaps::Row) -> Result<Held, ActionError> {
        let Ok(KeptSpaced(source)) = r.open(&row.source) else {
            return Err(ActionError::Unreadable);
        };
        let target = row.target.as_ref().map(|target| opened_text(r, target));
        Ok(Held {
            target: target.transpose()?,
            source,
            row,
        })
    }

    fn get(r: &Read<'_>, owner: Option<ProfileId>, id: i64) -> Result<Option<Held>, ActionError> {
        let row = labmaps::get(r, owner, id)?;
        row.map(|row| Held::of(r, row)).transpose()
    }

    /// The one of that hash
    fn find(
        r: &Read<'_>,
        owner: Option<ProfileId>,
        lookup: &str,
    ) -> Result<Option<Held>, ActionError> {
        match labs::find(r, Hashed::Labmaps, owner, lookup)? {
            Some(id) => Held::get(r, owner, id),
            None => Ok(None),
        }
    }

    /// `str(source.get(key) or "")`
    fn said(&self, key: &str) -> String {
        let found = object(&self.source).and_then(|source| source.get(key));
        found
            .filter(|value| truthy(value))
            .map(py_str)
            .unwrap_or_default()
    }

    /// Where it goes, in words
    fn goes(&self) -> String {
        match self.target.as_deref().filter(|target| !target.is_empty()) {
            Some(target) => format!("it now goes to “{target}”"),
            None => "it's now kept as a series of its own".to_owned(),
        }
    }

    /// As a change keeps it: every column, in the table's order, the sealed ones as their text
    fn snapshot(&self, used: bool) -> Object {
        let row = &self.row;
        let number = |n: Option<i64>| n.map_or(Value::Null, int);
        let source = json::write(&self.source, SPACED);
        let mut out = Object::new();
        out.insert("id", int(row.id));
        out.insert("lookup", text(&row.lookup));
        out.insert("importer", text(&row.importer));
        out.insert("source", Value::Str(source));
        out.insert("target", self.target.as_deref().map_or(Value::Null, text));
        out.insert("created_by", number(row.created_by));
        out.insert("created_name", text(&row.created_name));
        out.insert("created", int(row.created));
        out.insert("changed_by", number(row.changed_by));
        out.insert(
            "changed_name",
            row.changed_name.as_deref().map_or(Value::Null, text),
        );
        out.insert("changed", number(row.changed));
        out.insert("import_id", number(row.import_id));
        // marked used by an import since: that refuses no undo
        if used {
            out.insert("used", number(row.used));
        }
        out.insert("checked", number(row.checked));
        out.insert("profile_id", number(row.profile_id));
        out
    }

    /// As an admin's page has it
    fn shown(&self, d: &Desk, c: &Call<'_>) -> Object {
        let row = &self.row;
        let names = &d.ctx(c).shelf.labs;
        let (name, unit, loinc) = (self.said("name"), self.said("unit"), self.said("loinc"));
        let target = self.target.as_deref();
        let check = row.checked.is_none() && !map::fits(&name, &loinc, target, &unit, names);
        let number = |n: Option<i64>| n.map_or(Value::Null, int);
        let mut out = Object::new();
        out.insert("id", int(row.id));
        out.insert("importer", text(&row.importer));
        out.insert("name", self.name());
        out.insert("unit", Value::Str(unit));
        out.insert("loinc", Value::Str(loinc));
        out.insert("target", target.map_or(Value::Null, text));
        out.insert("check", Value::Bool(check));
        out.insert("one_profile", Value::Bool(row.profile_id.is_some()));
        out.insert("created", int(row.created));
        out.insert("created_by", text(&row.created_name));
        out.insert("changed", number(row.changed));
        out.insert(
            "changed_by",
            row.changed_name.as_deref().map_or(Value::Null, text),
        );
        out
    }

    /// The name as it is held
    fn name(&self) -> Value {
        let source = object(&self.source);
        let name = source.and_then(|source| source.get("name"));
        name.cloned().unwrap_or(Value::Null)
    }
}

const SPACED: Style = Style {
    ascii: false,
    sort_keys: false,
    compact: false,
};

fn source_of([_, name, unit, loinc]: &Ident) -> KeptSpaced {
    let source = [
        ("name", text(name)),
        ("unit", text(unit)),
        ("loinc", text(loinc)),
    ];
    KeptSpaced(Value::Object(source.into_iter().collect()))
}

fn hash(d: &Desk, c: &Call<'_>, p: Option<ProfileId>, ident: [&str; 4]) -> String {
    let [importer, name, unit, loinc] = ident;
    lab_map(d.ctx(c).pepper, importer, name, unit, loinc, p.map(|p| p.0))
}

/// A target's name with its spaces evened out, cut to what one holds; None for none
fn clean(target: Option<&str>) -> Option<String> {
    let target = join_words(target?);
    let target = first(&target, NAME_MAX);
    (!target.is_empty()).then(|| target.to_owned())
}

/// A review that waits is planned again
fn counted(w: &Write<'_>) -> Result<(), ActionError> {
    let held = w.meta(REV)?;
    // as SQLite casts a text to a number: by its first digits
    let now = held.map_or(0, |held| {
        let digits = strip(&held).split(|c: char| !c.is_ascii_digit()).next();
        digits.and_then(|n| n.parse::<i64>().ok()).unwrap_or(0) // weakened: a count that is none starts again
    });
    Ok(w.meta_set(REV, Some(&now.saturating_add(1).to_string()))?)
}

// ---------------------------------------------------------------- the profile's series

/// The profile's saved series and the names they are charted under
pub(super) struct Filed {
    saved: Vec<Saved>,
    refiled: Refiled,
}

const TABLES: [&str; 4] = ["imports", "series", "labmaps", "labmap_changes"];

/// The matches used for the profile whose target is there and can't be read
fn unread_targets(r: &Read<'_>, p: ProfileId) -> Result<HashSet<i64>, ActionError> {
    let mut out = HashSet::new();
    for owner in [Some(p), None] {
        for row in labmaps::of_profile(r, owner)? {
            let row = row?;
            if let Some(target) = &row.target
                && r.open(target).is_err()
            {
                out.insert(row.id);
            }
        }
    }
    Ok(out)
}

impl Filed {
    /// A series, or a change that filed one anew, that can't be read is no answer: a change would be made over it. A
    /// match whose target can't be read stands in the way only of what asks how the series it is for is charted
    fn read(d: &Desk, w: &Write<'_>, c: &Call<'_>, p: ProfileId) -> Result<Filed, ActionError> {
        let mut rows = d.rows_of(w, p, &TABLES)?;
        let bodies = rows.take_bodies()?.series;
        let unread = rows
            .labmap_changes
            .iter()
            .any(|change| change.series > 0 && object(&change.value).is_none())
            || bodies.iter().any(|series| series.body == Value::Null);
        if unread {
            return Err(ActionError::Unreadable);
        }
        let ctx = d.ctx(c);
        let mut saved = map::saved(&rows, bodies, ctx.edition, &mut 0);
        saved.retain(|series| series.imported);
        let targets = match rows.unread.of("labmaps", "target") {
            0 => HashSet::new(),
            _ => unread_targets(w, p)?,
        };
        let refiled = map::refiled_but(&rows, &saved, &ctx.shelf.labs, ctx.pepper, &targets);
        Ok(Filed { saved, refiled })
    }

    /// How the series are charted, where every match that says so can be read
    fn told(&self) -> Result<&Refiled, ActionError> {
        match self.refiled.untold {
            true => Err(ActionError::Unreadable),
            false => Ok(&self.refiled),
        }
    }

    /// Whether the profile has the test, as charted
    fn has(&self, d: &Desk, c: &Call<'_>, test: &str) -> Result<bool, ActionError> {
        let tests = map::profile_series(&self.saved, self.told()?, &d.ctx(c).shelf.labs);
        Ok(tests.contains_key(test))
    }

    /// What the series charted under `test` were reported as
    fn idents(&self, test: &str) -> Result<Vec<Ident>, ActionError> {
        let (test, refiled) = (join_words(test), self.told()?);
        let charted = |series: &&Saved| {
            let name = refiled.shown(series.id);
            join_words(name.unwrap_or_else(|| name_of(series))) == test
        };
        Ok(self.saved.iter().filter(charted).map(reported).collect())
    }
}

fn name_of(series: &Saved) -> &str {
    match series.body.get("name") {
        Some(Value::Str(name)) => name,
        _ => "",
    }
}

fn unit_of(series: &Saved) -> String {
    let unit = series.body.get("unit").filter(|unit| truthy(unit));
    unit.map(py_str).unwrap_or_default()
}

fn reported(series: &Saved) -> Ident {
    [
        series.format.as_deref().unwrap_or_default().to_owned(),
        map::reported(&series.body),
        unit_of(series),
        map::series_loinc(&series.body),
    ]
}

/// How many results of a series are in words
fn words(series: &Saved) -> i64 {
    match series.body.get("txt") {
        Some(Value::Array(words)) => i64::try_from(words.len()).unwrap_or(i64::MAX),
        _ => 0,
    }
}

/// What the profile's series charted under one of its tests were reported as, and the series they were found among
pub(super) fn charted_as(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    test: &str,
) -> Result<(Vec<Ident>, Filed), ActionError> {
    let filed = Filed::read(d, w, c, p)?;
    Ok((filed.idents(test)?, filed))
}

// ---------------------------------------------------------------- a change

/// A match as it was before a change, and as it is to be
struct Probe {
    lookup: String,
    name: String,
    to: Option<String>,
    /// Its import and the hash of its target's name, for a series saved before the name as reported was kept beside
    /// the one a match gave it
    legacy: Option<(i64, String)>,
}

/// The series each probe is for, with the name each is to be charted under, in the probes' order
fn covered(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    probes: &[Probe],
    filed: &Filed,
) -> Vec<(i64, String)> {
    let by: HashMap<&str, usize> = probes
        .iter()
        .enumerate()
        .map(|(at, probe)| (probe.lookup.as_str(), at))
        .collect();
    let legacy: HashMap<(i64, &str), usize> = probes
        .iter()
        .enumerate()
        .filter_map(|(at, probe)| {
            let (import, hash) = probe.legacy.as_ref()?;
            Some(((*import, hash.as_str()), at))
        })
        .collect();
    let mut out: Vec<(usize, i64, String)> = Vec::new();
    for series in &filed.saved {
        let ident = reported(series);
        let lookup = hash(d, c, Some(p), ident.each_ref().map(String::as_str));
        let mut at = by.get(lookup.as_str()).copied();
        if at.is_none() && !legacy.is_empty() && !series.body.contains_key("reported") {
            let [importer, _, unit, loinc] = &ident;
            let lookup = hash(d, c, Some(p), [importer, name_of(series), unit, loinc]);
            at = legacy.get(&(series.import, lookup.as_str())).copied();
        }
        let Some((at, probe)) = at.and_then(|at| Some((at, probes.get(at)?))) else {
            continue;
        };
        let [_, name, ..] = ident;
        let own = || match name_norm(&name) == name_norm(&probe.name) {
            true => name.clone(),
            false => probe.name.clone(),
        };
        out.push((at, series.id, probe.to.clone().unwrap_or_else(own)));
    }
    out.sort_by_key(|(at, id, _)| (*at, *id));
    out.into_iter().map(|(_, id, to)| (id, to)).collect()
}

/// How a match is made or changed
pub(super) struct How {
    pub(super) refile: bool,
    /// Kept as it is, whatever it goes to
    pub(super) kept: bool,
    /// The profile's series, where they are read already
    pub(super) filed: Option<Filed>,
}

/// The one way a profile's own match is made or changed outside a review: each ident matched to `target`, one of the
/// profile's tests, or kept as a test of its own, and checked
pub(super) fn set(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    idents: &[Ident],
    target: Option<&str>,
    how: How,
) -> Result<Matched, ActionError> {
    let target = clean(target);
    let asked = target.as_deref().filter(|_| !how.kept);
    let filed = match how.filed {
        None if asked.is_some() || how.refile => Some(Filed::read(d, w, c, p)?),
        filed => filed,
    };
    if let (Some(target), Some(filed)) = (asked, &filed)
        && !filed.has(d, c, target)?
    {
        return Err(wrong(format!(
            "“{target}” isn't one of this profile's tests. Pick one from the list."
        )));
    }
    let now = c.seconds();
    let (user, name_of_user) = who(c);
    let name_of_user = name_of_user.unwrap_or(REMOVED);
    let mut matches = Vec::new();
    let mut before = Vec::new();
    let mut probes: Vec<Probe> = Vec::new();
    let mut seen = HashSet::new();
    for ident in idents {
        let [importer, name, unit, loinc] = ident;
        let lookup = hash(d, c, Some(p), [importer, name, unit, loinc]);
        if !seen.insert(lookup.clone()) {
            continue;
        }
        let to = target.clone().filter(|target| *target != join_words(name));
        let held = Held::find(w, Some(p), &lookup)?;
        let legacy = held.as_ref().and_then(|held| {
            let target = held.target.as_deref().filter(|target| !target.is_empty())?;
            let ident = [importer, target, &held.said("unit"), &held.said("loinc")];
            Some((held.row.import_id?, hash(d, c, Some(p), ident)))
        });
        match held {
            Some(held) => {
                before.push(Value::Object(held.snapshot(true)));
                let changes = [
                    labmaps::Change::Target(to.as_ref()),
                    labmaps::Change::ChangedBy(user),
                    labmaps::Change::ChangedName(Some(name_of_user)),
                    labmaps::Change::Changed(Some(now)),
                    labmaps::Change::Checked(Some(now)),
                ];
                labmaps::update(w, Some(p), held.row.id, &changes)?;
                matches.push(held.row.id);
            }
            None => {
                before.push(alone(&lookup, false));
                let new = labmaps::New {
                    id: None,
                    lookup: &lookup,
                    importer,
                    source: &source_of(ident),
                    target: to.as_ref(),
                    created_by: user,
                    created_name: name_of_user,
                    created: now,
                    changed_by: None,
                    changed_name: None,
                    changed: None,
                    import_id: None,
                    used: None,
                    checked: Some(now),
                };
                matches.push(labmaps::insert(w, Some(p), &new)?);
            }
        }
        probes.push(Probe {
            lookup,
            name: name.clone(),
            to,
            legacy,
        });
    }
    let moved = match &filed {
        Some(filed) if how.refile => covered(d, c, p, &probes, filed),
        _ => Vec::new(),
    };
    let mut results = 0_i64;
    if let Some(filed) = &filed
        && !moved.is_empty()
    {
        let by: HashMap<i64, &Saved> = filed.saved.iter().map(|s| (s.id, s)).collect();
        for (id, _) in &moved {
            let named = by.get(id).map_or(0, |series| words(series));
            let found = labs::results_of(w, p, *id)?;
            results = results.saturating_add(found).saturating_add(named);
        }
    }
    Ok(Matched {
        change: record(w, (now, user), p, before, &moved)?,
        matches,
        series: moved.len(),
        results,
    })
}

/// A hash with no match, before a change or after it
fn alone(lookup: &str, gone: bool) -> Value {
    let mut out = Object::new();
    out.insert("lookup", text(lookup));
    if gone {
        out.insert("gone", Value::Bool(true));
    }
    Value::Object(out)
}

fn said<'a>(of: &'a Value, key: &str) -> Option<&'a str> {
    match object(of)?.get(key) {
        Some(Value::Str(said)) => Some(said),
        _ => None,
    }
}

/// Each match of `before` as it is now
fn after(
    r: &Read<'_>,
    owner: Option<ProfileId>,
    before: &[Value],
) -> Result<Vec<Value>, ActionError> {
    let one = |was: &Value| {
        let lookup = said(was, "lookup").unwrap_or_default();
        let held = Held::find(r, owner, lookup)?;
        Ok(held.map_or_else(
            || alone(lookup, true),
            |held| Value::Object(held.snapshot(false)),
        ))
    };
    before.iter().map(one).collect()
}

/// Writes a change down for its undo, and forgets the old ones that filed nothing anew
fn keep(
    w: &Write<'_>,
    (now, user): (i64, Option<i64>),
    p: ProfileId,
    value: Object,
    series: usize,
) -> Result<i64, ActionError> {
    let new = labmap_changes::New {
        id: None,
        series: i64::try_from(series).unwrap_or(i64::MAX),
        value: &KeptSpaced(Value::Object(value)),
        created_by: user,
        at: now,
    };
    let change = labmap_changes::insert(w, p, &new)?;
    labs::forget_changes_before(w, p, now - KEEP_FOR)?;
    Ok(change)
}

/// A change of the profile's own matches, made then and by that account; `moved` the series it files anew
fn record(
    w: &Write<'_>,
    made: (i64, Option<i64>),
    p: ProfileId,
    before: Vec<Value>,
    moved: &[(i64, String)],
) -> Result<i64, ActionError> {
    let series = moved.iter().map(|(id, to)| (id.to_string(), text(to)));
    let after = after(w, Some(p), &before)?;
    let value = [
        ("series", Value::Object(series.collect())),
        ("before", Value::Array(before)),
        ("after", Value::Array(after)),
    ];
    let change = keep(w, made, p, value.into_iter().collect(), moved.len())?;
    settled(w, p)?;
    Ok(change)
}

/// The records as charted changed
fn settled(w: &Write<'_>, p: ProfileId) -> Result<(), ActionError> {
    counted(w)?;
    w.bump(p)?;
    Ok(())
}

/// A change's line says how many matches and results, never their names
fn log(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    change: &'static str,
    done: Option<&Matched>,
) -> Result<(), ActionError> {
    let matches = done.map_or(1, |done| done.matches.len().max(1));
    let mut detail = Object::new();
    detail.insert("change", text(change));
    detail.insert("matches", int(i64::try_from(matches).unwrap_or(i64::MAX)));
    if let Some(done) = done.filter(|done| done.results != 0) {
        detail.insert("moved", int(done.results));
    }
    gate::log(d, w, c, Some(p), Action::Labmap, &Value::Object(detail))
}

/// Every name, unit and source charted under one of the profile's tests, matched to another or kept as its own
pub fn add(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    new: &New<'_>,
) -> Result<Done<Matched>, ActionError> {
    act(d, c, p, |w| {
        let (idents, filed) = charted_as(d, w, c, p, new.name)?;
        if idents.is_empty() {
            let name = join_words(new.name);
            let words = format!("This profile has no test “{name}” now. Look at the list again.");
            return Err(Said::new(Kind::Gone, words).into());
        }
        let how = How {
            refile: new.refile,
            kept: false,
            filed: Some(filed),
        };
        let done = set(d, w, c, p, &idents, new.target, how)?;
        let given = new.target.is_some_and(|target| !target.is_empty());
        log(d, w, c, p, if given { "add" } else { "keep" }, Some(&done))?;
        Ok(done)
    })
}

/// Refuses to keep a match that goes elsewhere by now
fn still(held: &Held, target: Option<&str>) -> Result<(), ActionError> {
    if clean(target) == held.target {
        return Ok(());
    }
    let words = format!(
        "Not kept: this match was changed meanwhile; {}. Look at it again.",
        held.goes()
    );
    Err(Said::new(Kind::Conflict, words).into())
}

/// One of the profile's own matches goes to another of its tests, is kept as a test of its own, or is kept as it is
pub fn change(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    id: i64,
    to: &Change<'_>,
) -> Result<Done<Matched>, ActionError> {
    act(d, c, p, |w| {
        let held = Held::get(w, Some(p), id)?.ok_or_else(|| Said::new(Kind::Gone, GONE))?;
        if to.keep {
            still(&held, to.target)?;
        }
        let ident = [
            held.row.importer.clone(),
            held.said("name"),
            held.said("unit"),
            held.said("loinc"),
        ];
        let target = match to.keep {
            true => held.target.as_deref(),
            false => to.target,
        };
        let how = How {
            refile: to.refile && !to.keep,
            kept: to.keep,
            filed: None,
        };
        let done = set(d, w, c, p, &[ident], target, how)?;
        let said = if to.keep { "check" } else { "change" };
        log(d, w, c, p, said, Some(&done))?;
        Ok(done)
    })
}

/// Forgets one of the profile's own matches: the next import of that name asks again, and the results stay where they
/// are charted. Gives the change, for its undo
pub fn remove(d: &Desk, c: &Call<'_>, p: ProfileId, id: i64) -> Result<Done<i64>, ActionError> {
    act(d, c, p, |w| {
        let held = Held::get(w, Some(p), id)?.ok_or_else(|| Said::new(Kind::Gone, GONE))?;
        labmaps::delete(w, Some(p), id)?;
        let before = vec![Value::Object(held.snapshot(true))];
        let change = record(w, (c.seconds(), who(c).0), p, before, &[])?;
        log(d, w, c, p, "remove", None)?;
        Ok(change)
    })
}

// ---------------------------------------------------------------- undo

fn list<'a>(of: &'a Object, key: &str) -> Result<&'a [Value], ActionError> {
    match of.get(key) {
        Some(Value::Array(items)) => Ok(items),
        _ => Err(ActionError::Unreadable),
    }
}

/// A match put back as a change kept it
fn put_back(w: &Write<'_>, owner: Option<ProfileId>, was: &Object) -> Result<(), ActionError> {
    let number = |key: &str| match was.get(key) {
        Some(Value::Int(json::Int::Small(n))) => Ok(Some(*n)),
        None | Some(Value::Null) => Ok(None),
        Some(_) => Err(ActionError::Unreadable),
    };
    let words = |key: &str| match was.get(key) {
        Some(Value::Str(words)) => Ok(Some(words)),
        None | Some(Value::Null) => Ok(None),
        Some(_) => Err(ActionError::Unreadable),
    };
    let needed = || ActionError::Unreadable;
    let options = Options {
        max_depth: 512,
        keep_decimals: false,
    };
    let source = words("source")?.ok_or_else(needed)?;
    let source = json::read(source, &options).map_err(|_| ActionError::Unreadable)?;
    // its number may have been given again, and its import undone since
    let mut id = number("id")?;
    if let Some(taken) = id
        && labs::labmap_is_there(w, taken)?
    {
        id = None;
    }
    let mut import_id = number("import_id")?;
    if let Some(import) = import_id
        && !labs::import_is_there(w, import)?
    {
        import_id = None;
    }
    let new = labmaps::New {
        id,
        lookup: words("lookup")?.ok_or_else(needed)?,
        importer: words("importer")?.ok_or_else(needed)?,
        source: &KeptSpaced(source.value),
        target: words("target")?,
        created_by: number("created_by")?,
        created_name: words("created_name")?.ok_or_else(needed)?,
        created: number("created")?.ok_or_else(needed)?,
        changed_by: number("changed_by")?,
        changed_name: words("changed_name")?.map(String::as_str),
        changed: number("changed")?,
        import_id,
        used: number("used")?,
        checked: number("checked")?,
    };
    labmaps::insert(w, owner, &new)?;
    Ok(())
}

/// Undoes the profile's change, one of its own matches or, `every`, one an admin made from its page to a match for every
/// profile: neither undo takes the other's. Gives the matches as they were before it
fn undo_in(
    w: &Write<'_>,
    p: ProfileId,
    change: i64,
    every: bool,
) -> Result<Vec<Value>, ActionError> {
    let nothing = || ActionError::from(Said::new(Kind::Gone, UNDONE));
    let row = labmap_changes::get(w, p, change)?.ok_or_else(nothing)?;
    let Ok(KeptSpaced(Value::Object(value))) = w.open(&row.value) else {
        return Err(ActionError::Unreadable);
    };
    if value.get("every").is_some_and(truthy) != every {
        return Err(nothing());
    }
    let owner = (!every).then_some(p);
    for was in list(&value, "after")? {
        let lookup = said(was, "lookup").ok_or(ActionError::Unreadable)?;
        let now = Held::find(w, owner, lookup)?.map(|now| Value::Object(now.snapshot(false)));
        let gone = object(was).and_then(|was| was.get("gone"));
        let same = match now {
            None => gone.is_some_and(truthy),
            Some(now) => now == *was,
        };
        if !same {
            return Err(Said::new(Kind::Conflict, CHANGED).into());
        }
    }
    let before = list(&value, "before")?;
    for was in before {
        let lookup = said(was, "lookup").ok_or(ActionError::Unreadable)?;
        if let Some(id) = labs::find(w, Hashed::Labmaps, owner, lookup)? {
            labmaps::delete(w, owner, id)?;
        }
        if let Some(was) = object(was).filter(|was| was.contains_key("id")) {
            put_back(w, owner, was)?;
        }
    }
    labmap_changes::delete(w, p, change)?;
    settled(w, p)?;
    Ok(before.to_vec())
}

/// Undoes a change of the profile's own matches: they are as they were before it, and the series charted where they were
pub fn undo(d: &Desk, c: &Call<'_>, p: ProfileId, change: i64) -> Result<Done<()>, ActionError> {
    act(d, c, p, |w| {
        undo_in(w, p, change, false)?;
        log(d, w, c, p, "undo", None)
    })
}

// ---------------------------------------------------------------- for every profile

/// One act of an admin's on a match for every profile, made from `from`'s page where one is given: a profile the admin
/// sees. What is kept of every profile's records goes with it
fn act_every<T>(
    d: &Desk,
    c: &Call<'_>,
    from: Option<ProfileId>,
    f: impl FnOnce(&Write<'_>) -> Result<T, ActionError>,
) -> Result<Done<T>, ActionError> {
    let may = |r: &Read<'_>| {
        gate::allowed(d, c, r, Need::Admin)?;
        match from {
            Some(p) => gate::allowed(d, c, r, Need::Role(p, Role::Viewer)),
            None => Ok(()),
        }
    };
    d.store().read(may)?;
    let done = gate::act(d, c, Need::Admin, |w| {
        may(w)?;
        f(w)
    })?;
    if done.changed {
        d.forget_all();
    }
    Ok(done)
}

/// Keeps an admin's change with those of the profile it was made from
fn record_every(
    w: &Write<'_>,
    c: &Call<'_>,
    from: Option<ProfileId>,
    before: &Held,
) -> Result<Option<i64>, ActionError> {
    let Some(p) = from else { return Ok(None) };
    let before = vec![Value::Object(before.snapshot(false))];
    let after = after(w, None, &before)?;
    let value = [
        ("series", Value::Object(Object::new())),
        ("before", Value::Array(before)),
        ("after", Value::Array(after)),
        ("every", Value::Bool(true)),
    ];
    let made = (c.seconds(), who(c).0);
    keep(w, made, p, value.into_iter().collect(), 0).map(Some)
}

fn line(held: &Held, more: [(&'static str, Option<&str>); 2]) -> Object {
    let mut detail = Object::new();
    detail.insert("name", held.name());
    detail.insert("importer", text(&held.row.importer));
    for (key, target) in more {
        if !key.is_empty() {
            detail.insert(key, target.map_or(Value::Null, text));
        }
    }
    detail
}

/// A match for every profile goes to another test, is kept as a test of its own, or is kept as it is. It applies to
/// later imports
pub fn change_every(
    d: &Desk,
    c: &Call<'_>,
    from: Option<ProfileId>,
    id: i64,
    target: Option<&str>,
    kept: bool,
) -> Result<Done<Every>, ActionError> {
    act_every(d, c, from, |w| {
        let held = Held::get(w, None, id)?.ok_or_else(|| Said::new(Kind::Gone, NONE))?;
        if kept {
            still(&held, target)?;
        }
        let (now, to) = (c.seconds(), clean(target));
        let (user, name) = who(c);
        let changes = [
            labmaps::Change::Target(to.as_ref()),
            labmaps::Change::ChangedBy(user),
            labmaps::Change::ChangedName(Some(name.unwrap_or(REMOVED))),
            labmaps::Change::Changed(Some(now)),
            labmaps::Change::Checked(Some(now)),
        ];
        labmaps::update(w, None, id, &changes)?;
        counted(w)?;
        let after = Held::get(w, None, id)?.ok_or(ActionError::Unreadable)?;
        let went = [
            ("from", held.target.as_deref()),
            ("to", after.target.as_deref()),
        ];
        let mut detail = line(&held, went);
        if kept {
            detail.insert("kept", Value::Bool(true));
        }
        let detail = Value::Object(detail);
        gate::log(d, w, c, None, Action::LabmapChange, &detail)?;
        Ok(Every {
            shown: after.shown(d, c),
            change: record_every(w, c, from, &held)?,
        })
    })
}

/// Forgets a match for every profile. Gives the change, for its undo, where it was made from a profile's page
pub fn remove_every(
    d: &Desk,
    c: &Call<'_>,
    from: Option<ProfileId>,
    id: i64,
) -> Result<Done<Option<i64>>, ActionError> {
    act_every(d, c, from, |w| {
        let held = Held::get(w, None, id)?.ok_or_else(|| Said::new(Kind::Gone, NONE))?;
        labmaps::delete(w, None, id)?;
        counted(w)?;
        let detail = line(&held, [("target", held.target.as_deref()), ("", None)]);
        let detail = Value::Object(detail);
        gate::log(d, w, c, None, Action::LabmapRemove, &detail)?;
        record_every(w, c, from, &held)
    })
}

/// Undoes an admin's change of a match for every profile, made from `p`'s page
pub fn undo_every(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    change: i64,
) -> Result<Done<()>, ActionError> {
    act_every(d, c, Some(p), |w| {
        let before = undo_in(w, p, change, true)?;
        let was = before.first().ok_or(ActionError::Unreadable)?;
        let Some(held) = Held::find(w, None, said(was, "lookup").unwrap_or_default())? else {
            return Err(ActionError::Unreadable);
        };
        let detail = line(&held, [("target", held.target.as_deref()), ("", None)]);
        let detail = Value::Object(detail);
        gate::log(d, w, c, None, Action::LabmapUndo, &detail)?;
        if let Some(rev) = profiles::records_rev(w, p)? {
            tell(d, w, Heard::RecordsChanged(p, Rev(rev)));
        }
        Ok(())
    })
}

// ---------------------------------------------------------------- an import's

/// Keeps the matches a review made (`records::review::labs::remember` and `keep_review`) as the profile's own, in the
/// write that saves its import. With none for `import` nothing else was saved, and no undo of an import takes them
/// back. One remembered meanwhile wins, but for one still to check where the review replaces it. Says how many were kept
pub fn remember(
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    matches: &[Match],
    import: Option<i64>,
) -> Result<usize, ActionError> {
    let now = c.seconds();
    let (user, name) = who(c);
    let name = name.unwrap_or(REMOVED);
    let mut kept = 0;
    for new in matches {
        let source = source_of(&[
            new.importer.clone(),
            new.name.clone(),
            new.unit.clone(),
            new.loinc.clone(),
        ]);
        let found = labs::find(w, Hashed::Labmaps, Some(p), &new.lookup)?;
        let Some(id) = found else {
            let new = labmaps::New {
                id: None,
                lookup: &new.lookup,
                importer: &new.importer,
                source: &source,
                target: new.target.as_ref(),
                created_by: user,
                created_name: name,
                created: now,
                changed_by: None,
                changed_name: None,
                changed: None,
                import_id: import,
                used: None,
                checked: Some(now),
            };
            labmaps::insert(w, Some(p), &new)?;
            kept += 1;
            continue;
        };
        labs::pass_number(w, Hashed::Labmaps)?;
        let held = labmaps::get(w, Some(p), id)?;
        if !new.replaces_unchecked || held.is_none_or(|held| held.checked.is_some()) {
            continue;
        }
        let changes = [
            labmaps::Change::Source(&source),
            labmaps::Change::Target(new.target.as_ref()),
            labmaps::Change::CreatedBy(user),
            labmaps::Change::CreatedName(name),
            labmaps::Change::Created(now),
            labmaps::Change::ImportId(import),
            labmaps::Change::Used(None),
            labmaps::Change::Checked(Some(now)),
        ];
        labmaps::update(w, Some(p), id, &changes)?;
        kept += 1;
    }
    if kept > 0 {
        counted(w)?;
    }
    Ok(kept)
}

/// Marks remembered matches, the profile's own or for every profile, as used by another import: the undo of the one that
/// made them leaves them
pub fn used(w: &Write<'_>, c: &Call<'_>, p: ProfileId, ids: &[i64]) -> Result<(), ActionError> {
    for &id in ids {
        let now = [labmaps::Change::Used(Some(c.seconds()))];
        if !labmaps::update(w, Some(p), id, &now)? {
            labmaps::update(w, None, id, &now)?;
        }
    }
    Ok(())
}

/// In the undo of an import: forgets the matches its review made that no other import has used and nobody has changed.
/// Says how many
pub fn forget(w: &Write<'_>, p: ProfileId, import: i64) -> Result<usize, ActionError> {
    let gone = labs::forget_made_by(w, Hashed::Labmaps, p, import)?;
    if gone > 0 {
        counted(w)?;
    }
    Ok(gone)
}

/// In the deletion of a profile, before its rows go: forgets its own matches, and no other's. Says how many
pub fn forget_profile(w: &Write<'_>, p: ProfileId) -> Result<usize, ActionError> {
    let gone = labs::forget_labmaps_of(w, p)?;
    if gone > 0 {
        counted(w)?;
    }
    Ok(gone)
}

// ---------------------------------------------------------------- an export's

/// A match of an export's
struct Entry {
    ident: Ident,
    target: Option<String>,
    checked: bool,
    at: Option<i64>,
    by: Option<String>,
}

/// What a saved series is found by in an export: its source key, name and unit
type Key = (Option<String>, String, String);

/// An export's matches, and its series charted under another test, each with the name it is charted under
#[derive(Default)]
pub struct Brought {
    matches: Vec<Entry>,
    refiled: Vec<(Key, String)>,
}

impl Brought {
    pub(super) fn count(&self) -> usize {
        self.matches.len() + self.refiled.len()
    }
}

/// `text(x.get(key) or "", most, True)`
fn or_empty(entry: &Object, key: &str, most: usize) -> Option<String> {
    match entry.get(key).filter(|value| truthy(value)) {
        None => Some(String::new()),
        Some(Value::Str(said)) if first(said, most) == said => Some(said.clone()),
        Some(_) => None,
    }
}

fn entry(entry: &Value) -> Option<Entry> {
    let entry = object(entry)?;
    let target = match entry.get("target") {
        None | Some(Value::Null) => None,
        target => Some(within(target, NAME_MAX)?.to_owned()),
    };
    Some(Entry {
        ident: [
            within(entry.get("importer"), 80)?.to_owned(),
            within(entry.get("name"), 4000)?.to_owned(),
            or_empty(entry, "unit", 200)?,
            or_empty(entry, "loinc", 80)?,
        ],
        target,
        checked: entry.get("checked").is_some_and(truthy),
        at: stamp(entry.get("at")),
        by: by(entry).map(str::to_owned),
    })
}

fn refiled(entry: &Value) -> Option<(Key, String)> {
    let entry = object(entry)?;
    let key = match entry.get("key") {
        None | Some(Value::Null) => None,
        key => Some(within(key, 4000)?.to_owned()),
    };
    let name = within(entry.get("name"), 4000)?.to_owned();
    let unit = or_empty(entry, "unit", 200)?;
    let to = within(entry.get("as"), NAME_MAX)?.to_owned();
    Some(((key, name, unit), to))
}

fn each<T>(
    data: &Value,
    name: &str,
    what: &str,
    read: fn(&Value) -> Option<T>,
) -> Result<Vec<T>, ActionError> {
    let refused = |n: usize| {
        let n = n + 1;
        wrong(format!(
            "The export's {what} {n} can't be loaded: it isn't one Sanguity writes."
        ))
    };
    match part(data, name).filter(|part| truthy(part)) {
        None => Ok(Vec::new()),
        Some(Value::Array(items)) => {
            let items = items.iter().enumerate();
            items
                .map(|(n, item)| read(item).ok_or_else(|| refused(n)))
                .collect()
        }
        Some(_) => Err(refused(0)),
    }
}

/// An export's matches and the labs it had under another test, checked
pub(super) fn brought(data: &Value) -> Result<Brought, ActionError> {
    Ok(Brought {
        matches: each(data, "labmaps", "lab name match", entry)?,
        refiled: each(data, "refiled", "re-filed lab", refiled)?,
    })
}

/// Puts an export's matches back, and files the profile's series that are its re-filed labs as it had them: once before
/// its records are saved and once after. A match the profile has, and a series it charts under another test, stay
pub(super) fn load_back(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    brought: &Brought,
) -> Result<Loaded, ActionError> {
    let now = c.seconds();
    let mut loaded = Loaded::default();
    for entry in &brought.matches {
        let lookup = hash(d, c, Some(p), entry.ident.each_ref().map(String::as_str));
        if labs::find(w, Hashed::Labmaps, Some(p), &lookup)?.is_some() {
            labs::pass_number(w, Hashed::Labmaps)?;
            loaded.count(false);
            continue;
        }
        let [importer, ..] = &entry.ident;
        let new = labmaps::New {
            id: None,
            lookup: &lookup,
            importer,
            source: &source_of(&entry.ident),
            target: entry.target.as_ref(),
            created_by: None,
            created_name: entry.by.as_deref().unwrap_or("export"),
            created: entry.at.unwrap_or(now),
            changed_by: None,
            changed_name: None,
            changed: None,
            import_id: None,
            used: None,
            checked: entry.checked.then_some(now),
        };
        labmaps::insert(w, Some(p), &new)?;
        loaded.count(true);
    }
    if !brought.refiled.is_empty() {
        let want: HashMap<&Key, &String> = brought.refiled.iter().map(|(k, to)| (k, to)).collect();
        let filed = Filed::read(d, w, c, p)?;
        let moved = filed.saved.iter().filter_map(|series| {
            let key = match series.body.get("key") {
                Some(Value::Str(key)) => Some(key.clone()),
                _ => None,
            };
            let ident = (key, name_of(series).to_owned(), unit_of(series));
            let to = want.get(&ident)?;
            let already = filed.refiled.refiled.contains_key(&series.id);
            (!already).then(|| (series.id, (*to).clone()))
        });
        let moved: Vec<(i64, String)> = moved.collect();
        if !moved.is_empty() {
            // by no account of this install's
            record(w, (now, None), p, Vec::new(), &moved)?;
        }
    }
    if loaded.added > 0 {
        counted(w)?;
    }
    Ok(loaded)
}
