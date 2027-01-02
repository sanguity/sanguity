//! A recorded area of 0.4.2's actions (tools/recorder/README.md, "What each action writes") asked of the actions.
//!
//! An area's table says what each step is asked of, by the step's name: a request's `METHOD path` (the path below its
//! profile, `{}` for a part that is an id), `do <name>` for what is done beside the requests, and the first key of any
//! other step. A name listed as not yet replayed is put into the store as recorded, so that the steps after it find
//! what they would (`*` is every name). A name in neither fails, and so does an entry of any list that meets nothing.
//! The clock, a `fill`, a `meanwhile`, the page's records and the outcome a note records are seen to here

use std::cell::{Cell as Flag, RefCell};
use std::collections::{BTreeMap, BTreeSet};
use std::fs;
use std::path::Path;
use std::sync::Arc;

use actions::{ActionError, By, Call, Denied, Desk, Helper, Kind};
use pycompat::date::{Date, DateTime, Offset};
use pycompat::json::{Int, Object, Value};
use pycompat::zone::Zone;
use records::Edition;
use sha2::{Digest, Sha256};
use store::activity::System;
use store::raw::{self, Cell, Change};
use store::rows::people::{Role, profiles};
use store::rows::{ProfileId, UserId};
use vault::password::Pepper;

use super::Made;
use super::canon::{self, Randoms};
use super::desk;
use super::held::{self, Held, LEFT_OUT, USERS};
use super::helper::Refusing;

/// The recorder's people, whose ids are their places from 1
const PEOPLE: [&str; 5] = ["owner", "editor", "viewer", "none", "admin"];

/// What an answer says of the people by their names
fn username(who: usize) -> &'static str {
    match who {
        0 => "recorder",
        _ => PEOPLE.get(who).copied().unwrap_or_default(),
    }
}

/// The address the recorder's requests come from
const ADDRESS: &str = "127.0.0.1";

const EPOCH: i64 = 719_163;

const MEANWHILE: &str = " as the next change begins";

/// The notes that record what the step before came to
const OUTCOMES: [&str; 3] = ["refused", "restored", "temporary"];

/// What an action's answer is: read JSON, or bytes
pub enum Answer {
    Json(Value),
    Bytes(Vec<u8>),
}

/// What a request is answered with, as its route would answer it
pub struct Reply {
    pub status: i64,
    pub answer: Answer,
    /// Besides the usual ones and the content type of JSON; none for a usual one that isn't sent
    pub headers: Vec<(&'static str, Option<String>)>,
}

impl Reply {
    pub fn json(status: i64, answer: Value) -> Reply {
        Reply {
            status,
            answer: Answer::Json(answer),
            headers: Vec::new(),
        }
    }
}

/// One step, as an area's action is asked it
pub struct At<'a> {
    pub desk: &'a Desk,
    pub call: Call<'a>,
    /// The step as recorded, its random values those of this run, without what it is to be answered and to change
    pub step: &'a Object,
    /// The profile of the path, the first where it names none
    pub profile: ProfileId,
    pub kept: &'a mut Kept,
    pub helper: Arc<dyn Helper>,
    /// What stands in each `{}` of the pattern
    pub parts: Vec<String>,
    /// Random values an answer or a file holds that no row does
    pub drawn: Vec<String>,
}

impl At<'_> {
    /// The JSON sent, null for none
    pub fn body(&self) -> Value {
        self.step.get("body").cloned().unwrap_or(Value::Null)
    }

    /// The bytes sent
    pub fn bytes(&self) -> Made<Vec<u8>> {
        let decoded = |value: Option<&Value>| match value {
            Some(Value::Str(text)) => vault::base::decode_strict(text.as_bytes()),
            _ => None,
        };
        let Value::Object(body) = self.body() else {
            return Err("no bytes were sent".into());
        };
        let Some(Value::Array(parts)) = body.get("parts") else {
            return Ok(decoded(body.get("base64")).ok_or("no bytes were sent")?);
        };
        let mut out = Vec::new();
        for part in parts {
            let Value::Array(part) = part else {
                return Err("a part of a body".into());
            };
            let bytes = decoded(part.first()).ok_or("a part's bytes")?;
            let Some(Value::Int(Int::Small(times))) = part.get(1) else {
                return Err("a part's count".into());
            };
            out.extend(bytes.repeat(usize::try_from(*times)?));
        }
        Ok(out)
    }

    /// A value of the path's query, as it is written there
    pub fn query(&self, name: &str) -> Option<String> {
        let path = said(self.step, "path")?;
        let (_, query) = path.split_once('?')?;
        let mut pairs = query.split('&').filter_map(|pair| pair.split_once('='));
        pairs
            .find(|(key, _)| *key == name)
            .map(|(_, value)| value.to_owned())
    }
}

pub type Does = fn(&mut At<'_>) -> Result<Reply, ActionError>;

/// One area's table: what each step is asked of, and what isn't replayed yet and why
pub struct Area<'a> {
    pub does: &'a [(&'a str, Does)],
    pub not_yet: &'a [(&'a str, &'a str)],
    pub helper: fn() -> Arc<dyn Helper>,
    /// Where a case can't be carried to its end, as `case step number`, and why
    pub cut: &'a [(&'a str, &'a str)],
    /// Steps whose answer keeps under `brief` what isn't a part of it, and why
    pub own_brief: &'a [(&'a str, &'a str)],
    /// Steps whose action changes the sessions, and why
    pub sessions: &'a [(&'a str, &'a str)],
    /// A step's name and a key of it, beyond the usual ones, that its action sees to
    pub reads: &'a [(&'a str, &'a str)],
    /// Steps, as `case step number`, put in as recorded though their name has an action: what it does there differs by
    /// design, and why
    pub carried: &'a [(&'a str, &'a str)],
    /// Steps where a role changed meanwhile says nothing of the check under the write lock, and why
    pub unproven: &'a [(&'a str, &'a str)],
    /// Steps whose 200 answer is a page of the server's, which no action makes: their status, rows, files and
    /// unwatched are compared, and why
    pub pages: &'a [(&'a str, &'a str)],
    /// Steps, as `case step number`, refused by a check of the request's route before its action is asked: put in as
    /// recorded, and why
    pub routes: &'a [(&'a str, &'a str)],
}

impl Area<'_> {
    /// An area with nothing listed
    pub const fn new(helper: fn() -> Arc<dyn Helper>) -> Self {
        Area {
            does: &[],
            not_yet: &[],
            helper,
            cut: &[],
            own_brief: &[],
            sessions: &[],
            carried: &[],
            reads: &[],
            unproven: &[],
            pages: &[],
            routes: &[],
        }
    }
}

/// What the step before was answered by its action
pub enum Last {
    Answered(Value),
    /// The words it was refused in
    Refused(String),
}

/// What a case keeps from one step to the next
#[derive(Default)]
pub struct Kept {
    pub values: BTreeMap<String, Value>,
    pub last: Option<Last>,
}

/// How much of a recording was replayed
#[derive(Debug, Default)]
pub struct Ran {
    pub asked: usize,
    pub carried: usize,
}

fn said<'a>(step: &'a Object, key: &str) -> Option<&'a str> {
    match step.get(key) {
        Some(Value::Str(text)) => Some(text),
        _ => None,
    }
}

fn int(step: &Object, key: &str) -> Option<i64> {
    match step.get(key) {
        Some(Value::Int(Int::Small(n))) => Some(*n),
        _ => None,
    }
}

fn object(value: &Value) -> Made<&Object> {
    match value {
        Value::Object(map) => Ok(map),
        _ => Err("an object was expected".into()),
    }
}

/// A list, or none where there is nothing; anything else is an error
fn array<'a>(value: Option<&'a Value>, of: &str) -> Made<&'a [Value]> {
    match value {
        Some(Value::Array(items)) => Ok(items),
        None => Ok(&[]),
        Some(_) => Err(format!("{of}: no list").into()),
    }
}

fn pairs(list: Vec<(String, Value)>) -> Value {
    Value::Object(list.into_iter().collect())
}

fn text(s: &str) -> Value {
    Value::Str(s.to_owned())
}

fn number(n: usize) -> Value {
    Value::Int(Int::Small(i64::try_from(n).unwrap_or(i64::MAX)))
}

// ------------------------------------------------------------ random values

/// The recording's random values, and which of this run's stands for each
#[derive(Clone)]
struct Names {
    recorded: Arc<Randoms>,
    ours: BTreeMap<String, String>,
    theirs: BTreeMap<String, String>,
    /// What a value met for the first time may be: drawn by this run
    fresh: BTreeSet<String>,
    /// What was put in as recorded, which stands for itself
    carried: BTreeSet<String>,
}

/// Hex in small letters is renamed only to the same
fn hex(text: &str) -> bool {
    text.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'))
}

impl Names {
    /// Whether `ours` is `recorded` with each random value renamed, one for one
    fn pair(&mut self, recorded: &str, ours: &str) -> bool {
        let mut rest = ours;
        for (at, part) in self
            .recorded
            .clone()
            .split(recorded)
            .into_iter()
            .enumerate()
        {
            let taken = if at % 2 == 0 {
                rest.strip_prefix(part)
            } else {
                rest.split_at_checked(part.len())
                    .filter(|(mine, _)| hex(part) == hex(mine))
                    .filter(|(mine, _)| self.stands_for(mine, part))
                    .map(|(_, rest)| rest)
            };
            let Some(taken) = taken else {
                return false;
            };
            rest = taken;
        }
        rest.is_empty()
    }

    /// Whether `mine` is this run's for the recording's `part`, as it was before or from now on
    fn stands_for(&mut self, mine: &str, part: &str) -> bool {
        if let Some(to) = self.ours.get(part) {
            return to == mine;
        }
        let known = self.fresh.contains(mine) || (mine == part && self.carried.contains(mine));
        if !known || self.theirs.contains_key(mine) {
            return false;
        }
        self.ours.insert(part.to_owned(), mine.to_owned());
        self.theirs.insert(mine.to_owned(), part.to_owned());
        true
    }

    /// Notes the recording's random values that `value` holds as put in as recorded
    fn carry(&mut self, value: &Value) {
        let text = canon::dumps(value);
        let parts = self.recorded.split(&text).into_iter();
        let found: Vec<String> = parts.skip(1).step_by(2).map(str::to_owned).collect();
        self.carried.extend(found);
    }

    /// `value` with each of the recording's random values written as this run's, where one is known
    fn put_ours(&self, value: &Value) -> Value {
        let text = |text: &str| {
            let parts = self.recorded.split(text).into_iter().enumerate();
            let parts = parts.map(|(at, part)| match self.ours.get(part) {
                Some(ours) if at % 2 == 1 => ours.as_str(),
                _ => part,
            });
            parts.collect::<String>()
        };
        match value {
            Value::Str(said) => Value::Str(text(said)),
            Value::Array(items) => Value::Array(items.iter().map(|v| self.put_ours(v)).collect()),
            Value::Object(map) => {
                let all = map.iter().map(|(k, v)| (text(k), self.put_ours(v)));
                pairs(all.collect())
            }
            other => other.clone(),
        }
    }

    /// Where `ours` isn't `recorded`, in order and in kind, random values aside
    fn differs(&mut self, recorded: &Value, ours: &Value, at: &str) -> Option<String> {
        let shown = |value: &Value| canon::dumps(value).replace('\n', " ");
        let here = || {
            Some(format!(
                "{at}: {} recorded, {} here",
                shown(recorded),
                shown(ours)
            ))
        };
        match (recorded, ours) {
            (Value::Str(a), Value::Str(b)) if self.pair(a, b) => None,
            (Value::Array(a), Value::Array(b)) if a.len() == b.len() => a
                .iter()
                .zip(b)
                .enumerate()
                .find_map(|(i, (a, b))| self.differs(a, b, &format!("{at}[{i}]"))),
            (Value::Object(a), Value::Object(b)) if a.len() == b.len() => {
                a.iter().zip(b.iter()).find_map(|((ka, a), (kb, b))| {
                    let at = format!("{at}.{}", ka.as_str());
                    match self.pair(ka, kb) {
                        true => self.differs(a, b, &at),
                        false => Some(format!("{at}: {} here in its place", kb.as_str())),
                    }
                })
            }
            (Value::Null | Value::Bool(_) | Value::Int(_), b) if recorded == b => None,
            // by how it is written: -0.0 isn't 0.0
            (Value::Float(_), Value::Float(_)) if shown(recorded) == shown(ours) => None,
            _ => here(),
        }
    }
}

// ------------------------------------------------------------ what is written short

/// This run's random values, as a hash leaves them out
pub struct Drawn {
    random: Randoms,
    /// Those of digits alone, which `Randoms` takes for ordinary text: each is marked as one drawn
    digits: Vec<String>,
}

impl Drawn {
    /// `drawn`: the values, `itself` saying which of them are written as the recording has them
    fn new(drawn: &[String], itself: impl Fn(&str) -> bool) -> Drawn {
        let alone = |v: &&String| v.len() >= 8 && v.bytes().all(|b| b.is_ascii_digit());
        let digits = drawn.iter().filter(alone).filter(|v| !itself(v));
        let digits: BTreeSet<&String> = digits.collect();
        let mut all = drawn.to_vec();
        all.extend(digits.iter().map(|v| format!("v{v}")));
        Drawn {
            random: Randoms::new(&all),
            digits: digits.into_iter().cloned().collect(),
        }
    }
}

/// The hash that stands beside what a recording leaves out (`acts.digest`)
fn digest(value: &Value, drawn: &Drawn) -> Value {
    let canonical = match value {
        // the canonical form's mark of bytes, which a value of that shape would not be written as
        Value::Object(map) if map.contains_key("~bytes") => {
            canon::dumps(value).replacen("\"~~bytes\"", "\"~bytes\"", 1)
        }
        value => canon::dumps(value),
    };
    let marked = drawn.digits.iter().fold(canonical, |text, value| {
        text.replace(value.as_str(), &format!("v{value}"))
    });
    Value::Str(canon::hashed(&marked, &drawn.random).0)
}

/// The hash of a value as this run makes it, `drawn` being the random values it drew
pub fn hashed_here(value: &Value, drawn: &[String]) -> Value {
    digest(value, &Drawn::new(drawn, |_| false))
}

/// `ours` written as `recorded` is: a long list by its ends, the records by their keys, an answer by a part of it, each
/// with the hash of the whole. `own`: what the recording keeps under `brief` isn't a part of the answer
fn written_as(recorded: &Value, ours: &Value, random: &Drawn, own: bool) -> Value {
    let short = |keys: &[&str]| match recorded {
        Value::Object(map) => {
            map.len() == keys.len() && keys.iter().all(|key| map.contains_key(key))
        }
        _ => false,
    };
    let Value::Object(short_of) = recorded else {
        return match (recorded, ours) {
            (Value::Array(a), Value::Array(b)) => Value::Array(
                b.iter()
                    .enumerate()
                    .map(|(i, b)| written_as(a.get(i).unwrap_or(&Value::Null), b, random, own))
                    .collect(),
            ),
            _ => ours.clone(),
        };
    };
    let sha = || digest(ours, random);
    let ends = |side: &str, items: &[Value]| {
        written_as(
            short_of.get(side).unwrap_or(&Value::Null),
            &Value::Array(items.to_vec()),
            random,
            own,
        )
    };
    match ours {
        Value::Array(items) if short(&["list_of", "sha", "first", "last"]) => {
            let first = items.get(..3).unwrap_or(items);
            let last = items.get(items.len().saturating_sub(3)..).unwrap_or(items);
            pairs(vec![
                ("list_of".to_owned(), number(items.len())),
                ("sha".to_owned(), sha()),
                ("first".to_owned(), ends("first", first)),
                ("last".to_owned(), ends("last", last)),
            ])
        }
        Value::Object(map) if short(&["keys_of", "sha"]) => {
            let mut keys: Vec<&str> = map.keys().map(|key| key.as_str()).collect();
            keys.sort_unstable();
            pairs(vec![
                (
                    "keys_of".to_owned(),
                    Value::Array(keys.into_iter().map(text).collect()),
                ),
                ("sha".to_owned(), sha()),
            ])
        }
        // what a case keeps of an answer is its own choice, each key of it the answer's: the hash is of the whole
        _ if short(&["brief", "sha"]) => {
            let recorded = short_of.get("brief").unwrap_or(&Value::Null);
            let brief = match (recorded, ours) {
                _ if own => recorded.clone(),
                (Value::Object(kept), Value::Object(whole)) => {
                    let kept = kept.iter().map(|(key, of)| {
                        let found = whole.get(key.as_str());
                        let mine = found.map(|item| written_as(of, item, random, own));
                        let mine = mine.unwrap_or_else(|| text("(not in the answer)"));
                        (key.as_str().to_owned(), mine)
                    });
                    pairs(kept.collect())
                }
                _ => ours.clone(),
            };
            pairs(vec![("brief".to_owned(), brief), ("sha".to_owned(), sha())])
        }
        Value::Object(map) if short(&["bytes", "sha"]) => {
            let length = match map.get("~bytes") {
                Some(Value::Array(mark)) => mark.first().cloned(),
                _ => None,
            };
            pairs(vec![
                ("bytes".to_owned(), length.unwrap_or(Value::Null)),
                ("sha".to_owned(), sha()),
            ])
        }
        Value::Object(map) => {
            let all = map.iter().map(|(key, item)| {
                let of = short_of.get(key).unwrap_or(&Value::Null);
                (key.as_str().to_owned(), written_as(of, item, random, own))
            });
            pairs(all.collect())
        }
        other => other.clone(),
    }
}

// ------------------------------------------------------------ what changed

fn field(row: &Value, key: &str) -> Value {
    match row {
        Value::Object(map) => map.get(key).cloned().unwrap_or(Value::Null),
        _ => Value::Null,
    }
}

/// Tables without ids whose rows names and ids tell apart
const BY_KEY: &[&str] = &[
    "latest_seen",
    "memberships",
    "meta",
    "news_seen",
    "sqlite_sequence",
];

/// A step's rows with those of [`BY_KEY`] sorted: their order is that in which each was first ever put in, which
/// `rows.json` doesn't tell
fn sorted(rows: Value) -> Value {
    let Value::Object(tables) = rows else {
        return rows;
    };
    let tables = tables.iter().map(|(table, lists)| {
        let mut lists = lists.clone();
        if BY_KEY.contains(&table.as_str())
            && let Value::Object(map) = &mut lists
        {
            for list in map.values_mut() {
                if let Value::Array(rows) = list {
                    rows.sort_by_key(canon::dumps);
                }
            }
        }
        (table.as_str().to_owned(), lists)
    });
    pairs(tables.collect())
}

/// A table's rows as a recording holds them
fn recorded_of(table: &str, rows: &[Value]) -> Vec<Value> {
    let rows = rows.iter().cloned();
    match table {
        "users" => rows
            .map(|row| {
                let kept = USERS.iter().map(|c| ((*c).to_owned(), field(&row, c)));
                pairs(kept.collect())
            })
            .collect(),
        _ => rows.collect(),
    }
}

/// `acts.rows_changed`, short
fn rows_changed(before: &Held, after: &Held) -> Value {
    let mut out = Vec::new();
    for (table, now) in &after.tables {
        if LEFT_OUT.contains(&table.as_str()) {
            continue;
        }
        let was = before.tables.get(table).map_or(&[][..], Vec::as_slice);
        let (mut gone, now) = (recorded_of(table, was), recorded_of(table, now));
        let mut new = Vec::new();
        for row in now {
            let text = canon::dumps(&row);
            match gone.iter().position(|old| canon::dumps(old) == text) {
                Some(at) => {
                    gone.remove(at);
                }
                None => new.push(row),
            }
        }
        let mut changed = Vec::new();
        let has_ids = gone
            .iter()
            .chain(&new)
            .all(|row| field(row, "id") != Value::Null);
        if has_ids {
            let mut left = Vec::new();
            for row in new {
                let id = field(&row, "id");
                let Some(at) = gone.iter().find(|old| field(old, "id") == id) else {
                    left.push(row);
                    continue;
                };
                let Value::Object(map) = &row else { continue };
                let mut moved = vec![("id".to_owned(), id)];
                for (column, value) in map.iter() {
                    let column = column.as_str();
                    if column != "id" && canon::dumps(value) != canon::dumps(&field(at, column)) {
                        moved.push((column.to_owned(), value.clone()));
                    }
                }
                changed.push(pairs(moved));
            }
            new = left;
            gone.retain(|old| {
                let id = field(old, "id");
                !changed.iter().any(|row| field(row, "id") == id)
            });
            gone = gone
                .iter()
                .map(|row| pairs(vec![("id".to_owned(), field(row, "id"))]))
                .collect();
        }
        let lists = [("new", new), ("gone", gone), ("changed", changed)];
        let lists: Vec<(String, Value)> = lists
            .into_iter()
            .filter(|(_, rows)| !rows.is_empty())
            .map(|(name, rows)| (name.to_owned(), Value::Array(rows)))
            .collect();
        if !lists.is_empty() {
            out.push((table.clone(), pairs(lists)));
        }
    }
    pairs(out)
}

/// The names of what changed of what a step's rows leave out
fn unwatched(before: &Held, after: &Held) -> BTreeSet<String> {
    let mut out = BTreeSet::new();
    let empty = Vec::new();
    for (table, now) in &after.tables {
        let was = before.tables.get(table).unwrap_or(&empty);
        if LEFT_OUT.contains(&table.as_str()) {
            if was != now {
                out.insert(table.clone());
            }
        } else if table == "users" {
            for row in now {
                let id = field(row, "id");
                let old = was.iter().find(|old| field(old, "id") == id);
                let (Some(old), Value::Object(map)) = (old, row) else {
                    continue;
                };
                for (column, value) in map.iter() {
                    let column = column.as_str();
                    if !USERS.contains(&column) && *value != field(old, column) {
                        out.insert(format!("users.{column}"));
                    }
                }
            }
        }
    }
    out
}

/// A file written or removed since `before`, as a step holds it
fn files_changed(before: &Held, after: &Held) -> Vec<Value> {
    let paths: BTreeSet<&String> = before.files.keys().chain(after.files.keys()).collect();
    let mut out = Vec::new();
    for path in paths {
        let now = after.files.get(path);
        if now == before.files.get(path) {
            continue;
        }
        let mut file = vec![("path".to_owned(), text(path))];
        match now {
            Some(Value::Object(map)) => file.extend(
                map.iter()
                    .map(|(key, value)| (key.as_str().to_owned(), value.clone())),
            ),
            _ => file.push(("gone".to_owned(), Value::Bool(true))),
        }
        out.push(pairs(file));
    }
    out
}

/// Whether the step's files are this run's, each paired with one: their order comes of their random names
fn files_differ(recorded: &[Value], mut ours: Vec<Value>, names: &mut Names) -> Option<String> {
    if recorded.len() != ours.len() {
        return Some(format!(
            "files: {} recorded, {} here",
            recorded.len(),
            ours.len()
        ));
    }
    for file in recorded {
        let found = ours.iter().position(|mine| {
            let mut tried = names.clone();
            let same = tried.differs(file, mine, "files").is_none();
            if same {
                *names = tried;
            }
            same
        });
        let Some(at) = found else {
            let path = field(file, "path");
            return Some(format!(
                "files: none here is {}",
                canon::dumps(&path).replace('\n', "")
            ));
        };
        ours.remove(at);
    }
    None
}

// ------------------------------------------------------------ steps

/// The first entry of `list` that `name` is one of, noted as used under `of`
fn listed<'a>(
    list: &[(&'a str, &str)],
    of: &'static str,
    name: &str,
    used: &mut BTreeSet<(&'static str, &'a str)>,
) -> bool {
    let found = list
        .iter()
        .find(|(pattern, _)| matched(pattern, name).is_some());
    let Some((pattern, _)) = found else {
        return false;
    };
    used.insert((of, pattern));
    true
}

/// The keys a step of each kind has
fn usual(step: &Object, name: &str) -> Vec<String> {
    let keys: &[&str] = match () {
        () if step.contains_key("method") => &[
            "by",
            "method",
            "path",
            "body",
            "status",
            "answer",
            "answer_headers",
            "rows",
            "files",
            "unwatched",
            "peer",
        ],
        () if step.contains_key("do") => &["do", "rows", "files", "unwatched"],
        () => &["rows", "files", "unwatched"],
    };
    let mut keys: Vec<String> = keys.iter().map(|key| (*key).to_owned()).collect();
    keys.push(name.to_owned());
    keys
}

/// What a step is to be answered and to change, which its action isn't shown
const EXPECTED: [&str; 5] = ["status", "answer", "answer_headers", "rows", "files"];

/// Gives `user` the role, or takes them out of the first profile
fn set_role(desk: &Desk, user: i64, role: Option<Role>) -> Result<(), store::error::StoreError> {
    let key: raw::Cells = vec![
        ("user_id".to_owned(), Cell::Int(user)),
        ("profile_id".to_owned(), Cell::Int(1)),
    ];
    let table = "memberships".to_owned();
    let change = match role {
        None => Change::Delete { table, key },
        Some(role) => {
            let role = match role {
                Role::Viewer => "viewer",
                Role::Editor => "editor",
                Role::Owner => "owner",
            };
            let cells = vec![("role".to_owned(), Cell::Text(role.to_owned()))];
            Change::Update { table, key, cells }
        }
    };
    raw::change(desk.store(), &[change])
}

/// What a request is answered where the action is not done, as the server words it
fn refused(error: ActionError) -> Result<Reply, ActionError> {
    let detail = |words: &str| vec![("detail".to_owned(), text(words))];
    let (status, answer) = match &error {
        ActionError::Denied(Denied::SignedOut) => {
            let mut answer = detail("Not signed in.");
            answer.push(("code".to_owned(), text("not_signed_in")));
            (401, answer)
        }
        ActionError::Denied(Denied::NoProfile) => (404, detail("No such profile.")),
        ActionError::Denied(Denied::NeedsRole(role)) => {
            let role = match role {
                Role::Viewer => "viewer",
                Role::Editor => "editor",
                Role::Owner => "owner",
            };
            let words = format!("This needs the {role} role on this profile.");
            (403, detail(&words))
        }
        ActionError::Denied(Denied::NotAdmin) => (403, detail("Only an admin can do that.")),
        ActionError::Said(said) => {
            let status = match said.kind {
                Kind::Wrong => 400,
                Kind::Forbidden => 403,
                Kind::Unprocessable => 422,
                Kind::Failed => 500,
                Kind::Gone => 404,
                Kind::Conflict | Kind::Stale => 409,
                Kind::TooBig => 413,
                Kind::NoRoom => 507,
                Kind::TooMany => 429,
                Kind::Busy => 503,
            };
            let mut answer = detail(&said.words);
            if let Some(Value::Object(more)) = said.more.as_deref() {
                let more = more.iter();
                answer.extend(more.map(|(k, v)| (k.as_str().to_owned(), v.clone())));
            }
            (status, answer)
        }
        _ => return Err(error),
    };
    Ok(Reply::json(status, pairs(answer)))
}

/// A step's name, and for a request the parts of its path below the profile
fn name_of(step: &Object) -> Made<String> {
    if let (Some(method), Some(path)) = (said(step, "method"), said(step, "path")) {
        let path = path.split_once('?').map_or(path, |(path, _)| path);
        let path = match path.strip_prefix("/api/profiles/") {
            Some(rest) => rest.split_once('/').map_or("", |(_, rest)| rest),
            None => path,
        };
        return Ok(format!("{method} {path}"));
    }
    if let Some(done) = said(step, "do") {
        return Ok(format!("do {done}"));
    }
    let mut keys = step.keys().map(|key| key.as_str());
    let key = keys.find(|key| !["rows", "files", "unwatched"].contains(key));
    Ok(key.ok_or("a step with nothing in it")?.to_owned())
}

/// What stands in each `{}` of `pattern`, where `name` is one of it
fn matched(pattern: &str, name: &str) -> Option<Vec<String>> {
    let mut parts = Vec::new();
    if pattern == "*" {
        return Some(parts);
    }
    // what is done beside the requests says its values in its name, which is the one part
    if let Some(before) = pattern.strip_suffix(" *") {
        let rest = name.strip_prefix(before)?.strip_prefix(' ')?;
        parts.push(rest.to_owned());
        return Some(parts);
    }
    let mut given = name.split('/');
    for want in pattern.split('/') {
        let have = given.next()?;
        match want {
            "{}" => parts.push(have.to_owned()),
            want if want == have => {}
            _ => return None,
        }
    }
    given.next().is_none().then_some(parts)
}

fn at_instant(seconds: i64) -> Made<DateTime> {
    let date = Date::from_ordinal(seconds.div_euclid(86_400) + EPOCH).ok_or("a day")?;
    let within = seconds.rem_euclid(86_400);
    Ok(DateTime {
        date,
        hour: u8::try_from(within / 3600)?,
        minute: u8::try_from(within / 60 % 60)?,
        second: u8::try_from(within % 60)?,
        micro: 0,
        offset: Some(Offset(0, 0)),
    })
}

fn seconds_of(instant: &str) -> Made<i64> {
    let read = DateTime::parse(instant).and_then(|read| read.to_utc());
    let read = read.ok_or("an instant")?;
    Ok((read.date.ordinal() - EPOCH) * 86_400
        + i64::from(read.hour) * 3600
        + i64::from(read.minute) * 60
        + i64::from(read.second))
}

/// A case as it is being replayed
struct Case {
    desk: Desk,
    zone: Zone,
    now: i64,
    names: Names,
    /// The recording's random values as this run counts them until it draws its own: what was put in as recorded
    theirs: Vec<String>,
    held: Held,
    /// The marks and counts some step has named, by table and name
    known: BTreeSet<(&'static str, String)>,
    /// The change of a role that the next request meets
    meanwhile: Option<(i64, Option<Role>)>,
    helper: Arc<dyn Helper>,
    kept: Kept,
}

fn json_file(path: &Path) -> Made<Value> {
    held::parsed(&fs::read_to_string(path).map_err(|e| format!("{}: {e}", path.display()))?)
}

/// The people's accounts and a session of each, the profile's rows and files, and the recorder's pepper
fn begin(area: &Area<'_>, folder: &Path, edition: Edition, scratch: &str) -> Made<Case> {
    let about = json_file(&folder.join("case.json"))?;
    let about = object(&about)?;
    let zone = Zone::named(said(about, "zone").ok_or("a zone")?).ok_or("a zone that is known")?;
    let now = seconds_of(said(about, "instant").ok_or("an instant")?)?;
    let theirs: Vec<String> = array(about.get("random"), "random")?
        .iter()
        .filter_map(|v| match v {
            Value::Str(text) => Some(text.clone()),
            _ => None,
        })
        .collect();
    let mut parts = desk::parts(scratch, edition)?;
    let helper = (area.helper)();
    parts.helper = Arc::clone(&helper);
    parts.pepper = Pepper::from_bytes(std::array::from_fn(|i| {
        u8::try_from(i).unwrap_or(0).wrapping_add(32)
    }));
    let desk = Desk::new(parts);

    let rows = held::plain(json_file(&folder.join("rows.json"))?);
    let rows = object(&rows)?;
    let user = |id: usize, made: &Value| {
        let name = username(id);
        let mut row = vec![
            ("id".to_owned(), number(id + 1)),
            ("username".to_owned(), text(name)),
            ("is_admin".to_owned(), number(usize::from(name == "admin"))),
            ("disabled".to_owned(), number(0)),
            ("created".to_owned(), made.clone()),
        ];
        row.push(("pw_hash".to_owned(), text("made-up")));
        pairs(row)
    };
    let made = Value::Int(Int::Small(now));
    let mut users = array(rows.get("users"), "users")?.to_vec();
    for row in &mut users {
        let Value::Object(map) = row else { continue };
        map.insert("pw_hash", text("made-up"));
    }
    for (at, _) in PEOPLE.iter().enumerate() {
        if !users.iter().any(|row| field(row, "id") == number(at + 1)) {
            users.push(user(at, &made));
        }
    }
    let sessions: Vec<Value> = (1..=PEOPLE.len())
        .map(|id| {
            let column = |name: &str, value: Value| (name.to_owned(), value);
            pairs(vec![
                column("id", number(id)),
                column("user_id", number(id)),
                column("token_hash", text(&format!("made-up-{id}"))),
                column("created", made.clone()),
                column("last_seen", made.clone()),
                column("expires", Value::Int(Int::Small(now + 86_400))),
            ])
        })
        .collect();
    let mut tables: Vec<(&str, &[Value])> = vec![("users", &users), ("sessions", &sessions)];
    for (table, value) in rows.iter() {
        let table = table.as_str();
        if !["users", "files", "cycle_owed"].contains(&table) {
            tables.push((table, array(Some(value), table)?));
        }
    }
    // what 0.4.2's holds there isn't recorded, and a step says each row it puts in
    held::clear(&desk, "meta")?;
    held::insert(&desk, &tables)?;
    // 0.4.2 had cleared old activity lines that day before the case began, so its first line clears none. The mark of
    // it is among those not recorded: a step that names it settles it
    let cleared = Value::Object(
        [
            ("k", Value::Str("activity_pruned".to_owned())),
            ("sealed", Value::Bool(false)),
            ("v", Value::Str(desk::AT.to_string())),
        ]
        .into_iter()
        .collect(),
    );
    let mark = Value::Str("activity_pruned".to_owned());
    held::set(&desk, "meta", "k", &mark, Some(&cleared))?;
    held::carry_files(&desk, array(rows.get("files"), "files")?)?;
    let held = held::held(&desk)?;
    let mut names = Names {
        recorded: Arc::new(Randoms::new(&theirs)),
        ours: BTreeMap::new(),
        theirs: BTreeMap::new(),
        fresh: BTreeSet::new(),
        carried: BTreeSet::new(),
    };
    names.carry(&Value::Object(rows.clone()));
    Ok(Case {
        desk,
        zone,
        now,
        names,
        theirs,
        held,
        known: BTreeSet::new(),
        meanwhile: None,
        helper,
        kept: Kept::default(),
    })
}

impl Case {
    /// What 0.4.2's marks and counts held before the first step isn't recorded: where a step first names one, it is
    /// made what the step found, or taken away where the step puts it in
    fn settle(&mut self, step: &Object) -> Made<()> {
        let Some(Value::Object(rows)) = step.get("rows") else {
            return Ok(());
        };
        let mut settled = false;
        for (table, column) in [("meta", "k"), ("sqlite_sequence", "name")] {
            let Some(Value::Object(lists)) = rows.get(table) else {
                continue;
            };
            for list in ["gone", "new"] {
                for row in array(lists.get(list), table)? {
                    let key = field(row, column);
                    if !self.known.insert((table, canon::dumps(&key))) {
                        continue;
                    }
                    let found = (list == "gone").then_some(row);
                    held::set(&self.desk, table, column, &key, found)?;
                    settled = true;
                }
            }
        }
        if settled {
            self.held = held::held(&self.desk)?;
        }
        Ok(())
    }

    /// `<who> made <role> as the next change begins`
    fn arm(&mut self, done: &str) -> Made<bool> {
        let made = done.strip_suffix(MEANWHILE);
        let Some((who, role)) = made.and_then(|said| said.split_once(" made ")) else {
            return Ok(false);
        };
        let at = PEOPLE.iter().position(|one| *one == who).ok_or("who")?;
        let role = match role {
            "no member" => None,
            "viewer" => Some(Role::Viewer),
            "editor" => Some(Role::Editor),
            "owner" => Some(Role::Owner),
            _ => return Err("a role".into()),
        };
        self.meanwhile = Some((i64::try_from(at + 1)?, role));
        Ok(true)
    }

    /// Who the step is by, the request's own unless `still` says otherwise
    fn call<'a>(
        &'a self,
        step: &'a Object,
        still: &'a dyn Fn(&store::tx::Read<'_>) -> Result<(), ActionError>,
    ) -> Made<Call<'a>> {
        let by = said(step, "by");
        let at = by.and_then(|by| PEOPLE.iter().position(|one| *one == by));
        let user = at.map_or(Ok(0), |at| i64::try_from(at + 1))?;
        Ok(Call {
            by: By::Person {
                user: UserId(user),
                name: at.map_or("", username),
                session: at.map(|_| user),
                ip: Some(said(step, "peer").unwrap_or(ADDRESS)),
            },
            still,
            now: at_instant(self.now)?,
            zone: &self.zone,
        })
    }

    /// Asks `does` the step. A role changed meanwhile is changed once the action has first looked, so that only an
    /// action that asks again where it writes sees it; `early`: before it is asked at all. Gives what was answered
    /// and the random values the action says it drew
    fn ask(
        &mut self,
        does: Does,
        step: &Object,
        parts: Vec<String>,
        early: bool,
    ) -> Made<(Result<Reply, ActionError>, Vec<String>)> {
        let signed_out =
            step.contains_key("method") && !said(step, "by").is_some_and(|by| PEOPLE.contains(&by));
        let mut kept = std::mem::take(&mut self.kept);
        let change = self
            .meanwhile
            .take()
            .filter(|_| step.contains_key("method"));
        if early && let Some((user, role)) = change {
            set_role(&self.desk, user, role)?;
        }
        let late = RefCell::new(change.filter(|_| !early));
        let failed = Flag::new(false);
        let asked = Flag::new(false);
        let desk = &self.desk;
        let still = |read: &store::tx::Read<'_>| {
            asked.set(true);
            if let Some((user, role)) = late.borrow_mut().take() {
                // the look that asks this has its rows fixed as they are now, before they change
                read.meta("replay")?;
                // under the write lock it can't be changed: the action looked at nothing before
                failed.set(set_role(desk, user, role).is_err());
            }
            match signed_out {
                true => Err(Denied::SignedOut.into()),
                false => Ok(()),
            }
        };
        let call = self.call(step, &still)?;
        let profile = said(step, "path")
            .and_then(|path| path.strip_prefix("/api/profiles/"))
            .and_then(|rest| rest.split(['/', '?']).next()?.parse().ok());
        let parts = parts
            .iter()
            .map(|part| match self.names.put_ours(&text(part)) {
                Value::Str(part) => part,
                _ => part.clone(),
            })
            .collect();
        let shown = step
            .iter()
            .filter(|(key, _)| !EXPECTED.contains(&key.as_str()));
        let shown: Object = shown
            .map(|(key, value)| (key.as_str().to_owned(), value.clone()))
            .collect();
        let mut at = At {
            desk,
            call,
            step: &shown,
            profile: ProfileId(profile.unwrap_or(1)),
            kept: &mut kept,
            helper: Arc::clone(&self.helper),
            parts,
            drawn: Vec::new(),
        };
        let reply = does(&mut at);
        let drawn = at.drawn;
        self.kept = kept;
        let waiting = late.borrow().is_some();
        if failed.get() || waiting {
            return Err("no first look before the write: list the step as unproven".into());
        }
        Ok((reply, drawn))
    }

    /// Where the records an answer carries, and their revision, aren't what the database holds once what the desk
    /// keeps is dropped and they are put together again
    fn records(&self, step: &Object, reply: &Reply) -> Made<Option<String>> {
        let recorded = step.get("answer");
        if !matches!(recorded, Some(Value::Object(map)) if map.contains_key("records")) {
            return Ok(None);
        }
        let Answer::Json(answer) = &reply.answer else {
            return Ok(Some("records: none in an answer of bytes".to_owned()));
        };
        let still = |_: &store::tx::Read<'_>| Ok(());
        let mut call = self.call(step, &still)?;
        call.by = By::Program(System::StartUp);
        let profile = said(step, "path")
            .and_then(|path| path.strip_prefix("/api/profiles/"))
            .and_then(|rest| rest.split(['/', '?']).next()?.parse().ok());
        self.desk.forget_all();
        let Some(opened) = self.desk.opened(&call, ProfileId(profile.unwrap_or(1)))? else {
            return Ok(Some(
                "records: nothing here to put them together from".to_owned(),
            ));
        };
        let page = held::parsed(std::str::from_utf8(opened.records.page())?)?;
        if canon::dumps(&page) != canon::dumps(&field(answer, "records")) {
            return Ok(Some("records: not what the database holds".to_owned()));
        }
        let rev = reply
            .headers
            .iter()
            .find(|(name, _)| *name == "x-records-rev");
        let profile = ProfileId(profile.unwrap_or(1));
        let created = self.desk.see(&call, profile, Role::Viewer, |r| {
            Ok(profiles::get(r, profile)?.map(|row| row.created))
        })?;
        let rev = rev.and_then(|(_, rev)| rev.as_deref());
        let recorded = match step.get("answer_headers") {
            Some(Value::Object(headers)) => match headers.get("x-records-rev") {
                Some(Value::Str(recorded)) => recorded.as_str(),
                _ => "",
            },
            _ => "",
        };
        let named = |created| names_revision(rev, recorded, opened.rev.0, created);
        if !created.is_some_and(named) {
            return Ok(Some(
                "records: x-records-rev isn't the database's".to_owned(),
            ));
        }
        Ok(None)
    }

    /// Where a note of what the step before came to isn't what it did
    fn outcome(&mut self, step: &Object) -> Option<String> {
        let last = self.kept.last.take()?;
        let (name, noted) = OUTCOMES
            .iter()
            .find_map(|name| step.get(name).map(|noted| (*name, noted)))?;
        let came = match (name, last) {
            ("refused", Last::Refused(words)) => Value::Str(words),
            ("refused", Last::Answered(_)) => return Some("refused: nothing was".to_owned()),
            (_, Last::Answered(answer)) => answer,
            (name, Last::Refused(words)) => return Some(format!("{name}: refused, {words}")),
        };
        self.names.differs(noted, &came, name)
    }

    /// This run's random values: those paired, those the rows hold, those the step says, and what was put in as it was
    /// recorded
    fn random(&mut self, after: &Held, drawn: &[String]) -> Made<Drawn> {
        let mut all: Vec<String> = self.names.theirs.keys().cloned().collect();
        let mut fresh = held::drawn(&self.desk, after)?;
        fresh.extend(drawn.iter().cloned());
        all.extend(fresh.iter().cloned());
        let unmet = self
            .theirs
            .iter()
            .filter(|v| !self.names.ours.contains_key(*v));
        all.extend(unmet.cloned());
        // what was put in as recorded stands for itself alone
        fresh.retain(|value| !self.names.carried.contains(value));
        self.names.fresh = fresh;
        let carried = &self.names.carried;
        Ok(Drawn::new(&all, |v| {
            carried.contains(v) || self.theirs.iter().any(|t| t == v)
        }))
    }

    /// Where the rows and files changed aren't the step's
    fn changes(&mut self, step: &Object, after: &Held, random: &Drawn) -> Option<String> {
        let empty = pairs(Vec::new());
        let rows = sorted(held::plain(step.get("rows").unwrap_or(&empty).clone()));
        let ours = written_as(
            &rows,
            &sorted(rows_changed(&self.held, after)),
            random,
            false,
        );
        if let Some(at) = self.names.differs(&rows, &ours, "rows") {
            return Some(at);
        }
        let files = match array(step.get("files"), "files") {
            Ok(files) => files,
            Err(error) => return Some(error.to_string()),
        };
        let files: Vec<Value> = files
            .iter()
            .map(|file| held::plain(file.clone()))
            .filter(|file| field(file, "path") != text(&format!("<data>/{}", held::LOCK)))
            .collect();
        files_differ(&files, files_changed(&self.held, after), &mut self.names)
    }

    /// Where the answer isn't the step's
    fn answered(
        &mut self,
        step: &Object,
        reply: Reply,
        random: &Drawn,
        own: bool,
    ) -> Option<String> {
        let recorded = int(step, "status");
        if recorded != Some(reply.status) {
            return Some(format!(
                "status: {recorded:?} recorded, {} here",
                reply.status
            ));
        }
        let mut headers: BTreeMap<String, Value> = BTreeMap::new();
        let answer = match reply.answer {
            Answer::Json(answer) => {
                headers.insert("content-type".to_owned(), text("application/json"));
                answer
            }
            Answer::Bytes(bytes) => {
                let hash = Sha256::digest(&bytes);
                let hash = text(&hash.iter().map(|b| format!("{b:02x}")).collect::<String>());
                let mark = Value::Array(vec![number(bytes.len()), hash]);
                pairs(vec![("~bytes".to_owned(), mark)])
            }
        };
        let expected = held::plain(step.get("answer").cloned().unwrap_or(Value::Null));
        let answer = written_as(&expected, &answer, random, own);
        if let Some(at) = self.names.differs(&expected, &answer, "answer") {
            return Some(at);
        }
        for (name, value) in reply.headers {
            headers.insert(name.to_owned(), value.map_or(Value::Null, Value::Str));
        }
        let recorded: BTreeMap<String, Value> = match step.get("answer_headers") {
            Some(Value::Object(map)) => map
                .iter()
                .map(|(k, v)| (k.as_str().to_owned(), v.clone()))
                .collect(),
            _ => BTreeMap::new(),
        };
        let ours = headers.into_iter();
        let recorded = pairs(recorded.into_iter().collect());
        self.names
            .differs(&recorded, &pairs(ours.collect()), "answer_headers")
    }

    /// Does one step, and says where what it did isn't what was recorded. None where the rest of the case can't be
    /// carried
    fn step<'a>(
        &mut self,
        area: &Area<'a>,
        step: &Object,
        next: Option<&Object>,
        at: &str,
        ran: &mut Ran,
        used: &mut BTreeSet<(&'static str, &'a str)>,
    ) -> Made<Option<Option<String>>> {
        if let Some(instant) = said(step, "clock") {
            self.now = seconds_of(instant)?;
            return Ok(Some(None));
        }
        if let Some(table) = said(step, "fill") {
            let (id, times) = int(step, "of").zip(int(step, "times")).ok_or("a fill")?;
            held::fill(&self.desk, table, id, times)?;
            self.held = held::held(&self.desk)?;
            return Ok(Some(None));
        }
        let name = name_of(step)?;
        let method = said(step, "method");
        if step.contains_key("do") && method.is_none() || method.is_some_and(|m| m != "GET") {
            self.now += 60;
        }
        if said(step, "do").map_or(Ok(false), |done| self.arm(done))? {
            return Ok(Some(None));
        }
        self.settle(step)?;
        let outcome = self.outcome(step);
        if outcome.is_some() {
            return Ok(Some(outcome.map(|at| format!("{at} ({name})"))));
        }
        let routed = listed(area.routes, "routes", at, used);
        let as_recorded = listed(area.carried, "carried", at, used);
        // a route's own check refuses: one that changed something would be hidden by putting it in
        let nothing = pairs(Vec::new());
        let changed = step.get("rows").is_some_and(|rows| *rows != nothing)
            || step.contains_key("files") && !array(step.get("files"), "files")?.is_empty();
        if routed && (int(step, "status").is_none_or(|status| status < 400) || changed) {
            return Ok(Some(Some(format!(
                "{at} is listed as refused by its route, and wasn't ({name})"
            ))));
        }
        let does = area
            .does
            .iter()
            .filter(|_| !(routed || as_recorded))
            .find_map(|(pattern, does)| matched(pattern, &name).map(|parts| (*does, parts)));
        let Some((does, parts)) = does else {
            // the step's rows hold the change of the role too
            if method.is_some() {
                self.meanwhile = None;
            }
            let empty = pairs(Vec::new());
            // what this run drew stands where the recording's is named: a profile made here has its own uid
            let rows = step.get("rows").unwrap_or(&empty);
            let rows = held::plain(self.names.put_ours(rows));
            let files: Vec<Value> = array(step.get("files"), "files")?
                .iter()
                .map(|file| held::plain(file.clone()))
                .collect();
            // a file or a row named as the recording drew it is the one this run drew
            let rows = self.names.put_ours(&rows);
            let files: Vec<Value> = files.iter().map(|file| self.names.put_ours(file)).collect();
            if !held::carry(&self.desk, &rows, &files)? {
                return Ok(None);
            }
            self.names.carry(&rows);
            self.names.carry(&Value::Array(files));
            ran.carried += 1;
            self.held = held::held(&self.desk)?;
            return Ok(Some(None));
        };
        let usual = usual(step, &name);
        for key in step.keys().map(|key| key.as_str()) {
            if !usual.iter().any(|one| one == key) {
                let read = area
                    .reads
                    .iter()
                    .find(|(of, one)| *one == key && matched(of, &name).is_some());
                let Some((_, read)) = read else {
                    return Ok(Some(Some(format!("{name}: nothing reads its {key}"))));
                };
                used.insert(("reads", read));
            }
        }
        let early = self.meanwhile.is_some() && listed(area.unproven, "unproven", &name, used);
        let recorded = self.names.put_ours(&Value::Object(step.clone()));
        let (reply, drawn) = self.ask(does, object(&recorded)?, parts, early)?;
        ran.asked += 1;
        let refusal = next.is_some_and(|next| next.contains_key("refused"));
        let reply = match reply {
            Ok(reply) if method.is_some() => Some(reply),
            Ok(reply) => {
                if let Answer::Json(answer) = reply.answer {
                    self.kept.last = Some(Last::Answered(answer));
                }
                None
            }
            Err(error) if method.is_some() => Some(refused(error)?),
            Err(ActionError::Said(said)) if refusal => {
                self.kept.last = Some(Last::Refused(said.words.into_owned()));
                None
            }
            Err(error) => return Ok(Some(Some(format!("{error:?} ({name})")))),
        };
        let left = held::temporaries(&self.desk)?;
        if !left.is_empty() {
            return Ok(Some(Some(format!("tmp: {left:?} left ({name})"))));
        }
        let after = held::held(&self.desk)?;
        let random = self.random(&after, &drawn)?;
        let mut differs = self.changes(step, &after, &random);
        if let Some(reply) = reply {
            differs = differs.or(self.records(step, &reply)?);
            let brief =
                matches!(step.get("answer"), Some(Value::Object(map)) if map.contains_key("brief"));
            let own = brief && listed(area.own_brief, "own_brief", &name, used);
            let page = int(step, "status") == Some(200) && listed(area.pages, "pages", &name, used);
            differs = differs.or_else(|| match page {
                true => (reply.status != 200).then(|| format!("status: {} here", reply.status)),
                false => self.answered(step, reply, &random, own),
            });
        }
        let recorded: BTreeSet<String> = array(step.get("unwatched"), "unwatched")?
            .iter()
            .filter_map(|v| match v {
                Value::Str(name) if name != "sessions" => Some(name.clone()),
                _ => None,
            })
            .collect();
        let mut ours = unwatched(&self.held, &after);
        // every request of 0.4.2's moves its session's time on, which no action does
        if ours.contains("sessions") && listed(area.sessions, "sessions", &name, used) {
            ours.remove("sessions");
        }
        if ours != recorded {
            differs = differs.or(Some(format!("unwatched: {ours:?}")));
        }
        self.held = after;
        Ok(Some(differs.map(|at| format!("{at} ({name})"))))
    }
}

/// The entries of each list that no step of any case meets, and the names that are in no list
fn unmet(area: &Area<'_>, names: &BTreeSet<String>) -> Vec<String> {
    let mut out = Vec::new();
    let lists = area.does.iter().map(|(pattern, _)| *pattern);
    for pattern in lists.chain(area.not_yet.iter().map(|(pattern, _)| *pattern)) {
        if !names.iter().any(|name| matched(pattern, name).is_some()) {
            out.push(format!("{pattern}: listed, and in no case"));
        }
    }
    for name in names {
        let does = area.does.iter().any(|(p, _)| matched(p, name).is_some());
        let not_yet = area.not_yet.iter().any(|(p, _)| matched(p, name).is_some());
        match (does, not_yet) {
            (true, true) => out.push(format!("{name}: listed as not yet, and has an action")),
            (false, false) => out.push(format!(
                "{name}: neither in the table nor listed as not yet"
            )),
            _ => {}
        }
    }
    out
}

fn run(area: &Area<'_>, folder: &Path, edition: Edition, scratch: &str) -> Made<Ran> {
    let made = json_file(&folder.join("made.json"))?;
    let cases = object(&made)?.get("cases").ok_or("the cases")?;
    let mut all = Vec::new();
    let mut names = BTreeSet::new();
    for id in object(cases)?.keys() {
        let id = id.as_str();
        let acts = json_file(&folder.join(id).join("acts.json"))?;
        let steps = array(Some(&acts), id)?;
        if steps.is_empty() {
            return Err(format!("{id}: no step").into());
        }
        for step in steps {
            let step = object(step)?;
            if !step.contains_key("clock") && !step.contains_key("fill") {
                let name = name_of(step)?;
                // a role changed meanwhile is the replay's own
                if !name.ends_with(MEANWHILE) {
                    names.insert(name);
                }
            }
        }
        all.push((id.to_owned(), steps.to_vec()));
    }
    if all.is_empty() {
        return Err("no case".into());
    }
    let mut ran = Ran::default();
    let mut failures = unmet(area, &names);
    let mut used = BTreeSet::new();
    let mut cut = BTreeSet::new();
    for (id, steps) in &all {
        let of = folder.join(id);
        let mut case = begin(area, &of, edition, scratch).map_err(|e| format!("{id}: {e}"))?;
        for (number, step) in steps.iter().enumerate() {
            let next = steps.get(number + 1).map(object).transpose()?;
            let at = format!("{id} step {number}");
            let done = case
                .step(area, object(step)?, next, &at, &mut ran, &mut used)
                .map_err(|e| format!("{id} step {number}: {e}"));
            match done {
                Ok(Some(None)) => {}
                // what follows would start from other rows than the recording's
                Ok(Some(Some(differs))) => {
                    failures.push(format!("{id} step {number}: {differs}"));
                    break;
                }
                Ok(None) => {
                    cut.insert(format!("{id} step {number}"));
                    break;
                }
                Err(error) => {
                    failures.push(error);
                    break;
                }
            }
        }
    }
    let listed: BTreeSet<String> = area.cut.iter().map(|(at, _)| (*at).to_owned()).collect();
    for at in cut.difference(&listed) {
        failures.push(format!(
            "{at}: can't be carried, and isn't listed under cut"
        ));
    }
    for at in listed.difference(&cut) {
        failures.push(format!("cut: {at} is listed and was not"));
    }
    // a step after a failure is never reached
    if failures.is_empty() {
        let lists = [
            ("own_brief", area.own_brief),
            ("sessions", area.sessions),
            ("carried", area.carried),
            ("reads", area.reads),
            ("unproven", area.unproven),
            ("pages", area.pages),
            ("routes", area.routes),
        ];
        for (of, list) in lists {
            for (first, second) in list {
                let entry = if of == "reads" { second } else { first };
                if !used.contains(&(of, *entry)) {
                    failures.push(format!("{of}: {first}, {second}: meets no step"));
                }
            }
        }
    }
    match failures.is_empty() {
        true => Ok(ran),
        false => Err(failures.join("\n").into()),
    }
}

/// Every case under `folder`, an area's recording, asked of `area`. `scratch`: a name no other test uses
pub fn replay(area: &Area<'_>, folder: &Path, edition: Edition, scratch: &str) -> Made<Ran> {
    run(area, folder, edition, scratch)
}

/// Whether an answer's revision header is the database's revision `rev`, written as the `recorded` one is: 0.4.2's
/// names when the profile was `created` beside it, a recording made by hand may not
pub fn names_revision(header: Option<&str>, recorded: &str, rev: i64, created: i64) -> bool {
    let wanted = match recorded.contains('.') {
        true => format!("{rev}.{created}"),
        false => rev.to_string(),
    };
    header == Some(wanted.as_str())
}

/// [`replay`] with no step asked of an action: each is put in as recorded, and read back. `cut` as [`Area::cut`]
pub fn carried(folder: &Path, scratch: &str, cut: &[(&str, &str)]) -> Made<Ran> {
    let area = Area {
        not_yet: &[("*", "put in as recorded")],
        cut,
        ..Area::new(|| Arc::new(Refusing))
    };
    run(&area, folder, Edition::Server, scratch)
}
