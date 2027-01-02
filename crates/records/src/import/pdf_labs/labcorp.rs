//! Labcorp patient reports

use super::layout::{Layout, Line, Patterns, Row};
use crate::import::Stop;

static PATTERNS: Patterns = Patterns {};

pub struct Labcorp;

impl Layout for Labcorp {
    fn name(&self) -> &'static str {
        "labcorp"
    }

    fn label(&self) -> &'static str {
        "Labcorp"
    }

    fn source(&self) -> &'static str {
        "Labcorp"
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
