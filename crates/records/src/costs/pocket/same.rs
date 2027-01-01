//! A payment that arrived twice, from two imports or two files: which one is counted, and which may be the same
//! (`oop._same_payments`)

use std::collections::{BTreeMap, BTreeSet};

use pycompat::number::{parse_float, round_to};
use pycompat::text::{join_words, lower};

use super::Payment;
use crate::base::money;
use crate::costs::claims::{HELD_PAIR, Name, Work, said_or_empty, share};
use crate::error::LogicError;
use crate::snapshot::records::Map;

/// The days apart a payment and the same one arriving again may be
const DUP_DAYS: i64 = 3;
/// The payments of one amount within `DUP_DAYS` looked at after each
const MAX_SAME: usize = 64;

/// A payment's memo as a reference may be one: it has a digit
fn reference(payment: &Map) -> Option<String> {
    let memo = lower(&join_words(&said_or_empty(payment.get("memo"))));
    let digit = |c: char| parse_float(c.encode_utf8(&mut [0; 4])).is_some();
    memo.chars().any(digit).then_some(memo)
}

/// The memos that tell one payment apart: each carried only by the same payment arriving again
fn references<'m>(payments: &[Payment], memos: &'m [Option<String>]) -> BTreeSet<&'m str> {
    let mut by: BTreeMap<&str, Vec<&Payment>> = BTreeMap::new();
    for (payment, memo) in payments.iter().zip(memos) {
        if let Some(memo) = memo {
            by.entry(memo).or_default().push(payment);
        }
    }
    by.into_iter()
        .filter(|(_, held)| {
            let imports: BTreeSet<Option<i64>> = held.iter().map(|p| p.imp).collect();
            let amounts: BTreeSet<u64> = held
                .iter()
                // no money and less than none are one amount
                .map(|p| (round_to(p.amount, 2) + 0.0).to_bits())
                .collect();
            let days: Option<Vec<i64>> = held.iter().map(|p| p.day).collect();
            held.len() >= 2
                && held.iter().all(|p| p.src != "typed")
                && imports.len() == held.len()
                && amounts.len() == 1
                && days.is_some_and(|days| {
                    let (first, last) = (days.iter().min(), days.iter().max());
                    matches!((first, last), (Some(a), Some(b)) if b - a <= DUP_DAYS)
                })
        })
        .map(|(memo, _)| memo)
        .collect()
}

/// Whether two payees may be one, for the same payment arriving twice: a word that tells them apart in common; where
/// either has none, any word, or a name with none at all
fn alike(a: &Name, b: &Name) -> bool {
    if !a.words.is_empty() && !b.words.is_empty() {
        return share(&a.words, &b.words);
    }
    a.wide.is_empty() || b.wide.is_empty() || share(&a.wide, &b.wide)
}

/// Whether two payments typed in are one saved again on purpose: one key but its count, both with a receipt or neither
fn again(a: &Payment, b: &Payment) -> bool {
    a.typed.is_some()
        && a.typed == b.typed
        && a.key_id != b.key_id
        && a.receipt.is_none() == b.receipt.is_none()
}

/// Marks each payment that is another one arriving again (its `dup`), and each that may be but has no evidence it is
/// (its `twin`): `oop._same_payments`
pub(super) fn same_payments(payments: &mut [Payment], work: &mut Work) -> Result<(), LogicError> {
    let mut memos = Vec::with_capacity(payments.len());
    for p in payments.iter() {
        work.step(1)?;
        memos.push(reference(p.held));
    }
    let refs = references(payments, &memos);
    let mut by_amount: BTreeMap<i64, Vec<(i64, usize)>> = BTreeMap::new();
    for (n, p) in payments.iter().enumerate() {
        if let Some(day) = p.day.filter(|_| !p.said_same(false)) {
            by_amount
                .entry(money::whole(p.amount))
                .or_default()
                .push((day, n));
        }
    }
    let earlier = |a: &Payment, b: &Payment| a.imp.unwrap_or(0) <= b.imp.unwrap_or(0);
    // not sure, days apart, the two's places
    let mut candidates: Vec<(bool, i64, usize, usize)> = Vec::new();
    for row in by_amount.values_mut() {
        row.sort_unstable();
        for (k, &(day, a_n)) in row.iter().enumerate() {
            for &(day_b, b_n) in row.iter().skip(k + 1).take(MAX_SAME) {
                if day_b - day > DUP_DAYS {
                    break;
                }
                work.step(1)?;
                let (Some(a), Some(b)) = (payments.get(a_n), payments.get(b_n)) else {
                    continue;
                };
                let said = a.said_same(true) || b.said_same(true);
                if a.came == b.came || !alike(&a.payee, &b.payee) || again(a, b) && !said {
                    continue;
                }
                let gap = day_b - day;
                // the one earlier in the list first
                let (x_n, y_n) = (a_n.min(b_n), a_n.max(b_n));
                let (Some(x), Some(y)) = (payments.get(x_n), payments.get(y_n)) else {
                    continue;
                };
                let referred = memos.get(x_n).and_then(Option::as_deref).is_some_and(|m| {
                    refs.contains(m) && memos.get(y_n).and_then(Option::as_deref) == Some(m)
                });
                let sure = x.src != y.src || gap == 0 || referred || said;
                work.hold(HELD_PAIR)?;
                candidates.push((!sure, gap, x_n, y_n));
            }
        }
    }
    candidates.sort_unstable();
    // where those a payment counted has taken one from came from
    let mut took: BTreeSet<(usize, usize)> = BTreeSet::new();
    let mut takers: BTreeSet<usize> = BTreeSet::new();
    for &(unsure, _, a_n, b_n) in &candidates {
        work.step(1)?;
        let (Some(a), Some(b)) = (payments.get(a_n), payments.get(b_n)) else {
            continue;
        };
        let (first, second) = if earlier(a, b) {
            (a_n, b_n)
        } else {
            (b_n, a_n)
        };
        let (Some(f), Some(s)) = (payments.get(first), payments.get(second)) else {
            continue;
        };
        if unsure
            || f.dup.is_some()
            || s.dup.is_some()
            || takers.contains(&second)
            || took.contains(&(first, s.came))
        {
            continue;
        }
        let (of, came) = (f.i, s.came);
        let (hsa, hsa_from, receipt) = (s.hsa.clone(), s.hsa_from, s.receipt);
        if let Some(s) = payments.get_mut(second) {
            s.dup = Some(of);
        }
        took.insert((first, came));
        takers.insert(first);
        if let Some(f) = payments.get_mut(first) {
            // what the other one says fills in what this one lacks
            if f.hsa.is_none() && f.hsa_from != Some("marked") && hsa.is_some() {
                (f.hsa, f.hsa_from) = (hsa, hsa_from);
            }
            if f.receipt.is_none() {
                f.receipt = receipt;
            }
        }
    }
    // the nearest that may be the same, for a person to say so
    for &(unsure, _, a_n, b_n) in &candidates {
        let (Some(a), Some(b)) = (payments.get(a_n), payments.get(b_n)) else {
            continue;
        };
        if !unsure || a.dup.is_some() || b.dup.is_some() {
            continue;
        }
        let (later, other) = if earlier(a, b) {
            (b_n, a.i)
        } else {
            (a_n, b.i)
        };
        if let Some(l) = payments.get_mut(later)
            && l.twin.is_none()
            && !takers.contains(&later)
        {
            l.twin = Some(other);
        }
    }
    work.release(candidates.len().saturating_mul(HELD_PAIR));
    Ok(())
}

/// A typed payment's key without its count: `manual:h:<hex>` from `manual:h:<hex>(:<n>)?`
pub(super) fn typed_base(key: &str) -> Option<&str> {
    let rest = key.strip_prefix("manual:h:")?;
    let hex = rest
        .bytes()
        .take_while(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'));
    let hex = hex.count();
    let (digits, tail) = rest.split_at_checked(hex)?;
    let counted = tail.strip_prefix(':').is_some_and(|n| {
        !n.is_empty()
            && n.chars()
                .all(|c| parse_float(c.encode_utf8(&mut [0; 4])).is_some())
    });
    (!digits.is_empty() && (tail.is_empty() || counted))
        .then(|| key.get(.."manual:h:".len() + hex))
        .flatten()
}
