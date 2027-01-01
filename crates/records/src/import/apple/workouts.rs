//! Workouts, each once whatever export holds it

use pycompat::date::DateTime;
use pycompat::json::{Object, Value};

use crate::import::{Budget, Stop};

/// A heart rate a workout's statistics give, in bpm: "avg" and "max", with how many of the two can't be written
pub(super) fn heart(_average: Option<&str>, _maximum: Option<&str>) -> (Object, u64) {
    (Object::new(), 0)
}

/// How long a workout was, in seconds: what it says, else from its start to its end. The second value says that what it
/// said was no number to keep.
pub(super) fn length(
    _duration: Option<&str>,
    _unit: Option<&str>,
    _start: &DateTime,
    _end: &DateTime,
) -> (f64, bool) {
    (0.0, false)
}

/// The workouts of an export, by their start, end and activity
#[derive(Default)]
pub(super) struct Workouts;

impl Workouts {
    pub(super) fn add(
        &mut self,
        _activity_type: &str,
        _start: &DateTime,
        _end: &DateTime,
        _length: f64,
        _heart: Option<Object>,
        _b: &mut Budget,
    ) -> Result<(), Stop> {
        Ok(())
    }

    pub(super) fn list(self) -> Vec<Value> {
        Vec::new()
    }
}
