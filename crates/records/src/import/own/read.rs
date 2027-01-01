//! What an export holds: where its data file is, which files are the export's, and its photos

use std::marker::PhantomData;

use crate::import::{Budget, Files, Rel, Stop};
use crate::read::photo::Taken;

/// Where an upload's data file is
#[derive(Clone, PartialEq, Eq)]
pub struct Root {
    pub data: Rel,
    /// "" or "x/"
    pub folder: Rel,
}

/// The upload's data file: at the top, or one folder down
pub fn find(_files: &Files) -> Option<Root> {
    None
}

/// The photos an export names, each asked for by its name. The upload's names are gathered once, for all of them.
pub struct Photos<'a>(PhantomData<&'a Files>);

impl<'a> Photos<'a> {
    pub fn of(_files: &'a Files, _b: &mut Budget) -> Result<Photos<'a>, Stop> {
        Ok(Photos(PhantomData))
    }

    /// Gives back what the names took
    pub fn release(self, _b: &mut Budget) {}

    /// The photo `rel`, without its metadata: none where the upload has no such file. `what` is what it is called where
    /// it isn't kept, and `most` the largest photo kept, in bytes. The caller holds the picture it is given.
    pub fn get(
        &self,
        _rel: &str,
        _what: &str,
        _most: u64,
        _b: &mut Budget,
    ) -> Result<Option<Taken>, Stop> {
        Ok(None)
    }
}
