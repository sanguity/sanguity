//! Corrections at the limits of what is read, which no test from outside sets

use std::collections::BTreeSet;

use pycompat::date::{Date, DateTime, Offset};
use pycompat::json::{Object, Value};
use pycompat::zone::Zone;
use records::Edition;
use store::error::StoreError;
use store::rows::{ProfileId, UserId};
use store::tx::Read;

use super::held::{A_TEXT, Holding};
use super::hide;
use super::put::Same;
use crate::call::{By, Call};
use crate::common::{Made, desk, held, rows};
use crate::desk::Desk;
use crate::done::{ActionError, Kind};

const P: ProfileId = ProfileId(1);

fn still(_: &Read<'_>) -> Result<(), ActionError> {
    Ok(())
}

fn call(zone: &Zone) -> Made<Call<'_>> {
    let day = Date::parse("2026-11-15").ok_or("a day")?;
    Ok(Call {
        by: By::Person {
            user: UserId(2),
            name: "editor",
            session: None,
            ip: None,
        },
        still: &still,
        now: DateTime {
            date: day,
            hour: 12,
            minute: 0,
            second: 0,
            micro: 0,
            offset: Some(Offset(0, 0)),
        },
        zone,
    })
}

/// A profile of an editor's and these entries, each its number, kind and details
fn profile(test: &str, events: &[(i64, &str, &str)]) -> Made<Desk> {
    let events = events.iter().map(|(id, k, detail)| {
        format!(
            r#"{{"id": {id}, "profile_id": 1, "import_id": 1, "detail": {detail},
                "body": {{"k": "{k}", "t": "2026-03-01T10:00:00", "title": "Made {k}", "key": "made:{id}"}}}}"#
        )
    });
    let tables = format!(
        r#"{{"users": [{{"id": 2, "username": "editor", "pw_hash": "made-up", "created": 1794000000}}],
            "profiles": [{{"id": 1, "name": "Made up", "created": 1794000000, "records_rev": 1}}],
            "memberships": [{{"user_id": 2, "profile_id": 1, "role": "editor"}}],
            "imports": [{{"id": 1, "profile_id": 1, "at": 1794000000, "origin": "upload", "format": "csv", "meta": {{}}}}],
            "events": [{}]}}"#,
        events.collect::<Vec<_>>().join(",")
    );
    let Value::Object(tables) = held::parsed(&tables)? else {
        return Err("the rows".into());
    };
    let desk = desk::open(test, Edition::Server, false)?;
    let tables = tables.iter().map(|(table, rows)| match rows {
        Value::Array(rows) => (table.as_str(), rows.as_slice()),
        _ => (table.as_str(), &[][..]),
    });
    held::insert(&desk, &tables.collect::<Vec<_>>())?;
    Ok(desk)
}

fn too_big<T>(done: Result<T, ActionError>) -> bool {
    matches!(done, Err(ActionError::Said(said)) if said.kind == Kind::TooBig)
}

/// What a lab day's correction keeps is bounded however many lab events it lists, and each is counted once read
#[test]
fn what_is_held_has_a_most() -> Made<()> {
    let item = r#"{"rows": [["ALT", "5"], ["AST", "5"]]}"#;
    let events = [
        (1, "labitem", item),
        (2, "lab", r#"{"ids": [1]}"#),
        (3, "lab", r#"{"ids": [1, 1, 99]}"#),
    ];
    let d = profile("fixes-held", &events)?;
    // two names, and a little for the looking
    let rows = 2 * (A_TEXT + "test:alt".len()) + A_TEXT;
    let missing = 2 * A_TEXT;
    let needed = [
        (1, "labitem", rows),
        (2, "lab", 2 * rows),
        (3, "lab", 3 * rows + missing),
    ];
    for (id, kind, most) in needed {
        let of = |most: usize| -> Made<Result<Vec<Value>, ActionError>> {
            rows::read(&d, |r| {
                Ok::<_, StoreError>(Holding::new(most).of(r, P, id, kind))
            })
        };
        assert_eq!(of(most)??.len(), 2);
        assert!(too_big(of(most - 1)?), "{id}");
    }
    Ok(())
}

/// What is kept of the records goes with a change of them, whichever number they have then
#[test]
fn what_is_kept_goes() -> Made<()> {
    let d = profile("fixes-kept", &[(1, "visit", "null")])?;
    let zone = Zone::utc();
    let c = call(&zone)?;
    d.records(&c, P)?;
    let key = rows::read(&d, |r| Ok::<_, StoreError>(d.key(r, P, &d.ctx(&c))))??;
    let key = key.ok_or("a key")?;
    assert!(d.keeps(&key));
    hide(&d, &c, P, 1)?;
    assert!(!d.keeps(&key));
    Ok(())
}

/// Of corrections that share a key, those that held some of the same give way, and those that don't say
#[test]
fn which_corrections_give_way() {
    let set = |all: &[&'static str]| Some(BTreeSet::from_iter(all.iter().copied()));
    let same = || {
        let mut same = Same::default();
        same.add(1, set(&["a", "b"]), None);
        same.add(2, set(&["c"]), Some(Object::new()));
        same.add(3, None, None);
        same.add(4, set(&["b", "d"]), None);
        same
    };
    let ids = |same: &mut Same, mine: Option<BTreeSet<&str>>| {
        let gone = same.replaced(mine.as_ref()).into_iter();
        gone.map(|(id, moved)| (id, moved.is_some()))
            .collect::<Vec<_>>()
    };
    let all = [(1, false), (2, true), (3, false), (4, false)];
    assert_eq!(ids(&mut same(), None), all);
    let mut left = same();
    assert_eq!(
        ids(&mut left, set(&["b"])),
        [(1, false), (3, false), (4, false)]
    );
    // those gone are gone for what comes next
    assert_eq!(ids(&mut left, set(&["a", "d", "e"])), []);
    assert_eq!(ids(&mut left, set(&["a", "c"])), [(2, true)]);
    assert_eq!(ids(&mut left, None), []);
}
