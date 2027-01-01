//! Lab results: the Results sections' organizers, each a panel, and a lab day for each day they are of

use indexmap::IndexMap;
use pycompat::json::{Object, Value};
use pycompat::repr::repr;
use pycompat::text::{first as start, is_space, lower, strip};

use super::doc::{
    XSI_TYPE, first, hash_key, id_key, kids, named, own_time, person_name, said, when, words,
};
use super::out::{charted, count, heap, hold_noted, object, some, text};
use super::{Coded, Out, Page, Record, Section};
use crate::import::limits::RESULT_BYTES;
use crate::import::{Ask, Budget, Stop, clinical};
use crate::keys::source::Field;
use crate::labs::build::day_sub;
use crate::labs::number::{DecimalComma, Number, comparator, number_text, value_parts};
use crate::labs::ranges::{
    Bounds, Edge, interpretation_text, kept_flag_of, range_edge, range_part, range_text,
};
use crate::labs::row::block;
use crate::read::xml::Element;

const LOINC: &str = "2.16.840.1.113883.6.1";

/// A document says its numbers in no country's way
const COMMAS: DecimalComma = DecimalComma::Unknown;

/// An observation's value: the number, as reported, and the unit
pub(in crate::import) fn value(
    obs: Element,
    b: &mut Budget,
) -> Result<(Option<Number>, String, String), Stop> {
    let Some(v) = first(obs, &["value"]) else {
        return Ok((None, String::new(), String::new()));
    };
    let kind = v.attr(XSI_TYPE).unwrap_or_default();
    let kind = kind.rsplit(':').next().unwrap_or_default();
    Ok(match kind {
        "PQ" | "INT" | "REAL" => measured(v),
        "" if v.attr("value").is_some() => measured(v),
        "IVL_PQ" => {
            let (lo, hi) = (first(v, &["low"]), first(v, &["high"]));
            let raw = match (said(lo, "value"), said(hi, "value")) {
                (Some(lo), None) => format!(">={lo}"),
                (None, Some(hi)) => format!("<={hi}"),
                _ => String::new(),
            };
            let unit = lo.or(hi).and_then(|bound| bound.attr("unit"));
            (None, raw, unit.unwrap_or_default().to_owned())
        }
        "CD" | "CE" | "CO" | "CV" => {
            let mut raw = said(Some(v), "displayName").map(str::to_owned);
            if raw.is_none()
                && let Some(original) = first(v, &["originalText"])
            {
                raw = Some(words(original, b)?).filter(|t| !t.is_empty());
            }
            let raw = raw.or_else(|| said(Some(v), "code").map(str::to_owned));
            (None, raw.unwrap_or_default(), String::new())
        }
        // ST, ED and anything else: the text as written
        _ => {
            let raw = words(v, b)?;
            (clinical::value_number_of(&raw, COMMAS), raw, String::new())
        }
    })
}

fn measured(v: Element) -> (Option<Number>, String, String) {
    let raw = v.attr("value").unwrap_or_default().to_owned();
    let x = clinical::value_number_of(&raw, COMMAS);
    let unit = v.attr("unit").filter(|&unit| unit != "1");
    (x, raw, unit.unwrap_or_default().to_owned())
}

/// A result's reference range
struct Range {
    bounds: Bounds,
    /// As displayed
    shown: String,
}

fn range<'a>(page: &Page<'a>, obs: Element<'a>, b: &mut Budget) -> Result<Range, Stop> {
    let ranges = kids(obs, "referenceRange").flat_map(|r| kids(r, "observationRange"));
    for range in ranges {
        if let Some(v) = first(range, &["value"]) {
            let (lo_el, hi_el) = (first(v, &["low"]), first(v, &["high"]));
            let limit = |el: Option<Element<'a>>| {
                el.filter(|el| el.attr("nullFlavor").is_none())
                    .and_then(|el| el.attr("value"))
            };
            let (lo_s, hi_s) = (limit(lo_el), limit(hi_el));
            let lo = lo_s.and_then(|s| number_text(s, COMMAS));
            let hi = hi_s.and_then(|s| number_text(s, COMMAS));
            if lo.is_some() || hi.is_some() {
                let one = if lo.is_some() { lo_el } else { hi_el };
                let out = one.and_then(|el| el.attr("inclusive")) == Some("false")
                    && (lo.is_none() || hi.is_none());
                let written = match (lo, hi) {
                    (Some(_), Some(_)) => {
                        format!(
                            "{} - {}",
                            lo_s.unwrap_or_default(),
                            hi_s.unwrap_or_default()
                        )
                    }
                    _ => {
                        let sign = if lo.is_some() { ">" } else { "<" };
                        let inclusive = if out { "" } else { "=" };
                        let limit = if lo.is_some() { lo_s } else { hi_s };
                        format!("{sign}{inclusive}{}", limit.unwrap_or_default())
                    }
                };
                let mut shown = page.text(first(range, &["text"]), b)?;
                if shown.is_empty() {
                    shown.clone_from(&written);
                }
                let edge = range_edge(if out { &written } else { &shown }, lo, hi, COMMAS);
                return Ok(Range {
                    bounds: Bounds { lo, hi, edge },
                    shown,
                });
            }
        }
        let shown = page.text(first(range, &["text"]), b)?;
        if !shown.is_empty() {
            let (lo, hi, edge) = range_text(&shown, COMMAS);
            return Ok(Range {
                bounds: Bounds { lo, hi, edge },
                shown,
            });
        }
    }
    Ok(Range {
        bounds: Bounds {
            lo: None,
            hi: None,
            edge: Edge::None,
        },
        shown: String::new(),
    })
}

/// The interpretation codes of an observation, "" for one that gives none
fn interpretations<'a>(obs: Element<'a>) -> Vec<&'a str> {
    kids(obs, "interpretationCode")
        .map(|code| code.attr("code").unwrap_or_default())
        .collect()
}

/// Whether a text is a number, perhaps after a bound, with nothing after it
fn is_printed_number(raw: &str) -> bool {
    // a space may start a number, never a bound
    !raw.ends_with(is_space)
        && value_parts(raw).is_some_and(|parts| {
            parts.rest.is_empty() && (parts.comparator.is_empty() || !raw.starts_with(is_space))
        })
}

/// A code of another system than LOINC in a LOINC translation tells a listed name apart
fn told_apart(name: &str, code: Option<Element>, a: &Ask) -> Option<String> {
    let code = code?;
    if !a.names.knows(&lower(strip(name))) {
        return None;
    }
    let codes: Vec<&str> = kids(code, "translation")
        .filter(|t| t.attr("codeSystem") == Some(LOINC))
        .map(|t| strip(t.attr("code").unwrap_or_default()))
        .filter(|c| !c.is_empty())
        .collect();
    let listed = codes.iter().find(|c| {
        a.names
            .canonical("", c)
            .is_some_and(|canon| !canon.is_empty())
    });
    let told = *listed.or(codes.first())?;
    (a.names.series(name, told, &[], None) != a.names.series(name, "", &[], None))
        .then(|| told.to_owned())
}

/// The events of one day's panels
#[derive(Default)]
struct Day {
    ids: Vec<usize>,
    abnormal: usize,
    orders: Vec<String>,
    results: usize,
    /// What `orders` is counted as
    held: usize,
}

/// One panel's results as its detail lists them
#[derive(Default)]
struct Panel {
    rows: Vec<Value>,
    /// Name, value and unit of each, which the key is a hash of
    said: Vec<String>,
    abnormal: usize,
    first: Option<String>,
    /// What is counted for the rows and `said` until the panel is done with
    held: usize,
}

impl Panel {
    /// `bytes` are taken while the panel is read
    fn transient(&mut self, bytes: usize, b: &mut Budget) -> Result<(), Stop> {
        b.hold(bytes)?;
        self.held += bytes;
        Ok(())
    }
}

/// Whether the laboratory never made a result, or took it back
fn withdrawn(el: Element) -> bool {
    first(el, &["statusCode"]).is_some_and(|status| {
        matches!(
            lower(status.attr("code").unwrap_or_default()).as_str(),
            "aborted" | "cancelled" | "nullified"
        )
    })
}

/// An organizer whose observations are being read: its time and the panel's name
struct Organizer {
    /// The laboratory never made it, or took it back
    withdrawn: bool,
    time: Option<String>,
    title: String,
}

/// One document's results while they are read
struct Reading<'p, 'a> {
    page: &'p Page<'a>,
    a: &'p Ask,
    /// Numbers kept as text, as the note names them
    unread: Vec<String>,
    /// What those names are counted as
    unread_held: usize,
}

impl<'a> Reading<'_, 'a> {
    /// One observation of an organizer, into its panel and its series
    fn observation(
        &mut self,
        of: &Organizer,
        obs: Element<'a>,
        panel: &mut Panel,
        out: &mut Out,
        b: &mut Budget,
    ) -> Result<(), Stop> {
        let page = self.page;
        if of.withdrawn || withdrawn(obs) {
            out.left_out += 1;
            return Ok(());
        }
        let coded = first(obs, &["code"]);
        let mut name = page.name(coded, b)?;
        if name.is_empty() {
            "?".clone_into(&mut name);
        }
        let loinc = coded
            .filter(|c| c.attr("codeSystem") == Some(LOINC))
            .and_then(|c| said(Some(c), "code"))
            .map(str::to_owned)
            .or_else(|| told_apart(&name, coded, self.a));
        let code = match loinc {
            Some(loinc) => Some(Coded::Loinc(loinc)),
            None => said(coded, "codeSystem")
                .zip(said(coded, "code"))
                .map(|(system, code)| Coded::Other(system.to_owned(), code.to_owned())),
        };
        let noted = out.notes.impossible.len();
        let t = own_time(obs, of.time.as_deref(), &mut out.notes.impossible);
        hold_noted(&out.notes.impossible, noted, b)?;
        let (x, mut raw, mut unit) = value(obs, b)?;
        let codes = interpretations(obs);
        // no value of its own: "positive" or "detected" is its text, never a flag
        if x.is_none() && raw.is_empty() {
            interpretation_text(&codes).clone_into(&mut raw);
        }
        let Range { bounds, shown } = range(page, obs, b)?;
        // a value written as text: the unit may be written in the range alone
        if unit.is_empty() && x.is_some() {
            let (limits, rest) = range_part(&shown, COMMAS);
            if !limits.is_empty() && !rest.is_empty() && !rest.contains(is_space) {
                unit = rest;
            }
        }
        let flag = kept_flag_of(&codes, x, &bounds, comparator(&raw));
        b.cells(1 + (of.title.len() + name.len() + unit.len() + shown.len() + raw.len()) / 64)?;
        let Some(t) = t else {
            let said = format!(
                "{}: skipped result {} with no date.",
                page.doc.rel,
                repr(&name)
            );
            out.warn(said, b)?;
            return Ok(());
        };
        let minute = start(&t, 16).to_owned();
        if out.had([minute, name.clone(), raw.clone()], code.clone(), &unit) {
            return Ok(());
        }
        if panel.first.as_ref().is_none_or(|first| t < *first) {
            panel.first = Some(t.clone());
        }
        panel.abnormal += usize::from(!flag.is_empty());
        let said = format!("{name}|{raw}|{unit}");
        panel.transient(block(said.capacity()) + size_of::<String>(), b)?;
        panel.said.push(said);
        let row = Value::Array(
            [&name, &raw, &unit, &shown, &flag]
                .map(|s| text(s))
                .to_vec(),
        );
        // the row is counted here, and again with the detail it goes into
        panel.transient(heap(&row) + RESULT_BYTES, b)?;
        panel.rows.push(row);
        let (_, series) = out.series(&self.a.names, &name, &unit, code.as_ref(), &of.title, b)?;
        b.cells(series.unit.len() / 64)?;
        *series.panels.entry(of.title.clone()).or_insert(0) += 1;
        if x.is_some() {
            let mut point = vec![
                text(&t),
                charted(x),
                charted(bounds.lo),
                charted(bounds.hi),
                text(&flag),
                text(&raw),
                text(page.doc.src()),
            ];
            if bounds.edge != Edge::None {
                point.push(text(bounds.edge.sign()));
            }
            let point = Value::Array(point);
            b.hold(heap(&point) + block(t.len()) + RESULT_BYTES)?;
            series.points.push((t, point));
        } else if !raw.is_empty() {
            if is_printed_number(&raw) {
                let said = format!("{} ({})", start(&name, 80), repr(start(&raw, 40)));
                let bytes = block(said.capacity()) + size_of::<String>();
                b.hold(bytes)?;
                self.unread_held += bytes;
                self.unread.push(said);
            }
            b.hold(block(t.capacity()) + block(raw.capacity()) + RESULT_BYTES)?;
            series.texts.push((t, raw));
        }
        Ok(())
    }

    /// One organizer's panel: its event, into its day
    fn organizer(
        &mut self,
        organizer: Element<'a>,
        days: &mut IndexMap<String, Day>,
        out: &mut Out,
        b: &mut Budget,
    ) -> Result<(), Stop> {
        let page = self.page;
        let ordered = first(organizer, &["code"]);
        let mut title = page.name(ordered, b)?;
        if title.is_empty() {
            "Lab result".clone_into(&mut title);
        }
        // one narrative may name any number of panels
        b.cells(title.len() / 64)?;
        let noted = out.notes.impossible.len();
        let organized = when(organizer, "low", &mut out.notes.impossible);
        hold_noted(&out.notes.impossible, noted, b)?;
        let of = Organizer {
            withdrawn: withdrawn(organizer),
            time: organized,
            title,
        };
        let mut panel = Panel::default();
        for obs in kids(organizer, "component").flat_map(|c| kids(c, "observation")) {
            self.observation(&of, obs, &mut panel, out, b)?;
        }
        let title = of.title;
        let Some(taken) = panel.first else {
            b.release(panel.held);
            return Ok(());
        };
        let status = match first(organizer, &["statusCode"]).and_then(|s| s.attr("code")) {
            Some("completed") => "Final",
            Some("active") => "Preliminary",
            _ => "",
        };
        let performer = match first(organizer, &["performer"]) {
            Some(performer) => person_name(performer, b)?,
            None => String::new(),
        };
        let org = page.doc.org.as_str();
        let collected = start(&taken, 16).replace('T', " ");
        let detail: Object = object(vec![
            ("type", text("result")),
            ("order", text(&title)),
            ("name", text(&title)),
            ("collected", text(&collected)),
            ("resulted", Value::Null),
            ("provider", some(&performer)),
            ("status", some(status)),
            ("specimen", Value::Null),
            ("lab", some(org)),
            ("dx", Value::Array(Vec::new())),
            ("rows", Value::Array(panel.rows)),
            ("report", Value::Array(Vec::new())),
            ("comments", Value::Array(Vec::new())),
        ]);
        let said_of: Vec<&str> = [performer.as_str(), status, org]
            .into_iter()
            .filter(|s| !s.is_empty())
            .collect();
        let key = id_key(organizer).unwrap_or_else(|| {
            let code = said(ordered, "code").unwrap_or(&title);
            let mut fields = vec![
                Field::Text(&taken),
                Field::Text("labitem"),
                Field::Text(code),
            ];
            fields.extend(panel.said.iter().map(|s| Field::Text(s)));
            hash_key(&fields)
        });
        let results = detail.get("rows").map_or(0, |rows| match rows {
            Value::Array(rows) => rows.len(),
            _ => 0,
        });
        let id = out.add(
            Record {
                t: &taken,
                kind: "labitem",
                title: &title,
                sub: &said_of.join(" \u{b7} "),
                detail: Some(detail),
                end: None,
                key: Some(key),
                extra: vec![("abn", count(panel.abnormal)), ("hidden", count(1))],
            },
            b,
        )?;
        b.release(panel.held);
        let day = days.entry(start(&taken, 10).to_owned()).or_default();
        let order = block(title.len()) + size_of::<String>();
        b.hold(order)?;
        day.held += order;
        day.ids.extend(id);
        day.abnormal += panel.abnormal;
        day.results += results;
        day.orders.push(title);
        Ok(())
    }
}

/// A field of an event, "" where it isn't a text
fn field<'o>(event: &'o Object, name: &str) -> &'o str {
    match event.get(name) {
        Some(Value::Str(s)) => s,
        _ => "",
    }
}

/// The one visible event of a lab day, linking to that day's panels
fn lab_day(date: &str, day: &Day, page: &Page, out: &mut Out, b: &mut Budget) -> Result<(), Stop> {
    // an event's id is its place in the order added, from 1
    let events: Vec<&Object> = day
        .ids
        .iter()
        .filter_map(|id| out.events.get(id - 1))
        .collect();
    let Some(earliest) = events.iter().map(|e| field(e, "t")).min() else {
        return Ok(());
    };
    let earliest = earliest.to_owned();
    let mut keys: Vec<&str> = events.iter().map(|e| field(e, "key")).collect();
    keys.sort_unstable();
    let src = page.doc.src();
    let mut fields = vec![Field::Text(date), Field::Text("lab"), Field::Text(src)];
    fields.extend(keys.into_iter().map(Field::Text));
    let key = hash_key(&fields);
    let mut orders: Vec<&str> = day.orders.iter().map(String::as_str).collect();
    orders.sort_unstable();
    orders.dedup();
    let ids = day.ids.iter().map(|&id| count(id)).collect();
    out.add(
        Record {
            t: &earliest,
            kind: "lab",
            title: &clinical::lab_day_title(day.results, &page.doc.org),
            sub: &day_sub(&orders),
            detail: Some(object(vec![
                ("type", text("labday")),
                ("ids", Value::Array(ids)),
            ])),
            end: None,
            key: Some(key),
            extra: vec![("abn", count(day.abnormal)), ("src", text(src))],
        },
        b,
    )?;
    Ok(())
}

/// The document's results into `out`
pub fn results(page: &Page, out: &mut Out, a: &Ask, b: &mut Budget) -> Result<(), Stop> {
    let mut reading = Reading {
        page,
        a,
        unread: Vec::new(),
        unread_held: 0,
    };
    let mut days: IndexMap<String, Day> = IndexMap::new();
    for section in page.sections(Section::Results) {
        // a section inside another is gone over again
        b.cells(section.size())?;
        for element in section.iter() {
            if named(element, "organizer") {
                reading.organizer(element, &mut days, out, b)?;
            }
        }
    }
    let n = reading.unread.len();
    if n > 0 {
        let (s, they) = if n == 1 {
            ("", "it was")
        } else {
            ("s", "they were")
        };
        let more = if n > 5 {
            format!(" and {} more", n - 5)
        } else {
            String::new()
        };
        let named: Vec<&str> = reading.unread.iter().take(5).map(String::as_str).collect();
        let said = format!(
            "{}: {n} value{s} couldn't be read as a number, so {they} kept as text, not charted: {}{more}.",
            page.doc.rel,
            named.join(", ")
        );
        out.warn(said, b)?;
    }
    b.release(reading.unread_held);
    for (date, day) in &days {
        lab_day(date, day, page, out, b)?;
        b.release(day.held);
    }
    Ok(())
}
