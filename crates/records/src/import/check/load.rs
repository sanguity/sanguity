//! What 0.4.2's `importers.check` holds the records of an export to, said in its sentences

use std::collections::{HashMap, HashSet};

use pycompat::json::{Int, Value, py_str};
use pycompat::number::parse_float;
use pycompat::repr::repr;
use pycompat::text::{first, strip};

use crate::Edition;
use crate::import::kinds::wrong;
use crate::import::registry::Problem;
use crate::import::{Budget, Stop};

/// Characters of a name or a unit, and of any text
const MAX_NAME: usize = 4096;
const MAX_TEXT: usize = 1024 * 1024;
/// How many imports of an export may share one source key
const KEY_SHARED: usize = 5_000;
/// Sentences a refusal says
const SAID: usize = 5;
/// What an event, a series or an entry of a list takes in the sets of ids and keys, as the sets grow: at most 384
/// bytes on a 64-bit machine, its id's own text counted beside
const SEEN_COST: usize = 400;

/// The parts of the records, whether each is a list, and whether it has to be there
const PARTS: [(&str, bool, bool); 12] = [
    ("events", true, true),
    ("details", false, true),
    ("labs", true, true),
    ("costs", true, true),
    ("upcoming", true, false),
    ("problems", true, false),
    ("milestones", true, false),
    ("clinicWeights", true, false),
    ("familyHistory", true, false),
    ("outOfPocket", false, false),
    ("imports", false, false),
    ("watch", false, false),
];

#[derive(Default)]
struct Problems(Vec<Problem>);

impl Problems {
    fn add(&mut self, said: impl FnOnce() -> String) {
        if self.0.len() < SAID {
            self.0.push(Problem(said()));
        }
    }

    fn full(&self) -> bool {
        self.0.len() >= SAID
    }
}

/// A value as Python's `repr` writes it, at most 4,096 characters of it
fn shown(v: &Value) -> String {
    match v {
        Value::Str(s) => repr(first(s, MAX_NAME)),
        _ => first(&py_str(v), MAX_NAME).to_owned(),
    }
}

/// An id as Python tells one from another: 1, 1.0 and True are one
fn id_of(v: &Value) -> String {
    let number = match v {
        Value::Bool(b) => f64::from(u8::from(*b)),
        Value::Float(x) | Value::Decimal(x, _) => *x,
        Value::Int(Int::Small(n)) => return format!("n{n}"),
        Value::Int(Int::Big(digits)) => return format!("n{digits}"),
        Value::Str(s) => return format!("s{s}"),
        _ => return format!("o{}", py_str(v)),
    };
    if number.fract() == 0.0 {
        // every digit of it, and one zero
        format!("n{:.0}", number + 0.0)
    } else {
        format!("n{number}")
    }
}

fn longer(s: &str, most: usize) -> bool {
    s.len() > most && s.chars().nth(most).is_some()
}

fn list(v: Option<&Value>) -> &[Value] {
    match v {
        Some(Value::Array(items)) => items,
        _ => &[],
    }
}

/// A details key as its sentence quotes it. An export of Sanguity's own has them as its JSON does, as text; every other
/// importer keys its details by its events' numbers.
fn detail_key(key: &str, imports: bool) -> String {
    let number = !key.is_empty() && key.bytes().all(|c| c.is_ascii_digit());
    if number && !imports {
        key.to_owned()
    } else {
        repr(first(key, MAX_NAME))
    }
}

/// A sentence about a detail, its number unquoted
fn numbered(sentence: String) -> String {
    match sentence
        .strip_prefix("details['")
        .and_then(|rest| rest.split_once("']"))
    {
        Some((key, rest)) if !key.is_empty() && key.bytes().all(|c| c.is_ascii_digit()) => {
            format!("details[{key}]{rest}")
        }
        _ => sentence,
    }
}

/// The keys of one kind of record, each by the import it is from
#[derive(Default)]
struct Keys<'a> {
    /// Two imports' records may share a key
    imports: bool,
    seen: HashSet<(String, &'a str)>,
    shared: HashMap<&'a str, usize>,
}

impl<'a> Keys<'a> {
    fn of(imports: bool) -> Keys<'a> {
        Keys {
            imports,
            ..Keys::default()
        }
    }

    fn one(&mut self, what: impl Fn() -> String, record: &'a Value, found: &mut Problems) {
        let Value::Object(map) = record else {
            return;
        };
        let Some(key) = map.get("key") else {
            return;
        };
        let key = match key {
            Value::Str(key) if !strip(key).is_empty() => key.as_str(),
            _ => return found.add(|| format!("{}: key must be a non-empty string", what())),
        };
        let import = match map.get("imp") {
            Some(import) if self.imports => shown(import),
            _ => "None".to_owned(),
        };
        if !self.seen.insert((import, key)) {
            return found.add(|| {
                format!(
                    "{}: key {} is used twice",
                    what(),
                    repr(first(key, MAX_NAME))
                )
            });
        }
        let shared = self.shared.entry(key).or_default();
        *shared += 1;
        if *shared == KEY_SHARED + 1 {
            found.add(|| {
                format!(
                    "{}: key {} is shared by more than 5,000 imports",
                    what(),
                    repr(first(key, 80))
                )
            });
        }
    }
}

fn shape(data: &pycompat::json::Object, found: &mut Problems) {
    for (part, is_list, needed) in PARTS {
        match data.get(part) {
            None if needed => found.add(|| format!("data has no '{part}'")),
            None => {}
            Some(Value::Array(_)) if is_list => {}
            Some(Value::Object(_)) if !is_list => {}
            Some(_) => {
                let kind = if is_list { "list" } else { "dict" };
                found.add(|| format!("data['{part}'] must be a {kind}"));
            }
        }
    }
}

fn events(
    data: &pycompat::json::Object,
    files: Option<&HashSet<&str>>,
    imports: bool,
    found: &mut Problems,
) {
    let mut ids = HashSet::new();
    let mut named = HashSet::new();
    let mut keys = Keys::of(imports);
    for (i, event) in list(data.get("events")).iter().enumerate() {
        let fields = match event {
            Value::Object(map)
                if ["id", "t", "k", "title"]
                    .iter()
                    .all(|k| map.contains_key(k)) =>
            {
                map
            }
            _ => {
                found.add(|| format!("event {i} needs id, t, k and title"));
                continue;
            }
        };
        let (Some(id), Some(title)) = (fields.get("id"), fields.get("title")) else {
            continue;
        };
        if matches!(title, Value::Str(s) if longer(s, MAX_NAME)) {
            found.add(|| {
                format!(
                    "event {}: its title is longer than 4,096 characters",
                    shown(id)
                )
            });
        }
        // said by the kinds of the fields
        if matches!(id, Value::Array(_) | Value::Object(_)) {
            continue;
        }
        // of an id said again, the first way it is written names its details
        if ids.insert(id_of(id)) {
            named.insert(py_str(id));
        } else {
            found.add(|| format!("event id {} is used twice", shown(id)));
        }
        keys.one(|| format!("event {}", shown(id)), event, found);
    }
    let Some(Value::Object(details)) = data.get("details") else {
        return;
    };
    for (key, detail) in details.iter() {
        let said = || detail_key(key.as_str(), imports);
        if !named.contains(key.as_str()) {
            found.add(|| format!("details[{}] belongs to no event", said()));
        }
        match detail {
            Value::Object(detail) => {
                let file = matches!(detail.get("type"), Some(Value::Str(t)) if t == "file");
                // a link that is no text is said by the kinds of the fields
                if let (true, Some(files), Some(Value::Str(url))) = (file, files, detail.get("url"))
                {
                    let url = url.split('#').next().unwrap_or_default();
                    if !url.is_empty() && !files.contains(url) {
                        found.add(|| {
                            format!(
                                "document {} isn't in the upload",
                                repr(first(url, MAX_NAME))
                            )
                        });
                    }
                }
            }
            Value::Null => {}
            _ => found.add(|| format!("details[{}] must be an object", said())),
        }
    }
}

fn series(data: &pycompat::json::Object, imports: bool, found: &mut Problems) {
    let mut keys = Keys::of(imports);
    for (i, one) in list(data.get("labs")).iter().enumerate() {
        let fields = match one {
            Value::Object(map)
                if map.contains_key("name")
                    && matches!(map.get("pts"), None | Some(Value::Array(_))) =>
            {
                map
            }
            _ => {
                found.add(|| format!("lab series {i} needs a name and a pts list"));
                continue;
            }
        };
        let name = fields.get("name").unwrap_or(&Value::Null);
        if *name == Value::Null {
            found.add(|| format!("lab series {i}: its name must be text"));
            continue;
        }
        let long = |v: Option<&Value>| matches!(v, Some(Value::Str(s)) if longer(s, MAX_NAME));
        if long(Some(name)) || long(fields.get("unit")) {
            found.add(|| {
                format!("lab series {i}: its name or unit is longer than 4,096 characters")
            });
            continue;
        }
        keys.one(|| format!("lab series {}", shown(name)), one, found);
    }
}

/// Each part's texts and numbers, at any depth, walked by a list
fn texts(data: &pycompat::json::Object, found: &mut Problems) {
    for (part, value) in data.iter() {
        let mut open = vec![value];
        while let Some(value) = open.pop() {
            let problem = match value {
                Value::Str(s) if longer(s, MAX_TEXT) => {
                    Some("holds a text longer than 1,048,576 characters")
                }
                Value::Float(x) | Value::Decimal(x, _) if !x.is_finite() => {
                    Some("holds a number too large to keep, or not a number")
                }
                Value::Int(Int::Big(n)) if !parse_float(n).is_some_and(f64::is_finite) => {
                    Some("holds a number too large to keep, or not a number")
                }
                Value::Array(items) => {
                    open.extend(items);
                    None
                }
                Value::Object(map) => {
                    if map.keys().any(|k| longer(k.as_str(), MAX_TEXT)) {
                        found.add(|| {
                            format!(
                                "data[{}] holds a text longer than 1,048,576 characters",
                                repr(first(part.as_str(), 80))
                            )
                        });
                    }
                    open.extend(map.values());
                    None
                }
                _ => None,
            };
            if let Some(problem) = problem {
                found.add(|| format!("data[{}] {problem}", repr(first(part.as_str(), 80))));
                break;
            }
        }
        if found.full() {
            return;
        }
    }
}

/// What going through the records once counts where the caller has no count of them: one for each eight of their values
fn walk_of(data: &Value) -> usize {
    let mut values = 0_usize;
    let mut open = vec![data];
    while let Some(value) = open.pop() {
        values += 1;
        match value {
            Value::Array(items) => open.extend(items),
            Value::Object(map) => open.extend(map.values()),
            _ => {}
        }
    }
    values / 8 + 1
}

/// The problems with the records, at most five
pub(super) fn problems(
    data: &Value,
    files: Option<&HashSet<&str>>,
    imports: bool,
    edition: Edition,
    walk: Option<usize>,
    b: &mut Budget,
) -> Result<Vec<Problem>, Stop> {
    let mut found = Problems::default();
    let Value::Object(map) = data else {
        found.add(|| "parse() must return {\"data\": {...}, \"warnings\": [...]}".to_owned());
        return Ok(found.0);
    };
    shape(map, &mut found);
    if !found.0.is_empty() {
        return Ok(found.0);
    }
    let entries: usize = ["events", "labs", "problems", "upcoming"]
        .iter()
        .map(|part| list(map.get(part)).len())
        .sum();
    // an id that is a text is kept twice
    let ids: usize = list(map.get("events"))
        .iter()
        .map(|event| match event {
            Value::Object(event) => match event.get("id") {
                Some(Value::Str(id)) => id.len().saturating_mul(2),
                _ => 0,
            },
            _ => 0,
        })
        .sum();
    let holding = entries.saturating_mul(SEEN_COST).saturating_add(ids);
    b.hold(holding)?;
    let walk = walk.unwrap_or_else(|| walk_of(data));
    b.cells(walk)?;
    events(map, files, imports, &mut found);
    series(map, imports, &mut found);
    b.cells(walk)?;
    for sentence in wrong(data, edition) {
        found.add(|| {
            if imports {
                sentence
            } else {
                numbered(sentence)
            }
        });
    }
    b.cells(walk)?;
    texts(map, &mut found);
    for part in ["problems", "upcoming"] {
        let mut keys = Keys::of(imports);
        for (i, entry) in list(map.get(part)).iter().enumerate() {
            keys.one(|| format!("{part} {i}"), entry, &mut found);
        }
    }
    b.release(holding);
    Ok(found.0)
}
