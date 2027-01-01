//! The MyChart importer: each export of the upload into one set of records

use std::collections::BTreeSet;

use pycompat::json::{Key, Object, Value};

use super::EpicRefusal;
use super::out::{Out, Record, hkey, record};
use super::read::{self, Loaded, Parts, Upload, over, said, shape};
use super::results::Source;
use super::visits::{self, Notes};

use crate::import::ccda::{self, Section};
use crate::import::clinical::{self, units_not_known};
use crate::import::shared::{LeftOut, not_finite_left_out};
use crate::import::{
    Ask, Budget, Data, Exports, Files, Flags, Importer, Read, Refusal, Rel, Stop, Warning,
};
use crate::keys::source::Field;
use crate::labs::days::impossible_said;

pub const IMPORTER: Importer = Importer {
    name: "epic-mychart",
    label: "Epic MyChart export",
    detect,
    parse,
    reads: Some(reads),
    refusal: None,
    own: None,
    exports: Some(exports),
    flags: Flags::NONE,
    brings: Some(&[
        "source",
        "upcoming",
        "problems",
        "milestones",
        "clinicWeights",
        "outOfPocket",
        "familyHistory",
    ]),
    kinds: None,
};

/// The sections of a visit record read; with the export's own results, its results aren't named as unread
const LISTS: [Section; 6] = [
    Section::Vitals,
    Section::Meds,
    Section::Problems,
    Section::Allergies,
    Section::Immunizations,
    Section::Family,
];

/// 0.0 where the upload isn't this importer's
fn detect(files: &Files, a: &Ask, b: &mut Budget) -> Result<f64, Stop> {
    read::detect(files, a, b)
}

/// The files parse reads
fn reads(files: &Files, _a: &Ask, b: &mut Budget) -> Result<Vec<Rel>, Stop> {
    let all: BTreeSet<Rel> = read::files_of(files, b)?.into_values().flatten().collect();
    Ok(all.into_iter().collect())
}

/// Each export in the upload: its folder and its files
fn exports(files: &Files, _a: &Ask, b: &mut Budget) -> Result<Exports, Stop> {
    let of = read::files_of(files, b)?;
    Ok(of
        .into_iter()
        .map(|(root, files)| (root, files.into_iter().collect()))
        .collect())
}

/// The export whose visit records are read
struct Of<'a> {
    folder: &'a str,
    root: &'a str,
    org: &'a str,
    tag: Option<&'a str>,
    has_results: bool,
}

impl Out<'_> {
    /// A JSON file of the export, none where what it holds can't be read, which is noted
    fn json(
        &mut self,
        upload: &Upload,
        rel: &Rel,
        b: &mut Budget,
    ) -> Result<Option<read::Json>, Stop> {
        let file = upload.get(rel).ok_or(Stop::Unreadable)?;
        match read::load(rel, file, self.ask, b)? {
            Loaded::Object(json, left_out) => {
                self.not_finite = self.not_finite.saturating_add(left_out);
                b.hold(2 * rel.len() + size_of::<Rel>())?;
                self.took.insert(rel.clone());
                Ok(Some(json))
            }
            Loaded::Not(said, left_out) => {
                self.not_finite = self.not_finite.saturating_add(left_out);
                self.unread_file(said, rel, b)?;
                Ok(None)
            }
        }
    }

    /// The export's list of visits: a stay for each admission with both its days
    fn admissions(&mut self, adm: &Object, org: &str, b: &mut Budget) -> Result<(), Stop> {
        for x in over(adm.get("admissions"))? {
            let Value::Object(x) = x.as_ref() else {
                continue;
            };
            let (Some(admit), Some(discharge)) = (said(x.get("admit")), said(x.get("discharge")))
            else {
                continue;
            };
            let (Value::Str(admit), Value::Str(discharge)) = (admit, discharge) else {
                return Err(shape());
            };
            let (place, none) = match x.get("where") {
                None => ("", false),
                Some(Value::Str(place)) => (place.as_str(), false),
                Some(Value::Null) => ("None", true),
                Some(_) => return Err(shape()),
            };
            // the organisation is copied into each stay, one already there too
            b.cells(1 + org.len() / 64)?;
            let mut stay = clinical::stay(admit, discharge, place, org, "Visit list", None)
                .map_err(|_| Refusal::Epic(EpicRefusal::Date))?;
            if none {
                stay.detail.insert(Key::from("where"), Value::Null);
            }
            let place = if none { "" } else { place };
            let day = pycompat::text::first(admit, 10);
            let key = hkey(&[day, "stay", place, org].map(Field::Text));
            self.add(
                Record {
                    t: &stay.t,
                    kind: "stay",
                    title: &stay.title,
                    sub: Value::Str(stay.sub),
                    detail: Some(stay.detail),
                    end: Some(&stay.end),
                    key,
                    extra: Vec::new(),
                },
                b,
            )?;
        }
        Ok(())
    }

    /// The records of the export in the folder `root`
    fn export(
        &mut self,
        upload: &Upload,
        root: &str,
        parts: &Parts,
        b: &mut Budget,
    ) -> Result<(), Stop> {
        // the visit records' notes go here, before this export's others
        let mark = self.warnings.len();
        let folder = format!("{root}visit-records/");
        let a = self.ask;
        let org = match &a.org {
            Some(org) => org.clone(),
            None => visits::organisation(upload, &folder, a, b)?,
        };
        let tag = match &a.tag {
            None => Some(org.as_str()),
            Some(tag) => Some(tag.as_str()),
        }
        .filter(|tag| !tag.is_empty());
        let admissions = format!("{root}admissions.json");
        let listed = upload.get(&admissions).is_some();

        if let Some(rel) = parts.results
            && let Some(json) = self.json(upload, rel, b)?
        {
            let source = Source {
                rel,
                org: &org,
                tag,
                infer_stays: !listed,
            };
            self.results(&json.object, &source, b)?;
            json.done(b);
        }
        if listed && let Some(json) = self.json(upload, &admissions, b)? {
            self.admissions(&json.object, &org, b)?;
            json.done(b);
        }
        if let Some(rel) = parts.messages {
            let messages = self.json(upload, rel, b)?;
            let long = match parts.long {
                Some(rel) => self.json(upload, rel, b)?,
                None => None,
            };
            if let Some(json) = messages {
                self.messages(&json.object, long.as_ref().map(|l| &l.object), &org, b)?;
                json.done(b);
            }
            if let Some(json) = long {
                json.done(b);
            }
        }
        if let Some(rel) = parts.letters
            && let Some(json) = self.json(upload, rel, b)?
        {
            self.letters(&json.object, b)?;
            json.done(b);
        }
        self.documents(upload, root, &org, b)?;
        let of = Of {
            folder: &folder,
            root,
            org: &org,
            tag,
            has_results: parts.results.is_some(),
        };
        self.visit_records(upload, &of, mark, b)
    }

    fn visit_records(
        &mut self,
        upload: &Upload,
        of: &Of,
        mark: usize,
        b: &mut Budget,
    ) -> Result<(), Stop> {
        let mut known = LISTS.to_vec();
        if of.has_results {
            known.push(Section::Results);
        }
        let mut warnings = Vec::new();
        let mut left = std::mem::take(&mut self.left);
        let mut notes = Notes {
            edition: self.ask.edition,
            left: &mut left,
            warnings: &mut warnings,
        };
        let done = visits::documents(
            upload,
            of.folder,
            &mut notes,
            b,
            &mut |rel, name, raw, notes, b| {
                if !visits::is_record(raw) {
                    return Ok(());
                }
                b.copies_done();
                let doc = match ccda::load(&name.to_owned(), raw, self.ask, b) {
                    Ok(doc) => doc,
                    Err(Stop::Refused(why @ Refusal::Ccda(_))) => {
                        return notes.unread_record(why.said(self.ask.edition), name, b);
                    }
                    Err(stop) => return Err(stop),
                };
                if !self.took.contains(rel) {
                    b.hold(2 * rel.len() + size_of::<Rel>())?;
                    self.took.insert(rel.clone());
                }
                let held = doc.tree.held();
                let done = self.visit_record(doc, of, &known, b);
                b.release(held);
                done
            },
        );
        self.left = left;
        self.warnings.splice(mark..mark, warnings);
        done
    }

    /// The records of one visit record
    fn visit_record(
        &mut self,
        mut doc: ccda::Doc,
        of: &Of,
        known: &[Section],
        b: &mut Budget,
    ) -> Result<(), Stop> {
        // named by the caller: the visit records' stays and visits use it too
        if self.ask.org.is_some() {
            doc.name_as(of.org);
        }
        if let Some(person) = &doc.whose {
            b.hold(2 * size_of_val(person))?;
            self.notes.whose.push(person.clone());
        }
        // its folder, where no record of the export names a health system
        let unnamed = if of.org.is_empty() { of.root } else { of.org };
        self.keep_lists(&doc, unnamed, b)?;
        let Some(page) = doc.page() else {
            return Ok(());
        };
        let unread = ccda::unread_sections(&page, known, b)?;
        for (title, n) in unread {
            if !self.unread.contains_key(&title) {
                b.hold(2 * title.len() + size_of::<(String, usize)>())?;
            }
            *self.unread.entry(title).or_insert(0) += n;
        }
        let named = if doc.org.is_empty() { of.org } else { &doc.org };
        self.weigh(&page, named, b)?;
        self.vital_signs(&page, of.tag, b)?;
        self.visit_of(&page, b)?;
        page.release(b);
        Ok(())
    }
}

/// The words of a note, as the refusal of an upload with nothing else says them
fn words(warning: &Warning) -> &str {
    match warning {
        Warning::Plain(text)
        | Warning::Check(text)
        | Warning::NotRead { text, .. }
        | Warning::LeftOut { text, .. } => text,
    }
}

/// A note that a file of a kind past the first wasn't read
fn second_file(rel: &str, several: bool) -> String {
    let name = if several {
        rel
    } else {
        rel.rsplit('/').next().unwrap_or(rel)
    };
    let name = name.replace(['\u{201c}', '\u{201d}'], "\"");
    let shown = match name.char_indices().rev().nth(78) {
        Some((from, _)) if name.chars().nth(80).is_some() => {
            format!("\u{2026}{}", name.get(from..).unwrap_or_default())
        }
        _ => name,
    };
    format!(
        "Not read in this import: \u{201c}{shown}\u{201d}. Sanguity reads one file of this kind from an export."
    )
}

fn parse(files: &Files, a: &Ask, b: &mut Budget) -> Result<Read, Stop> {
    let upload = Upload::new(files, b)?;
    let roots = read::roots(&upload, b)?;
    if roots.is_empty() {
        return Err(Refusal::Epic(EpicRefusal::NoExport).into());
    }
    let mut out = Out::new(a);
    let more = read::more(&upload, &roots);
    let seconds: BTreeSet<&Rel> = more.iter().copied().collect();
    for files in read::files_of(files, b)?.into_values() {
        for rel in files {
            let low = pycompat::text::lower(&rel);
            // those hold records
            if !seconds.contains(&rel) && !low.ends_with(".csv") && !low.ends_with(".tsv") {
                out.notes.passed_over.insert(rel);
            }
        }
    }
    for rel in more {
        let text = second_file(rel, roots.len() > 1);
        out.left.not_read(a.edition, text, rel.clone(), b)?;
    }
    for (root, parts) in &roots {
        out.export(&upload, root, parts, b)?;
    }
    finish(out, b)
}

/// The data of all that was read
fn finish(mut out: Out, b: &mut Budget) -> Result<Read, Stop> {
    let left: LeftOut = std::mem::take(&mut out.left);
    left.say(&mut out.warnings, &mut out.notes, b)?;
    out.add_lists(b)?;
    out.fold_external(b)?;
    if !out.odd_units.is_empty() {
        let readings: Vec<(&str, &str)> = out
            .odd_units
            .iter()
            .map(|[unit, _, _]| ("weight", unit.as_str()))
            .collect();
        let warning = units_not_known(&readings);
        out.warnings.push(warning);
    }
    if out.not_finite > 0 {
        out.warnings.push(not_finite_left_out(out.not_finite));
    }
    let series = out.series_list(b)?;
    let time = |e: &Object| match e.get("t") {
        Some(Value::Str(t)) => t.clone(),
        _ => String::new(),
    };
    out.events.sort_by_cached_key(time);
    if out.events.is_empty()
        && series.is_empty()
        && out.problems.is_empty()
        && out.family.is_empty()
    {
        if !out.warnings.is_empty() {
            let first: Vec<&str> = out.warnings.iter().take(3).map(words).collect();
            let mut said = first.join(" ");
            if let Some(impossible) = impossible_said(&out.notes.impossible) {
                said.push(' ');
                said.push_str(words(&impossible));
            }
            return Err(Refusal::Epic(EpicRefusal::Nothing { said }).into());
        }
        out.warnings.push(Warning::Plain(
            "The Epic MyChart export was read but held no results, messages, letters, documents or visits.".to_owned(),
        ));
    }
    out.warnings.extend(impossible_said(&out.notes.impossible));

    let mut weights: Vec<(String, f64, String)> =
        std::mem::take(&mut out.weights).into_values().collect();
    weights.sort_by(|a, b| {
        let by = a.0.cmp(&b.0).then_with(|| a.1.total_cmp(&b.1));
        by.then_with(|| a.2.cmp(&b.2))
    });
    let weights = weights
        .into_iter()
        .map(|(t, lb, org)| Value::Array(vec![Value::Str(t), Value::Float(lb), Value::Str(org)]))
        .collect();
    let details: Object = std::mem::take(&mut out.details)
        .into_iter()
        .map(|(id, detail)| (Key::from(id.to_string()), Value::Object(detail)))
        .collect();
    let objects = |all: Vec<Object>| Value::Array(all.into_iter().map(Value::Object).collect());
    let mut data = record(vec![
        ("events", objects(std::mem::take(&mut out.events))),
        ("details", Value::Object(details)),
        ("labs", Value::Array(series)),
        ("costs", Value::Array(Vec::new())),
        ("upcoming", Value::Array(Vec::new())),
        ("problems", objects(std::mem::take(&mut out.problems))),
        ("clinicWeights", Value::Array(weights)),
    ]);
    if !out.family.is_empty() {
        data.insert(Key::from("familyHistory"), objects(out.family));
    }
    Ok(Read {
        data: Data::Value(Value::Object(data)),
        warnings: out.warnings,
        took: out.took.into_iter().collect(),
        notes: out.notes,
        ..Read::default()
    })
}
