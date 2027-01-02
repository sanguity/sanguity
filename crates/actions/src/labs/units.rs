//! A unit chosen for results that can't be converted to their test's (0.4.2's `unitchoices.py`, `look.choose_unit` and
//! the units of `routes_look.py`).
//!
//! Such results are charted under their test's name with their unit, and the person says what they are: kept apart, the
//! chart's unit written another way, or another test, which is a lab name match. A choice is found by the test, its code
//! or else its name, and the unit's comparable form

use std::collections::HashSet;
use std::fmt;

use pycompat::json::{Object, Value};
use pycompat::text::{casefold, strip};
use records::assemble::Mode;
use records::calc::units::{ASKED, TARGETS_MOST, canon, may_alias, unit_targets};
use records::keys::marks::{look, unit_choice};
use records::keys::names::{name_norm, unit_key};
use records::keys::source::Field;
use records::labs::names::LabNames;
use records::snapshot::records::{Records, Series};
use store::activity::Action;
use store::rows::ProfileId;
use store::rows::labs::{self, Hashed};
use store::rows::records::unit_choices;
use store::sealed::Kept;
use store::tx::Write;
use vault::password::Pepper;

use super::names::{self, How};
use super::{Loaded, act, by, listed, object, opened, stamp, text, who, within, wrong};
use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Done, Kind, Said};
use crate::gate;

/// How many of the units asked about are listed, at most
const LISTED: usize = 500;
/// The characters of a name or unit in an export, at most, and of a code
const MAX_NAME: usize = 4096;
const CODE_MAX: usize = 40;

const GONE: &str = "That isn't waiting for you any more. Reload the page.";
const NOT_OFFERED: &str = "That choice isn't offered for these results. Reload the page.";
const NO_TARGET: &str = "Pick one of the tests offered.";

/// What a person says of a test's results in a unit
#[derive(Clone, Copy, PartialEq, Eq)]
pub enum Chosen<'a> {
    /// Kept as a chart of their own
    Apart,
    /// In the chart's unit, written another way
    Alias,
    /// Another test's: one of those offered
    Other(&'a str),
}

/// The type's name only: it can hold a lab name
impl fmt::Debug for Chosen<'_> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Chosen")
    }
}

/// What a choice did
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Made {
    /// The choice's number, for its undo
    Kept(i64),
    /// The change of the lab name matches, undone as any is ([`names::undo`]), and the results it filed anew
    Matched { change: i64, results: i64 },
}

/// A choice as it is kept
#[derive(Clone, Copy)]
pub struct Choice<'a> {
    pub test: &'a str,
    pub code: Option<&'a str>,
    pub unit: &'a str,
    /// The results are the chart's unit written another way; else kept apart
    pub alias: bool,
    /// The chart's unit it was made against
    pub to_unit: &'a str,
}

/// The type's name only: it holds what a test is called, its code and units
impl fmt::Debug for Choice<'_> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Choice")
    }
}

// ---------------------------------------------------------------- what is asked about

/// A test's results in a unit that can't be converted to its chart's, with no choice made
struct Asked<'a> {
    first: &'a Series,
    test: &'a str,
    code: Option<&'a str>,
    /// The chart's unit
    to: &'a str,
}

fn word<'a>(map: &'a Object, key: &str) -> Option<&'a str> {
    match map.get(key) {
        Some(Value::Str(said)) => Some(said),
        _ => None,
    }
}

impl<'a> Asked<'a> {
    fn of(series: &'a Series) -> Option<Asked<'a>> {
        let asked = object(series.rest.get(ASKED)?)?;
        let chosen = asked.get("chosen").is_some_and(pycompat::json::truthy);
        Some(Asked {
            first: series,
            test: word(asked, "test").filter(|_| !chosen)?,
            code: word(asked, "code"),
            to: word(asked, "to").unwrap_or_default(),
        })
    }

    fn unit(&self) -> &'a str {
        self.first.unit.as_deref().unwrap_or_default()
    }

    /// What Waiting for you names it by: two charts by one code are two
    fn reference(&self, pepper: &Pepper) -> String {
        let code = self.code.map(strip).filter(|code| !code.is_empty());
        let ident = match code {
            Some(code) => format!("loinc:{code}"),
            None => format!("name:{}", name_norm(self.test)),
        };
        let form = unit_key(self.unit());
        let parts = [ident.as_str(), &form, self.test];
        look(pepper, "unit", &parts.map(Field::Text))
    }
}

/// The units Waiting for you asks about, by test and unit
fn asked(records: &Records) -> Vec<Asked<'_>> {
    let mut seen = HashSet::new();
    let mut out: Vec<Asked<'_>> = records
        .labs
        .iter()
        .filter_map(Asked::of)
        .filter(|one| seen.insert((one.test, unit_key(one.unit()))))
        .collect();
    out.sort_by_cached_key(|one| (casefold(one.test), casefold(strip(one.unit()))));
    out.truncate(LISTED);
    out
}

fn targets(records: &Records, one: &Asked<'_>, names: &LabNames) -> Vec<String> {
    let all = unit_targets(
        &records.labs,
        one.test,
        one.unit(),
        TARGETS_MOST,
        &[],
        names,
    );
    all.into_iter().map(|(name, _)| name).collect()
}

// ---------------------------------------------------------------- a person's choice

/// Says what the results of the item `reference` are, as Waiting for you lists it now
pub fn choose(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    reference: &str,
    chosen: Chosen<'_>,
) -> Result<Done<Made>, ActionError> {
    act(d, c, p, |w| {
        let gone = || ActionError::from(Said::new(Kind::Conflict, GONE));
        let offered = |words: &'static str| ActionError::from(Said::new(Kind::Wrong, words));
        let (pepper, names) = (d.ctx(c).pepper, &d.ctx(c).shelf.labs);
        let records = d.within(w, c, p, Mode::Shown)?.ok_or_else(gone)?.records;
        let records = records.records();
        let all = asked(records);
        let one = all.iter().find(|one| one.reference(pepper) == reference);
        let one = one.ok_or_else(gone)?;
        let unit = strip(one.unit());
        let (made, said, to) = match chosen {
            Chosen::Other(target) => {
                if !targets(records, one, names)
                    .iter()
                    .any(|name| name == target)
                {
                    return Err(offered(NO_TARGET));
                }
                let form = unit_key(unit);
                let (mut idents, filed) = names::charted_as(d, w, c, p, one.test)?;
                idents.retain(|[_, _, unit, _]| unit_key(unit) == form);
                if idents.is_empty() {
                    return Err(gone());
                }
                let how = How {
                    refile: true,
                    kept: false,
                    filed: Some(filed),
                };
                let done = names::set(d, w, c, p, &idents, Some(target), how)?;
                let made = Made::Matched {
                    change: done.change,
                    results: done.results,
                };
                (made, "other", Some(target))
            }
            Chosen::Apart | Chosen::Alias => {
                let alias = chosen == Chosen::Alias;
                if alias && !may_alias(&canon(one.first, names), one.unit(), one.to, false) {
                    return Err(offered(NOT_OFFERED));
                }
                let choice = Choice {
                    test: one.test,
                    code: one.code,
                    unit,
                    alias,
                    to_unit: one.to,
                };
                let id = write(d, w, c, p, &choice, None)?;
                w.bump(p)?;
                let said = if alias { "alias" } else { "apart" };
                (Made::Kept(id), said, alias.then_some(one.to))
            }
        };
        let mut detail = line(text(said), text(one.test), text(unit));
        if let Some(to) = to {
            detail.insert("to", text(to));
        }
        log(d, w, c, p, detail)?;
        Ok(made)
    })
}

/// Takes a choice back: its results are asked about again
pub fn undo(d: &Desk, c: &Call<'_>, p: ProfileId, id: i64) -> Result<Done<()>, ActionError> {
    act(d, c, p, |w| {
        let gone = || Said::new(Kind::Gone, "No such choice.");
        let row = unit_choices::get(w, p, id)?.ok_or_else(gone)?;
        let value = opened(w, &row.value)?;
        unit_choices::delete(w, p, id)?;
        w.bump(p)?;
        let of = |key: &str| value.get(key).cloned().unwrap_or(Value::Null);
        let mut detail = line(of("choice"), of("test"), of("unit"));
        detail.insert("undone", Value::Bool(true));
        log(d, w, c, p, detail)
    })
}

fn line(choice: Value, test: Value, unit: Value) -> Object {
    let detail = [
        ("action", text("unit")),
        ("choice", choice),
        ("title", test),
        ("unit", unit),
    ];
    detail.into_iter().collect()
}

fn log(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    detail: Object,
) -> Result<(), ActionError> {
    gate::log(d, w, c, Some(p), Action::Edit, &Value::Object(detail))
}

// ---------------------------------------------------------------- the rows

fn sealed(choice: &Choice<'_>, by: Option<&str>) -> Kept {
    let code = choice.code.map(strip).filter(|code| !code.is_empty());
    let value = [
        ("test", text(choice.test)),
        ("unit", text(choice.unit)),
        ("loinc", code.map_or(Value::Null, text)),
        ("choice", text(if choice.alias { "alias" } else { "apart" })),
        ("to_unit", text(choice.to_unit)),
        ("by", by.map_or(Value::Null, text)),
    ];
    Kept(Value::Object(value.into_iter().collect()))
}

fn hash(d: &Desk, c: &Call<'_>, choice: &Choice<'_>) -> String {
    unit_choice(d.ctx(c).pepper, choice.test, choice.code, choice.unit)
}

/// Keeps a choice in the caller's write, which moves the records' revision; `import`: the one whose review made it. One
/// for the same test and the same form of the unit is changed in place, noting this import and used by none since
pub fn write(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    choice: &Choice<'_>,
    import: Option<i64>,
) -> Result<i64, ActionError> {
    let (now, (user, name)) = (c.seconds(), who(c));
    let value = &sealed(choice, name);
    let lookup = &hash(d, c, choice);
    if let Some(id) = labs::find(w, Hashed::UnitChoices, Some(p), lookup)? {
        let changes = [
            unit_choices::Change::Value(value),
            unit_choices::Change::ImportId(import),
            unit_choices::Change::Used(0),
            unit_choices::Change::Changed(Some(now)),
            unit_choices::Change::ChangedBy(user),
        ];
        unit_choices::update(w, p, id, &changes)?;
        labs::pass_number(w, Hashed::UnitChoices)?;
        return Ok(id);
    }
    let new = unit_choices::New {
        id: None,
        lookup,
        value,
        import_id: import,
        used: 0,
        created: now,
        created_by: user,
        changed: None,
        changed_by: None,
    };
    Ok(unit_choices::insert(w, p, &new)?)
}

/// Marks choices as used by another import: the undo of the one that made them leaves them
pub fn used(w: &Write<'_>, c: &Call<'_>, p: ProfileId, ids: &[i64]) -> Result<(), ActionError> {
    for &id in ids {
        unit_choices::update(w, p, id, &[unit_choices::Change::Used(c.seconds())])?;
    }
    Ok(())
}

/// In the undo of an import: forgets the choices its review made that no other import has used. Says how many
pub fn forget(w: &Write<'_>, p: ProfileId, import: i64) -> Result<usize, ActionError> {
    Ok(labs::forget_made_by(w, Hashed::UnitChoices, p, import)?)
}

// ---------------------------------------------------------------- an export's

/// A choice of an export's, checked
pub(super) struct Brought {
    test: String,
    unit: String,
    code: Option<String>,
    alias: bool,
    to_unit: String,
    at: Option<i64>,
    by: Option<String>,
}

fn entry(entry: &Value) -> Result<Brought, String> {
    let entry = object(entry);
    let test = entry.and_then(|entry| within(entry.get("test"), MAX_NAME));
    let (Some(entry), Some(test)) = (entry, test) else {
        return Err("it has no test name".to_owned());
    };
    let unit =
        |key: &str| within(entry.get(key), MAX_NAME).filter(|unit| !unit_key(unit).is_empty());
    let of = unit("unit").ok_or("it has no unit")?;
    let code = match entry.get("loinc") {
        None | Some(Value::Null) => None,
        Some(Value::Str(code)) if code.chars().nth(CODE_MAX).is_none() => {
            Some(strip(code)).filter(|code| !code.is_empty())
        }
        Some(_) => {
            return Err(format!(
                "its code isn't text of at most {CODE_MAX} characters"
            ));
        }
    };
    let alias = match word(entry, "choice") {
        Some("alias") => true,
        Some("apart") => false,
        _ => return Err("its choice isn't one Sanguity keeps".to_owned()),
    };
    let to_unit = unit("to_unit").ok_or("it has no unit it was made against")?;
    Ok(Brought {
        test: test.to_owned(),
        unit: of.to_owned(),
        code: code.map(str::to_owned),
        alias,
        to_unit: to_unit.to_owned(),
        at: stamp(entry.get("at")),
        by: by(entry).map(str::to_owned),
    })
}

/// An export's choices, checked
pub(super) fn brought(data: &Value) -> Result<Vec<Brought>, ActionError> {
    let one = |(n, item): (usize, &Value)| {
        entry(item).map_err(|why| {
            let n = n + 1;
            wrong(format!(
                "The export's unit choice {n} can't be loaded: {why}."
            ))
        })
    };
    listed(data, "units")?.iter().enumerate().map(one).collect()
}

/// Puts an export's choices back, noting no import; one for a test and unit the profile has a choice for stays as the
/// profile has it
pub(super) fn load_back(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    brought: &[Brought],
) -> Result<Loaded, ActionError> {
    let mut loaded = Loaded::default();
    for entry in brought {
        let choice = Choice {
            test: &entry.test,
            code: entry.code.as_deref(),
            unit: &entry.unit,
            alias: entry.alias,
            to_unit: &entry.to_unit,
        };
        let lookup = hash(d, c, &choice);
        if labs::find(w, Hashed::UnitChoices, Some(p), &lookup)?.is_some() {
            labs::pass_number(w, Hashed::UnitChoices)?;
            loaded.count(false);
            continue;
        }
        let new = unit_choices::New {
            id: None,
            lookup: &lookup,
            value: &sealed(&choice, entry.by.as_deref()),
            import_id: None,
            used: 0,
            created: entry.at.unwrap_or_else(|| c.seconds()),
            created_by: None,
            changed: None,
            changed_by: None,
        };
        unit_choices::insert(w, p, &new)?;
        loaded.count(true);
    }
    Ok(loaded)
}
