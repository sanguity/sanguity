//! Which claim a row is: the words a provider or payee is known by, what a claim's status says, the pairing of payments,
//! bills and claims, and the limit on the work of it

use std::borrow::Cow;
use std::cmp::Reverse;
use std::collections::{BTreeMap, BTreeSet, BinaryHeap};
use std::rc::Rc;

use pycompat::date::Date;
use pycompat::json::{Int, Value, py_str};
use pycompat::text::{first, is_space, is_word, join_words, lower};

use crate::error::{Limit, LogicError};

/// The days a payment may be before and after the claim or bill it paid
pub const MATCH_BEFORE: i64 = 3;
pub const MATCH_AFTER: i64 = 180;
/// The words of a payee or provider compared
const MAX_WORDS: usize = 32;
/// The characters of a payee or provider those are looked for in
const MAX_NAME: usize = 4096;
/// The free payments to a payee alike looked at for a bill or a share paid in parts
const MAX_PARTS: usize = 1000;
/// The most steps of pairing, adding up and looking for one profile's costs
const MAX_STEPS: u64 = 50_000_000;
/// The most bytes one profile's costs copy from one row into many
const MAX_COPIED: usize = 64 << 20;
/// The bytes that indexes over the records may hold at one time
const MAX_HELD: usize = 256 << 20;

// What an entry of each index holds at most, measured where a pointer is 64 bits: no less than where it is 32
/// A place of an item under an amount, a day and a word, with its cursor and its day
const HELD_FILED: usize = 192;
/// A claim under one of its provider's words, in the sums of a day
pub(crate) const HELD_CLAIM_WORD: usize = 320;
/// A payment under one of its payee's words
const HELD_PART: usize = 256;
/// Two payments that may be one
pub(crate) const HELD_PAIR: usize = 128;
/// What is asked again of a claim or its bill
pub(crate) const HELD_ASK: usize = 448;

/// What is left of the work the costs of a profile may take, and of the bytes they may copy
pub struct Work {
    steps: u64,
    bytes: usize,
    held: usize,
}

impl Default for Work {
    fn default() -> Work {
        Work::new(MAX_STEPS, MAX_COPIED)
    }
}

impl Work {
    pub fn new(steps: u64, bytes: usize) -> Work {
        Work {
            steps,
            bytes,
            held: MAX_HELD,
        }
    }

    /// The same, indexes holding `held` bytes at one time
    #[must_use]
    pub fn holding(mut self, held: usize) -> Work {
        self.held = held;
        self
    }

    /// Takes `n` bytes of an index that is about to be built
    pub fn hold(&mut self, n: usize) -> Result<(), LogicError> {
        let left = self.held.checked_sub(n);
        self.held = left.ok_or(LogicError::TooMuch(Limit::Costs))?;
        Ok(())
    }

    /// Gives back what an index held, once it is gone
    pub fn release(&mut self, n: usize) {
        self.held = self.held.saturating_add(n);
    }

    /// Takes `n` steps; an error where there aren't that many left
    pub fn step(&mut self, n: usize) -> Result<(), LogicError> {
        let n = u64::try_from(n).unwrap_or(u64::MAX);
        let left = self.steps.checked_sub(n);
        self.steps = left.ok_or(LogicError::TooMuch(Limit::Costs))?;
        Ok(())
    }

    /// Takes `n` bytes that are about to be copied
    pub fn copy(&mut self, n: usize) -> Result<(), LogicError> {
        let left = self.bytes.checked_sub(n);
        self.bytes = left.ok_or(LogicError::TooMuch(Limit::Costs))?;
        Ok(())
    }

    /// A value copied, paid for first
    pub fn copied(&mut self, value: Option<&Value>) -> Result<Value, LogicError> {
        match value {
            Some(value) => {
                self.copy(size(value))?;
                Ok(value.clone())
            }
            None => Ok(Value::Null),
        }
    }
}

/// About the bytes a copy of a value takes
pub(crate) fn size(value: &Value) -> usize {
    let own = std::mem::size_of::<Value>();
    own + match value {
        Value::Str(text) => text.len(),
        Value::Array(items) => items.iter().map(size).sum(),
        Value::Object(map) => map.iter().map(|(k, v)| k.as_str().len() + size(v)).sum(),
        _ => 0,
    }
}

/// Whether Python takes the value for true
pub(crate) fn truthy(value: Option<&Value>) -> bool {
    match value {
        None | Some(Value::Null) => false,
        Some(Value::Bool(b)) => *b,
        Some(Value::Int(n)) => *n != Int::Small(0),
        Some(Value::Float(x) | Value::Decimal(x, _)) => *x != 0.0,
        Some(Value::Str(s)) => !s.is_empty(),
        Some(Value::Array(items)) => !items.is_empty(),
        Some(Value::Object(map)) => !map.is_empty(),
    }
}

/// Python's `str(value)`, an absent one as `None`
pub(crate) fn said(value: Option<&Value>) -> Cow<'_, str> {
    match value {
        Some(Value::Str(s)) => Cow::Borrowed(s),
        Some(value) => Cow::Owned(py_str(value)),
        None => Cow::Borrowed("None"),
    }
}

/// `str(value or "")`
pub(crate) fn said_or_empty(value: Option<&Value>) -> Cow<'_, str> {
    if truthy(value) {
        said(value)
    } else {
        Cow::Borrowed("")
    }
}

/// The day `str(value)[:10]` names
pub(crate) fn day(value: Option<&Value>) -> Option<i64> {
    Date::parse(first(&said(value), 10)).map(|d| d.ordinal())
}

// ---------------------------------------------------------------- patterns

/// Whether `c` is the ASCII letter `want` as Python's `re.I` matches it: "ſ" is an "s", "İ" and "ı" an "i"
fn letter(c: char, want: char) -> bool {
    c.eq_ignore_ascii_case(&want)
        || (want == 's' && c == 'ſ')
        || (want == 'i' && matches!(c, 'İ' | 'ı'))
}

/// What follows `word` where `text` starts with it, in any case
fn after<'a>(text: &'a str, word: &str) -> Option<&'a str> {
    let mut chars = text.chars();
    for want in word.chars() {
        if !chars.next().is_some_and(|c| letter(c, want)) {
            return None;
        }
    }
    Some(chars.as_str())
}

fn ends_a_word(rest: &str) -> bool {
    !rest.chars().next().is_some_and(is_word)
}

/// Each place of `text`, with whether a word may begin there
fn places(text: &str) -> impl Iterator<Item = (bool, &str)> {
    let mut before = false;
    text.char_indices().filter_map(move |(at, c)| {
        let begins = !before;
        before = is_word(c);
        Some((begins, text.get(at..)?))
    })
}

/// Whether `text` holds `word`, in any case, anywhere
pub(crate) fn holds(text: &str, word: &str) -> bool {
    places(text).any(|(_, rest)| after(rest, word).is_some())
}

/// `\bWORD\b|first\s+second`, in any case
pub(crate) fn tagged(text: &str, tag: &str, one: &str, other: &str) -> bool {
    places(text).any(|(begins, rest)| {
        begins && after(rest, tag).is_some_and(ends_a_word)
            || after(rest, one).is_some_and(|next| {
                let spaced = next.trim_start_matches(is_space);
                spaced.len() < next.len() && after(spaced, other).is_some()
            })
    })
}

/// Whether a claim's status says it was voided or cancelled (`_claims.VOIDED`, from its start)
pub(crate) fn voided(status: &str) -> bool {
    let rest = status.trim_start_matches(|c| !is_word(c));
    let ended = |rest: &str| after(rest, "ed").is_some_and(ends_a_word);
    let voided = after(rest, "void").is_some_and(|r| ends_a_word(r) || ended(r));
    voided || after(rest, "cancel").is_some_and(|r| ended(r) || after(r, "l").is_some_and(ended))
}

/// Whether a claim's status says nothing was covered (`medications.VOID_STATUS`, its underscores as spaces)
pub(crate) fn uncovered(status: &str) -> bool {
    let status = status.replace('_', " ");
    ["denied", "rejected", "not covered"]
        .iter()
        .any(|word| holds(&status, word))
}

// ---------------------------------------------------------------- names

const IGNORED: [&str; 23] = [
    "the",
    "and",
    "inc",
    "llc",
    "pllc",
    "ltd",
    "corp",
    "dba",
    "of",
    "for",
    "fictional",
    "payment",
    "pmt",
    "bill",
    "medical",
    "health",
    "center",
    "services",
    "group",
    "associates",
    "hospital",
    "clinic",
    "dr",
];
/// What kind of care a place gives
const KINDS: [&str; 25] = [
    "pharmacy",
    "pharmacies",
    "drug",
    "drugs",
    "store",
    "physical",
    "therapy",
    "imaging",
    "radiology",
    "dental",
    "dentistry",
    "vision",
    "eye",
    "optical",
    "urgent",
    "care",
    "laboratory",
    "laboratories",
    "lab",
    "labs",
    "counseling",
    "surgery",
    "surgical",
    "pediatrics",
    "dermatology",
];

fn is_kind(word: &str) -> bool {
    KINDS.contains(&word)
}

/// The first `MAX_WORDS` words of three letters or more in `name`, which is in lower case, but those `ignored`
fn words_of(name: &str, ignored: impl Fn(&str) -> bool) -> BTreeSet<&str> {
    let mut out = BTreeSet::new();
    for word in name.split(|c: char| !(c.is_ascii_lowercase() || c.is_ascii_digit())) {
        if word.len() >= 3 && !ignored(word) {
            out.insert(word);
            if out.len() >= MAX_WORDS {
                break;
            }
        }
    }
    out
}

/// A payee's or provider's name as it is compared. The words are numbers, the same for the same word.
#[derive(Default)]
pub(crate) struct Name {
    /// The words that tell it apart
    pub words: Vec<usize>,
    /// Those and the words of the kind of care: any word that says something
    pub wide: Vec<usize>,
    /// The words, or for a name with none the whole name as one
    pub named: Vec<usize>,
    /// The words that say the kind of place
    pub kinds: Vec<usize>,
}

/// Each name's words, worked out once
#[derive(Default)]
pub(crate) struct Names {
    read: BTreeMap<String, Rc<Name>>,
    ids: BTreeMap<String, usize>,
}

impl Names {
    /// The name a value holds (`str(value or "")`, its first `MAX_NAME` characters)
    pub fn of(&mut self, value: Option<&Value>) -> Rc<Name> {
        let text = said_or_empty(value);
        let text = first(&text, MAX_NAME);
        if let Some(name) = self.read.get(text) {
            return Rc::clone(name);
        }
        let low = lower(text);
        let words = words_of(&low, |w| IGNORED.contains(&w) || is_kind(w));
        let wide = words_of(&low, |w| IGNORED.contains(&w));
        let kinds = words_of(&low, |w| {
            IGNORED.contains(&w) && w != "hospital" && w != "clinic" || w == "care" || w == "store"
        });
        let kinds = kinds
            .into_iter()
            .filter(|w| is_kind(w) || *w == "hospital" || *w == "clinic");
        let ids = &mut self.ids;
        let mut number = |word: &str| match ids.get(word) {
            Some(&id) => id,
            None => {
                let id = ids.len();
                ids.insert(word.to_owned(), id);
                id
            }
        };
        let mut listed = |words: Vec<&str>| {
            let mut out: Vec<usize> = words.into_iter().map(&mut number).collect();
            out.sort_unstable();
            out
        };
        let kinds = listed(kinds.collect());
        let wide = listed(wide.into_iter().collect());
        let words = listed(words.into_iter().collect());
        let named = if words.is_empty() {
            let whole = join_words(&low);
            if whole.is_empty() {
                Vec::new()
            } else {
                vec![number(&format!("={whole}"))]
            }
        } else {
            words.clone()
        };
        let name = Rc::new(Name {
            words,
            wide,
            named,
            kinds,
        });
        self.read.insert(text.to_owned(), Rc::clone(&name));
        name
    }
}

/// Whether two lists of words, each in order, hold one in common
pub(crate) fn share(a: &[usize], b: &[usize]) -> bool {
    a.iter().any(|w| b.binary_search(w).is_ok())
}

/// How names are compared, in turn, each for what the ones before left
#[derive(Clone, Copy, PartialEq, Eq)]
pub(crate) enum Round {
    /// By `named`
    Named,
    /// Where the seeker's name has no word that tells it apart, by the kind of place both say
    Plain,
    /// The same where the item's has none
    Telling,
}

pub(crate) const ROUNDS: [Round; 3] = [Round::Named, Round::Plain, Round::Telling];

impl Round {
    fn plain(name: &Name) -> &[usize] {
        if name.words.is_empty() {
            &name.kinds
        } else {
            &[]
        }
    }

    fn telling(name: &Name) -> &[usize] {
        if name.words.is_empty() {
            &[]
        } else {
            &name.kinds
        }
    }

    pub fn seeker(self, name: &Name) -> &[usize] {
        match self {
            Round::Named => &name.named,
            Round::Plain => Round::plain(name),
            Round::Telling => Round::telling(name),
        }
    }

    pub fn item(self, name: &Name) -> &[usize] {
        match self {
            Round::Named => &name.named,
            Round::Plain => &name.kinds,
            Round::Telling => Round::plain(name),
        }
    }
}

// ---------------------------------------------------------------- the nearest in time

/// What looks for an item to be paired with
pub(crate) struct Seeker {
    /// Which goes first among those as near
    pub order: i64,
    pub day: Option<i64>,
    /// In cents
    pub amount: i64,
    pub name: Rc<Name>,
    /// What the caller knows it by
    pub at: usize,
}

/// What may be paired with a seeker
pub(crate) struct Item {
    /// Which is taken first among those as near
    pub id: i64,
    pub day: Option<i64>,
    pub amounts: Vec<i64>,
    pub name: Rc<Name>,
    pub at: usize,
}

/// The two sides of a pairing, and what pairs them
pub(crate) trait Pairing {
    fn seeker_free(&self, seeker: usize) -> bool;
    fn item_free(&self, item: usize) -> bool;
    fn link(&mut self, seeker: usize, item: usize, work: &mut Work) -> Result<(), LogicError>;
}

/// The days apart, from `lo` to `hi` before the seeker, and no further than `gap` from it that come next
fn next_gap(days: &[i64], day: i64, (lo, hi): (i64, i64), gap: i64) -> Option<i64> {
    let (from, to) = (day - hi, day - lo);
    let down = (day - gap).min(to);
    let below = days.get(..days.partition_point(|&d| d <= down))?.last();
    let up = (day + gap).max(from);
    let above = days.get(days.partition_point(|&d| d < up)..)?.first();
    let apart = |d: &i64| (day - d).abs();
    let below = below.filter(|&&d| d >= from).map(apart);
    let above = above.filter(|&&d| d <= to).map(apart);
    below.into_iter().chain(above).min()
}

/// A place of an item in the index: the amount, day and word it is found under (0 every item, 1 those with no word, else
/// the word and 2), then its id and its place among the items
type Filed = (i64, i64, usize, i64, usize);

/// Every item under each of its amounts, its day and each of its words, in order; its bytes held first
fn filed(items: &[(&Item, &[usize])], work: &mut Work) -> Result<Vec<Filed>, LogicError> {
    let amounts = |item: &Item| {
        let all = item.amounts.iter().enumerate();
        let first = all.filter(|&(n, a)| !item.amounts.iter().take(n).any(|b| b == a));
        first.map(|(_, &a)| a).collect::<Vec<i64>>()
    };
    let places = items.iter().filter(|(item, _)| item.day.is_some());
    let places = places.map(|(item, words)| amounts(item).len() * (1 + words.len().max(1)));
    let places: usize = places.sum();
    work.hold(places.saturating_mul(HELD_FILED))?;
    let mut out = Vec::with_capacity(places);
    for (n, (item, words)) in items.iter().enumerate() {
        let Some(day) = item.day else { continue };
        for amount in amounts(item) {
            work.step(words.len() + 2)?;
            let none = words.is_empty().then_some(1);
            let words = words.iter().map(|&w| w + 2).chain(none);
            let tokens = std::iter::once(0).chain(words);
            out.extend(tokens.map(|token| (amount, day, token, item.id, n)));
        }
    }
    out.sort_unstable();
    Ok(out)
}

/// Pairs each seeker with one item, one to one: an item whose day is `lo` to `hi` days before the seeker's, of its
/// amount, alike by the words `round` takes of their names, the nearest in time first, then by the seeker's order, then
/// the item's id, each only while both are free (`oop._nearest`, and `_nearest_named` through `round`)
fn nearest<P: Pairing>(
    pairing: &mut P,
    seekers: &[(&Seeker, &[usize])],
    items: &[(&Item, &[usize])],
    (lo, hi): (i64, i64),
    work: &mut Work,
) -> Result<(), LogicError> {
    let index = filed(items, work)?;
    let mut days: BTreeMap<i64, Vec<i64>> = BTreeMap::new();
    for &(amount, day, ..) in index.iter().filter(|f| f.2 == 0) {
        let held = days.entry(amount).or_default();
        if held.last() != Some(&day) {
            held.push(day);
        }
    }

    let mut queue = BinaryHeap::new();
    for (n, (seeker, _)) in seekers.iter().enumerate() {
        work.step(1)?;
        let (Some(day), Some(days)) = (seeker.day, days.get(&seeker.amount)) else {
            continue;
        };
        if let Some(gap) = next_gap(days, day, (lo, hi), 0) {
            queue.push(Reverse((gap, seeker.order, n)));
        }
    }
    // how far into each list, by where it begins, the items are taken
    let mut passed: BTreeMap<usize, usize> = BTreeMap::new();
    while let Some(Reverse((gap, order, n))) = queue.pop() {
        work.step(1)?;
        let Some((seeker, words)) = seekers.get(n) else {
            continue;
        };
        let (Some(day), Some(days)) = (seeker.day, days.get(&seeker.amount)) else {
            continue;
        };
        if !pairing.seeker_free(seeker.at) {
            continue;
        }
        let mut best: Option<(i64, usize)> = None;
        // a seeker with no words is alike every item; one with words, those under its words and those with none
        let tokens = || {
            let none = (!words.is_empty()).then_some(1);
            let all = words.is_empty().then_some(0);
            let own = words.iter().map(|&w| w + 2);
            own.chain(none).chain(all)
        };
        let both = [day - gap, day + gap];
        let both = both.get(..if gap == 0 { 1 } else { 2 }).unwrap_or_default();
        for &other in both {
            if other < day - hi || other > day - lo || days.binary_search(&other).is_err() {
                continue;
            }
            for token in tokens() {
                work.step(1)?;
                let key = (seeker.amount, other, token);
                let start = index.partition_point(|f| (f.0, f.1, f.2) < key);
                let at = passed.entry(start).or_insert(start);
                while let Some(&(amount, day, token, id, item)) = index.get(*at)
                    && (amount, day, token) == key
                {
                    let Some((item, _)) = items.get(item) else {
                        break;
                    };
                    if pairing.item_free(item.at) {
                        if best.is_none_or(|(least, _)| id < least) {
                            best = Some((id, item.at));
                        }
                        break;
                    }
                    work.step(1)?;
                    *at += 1;
                }
            }
        }
        if let Some((_, item)) = best {
            pairing.link(seeker.at, item, work)?;
        }
        if let Some(gap) = next_gap(days, day, (lo, hi), gap + 1) {
            queue.push(Reverse((gap, order, n)));
        }
    }
    work.release(index.len().saturating_mul(HELD_FILED));
    Ok(())
}

/// [`nearest`] by names, in [`ROUNDS`]. One with no name at all is alike every other, in the first round only.
pub(crate) fn nearest_named<P: Pairing>(
    pairing: &mut P,
    seekers: &[Seeker],
    items: &[Item],
    within: (i64, i64),
    work: &mut Work,
) -> Result<(), LogicError> {
    for round in ROUNDS {
        let first = round == Round::Named;
        work.step(seekers.len() + items.len())?;
        let a: Vec<(&Seeker, &[usize])> = seekers
            .iter()
            .map(|s| (s, round.seeker(&s.name)))
            .filter(|(_, words)| first || !words.is_empty())
            .collect();
        if a.is_empty() {
            continue;
        }
        let b: Vec<(&Item, &[usize])> = items
            .iter()
            .map(|i| (i, round.item(&i.name)))
            .filter(|(_, words)| first || !words.is_empty())
            .collect();
        if !b.is_empty() {
            nearest(pairing, &a, &b, within, work)?;
        }
    }
    Ok(())
}

// ---------------------------------------------------------------- paid in parts

/// Places 0..n of a list, each free until taken: the next free one from any place is found in about one step
struct Free(Vec<usize>);

impl Free {
    fn new(n: usize) -> Free {
        Free((0..=n).collect())
    }

    fn next(&mut self, from: usize) -> usize {
        let mut root = from;
        while let Some(&up) = self.0.get(root)
            && up != root
        {
            root = up;
        }
        let mut at = from;
        while let Some(up) = self.0.get_mut(at)
            && *up != root
        {
            at = std::mem::replace(up, root);
        }
        root
    }

    fn take(&mut self, at: usize) {
        if let Some(up) = self.0.get_mut(at) {
            *up = at + 1;
        }
    }
}

/// A payment that may be part of something
#[derive(Clone)]
pub(crate) struct Payer {
    pub day: i64,
    pub amount: f64,
    pub name: Rc<Name>,
    pub at: usize,
}

/// What payments may add up to
pub(crate) struct Sum {
    pub amount: f64,
    pub day: Option<i64>,
    pub name: Rc<Name>,
    pub at: usize,
}

/// The sides of paying in parts
pub(crate) trait Parts {
    /// Whether the payment is still of no claim and no bill
    fn payer_free(&self, payer: usize) -> bool;
    fn done(&self, item: usize, work: &mut Work) -> Result<bool, LogicError>;
    fn refused(&self, payer: usize, item: usize, work: &mut Work) -> Result<bool, LogicError>;
    fn link(&mut self, payer: usize, item: usize, work: &mut Work) -> Result<(), LogicError>;
}

/// Pairs with each item in turn, unless it is done, the payments of `payers` (in date order) that add up to it exactly:
/// dated in its days, to a payee sharing a name's word, each less than it, taken while their sum stays within it.
/// `looks`: the payments looked at in all, at most, in each of [`ROUNDS`] (`oop._parts`).
pub(crate) fn parts<S: Parts>(
    sides: &mut S,
    payers: &[Payer],
    items: &[Sum],
    looks: usize,
    work: &mut Work,
) -> Result<(), LogicError> {
    for round in ROUNDS {
        work.step(payers.len() + items.len())?;
        let a: Vec<(&Payer, &[usize])> = payers
            .iter()
            .filter(|p| sides.payer_free(p.at))
            .map(|p| (p, round.seeker(&p.name)))
            .filter(|(_, words)| !words.is_empty())
            .collect();
        if a.is_empty() {
            continue;
        }
        let mut b = Vec::new();
        for item in items {
            let words = round.item(&item.name);
            if !sides.done(item.at, work)? && !words.is_empty() {
                b.push((item, words));
            }
        }
        if !b.is_empty() {
            parts_round(sides, &a, &b, looks, work)?;
        }
    }
    Ok(())
}

/// The payments under one word: their places among the payments, their days, and which are still free
struct Word {
    payers: Vec<usize>,
    days: Vec<i64>,
    free: Free,
}

fn parts_round<S: Parts>(
    sides: &mut S,
    payers: &[(&Payer, &[usize])],
    items: &[(&Sum, &[usize])],
    mut looks: usize,
    work: &mut Work,
) -> Result<(), LogicError> {
    let places: usize = payers.iter().map(|(_, words)| words.len()).sum();
    let held_here = places.saturating_mul(HELD_PART);
    work.hold(held_here)?;
    let mut by_word: BTreeMap<usize, Vec<usize>> = BTreeMap::new();
    for (k, (_, words)) in payers.iter().enumerate() {
        work.step(words.len())?;
        for &word in *words {
            by_word.entry(word).or_default().push(k);
        }
    }
    let mut words: BTreeMap<usize, Word> = BTreeMap::new();
    for (word, held) in by_word {
        let days = held
            .iter()
            .filter_map(|&k| payers.get(k).map(|(p, _)| p.day))
            .collect();
        let free = Free::new(held.len());
        let held = Word {
            payers: held,
            days,
            free,
        };
        words.insert(word, held);
    }

    for (item, names) in items {
        let Some(day) = item.day else { continue };
        if item.amount <= 0.0 || sides.done(item.at, work)? {
            continue;
        }
        if looks == 0 {
            break;
        }
        // each word's next free payment in the item's days, the earliest first
        let mut next = BinaryHeap::new();
        for &name in *names {
            work.step(1)?;
            let Some(word) = words.get_mut(&name) else {
                continue;
            };
            let from = word.days.partition_point(|&d| d < day - MATCH_BEFORE);
            let end = word.days.partition_point(|&d| d <= day + MATCH_AFTER);
            let j = word.free.next(from);
            if j < end
                && let Some(&k) = word.payers.get(j)
            {
                next.push(Reverse((k, name, j, end)));
            }
        }
        let (mut took, mut total, mut seen, mut last) = (Vec::new(), 0.0_f64, 0, None);
        while let Some(Reverse((k, name, j, end))) = next.pop() {
            work.step(1)?;
            if let Some(word) = words.get_mut(&name) {
                let after = word.free.next(j + 1);
                if after < end
                    && let Some(&k) = word.payers.get(after)
                {
                    next.push(Reverse((k, name, after, end)));
                }
            }
            if last == Some(k) {
                continue;
            }
            last = Some(k);
            // nothing more fits (cents), or looked far enough
            if item.amount + 0.005 - total < 0.01 || seen >= MAX_PARTS {
                break;
            }
            seen += 1;
            let Some((p, _)) = payers.get(k) else {
                continue;
            };
            if p.amount < item.amount - 0.005
                && total + p.amount <= item.amount + 0.005
                && !sides.refused(p.at, item.at, work)?
            {
                took.push(k);
                total = pycompat::number::round_to(total + p.amount, 2);
            }
        }
        looks = looks.saturating_sub(seen);
        if took.len() > 1 && (total - item.amount).abs() < 0.005 {
            for k in took {
                let Some((p, payee)) = payers.get(k) else {
                    continue;
                };
                sides.link(p.at, item.at, work)?;
                for word in *payee {
                    if let Some(word) = words.get_mut(word)
                        && let Ok(j) = word.payers.binary_search(&k)
                    {
                        word.free.take(j);
                    }
                }
            }
        }
    }
    work.release(held_here);
    Ok(())
}
