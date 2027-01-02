//! An import changed after it was saved, and what an import changes of earlier ones

use std::cell::Cell;
use std::collections::btree_map::Entry as Slot;
use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};
use std::fmt;

use pycompat::json::{Object, Value, py_str, truthy};
use pycompat::text::{join_words, lower, strip};
use records::assemble::source_label;
use records::base::names::VER;
use records::keys::marks::{edit_target, point_key, shown};
use records::keys::medication::med_key;
use records::labs::map::series_body;
use records::review::plan::{Dups, Rewrite, Update, row_record, row_version, stable_source};
use store::activity::Action;
use store::files::ProfileFile;
use store::rows::ProfileId;
use store::rows::install::{connections, sync_changes};
use store::rows::people::Role;
use store::rows::records::{edits, events, imports, results, series};
use store::sealed::{Kept, Sealed};
use store::tx::{Read, Write};
use store::undo::{Changed, previous};

use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Done, Kind, Said};
use crate::gate::{self, Need};
use crate::imports::documents::{Known, index, link};
use crate::imports::rows::{Stored, another};

/// The longest name an import is given
const NAME_MAX: usize = 80;
/// The kinds of a medication's listing and fill
pub(super) const MEDICATIONS: [&str; 2] = ["med", "rx"];
/// What a write owes from a [`change`] that renames a medication to the [`moved`] that follows it up
const UNMOVED: &str = "what hangs on a renamed medication";

/// What an import is called after a rename
pub struct Renamed {
    /// Its importer's label
    pub label: String,
    /// The person's own name for it, where it has one
    pub name: Option<String>,
}

/// The name can be a record's text
impl fmt::Debug for Renamed {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Renamed")
    }
}

/// Gives an import its own name, shown in place of its importer's label, or with an empty one takes it away
pub fn rename(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    import: i64,
    name: &str,
) -> Result<Done<Renamed>, ActionError> {
    gate::act(d, c, Need::Role(p, Role::Editor), |w| {
        let row = imports::get(w, p, import)?
            .ok_or_else(|| Said::new(Kind::Gone, "There's no such import in this profile."))?;
        let mut name = Some(join_words(name)).filter(|name| !name.is_empty());
        if name
            .as_ref()
            .is_some_and(|n| n.chars().nth(NAME_MAX).is_some())
        {
            let words = "A source's name can be at most 80 characters.";
            return Err(Said::new(Kind::Wrong, words).into());
        }
        let label = source_label(&row.format, &row.origin, d.edition).to_owned();
        if name.as_ref() == Some(&label) {
            name = None;
        }
        imports::update(w, p, import, &[imports::Change::Name(name.as_ref())])?;
        w.bump(p)?;
        let detail: Object = [
            ("import", Value::Int(pycompat::json::Int::Small(import))),
            ("label", Value::Str(label.clone())),
            ("named", Value::Bool(name.is_some())),
        ]
        .into_iter()
        .collect();
        gate::log(d, w, c, Some(p), Action::Source, &Value::Object(detail))?;
        Ok(Renamed { label, name })
    })
}

/// What an upload was found to hold of records the profile has
pub(crate) struct Found<'a> {
    /// The upload, as the review holds it
    pub(crate) data: &'a Value,
    pub(crate) dups: &'a Dups,
    /// The file a document link of the upload names
    pub(crate) stored: &'a dyn Fn(&str) -> Option<ProfileFile>,
}

/// What [`change`] did, for what is to follow it
#[must_use]
pub(crate) struct Written {
    import: i64,
    profile: ProfileId,
    /// How many records it wrote
    pub(crate) written: usize,
    /// Whether a medication was renamed and [`moved`] is still to be called
    owes: Cell<bool>,
}

/// A part of an object, null where there is none
fn of<'a>(value: &'a Value, key: &str) -> &'a Value {
    match value {
        Value::Object(map) => map.get(key).unwrap_or(&Value::Null),
        _ => &Value::Null,
    }
}

fn items(value: &Value) -> &[Value] {
    match value {
        Value::Array(items) => items,
        _ => &[],
    }
}

fn object_or_empty(value: Value) -> Object {
    match value {
        Value::Object(map) => map,
        _ => Object::new(),
    }
}

fn text(value: &Value) -> &str {
    match value {
        Value::Str(s) => s,
        _ => "",
    }
}

fn int(n: i64) -> Value {
    Value::Int(pycompat::json::Int::Small(n))
}

/// What a stored body holds. One that can't be read stops the write
fn opened(r: &Read<'_>, sealed: &Sealed<Kept>) -> Result<Value, ActionError> {
    match r.open(sealed) {
        Ok(Kept(value)) => Ok(value),
        Err(_) => Err(ActionError::Unreadable),
    }
}

fn opened_if(r: &Read<'_>, sealed: Option<&Sealed<Kept>>) -> Result<Value, ActionError> {
    sealed.map_or(Ok(Value::Null), |sealed| opened(r, sealed))
}

/// The events [`change`] rewrites, each with what it'll be, in the order it takes them
fn rewritten<'a>(
    r: &Read<'_>,
    p: ProfileId,
    dups: &'a Dups,
) -> Result<Vec<(events::Row, &'a Rewrite)>, ActionError> {
    let mut out = Vec::new();
    for event in &dups.changed.events {
        for rewrite in dups.changed.rows.get(event).into_iter().flatten() {
            if let Some(row) = events::get(r, p, rewrite.id)? {
                out.push((row, rewrite));
            }
        }
    }
    Ok(out)
}

/// Whether [`change`] gives a medication's listing or fill another name, so that what hangs on it is to follow
pub(crate) fn renames(w: &Write<'_>, p: ProfileId, found: &Found<'_>) -> Result<bool, ActionError> {
    for (row, rewrite) in rewritten(w, p, found.dups)? {
        if renamed(&opened(w, &row.body)?, &rewrite.body) {
            return Ok(true);
        }
    }
    Ok(false)
}

/// Whether a medication's listing or fill that said `old` is named otherwise by `new`
fn renamed(old: &Value, new: &Object) -> bool {
    let kind = |v: &Value| MEDICATIONS.contains(&text(v));
    let medication = kind(of(old, "k")) || new.get("k").is_some_and(kind);
    let title = new.get("title").map_or("", text);
    medication && med_key(text(of(old, "title"))) != med_key(title)
}

/// Keeps with import `import` what event `event` was before it changed it
fn keep(
    w: &Write<'_>,
    p: ProfileId,
    import: i64,
    event: Option<i64>,
    list: Option<i64>,
    was: Object,
) -> Result<i64, ActionError> {
    let new = sync_changes::New {
        id: None,
        import_id: import,
        event_id: event,
        meta_import: list,
        previous: &Kept(Value::Object(was)),
    };
    Ok(sync_changes::insert(w, p, &new)?)
}

fn pairs<const N: usize>(pairs: [(&str, Value); N]) -> Object {
    pairs.into_iter().map(|(k, v)| (k.to_owned(), v)).collect()
}

fn is_file(detail: &Value) -> bool {
    matches!(of(detail, "type"), Value::Str(t) if t == "file")
}

/// A document link keeps the document it points at: what the source sends names a file of its own (`sync._file_url`)
fn file_url(old: &Value, new: &Value) -> Value {
    let mut out = new.clone();
    if is_file(old)
        && is_file(new)
        && let Value::Object(out) = &mut out
    {
        out.insert("url", of(old, "url").clone());
    }
    out
}

/// Writes the records here that their source sends again saying something else, keeping what each was, and says how
/// many. Only what the review found to be newer is among them. Where [`renames`] says a medication is renamed, the
/// caller lists the medications before this and has what hangs on them follow after it, then [`moved`], without which
/// the write is not saved
pub(crate) fn change(
    d: &Desk,
    w: &Write<'_>,
    p: ProfileId,
    stored: &Stored,
    found: &Found<'_>,
) -> Result<Written, ActionError> {
    write_changes(d, w, p, stored, found).inspect_err(|_| w.spoil())
}

/// [`change`]
fn write_changes(
    d: &Desk,
    w: &Write<'_>,
    p: ProfileId,
    stored: &Stored,
    found: &Found<'_>,
) -> Result<Written, ActionError> {
    let import = stored.import(p)?;
    let mut written = 0;
    let mut unmoved = false;
    for (row, rewrite) in rewritten(w, p, found.dups)? {
        let old_body = opened(w, &row.body)?;
        unmoved |= renamed(&old_body, &rewrite.body);
        let old_detail = opened_if(w, row.detail.as_ref())?;
        let old_cost = opened_if(w, row.cost.as_ref())?;
        let mut detail = file_url(&old_detail, &rewrite.detail);
        // an address the app didn't give is never stored: the one here stays, else the sent file is made a document
        let keeps = is_file(&old_detail) && truthy(of(&old_detail, "url"));
        if is_file(&rewrite.detail) && !keeps && truthy(of(&rewrite.detail, "url")) {
            let mut one: Object = pairs([("x", rewrite.detail.clone())]);
            let made = index(d, w, p, &mut one, found.stored, &mut Known::new())?;
            link(w, p, import, &made.docs)?;
            detail = one.get("x").cloned().unwrap_or(Value::Null);
        }
        let was = pairs([
            ("body", old_body),
            ("detail", old_detail),
            ("cost", old_cost),
        ]);
        keep(w, p, import, Some(row.id), None, was)?;
        stored.made().event(&rewrite.body);
        stored.made().detail(&detail);
        let body = Kept(Value::Object(rewrite.body.clone()));
        let detail = (detail != Value::Null).then(|| Kept(detail));
        let cost = (rewrite.cost != Value::Null).then(|| Kept(rewrite.cost.clone()));
        let changes = [
            events::Change::Body(&body),
            events::Change::Detail(detail.as_ref()),
            events::Change::Cost(cost.as_ref()),
            events::Change::CostSeq(Some(row.cost_seq.unwrap_or(0))),
        ];
        events::update(w, p, row.id, &changes)?;
        written += 1;
    }
    written += lists(w, p, import, found.dups)?;
    if written > 0 {
        w.bump(p)?;
    }
    if unmoved {
        w.owe(UNMOVED);
    }
    Ok(Written {
        import,
        profile: p,
        written,
        owes: Cell::new(unmoved),
    })
}

/// `preview._server`: a server's address as it is compared
fn server(address: &str) -> String {
    lower(strip(address).trim_end_matches('/'))
}

/// The other server an entry's version names; empty where it names none, or its connection's own (`records._server_of`)
fn server_of(entry: &Value, base: &str) -> String {
    let named = server(stable_source(Some(of(of(entry, VER), "server"))));
    if named == server(base) {
        String::new()
    } else {
        named
    }
}

/// A list's entries by key: where each stands, and of which server it is. So that finding the one a change is of, and
/// how many share its key, doesn't take a walk of the list
#[derive(Default)]
struct Slots(HashMap<String, Keyed>);

/// The places of one key's entries, all of them and by server
#[derive(Default)]
struct Keyed {
    all: BTreeSet<usize>,
    by_server: HashMap<String, BTreeSet<usize>>,
}

impl Slots {
    fn of(list: &[Value], base: &str) -> Slots {
        let mut slots = Slots::default();
        for (at, entry) in list.iter().enumerate() {
            slots.put(at, entry, base);
        }
        slots
    }

    fn put(&mut self, at: usize, entry: &Value, base: &str) {
        if let Value::Str(key) = of(entry, "key") {
            let keyed = self.0.entry(key.clone()).or_default();
            keyed.all.insert(at);
            let of_server = keyed.by_server.entry(server_of(entry, base));
            of_server.or_default().insert(at);
        }
    }

    fn take(&mut self, at: usize, entry: &Value, base: &str) {
        if let Value::Str(key) = of(entry, "key")
            && let Some(keyed) = self.0.get_mut(key)
        {
            keyed.all.remove(&at);
            if let Some(of_server) = keyed.by_server.get_mut(&server_of(entry, base)) {
                of_server.remove(&at);
            }
        }
    }

    /// Which entry of `key` a change is of (`sync._slot`): the first naming `named`, else the first of its
    /// connection's own, else the first
    fn slot(&self, key: &str, named: &str) -> Option<usize> {
        let keyed = self.0.get(key)?;
        [named, ""]
            .iter()
            .find_map(|want| keyed.by_server.get(*want).and_then(|of| of.first()))
            .or_else(|| keyed.all.first())
            .copied()
    }

    /// Whether more than one entry has this key
    fn shared(&self, key: &str) -> bool {
        self.0.get(key).is_some_and(|keyed| keyed.all.len() > 1)
    }
}

/// The list at `path` ("problems", "outOfPocket.payments") of an import's lists
fn list_at<'a>(meta: &'a mut Object, path: &str) -> Option<&'a mut Vec<Value>> {
    let found = match path.split_once('.') {
        Some((top, sub)) => match meta.get_mut(top) {
            Some(Value::Object(holder)) => holder.get_mut(sub),
            _ => None,
        },
        None => meta.get_mut(path),
    };
    match found {
        Some(Value::Array(list)) => Some(list),
        _ => None,
    }
}

/// Writes the entries of the profile's lists that their source sends again into the imports that hold them, keeping
/// what each was, and says how many (`sync._apply_meta`)
fn lists(w: &Write<'_>, p: ProfileId, import: i64, dups: &Dups) -> Result<usize, ActionError> {
    let changed = &dups.changed;
    let mut entries: Vec<_> = changed
        .entries
        .iter()
        .filter(|((path, n), _)| changed.meta.get(path).is_some_and(|of| of.contains(n)))
        .collect();
    entries.sort_by(|a, b| a.0.cmp(b.0));
    if entries.is_empty() {
        return Ok(0);
    }
    // the server of the connection whose pull saved each import
    let mut bases: HashMap<i64, String> = HashMap::new();
    for row in imports::of_profile(w, p)? {
        let row = row?;
        if let Some(connection) = row.connection_id
            && let Some(connection) = connections::get(w, p, connection)?
        {
            bases.insert(row.id, connection.fhir_base);
        }
    }
    // each import's lists, opened once and written once
    let mut metas: BTreeMap<i64, Opened> = BTreeMap::new();
    let mut written = 0;
    for ((path, _), entry) in entries {
        let opened_meta = match metas.entry(entry.import) {
            Slot::Occupied(had) => had.into_mut(),
            Slot::Vacant(free) => {
                let row = imports::get(w, p, entry.import)?.ok_or(ActionError::Unreadable)?;
                let meta = object_or_empty(opened_if(w, row.meta.as_ref())?);
                free.insert(Opened {
                    meta,
                    listed: HashMap::new(),
                    held: false,
                })
            }
        };
        let base = [import, entry.import]
            .iter()
            .find_map(|i| bases.get(i))
            .map_or("", String::as_str);
        let Some(list) = list_at(&mut opened_meta.meta, path) else {
            continue;
        };
        opened_meta.held = true;
        let slots = opened_meta
            .listed
            .entry(path.as_str())
            .or_insert_with(|| Slots::of(list, base));
        let named = server_of(&entry.entry, base);
        let Some(at) = slots.slot(&entry.key, &named) else {
            continue;
        };
        let two = slots.shared(&entry.key);
        let Some(held) = list.get_mut(at) else {
            continue;
        };
        let before = std::mem::replace(held, entry.entry.clone());
        slots.take(at, &before, base);
        slots.put(at, &entry.entry, base);
        let mut was = pairs([
            ("path", Value::Str(path.clone())),
            ("key", Value::Str(entry.key.clone())),
            ("entry", before),
        ]);
        if two {
            // which of them this wrote, as it says now
            was.insert("server", Value::Str(named));
        }
        keep(w, p, import, None, Some(entry.import), was)?;
        written += 1;
    }
    for (target, opened_meta) in metas {
        if opened_meta.held {
            let meta = Kept(Value::Object(opened_meta.meta));
            imports::update(w, p, target, &[imports::Change::Meta(Some(&meta))])?;
        }
    }
    Ok(written)
}

/// One import's lists as the entries are written into them
struct Opened<'a> {
    meta: Object,
    /// By path, once looked in
    listed: HashMap<&'a str, Slots>,
    /// Whether it holds a list that was looked in, and so is written back
    held: bool,
}

/// The corrections of results' dates, by what each finds its result by
pub(crate) struct Dated {
    edits: HashMap<String, i64>,
    /// The parts of what the corrections find their results by, each result's time among them
    times: HashSet<String>,
    /// Of each series looked in, what its results' keys are made of besides themselves
    series: HashMap<i64, Value>,
    /// How many series were opened
    pub(crate) opened: usize,
}

/// A series' key, name and unit
fn keyed(body: &Object) -> Value {
    let fields = ["key", "name", "unit"].into_iter();
    let kept = fields.filter_map(|field| Some((field, body.get(field)?.clone())));
    Value::Object(kept.collect())
}

impl Dated {
    pub(crate) fn of(r: &Read<'_>, p: ProfileId) -> Result<Dated, ActionError> {
        let mut found = HashMap::new();
        let mut times = HashSet::new();
        for row in edits::of_profile(r, p)? {
            let row = row?;
            if row.action == "result_day" {
                let key = r
                    .open(&row.target_key)
                    .map_err(|_| ActionError::Unreadable)?;
                // every part of it: which is the time can't be told where a name holds what parts them
                times.extend(key.split('\u{1f}').map(str::to_owned));
                found.entry(row.target).or_insert(row.id);
            }
        }
        Ok(Dated {
            edits: found,
            times,
            series: HashMap::new(),
            opened: 0,
        })
    }

    /// Before result `result` is given what its source says of it now: the person's correction of its date, found by
    /// its value as reported, goes with it. Not where its time is another too: its source moved it
    /// (`edits.follow_result`)
    pub(crate) fn follow(
        &mut self,
        d: &Desk,
        w: &Write<'_>,
        p: ProfileId,
        result: i64,
        now: &Value,
    ) -> Result<(), ActionError> {
        if self.edits.is_empty() {
            return Ok(());
        }
        let Some(row) = results::get(w, p, result)? else {
            return Ok(());
        };
        let was = opened(w, &row.body)?;
        let (Value::Array(a), Value::Array(b)) = (&was, now) else {
            return Ok(());
        };
        let (Some(before), Some(after)) = (a.first(), b.first()) else {
            return Ok(());
        };
        let before = py_str(before);
        // only of a time a correction names is the series read, whose name can be long
        if before != py_str(after) || !self.times.contains(&before) {
            return Ok(());
        }
        if !self.series.contains_key(&row.series_id) {
            let Some(line) = series::get(w, p, row.series_id)? else {
                return Ok(());
            };
            self.opened += 1;
            let mut left = 0;
            let body = series_body(opened(w, &line.body)?, d.edition, &mut left);
            let kept = keyed(&body.unwrap_or_default());
            self.series.insert(row.series_id, kept);
        }
        let Some(line) = self.series.get(&row.series_id) else {
            return Ok(());
        };
        let key = |point: &Value| point_key(line, point).map_err(|_| ActionError::Unreadable);
        let (old, new) = (key(&was)?, key(now)?);
        if old == new {
            return Ok(());
        }
        let target = edit_target(d.pepper(), &new);
        if self.edits.contains_key(&target) {
            return Ok(());
        }
        let Some(edit) = self.edits.remove(&edit_target(d.pepper(), &old)) else {
            return Ok(());
        };
        let Some(held) = edits::get(w, p, edit)? else {
            return Ok(());
        };
        let mut value = object_or_empty(opened_if(w, held.value.as_ref())?);
        let mut had = object_or_empty(value.get("was").cloned().unwrap_or(Value::Null));
        had.insert("value", Value::Str(shown(b)));
        value.insert("was", Value::Object(had));
        let value = Kept(Value::Object(value));
        let changes = [
            edits::Change::Target(&target),
            edits::Change::TargetKey(&new),
            edits::Change::Value(Some(&value)),
        ];
        edits::update(w, p, edit, &changes)?;
        self.edits.insert(target, edit);
        Ok(())
    }
}

/// One result the upload sends again: its series' mark ([`Counts::series`]), its point there, and what it updates here
type Sent<'a> = (u64, &'a Value, &'a Update);

/// The changes import `import` has kept so far, by the event each is of
fn kept_of(r: &Read<'_>, p: ProfileId, import: i64) -> Result<HashMap<i64, i64>, ActionError> {
    let mut out = HashMap::new();
    for row in previous(r, p, Changed::ByImport(import))? {
        let row = row?;
        if let Some(event) = row.event_id {
            out.entry(event).or_insert(row.id);
        }
    }
    Ok(out)
}

/// Writes the results here that their source sends again, and their rows, keeping what each was, and says how many of
/// the upload's updated one. `rows`: false where each one's row is replaced whole, as a source's pull does
pub(crate) fn update(
    d: &Desk,
    w: &Write<'_>,
    p: ProfileId,
    stored: &Stored,
    found: &Found<'_>,
    rows: bool,
) -> Result<usize, ActionError> {
    write_updates(d, w, p, stored, found, rows).inspect_err(|_| w.spoil())
}

/// [`update`]
fn write_updates(
    d: &Desk,
    w: &Write<'_>,
    p: ProfileId,
    stored: &Stored,
    found: &Found<'_>,
    rows: bool,
) -> Result<usize, ActionError> {
    let import = stored.import(p)?;
    // nothing is written, and nothing said to have changed
    if found.dups.updates.is_empty() {
        return Ok(0);
    }
    let labs = items(of(found.data, "labs"));
    let details = of(found.data, "details");
    let sent_by: HashMap<String, &Value> = items(of(found.data, "events"))
        .iter()
        .filter(|e| matches!(e, Value::Object(m) if m.contains_key("id")))
        .map(|e| (py_str(of(e, "id")), e))
        .collect();

    // by the event of each one's row, in the order they are met
    let mut order: Vec<i64> = Vec::new();
    let mut by_event: HashMap<i64, Vec<Sent<'_>>> = HashMap::new();
    let mut count = 0;
    for (&i, points) in &found.dups.updates {
        let series = labs.get(i).ok_or(ActionError::Unreadable)?;
        let named = match series {
            Value::Object(series) => series,
            _ => &Object::new(),
        };
        let alike = stored.made().series(&d.shelf.labs, d.edition, named);
        for (&n, updates) in points {
            count += 1;
            let point = items(of(series, "pts"))
                .get(n)
                .ok_or(ActionError::Unreadable)?;
            for u in updates {
                let of_event = by_event.entry(u.event).or_default();
                if of_event.is_empty() {
                    order.push(u.event);
                }
                of_event.push((alike, point, u));
            }
        }
    }

    let mut dated = Dated::of(w, p)?;
    let mut kept = kept_of(w, p, import)?;
    let mut wrote = HashSet::new();
    for event in order {
        let Some(row) = events::get(w, p, event)? else {
            continue;
        };
        let detail = opened_if(w, row.detail.as_ref())?;
        let mut after = detail.clone();
        let mut body = object_or_empty(opened(w, &row.body)?);
        let mut before = Vec::new();
        // which version each row is now, for a later upload to tell whether it's older
        let mut versions = Object::new();
        for &(alike, point, u) in by_event.get(&event).into_iter().flatten() {
            let Some(result) = results::get(w, p, u.result)? else {
                continue;
            };
            let was = opened(w, &result.body)?;
            before.push(Value::Array(vec![int(u.result), was]));
            dated.follow(d, w, p, u.result, point)?;
            stored.made().point(d.edition, alike, point);
            let point = Kept(point.clone());
            results::update(w, p, u.result, &[results::Change::Body(&point)])?;
            let Some((from, n)) = u.at.as_ref().filter(|_| rows) else {
                continue;
            };
            let sent = items(of(of(details, from), "rows"));
            let Some(new) = sent.get(*n) else {
                continue;
            };
            let Value::Object(after) = &mut after else {
                continue;
            };
            let Some(held) = after.get_mut("rows").and_then(|rows| match rows {
                Value::Array(rows) => rows.get_mut(u.row),
                _ => None,
            }) else {
                continue;
            };
            *held = new.clone();
            let event = sent_by.get(from).copied().unwrap_or(&Value::Null);
            let (_, own) = row_record(None, of(details, from), *n);
            let got = row_version(event, own.as_deref(), *n);
            let (_, own) = row_record(None, &detail, u.row);
            let mut version = pairs([("of", Value::Str(String::new()))]);
            for (k, v) in got.iter() {
                version.insert(k.as_str().to_owned(), v.clone());
            }
            let row = own.unwrap_or_else(|| format!("#{}", u.row));
            versions.insert(row, Value::Object(version));
        }
        if before.is_empty() {
            continue;
        }
        if let Some(&change) = kept.get(&event) {
            let held = sync_changes::get(w, p, change)?.ok_or(ActionError::Unreadable)?;
            let mut held = object_or_empty(opened(w, &held.previous)?);
            let mut all = items(held.get("results").unwrap_or(&Value::Null)).to_vec();
            all.append(&mut before);
            held.insert("results", Value::Array(all));
            let held = Kept(Value::Object(held));
            sync_changes::update(w, p, change, &[sync_changes::Change::Previous(&held)])?;
        } else {
            let was = pairs([
                ("body", opened(w, &row.body)?),
                ("detail", detail.clone()),
                ("cost", opened_if(w, row.cost.as_ref())?),
                ("results", Value::Array(before)),
            ]);
            kept.insert(event, keep(w, p, import, Some(event), None, was)?);
        }
        wrote.insert(event);
        if after != detail || !versions.is_empty() {
            if !versions.is_empty() {
                let mut version = object_or_empty(body.get(VER).cloned().unwrap_or(Value::Null));
                let mut rows = object_or_empty(version.get("rows").cloned().unwrap_or(Value::Null));
                for (k, v) in versions.iter() {
                    rows.insert(k.as_str().to_owned(), v.clone());
                }
                version.insert("rows", Value::Object(rows));
                body.insert(VER, Value::Object(version));
            }
            let body = Kept(Value::Object(body));
            let after = (after != Value::Null).then(|| Kept(after));
            let changes = [
                events::Change::Body(&body),
                events::Change::Detail(after.as_ref()),
            ];
            events::update(w, p, event, &changes)?;
        }
    }
    w.bump(p)?;
    Ok(count)
}

/// Two records of what followed as one: each item's id, first "from" and last "to" (`medications.merged`)
fn merged(earlier: Option<&Value>, later: &Object) -> Object {
    let mut out: Vec<(String, Vec<[Value; 3]>)> = Vec::new();
    let earlier = earlier.map_or_else(Object::new, |v| object_or_empty(v.clone()));
    for (field, sent) in earlier.iter().chain(later.iter()) {
        let field = field.as_str();
        let at = out.iter().position(|(f, _)| f == field);
        let at = at.unwrap_or_else(|| {
            out.push((field.to_owned(), Vec::new()));
            out.len() - 1
        });
        let Some((_, have)) = out.get_mut(at) else {
            continue;
        };
        for item in items(sent) {
            let [id, from, to] = items(item) else {
                continue;
            };
            match have.iter_mut().find(|held| held[0] == *id) {
                Some(held) => held[2] = to.clone(),
                None => have.push([id.clone(), from.clone(), to.clone()]),
            }
        }
    }
    let item = |item: [Value; 3]| Value::Array(item.into());
    out.into_iter()
        .map(|(field, have)| (field, Value::Array(have.into_iter().map(item).collect())))
        .collect()
}

/// Keeps what followed a medication's rename with the import's change of its listing or fill, for the undo
/// (`sync.moved`). `rec` is what [`change`]'s caller had follow
pub(crate) fn moved(
    w: &Write<'_>,
    p: ProfileId,
    done: &Written,
    rec: &Object,
) -> Result<(), ActionError> {
    keep_moved(w, p, done, rec).inspect_err(|_| w.spoil())?;
    if done.owes.take() {
        w.paid(UNMOVED);
    }
    Ok(())
}

/// [`moved`]
fn keep_moved(
    w: &Write<'_>,
    p: ProfileId,
    done: &Written,
    rec: &Object,
) -> Result<(), ActionError> {
    if done.profile != p {
        return Err(another());
    }
    let import = done.import;
    if rec.is_empty() {
        return Ok(());
    }
    for row in previous(w, p, Changed::ByImport(import))? {
        let row = row?;
        if row.event_id.is_none() {
            continue;
        }
        let mut was = object_or_empty(opened(w, &row.previous)?);
        let kind = was.get("body").map_or(&Value::Null, |body| of(body, "k"));
        if MEDICATIONS.contains(&text(kind)) {
            let moved = merged(was.get("moved"), rec);
            was.insert("moved", Value::Object(moved));
            let was = Kept(Value::Object(was));
            sync_changes::update(w, p, row.id, &[sync_changes::Change::Previous(&was)])?;
            break;
        }
    }
    Ok(())
}

// read here until the actions that use them are written
const _: () = {
    let _ = renames; // weakened: only names it
    let _ = change; // weakened: only names it
    let _ = update; // weakened: only names it
    let _ = moved; // weakened: only names it
    let _ = Dated::of; // weakened: only names it
};
const _: fn(&Written, &Dated) = |done, dated| {
    let _ = (done.written, dated.opened); // weakened: only names them
};
const _: fn(&Found<'_>) = |found| {
    let _ = (&found.data, &found.dups, &found.stored); // weakened: only names them
};
