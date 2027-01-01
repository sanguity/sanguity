//! Records requests, as `server/rec_requests.py` lists them

use pycompat::date::Date;
use pycompat::json::Value;

use crate::snapshot::records::Map;
use crate::snapshot::rows::Rows;

/// The day a response is due by the rule picked, and the day with its extension; none where it can't be worked out
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Due {
    pub first: Option<Date>,
    pub extended: Option<Date>,
}

/// The response dates of a request
pub fn due(_body: &Map) -> Due {
    Due {
        first: None,
        extended: None,
    }
}

/// The rule picked, in words; empty where the request names none
pub fn rule_words(_body: &Map) -> String {
    String::new()
}

/// The profile's requests, oldest first, each with its due dates and its import. `rev` gives a row's version.
pub fn listing(_rows: &Rows, _rev: &dyn Fn(i64) -> String) -> Vec<Value> {
    Vec::new()
}

/// The requests as kept, for an export
pub fn kept(_rows: &Rows) -> Vec<Value> {
    Vec::new()
}
