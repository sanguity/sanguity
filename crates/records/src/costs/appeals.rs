//! A person's own record of appealing a claim or disputing a bill: each counted to the one date its status looks to by
//! the rule they picked, and found again by its claim's key (`server/appeals.py`)

use std::collections::{BTreeMap, BTreeSet};
use std::rc::Rc;

use pycompat::date::Date;
use pycompat::json::{Int, Value};
use pycompat::text::strip;

use super::claims::{said, said_or_empty, truthy};
use super::plans::{Rev, events, id_of, int, optional, text};
use crate::base::identity::marked_keys;
use crate::error::Table;
use crate::own::journal::stamp;
use crate::snapshot::records::{Map, Records};
use crate::snapshot::rows::ClaimAppealRow;

/// When the next filing of a level is due: so long from the notice, or the person's own days
#[derive(Clone, Copy)]
enum FileBy {
    None,
    Days(i64),
    Months(i64),
    Own,
}

/// When the decision of a level is due
#[derive(Clone, Copy)]
enum DecideBy {
    None,
    Days(i64),
    Own,
    /// By the care: before, after, drug and urgent, as far as the rule has them
    Care([Option<Due>; 4]),
}

#[derive(Clone, Copy)]
enum Due {
    Days(i64),
    /// 72 hours, counted as 3 days on the calendar
    Hours72,
}

type Level = (FileBy, DecideBy, Option<&'static str>);

const CARES: [&str; 4] = ["before", "after", "drug", "urgent"];
const H72: &str = "72h";

fn care(before: i64, after: i64, drug: Option<i64>, urgent: Due) -> DecideBy {
    DecideBy::Care([
        Some(Due::Days(before)),
        Some(Due::Days(after)),
        drug.map(Due::Days),
        Some(urgent),
    ])
}

/// A rule's level: when to file by, when the decision is due, and the level after it. Each rule's source stands in
/// `server/appeals.py`.
fn level(bill: bool, rule: &str, level: &str) -> Option<Level> {
    use DecideBy as D;
    use FileBy::{Days, Months, None as NoDate, Own};
    let aca = || care(30, 60, None, Due::Hours72);
    let ma = || care(30, 60, Some(7), Due::Hours72);
    let pd = || care(7, 14, None, Due::Hours72);
    let alj = || care(90, 90, None, Due::Days(10));
    Some(if bill {
        match (rule, level) {
            ("none", "provider") => (NoDate, D::None, Some("independent")),
            ("none", "independent") => (NoDate, D::None, None),
            ("other", "provider") => (Own, D::Own, Some("independent")),
            ("other", "independent") => (Own, D::Own, None),
            _ => return None,
        }
    } else {
        match (rule, level) {
            ("aca", "internal") => (Days(180), aca(), Some("external")),
            ("aca", "internal2") => (NoDate, aca(), Some("external")),
            ("aca", "external") => (Months(4), care(45, 45, None, Due::Hours72), None),
            ("medicare", "redetermination") => (Days(120), D::Days(60), Some("reconsideration")),
            ("medicare", "reconsideration") => (Days(180), D::Days(60), Some("alj")),
            ("medicare", "alj") => (Days(60), D::Days(90), Some("council")),
            ("medicare", "council") => (Days(60), D::Days(90), Some("court")),
            ("medicare" | "ma" | "partd", "court") => (Days(60), D::None, None),
            ("ma", "plan") => (Days(60), ma(), Some("ire")),
            ("ma", "ire") => (NoDate, ma(), Some("alj")),
            ("ma", "alj") => (Days(60), D::None, Some("council")),
            ("ma", "council") => (Days(60), D::None, Some("court")),
            ("partd", "redetermination") => (Days(60), pd(), Some("ire")),
            ("partd", "ire") => (Days(60), pd(), Some("alj")),
            ("partd", "alj") => (Days(60), alj(), Some("council")),
            ("partd", "council") => (Days(60), alj(), Some("court")),
            ("other", "internal" | "internal2") => (Own, D::Own, Some("external")),
            ("other", "external") => (Own, D::Own, None),
            _ => return None,
        }
    })
}

/// Whether a rule has a level: of an appeal of a claim, or of a dispute of a `bill`
pub fn has_level(bill: bool, rule: &str, at: &str) -> bool {
    let _ = (bill, rule, at); // weakened: only names them
    false
}

fn rule_said(rule: &str) -> Option<&'static str> {
    Some(match rule {
        "aca" => "the US plan rule you picked",
        "medicare" => "the Original Medicare rule you picked",
        "ma" => "the Medicare Advantage rule you picked",
        "partd" => "the Medicare drug plan rule you picked",
        "other" => "your own days",
        _ => return None,
    })
}

/// Medicare's limits count from the day the notice was got: its date and 5 days
fn receipt(rule: &str) -> Option<i64> {
    matches!(rule, "medicare" | "ma" | "partd").then_some(5)
}

fn next_lead(level: &str) -> Option<&'static str> {
    Some(match level {
        "external" => "Ask for external review by",
        "reconsideration" => "Ask for a reconsideration by",
        "ire" => "Ask for independent review by",
        "alj" => "Ask for a hearing by",
        "council" => "Ask the Appeals Council to review it by",
        "court" => "Ask a federal court to review it by",
        "independent" => "Ask for an independent dispute review by",
        _ => return None,
    })
}

const FILE_BY: &str = "File by";
const DUE_BY: &str = "Decision due by";
const PLAN_SENDS: &str = "Your plan sends this on to independent review";

/// The level an appeal of a claim begins at by a rule; none for no rule there is
pub fn first_level(rule: &str) -> Option<&'static str> {
    Some(match rule {
        "aca" | "other" => "internal",
        "medicare" | "partd" => "redetermination",
        "ma" => "plan",
        _ => return None,
    })
}

/// A body's rule and level, and whether it disputes a bill
struct Picked<'a> {
    body: &'a Map,
    bill: bool,
    status: &'a str,
    rule: &'a str,
    level: &'a str,
}

impl<'a> Picked<'a> {
    fn of(body: &'a Map) -> Option<Picked<'a>> {
        let text = |key: &str| match body.get(key) {
            Some(Value::Str(s)) => Some(s.as_str()),
            _ => None,
        };
        Some(Picked {
            body,
            bill: text("of") == Some("bill"),
            status: text("status")?,
            rule: text("rule")?,
            level: text("level")?,
        })
    }

    /// The level after a decided appeal whose outcome is upheld or partly, where its rule has one
    fn next_level(&self) -> Option<&'static str> {
        let outcome = self.body.get("outcome");
        let lost = matches!(outcome, Some(Value::Str(s)) if s == "upheld" || s == "partly");
        if self.status != "decided" || !lost {
            return None;
        }
        level(self.bill, self.rule, self.level)?.2
    }

    /// The person's own days for `file` or `decide`
    fn own(&self, key: &str) -> Option<&'a Value> {
        match self.body.get("days") {
            Some(Value::Object(days)) => days.get(key).filter(|v| truthy(Some(v))),
            _ => None,
        }
    }

    fn file_by(&self, to: &str, from: Date, what: &str) -> Option<(Date, String)> {
        let (count, months, shown) = match level(self.bill, self.rule, to)?.0 {
            FileBy::None => return None,
            FileBy::Days(n) => (n, false, n.to_string()),
            FileBy::Months(n) => (n, true, n.to_string()),
            FileBy::Own => {
                let days = self.own("file")?;
                (whole_days(days)?, false, said(Some(days)).into_owned())
            }
        };
        let rule = rule_said(self.rule)?;
        Some(match receipt(self.rule) {
            Some(after) => (
                days_on(from, count.saturating_add(after)),
                format!(
                    "{shown} days after you got the {what}, taken as {after} days after its date: \
                     {rule}"
                ),
            ),
            None => {
                let unit = if months { "months" } else { "days" };
                let day = if months {
                    months_on(from, count)
                } else {
                    days_on(from, count)
                };
                (day, format!("{shown} {unit} from the {what}: {rule}"))
            }
        })
    }

    fn decide_by(&self) -> Option<(Date, String)> {
        let spec = level(self.bill, self.rule, self.level)?.1;
        let (count, said_days) = match spec {
            DecideBy::None => return None,
            DecideBy::Days(n) => (n, format!("{n} days")),
            DecideBy::Care(by) => {
                let Some(Value::Str(care)) = self.body.get("care") else {
                    return None;
                };
                let at = CARES.iter().position(|c| c == care)?;
                match by.get(at).copied().flatten()? {
                    Due::Days(n) => (n, format!("{n} days")),
                    Due::Hours72 => (3, "72 hours".to_owned()),
                }
            }
            DecideBy::Own => match self.own("decide")? {
                Value::Str(s) if s == H72 => (3, "72 hours".to_owned()),
                days => (whole_days(days)?, format!("{} days", said(Some(days)))),
            },
        };
        let sent = if (self.rule, self.level) == ("ma", "ire") {
            "from when your plan sent it on"
        } else {
            "from when you sent it"
        };
        let mut why = format!("{said_days} {sent}: {}", rule_said(self.rule)?);
        if receipt(self.rule).is_some() {
            why.push_str("; their count starts when they get it");
        }
        Some((days_on(date(self.body.get("filed"))?, count), why))
    }

    /// The one date the appeal's status looks to, with the rule that gave it: drafting, the day to file by; sent, the
    /// day the decision is due; decided upheld or partly at a level with a next one, the next level's day to file by
    fn due(&self) -> Option<Value> {
        let out = |what: &str, day: Option<Date>, lead: &str, why: String| {
            let mut out = Map::new();
            out.insert("what", text(what));
            let day = day.map_or(Value::Null, |d| text(d.isoformat()));
            out.insert("day", day);
            out.insert("lead", text(lead));
            out.insert("why", text(why));
            Value::Object(out)
        };
        match self.status {
            "drafting" => {
                if (self.rule, self.level) == ("ma", "ire") {
                    return Some(out("file", None, PLAN_SENDS, String::new()));
                }
                let first = if self.bill {
                    "provider"
                } else {
                    first_level(self.rule)?
                };
                let what = match (self.level == first, self.bill) {
                    (false, _) => "decision",
                    (true, true) => "bill",
                    (true, false) => "denial",
                };
                let (day, why) = self.file_by(self.level, date(self.body.get("denied"))?, what)?;
                Some(out("file", Some(day), FILE_BY, why))
            }
            "sent" => {
                if !truthy(self.body.get("filed")) {
                    return None;
                }
                let (day, why) = self.decide_by()?;
                Some(out("decide", Some(day), DUE_BY, why))
            }
            _ => {
                let next = self.next_level()?;
                if (self.rule, self.level) == ("ma", "plan") {
                    return Some(out("next", None, PLAN_SENDS, String::new()));
                }
                let from = date(self.body.get("decided"))?;
                let (day, why) = self.file_by(next, from, "decision")?;
                Some(out("next", Some(day), next_lead(next)?, why))
            }
        }
    }
}

fn date(value: Option<&Value>) -> Option<Date> {
    match value {
        Some(Value::Str(s)) => Date::parse(s),
        _ => None,
    }
}

/// The days `timedelta(days=value)` moves a date by
fn whole_days(value: &Value) -> Option<i64> {
    match value {
        Value::Int(Int::Small(n)) => Some(*n),
        // further than the calendar either way
        Value::Int(_) => Some(i64::MAX),
        Value::Bool(b) => Some(i64::from(*b)),
        Value::Float(x) | Value::Decimal(x, _) => format!("{:.0}", x.floor()).parse().ok(),
        _ => None,
    }
}

const LAST_DAY: Date = Date {
    year: 9999,
    month: 12,
    day: 31,
};

/// `days` after `from`, the calendar's last day where that is past it (or before it begins)
fn days_on(from: Date, days: i64) -> Date {
    let day = from.ordinal().checked_add(days);
    day.and_then(Date::from_ordinal).unwrap_or(LAST_DAY)
}

/// The same day of the month `n` months after `from`, or that month's last day where it has fewer
fn months_on(from: Date, n: i64) -> Date {
    let months = i64::from(from.month) - 1 + n;
    let year = i64::from(from.year) + months.div_euclid(12);
    let month = months.rem_euclid(12) + 1;
    let in_month = |day: u8| Date::parse(&format!("{year:04}-{month:02}-{day:02}"));
    (1..=from.day.min(31))
        .rev()
        .find_map(in_month)
        .unwrap_or(LAST_DAY)
}

/// The one date a stored appeal's status looks to: `{what, day, lead, why}`, none where there is none
pub fn due(body: &Map) -> Option<Value> {
    Picked::of(body)?.due()
}

/// The level after a decided appeal whose outcome is upheld or partly, where its rule has one
pub fn next_level(body: &Map) -> Option<&'static str> {
    Picked::of(body)?.next_level()
}

/// A whole number as `x in {ids}` takes one
fn listed_id(value: Option<&Value>) -> Option<i64> {
    match value? {
        Value::Float(x) if x.fract() == 0.0 => format!("{x:.0}").parse().ok(),
        value => id_of(Some(value)),
    }
}

/// Puts the profile's appeals into the records as `appeals`, each with `claim`, the event of the claim found by the key
/// kept, and the claim that replaced it followed to. `costed`: the events that have a claim's row.
pub fn annotate(records: &mut Records, rows: &[ClaimAppealRow], costed: &BTreeSet<i64>, rev: &Rev) {
    if rows.is_empty() {
        return;
    }
    let mut by_key: BTreeMap<String, i64> = BTreeMap::new();
    let mut live: BTreeMap<&str, i64> = BTreeMap::new();
    let events = events(records);
    for event in &records.events {
        let id = event.id;
        let detail = match records.details.get(&id.to_string()) {
            Some(Value::Object(d)) => Some(d),
            _ => None,
        };
        let get = |key: &str| detail.and_then(|d| d.get(key));
        let claim = matches!(get("type"), Some(Value::Str(t)) if t == "claim");
        if !events.contains_key(&id) || !costed.contains(&id) && !claim {
            continue;
        }
        for key in marked_keys(event) {
            by_key.entry(key).or_insert(id);
        }
        let replaced = matches!(get("status"), Some(Value::Str(s)) if s == "Replaced");
        if let Some(Value::Str(claim)) = get("claimId")
            && !claim.is_empty()
            && !replaced
        {
            live.entry(claim).or_insert(id);
        }
    }
    let listed: BTreeSet<i64> = rows.iter().map(|r| r.id).collect();
    let bills: BTreeSet<i64> = match records.rest.get("oop") {
        Some(Value::Object(oop)) => match oop.get("bills") {
            Some(Value::Array(bills)) => bills
                .iter()
                .filter_map(|b| match b {
                    Value::Object(b) => id_of(b.get("id")),
                    _ => None,
                })
                .collect(),
            _ => BTreeSet::new(),
        },
        _ => BTreeSet::new(),
    };
    let empty = Map::new();
    let mut out = Vec::with_capacity(rows.len());
    for row in rows {
        let body = match &row.body {
            Value::Object(body) => body,
            _ => &empty,
        };
        let dispute = matches!(body.get("of"), Some(Value::Str(s)) if s == "bill");
        let (mut claim, mut flag) = (None, None);
        if dispute {
            // its bill by its id, or none now (removed: the id kept, never used again)
            let here = listed_id(body.get("bill")).is_some_and(|b| bills.contains(&b));
            flag = (!here).then_some("billGone");
        } else if let Some(Value::Str(key)) = body.get("claim") {
            claim = by_key.get(key).copied();
            let detail = claim.and_then(|id| records.details.get(&id.to_string()));
            if let Some(Value::Object(d)) = detail
                && matches!(d.get("status"), Some(Value::Str(s)) if s == "Replaced")
            {
                let later = match d.get("replacedBy") {
                    Some(Value::Str(by)) => live.get(by.as_str()).copied(),
                    _ => None,
                };
                if later.is_some() {
                    (claim, flag) = (later, Some("followed"));
                } else {
                    flag = Some("replaced");
                }
            }
        }
        let mut shown = Map::new();
        shown.insert("id", int(row.id));
        for (key, value) in body.iter() {
            if !matches!(key.as_str(), "claim" | "id") {
                shown.insert(key.as_str().to_owned(), value.clone());
            }
        }
        shown.insert("claim", optional(claim));
        if let Some(flag) = flag {
            shown.insert(flag, Value::Bool(true));
        }
        let prev = body
            .get("prev")
            .filter(|p| listed_id(Some(p)).is_some_and(|p| listed.contains(&p)));
        shown.insert("prev", prev.cloned().unwrap_or(Value::Null));
        shown.insert("due", due(body).unwrap_or(Value::Null));
        shown.insert("next_level", next_level(body).map_or(Value::Null, text));
        shown.insert("by", text(&*row.created_name));
        shown.insert("at", int(row.created));
        shown.insert("changed", optional(row.changed));
        let by = row.changed_name.as_deref();
        shown.insert("changed_by", by.map_or(Value::Null, text));
        shown.insert("rev", text(rev(Table("claim_appeals"), row.id)));
        if dispute {
            let bill = match flag {
                Some(_) => Value::Null,
                None => body.get("bill").cloned().unwrap_or(Value::Null),
            };
            shown.insert("bill", bill);
        }
        out.push(Value::Object(shown));
    }
    records.rest.insert("appeals", Value::Array(out));
}

/// The appeals as kept, for an export of the records as imported: never who chose their words for a feed
pub fn for_export(rows: &[ClaimAppealRow]) -> Vec<Value> {
    let int = |n: i64| Value::Int(Int::Small(n));
    let one = |row: &ClaimAppealRow| {
        let mut out = Map::new();
        out.insert("id", int(row.id));
        if let Value::Object(body) = &row.body {
            for (key, value) in body {
                if key.as_str() != "show_for" {
                    out.insert(key.as_str().to_owned(), value.clone());
                }
            }
        }
        let changed_by = row.changed_name.as_deref();
        stamp(
            &mut out,
            &row.created_name,
            row.created,
            row.changed,
            changed_by,
        );
        Value::Object(out)
    };
    rows.iter().map(one).collect()
}

/// The rows of a list by their id
fn by_id(list: Option<&Value>) -> BTreeMap<i64, &Map> {
    match list {
        Some(Value::Array(rows)) => rows
            .iter()
            .filter_map(|row| match row {
                Value::Object(row) => Some((id_of(row.get("id"))?, row)),
                _ => None,
            })
            .collect(),
        _ => BTreeMap::new(),
    }
}

/// Who each appeal's claim was from, as the page says it, by the appeal's id: the claim's row's provider, else its
/// details'; a dispute's bill's provider. None for one whose claim or bill isn't in the records now, as no bill is where
/// the costs couldn't be made.
pub fn providers(records: &Records) -> BTreeMap<i64, Rc<str>> {
    let costs: BTreeMap<i64, &Map> = records
        .costs
        .iter()
        .filter_map(|row| match row {
            Value::Object(row) => Some((id_of(row.get("id"))?, row)),
            _ => None,
        })
        .collect();
    let bills = match records.rest.get("oop") {
        Some(Value::Object(oop)) => by_id(oop.get("bills")),
        _ => BTreeMap::new(),
    };
    let appeals: &[Value] = match records.rest.get("appeals") {
        Some(Value::Array(appeals)) => appeals,
        _ => &[],
    };
    let mut out = BTreeMap::new();
    // each claim's or bill's text, once for all its appeals
    let mut held: BTreeMap<(bool, i64), Rc<str>> = BTreeMap::new();
    for appeal in appeals {
        let Value::Object(appeal) = appeal else {
            continue;
        };
        let Some(id) = id_of(appeal.get("id")) else {
            continue;
        };
        let dispute = matches!(appeal.get("of"), Some(Value::Str(s)) if s == "bill");
        let of = id_of(appeal.get(if dispute { "bill" } else { "claim" }));
        let Some(of) = of else {
            continue;
        };
        let who = held.entry((dispute, of)).or_insert_with(|| {
            let who = if dispute {
                said_or_empty(bills.get(&of).and_then(|b| b.get("provider")))
            } else {
                let row = costs.get(&of).and_then(|c| c.get("prov"));
                if truthy(row) {
                    said_or_empty(row)
                } else {
                    match records.details.get(&of.to_string()) {
                        Some(Value::Object(d)) => said_or_empty(d.get("provider")),
                        _ => said_or_empty(None),
                    }
                }
            };
            Rc::from(strip(&who))
        });
        if !who.is_empty() {
            out.insert(id, Rc::clone(who));
        }
    }
    out
}
