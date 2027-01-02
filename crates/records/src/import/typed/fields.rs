//! A typed record's fields as text, and what is read of one: days, numbers and amounts, each problem noted against its
//! field

use std::collections::HashSet;

use pycompat::date::Date;
use pycompat::float_repr;
use pycompat::json::{Value, py_str, truthy, write};
use pycompat::number::{format_fixed, round_to};
use pycompat::re::{Flags, Regex};
use pycompat::repr::repr;
use pycompat::text::{decimal, first, is_space, join_words, lower, strip};

use super::kind::KindOf;
use super::measures::{self, Measure};
use super::{Parts, Record, Uploads, events, money};
use crate::import::claims::amount;
use crate::keys::source::{Field, manual_key};
use crate::labs::dates::{Order, date_order, guessed_date, timestamp};
use crate::labs::number::{DecimalComma, Number, number_text};

/// Characters a field may hold: a line, a note
const SHORT: usize = 300;
const LONG: usize = 4000;
const LONG_FIELDS: [&str; 4] = ["note", "text", "dx", "instructions"];
const DATE_FIELDS: [&str; 6] = ["date", "admit", "discharge", "start", "stop", "since"];
/// Filled in by the page for every record of a kind, so a record with only these is still empty
const DEFAULTS: [&str; 7] = [
    "temp_unit",
    "height_unit",
    "weight_unit",
    "doctype",
    "status",
    "type",
    "glucose_unit",
];
/// A summary's own dates are marked, so the page writes those in the person's format and the rest as typed
const MARK: char = '\0';

/// What a field that is needed is called
fn needed(f: &str) -> String {
    let what = match f {
        "date" => "a date",
        "admit" => "the admission date",
        "discharge" => "the discharge date",
        "start" => "the date it was started",
        "title" => "a title",
        "name" => "a name",
        "drug" => "the drug's name",
        "billed" => "the amount billed",
        "payee" => "who was paid",
        "amount" => "the amount paid",
        "minutes" => "how many minutes",
        "activity" => "the activity",
        "upload" => "a file",
        "provider" => "the provider or a title",
        "vaccine" => "the vaccine's name",
        "sys" => "the systolic pressure (the higher number)",
        "dia" => "the diastolic pressure (the lower number)",
        "glucose" => "the glucose reading",
        "temp" => "the temperature",
        "spo2" => "the oxygen saturation (SpO2)",
        "height" => "the height",
        _ => return format!("a {f}"),
    };
    what.to_owned()
}

/// What a field is called in a sentence about it
pub(super) fn caption(f: &str) -> &str {
    match f {
        "admit_time" => "admission time",
        "discharge_time" => "discharge time",
        "bp" => "blood pressure",
        "hr" => "heart rate",
        "temp" => "temperature",
        "spo2" => "SpO2",
        "resp" => "breathing rate",
        "owe" => "amount you owe",
        "paid" => "amount paid",
        "billed" => "amount billed",
        "amount" => "amount",
        "supply" => "days' supply",
        "stop" => "stop date",
        "since" => "date",
        "start" => "start date",
        "sys" => "systolic pressure",
        "dia" => "diastolic pressure",
        "glucose" => "glucose reading",
        "ded" => "amount toward the deductible",
        _ => f,
    }
}

/// A summary's date, "YYYY-MM-DD" or "YYYY-MM-DD HH:MM", marked
pub(super) fn day_mark(t: &str) -> String {
    format!("{MARK}{t}{MARK}")
}

/// A stored time as a person is shown it: the day alone for noon
pub(super) fn display(t: &str) -> String {
    if t.ends_with("T12:00:00") {
        first(t, 10).to_owned()
    } else {
        first(t, 16).replace('T', " ")
    }
}

pub(super) fn time_mark(t: &str) -> String {
    day_mark(&display(t))
}

/// Those that say something, with " · " between
pub(super) fn join<S: AsRef<str>>(all: &[S]) -> String {
    let said: Vec<&str> = all
        .iter()
        .map(AsRef::as_ref)
        .filter(|s| !s.is_empty())
        .collect();
    said.join(" · ")
}

/// A number as short as it is said: a whole one without a point
pub(super) fn short(x: f64) -> String {
    if x == 0.0 {
        "0".to_owned()
    } else if x.is_finite() && x.fract() == 0.0 {
        format_fixed(x, 0)
    } else {
        float_repr(x)
    }
}

/// `f"{x:,.2f}"` for the places given
pub(super) fn thousands(x: f64, places: u8) -> String {
    let said = format_fixed(x, places);
    let (sign, said) = match said.strip_prefix('-') {
        Some(rest) => ("-", rest),
        None => ("", said.as_str()),
    };
    let (whole, cents) = said.split_at(said.find('.').unwrap_or(said.len()));
    let mut out = sign.to_owned();
    for (at, c) in whole.chars().enumerate() {
        if at > 0 && (whole.len() - at) % 3 == 0 {
            out.push(',');
        }
        out.push(c);
    }
    out.push_str(cents);
    out
}

/// The key of a typed record, from the fields that identify it
pub(super) fn key(fields: &[&str]) -> String {
    let fields: Vec<Field> = fields.iter().map(|f| Field::Text(f)).collect();
    manual_key(&fields)
}

/// A typed record's fields, by name
pub(super) struct Fields(Vec<(&'static str, String)>);

impl Fields {
    /// The text of a field; "" for none
    pub(super) fn get(&self, f: &str) -> &str {
        let found = self.0.iter().find(|(name, _)| *name == f);
        found.map_or("", |(_, value)| value.as_str())
    }
}

/// Fields and their problems, the first of each
#[derive(Default)]
struct Problems(Vec<(&'static str, String)>);

impl Problems {
    fn add(&mut self, f: &'static str, why: impl Into<String>) {
        if !self.has(f) {
            self.0.push((f, why.into()));
        }
    }

    fn has(&self, f: &str) -> bool {
        self.0.iter().any(|(name, _)| *name == f)
    }

    /// Each problem once
    fn said(&self) -> Vec<String> {
        let mut seen = HashSet::new();
        let all = self.0.iter().map(|(_, why)| why);
        all.filter(|why| seen.insert(why.as_str()))
            .cloned()
            .collect()
    }
}

/// One typed record as sent: its kind, the text of each of its fields (unknown ones passed over; trimmed, and on one
/// line except in a note), and what is wrong with them
struct Sent {
    kind: String,
    of: Option<KindOf>,
    v: Fields,
    bad: Problems,
}

fn clean(item: &Value) -> Sent {
    let item = match item {
        Value::Object(map) => Some(map),
        _ => None,
    };
    let kind = item.and_then(|item| item.get("kind")).filter(|k| truthy(k));
    let kind = kind.map_or_else(String::new, |k| strip(&py_str(k)).to_owned());
    let of = item.and_then(|_| KindOf::named(&kind));
    let mut bad = Problems::default();
    let mut v = Vec::new();
    let Some(of) = of else {
        let named = if kind.is_empty() {
            String::new()
        } else {
            format!(" ({})", repr(first(&kind, 40)))
        };
        bad.add(
            "kind",
            format!("isn't a kind of record Sanguity knows{named}"),
        );
        return Sent {
            kind,
            of: None,
            v: Fields(v),
            bad,
        };
    };
    for &f in of.fields() {
        let said = match item.and_then(|item| item.get(f)) {
            None | Some(Value::Null) => String::new(),
            Some(
                value @ (Value::Str(_) | Value::Int(_) | Value::Float(_) | Value::Decimal(..)),
            ) => py_str(value),
            Some(_) => {
                bad.add(f, format!("has a {} that isn't text", caption(f)));
                String::new()
            }
        };
        let said = said.replace(MARK, "");
        let long = LONG_FIELDS.contains(&f);
        let mut said = if long {
            strip(&said.replace("\r\n", "\n")).to_owned()
        } else {
            join_words(&said)
        };
        let most = if long { LONG } else { SHORT };
        if said.chars().count() > most {
            bad.add(
                f,
                format!("has a {} longer than {most} characters", caption(f)),
            );
            said = first(&said, most).to_owned();
        }
        v.push((f, said));
    }
    Sent {
        kind,
        of: Some(of),
        v: Fields(v),
        bad,
    }
}

impl Sent {
    fn is_empty(&self) -> bool {
        self.of.is_some()
            && self
                .v
                .0
                .iter()
                .all(|(f, said)| said.is_empty() || DEFAULTS.contains(f))
    }

    fn dates(&self) -> impl Iterator<Item = &str> {
        let dates = self.v.0.iter().filter(|(f, _)| DATE_FIELDS.contains(f));
        dates
            .map(|(_, said)| said.as_str())
            .filter(|s| !s.is_empty())
    }
}

/// [`Uploads`] with the errors that end the reading taken out
type Files<'a> = dyn FnMut(i64, &str) -> Result<super::Stored, String> + 'a;

/// Reads one typed record: each helper notes a problem against its field and gives none when it can't read it
pub(super) struct Reader<'a, 'u> {
    pub(super) of: KindOf,
    pub(super) v: Fields,
    problems: Problems,
    order: &'a Order,
    guessed: &'a [char],
    pub(super) today: Date,
    uploads: &'a mut Files<'u>,
}

impl Reader<'_, '_> {
    pub(super) fn bad(&mut self, f: &'static str, why: impl Into<String>) {
        self.problems.add(f, why);
    }

    pub(super) fn has(&self, f: &str) -> bool {
        self.problems.has(f)
    }

    /// Whether any field has a problem
    pub(super) fn failed(&self) -> bool {
        !self.problems.0.is_empty()
    }

    /// Each of the fields is there
    pub(super) fn need(&mut self, fields: &[&'static str]) {
        for &f in fields {
            if self.v.get(f).is_empty() {
                self.bad(f, format!("needs {}", needed(f)));
            }
        }
    }

    /// The ISO time of a date field, with its time field; a date that must be there says so where it isn't
    pub(super) fn when(
        &mut self,
        f: &'static str,
        time: Option<&'static str>,
        required: bool,
    ) -> Option<String> {
        let date = self.v.get(f).to_owned();
        let clock = time.map_or("", |tf| self.v.get(tf)).to_owned();
        if date.is_empty() {
            if required {
                self.bad(f, format!("needs {}", needed(f)));
            }
            return None;
        }
        if guessed_date(&date, self.guessed) {
            self.bad(
                f,
                format!("has a date, {date}, that could be day/month or month/day: write it as YYYY-MM-DD"),
            );
            return None;
        }
        let unread = format!("has a date that couldn't be read ({date})");
        if let Some(t) = timestamp(&date, &clock, self.order) {
            let year = first(&t, 4).parse::<i32>();
            if !year.is_ok_and(|y| (1900..=2100).contains(&y)) {
                self.bad(f, unread);
                return None;
            }
            return Some(t);
        }
        match time {
            Some(tf) if !clock.is_empty() && timestamp(&date, "", self.order).is_some() => self
                .bad(
                    tf,
                    format!("has a {} that couldn't be read ({clock})", caption(tf)),
                ),
            _ => self.bad(f, unread),
        }
        None
    }

    /// A number as a spreadsheet cell reads, without the unit typed after it
    pub(super) fn number(
        &mut self,
        f: &'static str,
        what: Option<&str>,
        unit: Option<&str>,
    ) -> Option<Number> {
        let said = self.v.get(f).to_owned();
        if said.is_empty() {
            return None;
        }
        let bare = unit.map_or_else(|| said.clone(), |unit| without_unit(&said, unit));
        let x = number_text(&bare, DecimalComma::No);
        if x.is_none() {
            let what = what.unwrap_or_else(|| caption(f));
            self.bad(f, format!("has a {what} that isn't a number ({said})"));
        }
        x
    }

    /// An amount of money; with `refund`, "-15" or "(15)", money that came back, is one too
    pub(super) fn money(&mut self, f: &'static str, refund: bool) -> Option<f64> {
        let said = self.v.get(f).to_owned();
        if said.is_empty() {
            return None;
        }
        let mut t = strip(&said.replace('$', "").replace("USD", "")).to_owned();
        if refund && let Some(back) = came_back(&t) {
            t = format!("-{}", strip(back));
        }
        let x = if t.contains(|c| c == ',' || is_space(c)) {
            match amount::typed(&t) {
                Ok(x) => x,
                Err(e) => {
                    let what = caption(f);
                    self.bad(f, format!("has an {what} that can't be read ({said}): {e}"));
                    return None;
                }
            }
        } else {
            number_text(&t, DecimalComma::No).map(|n| n.value)
        };
        let what = caption(f);
        let Some(x) = x.filter(|x| refund || *x >= 0.0) else {
            self.bad(f, format!("has an {what} that isn't an amount ({said})"));
            return None;
        };
        if amount::too_much(x) {
            self.bad(
                f,
                format!("has an {what} too large to be one ({said}): at most $1,000,000,000,000"),
            );
            return None;
        }
        Some(round_to(x, 2))
    }

    /// The number, where it is inside what the field's measurement can be
    pub(super) fn plausible(
        &mut self,
        measure: Measure,
        x: Option<Number>,
        what: &str,
    ) -> Option<Number> {
        let (low, high) = measure.plausible_range();
        let x = x?;
        if !(low..=high).contains(&x.value) {
            let said = short(x.value);
            self.bad(
                measure.field(),
                format!("has a {what} that doesn't look right ({said}; expected {low} to {high})"),
            );
            return None;
        }
        Some(x)
    }

    /// The stored file a record's upload and file fields name, and its kind by its bytes
    pub(super) fn file(&mut self) -> Option<super::Stored> {
        let upload = self.v.get("upload").to_owned();
        let file = self.v.get("file").to_owned();
        let number = upload_number(&upload);
        let Some(number) = number.filter(|_| !file.is_empty()) else {
            self.bad("upload", "has a file that wasn't uploaded: choose it again");
            return None;
        };
        if !["pdf", "png", "jpg", "jpeg"].contains(&ext_of(&file).as_str()) {
            self.bad(
                "upload",
                format!("has a file Sanguity can't show ({file}): attach a PDF or a picture (PNG or JPEG)"),
            );
            return None;
        }
        match (self.uploads)(number, &file) {
            Ok(stored) => Some(stored),
            Err(why) => {
                self.bad("upload", why);
                None
            }
        }
    }

    /// The number of the upload named, for a file found in it
    pub(super) fn upload(&self) -> i64 {
        upload_number(self.v.get("upload")).unwrap_or_default()
    }
}

/// An upload's number: 1 to 18 decimal digits of any script
fn upload_number(said: &str) -> Option<i64> {
    if !(1..=18).contains(&said.chars().count()) {
        return None;
    }
    said.chars().try_fold(0_i64, |n, c| {
        n.checked_mul(10)?.checked_add(i64::from(decimal(c)?))
    })
}

/// The kind a file's name says, in lower case
fn ext_of(file: &str) -> String {
    let name = file
        .rsplit('/')
        .next()
        .unwrap_or(file)
        .trim_start_matches('.');
    name.rsplit_once('.')
        .map_or_else(String::new, |(_, ext)| lower(ext))
}

/// What "(15)" or "-15" says came back: the "15"
fn came_back(t: &str) -> Option<&str> {
    if let Some(inside) = t.strip_prefix('(').and_then(|t| t.strip_suffix(')')) {
        return (!inside.contains(['(', ')'])).then_some(inside);
    }
    let rest = t.strip_prefix(['-', '\u{2212}'])?;
    (!rest.contains('-')).then_some(rest)
}

/// The text without the unit at its end, in either case, and the spaces around it
fn without_unit(said: &str, unit: &str) -> String {
    let mut pattern = r"\s*".to_owned();
    for c in unit.chars() {
        if c.is_ascii() && !c.is_ascii_alphanumeric() {
            pattern.push('\\');
        }
        pattern.push(c);
    }
    pattern.push_str(r"\s*$");
    let flags = Flags {
        ignore_case: true,
        ..Flags::default()
    };
    let bare = Regex::new(&pattern, flags).and_then(|p| p.sub("", said, 0));
    bare.unwrap_or_else(|_| said.to_owned())
}

/// What reading a record of a kind gives: what it adds, its summary with the dates marked, and what identifies it
pub(super) type Made = Option<(Parts, String, Value)>;

fn made(r: &mut Reader<'_, '_>) -> Made {
    match r.of {
        KindOf::Visit => events::visit(r),
        KindOf::Stay => events::stay(r),
        KindOf::Procedure | KindOf::Imaging | KindOf::Study => events::study(r),
        KindOf::Med => events::med(r),
        KindOf::Problem => events::problem(r),
        KindOf::Immunization => events::immunization(r),
        KindOf::Upcoming => events::upcoming(r),
        KindOf::Document => events::document(r),
        KindOf::Rx => money::rx(r),
        KindOf::Claim => money::claim(r),
        KindOf::Payment => money::payment(r),
        KindOf::Vitals => measures::vitals(r),
        KindOf::Home => measures::home(r),
        KindOf::HomeBp => measures::home_bp(r),
        KindOf::HomeGlucose => measures::home_glucose(r),
        KindOf::HomeTemp => measures::home_temp(r),
        KindOf::HomeSpo2 => measures::home_spo2(r),
        KindOf::Height => measures::height(r),
        KindOf::Workout => measures::workout(r),
    }
}

fn record(
    n: usize,
    sent: Sent,
    order: &Order,
    guessed: &[char],
    today: Date,
    uploads: &mut Files<'_>,
) -> Record {
    let Sent { kind, of, v, bad } = sent;
    let mut out = Record {
        n,
        kind,
        of,
        problems: bad.said(),
        fields: Vec::new(),
        notes: Vec::new(),
        parts: None,
        ident: None,
        summary_parts: None,
    };
    let Some(of) = of else {
        out.fields = bad.0;
        return out;
    };
    let clean = bad.0.is_empty();
    let mut r = Reader {
        of,
        v,
        problems: bad,
        order,
        guessed,
        today,
        uploads,
    };
    let read = if clean { made(&mut r) } else { None };
    out.problems = r.problems.said();
    out.fields = r.problems.0;
    settle(&mut out, read);
    out
}

/// Gives the record what was read. One that gave nothing and has no problem of its own gets one.
fn settle(out: &mut Record, read: Made) {
    let Some((parts, summary, ident)) = read else {
        if out.problems.is_empty() {
            out.problems.push("couldn't be read".to_owned());
        }
        return;
    };
    out.ident = Some(ident);
    if out.problems.is_empty() {
        out.parts = Some(parts);
        out.summary_parts = Some(summary.split(MARK).map(str::to_owned).collect());
    }
}

/// The records of `items` that say something, each numbered by its place as sent, on the day `today`. The order of
/// day and month is worked out from every date typed among them. One that repeats an earlier one is refused. The
/// error is the first that `uploads` ends the reading with.
pub fn read_items<E>(
    items: &[Value],
    today: Date,
    uploads: &mut Uploads<'_, E>,
) -> Result<Vec<Record>, E> {
    let sent: Vec<(usize, Sent)> = (1..)
        .zip(items.iter().map(clean))
        .filter(|(_, sent)| !sent.is_empty())
        .collect();
    let (order, guessed) = date_order(sent.iter().flat_map(|(_, sent)| sent.dates()));
    let mut seen: Vec<(Value, usize)> = Vec::new();
    let mut out = Vec::with_capacity(sent.len());
    for (n, sent) in sent {
        let mut failed = None;
        let mut files = |upload: i64, name: &str| {
            uploads(upload, name).unwrap_or_else(|error| {
                failed = Some(error);
                Err(String::new())
            })
        };
        let mut record = record(n, sent, &order, &guessed, today, &mut files);
        if let Some(error) = failed {
            return Err(error);
        }
        if record.ok()
            && let Some(ident) = &record.ident
        {
            match seen.iter().find(|(held, _)| held == ident) {
                Some((_, before)) => {
                    record.problems.push(format!("repeats record {before}"));
                    record.parts = None;
                }
                None => seen.push((ident.clone(), n)),
            }
        }
        out.push(record);
    }
    Ok(out)
}

/// A float as Python's `str` writes it, for the fields of a key
pub(super) fn said_float(x: f64) -> String {
    float_repr(x)
}

/// A number as Python's `str` writes it: a whole one as an int
pub(super) fn said_number(x: Number) -> String {
    write(
        &crate::labs::number::value_of(x),
        pycompat::json::Style {
            ascii: true,
            sort_keys: false,
            compact: true,
        },
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_record_that_gives_nothing_and_says_nothing_is_a_problem() {
        let mut record = Record {
            n: 1,
            kind: "visit".to_owned(),
            of: Some(KindOf::Visit),
            problems: Vec::new(),
            fields: Vec::new(),
            notes: Vec::new(),
            parts: None,
            ident: None,
            summary_parts: None,
        };
        settle(&mut record, None);
        assert!(!record.ok());
        assert_eq!(record.problems, ["couldn't be read"]);
    }
}
