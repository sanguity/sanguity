//! Lab results: names, sameness, units and spreadsheet columns

pub mod columns;
pub mod names;
pub mod same;
pub mod units;

use pycompat::json::Value;
use store::rows::ProfileId;
use store::tx::Write;

use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, later};

/// How many were put back, which a load counts as its `corrections`, and how many the profile had already, its `here`
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct Loaded {
    pub added: i64,
    pub here: i64,
}

/// What an export's data.json holds of labs, checked: it reads neither rows nor the pepper
pub struct Brought(());

impl Brought {
    /// Refused whole where one of them can't be loaded, in the words that say which and why
    pub fn read(_data: &Value) -> Result<Brought, ActionError> {
        later()
    }

    /// How many corrections these are
    pub fn count(&self) -> usize {
        0
    }
}

/// Puts back an export's answers, matches, columns and unit choices, in the write that loads it. What the profile has
/// already is left as it is. The load moves the records' revision, and calls [`refile`] once its records are saved
pub fn load_back(
    _d: &Desk,
    _w: &Write<'_>,
    _c: &Call<'_>,
    _p: ProfileId,
    _brought: &Brought,
) -> Result<Loaded, ActionError> {
    later()
}

/// The labs an export had under another test, found among its records once those are saved in the same write
pub fn refile(
    _d: &Desk,
    _w: &Write<'_>,
    _c: &Call<'_>,
    _p: ProfileId,
    _brought: &Brought,
) -> Result<(), ActionError> {
    later()
}
