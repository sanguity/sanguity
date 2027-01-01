//! The most comparisons of strengths one list of medications takes, in each of the places that make them

use std::collections::BTreeSet;

use pycompat::date::Date;
use pycompat::json::{Object, Value};

use super::{At, history_within};
use crate::Edition;
use crate::error::{Limit, LogicError};
use crate::snapshot::records::{Event, Records};

/// A listing: its day, counted from 2026-01-01, the number that makes its strength its own, its status and its end
struct Listing {
    day: i64,
    one: usize,
    dose: String,
    status: &'static str,
    end: &'static str,
}

fn text(s: &str) -> Value {
    Value::Str(s.to_owned())
}

fn listing(day: i64, one: usize) -> Listing {
    Listing {
        day,
        one,
        dose: String::new(),
        status: "",
        end: "",
    }
}

/// Listings of "Examplol", each of a strength of its own that shares a number with every other
fn records(listings: &[Listing]) -> Records {
    let first = Date::parse("2026-01-01").map_or(0, |d| d.ordinal());
    let mut records = Records::default();
    for (id, x) in (1..).zip(listings) {
        let day = Date::from_ordinal(first + x.day).map(|d| d.isoformat());
        records.events.push(Event {
            id,
            import: None,
            kind: "med".into(),
            t: day.map(Into::into),
            title: Some(format!("Examplol 5 mg/{} mL", x.one).into()),
            rest: Object::new(),
        });
        let mut detail = Object::new();
        for (key, value) in [
            ("instructions", x.dose.as_str()),
            ("status", x.status),
            ("end", x.end),
            ("src", "a"),
        ] {
            detail.insert(key, text(value));
        }
        records
            .details
            .insert(id.to_string(), Value::Object(detail));
    }
    records
}

/// That the list takes `comparisons` and no fewer
fn takes(listings: &[Listing], comparisons: u64) {
    let records = records(listings);
    let at = At {
        today: "2026-11-15".to_owned(),
        edition: Edition::Server,
    };
    let within =
        |limit| history_within(&records, &at, &BTreeSet::new(), limit).map(|meds| meds.len());
    assert_eq!(within(comparisons), Ok(1));
    assert_eq!(
        within(comparisons - 1),
        Err(LogicError::TooMuch(Limit::Comparisons))
    );
}

#[test]
fn listings_of_later_days_are_counted() {
    let listings: Vec<Listing> = (0..100_u8)
        .map(|i| listing(i64::from(i), 100 + usize::from(i)))
        .collect();
    // each with every one of a later day
    takes(&listings, 100 * 99 / 2);
}

#[test]
fn listings_that_may_be_taken_together_are_counted() {
    let listings: Vec<Listing> = (0..50)
        .map(|i| Listing {
            dose: format!("as {i} says"),
            ..listing(0, 100 + i)
        })
        .collect();
    // each with every one before it
    takes(&listings, 50 * 49 / 2);
}

#[test]
fn a_strength_listed_again_to_take_together_is_compared_once() {
    let listings: Vec<Listing> = (0..50)
        .map(|i| Listing {
            dose: format!("as {i} says"),
            ..listing(0, 100 + i.min(19))
        })
        .collect();
    // the 20 strengths each with those before it, and none of the 30 listed again
    takes(&listings, 20 * 19 / 2);
}

#[test]
fn listings_no_longer_listed_are_counted() {
    let stopped = (0..30).map(|i| Listing {
        end: "2026-03-01",
        ..listing(0, 100 + i)
    });
    let unlisted = (0..20).map(|i| Listing {
        status: "Last on a visit's list 2026-02-01",
        ..listing(0, 200 + i)
    });
    let listings: Vec<Listing> = stopped.chain(unlisted).collect();
    // each of those with every strength that stopped
    takes(&listings, 20 * 30);
}
