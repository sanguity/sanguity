//! What the drawer's rows say of the results: those on no lab day, as their reports were hidden by hand, and the
//! results in words that their own reports flag

use std::collections::{HashMap, HashSet};

use indexmap::{IndexMap, IndexSet};
use pycompat::json::{Value, py_str};
use pycompat::re::{Flags, ReError, Regex};
use pycompat::text::{casefold, first, is_space, join_words, lower, strip};
use std::sync::OnceLock;

use super::drawer::{Drawer, day};
use super::{Held, Imp, int, object};
use crate::base::names::{ON_DRAW, SAVED_AS};
use crate::calc::ranges::read_flag;
use crate::calc::units::{self, text_of, truthy};
use crate::labs::names::LabNames;
use crate::labs::number::DecimalComma;
use crate::labs::ranges::{Edge, flag_word, range_text};
use crate::snapshot::ctx::Ctx;
use crate::snapshot::records::{Records, Series};

/// A series' mark for its result `n`: of its numbers, "t" and the index for a text result
fn mark_of(text: bool, n: usize) -> String {
    match text {
        false => n.to_string(),
        true => format!("t{n}"),
    }
}

fn texts(series: &Series) -> &[Value] {
    match series.rest.get("txt") {
        Some(Value::Array(texts)) => texts,
        _ => &[],
    }
}

/// Whether the series' result is marked as on no lab day
fn hidden_by_mark(series: &Series, key: &str) -> bool {
    let Some(Value::Object(marks)) = series.rest.get(ON_DRAW) else {
        return false;
    };
    match marks.get(key) {
        Some(mark @ (Value::Int(_) | Value::Float(_) | Value::Bool(_))) => !truthy(Some(mark)),
        _ => false,
    }
}

/// The results whose rows are all in lab events hidden by hand (`hidden`: those events and their details), no other
/// lab event's row showing them: still in Labs, its charts, share links and summaries, but on no lab day. Marked in
/// their series, "unlisted": `{point index: 1}`, and "t<index>" for a text result.
pub fn unlisted(records: &mut Records, hidden: Option<&Records>, ctx: &Ctx) {
    let Some(hidden) = hidden else { return };
    let mut gone = Drawer::of(hidden, ctx);
    if gone.is_empty() {
        return;
    }
    let mut shown = Drawer::of(records, ctx);
    let mut found = Vec::new();
    for (i, series) in records.labs.iter().enumerate() {
        if truthy(series.rest.get("watch")) {
            continue;
        }
        let canon = units::canon(series, &ctx.shelf.labs);
        let mut marks = crate::snapshot::records::Map::new();
        let numbers = series.points.iter().map(Held::point);
        let words = texts(series).iter().map(|p| match p {
            Value::Array(items) if !items.is_empty() => Some(Held::list(items)),
            _ => None,
        });
        let held = numbers
            .enumerate()
            .map(|(n, held)| (false, n, Some(held)))
            .chain(words.enumerate().map(|(n, held)| (true, n, held)));
        for (text, n, held) in held {
            let Some(held) = held else { continue };
            let key = mark_of(text, n);
            if hidden_by_mark(series, &key)
                || gone.shows(series, &canon, &held) && !shown.shows(series, &canon, &held)
            {
                marks.insert(key, int(1));
            }
        }
        if !marks.is_empty() {
            found.push((i, marks));
        }
    }
    drop(shown);
    for (i, marks) in found {
        if let Some(series) = records.labs.get_mut(i) {
            series.rest.insert("unlisted", Value::Object(marks));
        }
    }
}

// ---------------------------------------------------------------- the words a report expects

struct Patterns {
    range_unit: Regex,
    leading: Regex,
    range_list: Regex,
    phrase: Regex,
    titer: Regex,
    titer_rest: Regex,
    non: Regex,
    spaced: Regex,
    after: Regex,
    no_expected: Regex,
    dash: Regex,
    letter: Regex,
    digit: Regex,
}

/// Printed numbers, as `common.NUMBER` reads one
const NUMBER: &str = r"(?a:[-+]?(?:\d{1,3}(?:['\u00a0\u202f]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)*|[.,]\d+)(?:[eE][-+]?\d+)?)(?![.,'\u00a0\u202f]?\d)";

const DASHES: &str = r"-\u2010\u2011\u2013\u2014";

fn patterns() -> Option<&'static Patterns> {
    static PATTERNS: OnceLock<Option<Patterns>> = OnceLock::new();
    PATTERNS
        .get_or_init(|| {
            let plain = Flags::default();
            let any_case = Flags {
                ignore_case: true,
                ..plain
            };
            let new = |pattern: &str, flags| Regex::new(pattern, flags).ok(); // weakened: no pattern reads as other words
            Some(Patterns {
                range_unit: new(r" (?:[a-zµμ]{0,6}/(?:[dmµμu]?l|[hl]pf)|%)$", any_case)?,
                leading: new(r"^[^\w<>=≤≥]+", plain)?,
                range_list: new(
                    &format!(r"[,;/|()\[\]]|\s[{DASHES}]\s|\b(?:or|to)\b"),
                    any_case,
                )?,
                phrase: new(
                    &format!(
                        r"\b(not?|none(?=\s*[{DASHES}]\s*(?:detected|seen)\b))\s*[{DASHES}]\s*(?=\w)"
                    ),
                    any_case,
                )?,
                titer: new(r"[<>]?\s*\d+\s*:\s*\d", plain)?,
                titer_rest: new(
                    &format!(r"\b(?:at|titer|titre)\b|[<>=≤≥]? ?{NUMBER}(?: ?: ?{NUMBER})*"),
                    any_case,
                )?,
                non: new(&format!(r"\bnon[{DASHES}\s]+(?=\w)"), any_case)?,
                spaced: new(r"[^\w+]+", plain)?,
                after: new(r" (?:after|at) \d+ (?:days?|hours?|hrs?|weeks?)$", plain)?,
                no_expected: new(r"see\b|not estab|not applicable|none given|n a$|na$", plain)?,
                dash: new(&format!("[{DASHES}]"), plain)?,
                letter: new(r"[^\W\d_]", plain)?,
                digit: new(r"\d", plain)?,
            })
        })
        .as_ref()
}

/// What a range lists either side of a dash with no space ("None-Few", "Colorless-Yellow"), folded: any other such
/// dash is inside one phrase ("Not-Detected", "Low-positive")
const ALONE: [&str; 32] = [
    "negative",
    "trace",
    "rare",
    "occasional",
    "few",
    "moderate",
    "many",
    "small",
    "large",
    "1+",
    "2+",
    "3+",
    "4+",
    "colorless",
    "colourless",
    "straw",
    "yellow",
    "light yellow",
    "pale yellow",
    "dark yellow",
    "amber",
    "orange",
    "red",
    "brown",
    "green",
    "pink",
    "clear",
    "cloudy",
    "hazy",
    "turbid",
    "slightly hazy",
    "slightly cloudy",
];

/// Words as compared: case, spacing and punctuation folded ("+" kept: "1+"), a trailing "after 5 days" aside
fn folded(p: &Patterns, text: &str) -> Result<String, ReError> {
    let text = p.non.sub("non", text, 0)?;
    let words = join_words(&p.spaced.sub(" ", &casefold(&text), 0)?);
    let words = p.after.sub("", &words, 0)?;
    // the plain negatives are one value, a whole value or a whole listed one alone, never part of a longer phrase
    Ok(match words.as_str() {
        "neg" | "not detected" | "none detected" | "none seen" | "none" | "absent"
        | "nonreactive" | "not reactive" | "undetected" | "not present" => "negative".to_owned(),
        "pos" => "positive".to_owned(),
        _ => words,
    })
}

/// A range in words and each value it lists, folded
fn listed(p: &Patterns, range: &str) -> Result<HashSet<String>, ReError> {
    let mut said = HashSet::from([folded(p, range)?]);
    let joined = p.phrase.sub(r"\1 ", &p.non.sub("non", range, 0)?, 0)?;
    for part in p.range_list.split(&joined, 0)? {
        let part = part.unwrap_or_default();
        let mut sides = Vec::new();
        for side in p.dash.split(part, 0)? {
            sides.push(folded(p, side.unwrap_or_default())?);
        }
        if sides.iter().all(|side| ALONE.contains(&side.as_str())) {
            said.extend(sides);
        } else {
            said.insert(folded(p, &p.dash.sub(" ", part, 0)?)?);
        }
    }
    said.remove("");
    Ok(said)
}

fn prints_other_words(p: &Patterns, row: &[Value]) -> Result<bool, ReError> {
    let value = strip(&row.get(1).map(py_str).unwrap_or_default()).to_owned();
    let mut range = match row.get(3) {
        Some(Value::Str(range)) => join_words(range),
        _ => String::new(),
    };
    if row.len() > 4
        && matches!(
            flag_word(&text_of(row.get(4))).as_str(),
            "n" | "normal" | "no" | "false"
        )
    {
        return Ok(false);
    }
    // spaces folded, so each pattern below meets one at a time
    let unit = join_words(&text_of(row.get(2)));
    if !unit.is_empty() && lower(&range).ends_with(&format!(" {}", lower(&unit))) {
        let keep = range.chars().count().saturating_sub(unit.chars().count());
        range = first(&range, keep).trim_end_matches(is_space).to_owned();
    }
    let range = p.range_unit.sub("", &range, 0)?;
    let range = p.leading.sub("", &range, 0)?; // ("*Not detected", "[Negative]")
    if p.titer.match_start(&value)?.is_some() {
        if value.starts_with('<') && range.replace(' ', "").contains(&value.replace(' ', "")) {
            return Ok(false);
        }
        if p.digit.is_match(&range)? {
            return Ok(listed(p, &p.titer_rest.sub(",", &range, 0)?)?.contains("negative"));
        }
    }
    if p.letter.match_start(&range)?.is_none()
        || range_text(&range, DecimalComma::Unknown) != (None, None, Edge::None)
        || p.no_expected.match_start(&folded(p, &range)?)?.is_some()
    {
        return Ok(false);
    }
    Ok(!listed(p, &range)?.contains(&folded(p, &value)?))
}

/// Whether a report's row with a result in words and no flag prints other words as its range: none of the values it
/// lists ("Yellow, Straw", "[Negative]", "None-Few") is the result's. Not for a range in numbers ("0-5 /HPF",
/// "<1:40"), one that expects nothing ("See note"), or a row its report marks normal. A titer ("1:160") beside a range
/// with numbers only where its words hold a plain negative ("Negative at 1:40"). A range whose pattern is given up is
/// taken as other words.
pub fn other_words(row: &[Value]) -> bool {
    patterns().is_none_or(|p| prints_other_words(p, row).unwrap_or(true))
}

// ---------------------------------------------------------------- the flags of results in words

/// What is known of a text result's flag
#[derive(Clone)]
enum Mark {
    Flagged {
        flag: &'static str,
        range: String,
        unsure: bool,
    },
    /// Its own report's row can't be told
    Unknown,
    /// Its report expects other words
    Other,
}

impl Mark {
    fn write(self) -> Value {
        let text = |t: &str| Value::Str(t.to_owned());
        match self {
            Mark::Flagged {
                flag,
                range,
                unsure: false,
            } => object([("flag", text(flag)), ("range", Value::Str(range))]),
            Mark::Flagged { flag, range, .. } => object([
                ("flag", text(flag)),
                ("range", Value::Str(range)),
                ("rangeUnknown", int(1)),
            ]),
            Mark::Unknown => object([("unknown", int(1))]),
            Mark::Other => object([("unknown", int(1)), ("other", int(1))]),
        }
    }
}

/// A report's row with a name it is known by
struct Line<'a> {
    names: Vec<String>,
    day: String,
    /// Its event's time
    when: String,
    row: &'a [Value],
}

fn said(row: &[Value]) -> &'static str {
    let flag = text_of(row.get(4));
    let value = text_of(row.get(1));
    read_flag(&flag, None, &Value::Null, &Value::Null, &value, "").as_str()
}

fn range_of(row: &[Value]) -> String {
    match row.get(3) {
        Some(Value::Str(range)) => first(&join_words(range), 200).to_owned(),
        _ => String::new(),
    }
}

/// What the first of one result's rows with a flag says of it, else unknown where one expects other words
fn one(rows: &[&Line]) -> Option<Mark> {
    let flagged = rows.iter().find(|line| !said(line.row).is_empty());
    match flagged {
        Some(line) => Some(Mark::Flagged {
            flag: said(line.row),
            range: range_of(line.row),
            unsure: false,
        }),
        None => rows
            .iter()
            .any(|line| other_words(line.row))
            .then_some(Mark::Other),
    }
}

/// What several results' rows say of each, where whose is whose can't be told
fn agreed(rows: &[&Line]) -> Option<Mark> {
    let flags: IndexSet<&'static str> = rows.iter().map(|line| said(line.row)).collect();
    if flags.contains("") {
        return match flags.iter().any(|flag| !flag.is_empty()) {
            true => Some(Mark::Unknown),
            false => rows
                .iter()
                .any(|line| other_words(line.row))
                .then_some(Mark::Other),
        };
    }
    let ranges: IndexSet<String> = rows.iter().map(|line| range_of(line.row)).collect();
    let flag = match flags.len() {
        1 => flags.first().copied()?,
        _ => "A",
    };
    Some(match (flags.len(), ranges.len()) {
        (1, 1) => Mark::Flagged {
            flag,
            range: ranges.into_iter().next()?,
            unsure: false,
        },
        _ => Mark::Flagged {
            flag,
            range: String::new(),
            unsure: ranges.iter().any(|range| !range.is_empty()),
        },
    })
}

/// Words compared with case and spacing folded
fn fold(text: &str) -> String {
    lower(&join_words(text))
}

/// A name in a test, or a series of it
#[derive(Clone, PartialEq, Eq, Hash)]
enum Node {
    Name(String),
    Series(usize),
}

/// Which names are one test's
#[derive(Default)]
struct Kin {
    up: HashMap<Node, Node>,
}

impl Kin {
    fn find(&mut self, mut x: Node) -> Node {
        self.up.entry(x.clone()).or_insert_with(|| x.clone());
        while let Some(parent) = self.up.get(&x).filter(|&p| *p != x).cloned() {
            let above = self.up.get(&parent).unwrap_or(&parent).clone();
            self.up.insert(x, above.clone());
            x = above;
        }
        x
    }

    fn join(&mut self, a: Node, b: Node) {
        let to = self.find(b);
        let from = self.find(a);
        self.up.insert(from, to);
    }
}

/// A text result: its series, its index there and its time
#[derive(Clone)]
struct Text {
    series: usize,
    n: usize,
    t: String,
}

type Marks = IndexMap<usize, IndexMap<usize, Option<Mark>>>;

fn put(marks: &mut Marks, x: &Text, mark: Option<Mark>) {
    marks.entry(x.series).or_default().insert(x.n, mark);
}

/// The marks of one import's results with the same words, from its rows with those words
fn told(
    results: &[Text],
    rows: &[Line],
    called: &IndexMap<usize, IndexSet<String>>,
    known: &HashSet<String>,
    marks: &mut Marks,
) {
    // series with a name in common are one test's
    let mut kin = Kin::default();
    for x in results {
        for name in called.get(&x.series).into_iter().flatten() {
            kin.join(Node::Name(name.clone()), Node::Series(x.series));
        }
    }
    let mut tests: IndexMap<Node, Vec<&Text>> = IndexMap::new();
    for x in results {
        tests
            .entry(kin.find(Node::Series(x.series)))
            .or_default()
            .push(x);
    }
    let mut named: HashMap<Node, Vec<&Line>> = HashMap::new();
    let mut day_rows: HashMap<&str, Vec<&Line>> = HashMap::new();
    for line in rows {
        day_rows.entry(&line.day).or_default().push(line);
        let mut groups = IndexSet::new();
        for name in &line.names {
            let node = Node::Name(name.clone());
            if kin.up.contains_key(&node) {
                groups.insert(kin.find(node));
            }
        }
        for group in groups {
            named.entry(group).or_default().push(line);
        }
    }
    // by day: how many results have no row of their name that day; how many aren't told by later ones of their name,
    // and the rows left for them
    let mut late: HashMap<String, i64> = HashMap::new();
    let mut need: IndexMap<String, i64> = IndexMap::new();
    let mut there: HashMap<&str, i64> = day_rows
        .iter()
        .map(|(&d, rows)| (d, rows.len() as i64))
        .collect();
    let mut left: Vec<(&Text, String, Node)> = Vec::new();
    for (test, drawn) in &tests {
        let mine: &[&Line] = named.get(test).map_or(&[], Vec::as_slice);
        let mut on: HashMap<&str, Vec<&Line>> = HashMap::new();
        for &line in mine {
            on.entry(&line.day).or_default().push(line);
        }
        let mut of: IndexMap<String, Vec<&Text>> = IndexMap::new();
        for &x in drawn {
            of.entry(day(&x.t)).or_default().push(x);
        }
        for (d, xs) in &of {
            *need.entry(d.clone()).or_default() += xs.len() as i64;
        }
        // those with none on their day
        let away: Vec<&Text> = of
            .iter()
            .filter(|(d, _)| !on.contains_key(d.as_str()))
            .flat_map(|(_, xs)| xs.iter().copied())
            .collect();
        for x in &away {
            *late.entry(day(&x.t)).or_default() += 1;
        }
        let each_has_one = of
            .iter()
            .all(|(d, xs)| on.get(d.as_str()).map_or(0, Vec::len) >= xs.len());
        if mine.len() <= drawn.len() && each_has_one {
            for (d, xs) in &of {
                let Some(there_on) = on.get(d.as_str()) else {
                    continue;
                };
                if let [x] = xs.as_slice() {
                    put(marks, x, one(there_on));
                    continue;
                }
                let mut by: HashMap<&str, Vec<&Line>> = HashMap::new();
                for &line in there_on {
                    by.entry(&line.when).or_default().push(line);
                }
                let times: HashSet<&str> = xs.iter().map(|x| x.t.as_str()).collect();
                if by.len() == there_on.len()
                    && there_on.len() == xs.len()
                    && times.len() == by.len()
                    && times.iter().all(|t| by.contains_key(t))
                {
                    for x in xs {
                        put(marks, x, by.get(x.t.as_str()).and_then(|rows| one(rows)));
                    }
                } else {
                    let mark = agreed(there_on);
                    for x in xs {
                        put(marks, x, mark.clone());
                    }
                }
            }
            continue;
        }
        let mark = match mine.len() >= drawn.len() {
            true => agreed(mine),
            false => Some(Mark::Unknown),
        };
        let rest: Vec<&&Line> = mine
            .iter()
            .filter(|line| !of.contains_key(&line.day))
            .collect();
        let unknown = matches!(mark, Some(Mark::Unknown | Mark::Other));
        if !unknown && rest.len() == away.len() {
            for x in &away {
                *need.entry(day(&x.t)).or_default() -= 1;
            }
            for line in rest {
                *there.entry(&line.day).or_default() -= 1;
            }
        } else {
            left.extend(away.iter().map(|&x| (x, day(&x.t), test.clone())));
        }
        for x in drawn {
            put(marks, x, mark.clone());
        }
    }
    // a report dated another day than its result shows as a day with fewer rows than results, or than those left and
    // rows of no known name: then none is told
    let mut left_on: HashMap<&str, i64> = HashMap::new();
    for (_, d, _) in &left {
        *left_on.entry(d).or_default() += 1;
    }
    let sure = need
        .iter()
        .all(|(d, &k)| there.get(d.as_str()).copied().unwrap_or(0) >= k)
        && left_on.iter().all(|(d, &k)| {
            let unnamed = day_rows.get(d).into_iter().flatten();
            let unnamed = unnamed.filter(|line| !line.names.iter().any(|n| known.contains(n)));
            unnamed.count() as i64 >= k
        });
    for (x, d, test) in &left {
        let only = day_rows.get(d.as_str()).filter(|rows| rows.len() == 1);
        let mark = match only {
            Some(rows) if sure && !named.contains_key(test) && late.get(d) == Some(&1) => one(rows),
            _ => Some(Mark::Unknown),
        };
        put(marks, x, mark);
    }
}

/// The names a series is called by, as charted or as saved
fn called_by(series: &Series, names: &LabNames) -> IndexSet<String> {
    let canon = units::canon(series, names);
    let base = names.specimen_base(&canon).unwrap_or_default().to_owned();
    [
        units::test_of(series),
        canon,
        text_of(series.rest.get("reported")),
        text_of(series.rest.get(SAVED_AS)),
        base,
    ]
    .iter()
    .map(|name| fold(name))
    .filter(|name| !name.is_empty())
    .collect()
}

/// The results given in words ("Detected": a series' "txt") that their own report flags, marked in their series:
/// "txtFlags": `{index: {"flag": "H", "L" or "A", "range": its report's, and "rangeUnknown": 1 where whose range it is
/// can't be told}}`, or `{"unknown": 1}` for one whose own report's row can't be told, and `{"unknown": 1, "other": 1}`
/// where the range printed beside it is other words than the result's. A result's rows are those of its import with its
/// words and its test's name, in a lab event (one hidden by hand among them: `hidden`), or a procedure's or a study's
/// own.
pub fn word_flags(records: &mut Records, hidden: Option<&Records>, ctx: &Ctx) {
    let names = &ctx.shelf.labs;
    let mut called: IndexMap<usize, IndexSet<String>> = IndexMap::new();
    for (i, series) in records.labs.iter().enumerate() {
        if !truthy(series.rest.get("watch")) {
            called.insert(i, called_by(series, names));
        }
    }
    // (import, words) -> the results
    let mut results: IndexMap<(Option<Imp>, String), Vec<Text>> = IndexMap::new();
    for &i in called.keys() {
        let Some(series) = records.labs.get(i) else {
            continue;
        };
        let imp = super::imp_of(series.rest.get("imp"));
        for (n, held) in texts(series).iter().enumerate() {
            if let Value::Array(held) = held
                && let [t, Value::Str(words), ..] = held.as_slice()
                && !strip(words).is_empty()
            {
                let t = py_str(t);
                results
                    .entry((imp.clone(), fold(words)))
                    .or_default()
                    .push(Text { series: i, n, t });
            }
        }
    }
    if results.is_empty() {
        return;
    }
    let known: HashSet<String> = called.values().flatten().cloned().collect();
    let mut marks = Marks::new();
    let mut rows: HashMap<(Option<Imp>, String), Vec<Line>> = HashMap::new();
    for data in [Some(&*records), hidden].into_iter().flatten() {
        for (key, line) in lines(data, ctx) {
            rows.entry(key).or_default().push(line);
        }
    }
    for (at, results) in &results {
        let rows = rows.get(at).map_or(&[][..], Vec::as_slice);
        told(results, rows, &called, &known, &mut marks);
    }
    drop(rows);
    for (i, held) in marks {
        let mut out = crate::snapshot::records::Map::new();
        for (n, mark) in held {
            if let Some(mark) = mark {
                out.insert(n.to_string(), mark.write());
            }
        }
        if let Some(series) = records.labs.get_mut(i)
            && !out.is_empty()
        {
            series.rest.insert("txtFlags", Value::Object(out));
        }
    }
}

/// The rows of every event that has some and is no lab day, by import and the row's words
fn lines<'a>(data: &'a Records, ctx: &Ctx<'a>) -> Vec<((Option<Imp>, String), Line<'a>)> {
    let names = &ctx.shelf.labs;
    let drawer = Drawer::of_every(data, ctx);
    let mut when: HashMap<i64, String> = HashMap::new();
    for event in &data.events {
        let t = event
            .get("t")
            .map_or_else(|| "None".to_owned(), |t| py_str(&t));
        when.insert(event.id, t);
    }
    let mut out = Vec::new();
    for ((imp, day), event, row) in drawer.rows() {
        let name = strip(&text_of(row.first())).to_owned();
        let canon = names.canonical(&name, "").unwrap_or(&name);
        let mut called = vec![fold(&name), fold(canon)];
        called.retain(|name| !name.is_empty());
        called.dedup();
        let line = Line {
            names: called,
            day: day.clone(),
            when: when.get(&event).cloned().unwrap_or_default(),
            row,
        };
        out.push(((imp.clone(), fold(&text_of(row.get(1)))), line));
    }
    out
}
