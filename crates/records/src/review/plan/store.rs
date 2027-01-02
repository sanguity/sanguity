//! The profile's rows as the duplicate check asks about them

use std::collections::{BTreeSet, HashMap};

use pycompat::json::Value;

use super::words::*;
use crate::base::identity::merge;
use crate::base::kinds::{self, Part};
use crate::error::LogicError;
use crate::labs::map;
use crate::snapshot::ctx::Ctx;
use crate::snapshot::records::Map;
use crate::snapshot::rows::{Bodies, EventBody, ResultRow, Rows};

/// The importer of an export uploaded, which every import's records are held against
const EXPORT: &str = "sanguity";

static NULL: Value = Value::Null;

/// A stored series: its import, and its body as read
pub(super) struct Saved {
    pub(super) id: i64,
    pub(super) import: i64,
    pub(super) body: Map,
}

/// A series without a source key, with its results
pub(super) struct Keyless {
    pub(super) body: Map,
    pub(super) points: Vec<Value>,
}

/// A stored event
#[derive(Clone, Copy)]
pub(super) struct Stored<'a> {
    pub(super) id: i64,
    pub(super) import: i64,
    raw: &'a EventBody,
}

impl<'a> Stored<'a> {
    pub(super) fn body(&self) -> &'a Value {
        &self.raw.body
    }

    pub(super) fn detail(&self) -> &'a Value {
        self.raw.detail.as_ref().unwrap_or(&NULL)
    }

    pub(super) fn cost(&self) -> &'a Value {
        self.raw.cost.as_ref().unwrap_or(&NULL)
    }
}

/// An import: its profile-wide lists as read, and when it was saved
pub(super) struct Import {
    pub(super) id: i64,
    pub(super) meta: Map,
    pub(super) at: i64,
}

/// The profile's rows, its bodies still held, indexed once
pub struct Store<'a> {
    pub(super) ctx: &'a Ctx<'a>,
    bodies: &'a Bodies,
    events: Vec<Stored<'a>>,
    /// By source key, in id order
    by_key: HashMap<&'a str, Vec<usize>>,
    by_import: HashMap<i64, Vec<usize>>,
    pub(super) series: Vec<Saved>,
    /// Whether the profile has a series, one that can be read or not
    pub(super) any_series: bool,
    series_at: HashMap<i64, usize>,
    series_by_key: HashMap<String, Vec<i64>>,
    results: HashMap<i64, Vec<usize>>,
    result_rows: &'a [ResultRow],
    /// Oldest import first
    pub(super) imports: Vec<Import>,
    formats: HashMap<i64, &'a str>,
    /// The server of the connection that saved an import
    pub(super) bases: HashMap<i64, &'a str>,
}

impl<'a> Store<'a> {
    /// `rows` with its bodies not yet taken
    pub fn new(rows: &'a Rows, ctx: &'a Ctx<'a>) -> Result<Store<'a>, LogicError> {
        let bodies = rows.bodies()?;
        let mut events: Vec<Stored<'a>> = rows
            .events
            .iter()
            .zip(&bodies.events)
            .map(|(row, raw)| Stored {
                id: row.id,
                import: row.import_id,
                raw,
            })
            .collect();
        events.sort_by_key(|e| e.id);
        let mut by_key: HashMap<&str, Vec<usize>> = HashMap::new();
        let mut by_import: HashMap<i64, Vec<usize>> = HashMap::new();
        for (at, e) in events.iter().enumerate() {
            if let Some(key) = object_of(e.body()).and_then(key_of) {
                by_key.entry(key).or_default().push(at);
            }
            by_import.entry(e.import).or_default().push(at);
        }
        let mut left = 0;
        let series: Vec<Saved> = map::saved(rows, bodies.series.clone(), ctx.edition, &mut left)
            .into_iter()
            .map(|s| Saved {
                id: s.id,
                import: s.import,
                body: s.body,
            })
            .collect();
        let mut series_by_key: HashMap<String, Vec<i64>> = HashMap::new();
        for s in &series {
            if let Some(key) = key_of(&s.body) {
                series_by_key.entry(key.to_owned()).or_default().push(s.id);
            }
        }
        let series_at = series
            .iter()
            .enumerate()
            .map(|(at, s)| (s.id, at))
            .collect();
        let mut results: HashMap<i64, Vec<usize>> = HashMap::new();
        for (at, r) in rows.results.iter().enumerate() {
            results.entry(r.series_id).or_default().push(at);
        }
        let mut imports: Vec<Import> = rows
            .imports
            .iter()
            .map(|i| Import {
                id: i.id,
                meta: kinds::meta_of(i.meta.clone(), ctx.edition, &mut left),
                at: i.at,
            })
            .collect();
        imports.sort_by_key(|i| i.id);
        let servers: HashMap<i64, &str> = rows
            .connections
            .iter()
            .map(|c| (c.id, &*c.fhir_base))
            .collect();
        let bases = rows
            .imports
            .iter()
            .filter_map(|i| Some((i.id, *servers.get(&i.connection_id?)?)))
            .collect();
        Ok(Store {
            ctx,
            bodies,
            events,
            by_key,
            by_import,
            series,
            any_series: !rows.series.is_empty(),
            series_at,
            series_by_key,
            results,
            result_rows: &rows.results,
            imports,
            formats: rows.imports.iter().map(|i| (i.id, &*i.format)).collect(),
            bases,
        })
    }

    pub(super) fn has_event(&self, key: &str) -> bool {
        self.by_key.contains_key(key)
    }

    pub(super) fn events_keyed(&self, key: &str) -> impl Iterator<Item = Stored<'a>> + '_ {
        let at = self.by_key.get(key).into_iter().flatten();
        at.filter_map(|&at| self.events.get(at).copied())
    }

    /// The events of these keys, in id order
    pub(super) fn with_keys<'k>(&self, keys: impl IntoIterator<Item = &'k str>) -> Vec<Stored<'a>> {
        let keys: BTreeSet<&str> = keys.into_iter().collect();
        let mut out: Vec<Stored<'a>> = keys
            .into_iter()
            .flat_map(|k| self.events_keyed(k))
            .collect();
        out.sort_by_key(|e| e.id);
        out
    }

    /// The result events these imports brought, in id order
    pub(super) fn lab_items(&self, imports: &BTreeSet<i64>) -> Vec<Stored<'a>> {
        let mut out: Vec<Stored<'a>> = imports
            .iter()
            .flat_map(|i| self.by_import.get(i).into_iter().flatten())
            .filter_map(|&at| self.events.get(at).copied())
            .filter(|e| matches!(get(e.body(), "k"), Some(Value::Str(k)) if k == "labitem"))
            .collect();
        out.sort_by_key(|e| e.id);
        out
    }

    pub(super) fn series_keyed(&self, key: &str) -> &[i64] {
        self.series_by_key.get(key).map_or(&[], Vec::as_slice)
    }

    pub(super) fn series_of(&self, id: i64) -> Option<&Saved> {
        self.series.get(*self.series_at.get(&id)?)
    }

    /// Whether an import of the importer `fmt` brought it: every import's for an export
    pub(super) fn of_format(&self, import: i64, fmt: &str) -> bool {
        let format = self.formats.get(&import);
        format.is_some_and(|f| fmt == EXPORT || *f == fmt)
    }

    /// The results of a series that can be shown: each with its id and import
    pub(super) fn results(&self, series: i64) -> impl Iterator<Item = (i64, i64, Value)> + '_ {
        let at = self.results.get(&series).into_iter().flatten();
        at.filter_map(|&at| {
            let row = self.result_rows.get(at)?;
            let body = self.bodies.results.get(at)?.body.clone();
            let mut left = 0;
            let point = kinds::read(Part::Point, body, self.ctx.edition, &mut left)?;
            Some((row.id, row.import_id, point))
        })
    }

    pub(super) fn texts(&self, series: i64) -> &[Value] {
        list(self.series_of(series).and_then(|s| s.body.get("txt")))
    }

    /// The results and text results of these series
    pub(super) fn series_points(&self, ids: &[i64]) -> (Vec<Value>, Vec<Value>) {
        let ids: BTreeSet<i64> = ids.iter().copied().collect();
        let points = ids.iter().flat_map(|&id| self.results(id).map(|r| r.2));
        let texts = ids.iter().flat_map(|&id| self.texts(id).iter().cloned());
        (points.collect(), texts.collect())
    }

    /// The events without a source key that imports of the importer brought, as stored
    pub(super) fn keyless_events(&self, fmt: &str) -> Vec<Map> {
        self.events
            .iter()
            .filter(|e| self.of_format(e.import, fmt))
            .filter_map(|e| object_of(e.body()))
            .filter(|body| key_of(body).is_none())
            .cloned()
            .collect()
    }

    /// The same of the series, each with its results
    pub(super) fn keyless_series(&self, fmt: &str) -> Vec<Keyless> {
        self.series
            .iter()
            .filter(|s| self.of_format(s.import, fmt) && key_of(&s.body).is_none())
            .map(|s| {
                let at = self.results.get(&s.id).into_iter().flatten();
                let points = at.filter_map(|&at| self.bodies.results.get(at));
                Keyless {
                    body: s.body.clone(),
                    points: points.map(|r| r.body.clone()).collect(),
                }
            })
            .collect()
    }

    /// The imports' profile-wide lists, put together
    pub(super) fn metas(&self) -> Map {
        let mut out = Map::new();
        for import in &self.imports {
            let mut meta = import.meta.clone();
            meta.remove("costs");
            merge(&mut out, meta);
        }
        out
    }
}
