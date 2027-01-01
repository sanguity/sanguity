//! The visit records' medicines, problems, allergies, vaccines and family history. Every record of a visit repeats its
//! lists: each entry is kept once, as the newest visit that has it says.

use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};
use std::rc::Rc;

use indexmap::IndexMap;
use pycompat::date::DateTime;
use pycompat::json::{Key, Object, Style, Value, py_str, write};
use pycompat::text::{first as start, is_word, join_words, lower};

use crate::import::ccda::medicines::{allergies, med_name, med_status, meds, undated_said};
use crate::import::ccda::{self, Doc, Page, Section, Withdrawal};
use crate::import::clinical::{LAST_LISTED, folded};
use crate::import::{Budget, Stop, Warning};
use crate::keys::source::{Field, epic_last_id};
use crate::labs::names::truthy;
use crate::labs::row::block;

use super::out::{Out, Record, opt, record, str_value};

#[derive(Clone, Copy, PartialEq, Eq)]
enum Of {
    Events,
    Problems,
    Family,
}

impl Of {
    fn name(self) -> &'static str {
        match self {
            Of::Events => "events",
            Of::Problems => "problems",
            Of::Family => "family",
        }
    }
}

/// One entry of a visit record's lists
struct Item {
    of: Of,
    record: Object,
    detail: Option<Object>,
}

/// What tells the entries of the lists apart, and the visits' withdrawals name them by
#[derive(Clone, PartialEq, Eq, Hash)]
enum Mark {
    /// Whose it is and its own id
    Id(String, String),
    /// All it says of itself
    Whole(Vec<String>),
    /// Its kind, name and day
    Name(Vec<String>),
    /// A name, of an entry without an id
    Bare(Vec<String>),
    /// A kind, whose it is and a name, whatever the date
    Any(Vec<String>),
    /// A medicine's title, of one listed without a start date
    Title(String),
    /// A medicine's title, of one still taken
    StillTaken(String),
    /// A medicine's title and directions, which a renewal has as the one before
    Same(String, String),
}

impl Mark {
    fn bytes(&self) -> usize {
        let all = |texts: &[String]| {
            texts
                .iter()
                .map(|t| block(t.len()) + size_of::<String>())
                .sum()
        };
        let texts: usize = match self {
            Mark::Id(a, b) | Mark::Same(a, b) => block(a.len()) + block(b.len()),
            Mark::Whole(t) | Mark::Name(t) | Mark::Bare(t) | Mark::Any(t) => all(t),
            Mark::Title(t) | Mark::StillTaken(t) => block(t.len()),
        };
        texts + 2 * size_of::<Mark>()
    }
}

/// One visit record's lists
struct Visit {
    /// Whether it is of a visit
    visit: bool,
    /// When its lists are from, to compare; its day as written; and when its visit began
    at: String,
    day: String,
    began: String,
    org: String,
    items: Vec<Rc<Item>>,
    withdrawn: Vec<Withdrawal>,
    /// The medicines on its list still taken that day; none where the list has some that can't be read
    meds: Option<usize>,
    /// The medicines it lists without a start date, by name and by id
    undated: Vec<Mark>,
}

/// The lists of every visit record read
#[derive(Default)]
pub(super) struct Lists {
    visits: Vec<Visit>,
    /// One copy of each entry, however many visits have it
    held: HashMap<String, Rc<Item>>,
    /// Ids that several entries of one record share, which name none of them
    shared: HashSet<(String, String)>,
    /// The medicines left out for having no start date
    undated: BTreeSet<String>,
}

/// A value as the lists compare it: lower case, one space between words
fn line(v: Option<&Value>) -> String {
    match v.filter(|v| truthy(v)) {
        Some(v) => join_words(&lower(&py_str(v))),
        None => String::new(),
    }
}

fn word<'a>(record: &'a Object, name: &str) -> &'a str {
    match record.get(name) {
        Some(Value::Str(s)) => s,
        _ => "",
    }
}

/// Whether the record itself says it's over: by its status, or an end date (by a day), one in the year 1 being none
fn ended(record: &Object, detail: Option<&Object>, by: &str) -> bool {
    let said = detail.and_then(|d| d.get("end")).filter(|v| truthy(v));
    let end = said.map(py_str).unwrap_or_default();
    let status = line(
        detail
            .filter(|d| !d.is_empty())
            .unwrap_or(record)
            .get("status"),
    );
    !matches!(status.as_str(), "" | "active")
        || (!end.is_empty() && end.as_str() <= by && !end.starts_with("0001-"))
}

/// What a medicine's title and directions are, as a renewal has them
fn same(record: &Object, detail: Option<&Object>) -> Mark {
    Mark::Same(
        line(record.get("title")),
        line(detail.and_then(|d| d.get("instructions"))),
    )
}

/// What tells an entry from the others: its id if that names it, all it says of itself, and its kind, name and day,
/// each with whose it is
fn names(
    shared: &HashSet<(String, String)>,
    org: &str,
    item: &Item,
) -> (Option<Mark>, Vec<String>, Vec<String>) {
    let x = &item.record;
    let key = word(x, "key");
    let id = (!key.contains(":h:") && !shared.contains(&(org.to_owned(), key.to_owned())))
        .then(|| Mark::Id(org.to_owned(), key.to_owned()));
    let org = org.to_owned();
    if item.of == Of::Family {
        let relation = vec!["family".to_owned(), org, line(x.get("relation"))];
        let mut conditions: Vec<String> = match x.get("conditions") {
            Some(Value::Array(all)) => all
                .iter()
                .map(|c| match c {
                    Value::Object(c) => line(c.get("name")),
                    _ => String::new(),
                })
                .collect(),
            _ => Vec::new(),
        };
        conditions.sort();
        let mut whole = relation.clone();
        whole.push(line(x.get("name")));
        whole.extend(conditions);
        return (id, whole, relation);
    }
    if item.of == Of::Events {
        let day = start(word(x, "t"), 10).to_owned();
        let name = vec![word(x, "k").to_owned(), org, line(x.get("title")), day];
        let mut whole = name.clone();
        whole.push(line(
            item.detail.as_ref().and_then(|d| d.get("instructions")),
        ));
        return (id, whole, name);
    }
    let allergy = word(x, "type") == "Allergy";
    let said = line(x.get(if allergy { "substance" } else { "name" }));
    // "no known allergies" is one statement, however each visit dates it
    let date = if allergy && said.starts_with("no known") {
        String::new()
    } else {
        let date = x.get("date").filter(|v| truthy(v)).map(py_str);
        start(&date.unwrap_or_default(), 10).to_owned()
    };
    let kind = if allergy { "allergy" } else { "problem" };
    let mut name = vec![kind.to_owned(), org, said, date];
    // one that says more than that none is known isn't one that says only that
    if allergy && x.get("note").is_some_and(truthy) {
        name.push(line(x.get("note")));
    }
    (id, name.clone(), name)
}

/// What the visits read so far have, newest first: whether another visit had an entry already, or withdrew it
#[derive(Default)]
struct Seen(HashMap<Mark, Option<usize>>);

impl Seen {
    fn add(&mut self, visit: usize, mark: Mark, b: &mut Budget) -> Result<(), Stop> {
        match self.0.get_mut(&mark) {
            Some(of) => {
                if *of != Some(visit) {
                    *of = None;
                }
            }
            None => {
                b.hold(mark.bytes())?;
                self.0.insert(mark, Some(visit));
            }
        }
        Ok(())
    }

    fn had(&self, visit: usize, mark: &Mark) -> bool {
        self.0.get(mark).is_some_and(|of| *of != Some(visit))
    }
}

/// A visit's time to compare with another's: in UTC where it gives its offset
fn instant(t: &str) -> String {
    let read = DateTime::parse(t).and_then(|x| {
        if x.offset.is_none() {
            return Some(t.to_owned());
        }
        let mut utc = x.to_utc()?;
        utc.offset = None;
        Some(utc.isoformat())
    });
    read.unwrap_or_else(|| start(t, 19).to_owned())
}

/// Whether a record's lists are known to be from before a visit: over when the visit began. By the day where either
/// gives no time.
fn before(v: &Visit, last: &Visit) -> bool {
    let noon = |t: &str| t.get(10..) == Some("T12:00:00");
    if noon(&v.at) || noon(&last.began) {
        return !v.day.is_empty() && v.day.as_str() < start(&last.began, 10);
    }
    !v.at.is_empty() && v.at < instant(&last.began)
}

/// Whether a section's title says it lists what was given at the visit, not what is taken
fn of_what_was_given(title: &str) -> bool {
    title.split(|c| !is_word(c)).any(|word| {
        let folds: String = word.chars().map(folded).collect();
        folds == "given" || folds == "administered"
    })
}

/// When a record of a visit began and when its lists are from: a visit's by its end, or its start where it gives no end
/// or one after the record was made; "" where it gives neither. A summary of no visit is from the day it was made.
fn visit_time(page: &Page, seen: &mut Vec<String>) -> (bool, String, String) {
    let encounter = ccda::doc::first(page.root, &["componentOf", "encompassingEncounter"]);
    let made = ccda::doc::when(page.root, "low", seen).unwrap_or_default();
    let Some(encounter) = encounter else {
        return (false, made.clone(), made);
    };
    let begins = ccda::doc::when(encounter, "low", seen).unwrap_or_default();
    let ends = ccda::doc::when(encounter, "high", seen).unwrap_or_default();
    let began = if begins.is_empty() { &ends } else { &begins }.clone();
    let day = |t: &str| start(&instant(t), 10).to_owned();
    let at = if !made.is_empty() && day(&ends) > day(&made) || instant(&begins) >= instant(&ends) {
        begins
    } else {
        ends
    };
    (true, began, at)
}

/// How many medicines the record's medication list has that are still taken that day; none where it has some that
/// can't be read; 0 where it has no list, an empty one or only what ended
fn med_list(
    page: &Page,
    day: &str,
    seen: &mut Vec<String>,
    b: &mut Budget,
) -> Result<Option<usize>, Stop> {
    let mut n = 0;
    let by = format!("{day}T99");
    for section in page.sections(Section::Meds) {
        b.cells(section.size())?;
        let title = match ccda::doc::first(section, &["title"]) {
            Some(title) => ccda::doc::words(title, b)?,
            None => String::new(),
        };
        if of_what_was_given(&title) {
            continue;
        }
        let mut entries = ccda::doc::kids(section, "entry").peekable();
        if entries.peek().is_none() && ccda::doc::rows(section, b)? > 0 {
            return Ok(None);
        }
        for entry in entries {
            let Some(sa) = ccda::doc::first(entry, &["substanceAdministration"]) else {
                return Ok(None);
            };
            if sa.attr("negationInd") == Some("true") || ccda::doc::nullified(sa) {
                continue;
            }
            if med_name(page, sa, b)?.is_empty() {
                return Ok(None);
            }
            let end = ccda::doc::when(sa, "high", seen);
            let said = record(vec![
                ("status", str_value(med_status(sa))),
                ("end", opt(end.as_deref())),
            ]);
            n += usize::from(!ended(&Object::default(), Some(&said), &by));
        }
    }
    Ok(Some(n))
}

impl Out<'_> {
    /// The visit record's lists, as the C-CDA importer reads them, kept for [`Out::add_lists`]. `org` is whose they are
    /// where the record names no one.
    pub(super) fn keep_lists(&mut self, doc: &Doc, org: &str, b: &mut Budget) -> Result<(), Stop> {
        b.copies_done();
        let mark = b.held();
        let Some(page) = doc.page() else {
            return Ok(());
        };
        let mut got = ccda::Out::default();
        let undated = meds(&page, &mut got, b)?;
        ccda::problems::problems(&page, &mut got, self.ask, b)?;
        allergies(&page, &mut got, self.ask, b)?;
        ccda::vaccines::immunizations(&page, &mut got, b)?;
        ccda::family::family(&page, &mut got, b)?;

        let whose = if doc.org.is_empty() { org } else { &doc.org };
        let mut items = Vec::new();
        let mut new_bytes = 0;
        let all = [
            (Of::Events, std::mem::take(&mut got.events)),
            (Of::Problems, std::mem::take(&mut got.problems)),
            (Of::Family, std::mem::take(&mut got.family)),
        ];
        // whose they are is copied into each of them, and compared and copied again when they are added
        let records = all.iter().map(|(_, records)| records.len()).sum::<usize>();
        b.cells(records * (1 + whose.len() / 64))?;
        for (of, records) in all {
            for mut x in records {
                let detail = match (of, x.get("id")) {
                    (Of::Events, Some(Value::Int(pycompat::json::Int::Small(id)))) => {
                        usize::try_from(*id)
                            .ok()
                            .and_then(|id| got.details.remove(&id))
                    }
                    _ => None,
                };
                if !word(&x, "key").contains(":h:") && !doc.org.is_empty() {
                    let ver = record(vec![("source", str_value(&doc.org))]);
                    x.insert(Key::from("ver"), Value::Object(ver));
                }
                x.remove("id");
                let all = Value::Array(vec![
                    str_value(of.name()),
                    Value::Object(x),
                    detail.map_or(Value::Null, Value::Object),
                ]);
                let style = Style {
                    ascii: false,
                    sort_keys: true,
                    compact: true,
                };
                let written = write(&all, style);
                let bytes = block(written.len()) + ccda::heap(&all);
                let item = match self.lists.held.get(&written) {
                    Some(item) => Rc::clone(item),
                    None => {
                        let Value::Array(parts) = all else {
                            continue;
                        };
                        let mut parts = parts.into_iter().skip(1);
                        let Some(Value::Object(x)) = parts.next() else {
                            continue;
                        };
                        let detail = match parts.next() {
                            Some(Value::Object(detail)) => Some(detail),
                            _ => None,
                        };
                        let bytes = bytes + size_of::<Item>() + 2 * size_of::<(String, Rc<Item>)>();
                        // held now, as a long name is copied into each of many, and again after the reader's holds go
                        b.hold(bytes)?;
                        new_bytes += bytes;
                        let item = Rc::new(Item {
                            of,
                            record: x,
                            detail,
                        });
                        self.lists.held.insert(written, Rc::clone(&item));
                        item
                    }
                };
                items.push(item);
            }
        }

        let mut seen = std::mem::take(&mut got.notes.impossible);
        let (visit, began, at) = visit_time(&page, &mut seen);
        let mut named: Vec<Mark> = undated
            .iter()
            .map(|n| Mark::Title(line(Some(&str_value(n)))))
            .collect();
        if !undated.is_empty() {
            for section in page.sections(Section::Meds) {
                b.cells(section.size())?;
                let listed = section
                    .iter()
                    .filter(|el| ccda::doc::named(*el, "substanceAdministration"));
                for sa in listed {
                    if ccda::doc::when(sa, "low", &mut seen).is_none()
                        && let Some(id) = ccda::doc::id_key(sa)
                    {
                        b.hold(block(whose.len()) + block(id.len()) + 2 * size_of::<Mark>())?;
                        named.push(Mark::Id(whose.to_owned(), id));
                    }
                }
            }
        }
        let day = start(&at, 10).to_owned();
        let count = med_list(&page, &day, &mut seen, b)?;
        let shared = std::mem::take(&mut got.shared);
        let withdrawn = std::mem::take(&mut got.withdrawn);
        page.release(b);
        drop(got);
        b.copies_done();
        b.give_back(mark);

        // what is kept of them
        b.hold(new_bytes + block(items.len() * size_of::<Rc<Item>>()))?;
        let mut bytes = named.iter().map(Mark::bytes).sum::<usize>();
        bytes += withdrawn
            .iter()
            .map(|w| {
                let key = w.key.as_ref().map_or(0, String::len);
                let day = w.day.as_ref().map_or(0, String::len);
                block(w.name.len()) + block(key) + block(day) + 2 * size_of::<Withdrawal>()
            })
            .sum::<usize>();
        bytes +=
            block(at.len()) * 2 + block(began.len()) + block(whose.len()) + 2 * size_of::<Visit>();
        b.hold(bytes)?;
        ccda::hold_noted(&seen, 0, b)?;
        self.notes.impossible.append(&mut seen);
        for name in undated {
            if !self.lists.undated.contains(&name) {
                b.hold(block(name.len()) + 2 * size_of::<String>())?;
                self.lists.undated.insert(name);
            }
        }
        for key in shared {
            let key = (whose.to_owned(), key);
            if !self.lists.shared.contains(&key) {
                b.hold(
                    block(key.0.len()) + block(key.1.len()) + 2 * size_of::<(String, String)>(),
                )?;
                self.lists.shared.insert(key);
            }
        }
        self.lists.visits.push(Visit {
            visit,
            at: instant(&at),
            day,
            began,
            org: whose.to_owned(),
            items,
            withdrawn,
            meds: count,
            undated: named,
        });
        Ok(())
    }

    /// For each organisation, its newest visit whose list names a medicine still taken, and what is on that list or on
    /// one that may be as new. Without an organisation where one of those lists can't be read.
    fn newest_meds(&self, b: &mut Budget) -> Result<HashMap<&str, (usize, HashSet<Mark>)>, Stop> {
        let mut by_org: IndexMap<&str, Vec<&Visit>> = IndexMap::new();
        let numbered: HashMap<*const Visit, usize> = self
            .lists
            .visits
            .iter()
            .enumerate()
            .map(|(n, v)| (std::ptr::from_ref(v), n))
            .collect();
        for v in &self.lists.visits {
            by_org.entry(&v.org).or_default().push(v);
        }
        let mut newest = HashMap::new();
        for (org, visits) in by_org {
            let mut last: Option<&Visit> = None;
            for v in visits
                .iter()
                .filter(|v| v.visit && !v.at.is_empty() && v.meds != Some(0))
            {
                if last.is_none_or(|last| v.at > last.at) {
                    last = Some(v);
                }
            }
            let Some(last) = last else {
                continue;
            };
            let since: Vec<&&Visit> = visits.iter().filter(|v| !before(v, last)).collect();
            if since.iter().any(|v| v.meds.is_none()) {
                continue;
            }
            let mut on: HashSet<Mark> = HashSet::new();
            let mut put = |mark: Mark, b: &mut Budget| {
                if !on.contains(&mark) {
                    b.hold(mark.bytes())?;
                    on.insert(mark);
                }
                Ok::<(), Stop>(())
            };
            let by = format!("{}T99", last.day);
            for v in since {
                b.cells(v.items.len() + v.undated.len())?;
                for mark in &v.undated {
                    put(mark.clone(), b)?;
                }
                for item in &v.items {
                    let (x, det) = (&item.record, item.detail.as_ref());
                    if item.of != Of::Events || word(x, "k") != "med" {
                        continue;
                    }
                    put(same(x, det), b)?;
                    if !ended(x, det, &by) {
                        put(Mark::StillTaken(line(x.get("title"))), b)?;
                    }
                    if !ended(x, det, "9999") {
                        let (id, whole, _) = names(&self.lists.shared, org, item);
                        if let Some(id) = id {
                            put(id, b)?;
                        }
                        put(Mark::Whole(whole), b)?;
                    }
                }
            }
            if let Some(&n) = numbered.get(&std::ptr::from_ref(last)) {
                newest.insert(org, (n, on));
            }
        }
        Ok(newest)
    }

    /// What [`Out::keep_lists`] kept, into the records, each once: as the newest visit that has it says, by its id, or
    /// without one by its name and day. What a visit withdraws goes from the visits before it too. A medicine that a
    /// list had and the newest visit's list since hasn't is neither stopped nor current as far as the records say:
    /// its status says when it was last listed.
    pub(super) fn add_lists(&mut self, b: &mut Budget) -> Result<(), Stop> {
        let newest = self.newest_meds(b)?;
        let newest: HashMap<String, (usize, HashSet<Mark>)> = newest
            .into_iter()
            .map(|(org, of)| (org.to_owned(), of))
            .collect();
        let lists = std::mem::take(&mut self.lists);
        let mut seen = Seen::default();
        let mut gone: BTreeMap<String, BTreeSet<String>> = BTreeMap::new();
        let mut other: BTreeMap<String, BTreeSet<String>> = BTreeMap::new();
        let mut order: Vec<usize> = (0..lists.visits.len()).collect();
        let at = |n: usize| lists.visits.get(n).map_or("", |v| v.at.as_str());
        order.sort_by(|&a, &b| at(b).cmp(at(a)));
        for group in order.chunk_by(|&a, &b| at(a) == at(b)) {
            let visits = || {
                group
                    .iter()
                    .filter_map(|&n| Some((n, lists.visits.get(n)?)))
            };
            for (n, v) in visits() {
                for withdrawn in &v.withdrawn {
                    let id = match &withdrawn.key {
                        Some(key) if !lists.shared.contains(&(v.org.clone(), key.clone())) => {
                            Some(Mark::Id(v.org.clone(), key.clone()))
                        }
                        _ => None,
                    };
                    let mut name = vec![
                        withdrawn.kind.to_owned(),
                        v.org.clone(),
                        withdrawn.name.clone(),
                    ];
                    let by_name = match &withdrawn.day {
                        None => Some(Mark::Any(name)),
                        Some(day) if id.is_none() => {
                            name.push(day.clone());
                            Some(Mark::Bare(name))
                        }
                        Some(_) => None,
                    };
                    let by_name = by_name.filter(|_| !withdrawn.name.is_empty());
                    for mark in id.into_iter().chain(by_name) {
                        seen.add(n, mark, b)?;
                    }
                }
            }
            let mut found: Vec<(usize, &Visit, &Item)> = visits()
                .flat_map(|(n, v)| v.items.iter().map(move |item| (n, v, item.as_ref())))
                .collect();
            b.cells(found.len())?;
            // one said to be over first, then one with a note
            found.sort_by_cached_key(|(_, _, item)| {
                (
                    !ended(&item.record, item.detail.as_ref(), "9999"),
                    !item.record.get("note").is_some_and(truthy),
                )
            });
            for (n, v, item) in found {
                let (id, whole, name) = names(&lists.shared, &v.org, item);
                let short: Vec<String> = name.iter().take(3).cloned().collect();
                let taken = id.as_ref().is_some_and(|id| seen.had(n, id))
                    || seen.had(n, &Mark::Whole(whole.clone()))
                    || seen.had(n, &Mark::Bare(name.clone()))
                    || seen.had(n, &Mark::Any(short))
                    || id.is_none() && seen.had(n, &Mark::Name(name.clone()));
                seen.add(n, Mark::Whole(whole.clone()), b)?;
                seen.add(n, Mark::Name(name.clone()), b)?;
                seen.add(n, id.clone().unwrap_or(Mark::Bare(name)), b)?;
                if taken {
                    continue;
                }
                let mut x = item.record.clone();
                if item.of != Of::Events {
                    let status = x.get("status").map(py_str);
                    let status = status.filter(|_| x.get("status") != Some(&Value::Null));
                    let mut fields = vec![Field::Text(item.of.name())];
                    fields.extend(whole.iter().map(|s| Field::Text(s)));
                    fields.push(status.as_deref().map_or(Field::Null, Field::Text));
                    let key = self.unique(word(&x, "key").to_owned(), &fields, b)?;
                    x.insert(Key::from("key"), Value::Str(key));
                    let x = Value::Object(x);
                    b.hold(ccda::heap(&x) + crate::import::RESULT_BYTES)?;
                    if let Value::Object(x) = x {
                        if item.of == Of::Problems {
                            self.problems.push(x);
                        } else {
                            self.family.push(x);
                        }
                    }
                    continue;
                }
                let mut detail = item.detail.clone();
                let mut key = word(&x, "key").to_owned();
                let current = newest.get(&v.org).and_then(|(last, on)| {
                    let last = lists.visits.get(*last)?;
                    Some((last, on))
                });
                if let Some((last, on)) = current
                    && word(&x, "k") == "med"
                    && before(v, last)
                    && start(word(&x, "t"), 10) <= last.day.as_str()
                {
                    let by = format!("{}T99", last.day);
                    let title = line(x.get("title"));
                    let listed = id.is_some_and(|id| on.contains(&id))
                        || on.contains(&Mark::Whole(whole))
                        || on.contains(&Mark::Title(title.clone()));
                    if !ended(&x, detail.as_ref(), &by) && !listed {
                        let renewed = on.contains(&same(&x, detail.as_ref()));
                        let det = detail.get_or_insert_default();
                        let status = format!("{LAST_LISTED}{}", v.day);
                        det.insert(Key::from("status"), str_value(&status));
                        let instructions =
                            det.get("instructions").filter(|v| truthy(v)).map(py_str);
                        let instructions = instructions.unwrap_or_default();
                        let joined = |parts: [&str; 2], by: &str| {
                            let said: Vec<&str> =
                                parts.into_iter().filter(|s| !s.is_empty()).collect();
                            said.join(by)
                        };
                        let sub = joined([&instructions, &status], " \u{b7} ");
                        let mut what = joined([word(&x, "title"), &instructions], ", ");
                        if what.chars().nth(150).is_some() {
                            what = format!("{}\u{2026}", start(&what, 149));
                        }
                        x.insert(Key::from("sub"), Value::Str(sub));
                        // one renewed is on the list, so no note names it
                        if !renewed {
                            let note = if on.contains(&Mark::StillTaken(title)) {
                                &mut other
                            } else {
                                &mut gone
                            };
                            let what = format!("{what} (last on {})", v.day);
                            b.hold(block(what.len()) + 2 * size_of::<String>())?;
                            note.entry(last.day.clone()).or_default().insert(what);
                        }
                        // a key of what it says, so not the listing's own: that's new if it's listed again
                        if key.contains(":h:") {
                            key = epic_last_id(&key);
                        }
                    }
                }
                self.add(
                    Record {
                        t: word(&x, "t"),
                        kind: word(&x, "k"),
                        title: word(&x, "title"),
                        sub: x.get("sub").cloned().unwrap_or(Value::Null),
                        detail,
                        end: None,
                        key,
                        extra: vec![("ver", x.get("ver").cloned().unwrap_or(Value::Null))],
                    },
                    b,
                )?;
            }
        }
        self.say_lists(&lists, gone, other, b)
    }

    /// The notes on the lists, before all the others
    fn say_lists(
        &mut self,
        lists: &Lists,
        gone: BTreeMap<String, BTreeSet<String>>,
        other: BTreeMap<String, BTreeSet<String>>,
        b: &mut Budget,
    ) -> Result<(), Stop> {
        let some = |meds: &BTreeSet<String>| {
            let first: Vec<&str> = meds.iter().take(20).map(String::as_str).collect();
            let mut said = first.join("; ");
            if let Some(more @ 1..) = meds.len().checked_sub(20) {
                said.push_str(&format!("; and {more} more"));
            }
            said
        };
        let mut said = Vec::new();
        for (day, meds) in &gone {
            let (it, was, one) = if meds.len() == 1 {
                ("it", "it was", "it")
            } else {
                ("them", "they were", "one")
            };
            said.push(format!(
                "Left out of the current medicines, as the newest visit's list ({day}) doesn't have {it}: {}. The \
                 records don't say whether {was} stopped. If {one}'s still taken, add it under Medications.",
                some(meds)
            ));
        }
        for (day, meds) in &other {
            said.push(format!(
                "Listed with other directions on the newest visit's list ({day}): {}.",
                some(meds)
            ));
        }
        let titles: HashSet<&str> = lists
            .visits
            .iter()
            .flat_map(|v| &v.items)
            .filter(|item| item.of == Of::Events)
            .map(|item| word(&item.record, "title"))
            .collect();
        let undated: Vec<String> = lists
            .undated
            .iter()
            .filter(|name| !titles.contains(name.as_str()))
            .cloned()
            .collect();
        if !undated.is_empty() {
            said.push(undated_said("The visit records", &undated, false));
        }
        if !self.unread.is_empty() {
            said.push(format!(
                "The visit records' sections Sanguity doesn't read were left out: {}.",
                ccda::sections_said(&self.unread)
            ));
        }
        for text in &said {
            b.hold(block(text.len()) + 2 * size_of::<Warning>())?;
        }
        self.warnings
            .splice(0..0, said.into_iter().map(Warning::Plain));
        Ok(())
    }
}
