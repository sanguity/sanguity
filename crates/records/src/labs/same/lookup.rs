//! Every possible match, looked up: the results of one test on one day, found by what a match compares

use super::{About, At, DAY, Imp, Measure, PAIRS_MOST, Read, WINDOW, matched, minute, order, utc};
use crate::calc::units::{self, Base};
use crate::error::{Limit, LogicError};
use crate::labs::names::LabNames;
use crate::snapshot::records::Series;
use pycompat::decimal::Dec;
use std::collections::{BTreeSet, HashMap, HashSet};
use std::ops::ControlFlow;
use std::rc::Rc;

/// A test a series is looked up by
#[derive(Clone, PartialEq, Eq, Hash)]
enum Test {
    Name(Rc<str>),
    Code(Rc<str>),
}

/// The code results are looked up by
#[derive(Clone, PartialEq, Eq, Hash)]
enum Code {
    Any,
    Of(Option<Rc<str>>),
}

#[derive(Clone, PartialEq, Eq, Hash)]
enum Time {
    /// Every result of a day
    Any(Rc<str>),
    /// Those with only the date
    Date(Rc<str>),
    /// By the minute as written, of a time with no offset
    Wall(i64),
    /// By the minute in UTC
    Utc(i64),
    /// By the minute as written, of a time with an offset
    Both(i64),
}

/// What a result of a series is never matched with: its import's, or its own series' where that isn't known
#[derive(Clone, PartialEq, Eq, Hash)]
enum Side {
    Series(usize),
    Import(Imp),
}

fn side(about: &About, i: usize) -> Side {
    match &about.imp {
        None => Side::Series(i),
        Some(imp) => Side::Import(imp.clone()),
    }
}

/// A value in its unit's base by a test's rule for units
type Based = (Option<&'static str>, u8, Base, Dec);

fn based(rule: Option<&'static str>, about: &About, value: &Measure) -> Option<Based> {
    let (form, scale) = units::exact_form(rule, about.unit.as_deref()?)?;
    Some((rule, value.0, form, value.1.mul(&scale)?))
}

/// Results that are alike to look up: their side, whether the value has no more digits than a product keeps, their
/// test's rule for units and their key
#[derive(Clone, PartialEq, Eq, Hash)]
struct Group {
    side: Side,
    exact: bool,
    rule: Option<&'static str>,
    key: Rc<str>,
}

fn exact(value: &Measure) -> bool {
    value.1.plus().is_some_and(|rounded| rounded == value.1)
}

/// The results of one test on one day, found by what a match compares, so that each is looked up and never compared
/// with every other
pub(super) struct Near {
    rules: Vec<Option<&'static str>>,
    at: HashMap<(Based, Code, Time), HashMap<Group, Vec<At>>>,
    /// How many groups and results have been looked at
    pub(super) work: u64,
}

/// Whether the pair of the results with these keys and imports has been answered
pub(super) type Decided<'a> =
    dyn FnMut(&Rc<str>, &Option<Imp>, &Rc<str>, &Option<Imp>) -> bool + 'a;

pub(super) struct Set<'a> {
    pub(super) labs: &'a [Series],
    pub(super) about: Vec<About>,
    pub(super) reads: Vec<Vec<Read>>,
}

impl<'a> Set<'a> {
    pub(super) fn of(labs: &'a [Series], names: &LabNames) -> Set<'a> {
        let about: Vec<About> = labs.iter().map(|s| About::of(s, names)).collect();
        let reads = labs
            .iter()
            .zip(&about)
            .map(|(series, about)| {
                let points = series.points.iter().enumerate();
                points
                    .filter(|_| !about.watch)
                    .map(|(n, point)| Read::of(series, n, point))
                    .collect()
            })
            .collect();
        Set { labs, about, reads }
    }

    pub(super) fn get(&self, at: At) -> Option<(&About, &Read)> {
        Some((self.about.get(at.0)?, self.reads.get(at.0)?.get(at.1)?))
    }

    fn tests(about: &About) -> Vec<Test> {
        let mut tests = vec![Test::Name(about.lower.clone())];
        tests.extend(about.code.clone().map(Test::Code));
        tests
    }

    /// The results of each day and test, for those that hold more than one side's
    fn buckets(&self) -> HashMap<(Rc<str>, Test), Vec<At>> {
        let mut out: HashMap<(Rc<str>, Test), Vec<At>> = HashMap::new();
        for (i, (about, reads)) in self.about.iter().zip(&self.reads).enumerate() {
            let tests = Set::tests(about);
            for (n, read) in reads.iter().enumerate() {
                for day in &read.days {
                    for test in &tests {
                        out.entry((day.clone(), test.clone()))
                            .or_default()
                            .push((i, n));
                    }
                }
            }
        }
        out.retain(|_, held| {
            let mut sides = held
                .iter()
                .filter_map(|&(i, _)| Some(side(self.about.get(i)?, i)));
            let first = sides.next();
            sides.any(|other| Some(other) != first)
        });
        out
    }

    pub(super) fn near(
        &self,
        held: &[At],
        leave: &HashSet<At>,
        also: Option<Option<&'static str>>,
    ) -> Near {
        let mut rules: Vec<Option<&'static str>> = also.into_iter().collect();
        for &(i, _) in held {
            if let Some(about) = self.about.get(i)
                && !rules.contains(&about.rule)
            {
                rules.push(about.rule);
            }
        }
        let mut near = Near {
            rules,
            at: HashMap::new(),
            work: 0,
        };
        for &place in held {
            let Some((about, read)) = self.get(place) else {
                continue;
            };
            let (Some(value), Some(when), Some(key), false) =
                (&read.value, &read.when, &read.key, leave.contains(&place))
            else {
                continue;
            };
            let mut times = vec![Time::Any(when.day.clone())];
            match &when.time {
                Some(time) if !when.only_date => match utc(time) {
                    None => times.push(Time::Wall(minute(time))),
                    Some(there) => {
                        times.push(Time::Both(minute(time)));
                        times.push(Time::Utc(minute(&there)));
                    }
                },
                _ => times.push(Time::Date(when.day.clone())),
            }
            let group = Group {
                side: side(about, place.0),
                exact: exact(value),
                rule: about.rule,
                key: key.clone(),
            };
            for &rule in &near.rules {
                let Some(form) = based(rule, about, value) else {
                    continue;
                };
                for code in [Code::Of(about.code.clone()), Code::Any] {
                    for time in &times {
                        near.at
                            .entry((form.clone(), code.clone(), time.clone()))
                            .or_default()
                            .entry(group.clone())
                            .or_default()
                            .push(place);
                    }
                }
            }
        }
        near
    }

    /// Put into `found` the results that match the one at `place` and come after it in import order
    /// (`skip(key, import)`: whether those with that key and import are left out)
    fn look(
        &self,
        near: &mut Near,
        place: At,
        skip: &mut dyn FnMut(&Rc<str>, &Option<Imp>) -> bool,
        found: &mut BTreeSet<At>,
    ) -> Result<(), LogicError> {
        let Some((about, read)) = self.get(place) else {
            return Ok(());
        };
        self.look_for(near, about, read, Some(place), skip, found)
    }

    /// [`Set::look`] for a result that is in the set (`at` its place), or for one that isn't, which comes before all
    /// in it: then the first of each list of those that match is found
    pub(super) fn look_for(
        &self,
        near: &mut Near,
        about: &About,
        read: &Read,
        at: Option<At>,
        skip: &mut dyn FnMut(&Rc<str>, &Option<Imp>) -> bool,
        found: &mut BTreeSet<At>,
    ) -> Result<(), LogicError> {
        let (Some(value), Some(when)) = (&read.value, &read.when) else {
            return Ok(());
        };
        let around = |m: i64| {
            let start = m - m.rem_euclid(DAY);
            start.max(m - WINDOW)..=(start + DAY - 1).min(m + WINDOW)
        };
        // a time with an offset is compared with another such in UTC, with any other as written
        let mut times = Vec::new();
        match &when.time {
            Some(time) if !when.only_date => {
                times.push(Time::Date(when.day.clone()));
                times.extend(around(minute(time)).map(Time::Wall));
                match utc(time) {
                    None => times.extend(around(minute(time)).map(Time::Both)),
                    Some(there) => times.extend(around(minute(&there)).map(Time::Utc)),
                }
            }
            _ => times.push(Time::Any(when.day.clone())),
        }
        let named = !about.lower.is_empty();
        let mut codes = Vec::new();
        match &about.code {
            Some(code) => {
                codes.push(Code::Of(Some(code.clone())));
                codes.extend(named.then_some(Code::Of(None)));
            }
            None => codes.extend(named.then_some(Code::Any)),
        }
        let own = at.map(|place| side(about, place.0));
        let mine = match at {
            Some(_) => order(&about.imp),
            None => -1,
        };
        let exactly = exact(value);
        for &rule in &near.rules {
            let Some(form) = based(rule, about, value) else {
                continue;
            };
            for code in &codes {
                for time in &times {
                    let slot = (form.clone(), code.clone(), time.clone());
                    let Some(groups) = near.at.get(&slot) else {
                        continue;
                    };
                    for (group, held) in groups {
                        near.work += 1;
                        if near.work > PAIRS_MOST {
                            return Err(LogicError::TooMuch(Limit::Pairs));
                        }
                        let Some(other) = held.first().and_then(|&(i, _)| self.about.get(i)) else {
                            continue;
                        };
                        let theirs = order(&other.imp);
                        if own.as_ref() == Some(&group.side)
                            || theirs < mine
                            || skip(&group.key, &other.imp)
                        {
                            continue;
                        }
                        let after = held.partition_point(|&q| Some(q) <= at);
                        // those before it are of the first series of the pair, whose rule holds
                        let mut from = after;
                        let mut to = after;
                        if theirs > mine && rule == group.rule && exactly {
                            from = 0;
                        }
                        if rule == about.rule && group.exact {
                            to = held.len();
                        }
                        let matching = held.get(from..to).unwrap_or_default();
                        match at {
                            Some(_) => found.extend(matching),
                            None => found.extend(matching.first()),
                        }
                    }
                }
            }
        }
        Ok(())
    }

    /// Every possible match, one at a time, in order: the result of the older import first. `leave`: results left out;
    /// `decided(key, import, key, import)`: whether a pair has been answered.
    pub(super) fn pairs(
        &self,
        leave: &HashSet<At>,
        mut decided: Option<&mut Decided<'_>>,
        take: &mut dyn FnMut(At, At) -> ControlFlow<()>,
    ) -> Result<(), LogicError> {
        let buckets = self.buckets();
        if buckets.is_empty() {
            return Ok(());
        }
        let mut near: HashMap<(Rc<str>, Test), Near> = HashMap::new();
        for (i, (about, reads)) in self.about.iter().zip(&self.reads).enumerate() {
            let tests = Set::tests(about);
            for (n, read) in reads.iter().enumerate() {
                let place = (i, n);
                let Some(key) = &read.key else { continue };
                if leave.contains(&place) {
                    continue;
                }
                let mut found = BTreeSet::new();
                for day in &read.days {
                    for test in &tests {
                        let at = (day.clone(), test.clone());
                        let Some(held) = buckets.get(&at) else {
                            continue;
                        };
                        let near = near
                            .entry(at)
                            .or_insert_with(|| self.near(held, leave, None));
                        let mut skip = |other: &Rc<str>, imp: &Option<Imp>| {
                            decided
                                .as_mut()
                                .is_some_and(|said| said(key, &about.imp, other, imp))
                        };
                        self.look(near, place, &mut skip, &mut found)?;
                    }
                }
                for other in found {
                    let (a, b) = if i < other.0 {
                        (place, other)
                    } else {
                        (other, place)
                    };
                    // the rule has the last word
                    let (Some((x, p)), Some((y, q))) = (self.get(a), self.get(b)) else {
                        continue;
                    };
                    if matched(x, p, y, q) && take(place, other).is_break() {
                        return Ok(());
                    }
                }
            }
        }
        Ok(())
    }
}
