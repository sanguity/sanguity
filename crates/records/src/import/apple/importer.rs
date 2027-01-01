//! The Apple Health importer: the export.xml of an iPhone's "Export All Health Data", as a daily watch summary, with
//! the ECG recordings and the Health Records beside it

use pycompat::json::{Key, Object, Value};

use super::AppleRefusal;
use super::files::{self, check_encoding, export_file, exports_of, health_records};
use super::stream;
use crate::Edition;
use crate::import::people::person;
use crate::import::{
    Ask, Budget, Data, Files, Flags, Importer, Notes, Read, Refusal, Stop, Warning, fhir,
};
use crate::watch::ecg;

/// How much of the file says what encoding it is in
const DECLARATION: u64 = 4096;

pub const IMPORTER: Importer = Importer {
    name: "apple-health",
    label: "Apple Health (export.xml)",
    detect: files::detect,
    parse,
    reads: Some(files::reads),
    refusal: None,
    own: None,
    exports: Some(files::exports),
    flags: Flags {
        reads_cycle: true,
        ..Flags::NONE
    },
    brings: Some(&[
        "source",
        "upcoming",
        "problems",
        "milestones",
        "clinicWeights",
        "outOfPocket",
        "familyHistory",
        "watch",
    ]),
    kinds: None,
};

fn list(values: Vec<Value>) -> Value {
    Value::Array(values)
}

/// A value that is there and holds something
fn holds(o: &Object, key: &str) -> bool {
    matches!(o.get(key), Some(Value::Array(a)) if !a.is_empty())
}

fn parse(files: &Files, a: &Ask, b: &mut Budget) -> Result<Read, Stop> {
    let export = export_file(files, true, &mut |_| Ok(()))?;
    let Some((export, file)) = export.and_then(|rel| {
        let file = files.get(&rel)?;
        Some((rel, file))
    }) else {
        return Err(Refusal::Apple(AppleRefusal::NoExport).into());
    };
    check_encoding(&files::head(file, DECLARATION, true)?)?;
    let agg = stream::read(file, a, b)?;

    let mut notes = Notes::default();
    // another export's own file isn't among them: its data isn't read
    for (_, its) in exports_of(files, true, b)? {
        notes.passed_over.extend(its.into_iter().filter(|rel| {
            let lower = pycompat::text::lower(rel);
            !lower.ends_with(".xml") || lower.ends_with("_cda.xml")
        }));
    }
    let mut took = vec![export];
    let born = agg.born.clone();
    let rhythm: Vec<Value> = agg.rhythm.values().cloned().collect();
    let (mut watch, mut warnings) = agg.summary(a, b)?;

    let found = ecg::from_export(files.iter(), b)?;
    took.extend(found.read);
    notes
        .told
        .extend(found.unread.into_iter().map(|rel| (rel, None)));
    if !found.events.is_empty() || !rhythm.is_empty() {
        let merged = ecg::merge(&rhythm, &found.events);
        watch.insert(Key::from("ecg".to_owned()), list(merged));
    }
    warnings.extend(found.warnings.into_iter().map(Warning::Plain));
    notes.whose.extend(person("", &born));

    let records = health_records(files);
    let mut data = Object::new();
    for (key, empty) in [
        ("events", list(Vec::new())),
        ("details", Value::Object(Object::new())),
        ("labs", list(Vec::new())),
        ("costs", list(Vec::new())),
    ] {
        data.insert(Key::from(key.to_owned()), empty);
    }
    if !records.is_empty() {
        match (fhir::IMPORTER.parse)(&files.only(&records), a, b) {
            Ok(clinical) => {
                // its watch readings and what it takes back aren't carried over, as on the server before
                if let Data::Value(Value::Object(found)) = clinical.data {
                    data = found;
                }
                warnings.extend(clinical.warnings.into_iter().map(|w| {
                    let (Warning::Plain(said)
                    | Warning::Check(said)
                    | Warning::NotRead { text: said, .. }
                    | Warning::LeftOut { text: said, .. }) = w;
                    Warning::Plain(format!("Health Records: {said}"))
                }));
                took.extend(clinical.took);
                let theirs = clinical.notes;
                notes.impossible.extend(theirs.impossible);
                notes.whose.extend(theirs.whose);
                notes.told.extend(theirs.told);
                notes.unsure.extend(theirs.unsure);
            }
            Err(Stop::Refused(why)) if why != Refusal::OverLimit && !is_shape(&why) => {
                let said = match a.edition {
                    Edition::Server => format!(
                        "The Health Records in this export couldn't be read, so only the Health app's own data came \
                         in: {}",
                        why.said(a.edition)
                    ),
                    Edition::Phone => {
                        "The Health Records in this export can't be read, so they can't be added."
                            .to_owned()
                    }
                };
                warnings.push(Warning::Plain(said));
                notes
                    .told
                    .extend(records.iter().map(|rel| (rel.clone(), None)));
            }
            Err(stop) => return Err(stop),
        }
    }

    let nothing = ["metrics", "exercise", "ecg", "heights", "cycle"]
        .iter()
        .all(|key| !holds(&watch, key))
        && !holds(&data, "events")
        && !holds(&data, "labs");
    if nothing {
        let end = if records.is_empty() {
            "."
        } else {
            ", and no Health Records."
        };
        warnings.push(Warning::Plain(format!(
            "The export holds none of the data the Body and activity tab shows (steps, heart rate, sleep, weight and \
             body composition, workouts, ECGs){end}"
        )));
    }
    data.insert(Key::from("watch".to_owned()), Value::Object(watch));
    Ok(Read {
        data: Data::Value(Value::Object(data)),
        warnings,
        took,
        notes,
        waves: found.waves,
        ..Read::default()
    })
}

/// A record not shaped as FHIR's fails the whole read
fn is_shape(why: &Refusal) -> bool {
    matches!(why, Refusal::Fhir(fhir::FhirRefusal::Shape))
}
