//! What a correction keeps of what its record held, which tells it from others with its key

use std::collections::{BTreeSet, HashMap};
use std::rc::Rc;

use pycompat::json::{Int, Value};
use records::keys::marks::rows_held;
use store::rows::ProfileId;
use store::rows::records::events;
use store::sealed::Kept;
use store::tx::Read;

use super::{array, stored};
use crate::desk::TOO_LARGE;
use crate::done::{ActionError, Kind, Said};
use crate::meds::list::readable;

/// The bytes of what one act's corrections keep of what their records held, and of what is read to find it, each text
/// with [`A_TEXT`] for itself
pub(super) const HELD_MOST: usize = 64 << 20;
pub(super) const A_TEXT: usize = 32;

/// What lab days and lab events hold, by which a correction finds its own of those that share its key. Each lab event is
/// read once in an act, however many lab days list it
pub(super) struct Holding {
    left: usize,
    rows: HashMap<i64, Rc<BTreeSet<String>>>,
}

impl Holding {
    pub(super) fn new(most: usize) -> Holding {
        Holding {
            left: most,
            rows: HashMap::new(),
        }
    }

    /// Counts what is read or kept next
    fn take<'t>(&mut self, texts: impl Iterator<Item = &'t String>) -> Result<(), ActionError> {
        let bytes = texts.map(|text| text.len().saturating_add(A_TEXT));
        let bytes = bytes.fold(A_TEXT, usize::saturating_add);
        let left = self.left.checked_sub(bytes);
        self.left = left.ok_or_else(|| Said::new(Kind::TooBig, TOO_LARGE))?;
        Ok(())
    }

    /// What a lab event's rows are known by
    fn rows_of(
        &mut self,
        r: &Read<'_>,
        p: ProfileId,
        id: i64,
    ) -> Result<Rc<BTreeSet<String>>, ActionError> {
        if let Some(rows) = self.rows.get(&id) {
            return Ok(Rc::clone(rows));
        }
        let detail = readable(events::get(r, p, id))?.and_then(|row| row.detail);
        let detail = detail.map(|detail| r.open(&detail)).transpose();
        let detail = detail.map_err(|_| ActionError::Unreadable)?;
        let rows = Rc::new(detail.map_or_else(BTreeSet::new, |Kept(detail)| rows_held(&detail)));
        self.take(rows.iter())?;
        self.rows.insert(id, Rc::clone(&rows));
        Ok(rows)
    }

    /// What record `id` holds now: a lab event's own rows, a lab day's those of the lab events it lists, and nothing for
    /// any other kind
    pub(super) fn of(
        &mut self,
        r: &Read<'_>,
        p: ProfileId,
        id: i64,
        kind: &str,
    ) -> Result<Vec<Value>, ActionError> {
        let held = match kind {
            "labitem" => self.rows_of(r, p, id)?.as_ref().clone(),
            "lab" => {
                let (_, detail) = stored(r, p, id)?;
                let detail = detail.map(|detail| r.open(&detail)).transpose();
                let detail = detail.map_err(|_| ActionError::Unreadable)?;
                let Some(Kept(Value::Object(detail))) = detail else {
                    return Ok(Vec::new());
                };
                let mut held = BTreeSet::new();
                for listed in array(detail.get("ids")) {
                    let listed = match listed {
                        Value::Int(Int::Small(id)) => *id,
                        // as Python counts them
                        Value::Bool(id) => i64::from(*id),
                        _ => continue,
                    };
                    let rows = self.rows_of(r, p, listed)?;
                    self.take(rows.iter())?;
                    held.extend(rows.iter().cloned());
                }
                held
            }
            _ => return Ok(Vec::new()),
        };
        Ok(held.into_iter().map(Value::Str).collect())
    }
}
