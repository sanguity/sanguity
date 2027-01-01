//! A profile's rows put together into its records

use std::collections::BTreeMap;
use std::fmt;
use std::sync::Arc;

use pycompat::json::Value;

use crate::docs::links::Filed;
use crate::error::LogicError;
use crate::meds::doses::Dose;
use crate::snapshot::ctx::Ctx;
use crate::snapshot::records::Records;
use crate::snapshot::rows::{Bodies, Rows};
use crate::snapshot::unread::Unread;

pub use crate::costs::plans::Rev;

/// The records as they were imported, which an export starts from, or as they are read
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Mode {
    AsImported,
    Shown,
}

/// A part of the records there was too much of to work out: it isn't there, and the rest is
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Part {
    /// What was paid out of pocket, plan years and bills
    Costs,
    FamilyHistory,
    Journal,
}

/// What stays the same while only doses are logged
#[derive(Default)]
pub(crate) struct Parts {
    pub(crate) lab_ids: Vec<Value>,
    pub(crate) filed: Filed,
    pub(crate) typed: BTreeMap<i64, i64>,
    pub(crate) joined: Vec<(String, String)>,
    pub(crate) left: usize,
    pub(crate) unread: Unread,
    pub(crate) left_out: Vec<Part>,
}

/// A profile's records put together. The doses are kept beside them, so that a logged dose doesn't make the rest again.
pub struct Assembled {
    pub(crate) records: Arc<Records>,
    pub(crate) doses: Arc<[Dose]>,
    pub(crate) parts: Arc<Parts>,
}

/// The type's name only: it holds what the records say
impl fmt::Debug for Assembled {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Assembled")
    }
}

impl Assembled {
    /// The records, their "doses" holding only the place: [`Assembled::doses`] has them
    pub fn records(&self) -> &Arc<Records> {
        &self.records
    }

    /// The medication log, oldest first
    pub fn doses(&self) -> &[Dose] {
        &self.doses
    }

    /// For each lab series in the records' order, what it was before units and names were changed
    pub fn lab_ids(&self) -> &[Value] {
        &self.parts.lab_ids
    }

    /// Each document's key and links
    pub fn filed(&self) -> &Filed {
        &self.parts.filed
    }

    /// The imports that are one document typed in alone, each with that record
    pub fn typed_alone(&self) -> &BTreeMap<i64, i64> {
        &self.parts.typed
    }

    /// The names charted no more, each with the lab it is charted as, for settings saved under one
    pub fn joined_names(&self) -> &[(String, String)] {
        &self.parts.joined
    }

    /// How many values were left out for being of another kind than a record holds
    pub fn left(&self) -> usize {
        self.parts.left
    }

    /// The typed fields that held another kind of value
    pub fn unread(&self) -> &Unread {
        &self.parts.unread
    }

    /// The parts that couldn't be worked out
    pub fn left_out(&self) -> &[Part] {
        &self.parts.left_out
    }
}

/// The profile's records, or None where it has none: nothing imported, and no entry of its own that makes records.
/// `bodies` are those taken out of `rows`. `rev` gives a row's version by its table and number. After an error there
/// are no records.
pub fn assemble(
    _bodies: Bodies,
    _rows: &Rows,
    _ctx: &Ctx<'_>,
    _mode: Mode,
    _rev: &Rev<'_>,
) -> Result<Option<Assembled>, LogicError> {
    Ok(None)
}
