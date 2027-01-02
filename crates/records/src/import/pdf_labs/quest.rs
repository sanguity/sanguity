//! Quest Diagnostics patient reports

use super::layout::{Layout, Line, Patterns, Row};
use crate::import::Stop;

static PATTERNS: Patterns = Patterns {};

pub struct Quest;

impl Layout for Quest {
    fn name(&self) -> &'static str {
        "quest"
    }

    fn label(&self) -> &'static str {
        "Quest Diagnostics"
    }

    fn source(&self) -> &'static str {
        "Quest"
    }

    fn patterns(&self) -> &'static Patterns {
        &PATTERNS
    }

    fn known(&self, _lines: &[Line]) -> Result<bool, Stop> {
        Ok(false)
    }

    fn row<'a>(&self, _cells: &[&'a str]) -> Result<Option<Row<'a>>, Stop> {
        Ok(None)
    }
}
