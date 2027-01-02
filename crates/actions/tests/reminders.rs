//! A medication's schedule and supply, on what 0.4.2 recorded and where nothing was

mod common;

use std::cell::Cell as Flag;
use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::Arc;

use actions::meds::reminders::{self, Amount, LeftOut, Line, Saved, Switch};
use actions::meds::supply::{self, Count};
use actions::{ActionError, By, Call, Denied, Desk, Done, Kind};
use pycompat::date::DateTime;
use pycompat::json::{Int, Object, Options, Style, Value};
use pycompat::zone::Zone;
use records::{Edition, Table};
use store::raw::{self, Cell, Change};
use store::rows::entries::{med_reminders, med_supply};
use store::rows::install::settings as rows_of;
use store::rows::{ProfileId, UserId};
use store::sealed::Kept;
use store::tx::Read;

use common::Made;
use common::acts::meds::{area, line, numbers};
use common::desk::{open, scratch, server};
use common::held;
use common::helper::Refusing;
use common::replay::{Area, replay};
use common::rows::{lines, read, write};

const P: ProfileId = ProfileId(1);
const OWNER: UserId = UserId(1);
const EDITOR: UserId = UserId(2);
const STALE: &str =
    "Someone changed this since you opened it: load it again to see their change, then make yours.";

fn recorded() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("../../tests/fixtures/recorded/acts/meds")
}

fn json(said: &str) -> Made<Value> {
    let options = Options {
        max_depth: 32,
        keep_decimals: false,
    };
    let read = pycompat::json::read(said, &options).map_err(|e| format!("{said}: {e:?}"))?;
    Ok(read.value)
}

fn object(said: &str) -> Made<Object> {
    match json(said)? {
        Value::Object(map) => Ok(map),
        _ => Err("an object".into()),
    }
}

fn written(value: &Value) -> String {
    let style = Style {
        ascii: true,
        sort_keys: false,
        compact: true,
    };
    pycompat::json::write(value, style)
}

/// A value of an answer as its JSON
fn of(value: &Value, key: &str) -> String {
    match value {
        Value::Object(map) => map.get(key).map_or_else(|| "-".to_owned(), written),
        _ => "-".to_owned(),
    }
}

// ------------------------------------------------------------ as recorded

#[test]
fn schedules_as_recorded() -> Made<()> {
    let ran = replay(&area(), &recorded(), Edition::Server, "meds-recorded")?;
    assert!(ran.asked > 50, "{ran:?}");
    Ok(())
}

/// The counts of a supply and its numbers alone, with what each is answered
#[test]
fn supply_counts_as_recorded() -> Made<()> {
    let folder = scratch("meds-supply-alone")?;
    fs::create_dir_all(folder.join("acts/supply"))?;
    for file in ["acts.json", "case.json", "rows.json"] {
        let file = format!("acts/supply/{file}");
        fs::copy(recorded().join(&file), folder.join(&file))?;
    }
    fs::write(
        folder.join("made.json"),
        r#"{"cases": {"acts/supply": ["rows", "acts"]}}"#,
    )?;
    let whole = area();
    let supplies = whole
        .does
        .iter()
        .filter(|(name, _)| name.contains("supply") && !name.starts_with("GET"));
    let does: Vec<_> = supplies.copied().collect();
    assert_eq!(does.len(), 3);
    let alone = Area {
        does: &does,
        not_yet: &[("do 15 counts of October", "a row written as it is")],
        ..Area::new(|| Arc::new(Refusing))
    };
    let ran = replay(&alone, &folder, Edition::Server, "meds-supply-alone-run")?;
    assert_eq!((ran.asked, ran.carried), (43, 1));
    Ok(())
}

// ------------------------------------------------------------ a profile with two medications

struct When {
    zone: Zone,
    now: DateTime,
}

fn at(instant: &str) -> Made<When> {
    Ok(When {
        zone: Zone::utc(),
        now: DateTime::parse(instant).ok_or("an instant")?,
    })
}

fn open_session(_: &Read<'_>) -> Result<(), ActionError> {
    Ok(())
}

impl When {
    fn by(&self, user: UserId) -> Call<'_> {
        Call {
            by: By::Person {
                user,
                name: if user == OWNER { "recorder" } else { "editor" },
                session: None,
                ip: None,
            },
            still: &open_session,
            now: self.now,
            zone: &self.zone,
        }
    }
}

/// The recorded cases' profile: Fictionol and Madeupine, both taken since September, and an owner, an editor and a
/// viewer
fn made(test: &str, edition: Edition) -> Made<Desk> {
    let d = open(test, edition, false)?;
    fill(&d)?;
    Ok(d)
}

fn fill(d: &Desk) -> Made<()> {
    let rows = fs::read_to_string(recorded().join("acts/reminders/rows.json"))?;
    let rows = held::plain(json(&rows)?);
    let Value::Object(rows) = &rows else {
        return Err("rows".into());
    };
    let mut tables: BTreeMap<&str, Vec<Value>> = BTreeMap::new();
    for (table, list) in rows {
        if let Value::Array(list) = list
            && !list.is_empty()
        {
            tables.insert(table.as_str(), list.clone());
        }
    }
    let users = tables.remove("users").ok_or("users")?;
    let users: Vec<Value> = users
        .into_iter()
        .map(|mut user| {
            if let Value::Object(user) = &mut user {
                user.insert("pw_hash", Value::Str("made-up".to_owned()));
            }
            user
        })
        .collect();
    held::insert(d, &[("users", &users)])?;
    for first in ["profiles", "imports"] {
        let list = tables.remove(first).ok_or("rows")?;
        held::insert(d, &[(first, &list)])?;
    }
    let rest: Vec<(&str, &[Value])> = tables.iter().map(|(t, l)| (*t, l.as_slice())).collect();
    held::insert(d, &rest)
}

/// Fictionol each day at 08:00, one tablet, since 1 November, on New York's clock
fn daily(more: &str) -> Made<Line> {
    let mut body = object(
        r#"{"med": "fictionol", "times": ["08:00"], "amounts": [{"amount": 1, "unit": "tablet"}],
            "days": ["mo", "tu", "we", "th", "fr", "sa", "su"], "start": "2026-11-01", "tz": "America/New_York"}"#,
    )?;
    for (key, value) in &object(more)? {
        body.insert(key.as_str().to_owned(), value.clone());
    }
    Ok(line(&body))
}

fn add(d: &Desk, when: &When, more: &str) -> Made<Saved> {
    Ok(reminders::add(d, &when.by(EDITOR), P, &daily(more)?)?.value)
}

/// The version of a line as the records list it
fn rev(d: &Desk, when: &When, id: i64) -> Made<String> {
    for x in reminders::list(d, &when.by(EDITOR), P)?.lines {
        if let Value::Object(x) = x
            && x.get("id") == Some(&Value::Int(Int::Small(id)))
            && let Some(Value::Str(rev)) = x.get("rev")
        {
            return Ok(rev.clone());
        }
    }
    Err("no such line".into())
}

fn change(d: &Desk, when: &When, id: i64, more: &str) -> Made<Saved> {
    let was = rev(d, when, id)?;
    let call = when.by(EDITOR);
    Ok(reminders::change(d, &call, P, id, &daily(more)?, Some(&was))?.value)
}

/// Each line's id, times, first and last day
fn spans(d: &Desk, when: &When) -> Made<Vec<String>> {
    let listed = reminders::list(d, &when.by(EDITOR), P)?.lines;
    let said = listed.iter().map(|x| {
        let of = |key| of(x, key).replace('"', "");
        format!(
            "{} {} {}..{}",
            of("id"),
            of("times"),
            of("from"),
            of("until")
        )
    });
    Ok(said.collect())
}

fn words<T>(done: Result<T, ActionError>) -> Made<(Kind, String)> {
    match done {
        Err(ActionError::Said(said)) => Ok((said.kind, said.words.into_owned())),
        Err(other) => Err(format!("{other:?}").into()),
        Ok(_) => Err("it was done".into()),
    }
}

/// What was done, by the activity lines, the oldest first
fn logged(d: &Desk) -> Made<Vec<String>> {
    let mut said: Vec<String> = lines(d, Some(P))?
        .iter()
        .map(|line| written(&Value::Object(line.detail.clone())))
        .collect();
    said.reverse();
    Ok(said)
}

// ------------------------------------------------------------ the days before a change

#[test]
fn a_change_keeps_the_days_before_it() -> Made<()> {
    let d = made("meds-days-before", Edition::Server)?;
    let when = at("2026-11-15T12:00:00+00:00")?;
    let id = add(&d, &when, "{}")?.id;
    let saved = change(&d, &when, id, r#"{"times": ["20:00"], "on": false}"#)?;
    assert_eq!(
        spans(&d, &when)?,
        [
            "1 [20:00] 2026-11-15..null",
            "2 [08:00] 2026-11-01..2026-11-14"
        ]
    );
    let [now, before] = saved.lines.as_slice() else {
        return Err("two lines".into());
    };
    assert_eq!((of(now, "id"), of(before, "id")), ("1".into(), "2".into()));
    // who made the line made the days before too, and Remind me counts at once for both
    for key in ["by", "at", "on", "med", "tz", "answered"] {
        assert_eq!(of(now, key), of(before, key), "{key}");
    }
    assert_eq!(of(before, "changed_by"), "\"editor\"");
    assert!(!saved.tomorrow && saved.removed.is_empty());
    // the records are those of now
    let records = d.records(&when.by(EDITOR), P)?.ok_or("records")?;
    let Some(Value::Array(listed)) = records.records().rest.get("reminders") else {
        return Err("lines".into());
    };
    assert_eq!(listed.len(), 2);
    // its times, amounts and days as they were: changed where it is
    let same = r#"{"times": ["20:00"], "until": "2026-12-31"}"#;
    change(&d, &when, id, same)?;
    assert_eq!(spans(&d, &when)?.len(), 2);
    assert_eq!(
        logged(&d)?,
        [
            r#"{"change":"reminder.add","times":1}"#,
            r#"{"change":"reminder.change","times":1}"#,
            r#"{"change":"reminder.change","times":1}"#
        ]
    );
    Ok(())
}

#[test]
fn six_kept_lines() -> Made<()> {
    let d = made("meds-six-kept", Edition::Server)?;
    let id = add(&d, &at("2026-11-01T13:00:00+00:00")?, "{}")?.id;
    for day in 2..=7 {
        let when = at(&format!("2026-11-0{day}T13:00:00+00:00"))?;
        let saved = change(&d, &when, id, &format!(r#"{{"times": ["0{day}:00"]}}"#))?;
        assert_eq!(saved.lines.len(), 2);
        assert!(saved.removed.is_empty());
    }
    let when = at("2026-11-07T14:00:00+00:00")?;
    let kept = [
        "2 [08:00] 2026-11-01..2026-11-01",
        "3 [02:00] 2026-11-02..2026-11-02",
        "4 [03:00] 2026-11-03..2026-11-03",
        "5 [04:00] 2026-11-04..2026-11-04",
        "6 [05:00] 2026-11-05..2026-11-05",
        "7 [06:00] 2026-11-06..2026-11-06",
    ];
    let mut all = vec!["1 [07:00] 2026-11-07..null"];
    all.extend(kept);
    assert_eq!(spans(&d, &when)?, all);
    // a From before them doesn't give those days twice
    change(
        &d,
        &when,
        id,
        r#"{"times": ["09:00"], "start": "2026-10-01"}"#,
    )?;
    assert_eq!(
        spans(&d, &when)?.first().map(String::as_str),
        Some("1 [09:00] 2026-11-07..null")
    );
    assert_eq!(
        spans(&d, &when)?.get(1..),
        Some(kept.map(String::from).as_slice())
    );
    // nor does one that ends among them
    let was = rev(&d, &when, id)?;
    let sent = daily(r#"{"times": ["09:00"], "until": "2026-11-06"}"#)?;
    let done = reminders::change(&d, &when.by(EDITOR), P, id, &sent, Some(&was));
    assert_eq!(
        words(done)?,
        (
            Kind::Wrong,
            "The days before this one starts keep the schedule they had, so its until date can't be before it \
             starts. To end it sooner, remove it."
                .to_owned()
        )
    );
    // another's line of the same moment, and another medication's, aren't its days before
    assert_eq!(spans(&d, &when)?.len(), 7);
    Ok(())
}

#[test]
fn a_line_of_another_s_zone() -> Made<()> {
    let d = made("meds-another-zone", Edition::Server)?;
    let set = |user, zone: &str| {
        write(&d, |w| {
            let set = rows_of::Set {
                key: "dates.timeZone",
                value: rows_of::Value::Plain(&format!("\"{zone}\"")),
                changed: 0,
                changed_by: None,
            };
            rows_of::set_user(w, user, &set)
        })
    };
    set(EDITOR, "America/New_York")?;
    set(OWNER, "Asia/Tokyo")?;
    // the evening of the 14th in New York, noon of the 15th in Tokyo
    let when = at("2026-11-15T03:00:00+00:00")?;
    let saved = add(&d, &when, r#"{"tz": null}"#)?;
    assert_eq!(of(&saved.line, "tz"), "\"America/New_York\"");
    // the owner changes it on its own clock: the 14th, there, is the first day of the new times
    let was = rev(&d, &when, saved.id)?;
    let sent = daily(r#"{"times": ["21:00"]}"#)?;
    let call = when.by(OWNER);
    reminders::change(&d, &call, P, saved.id, &sent, Some(&was))?;
    assert_eq!(
        spans(&d, &when)?,
        [
            "1 [21:00] 2026-11-14..null",
            "2 [08:00] 2026-11-01..2026-11-13"
        ]
    );
    // set again with no zone sent, it is on the owner's, where it is the 15th already
    let was = rev(&d, &when, saved.id)?;
    let sent = daily(r#"{"times": ["22:00"], "tz": ""}"#)?;
    reminders::change(&d, &call, P, saved.id, &sent, Some(&was))?;
    assert_eq!(
        spans(&d, &when)?,
        [
            "1 [22:00] 2026-11-15..null",
            "2 [08:00] 2026-11-01..2026-11-13",
            "3 [21:00] 2026-11-14..2026-11-14"
        ]
    );
    let listed = reminders::list(&d, &call, P)?.lines;
    let zones: Vec<String> = listed.iter().map(|x| of(x, "tz")).collect();
    let york = "\"America/New_York\"";
    assert_eq!(zones, ["\"Asia/Tokyo\"", york, york]);
    Ok(())
}

/// Lines made by one person in one second, as an export's are told apart by: only those that keep earlier days are
/// looked at
#[test]
fn lines_beside_one_another_keep_their_own_days() -> Made<()> {
    let d = made("meds-beside", Edition::Server)?;
    let when = at("2026-11-15T12:00:00+00:00")?;
    let id = add(&d, &when, r#"{"start": "2026-11-15"}"#)?.id;
    for more in [
        // goes on after the other starts; never changed since; another medication's
        r#"{"until": "2026-11-30"}"#,
        r#"{"until": "2026-11-10"}"#,
        r#"{"until": "2026-11-10", "med": "madeupine"}"#,
    ] {
        add(&d, &when, more)?;
    }
    let off = Switch {
        on: Some(false),
        paused: None,
    };
    for other in [2, 4] {
        reminders::switch(&d, &when.by(EDITOR), P, other, off)?;
    }
    change(&d, &when, id, r#"{"start": "2026-10-01"}"#)?;
    let beside = [
        "2 [08:00] 2026-11-01..2026-11-30",
        "3 [08:00] 2026-11-01..2026-11-10",
        "4 [08:00] 2026-11-01..2026-11-10",
    ];
    let mut all = vec!["1 [08:00] 2026-10-01..null"];
    all.extend(beside);
    assert_eq!(spans(&d, &when)?, all);
    // one that ends before it starts, as only damage leaves it, doesn't keep its own days before
    let mut body = body_of(&d, id)?;
    body.insert("from", Value::Str("2026-11-20".to_owned()));
    body.insert("until", Value::Str("2026-11-10".to_owned()));
    put_body(&d, id, Value::Object(body))?;
    change(&d, &when, id, r#"{"start": "2026-10-01"}"#)?;
    assert_eq!(spans(&d, &when)?, all);
    Ok(())
}

#[test]
fn a_line_put_on_another_medication_starts_anew() -> Made<()> {
    let d = made("meds-other-med", Edition::Server)?;
    let when = at("2026-11-15T12:00:00+00:00")?;
    let id = add(&d, &when, "{}")?.id;
    change(&d, &when, id, r#"{"times": ["20:00"]}"#)?;
    // the days before were the other medication's: a From before them is taken as it is given
    change(
        &d,
        &when,
        id,
        r#"{"times": ["21:00"], "start": "2026-10-01", "med": "madeupine"}"#,
    )?;
    assert_eq!(
        spans(&d, &when)?,
        [
            "1 [21:00] 2026-10-01..null",
            "2 [08:00] 2026-11-01..2026-11-14"
        ]
    );
    Ok(())
}

fn dose(d: &Desk, id: i64, t: &str, more: &str) -> Made<()> {
    let row = json(&format!(
        r#"{{"id": {id}, "profile_id": 1, "created_name": "editor", "created": 1794744000,
            "body": {{"med": "fictionol", "t": "{t}", "status": "taken", "tz": "America/New_York"{more}}}}}"#
    ))?;
    held::insert(d, &[("med_doses", &[row])])?;
    write(d, |w| w.bump(P))?;
    Ok(())
}

/// Whether a change made at noon of 15 November in New York counts from the next day
fn from_tomorrow(d: &Desk, id: i64, more: &str) -> Made<bool> {
    let when = at("2026-11-15T17:00:00+00:00")?;
    Ok(change(d, &when, id, more)?.tomorrow)
}

#[test]
fn only_a_dose_of_today_s_times_keeps_today() -> Made<()> {
    for (case, t, more, keeps) in [
        ("slot", "2026-11-15T08:00", r#", "slot": "23:30""#, true),
        ("another time", "2026-11-15T15:00", "", true),
        (
            "as needed",
            "2026-11-15T15:00",
            r#", "asneeded": true"#,
            false,
        ),
        // after midnight, for the evening before's
        ("last night", "2026-11-15T00:10", "", false),
        ("yesterday", "2026-11-14T15:00", "", false),
    ] {
        let d = made("meds-doses-of-today", Edition::Server)?;
        let when = at("2026-11-15T12:00:00+00:00")?;
        let id = add(&d, &when, r#"{"times": ["23:30"]}"#)?.id;
        dose(&d, 1, t, more)?;
        assert_eq!(
            from_tomorrow(&d, id, r#"{"times": ["20:00"]}"#)?,
            keeps,
            "{case}"
        );
        let starts = if keeps { "2026-11-16" } else { "2026-11-15" };
        let now = spans(&d, &when)?;
        let now = now.first().ok_or("a line")?;
        assert_eq!(*now, format!("1 [20:00] {starts}..null"), "{case}");
    }
    Ok(())
}

/// Asked for as needed until today, with today's dose logged: today stays as it was, and so does its Remind me
#[test]
fn a_line_that_ends_today_keeps_its_remind_me() -> Made<()> {
    let d = made("meds-ends-as-it-was", Edition::Server)?;
    let when = at("2026-11-15T17:00:00+00:00")?;
    let id = add(&d, &when, "{}")?.id;
    dose(&d, 1, "2026-11-15T08:00", "")?;
    let saved = change(
        &d,
        &when,
        id,
        r#"{"times": [], "amounts": null, "asneeded": true, "on": false, "until": "2026-11-15"}"#,
    )?;
    assert_eq!(
        (of(&saved.line, "times"), of(&saved.line, "on")),
        (r#"["08:00"]"#.to_owned(), "true".to_owned())
    );
    assert_eq!(spans(&d, &when)?, ["1 [08:00] 2026-11-01..2026-11-15"]);
    Ok(())
}

/// The recorded dose of a phone, 07:05 in New York: 02:05 of the next day on Kiritimati's clock
#[test]
fn a_phone_s_dose_is_read_on_the_line_s_clock() -> Made<()> {
    let d = made("meds-phone-dose", Edition::Server)?;
    let when = at("2026-11-15T12:30:00+00:00")?;
    let steps = json(&fs::read_to_string(
        recorded().join("acts/today/acts.json"),
    )?)?;
    let Value::Array(steps) = steps else {
        return Err("steps".into());
    };
    let phone = steps
        .iter()
        .find(|s| of(s, "do").contains("the phone sends a dose"));
    let Some(Value::Object(phone)) = phone else {
        return Err("the phone's step".into());
    };
    let Some(Value::Array(files)) = phone.get("files") else {
        return Err("the phone's file".into());
    };
    let files: Vec<Value> = files.iter().map(|file| held::plain(file.clone())).collect();
    let rows = held::plain(phone.get("rows").cloned().ok_or("rows")?);
    let line = r#"{"times": ["02:00"], "tz": "Pacific/Kiritimati"}"#;
    let id = add(&d, &when, line)?.id;
    assert!(held::carry(&d, &rows, &files)?);
    let saved = change(
        &d,
        &when,
        id,
        r#"{"times": ["18:00"], "tz": "Pacific/Kiritimati"}"#,
    )?;
    assert!(saved.tomorrow);
    assert_eq!(
        spans(&d, &when)?,
        [
            "1 [18:00] 2026-11-17..null",
            "2 [02:00] 2026-11-01..2026-11-16"
        ]
    );
    Ok(())
}

// ------------------------------------------------------------ limits and switches

#[test]
fn twenty_four_times_and_one_more() -> Made<()> {
    let d = made("meds-times", Edition::Server)?;
    let when = at("2026-11-15T12:00:00+00:00")?;
    let times = |n: usize| {
        let times: Vec<String> = (0..n).map(|i| format!("\"{:02}:30\"", i % 24)).collect();
        format!(r#"{{"times": [{}], "amounts": null}}"#, times.join(", "))
    };
    let id = add(&d, &when, &times(24))?.id;
    assert!(
        spans(&d, &when)?
            .first()
            .is_some_and(|x| x.contains("23:30"))
    );
    let more = daily(&times(25))?;
    let refused = (Kind::Wrong, "At most 24 times a day.".to_owned());
    assert_eq!(
        words(reminders::add(&d, &when.by(EDITOR), P, &more))?,
        refused
    );
    let was = rev(&d, &when, id)?;
    let done = reminders::change(&d, &when.by(EDITOR), P, id, &more, Some(&was));
    assert_eq!(words(done)?, refused);
    assert_eq!(spans(&d, &when)?.len(), 1);
    assert_eq!(rev(&d, &when, id)?, was);
    Ok(())
}

#[test]
fn paused_and_off_are_two_things() -> Made<()> {
    let d = made("meds-paused-off", Edition::Server)?;
    let when = at("2026-11-15T12:00:00+00:00")?;
    let id = add(&d, &when, "{}")?.id;
    let state = |saved: &Saved| (of(&saved.line, "on"), of(&saved.line, "paused"));
    let switch = |on, paused| -> Made<(String, String)> {
        let was = rev(&d, &when, id)?;
        let switch = Switch { on, paused };
        let done = reminders::switch(&d, &when.by(EDITOR), P, id, switch)?;
        assert_ne!(rev(&d, &when, id)?, was);
        let listed = done.value.lines.first().ok_or("a line")?;
        let now = state(&done.value);
        assert_eq!((of(listed, "on"), of(listed, "paused")), now);
        Ok(now)
    };
    let (yes, no) = (|| "true".to_owned(), || "false".to_owned());
    assert_eq!(switch(Some(false), None)?, (no(), no()));
    assert_eq!(switch(None, Some(true))?, (no(), yes()));
    assert_eq!(switch(Some(true), None)?, (yes(), yes()));
    assert_eq!(switch(None, Some(false))?, (yes(), no()));
    assert_eq!(switch(Some(false), Some(true))?, (no(), yes()));
    assert_eq!(
        logged(&d)?.get(1..),
        Some(
            ["off", "pause", "on", "resume", "off", "pause"]
                .map(|change| format!(r#"{{"change":"reminder.{change}"}}"#))
                .as_slice()
        )
    );
    // neither: nothing is written
    let was = rev(&d, &when, id)?;
    let done = reminders::switch(&d, &when.by(EDITOR), P, id, Switch::default());
    assert_eq!(words(done)?, (Kind::Wrong, "Say on or paused.".to_owned()));
    assert_eq!(rev(&d, &when, id)?, was);
    // a paused line counts no days: it is changed where it is, and stays paused
    let saved = change(&d, &when, id, r#"{"times": ["20:00"]}"#)?;
    assert_eq!(state(&saved), (yes(), yes()));
    assert_eq!(spans(&d, &when)?, ["1 [20:00] 2026-11-01..null"]);
    Ok(())
}

/// Another strength of Fictionol, stopped on `day` by a record that came after the line was set
fn a_listing_stops(d: &Desk, day: &str) -> Made<()> {
    let import = json(
        r#"{"id": 2, "profile_id": 1, "at": 1794744000, "origin": "upload", "format": "sanguity-data", "meta": {}}"#,
    )?;
    let event = json(&format!(
        r#"{{"id": 3, "profile_id": 1, "import_id": 2, "key_hash": "",
            "body": {{"t": "{day}T09:00:00", "k": "med", "title": "Fictionol 20 mg tablet"}},
            "detail": {{"type": "med", "instructions": "One at night", "status": "Stopped"}}}}"#
    ))?;
    held::insert(d, &[("imports", &[import]), ("events", &[event])])?;
    write(d, |w| w.bump(P))?;
    Ok(())
}

fn body_of(d: &Desk, id: i64) -> Made<Object> {
    let body = read(d, |r| {
        let row = med_reminders::get(r, P, id)?;
        Ok(row.and_then(|row| r.open(&row.entry.body).ok())) // weakened: none fails below
    })?;
    match body {
        Some(Kept(Value::Object(body))) => Ok(body),
        _ => Err("a line".into()),
    }
}

fn put_body(d: &Desk, id: i64, body: Value) -> Made<()> {
    write(d, |w| {
        let change = med_reminders::Change::Body(&Kept(body));
        med_reminders::update(w, P, id, &[change])?;
        w.bump(P)
    })?;
    Ok(())
}

#[test]
fn a_line_turned_on_for_the_fifty_first_time() -> Made<()> {
    let d = made("meds-resumed", Edition::Server)?;
    let when = at("2026-11-15T12:00:00+00:00")?;
    let id = add(&d, &when, r#"{"start": "2026-10-01"}"#)?.id;
    a_listing_stops(&d, "2026-10-20")?;
    // turned on, or resumed
    let on = Switch {
        on: Some(true),
        paused: None,
    };
    let resume = Switch {
        on: None,
        paused: Some(false),
    };
    let times = |body: &Object| match body.get("resumed") {
        Some(Value::Array(times)) => times.iter().map(written).collect(),
        _ => Vec::new(),
    };
    for (had, first, runs) in [(49, "0001", on), (50, "0002", resume)] {
        let mut body = body_of(&d, id)?;
        let pairs: Vec<String> = (1..=had)
            .map(|n| format!(r#"["{n:04}-01-01", "{n:04}-01-02"]"#))
            .collect();
        body.insert("resumed", json(&format!("[{}]", pairs.join(",")))?);
        // it kept what the records said before the stop, so it has ended
        body.insert(
            "answered",
            json(
                r#"{"latest": "2026-09-01", "taken": [{"strength": "10mg", "stopped": null, "end": null}]}"#,
            )?,
        );
        put_body(&d, id, Value::Object(body))?;
        reminders::switch(&d, &when.by(EDITOR), P, id, runs)?;
        let now: Vec<String> = times(&body_of(&d, id)?);
        assert_eq!(now.len(), 50);
        assert!(now.first().is_some_and(|pair| pair.contains(first)));
        assert_eq!(
            now.last().map(String::as_str),
            Some(r#"["2026-10-20","2026-11-15"]"#)
        );
        // it runs now: turned on once more, it notes nothing
        reminders::switch(&d, &when.by(EDITOR), P, id, on)?;
        assert_eq!(times(&body_of(&d, id)?), now);
    }
    // turned off or paused, it keeps what it kept
    let kept = body_of(&d, id)?;
    a_listing_stops_again(&d)?;
    for switch in [
        Switch {
            on: Some(false),
            paused: None,
        },
        Switch {
            on: None,
            paused: Some(true),
        },
    ] {
        reminders::switch(&d, &when.by(EDITOR), P, id, switch)?;
        assert!(body_of(&d, id)? == kept);
    }
    Ok(())
}

/// The same strength said again to have stopped, later
fn a_listing_stops_again(d: &Desk) -> Made<()> {
    let event = json(
        r#"{"id": 4, "profile_id": 1, "import_id": 2, "key_hash": "",
            "body": {"t": "2026-11-10T09:00:00", "k": "med", "title": "Fictionol 20 mg tablet"},
            "detail": {"type": "med", "instructions": "One at night", "status": "Stopped"}}"#,
    )?;
    held::insert(d, &[("events", &[event])])?;
    write(d, |w| w.bump(P))?;
    Ok(())
}

#[test]
fn a_line_that_ends_today_isn_t_noted_as_ended() -> Made<()> {
    let d = made("meds-ends-today", Edition::Server)?;
    let when = at("2026-11-15T12:00:00+00:00")?;
    let id = add(&d, &when, "{}")?.id;
    a_listing_stops(&d, "2026-11-15")?;
    let on = Switch {
        on: Some(true),
        paused: None,
    };
    reminders::switch(&d, &when.by(EDITOR), P, id, on)?;
    let body = body_of(&d, id)?;
    assert!(!body.contains_key("resumed"));
    // it keeps what the records say now
    assert!(
        body.get("answered")
            .map(written)
            .is_some_and(|a| a.contains("\"latest\":\"2026-11-15\""))
    );
    Ok(())
}

/// A strength taken until the 16th, which the person's day is already
#[test]
fn what_is_taken_is_of_the_person_s_day() -> Made<()> {
    let d = made("meds-person-s-day", Edition::Server)?;
    let when = at("2026-11-15T12:00:00+00:00")?;
    write(&d, |w| {
        let set = rows_of::Set {
            key: "dates.timeZone",
            value: rows_of::Value::Plain("\"Pacific/Kiritimati\""),
            changed: 0,
            changed_by: None,
        };
        rows_of::set_user(w, EDITOR, &set)
    })?;
    let event = json(
        r#"{"id": 3, "profile_id": 1, "import_id": 1, "key_hash": "",
            "body": {"t": "2026-10-20T09:00:00", "k": "med", "title": "Fictionol 20 mg tablet"},
            "detail": {"type": "med", "instructions": "One at night", "status": "Active", "end": "2026-11-16"}}"#,
    )?;
    held::insert(&d, &[("events", &[event])])?;
    write(&d, |w| w.bump(P))?;
    let taken = |id| -> Made<bool> {
        let body = body_of(&d, id)?;
        Ok(body
            .get("answered")
            .map(written)
            .is_some_and(|a| a.contains("20mg")))
    };
    // a new line is set on the server's day
    let id = add(&d, &when, "{}")?.id;
    let on = Switch {
        on: Some(true),
        paused: None,
    };
    let before = taken(id)?;
    reminders::switch(&d, &when.by(EDITOR), P, id, on)?;
    assert_eq!((before, taken(id)?), (true, false));
    // and a supply is counted for it
    let listed = supply::list(&d, &when.by(EDITOR), P)?;
    assert_eq!(listed.today.isoformat(), "2026-11-16");
    Ok(())
}

// ------------------------------------------------------------ what can't be read

/// A table's rows as they are stored, sealed
fn stored(d: &Desk, table: &str) -> Made<Vec<raw::Cells>> {
    let tables = raw::read(d.store())?;
    let found = tables.into_iter().find(|(name, _)| name == table);
    Ok(found.ok_or("a table")?.1)
}

fn damage(d: &Desk, table: &str, id: i64) -> Made<()> {
    raw::change(
        d.store(),
        &[Change::Update {
            table: table.to_owned(),
            key: vec![("id".to_owned(), Cell::Int(id))],
            cells: vec![("body".to_owned(), Cell::Text("made-up damage".to_owned()))],
        }],
    )?;
    write(d, |w| w.bump(P))?;
    Ok(())
}

fn unreadable<T>(done: Result<T, ActionError>) -> bool {
    matches!(done, Err(ActionError::Unreadable))
}

#[test]
fn a_line_that_can_t_be_read_doesn_t_silence_the_others() -> Made<()> {
    for edition in [Edition::Server, Edition::Phone] {
        let d = made("meds-damaged", edition)?;
        let when = at("2026-11-15T12:00:00+00:00")?;
        let call = when.by(EDITOR);
        let (one, two) = (add(&d, &when, "{}")?.id, add(&d, &when, "{}")?.id);
        damage(&d, "med_reminders", two)?;
        let left = [LeftOut {
            id: Some(two),
            med: None,
        }];
        let listed = reminders::list(&d, &call, P)?;
        assert_eq!(
            (listed.lines.len(), listed.left_out.as_slice()),
            (1, &left[..])
        );
        // the other is changed, and a new one set
        let saved = change(&d, &when, one, r#"{"times": ["20:00"]}"#)?;
        assert_eq!(
            (saved.lines.len(), saved.left_out.as_slice()),
            (2, &left[..])
        );
        add(&d, &when, "{}")?;
        supply::set(
            &d,
            &call,
            P,
            &numbers(&object(r#"{"med": "fictionol", "lead": 9}"#)?),
            Some(""),
        )?;
        let standing = supply::standing(&d, &call, P, "fictionol")?;
        assert_eq!(of(&standing.estimate, "lead"), "9");
        // it is never written over
        let before = stored(&d, "med_reminders")?;
        let sent = daily("{}")?;
        for was in [None, Some(""), Some("0123456789abcdef0123")] {
            assert!(unreadable(reminders::change(&d, &call, P, two, &sent, was)));
        }
        for on in [true, false] {
            let switch = Switch {
                on: Some(on),
                paused: Some(!on),
            };
            assert!(unreadable(reminders::switch(&d, &call, P, two, switch)));
        }
        assert!(stored(&d, "med_reminders")? == before);
        // a phone removes it, as it may be there to be removed for that
        let removed = reminders::remove(&d, &call, P, two);
        match edition {
            Edition::Server => assert!(unreadable(removed)),
            Edition::Phone => {
                removed?;
                assert!(reminders::list(&d, &call, P)?.left_out.is_empty());
            }
        }
    }
    Ok(())
}

/// A column beside the body that holds another kind: not even which row it is is told
#[test]
fn a_row_of_another_shape_is_left_out() -> Made<()> {
    let d = made("meds-odd-column", Edition::Server)?;
    let when = at("2026-11-15T12:00:00+00:00")?;
    let call = when.by(EDITOR);
    let (one, two) = (add(&d, &when, "{}")?.id, add(&d, &when, "{}")?.id);
    count(&d, &when, "2026-11-10", 12.0)?;
    for (table, column, id) in [
        ("med_reminders", "remind", two),
        ("med_supply", "created", 1),
    ] {
        raw::change(
            d.store(),
            &[Change::Update {
                table: table.to_owned(),
                key: vec![("id".to_owned(), Cell::Int(id))],
                cells: vec![(column.to_owned(), Cell::Text("made up".to_owned()))],
            }],
        )?;
    }
    let none = [LeftOut {
        id: None,
        med: None,
    }];
    let listed = reminders::list(&d, &call, P)?;
    assert_eq!(
        (listed.lines.len(), listed.left_out.as_slice()),
        (1, &none[..])
    );
    assert_eq!(supply::list(&d, &call, P)?.unread.supply, none);
    change(&d, &when, one, r#"{"times": ["20:00"]}"#)?;
    let sent = daily("{}")?;
    assert!(unreadable(reminders::change(
        &d, &call, P, two, &sent, None
    )));
    assert!(unreadable(reminders::remove(&d, &call, P, two)));
    let none_yet = count(&d, &when, "2026-11-11", 11.0);
    assert!(unreadable(none_yet));
    Ok(())
}

#[test]
fn times_that_are_no_list() -> Made<()> {
    for edition in [Edition::Server, Edition::Phone] {
        let d = made("meds-no-list", edition)?;
        let when = at("2026-11-15T12:00:00+00:00")?;
        let call = when.by(EDITOR);
        let id = add(&d, &when, "{}")?.id;
        let mut body = body_of(&d, id)?;
        body.insert("times", Value::Str("08:00".to_owned()));
        put_body(&d, id, Value::Object(body.clone()))?;
        let listed = reminders::list(&d, &call, P)?;
        let times: Vec<String> = listed.lines.iter().map(|x| of(x, "times")).collect();
        let left = [LeftOut {
            id: Some(id),
            med: Some("fictionol".to_owned()),
        }];
        match edition {
            Edition::Server => {
                assert_eq!(times, ["[]"]);
                assert_eq!(listed.left_out, left);
                // it is paused as it is, and its times are neither changed nor lost
                let pause = Switch {
                    on: None,
                    paused: Some(true),
                };
                reminders::switch(&d, &call, P, id, pause)?;
            }
            Edition::Phone => {
                assert!(times.is_empty());
                assert_eq!(listed.left_out, left);
            }
        }
        let was = reminders::list(&d, &call, P)?;
        let was = was.lines.first().map(|x| of(x, "rev").replace('"', ""));
        let sent = daily(r#"{"times": ["20:00"]}"#)?;
        let done = reminders::change(&d, &call, P, id, &sent, was.as_deref());
        assert!(unreadable(done));
        let resume = Switch {
            on: Some(true),
            paused: Some(false),
        };
        assert!(unreadable(reminders::switch(&d, &call, P, id, resume)));
        assert!(body_of(&d, id)? == body);
    }
    Ok(())
}

#[test]
fn nothing_is_written_over_a_line_that_is_partly_read() -> Made<()> {
    let d = made("meds-partly", Edition::Server)?;
    let when = at("2026-11-15T12:00:00+00:00")?;
    let id = add(&d, &when, "{}")?.id;
    let whole = body_of(&d, id)?;
    for (key, value) in [
        ("times", "[8]"),
        ("times", r#"["8 o'clock"]"#),
        ("times", "[]"),
        ("asneeded", "true"),
        ("amounts", "5"),
        ("amounts", "[5]"),
        ("amounts", "[null, null]"),
        ("asneeded", "0"),
        ("days", r#""mo""#),
        ("days", "[1]"),
        ("from", "20261101"),
        ("from", r#""soon""#),
        ("until", "5"),
        ("until", r#""later""#),
        ("tz", "5"),
        ("dose", "[5]"),
        ("amounts", r#"[{"amount": "two", "unit": "tablet"}]"#),
        ("days", r#"["xx"]"#),
        ("dose", r#"{"amount": "x"}"#),
        ("resumed", "[5]"),
        ("med", "5"),
        ("resumed", r#""often""#),
        ("answered", "5"),
        ("answered", r#"{"latest": 5, "taken": []}"#),
        ("answered", r#"{"latest": "2026-09-01"}"#),
        (
            "answered",
            r#"{"latest": "2026-09-01", "taken": [{"strength": "10mg", "stopped": null}]}"#,
        ),
    ] {
        let mut body = whole.clone();
        body.insert(key, json(value)?);
        put_body(&d, id, Value::Object(body.clone()))?;
        let listed = reminders::list(&d, &when.by(EDITOR), P)?;
        let named: Vec<_> = listed.left_out.iter().map(|left| left.id).collect();
        // what only a change looks at isn't named: what the line gives is known
        let only_changed = value
            == r#"{"latest": "2026-09-01", "taken": [{"strength": "10mg", "stopped": null}]}"#;
        assert_eq!(named.is_empty(), only_changed, "{key} {value}");
        // one begun today and one paused are changed where they are: neither is written over
        for (day, paused) in [(1, false), (15, false), (1, true)] {
            let mut body = body.clone();
            if key != "from" {
                body.insert("from", Value::Str(format!("2026-11-{day:02}")));
            }
            put_body(&d, id, Value::Object(body.clone()))?;
            let pause = Switch {
                on: None,
                paused: Some(paused),
            };
            if paused {
                reminders::switch(&d, &when.by(EDITOR), P, id, pause)?;
            }
            let was = rev(&d, &when, id)?;
            let sent = daily(r#"{"times": ["20:00"]}"#)?;
            let done = reminders::change(&d, &when.by(EDITOR), P, id, &sent, Some(&was));
            assert!(unreadable(done), "{key} {value}");
            for (on, paused) in [(Some(true), None), (None, Some(false))] {
                let done = reminders::switch(&d, &when.by(EDITOR), P, id, Switch { on, paused });
                assert!(unreadable(done), "{key} {value}");
            }
            assert!(body_of(&d, id)? == body, "{key} {value}");
            assert_eq!(rev(&d, &when, id)?, was);
        }
        write(&d, |w| {
            med_reminders::update(w, P, id, &[med_reminders::Change::Paused(0)])?;
            Ok(())
        })?;
    }
    // what a line from before had no amounts, and one with nothing but what it must have, are whole
    let mut body = whole;
    for key in ["amounts", "until", "dose", "answered", "asneeded"] {
        body.remove(key);
    }
    // one turned on again on no day, as an export may hold it, is too
    body.insert("resumed", json(r#"[["2026-09-01", null]]"#)?);
    put_body(&d, id, Value::Object(body))?;
    assert!(
        reminders::list(&d, &when.by(EDITOR), P)?
            .left_out
            .is_empty()
    );
    change(&d, &when, id, r#"{"times": ["20:00"]}"#)?;
    assert_eq!(spans(&d, &when)?.len(), 2);
    Ok(())
}

#[test]
fn a_dose_that_can_t_be_read_changes_nothing() -> Made<()> {
    let d = made("meds-dose-unread", Edition::Server)?;
    let when = at("2026-11-15T12:00:00+00:00")?;
    let id = add(&d, &when, "{}")?.id;
    let dose = json(
        r#"{"id": 1, "profile_id": 1, "created_name": "editor", "created": 1794744000,
            "body": {"med": "fictionol", "t": "2026-11-15T07:10", "status": "taken"}}"#,
    )?;
    held::insert(&d, &[("med_doses", &[dose])])?;
    let was = rev(&d, &when, id)?;
    let call = when.by(EDITOR);
    d.records(&call, P)?;
    // damaged while the records are kept: the write finds it out
    raw::change(
        d.store(),
        &[Change::Update {
            table: "med_doses".to_owned(),
            key: vec![("id".to_owned(), Cell::Int(1))],
            cells: vec![("body".to_owned(), Cell::Text("made-up damage".to_owned()))],
        }],
    )?;
    let sent = daily(r#"{"times": ["20:00"]}"#)?;
    assert!(unreadable(reminders::change(
        &d,
        &call,
        P,
        id,
        &sent,
        Some(&was)
    )));
    assert_eq!(spans(&d, &when)?, ["1 [08:00] 2026-11-01..null"]);
    Ok(())
}

// ------------------------------------------------------------ supplies

fn set(d: &Desk, when: &When, body: &str) -> Made<Result<Done<()>, ActionError>> {
    let call = when.by(EDITOR);
    let now = supply::standing(d, &call, P, "fictionol")?;
    let was = now.supply.first().map(|x| of(x, "rev").replace('"', ""));
    let sent = numbers(&object(body)?);
    Ok(supply::set(
        d,
        &call,
        P,
        &sent,
        Some(was.as_deref().unwrap_or("")),
    ))
}

#[test]
fn a_supply_s_limits_with_one_side_given() -> Made<()> {
    let d = made("meds-supply-limits", Edition::Server)?;
    let when = at("2026-11-15T12:00:00+00:00")?;
    let days = "Give the usual days' supply as a whole number from 1 to 400.";
    let qty = "Give the usual quantity as a number above 0, at most 100,000.";
    let lead = "Give the days before a supply ends as a whole number from 1 to 60.";
    let unit = "u".repeat(40);
    for (part, taken, refused, said) in [
        ("usual_days", "1", "0", days),
        ("usual_days", "400", "401", days),
        ("lead", "1", "0", lead),
        ("lead", "60", "61", lead),
        (
            "usual_qty",
            &format!(r#"{{"amount": 100000, "unit": "{unit}"}}"#),
            r#"{"amount": 100000.5, "unit": "ml"}"#,
            qty,
        ),
        (
            "usual_qty",
            r#"{"amount": 0.0001, "unit": "ml"}"#,
            r#"{"amount": 0.00004, "unit": "ml"}"#,
            qty,
        ),
    ] {
        let of_part = |value: &str| format!(r#"{{"med": "fictionol", "{part}": {value}}}"#);
        assert!(set(&d, &when, &of_part(taken))??.changed, "{part} {taken}");
        let before = stored(&d, "med_supply")?;
        let done = set(&d, &when, &of_part(refused))?;
        assert_eq!(
            words(done)?,
            (Kind::Wrong, said.to_owned()),
            "{part} {refused}"
        );
        assert_eq!(stored(&d, "med_supply")?, before);
        // each alone: what isn't sent is cleared
        let now = supply::standing(&d, &when.by(EDITOR), P, "fictionol")?;
        let now = now.supply.first().ok_or("its settings")?;
        for other in ["usual_days", "usual_qty", "lead"] {
            assert_eq!(of(now, other) == "null", other != part, "{part} {other}");
        }
    }
    Ok(())
}

fn count(d: &Desk, when: &When, day: &str, amount: f64) -> Result<Done<()>, ActionError> {
    let sent = Count {
        med: "fictionol".to_owned(),
        day: day.to_owned(),
        amount: Some(amount),
        unit: Some("tablets".to_owned()),
    };
    supply::add_count(d, &when.by(EDITOR), P, &sent)
}

#[test]
fn a_count_removed_is_put_back() -> Made<()> {
    let d = made("meds-supply-undo", Edition::Server)?;
    let when = at("2026-11-15T12:00:00+00:00")?;
    let call = when.by(EDITOR);
    for day in 1..=21 {
        count(&d, &when, &format!("2026-10-{day:02}"), f64::from(day))?;
    }
    let now = || -> Made<(String, String)> {
        let now = supply::standing(&d, &call, P, "fictionol")?;
        let now = now.supply.first().ok_or("its settings")?;
        Ok((of(now, "counts"), of(now, "rev").replace('"', "")))
    };
    // another medication's settings aren't among its own
    let other = numbers(&object(r#"{"med": "madeupine", "lead": 9}"#)?);
    supply::set(&d, &call, P, &other, Some(""))?;
    assert_eq!(supply::standing(&d, &call, P, "fictionol")?.supply.len(), 1);
    let (counts, was) = now()?;
    assert_eq!(counts.matches("day").count(), 20);
    assert!(!counts.contains("2026-10-01"));
    let gone = supply::remove_count(&d, &call, P, "fictionol", 4, Some(&was))?;
    assert_eq!(
        written(&gone.value),
        r#"{"day":"2026-10-06","amount":6.0,"unit":"tablets"}"#
    );
    // the version it was removed from isn't the one it has now
    let again = supply::remove_count(&d, &call, P, "fictionol", 4, Some(&was));
    assert_eq!(words(again)?, (Kind::Stale, STALE.to_owned()));
    count(&d, &when, "2026-10-06", 6.0)?;
    assert_eq!(now()?.0, counts);
    Ok(())
}

#[test]
fn a_supply_no_one_has_set_has_no_version() -> Made<()> {
    let d = made("meds-supply-none", Edition::Server)?;
    let when = at("2026-11-15T12:00:00+00:00")?;
    let call = when.by(EDITOR);
    let sent = numbers(&object(r#"{"med": "fictionol", "lead": 9}"#)?);
    for was in [None, Some("0123456789abcdef0123")] {
        let done = supply::set(&d, &call, P, &sent, was);
        assert_eq!(words(done)?, (Kind::Stale, STALE.to_owned()));
    }
    assert!(supply::set(&d, &call, P, &sent, Some(""))?.changed);
    // and once it is set, "" is no version of it, whatever is sent
    let done = supply::set(&d, &call, P, &sent, Some(""));
    assert_eq!(words(done)?, (Kind::Stale, STALE.to_owned()));
    let listed = supply::list(&d, &call, P)?;
    assert_eq!(listed.estimates.len(), 2);
    assert_eq!(
        (listed.today.isoformat(), written(&listed.lead)),
        ("2026-11-15".to_owned(), "7".to_owned())
    );
    assert!(
        of(&listed.words, "tablet") != "-"
            || matches!(&listed.words, Value::Object(w) if w.len() == 6)
    );
    Ok(())
}

#[test]
fn a_count_that_can_t_be_read_is_never_written_over() -> Made<()> {
    let d = made("meds-supply-damaged", Edition::Server)?;
    let when = at("2026-11-15T12:00:00+00:00")?;
    let call = when.by(EDITOR);
    add(&d, &when, "{}")?;
    count(&d, &when, "2026-11-10", 12.0)?;
    let other = json(r#"{"med": "madeupine", "usual_days": 30, "counts": []}"#)?;
    let other = write(&d, |w| {
        let new = med_supply::New {
            id: None,
            body: &Kept(other),
            created_by: None,
            created_name: "editor",
            created: 1_794_744_000,
            changed_by: None,
            changed_name: None,
            changed: None,
        };
        med_supply::insert(w, P, &new)
    })?;
    damage(&d, "med_supply", other)?;
    let left = [LeftOut {
        id: Some(other),
        med: None,
    }];
    // the other medication's is counted, and changed
    assert_eq!(supply::list(&d, &call, P)?.unread.supply, left);
    count(&d, &when, "2026-11-11", 11.0)?;
    let standing = supply::standing(&d, &call, P, "fictionol")?;
    assert_eq!(standing.unread.supply, left);
    assert_eq!(of(&standing.estimate, "basis"), "\"count\"");
    // whose the damaged one is isn't known: nothing is set beside it
    let before = stored(&d, "med_supply")?;
    let sent = numbers(&object(r#"{"med": "madeupine", "lead": 9}"#)?);
    assert!(unreadable(supply::set(&d, &call, P, &sent, Some(""))));
    let one = Count {
        med: "madeupine".to_owned(),
        day: "2026-11-10".to_owned(),
        amount: Some(1.0),
        unit: Some("ml".to_owned()),
    };
    assert!(unreadable(supply::add_count(&d, &call, P, &one)));
    let gone = supply::remove_count(&d, &call, P, "madeupine", 0, Some(""));
    assert!(unreadable(gone));
    assert_eq!(stored(&d, "med_supply")?, before);
    // a count among others that is no count: refused, and all of them kept
    for (counts, said) in [
        (
            r#"[{"day": "2026-11-10", "amount": 12, "unit": "ml"}, "twelve"]"#,
            "Give each count as its day, the amount left and its unit.",
        ),
        (r#""twelve""#, "Give the counts as a list."),
    ] {
        let body = format!(r#"{{"med": "fictionol", "name": "Fictionol", "counts": {counts}}}"#);
        let body = Kept(json(&body)?);
        write(&d, |w| {
            med_supply::update(w, P, 1, &[med_supply::Change::Body(&body)])?;
            w.bump(P)
        })?;
        let before = stored(&d, "med_supply")?;
        let refused = (Kind::Wrong, said.to_owned());
        assert_eq!(words(count(&d, &when, "2026-11-12", 10.0))?, refused);
        let done = set(&d, &when, r#"{"med": "fictionol", "lead": 9}"#)?;
        assert_eq!(words(done)?, refused);
        assert_eq!(stored(&d, "med_supply")?, before);
    }
    Ok(())
}

/// What is kept of the records in memory goes with a change, whatever their revision says
#[test]
fn nothing_kept_from_before_a_change_is_served() -> Made<()> {
    let d = made("meds-forget", Edition::Server)?;
    let when = at("2026-11-15T12:00:00+00:00")?;
    let call = when.by(EDITOR);
    let listed = |part: &str| -> Made<usize> {
        let records = d.records(&call, P)?.ok_or("records")?;
        Ok(match records.records().rest.get(part) {
            Some(Value::Array(items)) => items.len(),
            _ => 0,
        })
    };
    let back = |rev: i64| {
        raw::change(
            d.store(),
            &[Change::Update {
                table: "profiles".to_owned(),
                key: vec![("id".to_owned(), Cell::Int(1))],
                cells: vec![("records_rev".to_owned(), Cell::Int(rev))],
            }],
        )
    };
    assert_eq!((listed("reminders")?, listed("supply")?), (0, 0));
    let rev = add(&d, &when, "{}").map(|_| 1)?;
    back(rev)?;
    assert_eq!(listed("reminders")?, 1);
    count(&d, &when, "2026-11-10", 12.0)?;
    back(rev)?;
    assert_eq!(listed("supply")?, 1);
    Ok(())
}

#[test]
fn a_schedule_is_for_a_medication_taken_now() -> Made<()> {
    let d = made("meds-not-current", Edition::Server)?;
    let when = at("2026-11-15T12:00:00+00:00")?;
    let long = "x".repeat(320);
    let event = |id: i64, title: &str, status: &str| {
        json(&format!(
            r#"{{"id": {id}, "profile_id": 1, "import_id": 1, "key_hash": "",
                "body": {{"t": "2026-09-01T09:00:00", "k": "med", "title": "{title}"}},
                "detail": {{"type": "med", "instructions": "One a day", "status": "{status}"}}}}"#
        ))
    };
    let events = [
        event(3, "Examplol 1 mg tablet", "Stopped")?,
        event(4, &format!("Longol {long}"), "Active")?,
    ];
    held::insert(&d, &[("events", &events)])?;
    write(&d, |w| w.bump(P))?;
    for med in ["examplol", "nothing", ""] {
        let sent = daily(&format!(r#"{{"med": "{med}"}}"#))?;
        let done = reminders::add(&d, &when.by(EDITOR), P, &sent);
        assert_eq!(
            words(done)?,
            (
                Kind::Wrong,
                "A schedule is for a medication the records list as current. Pick one from this profile's \
                 medications."
                    .to_owned()
            )
        );
    }
    // the later of two of one key, as only a damaged row makes
    let twin = json(
        r#"{"id": 1, "profile_id": 1, "created_name": "editor", "created": 1794744000,
            "body": {"key": "fictionol", "own": true, "name": "Twinol", "start": "2026-09-01", "status": "Active"}}"#,
    )?;
    held::insert(&d, &[("med_entries", &[twin])])?;
    write(&d, |w| w.bump(P))?;
    let records = d.records(&when.by(EDITOR), P)?.ok_or("records")?;
    let twins = records
        .medications()
        .iter()
        .filter(|m| m.key == "fictionol");
    let names: Vec<&str> = twins.map(|m| m.name.as_str()).collect();
    assert_eq!(names.len(), 2);
    let saved = add(&d, &when, "{}")?;
    assert_eq!(
        names.last().map(|n| format!("\"{n}\"")),
        Some(of(&saved.line, "name"))
    );
    // its name is kept to 300 characters
    let saved = add(&d, &when, &format!(r#"{{"med": "longol {long}"}}"#))?;
    assert_eq!(of(&saved.line, "name").len(), 302);
    Ok(())
}

// ------------------------------------------------------------ what a count rests on

fn setting(d: &Desk, whose: Option<UserId>, key: &str, value: &str) -> Made<()> {
    write(d, |w| {
        let set = rows_of::Set {
            key,
            value: rows_of::Value::Plain(value),
            changed: 0,
            changed_by: None,
        };
        match whose {
            Some(user) => rows_of::set_user(w, user, &set)?,
            None => rows_of::set_profile(w, P, &set)?,
        }
        w.bump(P)
    })?;
    Ok(())
}

/// A count's basis, days left, and whether it is low or rests on something unread
fn said(count: &Value) -> [String; 4] {
    ["basis", "days_left", "low", "unread"].map(|key| of(count, key).replace('"', ""))
}

fn estimate(d: &Desk, when: &When, med: &str) -> Made<(Value, supply::NotRead)> {
    let now = supply::standing(d, &when.by(EDITOR), P, med)?;
    // the same by the whole list
    let all = supply::list(d, &when.by(EDITOR), P)?;
    let listed = all.estimates.iter().find(|x| of(x, "key").contains(med));
    assert!(listed == Some(&now.estimate));
    assert_eq!(
        (&all.unread.lines, &all.unread.supply),
        (&now.unread.lines, &now.unread.supply)
    );
    Ok((now.estimate, now.unread))
}

const UTC: &str = r#""tz": "UTC", "start": "2026-11-01""#;
const NOT_COUNTED: [&str; 4] = ["none", "null", "false", "true"];

#[test]
fn a_supply_isn_t_counted_by_part_of_its_schedule() -> Made<()> {
    for edition in [Edition::Server, Edition::Phone] {
        let d = made("meds-count-unread-line", edition)?;
        let when = at("2026-11-15T12:00:00+00:00")?;
        add(&d, &when, &format!("{{{UTC}}}"))?;
        let three = r#""amounts": [{"amount": 3, "unit": "tablet"}]"#;
        let second = add(&d, &when, &format!("{{{UTC}, {three}}}"))?.id;
        add(&d, &when, &format!("{{{UTC}, \"med\": \"madeupine\"}}"))?;
        count(&d, &when, "2026-11-15", 40.0)?;
        let other = Count {
            med: "madeupine".to_owned(),
            day: "2026-11-15".to_owned(),
            amount: Some(3.0),
            unit: Some("tablets".to_owned()),
        };
        supply::add_count(&d, &when.by(EDITOR), P, &other)?;
        assert_eq!(
            said(&estimate(&d, &when, "fictionol")?.0),
            ["count", "10", "false", "-"]
        );
        let low = ["count", "3", "true", "-"];
        assert_eq!(said(&estimate(&d, &when, "madeupine")?.0), low);
        // an amount that is a text: its own medication isn't counted, and the other is
        let whole = body_of(&d, second)?;
        let mut body = whole.clone();
        body.insert(
            "amounts",
            json(r#"[{"amount": "three", "unit": "tablet"}]"#)?,
        );
        put_body(&d, second, Value::Object(body))?;
        let (count, unread) = estimate(&d, &when, "fictionol")?;
        assert_eq!(said(&count), NOT_COUNTED);
        let named = |med: Option<&str>| {
            [LeftOut {
                id: Some(second),
                med: med.map(str::to_owned),
            }]
        };
        assert_eq!(unread.lines, named(Some("fictionol")));
        assert!(unread.supply.is_empty());
        assert_eq!(said(&estimate(&d, &when, "madeupine")?.0), low);
        // one whose medication can't be told may be any's
        let mut body = whole;
        body.insert("med", json("5")?);
        for broken in [true, false] {
            match broken {
                true => put_body(&d, second, Value::Object(body.clone()))?,
                false => damage(&d, "med_reminders", second)?,
            }
            for med in ["fictionol", "madeupine"] {
                let (count, unread) = estimate(&d, &when, med)?;
                assert_eq!(said(&count), NOT_COUNTED, "{med}");
                assert_eq!(unread.lines, named(None));
            }
        }
    }
    Ok(())
}

#[test]
fn a_supply_isn_t_counted_by_part_of_its_counts() -> Made<()> {
    let d = made("meds-count-unread-count", Edition::Server)?;
    let when = at("2026-11-15T12:00:00+00:00")?;
    add(&d, &when, &format!("{{{UTC}}}"))?;
    count(&d, &when, "2026-11-10", 40.0)?;
    count(&d, &when, "2026-11-14", 3.0)?;
    assert_eq!(
        said(&estimate(&d, &when, "fictionol")?.0),
        ["count", "2", "true", "-"]
    );
    let named = [LeftOut {
        id: Some(1),
        med: Some("fictionol".to_owned()),
    }];
    let first = r#"{"day": "2026-11-10", "amount": 40, "unit": "tablets"}"#;
    for second in [
        r#"{"day": "2026-11-14", "amount": "3", "unit": "tablets"}"#,
        r#"{"day": "2026-11-14", "amount": -3, "unit": "tablets"}"#,
        r#"{"day": "2026-11-14", "amount": 3}"#,
        r#"{"day": "2026-11-31", "amount": 3, "unit": "tablets"}"#,
        r#"{"amount": 3, "unit": "tablets"}"#,
        "null",
        "3",
    ] {
        let body = json(&format!(
            r#"{{"med": "fictionol", "name": "Fictionol", "remind": true, "counts": [{first}, {second}]}}"#
        ))?;
        write(&d, |w| {
            med_supply::update(w, P, 1, &[med_supply::Change::Body(&Kept(body))])?;
            w.bump(P)
        })?;
        let (count, unread) = estimate(&d, &when, "fictionol")?;
        assert_eq!(said(&count), NOT_COUNTED, "{second}");
        // it asks to be reminded of all the same
        assert_eq!(of(&count, "remind"), "true");
        assert_eq!(unread.supply, named, "{second}");
    }
    // another medication's settings are known to be none, and can be set beside it
    let other = numbers(&object(r#"{"med": "madeupine", "off": true}"#)?);
    assert_eq!(of(&estimate(&d, &when, "madeupine")?.0, "unread"), "-");
    supply::set(&d, &when.by(EDITOR), P, &other, Some(""))?;
    // one that isn't to be counted rests on nothing
    let body = Kept(json(r#"{"med": "madeupine", "off": true, "counts": [5]}"#)?);
    write(&d, |w| {
        med_supply::update(w, P, 2, &[med_supply::Change::Body(&body)])?;
        w.bump(P)
    })?;
    assert_eq!(of(&estimate(&d, &when, "madeupine")?.0, "unread"), "-");
    write(&d, |w| {
        med_supply::delete(w, P, 2)?;
        w.bump(P)
    })?;
    // a row that can't be read at all may be any medication's that has no other
    damage(&d, "med_supply", 1)?;
    for med in ["fictionol", "madeupine"] {
        let (count, _) = estimate(&d, &when, med)?;
        assert_eq!(said(&count), NOT_COUNTED, "{med}");
    }
    Ok(())
}

#[test]
fn a_row_that_names_no_medication_is_left_out() -> Made<()> {
    let d = made("meds-supply-no-med", Edition::Server)?;
    let when = at("2026-11-15T12:00:00+00:00")?;
    count(&d, &when, "2026-11-10", 40.0)?;
    for med in ["5", "null", r#""""#] {
        let body = Kept(json(&format!(r#"{{"med": {med}, "counts": []}}"#))?);
        write(&d, |w| {
            med_supply::update(w, P, 1, &[med_supply::Change::Body(&body)])?;
            w.bump(P)
        })?;
        let before = stored(&d, "med_supply")?;
        assert!(unreadable(count(&d, &when, "2026-11-11", 1.0)), "{med}");
        assert!(stored(&d, "med_supply")? == before);
        let named = supply::list(&d, &when.by(EDITOR), P)?.unread.supply;
        assert_eq!(
            named,
            [LeftOut {
                id: Some(1),
                med: None
            }]
        );
    }
    Ok(())
}

#[test]
fn a_profile_s_days_before_are_its_own() -> Made<()> {
    let d = made("meds-lead", Edition::Server)?;
    let when = at("2026-11-15T12:00:00+00:00")?;
    add(&d, &when, &format!("{{{UTC}}}"))?;
    count(&d, &when, "2026-11-15", 10.0)?;
    let low = |lead: &str, low: &str, unread: bool| -> Made<()> {
        let listed = supply::list(&d, &when.by(EDITOR), P)?;
        assert_eq!(
            (written(&listed.lead).as_str(), listed.unread.lead),
            (lead, unread)
        );
        let (count, of_it) = estimate(&d, &when, "fictionol")?;
        assert_eq!(
            (of(&count, "lead").as_str(), of(&count, "low").as_str()),
            (lead, low)
        );
        assert_eq!(
            (of(&count, "days_left").as_str(), of_it.lead),
            ("10", unread)
        );
        Ok(())
    };
    low("7", "false", false)?;
    setting(&d, None, "meds.refillLead", "14")?;
    low("14", "true", false)?;
    // one that can't be read: the default, and said to be it
    for broken in ["\"soon\"", "made up"] {
        setting(&d, None, "meds.refillLead", broken)?;
        low("7", "false", true)?;
    }
    Ok(())
}

// ------------------------------------------------------------ the phone's doses

/// A file of the phone's doses, each `[when, name, amount]`, or one that can't be read
fn phone_sends(d: &Desk, doses: Option<&str>) -> Made<()> {
    match doses {
        Some(doses) => phone_file(d, &format!(r#"{{"tz": "UTC", "med_doses": [{doses}]}}"#)),
        None => phone_file(d, "made-up damage"),
    }
}

/// The phone's file holding this text
fn phone_file(d: &Desk, text: &str) -> Made<()> {
    let path = "profiles/1/watch/daily.json";
    let file = json(&format!(
        r#"{{"path": "<data>/{path}", "sealed": true, "base64": "{}"}}"#,
        vault::base::encode(text.as_bytes())
    ))?;
    held::carry_files(d, &[file])?;
    let file = d.store().folder().data().join(path);
    raw::change(
        d.store(),
        &[Change::Update {
            table: "profiles".to_owned(),
            key: vec![("id".to_owned(), Cell::Int(1))],
            cells: vec![(
                "watch_file".to_owned(),
                Cell::Text(file.to_string_lossy().into_owned()),
            )],
        }],
    )?;
    Ok(())
}

const TAKEN: &str =
    r#"["2026-11-15T08:05:00+00:00", "Fictionol 10 mg tablet", "taken", 1, "tablet", "Made up"]"#;

#[test]
fn another_medication_s_dose_or_another_line_s_doesn_t_keep_today() -> Made<()> {
    // the phone's dose is Fictionol's
    for (med, keeps) in [("fictionol", true), ("madeupine", false)] {
        let d = made("meds-phone-other", Edition::Server)?;
        let when = at("2026-11-15T12:00:00+00:00")?;
        let of_med = format!("{UTC}, \"med\": \"{med}\"");
        let id = add(&d, &when, &format!("{{{of_med}}}"))?.id;
        phone_sends(&d, Some(TAKEN))?;
        let saved = change(
            &d,
            &when,
            id,
            &format!("{{{of_med}, \"times\": [\"20:00\"]}}"),
        )?;
        assert_eq!(
            (saved.tomorrow, saved.phone_unread),
            (keeps, false),
            "{med}"
        );
    }
    // a dose of the morning's line doesn't keep the evening's
    let d = made("meds-other-line", Edition::Server)?;
    let when = at("2026-11-15T17:00:00+00:00")?;
    add(&d, &when, "{}")?;
    let evening = add(&d, &when, r#"{"times": ["20:00"]}"#)?.id;
    dose(&d, 1, "2026-11-15T08:00", r#", "slot": "08:00""#)?;
    assert!(!from_tomorrow(&d, evening, r#"{"times": ["21:00"]}"#)?);
    Ok(())
}

#[test]
fn a_phone_s_doses_are_counted_and_said_where_unread() -> Made<()> {
    let d = made("meds-phone-counted", Edition::Server)?;
    let when = at("2026-11-15T12:00:00+00:00")?;
    let half = format!(r#"{{{UTC}, "amounts": [{{"amount": 0.5, "unit": "tablet"}}]}}"#);
    let id = add(&d, &when, &half)?.id;
    count(&d, &when, "2026-11-15", 10.0)?;
    let left = || -> Made<(String, bool)> {
        let (count, unread) = estimate(&d, &when, "fictionol")?;
        Ok((of(&count, "days_left"), unread.phone))
    };
    assert_eq!(left()?, ("20".to_owned(), false));
    phone_sends(&d, Some(TAKEN))?;
    assert_eq!(left()?, ("19".to_owned(), false));
    // as if it had sent none, which is said, so that it is logged
    phone_sends(&d, None)?;
    assert_eq!(left()?, ("20".to_owned(), true));
    let saved = change(&d, &when, id, &half.replace("0.5", "1.5"))?;
    assert!(saved.phone_unread && !saved.tomorrow);
    Ok(())
}

/// A file that is read, with a dose in it that isn't: as if it had sent the others alone
#[test]
fn a_broken_dose_of_the_phone_is_said_by_what_is_counted() -> Made<()> {
    for edition in [Edition::Server, Edition::Phone] {
        let d = made("meds-phone-broken", edition)?;
        let when = at("2026-11-15T12:00:00+00:00")?;
        let one = format!(r#"{{{UTC}, "amounts": [{{"amount": 0.5, "unit": "tablet"}}]}}"#);
        let id = add(&d, &when, &one)?.id;
        count(&d, &when, "2026-11-15", 10.0)?;
        let said_of = |med: &str| -> Made<(String, String, bool)> {
            let (count, unread) = estimate(&d, &when, med)?;
            Ok((of(&count, "days_left"), of(&count, "unread"), unread.phone))
        };
        phone_sends(&d, Some(TAKEN))?;
        let whole = ("19".to_owned(), "-".to_owned(), false);
        assert_eq!(said_of("fictionol")?, whole, "{edition:?}");
        for broken in [
            "5",
            r#"["2026-11-15T08:05:00+00:00", "Fictionol 10 mg tablet", 5]"#,
            r#"["soon", "Fictionol 10 mg tablet", "taken"]"#,
        ] {
            phone_sends(&d, Some(&format!("{TAKEN}, {broken}")))?;
            let some = ("19".to_owned(), "true".to_owned(), true);
            assert_eq!(said_of("fictionol")?, some, "{edition:?} {broken}");
            // one that isn't counted by a schedule doesn't rest on them
            assert_eq!(said_of("madeupine")?.1, "-", "{edition:?} {broken}");
        }
        let saved = change(&d, &when, id, r#"{"times": ["20:00"]}"#)?;
        assert!(saved.phone_unread, "{edition:?}");
    }
    Ok(())
}

/// An amount that is no list is listed as none, and a switch that is neither yes nor no is neither
#[test]
fn what_is_listed_as_none_is_named_and_not_counted() -> Made<()> {
    for edition in [Edition::Server, Edition::Phone] {
        let d = made("meds-listed-as-none", edition)?;
        let when = at("2026-11-15T12:00:00+00:00")?;
        add(&d, &when, &format!("{{{UTC}}}"))?;
        let three = r#""amounts": [{"amount": 3, "unit": "tablet"}]"#;
        let second = add(&d, &when, &format!("{{{UTC}, {three}}}"))?.id;
        count(&d, &when, "2026-11-15", 28.0)?;
        let low = ["count", "7", "true", "-"];
        assert_eq!(said(&estimate(&d, &when, "fictionol")?.0), low);
        let whole = body_of(&d, second)?;
        for (key, value) in [
            ("amounts", "5"),
            ("amounts", "[null, null]"),
            ("amounts", "\"3\""),
        ] {
            let mut body = whole.clone();
            body.insert(key, json(value)?);
            put_body(&d, second, Value::Object(body))?;
            let (count, unread) = estimate(&d, &when, "fictionol")?;
            assert_eq!(said(&count), NOT_COUNTED, "{value}");
            assert_eq!(of(&count, "why_none"), "null", "{value}");
            let named: Vec<_> = unread.lines.iter().map(|left| left.id).collect();
            assert_eq!(named, [Some(second)], "{value}");
        }
        // a paused line gives none, whatever it says
        let pause = Switch {
            on: None,
            paused: Some(true),
        };
        reminders::switch(&d, &when.by(EDITOR), P, second, pause)?;
        let alone = ["count", "28", "false", "-"];
        assert_eq!(said(&estimate(&d, &when, "fictionol")?.0), alone);
        damage(&d, "med_reminders", second)?;
        assert_eq!(said(&estimate(&d, &when, "fictionol")?.0), alone);
    }
    Ok(())
}

#[test]
fn a_switch_of_a_supply_that_can_t_be_read_is_named_and_kept() -> Made<()> {
    let d = made("meds-supply-switch", Edition::Server)?;
    let when = at("2026-11-15T12:00:00+00:00")?;
    add(&d, &when, &format!("{{{UTC}}}"))?;
    count(&d, &when, "2026-11-15", 28.0)?;
    let counted = r#""counts": [{"day": "2026-11-15", "amount": 28.0, "unit": "tablets"}]"#;
    for (switches, named) in [
        (r#""remind": 5"#, true),
        (r#""off": "no""#, true),
        (r#""remind": null, "off": null"#, false),
        (r#""name": "Fictionol""#, false),
    ] {
        let body = json(&format!(r#"{{"med": "fictionol", {counted}, {switches}}}"#))?;
        write(&d, |w| {
            med_supply::update(w, P, 1, &[med_supply::Change::Body(&Kept(body))])?;
            w.bump(P)
        })?;
        let (count_, unread) = estimate(&d, &when, "fictionol")?;
        assert_eq!(unread.supply.len(), usize::from(named), "{switches}");
        let said_unread = if named { "true" } else { "-" };
        assert_eq!(
            said(&count_),
            ["count", "28", "false", said_unread],
            "{switches}"
        );
        // a count added would keep it as a no
        let before = stored(&d, "med_supply")?;
        let done = count(&d, &when, "2026-11-15", 27.0);
        assert_eq!(unreadable(done), named, "{switches}");
        assert_eq!(stored(&d, "med_supply")? == before, named, "{switches}");
    }
    Ok(())
}

// ------------------------------------------------------------ what a count is never made without a word of

/// One cell of a row made `cell`, as only damage does
fn cell(d: &Desk, table: &str, id: i64, column: &str, cell: Cell) -> Made<()> {
    raw::change(
        d.store(),
        &[Change::Update {
            table: table.to_owned(),
            key: vec![("id".to_owned(), Cell::Int(id))],
            cells: vec![(column.to_owned(), cell)],
        }],
    )?;
    write(d, |w| w.bump(P))?;
    Ok(())
}

/// Two lines of a tablet and of three, 28 counted today: seven days are left, which is low. Gives the second
fn low_by_two(d: &Desk, when: &When) -> Made<i64> {
    add(d, when, &format!("{{{UTC}}}"))?;
    let three = r#""amounts": [{"amount": 3, "unit": "tablet"}]"#;
    let second = add(d, when, &format!("{{{UTC}, {three}}}"))?.id;
    count(d, when, "2026-11-15", 28.0)?;
    let low = ["count", "7", "true", "-"];
    assert_eq!(said(&estimate(d, when, "fictionol")?.0), low);
    Ok(second)
}

/// By the other line alone it would be 28 days, and not low
#[test]
fn a_line_lost_for_a_column_is_told_by_every_count() -> Made<()> {
    for edition in [Edition::Server, Edition::Phone] {
        for column in ["remind", "paused", "changed"] {
            let d = made("meds-lost-column", edition)?;
            let when = at("2026-11-15T12:00:00+00:00")?;
            let second = low_by_two(&d, &when)?;
            cell(
                &d,
                "med_reminders",
                second,
                column,
                Cell::Text("made up".to_owned()),
            )?;
            for med in ["fictionol", "madeupine"] {
                let (count, unread) = estimate(&d, &when, med)?;
                assert_eq!(said(&count), NOT_COUNTED, "{edition:?} {column} {med}");
                // which line it is isn't told
                let none = [LeftOut {
                    id: None,
                    med: None,
                }];
                assert_eq!(unread.lines, none);
            }
        }
    }
    Ok(())
}

#[test]
fn numbers_no_form_keeps_are_told_beside_the_count() -> Made<()> {
    let d = made("meds-odd-numbers", Edition::Server)?;
    let when = at("2026-11-15T12:00:00+00:00")?;
    low_by_two(&d, &when)?;
    let counted = r#""counts": [{"day": "2026-11-15", "amount": 28.0, "unit": "tablets"}]"#;
    for (number, odd) in [
        (
            r#""lead": null, "usual_qty": null, "usual_days": null"#,
            false,
        ),
        (
            r#""lead": 9, "usual_qty": {"amount": 5, "unit": "ml"}, "usual_days": 30"#,
            false,
        ),
        (r#""lead": "9""#, true),
        (r#""lead": 61"#, true),
        (r#""usual_days": "30""#, true),
        (r#""usual_days": 0"#, true),
        (r#""usual_qty": 60"#, true),
        (r#""usual_qty": {"amount": "60", "unit": "ml"}"#, true),
    ] {
        let body = json(&format!(r#"{{"med": "fictionol", {counted}, {number}}}"#))?;
        write(&d, |w| {
            med_supply::update(w, P, 1, &[med_supply::Change::Body(&Kept(body))])?;
            w.bump(P)
        })?;
        let (count, unread) = estimate(&d, &when, "fictionol")?;
        let told = if odd { "true" } else { "-" };
        assert_eq!(said(&count), ["count", "7", "true", told], "{number}");
        let named: Vec<_> = unread.supply.iter().map(|left| left.id).collect();
        assert_eq!(named, if odd { vec![Some(1)] } else { vec![] }, "{number}");
        assert_eq!(of(&estimate(&d, &when, "madeupine")?.0, "unread"), "-");
    }
    // the profile's days before: of each medication that has none of its own
    let body = Kept(json(&format!(r#"{{"med": "fictionol", {counted}}}"#))?);
    write(&d, |w| {
        med_supply::update(w, P, 1, &[med_supply::Change::Body(&body)])?;
        w.bump(P)
    })?;
    assert_eq!(of(&estimate(&d, &when, "fictionol")?.0, "unread"), "-");
    for broken in ["\"soon\"", "0", "61", "7.5"] {
        setting(&d, None, "meds.refillLead", broken)?;
        for med in ["fictionol", "madeupine"] {
            let (count, unread) = estimate(&d, &when, med)?;
            let said = (of(&count, "unread"), unread.lead);
            assert_eq!(said, ("true".to_owned(), true), "{broken} {med}");
        }
    }
    let own = numbers(&object(r#"{"med": "madeupine", "lead": 9}"#)?);
    supply::set(&d, &when.by(EDITOR), P, &own, Some(""))?;
    assert_eq!(of(&estimate(&d, &when, "madeupine")?.0, "unread"), "-");
    Ok(())
}

/// A typed dose counts for a medication with a schedule, and one that can't be read silences no other count
#[test]
fn a_typed_dose_that_can_t_be_read_is_told_and_named() -> Made<()> {
    for edition in [Edition::Server, Edition::Phone] {
        let d = made("meds-odd-dose", edition)?;
        let when = at("2026-11-15T12:00:00+00:00")?;
        low_by_two(&d, &when)?;
        add(&d, &when, &format!("{{{UTC}, \"med\": \"madeupine\"}}"))?;
        dose(
            &d,
            1,
            "2026-11-14T08:00",
            r#", "amount": 4, "unit": "tablet""#,
        )?;
        let told = || -> Made<([String; 2], Vec<i64>)> {
            let (one, unread) = estimate(&d, &when, "fictionol")?;
            let two = estimate(&d, &when, "madeupine")?.0;
            assert_eq!(said(&one)[..3], ["count", "7", "true"]);
            let rest = unread.rest.iter().filter(|row| row.0 == Table("med_doses"));
            Ok((
                [of(&one, "unread"), of(&two, "unread")],
                rest.map(|row| row.1).collect(),
            ))
        };
        let pair = |one: &str, two: &str| [one.to_owned(), two.to_owned()];
        assert_eq!(told()?, (pair("-", "-"), vec![]), "{edition:?}");
        dose(&d, 2, "2026-11-14T08:00", r#", "status": "snoozed""#)?;
        assert_eq!(told()?, (pair("true", "-"), vec![2]), "{edition:?}");
        damage(&d, "med_doses", 2)?;
        assert_eq!(told()?, (pair("true", "true"), vec![2]), "{edition:?}");
    }
    Ok(())
}

/// What a file of the phone's holds that is no summary, and doses on a clock nobody knows
#[test]
fn a_file_of_the_phone_s_that_says_nothing_of_doses_is_told() -> Made<()> {
    for edition in [Edition::Server, Edition::Phone] {
        let d = made("meds-phone-file", edition)?;
        let when = at("2026-11-15T12:00:00+00:00")?;
        let second = low_by_two(&d, &when)?;
        let unknown = format!(r#"{{"tz": "Nowhere/Made_Up", "med_doses": [{TAKEN}]}}"#);
        let odd = TAKEN.replace("1, \"tablet\"", "\"one\", \"tablet\"");
        for (text, server, phone) in [
            ("{}", false, false),
            ("[]", true, true),
            ("5", true, true),
            ("made-up damage", true, true),
            (unknown.as_str(), true, false),
            (
                &format!(r#"{{"tz": "UTC", "med_doses": [{odd}]}}"#),
                true,
                true,
            ),
        ] {
            phone_file(&d, text)?;
            let (count, unread) = estimate(&d, &when, "fictionol")?;
            let told = if edition == Edition::Server {
                server
            } else {
                phone
            };
            assert_eq!(unread.phone, told, "{edition:?} {text}");
            assert_eq!(of(&count, "unread") == "true", told, "{edition:?} {text}");
            // none of its own rests on them
            assert_eq!(of(&estimate(&d, &when, "madeupine")?.0, "unread"), "-");
        }
        // a change of a line reads them on that line's clock, whatever the watch's is
        phone_file(&d, &unknown)?;
        let saved = change(
            &d,
            &when,
            second,
            &format!("{{{UTC}, \"times\": [\"20:00\"]}}"),
        )?;
        assert!(!saved.phone_unread, "{edition:?}");
    }
    Ok(())
}

// ------------------------------------------------------------ what a change keeps

#[test]
fn a_change_keeps_when_the_line_ran_again() -> Made<()> {
    let d = made("meds-change-keeps", Edition::Server)?;
    let when = at("2026-11-15T12:00:00+00:00")?;
    let id = add(&d, &when, r#"{"start": "2026-10-01"}"#)?.id;
    a_listing_stops(&d, "2026-10-20")?;
    let on = Switch {
        on: Some(true),
        paused: None,
    };
    reminders::switch(&d, &when.by(EDITOR), P, id, on)?;
    let again = r#"[["2026-10-20","2026-11-15"]]"#;
    let resumed = || -> Made<Option<String>> { Ok(body_of(&d, id)?.get("resumed").map(written)) };
    assert_eq!(resumed()?.as_deref(), Some(again));
    // changed a day later it goes on, as it was turned on for that stop: what it kept of both is kept
    let next = at("2026-11-16T12:00:00+00:00")?;
    change(
        &d,
        &next,
        id,
        r#"{"start": "2026-10-01", "times": ["20:00"]}"#,
    )?;
    assert_eq!(resumed()?.as_deref(), Some(again));
    Ok(())
}

/// A strength taken until the 16th, which the person's day is already
#[test]
fn a_change_keeps_what_is_taken_on_the_person_s_day() -> Made<()> {
    let d = made("meds-change-day", Edition::Server)?;
    let when = at("2026-11-15T12:00:00+00:00")?;
    setting(&d, Some(EDITOR), "dates.timeZone", "\"Pacific/Kiritimati\"")?;
    let event = json(
        r#"{"id": 3, "profile_id": 1, "import_id": 1, "key_hash": "",
            "body": {"t": "2026-10-20T09:00:00", "k": "med", "title": "Fictionol 20 mg tablet"},
            "detail": {"type": "med", "instructions": "One at night", "status": "Active", "end": "2026-11-16"}}"#,
    )?;
    held::insert(&d, &[("events", &[event])])?;
    write(&d, |w| w.bump(P))?;
    let id = add(&d, &when, "{}")?.id;
    let taken = || -> Made<bool> {
        let body = body_of(&d, id)?;
        Ok(body
            .get("answered")
            .map(written)
            .is_some_and(|a| a.contains("20mg")))
    };
    assert!(taken()?);
    change(&d, &when, id, r#"{"until": "2026-12-31"}"#)?;
    assert!(!taken()?);
    Ok(())
}

#[test]
fn a_kept_line_that_isn_t_whole_isn_t_cut_short() -> Made<()> {
    let d = made("meds-kept-damaged", Edition::Server)?;
    let when = at("2026-11-15T12:00:00+00:00")?;
    let id = add(&d, &when, "{}")?.id;
    // changed for a day to come, then sooner: the line that keeps the days between ends sooner
    change(
        &d,
        &when,
        id,
        r#"{"times": ["20:00"], "start": "2026-12-01"}"#,
    )?;
    let whole = body_of(&d, 2)?;
    let mut body = whole.clone();
    body.insert("days", json(r#"["xx"]"#)?);
    put_body(&d, 2, Value::Object(body.clone()))?;
    let was = rev(&d, &when, id)?;
    let sooner = r#"{"times": ["20:00"], "start": "2026-11-20"}"#;
    let call = when.by(EDITOR);
    let done = reminders::change(&d, &call, P, id, &daily(sooner)?, Some(&was));
    assert!(unreadable(done));
    assert!(body_of(&d, 2)? == body && rev(&d, &when, id)? == was);
    put_body(&d, 2, Value::Object(whole))?;
    change(&d, &when, id, sooner)?;
    Ok(())
}

/// Nor is it lost where nothing would be left of it
#[test]
fn a_kept_line_that_isn_t_whole_isn_t_removed_by_a_change() -> Made<()> {
    let d = made("meds-kept-lost", Edition::Server)?;
    let when = at("2026-11-15T12:00:00+00:00")?;
    let id = add(&d, &when, r#"{"start": "2026-11-15"}"#)?.id;
    change(
        &d,
        &when,
        id,
        r#"{"times": ["20:00"], "start": "2026-12-01"}"#,
    )?;
    let whole = body_of(&d, 2)?;
    let mut body = whole.clone();
    body.insert("tz", json("5")?);
    put_body(&d, 2, Value::Object(body.clone()))?;
    let was = rev(&d, &when, id)?;
    let now = r#"{"times": ["20:00"], "start": "2026-11-15"}"#;
    let call = when.by(EDITOR);
    let done = reminders::change(&d, &call, P, id, &daily(now)?, Some(&was));
    assert!(unreadable(done));
    assert!(body_of(&d, 2)? == body && rev(&d, &when, id)? == was);
    put_body(&d, 2, Value::Object(whole))?;
    assert_eq!(change(&d, &when, id, now)?.removed, [2]);
    Ok(())
}

/// Whose clock a new line would be on isn't known where the person's time zone can't be read
#[test]
fn a_line_isn_t_set_on_a_clock_that_isn_t_known() -> Made<()> {
    let d = made("meds-zone-unread", Edition::Server)?;
    let when = at("2026-11-15T12:00:00+00:00")?;
    setting(&d, Some(EDITOR), "dates.timeZone", "made up")?;
    let done = reminders::add(&d, &when.by(EDITOR), P, &daily(r#"{"tz": null}"#)?);
    assert!(unreadable(done));
    assert!(spans(&d, &when)?.is_empty());
    // one that says its own is set
    add(&d, &when, "{}")?;
    Ok(())
}

#[test]
fn a_medicine_s_name_is_in_no_debug_text() {
    let left = LeftOut {
        id: Some(4),
        med: Some("fictionol".to_owned()),
    };
    assert_eq!(format!("{left:?}"), "LeftOut(Some(4))");
}

// ------------------------------------------------------------ on a phone, and who may

#[test]
fn a_phone_keeps_six_decimals_and_its_own_zone() -> Made<()> {
    let d = made("meds-phone", Edition::Phone)?;
    let mut when = at("2026-11-15T12:00:00+00:00")?;
    when.zone = Zone::named("Asia/Kolkata").ok_or("a zone")?;
    let call = when.by(EDITOR);
    let of_amount = |n: f64| -> Made<Line> {
        Ok(Line {
            amounts: Some(vec![Some(Amount {
                amount: Some(n),
                unit: None,
            })]),
            tz: None,
            ..daily("{}")?
        })
    };
    let saved = reminders::add(&d, &call, P, &of_amount(1.123_456)?)?.value;
    assert_eq!(of(&saved.line, "tz"), "\"Asia/Kolkata\"");
    let done = reminders::add(&d, &call, P, &of_amount(1.123_456_7)?);
    assert_eq!(
        words(done)?,
        (
            Kind::Wrong,
            "The amount has more decimals than are kept (6).".to_owned()
        )
    );
    count(&d, &when, "2026-11-10", 1.123_456)?;
    let done = count(&d, &when, "2026-11-10", 1.123_456_7);
    assert_eq!(
        words(done)?,
        (
            Kind::Wrong,
            "An amount has more decimals than are kept (6).".to_owned()
        )
    );
    let now = supply::standing(&d, &call, P, "fictionol")?;
    let counts = now.supply.first().map(|x| of(x, "counts"));
    assert!(counts.is_some_and(|counts| counts.contains("1.123456,")));
    // a server keeps an amount as it was given, and its days are UTC's where nobody chose a zone
    let d = made("meds-phone-not", Edition::Server)?;
    let saved = reminders::add(&d, &call, P, &of_amount(1.123_456_7)?)?.value;
    assert_eq!(of(&saved.line, "tz"), "\"UTC\"");
    assert!(of(&saved.line, "amounts").contains("1.1234567"));
    Ok(())
}

type Act<'a> = (&'a str, &'a dyn Fn(&Call<'_>) -> Result<(), ActionError>);

#[test]
fn the_role_is_asked_where_it_is_written() -> Made<()> {
    let d = server("meds-role")?;
    fill(&d)?;
    let when = at("2026-11-15T12:00:00+00:00")?;
    let id = add(&d, &when, "{}")?.id;
    count(&d, &when, "2026-11-10", 12.0)?;
    let was = rev(&d, &when, id)?;
    let counts = supply::standing(&d, &when.by(EDITOR), P, "fictionol")?;
    let supply_was = counts.supply.first().map(|x| of(x, "rev").replace('"', ""));
    let (new, set) = (
        daily(r#"{"times": ["20:00"]}"#)?,
        numbers(&object(r#"{"med": "fictionol", "lead": 9}"#)?),
    );
    let off = Switch {
        on: Some(false),
        paused: None,
    };
    let acts: [Act<'_>; 7] = [
        ("add", &|c| reminders::add(&d, c, P, &new).map(|_| ())),
        ("change", &|c| {
            reminders::change(&d, c, P, id, &new, Some(&was)).map(|_| ())
        }),
        ("switch", &|c| {
            reminders::switch(&d, c, P, id, off).map(|_| ())
        }),
        ("remove", &|c| reminders::remove(&d, c, P, id).map(|_| ())),
        ("set", &|c| {
            supply::set(&d, c, P, &set, supply_was.as_deref()).map(|_| ())
        }),
        ("add count", &|c| {
            let sent = Count {
                med: "fictionol".to_owned(),
                day: "2026-11-11".to_owned(),
                amount: Some(1.0),
                unit: Some("ml".to_owned()),
            };
            supply::add_count(&d, c, P, &sent).map(|_| ())
        }),
        ("remove count", &|c| {
            supply::remove_count(&d, c, P, "fictionol", 0, supply_was.as_deref()).map(|_| ())
        }),
    ];
    let role = |role: &str| {
        raw::change(
            d.store(),
            &[Change::Update {
                table: "memberships".to_owned(),
                key: vec![("user_id".to_owned(), Cell::Int(EDITOR.0))],
                cells: vec![("role".to_owned(), Cell::Text(role.to_owned()))],
            }],
        )
    };
    let (lines, supplies) = (stored(&d, "med_reminders")?, stored(&d, "med_supply")?);
    for (name, act) in acts {
        role("editor")?;
        let asked = Flag::new(false);
        // the first look has its rows fixed before the role is changed: only the write sees it
        let still = |r: &Read<'_>| {
            if !asked.replace(true) {
                r.meta("made-up")?;
                role("viewer")?;
            }
            Ok(())
        };
        let call = Call {
            still: &still,
            ..when.by(EDITOR)
        };
        let done = act(&call);
        assert!(
            matches!(done, Err(ActionError::Denied(Denied::NeedsRole(_)))),
            "{name}: {done:?}"
        );
        assert!(asked.get());
    }
    assert!(stored(&d, "med_reminders")? == lines && stored(&d, "med_supply")? == supplies);
    Ok(())
}

#[test]
fn a_viewer_is_told_so_before_what_was_sent_is_looked_at() -> Made<()> {
    let d = made("meds-viewer", Edition::Server)?;
    let when = at("2026-11-15T12:00:00+00:00")?;
    let wrong = daily(r#"{"med": "nothing"}"#)?;
    let nothing = || "nothing".to_owned();
    for (user, member) in [(UserId(3), true), (UserId(9), false)] {
        let call = when.by(user);
        let count = Count {
            med: nothing(),
            day: nothing(),
            amount: None,
            unit: None,
        };
        let numbers = numbers(&object(r#"{"med": "nothing"}"#)?);
        let done = [
            reminders::add(&d, &call, P, &wrong).map(|_| ()),
            reminders::change(&d, &call, P, 999, &wrong, None).map(|_| ()),
            reminders::switch(&d, &call, P, 999, Switch::default()).map(|_| ()),
            reminders::remove(&d, &call, P, 999).map(|_| ()),
            supply::set(&d, &call, P, &numbers, None).map(|_| ()),
            supply::add_count(&d, &call, P, &count).map(|_| ()),
            supply::remove_count(&d, &call, P, "nothing", 0, None).map(|_| ()),
        ];
        for (at, done) in done.into_iter().enumerate() {
            let told = match member {
                true => matches!(done, Err(ActionError::Denied(Denied::NeedsRole(_)))),
                false => matches!(done, Err(ActionError::Denied(Denied::NoProfile))),
            };
            assert!(told, "{at}: {done:?}");
        }
        assert_eq!(reminders::list(&d, &call, P).is_ok(), member);
        assert_eq!(supply::list(&d, &call, P).is_ok(), member);
    }
    Ok(())
}
