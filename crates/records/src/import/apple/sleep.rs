//! Sleep: the segments of each source, grouped into sessions, and each day's stages from the source that slept best

use pycompat::date::DateTime;

use super::days::Points;
use crate::import::{Budget, Stop};

#[derive(Clone, Copy, PartialEq, Eq)]
pub(super) enum Stage {
    Sleeping,
    Light,
    Deep,
    Rem,
    Awake,
}

impl Stage {
    pub(super) fn of(_value: &str) -> Option<Stage> {
        None
    }
}

/// The segments of an export, by source in the order first seen
#[derive(Default)]
pub(super) struct Sleep;

impl Sleep {
    pub(super) fn add(
        &mut self,
        _source: &str,
        _start: &DateTime,
        _end: &DateTime,
        _stage: Stage,
        _b: &mut Budget,
    ) -> Result<(), Stop> {
        Ok(())
    }

    pub(super) fn points(self, _out: &mut Points) {
    }
}
