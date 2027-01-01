//! ECG recordings

use pycompat::json::Value;

/// One recording's samples, under the key of its event
#[derive(Clone, PartialEq)]
pub struct Wave {
    pub key: String,
}

impl Wave {
    /// As a watch summary's "ecg_waves" holds it
    pub fn to_value(&self) -> Value {
        Value::Null
    }
}
