//! An import's rows

use std::borrow::Cow;
use std::cell::{RefCell, RefMut};
use std::collections::HashMap;
use std::hash::{BuildHasher as _, RandomState};
use std::rc::Rc;

use pycompat::json::{Int, Object, Value, py_str, truthy};
use pycompat::text::{join_words, lower, strip};
use records::assemble::Mode;
use records::base::kinds::{self, Part};
use records::base::names::{FORMAT, SERVED, SRC_FMT};
use records::fixes::apply::{COPIED_MOST, WORK_MOST, in_glances};
use records::import::data::{Data, Node};
use records::labs::map::{WORKED_OUT, series_body};
use records::labs::names::LabNames;
use records::labs::same::days_of;
use records::snapshot::records::{Point, Series};
use records::snapshot::unread::Unread;
use records::{Edition, Limit, LogicError};
use store::rows::records::{Sizes, events, imports, results, series, sizes};
use store::rows::{ProfileId, UserId};
use store::sealed::Kept;
use store::tx::Write;
use vault::lookup::SourceKeys;

use crate::call::{By, Call};
use crate::desk::{Desk, TOO_LARGE};
use crate::done::{ActionError, Kind, Said};
use crate::imports::changed::MEDICATIONS;
use crate::imports::documents::{Indexed, link};

/// The parts of the data kept as rows; the rest of it is the import's `meta`
const ROWS: [&str; 4] = ["events", "details", "labs", "costs"];
/// On an event and on a result's details: what merges work out, which is never stored from a file
const FOLDED: &str = records::base::names::FOLDED;
const ROWS_FROM: &str = records::base::names::ROWS_FROM;
/// `imports.format` of an export uploaded on the import page
const EXPORT: &str = "sanguity";

/// What a write owes from [`store`] to [`Stored::finish`]
const OWED: &str = "an import's last step";
/// From how many medications and fills of one import, and from how many results of it on one day, the records are
/// put together to tell whether they can be: comparing them grows with the square of their number
const MEDICATIONS_NEAR: u64 = 5_000;
const ON_A_DAY_NEAR: u64 = 1_000;
/// From how many pairs of its results that agree: copies of one result are compared with each other, over all the days
/// they are on together
const PAIRS_NEAR: u64 = 1_000_000;
/// What a load builds of a row besides what its texts hold, at the most
const ROW_BUILT: u64 = 512;

/// What is said where an import would leave more to correct than is worked out
const PAST_CORRECTIONS: &str =
    "With this import there would be more to correct than can be worked out, so nothing was added.";
/// What is said where that is so before the import
const PAST_ALREADY: &str = "There are more corrections in these records than can be worked out. Undo some, then \
                            import again.";
/// What is said where the records with the import would be more than a load builds
const GROWN: &str =
    "With this import the profile's records would be too large to read, so nothing was added.";

/// How an import's records got here, `imports.origin`
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum Origin {
    /// A file read in the app
    Upload,
    /// Typed in by hand, or a document added
    Manual,
    /// An export or data folder loaded on the command line
    Dataset,
    /// The setup build's
    Build,
    /// A connected source's
    Sync,
}

impl Origin {
    fn as_str(self) -> &'static str {
        match self {
            Origin::Upload => "upload",
            Origin::Manual => "manual",
            Origin::Dataset => "dataset",
            Origin::Build => "build",
            Origin::Sync => "sync",
        }
    }
}

/// That the records were asked about before anything of an import was written ([`fit_already`])
pub(crate) struct Fitted {
    profile: ProfileId,
    /// Whether they were put together to tell
    pub(crate) together: bool,
}

/// What [`store`] asks of the records before it writes
pub(crate) enum Before {
    /// Whether they are past what can be worked out already
    Ask,
    /// That was asked, by a caller that restores corrections before it stores
    Asked(Fitted),
    /// Nothing: the import replaces others, and the records may be repaired by it
    Replaces,
}

/// What is done with an event, a series or a series' results that are none
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum Malformed {
    /// The whole import is refused
    Refuse,
    /// They are left out and counted, for a load that must not fail at every start
    LeaveOut,
}

/// What of an import makes work as the records are put together, which only its texts tell
#[derive(Default)]
pub(crate) struct Counts {
    /// Medications and fills
    medications: u64,
    /// The ids its lists name, together
    listed: u64,
    /// Results by the day they are compared on
    days: HashMap<Rc<str>, u64>,
    /// The most of them on one day
    most_on_a_day: u64,
    /// The pairs of its results that agree in time, value, name and unit
    pairs: u64,
    /// How many results agree, by a hash of what they agree in
    alike: HashMap<u64, u64>,
    hasher: RandomState,
}

impl Counts {
    /// An event's body as it is stored
    pub(super) fn event(&mut self, body: &Object) {
        if matches!(body.get("k"), Some(Value::Str(k)) if MEDICATIONS.contains(&k.as_str())) {
            self.medications = self.medications.saturating_add(1);
        }
    }

    /// An event's detail as it is stored
    pub(super) fn detail(&mut self, detail: &Value) {
        if let Value::Object(detail) = detail
            && let Some(Value::Array(ids)) = detail.get("ids")
        {
            let many = u64::try_from(ids.len()).unwrap_or(u64::MAX);
            self.listed = self.listed.saturating_add(many);
        }
    }

    /// What the results of a series share with those they agree with: its name as the records chart it, a spelling the
    /// list learned under its lab's, and its unit
    pub(super) fn series(&self, names: &LabNames, edition: Edition, series: &Object) -> u64 {
        let named: Object = ["name", "unit"]
            .into_iter()
            .filter_map(|key| Some((key, series.get(key)?.clone())))
            .collect();
        let body = series_body(Value::Object(named), edition, &mut 0).unwrap_or_default();
        let series = Series::read(body, &mut Unread::default());
        let name = lower(&join_words(&series.name));
        let name = names.learned(&name).map(lower).unwrap_or(name);
        self.hasher.hash_one((name, series.unit))
    }

    /// A result's point as it is stored, of the series [`Counts::series`] gave `series` for
    pub(super) fn point(&mut self, edition: Edition, series: u64, point: &Value) {
        let Value::Array(cells) = point else { return };
        if cells.is_empty() {
            return;
        }
        for day in days_of(cells) {
            let many = self.days.entry(day).or_default();
            *many = many.saturating_add(1);
            self.most_on_a_day = self.most_on_a_day.max(*many);
        }
        // as the records read it; one they can't show agrees with none
        let read = kinds::read(Part::Point, point.clone(), edition, &mut 0);
        let Some(point) = read.and_then(|read| Point::read(read, &mut Unread::default())) else {
            return;
        };
        // adding 0.0 takes the sign off a zero
        let number = point.value.map(|x| (x + 0.0).to_bits());
        let shown = point.rest.get(5).filter(|shown| truthy(shown));
        let shown = shown.map(py_str).unwrap_or_default();
        let agreed = (series, &point.t, number, strip(&shown));
        let had = self.alike.entry(self.hasher.hash_one(agreed)).or_default();
        self.pairs = self.pairs.saturating_add(*had);
        *had = had.saturating_add(1);
    }
}

/// An import's number, and how much of it was left out ([`Malformed::LeaveOut`])
pub(crate) struct Finished {
    pub(crate) import: i64,
    pub(crate) left_out: usize,
}

/// What one import is made of
pub(crate) struct New<'a> {
    pub(crate) data: &'a Data,
    pub(crate) origin: Origin,
    /// The reader that produced it
    pub(crate) format: &'a str,
    /// The number it is to have, which a phone says itself
    pub(crate) number: Option<i64>,
    /// What [`crate::imports::documents::index`] gave of its details
    pub(crate) documents: Indexed,
    pub(crate) before: Before,
    pub(crate) malformed: Malformed,
}

/// An import whose rows are written and not yet checked: [`Stored::finish`] ends it and gives its number
#[must_use]
pub(crate) struct Stored {
    import: i64,
    profile: ProfileId,
    left_out: usize,
    made: RefCell<Counts>,
}

impl Stored {
    /// For what is written with the import before it is finished: its number, where `p` is its profile
    pub(super) fn import(&self, p: ProfileId) -> Result<i64, ActionError> {
        match p == self.profile {
            true => Ok(self.import),
            false => Err(another()),
        }
    }

    /// For what is written over earlier records, which makes work as the import's own rows do
    pub(super) fn made(&self) -> RefMut<'_, Counts> {
        self.made.borrow_mut()
    }

    /// The last step of saving an import, once all of it is written: refused where that would leave more to correct
    /// than is worked out, and nothing of the import is then saved
    pub(crate) fn finish(
        self,
        d: &Desk,
        w: &Write<'_>,
        c: &Call<'_>,
    ) -> Result<Finished, ActionError> {
        let made = self.made.borrow();
        fit(d, w, c, self.profile, &made).inspect_err(|_| w.spoil())?;
        w.paid(OWED);
        Ok(Finished {
            import: self.import,
            left_out: self.left_out,
        })
    }
}

/// A file whose data isn't what an import is made of, in words that name the part and its place, never what it holds
fn wrong(words: impl Into<Cow<'static, str>>) -> ActionError {
    Said::new(Kind::Wrong, words).into()
}

/// What was made ready for one profile and used for another, which no file can bring about
pub(super) fn another() -> ActionError {
    let words = "This import was made ready for another profile, so nothing was added.";
    Said::new(Kind::Failed, words).into()
}

/// Whether a part of the data is an object
fn is_record(part: &Node<'_>) -> bool {
    match part {
        Node::Map(_) => true,
        Node::Value(value) => matches!(**value, Value::Object(_)),
        Node::List(_) => false,
    }
}

/// Whether a series' results are a text or an object with something in it, which the server's load neither refused
/// nor read as results
fn no_list(part: &Node<'_>) -> bool {
    match part {
        Node::Map(_) => true,
        Node::Value(value) => matches!(**value, Value::Str(_) | Value::Object(_)) && truthy(value),
        Node::List(_) => false,
    }
}

/// A list of the data, or nothing where it holds nothing (`data.get(key) or []`). Another kind of value is refused,
/// with `refusal`
fn items<'a>(
    part: Option<Node<'a>>,
    refusal: impl FnOnce() -> Cow<'static, str>,
) -> Result<Vec<Node<'a>>, ActionError> {
    match part {
        None => Ok(Vec::new()),
        Some(Node::List(items)) => Ok(items.collect()),
        Some(Node::Value(Cow::Borrowed(Value::Array(items)))) => Ok(items
            .iter()
            .map(|item| Node::Value(Cow::Borrowed(item)))
            .collect()),
        Some(Node::Value(Cow::Owned(Value::Array(items)))) => Ok(items
            .into_iter()
            .map(|item| Node::Value(Cow::Owned(item)))
            .collect()),
        Some(Node::Value(other)) if !truthy(&other) => Ok(Vec::new()),
        Some(_) => Err(wrong(refusal())),
    }
}

/// The entries of a part that is an object; anything else is refused, with `refusal`
fn entries(
    part: Node<'_>,
    refusal: impl FnOnce() -> Cow<'static, str>,
) -> Result<Vec<(String, Node<'_>)>, ActionError> {
    let owned = |k: Cow<'_, str>, v| (k.into_owned(), v);
    match part {
        Node::Map(entries) => Ok(entries.map(|(k, v)| owned(k, v)).collect()),
        Node::Value(Cow::Borrowed(Value::Object(map))) => Ok(map
            .iter()
            .map(|(k, v)| (k.as_str().to_owned(), Node::Value(Cow::Borrowed(v))))
            .collect()),
        Node::Value(Cow::Owned(Value::Object(map))) => Ok(map
            .iter()
            .map(|(k, v)| (k.as_str().to_owned(), Node::Value(Cow::Owned(v.clone()))))
            .collect()),
        _ => Err(wrong(refusal())),
    }
}

/// A list of values, as [`items`] reads one
fn values(part: Option<Node<'_>>, refusal: &'static str) -> Result<Vec<Value>, ActionError> {
    let items = items(part, || refusal.into())?;
    Ok(items.into_iter().map(Node::into_value).collect())
}

/// An object, or an empty one where there is nothing
fn object(part: Option<Value>) -> Result<Object, ActionError> {
    match part {
        None => Ok(Object::new()),
        Some(Value::Object(map)) => Ok(map),
        Some(other) if !truthy(&other) => Ok(Object::new()),
        Some(_) => Err(wrong(
            "The file's details aren't records, so nothing was added.",
        )),
    }
}

/// `value` without these keys
fn without(value: &Object, keys: &[&str]) -> Object {
    value
        .iter()
        .filter(|(k, _)| !keys.contains(&k.as_str()))
        .map(|(k, v)| (k.as_str().to_owned(), v.clone()))
        .collect()
}

/// Whether a name is one an importer could have (`importers.NAME_RE`)
fn importer_name(name: &str) -> bool {
    let mut chars = name.chars();
    chars.next().is_some_and(|c| c.is_ascii_lowercase())
        && chars.all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '-')
}

/// The importer a series of an export came from: the one it first came from, where it says so, else its import's
/// format in the file
fn source_format(froms: &Object, series: &Object) -> Option<String> {
    let of = match series.get("imp") {
        None | Some(Value::Null) => None,
        Some(imp) => froms.get(&py_str(imp)),
    };
    let of = match of {
        Some(Value::Object(of)) => of.get("format"),
        _ => None,
    };
    [series.get(SRC_FMT), of]
        .into_iter()
        .find_map(|format| match format {
            Some(Value::Str(f))
                if f.chars().nth(80).is_none() && f != FORMAT && importer_name(f) =>
            {
                Some(f.clone())
            }
            _ => None,
        })
}

/// An event's row, as far as it is known before the events' numbers are
struct Event {
    body: Kept,
    /// Sealed with the row, unless it lists events by number
    detail: Option<Value>,
    /// The cost's place among the costs, and the row of it
    cost: Option<(usize, Value)>,
    hash: String,
}

/// Adds `new` to the profile as one new import, its documents made the import's. The write is saved only once
/// [`Stored::finish`] has ended it, and one that is refused leaves the write one that saves nothing
pub(crate) fn store(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    new: New<'_>,
) -> Result<Stored, ActionError> {
    let stored = rows_of(d, w, c, p, new).inspect_err(|_| w.spoil())?;
    w.owe(OWED);
    Ok(stored)
}

/// [`store`]
fn rows_of(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    new: New<'_>,
) -> Result<Stored, ActionError> {
    let New {
        data,
        origin,
        format,
        number,
        documents,
        before,
        malformed,
    } = new;
    if documents.profile != p {
        return Err(another());
    }
    // asked before anything is written, so that it is known whether the import is what makes it so
    match before {
        Before::Ask => {
            fit_already(d, w, c, p)?;
        }
        Before::Asked(asked) if asked.profile != p => return Err(another()),
        Before::Asked(_) | Before::Replaces => {}
    }
    let leave = malformed == Malformed::LeaveOut;
    let mut left_out = 0_usize;
    if d.edition == Edition::Phone && number.is_none() {
        let words = "This import has no number, so nothing was added.";
        return Err(Said::new(Kind::Failed, words).into());
    }
    let (mut listed, mut details, mut costs, mut labs) = (None, None, None, None);
    let mut meta = Object::new();
    let mut froms = Object::new();
    let unknown = || "The file isn't records Sanguity can read, so nothing was added.".into();
    for (key, part) in entries(data.node(), unknown)? {
        match key.as_str() {
            "events" => listed = Some(part),
            "details" => details = Some(part.into_value()),
            "costs" => costs = Some(part),
            "labs" => labs = Some(part),
            "imports" => {
                if let Value::Object(map) = part.into_value() {
                    froms = map;
                }
            }
            key if SERVED.contains(&key) || ROWS.contains(&key) => {}
            key => {
                meta.insert(key.to_owned(), part.into_value());
            }
        }
    }
    let mut listed = values(
        listed,
        "The file's events aren't a list, so nothing was added.",
    )?;
    if leave {
        let all = listed.len();
        listed.retain(|event| matches!(event, Value::Object(_)));
        left_out = all - listed.len();
    }
    let mut details = object(details)?;
    let costs = values(
        costs,
        "The file's costs aren't a list, so nothing was added.",
    )?;

    // the first event of each id, which is the one a list of events names
    let mut first: HashMap<String, usize> = HashMap::new();
    let mut named = Vec::with_capacity(listed.len());
    for (n, event) in listed.iter().enumerate() {
        let Value::Object(event) = event else {
            let words = format!("Event {} isn't a record, so nothing was added.", n + 1);
            return Err(wrong(words));
        };
        let id = event.get("id").map_or_else(|| py_str(&Value::Null), py_str);
        first.entry(id.clone()).or_insert(n);
        named.push(id);
    }
    let mut costed: HashMap<String, (usize, Value)> = HashMap::new();
    let mut loose = Vec::new();
    for (place, cost) in costs.into_iter().enumerate() {
        let id = match &cost {
            Value::Object(cost) => {
                Some(cost.get("id").map_or_else(|| py_str(&Value::Null), py_str))
            }
            _ => None,
        };
        match id.filter(|id| first.contains_key(id) && !costed.contains_key(id)) {
            Some(id) => {
                costed.insert(id, (place, cost));
            }
            // a cost with no event of its own still shows on the Costs tab
            None => {
                let mut cost = cost;
                if let Value::Object(cost) = &mut cost {
                    cost.insert("id", Value::Null);
                }
                let place = Value::Int(Int::Small(i64::try_from(place).unwrap_or(i64::MAX)));
                loose.push(Value::Array(vec![place, cost]));
            }
        }
    }
    if !loose.is_empty() {
        meta.insert("costs", Value::Array(loose));
    }

    let user = match c.by {
        By::Person {
            user: UserId(user), ..
        } if origin == Origin::Manual => Some(user),
        _ => None,
    };
    let new = imports::New {
        id: number,
        at: c.seconds(),
        origin: origin.as_str(),
        format,
        meta: Some(&Kept(Value::Object(meta))),
        synced: None,
        connection_id: None,
        note: None,
        name: None,
        created_by: user,
    };
    let import = imports::insert(w, p, &new)?;
    let keys = SourceKeys::from(d.pepper());
    let hash = |key: Option<&Value>| match key {
        Some(Value::Str(key)) => keys.hash(key),
        _ => String::new(),
    };

    let mut made = Counts::default();
    let mut numbers = Vec::with_capacity(listed.len());
    let mut later = Vec::new();
    for (event, id) in listed.into_iter().zip(&named) {
        let Value::Object(event) = event else {
            return Err(ActionError::Unreadable);
        };
        made.event(&event);
        // taken, so that of events under one id the first has them
        let mut detail = details
            .get_mut(id)
            .map(|d| std::mem::replace(d, Value::Null));
        // a file's address is one the app gave
        if let Some(Value::Object(d)) = &mut detail
            && matches!(d.get("type"), Some(Value::Str(t)) if t == "file")
            && let Some(url) = d.get_mut("url")
            && !matches!(url, Value::Str(url) if documents.gave(url))
        {
            *url = Value::Null;
        }
        if let Some(Value::Object(d)) = &mut detail
            && d.contains_key(ROWS_FROM)
        {
            *d = without(d, &[ROWS_FROM]);
        }
        let lists = matches!(&detail, Some(Value::Object(d)) if matches!(d.get("ids"), Some(Value::Array(_))));
        let row = Event {
            body: Kept(Value::Object(without(&event, &["id", "imp", FOLDED]))),
            detail: detail.filter(|detail| *detail != Value::Null),
            cost: costed.remove(id),
            hash: hash(event.get("key")),
        };
        let sealed = row.detail.clone().filter(|_| !lists).map(Kept);
        let new = events::New {
            id: None,
            import_id: import,
            body: &row.body,
            detail: sealed.as_ref(),
            cost: None,
            cost_seq: None,
            key_hash: Some(&row.hash),
        };
        let number = events::insert(w, p, &new)?;
        numbers.push(number);
        if lists || row.cost.is_some() {
            later.push((number, row.detail.filter(|_| lists), row.cost));
        }
    }
    // what names an event by its number, now that each has one
    for (number, detail, cost) in later {
        let mut changes = Vec::new();
        let detail = detail.map(|mut detail| {
            if let Value::Object(d) = &mut detail
                && let Some(Value::Array(ids)) = d.get_mut("ids")
            {
                let mut seen = std::collections::HashSet::new();
                *ids = ids
                    .iter()
                    .filter_map(|id| first.get(&py_str(id)).and_then(|&n| numbers.get(n)))
                    .filter(|&&number| seen.insert(number))
                    .map(|&number| Value::Int(Int::Small(number)))
                    .collect();
            }
            Kept(detail)
        });
        if let Some(detail) = &detail {
            made.detail(&detail.0);
            changes.push(events::Change::Detail(Some(detail)));
        }
        let cost = cost.map(|(place, mut cost)| {
            if let Value::Object(cost) = &mut cost {
                cost.insert("id", Value::Int(Int::Small(number)));
            }
            (i64::try_from(place).unwrap_or(i64::MAX), Kept(cost))
        });
        if let Some((place, cost)) = &cost {
            changes.push(events::Change::Cost(Some(cost)));
            changes.push(events::Change::CostSeq(Some(*place)));
        }
        events::update(w, p, number, &changes)?;
    }

    let series_list = items(labs, || {
        "The file's results aren't a list, so nothing was added.".into()
    })?;
    for (n, part) in series_list.into_iter().enumerate() {
        if leave && !is_record(&part) {
            left_out = left_out.saturating_add(1);
            continue;
        }
        let (mut body, mut points) = (Object::new(), None);
        let unknown = || {
            let n = n + 1;
            format!("Series {n} of the file's results isn't a record, so nothing was added.").into()
        };
        for (key, part) in entries(part, unknown)? {
            match key.as_str() {
                "pts" => points = Some(part),
                key => {
                    body.insert(key.to_owned(), part.into_value());
                }
            }
        }
        if leave && points.as_ref().is_some_and(no_list) {
            points = None;
            left_out = left_out.saturating_add(1);
        }
        // an export's series keep the importer each came from
        let loaded = format == FORMAT || format == EXPORT;
        let source = loaded.then(|| source_format(&froms, &body)).flatten();
        let hash = hash(body.get("key"));
        let mut kept = without(&body, &["imp", SRC_FMT]);
        kept = without(&kept, &WORKED_OUT);
        if let Some(source) = source {
            kept.insert(SRC_FMT, Value::Str(source));
        }
        let new = series::New {
            id: None,
            import_id: import,
            body: &Kept(Value::Object(kept)),
            key_hash: Some(&hash),
        };
        let series = series::insert(w, p, &new)?;
        let alike = made.series(&d.shelf.labs, d.edition, &body);
        let unlisted = || {
            let n = n + 1;
            format!("The results of series {n} aren't a list, so nothing was added.").into()
        };
        for point in items(points, unlisted)? {
            let point = point.into_value();
            made.point(d.edition, alike, &point);
            let new = results::New {
                id: None,
                import_id: import,
                series_id: series,
                body: &Kept(point),
            };
            results::insert(w, p, &new)?;
        }
    }
    link(w, p, import, &documents.docs)?;
    w.bump(p)?;
    Ok(Stored {
        import,
        profile: p,
        left_out,
        made: RefCell::new(made),
    })
}

/// Removes imports with everything they brought: events, series, results, documents and what they changed of others
pub(crate) fn drop(w: &Write<'_>, p: ProfileId, ids: &[i64]) -> Result<(), ActionError> {
    for &import in ids {
        imports::delete(w, p, import)?;
    }
    if !ids.is_empty() {
        w.bump(p)?;
    }
    Ok(())
}

/// Whether the profile's records may be near what can be worked out of them: by what they come from, over the whole
/// profile, and by what only the texts tell, `made` of the import being saved. A first guard, not a promise: what is
/// past it the limits at loading meet. What a load builds is reckoned from above, the longest text twice more for what
/// reading it holds at once; the work of corrections is an estimate: each looks at each event, result and listed id,
/// reading the texts takes work of its own, and a correction copies rows of the usual length
fn near(sizes: &Sizes, made: &Counts, most_built: usize) -> bool {
    let rows = sizes.events.saturating_add(sizes.results);
    // the densest text is a list of one-digit numbers, a value to every two bytes, and what is sealed is at least four
    // bytes to three
    let each = u64::try_from(size_of::<Value>() * 3 / 8).unwrap_or(u64::MAX);
    let longest = sizes.longest.saturating_mul(each);
    let built = sizes.bytes.saturating_mul(each);
    let built = built.saturating_add(longest.saturating_mul(2));
    let built = built.saturating_add(rows.saturating_mul(ROW_BUILT));
    if built >= u64::try_from(most_built).unwrap_or(u64::MAX)
        || made.medications >= MEDICATIONS_NEAR
        || made.most_on_a_day >= ON_A_DAY_NEAR
        || made.pairs >= PAIRS_NEAR
    {
        return true;
    }
    if sizes.corrections == 0 {
        return false;
    }
    let looked = rows.saturating_add(made.listed);
    let looks = sizes.corrections.saturating_mul(looked);
    let looks = looks.saturating_add(sizes.bytes / 64);
    let row = sizes.bytes / rows.saturating_add(1);
    let copied = sizes.corrections.saturating_mul(256).saturating_mul(row);
    in_glances(looks) >= WORK_MOST / 2 || copied >= COPIED_MOST / 2
}

/// Whether the lengths alone say that the records are more than a load builds
fn past_built(sizes: &Sizes, most_built: usize) -> bool {
    // three bytes of text to four of what is stored of it
    let text = sizes.text / 4 * 3;
    u64::try_from(most_built).is_ok_and(|most| text > most)
}

/// An error of putting the records together as the import's refusal, where it is one
fn refused(error: ActionError) -> Result<(), ActionError> {
    let words = match error {
        ActionError::Logic(LogicError::TooMuch(limit)) => match limit {
            Limit::Corrections => PAST_CORRECTIONS,
            Limit::Pairs => {
                "With this import there would be more results of one test on one day than can be compared, so \
                 nothing was added."
            }
            Limit::Comparisons => {
                "With this import there would be more medication strengths than can be compared, so nothing was \
                 added."
            }
            _ => {
                "With this import there would be too much to work out in these records, so nothing was added."
            }
        },
        ActionError::Said(said) if said.words == TOO_LARGE => GROWN,
        error @ (ActionError::Store(_) | ActionError::Said(_)) => return Err(error),
        // what else keeps the records from being put together is not asked here
        _ => return Ok(()),
    };
    Err(Said::new(Kind::TooBig, words).into())
}

/// Refuses where the records, before anything of an import is written, are past what can be worked out of them.
/// [`store`] asks it itself; a caller that restores corrections before it stores asks it first, and says so to `store`
pub(crate) fn fit_already(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
) -> Result<Fitted, ActionError> {
    let of = sizes(w, p)?;
    if past_built(&of, d.most_built) {
        return Err(Said::new(Kind::TooBig, TOO_LARGE).into());
    }
    let together = near(&of, &Counts::default(), d.most_built);
    let asked = Fitted {
        profile: p,
        together,
    };
    if !together {
        return Ok(asked);
    }
    let words = match d.within(w, c, p, Mode::Shown) {
        Err(ActionError::Logic(LogicError::TooMuch(Limit::Corrections))) => PAST_ALREADY,
        Err(ActionError::Logic(LogicError::TooMuch(_))) => {
            "There is already more in these records than can be worked out, so nothing was added."
        }
        Err(error @ (ActionError::Store(_) | ActionError::Said(_))) => return Err(error),
        _ => return Ok(asked),
    };
    Err(Said::new(Kind::TooBig, words).into())
}

/// Refuses where the records, with all of an import written, are past what can be worked out of them. They are put
/// together only where they may be near it
/// Says whether they were
fn fit(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    made: &Counts,
) -> Result<bool, ActionError> {
    let of = sizes(w, p)?;
    if past_built(&of, d.most_built) {
        return Err(Said::new(Kind::TooBig, GROWN).into());
    }
    if !near(&of, made, d.most_built) {
        return Ok(false);
    }
    if let Err(error) = d.within(w, c, p, Mode::Shown) {
        refused(error)?;
    }
    Ok(true)
}

// read here until the actions that use them are written
const _: () = {
    let _ = store; // weakened: only names it
    let _ = drop; // weakened: only names it
    let _ = Stored::finish; // weakened: only names it
    let _ = fit_already; // weakened: only names it
    let _ = [Malformed::Refuse, Malformed::LeaveOut]; // weakened: only names them
    let origins = [
        Origin::Upload,
        Origin::Manual,
        Origin::Dataset,
        Origin::Build,
        Origin::Sync,
    ];
    let _ = origins; // weakened: only names them
};

const _: fn(&Finished, &Fitted, Fitted) = |done, asked, given| {
    let _ = (&done.import, &done.left_out, &asked.together); // weakened: only names them
    let _ = [Before::Ask, Before::Asked(given), Before::Replaces]; // weakened: as above
};

#[cfg(test)]
#[path = "../../tests/unit/import_rows.rs"]
mod tests;
