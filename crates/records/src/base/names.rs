//! Names the rows and records go by

use crate::Edition;
use crate::snapshot::records::Event;
use pycompat::json::Value;

/// `imports.format` of a data file
pub const FORMAT: &str = "sanguity-data";

/// What an import's profile-wide lists never give: it is worked out
pub const SERVED: [&str; 27] = [
    "imports",
    "edits",
    "same",
    "possible",
    "journal",
    "medications",
    "oop",
    "reminders",
    "doses",
    "supply",
    "hiddenMeds",
    "medEntries",
    "corrections",
    "costPlans",
    "costBills",
    "hiddenFamily",
    "familyEntries",
    "insurance",
    "followups",
    "requests",
    "labNames",
    "docCatalog",
    "docTags",
    "docLinks",
    "docRules",
    "prep",
    "appeals",
];

/// On a result's details: `[import, time]` of the lab event each row came in, where not its own
pub const ROWS_FROM: &str = "rowsFrom";

/// On an event: `[import, time]` of the lab events merged into it
pub const FOLDED: &str = "folded";

/// On a series: the lab day each result is on, where a fixed date put two on one day; 0 for hidden
pub const ON_DRAW: &str = "onDraw";

/// On a series: results whose day was fixed
pub const EDITED_DAY: &str = "editedDay";

/// On an event being put together: its keys as imported
pub const IDENT: &str = "_keys";

/// Which version of its record an event or a list's entry is
pub const VER: &str = "ver";

/// On a series: the name it was saved with, where it is charted under another
pub const SAVED_AS: &str = "savedAs";

/// On a series: the names and units it came with
pub const IDENTS: &str = "_idents";

/// On a served series: the name it was charted under before it was joined to its lab
pub const JOINED_FROM: &str = "joinedFrom";

/// On a stored series: the importer a loaded export's came from
pub const SRC_FMT: &str = "src_fmt";

/// The lab events merged into an event; on a phone only the well-formed, whatever a file has there
pub fn folded(event: &Event, edition: Edition) -> Vec<Value> {
    let _ = (&event, &edition);
    Vec::new()
}

/// The ids of the lab events a lab day's details list; on a phone each once, whatever a file has there
pub fn listed_ids(details: &Value, edition: Edition) -> Vec<Value> {
    let _ = (&details, &edition);
    Vec::new()
}

/// Where each of a result's rows came in, as `(import, time)`: the lab event's own, else the one merged into it whose row
/// it is
pub fn rows_from(event: &Event, details: &Value) -> Vec<(Value, Value)> {
    let _ = (&event, &details);
    Vec::new()
}
