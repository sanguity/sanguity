//! Which importer reads an upload, and its answer checked

use std::collections::{BTreeMap, BTreeSet, HashSet};
use std::fmt;

use pycompat::date::Date;
use pycompat::json::{Value, truthy};
use pycompat::text::first;

use super::check::{beyond, check, check_data};
use super::csv::mapper::{self, Guess, Sniffed};
use super::own::OwnRefusal;
use super::pdf_labs;
use super::unread::{self, Around, Reading, unread_said};
use super::{
    Ask, Budget, Choice, Column, Columns, Data, Files, IMPORTERS, Importer, Read, Refusal, Rel,
    Scan, Stop, Warning, people,
};
use crate::Edition;
use crate::watch::ecg::{MAX_UPLOAD_PACKED, MAX_UPLOAD_SAMPLES};

mod answer;
mod refusal;
mod waves;

pub use answer::{Answer, Done, Left, PhoneLeft, Problem, UsedMap};
pub use refusal::RegistryRefusal;

/// A best score below this means no importer matched
pub const THRESHOLD: f64 = 0.2;

/// What a read of an upload is given that is the registry's and no one importer's. The caller fills it from the job and
/// the profile; the registry hands the picked importer what is its own in an [`Ask`](super::Ask).
#[derive(Clone, Default)]
pub struct Given {
    /// By a payments format's name (`Flags::chooses`): the review's choice, or the one remembered from before
    pub choose: BTreeMap<String, Choice>,
    /// By importer: the lab names the profile's remembered choices keep as reported
    pub reported: BTreeMap<String, BTreeSet<String>>,
    /// By file: the zip it was unpacked from
    pub zips: BTreeMap<Rel, Rel>,
    /// Files already offered to be kept as documents
    pub offered: BTreeSet<Rel>,
    /// The columns of the spreadsheets are to be matched again
    pub match_again: bool,
    /// When each remembered column layout ([`Ask::saved`](super::Ask::saved)) was made, by its id
    pub created: BTreeMap<i64, String>,
}

/// Counts, no names
impl fmt::Debug for Given {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("Given")
            .field("choose", &self.choose.len())
            .field("reported", &self.reported.len())
            .field("zips", &self.zips.len())
            .field("offered", &self.offered.len())
            .field("match_again", &self.match_again)
            .finish()
    }
}

/// An importer and how sure it is
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Match {
    pub name: &'static str,
    pub score: f64,
}

const CHOSE_NOTHING: &str = "it returned payments before anything was chosen";
const SCAN_SHAPE: &str = "The scan's rows weren't in the expected shape.";

/// How sure an importer is, from 0 to 1. One that refuses what it looks at is not sure at all; one whose look runs
/// out of budget says so, as it isn't known how sure it would be.
pub(in crate::import) fn detected(
    importer: &Importer,
    files: &Files,
    a: &Ask,
    b: &mut Budget,
) -> Result<f64, Stop> {
    match (importer.detect)(files, a, b) {
        Ok(score) => Ok(score.clamp(0.0, 1.0)),
        Err(stop @ (Stop::Unreadable | Stop::Refused(Refusal::OverLimit))) => Err(stop),
        Err(Stop::Refused(_)) => Ok(0.0),
    }
}

/// Every importer and how sure it is, best first, ties in the order of their names. Each looks with a budget of its own,
/// so that none finds less for what another did, and `b` is charged for all of it. Where one runs out and none of the
/// others matches, that is the answer.
fn ranked(files: &Files, a: &Ask, b: &mut Budget) -> Result<Vec<(f64, &'static Importer)>, Stop> {
    let count = files.iter().count();
    let mut out = Vec::new();
    let mut ran_out = false;
    for importer in IMPORTERS {
        let mut own = Budget::new(b.limits());
        let score = match detected(importer, files, a, &mut own) {
            Err(Stop::Refused(Refusal::OverLimit)) => {
                ran_out = true;
                0.0
            }
            score => score?,
        };
        b.charge(&own, count)?;
        out.push((score, importer));
    }
    if ran_out && out.iter().all(|(score, _)| *score < THRESHOLD) {
        return Err(Refusal::OverLimit.into());
    }
    out.sort_by(|x, y| y.0.total_cmp(&x.0).then(x.1.name.cmp(y.1.name)));
    Ok(out)
}

/// Every importer and how sure it is of these files, best first, ties in the order of their names
pub fn scores(files: &Files, a: &Ask, b: &mut Budget) -> Result<Vec<Match>, Stop> {
    let ranked = ranked(files, a, b)?.into_iter();
    Ok(ranked
        .map(|(score, i)| Match {
            name: i.name,
            score,
        })
        .collect())
}

/// The importer to read with, its score and those that tie with it; none where none matched
fn picked(files: &Files, a: &Ask, b: &mut Budget) -> Result<Vec<(f64, &'static Importer)>, Stop> {
    let mut ranked = ranked(files, a, b)?;
    let Some(&(best, _)) = ranked.first() else {
        return Ok(ranked);
    };
    if best < THRESHOLD {
        return Ok(Vec::new());
    }
    ranked.retain(|(score, _)| *score >= best);
    if ranked.len() < 2 {
        return Ok(ranked);
    }
    // an importer whose own export holds what another matched wins over it
    let Some(&(_, mine)) = ranked.iter().find(|(_, i)| i.own.is_some()) else {
        return Ok(ranked);
    };
    let (Some(own), Some(reads)) = (mine.own, mine.reads) else {
        return Ok(ranked);
    };
    let count = files.iter().count();
    let mut work = Budget::new(b.limits());
    if !own(files, a, &mut work)? {
        b.charge(&work, count)?;
        return Ok(ranked);
    }
    let held: BTreeSet<Rel> = reads(files, a, &mut work)?.into_iter().collect();
    b.charge(&work, count)?;
    let rest = files.that(|rel, _| !held.contains(rel));
    let mut out = Vec::new();
    for (score, importer) in ranked {
        let stays = if importer.name == mine.name {
            true
        } else if rest.iter().next().is_none() {
            false
        } else {
            let mut work = Budget::new(b.limits());
            let again = detected(importer, &rest, a, &mut work)?;
            b.charge(&work, count)?;
            again >= best
        };
        if stays {
            out.push((score, importer));
        }
    }
    Ok(out)
}

/// The importer for these files, and after it those as sure as it is; none where no importer matched
pub fn find(files: &Files, a: &Ask, b: &mut Budget) -> Result<Vec<Match>, Stop> {
    let picked = picked(files, a, b)?.into_iter();
    Ok(picked
        .map(|(score, i)| Match {
            name: i.name,
            score,
        })
        .collect())
}

/// What the picked importer is told: what of the caller's is its own, and nothing of another's
fn told(importer: &Importer, a: &Ask, given: &Given) -> Ask {
    let flags = importer.flags;
    let mut out = a.clone();
    out.cycle = a.cycle && flags.reads_cycle;
    out.scan = out.scan.filter(|_| flags.reads_scan);
    out.money_out = out.money_out.filter(|_| flags.money_out);
    if importer.name != "csv" {
        out.columns = Columns::Known;
        out.header_rows.clear();
    }
    if !flags.asks_dates {
        out.dates.clear();
        out.prefer = None;
    }
    // a first read of a spreadsheet of payments keeps every row, and its review offers to choose
    out.choose = flags.chooses.and_then(|format| {
        let every = || Choice::new(Value::Object(Default::default()));
        given
            .choose
            .get(format)
            .cloned()
            .or_else(|| flags.all_first.then(every))
    });
    if flags.chooses.is_none() {
        out.hints.clear();
    }
    out.account_key = out
        .account_key
        .filter(|_| flags.chooses.is_some() && flags.account_lookups);
    let reported = given.reported.get(importer.name).cloned();
    out.names = out.names.as_reported(reported.unwrap_or_default());
    out
}

/// How the columns of an upload no importer recognised go on
enum Matching {
    /// Every header row is remembered: the spreadsheet importer reads with them
    Read(Box<Ask>, BTreeMap<Rel, UsedMap>),
    Ask(Answer),
}

/// A remembered layout as the answer gives it
fn used(id: i64, a: &Ask, given: &Given) -> Option<UsedMap> {
    let layout = a.saved.iter().rev().find(|l| l.id == id)?;
    let columns = layout
        .columns
        .iter()
        .filter_map(|(field, column)| match column {
            Column::At(at) => Some((*at, field.name())),
            Column::Named(_) => None,
        });
    Some(UsedMap {
        id,
        headers: layout.headers.clone(),
        columns: columns.collect(),
        created: given.created.get(&id).cloned(),
    })
}

/// The columns of spreadsheets no importer recognises: remembered ones, or asked for
fn matching(
    mut sniffed: Vec<(Rel, Sniffed)>,
    a: &Ask,
    given: &Given,
    b: &mut Budget,
    found: &mut dyn FnMut(&'static str),
) -> Result<Matching, Stop> {
    let matched = match mapper::match_layouts(&sniffed, &a.saved) {
        Ok(matched) => matched,
        Err(refusal) => {
            found("csv");
            return Err(refusal.into());
        }
    };
    let layouts: BTreeMap<i64, &super::SavedLayout> = a.saved.iter().map(|l| (l.id, l)).collect();
    if matched.len() == sniffed.len() {
        let mut columns = BTreeMap::new();
        let mut maps = BTreeMap::new();
        for (first, entry) in &sniffed {
            let Some(layout) = matched.get(first).and_then(|id| layouts.get(id)) else {
                continue;
            };
            b.cells(entry.files.len().saturating_mul(layout.columns.len() + 1))?;
            for (rel, _) in &entry.files {
                columns.insert(rel.clone(), layout.columns.clone());
            }
            if let Some(map) = used(layout.id, a, given) {
                maps.insert(first.clone(), map);
            }
        }
        let mut out = a.clone();
        out.header_rows = mapper::header_rows(&sniffed);
        out.columns = Columns::PerFile(columns);
        return Ok(Matching::Read(Box::new(out), maps));
    }
    for (first, entry) in &mut sniffed {
        let Some(layout) = matched.get(first).and_then(|id| layouts.get(id)) else {
            continue;
        };
        let guesses = layout
            .columns
            .iter()
            .filter_map(|(field, column)| match column {
                Column::At(at) => Some(Guess {
                    column: *at,
                    field: *field,
                    guessed: false,
                }),
                Column::Named(_) => None,
            });
        entry.guesses = guesses.collect();
    }
    found("csv");
    Ok(Matching::Ask(Answer::Columns { sniffed, matched }))
}

/// Whether the read keeps payments although nothing was chosen
fn kept_unchosen(data: &Data) -> bool {
    let Data::Value(Value::Object(data)) = data else {
        return false;
    };
    let Some(Value::Object(part)) = data.get("outOfPocket") else {
        return false;
    };
    part.get("payments").is_some_and(truthy)
}

/// The sentences for what is wrong with the records, if anything is
fn problems(
    importer: &Importer,
    read: &Read,
    files: &Files,
    a: &Ask,
    b: &mut Budget,
) -> Result<Vec<Problem>, Stop> {
    // a lab spreadsheet builds its own parts: only where the quick look finds something is the tree made whole
    let whole;
    let data = match &read.data {
        Data::Value(data) => data,
        Data::Labs(labs) => {
            if check(read).is_empty() {
                return Ok(Vec::new());
            }
            whole = labs.node().into_value();
            &whole
        }
    };
    let count = files.iter().count();
    b.cells(count)?;
    let names: HashSet<&str> = files.iter().map(|(rel, _)| rel.as_str()).collect();
    check_data(data, Some(&names), importer.flags.imports, a.edition, b)
}

/// An upload read with the importer `chosen`, or with the one [`find`] picks. `found` is told which importer it is
/// before that reads the files.
pub fn read(
    files: &Files,
    chosen: Option<&str>,
    given: &Given,
    a: &Ask,
    b: &mut Budget,
    found: &mut dyn FnMut(&'static str),
) -> Result<Answer, Stop> {
    let csv = || IMPORTERS.iter().find(|i| i.name == "csv");
    if given.match_again {
        found("csv");
        let Some(sniffed) = mapper::sniff(files, a.edition, b)? else {
            let why = match csv().and_then(|c| c.refusal) {
                Some(refusal) => refusal(files, a, b)?,
                None => None,
            };
            return Err(why
                .unwrap_or(Refusal::Registry(RegistryRefusal::CantMatch))
                .into());
        };
        return Ok(Answer::Columns {
            sniffed,
            matched: BTreeMap::new(),
        });
    }
    let mut tied = Vec::new();
    let mut maps = BTreeMap::new();
    let mut matched = None;
    let importer = match chosen.filter(|name| !name.is_empty()) {
        Some(name) => IMPORTERS.iter().find(|i| i.name == name).ok_or_else(|| {
            Refusal::Registry(RegistryRefusal::NoImporter {
                name: name.to_owned(),
            })
        })?,
        None => {
            let mut best = picked(files, a, b)?.into_iter().map(|(_, i)| i);
            if let Some(importer) = best.next() {
                tied = best.map(|i| i.name).collect();
                importer
            } else if let Some(sniffed) = mapper::sniff(files, a.edition, b)? {
                match matching(sniffed, a, given, b, found)? {
                    Matching::Ask(answer) => return Ok(answer),
                    Matching::Read(with, used) => {
                        matched = Some(*with);
                        maps = used;
                        let Some(csv) = csv() else {
                            return Ok(Answer::Unknown);
                        };
                        csv
                    }
                }
            } else if a.edition == Edition::Phone && pdf_labs::any_known(files, a, usize::MAX, b)? {
                // beside pictures, or what isn't read: those are said to be left
                &pdf_labs::IMPORTER
            } else {
                for importer in IMPORTERS {
                    let Some(refusal) = importer.refusal else {
                        continue;
                    };
                    if let Some(why) = refusal(files, a, b)? {
                        found(importer.name);
                        return Err(why.into());
                    }
                }
                return Ok(Answer::Unknown);
            }
        }
    };
    found(importer.name);
    let a = matched.as_ref().unwrap_or(a);
    let own = told(importer, a, given);
    // the files whose columns were matched
    let done: BTreeSet<Rel> = match &own.columns {
        Columns::PerFile(of) => of.keys().cloned().collect(),
        _ => BTreeSet::new(),
    };
    let mut around = Around {
        zips: &given.zips,
        done: &done,
        offered: &given.offered,
        refused: &BTreeSet::new(),
    };
    // (phone) the lab reports of an upload that holds other files too are read by themselves
    let reports = (a.edition == Edition::Phone && importer.name == pdf_labs::IMPORTER.name)
        .then(|| pdf_labs::alone(files));
    let parsed = reports.as_ref().unwrap_or(files);
    let mut read = match (importer.parse)(parsed, &own, b) {
        Ok(read) => read,
        Err(Stop::Refused(Refusal::Own(OwnRefusal::Unfit { problems }))) => {
            return Ok(Answer::Problems {
                importer: importer.name,
                problems: problems.into_iter().map(Problem).collect(),
            });
        }
        Err(Stop::Refused(first)) => {
            // a failed read names the others too
            let mut missed = done.clone();
            if let Some(reports) = reports.as_ref()
                && reports.iter().count() < files.iter().count()
            {
                missed.extend(reports.iter().map(|(rel, _)| rel.clone()));
            }
            around.done = &missed;
            let (things, unchecked) = unread::unread(files, importer, &around, a, b)?;
            let things: Vec<_> = things
                .into_iter()
                .filter(|t| !t.told)
                .map(|t| (t.name, t.how))
                .collect();
            let after = unread_said(&things, !unchecked.is_empty());
            return Err(if after.is_empty() {
                first.into()
            } else {
                Refusal::Followed {
                    first: Box::new(first),
                    after,
                }
                .into()
            });
        }
        Err(Stop::Unreadable) => return Err(Stop::Unreadable),
    };
    let wrong = |problems| {
        Ok(Answer::Problems {
            importer: importer.name,
            problems,
        })
    };
    if importer.flags.reads_scan && !read.scan.as_ref().is_some_and(Scan::listed) {
        return wrong(vec![Problem(SCAN_SHAPE.to_owned())]);
    }
    let problems = problems(importer, &read, files, a, b)?;
    if importer.flags.chooses.is_some() && own.choose.is_none() && kept_unchosen(&read.data) {
        return wrong(vec![Problem(CHOSE_NOTHING.to_owned())]);
    }
    if !problems.is_empty() {
        return wrong(problems);
    }
    if beyond(importer, &read.data) {
        return Err(Refusal::Registry(RegistryRefusal::Beyond).into());
    }
    let waves = std::mem::take(&mut read.waves);
    let waves = waves::pack_waves(
        &mut read.data,
        waves,
        MAX_UPLOAD_SAMPLES,
        MAX_UPLOAD_PACKED,
        b,
    )?;
    let refused: BTreeSet<Rel> = read
        .warnings
        .iter()
        .filter_map(|w| match w {
            Warning::NotRead {
                file, why: true, ..
            } => Some(file.clone()),
            _ => None,
        })
        .collect();
    let warnings = std::mem::take(&mut read.warnings);
    let (things, unchecked, phone, warnings, shown) = match a.edition {
        Edition::Phone => {
            let reading = Reading {
                took: &read.took,
                notes: &read.notes,
                data: &read.data,
            };
            let (things, phone, kept) =
                unread::left_by(files, importer, &reading, warnings, &given.zips, a, b)?;
            (things, Vec::new(), Some(phone), kept, Vec::new())
        }
        Edition::Server => {
            around.refused = &refused;
            let (things, unchecked) = unread::unread(files, importer, &around, a, b)?;
            let (things, kept, shown) = unread::noted(importer, things, warnings);
            (things, unchecked, None, kept, shown)
        }
    };
    let shown: HashSet<&String> = shown.iter().collect();
    let check = warnings
        .iter()
        .filter_map(|w| match w {
            Warning::Check(text) => Some(text.clone()),
            Warning::Plain(text)
            | Warning::NotRead { text, .. }
            | Warning::LeftOut { text, .. } => shown.contains(text).then(|| text.clone()),
        })
        .collect();
    let flags = importer.flags;
    Ok(Answer::Read(Box::new(Done {
        importer: importer.name,
        tied,
        cycle: own.cycle,
        withdrawn: read.withdrawn,
        unread: things,
        unchecked,
        phone,
        warnings,
        dates: if flags.asks_dates {
            read.dates
        } else {
            Vec::new()
        },
        signs: read.signs.filter(|_| flags.money_out),
        people: people::distinct(read.notes.whose),
        check,
        choices: read.choices.filter(|_| flags.chooses.is_some()),
        choice: read.choice.filter(|_| flags.chooses.is_some()),
        scan: read.scan.filter(|_| flags.reads_scan),
        csv_map_used: maps,
        waves,
        data: read.data,
    })))
}

/// The day of a lab result, where it has one after `after`
fn late<'a>(point: &'a Value, after: &str) -> Option<&'a str> {
    let Value::Array(point) = point else {
        return None;
    };
    let Some(Value::Str(when)) = point.first() else {
        return None;
    };
    let day = first(when, 10);
    (day > after).then_some(day)
}

/// The review's note on lab results dated after the day after `today`
pub fn ahead_of_today(data: &Data, today: Date) -> Option<String> {
    let after = Date::from_ordinal(today.ordinal() + 1)
        .unwrap_or(today)
        .isoformat();
    let mut count = 0_usize;
    let mut days = BTreeSet::new();
    // a series and a point at a time: the whole of them as one tree takes several times their memory
    for (_, series) in data.node().entries().filter(|(part, _)| part == "labs") {
        series.each_item(|one| {
            for (_, points) in one
                .entries()
                .filter(|(name, _)| name == "pts" || name == "txt")
            {
                points.each_item(|point| {
                    if let Some(day) = late(&point.into_value(), &after) {
                        count += 1;
                        if !days.contains(day) {
                            days.insert(day.to_owned());
                        }
                    }
                });
            }
        });
    }
    if count == 0 {
        return None;
    }
    let some: Vec<&str> = days.iter().take(3).map(String::as_str).collect();
    let more = if days.len() > 3 { ", …" } else { "" };
    let (results, dates, they) = if count == 1 {
        (" is", "that date is", "it")
    } else {
        ("s are", "those dates are", "they")
    };
    Some(format!(
        "{count} lab result{results} dated after today ({}{more}). If {dates} a typo, cancel and correct the file: \
         saved, {they} would be shown as dated ahead of today.",
        some.join(", ")
    ))
}

#[cfg(test)]
#[path = "../../tests/unit/registry_told.rs"]
mod tests;
