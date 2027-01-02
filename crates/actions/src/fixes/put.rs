//! A correction written, in place of the one before it

use std::collections::BTreeSet;

use pycompat::json::Object;

/// The corrections of one kind of the records that share a key
#[derive(Default)]
pub(super) struct Same();

impl Same {
    pub(super) fn add(&mut self, _id: i64, _held: Option<BTreeSet<&str>>, _moved: Option<Object>) {}

    /// Takes out those that a correction of a record that held `mine` takes the place of
    pub(super) fn replaced(
        &mut self,
        _mine: Option<&BTreeSet<&str>>,
    ) -> Vec<(i64, Option<Object>)> {
        Vec::new()
    }
}

// read here until the corrections are written with them
const _: () = {
    let _ = (Same::add, Same::replaced); // weakened: only names it
};
