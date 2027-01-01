//! A claim's amounts: its totals, else the sums over its items' adjudications, by the code of the category

use super::super::parse::{field, objects};
use super::codes;
use crate::import::claims::{amount, shared};
use crate::import::limits::RESULT_BYTES;
use crate::import::{Budget, Stop};
use pycompat::json::{Object, Value};
use pycompat::number::round_to;
use pycompat::text::{first, strip, upper};
use std::collections::{BTreeSet, HashMap};

const PAID_PARTS: [&str; 2] = ["paidtoprovider", "paidtopatient"];

const OWE_PARTS: [&str; 3] = ["copay", "deductible", "coinsurance"];

/// What the adjudications of a claim or of its lines add up to, by the code of their category
#[derive(Default)]
pub(super) struct Sums(pub(super) HashMap<String, f64>);

/// What is gathered of the amounts of every claim
#[derive(Default)]
pub(super) struct Amounts {
    /// Amounts too large to be one
    pub(super) big: u64,
    /// The currencies the totals and lines give
    pub(super) currencies: BTreeSet<String>,
}

impl Sums {
    /// Adds the amounts of the adjudications or totals at `key`. Their currencies are noted in `currencies`.
    pub(super) fn add(
        &mut self,
        o: &Object,
        key: &str,
        big: &mut u64,
        mut currencies: Option<&mut BTreeSet<String>>,
        b: &mut Budget,
    ) -> Result<(), Stop> {
        for entry in objects(o, key)? {
            let Some(money @ Value::Object(given)) = entry.get("amount") else {
                continue;
            };
            if let (Some(currencies), Value::Str(said)) =
                (currencies.as_deref_mut(), field(given, "currency"))
            {
                let code = upper(strip(said));
                if currencies.insert(first(&code, 3).to_owned()) {
                    b.hold(RESULT_BYTES)?;
                }
            }
            let categories = codes(field(entry, "category"))?;
            if categories.is_empty() {
                continue;
            }
            let Some(sum) = amount::of(money) else {
                *big += 1;
                continue;
            };
            for code in categories {
                let total = self.0.entry(code).or_insert(0.0);
                *total = round_to(*total + sum, 2);
            }
        }
        Ok(())
    }

    /// The sum of those of these categories that are given
    pub(super) fn of(&self, categories: &[&str]) -> Option<f64> {
        let mut given = categories
            .iter()
            .filter_map(|c| self.0.get(*c).copied())
            .peekable();
        given.peek()?;
        Some(round_to(shared::sum(given), 2))
    }
}

/// A claim's amounts
#[derive(Clone, Copy)]
pub(super) struct Money {
    pub(super) billed: f64,
    pub(super) paid: f64,
    pub(super) owe: f64,
    /// The part of the share that went to the deductible, where the claim says
    pub(super) deductible: Option<f64>,
}

/// The claim's totals, else the sums over its items
pub(super) fn money(
    o: &Object,
    items: &[&Object],
    amounts: &mut Amounts,
    b: &mut Budget,
) -> Result<Money, Stop> {
    let mut totals = Sums::default();
    let currencies = Some(&mut amounts.currencies);
    totals.add(o, "total", &mut amounts.big, currencies, b)?;
    let mut lines = Sums::default();
    for item in items {
        let currencies = Some(&mut amounts.currencies);
        lines.add(item, "adjudication", &mut amounts.big, currencies, b)?;
    }
    let pick = |categories: &[&str]| totals.of(categories).or_else(|| lines.of(categories));
    let paid = match pick(&["benefit"]).or_else(|| pick(&PAID_PARTS)) {
        Some(paid) => paid,
        None => match field(o, "payment") {
            Value::Object(payment) => amount::of(field(payment, "amount")).unwrap_or_else(|| {
                amounts.big += 1;
                0.0
            }),
            _ => 0.0,
        },
    };
    Ok(Money {
        billed: pick(&["submitted"]).unwrap_or(0.0),
        paid,
        owe: pick(&["memberliability"])
            .or_else(|| pick(&OWE_PARTS))
            .unwrap_or(0.0),
        deductible: pick(&["deductible"]),
    })
}
