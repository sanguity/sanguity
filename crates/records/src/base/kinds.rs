//! A value fit to show, and the events as a page lists them

use crate::Edition;
use crate::import::kinds::Kind;
use crate::snapshot::records::{Event, Map};
use pycompat::json::Value;

/// The kinds of event a record may be; the page's others it makes itself
pub const RECORDS: [&str; 17] = [
    "lab",
    "labitem",
    "imaging",
    "study",
    "procedure",
    "immunization",
    "visit",
    "stay",
    "med",
    "document",
    "letter",
    "message",
    "appt_msg",
    "auto_msg",
    "claim",
    "rx",
    "contact",
];

/// The parts of a record a stored value may be
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Part {
    Event,
    Detail,
    Series,
    Point,
    TextPoint,
    Cost,
    Watch,
    Meta,
}

/// A value stored where text goes, as text: a list of texts' words joined, anything else as JSON writes it
pub fn as_text(value: &Value) -> String {
    let _ = (&value,);
    Default::default()
}

/// A stored value as its kind has it read: what the kind allows as it is, the rest left out, or kept as text or a number
/// where that loses nothing. None where nothing of it can be shown.
pub fn shown(kind: Kind, value: Value, edition: Edition) -> Option<Value> {
    let _ = (&kind, &value, &edition);
    None
}

/// A stored value of a part as it is read, the app's own names taken out of it first. `left` counts what was left out.
pub fn read(part: Part, value: Value, edition: Edition, left: &mut usize) -> Option<Value> {
    let _ = (&part, &value, &edition, &left);
    None
}

/// A stored event's body; one that says nothing where it isn't an object
pub fn body_of(value: Value, edition: Edition, left: &mut usize) -> Map {
    let _ = (&value, &edition, &left);
    Default::default()
}

/// An import's profile-wide lists, its costs of no event as `[place, row]` each
pub fn meta_of(value: Value, edition: Edition, left: &mut usize) -> Map {
    let _ = (&value, &edition, &left);
    Default::default()
}

/// An event and its details, in place, as a page can list them
pub fn listable(event: &mut Event, detail: Option<&mut Value>) {
    let _ = (&event, &detail);
}

/// The events as the page lists them: a result only under its lab day
pub fn listed(events: &[Event]) -> Vec<Event> {
    let _ = (&events,);
    Vec::new()
}
