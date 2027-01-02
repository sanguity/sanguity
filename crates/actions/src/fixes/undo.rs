//! A correction undone

use pycompat::json::{Object, Value, truthy};
use records::Edition;
use records::fixes::apply::OF_MEDS;
use store::rows::ProfileId;
use store::rows::people::Role;
use store::rows::records::edits;

use super::unread::{made_with, may_be_of_a_med};
use super::{act, gone, if_read, int, log, not_a_phone_s_med, of_a_med, text, value_of, was_a_med};
use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Done};
use crate::meds::list::{self, NO_EDIT, readable};

/// Undoes a correction, with all that were made at once with it: the record is again as it came in. A medication's
/// rename takes back what it moved. Gives how many corrections went.
///
/// But for a medication's rename, whose things follow its records, this asks nothing of the records: one can be undone
/// while they can't be put together. One that can't be read goes by itself, as what was made with it isn't known then;
/// but a rename or a merge that may be a medication's stays, and that is said
pub fn undo(d: &Desk, c: &Call<'_>, p: ProfileId, edit: i64) -> Result<Done<usize>, ActionError> {
    let med = d.see(c, p, Role::Editor, |r| {
        let row = readable(edits::get(r, p, edit))?.ok_or_else(|| gone(NO_EDIT))?;
        let value = if_read(value_of(r, row.value.as_ref()))?;
        let med = value.and_then(|value| was_a_med(&value));
        Ok(row.action == "rename" && med == Some(true))
    })?;
    if med && d.edition == Edition::Server {
        let done = list::separate(d, c, p, edit)?;
        d.forget(p);
        return Ok(done);
    }
    act(d, c, p, false, |w| {
        let row = readable(edits::get(w, p, edit))?.ok_or_else(|| gone(NO_EDIT))?;
        let mut ids = vec![edit];
        // whether any of them may change a medication's record, and whether one that says nothing of its record does
        let of_meds = |action: &str| OF_MEDS.contains(&action);
        let may = |action: &str, value: &Object| {
            of_meds(action).then(|| of_a_med(action, value) != Some(false))
        };
        let read = if_read(value_of(w, row.value.as_ref()))?;
        let mut med = match &read {
            Some(value) => Vec::from_iter(may(&row.action, value)),
            None => {
                let may_be = may_be_of_a_med(d, c, w, p, &row)?;
                if may_be && matches!(row.action.as_str(), "rename" | "merge") {
                    return Err(ActionError::Unreadable);
                }
                Vec::from_iter(of_meds(&row.action).then_some(may_be))
            }
        };
        let value = read.unwrap_or_default();
        if let Some(batch) = value.get("batch").filter(|batch| truthy(batch)) {
            for (other, theirs) in made_with(w, p, &row, batch)? {
                ids.push(other.id);
                med.extend(may(&other.action, &theirs));
            }
        }
        if !med.is_empty() {
            not_a_phone_s_med(d, w, p, med.contains(&true))?;
        }
        for &id in &ids {
            edits::delete(w, p, id)?;
        }
        w.bump(p)?;
        let n = i64::try_from(ids.len()).unwrap_or(i64::MAX);
        let mut detail = Object::from([("action", text(&row.action))]);
        if row.action == "result_day" {
            detail.insert("undone", Value::Bool(true));
            detail.insert("n", int(n));
        } else {
            let title = match value.get("was").filter(|was| truthy(was)) {
                Some(Value::Object(was)) => was.get("title"),
                None if row.action == "kind_rule" => value.get("title"),
                _ => None,
            };
            detail.insert("title", title.cloned().unwrap_or(Value::Null));
            detail.insert("undone", Value::Bool(true));
            if n > 1 {
                detail.insert("with", int(n - 1));
            }
        }
        log(d, w, c, p, detail)?;
        Ok(ids.len())
    })
}
