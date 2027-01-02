//! Menstrual cycle records from the phone apps, and what is shown of them: which records are read, what is taken out
//! of an upload ([`strip`]), and what the page is given. Only what was recorded: nothing here adds or guesses a day.
//!
//! No type here writes what it holds with `{:?}`.

use std::collections::{BTreeMap, HashSet};
use std::fmt;

use indexmap::IndexMap;
use pycompat::date::{Date, DateTime};
use pycompat::json::{self, Int, Key, Object, Value, truthy};
use pycompat::text::{Major, first, join_words, lower, major, strip as trimmed};

/// Health Connect's names of the cycle records, and the kind each is
pub const HC: [(&str, &str); 5] = [
    ("menstruation_flow", "flow"),
    ("menstruation_period", "period"),
    ("ovulation_test", "ovulation"),
    ("cervical_mucus", "mucus"),
    ("intermenstrual_bleeding", "spotting"),
];
/// Never kept, on or off
pub const HC_NEVER: [&str; 1] = ["sexual_activity"];
/// Cycle data that isn't shown: off, it isn't kept either
pub const HC_ALSO: [&str; 1] = ["basal_body_temperature"];
/// Health Auto Export's names and HealthKit's identifiers, and the kind each is
pub const HAE: [(&str, &str); 13] = [
    ("menstrual_flow", "flow"),
    ("menstruation", "flow"),
    ("menstruation_flow", "flow"),
    ("ovulation_test_result", "ovulation"),
    ("ovulation_test", "ovulation"),
    ("cervical_mucus_quality", "mucus"),
    ("cervical_mucus", "mucus"),
    ("intermenstrual_bleeding", "spotting"),
    ("spotting", "spotting"),
    ("hkcategorytypeidentifiermenstrualflow", "flow"),
    ("hkcategorytypeidentifierovulationtestresult", "ovulation"),
    ("hkcategorytypeidentifiercervicalmucusquality", "mucus"),
    ("hkcategorytypeidentifierintermenstrualbleeding", "spotting"),
];
pub const HAE_NEVER: [&str; 2] = ["sexual_activity", "hkcategorytypeidentifiersexualactivity"];
/// HealthKit's other reproductive health records: nothing reads them; off, they aren't kept
const REPRODUCTIVE: [&str; 11] = [
    "pregnancy",
    "pregnancy_test_result",
    "contraceptive",
    "lactation",
    "progesterone_test_result",
    "irregular_menstrual_cycles",
    "infrequent_menstrual_cycles",
    "prolonged_menstrual_periods",
    "persistent_intermenstrual_bleeding",
    "bleeding_during_pregnancy",
    "bleeding_after_pregnancy",
];
const TEMPERATURE: [&str; 2] = [
    "basal_body_temperature",
    "hkquantitytypeidentifierbasalbodytemperature",
];
/// Names Health Auto Export shows for some of them, beside those above
const SHOWN: [&str; 3] = [
    "Infrequent Menstrual Cycle",
    "Prolonged Menstrual Period",
    "Persistent Menstrual Bleeding",
];

const HEALTH_CONNECT: &str = "Health Connect";
const APPLE_HEALTH: &str = "Apple Health";
/// An iPhone's records' app
const IPHONE: &str = "healthkit_ios";
/// A record's "via": sent over the Life Dashboard Protocol, by an iPhone or another
const LDP: &str = "ldp";

const PREFIXES: [&str; 7] = [
    "hkcategoryvaluemenstrualflow",
    "hkcategoryvalueovulationtestresult",
    "hkcategoryvaluecervicalmucusquality",
    "flow",
    "result",
    "appearance",
    "sensation",
];
const START: [&str; 5] = [
    "isCycleStart",
    "is_cycle_start",
    "cycleStart",
    "HKMenstrualCycleStart",
    "menstrualCycleStart",
];

/// A Health Auto Export record's values: HealthKit's numbers and the words it may send
struct Values {
    numbers: &'static [(u32, &'static str)],
    words: &'static [(&'static str, &'static str)],
}

const FLOW: Values = Values {
    numbers: &[
        (1, "unspecified"),
        (2, "light"),
        (3, "medium"),
        (4, "heavy"),
        (5, "none"),
    ],
    words: &[
        ("light", "light"),
        ("medium", "medium"),
        ("heavy", "heavy"),
        ("unspecified", "unspecified"),
        ("unknown", "unspecified"),
        ("none", "none"),
        ("noflow", "none"),
    ],
};
const OVULATION: Values = Values {
    numbers: &[
        (1, "negative"),
        (2, "positive"),
        (3, "inconclusive"),
        (4, "high"),
    ],
    words: &[
        ("positive", "positive"),
        ("negative", "negative"),
        ("high", "high"),
        ("inconclusive", "inconclusive"),
        ("indeterminate", "inconclusive"),
        ("luteinizinghormonesurge", "positive"),
        ("lhsurge", "positive"),
        ("estrogensurge", "high"),
    ],
};
const MUCUS: Values = Values {
    numbers: &[
        (1, "dry"),
        (2, "sticky"),
        (3, "creamy"),
        (4, "watery"),
        (5, "egg white"),
    ],
    words: &[
        ("dry", "dry"),
        ("sticky", "sticky"),
        ("creamy", "creamy"),
        ("watery", "watery"),
        ("eggwhite", "egg white"),
        ("unusual", "unusual"),
    ],
};
const SENSATION: Values = Values {
    numbers: &[(1, "light"), (2, "medium"), (3, "heavy")],
    words: &[("light", "light"), ("medium", "medium"), ("heavy", "heavy")],
};

/// One record, as a row of the cycle table. Of two with the same app, kind and id, the later is the record.
#[derive(Clone, PartialEq)]
pub struct Entry {
    /// "hc", "hae" or another sender's key
    pub app: String,
    /// "flow", "period", "ovulation", "mucus" or "spotting"
    pub kind: String,
    pub id: String,
    pub src: String,
    /// "YYYY-MM-DD"
    pub day: String,
    pub end_day: Option<String>,
    pub v: Option<String>,
    pub v2: Option<String>,
}

impl fmt::Debug for Entry {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Entry")
    }
}

/// The records as cycle.json lists them
#[derive(Default, PartialEq)]
pub struct Records(Vec<Value>);

impl Records {
    /// A list read from a file; what of it isn't a record is passed over by [`view`]
    pub fn new(list: Vec<Value>) -> Records {
        Records(list)
    }

    pub fn list(&self) -> &[Value] {
        &self.0
    }

    pub(crate) fn into_list(self) -> Vec<Value> {
        self.0
    }

    pub fn is_empty(&self) -> bool {
        self.0.is_empty()
    }
}

impl fmt::Debug for Records {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Records")
    }
}

/// A Health Auto Export metric's name as the lists above spell it: lower case, words joined by `_`
fn hae_name(name: Option<&Value>) -> String {
    let Some(Value::Str(name)) = name else {
        return String::new();
    };
    let s = lower(trimmed(name));
    if s.starts_with("hk") {
        s
    } else {
        join_words(&s.replace('-', " ")).replace(' ', "_")
    }
}

/// A name as [`strip`] compares it: its letters and digits, lower-cased
fn plain(name: &str) -> String {
    lower(name)
        .chars()
        .filter(|&c| matches!(major(c), Major::L | Major::N))
        .collect()
}

/// Whether a name of the lists above, all ASCII, is the `plain` one
fn spells(listed: &str, plain: &str) -> bool {
    listed
        .chars()
        .filter(char::is_ascii_alphanumeric)
        .map(|c| c.to_ascii_lowercase())
        .eq(plain.chars())
}

/// Whether an Apple Health export is kept without its records of this HealthKit type, given in lower case: sexual
/// activity always, and unless `tracking` every cycle record and basal body temperature
pub fn left_out_of_export(kind: &str, tracking: bool) -> bool {
    if HAE_NEVER.contains(&kind) {
        return true;
    }
    // HealthKit's identifiers of the others are their names without the underscores
    let identified = |name: &str| {
        kind.strip_prefix("hkcategorytypeidentifier")
            .is_some_and(|rest| name.split('_').collect::<String>() == rest)
    };
    !tracking
        && (HAE.iter().any(|(listed, _)| *listed == kind)
            || TEMPERATURE.contains(&kind)
            || REPRODUCTIVE
                .iter()
                .any(|name| *name == kind || identified(name)))
}

/// Whether the records of a HealthKit type are never spoken of
pub(crate) fn never_spoken_of(kind: &str) -> bool {
    let kind = lower(kind);
    HAE.iter().any(|(listed, _)| *listed == kind)
        || HAE_NEVER.contains(&kind.as_str())
        || kind
            .strip_prefix("hkcategorytypeidentifier")
            .is_some_and(|rest| REPRODUCTIVE.iter().any(|n| spells(n, rest)))
}

/// Whether what has this plain name is taken out of an upload
fn goes(name: &str, on: bool) -> bool {
    let is = |listed: &&str| spells(listed, name);
    if HAE_NEVER.iter().chain(&HC_NEVER).any(is) {
        return true;
    }
    let identified = name.strip_prefix("hkcategorytypeidentifier");
    !on && (HAE.iter().chain(&HC).any(|(listed, _)| is(listed))
        || HC_ALSO
            .iter()
            .chain(&TEMPERATURE)
            .chain(&REPRODUCTIVE)
            .chain(&SHOWN)
            .any(is)
        || identified.is_some_and(|rest| REPRODUCTIVE.iter().any(|n| spells(n, rest))))
}

/// Whether an object's text under `field` is the name of something taken out
fn named_goes(item: &Value, field: &str, on: bool) -> bool {
    matches!(item, Value::Object(o)
        if matches!(o.get(field), Some(Value::Str(name)) if goes(&plain(name), on)))
}

/// Takes the items that `goes` out of a list, and says how many
fn take_out(list: &mut Vec<Value>, goes: impl Fn(&Value) -> bool) -> usize {
    let before = list.len();
    list.retain(|item| !goes(item));
    before - list.len()
}

/// A key that marks a record as a cycle's start
fn is_mark(key: &Key) -> bool {
    let key = plain(key.as_str());
    START.iter().any(|mark| spells(mark, &key))
}

/// Takes the cycle's start marks off an object, and says how many
fn unmark(item: &mut Value) -> usize {
    let Value::Object(o) = item else {
        return 0;
    };
    if !o.keys().any(is_mark) {
        return 0;
    }
    let before = o.len();
    *o = std::mem::take(o)
        .into_iter()
        .filter(|(key, _)| !is_mark(key))
        .collect();
    before - o.len()
}

/// [`unmark`] of a metric and its rows: the metric an object with its rows under "data", or the rows themselves
fn unmark_metric(metric: &mut Value) -> usize {
    let mut n = unmark(metric);
    let rows = match metric {
        Value::Object(o) => o.get_mut("data"),
        rows => Some(rows),
    };
    if let Some(Value::Array(rows)) = rows {
        n += rows.iter_mut().map(unmark).sum::<usize>();
    }
    n
}

/// "metrics": a list of objects with a "name", or an object keyed by name
fn strip_metrics(metrics: &mut Value, on: bool) -> usize {
    let mut n = 0;
    match metrics {
        Value::Array(list) => {
            n += take_out(list, |m| named_goes(m, "name", on));
            if !on {
                n += list.iter_mut().map(unmark_metric).sum::<usize>();
            }
        }
        Value::Object(by_name) => {
            // made anew: taking keys out one by one takes the square of the time
            for (name, mut metric) in std::mem::take(by_name) {
                if goes(&plain(name.as_str()), on) {
                    n += 1;
                    continue;
                }
                if !on {
                    n += unmark_metric(&mut metric);
                }
                by_name.insert(name, metric);
            }
        }
        _ => {}
    }
    n
}

/// One object of an upload's: the payload itself, or its "data"
fn strip_object(object: &mut Object, on: bool) -> usize {
    let mut n = 0;
    // made anew, as in `strip_metrics`
    for (key, mut value) in std::mem::take(object) {
        let name = plain(key.as_str());
        // the whole of it while tracking is off; on, only what is never kept
        let whole = match name.as_str() {
            "cycletracking" => !on || named_goes(&value, "name", on),
            _ => goes(&name, on),
        };
        if whole {
            n += 1;
            continue;
        }
        match (name.as_str(), &mut value) {
            ("metrics", metrics) => n += strip_metrics(metrics, on),
            ("cycletracking", Value::Array(list)) => {
                n += take_out(list, |e| named_goes(e, "name", on));
            }
            ("symptoms", Value::Array(list)) => {
                n += take_out(list, |e| named_goes(e, "name", on));
                if !on {
                    n += list.iter_mut().map(unmark).sum::<usize>();
                }
            }
            ("deletedrecords", Value::Array(list)) => {
                n += take_out(list, |d| named_goes(d, "type", on));
            }
            _ => {}
        }
        object.insert(key, value);
    }
    n
}

/// Takes out of an upload what isn't kept, at its top level and under "data":
///
/// - sexual activity always: a key, a metric, a symptom, a "cycleTracking" entry or a deletion of that name;
/// - with tracking off, every cycle record too, by those names; "cycleTracking" whole, whatever it holds; and the marks
///   of a cycle's start on symptoms and metric rows, which otherwise stay.
///
/// With tracking on, the rest of "cycleTracking" stays as sent: nothing reads it yet. Names are compared by their
/// letters and digits alone, lower-cased.
///
/// Returns how many keys, entries and marks went: over 0 whenever the payload changed, and the caller then writes it
/// again. It writes it again too when the reader says a key was repeated ([`pycompat::json::Read::repeated`]): the
/// value holds the last of them, and the bytes as sent hold them all.
pub fn strip(payload: &mut Value, on: bool) -> usize {
    let Value::Object(payload) = payload else {
        return 0;
    };
    let mut n = strip_object(payload, on);
    if let Some(Value::Object(data)) = payload.get_mut("data") {
        n += strip_object(data, on);
    }
    n
}

/// A value as its word, from a number or a word; None when it's neither
fn word(v: Option<&Value>, values: &Values) -> Option<&'static str> {
    let by_number = |n: u32| {
        values
            .numbers
            .iter()
            .find_map(|&(k, w)| (k == n).then_some(w))
    };
    let v = v?;
    match v {
        Value::Null | Value::Bool(_) => return None,
        Value::Int(Int::Small(n)) => return u32::try_from(*n).ok().and_then(by_number),
        Value::Float(x) | Value::Decimal(x, _) if !x.is_finite() => return None,
        // in range by the check, and whole
        Value::Float(x) | Value::Decimal(x, _) if *x == x.trunc() => {
            return (0.0..1e9)
                .contains(x)
                .then(|| by_number(*x as u32))
                .flatten();
        }
        _ => {}
    }
    let mut w: String = lower(&json::py_str(v))
        .chars()
        .filter(|c| c.is_ascii_lowercase() || c.is_ascii_digit())
        .collect();
    if !w.is_empty() && w.bytes().all(|b| b.is_ascii_digit()) {
        return w.parse().ok().and_then(by_number);
    }
    if let Some(rest) = PREFIXES
        .iter()
        .find_map(|p| w.strip_prefix(p).filter(|rest| !rest.is_empty()))
    {
        w = rest.to_owned();
    }
    values
        .words
        .iter()
        .find_map(|&(k, said)| (k == w).then_some(said))
}

/// The value and the detail of one record, or None when it can't be read. The detail is cervical mucus's sensation,
/// or "start" for flow marked as a cycle's start.
fn parse(kind: &str, r: &Object) -> Option<(Option<&'static str>, Option<&'static str>)> {
    let first = |name: &str| {
        r.get(name)
            .or_else(|| r.get("value"))
            .or_else(|| r.get("qty"))
    };
    match kind {
        "flow" => {
            let v = word(first("flow"), &FLOW)?;
            let start = START.iter().any(|k| match r.get(k) {
                Some(Value::Bool(b)) => *b,
                Some(Value::Int(Int::Small(n))) => *n == 1,
                Some(Value::Float(x) | Value::Decimal(x, _)) => *x == 1.0,
                Some(Value::Str(s)) => matches!(s.as_str(), "1" | "true" | "yes" | "Yes"),
                _ => false,
            });
            Some((Some(v), start.then_some("start")))
        }
        "ovulation" => Some((Some(word(first("result"), &OVULATION)?), None)),
        "mucus" => {
            let v = word(first("appearance"), &MUCUS);
            let s = word(r.get("sensation"), &SENSATION);
            (v.is_some() || s.is_some()).then_some((v, s))
        }
        // spotting: its day is all it says
        _ => Some((None, None)),
    }
}

/// A Health Auto Export cycle metric's records, as the Apple Health importer folds them in; none for a metric of
/// another name. `when` reads a record's date, in its own offset. A row of the same source and time as another has its
/// id.
pub fn from_hae(name: &str, rows: &[Value], when: fn(&str) -> Option<DateTime>) -> Vec<Entry> {
    let name = hae_name(Some(&Value::Str(name.to_owned())));
    let Some(kind) = HAE
        .iter()
        .find_map(|&(n, kind)| (n == name).then_some(kind))
    else {
        return Vec::new();
    };
    rows.iter()
        .filter_map(|row| {
            let Value::Object(r) = row else { return None };
            let time = |key: &str| match r.get(key) {
                Some(Value::Str(s)) => when(s),
                _ => None,
            };
            let t = time("date").or_else(|| time("startDate"))?;
            let (v, v2) = parse(kind, r)?;
            let src = r
                .get("source")
                .filter(|v| truthy(v))
                .map(json::py_str)
                .unwrap_or_default();
            Some(Entry {
                app: "hae".to_owned(),
                kind: kind.to_owned(),
                id: format!("{src}|{}", t.isoformat()),
                src,
                day: t.date.isoformat(),
                end_day: None,
                v: v.map(str::to_owned),
                v2: v2.map(str::to_owned),
            })
        })
        .collect()
}

/// A record's app as cycle.json says it
fn app_name(key: &str) -> String {
    match key {
        "hc" => HEALTH_CONNECT.to_owned(),
        "hae" | IPHONE => APPLE_HEALTH.to_owned(),
        "" => "Another app".to_owned(),
        other => format!("Another app: {other}"),
    }
}

fn object<'a>(fields: impl IntoIterator<Item = (&'a str, Value)>) -> Object {
    let mut out = Object::new();
    for (name, value) in fields {
        out.insert(Key::from(name.to_owned()), value);
    }
    out
}

fn text(s: &str) -> Value {
    Value::Str(s.to_owned())
}

/// Every record kept, as cycle.json lists them, by day
pub fn records(entries: &[Entry]) -> Records {
    let mut rows = BTreeMap::new();
    for e in entries {
        rows.insert((e.app.as_str(), e.kind.as_str(), e.id.as_str()), e);
    }
    let mut rows: Vec<&Entry> = rows.into_values().collect();
    rows.sort_by_key(|e| (&e.day, &e.kind, &e.app, &e.src, &e.id));
    let list = rows.into_iter().map(|e| {
        let mut r = object([
            ("kind", text(&e.kind)),
            ("day", text(&e.day)),
            ("app", Value::Str(app_name(&e.app))),
        ]);
        let said = |s: &Option<String>| s.clone().filter(|s| !s.is_empty());
        for (name, value) in [
            ("end", said(&e.end_day)),
            ("value", said(&e.v)),
            ("detail", said(&e.v2)),
            ("source", Some(e.src.clone()).filter(|s| !s.is_empty())),
            // an iPhone's or another sender's: shown first on a day, as the Android app's
            (
                "via",
                (e.app != "hc" && e.app != "hae").then(|| LDP.to_owned()),
            ),
        ] {
            if let Some(value) = value {
                r.insert(Key::from(name.to_owned()), Value::Str(value));
            }
        }
        Value::Object(r)
    });
    Records(list.collect())
}

/// One record as [`view`] reads it
struct Record<'a> {
    kind: &'a str,
    day: &'a str,
    fields: &'a Object,
}

impl<'a> Record<'a> {
    fn of(v: &'a Value) -> Option<Record<'a>> {
        let Value::Object(fields) = v else {
            return None;
        };
        let (Some(Value::Str(kind)), Some(Value::Str(day))) =
            (fields.get("kind"), fields.get("day"))
        else {
            return None;
        };
        let known = HC.iter().any(|(_, k)| *k == kind.as_str());
        (known && date(day).is_some()).then_some(Record { kind, day, fields })
    }

    /// A field, null where there is none
    fn get(&self, name: &str) -> Value {
        self.fields.get(name).cloned().unwrap_or(Value::Null)
    }

    fn is(&self, name: &str, value: &str) -> bool {
        matches!(self.fields.get(name), Some(Value::Str(s)) if s == value)
    }

    fn source(&self) -> &'a str {
        match self.fields.get("source") {
            Some(Value::Str(s)) => s,
            _ => "",
        }
    }

    /// Any Life Dashboard Protocol sender's
    fn ldp(&self) -> bool {
        self.is("app", HEALTH_CONNECT) || self.is("via", LDP)
    }

    /// Of a day's flows, the heavier
    fn heavy(&self) -> u8 {
        match self.fields.get("value") {
            Some(Value::Str(s)) => match s.as_str() {
                "unspecified" => 1,
                "light" => 2,
                "medium" => 3,
                "heavy" => 4,
                _ => 0,
            },
            _ => 0,
        }
    }
}

fn date(s: &str) -> Option<Date> {
    Date::parse(first(s, 10))
}

/// Apps' names once each, Health Connect's and Apple Health's first: "Health Connect and Apple Health"; null for none
fn names<'a>(all: impl IntoIterator<Item = &'a Value>) -> Value {
    let mut seen = IndexMap::new();
    for name in all {
        if let Value::Str(s) = name
            && !s.is_empty()
        {
            seen.insert(s.as_str(), ());
        }
    }
    let mut names: Vec<&str> = seen.into_keys().collect();
    names.sort_by_key(|&n| (n != HEALTH_CONNECT, n != APPLE_HEALTH));
    match names.split_last() {
        None => Value::Null,
        Some((last, [])) => text(last),
        Some((last, before)) => Value::Str(format!("{} and {last}", before.join(", "))),
    }
}

/// A period, or a run of days with flow
struct Span {
    from: String,
    to: String,
    logged: bool,
    flow: Vec<Value>,
    app: Value,
    source: Value,
    /// Each app's own dates, of a period logged with different ones
    periods: Vec<(String, String, Value, Value)>,
}

/// Whether logged periods that overlap are one period: each has the last one's first day before its own last, and no
/// app has two, unless each is another source's
fn one(group: &[Span]) -> bool {
    let Some((last, before)) = group.split_last() else {
        return false;
    };
    let mut sources: BTreeMap<String, Vec<&Value>> = BTreeMap::new();
    for p in group {
        sources
            .entry(json::py_str(&p.app))
            .or_default()
            .push(&p.source);
    }
    before.iter().all(|p| last.from < p.to)
        && sources.values().all(|xs| {
            let different: HashSet<String> = xs.iter().map(|x| json::py_str(x)).collect();
            xs.len() == 1 || (xs.iter().all(|x| truthy(x)) && different.len() == xs.len())
        })
}

/// Logged periods, those that are one period logged in two apps or more with different dates made one entry that says
/// each app's own dates. No dates or length are made from both.
fn together(mut periods: Vec<Span>) -> Vec<Span> {
    periods.sort_by(|a, b| (&a.from, &a.to).cmp(&(&b.from, &b.to)));
    // those that overlap, one another's or through others, together, each with its last day
    let mut groups: Vec<(String, Vec<Span>)> = Vec::new();
    for p in periods {
        match groups.last_mut() {
            Some((end, group)) if p.from < *end => {
                if p.to > *end {
                    end.clone_from(&p.to);
                }
                group.push(p);
            }
            _ => groups.push((p.to.clone(), vec![p])),
        }
    }
    let mut out = Vec::new();
    for (_, group) in groups {
        if group.len() == 1 || !one(&group) {
            out.extend(group);
            continue;
        }
        let app = names(group.iter().map(|p| &p.app));
        let source = names(group.iter().map(|p| &p.source));
        let each = group
            .iter()
            .map(|p| {
                (
                    p.from.clone(),
                    p.to.clone(),
                    p.app.clone(),
                    p.source.clone(),
                )
            })
            .collect();
        if let Some(mut first) = group.into_iter().next() {
            (first.app, first.source, first.periods) = (app, source, each);
            out.push(first);
        }
    }
    out
}

/// A day's flow of its records: each app's source's own (its first, or the one marked as a cycle's start), then
/// between sources Health Connect's, any over a "none", and of one app's sources the heaviest. A start marked by any
/// is the day's.
fn day_flow<'a, 'b>(records: &[&'b Record<'a>]) -> Option<(&'b Record<'a>, bool)> {
    let mut own: IndexMap<(String, &str), &Record> = IndexMap::new();
    for &r in records {
        let held = own
            .entry((json::py_str(&r.get("app")), r.source()))
            .or_insert(r);
        if r.is("detail", "start") {
            *held = r;
        }
    }
    let mut best: Option<&Record> = None;
    for &r in own.values() {
        let better = best.is_none_or(|b| {
            b.is("value", "none")
                || (r.get("app") == b.get("app") && r.ldp() == b.ldp() && r.heavy() > b.heavy())
        });
        if better {
            best = Some(r);
        }
    }
    let start = own.values().any(|r| r.is("detail", "start"));
    best.map(|best| (best, start))
}

/// The day a period ends: the end it says, else its own day. None for an end that is no day, whose period isn't shown.
fn period_end(r: &Record) -> Option<String> {
    let end = match r.fields.get("end") {
        Some(v) if truthy(v) => json::py_str(v),
        _ => r.day.to_owned(),
    };
    date(&end).is_some().then_some(end)
}

/// Whether one of the records is shown by no part of [`view`] for being no record it can read
pub fn passed_over(records: &Records) -> bool {
    let read = |v| Record::of(v).is_some_and(|r| r.kind != "period" || period_end(&r).is_some());
    !records.list().iter().all(read)
}

/// What the page is given of the records: `{"spans": [{from, to, logged, flow: [[day, value]], app, source,
/// periods?}], "marks": [{kind, day, value?, detail?, app, source?}]}`
pub fn view(records: &Records) -> Value {
    let mut recs: Vec<Record> = records.list().iter().filter_map(Record::of).collect();
    // by day, a Life Dashboard sender's first
    recs.sort_by_key(|r| (r.day, !r.ldp(), r.source()));
    let mut seen = HashSet::new();
    let mut periods = Vec::new();
    for r in recs.iter().filter(|r| r.kind == "period") {
        let Some(end) = period_end(r) else {
            continue;
        };
        let to = end.as_str().max(r.day).to_owned();
        if seen.insert((r.day, to.clone())) {
            periods.push(Span {
                from: r.day.to_owned(),
                to,
                logged: true,
                flow: Vec::new(),
                app: r.get("app"),
                source: r.get("source"),
                periods: Vec::new(),
            });
        }
    }
    let mut periods = together(periods);
    let mut days: BTreeMap<&str, Vec<&Record>> = BTreeMap::new();
    for r in recs.iter().filter(|r| r.kind == "flow") {
        days.entry(r.day).or_default().push(r);
    }
    // where each period ends, the last of its apps' ends
    let ends: Vec<String> = periods
        .iter()
        .map(|p| {
            let each = p.periods.iter().map(|x| &x.1);
            each.max().map_or(&p.to, |last| last).clone()
        })
        .collect();
    // the periods before this one ended before the day at hand; days and periods both come in order
    let mut open = 0;
    // each run, with its apps' names
    let mut runs: Vec<(Span, Vec<Value>)> = Vec::new();
    let mut last: Option<i64> = None;
    for (day, of_day) in days {
        let Some((r, start)) = day_flow(&of_day) else {
            continue;
        };
        // a flow record without a value says nothing of the day
        let value = r.get("value");
        if r.is("value", "none") || value == Value::Null {
            continue;
        }
        let flow = Value::Array(vec![text(day), value]);
        let within = |from: &str, to: &str| from <= day && day <= to;
        while ends.get(open).is_some_and(|end| end.as_str() < day) {
            open += 1;
        }
        let mut begun = periods
            .iter_mut()
            .skip(open)
            .take_while(|p| p.from.as_str() <= day);
        let inside = begun.find(|p| {
            if p.periods.is_empty() {
                within(&p.from, &p.to)
            } else {
                p.periods.iter().any(|x| within(&x.0, &x.1))
            }
        });
        if let Some(period) = inside {
            period.flow.push(flow);
            continue;
        }
        let ordinal = date(day).map(|d| d.ordinal());
        let follows = ordinal.zip(last).is_some_and(|(d, last)| d - last == 1);
        match runs.last_mut() {
            Some((run, apps)) if follows && !start => {
                run.to = day.to_owned();
                run.flow.push(flow);
                apps.push(r.get("app"));
            }
            _ => {
                let run = Span {
                    from: day.to_owned(),
                    to: day.to_owned(),
                    logged: false,
                    flow: vec![flow],
                    app: r.get("app"),
                    source: r.get("source"),
                    periods: Vec::new(),
                };
                runs.push((run, vec![r.get("app")]));
            }
        }
        last = ordinal;
    }
    // a run from two apps or more names each
    for (mut run, apps) in runs {
        let named = names(&apps);
        if named != Value::Null {
            run.app = named;
        }
        periods.push(run);
    }
    periods.sort_by(|a, b| (&a.from, &a.to).cmp(&(&b.from, &b.to)));
    let mut seen = HashSet::new();
    let mut marks = Vec::new();
    for r in recs
        .iter()
        .filter(|r| matches!(r.kind, "ovulation" | "mucus" | "spotting"))
    {
        let said = |name: &str| json::py_str(&r.get(name));
        if seen.insert((r.kind, r.day, said("value"), said("detail"))) {
            let fields = ["kind", "day", "value", "detail", "app", "source"];
            let kept = fields
                .into_iter()
                .filter_map(|name| Some((name, r.fields.get(name).filter(|v| truthy(v))?.clone())));
            marks.push((r.day, r.kind, object(kept)));
        }
    }
    marks.sort_by_key(|&(day, kind, _)| (day, kind));
    let spans = periods.into_iter().map(span_value).collect();
    let marks = marks
        .into_iter()
        .map(|(_, _, m)| Value::Object(m))
        .collect();
    Value::Object(object([
        ("spans", Value::Array(spans)),
        ("marks", Value::Array(marks)),
    ]))
}

fn span_value(s: Span) -> Value {
    let mut out = object([
        ("from", Value::Str(s.from)),
        ("to", Value::Str(s.to)),
        ("logged", Value::Bool(s.logged)),
        ("flow", Value::Array(s.flow)),
        ("app", s.app),
    ]);
    if truthy(&s.source) {
        out.insert(Key::from("source".to_owned()), s.source);
    }
    if !s.periods.is_empty() {
        let each = s.periods.into_iter().map(|(from, to, app, source)| {
            let fields = [
                ("from", Value::Str(from)),
                ("to", Value::Str(to)),
                ("app", app),
                ("source", source),
            ];
            Value::Object(object(fields.into_iter().filter(|(_, v)| truthy(v))))
        });
        out.insert(
            Key::from("periods".to_owned()),
            Value::Array(each.collect()),
        );
    }
    Value::Object(out)
}
