//! An export's marks, plan years, bills, insurance cards and appeals put back

use std::io::Read as _;

use pycompat::date::{Date, DateTime, Offset};
use pycompat::json::{self, Int, Object, Style, Value};
use pycompat::zone::Zone;
use records::Edition;
use sha2::{Digest, Sha256};
use store::rows::{ProfileId, UserId};
use store::tx::{Read, Write};
use vault::password::Pepper;

use super::{appeals, as_seen, few_enough, insurance, marks, plans};
use crate::call::{By, Call};
use crate::common::{Made, desk, held};
use crate::desk::Desk;
use crate::done::{ActionError, Said};
use crate::imports::back::{Back, IdKind, Photo};
use crate::uploads::Written;

const P: ProfileId = ProfileId(1);
/// What a load counts of these
const PARTS: [&str; 9] = [
    "corrections",
    "photos",
    "costPlans",
    "costBills",
    "insurance",
    "appeals",
    "costPlansLeft",
    "here",
    "photos_missing",
];

fn field<'a>(value: &'a Value, key: &str) -> &'a Value {
    match value {
        Value::Object(map) => map.get(key).unwrap_or(&Value::Null),
        _ => &Value::Null,
    }
}

fn items(value: &Value) -> &[Value] {
    match value {
        Value::Array(items) => items,
        _ => &[],
    }
}

fn said(value: &Value) -> Option<&str> {
    match value {
        Value::Str(text) => Some(text),
        _ => None,
    }
}

fn int(n: usize) -> Value {
    Value::Int(Int::Small(i64::try_from(n).unwrap_or(i64::MAX)))
}

fn written(value: &Value) -> String {
    let style = Style {
        ascii: false,
        sort_keys: false,
        compact: true,
    };
    json::write(value, style)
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

/// Loads what `data` brings as an export is loaded: all of it checked first, in the order 0.4.2 checks it
fn load(
    desk: &Desk,
    data: &Value,
    photos: &Value,
    then: impl FnOnce(&Back<'_>) -> Result<(), ActionError>,
) -> Result<Object, ActionError> {
    let zone = Zone::utc();
    let call = call(&zone);
    // a picture by its bytes, and one a reader refused by why
    let photo = |name: &str| match field(photos, name) {
        Value::Str(data) => match vault::base::decode_strict(data.as_bytes()) {
            Some(data) => Photo::Picture(data),
            None => Photo::Missing,
        },
        refused @ Value::Object(_) => {
            let why = said(field(refused, "refused")).unwrap_or_default();
            Photo::Refused(why.to_owned())
        }
        _ => Photo::Missing,
    };
    let run = |w: &Write<'_>| {
        let said = marks::check_back(items(field(field(data, "corrections"), "marks")))?;
        let years = plans::check_back(items(field(data, "costPlans")))?;
        let bills = plans::check_bills_back(items(field(data, "costBills")))?;
        let cards = insurance::check_back(items(field(data, "insurance")))?;
        let all = appeals::check_back(items(field(data, "appeals")))?;
        few_enough(years.len(), bills.len(), all.len())?;
        let mut files = Written::of(w);
        let mut b = Back::new(desk, P, &call, &photo, &mut files, None, None);
        marks::load_back(w, &mut b, &said)?;
        plans::load_back(w, &mut b, &years)?;
        plans::load_bills_back(w, &mut b, &bills)?;
        insurance::load_back(w, &mut b, &cards)?;
        appeals::load_back(w, &mut b, &all)?;
        then(&b)?;
        Ok::<_, ActionError>(b.counts.object())
    };
    let saved = desk.store().write(|_| Ok::<_, ActionError>(()), run)?;
    Ok(saved.value)
}

/// What the tables hold, as Python lists them, and how many photos' files there are
fn tables(desk: &Desk) -> Made<(Object, usize)> {
    let held = held::held(desk)?;
    let mut out = Object::new();
    for table in [
        "cost_marks",
        "cost_plans",
        "cost_bills",
        "claim_appeals",
        "insurance_plans",
        "doc_links",
        "doc_catalog",
    ] {
        let keys: &[&str] = match table {
            "cost_marks" => &["id", "target_key", "value", "created_by", "at"],
            _ => &[
                "id",
                "body",
                "created_by",
                "created_name",
                "created",
                "changed_by",
                "changed_name",
                "changed",
            ],
        };
        let mut listed = Vec::new();
        for row in held.tables.get(table).map_or(&[][..], Vec::as_slice) {
            let mut one: Vec<Value> = keys.iter().map(|key| field(row, key).clone()).collect();
            if table == "insurance_plans" {
                for side in ["front", "back"] {
                    let Some(name) = said(field(row, side)) else {
                        one.push(Value::Null);
                        continue;
                    };
                    let path = format!("<data>/profiles/1/insurance/{name}");
                    let file = held.files.get(&path).ok_or("a photo's file")?;
                    let data = said(field(file, "base64")).ok_or("its bytes")?;
                    let data = vault::base::decode_strict(data.as_bytes()).ok_or("its bytes")?;
                    let hash = Sha256::digest(&data);
                    let hash = hash.iter().take(8).map(|b| format!("{b:02x}")).collect();
                    let kind = field(row, &format!("{side}_type")).clone();
                    one.push(Value::Array(vec![kind, Value::Str(hash)]));
                }
            }
            listed.push(Value::Array(one));
        }
        out.insert(table, Value::Array(listed));
    }
    let cards = held
        .files
        .keys()
        .filter(|path| path.contains("/insurance/"));
    Ok((out, cards.count()))
}

/// Where a case isn't loaded as Python loaded it
fn differs(case: &str, folder: &str) -> Made<Option<String>> {
    let case = held::parsed(case)?;
    let [given, told] = items(&case) else {
        return Err("a case".into());
    };
    let desk = profile(folder, field(given, "rows"))?;
    let (before, _) = tables(&desk)?;
    let loaded = load(&desk, field(given, "data"), field(given, "photos"), |_| {
        Ok(())
    });
    let (after, files) = tables(&desk)?;
    let here = match loaded {
        Ok(counted) => {
            let some = PARTS.iter().map(|&part| {
                let n = counted.get(part).cloned();
                (part, n.unwrap_or(Value::Null))
            });
            let counted = Value::Object(some.collect());
            Value::Array(vec![counted, Value::Object(after), int(files)])
        }
        Err(ActionError::Said(Said { words, .. })) => {
            if (before, 0) != (after, files) {
                return Ok(Some("a refusal left something".to_owned()));
            }
            Value::Str(words.into_owned())
        }
        Err(other) => return Err(format!("{other:?}").into()),
    };
    let (python, ours) = (written(told), written(&here));
    Ok((python != ours).then(|| format!("{python}\n here: {ours}\n")))
}

#[test]
fn an_export_is_loaded_back_as_python_loads_it() -> Made<()> {
    let mut lines = String::new();
    let packed: &[u8] = include_bytes!("../data/costs_back.tsv.gz");
    flate2::read::GzDecoder::new(packed).read_to_string(&mut lines)?;
    let cases: Vec<(usize, &str)> = lines.lines().enumerate().collect();
    assert!(cases.len() >= 200);
    let of = |part: usize| {
        let folder = format!("costs-back-{part}");
        let mut wrong = Vec::new();
        for (n, case) in cases.iter().filter(|(n, _)| n % 4 == part) {
            match differs(case, &folder) {
                Ok(None) => {}
                Ok(Some(said)) => wrong.push(format!("case {n} {said}")),
                Err(error) => wrong.push(format!("case {n}: {error}\n")),
            }
        }
        wrong
    };
    let wrong: Vec<String> = std::thread::scope(|scope| {
        let of = &of;
        let parts: Vec<_> = (0..4).map(|part| scope.spawn(move || of(part))).collect();
        let parts = parts.into_iter();
        parts.flat_map(|part| part.join().unwrap()).collect()
    });
    let shown: String = wrong.iter().take(4).cloned().collect();
    assert!(wrong.is_empty(), "{} differ\n{shown}", wrong.len());
    Ok(())
}

// ------------------------------------------------------------ rules of their own

const NOTHING: Value = Value::Null;

fn empty() -> Made<Value> {
    held::parsed("{}")
}

/// An export that lists `n` bills, each its own
fn bills(n: usize) -> Made<Value> {
    let bills = (0..n).map(|n| {
        format!(
            r#"{{"id": {n}, "service": "2026-10-01", "provider": "Made Clinic {n}", "amount": 50}}"#
        )
    });
    let bills = bills.collect::<Vec<_>>().join(",");
    held::parsed(&format!(r#"{{"costBills": [{bills}]}}"#))
}

fn refused(loaded: Result<Object, ActionError>) -> Made<String> {
    match loaded {
        Err(ActionError::Said(said)) => Ok(said.words.into_owned()),
        Err(other) => Err(format!("{other:?}").into()),
        Ok(_) => Err("it was loaded".into()),
    }
}

#[test]
fn an_export_s_two_thousand_bills_and_one_more() -> Made<()> {
    let desk = profile("costs-back-bills", &empty()?)?;
    let took = |_: &Back<'_>| Ok(());
    assert_eq!(
        refused(load(&desk, &bills(2001)?, &NOTHING, took))?,
        "The export has 2,001 bills, and a profile keeps at most 2,000 bills. Remove some bills in the profile it came \
         from, then export it again."
    );
    let counted = load(&desk, &bills(2000)?, &NOTHING, took)?;
    assert_eq!(counted.get("costBills"), Some(&int(2000)));
    // all of them are here, and one that isn't is one too many
    let counted = load(&desk, &bills(2000)?, &NOTHING, took)?;
    assert_eq!(counted.get("here"), Some(&int(2000)));
    let other =
        r#"{"costBills": [{"service": "2026-10-01", "provider": "Another", "amount": 50}]}"#;
    assert_eq!(
        refused(load(&desk, &held::parsed(other)?, &NOTHING, took))?,
        "A profile keeps at most 2,000 bills, and this export would bring it past that. Remove some bills here or in the \
         profile it came from, then load it again."
    );
    assert_eq!(
        tables(&desk)?
            .0
            .get("cost_bills")
            .map(items)
            .map(<[_]>::len),
        Some(2000)
    );
    Ok(())
}

/// What is loaded after them names each by the number it has here
#[test]
fn a_load_s_numbers_are_told_to_what_comes_after() -> Made<()> {
    let desk = profile("costs-back-ids", &empty()?)?;
    let first = r#"{"costPlans": [{"id": 40, "start": "2026-01-01", "deductible": 1, "oop": 2}],
        "costBills": [{"id": 41, "service": "2026-10-01", "provider": "Made Clinic", "amount": 50}],
        "appeals": [{"id": 42, "claim": "made:1", "rule": "medicare", "by": "another", "at": 1794700000},
            {"id": 43, "of": "bill", "bill": 41, "by": "another", "at": 1794700001}]}"#;
    let first = held::parsed(first)?;
    for turn in 0..2 {
        load(&desk, &first, &NOTHING, |b| {
            assert_eq!(b.ids.get(IdKind::Plan, 40), Some(1), "{turn}");
            assert_eq!(b.ids.get(IdKind::Bill, 41), Some(1), "{turn}");
            assert_eq!(b.ids.get(IdKind::Appeal, 42), Some(1), "{turn}");
            assert_eq!(b.ids.get(IdKind::Appeal, 43), Some(2), "{turn}");
            assert_eq!(b.ids.get(IdKind::Appeal, 41), None, "{turn}");
            Ok(())
        })?;
    }
    Ok(())
}

#[test]
fn a_photo_of_an_export_is_held_to_the_server_s_size() -> Made<()> {
    let desk = profile("costs-back-photo", &empty()?)?;
    let png = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC";
    let photos = held::parsed(&format!(r#"{{"insurance/1-back.png": "{png}"}}"#))?;
    let data =
        held::parsed(r#"{"insurance": [{"name": "Made Plan", "back": "insurance/1-back.png"}]}"#)?;
    desk.set_photo_limit(68);
    assert_eq!(
        refused(load(&desk, &data, &photos, |_| Ok(())))?,
        "A photo of an insurance card in the export (insurance/1-back.png) is larger than this server keeps."
    );
    desk.set_photo_limit(69);
    // a load that comes to nothing after it leaves no photo
    let failed = load(&desk, &data, &photos, |_| Err(ActionError::Unreadable));
    assert!(matches!(failed, Err(ActionError::Unreadable)));
    assert_eq!(tables(&desk)?.1, 0);
    load(&desk, &data, &photos, |_| Ok(()))?;
    assert_eq!(tables(&desk)?.1, 1);
    Ok(())
}

/// A photo whose reader refused it is left out and counted as one that is missing is, and its card is kept without it
#[test]
fn a_photo_that_was_refused_is_left_out_of_its_card() -> Made<()> {
    let desk = profile("costs-back-refused", &empty()?)?;
    let png = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC";
    let photos = format!(r#"{{"one": "{png}", "two": {{"refused": "can't be kept: made up"}}}}"#);
    let data = r#"{"insurance": [{"name": "First", "front": "one", "back": "two"}, {"name": "Second", "front": "none"}]}"#;
    let counted = load(&desk, &held::parsed(data)?, &held::parsed(&photos)?, |_| {
        Ok(())
    })?;
    for (part, n) in [("insurance", 2), ("photos", 1), ("photos_missing", 2)] {
        assert_eq!(counted.get(part), Some(&int(n)), "{part}");
    }
    let (held, files) = tables(&desk)?;
    let cards = held.get("insurance_plans").map(items).ok_or("the cards")?;
    let sides = |card: &Value| {
        let card = items(card);
        let sides = card.get(8..).unwrap_or_default().iter();
        sides.map(|side| *side != Value::Null).collect::<Vec<_>>()
    };
    let kept: Vec<_> = cards.iter().map(sides).collect();
    assert_eq!(
        (kept, files),
        (vec![vec![true, false], vec![false, false]], 1)
    );
    Ok(())
}

/// Beside a row that can't be read, nothing of its kind is said to be here or not to be
#[test]
fn what_can_t_be_read_stops_a_load_of_its_kind() -> Made<()> {
    use store::raw::{Cell, Change, change};
    let all = r#"{"corrections": {"marks": [{"key": "made:1", "value": {"hsa": "HSA"}}]},
        "costPlans": [{"start": "2026-01-01", "deductible": 1, "oop": 2}],
        "costBills": [{"service": "2026-10-01", "provider": "Made Clinic", "amount": 50}],
        "insurance": [{"name": "Made Plan"}],
        "appeals": [{"claim": "made:1", "rule": "medicare", "by": "another", "at": 1794700000}]}"#;
    let all = held::parsed(all)?;
    for (table, part, stops) in [
        ("cost_plans", "costPlans", true),
        ("cost_bills", "costBills", true),
        ("insurance_plans", "insurance", true),
        // these are told apart by what isn't in the part that can't be read
        ("claim_appeals", "appeals", false),
        ("cost_marks", "corrections", false),
    ] {
        let desk = profile("costs-back-unread", &empty()?)?;
        load(&desk, &all, &NOTHING, |_| Ok(()))?;
        let column = if table == "cost_marks" {
            "value"
        } else {
            "body"
        };
        let spoilt = Change::Update {
            table: table.to_owned(),
            key: vec![("id".to_owned(), Cell::Int(1))],
            cells: vec![(column.to_owned(), Cell::Text("damaged".to_owned()))],
        };
        change(desk.store(), &[spoilt])?;
        let before = store::raw::read(desk.store())?;
        let one = Value::Object([(part, field(&all, part).clone())].into());
        let loaded = load(&desk, &one, &NOTHING, |_| Ok(()));
        match loaded {
            Ok(counted) if !stops => assert_eq!(counted.get("here"), Some(&int(1)), "{table}"),
            Err(ActionError::Unreadable) if stops => {}
            other => return Err(format!("{table}: {other:?}").into()),
        }
        assert!(store::raw::read(desk.store())? == before, "{table}");
    }
    Ok(())
}
