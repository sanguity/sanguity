//! What the review page is given, put together: what's new and what's here already, the possible matches, and the
//! lab names and units still to ask about

use pycompat::json::Value;

use super::report::report;
use super::store::Store;
use super::words::*;
use super::{Dups, find};
use crate::error::LogicError;
use crate::labs::same;
use crate::review::{labs, units};
use crate::snapshot::records::{Map, Records};

/// A review as composed
pub struct Composed {
    /// The upload with its series under the names remembered, and its records keyed as they are compared
    pub data: Value,
    pub dups: Dups,
    /// The possible matches, whole, with the keys a decision is saved under
    pub possible: Vec<Value>,
    pub report: Map,
}

/// Whether every result of the upload's series `i` is here already
fn all_here(data: &Value, dups: &Dups, i: usize) -> bool {
    let Some(s @ Value::Object(_)) = list(get(data, "labs")).get(i) else {
        return false;
    };
    let (points, texts) = (list(get(s, "pts")).len(), list(get(s, "txt")).len());
    let here =
        dups.points.get(&i).map_or(0, |p| p.len()) + dups.updates.get(&i).map_or(0, |u| u.len());
    let texts_here = dups.txt.get(&i).map_or(0, |t| t.len());
    dups.series.contains(&i) || (points + texts > 0 && here >= points && texts_here >= texts)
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
    let auto = match get(names, "auto") {
        Some(Value::Object(auto)) => auto
            .iter()
            .map(|(k, v)| {
                let name = match v {
                    Value::Str(name) => Some(name.clone()),
                    _ => None,
                };
                (k.as_str().to_owned(), name)
            })
            .collect(),
        _ => labs::Picked::new(),
    };
    let mut named = labs::apply(data, &auto);
    let dups = find(store, importer, &mut named, None, None)?;
    let mut out = report(&named, &dups);
    let possible = same::for_preview(records, &named, &dups.matching(), store.ctx)?;
    out.insert("possible", Value::Array(same::public(&possible)));
    // a lab name is asked about only while its series brings something new
    let listed: Vec<Value> = list(get(names, "listed"))
        .iter()
        .filter(|e| {
            let i = match get(e, "ref") {
                Some(Value::Str(r)) => r.get(2..).and_then(|i| i.parse().ok()),
                _ => None,
            };
            !i.is_some_and(|i| all_here(&named, &dups, i))
        })
        .cloned()
        .collect();
    let first = !listed.is_empty() && !store.any_series;
    let targets = match listed.is_empty() {
        true => Value::Array(Vec::new()),
        false => get(names, "targets").cloned().unwrap_or(Value::Null),
    };
    out.insert("labs", Value::Array(listed));
    out.insert("lab_targets", targets);
    let mut questions = Vec::new();
    for e in list(get(asked, "asked")).iter().filter_map(Value::as_map) {
        let of = list(e.get("of"));
        let here = of.iter().all(|i| match i {
            Value::Int(n) => n
                .to_f64()
                .is_some_and(|i| all_here(&named, &dups, i as usize)),
            _ => false,
        });
        if here {
            continue;
        }
        let mut public = units::public(e);
        if of.len() > 1 {
            public.insert("of", Value::Array(of.to_vec()));
        }
        questions.push(Value::Object(public));
    }
    out.insert("units", Value::Array(questions));
    out.insert("labs_first", Value::Bool(first));
    Ok(Composed {
        data: named,
        dups,
        possible,
        report: out,
    })
}
