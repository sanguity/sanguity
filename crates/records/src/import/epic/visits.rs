//! The visit records: each C-CDA document under visit-records/, loose or in a zip, one at a time

use pycompat::json::{Object, Value};
use pycompat::number::round_to;
use pycompat::text::first as start;

use crate::import::ccda::vitals::{Reading, WEIGHT_LOINC, readings};
use crate::import::ccda::{self, Page};
use crate::import::shared::{CANT_BE_ADDED, Left, LeftOut, Names};
use crate::import::{Ask, Budget, Open, Refusal, Rel, Stop, Warning};
use crate::keys::names::unit_split;
use crate::labs::number::{Number, whole};
use crate::labs::row::block;
use crate::read::zip::{Archive, Entry, ZipError};

use super::EpicRefusal;
use super::out::{Out, Point, Record, str_value};
use super::read::Upload;

/// C-CDA files read from the zips of one export's visit-records/, at most, and how much of them unpacked
const MAX_MEMBERS: u32 = 5000;
const MAX_ZIP_BYTES: u64 = 512 * 1024 * 1024;
/// One visit record larger than this isn't one, loose or in a zip
const MAX_VISIT_BYTES: u64 = 16 * 1024 * 1024;

const UNREAD: [&str; 2] = ["visit record can't be read", "visit records can't be read"];

/// Where a walk over the visit records says what it leaves out
pub(super) struct Notes<'a> {
    pub edition: crate::Edition,
    pub left: &'a mut LeftOut,
    pub warnings: &'a mut Vec<Warning>,
}

impl Notes<'_> {
    fn add(&mut self, left: Left, b: &mut Budget) -> Result<(), Stop> {
        self.left.add(self.edition, self.warnings, left, b)
    }

    fn one(
        &mut self,
        said: String,
        [one, many]: [&str; 2],
        name: &str,
        b: &mut Budget,
    ) -> Result<(), Stop> {
        self.add(
            Left {
                said: Some(said),
                n: 1,
                one,
                many,
                so: CANT_BE_ADDED,
                names: Names::Files(&[name]),
            },
            b,
        )
    }

    /// A visit record that isn't read, and why
    pub(super) fn unread_record(
        &mut self,
        said: String,
        name: &str,
        b: &mut Budget,
    ) -> Result<(), Stop> {
        self.one(said, UNREAD, name, b)
    }

    fn too_large(&mut self, name: &str, b: &mut Budget) -> Result<(), Stop> {
        let mb = MAX_VISIT_BYTES / (1024 * 1024);
        self.one(
            format!(
                "{name} is larger than {mb} MB, far larger than a visit record, and was left out."
            ),
            [
                &format!("visit record is larger than {mb} MB"),
                &format!("visit records are larger than {mb} MB"),
            ],
            name,
            b,
        )
    }

    fn too_many(&mut self, folder: &str, b: &mut Budget) -> Result<(), Stop> {
        self.add(
            Left {
                said: Some(format!(
                    "The zips in {folder} hold more than can be read; the rest was left out."
                )),
                n: 0,
                one: "The visit records hold more than can be read, so the rest can't be added.",
                many: "",
                so: CANT_BE_ADDED,
                names: Names::None,
            },
            b,
        )
    }
}

/// What is done with each document: its file in the upload, its name and its bytes
type Each<'a> = dyn FnMut(&Rel, &str, &[u8], &mut Notes, &mut Budget) -> Result<(), Stop> + 'a;

/// What is counted over the zips of one export
#[derive(Default)]
struct Counted {
    members: u32,
    bytes: u64,
}

/// Whether the rest of the zips is read
#[derive(PartialEq)]
enum Rest {
    Read,
    Left,
}

/// Goes over the documents under `folder`
pub(super) fn documents(
    upload: &Upload,
    folder: &str,
    notes: &mut Notes,
    b: &mut Budget,
    each: &mut Each,
) -> Result<(), Stop> {
    let mut counted = Counted::default();
    for (rel, file) in upload.under(folder) {
        b.cells(1 + rel.len() / 64)?;
        let low = pycompat::text::lower(rel);
        if low.ends_with(".xml") {
            loose(rel, file, notes, b, each)?;
        } else if low.ends_with(".zip")
            && zip(rel, file, folder, &mut counted, notes, b, each)? == Rest::Left
        {
            return Ok(());
        }
    }
    Ok(())
}

fn loose(
    rel: &Rel,
    file: &dyn Open,
    notes: &mut Notes,
    b: &mut Budget,
    each: &mut Each,
) -> Result<(), Stop> {
    let size = file.size().map_err(|_| Stop::Unreadable)?;
    let most = MAX_VISIT_BYTES + 1;
    let expected = usize::try_from(size.min(most)).map_err(|_| Refusal::OverLimit)?;
    b.hold(expected)?;
    let mut raw = Vec::with_capacity(expected);
    let opened = file.open().map_err(|_| Stop::Unreadable)?;
    let read = std::io::Read::read_to_end(&mut std::io::Read::take(opened, most), &mut raw);
    read.map_err(|_| Stop::Unreadable)?;
    let done = if u64::try_from(raw.len()).unwrap_or(u64::MAX) > MAX_VISIT_BYTES {
        notes.too_large(rel, b)
    } else {
        each(rel, rel, &raw, notes, b)
    };
    b.release(expected);
    done
}

/// What a zip that can't be read on is left out with; a fault that stops the import is given back
fn broken(rel: &Rel, e: ZipError, notes: &mut Notes, b: &mut Budget) -> Result<(), Stop> {
    let kind = match e {
        ZipError::Held(stop) => return Err(stop),
        ZipError::Open(_) => return Err(Stop::Unreadable),
        // 0.4.2 has no words for these, and reads nothing
        ZipError::Deflate | ZipError::NameNotUtf8(_) => {
            return Err(Refusal::Epic(EpicRefusal::Damaged { rel: rel.clone() }).into());
        }
        ref other => other.python_type().unwrap_or("BadZipFile"),
    };
    notes.one(
        format!("{rel} couldn't be unpacked ({kind}) and was left out."),
        ["file can't be read", "files can't be read"],
        rel,
        b,
    )
}

fn zip(
    rel: &Rel,
    file: &dyn Open,
    folder: &str,
    counted: &mut Counted,
    notes: &mut Notes,
    b: &mut Budget,
    each: &mut Each,
) -> Result<Rest, Stop> {
    let limits = b.limits().zip;
    let archive = match Archive::open(file, &limits, b) {
        Ok(archive) => archive,
        Err(e) => return broken(rel, e, notes, b).map(|()| Rest::Read),
    };
    let listed = archive.entries().len() * size_of::<&Entry>();
    b.hold(listed)?;
    let mut members: Vec<&Entry> = archive.entries().iter().collect();
    members.sort_by(|a, b| a.name.cmp(&b.name));
    let mut rest = Rest::Read;
    for entry in members {
        b.cells(1 + entry.name.len() / 64)?;
        if entry.name.ends_with('/') || !pycompat::text::lower(&entry.name).ends_with(".xml") {
            continue;
        }
        let name = format!("{rel}!{}", entry.name);
        if entry.encrypted {
            notes.one(
                format!("{name} is password-protected and was left out."),
                [
                    "visit record has a password",
                    "visit records have a password",
                ],
                &name,
                b,
            )?;
            continue;
        }
        counted.members += 1;
        if counted.members > MAX_MEMBERS || counted.bytes.saturating_add(entry.size) > MAX_ZIP_BYTES
        {
            notes.too_many(folder, b)?;
            rest = Rest::Left;
            break;
        }
        let most = MAX_VISIT_BYTES.min(MAX_ZIP_BYTES.saturating_sub(counted.bytes));
        let raw = match archive.read(entry, most) {
            Ok(raw) => raw,
            Err(ZipError::TooFar) => {
                let shown = start(&entry.name, 200);
                notes.one(
                    format!(
                        "{rel}: {shown} unpacks to far more than its size: it looks like a zip bomb, so it was left \
                         out."
                    ),
                    UNREAD,
                    &name,
                    b,
                )?;
                continue;
            }
            // the name before this file alone is at fault, so the others are read
            Err(ZipError::NameNotUtf8(e)) => {
                notes.one(format!("{rel}: {}", e.said()), UNREAD, &name, b)?;
                continue;
            }
            Err(ZipError::TooMuch) if most == MAX_VISIT_BYTES => {
                notes.too_large(&name, b)?;
                continue;
            }
            Err(ZipError::TooMuch) => {
                notes.too_many(folder, b)?;
                rest = Rest::Left;
                break;
            }
            Err(e) => {
                broken(rel, e, notes, b)?;
                break;
            }
        };
        counted.bytes += u64::try_from(raw.len()).unwrap_or(u64::MAX);
        b.hold(raw.capacity())?;
        let done = each(rel, &name, &raw, notes, b);
        b.release(raw.capacity());
        done?;
    }
    let held = archive.held() + listed;
    drop(archive);
    b.release(held);
    Ok(rest)
}

/// Whether a file of visit records is a C-CDA at all: an XDM METADATA.XML or a stylesheet isn't a record
pub(super) fn is_record(raw: &[u8]) -> bool {
    let head = usize::try_from(ccda::doc::HEAD_BYTES).unwrap_or(usize::MAX);
    ccda::doc::score(raw.get(..head).unwrap_or(raw)) > 0.0
}

/// The health system most of an export's visit records name, "" where none does
pub(super) fn organisation(
    upload: &Upload,
    folder: &str,
    a: &Ask,
    b: &mut Budget,
) -> Result<String, Stop> {
    // what reading them says is said when they are read for their records
    let (mut left, mut warnings) = (LeftOut::default(), Vec::new());
    let mut notes = Notes {
        edition: a.edition,
        left: &mut left,
        warnings: &mut warnings,
    };
    let mark = b.held();
    let mut orgs: indexmap::IndexMap<String, usize> = indexmap::IndexMap::new();
    let mut held = 0;
    documents(upload, folder, &mut notes, b, &mut |_, _, raw, _, b| {
        if is_record(raw) {
            b.cells(raw.len() / 64)?;
            let org = ccda::header_org(raw);
            if !org.is_empty() {
                if !orgs.contains_key(&org) {
                    let bytes = block(org.len()) + 2 * size_of::<(String, usize)>();
                    b.hold(bytes)?;
                    held += bytes;
                }
                *orgs.entry(org).or_insert(0) += 1;
            }
        }
        Ok(())
    })?;
    b.give_back(mark);
    // the first of those named most often
    let mut most: (&str, usize) = ("", 0);
    for (org, &n) in &orgs {
        if n > most.1 {
            most = (org, n);
        }
    }
    Ok(most.0.to_owned())
}

/// A number as a vital sign's point has it: a whole one, not too large, without a fraction
fn plain(x: Number) -> Value {
    if x.whole || (x.value.fract() == 0.0 && x.value.abs() < 1e15) {
        whole(x.value)
    } else {
        Value::Float(x.value)
    }
}

impl Out<'_> {
    /// Body weights anywhere in the document, in pounds
    pub(super) fn weigh(&mut self, page: &Page, org: &str, b: &mut Budget) -> Result<(), Stop> {
        b.cells(page.root.size())?;
        for obs in page
            .root
            .iter()
            .filter(|el| ccda::doc::named(*el, "observation"))
        {
            let code = ccda::doc::first(obs, &["code"]).and_then(|c| c.attr("code"));
            if code != Some(WEIGHT_LOINC) {
                continue;
            }
            let (x, raw, unit) = ccda::results::value(obs, b)?;
            let pounds = crate::import::clinical::pounds(x.map(|x| x.value), &unit);
            let noted = self.notes.impossible.len();
            let t = ccda::doc::when(obs, "low", &mut self.notes.impossible);
            ccda::hold_noted(&self.notes.impossible, noted, b)?;
            let Some(t) = t.filter(|t| !t.is_empty()) else {
                continue;
            };
            match pounds {
                None if x.is_some() => self.odd_unit([unit, t, raw], b)?,
                Some(lb) if 1.0 < lb && lb < 600.0 => {
                    let minute = start(&t, 16);
                    if !self.weights.contains_key(minute) {
                        b.hold(
                            block(minute.len())
                                + block(t.len())
                                + block(org.len())
                                + 2 * size_of::<(String, (String, f64, String))>(),
                        )?;
                        let minute = minute.to_owned();
                        self.weights
                            .insert(minute, (t, round_to(lb, 1), org.to_owned()));
                    }
                }
                _ => {}
            }
        }
        Ok(())
    }

    fn odd_unit(&mut self, odd: [String; 3], b: &mut Budget) -> Result<(), Stop> {
        if !self.odd_units.contains(&odd) {
            let texts: usize = odd.iter().map(|s| block(s.len())).sum();
            b.hold(texts + 2 * size_of::<[String; 3]>())?;
            self.odd_units.insert(odd);
        }
        Ok(())
    }

    /// The vital signs of the document as series of the "Vitals" panel. Weights are [`Out::weigh`]'s.
    pub(super) fn vital_signs(
        &mut self,
        page: &Page,
        tag: Option<&str>,
        b: &mut Budget,
    ) -> Result<(), Stop> {
        let mut seen = std::mem::take(&mut self.notes.impossible);
        let done = readings(page, &mut seen, b, |reading, _, b| {
            let Reading::Vital {
                t,
                x,
                name,
                unit,
                loinc,
                raw,
            } = reading
            else {
                return Ok(());
            };
            // the unit is read again for each reading of it
            b.cells(1 + unit.len() / 64)?;
            let listed = self.ask.names.canonical(name, &loinc).unwrap_or(name);
            let mut listed = listed.to_owned();
            if self
                .labs
                .get(&listed)
                .is_some_and(|s| !s.unit.is_empty() && s.split != unit_split(&unit))
            {
                // a result of the same name in other units: never one axis
                listed = format!("{listed} ({unit})");
            }
            if !self
                .labs
                .get(&listed)
                .is_some_and(|s| s.panels.contains_key("Vitals"))
            {
                b.hold(2 * size_of::<(String, usize)>() + block(loinc.len()))?;
            }
            let series = self.series(&listed, &unit, b)?;
            series.vital = true;
            series.loinc.get_or_insert(loinc);
            let mut fields = vec![
                str_value(&t),
                plain(x),
                Value::Null,
                Value::Null,
                str_value(""),
                str_value(&raw),
            ];
            fields.extend(tag.map(str_value));
            let point = Value::Array(fields);
            b.hold(ccda::heap(&point) + block(t.len()) + size_of::<Point>())?;
            *series.panels.entry("Vitals".to_owned()).or_insert(0) += 1;
            if let Value::Array(fields) = point {
                series.points.push(Point {
                    t,
                    x: x.value,
                    fields,
                });
            }
            Ok(())
        });
        self.notes.impossible = seen;
        done
    }

    /// The visit the document is of, and a stay for an admission, as the C-CDA importer reads them
    pub(super) fn visit_of(&mut self, page: &Page, b: &mut Budget) -> Result<(), Stop> {
        let Some(of) = ccda::doc::first(page.root, &["componentOf", "encompassingEncounter"])
        else {
            return Ok(());
        };
        ccda::visits::visit(page, of, &mut self.visits, b)?;
        let noted = std::mem::take(&mut self.visits.notes.impossible);
        self.notes.impossible.extend(noted);
        let events = std::mem::take(&mut self.visits.events);
        for event in events {
            self.take_over(event, b)?;
        }
        Ok(())
    }

    /// An event of the C-CDA reader's, added here
    fn take_over(&mut self, event: Object, b: &mut Budget) -> Result<(), Stop> {
        let id = match event.get("id") {
            Some(Value::Int(pycompat::json::Int::Small(n))) => usize::try_from(*n).ok(),
            _ => None,
        };
        let detail = id.and_then(|id| self.visits.details.remove(&id));
        let event = Value::Object(event);
        let mut held = ccda::heap(&event) + crate::import::RESULT_BYTES;
        let detail = detail.map(Value::Object);
        held += detail.as_ref().map_or(0, ccda::heap);
        let Value::Object(event) = event else {
            return Ok(());
        };
        let said = |name: &str| match event.get(name) {
            Some(Value::Str(s)) => s.as_str(),
            _ => "",
        };
        let record = Record {
            t: said("t"),
            kind: said("k"),
            title: said("title"),
            sub: str_value(said("sub")),
            detail: match detail {
                Some(Value::Object(detail)) => Some(detail),
                _ => None,
            },
            end: Some(said("end")),
            key: said("key").to_owned(),
            extra: Vec::new(),
        };
        b.release(held);
        self.add(record, b)?;
        Ok(())
    }
}
