//! The importer of Sanguity's own data: an export's data.json, or a folder of it

use std::collections::BTreeSet;

use pycompat::json::{Int, Object, Value, py_str};
use pycompat::text::{first, is_space};

use super::OwnRefusal;
use super::checks;
use super::read::{self, Root, Upload};
use crate::Edition;
use crate::import::kinds::wrong;
use crate::import::people::Person;
use crate::import::shared::normpath;
use crate::import::unread::grouped;
use crate::import::{
    Ask, Budget, Data, Exports, Files, Flags, Importer, Notes, Read, Refusal, Rel, Stop, Warning,
};
use crate::read::json::{Counted, Floats, NonFinite, load};
use crate::watch::ecg;

/// The format of a data file loaded from the command line
const DATA_FILE: &str = "sanguity-data";
const SRC_FMT: &str = "src_fmt";
/// What a text kept beside the data takes beside itself
const TEXT_COST: usize = 32;
/// The files of an export that only the caller of [`Ask::parts`] takes, and what each is called
const FILES_ELSEWHERE: [(&str, &str); 2] = [
    ("prep/only-me.json", "your own Only me visit prep items"),
    ("cycle/cycle.json", "cycle records"),
];
/// The most of a README's first line that is read
const README_HEAD: u64 = 4000;

/// The parts beside the records and what each is called, which are checked by the rules of [`Ask::parts`]
const CHECKED_ELSEWHERE: [(&str, &str); 18] = [
    ("corrections", "corrections"),
    ("journal", "journal"),
    ("doses", "logged doses"),
    ("reminders", "medication reminders"),
    ("medEntries", "medications of your own and changes to them"),
    ("supply", "medication supply settings"),
    ("costPlans", "plan years"),
    ("costBills", "bills"),
    ("familyEntries", "family history entries"),
    ("insurance", "insurance plans"),
    ("followups", "follow-ups"),
    ("requests", "records requests"),
    ("appeals", "appeals"),
    ("prep", "visit preps"),
    ("docCatalog", "document catalogue"),
    ("docTags", "document tags"),
    ("docLinks", "document links"),
    ("docRules", "document rules"),
];

pub const IMPORTER: Importer = Importer {
    name: "sanguity",
    label: "Sanguity data or export",
    detect,
    parse,
    reads: Some(reads),
    refusal: None,
    own: Some(own),
    exports: Some(exports),
    flags: Flags {
        imports: true,
        ..Flags::NONE
    },
    brings: None,
    kinds: None,
};

/// 0.0 where the upload isn't this importer's
fn detect(files: &Files, a: &Ask, b: &mut Budget) -> Result<f64, Stop> {
    read::detect(files, a.edition, b)
}

/// The files parse reads
fn reads(files: &Files, _a: &Ask, b: &mut Budget) -> Result<Vec<Rel>, Stop> {
    let Some(root) = read::find(files) else {
        return Ok(Vec::new());
    };
    let upload = Upload::of(files, b)?;
    let mut out: BTreeSet<Rel> = upload.files_of(&root, b)?.into_iter().cloned().collect();
    out.insert(root.data);
    upload.release(b);
    Ok(out.into_iter().collect())
}

/// Whether the upload holds an export of its own, uploads of other formats among its files
fn own(files: &Files, _a: &Ask, b: &mut Budget) -> Result<bool, Stop> {
    let Some(root) = read::find(files) else {
        return Ok(false);
    };
    let upload = Upload::of(files, b)?;
    let exported = upload.exported(&root.folder)?;
    upload.release(b);
    Ok(exported)
}

/// Each export in the upload: its folder and its files
fn exports(files: &Files, _a: &Ask, b: &mut Budget) -> Result<Exports, Stop> {
    read::exports(files, b)
}

fn refused(why: OwnRefusal) -> Stop {
    Stop::Refused(Refusal::Own(why))
}

fn text(s: impl Into<String>) -> Value {
    Value::Str(s.into())
}

/// Python's truth of a value
fn truthy(v: Option<&Value>) -> bool {
    match v {
        None | Some(Value::Null) | Some(Value::Bool(false)) | Some(Value::Int(Int::Small(0))) => {
            false
        }
        Some(Value::Float(x) | Value::Decimal(x, _)) => *x != 0.0,
        Some(Value::Str(s)) => !s.is_empty(),
        Some(Value::Array(items)) => !items.is_empty(),
        Some(Value::Object(map)) => !map.is_empty(),
        Some(_) => true,
    }
}

fn map_at<'a>(data: &'a mut Value, key: &str) -> Option<&'a mut Object> {
    match data {
        Value::Object(map) => match map.get_mut(key) {
            Some(Value::Object(inner)) => Some(inner),
            _ => None,
        },
        _ => None,
    }
}

fn list_at<'a>(data: &'a mut Value, key: &str) -> &'a mut [Value] {
    match data {
        Value::Object(map) => match map.get_mut(key) {
            Some(Value::Array(items)) => items,
            _ => &mut [],
        },
        _ => &mut [],
    }
}

/// The import each lab series came from, by the file's map of its imports, for its matches of names
fn sources(data: &mut Value, b: &mut Budget) -> Result<(), Stop> {
    let Value::Object(map) = data else {
        return Ok(());
    };
    let mut named = Vec::new();
    if let (Some(Value::Object(imports)), Some(Value::Array(labs))) =
        (map.get("imports"), map.get("labs"))
    {
        for (at, series) in labs.iter().enumerate() {
            let Value::Object(series) = series else {
                continue;
            };
            let of = match series.get("imp") {
                None | Some(Value::Null) => None,
                Some(import) => imports.get(&py_str(import)),
            };
            let Some(Value::Object(of)) = of else {
                continue;
            };
            match of.get("format") {
                Some(Value::Str(format))
                    if format != DATA_FILE && !series.contains_key(SRC_FMT) =>
                {
                    b.hold(format.len() + TEXT_COST)?;
                    named.push((at, format.clone()));
                }
                _ => {}
            }
        }
    }
    let labs = list_at(data, "labs");
    for (at, format) in named {
        if let Some(Value::Object(series)) = labs.get_mut(at) {
            series.insert(SRC_FMT, text(format));
        }
    }
    Ok(())
}

/// Where a path of the data file's folder `folder` points in the upload
fn inside(folder: &str, path: &str) -> String {
    if path.starts_with('/') {
        return path.to_owned();
    }
    normpath(&format!("{folder}{path}"))
}

/// A link that doesn't name a file of the upload: none, or the words of the app's own links
fn outside(url: &str) -> bool {
    url.contains("://")
        || ["/", "records/", "api/"]
            .iter()
            .any(|start| url.starts_with(start))
}

/// Points each document link at the file in the upload, and gives how many were missing and how many pointed outside
fn documents(
    data: &mut Value,
    upload: &Upload<'_>,
    folder: &str,
    b: &mut Budget,
) -> Result<(usize, usize), Stop> {
    let (mut missing, mut beyond) = (0, 0);
    let Some(details) = map_at(data, "details") else {
        return Ok((missing, beyond));
    };
    for detail in details.values_mut() {
        let Value::Object(detail) = detail else {
            continue;
        };
        if !matches!(detail.get("type"), Some(Value::Str(kind)) if kind == "file") {
            continue;
        }
        let Some(Value::Str(link)) = detail.get("url") else {
            continue;
        };
        if link.is_empty() {
            continue;
        }
        b.cells(1 + (folder.len() + link.len()) / 64)?;
        let (path, part) = link.split_once('#').unwrap_or((link, ""));
        let to = if outside(path) {
            beyond += 1;
            Value::Null
        } else {
            let file = inside(folder, path);
            if !upload.has(&file) {
                missing += 1;
                Value::Null
            } else {
                let to = if part.is_empty() {
                    file
                } else {
                    format!("{file}#{part}")
                };
                b.hold(to.len() + TEXT_COST)?;
                text(to)
            }
        };
        detail.insert("url", to);
    }
    Ok((missing, beyond))
}

/// The journal, insurance and records requests, each field of them of its own kind
fn kept_kinds(data: &mut Value, rel: &Rel, e: Edition) -> Result<(), Stop> {
    let Value::Object(map) = data else {
        return Ok(());
    };
    let mut only = Object::new();
    for (key, empty) in [
        ("events", Value::Array(Vec::new())),
        ("details", Value::Object(Object::new())),
        ("labs", Value::Array(Vec::new())),
        ("costs", Value::Array(Vec::new())),
    ] {
        only.insert(key, empty);
    }
    // lent to the check and given back, so that none is copied
    for key in ["journal", "insurance", "requests"] {
        if let Some(value @ Value::Array(_)) = map.get_mut(key) {
            only.insert(key, std::mem::replace(value, Value::Null));
        }
    }
    let mut only = Value::Object(only);
    let mut problems = wrong(&only, e);
    for key in ["journal", "insurance", "requests"] {
        if let Value::Object(only) = &mut only
            && let (Some(lent), Some(place)) = (only.get_mut(key), map.get_mut(key))
        {
            std::mem::swap(lent, place);
        }
    }
    if problems.is_empty() {
        return Ok(());
    }
    problems.truncate(5);
    Err(refused(OwnRefusal::CantLoad {
        rel: rel.clone(),
        problems,
    }))
}

/// Takes out the parts nothing answers for, and gives what those that held something are called
fn unchecked(data: &mut Value) -> Vec<&'static str> {
    let Value::Object(map) = data else {
        return Vec::new();
    };
    let mut found = Vec::new();
    for (key, called) in CHECKED_ELSEWHERE {
        let held = map.remove(key);
        if truthy(held.as_ref()) {
            found.push(called);
        }
    }
    found
}

/// Each event's and lab series' import, as text to compare: none where it says what no export says
fn import_of(v: Option<Value>) -> Option<String> {
    match v? {
        Value::Str(s) => Some(s),
        // the one whole number past 0.4.2's bound
        Value::Int(Int::Small(i64::MIN)) => None,
        v @ (Value::Bool(_) | Value::Int(Int::Small(_))) => Some(py_str(&v)),
        _ => None,
    }
}

/// Where the records come from more than one import, a number of this upload's own for each; otherwise none
fn numbered(data: &mut Value, b: &mut Budget) -> Result<(), Stop> {
    let count = list_at(data, "events").len() + list_at(data, "labs").len();
    let holding = count.saturating_mul(TEXT_COST);
    b.hold(holding)?;
    let mut numbers: std::collections::HashMap<Option<String>, i64> =
        std::collections::HashMap::from([(None, 0)]);
    let mut said = Vec::new();
    for part in ["events", "labs"] {
        for record in list_at(data, part) {
            let Value::Object(record) = record else {
                continue;
            };
            let import = import_of(record.remove("imp"));
            let next = i64::try_from(numbers.len()).unwrap_or(i64::MAX);
            said.push(*numbers.entry(import).or_insert(next));
        }
    }
    if said.iter().collect::<BTreeSet<_>>().len() > 1 {
        let mut said = said.into_iter();
        for part in ["events", "labs"] {
            for record in list_at(data, part) {
                let Value::Object(record) = record else {
                    continue;
                };
                if let Some(number) = said.next() {
                    record.insert("imp", Value::Int(Int::Small(number)));
                }
            }
        }
    }
    b.release(holding);
    Ok(())
}

/// A photo's name in the data file becomes its file of the upload, or none; gives whether it became none
fn point(
    place: &mut Value,
    upload: &Upload<'_>,
    folder: &str,
    took: &mut BTreeSet<Rel>,
    b: &mut Budget,
) -> Result<bool, Stop> {
    let Value::Str(named) = place else {
        return Ok(false);
    };
    b.cells(1 + (folder.len() + named.len()) / 64)?;
    let file = inside(folder, named);
    if upload.has(&file) && !file.starts_with("../") {
        // in the data, and among the files taken
        b.hold(2 * (file.len() + TEXT_COST))?;
        took.insert(file.clone());
        *place = text(file);
        Ok(false)
    } else {
        *place = Value::Null;
        Ok(true)
    }
}

fn plural(n: usize, one: &'static str, many: &'static str) -> &'static str {
    if n == 1 { one } else { many }
}

/// Points the photos of the journal and the insurance cards at their files, and says those that aren't there
fn photos(
    data: &mut Value,
    upload: &Upload<'_>,
    root: &Root,
    took: &mut BTreeSet<Rel>,
    warnings: &mut Vec<Warning>,
    b: &mut Budget,
) -> Result<(), Stop> {
    let mut gone = 0;
    for entry in list_at(data, "journal") {
        let Value::Object(entry) = entry else {
            continue;
        };
        let Some(Value::Array(shown)) = entry.get_mut("photos") else {
            continue;
        };
        for photo in shown {
            if let Value::Object(photo) = photo
                && let Some(file) = photo.get_mut("file")
            {
                gone += usize::from(point(file, upload, &root.folder, took, b)?);
            }
        }
    }
    let mut cards = 0;
    for card in list_at(data, "insurance") {
        let Value::Object(card) = card else {
            continue;
        };
        for side in ["front", "back"] {
            if let Some(file) = card.get_mut(side) {
                cards += usize::from(point(file, upload, &root.folder, took, b)?);
            }
        }
    }
    let rel = &root.data;
    if cards > 0 {
        warnings.push(Warning::Plain(format!(
            "{cards} photo{} of insurance cards {} named in {rel} but not in the upload; the plans are kept without \
             them.",
            plural(cards, "", "s"),
            plural(cards, "is", "are"),
        )));
    }
    if gone > 0 {
        warnings.push(Warning::Plain(format!(
            "{gone} photo{} of the journal {} named in {rel} but not in the upload; the entries are kept without them.",
            plural(gone, "", "s"),
            plural(gone, "is", "are"),
        )));
    }
    Ok(())
}

/// Drops every recording of the data's watch summary that isn't one: its key, and a list of numbers in microvolts.
/// Gives how many were dropped.
fn recordings(data: &mut Value) -> usize {
    let Some(watch) = map_at(data, "watch") else {
        return 0;
    };
    let Some(waves) = watch.get_mut("ecg_waves") else {
        return 0;
    };
    let mut kept = Object::new();
    let mut lost = 0;
    // moved over, so that none is copied
    if let Value::Object(waves) = std::mem::replace(waves, Value::Null) {
        for (key, wave) in waves {
            if sound(key.as_str(), &wave) {
                kept.insert(key, wave);
            } else {
                lost += 1;
            }
        }
    }
    *waves = Value::Object(kept);
    lost
}

/// The words of 0.4.2's phone for recordings that are left out
fn recordings_said(lost: usize) -> Warning {
    let (s, they) = if lost == 1 {
        ("", "it's")
    } else {
        ("s", "they're")
    };
    Warning::Check(format!(
        "The recording{s} of {} ECG{s} in this export couldn't be read, so {they} left out.",
        grouped(lost)
    ))
}

/// 0.4.2's `ecg.sound` of a recording under its key
fn sound(key: &str, wave: &Value) -> bool {
    let Value::Object(wave) = wave else {
        return false;
    };
    let number = |v: &Value| match v {
        Value::Int(_) => true,
        Value::Float(x) | Value::Decimal(x, _) => x.is_finite(),
        _ => false,
    };
    let hex = key.strip_prefix("ecg:").is_some_and(|hex| {
        hex.len() == 16 && hex.bytes().all(|c| matches!(c, b'0'..=b'9' | b'a'..=b'f'))
    });
    hex && matches!(wave.get("key"), Some(Value::Str(own)) if own == key)
        && (!truthy(wave.get("lead")) || matches!(wave.get("lead"), Some(Value::Str(_))))
        && wave
            .get("rate")
            .is_none_or(|rate| *rate == Value::Null || number(rate))
        && matches!(wave.get("unit"), Some(Value::Str(unit)) if unit == "\u{b5}V")
        && matches!(wave.get("samples"), Some(Value::Array(samples))
            if samples.len() <= ecg::MAX_SAMPLES && samples.iter().all(number))
}

/// An export's settings: as read, or that they are there and weren't
struct Settings(Option<Value>);

fn settings(upload: &Upload<'_>, folder: &str, b: &mut Budget) -> Result<Option<Settings>, Stop> {
    let rel = format!("{folder}settings.json");
    let Some(file) = upload.get(&rel) else {
        return Ok(None);
    };
    match load(
        &rel,
        file,
        NonFinite::LeaveOut,
        Floats::Plain,
        Counted::Alone,
        b,
    ) {
        Ok(read) => Ok(Some(Settings(Some(read.value)))),
        // one past any limit leaves the settings out, and never stops the records
        Err(Stop::Refused(_)) => Ok(Some(Settings(None))),
        Err(Stop::Unreadable) => Err(Stop::Unreadable),
    }
}

/// What an export holds that an upload of it doesn't bring, in words; none with nothing
fn left_out(upload: &Upload<'_>, folder: &str, settings: Option<&Settings>) -> Option<String> {
    let mut out = Vec::new();
    if upload.has(&format!("{folder}watch/daily.json")) {
        out.push(
            "watch and phone data and home readings (steps, sleep, blood pressure and the like)"
                .to_owned(),
        );
    }
    let own = match settings {
        // there and not read, so said
        Some(Settings(None)) => Some(None),
        Some(Settings(Some(Value::Object(own))))
            if own
                .keys()
                .any(|k| !matches!(k.as_str(), "_format" | "_display")) =>
        {
            Some(Some(own))
        }
        _ => None,
    };
    if let Some(own) = own {
        let card = own.is_some_and(|own| {
            let person = match own.get("person") {
                Some(Value::Object(person)) => Some(person),
                _ => None,
            };
            truthy(own.get("emergency"))
                || person.is_some_and(|p| truthy(p.get("bloodType")) || truthy(p.get("contacts")))
        });
        let more = if card {
            ", and its emergency card)"
        } else {
            ")"
        };
        out.push(format!("settings (milestones and the like{more}"));
    }
    (!out.is_empty()).then(|| out.join(" and its "))
}

/// The profile an export says it's of: its README's first line and its settings' birth date
fn whose(
    upload: &Upload<'_>,
    folder: &str,
    settings: Option<&Settings>,
) -> Result<Option<Person>, Stop> {
    let Some(head) = upload.head(&format!("{folder}README.txt"), README_HEAD)? else {
        return Ok(None);
    };
    let line = head
        .split(|&c| c == b'\n' || c == b'\r')
        .next()
        .unwrap_or_default();
    let line = match std::str::from_utf8(line) {
        Ok(line) => line,
        // cut in a character, at the end of what was read
        Err(e) if e.error_len().is_none() => line
            .get(..e.valid_up_to())
            .and_then(|l| std::str::from_utf8(l).ok())
            .unwrap_or_default(),
        Err(_) => return Ok(None),
    };
    let name = first(line, 1000)
        .strip_prefix("Sanguity export:")
        .unwrap_or_default();
    let born = match settings {
        Some(Settings(Some(Value::Object(own)))) => match own.get("person") {
            Some(Value::Object(person)) => match person.get("birthDate") {
                // a day is at its start
                Some(Value::Str(born)) => first(born.trim_start_matches(is_space), 64),
                _ => "",
            },
            _ => "",
        },
        _ => "",
    };
    Ok((!name.is_empty() || !born.is_empty()).then(|| Person {
        name: name.to_owned(),
        born: born.to_owned(),
    }))
}

fn parse(files: &Files, a: &Ask, b: &mut Budget) -> Result<Read, Stop> {
    let Some(root) = read::find(files) else {
        return Err(refused(OwnRefusal::NoData));
    };
    let upload = Upload::of(files, b)?;
    let rel = &root.data;
    let Some(file) = upload.get(rel) else {
        return Err(refused(OwnRefusal::NoData));
    };
    let size = file.size().map_err(|_| Stop::Unreadable)?;
    let loaded = load(
        rel,
        file,
        NonFinite::LeaveOut,
        Floats::Plain,
        Counted::WithUpload,
        b,
    )
    .map_err(|stop| match stop {
        Stop::Refused(Refusal::Json(why))
            if matches!(why.python_class(), "UnicodeDecodeError" | "JSONDecodeError") =>
        {
            refused(OwnRefusal::NotJson {
                rel: rel.clone(),
                class: why.python_class(),
            })
        }
        stop => stop,
    })?;
    if loaded.left_out > 0 {
        return Err(refused(OwnRefusal::NotFinite { rel: rel.clone() }));
    }
    let mut data = loaded.value;
    let Value::Object(map) = &mut data else {
        return Err(refused(OwnRefusal::NotData { rel: rel.clone() }));
    };
    if !matches!(map.get("events"), Some(Value::Array(_))) {
        return Err(refused(OwnRefusal::NotData { rel: rel.clone() }));
    }
    for (key, empty) in [
        ("details", Value::Object(Object::new())),
        ("labs", Value::Array(Vec::new())),
        ("costs", Value::Array(Vec::new())),
    ] {
        if !map.contains_key(key) {
            map.insert(key, empty);
        }
    }
    // an export's out-of-pocket working, worked out again once loaded
    map.remove("oop");
    // what going through the records once counts
    let walk = usize::try_from(size / 64).unwrap_or(usize::MAX) + 1;

    b.cells(walk)?;
    sources(&mut data, b)?;
    let (missing, beyond) = documents(&mut data, &upload, &root.folder, b)?;
    b.cells(walk)?;
    kept_kinds(&mut data, rel, a.edition)?;
    let mut not_checked = Vec::new();
    match a.parts {
        Some(parts) => {
            b.cells(walk)?;
            parts(&mut data, a, b)?;
        }
        None => not_checked = unchecked(&mut data),
    }
    b.cells(walk)?;
    numbered(&mut data, b)?;

    let mut took = BTreeSet::new();
    let mut warnings = Vec::new();
    photos(&mut data, &upload, &root, &mut took, &mut warnings, b)?;

    let exported = upload.exported(&root.folder)?;
    let before = b.held();
    let settings = settings(&upload, &root.folder, b)?;
    match a.edition {
        // an export's settings and watch data are the phone's to read, by rules of their own
        Edition::Phone => {
            let daily = upload.has(&format!("{}watch/daily.json", root.folder));
            if let Value::Object(map) = &mut data {
                let held = truthy(map.remove("settings").as_ref());
                if held || settings.is_some() {
                    not_checked.push("settings");
                }
                let held = truthy(map.remove("watch").as_ref());
                if held || daily {
                    not_checked.push("watch and phone data and home readings");
                }
            }
        }
        Edition::Server => {
            let left = left_out(&upload, &root.folder, settings.as_ref());
            if let Some(left) = left.filter(|_| exported) {
                warnings.push(Warning::Check(format!(
                    "This export's {left} aren't added by an upload. The command in the export's README.txt brings \
                     them back; keep the zip until then."
                )));
            }
        }
    }
    if a.parts.is_none() && exported {
        for (file, called) in FILES_ELSEWHERE {
            if upload.has(&format!("{}{file}", root.folder)) {
                not_checked.push(called);
            }
        }
    }
    let lost = recordings(&mut data);
    if lost > 0 {
        warnings.push(recordings_said(lost));
    }
    let person = whose(&upload, &root.folder, settings.as_ref())?;
    drop(settings);
    b.give_back(before);

    if missing > 0 {
        warnings.push(Warning::Plain(format!(
            "{missing} document{} linked in {rel} but not in the upload; the records are kept without them.",
            plural(missing, " is", "s are"),
        )));
    }
    if beyond > 0 {
        warnings.push(Warning::Plain(format!(
            "{beyond} document link{} outside the upload (to the server's record folders); upload an export from the \
             app to bring the documents along.",
            plural(beyond, " points", "s point"),
        )));
    }
    if !not_checked.is_empty() {
        warnings.push(Warning::Check(format!(
            "Parts of this export weren't checked, so they aren't added: {}. Keep the export.",
            not_checked.join(", ")
        )));
    }

    b.cells(walk)?;
    let problems = checks::problems(&data, a.edition, walk, b)?;
    if !problems.is_empty() {
        return Err(refused(OwnRefusal::Unfit { problems }));
    }

    for file in upload.files_of(&root, b)? {
        if !took.contains(file) {
            b.hold(file.len() + TEXT_COST)?;
            took.insert(file.clone());
        }
    }
    if !took.contains(rel) {
        b.hold(rel.len() + TEXT_COST)?;
        took.insert(rel.clone());
    }
    upload.release(b);
    let mut notes = Notes::default();
    notes.whose.extend(person);
    Ok(Read {
        data: Data::Value(data),
        warnings,
        took: took.into_iter().collect(),
        notes,
        ..Read::default()
    })
}
