//! The strengths a medication's title gives, and whether two titles give different ones: `_strengths`, `apart` and
//! `one_each` of `server/medications.py`.
//!
//! Python finds the numbers with patterns. Here they are a scanner of their own, so that no length of title is given up
//! on. Each function says which pattern it is.

use std::collections::{BTreeMap, BTreeSet, HashMap};
use std::hash::{Hash, Hasher};
use std::rc::Rc;
use std::sync::Arc;

use pycompat::float_repr;
use pycompat::number::{format_g, parse_float};
use pycompat::text::{Major, decimal, is_printable, is_space, is_word, lower, major};

use crate::keys::medication::{FORM, parts, word_spans};

/// The most characters of a strength that a schedule line keeps
const STRENGTH_MAX: usize = 60;
/// Different strengths of one medication current at once: more is no real list, and each different one stands
pub(super) const MANY: usize = 40;

/// A number a title gives with its unit, or what can't be read as one, as written
#[derive(Clone, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum Amount {
    /// The number's bits
    Number(u64),
    Text(Said),
}

/// A number as written, with the word said after it where that's held once for all the numbers it follows. Compared,
/// ordered and hashed as the one text of the two.
#[derive(Clone)]
pub struct Said {
    number: Box<str>,
    word: Option<Arc<str>>,
}

impl Said {
    fn whole(text: String) -> Said {
        Said {
            number: text.into(),
            word: None,
        }
    }

    fn parts(&self) -> [&str; 3] {
        match &self.word {
            Some(word) => [&self.number, " ", word],
            None => [&self.number, "", ""],
        }
    }

    fn pieces(&self) -> impl Iterator<Item = &[u8]> {
        let parts = self.parts().into_iter().map(str::as_bytes);
        parts.filter(|part| !part.is_empty())
    }
}

impl std::fmt::Display for Said {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        self.parts()
            .into_iter()
            .try_for_each(|part| f.write_str(part))
    }
}

impl PartialEq for Said {
    fn eq(&self, other: &Said) -> bool {
        self.cmp(other).is_eq()
    }
}

impl Eq for Said {}

impl PartialOrd for Said {
    fn partial_cmp(&self, other: &Said) -> Option<std::cmp::Ordering> {
        Some(self.cmp(other))
    }
}

impl Ord for Said {
    // piece by piece, which compares a long word as one block
    fn cmp(&self, other: &Said) -> std::cmp::Ordering {
        let (mut a, mut b) = (self.pieces(), other.pieces());
        let (mut x, mut y) = (a.next(), b.next());
        while let (Some(left), Some(right)) = (x, y) {
            let n = left.len().min(right.len());
            let (Some((left, more)), Some((right, over))) =
                (left.split_at_checked(n), right.split_at_checked(n))
            else {
                break;
            };
            match left.cmp(right) {
                std::cmp::Ordering::Equal => {}
                unlike => return unlike,
            }
            x = Some(more).filter(|m| !m.is_empty()).or_else(|| a.next());
            y = Some(over).filter(|o| !o.is_empty()).or_else(|| b.next());
        }
        x.is_some().cmp(&y.is_some())
    }
}

impl Hash for Said {
    fn hash<H: Hasher>(&self, state: &mut H) {
        // of the one text, joined for as long as this takes
        self.to_string().hash(state);
    }
}

/// The type's name only: it holds what a record says
impl std::fmt::Debug for Amount {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Amount")
    }
}

impl Amount {
    fn of(x: f64) -> Amount {
        Amount::Number(x.to_bits())
    }

    fn number(&self) -> Option<f64> {
        match self {
            Amount::Number(bits) => Some(f64::from_bits(*bits)),
            Amount::Text(_) => None,
        }
    }

    /// `f"{n * times:.6g}"` read again; what can't be read stays, with the unit after it
    fn times(&self, times: f64, unit: Option<&Arc<str>>) -> Amount {
        match self.number() {
            Some(x) => Amount::of(six(x * times)),
            None => self.said_with(unit),
        }
    }

    /// `f"{n} {word}"`
    fn said_with(&self, unit: Option<&Arc<str>>) -> Amount {
        let number = match self {
            Amount::Number(bits) => float_repr(f64::from_bits(*bits)),
            Amount::Text(said) => said.to_string(),
        };
        Amount::Text(Said {
            number: number.into(),
            word: Some(unit.cloned().unwrap_or_else(|| "None".into())),
        })
    }
}

/// `float(f"{x:.6g}")`
fn six(x: f64) -> f64 {
    parse_float(&format_g(x, 6)).unwrap_or(x)
}

/// A title's numbers by their kind, each kind's in the order of the title's ingredients
#[derive(Clone, Default, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub struct Strengths(BTreeMap<&'static str, Vec<Amount>>);

/// The type's name only: it holds what a record says
impl std::fmt::Debug for Strengths {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Strengths")
    }
}

impl Strengths {
    /// Each kind and its numbers
    pub fn kinds(&self) -> impl Iterator<Item = (&'static str, &[Amount])> {
        self.0
            .iter()
            .map(|(&kind, values)| (kind, values.as_slice()))
    }

    /// The strength written one way ("10mg", "" with none), as a schedule line keeps it: `strength_said`
    pub fn said(&self) -> String {
        let (mut out, mut left) = (String::new(), STRENGTH_MAX);
        // no more is read than is kept: a long word may follow each of many numbers
        let mut put = |text: &str| {
            for c in text.chars().filter(|&c| is_printable(c)).take(left) {
                out.push(c);
                left -= 1;
            }
        };
        for (at, (kind, values)) in self.kinds().enumerate() {
            if at > 0 {
                put(" ");
            }
            for (n, value) in values.iter().enumerate() {
                if n > 0 {
                    put(",");
                }
                match value {
                    Amount::Number(bits) => put(&format_g(f64::from_bits(*bits), 6)),
                    Amount::Text(said) => said.parts().into_iter().for_each(&mut put),
                }
            }
            put(kind);
        }
        out
    }

    fn add(&mut self, kind: &'static str, values: impl IntoIterator<Item = Amount>) {
        self.0.entry(kind).or_default().extend(values);
    }

    fn last(&self, kind: &str) -> Option<f64> {
        self.0.get(kind)?.last()?.number()
    }

    /// Whether there is a kind that is a strength ("ml" and "h" are a size or a time)
    fn strong(&self) -> bool {
        self.0.keys().any(|kind| is_strength(kind))
    }
}

/// The kinds that are a strength
fn is_strength(kind: &str) -> bool {
    matches!(kind, "mg" | "unit" | "%" | "meq" | "mmol" | "" | "?")
}

/// `_UNITS`: the kind of a unit's word and what its numbers are multiplied by
fn unit_of(word: &str) -> Option<(&'static str, f64)> {
    Some(match word {
        "mg" | "mgs" | "milligram" | "milligrams" => ("mg", 1.0),
        "mcg" | "mcgs" | "µg" | "μg" | "ug" | "microgram" | "micrograms" => ("mg", 0.001),
        "g" | "gm" | "gms" | "gram" | "grams" => ("mg", 1000.0),
        "u" | "unit" | "units" | "unt" | "iu" | "[iu]" | "ui" | "ie" => ("unit", 1.0),
        "%" | "percent" => ("%", 1.0),
        "meq" | "meqs" => ("meq", 1.0),
        "mmol" => ("mmol", 1.0),
        "ml" | "mls" | "milliliter" | "milliliters" | "cc" => ("ml", 1.0),
        "h" | "hr" | "hrs" | "hour" | "hours" => ("h", 1.0),
        _ => return None,
    })
}

/// `_COUNT`: how many there are of it, not how strong
fn is_count(word: &str) -> bool {
    const COUNTS: [&str; 33] = [
        "caplet", "caplets", "ct", "count", "qty", "day", "days", "supply", "dose", "doses",
        "pack", "packs", "pk", "pkg", "ea", "each", "refill", "refills", "pen", "pens", "kwikpen",
        "kwikpens", "flexpen", "flexpens", "vial", "vials", "syringe", "syringes", "bottle",
        "bottles", "patches", "puff", "puffs",
    ];
    FORM.contains(&word)
        || COUNTS.contains(&word)
        || matches!(word, "spray" | "sprays")
        || word
            .strip_prefix("actuat")
            .is_some_and(|rest| rest.chars().all(is_word))
}

fn at(text: &[char], i: usize) -> Option<char> {
    text.get(i).copied()
}

fn past(text: &[char], mut i: usize, of: impl Fn(char) -> bool) -> usize {
    while at(text, i).is_some_and(&of) {
        i += 1;
    }
    i
}

fn stands(text: &[char], i: usize, word: &str) -> bool {
    word.chars()
        .enumerate()
        .all(|(n, c)| at(text, i + n) == Some(c))
}

fn word_ends(text: &[char], i: usize) -> bool {
    !at(text, i).is_some_and(is_word)
}

fn piece(text: &[char], from: usize, to: usize) -> String {
    text.get(from..to).unwrap_or_default().iter().collect()
}

/// `[\d¼-¾⅐-⅞]`
fn is_digit(c: char) -> bool {
    decimal(c).is_some() || matches!(c, '\u{bc}'..='\u{be}' | '\u{2150}'..='\u{215e}')
}

/// A match of `_NUMBER`: places in characters
struct Found {
    start: usize,
    /// After a "/" or "per"
    per: bool,
    number: usize,
    number_end: usize,
    word: Option<String>,
    end: usize,
}

/// `[.,]?{D}+(?:[.,]{D}+)*` at `i`: where it ends
fn number_at(text: &[char], i: usize) -> Option<usize> {
    let mark = |i| matches!(at(text, i), Some('.' | ','));
    let first = if mark(i) { i + 1 } else { i };
    if !at(text, first).is_some_and(is_digit) {
        return None;
    }
    let mut end = past(text, first, is_digit);
    while mark(end) && at(text, end + 1).is_some_and(is_digit) {
        end = past(text, end + 1, is_digit);
    }
    Some(end)
}

/// `(?:\s*-?\s*(\[iu\]|%|international\s+units?|[^\W\d_]+))?` at `i`: where the unit's word starts and ends
fn unit_at(text: &[char], i: usize) -> Option<(usize, usize)> {
    let mut from = past(text, i, is_space);
    if at(text, from) == Some('-') {
        from = past(text, from + 1, is_space);
    }
    if stands(text, from, "[iu]") {
        return Some((from, from + 4));
    }
    if at(text, from) == Some('%') {
        return Some((from, from + 1));
    }
    if stands(text, from, "international") {
        let space = from + "international".len();
        let next = past(text, space, is_space);
        if next > space && stands(text, next, "unit") {
            let end = next + 4;
            return Some((from, end + usize::from(at(text, end) == Some('s'))));
        }
    }
    let letter = |c: char| is_word(c) && decimal(c).is_none() && c != '_';
    let end = past(text, from, letter);
    (end > from).then_some((from, end))
}

/// Where the number after a "/" or "per" at `i` starts
fn after_per(text: &[char], i: usize) -> Option<usize> {
    let mark = if at(text, i) == Some('/') {
        i + 1
    } else if stands(text, i, "per")
        && !i
            .checked_sub(1)
            .and_then(|i| at(text, i))
            .is_some_and(is_word)
        && word_ends(text, i + 3)
    {
        i + 3
    } else {
        return None;
    };
    Some(past(text, mark, is_space))
}

/// `_NUMBER.finditer`
fn numbers(text: &[char]) -> Vec<Found> {
    let mut out = Vec::new();
    let mut i = 0;
    while i < text.len() {
        let prefixed = after_per(text, i).and_then(|n| Some((true, n, number_at(text, n)?)));
        let Some((per, number, number_end)) =
            prefixed.or_else(|| Some((false, i, number_at(text, i)?)))
        else {
            i += 1;
            continue;
        };
        let unit = unit_at(text, number_end);
        let end = unit.map_or(number_end, |(_, end)| end);
        out.push(Found {
            start: i,
            per,
            number,
            number_end,
            word: unit.map(|(from, to)| piece(text, from, to)),
            end,
        });
        i = end;
    }
    out
}

/// `_PER_ONE.match` at `i`, as the kind it makes: `\s*(?:/|per\b)\s*(ml|gm?)\b`
fn per_one(text: &[char], i: usize) -> Option<&'static str> {
    let from = past(text, i, is_space);
    let mark = if at(text, from) == Some('/') {
        from + 1
    } else if stands(text, from, "per") && word_ends(text, from + 3) {
        from + 3
    } else {
        return None;
    };
    let unit = past(text, mark, is_space);
    [("ml", "/ml"), ("gm", "/g"), ("g", "/g")]
        .into_iter()
        .find(|(word, _)| stands(text, unit, word) && word_ends(text, unit + word.len()))
        .map(|(_, kind)| kind)
}

/// `_JOINED.fullmatch` of what stands between two places
fn joined(text: &[char], from: usize, to: usize) -> bool {
    let mark = past(text, from, is_space);
    mark < to
        && matches!(
            at(text, mark),
            Some('/' | '+' | '&' | ',' | '–' | '—' | '-')
        )
        && past(text, mark + 1, is_space) >= to
}

/// `_number`: a number as a title writes it, none where it can't be told which it is
fn number(said: &[char]) -> Option<f64> {
    let digit = |c: &char| decimal(*c).is_some();
    // [1-9]\d{0,2}, then groups of three digits after `mark`: how much is left, and how many groups there were
    let grouped = |mark: char| {
        let head = said.iter().take_while(|c| digit(c)).count();
        if !(1..=3).contains(&head) || !matches!(said.first(), Some('1'..='9')) {
            return None;
        }
        let mut rest = said.get(head..)?;
        let mut groups = 0;
        while let Some((group, left)) = rest.split_at_checked(4)
            && group.first() == Some(&mark)
            && group.iter().skip(1).all(digit)
        {
            rest = left;
            groups += 1;
        }
        (groups > 0).then_some(rest)
    };
    let mut text: String = said.iter().collect();
    match grouped(',') {
        Some([]) => text = text.replace(',', ""),
        Some(['.', rest @ ..]) if !rest.is_empty() && rest.iter().all(digit) => {
            text = text.replace(',', "");
        }
        _ if grouped('.').is_some_and(<[char]>::is_empty) => return None,
        _ => {}
    }
    parse_float(&text.replace(',', ".")).filter(|&x| x < f64::INFINITY)
}

/// The strengths a title gives: `_strengths`
pub fn strengths(title: &str) -> Strengths {
    let text: Vec<char> = lower(title).chars().collect();
    let (names, cut) = parts(&text);
    // the words of the medication's own name are no numbers of it
    let mut named: Vec<char> = Vec::with_capacity(text.len());
    let head = text.get(..cut).unwrap_or_default();
    let mut from = 0;
    for (start, end) in word_spans(head) {
        named.extend_from_slice(head.get(from..start).unwrap_or_default());
        named.push(' ');
        from = end;
    }
    named.extend_from_slice(head.get(from..).unwrap_or_default());
    named.extend_from_slice(text.get(cut..).unwrap_or_default());
    let text = named;

    let mut out = Strengths::default();
    // counts, and numbers before one with their unit ("5-20 mg")
    let (mut counts, mut wait) = (Vec::new(), Vec::<Amount>::new());
    let mut last: Option<(usize, bool)> = None;
    for m in numbers(&text) {
        let before = text
            .get(m.start.saturating_sub(2)..m.start)
            .unwrap_or_default();
        if let Some((end, _)) = last
            && !wait.is_empty()
            && !joined(&text, end, m.number)
        {
            out.add("", std::mem::take(&mut wait));
        }
        let said = text.get(m.number..m.number_end).unwrap_or_default();
        let word = m.word.as_deref();
        let international = word.is_some_and(|w| w.starts_with("international"));
        let (kind, times) = match word.and_then(unit_of) {
            Some((kind, times)) => (Some(kind), times),
            None => (international.then_some("unit"), 1.0),
        };
        let v = match number(said) {
            Some(x) => Amount::of(six(x * times)),
            None => Amount::Text(Said::whole(format!(
                "{} {}",
                said.iter().collect::<String>(),
                word.unwrap_or("None")
            ))),
        };
        let lettered = before.last().is_some_and(|&c| major(c) == Major::L);
        let per_of_last = m.per
            && last.is_some_and(|(end, worded)| {
                worded && piece(&text, end, m.start).chars().all(is_space)
            });
        if !m.per && lettered {
            // part of a word that isn't in the name
            let before: String = before.iter().collect();
            if before.trim_matches(is_space) == "x" {
                counts.push(v);
            } else {
                let said: String = said.iter().collect();
                let whole = format!("{before}{said} {}", word.unwrap_or("None"));
                out.add("?", [Amount::Text(Said::whole(whole))]);
            }
        } else if let Some(kind) = kind.filter(|k| per_of_last && !is_strength(k)) {
            let kind_per = if kind == "ml" { "/ml" } else { "/h" };
            let size = v.number();
            out.add(kind_per, [v]);
            if kind == "ml"
                && let (Some(mg), Some(ml)) = (out.last("mg"), size)
                && ml != 0.0
            {
                out.add("%", [Amount::of(six(mg / ml / 10.0))]);
            }
        } else if let Some(kind) = kind {
            let value = v.number();
            let unit: Option<Arc<str>> = word.map(Into::into);
            let mut all: Vec<Amount> = wait
                .drain(..)
                .map(|n| n.times(times, unit.as_ref()))
                .collect();
            all.push(v);
            out.add(kind, all);
            if let Some(one) = per_one(&text, m.end) {
                out.add(one, [Amount::of(1.0)]);
                if let (true, Some(value)) = (kind == "mg", value) {
                    out.add("%", [Amount::of(six(value / 10.0))]);
                }
            }
        } else if let Some(word) = word {
            if is_count(word) {
                if wait.is_empty() {
                    counts.push(v);
                } else {
                    wait.push(v);
                    out.add("", std::mem::take(&mut wait));
                }
            } else {
                wait.push(v);
                let word: Arc<str> = word.into();
                let all: Vec<Amount> = wait.drain(..).map(|n| n.said_with(Some(&word))).collect();
                out.add("?", all);
            }
        } else {
            let end = before.iter().rposition(|&c| !is_space(c));
            if end.and_then(|i| before.get(i)) == Some(&'#') {
                counts.push(v);
            } else {
                wait.push(v);
            }
        }
        last = Some((m.end, word.is_some()));
    }
    if !wait.is_empty() {
        out.add("", wait);
    }
    if !counts.is_empty() && !out.strong() {
        out.add("", counts);
    }
    // a combination's numbers are in the order of its ingredients' names
    let mut order: Vec<usize> = (0..names.len()).collect();
    order.sort_by_key(|&i| names.get(i));
    if names.len() > 1 {
        for values in out.0.values_mut() {
            if values.len() == names.len() {
                *values = order
                    .iter()
                    .filter_map(|&i| values.get(i).cloned())
                    .collect();
            }
        }
    }
    out
}

/// The numbers, each once, in the order they are first given
fn once(values: &[Amount]) -> Vec<Amount> {
    let mut seen = BTreeSet::new();
    values.iter().filter(|&v| seen.insert(v)).cloned().collect()
}

/// `_alike`: the same numbers of one kind, one of them said twice or not ("50 mcg (0.05 mg)")
fn alike(a: &[Amount], b: &[Amount]) -> bool {
    if a == b {
        return true;
    }
    let (first, second) = (once(a), once(b));
    first == second && a.len() != b.len() && a.len().min(b.len()) == first.len()
}

/// Whether two titles of one medication give different strengths. One that gives no number isn't another. Else they're
/// the same only where they share a kind of strength and every kind both give is the same, numbers without a unit are
/// ones the other gives, and what can't be read is in both.
pub fn apart(a: &Strengths, b: &Strengths) -> bool {
    if a.0.is_empty() || b.0.is_empty() || a == b {
        return false;
    }
    if a.0.get("?") != b.0.get("?") {
        return true;
    }
    let shared = || {
        a.0.iter()
            .filter_map(|(kind, x)| Some((*kind, x, b.0.get(kind)?)))
    };
    if shared().any(|(_, x, y)| !alike(x, y)) {
        return true;
    }
    for (x, y) in [(a, b), (b, a)] {
        if let Some(bare) = x.0.get("")
            && !y.0.contains_key("")
        {
            // (not the percentage worked out from "mg/mL", which the title doesn't say)
            let worked = y.0.contains_key("/ml") || y.0.contains_key("/g");
            return !y
                .0
                .iter()
                .any(|(&kind, v)| is_strength(kind) && !(kind == "%" && worked) && alike(bare, v));
        }
    }
    !shared().any(|(kind, ..)| is_strength(kind))
}

/// A kind's numbers, each once: what `_Near` finds strengths by
type Numbers = Option<Arc<[Amount]>>;

/// `_Near`: the strengths added that may be the same as another: those with some of its numbers, or none at all. Each is
/// known by the number it is added with.
#[derive(Default)]
pub(super) struct Near {
    by: HashMap<Numbers, Vec<usize>>,
    /// The keys of `by`, in the order they came
    keys: Vec<Numbers>,
}

impl Near {
    fn each(x: &Strengths) -> BTreeSet<Numbers> {
        x.0.values().map(|v| Some(once(v).into())).collect()
    }

    pub(super) fn add(&mut self, x: &Strengths, id: usize) {
        let mut each = Near::each(x);
        if each.is_empty() {
            each.insert(None);
        }
        for key in each {
            if !self.by.contains_key(&key) {
                self.keys.push(key.clone());
            }
            self.by.entry(key).or_default().push(id);
        }
    }

    /// Those that may be the same as `x`, some of them more than once
    pub(super) fn find(&self, x: &Strengths) -> impl Iterator<Item = usize> + '_ {
        let (all, some) = if x.0.is_empty() {
            (Some(&self.keys), None)
        } else {
            let mut each = Near::each(x);
            each.insert(None);
            (None, Some(each))
        };
        let all = all.into_iter().flatten();
        let some = some.into_iter().flatten();
        all.filter_map(|key| self.by.get(key))
            .chain(some.filter_map(|key| self.by.get(&key)))
            .flatten()
            .copied()
    }
}

/// `x.items() <= k.items()`
fn within(x: &Strengths, k: &Strengths) -> bool {
    x.0.iter()
        .all(|(kind, values)| k.0.get(kind) == Some(values))
}

/// Of the titles of some spans, each with the number of those it is listed together with, which stand: the first of
/// each strength. The same prescription as two sources list it is one; one with no strength, or part of it, doesn't
/// stand for two that differ; those listed together with one that stands, stand too.
pub fn one_each(listed: &[(&str, Option<u32>)]) -> Vec<bool> {
    // the first of each strength in the same numbers: another adds nothing
    let mut seen = BTreeSet::new();
    let first: Vec<(usize, Rc<Strengths>)> = listed
        .iter()
        .enumerate()
        .filter_map(|(at, (title, _))| {
            let x = Rc::new(strengths(title));
            seen.insert(Rc::clone(&x)).then_some((at, x))
        })
        .collect();
    let mut every = Near::default();
    for (i, (_, x)) in first.iter().enumerate() {
        every.add(x, i);
    }
    let of = |i: usize| first.get(i).map(|(_, x)| x.as_ref());
    let mut kept = Near::default();
    let mut stand = vec![false; listed.len()];
    for (i, (at, x)) in first.iter().enumerate() {
        let stands_for = |k: &Strengths| {
            !apart(x, k)
                && (within(x, k)
                    || !every
                        .find(k)
                        .filter_map(of)
                        .any(|o| apart(x, o) && !apart(k, o)))
        };
        if first.len() > MANY || !kept.find(x).filter_map(of).any(stands_for) {
            if let Some(slot) = stand.get_mut(*at) {
                *slot = true;
            }
            kept.add(x, i);
        }
    }
    let groups: BTreeSet<u32> = listed
        .iter()
        .zip(&stand)
        .filter_map(|(&(_, together), &stands)| together.filter(|_| stands))
        .collect();
    listed
        .iter()
        .zip(stand)
        .map(|(&(_, together), stands)| stands || together.is_some_and(|g| groups.contains(&g)))
        .collect()
}
