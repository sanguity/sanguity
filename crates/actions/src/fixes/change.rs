//! An entry hidden, renamed, dated anew, no longer a stay or moved to another category, by itself or with those like it

use std::collections::BTreeSet;

use pycompat::date::DateTime;
use pycompat::json::{Object, Value};
use pycompat::text::{decimal, first, strip};
use records::Edition;
use records::assemble::Mode;
use records::base::identity::key_of;
use records::fixes::apply::MOVABLE;
use records::keys::source::{Field, rule_key};
use records::labs::series::clock_of;
use store::rows::ProfileId;
use store::rows::people::Role;
use store::tx::Write;

use super::held::{HELD_MOST, Holding};
use super::listed::{at, look};
use super::put::{Others, put};
use super::{
    Came, SIMILAR_MOST, TITLE_MOST, act, came_alone, check_day, gone, int, is_a_med, log,
    not_a_phone_s_med, of_labs, server_only, text,
};
use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Done};
use crate::gate;
use crate::meds::list::{self, random, wrong};
use crate::settings;

/// What is changed with the open entry
#[derive(Debug, Clone, Copy, Default)]
pub struct Alike<'a> {
    /// The entries like it that are changed too ([`super::similar_entries`]), by their ids
    pub also: &'a [i64],
    /// Whether what comes in later from its source is moved to the category too
    pub rule: bool,
}

impl Alike<'_> {
    fn any(&self) -> bool {
        !self.also.is_empty() || self.rule
    }
}

/// The corrections a rename or a change of category made
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Made {
    /// The open entry's
    pub id: i64,
    /// Every entry's, the open one's first, where others or a rule were asked for with it
    pub ids: Option<Vec<i64>>,
    /// The rule's
    pub rule: Option<i64>,
}

/// What one act's corrections are written with
struct Writing<'a> {
    d: &'a Desk,
    w: &'a Write<'a>,
    c: &'a Call<'a>,
    p: ProfileId,
    action: &'a str,
    batch: Option<String>,
    holding: Holding,
    others: Others,
}

impl<'a> Writing<'a> {
    fn new(
        (d, w, c, p): (&'a Desk, &'a Write<'a>, &'a Call<'a>, ProfileId),
        action: &'a str,
        batch: Option<String>,
    ) -> Writing<'a> {
        Writing {
            d,
            w,
            c,
            p,
            action,
            batch,
            holding: Holding::new(HELD_MOST),
            others: Others::default(),
        }
    }

    /// A correction of entry `id`; `fill` checks it and says what is changed
    fn one(
        &mut self,
        id: i64,
        fill: impl FnOnce(&Came, &mut Object) -> Result<(), ActionError>,
    ) -> Result<(i64, Came), ActionError> {
        let Writing { d, w, c, p, .. } = *self;
        let came = came_alone(w, p, id)?;
        let mut value = Object::from([("was", came.was())]);
        let holds = self.holding.of(w, p, id, came.kind())?;
        if !holds.is_empty() {
            value.insert("holds", Value::Array(holds));
        }
        if let Some(batch) = &self.batch {
            value.insert("batch", text(batch));
        }
        fill(&came, &mut value)?;
        let key = key_of(&came.event);
        let of = (self.action, key.as_str(), None);
        let edit = put((d, w, c, p), &mut self.others, of, value)?;
        w.bump(p)?;
        Ok((edit, came))
    }
}

/// One correction of entry `event` alone, logged with its title as it came in
fn alone(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    event: i64,
    action: &str,
    fill: impl FnOnce(&Write<'_>, &Came, &mut Object) -> Result<(), ActionError>,
) -> Result<Done<i64>, ActionError> {
    act(d, c, p, false, |w| {
        let mut writing = Writing::new((d, w, c, p), action, None);
        let (id, came) = writing.one(event, |came, value| {
            not_a_phone_s_med(d, w, p, came.is_med())?;
            fill(w, came, value)
        })?;
        let detail = [("action", text(action)), ("title", came.at("title"))];
        log(d, w, c, p, detail.into())?;
        Ok(id)
    })
}

/// Leaves an entry out of the records, until this is undone. A lab day takes the lab events on it with it
pub fn hide(d: &Desk, c: &Call<'_>, p: ProfileId, event: i64) -> Result<Done<i64>, ActionError> {
    alone(d, c, p, event, "hide", |_, came, value| {
        if came.kind() == "lab" {
            // the lab events on it then
            value.insert("only", Value::Bool(true));
        }
        Ok(())
    })
}

/// Says that a hospital stay was none: a visit, with no end
pub fn not_stay(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    event: i64,
) -> Result<Done<i64>, ActionError> {
    d.see(c, p, Role::Editor, |_| server_only(d))?;
    let action = "not_stay";
    alone(d, c, p, event, action, |_, came, _| match came.kind() {
        "stay" => Ok(()),
        _ => Err(wrong("Only a hospital stay can be marked as not one.")),
    })
}

/// Whether a text is a day, or one with a time to the minute or the second
pub(super) fn is_time(t: &str) -> bool {
    let fits = |(at, c): (usize, char)| match at {
        4 | 7 => c == '-',
        10 => c == 'T',
        13 | 16 => c == ':',
        _ => decimal(c).is_some(),
    };
    matches!(t.chars().take(20).count(), 10 | 16 | 19)
        && t.chars().enumerate().all(fits)
        && DateTime::parse(t).is_some()
}

/// A time as it is typed, a day alone or one with an hour and a minute, written out to the second
fn typed_time(t: &str) -> Result<String, ActionError> {
    if !is_time(t) {
        return Err(wrong(
            "Give the date as YYYY-MM-DD, with a time (THH:MM) if you know it.",
        ));
    }
    Ok(match t.chars().count() {
        10 => format!("{t}T00:00:00"),
        16 => format!("{t}:00"),
        _ => t.to_owned(),
    })
}

/// On a phone a day alone is that day at the time the record shows on the person's clock: that it was on the 3rd says
/// nothing of its hour
fn at_its_hour(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    event: i64,
    t: &str,
) -> Result<String, ActionError> {
    let t = strip(t);
    let day = |(at, b): (usize, u8)| match at {
        4 | 7 => b == b'-',
        _ => b.is_ascii_digit(),
    };
    let alone = t.len() == 10 && t.bytes().enumerate().all(day);
    if d.edition == Edition::Server || !alone {
        return Ok(t.to_owned());
    }
    let zone = d.see(c, p, Role::Editor, |r| gate::person_zone(r, c))?;
    let records = d.records(c, p)?;
    let events = records.iter().flat_map(|records| &records.records().events);
    let mut shown = events.filter(|one| one.id == event);
    let shown = shown.next().and_then(|one| one.t.as_deref());
    let clock = shown.and_then(|shown| clock_of(shown, &zone));
    Ok(format!("{t}{}", clock.unwrap_or_default()))
}

/// Gives an entry another date, YYYY-MM-DD, with a time where that is known; its end moves with it. A lab day's or a lab
/// event's moves all of its results, in Labs as on the Timeline
pub fn date(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    event: i64,
    t: &str,
) -> Result<Done<i64>, ActionError> {
    let t = at_its_hour(d, c, p, event, t)?;
    alone(d, c, p, event, "date", |w, came, value| {
        let labs = of_labs(came.kind());
        if labs {
            check_day(d, c, w, p, first(&t, 10))?;
        }
        value.insert("t", Value::Str(typed_time(&t)?));
        if labs {
            // what the time typed is in, beside results whose times say their offset
            if let Some(zone) = settings::time_zone(d, c, w)? {
                value.insert("tz", zone);
            }
        }
        Ok(())
    })
}

fn field(value: &Value) -> Field<'_> {
    match value {
        Value::Null => Field::Null,
        Value::Str(text) => Field::Text(text),
        other => Field::Json(other),
    }
}

/// A rename or a change of category, `action`, of entry `event`, and of those like it where they are asked for. `to`:
/// what its line says it was changed to
fn with_others(
    (d, c, p): (&Desk, &Call<'_>, ProfileId),
    event: i64,
    (action, to): (&str, &Value),
    others: Alike<'_>,
    fill: impl Fn(&Came, &mut Object) -> Result<(), ActionError>,
) -> Result<Done<Made>, ActionError> {
    act(d, c, p, others.any(), |w| {
        let all = (d, w, c, p);
        let logged = |came: &Came| {
            let title = came.at("title");
            Object::from([
                ("action", text(action)),
                ("title", title),
                ("to", to.clone()),
            ])
        };
        if !others.any() {
            let mut writing = Writing::new(all, action, None);
            let (id, came) = writing.one(event, |came, value| {
                not_a_phone_s_med(d, w, p, came.is_med())?;
                fill(came, value)
            })?;
            log(d, w, c, p, logged(&came))?;
            let (ids, rule) = (None, None);
            return Ok(Made { id, ids, rule });
        }
        let mut asked = BTreeSet::from([event]);
        let also = others.also.iter().copied();
        let also: Vec<i64> = also.filter(|&id| asked.insert(id)).collect();
        if also.len() > SIMILAR_MOST {
            return Err(wrong(format!(
                "At most {SIMILAR_MOST} similar entries can be changed at once."
            )));
        }
        let records = d.found(w, c, p)?;
        let look = look(records.as_ref().map(|records| &**records.records()), event)?;
        let alike: BTreeSet<i64> = look.items.iter().map(|one| one.id).collect();
        if also.iter().any(|id| !alike.contains(id)) {
            return Err(wrong(
                "Some of those entries aren't like this one any more; open it again to see them.",
            ));
        }
        let batch = (!also.is_empty() || others.rule).then(random).transpose()?;
        let mut writing = Writing::new(all, action, batch.clone());
        let (id, came) = writing.one(event, &fill)?;
        let mut ids = vec![id];
        for &one in &also {
            ids.push(writing.one(one, &fill)?.0);
        }
        let mut detail = logged(&came);
        detail.insert(
            "similar",
            int(i64::try_from(also.len()).unwrap_or(i64::MAX)),
        );
        let mut rule = None;
        if let Some(batch) = batch.as_ref().filter(|_| others.rule) {
            let (kind, title) = (at(look.event, "k"), at(look.event, "title"));
            let key = rule_key(&Field::Text(&look.source), &field(&kind), &field(&title));
            let value = Object::from([
                ("k", to.clone()),
                ("from", kind),
                ("title", title),
                ("source", text(&look.source)),
                ("label", text(&look.label)),
                ("batch", text(batch)),
            ]);
            let of = ("kind_rule", key.as_str(), None);
            rule = Some(put(all, &mut writing.others, of, value)?);
            detail.insert("rule", Value::Bool(true));
        }
        if batch.is_some() {
            // so many can be more than can be worked out, and then none is made
            d.within(w, c, p, Mode::Shown)?;
        }
        log(d, w, c, p, detail)?;
        let ids = Some(ids);
        Ok(Made { id, ids, rule })
    })
}

/// Gives an entry another title, and at once those like it that are asked for. A medication's takes with it what is set
/// on the medication
pub fn rename(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    event: i64,
    title: &str,
    others: Alike<'_>,
) -> Result<Done<Made>, ActionError> {
    let med = d.see(c, p, Role::Editor, |r| {
        if others.any() && d.edition == Edition::Phone {
            return Err(gone("Not found."));
        }
        if others.rule {
            let words = "Only a change of category can be kept for new imports.";
            return Err(wrong(words));
        }
        is_a_med(r, p, event)
    })?;
    if med && d.edition == Edition::Server {
        let done = list::rename(d, c, p, event, title, others.also)?;
        d.forget(p);
        let list::Corrected { id, ids } = done.value;
        let rule = None;
        return Ok(Done {
            value: Made { id, ids, rule },
            rev: done.rev,
            changed: done.changed,
            hook_failed: done.hook_failed,
        });
    }
    let title = strip(title);
    let to = text(title);
    with_others((d, c, p), event, ("rename", &to), others, |_, value| {
        let long = title.chars().take(TITLE_MOST + 1).count();
        if !(1..=TITLE_MOST).contains(&long) {
            return Err(wrong(match d.edition {
                Edition::Server => format!("Give a title of 1 to {TITLE_MOST} characters."),
                Edition::Phone if long == 0 => "Type a title.".to_owned(),
                Edition::Phone => {
                    format!("That title is too long. {TITLE_MOST} characters at most.")
                }
            }));
        }
        value.insert("title", to.clone());
        Ok(())
    })
}

/// Moves an entry to another category, `k`, and at once those like it that are asked for; with a rule, those like it
/// that come in later from the same source too
pub fn kind(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    event: i64,
    k: &str,
    others: Alike<'_>,
) -> Result<Done<Made>, ActionError> {
    d.see(c, p, Role::Editor, |_| server_only(d))?;
    let to = text(k);
    with_others((d, c, p), event, ("kind", &to), others, |came, value| {
        if !MOVABLE.contains(&k) {
            return Err(wrong("Choose one of the categories an entry can move to."));
        }
        if !MOVABLE.contains(&came.kind()) {
            return Err(wrong("This kind of entry can't move to another category."));
        }
        value.insert("k", to.clone());
        Ok(())
    })
}
