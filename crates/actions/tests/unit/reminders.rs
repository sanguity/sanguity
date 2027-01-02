//! What is made of a schedule line, against `server/med_reminders.py` and `server/export.py`

use pycompat::date::{Date, DateTime};
use pycompat::json::{Int, Object, Options, Style, Value};
use pycompat::zone::Zone;
use records::Edition;
use store::activity::System;
use store::rows::ProfileId;
use store::rows::entries::med_reminders::{self, New};
use store::sealed::Kept;

use super::days::{after_kept, counted_from, resumed};
use super::line::{From, Given, line};
use super::{from_export, load_back};
use crate::call::{By, Call};
use crate::common::Made;
use crate::common::desk::open;
use crate::common::rows::{profile, read, user, write};
use crate::desk::Desk;
use crate::imports::back::Back;
use crate::uploads::Written;

const TABLE: &str = include_str!("../data/meds_lines.tsv");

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

fn text(value: &Value) -> Made<&str> {
    match value {
        Value::Str(text) => Ok(text),
        _ => Err("a text".into()),
    }
}

fn items(value: &Value) -> Made<&[Value]> {
    match value {
        Value::Array(items) => Ok(items),
        _ => Err("a list".into()),
    }
}

fn day(value: &Value) -> Made<Date> {
    Ok(Date::parse(text(value)?).ok_or("a day")?)
}

fn int(n: i64) -> Value {
    Value::Int(Int::Small(n))
}

fn or_words(done: Result<Object, String>) -> Value {
    done.map_or_else(Value::Str, Value::Object)
}

fn held_to(name: &str, of: impl Fn(&[Value]) -> Made<Value>) -> Made<()> {
    let mut wrong = Vec::new();
    for (args, said) in rows(name)? {
        let came =
            of(&args).map_err(|e| format!("{}: {e}", written(&Value::Array(args.clone()))))?;
        if written(&came) != written(&said) {
            let args = written(&Value::Array(args));
            wrong.push(format!(
                "{args}\n  {}\n  {}",
                written(&said),
                written(&came)
            ));
        }
    }
    assert!(wrong.is_empty(), "{}", wrong.join("\n"));
    Ok(())
}

#[test]
fn lines_are_checked_as_0_4_2_checks_them() -> Made<()> {
    held_to("line", |args| {
        let [
            times,
            amounts,
            days,
            from,
            until,
            asneeded,
            dose,
            export,
            phone,
        ] = args
        else {
            return Err("nine arguments".into());
        };
        let given = Given {
            times,
            amounts,
            days,
            from,
            until,
            asneeded: *asneeded == Value::Bool(true),
            dose,
        };
        let of = From {
            export: *export == Value::Bool(true),
            phone: *phone == Value::Bool(true),
        };
        Ok(or_words(line(&given, of)))
    })
}

#[test]
fn a_change_starts_after_the_days_kept() -> Made<()> {
    held_to("after", |args| {
        let [new, today, logged, kept] = args else {
            return Err("four arguments".into());
        };
        let mut lines = Vec::new();
        for one in items(kept)? {
            let [Value::Int(Int::Small(id)), from, until] = items(one)? else {
                return Err("a line kept".into());
            };
            lines.push((*id, text(from)?.to_owned(), text(until)?.to_owned()));
        }
        let logged = *logged == Value::Bool(true);
        let came = after_kept(object(new)?, day(today)?, logged, &lines)?;
        Ok(match came {
            Err(words) => Value::Str(words.to_owned()),
            Ok((line, sooner)) => {
                let sooner = sooner.into_iter().map(|(id, until)| {
                    Value::Array(vec![int(id), until.map_or(Value::Null, Value::Str)])
                });
                Value::Array(vec![Value::Object(line), Value::Array(sooner.collect())])
            }
        })
    })
}

#[test]
fn a_change_counts_from_the_day_it_is_made() -> Made<()> {
    held_to("counted", |args| {
        let [was, paused, new, today, logged] = args else {
            return Err("five arguments".into());
        };
        let (paused, logged) = (*paused == Value::Bool(true), *logged == Value::Bool(true));
        let (before, line) =
            counted_from(&object(was)?, paused, object(new)?, day(today)?, logged)?;
        let before = before.map_or(Value::Null, Value::Object);
        Ok(Value::Array(vec![before, Value::Object(line)]))
    })
}

fn by(zone: &Zone) -> Made<Call<'_>> {
    Ok(Call {
        by: By::Program(System::CommandLine),
        still: &|_| Ok(()),
        now: DateTime::parse("2026-11-15T12:00:00+00:00").ok_or("a time")?,
        zone,
    })
}

#[test]
fn an_export_s_lines_are_read_as_0_4_2_reads_them() -> Made<()> {
    let server = open("meds-from-export", Edition::Server, false)?;
    let phone = open("meds-from-export-phone", Edition::Phone, false)?;
    let zone = Zone::utc();
    held_to("export", |args| {
        let [x, on_phone] = args else {
            return Err("two arguments".into());
        };
        let d = match on_phone {
            Value::Bool(true) => &phone,
            _ => &server,
        };
        Ok(or_words(from_export(d, &by(&zone)?, x)))
    })
}

/// The lines of a profile as 0.4.2's table holds them, but for their ids
fn stored(d: &Desk, p: ProfileId) -> Made<Vec<Value>> {
    read(d, |r| {
        let mut out = Vec::new();
        for row in med_reminders::of_profile(r, p)? {
            let row = row?;
            let body = r.open(&row.entry.body);
            let text = |s: Option<String>| s.map_or(Value::Null, Value::Str);
            let changed = row.entry.changed;
            let (name, at) = changed.map_or((None, None), |by| (by.name, by.at));
            let mut one = Object::new();
            one.insert("body", body.map_or(Value::Null, |body| body.0));
            one.insert("remind", int(row.remind));
            one.insert("paused", int(row.paused));
            one.insert("created_by", row.entry.made.user.map_or(Value::Null, int));
            one.insert("created_name", Value::Str(row.entry.made.name));
            one.insert("created", int(row.entry.made.at));
            one.insert("changed_name", text(name));
            one.insert("changed", at.map_or(Value::Null, int));
            out.push(Value::Object(one));
        }
        Ok(out)
    })
}

/// Of a row 0.4.2 made, what [`stored`] tells
fn as_stored(row: &Value) -> Made<Value> {
    let row = object(row)?;
    let keys = [
        "body",
        "remind",
        "paused",
        "created_by",
        "created_name",
        "created",
        "changed_name",
        "changed",
    ];
    let of = keys.map(|key| (key.to_owned(), row.get(key).cloned().unwrap_or(Value::Null)));
    Ok(Value::Object(of.into_iter().collect()))
}

#[test]
fn an_export_s_lines_come_back() -> Made<()> {
    let d = open("meds-lines-back", Edition::Server, false)?;
    let user = user(&d, "robin", false)?;
    let zone = Zone::utc();
    let call = by(&zone)?;
    for (case, (args, said)) in rows("back")?.into_iter().enumerate() {
        let ([here, entries], [counted, made]) = (args.as_slice(), items(&said)?) else {
            return Err("a load".into());
        };
        let p = profile(&d, &format!("Made Up {case}"))?;
        for one in items(here)? {
            let [by, name, Value::Int(Int::Small(at)), body] = items(one)? else {
                return Err("a line here".into());
            };
            let (by, name) = ((*by != Value::Null).then_some(user.0), text(name)?);
            let body = Kept(body.clone());
            write(&d, |w| {
                let new = New {
                    id: None,
                    body: &body,
                    remind: 1,
                    created_by: by,
                    created_name: name,
                    created: *at,
                    changed_by: None,
                    changed_name: None,
                    changed: None,
                    paused: 0,
                };
                med_reminders::insert(w, p, &new)
            })?;
        }
        let before = stored(&d, p)?;
        let mut got = Vec::new();
        for x in items(entries)? {
            got.push((x.clone(), from_export(&d, &call, x)?));
        }
        let photo = |_: &str| None;
        let counts = d.store().write(
            |_| Ok::<_, crate::ActionError>(()),
            |w| {
                let mut files = Written::of(w);
                let mut back = Back::new(&d, p, &call, &photo, &mut files, None, None);
                let left_out = load_back(&mut back, w, &got)?;
                assert!(left_out.is_empty());
                Ok::<_, crate::ActionError>(back.counts.object())
            },
        )?;
        for (key, n) in &counts.value {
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

#[test]
fn the_latest_fifty_times_it_was_turned_on_are_kept() -> Made<()> {
    let mut line = Object::new();
    for n in 1..=51 {
        let pair = (format!("{n:04}-01-01"), format!("{n:04}-01-02"));
        resumed(&mut line, &pair.0, &pair.1)?;
        let times = line.get("resumed").ok_or("times")?;
        assert_eq!(items(times)?.len(), n.min(50));
    }
    let times = items(line.get("resumed").ok_or("times")?)?;
    let first = written(times.first().ok_or("one")?);
    let last = written(times.last().ok_or("one")?);
    assert_eq!(first, r#"["0002-01-01","0002-01-02"]"#);
    assert_eq!(last, r#"["0051-01-01","0051-01-02"]"#);
    // what it kept before isn't replaced where it can't be read
    line.insert("resumed", Value::Str("often".to_owned()));
    assert!(resumed(&mut line, "2026-11-01", "2026-11-15").is_err());
    assert_eq!(line.get("resumed"), Some(&Value::Str("often".to_owned())));
    Ok(())
}

/// The lines here that can't be read, or not whole, are named by the loading, and left as they are
#[test]
fn a_loading_names_the_lines_it_couldn_t_read() -> Made<()> {
    let d = open("meds-lines-back-unread", Edition::Server, false)?;
    let p = profile(&d, "Made Up")?;
    for body in [
        r#"["made up"]"#,
        r#"{"med": "fictionol", "times": "08:00", "from": "2026-11-01"}"#,
    ] {
        let body = Kept(json(body)?);
        write(&d, |w| {
            let new = New {
                id: None,
                body: &body,
                remind: 1,
                created_by: None,
                created_name: "robin",
                created: 1_793_000_000,
                changed_by: None,
                changed_name: None,
                changed: None,
                paused: 0,
            };
            med_reminders::insert(w, p, &new)
        })?;
    }
    let before = stored(&d, p)?;
    let zone = Zone::utc();
    let call = by(&zone)?;
    let x = json(
        r#"{"med": "fictionol", "times": ["09:00"], "days": ["mo"], "from": "2026-11-01", "at": 1794000000}"#,
    )?;
    let got = [(x.clone(), from_export(&d, &call, &x)?)];
    let photo = |_: &str| None;
    let left_out = d.store().write(
        |_| Ok::<_, crate::ActionError>(()),
        |w| {
            let mut files = Written::of(w);
            let mut back = Back::new(&d, p, &call, &photo, &mut files, None, None);
            load_back(&mut back, w, &got)
        },
    )?;
    let named: Vec<_> = left_out
        .value
        .into_iter()
        .map(|left| (left.id, left.med))
        .collect();
    assert_eq!(
        named,
        [(Some(1), None), (Some(2), Some("fictionol".to_owned()))]
    );
    let after = stored(&d, p)?;
    assert!(after.starts_with(&before) && after.len() == 3);
    Ok(())
}
