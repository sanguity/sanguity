//! What leaves, as a stream

use std::io;

use records::write::zip::WriteError;
use store::rows::ProfileId;

use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, DocId, later};

/// The boxes ticked for an export, as they were sent
pub struct Ticked {
    pub sent: pycompat::json::Value,
}

/// What an export doesn't hold that it should
#[derive(Debug, Default, PartialEq, Eq)]
pub struct Lacks {}

/// A file ready to be written out; its activity line is written already
pub struct Out {
    name: String,
}

impl Out {
    pub fn name(&self) -> &str {
        &self.name
    }

    pub fn write(self, _to: impl io::Write) -> Result<Lacks, WriteError> {
        Err(WriteError::Broken)
    }
}

pub fn everything(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _with: Ticked,
) -> Result<Out, ActionError> {
    later()
}

pub fn fhir(_d: &Desk, _c: &Call<'_>, _p: ProfileId, _parts: &str) -> Result<Out, ActionError> {
    later()
}

pub fn documents_zip(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _ids: &[DocId],
) -> Result<Out, ActionError> {
    later()
}

pub fn tax_zip(_d: &Desk, _c: &Call<'_>, _p: ProfileId, _year: i32) -> Result<Out, ActionError> {
    later()
}
