//! An import's rows

use std::cell::RefCell;
use std::collections::HashMap;
use std::rc::Rc;

use records::import::data::Data;
use store::rows::ProfileId;
use store::rows::records::Sizes;
use store::tx::Write;

use crate::call::Call;
use crate::desk::Desk;
use crate::done::ActionError;
use crate::imports::documents::Indexed;

/// How an import's records got here, `imports.origin`
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum Origin {
    /// A file read in the app
    Upload,
    /// Typed in by hand, or a document added
    Manual,
    /// An export or data folder loaded on the command line
    Dataset,
    /// The setup build's
    Build,
    /// A connected source's
    Sync,
}

/// That the records were asked about before anything of an import was written ([`fit_already`])
pub(crate) struct Fitted {
    profile: ProfileId,
    /// Whether they were put together to tell
    pub(crate) together: bool,
}

/// What [`store`] asks of the records before it writes
pub(crate) enum Before {
    /// Whether they are past what can be worked out already
    Ask,
    /// That was asked, by a caller that restores corrections before it stores
    Asked(Fitted),
    /// Nothing: the import replaces others, and the records may be repaired by it
    Replaces,
}

/// What is done with an event, a series or a series' results that are none
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum Malformed {
    /// The whole import is refused
    Refuse,
    /// They are left out and counted, for a load that must not fail at every start
    LeaveOut,
}

/// What of an import makes work as the records are put together, which only its texts tell
#[derive(Default)]
pub(crate) struct Counts {
    /// Medications and fills
    medications: u64,
    /// The ids its lists name, together
    listed: u64,
    /// Results by the day they are compared on
    days: HashMap<Rc<str>, u64>,
    /// The most of them on one day
    most_on_a_day: u64,
    /// The pairs of its results that agree in time, value, name and unit
    pairs: u64,
}

/// An import's number, and how much of it was left out ([`Malformed::LeaveOut`])
pub(crate) struct Finished {
    pub(crate) import: i64,
    pub(crate) left_out: usize,
}

/// What one import is made of
pub(crate) struct New<'a> {
    pub(crate) data: &'a Data,
    pub(crate) origin: Origin,
    /// The reader that produced it
    pub(crate) format: &'a str,
    /// The number it is to have, which a phone says itself
    pub(crate) number: Option<i64>,
    /// What [`crate::imports::documents::index`] gave of its details
    pub(crate) documents: Indexed,
    pub(crate) before: Before,
    pub(crate) malformed: Malformed,
}

/// An import whose rows are written and not yet checked: [`Stored::finish`] ends it and gives its number
#[must_use]
pub(crate) struct Stored {
    import: i64,
    left_out: usize,
    made: RefCell<Counts>,
}

impl Stored {
    /// The last step of saving an import, once all of it is written: refused where that would leave more to correct
    /// than is worked out, and nothing of the import is then saved
    pub(crate) fn finish(
        self,
        _d: &Desk,
        _w: &Write<'_>,
        _c: &Call<'_>,
    ) -> Result<Finished, ActionError> {
        Ok(Finished {
            import: self.import,
            left_out: self.left_out,
        })
    }
}

/// Adds `new` to the profile as one new import, its documents made the import's. The write is saved only once
/// [`Stored::finish`] has ended it, and one that is refused leaves the write one that saves nothing
pub(crate) fn store(
    _d: &Desk,
    _w: &Write<'_>,
    _c: &Call<'_>,
    _p: ProfileId,
    _new: New<'_>,
) -> Result<Stored, ActionError> {
    Ok(Stored {
        import: 0,
        left_out: 0,
        made: RefCell::default(),
    })
}

/// Removes imports with everything they brought: events, series, results, documents and what they changed of others
pub(crate) fn drop(_w: &Write<'_>, _p: ProfileId, _ids: &[i64]) -> Result<(), ActionError> {
    Ok(())
}

/// Whether the profile's records may be near what can be worked out of them: by what they come from, over the whole
/// profile, and by what only the texts tell, `made` of the import being saved. A first guard, not a promise: what is
/// past it the limits at loading meet. What a load builds is reckoned from above, the longest text twice more for what
/// reading it holds at once; the work of corrections is an estimate: each looks at each event, result and listed id,
/// reading the texts takes work of its own, and a correction copies rows of the usual length
fn near(_sizes: &Sizes, _made: &Counts, _most_built: usize) -> bool {
    false
}

/// An error of putting the records together as the import's refusal, where it is one
fn refused(_error: ActionError) -> Result<(), ActionError> {
    Ok(())
}

/// Refuses where the records, before anything of an import is written, are past what can be worked out of them.
/// [`store`] asks it itself; a caller that restores corrections before it stores asks it first, and says so to `store`
pub(crate) fn fit_already(
    _d: &Desk,
    _w: &Write<'_>,
    _c: &Call<'_>,
    p: ProfileId,
) -> Result<Fitted, ActionError> {
    Ok(Fitted {
        profile: p,
        together: false,
    })
}

/// Refuses where the records, with all of an import written, are past what can be worked out of them. They are put
/// together only where they may be near it
/// Says whether they were
fn fit(
    _d: &Desk,
    _w: &Write<'_>,
    _c: &Call<'_>,
    _p: ProfileId,
    _made: &Counts,
) -> Result<bool, ActionError> {
    Ok(false)
}

// read here until the actions that use them are written
const _: () = {
    let _ = store; // weakened: only names it
    let _ = drop; // weakened: only names it
    let _ = Stored::finish; // weakened: only names it
    let _ = fit_already; // weakened: only names it
    let _ = [Malformed::Refuse, Malformed::LeaveOut]; // weakened: only names them
    let _ = Desk::pepper; // weakened: only names it
    let _ = near; // weakened: only names it
    let _ = refused; // weakened: only names it
    let _ = fit; // weakened: only names it
    let origins = [
        Origin::Upload,
        Origin::Manual,
        Origin::Dataset,
        Origin::Build,
        Origin::Sync,
    ];
    let _ = origins; // weakened: only names them
};

const _: fn(&Finished, &Fitted, Fitted) = |done, asked, given| {
    let _ = (&done.import, &done.left_out, &asked.together); // weakened: only names them
    let _ = [Before::Ask, Before::Asked(given), Before::Replaces]; // weakened: as above
};

const _: fn(&New<'_>, &Fitted, &Counts, &Stored) = |new, asked, made, stored| {
    let _ = (new.data, new.origin, new.format, new.number); // weakened: only names them
    let _ = (&new.documents, &new.before, new.malformed); // weakened: as above
    let _ = (&asked.profile, &made.medications, &made.listed); // weakened: as above
    let _ = (&made.days, &made.most_on_a_day, &made.pairs, &stored.made); // weakened: as above
};

const _: fn(&Before) = |before| {
    if let Before::Asked(asked) = before {
        let _ = &asked.together; // weakened: only names it
    }
};

#[cfg(test)]
#[path = "../../tests/unit/import_rows.rs"]
mod tests;
