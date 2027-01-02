//! A medication's schedule, on what 0.4.2 recorded and where nothing was

mod common;

use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};

use actions::meds::reminders::{self, Line, Saved, Switch};
use actions::{ActionError, By, Call, Desk, Kind};
use pycompat::date::DateTime;
use pycompat::json::{Int, Object, Options, Style, Value};
use pycompat::zone::Zone;
use records::Edition;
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

// ------------------------------------------------------------ limits and switches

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
