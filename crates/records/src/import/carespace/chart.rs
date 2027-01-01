//! What the export's C-CDA says: weights in its entries, the visits, medicines, problems and vital signs in the tables
//! of its narrative, and allergies, vaccines and family history in the entries of theirs

use std::collections::{BTreeMap, HashMap, HashSet};
use std::rc::Rc;

use indexmap::IndexSet;
use pycompat::json::{Int, Key, Object, Value};
use pycompat::number::round_to;
use pycompat::text::{decimal, first as start, is_space, join_words, lower, strip};

use super::events::{Event, Made, held, object, text};
use super::labs::{Charts, Reading, held_as};
use super::read::table;
use crate::import::ccda::doc::{first, kids, named, said, words};
use crate::import::ccda::family::family;
use crate::import::ccda::medicines::{allergies, undated_said};
use crate::import::ccda::vaccines::immunizations;
use crate::import::ccda::vitals::WEIGHT_LOINC;
use crate::import::ccda::{Out, Page, Section, heap, hold_noted, sections_said, unread_sections};
use crate::import::clinical::{fahrenheit, pounds, units_not_known};
use crate::import::limits::RESULT_BYTES;
use crate::import::{Ask, Budget, Stop, Warning};
use crate::keys::source::{Field, hash_b};
use crate::labs::days::{iso, real, says_a_date, ymd};
use crate::labs::number::{DecimalComma, Number, number_at, number_text};
use crate::labs::row::block;

/// The sections that are read by their tables, or that the JSON files stand for
const TABLES: [&str; 6] = [
    "ENCOUNTERS",
    "PROCEDURES",
    "MEDICATIONS",
    "PROBLEMS",
    "VITAL SIGNS",
    "RESULTS",
];

/// A vital sign by how its name starts: the series' name and its unit
const VITALS: &[(&str, &str, &str)] = &[
    ("body weight", "Weight", "lb"),
    ("body height", "Height", "in"),
    ("body temperature", "Temperature", "°F"),
    ("heart rate", "Heart rate (clinic)", "bpm"),
    ("systolic", "Blood pressure, systolic", "mmHg"),
    ("diastolic", "Blood pressure, diastolic", "mmHg"),
    ("intravascular systolic", "Blood pressure, systolic", "mmHg"),
    (
        "intravascular diastolic",
        "Blood pressure, diastolic",
        "mmHg",
    ),
    ("oxygen saturation", "SpO2 (clinic)", "%"),
    ("respiratory rate", "Respiratory rate (clinic)", "/min"),
    ("body mass index", "BMI", "kg/m²"),
];

const VISIT_RENAME: &[(&str, &str)] = &[
    ("Chart Check, patient results", "Chart review"),
    ("CALL OUT TO PATIENT", "Phone call"),
    ("PCM RN 30min", "Nurse care management"),
    ("RN Lab Fax", "Chart review"),
];

const CHART_NOTE: &str = "No visit took place: the clinic's system logs chart activity, such as reviewing results \
                          sent from other hospitals, as an encounter. Most of these fall within a few days after a \
                          lab draw.";

/// What is read of the C-CDA and kept beside the events
#[derive(Default)]
pub(super) struct Chart {
    pub upcoming: Vec<Value>,
    pub problems: Vec<Value>,
    pub family: Vec<Object>,
    /// By the minute: the time, the pounds and the source
    weights: BTreeMap<String, Value>,
}

impl Chart {
    /// The weights, oldest first
    pub fn weights(&mut self) -> Vec<Value> {
        std::mem::take(&mut self.weights).into_values().collect()
    }

    fn weigh(&mut self, t: &str, pounds: Value, org: &str, b: &mut Budget) -> Result<(), Stop> {
        let at = start(t, 16);
        if self.weights.contains_key(at) {
            return Ok(());
        }
        let weight = Value::Array(vec![text(t), pounds, text(org)]);
        b.hold(heap(&weight) + block(at.len()) + RESULT_BYTES)?;
        self.weights.insert(at.to_owned(), weight);
        Ok(())
    }
}

/// The export's C-CDA and what it is read with
pub(super) struct Source<'a, 'p> {
    pub page: &'a Page<'p>,
    pub a: &'a Ask,
    pub org: &'a str,
    /// The organisation as the export names it
    pub named: Option<&'a str>,
    pub tag: &'a str,
}

/// Readings in a unit that isn't known: what was measured, the unit, the day and the value
#[derive(Default)]
struct OddUnits(HashSet<(&'static str, String, String, u64)>);

impl OddUnits {
    fn add(
        &mut self,
        what: &'static str,
        unit: &str,
        day: &str,
        x: f64,
        b: &mut Budget,
    ) -> Result<(), Stop> {
        // 0 and -0 are one value
        let x = if x == 0.0 { 0 } else { x.to_bits() };
        let reading = (what, unit.to_owned(), day.to_owned(), x);
        if !self.0.contains(&reading) {
            b.hold(block(unit.len()) + block(day.len()) + RESULT_BYTES)?;
            self.0.insert(reading);
        }
        Ok(())
    }

    fn said(&self) -> Option<Warning> {
        let readings: Vec<(&str, &str)> = self
            .0
            .iter()
            .map(|(what, unit, ..)| (*what, unit.as_str()))
            .collect();
        (!readings.is_empty()).then(|| units_not_known(&readings))
    }
}

/// `source` is what the C-CDA says; its records go into `made` and `chart`, its vital signs into `charts`
pub(super) fn read(
    source: &Source,
    made: &mut Made,
    charts: &mut Charts,
    chart: &mut Chart,
    b: &mut Budget,
) -> Result<(), Stop> {
    let mut odd = OddUnits::default();
    let root = source.page.root;
    // without its date every encounter is a visit that was
    let dated = first(root, &["effectiveTime"]).and_then(|el| el.attr("value"));
    let noted = made.seen.len();
    let made_on = dated.and_then(|value| ymd(value, Some(&mut made.seen)));
    hold_noted(&made.seen, noted, b)?;

    weigh_entries(source, made, chart, &mut odd, b)?;
    encounters(source, made, chart, made_on.as_deref(), b)?;
    medicines(source, made, b)?;
    let (allergic, family) = coded(source, made, b)?;
    chart.family = family;
    problems(source, made, chart, allergic, b)?;
    vitals(source, made, charts, chart, &mut odd, b)?;
    made.warnings.extend(odd.said());
    Ok(())
}

/// [`ymd`] of a cell, the days that aren't on the calendar noted
fn day_of(
    cell: Option<&str>,
    seen: &mut Vec<String>,
    b: &mut Budget,
) -> Result<Option<String>, Stop> {
    let noted = seen.len();
    let day = cell.and_then(|cell| ymd(cell, Some(seen)));
    hold_noted(seen, noted, b)?;
    Ok(day)
}

/// [`iso`] of a day that was read
fn noon(day: &str, seen: &mut Vec<String>) -> String {
    iso(day, Some(seen)).unwrap_or_default()
}

/// A time of the C-CDA's, "YYYYMMDD" with or without hours and minutes
fn cda_time(v: &str, seen: &mut Vec<String>) -> Option<String> {
    let digits = v.bytes().take_while(u8::is_ascii_digit).count();
    let part = |from: usize, len: usize| v.get(from..from + len).filter(|_| digits >= from + len);
    let (year, month, day) = (part(0, 4)?, part(4, 2)?, part(6, 2)?);
    let hour = part(8, 2);
    let minute = hour.and_then(|_| part(10, 2));
    let (hour, minute) = (hour.unwrap_or("12"), minute.unwrap_or("00"));
    real(
        &format!("{year}-{month}-{day}T{hour}:{minute}:00"),
        Some(seen),
    )
}

/// The body weights the entries of the C-CDA give
fn weigh_entries(
    source: &Source,
    made: &mut Made,
    chart: &mut Chart,
    odd: &mut OddUnits,
    b: &mut Budget,
) -> Result<(), Stop> {
    let observations = source
        .page
        .root
        .iter()
        .filter(|el| named(*el, "observation"));
    for observation in observations {
        b.cells(1)?;
        let code = first(observation, &["code"]).and_then(|c| c.attr("code"));
        if code != Some(WEIGHT_LOINC) {
            continue;
        }
        let value = first(observation, &["value"]);
        let time = first(observation, &["effectiveTime"]);
        let (Some(value), Some(time)) = (value, time) else {
            continue;
        };
        let written = said(Some(time), "value").or_else(|| said(first(time, &["low"]), "value"));
        let noted = made.seen.len();
        let t = written.and_then(|written| cda_time(written, &mut made.seen));
        hold_noted(&made.seen, noted, b)?;
        let number = value.attr("value").unwrap_or_default();
        let unit = value.attr("unit").unwrap_or_default();
        b.cells((number.len() + unit.len()) / 64)?;
        let x = number_text(number, DecimalComma::Unknown);
        let lb = pounds(x.map(|x| x.value), unit);
        let (Some(_), Some(lb)) = (x, lb) else {
            if let (Some(x), Some(t)) = (x, &t) {
                odd.add("weight", unit, start(t, 10), x.value, b)?;
            }
            continue;
        };
        // from 1 lb: a baby's weight too
        if let Some(t) = t
            && 1.0 < lb
            && lb < 600.0
        {
            chart.weigh(&t, Value::Float(round_to(lb, 1)), source.org, b)?;
        }
    }
    Ok(())
}

/// The procedures of one day
struct DayDone {
    /// The first that names a kind of visit, else the first
    main: String,
    each: Vec<String>,
}

fn day_done(procedures: &[String]) -> DayDone {
    let mut said = procedures.iter().filter(|p| !p.is_empty()).peekable();
    let first_said = said.peek().map(|p| (*p).clone()).unwrap_or_default();
    let kind = |p: &&&String| {
        ["MD ", "RN Visit", "PT "].iter().any(|s| p.starts_with(s))
            || ["Eval", "Infusion", "Inj"].iter().any(|s| p.contains(s))
    };
    let each: Vec<&String> = said.collect();
    let main = each.iter().find(kind).map_or(first_said, |p| (**p).clone());
    let each: IndexSet<&String> = each.into_iter().collect();
    DayDone {
        main,
        each: each.into_iter().cloned().collect(),
    }
}

/// The procedures by their day, each day's put together once it is asked for
#[derive(Default)]
struct Procedures {
    by_day: HashMap<String, Vec<String>>,
    done: HashMap<String, Rc<DayDone>>,
}

impl Procedures {
    fn of(&mut self, day: &str, b: &mut Budget) -> Result<Rc<DayDone>, Stop> {
        if let Some(done) = self.done.get(day) {
            return Ok(Rc::clone(done));
        }
        let said = self.by_day.get(day).map_or(&[][..], Vec::as_slice);
        let bytes: usize = said.iter().map(|p| block(p.len())).sum();
        // its copies are held with those of the records
        b.cells(said.len() + bytes / 64)?;
        b.hold(2 * bytes + RESULT_BYTES)?;
        let done = Rc::new(day_done(said));
        self.done.insert(day.to_owned(), Rc::clone(&done));
        Ok(done)
    }
}

/// What a visit is called
fn title<'a>(encounter: &str, place: &str, main: &'a str) -> &'a str {
    let title = if lower(encounter).contains("hospital care")
        || encounter.starts_with("9922")
        || encounter.starts_with("9923")
    {
        "Hospital visit"
    } else if place.contains("Occupational Therapy") || main.starts_with("PT") {
        "Physical therapy"
    } else if main.starts_with("MD") {
        "Doctor visit"
    } else if main.starts_with("RN") {
        "Nurse visit"
    } else if main.starts_with("Cancel") {
        "Cancellation"
    } else if main.starts_with("No Show") {
        "No-show"
    } else if !main.is_empty() {
        main
    } else if !place.is_empty() {
        "Clinic visit"
    } else {
        "Chart review"
    };
    let renamed = VISIT_RENAME.iter().find(|(from, _)| *from == title);
    renamed.map_or(title, |(_, to)| to)
}

/// The visits of the ENCOUNTERS table, those after the day the C-CDA was made as upcoming ones
fn encounters(
    source: &Source,
    made: &mut Made,
    chart: &mut Chart,
    made_on: Option<&str>,
    b: &mut Budget,
) -> Result<(), Stop> {
    let mut procedures = Procedures::default();
    let wanted = ["Date and Time (Range)", "Description"];
    let seen = &mut made.seen;
    table(
        source.page,
        "PROCEDURES",
        wanted,
        b,
        &mut |[day, what], b| {
            if let Some(day) = day_of(day.as_deref(), seen, b)? {
                let what = what.unwrap_or_default();
                b.hold(block(what.len()) + block(day.len()) + RESULT_BYTES)?;
                procedures.by_day.entry(day).or_default().push(what);
            }
            Ok(())
        },
    )?;
    let wanted = [
        "Encounter date",
        "Location",
        "Encounter",
        "Performer",
        "Diagnosis",
    ];
    let org = source.org;
    let mut had_upcoming = HashSet::new();
    table(source.page, "ENCOUNTERS", wanted, b, &mut |cells, b| {
        let [date, place, encounter, performer, diagnosis] = cells;
        let Some(day) = day_of(date.as_deref(), &mut made.seen, b)? else {
            return Ok(());
        };
        let done = procedures.of(&day, b)?;
        let place = place.unwrap_or_default();
        let encounter = encounter.unwrap_or_default();
        let performer = performer.unwrap_or_default();
        let diagnosis = diagnosis.unwrap_or_default();
        let title = title(&encounter, &place, &done.main);
        let diagnosis: IndexSet<&str> = diagnosis
            .split(';')
            .map(strip)
            .filter(|d| !d.is_empty())
            .collect();
        let diagnosis = diagnosis.into_iter().collect::<Vec<_>>().join("; ");
        let fields = [
            "encounter",
            &day,
            &encounter,
            &performer,
            &place,
            &diagnosis,
        ];
        let key = hash_b("carespace", &fields.map(Field::Text));
        let upcoming = made_on.is_some_and(|made_on| day.as_str() > made_on);
        if upcoming && had_upcoming.contains(&key) {
            made.events.repeated += 1;
            return Ok(());
        }
        // every record of the day has the day's procedures
        let length: usize = done.each.iter().map(String::len).sum();
        b.cells(done.each.len() + (length + title.len() + org.len()) / 64)?;
        let each = || Value::Array(done.each.iter().map(|p| text(p)).collect());
        if upcoming {
            b.hold(block(key.len()) + RESULT_BYTES)?;
            had_upcoming.insert(key.clone());
            let record = object(vec![
                ("t", text(&day)),
                ("title", text(title)),
                ("who", text(&performer)),
                ("where", text(&place)),
                ("dx", text(&diagnosis)),
                ("procs", each()),
                ("key", Value::Str(key)),
            ]);
            chart.upcoming.push(held(record, b)?);
            return Ok(());
        }
        let sub: Vec<&str> = [performer.as_str(), org]
            .into_iter()
            .filter(|part| !part.is_empty())
            .collect();
        let note = if title == "Chart review" {
            CHART_NOTE
        } else {
            ""
        };
        let detail = object(vec![
            ("type", text("visit")),
            ("where", text(&place)),
            ("who", text(&performer)),
            ("dx", text(&diagnosis)),
            ("procs", each()),
            ("src", text(org)),
            ("note", text(note)),
        ]);
        let t = noon(&day, &mut made.seen);
        made.events.add(
            Event {
                t: &t,
                kind: "visit",
                title,
                sub: &sub.join(" · "),
                detail: Some(detail),
                key,
                extra: Vec::new(),
            },
            b,
        )?;
        Ok(())
    })
}

/// A status that says the entry was a mistake
fn in_error(status: Option<&str>) -> bool {
    let status = status.unwrap_or_default().replace('-', " ");
    join_words(&lower(&status)) == "entered in error"
}

fn given(cell: Option<&str>) -> Value {
    cell.map_or(Value::Null, text)
}

/// The medicines of the MEDICATIONS table; one without a date is named in a note
fn medicines(source: &Source, made: &mut Made, b: &mut Budget) -> Result<(), Stop> {
    let (org, mut undated, mut unread) = (source.org, IndexSet::new(), IndexSet::new());
    let wanted = ["Status", "Date", "Medications", "Instructions"];
    table(source.page, "MEDICATIONS", wanted, b, &mut |cells, b| {
        let [status, date, medicine, instructions] = cells;
        if in_error(status.as_deref()) {
            return Ok(());
        }
        let Some(day) = day_of(date.as_deref(), &mut made.seen, b)? else {
            let said = [&medicine, &instructions]
                .into_iter()
                .flatten()
                .find(|said| !said.is_empty());
            let date = date.unwrap_or_default();
            // one that isn't on the calendar is said of with the other such dates
            if let Some(name) = said
                && !says_a_date(&date)
            {
                // a cell's words are stripped already
                let list = if date.is_empty() {
                    &mut undated
                } else {
                    &mut unread
                };
                if !list.contains(name) {
                    b.hold(2 * block(name.len()) + 2 * size_of::<String>())?;
                    list.insert(name.clone());
                }
            }
            return Ok(());
        };
        b.cells(org.len() / 64)?;
        let sub: Vec<&str> = [&instructions, &status]
            .into_iter()
            .filter_map(Option::as_deref)
            .filter(|part| !part.is_empty())
            .collect();
        let detail = object(vec![
            ("type", text("med")),
            ("instructions", given(instructions.as_deref())),
            ("status", given(status.as_deref())),
            ("src", text(org)),
        ]);
        let fields = [
            Some("med"),
            Some(day.as_str()),
            medicine.as_deref(),
            instructions.as_deref(),
            status.as_deref(),
        ];
        let key = hash_b(
            "carespace",
            &fields.map(|f| f.map_or(Field::Null, Field::Text)),
        );
        let t = noon(&day, &mut made.seen);
        made.events.add(
            Event {
                t: &t,
                kind: "med",
                title: medicine.as_deref().unwrap_or("Medication"),
                sub: &sub.join(" · "),
                detail: Some(detail),
                key,
                extra: Vec::new(),
            },
            b,
        )?;
        Ok(())
    })?;
    let from = source.page.doc.rel.as_str();
    for (names, unread) in [(undated, false), (unread, true)] {
        if !names.is_empty() {
            let names: Vec<String> = names.into_iter().collect();
            let said = undated_said(from, &names, unread);
            b.hold(block(said.len()))?;
            made.warnings.push(Warning::Plain(said));
        }
    }
    Ok(())
}

/// A text under `name`
fn field<'a>(record: &'a Object, name: &str) -> &'a str {
    match record.get(name) {
        Some(Value::Str(s)) => s,
        _ => "",
    }
}

/// Says whose a record keyed by its own id is, where the export names the clinic
fn whose(record: &mut Object, named: Option<&str>, b: &mut Budget) -> Result<(), Stop> {
    let Some(named) = named else {
        return Ok(());
    };
    if field(record, "key").contains(":h:") {
        return Ok(());
    }
    b.cells(named.len() / 64)?;
    let ver = Value::Object(object(vec![("source", text(named))]));
    b.hold(heap(&ver) + RESULT_BYTES)?;
    record.insert(Key::from("ver"), ver);
    Ok(())
}

type Coded = (Vec<Object>, Vec<Object>);

/// Allergies, vaccines and family history, read as a C-CDA's are where their sections have entries, and the note on the
/// sections that aren't read. Gives the allergies and the family history.
fn coded(source: &Source, made: &mut Made, b: &mut Budget) -> Result<Coded, Stop> {
    let page = source.page;
    let mut out = Out::default();
    allergies(page, &mut out, source.a, b)?;
    immunizations(page, &mut out, b)?;
    family(page, &mut out, b)?;
    made.seen.append(&mut out.notes.impossible);
    let mut read = vec![Section::Results];
    read.extend((!out.problems.is_empty()).then_some(Section::Allergies));
    read.extend((!out.events.is_empty()).then_some(Section::Immunizations));
    read.extend((!out.family.is_empty()).then_some(Section::Family));
    for record in out.problems.iter_mut().chain(out.family.iter_mut()) {
        whose(record, source.named, b)?;
    }
    for event in std::mem::take(&mut out.events) {
        // what `out` counted for it is let go of with it
        let counted = Value::Object(event);
        b.release(heap(&counted) + RESULT_BYTES);
        let Value::Object(mut event) = counted else {
            continue;
        };
        whose(&mut event, source.named, b)?;
        let old = match event.get("id") {
            Some(Value::Int(Int::Small(id))) => usize::try_from(*id).ok(),
            _ => None,
        };
        let detail = old.and_then(|id| out.details.remove(&id));
        let ver = event.get("ver").cloned().unwrap_or(Value::Null);
        made.events.add(
            Event {
                t: field(&event, "t"),
                kind: "immunization",
                title: field(&event, "title"),
                sub: field(&event, "sub"),
                detail,
                key: field(&event, "key").to_owned(),
                extra: vec![("ver", ver)],
            },
            b,
        )?;
    }
    sections(source, made, &read, b)?;
    Ok((out.problems, out.family))
}

/// The sections that aren't read, said
fn sections(
    source: &Source,
    made: &mut Made,
    read: &[Section],
    b: &mut Budget,
) -> Result<(), Stop> {
    let page = source.page;
    let mut unread = unread_sections(page, read, b)?;
    unread.retain(|title, _| !TABLES.contains(&pycompat::text::upper(title).as_str()));
    // a section of weights alone is read, whatever its title
    for section in page.root.iter().filter(|el| named(*el, "section")) {
        let weighs = |code: crate::read::xml::Element| code.attr("code") == Some(WEIGHT_LOINC);
        let observed = kids(section, "entry")
            .flat_map(|e| kids(e, "observation"))
            .chain(
                kids(section, "entry")
                    .flat_map(|e| kids(e, "organizer"))
                    .flat_map(|o| kids(o, "component"))
                    .flat_map(|c| kids(c, "observation")),
            );
        if observed.flat_map(|o| kids(o, "code")).any(weighs) {
            let title = match first(section, &["title"]) {
                Some(title) => words(title, b)?,
                None => String::new(),
            };
            unread.shift_remove(start(&title, 60));
        }
    }
    if !unread.is_empty() {
        made.warnings.push(Warning::Plain(format!(
            "The export's sections Sanguity doesn't read were left out: {}. Add what you need from them by hand.",
            sections_said(&unread)
        )));
    }
    Ok(())
}

/// The problems of the PROBLEMS table, and the allergies after them
fn problems(
    source: &Source,
    made: &mut Made,
    chart: &mut Chart,
    coded: Vec<Object>,
    b: &mut Budget,
) -> Result<(), Stop> {
    let org = source.org;
    let mut had = HashSet::new();
    let wanted = ["Status", "Problem", "Problem Type", "Date Observed"];
    table(source.page, "PROBLEMS", wanted, b, &mut |cells, b| {
        let [status, problem, kind, observed] = cells;
        if in_error(status.as_deref()) {
            return Ok(());
        }
        let day = day_of(observed.as_deref(), &mut made.seen, b)?;
        let fields = [
            Some("problem"),
            problem.as_deref(),
            kind.as_deref(),
            observed.as_deref(),
            status.as_deref(),
        ];
        let key = hash_b(
            "carespace",
            &fields.map(|f| f.map_or(Field::Null, Field::Text)),
        );
        if had.contains(&key) {
            made.events.repeated += 1;
            return Ok(());
        }
        b.hold(block(key.len()) + RESULT_BYTES)?;
        had.insert(key.clone());
        b.cells(org.len() / 64)?;
        let record = object(vec![
            ("name", given(problem.as_deref())),
            ("type", given(kind.as_deref())),
            ("date", given(day.as_deref())),
            ("status", given(status.as_deref())),
            ("src", text(org)),
            ("key", Value::Str(key)),
        ]);
        chart.problems.push(held(record, b)?);
        Ok(())
    })?;
    chart.problems.extend(coded.into_iter().map(Value::Object));
    Ok(())
}

/// The number a vital sign's cell starts with, and what follows it as its unit
fn measured(value: &str) -> Option<(&str, &str)> {
    let space = |at: usize| {
        let rest = value.get(at..).unwrap_or_default();
        value.len() - rest.trim_start_matches(is_space).len()
    };
    let begins = space(0);
    let ends = number_at(value, begins)?;
    let number = value.get(begins..ends)?;
    let after = value.get(space(ends)..)?;
    let mut unit = 0;
    if let Some(rest) = after.strip_prefix("deg") {
        let rest = rest.strip_prefix("rees").unwrap_or(rest);
        unit = after.len() - rest.trim_start_matches(is_space).len();
    }
    let rest = after.get(unit..)?;
    let stops = |c: char| is_space(c) || decimal(c).is_some() || "(),;".contains(c);
    unit += rest.find(stops).unwrap_or(rest.len());
    Some((number, after.get(..unit)?))
}

/// The readings of the VITAL SIGNS table
fn vitals(
    source: &Source,
    made: &mut Made,
    charts: &mut Charts,
    chart: &mut Chart,
    odd: &mut OddUnits,
    b: &mut Budget,
) -> Result<(), Stop> {
    let (org, tag) = (source.org, source.tag);
    let wanted = ["Observation", "Date Recorded", "Value"];
    table(source.page, "VITAL SIGNS", wanted, b, &mut |cells, b| {
        let [observation, recorded, value] = cells;
        let observation = lower(&observation.unwrap_or_default());
        let day = day_of(recorded.as_deref(), &mut made.seen, b)?;
        let value = value.unwrap_or_default();
        b.cells((observation.len() + value.len()) / 64)?;
        let found = measured(&value);
        let sign = VITALS.iter().find(|(s, ..)| observation.starts_with(s));
        let (number, unit) = found.unwrap_or_default();
        let x = found.and_then(|_| number_text(number, DecimalComma::Unknown));
        let (Some(day), Some(mut x), Some(&(_, name, kept_in))) = (day, x, sign) else {
            return Ok(());
        };
        if !unit.is_empty() && (name == "Weight" || name == "Temperature") {
            // with no unit: in pounds or Fahrenheit, as the series is
            let converted = if name == "Weight" {
                pounds(Some(x.value), unit).map(|value| Number {
                    value,
                    whole: false,
                })
            } else {
                fahrenheit(Some(x), unit)
            };
            let Some(converted) = converted else {
                let what = if name == "Weight" {
                    "weight"
                } else {
                    "temperature"
                };
                return odd.add(what, unit, &day, x.value, b);
            };
            if converted.value != x.value {
                x = Number {
                    value: round_to(converted.value, 1),
                    whole: false,
                };
            }
        }
        let t = noon(&day, &mut made.seen);
        if name == "Weight" {
            return chart.weigh(&t, held_as(x), org, b);
        }
        if name == "Height" && lower(unit) == "cm" {
            x = Number {
                value: round_to(x.value / 2.54, 1),
                whole: false,
            };
        }
        b.cells(tag.len() / 64)?;
        let point = vec![
            text(&t),
            held_as(x),
            Value::Null,
            Value::Null,
            text(""),
            text(&value),
            text(tag),
        ];
        let reading = Reading {
            t,
            value: held_as(x),
            x: x.value,
            point,
        };
        charts.vital(name, kept_in, reading, b)
    })
}
