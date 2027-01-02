//! The visit summary (`server/summary.py`): what the page offers, and the summary itself, made from a profile's records
//! as an ordered object, which the page previews and the PDF lays out

pub mod labs;
pub mod meds;
pub mod pdf;
pub mod sections;
mod unread;

use std::collections::HashSet;
use std::fmt;

use pycompat::date::{Date, DateTime};
use pycompat::json::{Int, Value, py_str, truthy};
use pycompat::number::{format_fixed, format_g};
use pycompat::re::{Flags, Regex};
use pycompat::text::{casefold, first, join_words, lower, strip};
use pycompat::zone::Zone;

use crate::assemble::{Assembled, Passed};
use crate::body::cycle::{self, Shown};
use crate::body::measures::{self, Dose, Medlog};
use crate::body::watch::{self, Watch, WatchFiles};
use crate::calc::ranges;
use crate::error::{LogicError, Refusal, Table};
use crate::labs::map::carried;
use crate::labs::shown::chosen;
use crate::meds::doses::{Dose as TypedDose, MedLog, Medicines};
use crate::meds::list::Med;
use crate::own::conditions;
use crate::reports::calendar::{self, ident};
use crate::snapshot::ctx::{Ctx, Settings, Viewer};
use crate::snapshot::records::{Map, Records};
use crate::snapshot::rows::Rows;

pub const SECTIONS: [(&str, &str); 8] = [
    ("allergies", "Allergies"),
    ("conditions", "Conditions"),
    ("out_of_range", "Out-of-range results"),
    ("trends", "Trends since the last visit"),
    ("medications", "Current medications"),
    ("family", "Family history"),
    ("appointments", "Upcoming appointments"),
    ("prep", "Questions and notes"),
];
/// Menstrual cycle records, offered by the caller only to owners and editors while tracking is on
pub const CYCLE_SECTION: (&str, &str) = ("cycle", "Cycle tracking (as recorded by the phone apps)");
pub const NOTICE: &str = "Made by Sanguity from your own records. This isn't medical advice: it shows what the records say, and out-of-range results are flagged against the reference range printed on each result's own report (or, for a result whose report gives none, a range set under Labs and ranges, marked as such). Your care team interprets them in context.";
pub const SETTINGS_NOTE: &str = "(settings): a range from settings, set by you for results whose report gives none; not from the lab.";
pub const MAX_QUESTIONS: usize = 30;
pub const MAX_PICKED: usize = 20;
pub const MAX_LEAVE_OUT: usize = 200;
pub const MAX_LEAVE_OUT_NAME: usize = 300;
pub const MAX_OTHER_CONDITIONS: usize = 15;
/// The "since" point with no past visit
pub const DEFAULT_DAYS: i64 = 90;
const MAX_SECTIONS: usize = 30;
const MAX_QUESTION_TEXT: usize = 4000;

pub const NO_SECTION: &str = "Pick at least one section.";
pub const NOT_UPCOMING: &str = "That appointment isn't one of the upcoming ones.";
pub const BAD_SINCE: &str = "The “since” date must be a day before today.";
pub const TOO_MANY_LABS: &str = "Pick at most 20 more labs.";
pub const ALL_LEFT_OUT: &str = "Every condition is unticked. Tick one, or pick another section.";
/// To someone who may not have the cycle records
pub const NOT_HERE: &str = "The cycle records aren't available to you here.";

// What a summary says when something couldn't be read, in place of any plain "none". The owner has still to approve
// both wordings.
/// Of the summary as a whole: its "unread"
pub const NOT_WHOLE: &str =
    "Some of the records couldn't be read, so this summary may leave something out.";
/// Where a section has nothing in it
pub const NOT_ALL: &str = "Some of the records couldn't be read, so this can't be said to be all.";

fn said(s: impl Into<String>) -> Value {
    Value::Str(s.into())
}

fn whole(n: usize) -> Value {
    Value::Int(Int::Small(i64::try_from(n).unwrap_or(i64::MAX)))
}

fn object<const N: usize>(pairs: [(&'static str, Value); N]) -> Map {
    let mut map = Map::new();
    for (key, value) in pairs {
        map.insert(key, value);
    }
    map
}

fn items(value: Option<&Value>) -> &[Value] {
    match value {
        Some(Value::Array(items)) => items,
        _ => &[],
    }
}

/// `value or other`
fn or(value: Option<&Value>, other: &str) -> Value {
    match value {
        Some(v) if truthy(v) => v.clone(),
        _ => said(other),
    }
}

// ---------------------------------------------------------------- days and times

/// The day a value starts with, where it is one a calendar has
pub fn day_in(t: &Value) -> Option<String> {
    if !truthy(t) {
        return None;
    }
    let t = py_str(t);
    let shaped = t.chars().take(10).enumerate().all(|(at, c)| match at {
        4 | 7 => c == '-',
        _ => c.is_ascii_digit(),
    });
    if !shaped || t.chars().count() < 10 {
        return None;
    }
    let day = first(&t, 10);
    Date::parse(day).map(|_| day.to_owned())
}

/// When a time of one day comes: one that isn't a time, as text, before them all
#[derive(Clone, PartialEq, Eq, PartialOrd, Ord)]
pub struct Moment {
    timed: bool,
    micros: i64,
    text: String,
}

impl Moment {
    /// The instant alone, without the text that tells two apart
    pub(crate) fn instant(&self) -> (bool, i64) {
        (self.timed, self.micros)
    }
}

/// The type's name only: it holds a record's time
impl fmt::Debug for Moment {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Moment")
    }
}

fn read_time(text: &str) -> Option<DateTime> {
    DateTime::parse(&text.replace('Z', "+00:00"))
}

/// The day a result or an event is on for the person whose zone this is (`local_day`): a time with an offset in their
/// zone, one without as written
pub fn local_day(t: &Value, zone: &Zone) -> Option<String> {
    let read = read_time(&py_str(t)).filter(|x| x.offset.is_some());
    match read.and_then(|x| zone.local(&x)) {
        Some(there) => Some(there.date.isoformat()),
        None => day_in(t),
    }
}

/// What the times of one day are sorted by: the instant, a time without an offset read in the person's zone
pub fn moment(t: &Value, zone: &Zone) -> Moment {
    let text = py_str(t);
    let read = read_time(&text).map(|x| match x.offset {
        Some(_) => x,
        None => zone.instant(&x, false),
    });
    let micros = read.and_then(|x| {
        let offset = x.offset?;
        let seconds = x.date.ordinal() * 86_400
            + i64::from(x.hour) * 3600
            + i64::from(x.minute) * 60
            + i64::from(x.second)
            - i64::from(offset.0);
        Some(seconds * 1_000_000 + i64::from(x.micro) - i64::from(offset.1))
    });
    Moment {
        timed: micros.is_some(),
        micros: micros.unwrap_or_default(),
        text,
    }
}

const MONTHS: [&str; 12] = [
    "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
];

/// A day in the person's date format, `format`: "mdy", "dmy", "ymd", or "" (written as "Nov 15, 2026")
pub fn fmt_date(day: &str, format: &str) -> String {
    if day.is_empty() {
        return String::new();
    }
    let Some(x) = Date::parse(first(day, 10)) else {
        return day.to_owned();
    };
    let month = MONTHS
        .get(usize::from(x.month).saturating_sub(1))
        .copied()
        .unwrap_or_default();
    match format {
        "ymd" => x.isoformat(),
        "dmy" => format!("{} {month} {}", x.day, x.year),
        _ => format!("{month} {}, {}", x.day, x.year),
    }
}

/// A result's number as the summary prints it (`fmt_num`)
pub fn fmt_num(v: f64) -> String {
    let a = v.abs();
    let trimmed = |s: String| {
        if s.contains('.') {
            s.trim_end_matches('0').trim_end_matches('.').to_owned()
        } else {
            s
        }
    };
    if 0.0 < a && a < 0.01 {
        // two places would leave a digit, or none
        let places = 1.0 - libm::floor(libm::log10(a));
        let places = (0..=u8::MAX).find(|&p| f64::from(p) >= places);
        return format_fixed(v, places.unwrap_or(u8::MAX))
            .trim_end_matches('0')
            .to_owned();
    }
    if a >= 100.0 {
        return format_fixed(v, 0);
    }
    trimmed(format_fixed(v, if a >= 10.0 { 1 } else { 2 }))
}

/// A range's limit as it's stored, as Labs prints it (`stored`)
pub fn stored(v: f64) -> String {
    format_g(v, 10)
}

/// A profile's name in a file's name: "Robin (fictional)" "Robin-fictional"
pub fn slug(name: &str) -> String {
    let words: Vec<&str> = name
        .split(|c: char| !c.is_ascii_alphanumeric())
        .filter(|w| !w.is_empty())
        .collect();
    let joined = words.join("-");
    match first(&joined, 40) {
        "" => "profile".to_owned(),
        slug => slug.to_owned(),
    }
}

/// The name of the summary's PDF
pub fn filename(name: &str, day: Date) -> String {
    format!("visit-summary-{}-{}.pdf", slug(name), day.isoformat())
}

/// A draft as a list of questions: one per line, any bullet or number in front taken off; at most `most`
pub fn question_list(text: &str, most: Option<usize>) -> Vec<String> {
    let lead = Regex::new(r"\s*(?:[-*•·]+|\d{1,2}[.)])\s*", Flags::default());
    let question = |line: &str| {
        // the pattern is a constant one over one line, so it neither fails to compile nor gives up
        let taken = match &lead {
            Ok(lead) => match lead.match_start(line) {
                Ok(Some(found)) => found.span(0).map_or(0, |(_, end)| end),
                _ => 0,
            },
            Err(_) => 0,
        };
        let q = join_words(line.get(taken..).unwrap_or(line));
        (!q.is_empty()).then_some(q)
    };
    let all = text.split('\n').filter_map(question);
    all.take(most.unwrap_or(usize::MAX)).collect()
}

// ---------------------------------------------------------------- what is asked

/// What is asked of a summary
#[derive(Clone, Default, PartialEq, Eq)]
pub struct Choices {
    /// A place in the upcoming appointments
    pub appointment: Option<i64>,
    pub since: Option<String>,
    pub sections: Vec<String>,
    /// More lab names for the trends
    pub labs: Vec<String>,
    /// Conditions to leave out of this summary, by name
    pub leave_out: Vec<String>,
}

/// The type's name only: it holds names a person gave
impl fmt::Debug for Choices {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Choices")
    }
}

// what is said of a request of another shape: the messages the server's framework gives
const NOT_OBJECT: &str = "Input should be a valid dictionary or object to extract fields from";
const NOT_INT: &str = "Input should be a valid integer";
const NOT_TEXT: &str = "Input should be a valid string";
const NOT_LIST: &str = "Input should be a valid list";
const LONG_SINCE: &str = "String should have at most 10 characters";
const LONG_QUESTIONS: &str = "String should have at most 4000 characters";
const LONG_NAME: &str = "String should have at most 300 characters";
const MANY_SECTIONS: &str = "List should have at most 30 items after validation";
const MANY_LEFT_OUT: &str = "List should have at most 200 items after validation";

fn text_within(value: &Value, most: usize, long: &'static str) -> Result<String, Refusal> {
    match value {
        Value::Str(s) if s.chars().nth(most).is_none() => Ok(s.clone()),
        Value::Str(_) => Err(Refusal(long)),
        _ => Err(Refusal(NOT_TEXT)),
    }
}

fn texts(
    value: Option<&Value>,
    most: usize,
    many: &'static str,
    each: usize,
    long: &'static str,
) -> Result<Vec<String>, Refusal> {
    match value {
        None => Ok(Vec::new()),
        Some(Value::Array(list)) if list.len() <= most => {
            list.iter().map(|v| text_within(v, each, long)).collect()
        }
        Some(Value::Array(_)) => Err(Refusal(many)),
        Some(_) => Err(Refusal(NOT_LIST)),
    }
}

/// A place in a list, as the server takes a whole number: also a text or a fraction that is one
fn place(value: &Value) -> Result<i64, Refusal> {
    let n = match value {
        Value::Int(Int::Small(n)) => Some(*n),
        // too large for a place in any list
        Value::Int(_) => Some(i64::MAX),
        Value::Bool(b) => Some(i64::from(*b)),
        Value::Float(x) | Value::Decimal(x, _) if x.fract() == 0.0 => {
            format_fixed(*x, 0).parse().ok()
        }
        Value::Str(s) => strip(s).parse().ok(),
        _ => None,
    };
    n.ok_or(Refusal(NOT_INT))
}

/// A request's body checked as the server's model checks it; keys it doesn't know are passed over
pub fn check(body: &Value) -> Result<Choices, Refusal> {
    let Value::Object(body) = body else {
        return Err(Refusal(NOT_OBJECT));
    };
    let given = |key| body.get(key).filter(|v| **v != Value::Null);
    let appointment = given("appointment").map(place).transpose()?;
    let since = given("since")
        .map(|v| text_within(v, 10, LONG_SINCE))
        .transpose()?;
    if let Some(questions) = given("questions") {
        text_within(questions, MAX_QUESTION_TEXT, LONG_QUESTIONS)?;
    }
    let sections = texts(
        body.get("sections"),
        MAX_SECTIONS,
        MANY_SECTIONS,
        usize::MAX,
        NOT_TEXT,
    )?;
    let labs = texts(
        body.get("labs"),
        MAX_PICKED,
        TOO_MANY_LABS,
        usize::MAX,
        NOT_TEXT,
    )?;
    let leave_out = texts(
        body.get("leave_out"),
        MAX_LEAVE_OUT,
        MANY_LEFT_OUT,
        MAX_LEAVE_OUT_NAME,
        LONG_NAME,
    )?;
    Ok(Choices {
        appointment,
        since,
        sections,
        labs,
        leave_out,
    })
}

// ---------------------------------------------------------------- what is answered

macro_rules! answer {
    ($(#[$doc:meta])* $name:ident) => {
        $(#[$doc])*
        #[derive(Clone, PartialEq)]
        pub struct $name(pub Map);

        /// The type's name only: it holds what the records say
        impl fmt::Debug for $name {
            fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
                f.write_str(stringify!($name))
            }
        }
    };
}

answer!(
    /// What the page offers before building, its keys in the server's order
    Options
);
answer!(
    /// A summary, its keys in the server's order
    Summary
);

/// The records a summary is made of. A profile with none is said so by name: records that couldn't be put together
/// are an error, never this.
#[derive(Clone, Copy)]
pub enum Assembly<'a> {
    NoRecords,
    Records(&'a Assembled),
}

/// The cycle records, as someone who may have them has them
#[derive(Clone, Copy)]
pub struct Cycle<'a>(&'a Shown);

impl<'a> Cycle<'a> {
    /// `role` is the person's on this profile. None but for an owner or an editor, while tracking is on. While a deletion
    /// of the records waits, the section has no rows ([`Shown::open`]).
    pub fn of(role: &str, shown: &'a Shown) -> Option<Cycle<'a>> {
        (matches!(role, "owner" | "editor") && shown.on).then_some(Cycle(shown))
    }
}

/// The watch summary a summary is made with, and whether the receiver's file of it could be read
#[derive(Clone, Default)]
pub struct Watched {
    pub watch: Watch,
    pub unreadable: bool,
}

impl Watched {
    fn lacks(&self) -> bool {
        self.unreadable || self.watch.lacks || self.watch.left > 0
    }
}

/// The type's name only: it holds what was measured
impl fmt::Debug for Watched {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Watched")
    }
}

/// What couldn't be read, and so may be missing from a summary
#[derive(Clone, Default, Debug, PartialEq, Eq)]
pub struct LeftOut {
    /// How many stored values
    pub values: u64,
    /// Something of the watch's and phone's measures
    pub watch: bool,
    /// The schedule lines and typed doses of the medication log that can't be read
    pub lines: Vec<calendar::LeftOut>,
    /// The sections asked for that couldn't be made, by identifier
    pub sections: Vec<&'static str>,
}

impl LeftOut {
    /// Whether anything is: the summary then says it isn't whole
    pub fn any(&self) -> bool {
        *self != LeftOut::default()
    }
}

/// A summary, and what it couldn't read
#[must_use]
#[derive(Clone, PartialEq, Debug)]
pub struct Built {
    pub summary: Summary,
    pub left_out: LeftOut,
}

/// What visit prep prints, and how many of its stored values couldn't be read
#[derive(Clone)]
pub struct Printed {
    pub rows: Value,
    pub left_out: u64,
}

/// The type's name only: it holds what a person wrote
impl fmt::Debug for Printed {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Printed")
    }
}

/// What a summary says that is made beside the records: the caller reads them, as each has its own rules of who may see
#[derive(Clone, Copy)]
pub struct Beside<'a> {
    /// The cycle records; none where the person may not have them
    pub cycle: Option<Cycle<'a>>,
    /// What visit prep prints for the appointment with this identifier, or with none the general prep
    pub prep: &'a dyn Fn(Option<&str>) -> Result<Printed, LogicError>,
}

/// The watch summary a summary is made with: one that can't be read is gone without, as the server goes, and said to
/// be
pub fn watch_of(files: &WatchFiles<'_>, rows: &Rows, ctx: &Ctx<'_>) -> Watched {
    match watch::load(files, rows, ctx) {
        Ok(watch) => Watched {
            watch,
            unreadable: false,
        },
        Err(_) => Watched {
            watch: Watch::default(),
            unreadable: true,
        },
    }
}

// ---------------------------------------------------------------- what both read

/// The records as the summary reads them
#[derive(Clone, Copy, Default)]
pub struct Read<'a> {
    pub records: Option<&'a Records>,
    pub medications: &'a [Med],
    /// The typed medication log
    pub doses: &'a [TypedDose],
    /// The names charted no more, each with the lab it is charted as
    pub joined: &'a [(String, String)],
    /// How many values were left out in putting these together
    pub left: u64,
    /// What else was passed over in putting these together
    pub passed: Option<&'a Passed>,
}

impl<'a> Read<'a> {
    pub fn of(assembly: Assembly<'a>) -> Read<'a> {
        let assembled = match assembly {
            Assembly::NoRecords => None,
            Assembly::Records(assembled) => Some(assembled),
        };
        assembled.map_or_else(Read::default, |a| Read {
            records: Some(a.records()),
            medications: a.medications(),
            doses: a.doses(),
            joined: a.joined_names(),
            left: u64::try_from(a.left())
                .unwrap_or(u64::MAX)
                .saturating_add(a.unread().total()),
            passed: Some(a.passed()),
        })
    }
}

pub(crate) fn today(viewer: &Viewer<'_>, ctx: &Ctx<'_>) -> Date {
    viewer.zone.local(&ctx.now).map_or(ctx.today, |t| t.date)
}

/// A schedule line or typed dose of the medication log that can't be read, by its table and row
type Lines = Vec<(Table, i64)>;

/// What [`measured`] gives beside what is made of the measures
struct Passing {
    /// The medication log's lines that can't be read
    lines: Lines,
    /// Whether a measure was passed over
    measures: bool,
    /// Whether a dose the phone sent was
    doses: bool,
}

/// The measures of this person, with the medication log's section, handed to `then`. `keep` says which days are the
/// summary's, which the sentence about a schedule goes by too.
fn measured<T>(
    read: Read<'_>,
    watch: &Watch,
    viewer: &Viewer<'_>,
    ctx: &Ctx<'_>,
    keep: &dyn Fn(&str) -> bool,
    then: impl FnOnce(&measures::Measures<'_>) -> Result<T, LogicError>,
) -> Result<(T, Passing), LogicError> {
    let data = read.records;
    let none = Records::default();
    let merged = watch.summary.clone().map_or(Value::Null, Value::Object);
    let medicines = Medicines {
        records: data.unwrap_or(&none),
        medications: read.medications,
        doses: read.doses,
        watch: &merged,
    };
    let measures = measures::of(watch, data, viewer, ctx);
    let mut log = MedLog::new(medicines, measures.zone(), viewer.zone, ctx);
    log.without(read.passed.map_or(&[][..], |p| p.lines.as_slice()));
    let doses: Vec<Dose> = log
        .doses()
        .iter()
        .map(|d| Dose {
            at: d.at.clone(),
            name: d.name.clone(),
            status: d.status.clone(),
            note: d.note.clone(),
            from: d.from.clone(),
            key: d.key.clone(),
        })
        .collect();
    let sentence = |key: Option<&str>, of: &[&Dose]| {
        let statuses: Vec<&str> = of.iter().map(|d| d.status.as_str()).collect();
        log.said(key, &statuses, keep)
    };
    let measures = measures.with_medlog(Medlog {
        doses: &doses,
        said: &sentence,
    });
    let made = then(&measures)?;
    let passing = Passing {
        lines: log.left_out().to_vec(),
        measures: measures.passed_over(),
        doses: log.passed_over(),
    };
    Ok((made, passing))
}

/// A count of what was passed over
fn counted(n: usize) -> u64 {
    u64::try_from(n).unwrap_or(u64::MAX)
}

/// Whether a setting that lists names holds nothing else
fn names_alone(list: Option<&Value>) -> bool {
    match list {
        None | Some(Value::Null) => true,
        Some(Value::Array(list)) => list.iter().all(|v| matches!(v, Value::Str(_))),
        Some(_) => false,
    }
}

/// How many stored values were passed over on their way into the sections `wants` takes, beside those counted as a
/// section is made
pub(crate) fn passed_over(
    read: Read<'_>,
    rows: &Rows,
    settings: &Settings,
    wants: &dyn Fn(&str) -> bool,
) -> u64 {
    let data = read.records;
    let of = read.passed;
    let mut all = settings.passed_over() + of.map_or(0, |p| p.any);
    // what the records hold and no section takes is looked for in those of an assembly
    all += of.and(data).map_or(0, |r| labs::nameless(&r.labs));
    if wants("medications") || wants("medlog") {
        all += of.map_or(0, |p| p.medications);
    }
    if wants("conditions") {
        all += data.map_or(0, conditions::unnamed);
    }
    if wants("out_of_range") || wants("trends") {
        let key_labs = names_alone(settings.get("overview.keyLabs"));
        all += ranges::unreadable(settings) + usize::from(!key_labs);
    }
    let family = of.filter(|_| wants("family")).map_or(0, |p| p.family);
    // visit prep counts its own items, by who may see each
    let items = rows.unread.iter().filter(|u| u.0 == "visit_prep_items");
    let items = items.fold(0_u64, |sum, u| sum.saturating_add(u.2));
    read.left
        .saturating_add(rows.unread.total().saturating_sub(items))
        .saturating_add(counted(all))
        .saturating_add(family)
}

/// The person's settings, those saved under a lab's old name carried to the name it is charted as
fn settings_of(read: Read<'_>, viewer: &Viewer<'_>) -> Settings {
    carried(viewer.settings.clone(), read.joined)
}

/// The names in the setting at `key`
fn names<'a>(settings: &'a Settings, key: &str) -> Vec<&'a str> {
    let list = items(settings.get(key)).iter();
    list.filter_map(|v| match v {
        Value::Str(s) => Some(s.as_str()),
        _ => None,
    })
    .collect()
}

/// A lab's name as the page shows it
struct Named<'a> {
    nicknames: &'a Value,
    shown: &'a Value,
}

impl Named<'_> {
    fn label(&self, name: &str) -> String {
        chosen(name, self.nicknames, self.shown)
    }
}

fn part<'a>(records: Option<&'a Records>, key: &str) -> Option<&'a Value> {
    records.and_then(|r| r.rest.get(key))
}

// ---------------------------------------------------------------- what is offered

/// What the page offers before building: appointments (each with its identifier), past visits, labs and the key labs,
/// the sections and the conditions. The cycle section is offered last, and only with `cycle`. `rows` are the profile's.
pub fn options(
    records: Assembly<'_>,
    rows: &Rows,
    watched: &Watched,
    cycle: Option<Cycle<'_>>,
    viewer: &Viewer<'_>,
    ctx: &Ctx<'_>,
) -> Result<Options, LogicError> {
    let read = Read::of(records);
    let settings = settings_of(read, viewer);
    let viewer = Viewer {
        settings: &settings,
        ..*viewer
    };
    let now = today(&viewer, ctx).isoformat();
    let data = read.records;
    let series = labs::series(
        data,
        &ranges::Config::read(&Value::Null),
        viewer.zone,
        Some(&now),
    );
    let null = Value::Null;
    let named = Named {
        nicknames: settings.get("labNicknames").unwrap_or(&null),
        shown: part(data, "labNames").unwrap_or(&null),
    };
    let key_labs = labs::picked(&series, &names(&settings, "overview.keyLabs"));
    let (have, passing) = measured(read, &watched.watch, &viewer, ctx, &|_| true, |m| {
        Ok(m.offered())
    })?;
    let ticked: HashSet<&str> = names(&settings, "summary.ticked").into_iter().collect();
    let mut offered: Vec<Value> = Vec::new();
    let section = |id: &str, label: &str| object([("id", said(id)), ("label", said(label))]);
    offered.extend(SECTIONS.map(|(id, label)| Value::Object(section(id, label))));
    for s in measures::SECTIONS.iter().filter(|s| have.contains(&s.id)) {
        let mut one = section(s.id, s.label);
        if !ticked.contains(s.id) {
            one.insert("off", Value::Bool(true));
        }
        offered.push(Value::Object(one));
    }
    if cycle.is_some() {
        offered.push(Value::Object(section(CYCLE_SECTION.0, CYCLE_SECTION.1)));
    }
    let upcoming =
        sections::upcoming(data, &now, viewer.zone)
            .into_iter()
            .map(|(row, mut shown)| {
                shown.insert("ident", said(ident(row)));
                Value::Object(shown)
            });
    let mut listed: Vec<(String, Value)> = series
        .keys()
        .map(|name| {
            let label = named.label(name);
            let one = object([("name", said(&**name)), ("label", said(label.clone()))]);
            (lower(&label), Value::Object(one))
        })
        .collect();
    listed.sort_by(|a, b| a.0.cmp(&b.0));
    let visits = sections::visits(data, &now, viewer.zone)
        .into_iter()
        .take(40);
    let conditions = data.map_or_else(Vec::new, conditions::all);
    let conditions = conditions.iter().filter_map(|c| match c {
        Value::Object(c) => Some(Value::Object(object([
            ("name", c.get("name")?.clone()),
            ("status", c.get("status")?.clone()),
        ]))),
        _ => None,
    });
    let has_records = data.is_some_and(|d| !d.events.is_empty() || !d.labs.is_empty());
    let allergies = data.map_or(0, |d| conditions::allergies(d).passed);
    let others = allergies
        + read.passed.and(read.records).map_or(0, |r| {
            sections::undated_upcoming(r, viewer.zone) + sections::undated_visits(r, viewer.zone)
        })
        + passing.lines.len()
        + usize::from(passing.measures)
        + usize::from(passing.doses)
        + usize::from(watched.lacks())
        + usize::from(cycle.is_some_and(|c| c.0.passed));
    let unread = passed_over(read, rows, &settings, &|_| true).saturating_add(counted(others));
    let mut options = object([
        ("today", said(now.clone())),
        ("upcoming", Value::Array(upcoming.collect())),
        ("visits", Value::Array(visits.map(Value::Object).collect())),
        (
            "labs",
            Value::Array(listed.into_iter().map(|l| l.1).collect()),
        ),
        (
            "keyLabs",
            Value::Array(key_labs.into_iter().map(said).collect()),
        ),
        ("sections", Value::Array(offered)),
        ("conditions", Value::Array(conditions.collect())),
        ("notice", said(NOTICE)),
        ("has_records", Value::Bool(has_records)),
    ]);
    if unread > 0 {
        options.insert("unread", said(NOT_WHOLE));
    }
    Ok(Options(options))
}

// ---------------------------------------------------------------- the summary

fn refused(why: &'static str) -> LogicError {
    LogicError::Refused(Refusal(why))
}

/// The day results and events are "since", and what it is called
fn since(asked: Option<&str>, visits: &[Map], today: Date) -> Result<(String, Value), LogicError> {
    let now = today.isoformat();
    let text = |m: &Map, key: &str| m.get(key).cloned().unwrap_or(Value::Null);
    if let Some(asked) = asked.filter(|s| !s.is_empty()) {
        let day = day_in(&said(asked))
            .filter(|_| first(asked, 10) < now.as_str())
            .ok_or_else(|| refused(BAD_SINCE))?;
        let visit = visits.iter().find(|v| text(v, "date") == said(&*day));
        let label = visit.map_or_else(|| said(""), |v| text(v, "title"));
        return Ok((day, label));
    }
    if let Some(visit) = visits.first() {
        return Ok((py_str(&text(visit, "date")), text(visit, "title")));
    }
    let day = Date::from_ordinal(today.ordinal() - DEFAULT_DAYS).ok_or(LogicError::Clock)?;
    Ok((
        day.isoformat(),
        said(format!("the last {DEFAULT_DAYS} days")),
    ))
}

/// The summary as an object, and what of the records it couldn't read. `rows` are the profile's; `watched` is its watch
/// summary ([`watch_of`]). Whether the person may see this profile is the caller's to check, as is `viewer`'s time zone
/// being the person's or else the server's.
pub fn build(
    records: Assembly<'_>,
    rows: &Rows,
    watched: &Watched,
    beside: &Beside<'_>,
    choices: &Choices,
    viewer: &Viewer<'_>,
    ctx: &Ctx<'_>,
) -> Result<Built, LogicError> {
    let read = Read::of(records);
    build_read(read, rows, watched, beside, choices, viewer, ctx)
}

/// [`build`] of records read apart from the rest of what is put together
pub fn build_read(
    read: Read<'_>,
    rows: &Rows,
    watched: &Watched,
    beside: &Beside<'_>,
    choices: &Choices,
    viewer: &Viewer<'_>,
    ctx: &Ctx<'_>,
) -> Result<Built, LogicError> {
    if beside.cycle.is_none() && choices.sections.iter().any(|id| id == CYCLE_SECTION.0) {
        return Err(refused(NOT_HERE));
    }
    let settings = settings_of(read, viewer);
    let viewer = Viewer {
        settings: &settings,
        ..*viewer
    };
    let today = today(&viewer, ctx);
    let now = today.isoformat();
    let zone = viewer.zone;
    let data = read.records;
    let null = Value::Null;
    let named = Named {
        nicknames: settings.get("labNicknames").unwrap_or(&null),
        shown: part(data, "labNames").unwrap_or(&null),
    };
    let series = labs::series(data, &ranges::config(&settings), zone, Some(&now));
    let visits = sections::visits(data, &now, zone);
    let upcoming = sections::upcoming(data, &now, zone);

    // "questions", the old id, is "prep"
    let asked: HashSet<&str> = choices
        .sections
        .iter()
        .map(|id| match id.as_str() {
            "questions" => "prep",
            id => id,
        })
        .collect();
    let all = SECTIONS.iter().map(|s| s.0);
    let all = all.chain(measures::SECTIONS.iter().map(|s| s.id));
    let mut wanted: Vec<&str> = all
        .chain([CYCLE_SECTION.0])
        .filter(|id| asked.contains(id))
        .collect();
    // a condition left out is filtered here, before anything else reads it
    let spaced = |name: &str| casefold(&join_words(name));
    let dropped: HashSet<String> = choices.leave_out.iter().map(|n| spaced(n)).collect();
    let every = match data {
        Some(data) if wanted.contains(&"conditions") => conditions::all(data),
        _ => Vec::new(),
    };
    let kept: Vec<&Value> = every
        .iter()
        .filter(|c| match c {
            Value::Object(c) => {
                let name = c.get("name").map_or_else(String::new, py_str);
                !dropped.contains(&casefold(&name))
            }
            _ => true,
        })
        .collect();
    if !every.is_empty() && kept.is_empty() {
        wanted.retain(|&id| id != "conditions");
        if wanted.is_empty() {
            return Err(refused(ALL_LEFT_OUT));
        }
    }
    if wanted.is_empty() {
        return Err(refused(NO_SECTION));
    }
    let appointment = match choices.appointment {
        None => None,
        Some(n) => Some(
            usize::try_from(n)
                .ok()
                .filter(|&n| n < upcoming.len())
                .ok_or_else(|| refused(NOT_UPCOMING))?,
        ),
    };
    let (since, label) = since(choices.since.as_deref(), &visits, today)?;
    if choices.labs.len() > MAX_PICKED {
        return Err(refused(TOO_MANY_LABS));
    }
    let key_labs = labs::picked(&series, &names(&settings, "overview.keyLabs"));
    let more: Vec<&str> = choices.labs.iter().map(String::as_str).collect();
    let mut trend_names = key_labs.clone();
    let seen: HashSet<&str> = key_labs.iter().copied().collect();
    trend_names.extend(
        labs::picked(&series, &more)
            .into_iter()
            .filter(|n| !seen.contains(n)),
    );
    let words = labs::words(data, zone);
    let mut left = LeftOut {
        watch: watched.lacks(),
        ..LeftOut::default()
    };
    // a family history that couldn't be made leaves its section out, not the others
    let mut family = None;
    if wanted.contains(&"family") {
        match sections::family(data) {
            Ok(rows) => family = Some(rows),
            Err(LogicError::TooMuch(_)) => {
                left.sections.push("family");
                wanted.retain(|&id| id != "family");
            }
            Err(other) => return Err(other),
        }
    }
    let format = settings.text("dates.format");
    let wants = |id: &str| wanted.contains(&id);
    left.values = passed_over(read, rows, &settings, &wants);
    // the appointments are read for their own list, prep's and the one picked; the visits for the day since
    let mut others = 0;
    if wants("appointments") || wants("prep") || appointment.is_some() {
        others += read
            .passed
            .and(read.records)
            .map_or(0, |r| sections::undated_upcoming(r, viewer.zone));
    }
    if choices.since.as_deref().is_none_or(str::is_empty) {
        others += read
            .passed
            .and(read.records)
            .map_or(0, |r| sections::undated_visits(r, viewer.zone));
    }
    let cycle = beside.cycle.filter(|_| wants(CYCLE_SECTION.0));
    others += usize::from(cycle.is_some_and(|c| c.0.passed));
    left.values = left.values.saturating_add(counted(others));

    let mut out = Map::new();
    let profile = rows.profiles.first().map_or("", |p| &*p.name);
    out.insert("profile", said(profile));
    out.insert("prepared", said(now.clone()));
    out.insert("date_format", said(format));
    let chosen_one = appointment.and_then(|n| upcoming.get(n));
    out.insert(
        "for",
        chosen_one.map_or(Value::Null, |u| Value::Object(u.1.clone())),
    );
    out.insert(
        "since",
        Value::Object(object([("date", said(since.clone())), ("label", label)])),
    );
    out.insert(
        "sections",
        Value::Array(wanted.iter().map(|&s| said(s)).collect()),
    );
    out.insert("notice", said(NOTICE));
    let period = |d: &str| since.as_str() < d && d <= now.as_str();
    out.insert("results", labs::counts(&series, &words, &period));
    // how many conditions were left out, never which
    out.insert("left_out_conditions", whole(every.len() - kept.len()));
    if wants("allergies") {
        let (section, passed) = sections::allergies(data);
        left.values = left.values.saturating_add(counted(passed));
        out.insert("allergies", section);
    }
    if wants("conditions") {
        out.insert("conditions", sections::conditions(&kept, every.len()));
    }
    let lab = labs::Period {
        series: &series,
        words: &words,
        named: &|name| named.label(name),
        since: &since,
        now: &now,
        format,
    };
    if wants("out_of_range") || wants("trends") {
        lab.unjudged(&mut out);
    }
    if wants("out_of_range") {
        lab.out_of_range(&key_labs, &mut out)?;
    }
    if wants("trends") {
        lab.trends(&trend_names, &mut out);
    }
    if wants("medications") {
        meds::section(read.medications, today, &mut out);
    }
    if let Some(family) = family {
        out.insert("family", family);
    }
    if wants("appointments") {
        let listed = upcoming.iter().take(10).enumerate().map(|(n, u)| {
            let mut one = u.1.clone();
            one.insert("this", Value::Bool(Some(n) == appointment));
            Value::Object(one)
        });
        out.insert("appointments", Value::Array(listed.collect()));
    }
    if wants("prep") {
        let of = chosen_one.map(|u| ident(u.0));
        let printed = (beside.prep)(of.as_deref())?;
        left.values = left.values.saturating_add(printed.left_out);
        out.insert("prep", printed.rows);
    }
    let measured_ones: Vec<&str> = measures::SECTIONS
        .iter()
        .map(|s| s.id)
        .filter(|id| wants(id))
        .collect();
    if !measured_ones.is_empty() {
        let history = |d: &str| d <= now.as_str();
        let (mut blocks, passing) = measured(read, &watched.watch, &viewer, ctx, &period, |m| {
            m.blocks(
                &measured_ones,
                &period,
                Some(&history),
                Some(measures::SUMMARY_MOST),
            )
        })?;
        left.values = left.values.saturating_add(u64::from(passing.measures));
        // a schedule line says something only in the medication log
        if wants("medlog") {
            let line = |(table, id)| calendar::LeftOut { table, id };
            left.lines = passing.lines.into_iter().map(line).collect();
            left.values = left.values.saturating_add(u64::from(passing.doses));
        }
        // by here everything that a block is made from has been counted
        if left.any() {
            for (_, block) in &mut blocks {
                block.not_all(NOT_ALL);
            }
        }
        let mut held = Map::new();
        for (id, block) in blocks {
            held.insert(id, block.to_value());
        }
        out.insert("measures", Value::Object(held));
    }
    let mut extra = Vec::new();
    if let Some(shown) = cycle {
        let day = |d: &str| fmt_date(d, format);
        let rows = cycle::summary_rows(shown.0, &since, &day);
        extra.push(Value::Object(object([
            ("id", said(CYCLE_SECTION.0)),
            ("label", said(CYCLE_SECTION.1)),
            ("rows", Value::Array(rows)),
        ])));
    }
    out.insert("extra", Value::Array(extra));
    sections::close(&mut out);
    if left.any() {
        unread::say(&mut out);
    }
    Ok(Built {
        summary: Summary(out),
        left_out: left,
    })
}
