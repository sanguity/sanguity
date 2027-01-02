//! The medication log as it is read out: each dose logged, typed in or sent by the phone, and a sentence about each
//! medication's (`server/measures.py`)

use std::collections::HashMap;

use pycompat::date::{Date, DateTime};
use pycompat::json::{Int, Value, py_str};
use pycompat::text::first;
use pycompat::zone::Zone;

use super::{Counts, Dose, Entry, Medicines, PhoneMed, phone_doses, schedule_counts};
use crate::error::{LogicError, Table};
use crate::meds::list::{HiddenMed, Med, gaps, hidden_test, truthy};
use crate::meds::schedule::{Course, Line, said};
use crate::snapshot::ctx::Ctx;
use crate::snapshot::records::Map;

/// One dose of the log, its medication found
#[derive(Clone, PartialEq, Eq)]
pub struct Logged {
    /// The wall clock's time it was logged for
    pub at: String,
    /// The name it was logged under
    pub name: String,
    /// "taken", "late" or "skipped"
    pub status: String,
    pub note: String,
    /// "Typed in" or the app that sent it, with the amount taken
    pub from: String,
    /// The medication's key
    pub key: Option<String>,
}

/// The type's name only: it holds what a person logged
impl std::fmt::Debug for Logged {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Logged")
    }
}

/// A medication's schedule lines that count, and whether each says its first day as a text
#[derive(Default)]
struct Lines {
    lines: Vec<Line>,
    unread: bool,
}

/// A profile's medication log, prepared for its sentences
pub struct MedLog<'a> {
    logged: Vec<Logged>,
    /// By medication, the typed and the phone's doses as a schedule's are held against them
    doses: HashMap<String, Vec<Entry>>,
    lines: HashMap<String, Lines>,
    /// The schedule lines and typed doses that can't be read
    left_out: Vec<(Table, i64)>,
    /// Whether a schedule line that can't be read names no medication, so that it may be any's
    unplaced: bool,
    /// Whether a dose the phone sent is one it can't be read as
    passed: bool,
    medications: HashMap<&'a str, &'a Med>,
    /// The instant on the person's own clock
    now: Option<DateTime>,
}

/// Whether a value starts as a day: ten characters with the hyphens in their places. `_day`.
fn is_day(t: &str) -> bool {
    let mut chars = t.chars().take(10);
    let (fifth, eighth) = (chars.nth(4), chars.nth(2));
    fifth == Some('-') && eighth == Some('-') && chars.nth(1).is_some()
}

fn text_of(value: &Value) -> String {
    if truthy(value) {
        py_str(value)
    } else {
        String::new()
    }
}

/// "2 tablets" of a dose typed in
fn amount_of(dose: &Dose) -> String {
    let mut amount = Map::new();
    amount.insert("amount", dose.amount.clone());
    amount.insert("unit", dose.unit.clone());
    said(&Value::Object(amount))
}

fn listed<'r>(medicines: &Medicines<'r>, part: &str) -> &'r [Value] {
    match medicines.records.rest.get(part) {
        Some(Value::Array(items)) => items,
        _ => &[],
    }
}

/// The medications hidden by hand, as far as a name is told by them
fn hidden(listed: &[Value]) -> Vec<HiddenMed> {
    let one = |row: &Value| {
        let Value::Object(row) = row else { return None };
        let said = |key: &str| row.get(key).map_or_else(String::new, text_of);
        Some(HiddenMed {
            key: said("key"),
            name: said("name"),
            id: 0,
            start: None,
            stop: None,
        })
    };
    listed.iter().filter_map(one).collect()
}

/// The lines that count, by their medication; those that can't be read; and whether one of them names none
fn by_medication(listed: &[Value]) -> (HashMap<String, Lines>, Vec<(Table, i64)>, bool) {
    let mut lines: HashMap<String, Lines> = HashMap::new();
    let mut left_out = Vec::new();
    let mut unplaced = false;
    for value in listed {
        let (Value::Object(row), Some(line)) = (value, Line::of(value)) else {
            continue;
        };
        if line.paused {
            continue;
        }
        let of = lines
            .entry(line.med.clone().unwrap_or_default())
            .or_default();
        if !line.readable() {
            of.unread = true;
            unplaced |= line.med.is_none();
            let id = match row.get("id") {
                Some(Value::Int(Int::Small(id))) => *id,
                _ => 0,
            };
            left_out.push((Table("med_reminders"), id));
        }
        of.lines.push(line);
    }
    (lines, left_out, unplaced)
}

impl<'a> MedLog<'a> {
    /// `zone`: the one the phone's times with an offset are said in, the watch summary's; `wall`: the person's own,
    /// whose wall clock a schedule's doses come by
    pub fn new(medicines: Medicines<'a>, zone: &Zone, wall: &Zone, ctx: &Ctx<'_>) -> MedLog<'a> {
        let mut medications: HashMap<&str, &Med> = HashMap::new();
        for med in medicines.medications {
            medications.entry(&med.key).or_insert(med);
        }
        let mut logged = Vec::new();
        let mut doses: HashMap<String, Vec<Entry>> = HashMap::new();
        let mut unread = Vec::new();
        for dose in medicines.doses {
            let t = text_of(&dose.t);
            let Value::Str(med) = &dose.med else {
                unread.push((Table("med_doses"), dose.id));
                continue;
            };
            if !is_day(&t) {
                unread.push((Table("med_doses"), dose.id));
                continue;
            }
            doses.entry(med.clone()).or_default().push(dose.into());
            let status = match &dose.status {
                Value::Str(s) if matches!(s.as_str(), "taken" | "late" | "skipped") => s,
                _ => {
                    unread.push((Table("med_doses"), dose.id));
                    continue;
                }
            };
            if !medications.contains_key(med.as_str()) {
                continue;
            }
            let name = [&dose.name, &dose.med].into_iter().find(|v| truthy(v));
            let amount = amount_of(dose);
            let from = match amount.as_str() {
                "" => "Typed in".to_owned(),
                amount => format!("Typed in, {amount}"),
            };
            logged.push(Logged {
                at: t,
                name: name.map_or_else(String::new, py_str),
                status: status.clone(),
                note: first(&text_of(&dose.note), 1000).to_owned(),
                from,
                key: Some(med.clone()),
            });
        }
        let is_hidden = hidden_test(&hidden(listed(&medicines, "hiddenMeds")));
        let mut named = PhoneMed::new(medicines.medications, ctx.today);
        let sent = phone_doses(medicines.watch, Some(zone));
        let passed = match medicines.watch {
            Value::Object(watch) => match watch.get("med_doses") {
                Some(Value::Array(rows)) => rows.len() > sent.len(),
                _ => false,
            },
            _ => false,
        };
        for dose in sent {
            let key = named.key(&dose.name, Some(first(&dose.t, 10)));
            doses.entry(key.clone()).or_default().push((&dose).into());
            if !medications.contains_key(key.as_str()) && is_hidden(&dose.name) {
                continue;
            }
            let from = match dose.dose.as_str() {
                "" => dose.app,
                amount => format!("{}, {amount}", dose.app),
            };
            logged.push(Logged {
                at: dose.t,
                name: dose.name,
                status: dose.status.to_owned(),
                note: String::new(),
                from,
                key: Some(key),
            });
        }
        logged.sort_by(|a, b| a.at.cmp(&b.at));
        let (lines, mut left_out, unplaced) = by_medication(listed(&medicines, "reminders"));
        left_out.extend(unread);
        MedLog {
            logged,
            doses,
            lines,
            left_out,
            unplaced,
            passed,
            medications,
            now: wall.local(&ctx.now),
        }
    }

    /// The doses shown, oldest first
    pub fn doses(&self) -> &[Logged] {
        &self.logged
    }

    /// The schedule lines and typed doses that can't be read, by table and row: a medication with such a line is said by
    /// its logged doses
    pub fn left_out(&self) -> &[(Table, i64)] {
        &self.left_out
    }

    /// Whether a dose the phone sent can't be read
    pub fn passed_over(&self) -> bool {
        self.passed
    }

    /// Counts the lines that were left out of the reminders, each by its row and the medication it names, among
    /// [`MedLog::left_out`]
    pub fn without(&mut self, lines: &[(i64, Option<String>)]) {
        for (id, med) in lines {
            self.unplaced |= med.is_none();
            let of = self.lines.entry(med.clone().unwrap_or_default());
            of.or_default().unread = true;
            self.left_out.push((Table("med_reminders"), *id));
        }
    }

    /// The sentence about one medication's doses in a period, without its name: `statuses` are those doses', `keep` says
    /// which days are the period's
    pub fn said(
        &self,
        key: Option<&str>,
        statuses: &[&str],
        keep: &dyn Fn(&str) -> bool,
    ) -> Result<String, LogicError> {
        if let Some(counts) = self.scheduled(key.unwrap_or_default(), keep)? {
            return Ok(counts);
        }
        let of = |status: &str| statuses.iter().filter(|s| **s == status).count();
        Ok(Counts::of(statuses.len(), of).said())
    }

    /// The sentence held against the medication's schedule; none without one that gave or was given a dose. `_scheduled`.
    fn scheduled(
        &self,
        key: &str,
        keep: &dyn Fn(&str) -> bool,
    ) -> Result<Option<String>, LogicError> {
        let Some(of) = self.lines.get(key) else {
            return Ok(None);
        };
        if of.unread {
            return Ok(None);
        }
        let from = |line: &Line| line.from.as_deref().and_then(Date::parse);
        let Some(firsts) = of.lines.iter().map(from).collect::<Option<Vec<_>>>() else {
            return Ok(None);
        };
        let (Some(first_day), Some(now)) =
            (firsts.into_iter().map(|d| d.ordinal()).min(), self.now)
        else {
            return Ok(None);
        };
        let days: Vec<Date> = (first_day..=now.date.ordinal())
            .filter_map(Date::from_ordinal)
            .filter(|d| keep(&d.isoformat()))
            .collect();
        let med = self.medications.get(key).copied();
        let gaps = med.map(gaps).unwrap_or_default();
        let course = med.map_or_else(Course::default, |med| Course::of(med, &gaps));
        let doses = self.doses.get(key).map_or(&[][..], Vec::as_slice);
        let counts = schedule_counts(&of.lines, doses, &days, &now, &course);
        // none is scheduled only where no line that can't be placed may be this medication's
        if self.unplaced && counts.scheduled == 0 {
            return Ok(None);
        }
        Ok((counts.scheduled > 0 || counts.other > 0).then(|| counts.said()))
    }
}
