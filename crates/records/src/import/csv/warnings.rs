//! What a parse says, each kind folded into one sentence. Not yet written.

use crate::import::Warning;

/// What of a row was kept as written, or is to be looked at
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub enum Kept {
    Value,
    Range,
    Text,
    Comma,
}

#[derive(Default)]
pub struct Warnings {
    _said: Vec<Warning>,
}

impl Warnings {
    pub fn new() -> Warnings {
        Warnings::default()
    }

    pub fn add(&mut self, _w: Warning) {}

    /// A row left out, under why
    pub fn row(&mut self, _kind: &str, _at: String) {}

    pub fn kept(&mut self, _part: Kept, _at: String) {}

    pub fn list(self) -> Vec<Warning> {
        Vec::new()
    }
}
