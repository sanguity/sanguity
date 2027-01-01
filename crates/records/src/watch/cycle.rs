//! Menstrual cycle records from the phone apps, and what is shown of them: which records are read, what is taken out
//! of an upload ([`strip`]), and what the page is given. Only what was recorded: nothing here adds or guesses a day.
//!
//! No type here writes what it holds with `{:?}`.

use std::fmt;

use pycompat::date::DateTime;
use pycompat::json::Value;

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

    pub fn is_empty(&self) -> bool {
        self.0.is_empty()
    }
}

impl fmt::Debug for Records {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Records")
    }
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
pub fn strip(_payload: &mut Value, _on: bool) -> usize {
    0
}

/// A Health Auto Export cycle metric's records, as the Apple Health importer folds them in; none for a metric of
/// another name. `when` reads a record's date, in its own offset. A row of the same source and time as another has its
/// id.
pub fn from_hae(_name: &str, _rows: &[Value], _when: fn(&str) -> Option<DateTime>) -> Vec<Entry> {
    Vec::new()
}

/// Every record kept, as cycle.json lists them, by day
pub fn records(_entries: &[Entry]) -> Records {
    Records::default()
}

/// What the page is given of the records: `{"spans": [{from, to, logged, flow: [[day, value]], app, source,
/// periods?}], "marks": [{kind, day, value?, detail?, app, source?}]}`
pub fn view(_records: &Records) -> Value {
    Value::Null
}
