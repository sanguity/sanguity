//! The medications taken now, as the visit summary and the emergency card list them (`server/summary.py:_medications`)

use pycompat::date::Date;
use pycompat::text::{lower, strip};

use super::strength::one_each;
use super::{ACTIVE, Med, Span, lead, newest_first, typed_strength, unsure};

/// One listing of a medication that is taken now
pub struct TakenNow {
    pub name: String,
    pub instructions: String,
    pub since: String,
    pub source: String,
    /// The day of the record it is from
    pub listed: String,
    /// What is said of its medication's listings, where the records leave them unsure
    pub note: Option<&'static str>,
    /// One with a note after its medication's first: the medication is counted once
    pub more: bool,
}

/// The type's name only: it holds what a record says
impl std::fmt::Debug for TakenNow {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("TakenNow")
    }
}

/// Whether a listing's status, if it gives one, says it's taken (or stopped on a day to come: a stop planned)
fn said_taken(s: &Span) -> bool {
    let status = lower(strip(&s.status));
    status.is_empty()
        || ACTIVE.contains(&status.as_str())
        || s.until.as_deref().is_some_and(|u| !u.is_empty()) && status == "stopped"
}

/// One medication's listings, the newest first
fn of(med: &Med, today: Date, now: &str) -> Vec<TakenNow> {
    let spans = &med.spans;
    let known = lead(spans);
    let is_known = |s: &Span| known.is_some_and(|k| std::ptr::eq(k, s));
    // one begun and current, or until the day of a dose change dated ahead
    let mut current: Vec<&Span> = spans
        .iter()
        .rev()
        .filter(|s| {
            let ahead = s.to.as_deref().is_some_and(|to| to > now);
            s.from.as_str() <= now && (s.runs(today) || !s.stopped && ahead) && said_taken(s)
        })
        .collect();
    // first the one it's known by, then the others, the longest current first
    current.sort_by(|a, b| (is_known(b), b.till()).cmp(&(is_known(a), a.till())));
    let titles: Vec<(&str, Option<u32>)> = current
        .iter()
        .map(|s| {
            let said = s.said.as_deref().filter(|t| !t.is_empty());
            (said.unwrap_or(&s.title), s.together)
        })
        .collect();
    // one of each strength
    let one: Vec<&Span> = current
        .iter()
        .zip(one_each(&titles))
        .filter_map(|(&s, stands)| stands.then_some(s))
        .collect();
    let listed = newest_first(&one, spans);
    let note = unsure(med, &listed, today);
    let own = med.own.as_ref().is_some_and(|o| o.iter().next().is_some());
    let row = |(at, s): (usize, &&Span)| {
        // the name with the strength typed in; a record's own is in its title already
        let name = if is_known(s) {
            let named = if med.name.is_empty() {
                "Medication"
            } else {
                &med.name
            };
            match typed_strength(med) {
                strength if strength.is_empty() => named.to_owned(),
                strength => format!("{named} {strength}"),
            }
        } else if s.title.is_empty() {
            "Medication".to_owned()
        } else {
            s.title.clone()
        };
        TakenNow {
            name,
            instructions: s.dose.clone(),
            since: s.from.clone(),
            source: if own {
                "Your own entry".to_owned()
            } else {
                s.sources.join(", ")
            },
            listed: s.listed_on().to_owned(),
            note,
            more: note.is_some() && at > 0,
        }
    };
    listed.iter().enumerate().map(row).collect()
}

/// Each listing that's taken now, one of each strength: those of one medication together, and the medications by name
pub fn taken_now(medications: &[Med], today: Date) -> Vec<TakenNow> {
    let now = today.isoformat();
    let mut groups: Vec<Vec<TakenNow>> = medications
        .iter()
        .map(|med| of(med, today, &now))
        .filter(|group| !group.is_empty())
        .collect();
    groups.sort_by_cached_key(|g| g.first().map(|m| lower(&m.name)));
    groups.into_iter().flatten().collect()
}
