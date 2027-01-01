//! What a read of an upload gives: 0.4.2's `importers.read`, with its parts and its JSON

use std::collections::BTreeMap;
use std::fmt;

use pycompat::json::{Int, Key, Object, Value};

use super::super::csv::mapper::Sniffed;
use super::super::people::Person;
use super::super::unread::Thing;
use super::super::{Applied, Data, Offered, Question, Rel, Scan, Signs, Warning, Withdrawn};
use crate::labs::dates::DayMonth;

/// A sentence about records the app can't load. It may quote the file, so it shows as its name alone.
#[derive(Clone, PartialEq, Eq)]
pub struct Problem(pub(in crate::import) String);

impl Problem {
    /// The sentence
    pub fn said(&self) -> &str {
        &self.0
    }
}

impl fmt::Debug for Problem {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Problem")
    }
}

/// (phone) What becomes of a file that wasn't read when it is added by itself
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Left {
    /// It is read
    Alone,
    /// It wasn't looked into
    Late,
    /// Nothing reads it
    None,
}

/// (phone) What the importer left of the upload, beside what [`Done::unread`] names
#[derive(Clone, Default, PartialEq, Eq)]
pub struct PhoneLeft {
    pub left: Vec<(Rel, Left)>,
    /// Files a note of the importer's says it didn't read
    pub told: Vec<Rel>,
    /// Files that may be one a record names, or that weren't each looked into
    pub unsure: Vec<Rel>,
    /// The notes that each say why one file wasn't read
    pub reasons: Vec<String>,
}

/// An upload read
pub struct Done {
    pub importer: &'static str,
    /// Others as sure as the one picked
    pub tied: Vec<&'static str>,
    /// Cycle records were asked for and this importer reads them
    pub cycle: bool,
    /// The records. A watch summary's waveforms are apart, in [`Done::waves`].
    pub data: Data,
    pub withdrawn: Vec<Withdrawn>,
    /// What was chosen, not read, and would be read by itself
    pub unread: Vec<Thing>,
    /// Files that weren't tried against the importers
    pub unchecked: Vec<Rel>,
    pub phone: Option<PhoneLeft>,
    pub warnings: Vec<Warning>,
    /// The files whose dates the review asks about
    pub dates: Vec<(Rel, Vec<Question>)>,
    pub signs: Option<Signs>,
    /// Whose records the files say they are
    pub people: Vec<Person>,
    /// The warnings shown open
    pub check: Vec<String>,
    pub choices: Option<Offered>,
    pub choice: Option<Applied>,
    pub scan: Option<Scan>,
    /// By a file: the remembered column layout its header row was matched with
    pub csv_map_used: BTreeMap<Rel, UsedMap>,
    /// Each recording's key and its waveform, packed (`watch::ecg::pack`)
    pub waves: Vec<(String, Vec<u8>)>,
}

/// A remembered layout a file was read with
#[derive(Clone, PartialEq)]
pub struct UsedMap {
    pub id: i64,
    pub headers: Vec<String>,
    /// Each column's place and the field's name
    pub columns: Vec<(usize, &'static str)>,
    pub created: Option<String>,
}

/// Counts and kinds, no text
impl fmt::Debug for Done {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("Done")
            .field("importer", &self.importer)
            .field("tied", &self.tied)
            .field("warnings", &self.warnings)
            .field("unread", &self.unread.len())
            .field("waves", &self.waves.len())
            .finish_non_exhaustive()
    }
}

/// What 0.4.2's `importers.read` answers
pub enum Answer {
    /// No importer recognises the files, and none says why
    Unknown,
    /// The records can't be loaded
    Problems {
        importer: &'static str,
        problems: Vec<Problem>,
    },
    /// Spreadsheets whose columns are to be matched
    Columns {
        sniffed: Vec<(Rel, Sniffed)>,
        /// The layout remembered for an entry, by its first file
        matched: BTreeMap<Rel, i64>,
    },
    Read(Box<Done>),
}

/// The kind and counts, no text
impl fmt::Debug for Answer {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Answer::Unknown => f.write_str("Unknown"),
            Answer::Problems { importer, problems } => {
                write!(f, "Problems({importer}, {})", problems.len())
            }
            Answer::Columns { sniffed, .. } => write!(f, "Columns({})", sniffed.len()),
            Answer::Read(done) => done.fmt(f),
        }
    }
}

impl Answer {
    /// The answer as 0.4.2's dict. It holds the records whole a second time.
    pub fn to_value(&self) -> Value {
        match self {
            Answer::Unknown => Value::Null,
            Answer::Problems { importer, problems } => object(vec![
                ("importer", text(importer)),
                ("problems", list(problems.iter().map(|p| text(p.said())))),
            ]),
            Answer::Columns { sniffed, matched } => {
                let columns = sniffed.iter().map(|(rel, s)| (rel.clone(), entry(s)));
                let mut out = vec![
                    ("importer", text("csv")),
                    ("problems", Value::Array(Vec::new())),
                    ("columns", map(columns)),
                ];
                if !matched.is_empty() {
                    let maps = matched.iter().map(|(rel, id)| (rel.clone(), int(*id)));
                    out.push(("matched_maps", map(maps)));
                }
                object(out)
            }
            Answer::Read(done) => done.to_value(),
        }
    }
}

fn map(entries: impl Iterator<Item = (String, Value)>) -> Value {
    Value::Object(entries.map(|(k, v)| (Key::from(k), v)).collect())
}

fn object(pairs: Vec<(&str, Value)>) -> Value {
    map(pairs.into_iter().map(|(k, v)| (k.to_owned(), v)))
}

fn list(items: impl Iterator<Item = Value>) -> Value {
    Value::Array(items.collect())
}

fn text(s: &str) -> Value {
    Value::Str(s.to_owned())
}

fn texts(of: &[String]) -> Value {
    list(of.iter().map(|s| text(s)))
}

fn int(n: i64) -> Value {
    Value::Int(Int::Small(n))
}

fn whole(n: usize) -> Value {
    int(i64::try_from(n).unwrap_or(i64::MAX))
}

fn or_null(v: Option<&Value>) -> Value {
    v.cloned().unwrap_or(Value::Null)
}

/// One header row found, as 0.4.2's `sniff` gives it
fn entry(s: &Sniffed) -> Value {
    let guess = s.guesses.iter().map(|g| {
        let guess = object(vec![
            ("field", text(g.field.name())),
            ("guessed", Value::Bool(g.guessed)),
        ]);
        (g.column.to_string(), guess)
    });
    object(vec![
        ("headers", texts(&s.headers)),
        ("lookup_headers", texts(&s.lookup_headers)),
        (
            "files",
            map(s
                .files
                .iter()
                .map(|(rel, line)| (rel.clone(), whole(*line)))),
        ),
        ("sample", list(s.samples.iter().map(|row| texts(row)))),
        ("guess", map(guess)),
    ])
}

fn question(q: &Question) -> Value {
    let read_as = match q.read_as {
        DayMonth::MonthFirst => "month first",
        DayMonth::DayFirst => "day first",
    };
    object(vec![
        ("sample", text(&q.sample)),
        ("items", texts(&q.items)),
        ("n", whole(q.n)),
        ("as", text(read_as)),
        ("chosen", Value::Bool(q.chosen)),
    ])
}

fn thing(t: &Thing) -> Value {
    Value::Array(vec![
        text(&t.name),
        texts(&t.paths),
        text(t.how.word()),
        Value::Bool(t.told),
    ])
}

fn withdrawn(w: &Withdrawn) -> Value {
    let mut pairs = vec![("key", text(&w.key)), ("what", texts(&w.what))];
    pairs.extend(w.server.as_deref().map(|s| ("server", text(s))));
    pairs.extend(w.at.as_deref().map(|at| ("at", text(at))));
    object(pairs)
}

fn used(m: &UsedMap) -> Value {
    let columns = m
        .columns
        .iter()
        .map(|(at, field)| (at.to_string(), text(field)));
    object(vec![
        ("id", int(m.id)),
        ("headers", texts(&m.headers)),
        ("columns", map(columns)),
        ("created", m.created.as_deref().map_or(Value::Null, text)),
    ])
}

impl Done {
    fn to_value(&self) -> Value {
        let mut data = self.data.node().into_value();
        // the keys of the details are text, as JSON has them
        if let Value::Object(parts) = &mut data
            && let Some(Value::Object(watch)) = parts.get_mut("watch")
            && !self.waves.is_empty()
        {
            watch.insert(
                Key::from("ecg_waves".to_owned()),
                Value::Object(Object::new()),
            );
        }
        let mut out = vec![
            ("importer", text(self.importer)),
            ("tied", list(self.tied.iter().map(|n| text(n)))),
            ("problems", Value::Array(Vec::new())),
            ("cycle", Value::Bool(self.cycle)),
            ("data", data),
            ("withdrawn", list(self.withdrawn.iter().map(withdrawn))),
            ("unread", list(self.unread.iter().map(thing))),
        ];
        if let Some(phone) = &self.phone {
            let left = phone.left.iter().map(|(rel, how)| {
                let how = match how {
                    Left::Alone => "alone",
                    Left::Late => "late",
                    Left::None => "none",
                };
                (rel.clone(), text(how))
            });
            out.extend([
                ("left", map(left)),
                ("told", texts(&phone.told)),
                ("unsure", texts(&phone.unsure)),
                ("reasons", texts(&phone.reasons)),
            ]);
        }
        let warnings = self.warnings.iter().map(|w| match w {
            Warning::Plain(t)
            | Warning::Check(t)
            | Warning::NotRead { text: t, .. }
            | Warning::LeftOut { text: t, .. } => text(t),
        });
        let dates = self.dates.iter().map(|(rel, questions)| {
            let by = questions.iter().map(|q| (q.sep.to_string(), question(q)));
            (rel.clone(), map(by))
        });
        let people = self
            .people
            .iter()
            .map(|p| object(vec![("name", text(&p.name)), ("born", text(&p.born))]));
        out.extend([
            ("unchecked", texts(&self.unchecked)),
            ("warnings", list(warnings)),
            ("signs", or_null(self.signs.as_ref().map(Signs::value))),
            (
                "dates",
                if self.dates.is_empty() {
                    Value::Null
                } else {
                    map(dates)
                },
            ),
            ("people", list(people)),
            ("check", texts(&self.check)),
            (
                "choices",
                or_null(self.choices.as_ref().map(Offered::value)),
            ),
            ("choice", or_null(self.choice.as_ref().map(Applied::value))),
        ]);
        if let Some(scan) = &self.scan {
            out.push(("scan", scan.value().clone()));
        }
        if !self.csv_map_used.is_empty() {
            let maps = self.csv_map_used.iter().map(|(r, m)| (r.clone(), used(m)));
            out.push(("csv_map_used", map(maps)));
        }
        object(out)
    }
}
