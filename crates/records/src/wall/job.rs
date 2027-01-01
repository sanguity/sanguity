//! The job as the parent sends it and the reader takes it: one JSON text

use super::{Job, WallLimits};

/// What of the parent's limits the reader puts on itself or holds its answer to
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(super) struct Held {
    pub memory: u64,
    pub seconds: u64,
    pub answer_bytes: usize,
}

pub(super) fn encode(_job: &Job, _walls: &WallLimits) -> Vec<u8> {
    Vec::new()
}

/// None for a text that isn't a job
pub(super) fn decode(_text: &[u8]) -> Option<(Job, Held)> {
    None
}

#[cfg(test)]
#[path = "../../tests/unit/wall_job.rs"]
mod tests;
