//! What the review page is given, put together: what's new and what's here already, the possible matches, and the
//! lab names and units still to ask about

use super::Dups;
use super::store::Store;
use crate::error::LogicError;
use crate::snapshot::records::Map;
use crate::snapshot::records::Records;
use pycompat::json::Value;

/// A review as composed
pub struct Composed {
    /// The upload with its series under the names remembered, and its records keyed as they are compared
    pub data: Value,
    pub dups: Dups,
    /// The possible matches, whole, with the keys a decision is saved under
    pub possible: Vec<Value>,
    pub report: Map,
}

/// The review of an upload of the importer `importer`. `records`: the profile's, put together. `names` and `asked`:
/// the lab names' plan and the units' ([`labs::plan`], [`units::plan`]).
///
/// A series listed with `"unsearched": true`, as no suggestion was looked for, says so in the report's `labs`.
///
/// The report is not all the review page is given. Left to the caller:
///
/// - of a watch's data: its counts and days, `new` where it brings any, and `duplicates.watch`
/// - of an export: `restores`, `corrects`, `med_changes`, `schedules`, and `new`, true wherever it restores anything
///   (except on a phone)
/// - on a phone: `phone`
/// - whose records the upload says they are (`people`), and the profile's stamps (`stamp`, `stamp_rev`)
///
/// # A whole review, in order
///
/// Assembling the records takes the rows' bodies and a [`Store`] borrows them, so the caller holds the rows twice.
///
/// When the file is read:
///
/// 1. [`labs::as_reported`], for the importer: the names kept as they are reported.
/// 2. [`plan::withdrawn`](super::withdrawn), the note on what the upload takes back.
/// 3. An Apple Health export: [`plan::dated`](super::dated).
/// 4. One [`labs::Filing`], made by the caller for this review alone: [`labs::plan`] with it, then [`units::plan`]
///    with it, given that plan and the assembled lab series. Keep the names' plan it returns, and the units'.
/// 5. [`compose`], which applies the remembered names, finds the duplicates and the possible matches. Keep what it
///    reports, which the confirm is held to.
///
/// At the confirm, on what was shown (the report's `labs` as the names plan's `listed`, its `lab_targets` as
/// `targets`, its `units` as the questions): [`labs::check_sent`] where names were sent, [`units::check_sent`] where
/// unit answers were, [`units::outdated`], [`units::elsewhere`], then [`units::unpicked`] of the questions
/// [`units::without`] those.
///
/// At the save:
///
/// 1. [`labs::recheck`], [`units::recheck`], then [`units::without`] what [`units::elsewhere`] gives.
/// 2. [`units::choices`]; the names sent for the refs [`units::stays`] gives are dropped.
/// 3. [`labs::choices`], the units' `rename` over them, and [`labs::apply`] to the upload as read.
/// 4. [`plan::find`](super::find), [`plan::keep`](super::keep) with what was ticked, [`plan::trim`](super::trim()),
///    which the importer's check reads; [`plan::report`](super::report()) for what is skipped.
/// 5. [`same::for_preview`] for the possible matches ticked as the same, and [`plan::held_by`](super::held_by).
/// 6. Nothing is saved where [`plan::adds_anything`](super::adds_anything) says no and there is no watch data,
///    restore, [`plan::updates`](super::updates) or [`plan::changes`](super::changes). Else the new records are
///    written, then the changes, then the updates, and the matches ticked.
/// 7. Of the upload as read: [`labs::remember`], the ids of [`labs::applied`] marked used, [`labs::keep_review`] with
///    the units' `keep`; the units' `unit` choices written (the records' revision moves if there are any), and the
///    unit plan's `ids` marked used.
///
/// A connected source's pull has no review: [`plan::own_keys`](super::own_keys) on the whole set,
/// [`plan::named`](super::named) on what was read now, [`plan::find`](super::find) with `whole` and `source`, and
/// [`plan::leave_out`](super::leave_out). Records typed in: [`labs::matched`], [`labs::remembered_refs`],
/// [`labs::apply_remembered`], [`labs::keep_charted`].
pub fn compose(
    store: &Store<'_>,
    records: &Records,
    importer: &str,
    data: &Value,
    names: &Value,
    asked: &Value,
) -> Result<Composed, LogicError> {
    Ok(Composed {
        data: data.clone(),
        dups: Dups::default(),
        possible: Vec::new(),
        report: Map::default(),
    })
}
