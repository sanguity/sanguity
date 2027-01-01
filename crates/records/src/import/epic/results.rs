//! Test results: one event for each, one for each day of lab work, their series, and stays guessed from those of
//! inpatients

use std::collections::{BTreeSet, HashMap};

use indexmap::IndexMap;
use pycompat::json::{Object, Style, Value, py_str, write};

use crate::import::clinical::{self, folded, lab_day_title};
use crate::import::shared::{CANT_BE_ADDED, Left, Names};
use crate::import::{Budget, Refusal, Stop};
use crate::keys::source::{Field, epic_labday_id};
use crate::labs::build::day_sub;
use crate::labs::number::{DecimalComma, Number, comparator, whole};
use crate::labs::ranges::{Bounds, range_edge, range_text, report_flag};
use crate::labs::row::block;

use super::EpicRefusal;
use super::out::{Out, Point, Record, hkey, int, opt, record, str_value};
use super::read::{dict, get, kept, list, object, over, said, shape, text};

const KINDS: [(&str, &str, i32); 4] = [
    ("LAB", "lab", 1),
    ("IMAGING", "imaging", 2),
    ("PROCEDURE", "procedure", 4),
    ("OTHER", "study", 3),
];

/// What one export's results are read with
pub(super) struct Source<'a> {
    pub rel: &'a str,
    pub org: &'a str,
    pub tag: Option<&'a str>,
    /// Stays are guessed from the results, as the export lists none
    pub infer_stays: bool,
}

#[derive(Default)]
struct LabDay {
    n: usize,
    abn: usize,
    orders: BTreeSet<String>,
    ids: Vec<usize>,
    /// The earliest of the day's results
    first: String,
}

/// The times of inpatient results: by the admission they name, and of those that name none
#[derive(Default)]
struct Inpatient {
    admissions: IndexMap<String, Vec<String>>,
    times: Vec<String>,
}

/// What is made of the results once they are all read
#[derive(Default)]
struct Found {
    days: IndexMap<String, LabDay>,
    inpatient: Inpatient,
}

/// The kind of event a result type makes; a type that isn't one is a study
fn kind(result_type: Option<&Value>) -> Result<&'static str, Stop> {
    let code = match result_type {
        Some(Value::Array(_) | Value::Object(_)) => return Err(shape()),
        Some(Value::Str(s)) => KINDS
            .iter()
            .find(|(name, _, n)| s == name || *s == n.to_string()),
        Some(Value::Bool(true)) => KINDS.first(),
        Some(v) => KINDS.iter().find(|(_, _, n)| super::read::is_number(v, *n)),
        None => None,
    };
    Ok(code.map_or("study", |(_, kind, _)| kind))
}

/// Whether a report's text has a tag in it: "<", a letter, and ">" with no "<" between
fn has_tag(html: &str) -> bool {
    html.split('<').skip(1).any(|after| {
        let letter = after.chars().next().map(folded);
        letter.is_some_and(|c| c.is_ascii_lowercase()) && after.contains('>')
    })
}

/// `json.dumps(v, indent=1)`, held in the budget as it is written
fn indented(v: &Value, b: &mut Budget) -> Result<String, Stop> {
    const STYLE: Style = Style {
        ascii: true,
        sort_keys: false,
        compact: false,
    };
    fn put(
        v: &Value,
        depth: usize,
        out: &mut String,
        held: &mut usize,
        b: &mut Budget,
    ) -> Result<(), Stop> {
        let line = |out: &mut String, depth: usize| {
            out.push('\n');
            out.extend(std::iter::repeat_n(' ', depth));
        };
        match v {
            Value::Array(items) if !items.is_empty() => {
                out.push('[');
                for (at, item) in items.iter().enumerate() {
                    if at > 0 {
                        out.push(',');
                    }
                    line(out, depth + 1);
                    put(item, depth + 1, out, held, b)?;
                }
                line(out, depth);
                out.push(']');
            }
            Value::Object(fields) if !fields.is_empty() => {
                out.push('{');
                for (at, (key, item)) in fields.iter().enumerate() {
                    if at > 0 {
                        out.push(',');
                    }
                    line(out, depth + 1);
                    out.push_str(&write(&str_value(key.as_str()), STYLE));
                    out.push_str(": ");
                    put(item, depth + 1, out, held, b)?;
                }
                line(out, depth);
                out.push('}');
            }
            _ => out.push_str(&write(v, STYLE)),
        }
        if out.len() > *held {
            b.hold(out.len())?;
            *held += out.len();
        }
        Ok(())
    }
    let (mut out, mut held) = (String::new(), 0);
    let done = put(v, 0, &mut out, &mut held, b);
    b.release(held);
    done.map(|()| out)
}

/// A result's report, its addenda included: each part's name, its text and whether that is HTML
fn report(r: &Object, b: &mut Budget) -> Result<Vec<Value>, Stop> {
    let study = dict(r.get("studyResult"))?;
    let mut report = Vec::new();
    let part = |name: &str, text: String, html: bool| {
        Value::Array(vec![
            str_value(name),
            Value::Str(text),
            int(usize::from(html)),
        ])
    };
    for name in ["impression", "narrative", "combinedRTFNarrativeImpression"] {
        let p = dict(get(study, name))?;
        if said(get(p, "hasContent")).is_none() {
            continue;
        }
        let html = text(get(p, "contentAsHtml"))?;
        if has_tag(html) {
            report.push(part(name, html.to_owned(), true));
        } else {
            let plain = text(get(p, "contentAsString"))?;
            let plain = if plain.is_empty() {
                crate::read::html::unescape(html)
            } else {
                plain.to_owned()
            };
            report.push(part(name, plain, false));
        }
    }
    let mut held = 0;
    for addendum in over(get(study, "addenda"))? {
        let written = indented(&addendum, b)?;
        let bytes = block(written.len()) + 4 * size_of::<Value>();
        b.hold(bytes)?;
        held += bytes;
        report.push(part("addendum", written, false));
    }
    // the record holds it from here
    b.release(held);
    Ok(report)
}

/// The words of the providers' comments
fn comments(r: &Object) -> Result<Vec<Value>, Stop> {
    let mut out = Vec::new();
    for comment in over(r.get("providerComments"))? {
        let said = match comment.as_ref() {
            Value::Object(o) => o.get("text"),
            other => Some(other),
        };
        if let Some(Value::Str(s)) = said {
            let words = crate::read::html::strip(s);
            let words = pycompat::text::strip(&words);
            if !words.is_empty() {
                out.push(str_value(words));
            }
        }
    }
    Ok(out)
}

/// A limit of a component's range as a number to compare with; one that is no number compares with nothing
fn limit(v: Option<&Value>) -> Option<Number> {
    let (value, whole) = match v {
        None | Some(Value::Null) => return None,
        Some(Value::Int(n)) => (n.to_f64().unwrap_or(f64::NAN), true),
        Some(Value::Float(x)) => (*x, false),
        Some(Value::Bool(x)) => (f64::from(u8::from(*x)), true),
        Some(_) => (f64::NAN, false),
    };
    Some(Number { value, whole })
}

/// A limit read from a range's text, as a point keeps it
fn read_limit(n: Option<Number>) -> Value {
    match n {
        None => Value::Null,
        Some(n) if n.whole => whole(n.value),
        Some(n) => Value::Float(n.value),
    }
}

/// What one result's components are told by
struct Of<'a> {
    order: Option<&'a str>,
    name: Option<&'a str>,
    time: &'a str,
    specimen: Option<&'a str>,
}

impl Out<'_> {
    /// The series a component goes into: its listed name where the units agree with what is there, "<name> (<org>)"
    /// where they don't. An "(External)" name stays until it is folded into its own at the end.
    fn component_series(&self, name: &str, unit: &str, source: &Source, of: &Of) -> (String, bool) {
        let names = &self.ask.names;
        let label = if source.org.is_empty() {
            unit
        } else {
            source.org
        };
        let panels: Vec<&str> = [of.order, of.name].into_iter().flatten().collect();
        let told = names.series(name, "", &panels, of.specimen);
        if told != name && names.specimen_base(&told).is_some() {
            return (names.resolve(&told, unit, label, &self.units), true);
        }
        if name.ends_with(" (External)") || self.external.contains_key(name) {
            return (name.to_owned(), false);
        }
        (names.resolve(name, unit, label, &self.units), false)
    }

    /// One component into its series; its row, and whether it is flagged
    fn component(
        &mut self,
        c: &Value,
        source: &Source,
        of: &Of,
        b: &mut Budget,
    ) -> Result<(Value, bool), Stop> {
        let c = object(c)?;
        let info = dict(c.get("componentInfo"))?;
        let result = dict(c.get("componentResultInfo"))?;
        let name = match text(get(info, "name"))? {
            "" => "?",
            name => name,
        };
        let unit = text(get(info, "units"))?;
        let range = dict(get(result, "referenceRange"))?;
        let v = get(result, "numericValue");
        let value = get(result, "value");
        if matches!(
            value,
            Some(Value::Bool(_) | Value::Array(_) | Value::Object(_))
        ) {
            return Err(shape());
        }
        let formatted = text(get(range, "formattedReferenceRange"))?;
        let (raw_lo, raw_hi) = (get(range, "low"), get(range, "high"));
        let (mut lo, mut hi) = (limit(raw_lo), limit(raw_hi));
        let (mut lo_kept, mut hi_kept) = (
            raw_lo.cloned().unwrap_or(Value::Null),
            raw_hi.cloned().unwrap_or(Value::Null),
        );
        if lo.is_none() && hi.is_none() {
            (lo, hi, _) = range_text(formatted, DecimalComma::Unknown);
            (lo_kept, hi_kept) = (read_limit(lo), read_limit(hi));
        }
        let edge = range_edge(formatted, lo, hi, DecimalComma::Unknown);
        let number = match v {
            Some(Value::Int(n)) => n.to_f64().map(|x| Number {
                value: x,
                whole: true,
            }),
            Some(Value::Float(x)) => Some(Number {
                value: *x,
                whole: false,
            }),
            _ => None,
        };
        let printed = said(value).map(py_str).unwrap_or_default();
        // naming the series reads these words again for each component
        let words = [
            Some(name),
            Some(unit),
            Some(source.org),
            of.order,
            of.name,
            of.specimen,
        ];
        let words: usize = words.into_iter().flatten().map(str::len).sum();
        b.cells(1 + words / 64)?;
        let bounds = Bounds { lo, hi, edge };
        let flag = report_flag("", number, &bounds, comparator(&printed));

        let (series_name, apart) = self.component_series(name, unit, source, of);
        let order = of.order.filter(|o| !o.is_empty()).or(of.name).unwrap_or("");
        let new = !self.labs.contains_key(&series_name);
        let series = self.series(&series_name, unit, b)?;
        if new {
            series.apart = apart;
            series.code = (!apart)
                .then(|| get(info, "componentID").cloned())
                .flatten();
        }
        if !series.panels.contains_key(order) {
            b.hold(block(order.len()) + 2 * size_of::<(String, usize)>())?;
        }
        *series.panels.entry(order.to_owned()).or_insert(0) += 1;

        let value_said = said(value).cloned().unwrap_or_else(|| str_value(""));
        let row = Value::Array(vec![
            str_value(name),
            value.cloned().unwrap_or(Value::Null),
            str_value(unit),
            str_value(formatted),
            str_value(&flag),
        ]);
        if let Some(n) = number {
            let mut fields = vec![
                str_value(of.time),
                v.cloned().unwrap_or(Value::Null),
                lo_kept,
                hi_kept,
                str_value(&flag),
                value_said,
            ];
            let sign = edge.sign();
            if !sign.is_empty() {
                fields.extend([opt(source.tag), str_value(sign)]);
            } else if let Some(tag) = source.tag {
                fields.push(str_value(tag));
            }
            let point = Value::Array(fields);
            b.hold(crate::import::ccda::heap(&point) + block(of.time.len()) + size_of::<Point>())?;
            if let Value::Array(fields) = point {
                series.points.push(Point {
                    t: of.time.to_owned(),
                    x: n.value,
                    fields,
                });
            }
        } else {
            b.hold(
                crate::import::ccda::heap(&value_said)
                    + block(of.time.len())
                    + 2 * size_of::<(String, Value)>(),
            )?;
            series.texts.push((of.time.to_owned(), value_said));
        }
        Ok((row, !flag.is_empty()))
    }

    /// One dated result: its components into their series, and its event, hidden where the day's stands for it
    fn result(
        &mut self,
        d: &Object,
        r: &Object,
        group: Option<&Object>,
        source: &Source,
        found: &mut Found,
        b: &mut Budget,
    ) -> Result<bool, Stop> {
        let m = dict(r.get("orderMetadata"))?;
        let time = match said(get(m, "prioritizedInstantISO")) {
            None => None,
            Some(Value::Str(s)) => crate::labs::days::iso(s, Some(&mut self.notes.impossible)),
            Some(_) => return Err(shape()),
        };
        let Some(t) = time.filter(|t| !t.is_empty()) else {
            return Ok(false);
        };
        let kind = kind(get(m, "resultType"))?;
        if said(get(group, "isInpatient")).is_some() {
            match said(get(group, "formattedEncounterDate")) {
                Some(Value::Str(admitted)) => {
                    b.hold(2 * block(t.len()) + block(admitted.len()))?;
                    let times = found
                        .inpatient
                        .admissions
                        .entry(admitted.clone())
                        .or_default();
                    times.push(t.clone());
                }
                Some(Value::Array(_) | Value::Object(_)) => return Err(shape()),
                Some(_) if source.infer_stays => return Err(shape()),
                Some(_) => {}
                None => {
                    b.hold(block(t.len()) + 2 * size_of::<String>())?;
                    found.inpatient.times.push(t.clone());
                }
            }
        }
        let order = kept(d.get("orderName"))?;
        let name = kept(r.get("name"))?;
        let provider = kept(get(m, "orderProviderName"))?;
        let status = kept(get(m, "resultStatus"))?;
        let of = Of {
            order,
            name,
            time: &t,
            specimen: match get(m, "specimensDisplay") {
                Some(Value::Str(s)) => Some(s),
                _ => None,
            },
        };
        let (mut rows, mut abn, mut held) = (Vec::new(), 0, 0);
        for c in list(r.get("resultComponents"))? {
            let (row, flagged) = self.component(c, source, &of, b)?;
            abn += usize::from(flagged);
            let bytes = crate::import::ccda::heap(&row) + size_of::<Value>();
            b.hold(bytes)?;
            held += bytes;
            rows.push(row);
        }
        let report = report(r, b)?;
        let comments = comments(r)?;
        let dx = list(get(m, "associatedDiagnoses"))?;
        for one in dx {
            kept(Some(one))?;
        }
        let lab = dict(get(m, "resultingLab"))?;
        let contact = kept(get(group, "contactType"))?;
        let sub: Vec<&str> = [provider, status, contact, Some(source.org)]
            .into_iter()
            .flatten()
            .filter(|part| !part.is_empty())
            .collect();
        let sub = sub.join(" \u{b7} ");
        let has_report = !report.is_empty();
        let n = rows.len();
        let detail = record(vec![
            ("type", str_value("result")),
            ("order", opt(order)),
            ("name", opt(name)),
            (
                "collected",
                opt(kept(get(m, "collectionTimestampsDisplay"))?),
            ),
            ("resulted", opt(kept(get(m, "resultTimestampDisplay"))?)),
            ("provider", opt(provider)),
            ("status", opt(status)),
            ("specimen", opt(kept(get(m, "specimensDisplay"))?)),
            ("lab", opt(kept(get(lab, "name"))?)),
            ("dx", Value::Array(dx.to_vec())),
            ("rows", Value::Array(rows)),
            ("report", Value::Array(report)),
            ("comments", Value::Array(comments)),
        ]);
        // the event holds the rows from here
        b.release(held);
        let key = hkey(
            &[
                &t,
                kind,
                order.unwrap_or(""),
                name.unwrap_or(""),
                provider.unwrap_or(""),
                source.org,
            ]
            .map(Field::Text),
        );
        let order = order.filter(|o| !o.is_empty());
        let mut event = Record {
            t: &t,
            kind: "labitem",
            title: order.unwrap_or("Lab"),
            sub: Value::Str(sub),
            detail: Some(detail),
            end: None,
            key,
            extra: Vec::new(),
        };
        if kind == "lab" && !has_report {
            event.extra = vec![("abn", int(abn)), ("hidden", int(1))];
            let day = pycompat::text::first(&t, 10);
            if !found.days.contains_key(day) {
                b.hold(2 * block(day.len()) + size_of::<(String, LabDay)>())?;
            }
            let id = self.add(event, b)?;
            let day = found.days.entry(day.to_owned()).or_default();
            day.n += n;
            day.abn += abn;
            let order = order.unwrap_or("");
            if !day.orders.contains(order) {
                b.hold(block(order.len()) + 2 * size_of::<String>())?;
                day.orders.insert(order.to_owned());
            }
            b.hold(2 * size_of::<usize>())?;
            day.ids.extend(id);
            if day.first.is_empty() || t < day.first {
                b.hold(block(t.len()))?;
                day.first.clone_from(&t);
            }
        } else {
            event.kind = if kind == "lab" { "study" } else { kind };
            event.title = order.or(name.filter(|n| !n.is_empty())).unwrap_or("Result");
            if abn > 0 {
                event.extra = vec![("abn", int(abn))];
            }
            self.add(event, b)?;
        }
        Ok(true)
    }

    /// The results of one export's file
    pub(super) fn results(
        &mut self,
        tr: &Object,
        source: &Source,
        b: &mut Budget,
    ) -> Result<(), Stop> {
        let groups = match said(tr.get("groups")) {
            None => Some(&[][..]),
            Some(Value::Array(groups)) => Some(groups.as_slice()),
            Some(_) => None,
        };
        let (Some(groups), Some(Value::Object(results))) = (groups, tr.get("details")) else {
            let rel = source.rel;
            self.leave(
                Left {
                    said: Some(format!(
                        "{rel} has no \"details\" of test results, so no results were read."
                    )),
                    n: 0,
                    one: "The test results file can't be read, so its results can't be added.",
                    many: "",
                    so: CANT_BE_ADDED,
                    names: Names::None,
                },
                b,
            )?;
            return Ok(());
        };
        let mut group_of: HashMap<String, &Object> = HashMap::new();
        for group in groups {
            let Value::Object(group) = group else {
                continue;
            };
            for key in over(group.get("resultList"))? {
                match key.as_ref() {
                    Value::Str(key) => {
                        if !group_of.contains_key(key) {
                            b.hold(block(key.len()) + 2 * size_of::<(String, &Object)>())?;
                        }
                        group_of.insert(key.clone(), group);
                    }
                    Value::Array(_) | Value::Object(_) => return Err(shape()),
                    _ => b.cells(1)?,
                }
            }
        }
        let mut found = Found::default();
        let mut undated: Vec<String> = Vec::new();
        for (key, d) in results {
            let group = group_of.get(key.as_str()).copied();
            let d = dict(Some(d))?;
            for r in list(get(d, "results"))? {
                let r = object(r)?;
                let Some(d) = d else { continue };
                if !self.result(d, r, group, source, &mut found, b)? {
                    let named = said(d.get("orderName")).or(r.get("name"));
                    let named = match named {
                        Some(Value::Str(s)) => s.as_str(),
                        _ => "",
                    };
                    b.hold(block(named.len()) + 2 * size_of::<String>())?;
                    undated.push(named.to_owned());
                }
            }
        }
        let n = undated.len();
        if n > 0 {
            let (s, were) = if n == 1 { ("", "was") } else { ("s", "were") };
            let rel = source.rel;
            self.leave(
                Left {
                    said: Some(format!(
                        "{n} result{s} in {rel} had no date and {were} left out."
                    )),
                    n,
                    one: "result has no date",
                    many: "results have no date",
                    so: CANT_BE_ADDED,
                    names: Names::Each(&undated),
                },
                b,
            )?;
        }
        self.lab_days(found.days, source, b)?;
        if source.infer_stays {
            self.inferred(found.inpatient, source.org, b)?;
        }
        Ok(())
    }

    /// One visible event for each day of lab work, linking to that day's results
    fn lab_days(
        &mut self,
        days: IndexMap<String, LabDay>,
        source: &Source,
        b: &mut Budget,
    ) -> Result<(), Stop> {
        for (day, lab) in days {
            let orders: Vec<&str> = lab
                .orders
                .iter()
                .map(String::as_str)
                .filter(|o| !o.is_empty())
                .collect();
            let mut extra = Vec::new();
            if lab.abn > 0 {
                extra.push(("abn", int(lab.abn)));
            }
            extra.push(("src", opt(source.tag)));
            let ids = lab.ids.iter().map(|&id| int(id)).collect();
            let title = lab_day_title(lab.n, source.org);
            self.add(
                Record {
                    t: &lab.first,
                    kind: "lab",
                    title: &title,
                    sub: Value::Str(day_sub(&orders)),
                    detail: Some(record(vec![
                        ("type", str_value("labday")),
                        ("ids", Value::Array(ids)),
                    ])),
                    end: None,
                    key: epic_labday_id(&day, source.org),
                    extra,
                },
                b,
            )?;
        }
        Ok(())
    }

    /// Hospital stays guessed from inpatient results
    fn inferred(&mut self, inpatient: Inpatient, org: &str, b: &mut Budget) -> Result<(), Stop> {
        let admissions: Vec<(String, Vec<String>)> = inpatient.admissions.into_iter().collect();
        // each stay made has a copy of the organisation's name
        let most = admissions.len() + inpatient.times.len();
        let copies = most.saturating_mul(2 * org.len());
        b.hold(copies)?;
        let stays = clinical::inferred_stays(&admissions, &inpatient.times, org)
            .map_err(|_| Refusal::Epic(EpicRefusal::Date))?;
        // the events hold their own from here
        b.release(copies);
        for stay in stays {
            let admit = match stay.detail.get("admit") {
                Some(Value::Str(s)) => s.clone(),
                _ => String::new(),
            };
            let key = hkey(&[&stay.t, "stay", &stay.title, &admit].map(Field::Text));
            self.add(
                Record {
                    t: &stay.t,
                    kind: "stay",
                    title: &stay.title,
                    sub: Value::Str(stay.sub),
                    detail: Some(stay.detail),
                    end: Some(&stay.end),
                    key,
                    extra: Vec::new(),
                },
                b,
            )?;
        }
        Ok(())
    }
}
