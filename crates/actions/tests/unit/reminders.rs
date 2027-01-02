//! What is made of a schedule line, against `server/med_reminders.py`

use pycompat::date::Date;
use pycompat::json::{Int, Object, Options, Style, Value};

use super::days::{after_kept, counted_from, resumed};
use super::line::{From, Given, line};
use crate::common::Made;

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
