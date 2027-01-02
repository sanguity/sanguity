//! The listings of each medication laid out as spans, as `history` and `_lay_out` of `server/medications.py` do, and
//! which of them a medication is known by

use std::collections::{BTreeMap, BTreeSet, HashMap, VecDeque};
use std::rc::Rc;

use pycompat::json::{Value, py_str};
use pycompat::text::{first, lower};

use super::listing::{day_of, given_end, plain, said, stopped, supply_days, truthy, void};
use super::strength::{MANY, Near, Strengths, apart, one_each, strengths};
use super::{Change, Ended, Extra, Fill, Med, NO_END, Over, Span, Stop};
use crate::Edition;
use crate::error::{Limit, LogicError};
use crate::import::clinical::last_listed;
use crate::keys::medication::med_key;
use crate::snapshot::records::{Event, Records};

/// The statuses that say a medication is taken, and those of the stopped that say it was taken to its end
pub(crate) const ACTIVE: [&str; 5] = ["active", "current", "taking", "ongoing", "in progress"];
const FINISHED: [&str; 2] = ["completed", "ended"];
/// The listings that stopped that a schedule is checked against: the latest
const STOPS_MAX: usize = 50;

/// The day it is and which Sanguity reads
pub(super) struct At {
    pub(super) today: String,
    pub(super) edition: Edition,
}

/// A line of a medication list or a prescription, and what the day's others of the same words add to it
struct Listing {
    t: String,
    id: i64,
    title: String,
    dose: String,
    status: String,
    end: Option<String>,
    prescriber: Option<String>,
    rxnorm: Option<String>,
    source: Option<String>,
    import: Option<String>,
    gives_end: bool,
    ids: Vec<i64>,
    sources: Vec<String>,
    /// (source, import) of each that says it: what makes two listings one source's
    from: Vec<(Option<String>, Option<String>)>,
    together: Option<u32>,
}

#[derive(Default)]
struct Group {
    listings: Vec<Listing>,
    fills: Vec<Fill>,
}

fn some(s: String) -> Option<String> {
    Some(s).filter(|s| !s.is_empty())
}

/// The most comparisons of two strengths that making one list takes. A real list takes a few thousand at most; listings
/// by the thousand, each of another strength, would take minutes.
const COMPARISONS_MAX: u64 = 50_000_000;

/// What making one list of medications has read, and the comparisons it has left
pub(super) struct Work {
    left: u64,
    /// Each title's strengths, read once
    read: HashMap<Box<str>, Rc<Strengths>>,
}

impl Default for Work {
    fn default() -> Work {
        Work::within(COMPARISONS_MAX)
    }
}

impl Work {
    fn within(comparisons: u64) -> Work {
        Work {
            left: comparisons,
            read: HashMap::new(),
        }
    }

    fn strengths(&mut self, title: &str) -> Rc<Strengths> {
        if let Some(read) = self.read.get(title) {
            return Rc::clone(read);
        }
        let read = Rc::new(strengths(title));
        self.read.insert(title.into(), Rc::clone(&read));
        read
    }

    /// [`apart`], counted
    fn apart(&mut self, a: &Strengths, b: &Strengths) -> Result<bool, LogicError> {
        let left = self.left.checked_sub(1);
        self.left = left.ok_or(LogicError::TooMuch(Limit::Comparisons))?;
        Ok(apart(a, b))
    }
}

/// The day and title a listing of a medication is known by; none without both
fn listed_as(event: &Event) -> Option<(String, String)> {
    let day = day_of(&plain(event.get("t").as_deref()));
    let title = said(event.get("title").as_deref());
    day.filter(|_| !title.is_empty()).map(|day| (day, title))
}

/// Whether a record is a medication's and not hidden
fn of_a_medication(event: &Event) -> bool {
    matches!(&*event.kind, "med" | "rx") && !event.get("hidden").is_some_and(|h| truthy(&h))
}

/// How many records of a medication are in no list for having no day or no title
pub(crate) fn unlisted(records: &Records) -> usize {
    let medications = records.events.iter().filter(|e| of_a_medication(e));
    medications.filter(|e| listed_as(e).is_none()).count()
}

/// The records' medications, sorted by name; `ends`: the ids of the records that give an end `records` leaves out
pub(super) fn history(
    records: &Records,
    at: &At,
    ends: &BTreeSet<String>,
    work: &mut Work,
) -> Result<Vec<Med>, LogicError> {
    let mut groups: Vec<(String, Group)> = Vec::new();
    let mut places: HashMap<String, usize> = HashMap::new();
    let mut keys: HashMap<String, String> = HashMap::new();
    for event in &records.events {
        if !of_a_medication(event) {
            continue;
        }
        let Some((day, title)) = listed_as(event) else {
            continue;
        };
        let id = event
            .get("id")
            .as_deref()
            .map_or_else(|| "None".to_owned(), py_str);
        let detail = match records.details.get(&id) {
            Some(Value::Object(detail)) => Some(detail),
            _ => None,
        };
        let of = |key: &str| detail.and_then(|d| d.get(key));
        let key = keys
            .entry(title.clone())
            .or_insert_with(|| med_key(&title))
            .clone();
        let place = *places.entry(key.clone()).or_insert_with(|| {
            groups.push((key, Group::default()));
            groups.len() - 1
        });
        let Some((_, group)) = groups.get_mut(place) else {
            continue;
        };
        if &*event.kind == "rx" {
            let pharmacy = of("provider")
                .filter(|v| truthy(v))
                .or_else(|| of("pharmacy"));
            group.fills.push(Fill {
                t: day,
                id: event.id,
                title,
                pharmacy: some(said(pharmacy)),
                supply: supply_days(detail, event),
                quantity: some(first(&said(of("quantity")), 40).to_owned()),
                void: void(detail),
            });
            continue;
        }
        let end = given_end(detail, event, at.edition).and_then(|v| day_of(&plain(Some(&v))));
        let import = event.get("imp").filter(|v| **v != Value::Null);
        group.listings.push(Listing {
            t: day,
            id: event.id,
            title,
            dose: said(of("instructions")),
            status: said(of("status")),
            gives_end: end.is_some() || ends.contains(&id),
            end,
            prescriber: some(said(of("prescriber"))),
            source: some(said(of("src"))),
            rxnorm: some(said(of("rxnorm"))),
            import: import.as_deref().map(py_str),
            ids: Vec::new(),
            sources: Vec::new(),
            from: Vec::new(),
            together: None,
        });
    }
    let mut meds: Vec<Med> = groups
        .into_iter()
        .map(|(key, group)| lay_out(key, group, &at.today, work))
        .collect::<Result<_, _>>()?;
    meds.sort_by_cached_key(|m| (lower(&m.name), m.key.clone()));
    Ok(meds)
}

/// The day a listing only last listed was last on its list, for the order two of them come in
fn listed_day(status: &str) -> String {
    first(last_listed(status).unwrap_or("~"), 10).to_owned()
}

/// The same day, title and instructions from two sources: one listing
fn merged(mut listings: Vec<Listing>) -> Vec<Listing> {
    listings.sort_by_cached_key(|x| (x.t.clone(), last_listed(&x.status).is_none(), x.id));
    let mut out: Vec<Listing> = Vec::new();
    let mut alike: HashMap<(String, String, String), usize> = HashMap::new();
    for mut x in listings {
        // its list since then hasn't got it, so an end after that isn't given any more
        let last = last_listed(&x.status).unwrap_or(NO_END);
        if x.end.as_deref().is_some_and(|end| end > last) {
            x.end = None;
        }
        let from = if x.source.is_some() || x.import.is_some() {
            Some((x.source.clone(), x.import.clone()))
        } else {
            None
        };
        let what = (x.t.clone(), lower(&x.dose), lower(&x.title));
        let place = *alike.entry(what).or_insert(out.len());
        let Some(same) = out.get_mut(place) else {
            x.ids = vec![x.id];
            x.sources = x.source.iter().cloned().collect();
            x.from = from.into_iter().collect();
            out.push(x);
            continue;
        };
        same.from.extend(from);
        same.ids.push(x.id);
        if let Some(source) = x.source
            && !same.sources.contains(&source)
        {
            same.sources.push(source);
        }
        same.end = same.end.take().or(x.end);
        same.prescriber = same.prescriber.take().or(x.prescriber);
        same.rxnorm = same.rxnorm.take().or(x.rxnorm);
        same.gives_end |= x.gives_end;
        if last_listed(&same.status).is_some() {
            // one source's list without it never ends what another's says; of two, the later day
            if listed_day(&x.status) > listed_day(&same.status) {
                same.status = x.status;
            }
        } else if !x.status.is_empty()
            && last_listed(&x.status).is_none()
            && (same.status.is_empty() || stopped(&x.status))
        {
            same.status = x.status;
        }
    }
    out
}

/// Marks the listings that may be how one medicine is taken: of one import of one source, on one day, of one strength,
/// none stopped, with different instructions. Each gets the same number; one in two imports' lists is with the newer's,
/// the one with the latest listing. `_together`.
fn together(listings: &mut [Listing], work: &mut Work) -> Result<(), LogicError> {
    // (day, who, whether it gives a strength), and the first strength of the group among them
    let mut near: HashMap<_, (Near, Vec<Rc<Strengths>>)> = HashMap::new();
    // what a strength was found to be the same as, while no other has been added
    let mut same: HashMap<_, (usize, usize)> = HashMap::new();
    let mut places: HashMap<_, usize> = HashMap::new();
    let mut groups: Vec<Vec<usize>> = Vec::new();
    for (i, x) in listings.iter().enumerate() {
        if x.dose.is_empty() || stopped(&x.status) || last_listed(&x.status).is_some() {
            continue;
        }
        let mine = work.strengths(&x.title);
        for source in &x.from {
            // one that gives no strength isn't put with one that does
            let at = (x.t.as_str(), source, *mine == Strengths::default());
            let (known, held) = near.entry(at).or_default();
            let found = match same.get(&(at, Rc::clone(&mine))) {
                Some(&(of, found)) if of == held.len() => found,
                _ => {
                    let mut found = None;
                    for y in known.find(&mine) {
                        if let Some(strength) = held.get(y)
                            && !work.apart(&mine, strength)?
                        {
                            found = Some(y);
                            break;
                        }
                    }
                    let found = found.unwrap_or_else(|| {
                        known.add(&mine, held.len());
                        held.push(Rc::clone(&mine));
                        held.len() - 1
                    });
                    same.insert((at, Rc::clone(&mine)), (held.len(), found));
                    found
                }
            };
            let place = *places.entry((at, found)).or_insert_with(|| {
                groups.push(Vec::new());
                groups.len() - 1
            });
            if let Some(group) = groups.get_mut(place) {
                group.push(i);
            }
        }
    }
    groups.sort_by_key(|g| std::cmp::Reverse(g.last().copied()));
    for (n, group) in (1..).zip(groups) {
        let mut rest: Vec<usize> = group
            .into_iter()
            .filter(|&i| listings.get(i).is_some_and(|x| x.together.is_none()))
            .collect();
        let end = |i: usize| {
            let end = listings.get(i).and_then(|x| x.end.as_deref());
            end.unwrap_or(NO_END)
        };
        rest.sort_by(|&a, &b| end(a).cmp(end(b)));
        let mut each = BTreeMap::new();
        for i in rest {
            if let Some(x) = listings.get(i) {
                each.insert(lower(&x.dose), i);
            }
        }
        if each.len() > 1 {
            for i in each.into_values() {
                if let Some(x) = listings.get_mut(i) {
                    x.together = Some(n);
                }
            }
        }
    }
    Ok(())
}

/// The listings one of a later day took over from: of the same strength, or stopped, with the same instructions word
/// for word
fn taken_over(listings: &[Listing], work: &mut Work) -> Result<BTreeSet<usize>, LogicError> {
    let mut over = BTreeSet::new();
    let (mut later, mut held) = (Near::default(), Vec::<Rc<Strengths>>::new());
    // each strength of those once: another adds nothing
    let mut added = BTreeSet::new();
    let mut wait: VecDeque<(Rc<Strengths>, &Listing)> = VecDeque::new();
    let mut halted = BTreeSet::new();
    for (i, x) in listings.iter().enumerate().rev() {
        let mine = work.strengths(&x.title);
        while wait.front().is_some_and(|(_, m)| m.t > x.t) {
            let Some((theirs, m)) = wait.pop_front() else {
                break;
            };
            // (no longer listed: it took over from none)
            if last_listed(&m.status).is_some() {
                continue;
            }
            if added.insert(Rc::clone(&theirs)) {
                later.add(&theirs, held.len());
                held.push(theirs);
            }
            // (a course taken to its end replaced none)
            let finished = m.gives_end && FINISHED.contains(&lower(&m.status).as_str());
            if !m.dose.is_empty() && stopped(&m.status) && !finished {
                halted.insert(lower(&m.dose));
            }
        }
        let mut taken = halted.contains(&lower(&x.dose));
        if !taken {
            for y in later.find(&mine) {
                if let Some(theirs) = held.get(y)
                    && !work.apart(&mine, theirs)?
                {
                    taken = true;
                    break;
                }
            }
        }
        if taken {
            over.insert(i);
        }
        wait.push_back((mine, x));
    }
    Ok(over)
}

/// For each listing, the day of the next one on a later day: of any, and of one that is still listed
fn next_days(listings: &[Listing]) -> Vec<(Option<&str>, Option<&str>)> {
    let mut out = Vec::with_capacity(listings.len());
    // of the days after the one being read, and of that one
    let (mut after, mut here): ((Option<&str>, Option<&str>), _) =
        ((None, None), (None::<&str>, None::<&str>));
    for x in listings.iter().rev() {
        if here.0.is_some_and(|day| day != x.t) {
            after = (here.0, here.1.or(after.1));
            here = (None, None);
        }
        out.push(after);
        here.0 = Some(&x.t);
        if last_listed(&x.status).is_none() {
            here.1 = Some(&x.t);
        }
    }
    out.reverse();
    out
}

/// A span's listing as the records word it: its title, and its instructions when it has some
fn worded(span: &Span) -> String {
    if span.dose.is_empty() {
        span.title.clone()
    } else {
        format!("{} · {}", span.title, span.dose)
    }
}

fn add_new(into: &mut Vec<String>, more: Vec<String>) {
    for source in more {
        if !into.contains(&source) {
            into.push(source);
        }
    }
}

/// The spans of listings laid out in order, and the changes between them
fn spans_of(
    listings: Vec<Listing>,
    work: &mut Work,
) -> Result<(Vec<Span>, Vec<Change>), LogicError> {
    let over = taken_over(&listings, work)?;
    let next: Vec<Option<String>> = next_days(&listings)
        .into_iter()
        .zip(&listings)
        .map(|((any, kept), x)| {
            let gone = last_listed(&x.status).is_some();
            (if gone { any } else { kept }).map(str::to_owned)
        })
        .collect();
    let (mut spans, mut changes) = (Vec::<Span>::new(), Vec::new());
    for (i, (x, nxt)) in listings.into_iter().zip(next).enumerate() {
        let gone = last_listed(&x.status).map(str::to_owned);
        let mut is_stopped = x.end.is_some() || stopped(&x.status);
        let mut to = match (&x.end, &gone) {
            (Some(end), _) => Some(end.clone()),
            _ if is_stopped => Some(x.t.clone()),
            (None, Some(gone)) if !over.contains(&i) => Some(
                nxt.clone()
                    .filter(|n| n > gone)
                    .unwrap_or_else(|| gone.clone()),
            ),
            _ => nxt.clone(),
        };
        // a later listing takes over from its day
        if let (Some(end), Some(nxt)) = (&to, &nxt)
            && !(gone.is_some() && !is_stopped)
            && end > nxt
        {
            to = Some(nxt.clone());
            is_stopped = false;
        }
        let to = to.map(|to| if x.t > to { x.t.clone() } else { to });
        let mut span = Span {
            from: x.t.clone(),
            open: to.is_none(),
            to: to.clone(),
            stopped: is_stopped,
            dose: x.dose,
            title: x.title,
            status: x.status,
            prescriber: x.prescriber,
            sources: x.sources,
            ids: x.ids,
            rxnorm: x.rxnorm,
            ..Span::default()
        };
        if let Some(n) = x.together {
            span.set_together(n);
        }
        if let Some(to) = &to {
            let active = span.status.is_empty() || ACTIVE.contains(&lower(&span.status).as_str());
            let ended = x.end.as_ref().is_some_and(|end| end <= to);
            if !is_stopped && active && !ended && !over.contains(&i) {
                span.give(Extra::Still);
                if let Some(end) = &x.end {
                    span.set_until(end.clone());
                }
            }
            if is_stopped && x.end.is_some() && !stopped(&span.status) {
                span.set_until(to.clone());
            }
            // a later listing began before its end: what it says of itself
            if let Some(end) = &x.end
                && end > to
                && span.until.is_none()
            {
                span.over = Some(Over {
                    record: x.t.clone(),
                    end: end.clone(),
                    stopped: stopped(&span.status),
                });
                span.give(Extra::Over);
            }
        }
        if is_stopped && x.end.as_ref() == Some(&x.t) {
            span.give(Extra::OneDay);
        }
        let Some(prev) = spans.last_mut() else {
            spans.push(span);
            continue;
        };
        let same =
            lower(&prev.dose) == lower(&span.dose) && lower(&prev.title) == lower(&span.title);
        let prev_gone = last_listed(&prev.status).is_some();
        if same
            && gone.is_some()
            && !prev_gone
            && !prev.stopped
            && prev.to.as_ref().is_none_or(|to| *to >= span.from)
        {
            // the same words, still listed by another source: that one stands
            prev.ids.append(&mut span.ids);
            add_new(&mut prev.sources, span.sources);
            continue;
        }
        let reaches = prev.to.as_ref().is_some_and(|to| *to >= span.from) && !prev.stopped;
        if same && reaches {
            join(prev, span);
            continue;
        }
        if !same && reaches && !(prev_gone && prev.from >= span.from) {
            changes.push(Change {
                t: span.from.clone(),
                from: worded(prev),
                to: worded(&span),
                id: span.ids.first().copied().unwrap_or_default(),
            });
        }
        spans.push(span);
    }
    Ok((spans, changes))
}

/// A medication listed again unchanged: one span
fn join(prev: &mut Span, mut span: Span) {
    prev.drop_key(Extra::Together);
    if span.from < prev.from {
        prev.from.clone_from(&span.from);
    }
    prev.to = span.to.take();
    prev.open = span.open;
    prev.stopped = span.stopped;
    if !span.status.is_empty() {
        prev.status = span.status;
    }
    prev.prescriber = prev.prescriber.take().or(span.prescriber);
    prev.rxnorm = prev.rxnorm.take().or(span.rxnorm);
    prev.ids.append(&mut span.ids);
    add_new(&mut prev.sources, span.sources);
    for extra in [
        Extra::Still,
        Extra::Until,
        Extra::Over,
        Extra::Together,
        Extra::OneDay,
    ] {
        if !span.extras.contains(&extra) {
            continue;
        }
        match extra {
            Extra::Until => prev.until = span.until.take(),
            Extra::Over => prev.over = span.over.take(),
            Extra::Together => prev.together = span.together,
            _ => {}
        }
        prev.give(extra);
    }
    prev.seen = Some(span.from);
    prev.give(Extra::Seen);
}

fn lay_out(key: String, group: Group, today: &str, work: &mut Work) -> Result<Med, LogicError> {
    let mut listings = merged(group.listings);
    together(&mut listings, work)?;
    let (spans, changes) = spans_of(listings, work)?;
    let mut fills = group.fills;
    fills.sort_by(|a, b| (&a.t, a.id).cmp(&(&b.t, b.id)));
    let start = spans
        .iter()
        .map(|s| &s.from)
        .chain(fills.iter().map(|f| &f.t))
        .min()
        .cloned();
    let rxnorm: BTreeSet<&String> = spans.iter().filter_map(|s| s.rxnorm.as_ref()).collect();
    let mut med = Med {
        name: fills
            .last()
            .map_or_else(|| key.clone(), |f| f.title.clone()),
        key,
        rxnorm: rxnorm.into_iter().cloned().collect(),
        spans,
        changes,
        fills,
        start,
        ..Med::default()
    };
    let every: Vec<usize> = (0..med.spans.len()).collect();
    if let Some(s) = longest(&med.spans, &every, work)? {
        list_together(&mut med.spans, s);
        known(&mut med, s, None, today);
    }
    Ok(med)
}

/// The listings current beside `s` that another source's words list together with others are listed with them
fn list_together(spans: &mut [Span], s: usize) {
    let pool = pool(spans, s);
    if pool.len() > MANY {
        return;
    }
    let stand = stand(spans, &pool);
    for &x in &stand {
        let Some(span) = spans.get(x) else { continue };
        if span.till().is_empty()
            || span.dose.is_empty()
            || span.sources.is_empty()
            || span.together.is_some()
        {
            continue;
        }
        let mine = strengths(&span.title);
        let before = spans.iter().enumerate().rev().find(|&(y, other)| {
            y != x
                && !other.sources.is_empty()
                && !other.sources.iter().any(|s| span.sources.contains(s))
                && !other.till().is_empty()
                && other.listed_on() == span.listed_on()
                && {
                    let theirs = strengths(&other.title);
                    (theirs == Strengths::default()) == (mine == Strengths::default())
                        && !apart(&theirs, &mine)
                }
        });
        if let Some(n) = before.and_then(|(_, other)| other.together)
            && let Some(span) = spans.get_mut(x)
        {
            span.set_together(n);
        }
    }
}

/// Of the spans of `among`, in its order, those that stand (`one_each`)
fn stand(spans: &[Span], among: &[usize]) -> Vec<usize> {
    let listed: Vec<(&str, Option<u32>)> = among
        .iter()
        .filter_map(|&i| spans.get(i))
        .map(|s| (s.records_title(), s.together))
        .collect();
    let stands = one_each(&listed);
    among
        .iter()
        .zip(stands)
        .filter_map(|(&i, stands)| stands.then_some(i))
        .collect()
}

/// The span a medication is known by, of those of `among`: the one marked so, else its last
pub(super) fn lead_of(spans: &[Span], among: &[usize]) -> Option<usize> {
    let marked = among
        .iter()
        .find(|&&i| spans.get(i).is_some_and(Span::lead));
    marked.or_else(|| among.last()).copied()
}

/// Of the spans of `among`, the latest, or where that one stops or is no longer listed, the one current the longest (of
/// those alike the one marked, else the latest); one no longer listed by the day it was, unless the same strength ended
/// that day or later in a listing that says so (another source's). `_longest`.
pub(super) fn longest(
    spans: &[Span],
    among: &[usize],
    work: &mut Work,
) -> Result<Option<usize>, LogicError> {
    let of = || among.iter().filter_map(|&i| Some((i, spans.get(i)?)));
    // each such strength's last day, once
    let mut ends: BTreeMap<Rc<Strengths>, &str> = BTreeMap::new();
    if of().any(|(_, s)| s.unlisted()) {
        for (_, x) in of() {
            if x.stopped || x.until.as_deref().is_some_and(|u| !u.is_empty()) {
                let day = x.until.as_deref().filter(|u| !u.is_empty());
                let day = day.or(x.to.as_deref()).unwrap_or_default();
                let held = ends.entry(work.strengths(&x.title)).or_insert(day);
                *held = (*held).max(day);
            }
        }
    }
    // whether the same strength ended on the day it was last listed or later
    let mut asked: BTreeMap<(Rc<Strengths>, &str), bool> = BTreeMap::new();
    let mut left: Vec<(usize, &Span)> = Vec::new();
    for (i, s) in of() {
        let mut over = false;
        if s.unlisted() {
            let mine = work.strengths(&s.title);
            let to = s.to.as_deref().unwrap_or_default();
            if let Some(&found) = asked.get(&(Rc::clone(&mine), to)) {
                over = found;
            } else {
                for (x, &day) in &ends {
                    if to <= day && !work.apart(&mine, x)? {
                        over = true;
                        break;
                    }
                }
                asked.insert((mine, to), over);
            }
        }
        if !over {
            left.push((i, s));
        }
    }
    let Some(&(last, span)) = left.last() else {
        return Ok(None);
    };
    if !span.stopped && !span.unlisted() {
        return Ok(Some(last));
    }
    let until = |s: &Span| {
        if !s.till().is_empty() {
            s.till().to_owned()
        } else if s.unlisted() {
            s.to.clone().unwrap_or_default()
        } else {
            s.from.clone()
        }
    };
    Ok(left
        .iter()
        .max_by_key(|(_, s)| (until(s), s.lead()))
        .map(|&(i, _)| i))
}

/// The spans current beside `s`, after it: the one current the longest first, of those alike the latest. `_pool`.
fn pool(spans: &[Span], s: usize) -> Vec<usize> {
    let mut others: Vec<(usize, &str)> = spans
        .iter()
        .enumerate()
        .rev()
        .filter(|&(i, x)| i != s && !x.till().is_empty())
        .map(|(i, x)| (i, x.till()))
        .collect();
    others.sort_by(|a, b| b.1.cmp(a.1));
    std::iter::once(s)
        .chain(others.into_iter().map(|(i, _)| i))
        .collect()
}

/// A medication known by its span `s`: marked, where it isn't the latest, and its name that span's title (`was`: the
/// title of the span it was known by, which its name is for: kept while that's the title still); the spans that are
/// `s`'s or another's strength in other words are marked as twins; its stop is what its spans say. `_known`.
pub(super) fn known(med: &mut Med, s: usize, was: Option<&str>, today: &str) {
    for x in &mut med.spans {
        x.drop_key(Extra::Lead);
        x.drop_key(Extra::Twin);
    }
    let latest = med.spans.len().checked_sub(1);
    let Some(span) = med.spans.get_mut(s) else {
        return;
    };
    if Some(s) != latest {
        span.give(Extra::Lead);
    }
    if Some(span.title.as_str()) != was {
        med.name.clone_from(&span.title);
    }
    let pool = pool(&med.spans, s);
    if pool.len() > 1 {
        let ones: BTreeSet<usize> = stand(&med.spans, &pool).into_iter().collect();
        for i in pool {
            if !ones.contains(&i)
                && let Some(x) = med.spans.get_mut(i)
            {
                x.give(Extra::Twin);
            }
        }
    }
    med.stop = stop(&med.spans, today);
    med.ended = ended(&med.spans, today);
    med.ended_last = med.route.is_some() || med.note.is_some();
}

/// The day a stopped span ended. One the records have as stopped already, their end for it still to come: the day of the
/// record that says so, unless that one is dated ahead too. `_over_on`.
pub(super) fn over_on<'a>(s: &'a Span, today: &str) -> &'a str {
    let to = s.to.as_deref().unwrap_or_default();
    if s.till().is_empty() && s.listed_on() <= today && today <= to {
        s.listed_on()
    } else {
        to
    }
}

/// A span as one that ended by its own record, or will: with the end that gives, also where a later listing began before
/// it. None for one with no end, or that a later listing replaced. `_halt`.
pub(super) fn halt(s: &Span) -> Option<Span> {
    let end = if !s.till().is_empty() {
        Some(s.till())
    } else if s.stopped {
        s.to.as_deref()
    } else {
        s.over
            .as_ref()
            .filter(|own| own.stopped && own.record == s.listed_on())
            .map(|own| own.end.as_str())
    };
    let end = end.filter(|&end| !end.is_empty() && end != NO_END)?;
    Some(Span {
        to: Some(end.to_owned()),
        stopped: true,
        ..s.clone()
    })
}

/// The day a medication stopped, or stops, or none while one of its spans has no end: that of the span it's known by,
/// never the end another gives. None too where that one is only no longer listed. `_stop`.
pub(super) fn stop(spans: &[Span], today: &str) -> Option<String> {
    if spans.iter().any(|s| s.till() == NO_END) {
        return None;
    }
    let known = super::lead(spans)?;
    if let Some(until) = known.until.as_ref().filter(|u| !u.is_empty()) {
        Some(until.clone())
    } else if known.stopped {
        Some(over_on(known, today).to_owned())
    } else if known.till().is_empty() {
        None
    } else {
        known.to.clone()
    }
}

/// Where the latest listing stopped while the medication is current by an earlier one, so that it has no stop then, or a
/// later one. `_ended`.
fn ended(spans: &[Span], today: &str) -> Option<Ended> {
    let every: Vec<usize> = (0..spans.len()).collect();
    let lead = lead_of(spans, &every)?;
    let after: Vec<&Span> = spans
        .iter()
        .skip(lead + 1)
        .filter(|s| !s.unlisted())
        .collect();
    let last = *after.last().filter(|s| s.stopped)?;
    let day = over_on(last, today);
    if stop(spans, today).is_some_and(|stop| stop.as_str() <= day) {
        return None;
    }
    let known = spans.get(lead)?;
    let later = apart(
        &strengths(known.records_title()),
        &strengths(last.records_title()),
    );
    Some(Ended {
        day: day.to_owned(),
        by: stops(&after, today),
        later,
    })
}

/// Those of the listings after the one a medication is known by that stopped, or have their end planned, the latest
/// first. One with a later listing of the same strength is left out: that one says how it is now. `_stops`.
pub(super) fn stops(after: &[&Span], today: &str) -> Vec<Stop> {
    let (mut out, mut seen, mut day) = (Vec::new(), BTreeSet::new(), String::new());
    for &s in after.iter().rev() {
        let strength = strengths(s.records_title()).said();
        if s.till() == NO_END || out.len() == STOPS_MAX {
            break;
        }
        if let Some(x) = halt(s) {
            let over = over_on(&x, today);
            if over > day.as_str() {
                over.clone_into(&mut day);
            }
            if !seen.contains(&strength) {
                let to = x.to.clone().unwrap_or_default();
                let planned = !s.till().is_empty()
                    || (to.as_str() > s.listed_on()
                        && FINISHED.contains(&lower(&s.status).as_str()));
                let dated = over == to && (to.as_str() > s.listed_on() || s.one_day());
                out.push(Stop {
                    day: day.clone(),
                    record: s.listed_on().to_owned(),
                    strength: strength.clone(),
                    end: planned.then_some(to),
                    dated,
                });
            }
        }
        seen.insert(strength);
    }
    out
}

/// [`history`] with another number of comparisons to make at most
#[cfg(test)]
fn history_within(
    records: &Records,
    at: &At,
    ends: &BTreeSet<String>,
    limit: u64,
) -> Result<Vec<Med>, LogicError> {
    history(records, at, ends, &mut Work::within(limit))
}

#[cfg(test)]
#[path = "../../../tests/unit/meds_limit.rs"]
mod tests;
