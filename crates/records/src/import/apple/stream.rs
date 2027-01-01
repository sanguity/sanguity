//! The export.xml read a piece at a time. Of each child of `<HealthData>` only what is read of it is held, until it
//! ends.

use std::cell::Cell;
use std::collections::BTreeMap;
use std::io;

use indexmap::IndexMap;
use pycompat::date::DateTime;
use pycompat::json::{Key, Object, Value};
use pycompat::repr::repr;

use super::AppleRefusal;
use super::days::{MAX_SPAN_DAYS, Quantity, Totals, instant, metrics, object, split_days, when};
use super::sleep::{Sleep, Stage};
use super::spoken::{NOT_READ, not_read};
use super::vitals::{Vitals, fahrenheit, number};
use super::workouts::{Workouts, heart, length};
use crate::import::shared::{CANT_BE_ADDED, Left, LeftOut, Names, not_finite_left_out};
use crate::import::{Ask, Budget, Notes, Open, Refusal, Stop, Warning};
use crate::labs::row::block;
use crate::read::xml::{Attrs, Doctype, Event, Reader, Rules, XmlError};
use crate::watch::{ecg, glucose};

const ENTITY: &[u8] = b"<!ENTITY";
const SLEEP: &str = "HKCategoryTypeIdentifierSleepAnalysis";
const PRESSURE: &str = "HKCorrelationTypeIdentifierBloodPressure";
const SYSTOLIC: &str = "HKQuantityTypeIdentifierBloodPressureSystolic";
const DIASTOLIC: &str = "HKQuantityTypeIdentifierBloodPressureDiastolic";
const HEART: &str = "HKQuantityTypeIdentifierHeartRate";
const GLUCOSE: &str = "HKQuantityTypeIdentifierBloodGlucose";
const TEMPERATURE: &str = "HKQuantityTypeIdentifierBodyTemperature";
const HEIGHT: &str = "HKQuantityTypeIdentifierHeight";
const CYCLE: [&str; 4] = [
    "HKCategoryTypeIdentifierMenstrualFlow",
    "HKCategoryTypeIdentifierOvulationTestResult",
    "HKCategoryTypeIdentifierCervicalMucusQuality",
    "HKCategoryTypeIdentifierIntermenstrualBleeding",
];
/// Why the bytes stopped coming
#[derive(Clone, Copy, PartialEq, Eq)]
pub(super) enum Broke {
    Entity,
    Unreadable,
}

/// The file's bytes, stopping where they declare an entity: a literal `<!ENTITY` can stand only in a DOCTYPE, a
/// comment or CDATA, and Apple writes none
pub(super) struct Guarded<'a> {
    inner: Box<dyn io::Read + 'a>,
    /// The last bytes before these, as many as could begin the word
    tail: Vec<u8>,
    broke: &'a Cell<Option<Broke>>,
}

impl<'a> Guarded<'a> {
    pub(super) fn new(
        inner: Box<dyn io::Read + 'a>,
        broke: &'a Cell<Option<Broke>>,
    ) -> Guarded<'a> {
        Guarded {
            inner,
            tail: Vec::new(),
            broke,
        }
    }
}

/// Looks for the word by its `!`, which is rare
fn declares(bytes: &[u8]) -> bool {
    bytes
        .iter()
        .enumerate()
        .filter(|&(_, &b)| b == b'!')
        .any(|(at, _)| {
            at.checked_sub(1)
                .and_then(|from| bytes.get(from..))
                .is_some_and(|rest| rest.starts_with(ENTITY))
        })
}

impl io::Read for Guarded<'_> {
    fn read(&mut self, buf: &mut [u8]) -> io::Result<usize> {
        let stop = |broke, cell: &Cell<Option<Broke>>| {
            cell.set(Some(broke));
            Err(io::Error::other("stopped"))
        };
        let n = match self.inner.read(buf) {
            Ok(n) => n,
            Err(e) if e.kind() == io::ErrorKind::Interrupted => return Err(e),
            Err(_) => return stop(Broke::Unreadable, self.broke),
        };
        let read = buf.get(..n).unwrap_or_default();
        let keep = ENTITY.len() - 1;
        // the word across the two, then within these
        self.tail
            .extend_from_slice(read.get(..keep.min(n)).unwrap_or_default());
        if declares(&self.tail) || declares(read) {
            return stop(Broke::Entity, self.broke);
        }
        if n >= keep {
            self.tail.clear();
            self.tail
                .extend_from_slice(read.get(n - keep..).unwrap_or_default());
        } else {
            let over = self.tail.len().saturating_sub(keep);
            self.tail.drain(..over);
        }
        Ok(n)
    }
}

/// A buffer grown past this is let go of
const KEPT_ROOM: usize = 64 * 1024;

/// An attribute's value, in a buffer that is used again
#[derive(Default)]
struct Said {
    there: bool,
    text: String,
}

impl Said {
    /// Forgets the value, and the room a long one took
    fn clear(&mut self) {
        self.there = false;
        if self.text.capacity() > KEPT_ROOM {
            self.text = String::new();
        }
    }

    fn set(&mut self, value: &str) {
        self.there = true;
        self.text.clear();
        self.text.push_str(value);
    }

    fn get(&self) -> Option<&str> {
        self.there.then_some(self.text.as_str())
    }

    fn or_empty(&self) -> &str {
        self.get().unwrap_or_default()
    }
}

#[derive(Clone, Copy, Default, PartialEq, Eq)]
enum Tag {
    Record,
    Workout,
    Correlation,
    Me,
    ExportDate,
    #[default]
    Other,
}

/// What is read of one child of the root
#[derive(Default)]
struct Child {
    tag: Tag,
    kind: Said,
    value: Said,
    unit: Said,
    start: Said,
    end: Said,
    source: Said,
    activity: Said,
    duration: Said,
    duration_unit: Said,
    born: Said,
    /// The first time zone its metadata names
    zone: Said,
    /// A workout's heart rate, by its first statistics of it
    heart: Option<(Object, u64)>,
    /// A correlation's first systolic, diastolic and heart rate records
    pair: [Option<Option<f64>>; 3],
    /// A cycle record's row
    row: Option<Object>,
}

impl Child {
    /// The memory of the values kept
    fn held(&self) -> usize {
        [
            &self.kind,
            &self.value,
            &self.unit,
            &self.start,
            &self.end,
            &self.source,
            &self.activity,
            &self.duration,
            &self.duration_unit,
            &self.born,
            &self.zone,
        ]
        .iter()
        .map(|said| said.text.capacity())
        .sum()
    }

    fn begin(&mut self, tag: Tag, attrs: Attrs<'_>) {
        self.tag = tag;
        for said in [
            &mut self.kind,
            &mut self.value,
            &mut self.unit,
            &mut self.start,
            &mut self.end,
            &mut self.source,
            &mut self.activity,
            &mut self.duration,
            &mut self.duration_unit,
            &mut self.born,
            &mut self.zone,
        ] {
            said.clear();
        }
        (self.heart, self.pair, self.row) = (None, [None; 3], None);
        for (name, value) in attrs.iter() {
            if name.ns().is_some() {
                continue;
            }
            let said = match name.local() {
                "type" => &mut self.kind,
                "value" => &mut self.value,
                "unit" => &mut self.unit,
                "startDate" => &mut self.start,
                "endDate" => &mut self.end,
                "sourceName" => &mut self.source,
                "workoutActivityType" => &mut self.activity,
                "duration" => &mut self.duration,
                "durationUnit" => &mut self.duration_unit,
                "HKCharacteristicTypeIdentifierDateOfBirth" => &mut self.born,
                _ => continue,
            };
            said.set(value);
        }
    }

    /// An element inside the child
    fn inside(&mut self, tag: &str, attrs: Attrs<'_>, b: &mut Budget) -> Result<(), Stop> {
        match tag {
            "MetadataEntry" => {
                let (key, value) = (attrs.get("key"), attrs.get("value"));
                if !self.zone.there
                    && key == Some("HKTimeZone")
                    && let Some(value) = value.filter(|v| !v.is_empty())
                {
                    self.zone.set(value);
                }
                if let (Some(row), Some(key)) = (&mut self.row, key)
                    && !row.contains_key(key)
                {
                    b.hold(
                        2 * (block(key.len()) + block(value.map_or(0, str::len)))
                            + 2 * size_of::<(Key, Value)>(),
                    )?;
                    let value = value.map_or(Value::Null, |v| Value::Str(v.to_owned()));
                    row.insert(Key::from(key.to_owned()), value);
                }
            }
            "WorkoutStatistics"
                if self.tag == Tag::Workout
                    && self.heart.is_none()
                    && attrs.get("type") == Some(HEART)
                    && attrs.get("unit").is_none_or(|unit| unit == "count/min") =>
            {
                self.heart = Some(heart(attrs.get("average"), attrs.get("maximum")));
            }
            "Record" if self.tag == Tag::Correlation => {
                let which = match attrs.get("type") {
                    Some(SYSTOLIC) => 0,
                    Some(DIASTOLIC) => 1,
                    Some(HEART) => 2,
                    _ => return Ok(()),
                };
                if let Some(slot @ None) = self.pair.get_mut(which) {
                    *slot = Some(number(attrs.get("value")));
                }
            }
            _ => {}
        }
        Ok(())
    }
}

/// What the export's records add up to
#[derive(Default)]
pub(super) struct Aggregates {
    /// Cycle records are read too
    reads_cycle: bool,
    pub exported: Option<DateTime>,
    pub born: String,
    /// The longest birth date counted
    born_counted: usize,
    totals: Totals,
    sleep: Sleep,
    workouts: Workouts,
    /// The zone of the latest record that names one, with its end
    zone: Option<(i64, String)>,
    bad_units: BTreeMap<(String, Option<String>), u64>,
    bad_dates: u64,
    long_spans: u64,
    not_finite: u64,
    /// Irregular rhythm notifications, by key
    pub rhythm: IndexMap<String, Value>,
    vitals: Vitals,
    glucose_skipped: u64,
    not_read: [usize; NOT_READ.len()],
}

fn times(child: &Child) -> Option<(DateTime, DateTime)> {
    Some((
        child.start.get().and_then(when)?,
        child.end.get().and_then(when)?,
    ))
}

impl Aggregates {
    fn note_zone(&mut self, child: &Child, end: &DateTime, b: &mut Budget) -> Result<(), Stop> {
        let at = instant(end);
        if let Some(name) = child.zone.get()
            && self.zone.as_ref().is_none_or(|(before, _)| at >= *before)
        {
            let held = self.zone.as_ref().map_or(0, |(_, name)| name.len());
            if name.len() > held || self.zone.is_none() {
                b.hold(2 * block(name.len()))?;
            }
            self.zone = Some((at, name.to_owned()));
        }
        Ok(())
    }

    fn bad_unit(&mut self, child: &Child, b: &mut Budget) -> Result<(), Stop> {
        let key = (
            child.kind.or_empty().to_owned(),
            child.unit.get().map(str::to_owned),
        );
        if !self.bad_units.contains_key(&key) {
            // kept, and quoted in a note of at most some bytes for each of its own
            let unit = key.1.as_ref().map_or(0, String::len);
            b.hold(400 + 12 * block(unit))?;
        }
        *self.bad_units.entry(key).or_insert(0) += 1;
        Ok(())
    }

    fn record(&mut self, child: &mut Child, b: &mut Budget) -> Result<(), Stop> {
        let kind = child.kind.or_empty();
        if kind == SLEEP {
            return self.asleep(child, b);
        }
        if kind == ecg::IRREGULAR {
            let get = |name: &str| match name {
                "startDate" => child.start.get(),
                "endDate" => child.end.get(),
                "type" => child.kind.get(),
                "sourceName" => child.source.get(),
                _ => None,
            };
            if let Some(event @ Value::Object(fields)) = &ecg::from_record(get, when)
                && let Some(Value::Str(key)) = fields.get("key")
            {
                if !self.rhythm.contains_key(key) {
                    // its device is at most 200 characters
                    b.hold(2500)?;
                }
                self.rhythm.insert(key.clone(), event.clone());
            }
            return Ok(());
        }
        let Some(q) = Quantity::of(kind) else {
            return self.other(child, b);
        };
        let Some((start, end)) = times(child) else {
            self.bad_dates += 1;
            return Ok(());
        };
        let factor = child.unit.get().and_then(|unit| q.factor(unit));
        let Some(value) = child.value.get().and_then(pycompat::number::parse_float) else {
            return Ok(());
        };
        let Some(factor) = factor else {
            return self.bad_unit(child, b);
        };
        let value = value * factor;
        if !value.is_finite() {
            self.not_finite += 1;
            return Ok(());
        }
        if !q.summed() {
            return self.totals.add_reading(q, start.date.ordinal(), value, b);
        }
        if instant(&end) - instant(&start) > MAX_SPAN_DAYS * 86_400_000_000 {
            self.long_spans += 1;
            return Ok(());
        }
        for (day, share) in split_days(&start, &end) {
            self.totals
                .add_sum(q, day, child.source.or_empty(), value * share, b)?;
        }
        Ok(())
    }

    /// A record that is no metric's
    fn other(&mut self, child: &mut Child, b: &mut Budget) -> Result<(), Stop> {
        let kind = child.kind.or_empty();
        let start = child.start.get().and_then(when);
        let source = child.source.or_empty();
        let value = number(child.value.get());
        match kind {
            SYSTOLIC | DIASTOLIC => {
                if let (Some(t), Some(v)) = (start, value) {
                    let which = usize::from(kind == DIASTOLIC);
                    self.vitals.part(&t, source, which, v, b)?;
                }
            }
            TEMPERATURE => {
                let scale = fahrenheit(child.unit.get());
                match (start, value, scale) {
                    (None, _, _) => self.bad_dates += 1,
                    (Some(_), None, _) => {}
                    (Some(_), Some(_), None) => self.bad_unit(child, b)?,
                    (Some(t), Some(v), Some(scale)) => {
                        let celsius = if scale {
                            pycompat::number::round_to((v - 32.0) * 5.0 / 9.0, 2)
                        } else {
                            v
                        };
                        if celsius.is_finite() {
                            self.vitals.temperature(&t, source, celsius, b)?;
                        } else {
                            self.not_finite += 1;
                        }
                    }
                }
            }
            GLUCOSE => {
                let mgdl = child
                    .value
                    .get()
                    .and_then(pycompat::number::parse_float)
                    .and_then(|v| glucose::to_mgdl(v, child.unit.or_empty()));
                match (start, mgdl) {
                    (Some(t), Some(v)) => self.vitals.glucose(&t, source, v, b)?,
                    _ => self.glucose_skipped += 1,
                }
            }
            HEIGHT => {
                if let (Some(t), Some(v)) = (start, value) {
                    self.vitals
                        .height(&t, source, child.unit.or_empty(), v, b)?;
                }
            }
            _ if CYCLE.contains(&kind) => {
                // off, no row was made: nothing of it is kept
                if let Some(row) = child.row.take() {
                    self.vitals.cycle(kind, row, b)?;
                }
            }
            _ => {
                if let Some(n) = not_read(kind).and_then(|at| self.not_read.get_mut(at)) {
                    *n += 1;
                }
            }
        }
        Ok(())
    }

    fn asleep(&mut self, child: &Child, b: &mut Budget) -> Result<(), Stop> {
        let stage = child.value.get().and_then(Stage::of);
        let Some((start, end)) = times(child) else {
            self.bad_dates += 1;
            return Ok(());
        };
        self.note_zone(child, &end, b)?;
        if let Some(stage) = stage
            && instant(&end) > instant(&start)
        {
            self.sleep
                .add(child.source.or_empty(), &start, &end, stage, b)?;
        }
        Ok(())
    }

    fn workout(&mut self, child: &mut Child, b: &mut Budget) -> Result<(), Stop> {
        let Some((start, end)) = times(child) else {
            self.bad_dates += 1;
            return Ok(());
        };
        self.note_zone(child, &end, b)?;
        let (seconds, odd) = length(
            child.duration.get(),
            child.duration_unit.get(),
            &start,
            &end,
        );
        self.not_finite += u64::from(odd);
        let heart = child.heart.take().map(|(heart, odd)| {
            self.not_finite += odd;
            heart
        });
        self.workouts
            .add(child.activity.or_empty(), &start, &end, seconds, heart, b)
    }

    /// A home blood pressure
    fn correlation(&mut self, child: &Child, b: &mut Budget) -> Result<(), Stop> {
        if child.kind.get() != Some(PRESSURE) {
            return Ok(());
        }
        let [systolic, diastolic, pulse] = child.pair.map(Option::flatten);
        match (child.start.get().and_then(when), systolic, diastolic) {
            (None, _, _) => self.bad_dates += 1,
            (Some(t), Some(systolic), Some(diastolic)) => {
                let source = child.source.or_empty();
                self.vitals
                    .pressure(&t, source, systolic, diastolic, pulse, b)?;
            }
            _ => {}
        }
        Ok(())
    }

    fn take(&mut self, child: &mut Child, b: &mut Budget) -> Result<(), Stop> {
        match child.tag {
            Tag::Record => self.record(child, b),
            Tag::Workout => self.workout(child, b),
            Tag::Correlation => self.correlation(child, b),
            Tag::Me => {
                let len = child.born.or_empty().len();
                b.hold(2 * (block(len.max(self.born_counted)) - block(self.born_counted)))?;
                self.born_counted = self.born_counted.max(len);
                child.born.or_empty().clone_into(&mut self.born);
                Ok(())
            }
            Tag::ExportDate => {
                self.exported = child.value.get().and_then(when);
                Ok(())
            }
            Tag::Other => Ok(()),
        }
    }

    fn skipped(n: u64, said: impl Fn(&str) -> String) -> Option<Warning> {
        (n > 0).then(|| Warning::Plain(said(if n == 1 { "" } else { "s" })))
    }

    fn warnings(&self, a: &Ask, b: &mut Budget) -> Result<Vec<Warning>, Stop> {
        let mut out = Vec::new();
        for ((kind, unit), &n) in &self.bad_units {
            let kind = kind
                .strip_prefix("HKQuantityTypeIdentifier")
                .unwrap_or(kind);
            let unit = unit.as_deref().map_or_else(|| "None".to_owned(), repr);
            b.hold(block(unit.len() + kind.len() + 128))?;
            out.extend(Self::skipped(n, |s| {
                format!("Skipped {n} {kind} record{s} in a unit it can't convert ({unit}).")
            }));
        }
        let n = self.bad_dates;
        out.extend(Self::skipped(n, |s| {
            format!("Skipped {n} record{s} with a date it couldn't read.")
        }));
        let n = self.long_spans;
        out.extend(Self::skipped(n, |s| {
            format!(
                "Skipped {n} step, distance or active energy record{s} spanning more than {MAX_SPAN_DAYS} days, \
                 too long to be one total."
            )
        }));
        if self.not_finite > 0 {
            let n = u32::try_from(self.not_finite).unwrap_or(u32::MAX);
            out.push(not_finite_left_out(n));
        }
        let n = self.glucose_skipped;
        out.extend(Self::skipped(n, |s| {
            format!(
                "Skipped {n} blood glucose record{s} not in mg/dL or mmol/L, not a reading a meter or sensor could \
                 give, or with a date it couldn't read."
            )
        }));
        // a server says nothing of what it never reads
        let mut left = LeftOut::default();
        for (&(one, many), &n) in NOT_READ.iter().zip(&self.not_read) {
            if n == 0 {
                continue;
            }
            let (one, many) = (
                format!("{one} isn't read by this version"),
                format!("{many} aren't read by this version"),
            );
            let kind = Left {
                said: None,
                n,
                one: &one,
                many: &many,
                so: CANT_BE_ADDED,
                names: Names::None,
            };
            left.add(a.edition, &mut out, kind, b)?;
        }
        // no file is named, so none is told of
        left.say(&mut out, &mut Notes::default(), b)?;
        Ok(out)
    }

    /// The watch summary, with the warnings
    pub(super) fn summary(self, a: &Ask, b: &mut Budget) -> Result<(Object, Vec<Warning>), Stop> {
        let warnings = self.warnings(a, b)?;
        let mut points = self.totals.points();
        self.sleep.points(&mut points);
        let mut all = metrics(points);
        let (more, lists) = self.vitals.summary();
        all.extend(more);
        let now = a.now.to_utc().unwrap_or(a.now).without_micros();
        let zone = self.zone.map(|(_, name)| name).unwrap_or_else(|| {
            self.exported
                .map_or_else(|| "UTC".to_owned(), |t| utc_offset(&t))
        });
        let exported = self
            .exported
            .map_or(Value::Null, |t| Value::Str(t.isoformat()));
        let mut watch = object([
            ("updated", Value::Str(now.isoformat())),
            ("tz", Value::Str(zone)),
            ("last_payload", exported),
            ("source", Value::Str("apple-health".to_owned())),
            ("metrics", Value::Array(all)),
            ("exercise", Value::Array(self.workouts.list())),
        ]);
        for (name, list) in lists {
            watch.insert(Key::from(name.to_owned()), list);
        }
        Ok((watch, warnings))
    }
}

/// `t.strftime("UTC%z")`
fn utc_offset(t: &DateTime) -> String {
    let said = t.isoformat();
    let at = said.rfind(['+', '-']).unwrap_or(said.len());
    let offset = said.get(at..).unwrap_or_default();
    format!("UTC{}", offset.replace(':', ""))
}

pub(super) fn refuse(why: AppleRefusal) -> Stop {
    Refusal::Apple(why).into()
}

pub(super) fn stopped(e: XmlError, broke: Option<Broke>) -> Stop {
    match (broke, e) {
        (Some(Broke::Entity), _) => refuse(AppleRefusal::Entities),
        (Some(Broke::Unreadable), _) | (None, XmlError::Io) => Stop::Unreadable,
        (None, XmlError::Declared) => refuse(AppleRefusal::Entities),
        (None, XmlError::Broken { .. }) => refuse(AppleRefusal::NotWellFormed {
            words: e.words().unwrap_or_default(),
        }),
        (None, XmlError::Encoding | XmlError::MultiByte) => refuse(AppleRefusal::OtherEncoding),
        (None, XmlError::TooDeep) => refuse(AppleRefusal::TooDeep),
        (None, XmlError::TooMany) => refuse(AppleRefusal::TooLong),
        (None, XmlError::TooLarge | XmlError::OverLimit) => Refusal::OverLimit.into(),
    }
}

/// Reads an export.xml through, adding up what its records say
pub(super) fn read(file: &dyn Open, a: &Ask, b: &mut Budget) -> Result<Aggregates, Stop> {
    let broke = Cell::new(None);
    let guarded = Guarded::new(file.open().map_err(|_| Stop::Unreadable)?, &broke);
    let rules = Rules::new(Doctype::SubsetWithoutEntities, b.limits().xml);
    let mut reader = Reader::new(guarded, rules);
    let mut all = Aggregates {
        reads_cycle: a.cycle,
        ..Aggregates::default()
    };
    let mut child = Child::default();
    let mut depth = 0_u32;
    // what the reader and the values kept of an element hold
    let mut reading = 0;
    loop {
        let now = reader.held() + child.held();
        if now > reading {
            b.hold(now - reading)?;
        } else {
            b.release(reading - now);
        }
        reading = now;
        let event = reader.next().map_err(|e| stopped(e, broke.get()))?;
        match event {
            None => {
                b.release(reading);
                return Ok(all);
            }
            Some(Event::Text { .. }) => {}
            Some(Event::Start { name, attrs, .. }) => {
                depth = depth.saturating_add(1);
                let tag = match name.ns() {
                    None => name.local(),
                    Some(_) => "",
                };
                match depth {
                    1 if tag != "HealthData" => return Err(refuse(AppleRefusal::NotHealthData)),
                    1 => {}
                    2 => {
                        let tag = match tag {
                            "Record" => Tag::Record,
                            "Workout" => Tag::Workout,
                            "Correlation" => Tag::Correlation,
                            "Me" => Tag::Me,
                            "ExportDate" => Tag::ExportDate,
                            _ => Tag::Other,
                        };
                        child.begin(tag, attrs);
                        if all.reads_cycle
                            && tag == Tag::Record
                            && CYCLE.contains(&child.kind.or_empty())
                        {
                            child.row = Some(row(&child, b)?);
                        }
                    }
                    _ => child.inside(tag, attrs, b)?,
                }
            }
            Some(Event::End { .. }) => {
                if depth == 2 {
                    all.take(&mut child, b)?;
                }
                depth = depth.saturating_sub(1);
            }
        }
    }
}

/// A cycle record's row, as Health Auto Export sends one
fn row(child: &Child, b: &mut Budget) -> Result<Object, Stop> {
    let said = |s: &Said| s.get().map_or(Value::Null, |v| Value::Str(v.to_owned()));
    b.hold(2 * (block(child.start.or_empty().len()) + block(child.value.or_empty().len())))?;
    // in its record's source and id, and in the list made of them
    b.hold(3 * block(child.source.or_empty().len()))?;
    Ok(object([
        ("date", said(&child.start)),
        ("value", said(&child.value)),
        ("source", Value::Str(child.source.or_empty().to_owned())),
    ]))
}
