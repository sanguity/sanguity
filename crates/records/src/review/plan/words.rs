//! How records are read and compared: as Python would say them

use std::collections::{BTreeSet, HashMap, HashSet};
use std::hash::{Hash, Hasher};
use std::rc::Rc;

use indexmap::IndexMap;
use pycompat::decimal::Dec;
use pycompat::json::{self, Int, Style, Value, py_str};
use pycompat::text::{casefold, join_words, lower, split, strip};

use crate::base::names::{SERVED, VER};
use crate::calc::ranges::{Copied, agree, copies, read_flag};
use crate::calc::units::{self, truthy};
use crate::import::clinical::value_number;
use crate::import::payments::BEFORE;
use crate::labs::number::{Comparator, DecimalComma, comparator};
use crate::labs::same::Held;
use crate::labs::same::drawer::Drawer;
use crate::snapshot::ctx::Ctx;
use crate::snapshot::records::{Event, Map, Records, Series};
use crate::snapshot::unread::Unread;

/// A result as read: its time, its comparator and its number's bits
pub(super) type Reading = (String, u8, u64);

/// The source records whose results a series told apart by its specimen has: never saved
pub(super) const SPECIMEN_RECORDS: &str = "records";

/// The import an export said a payment came from
const VIA: &str = "via";

static NULL: Value = Value::Null;

pub(super) trait AsMap {
    fn as_map(&self) -> Option<&Map>;
}

impl AsMap for Value {
    fn as_map(&self) -> Option<&Map> {
        object_of(self)
    }
}

pub(super) fn get<'a>(value: &'a Value, key: &str) -> Option<&'a Value> {
    object_of(value)?.get(key)
}

pub(super) fn object_of(value: &Value) -> Option<&Map> {
    match value {
        Value::Object(map) => Some(map),
        _ => None,
    }
}

pub(super) fn items(value: &Value) -> &[Value] {
    match value {
        Value::Array(items) => items,
        _ => &[],
    }
}

pub(super) fn list(value: Option<&Value>) -> &[Value] {
    value.map_or(&[], items)
}

/// The objects of a list
pub(super) fn maps(value: Option<&Value>) -> impl Iterator<Item = &Map> {
    list(value).iter().filter_map(object_of)
}

/// `str(x)`, "None" for none
pub(super) fn pstr(value: Option<&Value>) -> String {
    py_str(value.unwrap_or(&NULL))
}

/// `str(x or "")`
pub(super) fn pstr_or(value: Option<&Value>) -> String {
    match value {
        Some(v) if truthy(Some(v)) => py_str(v),
        _ => String::new(),
    }
}

/// `x or y`
pub(super) fn either<'a>(map: &'a Map, first: &str, then: &str) -> Option<&'a Value> {
    match map.get(first) {
        Some(v) if truthy(Some(v)) => Some(v),
        _ => map.get(then),
    }
}

/// A record's source key: a text that isn't blank
pub(super) fn key_of(record: &Map) -> Option<&str> {
    match record.get("key") {
        Some(Value::Str(key)) if !strip(key).is_empty() => Some(key),
        _ => None,
    }
}

/// The value as one text, whatever order its keys are in
pub(super) fn canon(value: &Value) -> String {
    let style = Style {
        ascii: false,
        sort_keys: true,
        compact: true,
    };
    json::write(value, style)
}

pub(super) fn canon_of(value: Option<&Value>) -> String {
    canon(value.unwrap_or(&NULL))
}

pub(super) fn without(map: &Map, keys: &[&str]) -> Map {
    map.iter()
        .filter(|(k, _)| !keys.contains(&k.as_str()))
        .map(|(k, v)| (k.as_str().to_owned(), v.clone()))
        .collect()
}

/// An event's body or a list's entry as compared for a change: not its id, import or version
pub(super) fn bare(body: &Map) -> Map {
    without(body, &["id", "imp", VER])
}

pub(super) fn body_canon(body: &Map) -> String {
    canon(&Value::Object(bare(body)))
}

/// A result's identity: its time and the value as reported, else the number
pub(super) fn point_id(p: &Value) -> String {
    let all = items(p);
    let Some(t) = all.first() else {
        return canon(p);
    };
    let shown = match all.get(5) {
        Some(Value::Str(s)) if s.is_empty() => all.get(1),
        None | Some(Value::Null) => all.get(1),
        shown => shown,
    };
    canon(&Value::Array(vec![
        Value::Str(py_str(t)),
        Value::Str(pstr(shown)),
    ]))
}

pub(super) fn text_id(t: &Value) -> String {
    match t {
        Value::Array(all) => canon(&Value::Array(all.iter().take(2).cloned().collect())),
        _ => canon(t),
    }
}

/// A number, no true or false
pub(super) fn num(value: Option<&Value>) -> Value {
    match value {
        Some(v @ (Value::Int(_) | Value::Float(_) | Value::Decimal(..))) => v.clone(),
        _ => Value::Null,
    }
}

fn bound(shown: &str) -> u8 {
    match comparator(shown) {
        Comparator::None => 0,
        Comparator::Below => 1,
        Comparator::AtMost => 2,
        Comparator::Above => 3,
        Comparator::AtLeast => 4,
    }
}

/// A result's value as read: its number as imported, else each reading of its value as reported by either decimal
/// mark; none for a value that isn't a number
fn readings(t: &Value, shown: &Value, x: Option<&Value>) -> Vec<Reading> {
    let (t, cmp) = (py_str(t), bound(&pstr_or(Some(shown))));
    let numbers: Vec<Value> = match num(x) {
        Value::Null => [DecimalComma::Unknown, DecimalComma::Yes, DecimalComma::No]
            .into_iter()
            .filter_map(|dc| value_number(shown, dc))
            .map(|n| Value::Float(n.value))
            .collect(),
        number => vec![number],
    };
    let mut out: Vec<Reading> = numbers
        .iter()
        .filter_map(units::number)
        .map(|n| (t.clone(), cmp, if n == 0.0 { 0 } else { n.to_bits() }))
        .collect();
    out.dedup();
    out
}

pub(super) fn point_read(p: &Value) -> Vec<Reading> {
    match items(p) {
        all @ [t, ..] => {
            let none = Value::Str(String::new());
            readings(t, all.get(5).unwrap_or(&none), all.get(1))
        }
        [] => Vec::new(),
    }
}

pub(super) fn text_read(t: &Value) -> Vec<Reading> {
    match items(t) {
        [t, shown, ..] => readings(t, shown, None),
        _ => Vec::new(),
    }
}

/// What a copy of a result says of its range and flag
pub(super) fn said_of(p: &Value) -> Copied {
    let at = |n: usize| items(p).get(n).unwrap_or(&NULL);
    let (v, lo, hi) = (num(Some(at(1))), num(Some(at(2))), num(Some(at(3))));
    let edge = pstr_or(Some(at(7)));
    let flag = read_flag(
        &pstr_or(Some(at(4))),
        units::number(&v),
        &lo,
        &hi,
        &pstr_or(Some(at(5))),
        &edge,
    );
    Copied {
        lo,
        hi,
        flag: flag.as_str().to_owned(),
        edge,
    }
}

fn limit(value: &Value) -> String {
    match units::number(value) {
        Some(n) => format!("{n:?}"),
        None => canon(value),
    }
}

/// [`said_of`] as one text: equal numbers written alike
pub(super) fn copied_id(c: &Copied) -> String {
    let parts = [limit(&c.lo), limit(&c.hi), c.flag.clone(), c.edge.clone()];
    parts.join("\u{1f}")
}

fn range_id(c: &Copied) -> Option<String> {
    let none = c.lo == Value::Null && c.hi == Value::Null;
    (!none).then(|| [limit(&c.lo), limit(&c.hi), c.edge.clone()].join("\u{1f}"))
}

/// What the copies here of one result say of its range and flag
#[derive(Default)]
pub(super) struct Said {
    all: HashSet<String>,
    /// By their range, or any range, and whether flagged: the first saying so
    by: HashMap<(Option<String>, bool), Copied>,
}

impl Said {
    pub(super) fn add(&mut self, p: &Value) {
        let mine = said_of(p);
        if !self.all.insert(copied_id(&mine)) {
            return;
        }
        let flagged = !mine.flag.is_empty();
        let range = range_id(&mine);
        self.by
            .entry((range.clone(), flagged))
            .or_insert_with(|| mine.clone());
        if range.is_some() {
            self.by.entry((None, flagged)).or_insert(mine);
        }
    }

    /// Whether no copy here says anything else
    pub(super) fn only(&self, said: &str) -> bool {
        self.all.len() == 1 && self.all.contains(said)
    }

    /// What `p`, a copy of the result, says that none here does: "range" or "flag"
    pub(super) fn brings(&self, p: &Value) -> Option<&'static str> {
        if !matches!(p, Value::Array(_)) {
            return None;
        }
        let mine = said_of(p);
        let range = range_id(&mine);
        let ranged = range.is_some();
        let mut at = vec![range];
        if !ranged {
            at.push(None);
        }
        let alike: Vec<&Copied> = at
            .iter()
            .flat_map(|range| [true, false].map(|f| self.by.get(&(range.clone(), f))))
            .flatten()
            .collect();
        let same = |o: &&Copied| agree(o, &mine) && copied_id(&copies(o, &mine)) == copied_id(o);
        if alike.iter().any(same) {
            return None;
        }
        Some(match ranged && alike.is_empty() {
            true => "range",
            false => "flag",
        })
    }
}

/// A list entry's identity: its key, else its content, not the import an export said a payment came from
pub(super) fn entry_id(x: &Value) -> String {
    match object_of(x) {
        Some(map) => match key_of(map) {
            Some(key) => format!("k:{key}"),
            None => format!("c:{}", canon(&Value::Object(without(map, &[VIA])))),
        },
        None => format!("c:{}", canon(x)),
    }
}

/// A payment's key as an earlier reader made it, said as [`entry_id`] says a key
pub(super) fn entry_before(x: &Value) -> Option<String> {
    match get(x, BEFORE) {
        Some(Value::Str(key)) if !strip(key).is_empty() => Some(format!("k:{key}")),
        _ => None,
    }
}

/// The parts of a record set kept as rows
pub(super) const ROWS: [&str; 4] = ["events", "details", "labs", "costs"];

/// The profile-wide lists, by their path: "problems" or "outOfPocket.payments"
pub(super) fn meta_lists(data: &Map) -> IndexMap<String, &Vec<Value>> {
    let mut out = IndexMap::new();
    for (k, v) in data.iter() {
        let k = k.as_str();
        if ROWS.contains(&k) || k == "watch" || SERVED.contains(&k) {
            continue;
        }
        match v {
            Value::Array(all) => {
                out.insert(k.to_owned(), all);
            }
            Value::Object(inner) => {
                for (k2, v2) in inner.iter() {
                    if let Value::Array(all) = v2 {
                        out.insert(format!("{k}.{}", k2.as_str()), all);
                    }
                }
            }
            _ => {}
        }
    }
    out
}

/// The list at a path of [`meta_lists`]: one of that name, whatever dots it has, else one under another
pub(super) fn list_mut<'a>(data: &'a mut Map, path: &str) -> Option<&'a mut Vec<Value>> {
    if matches!(data.get(path), Some(Value::Array(_))) {
        return match data.get_mut(path) {
            Some(Value::Array(all)) => Some(all),
            _ => None,
        };
    }
    list_under(data, path)
}

/// The list at `path`, read as "<name>.<name under it>" where it has a dot
pub(super) fn list_under<'a>(data: &'a mut Map, path: &str) -> Option<&'a mut Vec<Value>> {
    let (top, sub) = match path.split_once('.') {
        Some((top, sub)) => (top, Some(sub)),
        None => (path, None),
    };
    let held = data.get_mut(top)?;
    let held = match sub {
        Some(sub) => match held {
            Value::Object(inner) => inner.get_mut(sub)?,
            _ => return None,
        },
        None => held,
    };
    match held {
        Value::Array(all) => Some(all),
        _ => None,
    }
}

/// A row's value: what its number says, else its text
#[derive(Clone, PartialEq, Eq, Hash)]
pub(super) enum Amount {
    Number(u8, Dec),
    Text(String),
}

pub(super) fn measure(point: &[Value]) -> Option<Amount> {
    let (bound, number) = Held::list(point).value()?;
    Some(Amount::Number(bound, number))
}

/// A point that holds only a value as reported, as a drawer row's value is read
pub(super) fn shown_only(value: Value) -> Vec<Value> {
    let mut point = vec![Value::Null; 5];
    point.push(value);
    point
}

/// What a drawer row says, to find it by: its test and its value
pub(super) fn row_says(ctx: &Ctx<'_>, row: &[Value]) -> (String, Amount) {
    let name = join_words(&pstr_or(row.first()));
    let canon = ctx
        .shelf
        .labs
        .canonical(&name, "")
        .filter(|c| !c.is_empty());
    let test = canon.map_or_else(|| lower(&name), str::to_owned);
    let value = row.get(1).cloned().unwrap_or(Value::Null);
    let text = strip(&py_str(&value)).to_owned();
    let amount = measure(&shown_only(value)).unwrap_or(Amount::Text(text));
    (test, amount)
}

/// Words compared whatever their spacing and letter case
pub(super) fn same_words(text: &str) -> String {
    let words: Vec<&str> = split(text).collect();
    casefold(&words.join(" "))
}

pub(super) fn int_value(n: i64) -> Value {
    Value::Int(Int::Small(n))
}

/// Result events as the drawer reads them, each under a number standing for its id as a text
pub(super) struct UploadRows {
    records: Records,
    ids: Vec<String>,
}

impl UploadRows {
    pub(super) fn of(data: &Value) -> UploadRows {
        let mut records = Records::default();
        let mut ids: Vec<String> = Vec::new();
        let details = get(data, "details");
        for e in maps(get(data, "events")) {
            if e.get("id").is_none() || pstr(e.get("k")) != "labitem" {
                continue;
            }
            let id = pstr(e.get("id"));
            let number = i64::try_from(ids.len()).unwrap_or(i64::MAX);
            let mut event = Map::new();
            event.insert("id", int_value(number));
            for key in ["k", "t", "imp", "folded"] {
                if let Some(v) = e.get(key) {
                    event.insert(key, v.clone());
                }
            }
            if let Some(d) = details.and_then(|d| get(d, &id)) {
                records.details.insert(number.to_string(), d.clone());
            }
            records
                .events
                .push(Event::read(event, &mut Unread::default()));
            ids.push(id);
        }
        UploadRows { records, ids }
    }

    pub(super) fn drawer<'a>(&'a self, ctx: &Ctx<'a>) -> UploadDrawer<'a> {
        UploadDrawer {
            rows: Drawer::of(&self.records, ctx),
            ids: &self.ids,
            ctx: *ctx,
        }
    }
}

pub(super) struct UploadDrawer<'a> {
    rows: Drawer<'a>,
    ids: &'a [String],
    ctx: Ctx<'a>,
}

/// A series as the drawer asks about it: all but its results
pub(super) struct Header {
    series: Series,
    canon: String,
}

pub(super) fn header(ctx: &Ctx<'_>, s: &Map) -> Header {
    let series = Series::read(without(s, &["pts", "txt"]), &mut Unread::default());
    let canon = units::canon(&series, &ctx.shelf.labs);
    Header { series, canon }
}

impl UploadDrawer<'_> {
    pub(super) fn series(&self, s: &Value) -> Header {
        match object_of(s) {
            Some(s) => header(&self.ctx, s),
            None => header(&self.ctx, &Map::new()),
        }
    }

    /// The row showing a result, by its event's id and its index
    pub(super) fn row(&mut self, of: &Header, p: &Value) -> Option<(String, usize)> {
        let (event, r) = row_of(&mut self.rows, of, p)?;
        let id = self.ids.get(usize::try_from(event).ok()?)?;
        Some((id.clone(), r))
    }
}

pub(super) fn row_of(rows: &mut Drawer<'_>, of: &Header, p: &Value) -> Option<(i64, usize)> {
    let all = items(p);
    if all.is_empty() {
        return None;
    }
    rows.row_of(&of.series, &of.canon, &Held::list(all))
}

/// A list of series ids, one for all that ask for it: two are the same where they are the one list, so that what is
/// made of a list is kept by it without reading it through
#[derive(Clone, Debug, Default)]
pub(super) struct Ids(pub(super) Rc<[i64]>);

impl PartialEq for Ids {
    fn eq(&self, other: &Ids) -> bool {
        Rc::ptr_eq(&self.0, &other.0)
    }
}

impl Eq for Ids {}

impl Hash for Ids {
    fn hash<H: Hasher>(&self, state: &mut H) {
        Rc::as_ptr(&self.0).hash(state);
    }
}

impl std::ops::Deref for Ids {
    type Target = [i64];

    fn deref(&self) -> &[i64] {
        &self.0
    }
}

/// Sorted, each once
impl FromIterator<i64> for Ids {
    fn from_iter<T: IntoIterator<Item = i64>>(ids: T) -> Ids {
        let ids: BTreeSet<i64> = ids.into_iter().collect();
        Ids(ids.into_iter().collect())
    }
}
