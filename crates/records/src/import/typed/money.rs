//! What was paid, typed: pharmacy fills, insurance claims and out-of-pocket payments

use pycompat::json::{Object, Value};
use pycompat::re::{Flags, Regex};
use pycompat::text::first;

use super::events::{New, file_detail, one, or_none};
use super::fields::{Made, Reader, day_mark, join, key, said_float, short, thousands};
use super::{Parts, SOURCE, text};
use crate::import::claims::shared::care_category;

const CATEGORIES: [&str; 14] = [
    "Doctor visits",
    "Hospital stay (facility)",
    "Hospital outpatient (facility)",
    "Hospital physician care",
    "Lab & pathology",
    "Imaging & tests",
    "Procedures",
    "Chemo, infusions & drugs",
    "Radiation therapy",
    "Physical therapy",
    "Home health",
    "Equipment & supplies",
    "Pharmacy",
    "Other medical",
];

/// `x or 0.0`: none, and a nought with a sign, are 0.0
fn or_nought(x: Option<f64>) -> f64 {
    x.filter(|x| *x != 0.0).unwrap_or(0.0)
}

/// The day a claim's visit was, and with whom
fn visit(day: &str, provider: &str) -> Value {
    let mut visit = Object::from([("date", text(day))]);
    if !provider.is_empty() {
        visit.insert("provider", text(provider));
    }
    Value::Object(visit)
}

pub(super) fn rx(r: &mut Reader<'_, '_>) -> Made {
    r.need(&["drug"]);
    let t = r.when("date", None, true);
    let supply = r.number("supply", Some("days' supply"), None);
    let billed = r.money("billed", false);
    let paid = r.money("paid", false);
    let owe = r.money("owe", false);
    let t = t?;
    let v = &r.v;
    let (drug, pharmacy, insurer) = (v.get("drug"), v.get("pharmacy"), v.get("insurer"));
    if drug.is_empty() || ["supply", "billed", "paid", "owe"].iter().any(|f| r.has(f)) {
        return None;
    }
    let days = supply
        .filter(|n| n.value != 0.0)
        .map_or_else(String::new, |n| format!("{}-day supply", short(n.value)));
    let sub = join(&["Pharmacy fill", pharmacy, &days, insurer]);
    let day = first(&t, 10);
    let key = key(&[
        "rx",
        day,
        drug,
        pharmacy,
        &owe.map_or_else(String::new, said_float),
    ]);
    let mut detail = None;
    let mut cost = None;
    let mut you = String::new();
    if [billed, paid, owe].iter().any(Option::is_some) {
        let [billed, paid, owe] = [billed, paid, owe].map(|x| Value::Float(or_nought(x)));
        if let Value::Float(owe) = owe {
            you = format!("you paid ${}", thousands(owe, 2));
        }
        detail = Some(Object::from([
            ("type", text("claim")),
            ("insurer", or_none(insurer)),
            ("kind", text("Pharmacy")),
            ("drug", text(drug)),
            ("provider", or_none(pharmacy)),
            ("claimId", Value::Null),
            ("billed", billed.clone()),
            ("paid", paid.clone()),
            ("owe", owe.clone()),
            ("status", text("")),
            ("src", text(SOURCE)),
            ("visit", visit(day, pharmacy)),
        ]));
        cost = Some(Object::from([
            ("d", text(day)),
            ("ins", text(insurer)),
            ("billed", billed),
            ("paid", paid),
            ("owe", owe),
            ("status", text("")),
            ("kind", text("pharmacy")),
            ("cat", text("Pharmacy")),
            ("prov", text(pharmacy)),
            ("title", text(drug)),
        ]));
    }
    let mut event = New::on(&t, "rx", drug, &sub, &key);
    (event.detail, event.cost) = (detail, cost);
    let summary = join(&[&day_mark(day), drug, pharmacy, &you]);
    Some((one(event.made()), summary, text(key)))
}

/// Whether a claim's status says it was turned down
fn denied(status: &str) -> bool {
    let flags = Flags {
        ignore_case: true,
        ..Flags::default()
    };
    let pattern = Regex::new("denied|rejected|not covered", flags);
    matches!(pattern.and_then(|p| p.is_match(status)), Ok(true))
}

pub(super) fn claim(r: &mut Reader<'_, '_>) -> Made {
    let t = r.when("date", None, true);
    if r.v.get("provider").is_empty() && r.v.get("title").is_empty() {
        r.bad("provider", "needs the provider or a title");
    }
    r.need(&["billed"]);
    let billed = r.money("billed", false);
    let paid = r.money("paid", false);
    let owe = r.money("owe", false);
    let ded = r.money("ded", false);
    if ded.is_some_and(|ded| ded > owe.unwrap_or(0.0) + 0.005) {
        r.bad("ded", "has more toward the deductible than you owe");
    }
    let category = r.v.get("category").to_owned();
    if !category.is_empty() && !CATEGORIES.contains(&category.as_str()) {
        r.bad(
            "category",
            format!("has a type of care Sanguity doesn't know ({category})"),
        );
    }
    let t = t.filter(|_| !r.failed())?;
    let v = &r.v;
    let (provider, insurer, status, id) = (
        v.get("provider"),
        v.get("insurer"),
        v.get("status"),
        v.get("claim"),
    );
    let (paid, owe, billed) = (or_nought(paid), or_nought(owe), billed?);
    let typed = v.get("title");
    let title = if typed.is_empty() { provider } else { typed };
    let pharmacy = category == "Pharmacy";
    let day = first(&t, 10);
    let category = if category.is_empty() {
        care_category("medical", &text(title), &[], &text(provider), day, &[])
            .ok()?
            .to_owned()
    } else {
        category
    };
    let denied = denied(status);
    let mut detail = Object::from([
        ("type", text("claim")),
        ("insurer", or_none(insurer)),
        ("kind", text(if pharmacy { "Pharmacy" } else { "Medical" })),
        ("provider", or_none(provider)),
        ("claimId", or_none(id)),
        ("billed", Value::Float(billed)),
        ("paid", Value::Float(paid)),
        ("owe", Value::Float(owe)),
        ("status", text(status)),
        ("lines", Value::Array(Vec::new())),
        ("src", text(SOURCE)),
        ("visit", visit(day, provider)),
    ]);
    let kind = if pharmacy { "pharmacy" } else { "medical" };
    let mut cost = Object::from([
        ("d", text(day)),
        ("ins", text(insurer)),
        ("billed", Value::Float(billed)),
        ("paid", Value::Float(paid)),
        ("owe", Value::Float(owe)),
        ("status", text(status)),
        ("kind", text(kind)),
        ("cat", text(&category)),
        ("prov", text(provider)),
        ("title", text(title)),
    ]);
    if let Some(ded) = ded {
        cost.insert("ded", Value::Float(ded));
        detail.insert("deductible", Value::Float(ded));
    }
    let key = key(&["claim", day, provider, title, &said_float(billed), id]);
    let named = if typed.is_empty() { "" } else { provider };
    let mut sub = join(&[named, insurer]);
    if denied {
        sub.push_str(" · denied");
    }
    let event_kind = if pharmacy { "rx" } else { "claim" };
    let mut event = New::on(&t, event_kind, title, &sub, &key);
    (event.detail, event.cost, event.flagged) = (Some(detail), Some(cost), denied);
    let summary = join(&[
        &day_mark(day),
        title,
        &format!("billed ${}", thousands(billed, 2)),
        &format!("you owe ${}", thousands(owe, 2)),
        &category,
    ]);
    Some((one(event.made()), summary, text(key)))
}

pub(super) fn payment(r: &mut Reader<'_, '_>) -> Made {
    let t = r.when("date", None, true);
    r.need(&["payee", "amount"]);
    let amount = r.money("amount", true);
    let hsa = r.v.get("hsa").to_owned();
    if !["", "HSA", "FSA"].contains(&hsa.as_str()) {
        r.bad(
            "hsa",
            format!("has an account type Sanguity doesn't know ({hsa}): HSA, FSA or none"),
        );
    }
    let attached = !r.v.get("upload").is_empty();
    let stored = if attached { r.file() } else { None };
    let t = t.filter(|_| !r.failed())?;
    if attached && stored.is_none() {
        return None;
    }
    let amount = amount?;
    let v = &r.v;
    let (payee, file) = (v.get("payee"), v.get("file"));
    let group = match v.get("group") {
        "" => "Medical bills",
        said => said,
    };
    let day = first(&t, 10);
    let typed = said_float(amount);
    let key_ = key(&["payment", day, payee, &typed]);
    let mut payment = Object::from([
        ("d", text(day)),
        ("payee", text(payee)),
        ("group", text(group)),
        ("amount", Value::Float(amount)),
        ("account", text(v.get("account"))),
        ("memo", text(v.get("memo"))),
        ("est", Value::Bool(false)),
        ("key", text(&key_)),
    ]);
    if !hsa.is_empty() {
        payment.insert("hsa", text(&hsa));
    }
    let said = if amount >= 0.0 {
        format!("${}", thousands(amount, 2))
    } else {
        format!("${} refund", thousands(-amount, 2))
    };
    let mut parts = Parts::default();
    let mut receipt = String::new();
    // the receipt is a document of its own, which the payment names
    if let Some(stored) = stored {
        let url = format!("{}/{file}", r.upload());
        let its = key(&["receipt", day, payee, &typed, file]);
        payment.insert("receipt", text(&its));
        let title = format!("Receipt: {payee}");
        let sub = format!("{said} · {SOURCE}");
        let mut event = New::on(&t, "document", &title, &sub, &its);
        event.detail = Some(file_detail(&url, &stored.ext));
        parts = one(event.made());
        parts.files.push((url, stored.file));
        receipt = format!("receipt {file}");
    }
    parts.payments.push(Value::Object(payment));
    let summary = join(&[&day_mark(day), payee, &said, group, &hsa, &receipt]);
    Some((parts, summary, text(key_)))
}
