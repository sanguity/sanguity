//! The panels lab charts are grouped in: a series whose report gave none is put in the one another report gave its name,
//! else the one the list names, and all series of one name are in one panel

use indexmap::IndexMap;
use pycompat::json::Value;
use pycompat::text::{join_words, lower, strip};

use super::names::{LabNames, truthy};
use crate::snapshot::records::Series;

/// The panel a series is put in; None for one that keeps what it has
pub type Panel = Option<Box<str>>;

/// A watch's metric and a visit's Vitals aren't labs
fn is_lab(series: &Series) -> bool {
    !series.rest.get("watch").is_some_and(truthy)
        && !matches!(series.rest.get("panel"), Some(Value::Str(p)) if p == "Vitals")
}

/// The results of a series
fn size(series: &Series) -> usize {
    let texts = match series.rest.get("txt") {
        Some(Value::Array(texts)) => texts.len(),
        _ => 0,
    };
    series.points.len().saturating_add(texts)
}

/// The first of the largest
fn most<'a, T>(counted: impl Iterator<Item = (&'a T, &'a usize)>) -> Option<&'a T> {
    let mut found: Option<(&T, usize)> = None;
    for (item, &count) in counted {
        if found.is_none_or(|(_, held)| count > held) {
            found = Some((item, count));
        }
    }
    found.map(|(item, _)| item)
}

/// For each series, the panel it is put in: one panel for all series of a name, the one its imports gave it that holds
/// other tests too, else the one the list names for it
pub fn of(labs: &[Series], names: &LabNames) -> Vec<Panel> {
    // by test, the results each panel holds, and by panel the results each spelling of it came with
    let mut votes: IndexMap<&str, IndexMap<String, usize>> = IndexMap::new();
    let mut spelled: IndexMap<String, IndexMap<&str, usize>> = IndexMap::new();
    for series in labs.iter().filter(|s| is_lab(s)) {
        if let Some(Value::Str(panel)) = series.rest.get("panel")
            && !strip(panel).is_empty()
        {
            let key = lower(&join_words(panel));
            let results = size(series);
            let held = votes.entry(&series.name).or_default();
            *held.entry(key.clone()).or_default() += results;
            *spelled.entry(key).or_default().entry(panel).or_default() += results;
        }
    }
    // how many tests' series each panel holds
    let mut tests: IndexMap<&str, usize> = IndexMap::new();
    for key in votes.values().flat_map(IndexMap::keys) {
        *tests.entry(key).or_default() += 1;
    }
    let chosen: IndexMap<&str, &str> = votes
        .iter()
        .filter_map(|(&name, held)| {
            let shared = |key: &str| tests.get(key).is_some_and(|&n| n > 1);
            let any_shared = held.keys().any(|key| shared(key));
            let pool = held.iter().filter(|(key, _)| !any_shared || shared(key));
            let key = most(pool)?;
            Some((name, *most(spelled.get(key)?.iter())?))
        })
        .collect();
    labs.iter()
        .map(|series| {
            let takes = match series.rest.get("panel") {
                Some(Value::Str(_)) => true,
                other => !other.is_some_and(truthy),
            };
            (is_lab(series) && takes).then(|| {
                let panel = chosen.get(&*series.name).copied();
                panel.unwrap_or_else(|| names.panel_of(&series.name)).into()
            })
        })
        .collect()
}

/// Puts each series in its panel
pub fn group(labs: &mut [Series], names: &LabNames) {
    let panels = of(labs, names);
    for (series, panel) in labs.iter_mut().zip(panels) {
        if let Some(panel) = panel {
            series.rest.insert("panel", Value::Str(panel.into()));
        }
    }
}
