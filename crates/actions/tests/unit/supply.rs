//! What is kept of a medication's supply settings, against `server/med_supply.py` and `server/export.py`

use pycompat::date::{Date, DateTime};
use pycompat::json::{Int, Object, Options, Style, Value};
use pycompat::zone::Zone;
use records::Edition;
use store::activity::System;
use store::raw::{self, Cell, Change as Raw};
use store::rows::ProfileId;
use store::rows::entries::med_supply::{self, New};
use store::sealed::Kept;

use super::checks::{Of, changes, clean};
use super::{Loaded, from_export, load_back};
use crate::ActionError;
use crate::call::{By, Call};
use crate::common::Made;
use crate::common::desk::open;
use crate::common::rows::{profile, read, user, write};
use crate::desk::Desk;
use crate::imports::back::Back;
use crate::meds::reminders::LeftOut;
use crate::uploads::Written;

const TABLE: &str = include_str!("../data/meds_supplies.tsv");

fn json(said: &str) -> Made<Value> {
    let options = Options {
        max_depth: 32,
        keep_decimals: false,
    };
    Ok(pycompat::json::read(said, &options)?.value)
}

fn written(value: &Value) -> String {
    let style = Style {
        ascii: true,
        sort_keys: false,
        compact: true,
    };
    pycompat::json::write(value, style)
}

fn rows(name: &str) -> Made<Vec<(Vec<Value>, Value)>> {
    let mut out = Vec::new();
    for line in TABLE.lines() {
        let fields: Vec<&str> = line.split('\t').collect();
        let [of, args, said] = fields.as_slice() else {
            return Err(format!("{line}: three fields").into());
        };
        if *of == name {
            let Value::Array(args) = json(args)? else {
                return Err("arguments".into());
            };
            out.push((args, json(said)?));
        }
    }
    assert!(out.len() > 20, "{name}: {}", out.len());
    Ok(out)
}

fn object(value: &Value) -> Made<Object> {
    match value {
        Value::Object(map) => Ok(map.clone()),
        _ => Err("an object".into()),
    }
}

fn items(value: &Value) -> Made<&[Value]> {
    match value {
        Value::Array(items) => Ok(items),
        _ => Err("a list".into()),
    }
}

fn int(n: i64) -> Value {
    Value::Int(Int::Small(n))
}

#[test]
fn settings_are_checked_as_0_4_2_checks_them() -> Made<()> {
    let mut wrong = Vec::new();
    for (args, said) in rows("clean")? {
        let [x, today, export, phone] = args.as_slice() else {
            return Err("four arguments".into());
        };
        let of = Of {
            today: match today {
                Value::Str(day) => Some(Date::parse(day).ok_or("a day")?),
                _ => None,
            },
            export: *export == Value::Bool(true),
            phone: *phone == Value::Bool(true),
        };
        let came = clean(x, of).map_or_else(Value::Str, Value::Object);
        if written(&came) != written(&said) {
            let x = written(&Value::Array(args.clone()));
            wrong.push(format!("{x}\n  {}\n  {}", written(&said), written(&came)));
        }
    }
    assert!(wrong.is_empty(), "{}", wrong.join("\n"));
    Ok(())
}

#[test]
fn what_changed_is_named_as_0_4_2_names_it() -> Made<()> {
    for (args, said) in rows("changes")? {
        let [was, now] = args.as_slice() else {
            return Err("two arguments".into());
        };
        let was = object(was).ok(); // weakened: null is none
        let parts = changes(was.as_ref(), &object(now)?);
        let parts = parts.iter().map(|part| Value::Str((*part).to_owned()));
        assert_eq!(written(&Value::Array(parts.collect())), written(&said));
    }
    Ok(())
}

fn by(zone: &Zone) -> Made<Call<'_>> {
    Ok(Call {
        by: By::Program(System::CommandLine),
        still: &|_| Ok(()),
        now: DateTime::parse("2026-11-15T12:00:00+00:00").ok_or("a time")?,
        zone,
    })
}

fn stored(d: &Desk, p: ProfileId) -> Made<Vec<Value>> {
    read(d, |r| {
        let mut out = Vec::new();
        for row in med_supply::of_profile(r, p)? {
            let row = row?;
            let body = r.open(&row.body);
            let (name, at) = row.changed.map_or((None, None), |by| (by.name, by.at));
            let mut one = Object::new();
            one.insert("body", body.map_or(Value::Null, |body| body.0));
            one.insert("created_by", row.made.user.map_or(Value::Null, int));
            one.insert("created_name", Value::Str(row.made.name));
            one.insert("created", int(row.made.at));
            one.insert("changed_name", name.map_or(Value::Null, Value::Str));
            one.insert("changed", at.map_or(Value::Null, int));
            out.push(Value::Object(one));
        }
        Ok(out)
    })
}

fn as_stored(row: &Value) -> Made<Value> {
    let row = object(row)?;
    let keys = [
        "body",
        "created_by",
        "created_name",
        "created",
        "changed_name",
        "changed",
    ];
    let of = keys.map(|key| (key.to_owned(), row.get(key).cloned().unwrap_or(Value::Null)));
    Ok(Value::Object(of.into_iter().collect()))
}

fn put(d: &Desk, p: ProfileId, body: &Value) -> Made<i64> {
    let body = Kept(body.clone());
    write(d, |w| {
        let new = New {
            id: None,
            body: &body,
            created_by: None,
            created_name: "robin",
            created: 1_793_000_000,
            changed_by: None,
            changed_name: None,
            changed: None,
        };
        med_supply::insert(w, p, &new)
    })
}

fn load(d: &Desk, p: ProfileId, entries: &[Value]) -> Made<(Object, Loaded)> {
    let zone = Zone::utc();
    let call = by(&zone)?;
    let mut got = Vec::new();
    for x in entries {
        got.push((x.clone(), from_export(d, x)?));
    }
    let photo = |_: &str| None;
    let done = d.store().write(
        |_| Ok::<_, ActionError>(()),
        |w| {
            let mut files = Written::of(w);
            let mut back = Back::new(d, p, &call, &photo, &mut files, None, None);
            let loaded = load_back(&mut back, w, &got)?;
            Ok::<_, ActionError>((back.counts.object(), loaded))
        },
    );
    Ok(done?.value)
}

#[test]
fn an_export_s_settings_come_back() -> Made<()> {
    let d = open("meds-supply-back", Edition::Server, false)?;
    user(&d, "robin", false)?;
    for (case, (args, said)) in rows("back")?.into_iter().enumerate() {
        let ([here, entries], [counted, made]) = (args.as_slice(), items(&said)?) else {
            return Err("a load".into());
        };
        let p = profile(&d, &format!("Made Up {case}"))?;
        for one in items(here)? {
            put(&d, p, items(one)?.get(3).ok_or("a body")?)?;
        }
        let before = stored(&d, p)?;
        let (counts, loaded) = load(&d, p, items(entries)?)?;
        assert!(loaded.left_out.is_empty() && loaded.skipped.is_empty());
        for (key, n) in &counts {
            let recorded = object(counted)?.get(key.as_str()).cloned();
            assert_eq!(*n, recorded.unwrap_or(int(0)), "{case}: {}", key.as_str());
        }
        let after = stored(&d, p)?;
        assert!(
            after.starts_with(&before),
            "{case}: what was here is as it was"
        );
        let new: Vec<Value> = after.into_iter().skip(before.len()).collect();
        let made = items(made)?
            .iter()
            .map(as_stored)
            .collect::<Made<Vec<_>>>()?;
        assert_eq!(
            written(&Value::Array(new)),
            written(&Value::Array(made)),
            "{case}"
        );
    }
    Ok(())
}

/// Whose a row that can't be read is isn't known: it is named and left as it is, and those that may be its medication's
/// aren't loaded beside it
#[test]
fn settings_come_back_beside_some_that_can_t_be_read() -> Made<()> {
    let d = open("meds-supply-back-unread", Edition::Server, false)?;
    let p = profile(&d, "Made Up")?;
    let of = |med: &str| json(&format!(r#"{{"med": "{med}", "usual_days": 30}}"#));
    put(&d, p, &of("fictionol")?)?;
    let damaged = put(&d, p, &of("madeupine")?)?;
    raw::change(
        d.store(),
        &[Raw::Update {
            table: "med_supply".to_owned(),
            key: vec![("id".to_owned(), Cell::Int(damaged))],
            cells: vec![("body".to_owned(), Cell::Text("made-up damage".to_owned()))],
        }],
    )?;
    let before = stored(&d, p)?;
    let entries = [of("fictionol")?, of("madeupine")?];
    let (counts, loaded) = load(&d, p, &entries)?;
    assert_eq!(
        (counts.get("here"), counts.get("supply")),
        (Some(&int(1)), Some(&int(0)))
    );
    assert_eq!(loaded.skipped, ["madeupine"]);
    let named = [LeftOut {
        id: Some(damaged),
        med: None,
    }];
    assert_eq!(loaded.left_out, named);
    let after = stored(&d, p)?;
    assert_eq!(after, before);
    assert_eq!(after.len(), 2);
    // one that says whose it is, whatever else of it can't be read, keeps back its own alone
    let broken = json(r#"{"med": "madeupine", "counts": 5}"#)?;
    write(&d, |w| {
        med_supply::update(w, p, damaged, &[med_supply::Change::Body(&Kept(broken))])?;
        Ok(())
    })?;
    let (counts, loaded) = load(&d, p, &[of("madeupine")?, of("sampledol")?])?;
    assert_eq!(
        (counts.get("here"), counts.get("supply")),
        (Some(&int(1)), Some(&int(1)))
    );
    assert!(loaded.skipped.is_empty());
    assert_eq!(loaded.left_out.len(), 1);
    Ok(())
}
