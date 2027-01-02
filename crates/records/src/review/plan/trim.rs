//! The upload without what's here already: what saving it would save

use super::Dups;
use pycompat::json::Value;

/// A copy of `data` without the duplicates of `dups`: a result event kept for some of its rows only with those, and a
/// lab day that lost some said for what it holds
pub fn trim(data: &Value, dups: &Dups) -> Value {
    Value::Null
}

/// Whether saving `trimmed` would add any records
pub fn adds_anything(trimmed: &Value) -> bool {
    false
}
