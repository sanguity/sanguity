//! A medication's schedule, on what 0.4.2 recorded and where nothing was

mod common;

use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};

use actions::meds::reminders::{self, LeftOut, Line, Saved, Switch};
use actions::{ActionError, By, Call, Desk, Kind};
use pycompat::date::DateTime;
use pycompat::json::{Int, Object, Options, Style, Value};
use pycompat::zone::Zone;
use records::Edition;
use store::raw::{self, Cell, Change};
use store::rows::entries::med_reminders;
use store::rows::install::settings as rows_of;
use store::rows::{ProfileId, UserId};
use store::sealed::Kept;
use store::tx::Read;

use common::Made;
use common::acts::meds::{area, line};
use common::desk::open;
use common::held;
use common::replay::replay;
use common::rows::{lines, read, write};

const P: ProfileId = ProfileId(1);
const OWNER: UserId = UserId(1);
const EDITOR: UserId = UserId(2);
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
    Ok(())
}

// ------------------------------------------------------------ what can't be read

fn unreadable<T>(done: Result<T, ActionError>) -> bool {
    matches!(done, Err(ActionError::Unreadable))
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
        match edition {
            Edition::Server => {
                assert_eq!(times, ["[]"]);
                assert!(listed.left_out.is_empty());
                // it is paused as it is, and its times are neither changed nor lost
                let pause = Switch {
                    on: None,
                    paused: Some(true),
                };
                reminders::switch(&d, &call, P, id, pause)?;
            }
            Edition::Phone => {
                assert!(times.is_empty());
                let left = LeftOut {
                    id: Some(id),
                    med: Some("fictionol".to_owned()),
                };
                assert_eq!(listed.left_out, [left]);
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
        ("days", r#""mo""#),
        ("days", "[1]"),
        ("from", "20261101"),
        ("from", r#""soon""#),
        ("until", "5"),
        ("until", r#""later""#),
        ("tz", "5"),
        ("dose", "[5]"),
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
        let was = rev(&d, &when, id)?;
        let sent = daily(r#"{"times": ["20:00"]}"#)?;
        let done = reminders::change(&d, &when.by(EDITOR), P, id, &sent, Some(&was));
        assert!(unreadable(done), "{key} {value}");
        assert!(body_of(&d, id)? == body, "{key} {value}");
    }
    // what a line from before had no amounts, and one with nothing but what it must have, are whole
    let mut body = whole;
    for key in ["amounts", "until", "dose", "answered", "asneeded"] {
        body.remove(key);
    }
    put_body(&d, id, Value::Object(body))?;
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
