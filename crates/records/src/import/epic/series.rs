//! The series at the end: results copied from elsewhere folded into their own, and each series listed with its key

use std::collections::{HashMap, HashSet};

use indexmap::IndexMap;
use pycompat::json::Value;
use pycompat::number::round_to;
use pycompat::text::first as start;

use crate::import::{Budget, Stop};
use crate::keys::source::{
    Suffix, epic_component_series, epic_name_series, loinc_series, series_suffix,
};
use crate::labs::row::block;

use super::out::{Out, Series, int, record, str_value};
use super::read::shape;

/// Where a point says whose it is
const SOURCE: usize = 6;
/// The source of a point of a series folded into another
const EXTERNAL: &str = "EXT";

fn source(fields: &[Value]) -> &str {
    match fields.get(SOURCE) {
        Some(Value::Str(s)) => s,
        _ => "",
    }
}

/// A series' name without what was said after it in brackets, "Hemoglobin (g/L)" being still hemoglobin
fn base(name: &str) -> String {
    let (name, end) = match name.strip_suffix('\n') {
        Some(name) => (name, "\n"),
        None => (name, ""),
    };
    let cut = name.strip_suffix(')').and_then(|inner| {
        let (base, said) = inner.rsplit_once(" (")?;
        (!said.contains(['(', ')'])).then_some(base)
    });
    match cut {
        Some(base) => format!("{base}{end}"),
        None => format!("{name}{end}"),
    }
}

impl Out<'_> {
    /// "... (External)" series fold into their own (same units only), and one source's copy of another's result that
    /// day goes. One source's same value at two times of a day is two results.
    pub(super) fn fold_external(&mut self, b: &mut Budget) -> Result<(), Stop> {
        let listed = &self.external;
        let mut pairs: Vec<(String, String)> = listed
            .iter()
            .map(|(&alias, &canon)| (alias.to_owned(), canon.to_owned()))
            .collect();
        for name in self.labs.keys() {
            if let Some(own) = name.strip_suffix(" (External)")
                && !listed.contains_key(name.as_str())
            {
                b.hold(block(name.len()) + block(own.len()) + 2 * size_of::<(String, String)>())?;
                pairs.push((name.clone(), own.to_owned()));
            }
        }
        for (external, own) in pairs {
            let (Some(a), Some(c)) = (self.labs.get(&external), self.labs.get(&own)) else {
                continue;
            };
            let apart = !a.unit.is_empty() && !c.unit.is_empty() && a.split != c.split;
            if apart {
                continue;
            }
            let Some(mut a) = self.labs.swap_remove(&external) else {
                continue;
            };
            let Some(c) = self.labs.get_mut(&own) else {
                continue;
            };
            b.cells(a.points.len())?;
            for point in &mut a.points {
                // a point has its number, limits, flag and value before its source
                if point.fields.len() > SOURCE {
                    if let Some(at) = point.fields.get_mut(SOURCE) {
                        *at = str_value(EXTERNAL);
                    }
                } else {
                    point.fields.push(str_value(EXTERNAL));
                }
            }
            c.points.append(&mut a.points);
            c.texts.append(&mut a.texts);
            for (order, n) in a.panels {
                *c.panels.entry(order).or_insert(0) += n;
            }
        }
        for series in self.labs.values_mut() {
            let when = if series.vital { 16 } else { 10 };
            b.cells(series.points.len())?;
            series.points.sort_by(|a, c| {
                let (x, y) = (source(&a.fields), source(&c.fields));
                start(&a.t, when)
                    .cmp(start(&c.t, when))
                    .then_with(|| (x == EXTERNAL, x).cmp(&(y == EXTERNAL, y)))
            });
            // by the day (or minute) and the value: whose it is, and its times
            let mut seen: HashMap<(String, u64), (String, HashSet<String>)> = HashMap::new();
            series.points.retain(|p| {
                // 0.0 and -0.0 are one value
                let value = (
                    start(&p.t, when).to_owned(),
                    (round_to(p.x, 4) + 0.0).to_bits(),
                );
                let said = source(&p.fields);
                let (whose, times) = seen
                    .entry(value)
                    .or_insert_with(|| (said.to_owned(), HashSet::new()));
                let minute = start(&p.t, 16);
                let keep = times.is_empty()
                    || whose == said && said != EXTERNAL && !times.contains(minute);
                if keep {
                    times.insert(minute.to_owned());
                }
                keep
            });
        }
        Ok(())
    }

    /// The series as the data lists them: the most results first, each with a key that no other has
    pub(super) fn series_list(&mut self, b: &mut Budget) -> Result<Vec<Value>, Stop> {
        struct Listed {
            name: String,
            key: String,
            panel: String,
            series: Series,
        }
        let names = &self.ask.names;
        let mut listed = Vec::new();
        for (name, mut series) in std::mem::take(&mut self.labs) {
            b.cells(series.points.len() + series.texts.len())?;
            series
                .points
                .sort_by(|a, c| a.t.cmp(&c.t).then_with(|| a.x.total_cmp(&c.x)));
            // the first of those that came most often
            let mut panel = ("", 0);
            for (order, &n) in &series.panels {
                if n > panel.1 {
                    panel = (order, n);
                }
            }
            let panel = panel.0.to_owned();
            // never the blood test's code for what was measured in something else
            let canon = (!series.apart)
                .then(|| {
                    let found = |n: &str| {
                        names
                            .canonical(n, "")
                            .filter(|c| !c.is_empty())
                            .map(str::to_owned)
                    };
                    found(&name).or_else(|| found(&base(&name)))
                })
                .flatten();
            let loinc = canon
                .and_then(|canon| names.loinc_of(&canon).map(str::to_owned))
                .filter(|l| !l.is_empty())
                .or_else(|| series.loinc.clone());
            let key = loinc
                .as_deref()
                .and_then(loinc_series)
                .or_else(|| series.code.as_ref().and_then(epic_component_series))
                .unwrap_or_else(|| epic_name_series(&name));
            listed.push(Listed {
                name,
                key,
                panel,
                series,
            });
        }
        // one code in several units: each of those series adds its unit
        let mut groups: IndexMap<String, (usize, Vec<String>)> = IndexMap::new();
        for one in &listed {
            let group = groups.entry(one.key.clone()).or_default();
            group.0 += 1;
            if group.1.len() < 2 && !group.1.contains(&one.series.unit) {
                group.1.push(one.series.unit.clone());
            }
        }
        for one in &mut listed {
            if groups
                .get(&one.key)
                .is_some_and(|(n, units)| *n > 1 && units.len() > 1)
            {
                let unit = Some(one.series.unit.as_str());
                one.key
                    .push_str(&series_suffix(Suffix::NameAsIs, unit, None));
            }
        }
        // still shared: two names of one code and unit; each adds its name
        let mut shared: IndexMap<String, usize> = IndexMap::new();
        for one in &listed {
            *shared.entry(one.key.clone()).or_insert(0) += 1;
        }
        for one in &mut listed {
            if shared.get(&one.key).is_some_and(|&n| n > 1) {
                one.key
                    .push_str(&series_suffix(Suffix::NameLower, None, Some(&one.name)));
            }
        }
        listed.sort_by(|a, c| {
            let by_n = c.series.points.len().cmp(&a.series.points.len());
            by_n.then_with(|| a.name.cmp(&c.name))
        });
        let mut out = Vec::new();
        for one in listed {
            let mut series = one.series;
            let n = series.points.len();
            let mut texts = Vec::new();
            for (t, value) in series.texts.drain(..) {
                let Value::Str(value) = value else {
                    return Err(shape());
                };
                texts.push((t, value));
            }
            texts.sort();
            let mut points = Vec::with_capacity(n);
            for point in series.points {
                // a limit is a number or nothing, and the value a text
                let odd_limit = [2, 3].iter().any(|&at| {
                    !matches!(
                        point.fields.get(at),
                        Some(Value::Null | Value::Int(_) | Value::Float(_))
                    )
                });
                if odd_limit || !matches!(point.fields.get(5), Some(Value::Str(_))) {
                    return Err(shape());
                }
                points.push(Value::Array(point.fields));
            }
            let texts = texts
                .into_iter()
                .map(|(t, said)| Value::Array(vec![Value::Str(t), Value::Str(said)]))
                .collect();
            let mut fields = vec![
                ("name", str_value(&one.name)),
                ("unit", str_value(&series.unit)),
                ("panel", str_value(&one.panel)),
                ("n", int(n)),
            ];
            let loinc = names.loinc_of(&one.name).filter(|l| !l.is_empty());
            fields.extend(loinc.map(|l| ("loinc", str_value(l))));
            fields.extend([
                ("key", str_value(&one.key)),
                ("pts", Value::Array(points)),
                ("txt", Value::Array(texts)),
            ]);
            let series = Value::Object(record(fields));
            b.hold(block(one.key.len()) + 8 * size_of::<Value>())?;
            out.push(series);
        }
        Ok(out)
    }
}
