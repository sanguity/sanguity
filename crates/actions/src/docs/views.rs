//! Saved views of the documents (0.4.2's `docviews.py`): each account's own on each profile

use pycompat::json::{Object, Value};
use records::Edition;
use records::docs::views::{KEY, check};
use store::activity::Action;
use store::rows::ProfileId;
use store::rows::people::{Role, profiles, uids_of};

use super::catalogue::{said, text, user};
use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Denied, Done, Kind, Said, Whose};
use crate::gate::{self, Need};
use crate::settings;

const LABEL: &str = "Saved document views";
const CHANGED: &str = "Your saved views were changed in another tab since this page read them. They're shown as they are now: make your change again.";

/// The account's saved views of the profile made exactly `views`; an empty list takes them away. `was`: the views the
/// page made them from, where it says so. Those of profiles the account is no member of any more go as it is written.
/// Gives the views as they are kept
pub fn save(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    views: &Value,
    was: Option<&Value>,
) -> Result<Done<Vec<Value>>, ActionError> {
    d.see(c, p, Role::Viewer, |_| Ok(()))?;
    let wrong = |error: records::docs::views::ViewError| Said::new(Kind::Wrong, error.sentence());
    let views = check(views).map_err(wrong)?;
    gate::act(d, c, Need::Role(p, Role::Viewer), |w| {
        // a program has no views of its own
        let person = user(c).ok_or(Denied::SignedOut)?;
        let me = profiles::get(w, p)?.and_then(|row| row.uid);
        let me = me.ok_or(ActionError::Unreadable)?;
        let have = settings::whole_of(d, w, person, KEY)?;
        let none = Value::Array(Vec::new());
        let mine = have.get(&me).unwrap_or(&none);
        if was.is_some_and(|was| !settings::same(was, mine)) {
            return Err(said(Kind::Stale, CHANGED));
        }
        // on a phone a membership may be lost, and every profile there is the person's
        let of = (d.edition == Edition::Server).then_some(person);
        let on = uids_of(w, of)?;
        let now = Value::Array(views.clone());
        let mut keep: Object = have
            .iter()
            .filter(|(uid, _)| uid.as_str() != me && on.iter().any(|one| one == uid.as_str()))
            .map(|(uid, views)| (uid.as_str().to_owned(), views.clone()))
            .collect();
        if !views.is_empty() {
            keep.insert(me.clone(), now.clone());
        }
        let (keep, had) = (Value::Object(keep), Value::Object(have.clone()));
        let whose = Whose::Person(person);
        if !settings::same(&keep, &had) {
            match &keep {
                Value::Object(keep) if keep.is_empty() => {
                    settings::clear_in(d, w, whose, KEY)?;
                }
                keep => settings::put_in(d, w, whose, KEY, keep, c)?,
            }
        }
        if !settings::same(&now, mine) {
            // the account's own, as any of its settings: the name alone
            let mut line = Object::new();
            line.insert("setting", text(KEY));
            line.insert("label", text(LABEL));
            let line = Value::Object(line);
            gate::log(d, w, c, None, Action::SettingsUser, &line)?;
        }
        Ok(views)
    })
}
