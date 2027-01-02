//! What hangs on a medication follows it
//!
//! Schedules, doses, a person's changes and supply settings are kept by the medication's grouping key, a journal entry
//! by its name. Where records are renamed, what hung on a medication whose newest record is in another now goes with it
//! to that one, and what was moved is kept with the correction, so that its undo puts each back.

use std::collections::{BTreeSet, HashMap, HashSet};

use pycompat::json::{Int, Object, Value, truthy};
use records::keys::medication::med_key;
use records::meds::list::{Med, ids_of, in_order};
use store::error::StoreError;
use store::rows::ProfileId;
use store::rows::entries::{Entry, journal, med_doses, med_entries, med_reminders, med_supply};
use store::sealed::Kept;
use store::tx::{Read, Write};

use crate::done::ActionError;

/// One row's move: its id, and what it was kept by before and since
#[derive(Clone, PartialEq, Eq)]
pub struct Move {
    pub id: i64,
    pub from: String,
    pub to: String,
}

/// What a follow moved, for its undo: in the journal by the medication's name, elsewhere by its key
#[derive(Clone, Default, PartialEq, Eq)]
pub struct Moved {
    pub reminders: Vec<Move>,
    pub doses: Vec<Move>,
    pub journal: Vec<Move>,
    /// The person's changes to a medication of the records
    pub entries: Vec<Move>,
    pub supply: Vec<Move>,
}

/// What a follow leaves where it is
#[derive(Debug, Default)]
pub struct Left {
    /// What hangs on a medication that is still there: an undo's follow
    pub still_there: bool,
    /// These rows, each table's by their ids
    pub reminders: BTreeSet<i64>,
    pub doses: BTreeSet<i64>,
    pub journal: BTreeSet<i64>,
    pub entries: BTreeSet<i64>,
    pub supply: BTreeSet<i64>,
}

macro_rules! named_only {
    ($($name:ident)*) => {$(
        /// The type's name only: it holds a medication's
        impl std::fmt::Debug for $name {
            fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
                f.write_str(stringify!($name))
            }
        }
    )*};
}

named_only!(Move Moved);

impl Moved {
    fn parts(&self) -> [(&'static str, &[Move]); 5] {
        [
            ("reminders", &self.reminders),
            ("doses", &self.doses),
            ("journal", &self.journal),
            ("entries", &self.entries),
            ("supply", &self.supply),
        ]
    }

    pub fn is_empty(&self) -> bool {
        self.parts().iter().all(|(_, moves)| moves.is_empty())
    }

    /// As a correction's "moved" holds it: `{field: [[id, from, to]]}`, a field that moved nothing left out
    pub fn stored(&self) -> Object {
        let row = |one: &Move| {
            Value::Array(vec![
                Value::Int(Int::Small(one.id)),
                Value::Str(one.from.clone()),
                Value::Str(one.to.clone()),
            ])
        };
        let parts = self.parts().into_iter();
        let parts = parts.filter(|(_, moves)| !moves.is_empty());
        parts
            .map(|(field, moves)| (field, Value::Array(moves.iter().map(row).collect())))
            .collect()
    }

    /// A correction's "moved" as either version stored it. What isn't of its form can't be read; on a phone, where a
    /// file can have brought anything there, it is passed over
    pub fn read(stored: &Object, of_a_phone: bool) -> Result<Moved, ActionError> {
        let mut moved = Moved::default();
        for (field, into) in [
            ("reminders", &mut moved.reminders),
            ("doses", &mut moved.doses),
            ("journal", &mut moved.journal),
            ("entries", &mut moved.entries),
            ("supply", &mut moved.supply),
        ] {
            let items = match stored.get(field) {
                Some(Value::Array(items)) => items.as_slice(),
                Some(held) if truthy(held) && !of_a_phone => return Err(ActionError::Unreadable),
                _ => continue,
            };
            for item in items {
                match triple(item) {
                    Some((id, Value::Str(from), Value::Str(to))) => into.push(Move {
                        id,
                        from: from.clone(),
                        to: to.clone(),
                    }),
                    _ if of_a_phone => {}
                    _ => return Err(ActionError::Unreadable),
                }
            }
        }
        Ok(moved)
    }
}

/// One item of a stored record of moves: a row's id, and what it was kept by before and since
type Item<'v> = (i64, &'v Value, &'v Value);

fn triple(item: &Value) -> Option<Item<'_>> {
    let Value::Array(item) = item else {
        return None;
    };
    match item.as_slice() {
        [Value::Int(Int::Small(id)), from, to] => Some((*id, from, to)),
        _ => None,
    }
}

/// Two stored records of moves as one: each item's first "from" and last "to" (a rename of a rename). The fields are in
/// the order they are met in, as 0.4.2 stores them, one of no name here too
pub fn merged(a: &Object, b: &Object, of_a_phone: bool) -> Result<Object, ActionError> {
    let mut out: Vec<(&str, Vec<Item<'_>>)> = Vec::new();
    for (field, held) in a.iter().chain(b) {
        let field = field.as_str();
        let items = match held {
            Value::Array(items) => items.as_slice(),
            _ if of_a_phone => continue,
            _ => return Err(ActionError::Unreadable),
        };
        let mut sound = Vec::with_capacity(items.len());
        for item in items {
            match triple(item) {
                Some(item) if !of_a_phone || well_formed(field, &item) => sound.push(item),
                _ if of_a_phone => {}
                _ => return Err(ActionError::Unreadable),
            }
        }
        if of_a_phone && sound.is_empty() {
            continue;
        }
        let at = match out.iter().position(|(name, _)| *name == field) {
            Some(at) => at,
            None => {
                out.push((field, Vec::new()));
                out.len() - 1
            }
        };
        let Some((_, into)) = out.get_mut(at) else {
            continue;
        };
        let mut places: HashMap<i64, usize> = into
            .iter()
            .enumerate()
            .map(|(place, (id, ..))| (*id, place))
            .collect();
        for (id, from, to) in sound {
            match places.get(&id).and_then(|&place| into.get_mut(place)) {
                Some(had) => had.2 = to,
                None => {
                    places.insert(id, into.len());
                    into.push((id, from, to));
                }
            }
        }
    }
    let row = |(id, from, to): Item<'_>| {
        Value::Array(vec![Value::Int(Int::Small(id)), from.clone(), to.clone()])
    };
    let fields = out.into_iter();
    Ok(fields
        .map(|(field, items)| {
            let items = items.into_iter().map(row).collect();
            (field.to_owned(), Value::Array(items))
        })
        .collect())
}

/// Whether an item has the form its field's have: two texts, but for the lines a phone paused, which hold a list
fn well_formed(field: &str, (_, from, to): &Item<'_>) -> bool {
    let first = match field {
        "paused" => matches!(from, Value::Array(_)),
        _ => matches!(from, Value::Str(_)),
    };
    first && matches!(to, Value::Str(_))
}

/// A row that hangs on a medication
struct Hanging {
    id: i64,
    body: Object,
}

impl Hanging {
    fn at(&self, field: &str) -> Option<&str> {
        match self.body.get(field) {
            Some(Value::Str(text)) => Some(text),
            _ => None,
        }
    }

    /// The body with `field` another, everything else of it as it was
    fn with(mut self, field: &'static str, to: &str) -> Kept {
        self.body.insert(field, Value::Str(to.to_owned()));
        Kept(Value::Object(self.body))
    }
}

/// A row opened. One that can't be read refuses the change; on a phone it is passed over (None) and stays as it is,
/// as it is no reason there to refuse a rename
fn opened(
    of: &Read<'_>,
    row: Result<Entry<Kept>, StoreError>,
    field: &str,
) -> Result<Option<Hanging>, ActionError> {
    let passed = || match of.of_a_phone() {
        true => Ok(None),
        false => Err(ActionError::Unreadable),
    };
    let row = match row {
        Ok(row) => row,
        Err(StoreError::Body { .. }) => return passed(),
        Err(error) => return Err(error.into()),
    };
    let Ok(Kept(Value::Object(mut body))) = of.open(&row.body) else {
        return passed();
    };
    if field == "key"
        && let Some(again) = body.get("again").filter(|held| truthy(held)).map(in_order)
    {
        body.insert("again", again);
    }
    Ok(Some(Hanging { id: row.id, body }))
}

/// A profile's rows of one table that can be read
fn all<R>(
    of: &Read<'_>,
    rows: impl Iterator<Item = Result<R, StoreError>>,
    entry: impl Fn(R) -> Entry<Kept>,
    field: &str,
) -> Result<Vec<Hanging>, ActionError> {
    let mut out = Vec::new();
    for row in rows {
        out.extend(opened(of, row.map(&entry), field)?);
    }
    Ok(out)
}

fn own(row: &Hanging) -> bool {
    row.body.get("own").is_some_and(truthy)
}

/// Of the rows that are to move (`targets`: each one's new key), those that can, so that no two are kept by one key. A
/// row whose place is taken, by one that stays, by an earlier one or by one that can't move itself, stays and keeps its
/// own key taken, until nothing else is blocked
fn plan(
    rows: Vec<Hanging>,
    field: &'static str,
    targets: &HashMap<i64, String>,
) -> Vec<(Hanging, Move)> {
    let (mut moving, staying): (Vec<_>, Vec<_>) = rows
        .into_iter()
        .partition(|row| targets.contains_key(&row.id));
    let key = |row: &Hanging| row.at(field).map(str::to_owned);
    let mut taken: HashSet<Option<String>> = staying.iter().map(key).collect();
    loop {
        let mut placed = taken.clone();
        let before = moving.len();
        moving.retain(|row| {
            let to = targets.get(&row.id).cloned();
            let free = placed.insert(to);
            if !free {
                taken.insert(key(row));
            }
            free
        });
        if moving.len() == before {
            break;
        }
    }
    let moved = moving.into_iter().filter_map(|row| {
        let one = Move {
            id: row.id,
            from: key(&row)?,
            to: targets.get(&row.id)?.clone(),
        };
        Some((row, one))
    });
    moved.collect()
}

/// The record that names a medication: its newest listing, else its newest fill
fn newest(med: &Med) -> Option<i64> {
    let listed = med.spans.last().and_then(|span| span.ids.last());
    listed.copied().or_else(|| med.fills.last().map(|f| f.id))
}

/// After records were renamed, in the transaction that did it: what hung on each medication of `was`, those before, whose
/// newest record is in another of `now` goes with it to that one. Where the other has a change or supply settings of its
/// own, they stay, and so do those that would have come. `only`: what is left where it is. Gives what it moved, for
/// [`back`]; the profile's revision is raised where that is anything
pub fn follow(
    w: &Write<'_>,
    p: ProfileId,
    was: &[Med],
    now: &[Med],
    only: Option<&Left>,
) -> Result<Moved, ActionError> {
    let nothing = Left::default();
    let left = only.unwrap_or(&nothing);
    let there: HashSet<&str> = now.iter().map(|med| med.key.as_str()).collect();
    let holds = now
        .iter()
        .flat_map(|med| ids_of(med).into_iter().map(move |id| (id, med)));
    let holds: HashMap<i64, &Med> = holds.collect();
    let mut to: HashMap<&str, &Med> = HashMap::new();
    for med in was {
        if left.still_there && there.contains(med.key.as_str()) {
            continue;
        }
        if let Some(&other) = newest(med).and_then(|id| holds.get(&id))
            && other.key != med.key
        {
            to.insert(&med.key, other);
        }
    }
    let mut moved = Moved::default();
    if to.is_empty() {
        return Ok(moved);
    }
    let gone = |row: &Hanging, field: &str, stays: &BTreeSet<i64>| -> Option<Move> {
        let from = row.at(field)?;
        let other = to.get(from)?;
        (!stays.contains(&row.id)).then(|| Move {
            id: row.id,
            from: from.to_owned(),
            to: other.key.clone(),
        })
    };
    for row in med_reminders::of_profile(w, p)? {
        let Some(row) = opened(w, row.map(|row| row.entry), "med")? else {
            continue;
        };
        if let Some(one) = gone(&row, "med", &left.reminders) {
            let body = row.with("med", &one.to);
            med_reminders::update(w, p, one.id, &[med_reminders::Change::Body(&body)])?;
            moved.reminders.push(one);
        }
    }
    for row in med_doses::of_profile(w, p)? {
        let Some(row) = opened(w, row, "med")? else {
            continue;
        };
        if let Some(one) = gone(&row, "med", &left.doses) {
            let body = row.with("med", &one.to);
            med_doses::update(w, p, one.id, &[med_doses::Change::Body(&body)])?;
            moved.doses.push(one);
        }
    }
    for row in journal::of_profile(w, p)? {
        let Some(row) = opened(w, row, "med")? else {
            continue;
        };
        let Some(from) = row.at("med").filter(|name| !name.is_empty()) else {
            continue;
        };
        let Some(other) = to.get(med_key(from).as_str()) else {
            continue;
        };
        if from != other.name && !left.journal.contains(&row.id) {
            let one = Move {
                id: row.id,
                from: from.to_owned(),
                to: other.name.clone(),
            };
            let body = row.with("med", &one.to);
            journal::update(w, p, one.id, &[journal::Change::Body(&body)])?;
            moved.journal.push(one);
        }
    }
    let mut rows = all(w, med_entries::of_profile(w, p)?, |row| row, "key")?;
    rows.retain(|row| !own(row));
    let want = rows
        .iter()
        .filter_map(|row| gone(row, "key", &left.entries));
    let want = want.map(|one| (one.id, one.to)).collect();
    moved.entries = move_entries(w, p, plan(rows, "key", &want))?;
    let rows = all(w, med_supply::of_profile(w, p)?, |row| row, "med")?;
    let want = rows.iter().filter_map(|row| gone(row, "med", &left.supply));
    let want = want.map(|one| (one.id, one.to)).collect();
    moved.supply = move_supply(w, p, plan(rows, "med", &want))?;
    if !moved.is_empty() {
        w.bump(p)?;
    }
    Ok(moved)
}

fn move_entries(
    w: &Write<'_>,
    p: ProfileId,
    planned: Vec<(Hanging, Move)>,
) -> Result<Vec<Move>, ActionError> {
    let mut out = Vec::with_capacity(planned.len());
    for (row, one) in planned {
        let body = row.with("key", &one.to);
        med_entries::update(w, p, one.id, &[med_entries::Change::Body(&body)])?;
        out.push(one);
    }
    Ok(out)
}

fn move_supply(
    w: &Write<'_>,
    p: ProfileId,
    planned: Vec<(Hanging, Move)>,
) -> Result<Vec<Move>, ActionError> {
    let mut out = Vec::with_capacity(planned.len());
    for (row, one) in planned {
        let body = row.with("med", &one.to);
        med_supply::update(w, p, one.id, &[med_supply::Change::Body(&body)])?;
        out.push(one);
    }
    Ok(out)
}

/// Undoes a [`follow`]: each row it moved goes back where it was, if it is still where it went. A change or supply
/// settings whose old place another has now stay. Gives how many went back; the profile's revision is raised where
/// any did
pub fn back(w: &Write<'_>, p: ProfileId, moved: &Moved) -> Result<usize, ActionError> {
    let mut n = 0;
    // a row that went is put back where it is still kept by what it was given
    let still = |row: Option<Entry<Kept>>, one: &Move| -> Result<Option<Kept>, ActionError> {
        let Some(row) = row else { return Ok(None) };
        let row = opened(w, Ok(row), "med")?.filter(|row| row.at("med") == Some(&one.to));
        Ok(row.map(|row| row.with("med", &one.from)))
    };
    for one in &moved.reminders {
        let row = held(w, med_reminders::get(w, p, one.id))?.map(|row| row.entry);
        if let Some(body) = still(row, one)? {
            med_reminders::update(w, p, one.id, &[med_reminders::Change::Body(&body)])?;
            n += 1;
        }
    }
    for one in &moved.doses {
        if let Some(body) = still(held(w, med_doses::get(w, p, one.id))?, one)? {
            med_doses::update(w, p, one.id, &[med_doses::Change::Body(&body)])?;
            n += 1;
        }
    }
    for one in &moved.journal {
        if let Some(body) = still(held(w, journal::get(w, p, one.id))?, one)? {
            journal::update(w, p, one.id, &[journal::Change::Body(&body)])?;
            n += 1;
        }
    }
    let rows = all(w, med_entries::of_profile(w, p)?, |row| row, "key")?;
    let want = wanted(&rows, "key", &moved.entries);
    n += move_entries(w, p, plan(rows, "key", &want))?.len();
    let rows = all(w, med_supply::of_profile(w, p)?, |row| row, "med")?;
    let want = wanted(&rows, "med", &moved.supply);
    n += move_supply(w, p, plan(rows, "med", &want))?.len();
    if n > 0 {
        w.bump(p)?;
    }
    Ok(n)
}

/// A row asked for by its id: as [`opened`] takes one that can't be read
fn held<R>(of: &Read<'_>, row: Result<Option<R>, StoreError>) -> Result<Option<R>, ActionError> {
    match row {
        Ok(row) => Ok(row),
        Err(StoreError::Body { .. }) if of.of_a_phone() => Ok(None),
        Err(StoreError::Body { .. }) => Err(ActionError::Unreadable),
        Err(error) => Err(error.into()),
    }
}

/// Where each row that is still where it went is to go back to
fn wanted(rows: &[Hanging], field: &str, moves: &[Move]) -> HashMap<i64, String> {
    let by_id: HashMap<i64, &Hanging> = rows.iter().map(|row| (row.id, row)).collect();
    let mut want = HashMap::new();
    for one in moves {
        let here = by_id
            .get(&one.id)
            .is_some_and(|row| row.at(field) == Some(&one.to) && !(field == "key" && own(row)));
        if here && one.from != one.to {
            want.entry(one.id).or_insert_with(|| one.from.clone());
        }
    }
    want
}

/// A medication of the person's own was given another name: the journal entries linked to it by the old one are given
/// the new. Kept by no correction, as 0.4.2 has it
pub(crate) fn renamed(
    w: &Write<'_>,
    p: ProfileId,
    was: &str,
    now: &str,
) -> Result<(), ActionError> {
    for row in journal::of_profile(w, p)? {
        let Some(row) = opened(w, row, "med")?.filter(|row| row.at("med") == Some(was)) else {
            continue;
        };
        let id = row.id;
        let body = row.with("med", now);
        journal::update(w, p, id, &[journal::Change::Body(&body)])?;
    }
    Ok(())
}
