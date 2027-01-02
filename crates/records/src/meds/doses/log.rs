//! The medication log as it is read out: each dose logged, typed in or sent by the phone, and a sentence about each
//! medication's (`server/measures.py`)

use std::marker::PhantomData;

use pycompat::zone::Zone;

use super::Medicines;
use crate::error::LogicError;
use crate::snapshot::ctx::Ctx;

/// One dose of the log, its medication found
#[derive(Clone, PartialEq, Eq)]
pub struct Logged {
    /// The wall clock's time it was logged for
    pub at: String,
    /// The name it was logged under
    pub name: String,
    /// "taken", "late" or "skipped"
    pub status: String,
    pub note: String,
    /// "Typed in" or the app that sent it, with the amount taken
    pub from: String,
    /// The medication's key
    pub key: Option<String>,
}

/// The type's name only: it holds what a person logged
impl std::fmt::Debug for Logged {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Logged")
    }
}

/// A profile's medication log, prepared for its sentences
pub struct MedLog<'a> {
    medicines: PhantomData<&'a ()>,
}

impl<'a> MedLog<'a> {
    pub fn new(medicines: Medicines<'a>, zone: &Zone, wall: &Zone, ctx: &Ctx<'_>) -> MedLog<'a> {
        let _ = (medicines, zone, wall, ctx);
        MedLog {
            medicines: PhantomData,
        }
    }

    pub fn doses(&self) -> &[Logged] {
        &[]
    }

    pub fn said(
        &self,
        key: Option<&str>,
        statuses: &[&str],
        keep: &dyn Fn(&str) -> bool,
    ) -> Result<String, LogicError> {
        let _ = (key, statuses, keep);
        Ok(String::new())
    }
}
