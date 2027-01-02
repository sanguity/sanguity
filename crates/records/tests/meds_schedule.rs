//! Reminder schedules, and what a row that is damaged leaves of the others

#[path = "common/assembly.rs"]
mod assembly;
mod common;
#[path = "common/schedules.rs"]
mod schedules;

use assembly::{held, rev};
use common::canon::dumps;
use common::recorded::{cases, parsed, same};
use pycompat::date::{Date, DateTime};
use pycompat::json::{Object as Map, Value};
use records::error::Table;
use records::meds::doses::{
    Entry, PhoneMed, counts, matched, phone_doses, schedule_counts, scheduled, told,
};
use records::meds::list::{Med, Span, Stop, gaps};
use records::meds::schedule::{
    Course, Line, Why, begins, ends, lines as lines_of, listing, number, on_today, said, stopped_on,
};
use records::snapshot::rows::MedReminderRow;
use records::{Edition, LogicError};
use schedules::{
    alike, at, count, dated, items, maybe, medications, object, string, table, text, typed, zone,
};

/// Made-up stored lines, each but the first with one thing of it changed
const BODIES: [&str; 25] = [
    r#"{"med":"made","name":"Made","times":["08:00","20:30"],"days":["mo"],"from":"2026-10-01","until":null,"tz":"UTC","amounts":[{"amount":1,"unit":"tablet"},{"amount":2.5,"unit":""}],"dose":null}"#,
    r#"{"med":"made","name":"Made","times":["08:00","20:30"],"days":["mo"],"from":"2026-10-01","until":"2031-02-30","tz":"UTC","amounts":[{"amount":1,"unit":"tablet"},{"amount":2.5,"unit":""}],"dose":null}"#,
    r#"{"med":"made","name":"Made","times":[],"days":["mo"],"from":"2026-10-01","until":null,"tz":"UTC","amounts":[{"amount":1,"unit":"tablet"},{"amount":2.5,"unit":""}],"dose":null,"asneeded":true}"#,
    r#"{"med":"made","name":"Made","times":["08:00","20:30"],"days":["mo"],"from":"2026-10-01","until":null,"tz":"UTC","amounts":[{"amount":1,"unit":"tablet"}],"dose":null}"#,
    r#"{"med":"made","name":"Made","times":["07:05"],"days":["mo"],"from":"2026-10-01","until":null,"tz":"UTC","amounts":null,"dose":null}"#,
    r#"{"med":"made","name":"Made","times":["08:00","20:30"],"days":["mo"],"from":"2026-10-01","until":null,"tz":"UTC","amounts":[{"amount":1,"unit":"tablet"},{"amount":2.5,"unit":""}],"dose":{"amount":true,"unit":null},"resumed":"2026-10-02","answered":0}"#,
    r#"{"med":null,"name":"Made","times":["08:00","20:30"],"days":["mo"],"from":"2026-10-01","until":null,"tz":"UTC","amounts":[{"amount":1,"unit":"tablet"},{"amount":2.5,"unit":""}],"dose":null}"#,
    r#"{"med":"made","name":5,"times":["08:00","20:30"],"days":["mo"],"from":"2026-10-01","until":null,"tz":"UTC","amounts":[{"amount":1,"unit":"tablet"},{"amount":2.5,"unit":""}],"dose":null}"#,
    r#"{"med":"made","name":"Made","times":["08:00","20:30"],"days":["mo"],"from":"2026-10-01","until":null,"tz":5,"amounts":[{"amount":1,"unit":"tablet"},{"amount":2.5,"unit":""}],"dose":null}"#,
    r#"{"med":"made","name":"Made","times":[],"days":["mo"],"from":"2026-10-01","until":null,"tz":"UTC","amounts":[{"amount":1,"unit":"tablet"},{"amount":2.5,"unit":""}],"dose":null}"#,
    r#"{"med":"made","name":"Made","times":["8:00"],"days":["mo"],"from":"2026-10-01","until":null,"tz":"UTC","amounts":[{"amount":1,"unit":"tablet"},{"amount":2.5,"unit":""}],"dose":null}"#,
    r#"{"med":"made","name":"Made","times":["24:00"],"days":["mo"],"from":"2026-10-01","until":null,"tz":"UTC","amounts":[{"amount":1,"unit":"tablet"},{"amount":2.5,"unit":""}],"dose":null}"#,
    r#"{"med":"made","name":"Made","times":[800],"days":["mo"],"from":"2026-10-01","until":null,"tz":"UTC","amounts":[{"amount":1,"unit":"tablet"},{"amount":2.5,"unit":""}],"dose":null}"#,
    r#"{"med":"made","name":"Made","times":["08:00","20:30"],"days":["mo","xx"],"from":"2026-10-01","until":null,"tz":"UTC","amounts":[{"amount":1,"unit":"tablet"},{"amount":2.5,"unit":""}],"dose":null}"#,
    r#"{"med":"made","name":"Made","times":["08:00","20:30"],"days":"mo","from":"2026-10-01","until":null,"tz":"UTC","amounts":[{"amount":1,"unit":"tablet"},{"amount":2.5,"unit":""}],"dose":null}"#,
    r#"{"med":"made","name":"Made","times":["08:00","20:30"],"days":["mo"],"from":"2026-1-01","until":null,"tz":"UTC","amounts":[{"amount":1,"unit":"tablet"},{"amount":2.5,"unit":""}],"dose":null}"#,
    r#"{"med":"made","name":"Made","times":["08:00","20:30"],"days":["mo"],"from":null,"until":null,"tz":"UTC","amounts":[{"amount":1,"unit":"tablet"},{"amount":2.5,"unit":""}],"dose":null}"#,
    r#"{"med":"made","name":"Made","times":["08:00","20:30"],"days":["mo"],"from":"2026-10-01","until":"soon","tz":"UTC","amounts":[{"amount":1,"unit":"tablet"},{"amount":2.5,"unit":""}],"dose":null}"#,
    r#"{"med":"made","name":"Made","times":["08:00","20:30"],"days":["mo"],"from":"2026-10-01","until":null,"tz":"UTC","amounts":[{"amount":"1","unit":""},null],"dose":null}"#,
    r#"{"med":"made","name":"Made","times":["08:00","20:30"],"days":["mo"],"from":"2026-10-01","until":null,"tz":"UTC","amounts":[null,{"amount":1,"unit":5}],"dose":null}"#,
    r#"{"med":"made","name":"Made","times":["08:00","20:30"],"days":["mo"],"from":"2026-10-01","until":null,"tz":"UTC","amounts":[{"amount":1,"unit":"tablet"},{"amount":2.5,"unit":""}],"dose":{"amount":"1"}}"#,
    r#"{"med":"made","name":"Made","times":["08:00","20:30"],"days":["mo"],"from":"2026-10-01","until":null,"tz":"UTC","amounts":[{"amount":1,"unit":"tablet"},{"amount":2.5,"unit":""}],"dose":5}"#,
    r#"{"med":"made","name":"Made","times":"08:00","days":["mo"],"from":"2026-10-01","until":null,"tz":"UTC","amounts":null,"dose":null}"#,
    r#"{"med":"made","name":"Made","times":{"own":true},"days":["mo"],"from":"2026-10-01","until":null,"tz":"UTC","amounts":null,"dose":null}"#,
    r#"{"med":"made","name":"Made","times":{"own":true},"asneeded":true,"days":["mo"],"from":"2026-10-01","tz":"UTC"}"#,
];

/// What the server's `listing` gives a phone for [`BODIES`], with a row's version said as "rev": the lines that can't
/// be used are left out
const PHONE: [&str; 6] = [
    r#"{"id":1,"med":"made","name":"Made","times":["08:00","20:30"],"amounts":[{"amount":1,"unit":"tablet"},{"amount":2.5,"unit":""}],"days":["mo"],"from":"2026-10-01","until":null,"tz":"UTC","asneeded":false,"dose":null,"on":true,"paused":false,"by":"Sam","at":100,"changed":null,"changed_by":null,"rev":"rev","filed":true}"#,
    r#"{"id":2,"med":"made","name":"Made","times":["08:00","20:30"],"amounts":[{"amount":1,"unit":"tablet"},{"amount":2.5,"unit":""}],"days":["mo"],"from":"2026-10-01","until":"2031-02-30","tz":"UTC","asneeded":false,"dose":null,"on":false,"paused":false,"by":"Sam","at":100,"changed":null,"changed_by":null,"rev":"rev"}"#,
    r#"{"id":3,"med":"made","name":"Made","times":[],"amounts":[],"days":["mo"],"from":"2026-10-01","until":null,"tz":"UTC","asneeded":true,"dose":null,"on":true,"paused":true,"by":"Sam","at":100,"changed":null,"changed_by":null,"rev":"rev"}"#,
    r#"{"id":4,"med":"made","name":"Made","times":["08:00","20:30"],"amounts":[{"amount":null,"unit":""},{"amount":null,"unit":""}],"days":["mo"],"from":"2026-10-01","until":null,"tz":"UTC","asneeded":false,"dose":null,"on":false,"paused":false,"by":"Sam","at":100,"changed":null,"changed_by":null,"rev":"rev"}"#,
    r#"{"id":5,"med":"made","name":"Made","times":["07:05"],"amounts":[{"amount":null,"unit":""}],"days":["mo"],"from":"2026-10-01","until":null,"tz":"UTC","asneeded":false,"dose":null,"on":true,"paused":false,"by":"Sam","at":100,"changed":null,"changed_by":null,"rev":"rev","filed":true}"#,
    r#"{"id":6,"med":"made","name":"Made","times":["08:00","20:30"],"amounts":[{"amount":1,"unit":"tablet"},{"amount":2.5,"unit":""}],"days":["mo"],"from":"2026-10-01","until":null,"tz":"UTC","asneeded":false,"dose":{"amount":true,"unit":null},"resumed":"2026-10-02","on":false,"paused":true,"by":"Sam","at":100,"changed":null,"changed_by":null,"rev":"rev"}"#,
];

fn rows() -> Result<Vec<MedReminderRow>, String> {
    (1..)
        .zip(BODIES)
        .map(|(id, body)| {
            Ok(MedReminderRow {
                id,
                profile_id: 1,
                body: parsed(body)?,
                remind: id % 2,
                paused: i64::from(id % 3 == 0),
                created_by: (id % 4 != 1).then_some(1),
                created_name: "Sam".into(),
                created: 100,
                changed_by: None,
                changed_name: None,
                changed: None,
            })
        })
        .collect()
}

fn lines(edition: Edition) -> Result<Vec<Value>, String> {
    listing(&rows()?, &|_| "rev".to_owned(), edition).map_err(|e: LogicError| e.to_string())
}

use schedules::field;

#[test]
fn a_phone_lists_the_lines_it_can_use() -> Result<(), String> {
    let got = lines(Edition::Phone)?;
    let theirs = PHONE
        .map(parsed)
        .into_iter()
        .collect::<Result<Vec<_>, _>>()?;
    assert_eq!(dumps(&Value::Array(got)), dumps(&Value::Array(theirs)));
    Ok(())
}

#[test]
fn a_server_lists_every_line_and_says_of_none_that_a_file_brought_it() -> Result<(), String> {
    let got = lines(Edition::Server)?;
    assert_eq!(got.len(), BODIES.len());
    assert!(got.iter().all(|line| field(line, "filed") == &Value::Null));
    for (line, theirs) in got.iter().zip(PHONE) {
        let mut theirs = parsed(theirs)?;
        if let Value::Object(theirs) = &mut theirs {
            theirs.remove("filed");
        }
        assert_eq!(dumps(line), dumps(&theirs));
    }
    // times that are no list are no times
    let none = Value::Array(Vec::new());
    for line in got.iter().rev().take(3) {
        assert_eq!(field(line, "times"), &none);
        assert_eq!(field(line, "amounts"), &none);
    }
    Ok(())
}

// a test program uses the helpers it needs; naming the others keeps them from being reported as unused
const _: fn() = || {
    let _ = (
        assembly::held,
        assembly::put_together,
        assembly::person,
        assembly::json,
        assembly::import,
        assembly::event,
    );
};

const AMOUNTS: &str = include_str!("data/records_amounts.tsv");

fn stop_said(ends: Option<(&str, Why)>) -> Value {
    let (day, why) = match ends {
        Some((day, Why::Until)) => (string(day), string("until")),
        Some((day, Why::Stopped)) => (string(day), string("stopped")),
        None => (Value::Null, Value::Null),
    };
    Value::Array(vec![day, why])
}

fn doses_said(doses: Vec<(&str, &Value)>) -> Value {
    let one = |(time, amount): (&str, &Value)| Value::Array(vec![string(time), amount.clone()]);
    Value::Array(doses.into_iter().map(one).collect())
}

fn days(v: &Value) -> Vec<Date> {
    items(v)
        .iter()
        .filter_map(|d| Date::parse(text(d)))
        .collect()
}

/// What `tools/pycompat_tables/records_amounts.py`'s `one` says of a medication
fn one(
    med: &Med,
    its: &[&Line],
    logged: &[Entry],
    days: &[Date],
    now: &DateTime,
    today: &str,
) -> Value {
    let gaps = gaps(med);
    let course = Course::of(med, &gaps);
    let mine: Vec<Entry> = logged.to_vec();
    let mut sched = Vec::new();
    let each: Vec<Value> = days
        .iter()
        .map(|&day| {
            let given = scheduled(its, day, &course);
            let iso = day.isoformat();
            sched.extend(given.iter().map(|(t, _)| format!("{iso}T{t}")));
            doses_said(given)
        })
        .collect();
    let (got, other) = matched(&sched, &mine);
    let id = |i: usize| count(i + 1);
    let mut out = Map::new();
    out.insert("key", string(&med.key));
    out.insert("scheduled", Value::Array(each));
    out.insert("log", object(counts(&mine).write()));
    let n = schedule_counts(its, &mine, days, now, &course);
    out.insert("counts", object(n.write()));
    let ids = |places: Vec<Option<usize>>| {
        let one = |p: Option<usize>| p.map_or(Value::Null, id);
        Value::Array(places.into_iter().map(one).collect())
    };
    out.insert("got", ids(got));
    out.insert("other", ids(other.into_iter().map(Some).collect()));
    let all = |f: &dyn Fn(&Line) -> Value| Value::Array(its.iter().map(|l| f(l)).collect());
    out.insert("ends", all(&|l| stop_said(ends(l, &course))));
    out.insert("stopped_on", all(&|l| maybe(stopped_on(l, &course))));
    out.insert("begins", all(&|l| maybe(begins(l, course.start))));
    let listed = [false, true].map(|started| {
        let lines = on_today(med, its, started, today);
        let place = |l: &&Line| {
            let at = its.iter().position(|x| std::ptr::eq(*x, *l));
            at.map_or(Value::Null, count)
        };
        Value::Array(lines.iter().map(place).collect())
    });
    out.insert("on_today", Value::Array(listed.into()));
    object(out)
}

/// The table's answers name lines and doses by their ids: the places they have here
fn by_place(theirs: &Value, its: &[&Value], logged: &[&Value]) -> Value {
    // a dose's place counts from 1, a line's from 0
    let place = |all: &[&Value], id: &Value, first: usize| {
        let at = all.iter().position(|x| alike(field(x, "id"), id));
        at.map_or(Value::Null, |i| count(i + first))
    };
    let mut out = theirs.clone();
    if let Value::Object(out) = &mut out {
        let got = items(field(theirs, "got"))
            .iter()
            .map(|id| place(logged, id, 1));
        out.insert("got", Value::Array(got.collect()));
        let other = items(field(theirs, "other"))
            .iter()
            .map(|id| place(logged, id, 1));
        out.insert("other", Value::Array(other.collect()));
        let listed = items(field(theirs, "on_today"))
            .iter()
            .map(|lines| Value::Array(items(lines).iter().map(|id| place(its, id, 0)).collect()));
        out.insert("on_today", Value::Array(listed.collect()));
    }
    out
}

#[test]
fn lines_match_python() -> Result<(), String> {
    let rows = table(AMOUNTS, "lines");
    assert!(rows.len() >= 120);
    for (line, args, theirs) in rows {
        let today = text(at(&args, 0));
        let world = dated(today, *at(&args, 1) == Value::Bool(true))?;
        let meds = medications(at(&args, 2), at(&args, 3), at(&args, 4), &world)?;
        let listed = items(at(&args, 5));
        let read = lines_of(listed);
        let typed = typed(at(&args, 7), &world)?;
        let days = days(at(&args, 6));
        let now = DateTime::parse(text(at(&args, 8))).ok_or("no time")?;
        assert_eq!(meds.len(), items(&theirs).len(), "line {line}");
        for (med, theirs) in meds.iter().zip(items(&theirs)) {
            let its: Vec<&Line> = read
                .iter()
                .filter(|l| l.med.as_deref() == Some(med.key.as_str()))
                .collect();
            let held: Vec<&Value> = listed
                .iter()
                .filter(|l| text(field(l, "med")) == med.key)
                .collect();
            let mine: Vec<_> = typed.iter().filter(|d| text(&d.med) == med.key).collect();
            let logged: Vec<Entry> = mine.iter().map(|&d| Entry::from(d)).collect();
            let ids: Vec<Value> = mine.iter().map(|d| object(d.write())).collect();
            let ids: Vec<&Value> = ids.iter().collect();
            let got = one(med, &its, &logged, &days, &now, today);
            let theirs = by_place(theirs, &held, &ids);
            for key in [
                "key",
                "scheduled",
                "log",
                "counts",
                "got",
                "other",
                "ends",
                "stopped_on",
                "begins",
                "on_today",
            ] {
                assert!(
                    alike(field(&got, key), field(&theirs, key)),
                    "line {line}: {key}"
                );
            }
        }
    }
    Ok(())
}

#[test]
fn amounts_match_python() -> Result<(), String> {
    for (line, args, theirs) in table(AMOUNTS, "number") {
        let n = match at(&args, 0) {
            Value::Float(n) => *n,
            other => return Err(format!("line {line}: {}", dumps(other))),
        };
        assert_eq!(number(n), text(&theirs), "line {line}");
    }
    for (line, args, theirs) in table(AMOUNTS, "said") {
        assert_eq!(said(at(&args, 0)), text(&theirs), "line {line}");
    }
    Ok(())
}

#[test]
fn a_phones_doses_match_python() -> Result<(), String> {
    for (line, args, theirs) in table(AMOUNTS, "phone") {
        let there = match at(&args, 1) {
            Value::Str(name) => Some(zone(name)?),
            _ => None,
        };
        let got = phone_doses(at(&args, 0), there.as_ref());
        let got = Value::Array(got.iter().map(|d| object(d.write())).collect());
        assert!(alike(&got, &theirs), "line {line}");
    }
    let rows = table(AMOUNTS, "named");
    assert!(rows.len() > 150);
    for (line, args, theirs) in rows {
        let world = dated(text(at(&args, 0)), *at(&args, 1) == Value::Bool(true))?;
        let meds = medications(at(&args, 2), at(&args, 3), at(&args, 4), &world)?;
        let mut named = PhoneMed::new(&meds, world.today);
        for (asked, theirs) in items(at(&args, 5)).iter().zip(items(&theirs)) {
            let (name, day) = (text(at(asked, 0)), at(asked, 1));
            let day = match day {
                Value::Str(day) => Some(day.as_str()),
                _ => None,
            };
            assert_eq!(
                named.key(name, day),
                text(at(theirs, 0)),
                "line {line}: key"
            );
            let of: Vec<Value> = meds
                .iter()
                .map(|m| count(usize::from(told(m, name))))
                .collect();
            assert!(alike(&Value::Array(of), at(theirs, 1)), "line {line}: told");
        }
    }
    Ok(())
}

#[test]
fn doses_across_midnight_are_counted_as_python_counts_them() -> Result<(), String> {
    let rows = table(AMOUNTS, "counts");
    assert!(rows.len() >= 2);
    for (line, args, theirs) in rows {
        let read = lines_of(items(at(&args, 0)));
        let entry = |d: &Value| Entry {
            t: text(field(d, "t")).to_owned(),
            slot: None,
            asneeded: false,
            status: field(d, "status").clone(),
            amount: Value::Null,
            unit: Value::Null,
        };
        let logged: Vec<Entry> = items(at(&args, 2)).iter().map(entry).collect();
        let now = DateTime::parse(text(at(&args, 3))).ok_or("no time")?;
        let n = schedule_counts(
            &read,
            &logged,
            &days(at(&args, 1)),
            &now,
            &Course::default(),
        );
        assert!(alike(&object(n.write()), &theirs), "line {line}");
    }
    Ok(())
}

#[test]
fn every_day_since_the_first_is_counted() -> Result<(), String> {
    let times: Vec<String> = (0..24).map(|h| format!(r#""{h:02}:00""#)).collect();
    let line = format!(
        r#"{{"id":1,"med":"made","times":[{}],"days":["mo","tu","we","th","fr","sa","su"],"from":"0001-01-01"}}"#,
        times.join(",")
    );
    let read = lines_of(&vec![parsed(&line)?; 20]);
    let today = Date::parse("2026-11-15").ok_or("no day")?;
    let days: Vec<Date> = (1..=today.ordinal())
        .filter_map(Date::from_ordinal)
        .collect();
    let dose = Entry {
        t: "2000-01-01T00:00".to_owned(),
        slot: None,
        asneeded: false,
        status: string("taken"),
        amount: Value::Null,
        unit: Value::Null,
    };
    let now = DateTime::parse("2026-11-15T12:00").ok_or("no time")?;
    let n = schedule_counts(&read, &[dose], &days, &now, &Course::default());
    // all of each day before today, and today's up to noon
    let before = usize::try_from(today.ordinal() - 1).map_err(|e| e.to_string())?;
    assert_eq!(n.scheduled, before * 480 + 13 * 20);
    assert_eq!((n.taken, n.other), (1, 0));
    Ok(())
}

#[test]
fn a_phones_amount_past_any_number_is_none() -> Result<(), String> {
    let big = format!("1{}", "0".repeat(400));
    let watch = parsed(&format!(
        r#"{{"med_doses":[["2026-11-01T08:00:00","Examplol","taken",{big},"mg"],["2026-11-01T08:00:00","Examplol","taken",1e400,"mg"]]}}"#
    ))?;
    let got = phone_doses(&watch, None);
    let said: Vec<&str> = got.iter().map(|d| d.dose.as_str()).collect();
    assert_eq!(said, ["", "Infinity mg"]);
    assert_eq!(got.first().map(|d| &d.amount), Some(&Value::Null));
    Ok(())
}

#[test]
fn both_editions() -> Result<(), String> {
    // a line no form would save is listed by a server and passed over by a phone, and neither gives a dose of it
    let server = lines_of(&lines(Edition::Server)?);
    let phone = lines_of(&lines(Edition::Phone)?);
    assert_eq!((server.len(), phone.len()), (BODIES.len(), PHONE.len()));
    // the table's profiles are of both
    for name in ["lines", "named"] {
        let of = |phone| {
            let rows = table(AMOUNTS, name);
            rows.iter()
                .filter(|(_, args, _)| *at(args, 1) == Value::Bool(phone))
                .count()
        };
        assert!(of(true) > 10 && of(false) > 100, "{name}");
    }
    Ok(())
}

/// The case's stored lines as listed, its recorded "listing" and what is put in its place
#[test]
fn listing_as_recorded() -> Result<(), String> {
    let mut compared = 0;
    for case in cases("reminders").map_err(|e| e.to_string())? {
        let Some((rows, _)) = held(&case)? else {
            continue;
        };
        let got = listing(
            &rows.med_reminders,
            &|id| rev(Table("med_reminders"), id),
            case.edition(),
        )
        .map_err(|e| format!("{}: {e}", case.id))?;
        let mut theirs = case.value("reminders")?;
        if let Value::Object(theirs) = &mut theirs {
            theirs.insert("listing", Value::Array(got));
        }
        same("reminders", &case, &theirs)?;
        compared += 1;
    }
    assert!(compared > 10, "{compared}");
    Ok(())
}

#[test]
fn matching_at_the_edges_matches_python() {
    let rows = table(AMOUNTS, "match");
    assert!(rows.len() >= 250);
    for (line, args, theirs) in rows {
        let sched: Vec<&str> = items(at(&args, 0)).iter().map(text).collect();
        let doses: Vec<Entry> = items(at(&args, 1))
            .iter()
            .map(|d| Entry {
                t: text(field(d, "t")).to_owned(),
                slot: match field(d, "slot") {
                    Value::Str(slot) => Some(slot.clone()),
                    _ => None,
                },
                asneeded: *field(d, "asneeded") == Value::Bool(true),
                status: Value::Null,
                amount: Value::Null,
                unit: Value::Null,
            })
            .collect();
        let (got, other) = matched(&sched, &doses);
        let place = |p: Option<usize>| p.map_or(Value::Null, count);
        let got = Value::Array(got.into_iter().map(place).collect());
        let other = Value::Array(other.into_iter().map(count).collect());
        assert!(alike(&got, at(&theirs, 0)), "line {line}: matched");
        assert!(alike(&other, at(&theirs, 1)), "line {line}: others");
    }
}

#[test]
fn stops_match_python() -> Result<(), String> {
    let rows = table(AMOUNTS, "stopped");
    assert!(rows.len() >= 500);
    for (line, args, theirs) in rows {
        let read = Line::of(at(&args, 0)).ok_or("no line")?;
        let course = at(&args, 1);
        let said = |v: &Value, key: &str| match field(v, key) {
            Value::Str(s) => Some(s.clone()),
            _ => None,
        };
        let ended_by: Vec<Stop> = items(field(course, "ended_by"))
            .iter()
            .map(|s| Stop {
                day: text(field(s, "day")).to_owned(),
                record: text(field(s, "record")).to_owned(),
                strength: text(field(s, "strength")).to_owned(),
                end: said(s, "end"),
                dated: *field(s, "dated") == Value::Bool(true),
            })
            .collect();
        let (stop, start, ended) = (
            said(course, "stop"),
            said(course, "start"),
            said(course, "ended"),
        );
        let course = Course {
            stop: stop.as_deref(),
            gaps: &[],
            start: start.as_deref(),
            ended: ended.as_deref(),
            ended_by: &ended_by,
        };
        let got = Value::Array(vec![
            maybe(stopped_on(&read, &course)),
            stop_said(ends(&read, &course)),
            maybe(begins(&read, course.start)),
        ]);
        assert!(alike(&got, &theirs), "line {line}");
    }
    Ok(())
}

#[test]
fn todays_lines_match_python() {
    let rows = table(AMOUNTS, "today");
    assert!(rows.len() >= 150);
    for (line, args, theirs) in rows {
        let m = at(&args, 0);
        let mut med = Med::default();
        med.stop = match field(m, "stop") {
            Value::Str(s) => Some(s.clone()),
            _ => None,
        };
        med.held = *field(m, "held") == Value::Bool(true);
        let row = |key: &str| match field(m, key) {
            Value::Object(row) => Some(row.clone()),
            _ => None,
        };
        (med.own, med.change) = (row("own"), row("change"));
        let mut span = Span::default();
        if *field(m, "unlisted") == Value::Bool(true) {
            "Last on a visit's list 2026-01-01".clone_into(&mut span.status);
        }
        med.spans.push(span);
        let its = lines_of(items(at(&args, 1)));
        let listed = on_today(
            &med,
            &its,
            *at(&args, 2) == Value::Bool(true),
            text(at(&args, 3)),
        );
        let place = |l: &&Line| {
            let at = its.iter().position(|x| std::ptr::eq(x, *l));
            at.map_or(Value::Null, count)
        };
        let got = Value::Array(listed.iter().map(place).collect());
        assert!(alike(&got, &theirs), "line {line}");
    }
}
