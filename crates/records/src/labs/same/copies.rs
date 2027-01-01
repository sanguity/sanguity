//! One result twice, not linked: each copy is given the range and flag of the one result

use super::{
    At, Imp, Numbered, PAIRS_MOST, give, imp_of, imp_value, int, ref_of, result_key, said,
    same_said, written,
};
use crate::calc::ranges::{Copied, copies as copied};
use crate::calc::units::{self, text_of, truthy};
use crate::error::{Limit, LogicError};
use crate::labs::ranges::still_critical;
use crate::snapshot::ctx::Ctx;
use crate::snapshot::records::{Map, Point, Records, Series};
use indexmap::IndexMap;
use pycompat::decimal::Dec;
use pycompat::json::{Value, py_str};
use pycompat::text::strip;
use std::collections::{BTreeSet, HashMap, HashSet};
use std::rc::Rc;
use vault::password::Pepper;

/// A number as a dict's key: equal when Python says the numbers are
#[derive(PartialEq, Eq, Hash)]
enum Number {
    Finite(Dec),
    Above,
    Below,
}

/// What two copies of a result share: lab, unit, time, number and value as given
#[derive(PartialEq, Eq, Hash)]
struct Copy_ {
    /// The name, and what the series holds of it: nothing where it has none
    name: (Box<str>, Option<String>),
    unit: String,
    t: Box<str>,
    number: Option<Number>,
    shown: String,
}

fn copy_of(series: &Series, point: &Point) -> Option<Copy_> {
    let number = match &*written(point) {
        Value::Null => None,
        whole @ Value::Int(_) => Some(Number::Finite(Dec::parse(&py_str(whole))?)),
        Value::Float(x) | Value::Decimal(x, _) => Some(match Dec::of_f64(*x) {
            Some(exact) => Number::Finite(exact),
            None if *x > 0.0 => Number::Above,
            None if *x < 0.0 => Number::Below,
            None => return None, // not a number: equal to none
        }),
        _ => None,
    };
    let odd = |key: &str| match series.rest.get(key) {
        Some(value) if truthy(Some(value)) => format!("\0{}", py_str(value)),
        _ => String::new(),
    };
    Some(Copy_ {
        name: (
            series.name.clone(),
            series
                .rest
                .get("name")
                .filter(|held| **held != Value::Null)
                .map(py_str),
        ),
        unit: match &series.unit {
            Some(unit) => unit.to_string(),
            None => odd("unit"),
        },
        t: point.t.clone(),
        number,
        shown: strip(&text_of(point.rest.get(5))).to_owned(),
    })
}

/// What each point of a series says of the result it is a copy of
fn mark(
    series: &mut Series,
    key: &'static str,
    (i, n): At,
    value: Value,
    fresh: &mut HashSet<(usize, &'static str)>,
) {
    if fresh.insert((i, key)) && !matches!(series.rest.get(key), Some(Value::Object(_))) {
        series.rest.insert(key, Value::Object(Map::new()));
    }
    if let Some(Value::Object(marks)) = series.rest.get_mut(key) {
        marks.insert(n.to_string(), value);
    }
}

/// One of a result's copies: its place, what it says of its range and flag, and its key and import
struct Member {
    at: At,
    said: Copied,
    who: Option<(Rc<str>, Option<Imp>)>,
}

/// Which of the copies were said not to be which: by each one's number
fn foes(
    members: &[Member],
    apart: &BTreeSet<String>,
    pepper: &Pepper,
    numbered: &mut Numbered,
    compared: &mut u64,
) -> Result<HashMap<u32, HashSet<u32>>, LogicError> {
    let mut held: IndexMap<u32, (&Rc<str>, &Option<Imp>)> = IndexMap::new();
    for member in members {
        if let Some((key, imp)) = &member.who {
            held.insert(numbered.number(key, imp), (key, imp));
        }
    }
    let many = held.len() as u64;
    *compared = compared.saturating_add(many.saturating_mul(many.saturating_sub(1)) / 2);
    if *compared > PAIRS_MOST {
        return Err(LogicError::TooMuch(Limit::Pairs));
    }
    let mut out: HashMap<u32, HashSet<u32>> = HashMap::new();
    for (at, (&a, &(ka, ia))) in held.iter().enumerate() {
        for (&b, &(kb, ib)) in held.iter().skip(at + 1) {
            if apart.contains(&ref_of(pepper, ka, ia, kb, ib)) {
                out.entry(a).or_default().insert(b);
                out.entry(b).or_default().insert(a);
            }
        }
    }
    Ok(out)
}

/// Which results a result's copies are: by their own ranges, and by what the person said. Each copy joins the first
/// result (in import order) whose every copy its range agrees with and none of which it was said not to be.
fn results(
    members: &[Member],
    foes: &HashMap<u32, HashSet<u32>>,
    numbered: &mut Numbered,
) -> Vec<Vec<usize>> {
    type Range = Option<(Option<u64>, Option<u64>, String)>;
    let bits = |v: &Value| units::number(v).map(|x| (x + 0.0).to_bits());
    let mut results: Vec<(Vec<usize>, HashSet<u32>)> = Vec::new();
    // the results by the range their copies give (None: none yet), each list in order
    let mut ranged: HashMap<Range, BTreeSet<usize>> = HashMap::new();
    for (m, member) in members.iter().enumerate() {
        let said = &member.said;
        let range: Range = (said.lo != Value::Null || said.hi != Value::Null)
            .then(|| (bits(&said.lo), bits(&said.hi), said.edge.clone()));
        let who = member
            .who
            .as_ref()
            .map(|(key, imp)| numbered.number(key, imp));
        let foe = who.and_then(|who| foes.get(&who));
        let joins = |k: &usize| {
            foe.is_none_or(|foe| results.get(*k).is_some_and(|(_, has)| foe.is_disjoint(has)))
        };
        let k = match &range {
            None => (0..results.len()).find(joins),
            Some(_) => {
                let own = ranged.get(&range).into_iter().flatten().copied();
                let open = ranged.get(&None).into_iter().flatten().copied();
                let mut own = own.filter(joins);
                let mut open = open.filter(joins);
                match (own.next(), open.next()) {
                    (Some(a), Some(b)) => Some(a.min(b)),
                    (a, b) => a.or(b),
                }
            }
        };
        let k = match k {
            Some(k) => {
                if range.is_some() && ranged.get_mut(&None).is_some_and(|open| open.remove(&k)) {
                    ranged.entry(range).or_default().insert(k);
                }
                k
            }
            None => {
                results.push((Vec::new(), HashSet::new()));
                ranged.entry(range).or_default().insert(results.len() - 1);
                results.len() - 1
            }
        };
        if let Some((held, has)) = results.get_mut(k) {
            held.push(m);
            has.extend(who);
        }
    }
    results.into_iter().map(|(held, _)| held).collect()
}

/// Two copies of one result still shown apart (from two imports not linked as the same result, or twice from one): the
/// same lab and unit, time, value and value as given. Each is given the range and flag of the one result: the first
/// copy's own, what it lacks from the others'. Copies are one result only where their own ranges agree or one has none,
/// and never two the person said aren't the same (`apart`: their pair hashes). Where a time's copies are more than one
/// result, each series says which its results are in ("apart"), and a copy given another's range says whose
/// ("rangeFrom").
pub fn copies(
    records: &mut Records,
    apart: &BTreeSet<String>,
    ctx: &Ctx,
) -> Result<(), LogicError> {
    let mut alike: IndexMap<Copy_, Vec<At>> = IndexMap::new();
    for (i, series) in records.labs.iter().enumerate() {
        if truthy(series.rest.get("watch")) {
            continue;
        }
        for (n, point) in series.points.iter().enumerate() {
            if let Some(copy) = copy_of(series, point) {
                alike.entry(copy).or_default().push((i, n));
            }
        }
    }
    let mut numbered = Numbered::default();
    let mut fresh = HashSet::new();
    let mut compared = 0;
    for group in alike.into_values().filter(|g| g.len() > 1) {
        let members: Vec<Member> = group
            .iter()
            .filter_map(|&(i, n)| {
                let series = records.labs.get(i)?;
                let who = match apart.is_empty() {
                    true => None,
                    false => result_key(series, n)
                        .map(|key| (Rc::from(key), imp_of(series.rest.get("imp")))),
                };
                Some(Member {
                    at: (i, n),
                    said: said(series.points.get(n)?),
                    who,
                })
            })
            .collect();
        let foes = foes(&members, apart, ctx.pepper, &mut numbered, &mut compared)?;
        let results = results(&members, &foes, &mut numbered);
        if results.len() > 1 {
            for (k, result) in results.iter().enumerate() {
                for &m in result {
                    let Some(&Member { at: (i, n), .. }) = members.get(m) else {
                        continue;
                    };
                    if let Some(series) = records.labs.get_mut(i) {
                        mark(series, "apart", (i, n), int(k as i64), &mut fresh);
                    }
                }
            }
        }
        for result in results.iter().filter(|r| r.len() > 1) {
            let mut held = result.iter().filter_map(|&m| members.get(m));
            let Some(mut got) = held.next().map(|m| m.said.clone()) else {
                continue;
            };
            for member in held {
                got = copied(&got, &member.said);
            }
            let ranged = |c: &Copied| c.lo != Value::Null || c.hi != Value::Null;
            // the import whose copy's report gave the range, for a copy whose own gave none
            let source = result
                .iter()
                .filter_map(|&m| members.get(m))
                .find(|m| ranged(&m.said))
                .and_then(|m| records.labs.get(m.at.0))
                .map_or(Value::Null, imp_value);
            for member in result.iter().filter_map(|&m| members.get(m)) {
                let (i, n) = member.at;
                let Some(series) = records.labs.get_mut(i) else {
                    continue;
                };
                if !ranged(&member.said) && ranged(&got) {
                    mark(series, "rangeFrom", (i, n), source.clone(), &mut fresh);
                }
                if same_said(&member.said, &got) {
                    continue;
                }
                if let Some(point) = series.points.get_mut(n) {
                    let had = text_of(point.rest.get(4));
                    give(point, &got, still_critical(&got.flag, &[&had]));
                }
            }
        }
    }
    Ok(())
}
