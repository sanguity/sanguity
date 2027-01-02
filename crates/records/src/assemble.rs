//! A profile's rows put together into its records

use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};
use std::fmt;
use std::sync::{Arc, Mutex, OnceLock};

use indexmap::IndexMap;
use pycompat::json::{self, Int, Style, Value, py_str};
use pycompat::text::first;

use crate::Edition;
use crate::base::identity::{keys_of, merge, unversioned};
use crate::base::kinds::{self, Part as Stored};
use crate::base::names::{
    FOLDED, FORMAT, IDENT, IDENTS, JOINED_FROM, SAVED_AS, SERVED, SRC_FMT, VER, folded, rows_from,
};
use crate::base::visits;
use crate::calc::units::{self, UnitChoices, truthy};
use crate::costs::{appeals, plans, pocket};
use crate::docs::catalogue::{self, Left};
use crate::docs::held;
use crate::docs::links::{self, Filed};
use crate::docs::list::{self as docs_list, typed_alone};
use crate::error::{Limit, LogicError, Table};
use crate::fixes::apply;
use crate::kept::Made;
use crate::labs::same::drawer::Drawer;
use crate::labs::same::{self, Held};
use crate::labs::{map, panels, points};
use crate::meds::doses::{Dose, doses};
use crate::meds::{list, lost, schedule, supply};
use crate::own::{conditions, family, followups, journal, requests};
use crate::snapshot::ctx::Ctx;
use crate::snapshot::records::{Event, Map, Records, Series};
use crate::snapshot::rows::{Bodies, ImportRow, Rows, SeriesBody};
use crate::snapshot::unread::Unread;

pub use crate::costs::plans::Rev;

/// The columns without which an import's row is left out
const OF_IMPORTS: [&str; 3] = ["id", "profile_id", "connection_id"];

/// The records as they were imported, which an export starts from, or as they are read
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Mode {
    AsImported,
    Shown,
}

/// A part of the records there was too much of to work out: it isn't there, and the rest is
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Part {
    /// What was paid out of pocket, plan years and bills
    Costs,
    FamilyHistory,
    Journal,
}

/// What is passed over on the way into the records and isn't among [`Assembled::left`] or [`Assembled::unread`], which
/// the visit summary says
#[derive(Default)]
pub struct Passed {
    /// Results of no series, events of no kind a record is and changes of a lab's test that can't be read
    pub any: usize,
    /// Records of a medication with no day or no title, and changes that name no medication
    pub medications: usize,
    /// Of the family history
    pub family: u64,
    /// Lines of the schedule that a phone leaves out, or that whoever put the records together did, each by its row and
    /// the medication it names
    pub lines: Vec<(i64, Option<String>)>,
    /// Those, and lines whose times or amounts are listed as none where they are of another kind
    pub amounts: Vec<(i64, Option<String>)>,
    /// Rows of the supply settings left out by whoever put the records together
    pub supply: Vec<i64>,
    /// Typed doses left out by whoever put the records together
    pub doses: Vec<i64>,
    /// Lines left out for a column beside what they say: which rows, and whose they were, isn't known. Nor is it of the
    /// next two
    pub line: bool,
    /// Rows of the supply settings left out so
    pub numbers: bool,
    /// Typed doses left out so
    pub dose: bool,
    /// The records and entries a medication is made of that can't be read whole, or were left out
    pub records: Vec<supply::Lost>,
}

/// What stays the same while only doses are logged
#[derive(Default)]
pub(crate) struct Parts {
    pub(crate) lab_ids: Vec<Value>,
    pub(crate) filed: Filed,
    /// The records' medications and the profile's own, as the rules read them
    pub(crate) medications: Vec<list::Med>,
    pub(crate) typed: BTreeMap<i64, i64>,
    pub(crate) joined: Vec<(String, String)>,
    pub(crate) left: usize,
    pub(crate) unread: Unread,
    pub(crate) left_out: Vec<Part>,
    pub(crate) passed: Passed,
}

/// A profile's records put together. The doses are kept beside them, so that a logged dose doesn't make the rest again.
pub struct Assembled {
    pub(crate) records: Arc<Records>,
    pub(crate) doses: Arc<[Dose]>,
    pub(crate) parts: Arc<Parts>,
    pub(crate) page: OnceLock<Box<[u8]>>,
    pub(crate) made: Mutex<HashMap<Made, crate::kept::Answer>>,
}

/// The type's name only: it holds what the records say
impl fmt::Debug for Assembled {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Assembled")
    }
}

impl Assembled {
    /// The records, their "doses" holding only the place: [`Assembled::doses`] has them
    pub fn records(&self) -> &Arc<Records> {
        &self.records
    }

    /// The medication log, oldest first
    pub fn doses(&self) -> &[Dose] {
        &self.doses
    }

    /// The medications as listed in the records' "medications", typed
    pub fn medications(&self) -> &[list::Med] {
        &self.parts.medications
    }

    /// For each lab series in the records' order, what it was before units and names were changed
    pub fn lab_ids(&self) -> &[Value] {
        &self.parts.lab_ids
    }

    /// Each document's key and links
    pub fn filed(&self) -> &Filed {
        &self.parts.filed
    }

    /// The imports that are one document typed in alone, each with that record
    pub fn typed_alone(&self) -> &BTreeMap<i64, i64> {
        &self.parts.typed
    }

    /// The names charted no more, each with the lab it is charted as, for settings saved under one
    pub fn joined_names(&self) -> &[(String, String)] {
        &self.parts.joined
    }

    /// How many values were left out for being of another kind than a record holds
    pub fn left(&self) -> usize {
        self.parts.left
    }

    /// The typed fields that held another kind of value
    pub fn unread(&self) -> &Unread {
        &self.parts.unread
    }

    /// What else was passed over
    pub fn passed(&self) -> &Passed {
        &self.parts.passed
    }

    /// What the counts of the supplies would be made of and isn't here, or isn't as it was. `phone`: some of the
    /// phone's doses can't be read. Whether the profile's days before can is the settings' to say:
    /// [`supply::lead_unread`]
    pub fn uncounted(&self, phone: bool) -> supply::Unread<'_> {
        let passed = self.passed();
        supply::Unread {
            lines: &passed.amounts,
            line: passed.line,
            own: &passed.supply,
            numbers: passed.numbers,
            doses: &passed.doses,
            dose: passed.dose,
            phone,
            records: &passed.records,
            lead: false,
        }
    }

    /// The parts that couldn't be worked out
    pub fn left_out(&self) -> &[Part] {
        &self.parts.left_out
    }
}

/// The profile's records, or None where it has none: nothing imported, and no entry of its own that makes records.
/// `bodies` are those taken out of `rows`. `rev` gives a row's version by its table and number. After an error there
/// are no records.
pub fn assemble(
    bodies: Bodies,
    rows: &Rows,
    ctx: &Ctx<'_>,
    mode: Mode,
    rev: &Rev<'_>,
) -> Result<Option<Assembled>, LogicError> {
    assemble_without(bodies, rows, ctx, mode, rev, Passed::default())
}

/// [`assemble`] of rows from which the caller took those that can't be read: `without` has the schedule lines and the
/// supply settings among them
pub fn assemble_without(
    bodies: Bodies,
    rows: &Rows,
    ctx: &Ctx<'_>,
    mode: Mode,
    rev: &Rev<'_>,
    without: Passed,
) -> Result<Option<Assembled>, LogicError> {
    let raw = mode == Mode::AsImported;
    // an import left out for what its row holds was one all the same: its records are here
    let unread = |column| rows.unread.of("imports", column) > 0;
    let imported = !rows.imports.is_empty() || !raw && OF_IMPORTS.map(unread).contains(&true);
    if !imported && (raw || !has_own(rows)) {
        return Ok(None);
    }
    let mut parts = Parts {
        typed: typed_alone(rows, &bodies.events),
        passed: without,
        ..Parts::default()
    };
    let Bodies {
        events,
        results,
        series,
    } = bodies;

    // the imports' own lists, and the claims' rows of no event: (import, place, row)
    let (mut out, mut costs, mut paid_by) = (Map::new(), Vec::new(), Vec::new());
    for import in &rows.imports {
        let mut meta = kinds::meta_of(import.meta.clone(), ctx.edition, &mut parts.left);
        if let Some(Value::Array(loose)) = meta.remove("costs") {
            for pair in loose {
                let Value::Array(pair) = pair else { continue };
                if let Ok([place, cost]) = <[Value; 2]>::try_from(pair) {
                    costs.push(((import.id, place_of(&place)), cost));
                }
            }
        }
        for key in SERVED {
            meta.remove(key);
        }
        if let Some(Value::Object(paid)) = meta.get("outOfPocket")
            && let Some(Value::Array(payments)) = paid.get("payments")
        {
            paid_by.extend(std::iter::repeat_n(Some(import.id), payments.len()));
        }
        merge(&mut out, if raw { meta } else { unversioned(meta) });
    }
    // as shown it says what couldn't be made here, never what an import brought along under that name
    if !raw {
        out.remove("tooMuch");
    }
    let sources = rows
        .imports
        .iter()
        .map(|i| (i.id.to_string(), source(i, ctx.edition)));
    out.insert("imports", Value::Object(sources.collect()));
    // the places of the four parts kept as rows
    out.insert("events", Value::Array(Vec::new()));
    out.insert("details", Value::Object(Map::new()));
    out.insert("labs", Value::Array(Vec::new()));
    out.insert("costs", Value::Array(Vec::new()));
    let mut records = Records {
        rest: out,
        ..Records::default()
    };

    let mut costed = BTreeSet::new();
    let mut details: Vec<(String, Value)> = Vec::new();
    records.events.reserve_exact(events.len());
    for (row, held) in rows.events.iter().zip(events) {
        parts.left += usize::from(held.body == Value::Null);
        let lost = lost::record(rows, row, &held.body, held.detail.as_ref());
        parts.passed.records.extend(lost);
        let body = kinds::body_of(held.body, ctx.edition, &mut parts.left);
        let day = match body.get("t") {
            Some(Value::Str(t)) => first(t, 10).to_owned(),
            _ => String::new(),
        };
        let mut event = Map::with_capacity(body.len() + 3);
        event.insert("id", int(row.id));
        for (key, value) in body {
            if raw || key.as_str() != VER {
                event.insert(key.as_str().to_owned(), value);
            }
        }
        event.insert("imp", int(row.import_id));
        let mut event = Event::read(event, &mut parts.unread);
        let mut read = |part, value: Option<Value>| {
            value
                .and_then(|v| kinds::read(part, v, ctx.edition, &mut parts.left))
                .filter(|v| matches!(v, Value::Object(_)))
        };
        let mut detail = read(Stored::Detail, held.detail);
        let cost = read(Stored::Cost, held.cost.clone());
        if !raw {
            let keys = keys_of(&event).into_iter().map(Value::Str).collect();
            event.rest.insert(IDENT, Value::Array(keys));
            parts.passed.any += usize::from(!kinds::RECORDS.contains(&&*event.kind));
            kinds::listable(&mut event, detail.as_mut());
        }
        if held.cost.is_some() {
            costed.insert(row.id);
        }
        if let Some(Value::Object(mut cost)) = cost {
            if !cost.get("d").is_some_and(|d| truthy(Some(d))) {
                cost.insert("d", Value::Str(day));
            }
            costs.push(((row.import_id, row.cost_seq), Value::Object(cost)));
        }
        if let Some(detail) = detail {
            details.push((row.id.to_string(), detail));
        }
        records.events.push(event);
    }
    records.details = details.into_iter().collect();
    // as each import listed them
    costs.sort_by_key(|(place, _)| *place);
    records.costs = costs.into_iter().map(|(_, cost)| cost).collect();
    // one import keeps its own order; several are interleaved by time
    if rows.imports.len() > 1 {
        records.events.sort_by(|a, b| {
            a.t.as_deref()
                .unwrap_or("")
                .cmp(b.t.as_deref().unwrap_or(""))
        });
        records.costs.sort_by_cached_key(|cost| match cost {
            Value::Object(cost) => cost
                .get("d")
                .filter(|d| truthy(Some(d)))
                .map_or_else(String::new, py_str),
            _ => String::new(),
        });
    }

    let mut drawn: HashMap<i64, Vec<Value>> = HashMap::new();
    for (row, held) in rows.results.iter().zip(results) {
        parts.left += usize::from(held.body == Value::Null);
        let point = kinds::read(Stored::Point, held.body, ctx.edition, &mut parts.left);
        if let Some(point) = point {
            drawn.entry(row.series_id).or_default().push(point);
        }
    }
    records.labs = labs(rows, series, drawn, ctx, raw, &mut parts);

    if raw {
        // each payment with the import it came from, so that an export's are still compared
        pocket::stamp(&mut records, &paid_by);
        marks(&mut records, rows, mode, &mut parts)?;
        exported(&mut records, rows, rev)?;
        let doses = logged(&mut records, rows, ctx, rev, &mut parts)?;
        listings(&mut records, rows, mode, rev)?;
        return Ok(Some(done(records, doses, parts)));
    }

    panels::group(&mut records.labs, &ctx.shelf.labs);
    visits::tidy(&mut records);
    let applied = apply::apply(&mut records, rows, None, ctx)?;
    for event in &mut records.events {
        // what tidying changed, kept only for the corrections to find their events
        event.rest.remove("orig");
    }
    same::apply(&mut records, rows, ctx)?;
    same::copies(&mut records, &points::not_same(&rows.same_results), ctx)?;
    same::unlisted(&mut records, applied.unlisted.as_ref(), ctx);
    same::word_flags(&mut records, applied.unlisted.as_ref(), ctx);
    for series in &mut records.labs {
        series.rest.remove(SAVED_AS);
    }
    parts.lab_ids = records
        .labs
        .iter_mut()
        .map(|s| s.rest.remove(IDENTS).unwrap_or(Value::Null))
        .collect();
    let choices = UnitChoices::of(&rows.unit_choices, ctx.pepper);
    units::name_apart(&mut records.labs, &choices, &ctx.shelf.labs);
    row_series(&mut records, ctx);
    match pocket::annotate(&mut records, rows, &paid_by, rev, ctx) {
        Err(LogicError::TooMuch(Limit::Costs)) => parts.left_out.push(Part::Costs),
        other => other?,
    }
    pocket::no_huge_money(&mut records);
    // without what is worked out of them, the typed plan years and bills are still there for what asks whether one is
    let stand_in = parts.left_out.contains(&Part::Costs);
    if stand_in {
        let unworked = plans::unworked(&records, rows, rev);
        records.rest.insert("oop", Value::Object(unworked));
    }
    let left = Left {
        files: &applied.files,
        hidden_keys: &applied.hidden_keys,
    };
    let mut work = held::Work::default();
    parts.filed = catalogue::annotate(&mut records, rows, left, ctx, &mut work)?;
    if let Some(Value::Array(problems)) = records.rest.get_mut("problems") {
        *problems = conditions::marked(problems);
    }
    appeals::annotate(&mut records, &rows.claim_appeals, &costed, rev);
    for event in &mut records.events {
        event.rest.remove(IDENT);
    }

    marks(&mut records, rows, mode, &mut parts)?;
    own(&mut records, rows, ctx, rev, &mut parts)?;
    let doses = logged(&mut records, rows, ctx, rev, &mut parts)?;
    listings(&mut records, rows, mode, rev)?;
    let names = map::lab_names(&records, &ctx.shelf.labs, &[]);
    let names = names
        .into_iter()
        .map(|(name, shown)| (name, Value::Str(shown)));
    records
        .rest
        .insert("labNames", Value::Object(names.collect()));
    units::annotate(&mut records, &ctx.shelf.labs);
    // an entry of a journal that couldn't be listed is there all the same
    let unlisted_journal = parts.left_out.contains(&Part::Journal);
    if unlisted_journal {
        let ids = rows.journal.iter().map(|row| {
            let mut entry = Map::new();
            entry.insert("id", int(row.id));
            Value::Object(entry)
        });
        records.rest.insert("journal", Value::Array(ids.collect()));
    }
    links::settle(&records, &mut parts.filed.links);
    if unlisted_journal {
        records.rest.remove("journal");
    }
    if stand_in {
        records.billed = docs_list::bills(&records);
        records.rest.remove("oop");
    }
    Ok(Some(done(records, doses, parts)))
}

/// The parts said to be left out, and the records with what is kept beside them
fn done(mut records: Records, doses: Vec<Dose>, parts: Parts) -> Assembled {
    if !parts.left_out.is_empty() {
        let said = parts.left_out.iter().map(|part| {
            let said = match part {
                Part::Costs => "costs",
                Part::FamilyHistory => "familyHistory",
                Part::Journal => "journal",
            };
            Value::Str(said.to_owned())
        });
        records.rest.insert("tooMuch", Value::Array(said.collect()));
    }
    Assembled::new(Arc::new(records), doses.into(), Arc::new(parts))
}

impl Assembled {
    pub(crate) fn new(records: Arc<Records>, doses: Arc<[Dose]>, parts: Arc<Parts>) -> Assembled {
        Assembled {
            records,
            doses,
            parts,
            page: OnceLock::new(),
            made: Mutex::default(),
        }
    }
}

/// Whether a profile with nothing imported has records of its own: medications, family history, follow-ups, records
/// requests, Costs' bills and plan years, or appeals. A medication or family row that is neither an entry nor what is
/// said of one of the records' is among them, so that it is said to be unread.
fn has_own(rows: &Rows) -> bool {
    let medication = |body: &Value| match body {
        Value::Object(b) => truthy(b.get("own")) || !matches!(b.get("key"), Some(Value::Str(_))),
        _ => true,
    };
    let relative = |body: &Value| match body {
        Value::Object(b) => truthy(b.get("own")) || !truthy(b.get("hidden")),
        _ => true,
    };
    rows.med_entries.iter().any(|r| medication(&r.body))
        || rows.family_entries.iter().any(|r| relative(&r.body))
        || !rows.followups.is_empty()
        || !rows.records_requests.is_empty()
        || !rows.cost_bills.is_empty()
        || !rows.cost_plans.is_empty()
        || !rows.claim_appeals.is_empty()
}

fn int(n: i64) -> Value {
    Value::Int(Int::Small(n))
}

/// A claim's place in its import's list, as it is ordered by
fn place_of(place: &Value) -> Option<i64> {
    match place {
        Value::Int(Int::Small(n)) => Some(*n),
        Value::Bool(b) => Some(i64::from(*b)),
        _ => None,
    }
}

/// The names of the importers, as each names itself
const IMPORTERS: [(&str, &str); 16] = [
    ("apple-health", "Apple Health (export.xml)"),
    ("bcbs", "Blue Cross Blue Shield claims (claims.json)"),
    ("carespace", "CareSpace / OncoEMR portal export"),
    ("ccda", "C-CDA health summary (XML)"),
    ("claims-csv", "Insurance claims spreadsheet (EOB CSV)"),
    ("csv", "Lab results spreadsheet (CSV)"),
    ("epic-mychart", "Epic MyChart export"),
    (
        "fhir",
        "FHIR records (Apple Health, Blue Button, patient portals)",
    ),
    ("payments-csv", "Payments spreadsheet (CSV)"),
    ("payments-firefly", "Firefly III"),
    ("payments-ofx", "OFX or QFX"),
    ("payments-qif", "QIF"),
    ("pdf-labs", "Lab report PDF (Quest, Labcorp)"),
    ("sanguity", "Sanguity data or export"),
    ("scan-labs", "Lab results read from a scanned report"),
    ("uhc", "UnitedHealthcare claims (claims.json)"),
];

/// The names the phone's review of an import gives
const PHONE_TITLES: [(&str, &str); 16] = [
    ("epic-mychart", "MyChart export"),
    ("sanguity", "Sanguity export"),
    ("ccda", "Health summary"),
    ("fhir", "Health records file"),
    ("apple-health", "Apple Health export"),
    ("carespace", "CareSpace export"),
    ("csv", "Lab results spreadsheet"),
    ("pdf-labs", "Lab report"),
    ("scan-labs", "Scanned lab report"),
    ("bcbs", "Blue Cross Blue Shield claims"),
    ("uhc", "UnitedHealthcare claims"),
    ("claims-csv", "Insurance claims spreadsheet"),
    ("payments-csv", "Payments spreadsheet"),
    ("payments-firefly", "Firefly III payments"),
    ("payments-ofx", "Bank or card statement"),
    ("payments-qif", "Bank or card statement"),
];

/// The format of a document added on Documents
const DOCUMENTS: &str = "documents";

/// What the page calls an import's source: the importer's name, or how the records got there
fn label<'a>(format: &'a str, origin: &str, edition: Edition) -> &'a str {
    let named = |names: &[(&str, &'static str)], key: &str| {
        names.iter().find(|(k, _)| *k == key).map(|&(_, v)| v)
    };
    let by_origin = named(&[("build", "Setup build"), ("manual", "Typed in")], origin);
    if edition == Edition::Phone {
        if format == DOCUMENTS {
            return "Scanned page";
        }
        if let (None, Some(title)) = (by_origin, named(&PHONE_TITLES, format)) {
            return title;
        }
    }
    if format == DOCUMENTS {
        return "Added on Documents";
    }
    by_origin
        .or_else(|| (format == FORMAT).then_some("Sanguity data file"))
        .or_else(|| named(&IMPORTERS, format))
        .unwrap_or(format)
}

/// An import as the records list it
fn source(import: &ImportRow, edition: Edition) -> Value {
    let text = |t: &str| Value::Str(t.to_owned());
    let mut map = Map::new();
    map.insert(
        "label",
        text(label(&import.format, &import.origin, edition)),
    );
    map.insert("origin", text(&import.origin));
    map.insert("format", text(&import.format));
    map.insert("at", int(import.at));
    map.insert("synced", import.synced.map_or(Value::Null, int));
    // the name a person gave it
    if let Some(name) = import.name.as_ref().filter(|name| !name.is_empty()) {
        map.insert("name", text(name));
    }
    Value::Object(map)
}

/// The lab series with their results, each charted under the lab it is taken as when read
fn labs(
    rows: &Rows,
    bodies: Vec<SeriesBody>,
    mut drawn: HashMap<i64, Vec<Value>>,
    ctx: &Ctx<'_>,
    raw: bool,
    parts: &mut Parts,
) -> Vec<Series> {
    let saved = map::saved(rows, bodies, ctx.edition, &mut parts.left);
    let refiled = if raw {
        map::Refiled::default()
    } else {
        map::refiled(rows, &saved, &ctx.shelf.labs, ctx.pepper)
    };
    parts.passed.any += refiled.passed;
    if !raw {
        parts.joined = map::joined_names(rows, &saved, &refiled);
    }
    let mut out = Vec::with_capacity(saved.len());
    for held in saved {
        let reported = map::reported(&held.body);
        let mut body = held.body;
        if !raw {
            body.remove(SRC_FMT);
        }
        body.insert("imp", int(held.import));
        let pts = drawn.remove(&held.id).unwrap_or_default();
        body.insert("pts", Value::Array(pts));
        let mut series = Series::read(body, &mut parts.unread);
        if !raw {
            let text = |t: &str| Value::Str(t.to_owned());
            let ident = vec![
                text(&reported),
                text(&units::loinc(&series).unwrap_or_default()),
                text(series.unit.as_deref().unwrap_or_default()),
                text(held.format.as_deref().unwrap_or_default()),
            ];
            let idents = Value::Array(vec![Value::Array(ident)]);
            series.rest.insert(IDENTS, idents);
            if let Some(shown) = refiled.shown(held.id) {
                // an empty name is a name all the same, and the series is charted under it
                if shown.is_empty() {
                    series.rest.insert("name", text(""));
                }
                let saved_as = std::mem::replace(&mut series.name, shown.into());
                series.rest.insert(SAVED_AS, text(&saved_as));
                if refiled.joined.contains_key(&held.id) {
                    let was = refiled.refiled.get(&held.id).map_or(&*saved_as, |s| s);
                    series.rest.insert(JOINED_FROM, text(was));
                }
            }
        }
        out.push(series);
    }
    // what is still held is of no series
    parts.passed.any += drawn.values().map(Vec::len).sum::<usize>();
    out
}

/// A list put into the records under its key, only where it holds something
fn put(records: &mut Records, key: &str, items: Vec<Value>) {
    if !items.is_empty() {
        records.rest.insert(key.to_owned(), Value::Array(items));
    }
}

fn objects(maps: Vec<Map>) -> Vec<Value> {
    maps.into_iter().map(Value::Object).collect()
}

/// The journal, where there is one to list
fn marks(
    records: &mut Records,
    rows: &Rows,
    mode: Mode,
    parts: &mut Parts,
) -> Result<(), LogicError> {
    match journal::listing(rows) {
        Ok(entries) => put(records, "journal", entries),
        // an export that lacked it would not say so
        Err(LogicError::TooMuch(Limit::Copies)) if mode == Mode::Shown => {
            parts.left_out.push(Part::Journal);
        }
        Err(e) => return Err(e),
    }
    Ok(())
}

/// What an export of the records as imported keeps of the profile's own entries, as they are stored
fn exported(records: &mut Records, rows: &Rows, rev: &Rev<'_>) -> Result<(), LogicError> {
    let entries = list::entries(&rows.med_entries, &|id| rev(Table("med_entries"), id))?;
    put(
        records,
        "medEntries",
        entries.into_iter().map(|e| Value::Object(e.0)).collect(),
    );
    put(records, "costPlans", objects(plans::kept(rows, rev)));
    put(records, "costBills", objects(plans::kept_bills(rows, rev)));
    put(records, "appeals", appeals::for_export(&rows.claim_appeals));
    let family = family::listing(rows, &|id| rev(Table("family_entries"), id));
    put(records, "familyEntries", family);
    Ok(())
}

/// The medications and the family history as the records and the profile's own entries give them
fn own(
    records: &mut Records,
    rows: &Rows,
    ctx: &Ctx<'_>,
    rev: &Rev<'_>,
    parts: &mut Parts,
) -> Result<(), LogicError> {
    let entries = list::entries(&rows.med_entries, &|id| rev(Table("med_entries"), id))?;
    let meds = list::list(records, &entries, ctx)?;
    let listed = meds.medications.iter().map(|m| Value::Object(m.write()));
    put(records, "medications", listed.collect());
    let hidden = meds.hidden.iter().map(|m| Value::Object(m.write()));
    put(records, "hiddenMeds", hidden.collect());
    parts.medications = meds.medications;
    lost::settle(&mut parts.passed.records, records);
    parts.passed.records.extend(lost::beside(rows));
    let names_none = |entry: &list::MedEntry| {
        !entry.0.get("own").is_some_and(|own| truthy(Some(own)))
            && !matches!(entry.0.get("key"), Some(Value::Str(_)))
    };
    parts.passed.medications =
        list::unlisted(records) + entries.iter().filter(|e| names_none(e)).count();
    let family = family::assembled(records, rows, &|id| rev(Table("family_entries"), id));
    // without the person's own entries and hidings the imports' wouldn't be what is shown
    records.rest.remove("familyHistory");
    match family {
        Ok(family) => {
            parts.passed.family = family.passed;
            put(records, "familyHistory", family.shown);
            put(records, "hiddenFamily", family.hidden);
        }
        Err(LogicError::TooMuch(Limit::Copies)) => parts.left_out.push(Part::FamilyHistory),
        Err(e) => return Err(e),
    }
    Ok(())
}

/// The reminders, then the place of the medication log, whose doses are kept beside the records
fn logged(
    records: &mut Records,
    rows: &Rows,
    ctx: &Ctx<'_>,
    rev: &Rev<'_>,
    parts: &mut Parts,
) -> Result<Vec<Dose>, LogicError> {
    let lines = schedule::listing(
        &rows.med_reminders,
        &|id| rev(Table("med_reminders"), id),
        ctx.edition,
    )?;
    let out = |table, columns: &[&'static str]| {
        let mut columns = columns.iter();
        columns.any(|column| rows.unread.of(table, column) > 0)
    };
    // the day a line changed is said by a count, and no row's is known once one can't be read
    let of_lines = ["id", "profile_id", "remind", "paused", "changed"];
    parts.passed.line |= out("med_reminders", &of_lines);
    parts.passed.numbers |= out("med_supply", &["id", "profile_id"]);
    parts.passed.dose |= out("med_doses", &["id", "profile_id"]);
    let listed: BTreeSet<i64> = lines.iter().filter_map(id_of).collect();
    let running = || rows.med_reminders.iter().filter(|r| r.paused == 0);
    let left = running().filter(|r| !listed.contains(&r.id));
    let left = left.map(|r| (r.id, medication_of(&r.body)));
    parts.passed.lines.extend(left);
    let lost = running().filter(|r| listed.contains(&r.id) && schedule::lost(&r.body));
    let lost = lost.map(|r| (r.id, medication_of(&r.body)));
    parts.passed.amounts = parts.passed.lines.iter().cloned().chain(lost).collect();
    put(records, "reminders", lines);
    records.rest.insert("doses", Value::Null);
    doses(&rows.med_doses, &|id| rev(Table("med_doses"), id), ctx)
}

fn id_of(line: &Value) -> Option<i64> {
    match line {
        Value::Object(line) => match line.get("id") {
            Some(Value::Int(Int::Small(id))) => Some(*id),
            _ => None,
        },
        _ => None,
    }
}

/// The medication a schedule line's body names
fn medication_of(body: &Value) -> Option<String> {
    match body {
        Value::Object(body) => match body.get("med") {
            Some(Value::Str(med)) if !med.is_empty() => Some(med.clone()),
            _ => None,
        },
        _ => None,
    }
}

/// The supply settings, follow-ups and records requests
fn listings(
    records: &mut Records,
    rows: &Rows,
    mode: Mode,
    rev: &Rev<'_>,
) -> Result<(), LogicError> {
    let supply = supply::listing(&rows.med_supply, &|id| rev(Table("med_supply"), id))?;
    put(records, "supply", supply);
    let followups = followups::listing(rows, &|id| rev(Table("followups"), id));
    put(records, "followups", followups);
    let requests = match mode {
        Mode::AsImported => requests::kept(rows),
        Mode::Shown => requests::listing(rows, &|id| rev(Table("records_requests"), id)),
    };
    put(records, "requests", requests);
    Ok(())
}

/// Each result row the drawer lists is named with the lab series its result is in: a result's details get "series", a
/// name or null for each row. A lab event others were merged into, or one of two lab days of an import and day, says
/// the series its rows' results are in, in its "folded".
fn row_series(records: &mut Records, ctx: &Ctx<'_>) {
    let mut found: IndexMap<(i64, usize), Value> = IndexMap::new();
    {
        let mut drawer = Drawer::of(records, ctx);
        if drawer.is_empty() {
            return;
        }
        for series in &records.labs {
            if truthy(series.rest.get("watch")) {
                continue;
            }
            let canon = units::canon(series, &ctx.shelf.labs);
            let name = match &*series.name {
                "" => series.rest.get("name").cloned().unwrap_or(Value::Null),
                name => Value::Str(name.to_owned()),
            };
            for point in &series.points {
                if let Some(at) = drawer.row_of(series, &canon, &Held::point(point)) {
                    let named = found.entry(at).or_insert_with(|| name.clone());
                    if *named != name {
                        *named = Value::Null;
                    }
                }
            }
        }
    }
    let mut by: IndexMap<i64, BTreeMap<usize, Value>> = IndexMap::new();
    for ((event, row), name) in found {
        by.entry(event).or_default().insert(row, name);
    }
    for (event, names) in &by {
        if let Some(Value::Object(detail)) = records.details.get_mut(&event.to_string())
            && let Some(Value::Array(rows)) = detail.get("rows")
        {
            let series = (0..rows.len()).map(|r| names.get(&r).cloned().unwrap_or(Value::Null));
            let series = Value::Array(series.collect());
            detail.insert("series", series);
        }
    }
    merged_series(records, &by, ctx.edition);
    lab_day_series(records, &by, ctx.edition);
}

type RowNames = IndexMap<i64, BTreeMap<usize, Value>>;

/// A value as a key that tells it from any other
fn told(value: &Value) -> String {
    let style = Style {
        ascii: false,
        sort_keys: true,
        compact: true,
    };
    json::write(value, style)
}

fn texts<'a>(names: impl IntoIterator<Item = &'a String>) -> Value {
    Value::Array(names.into_iter().map(|n| Value::Str(n.clone())).collect())
}

/// How often a lab event says the series of one import and time at most
const SAID_MAX: usize = 4;

/// A lab event others were merged into: each of those with the series its rows' results are in, so that its lab day
/// counts them
fn merged_series(records: &mut Records, by: &RowNames, edition: Edition) {
    for event in &mut records.events {
        if &*event.kind != "labitem" || !truthy(event.rest.get(FOLDED)) {
            continue;
        }
        let detail = records.details.get(&event.id.to_string());
        let came = rows_from(event, detail.unwrap_or(&Value::Null));
        let own = by.get(&event.id);
        let mut names: HashMap<String, BTreeSet<String>> = HashMap::new();
        for (row, (import, time)) in came.into_iter().enumerate() {
            if let Some(Value::Str(name)) = own.and_then(|own| own.get(&row))
                && !name.is_empty()
            {
                let of = told(&Value::Array(vec![import, time]));
                names.entry(of).or_default().insert(name.clone());
            }
        }
        // one that counts them takes each series once, so the first few of an import and time say them all
        let mut said: HashMap<String, usize> = HashMap::new();
        let folded = folded(event, edition).into_iter().filter_map(|came| {
            let Value::Array(came) = came else {
                return None;
            };
            let mut came = came.into_iter();
            let (import, time) = (came.next()?, came.next()?);
            let of = told(&Value::Array(vec![import.clone(), time.clone()]));
            let named = names.get(&of).filter(|_| {
                let said = said.entry(of.clone()).or_default();
                *said += 1;
                *said <= SAID_MAX
            });
            let names = texts(named.into_iter().flatten());
            Some(Value::Array(vec![import, time, names]))
        });
        let folded = folded.collect();
        event.rest.insert(FOLDED, Value::Array(folded));
    }
}

/// Of two lab days with lab events of one import and day, each lab event says the series of its results, so that they
/// are the lab day's that lists it
fn lab_day_series(records: &mut Records, by: &RowNames, edition: Edition) {
    let items: HashMap<String, usize> = records
        .events
        .iter()
        .enumerate()
        .filter(|(_, e)| &*e.kind == "labitem")
        .map(|(at, e)| (e.id.to_string(), at))
        .collect();
    let said = |e: &Event, key: &str| e.get(key).map_or(Value::Null, |v| v.into_owned());
    // by import and day: each lab day's lab events
    let mut days: IndexMap<String, IndexMap<i64, Vec<usize>>> = IndexMap::new();
    for day in records.events.iter().filter(|e| &*e.kind == "lab") {
        let Some(Value::Object(detail)) = records.details.get(&day.id.to_string()) else {
            continue;
        };
        let Some(Value::Array(ids)) = detail.get("ids") else {
            continue;
        };
        let mut listed = HashSet::new();
        for &at in ids.iter().filter_map(|id| items.get(&py_str(id))) {
            if let Some(item) = records.events.get(at)
                && listed.insert(at)
            {
                let t = item.t.as_deref().unwrap_or_default();
                let of = Value::Array(vec![said(item, "imp"), Value::Str(first(t, 10).to_owned())]);
                let days = days.entry(told(&of)).or_default();
                days.entry(day.id).or_default().push(at);
            }
        }
    }
    // each lab event, and how many of those lab days list it
    let mut shared: IndexMap<usize, usize> = IndexMap::new();
    for days in days.values().filter(|days| days.len() > 1) {
        for &at in days.values().flatten() {
            *shared.entry(at).or_default() += 1;
        }
    }
    for (at, times) in shared {
        let Some(event) = records.events.get_mut(at) else {
            continue;
        };
        let detail = records.details.get(&event.id.to_string());
        let came = rows_from(event, detail.unwrap_or(&Value::Null));
        let (import, time) = (said(event, "imp"), said(event, "t"));
        let own = (import.clone(), time.clone());
        let names: BTreeSet<String> = by
            .get(&event.id)
            .into_iter()
            .flatten()
            .filter_map(|(row, name)| match name {
                Value::Str(name) if !name.is_empty() && came.get(*row) == Some(&own) => {
                    Some(name.clone())
                }
                _ => None,
            })
            .collect();
        if names.is_empty() {
            continue;
        }
        let mut folded = folded(event, edition);
        let one = Value::Array(vec![import, time, texts(&names)]);
        // one that counts them takes each once, so a few say it: not one for every lab day a record lists it in
        folded.extend(std::iter::repeat_n(one, times.min(SAID_MAX)));
        event.rest.insert(FOLDED, Value::Array(folded));
    }
}
