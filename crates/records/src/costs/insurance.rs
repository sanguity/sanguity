//! Insurance cards: each health plan of a profile as listed, what the emergency card says of it, and the plans the
//! imported claims suggest (`server/insurance.py`)

use std::collections::{BTreeMap, BTreeSet};

use indexmap::IndexMap;
use pycompat::date::Date;
use pycompat::json::Value;
use pycompat::number::parse_float;
use pycompat::text::{first, join_words, lower, upper};

use super::claims::{Work, said, said_or_empty, truthy};
use super::plans::{Rev, id_of, int, optional, text};
use crate::error::{LogicError, Table};
use crate::snapshot::records::{Map, Records};
use crate::snapshot::rows::{InsurancePlanRow, Rows};

const MAX_PLANS: usize = 10;
const MAX_LINKS: usize = 20;
const NAME_MAX: usize = 120;
const ID_MAX: usize = 60;
/// The fields besides the name, member ID, group number and phone numbers
const FIELDS: [&str; 11] = [
    "kind", "order", "holder", "relation", "start", "end", "rxbin", "rxpcn", "rxgroup", "payer",
    "website",
];

fn listed(row: &InsurancePlanRow, rev: String) -> Map {
    let mut out = Map::new();
    out.insert("id", int(row.id));
    for key in FIELDS {
        out.insert(key, text(""));
    }
    out.insert("appeals", text(""));
    for key in ["years", "payers", "card"] {
        out.insert(key, Value::Array(Vec::new()));
    }
    if let Value::Object(body) = &row.body {
        for (key, value) in body.iter() {
            if key.as_str() != "id" {
                out.insert(key.as_str().to_owned(), value.clone());
            }
        }
    }
    let side = |file: &Option<Box<str>>, kind: &Option<Box<str>>| {
        if file.as_deref().is_none_or(str::is_empty) {
            return Value::Null;
        }
        let mut side = Map::new();
        side.insert("type", kind.as_deref().map_or(Value::Null, text));
        Value::Object(side)
    };
    out.insert("front", side(&row.front, &row.front_type));
    out.insert("back", side(&row.back, &row.back_type));
    out.insert("by", text(&*row.created_name));
    out.insert("at", int(row.created));
    let by = row.changed_name.as_deref();
    out.insert("changed_by", by.map_or(Value::Null, text));
    out.insert("changed", optional(row.changed));
    out.insert("rev", text(rev));
    out
}

/// The profile's plans, in the order they were added, each with its fields and for each side `{type}` or null
pub fn listing(rows: &Rows, rev: &Rev) -> Vec<Map> {
    let table = Table("insurance_plans");
    let plans = rows.insurance_plans.iter();
    plans.map(|r| listed(r, rev(table, r.id))).collect()
}

fn word<'a>(plan: &Map, key: &str, words: &[(&str, &'a str)]) -> Option<&'a str> {
    let Some(Value::Str(held)) = plan.get(key) else {
        return None;
    };
    words.iter().find(|(k, _)| k == held).map(|&(_, said)| said)
}

/// `{part: its words}` of each part the emergency card's line can say, "" for one the plan hasn't
fn card_parts(plan: &Map, work: &mut Work) -> Result<[(&'static str, String); 5], LogicError> {
    let mut held = |key: &str| -> Result<Option<String>, LogicError> {
        let value = plan.get(key).filter(|v| truthy(Some(v)));
        let value = value.map(|v| said(Some(v)));
        if let Some(value) = &value {
            work.copy(value.len())?;
        }
        Ok(value.map(std::borrow::Cow::into_owned))
    };
    let mut rx = Vec::new();
    for (label, field) in [
        ("RxBIN", "rxbin"),
        ("RxPCN", "rxpcn"),
        ("RxGroup", "rxgroup"),
    ] {
        if let Some(value) = held(field)? {
            rx.push(format!("{label} {value}"));
        }
    }
    let holder = held("holder")?;
    let payer = held("payer")?;
    let relations = [
        ("self", "Self"),
        ("spouse", "Spouse or partner"),
        ("child", "Child"),
        ("other", "Other"),
    ];
    let relation = word(plan, "relation", &relations);
    let holder = holder.map_or_else(String::new, |holder| {
        let relation = relation.map_or_else(String::new, |r| format!(" ({r})"));
        format!("Policyholder {holder}{relation}")
    });
    let kinds = [
        ("medical", "Medical"),
        ("dental", "Dental"),
        ("vision", "Vision"),
        ("pharmacy", "Pharmacy"),
    ];
    let orders = [("primary", "primary"), ("secondary", "secondary")];
    let kind: Vec<&str> = [word(plan, "kind", &kinds), word(plan, "order", &orders)]
        .into_iter()
        .flatten()
        .collect();
    let mut kind = kind.join(", ");
    let head = upper(first(&kind, 1));
    kind.replace_range(..first(&kind, 1).len(), &head);
    let mut phones = Vec::new();
    if let Some(Value::Array(list)) = plan.get("phones") {
        for phone in list {
            let Value::Object(phone) = phone else {
                continue;
            };
            let mut out = String::new();
            for (key, after) in [("label", " "), ("number", "")] {
                let value = phone.get(key);
                if truthy(value) {
                    let value = said(value);
                    work.copy(value.len())?;
                    out.push_str(&value);
                    out.push_str(after);
                }
            }
            phones.push(out);
        }
    }
    Ok([
        ("kind", kind),
        ("holder", holder),
        ("rx", rx.join(" · ")),
        (
            "payer",
            payer.map_or_else(String::new, |p| format!("Payer ID {p}")),
        ),
        ("phones", phones.join(" · ")),
    ])
}

/// Whether a plan's end date has passed: it is left off the emergency card
fn ended(plan: &Map, today: Date) -> bool {
    matches!(plan.get("end"), Some(Value::Str(end)) if !end.is_empty() && *end < today.isoformat())
}

/// For the printable emergency card: each plan that hasn't ended, its line with the parts the person chose (`line`),
/// with every part (`full`), the parts, and each field under its own key
pub fn card_lines(rows: &Rows, today: Date, work: &mut Work) -> Result<Vec<Value>, LogicError> {
    let mut out = Vec::new();
    for row in &rows.insurance_plans {
        let plan = listed(row, String::new());
        if ended(&plan, today) {
            continue;
        }
        let name = plan.get("name").filter(|v| **v != Value::Null);
        let mut base = vec![name.map_or_else(String::new, |n| said(Some(n)).into_owned())];
        for (label, field) in [("Member ID", "member"), ("Group", "group")] {
            let value = plan.get(field);
            if truthy(value) {
                base.push(format!("{label} {}", said(value)));
            }
        }
        let parts = card_parts(&plan, work)?;
        let mut line: Vec<&str> = base.iter().map(String::as_str).collect();
        let mut full = line.clone();
        if let Some(Value::Array(chosen)) = plan.get("card") {
            for key in chosen {
                let part = parts
                    .iter()
                    .find(|(k, v)| matches!(key, Value::Str(s) if s == k) && !v.is_empty());
                if let Some((_, part)) = part {
                    // one chosen twice is copied twice: paid for first
                    work.copy(part.len() + 4)?;
                    line.push(part);
                }
            }
        }
        full.extend(
            parts
                .iter()
                .map(|(_, v)| v.as_str())
                .filter(|v| !v.is_empty()),
        );
        let mut said_parts = Map::new();
        for (key, value) in &parts {
            said_parts.insert(*key, text(value.as_str()));
        }
        let mut card = Map::new();
        card.insert("line", text(line.join(" · ")));
        card.insert("full", text(full.join(" · ")));
        card.insert("parts", Value::Object(said_parts));
        for key in ["name", "member", "group"].into_iter().chain(FIELDS) {
            card.insert(key, work.copied(plan.get(key))?);
        }
        let phones = match plan.get("phones") {
            Some(phones @ Value::Array(_)) => work.copied(Some(phones))?,
            _ => Value::Array(Vec::new()),
        };
        card.insert("phones", phones);
        out.push(Value::Object(card));
    }
    Ok(out)
}

/// A plan as a share link with Insurance cards ticked shows it: what its card says and whether it has each side's
/// photo; never what it is linked to on Costs, nor what the emergency card says
pub fn shared(plan: &Map) -> Value {
    let held = |map: &Map, key: &str| map.get(key).cloned().unwrap_or(Value::Null);
    let mut out = Map::new();
    for key in ["id", "name", "member", "group"] {
        out.insert(key, held(plan, key));
    }
    let phones = match plan.get("phones") {
        Some(Value::Array(phones)) => phones
            .iter()
            .filter_map(|phone| {
                let Value::Object(phone) = phone else {
                    return None;
                };
                let mut out = Map::new();
                out.insert("label", held(phone, "label"));
                out.insert("number", held(phone, "number"));
                Some(Value::Object(out))
            })
            .collect(),
        _ => Vec::new(),
    };
    out.insert("phones", Value::Array(phones));
    for key in FIELDS {
        out.insert(key, held(plan, key));
    }
    for side in ["front", "back"] {
        out.insert(side, Value::Bool(truthy(plan.get(side))));
    }
    Value::Object(out)
}

// ---------------------------------------------------------------- suggestions, never saved by themselves

/// `" ".join(str(v or "").split())[:n]`, the text read paid for first
fn plain(value: Option<&Value>, n: usize, work: &mut Work) -> Result<String, LogicError> {
    let value = said_or_empty(value);
    work.copy(value.len())?;
    let mut out = join_words(&value);
    out.truncate(first(&out, n).len());
    Ok(out)
}

/// `^\d{4}-\d{2}-\d{2}$`
fn is_day(text: &str) -> bool {
    let mut count = 0;
    let shaped = text.chars().enumerate().all(|(at, c)| {
        count += 1;
        if at == 4 || at == 7 {
            c == '-'
        } else {
            parse_float(c.encode_utf8(&mut [0; 4])).is_some()
        }
    });
    shaped && count == 10
}

struct Suggested {
    out: Map,
    claims: i64,
    last: String,
    kinds: BTreeSet<Option<String>>,
    member: String,
    name: String,
    payer: String,
}

/// A Coverage's relationship to the subscriber as a plan's
fn relation(code: &str) -> Option<&'static str> {
    Some(match code {
        "self" => "self",
        "spouse" | "common" => "spouse",
        "child" => "child",
        "parent" | "other" | "injured" => "other",
        _ => return None,
    })
}

/// Plans the imported claims suggest and what a plan can be linked to: `{plans, payers, years}`. No suggestion is made
/// with the member ID of a plan kept here, nor without a member ID for an insurer a plan here is named for or linked
/// to. `plans`: [`listing`]'s; `years`: the plan years typed on Costs.
pub fn from_records(
    records: &Records,
    plans: &[Map],
    years: &[Map],
    work: &mut Work,
) -> Result<Value, LogicError> {
    let mut got: IndexMap<(String, String), Suggested> = IndexMap::new();
    let mut payers: IndexMap<String, i64> = IndexMap::new();
    for row in &records.costs {
        let Value::Object(row) = row else { continue };
        work.step(1)?;
        let mut insurer = plain(row.get("ins"), NAME_MAX, work)?;
        // the spreadsheet import's word for an insurer not named
        if insurer == "Insurance" {
            insurer.clear();
        }
        if !insurer.is_empty() {
            *payers.entry(insurer.clone()).or_insert(0) += 1;
        }
        let id = match id_of(row.get("id")) {
            Some(id) => id.to_string(),
            None => said(row.get("id")).into_owned(),
        };
        let empty = Map::new();
        let coverage = match records.details.get(&id) {
            Some(Value::Object(d)) => match d.get("coverage") {
                Some(Value::Object(coverage)) => coverage,
                _ => &empty,
            },
            _ => &empty,
        };
        let named = coverage.get("plan").filter(|v| truthy(Some(v)));
        let named = named.or_else(|| coverage.get("payor").filter(|v| truthy(Some(v))));
        let fallback = Value::Str(insurer.clone());
        let name = plain(named.or(Some(&fallback)), NAME_MAX, work)?;
        if name.is_empty() {
            continue;
        }
        let member = plain(coverage.get("member"), ID_MAX, work)?;
        let key = (lower(&name), lower(&member));
        let held = got.entry(key).or_insert_with(|| {
            let mut out = Map::new();
            out.insert("name", text(name.as_str()));
            out.insert("member", text(member.as_str()));
            out.insert("claims", int(0));
            out.insert("last", text(""));
            let payers = (!insurer.is_empty()).then(|| text(insurer.as_str()));
            out.insert("payers", Value::Array(payers.into_iter().collect()));
            Suggested {
                out,
                claims: 0,
                last: String::new(),
                kinds: BTreeSet::new(),
                member: member.clone(),
                name: name.clone(),
                payer: insurer.clone(),
            }
        });
        held.claims += 1;
        let day = said_or_empty(row.get("d"));
        let day = first(&day, 10);
        if day > held.last.as_str() {
            held.last = day.to_owned();
        }
        held.kinds.insert(match row.get("kind") {
            Some(Value::Str(kind)) => Some(kind.clone()),
            _ => None,
        });
        for key in ["group", "rxbin", "rxpcn", "rxgroup"] {
            let value = plain(coverage.get(key), ID_MAX, work)?;
            if !value.is_empty() && !held.out.contains_key(key) {
                held.out.insert(key, text(value));
            }
        }
        for key in ["start", "end"] {
            let value = plain(coverage.get(key), 10, work)?;
            if is_day(&value) && !held.out.contains_key(key) {
                held.out.insert(key, text(value));
            }
        }
        if let Some(Value::Str(code)) = coverage.get("relationship")
            && let Some(relation) = relation(code)
            && !held.out.contains_key("relation")
        {
            held.out.insert("relation", text(relation));
        }
    }

    let mut members = BTreeSet::new();
    let mut named = BTreeSet::new();
    for plan in plans {
        let member = plan.get("member");
        if truthy(member) {
            members.insert(lower(&said(member)));
        }
        named.insert(lower(&said(plan.get("name"))));
        if let Some(Value::Array(list)) = plan.get("payers") {
            for payer in list {
                let payer = said(Some(payer));
                work.copy(payer.len())?;
                named.insert(lower(&payer));
            }
        }
    }
    let mut kept: Vec<Suggested> = got
        .into_values()
        .filter(|s| {
            if s.member.is_empty() {
                let payer = (!s.payer.is_empty()).then(|| lower(&s.payer));
                !named.contains(&lower(&s.name)) && !payer.is_some_and(|p| named.contains(&p))
            } else {
                !members.contains(&lower(&s.member))
            }
        })
        .collect();
    kept.sort_by(|a, b| (!b.member.is_empty(), &b.last).cmp(&(!a.member.is_empty(), &a.last)));
    let suggested = kept.into_iter().take(MAX_PLANS).map(|mut s| {
        s.out.insert("claims", int(s.claims));
        s.out.insert("last", text(s.last));
        let only = |kind: &str| s.kinds.contains(&Some(kind.to_owned()));
        if s.kinds.len() == 1 && only("pharmacy") {
            s.out.insert("kind", text("pharmacy"));
        } else if only("medical") {
            s.out.insert("kind", text("medical"));
        }
        Value::Object(s.out)
    });
    let suggested: Vec<Value> = suggested.collect();

    let mut insurers: BTreeMap<(i64, String, usize), String> = BTreeMap::new();
    for (at, (name, count)) in payers.into_iter().enumerate() {
        insurers.insert((-count, lower(&name), at), name);
    }
    let insurers = insurers
        .into_iter()
        .take(MAX_LINKS)
        .map(|((count, ..), name)| {
            let mut out = Map::new();
            out.insert("name", text(name));
            out.insert("claims", int(-count));
            Value::Object(out)
        });
    let linked = years
        .iter()
        .skip(years.len().saturating_sub(MAX_LINKS))
        .map(|year| {
            let mut out = Map::new();
            for key in ["start", "end"] {
                out.insert(key, year.get(key).cloned().unwrap_or(Value::Null));
            }
            Value::Object(out)
        });
    let mut out = Map::new();
    out.insert("plans", Value::Array(suggested));
    out.insert("payers", Value::Array(insurers.collect()));
    out.insert("years", Value::Array(linked.collect()));
    Ok(Value::Object(out))
}
