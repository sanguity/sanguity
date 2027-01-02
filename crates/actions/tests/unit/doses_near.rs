//! Which doses near one are asked about, and in what words, as 0.4.2 does each

use std::collections::HashSet;

use pycompat::date::Date;
use pycompat::json::{Int, Value};
use pycompat::zone::Zone;
use records::meds::doses::Entry;
use records::meds::list::{Med, Span};

use super::{Near, phones, said_unseen, unseen};
use crate::common::Made;
use crate::common::table::{array, day, held, int, json, object, string, written};
use crate::done::ActionError;

const TABLE: &str = include_str!("../data/meds_doses_near.tsv");

fn entry(value: &Value) -> Made<Entry> {
    let map = object(value)?;
    Ok(Entry {
        t: string(map.get("t")).unwrap_or_default(),
        slot: string(map.get("slot")),
        asneeded: map.get("asneeded") == Some(&Value::Bool(true)),
        status: map.get("status").cloned().unwrap_or(Value::Null),
        amount: Value::Null,
        unit: Value::Null,
    })
}

fn near(value: &Value) -> Made<Near> {
    let map = object(value)?;
    Ok(Near {
        id: int(map.get("id"))?,
        entry: entry(value)?,
        by: string(map.get("by")).unwrap_or_default(),
        app: string(map.get("app")).unwrap_or_default(),
    })
}

fn numbers(ids: impl IntoIterator<Item = i64>) -> Value {
    Value::Array(
        ids.into_iter()
            .map(|id| Value::Int(Int::Small(id)))
            .collect(),
    )
}

/// What one line of the table comes to here
fn came(name: &str, args: &[Value]) -> Made<String> {
    Ok(match (name, args) {
        ("unseen", [sched, held, phone, dose, seen]) => {
            let sched: Vec<String> = array(sched)?
                .iter()
                .filter_map(|time| string(Some(time)))
                .collect();
            // what `med_log.unseen` keeps of the profile's doses, which the action has done before
            let mine = |dose: &&Value| {
                object(dose).is_ok_and(|d| {
                    let t = string(d.get("t")).unwrap_or_default();
                    string(d.get("med")).as_deref() == Some("examplol")
                        && ("2026-11-14".."2026-11-17").contains(&t.as_str())
                })
            };
            let typed = array(held)?.iter().filter(mine);
            let near: Vec<Near> = typed
                .chain(array(phone)?)
                .map(super::tests::near)
                .collect::<Made<_>>()?;
            let seen: HashSet<i64> = array(seen)?
                .iter()
                .map(|id| int(Some(id)))
                .collect::<Made<_>>()?;
            let told = unseen(&near, &entry(dose)?, &seen, || Ok::<_, ActionError>(sched))?;
            let ids = told.into_iter().filter_map(|at| Some(near.get(at)?.id));
            written(&numbers(ids))
        }
        ("said", [doses, today, format]) => {
            let doses: Vec<Near> = array(doses)?.iter().map(near).collect::<Made<_>>()?;
            let doses: Vec<&Near> = doses.iter().collect();
            let format = string(Some(format)).unwrap_or_default();
            let (said, ids) = said_unseen(&doses, day(today)?, &format).ok_or("words")?;
            written(&Value::Array(vec![Value::Str(said), numbers(ids)]))
        }
        ("phone", [rows, meds, key, of, zone]) => {
            let zone = string(Some(zone)).and_then(|zone| Zone::named(&zone));
            let found = phones(
                array(rows)?,
                &meds_of(meds)?,
                &string(Some(key)).ok_or("a key")?,
                day(of)?,
                (
                    &zone.ok_or("a zone")?,
                    Date::parse("2026-11-15").ok_or("a day")?,
                ),
            );
            let found = found.unwrap_or_default().into_iter().map(|near| {
                Value::Array(vec![
                    Value::Int(Int::Small(near.id)),
                    Value::Str(near.entry.t),
                    near.entry.status,
                    Value::Str(near.app),
                ])
            });
            written(&Value::Array(found.collect()))
        }
        _ => return Err(format!("no such line: {name}").into()),
    })
}

fn meds_of(listed: &Value) -> Made<Vec<Med>> {
    let med = |pair: &Value| {
        let [key, name] = array(pair)? else {
            return Err("a key and a name".into());
        };
        let name = string(Some(name)).ok_or("a name")?;
        let mut span = Span::default();
        (span.from, span.open) = ("2026-01-01".to_owned(), true);
        (span.title, span.status) = (name.clone(), "Active".to_owned());
        let mut med = Med::default();
        (med.key, med.name) = (string(Some(key)).ok_or("a key")?, name);
        med.spans.push(span);
        Ok(med)
    };
    array(listed)?.iter().map(med).collect()
}

#[test]
fn each_is_asked_about_as_0_4_2_does() -> Made<()> {
    let asked = held(TABLE, came)?;
    assert_eq!(asked.len(), 3);
    assert!(asked.values().all(|n| *n >= 60), "{asked:?}");
    Ok(())
}

/// The schedule is asked only where a dose of another day wasn't shown, as putting it together may take the records
#[test]
fn a_schedule_is_asked_for_only_where_it_matters() -> Made<()> {
    let of = |t: &str, id: i64| {
        near(&json(&format!(
            r#"{{"id":{id},"t":"{t}","status":"taken"}}"#
        ))?)
    };
    let held = [of("2026-11-14T23:50", 1)?, of("2026-11-15T06:00", 2)?];
    let dose = entry(&json(r#"{"t":"2026-11-15T00:10","status":"taken"}"#)?)?;
    let none = || Err("asked");
    assert_eq!(unseen(&held, &dose, &HashSet::from([1]), none), Ok(vec![1]));
    assert_eq!(
        unseen(&held, &dose, &HashSet::from([2]), none),
        Err("asked")
    );
    Ok(())
}

/// So many doses of one minute each on a day, as a phone sends them
fn many(day: &str, n: usize) -> Made<Vec<Value>> {
    (0..n)
        .map(|n| {
            let at = format!("{day}T{:02}:{:02}:00-05:00", n / 60, n % 60);
            json(&format!(r#"["{at}","Examplol","taken"]"#))
        })
        .collect()
}

#[test]
fn a_phone_is_asked_about_at_most_so_many_of_a_day() -> Made<()> {
    let meds = meds_of(&json(r#"[["examplol","Examplol"]]"#)?)?;
    let zone = Zone::named("America/New_York").ok_or("a zone")?;
    let day = Date::parse("2026-11-15").ok_or("a day")?;
    let asked = |rows: &[Value]| -> Made<Vec<(i64, String)>> {
        let found = phones(rows, &meds, "examplol", day, (&zone, day)).ok_or("doses")?;
        Ok(found.into_iter().map(|d| (d.id, d.entry.t)).collect())
    };
    // as many as are asked about, and the day after has one more: none of that day is
    let mut rows = many("2026-11-15", 100)?;
    rows.extend(many("2026-11-16", 101)?);
    let found = asked(&rows)?;
    assert_eq!(found.len(), 100);
    assert!(found.iter().all(|(_, t)| t.starts_with("2026-11-15")));
    // by its minute since 1970, below 0
    assert_eq!(
        found.first(),
        Some(&(-29_911_980, "2026-11-15T00:00".to_owned()))
    );
    assert_eq!(asked(&many("2026-11-15", 101)?)?, Vec::new());
    Ok(())
}
