//! An export's marks, plan years, bills, insurance cards and appeals put back

use pycompat::date::{Date, DateTime, Offset};
use pycompat::json::Value;
use pycompat::zone::Zone;
use records::Edition;
use store::rows::{ProfileId, UserId};
use store::tx::Read;
use vault::password::Pepper;

use super::as_seen;
use crate::call::{By, Call};
use crate::common::{Made, desk, held};
use crate::desk::Desk;
use crate::done::ActionError;

const P: ProfileId = ProfileId(1);

fn items(value: &Value) -> &[Value] {
    match value {
        Value::Array(items) => items,
        _ => &[],
    }
}

fn nothing_ended(_: &Read<'_>) -> Result<(), ActionError> {
    Ok(())
}

/// A profile over the tables as a recording holds them
fn profile(test: &str, rows: &Value) -> Made<Desk> {
    let mut parts = desk::parts(test, Edition::Server)?;
    parts.pepper = Pepper::from_bytes(std::array::from_fn(|i| {
        u8::try_from(i).unwrap_or(0).wrapping_add(32)
    }));
    let desk = Desk::new(parts);
    let own = r#"{"users": [{"id": 2, "username": "editor", "pw_hash": "made-up", "created": 1794700000}],
        "profiles": [{"id": 1, "name": "Made up", "created": 1794700000, "records_rev": 1}],
        "memberships": [{"user_id": 2, "profile_id": 1, "role": "editor"}]}"#;
    for tables in [&held::parsed(own)?, rows] {
        let Value::Object(tables) = tables else {
            return Err("the rows".into());
        };
        let tables: Vec<(&str, &[Value])> = tables
            .iter()
            .map(|(table, rows)| (table.as_str(), items(rows)))
            .collect();
        held::insert(&desk, &tables)?;
    }
    Ok(desk)
}

/// A request of the editor's, 2026-11-15T12:00:00Z
fn call(zone: &Zone) -> Call<'_> {
    Call {
        by: By::Person {
            user: UserId(2),
            name: "editor",
            session: None,
            ip: None,
        },
        still: &nothing_ended,
        now: DateTime {
            date: Date {
                year: 2026,
                month: 11,
                day: 15,
            },
            hour: 12,
            minute: 0,
            second: 0,
            micro: 0,
            offset: Some(Offset(0, 0)),
        },
        zone,
    }
}

/// What was read before the write lock was taken is used where nothing was saved since, and only there
#[test]
fn records_read_before_a_save_are_read_again() -> Made<()> {
    let event = r#"{"events": [{"id": 1, "profile_id": 1, "import_id": 1, "body": {"k": "claim", "t": "2026-10-01"}, "key_hash": ""}],
        "imports": [{"id": 1, "profile_id": 1, "at": 1794700001, "origin": "upload", "format": "manual", "meta": {}}]}"#;
    let desk = profile("costs-as-seen", &held::parsed(event)?)?;
    let zone = Zone::utc();
    let c = call(&zone);
    for saved in [false, true] {
        let seen = desk.opened(&c, P)?.ok_or("records")?;
        let before = std::sync::Arc::clone(&seen.records);
        if saved {
            desk.store().write(
                |_| Ok::<_, ActionError>(()),
                |w| {
                    store::rows::records::events::delete(w, P, 1)?;
                    w.bump(P)?;
                    Ok(())
                },
            )?;
        }
        desk.store().write(
            |_| Ok::<_, ActionError>(()),
            |w| {
                let now = as_seen(&desk, w, &c, P, Some(seen))?;
                let now = now.ok_or(ActionError::Unreadable)?;
                let same = std::sync::Arc::ptr_eq(&now.records, &before);
                assert_eq!(same, !saved);
                assert_eq!(super::is_event(now.records.records(), 1), !saved);
                Ok(())
            },
        )?;
    }
    Ok(())
}
