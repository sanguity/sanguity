//! The result rows of the lab events, and which of them shows a result: each in its lab event's import and day, or
//! those of the one merged into it that it came in, found by its value and then its name, or its unit

use std::collections::{BTreeSet, HashMap};
use std::rc::Rc;

use indexmap::IndexMap;
use pycompat::json::{Value, py_str};
use pycompat::text::{first, lower, strip};

use super::{Held, Imp, Measure, imp_of};
use crate::base::names::{ROWS_FROM, rows_from};
use crate::calc::units::{self, text_of, truthy};
use crate::keys::names::unit_for;
use crate::labs::names::LabNames;
use crate::snapshot::ctx::Ctx;
use crate::snapshot::records::{Event, Records, Series};

/// A row of the drawer: its event's id and its index there
pub(crate) type Place = (i64, usize);

/// A row's value, as printed or as a number
#[derive(Clone, PartialEq, Eq, Hash)]
enum Said {
    Text(String),
    Number(Measure),
}

/// (value, name or unit) to the rows that say it
type Index = HashMap<(Said, String), Vec<usize>>;

#[derive(Default)]
struct Day<'a> {
    rows: Vec<(Place, &'a [Value])>,
    names: Option<Rc<Index>>,
    /// By the rule a unit is read by
    units: HashMap<Option<&'static str>, Rc<Index>>,
}

/// Which rows a lookup finds, as far as any caller asks
enum Found {
    None,
    One(Place),
    Many,
}

enum By {
    Name(String),
    Unit(Option<&'static str>, String),
}

impl Day<'_> {
    /// How many places of rows the lookups keep
    #[cfg(test)]
    fn kept(&self) -> usize {
        let Day {
            rows: _,
            names,
            units,
        } = self;
        let places = |index: &Rc<Index>| index.values().map(Vec::len).sum::<usize>();
        names.iter().chain(units.values()).map(places).sum()
    }

    /// {(value, what `read` makes of the row's column): the rows}, each text there read once
    fn index(&self, column: usize, read: impl Fn(&str) -> String) -> Index {
        let mut out = Index::new();
        let mut as_read: HashMap<String, String> = HashMap::new();
        for (at, (_, row)) in self.rows.iter().enumerate() {
            let (Some(cell), Some(value)) = (row.get(column), row.get(1)) else {
                continue;
            };
            let said = text_of(Some(cell));
            let read = as_read
                .entry(said)
                .or_insert_with_key(|said| read(said))
                .clone();
            let number = Held {
                t: "".into(),
                number: std::borrow::Cow::Borrowed(&Value::Null),
                shown: value,
            };
            let values = [
                Some(Said::Text(strip(&py_str(value)).to_owned())),
                number.value().map(Said::Number),
            ];
            for value in values.into_iter().flatten() {
                out.entry((value, read.clone())).or_default().push(at);
            }
        }
        out
    }

    /// The index a lookup by this asks, made at the first such lookup, and what it is asked for in it
    fn index_for<'b>(&mut self, by: &'b By, names: &LabNames) -> (Option<Rc<Index>>, &'b String) {
        match by {
            By::Name(said) => {
                if self.names.is_none() {
                    let built = self.index(0, |x| {
                        let x = strip(x);
                        lower(names.canonical(x, "").unwrap_or(x))
                    });
                    self.names = Some(Rc::new(built));
                }
                (self.names.clone(), said)
            }
            By::Unit(rule, said) => {
                if !self.units.contains_key(rule) {
                    let built = self.index(2, |x| unit_for(rule.unwrap_or_default(), x));
                    self.units.insert(*rule, Rc::new(built));
                }
                (self.units.get(rule).cloned(), said)
            }
        }
    }

    fn of(&mut self, wanted: Vec<(Said, By)>, names: &LabNames) -> Found {
        let mut one = None;
        for (value, by) in &wanted {
            let (index, said) = self.index_for(by, names);
            let rows = index
                .as_ref()
                .and_then(|i| i.get(&(value.clone(), said.clone())));
            // a list names each row once: its first two say whether there is more than one
            for &at in rows.into_iter().flatten().take(2) {
                if one.is_some_and(|one| one != at) {
                    return Found::Many;
                }
                one = Some(at);
            }
        }
        match one.and_then(|at| self.rows.get(at)) {
            Some(&(place, _)) => Found::One(place),
            None => Found::None,
        }
    }

    /// Every row a lookup finds, in the rows' order
    fn every(&mut self, wanted: Vec<(Said, By)>, names: &LabNames) -> Vec<Place> {
        let mut found = BTreeSet::new();
        for (value, by) in &wanted {
            let (index, said) = self.index_for(by, names);
            let rows = index
                .as_ref()
                .and_then(|i| i.get(&(value.clone(), said.clone())));
            found.extend(rows.into_iter().flatten().copied());
        }
        let places = found.into_iter().filter_map(|at| self.rows.get(at));
        places.map(|&(place, _)| place).collect()
    }
}

/// A day's rows, and what finds a result's among them: by its name, and by its unit alone
struct Asked<'b, 'a> {
    rows: &'b mut Day<'a>,
    named: Vec<(Said, By)>,
    alike: Vec<(Said, By)>,
}

/// The rows of a set of records, by import and day
pub(crate) struct Drawer<'a> {
    days: IndexMap<(Option<Imp>, String), Day<'a>>,
    names: &'a LabNames,
}

/// `str(t or "")[:10]`
pub(crate) fn day(t: &str) -> String {
    first(t, 10).to_owned()
}

impl<'a> Drawer<'a> {
    /// The rows of the lab events
    pub(crate) fn of(records: &'a Records, ctx: &Ctx<'a>) -> Drawer<'a> {
        Drawer::read(records, ctx, |event| &*event.kind == "labitem")
    }

    /// The rows of every event that has some, lab days aside: a procedure's or a study's own too
    pub(crate) fn of_every(records: &'a Records, ctx: &Ctx<'a>) -> Drawer<'a> {
        Drawer::read(records, ctx, |event| &*event.kind != "lab")
    }

    fn read(records: &'a Records, ctx: &Ctx<'a>, takes: fn(&Event) -> bool) -> Drawer<'a> {
        let mut out = Drawer {
            days: IndexMap::new(),
            names: &ctx.shelf.labs,
        };
        for event in records.events.iter().filter(|e| takes(e)) {
            let detail = records.details.get(&event.id.to_string());
            let Some(Value::Object(held)) = detail else {
                continue;
            };
            let (Some(Value::Array(rows)), Some(detail)) = (held.get("rows"), detail) else {
                continue;
            };
            let moved = truthy(held.get(ROWS_FROM)).then(|| rows_from(event, detail));
            let imp = imp_of(event.get("imp").as_deref());
            let own = day(&text_of(event.get("t").as_deref()));
            for (r, row) in rows.iter().enumerate() {
                let Value::Array(row) = row else { continue };
                if row.len() < 2 {
                    continue;
                }
                let key = match moved.as_ref().and_then(|moved| moved.get(r)) {
                    Some((imp, t)) => (imp_of(Some(imp)), day(&text_of(Some(t)))),
                    None => (imp.clone(), own.clone()),
                };
                let day = out.days.entry(key).or_default();
                day.rows.push(((event.id, r), row));
            }
        }
        out
    }

    pub(crate) fn is_empty(&self) -> bool {
        self.days.is_empty()
    }

    /// Each row with its import and day, by import and day in the order they were met
    pub(crate) fn rows(&self) -> impl Iterator<Item = (&(Option<Imp>, String), i64, &'a [Value])> {
        self.days.iter().flat_map(|(key, day)| {
            let rows = day.rows.iter();
            rows.map(move |((event, _), row)| (key, *event, *row))
        })
    }

    /// The rows of a series' import on a result's day, and what finds those that may show it: by its name, and by
    /// its unit alone
    fn asked(&mut self, series: &Series, canon: &str, held: &Held<'_>) -> Option<Asked<'_, 'a>> {
        let imp = imp_of(series.rest.get("imp"));
        let names = self.names;
        let rows = self.days.get_mut(&(imp, day(&held.t)))?;
        let mut values = vec![Said::Text(strip(&held.reported()).to_owned())];
        values.extend(held.value().map(Said::Number));
        let name = lower(strip(&units::test_of(series)));
        // "Glucose (urine)": the urinalysis printed "Glucose"
        let called = [
            Some(name),
            Some(lower(canon)),
            names.specimen_base(canon).map(lower),
        ];
        let named: Vec<(Said, By)> = values
            .iter()
            .flat_map(|v| {
                let called = called.iter().flatten();
                called.map(|name| (v.clone(), By::Name(name.clone())))
            })
            .collect();
        let rule = units::unit_rule(canon);
        let unit = match &series.unit {
            Some(unit) => unit.to_string(),
            None => text_of(series.rest.get("unit")),
        };
        let unit = unit_for(rule.unwrap_or_default(), &unit);
        let alike = values
            .into_iter()
            .map(|v| (v, By::Unit(rule, unit.clone())))
            .collect();
        Some(Asked { rows, named, alike })
    }

    /// The rows that may show a result of a series: those by its name, else those by its unit alone, each in its
    /// import, on its day, with its value. The flag says which.
    fn rows_of(&mut self, series: &Series, canon: &str, held: &Held<'_>) -> (bool, Found) {
        let names = self.names;
        let Some(Asked { rows, named, alike }) = self.asked(series, canon, held) else {
            return (false, Found::None);
        };
        let named = rows.of(named, names);
        if !matches!(named, Found::None) {
            return (true, named);
        }
        (false, rows.of(alike, names))
    }

    /// All of [`Self::rows_of`]: the rows by the result's name, else none and those by its unit alone
    pub(crate) fn every_row_of(
        &mut self,
        series: &Series,
        canon: &str,
        held: &Held<'_>,
    ) -> (Vec<Place>, Vec<Place>) {
        let names = self.names;
        let Some(Asked { rows, named, alike }) = self.asked(series, canon, held) else {
            return (Vec::new(), Vec::new());
        };
        let named = rows.every(named, names);
        if !named.is_empty() {
            return (named, Vec::new());
        }
        (named, rows.every(alike, names))
    }

    /// The row showing a result, or none where it can't be told apart
    pub(crate) fn row_of(
        &mut self,
        series: &Series,
        canon: &str,
        held: &Held<'_>,
    ) -> Option<Place> {
        match self.rows_of(series, canon, held).1 {
            Found::One(one) => Some(one),
            _ => None,
        }
    }

    /// Whether any row shows a result: by its name, else the one by its unit alone
    pub(crate) fn shows(&mut self, series: &Series, canon: &str, held: &Held<'_>) -> bool {
        let (named, rows) = self.rows_of(series, canon, held);
        named || matches!(rows, Found::One(_))
    }
}

#[cfg(test)]
mod tests {
    use std::borrow::Cow;

    use pycompat::json::{Value, py_str};

    use super::{By, Day, Said};
    use crate::keys::names::unit_for;
    use crate::labs::names::LabNames;
    use crate::labs::same::Held;

    #[test]
    fn what_is_kept_grows_with_the_rows_not_with_the_ways_a_value_is_printed() {
        // one value, printed 3,000 ways under one name
        let text = |said: String| Value::Str(said);
        let printed: Vec<Vec<Value>> = (0..3000)
            .map(|at| {
                let value = format!("{}1.{}", "0".repeat(at / 50), "0".repeat(at % 50 + 1));
                vec![text("Made Up".to_owned()), text(value), text(String::new())]
            })
            .collect();
        let mut day = Day {
            rows: printed
                .iter()
                .enumerate()
                .map(|(at, row)| ((1, at), row.as_slice()))
                .collect(),
            ..Day::default()
        };
        let names = LabNames::built_in();
        for row in &printed {
            let Some(shown) = row.get(1) else { continue };
            let held = Held {
                t: "".into(),
                number: Cow::Borrowed(&Value::Null),
                shown,
            };
            let mut wanted = vec![(Said::Text(py_str(shown)), By::Name("made up".to_owned()))];
            if let Some(value) = held.value() {
                wanted.push((Said::Number(value.clone()), By::Name("made up".to_owned())));
                wanted.push((Said::Number(value), By::Unit(None, unit_for("", ""))));
            }
            day.of(wanted, &names);
        }
        // the index by name holds each row, and no lookup adds to what the indexes hold
        let rows = printed.len();
        assert!((rows..=4 * rows).contains(&day.kept()), "{}", day.kept());
    }
}
