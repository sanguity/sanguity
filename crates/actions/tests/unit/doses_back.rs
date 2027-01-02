//! What an export's doses become here

use pycompat::date::DateTime;
use pycompat::json::{Int, Object, Value};
use pycompat::zone::Zone;
use records::Edition;
use store::activity::System;
use store::rows::ProfileId;
use store::rows::entries::med_doses;
use store::rows::people::Role;
use store::sealed::Kept;

use super::super::from_export;
use super::{Brought, Held, held_against, load_back};
use crate::call::{By, Call};
use crate::common::Made;
use crate::common::desk::open;
use crate::common::rows::{member, profile, read, user, write};
use crate::common::table::{held, json, object, string, written};
use crate::done::ActionError;
use crate::imports::back::Back;
use crate::settings::{self, Was, Whose};
use crate::uploads::Written;

const TABLE: &str = include_str!("../data/meds_doses.tsv");

fn text(said: String) -> String {
    written(&Value::Str(said))
}

/// What one line of the table comes to here
fn came(name: &str, args: &[Value]) -> Made<String> {
    Ok(match (name, args) {
        ("until", [body, now, zone]) => {
            let (now, zone) = (string(Some(now)), string(Some(zone)));
            let zone = zone.and_then(|zone| Zone::named(&zone)).ok_or("a zone")?;
            match held_against(object(body)?, &now.ok_or("a time")?, &zone) {
                Held::AsItIs => text("as it is".to_owned()),
                Held::Ahead => text("ahead".to_owned()),
                Held::Beside(body) => written(&body.map_or(Value::Null, Value::Object)),
            }
        }
        _ => return Err(format!("no such line: {name}").into()),
    })
}

#[test]
fn each_is_held_against_the_clock_as_0_4_2_does() -> Made<()> {
    let lines = TABLE.lines().filter(|line| line.starts_with("until\t"));
    let asked = held(&lines.collect::<Vec<_>>().join("\n"), came)?;
    assert!(asked.get("until").is_some_and(|n| *n > 200), "{asked:?}");
    Ok(())
}

const TOKYO: &str = "Asia/Tokyo";

fn brought(more: &str) -> Made<Brought> {
    let dose = format!(
        r#"{{"id":9,"med":"examplol","name":"Examplol","t":"2026-11-15T08:00","status":"taken","by":"robin","at":1794700000{more}}}"#
    );
    Ok(from_export(&json(&dose)?, Edition::Phone)?)
}

/// The rows a load leaves, and what it counts that isn't nothing
fn loaded(
    test: &str,
    until: Option<&str>,
    doses: &[Brought],
    had: &[(&str, i64)],
) -> Made<(Vec<String>, String)> {
    let edition = match until {
        Some(_) => Edition::Phone,
        None => Edition::Server,
    };
    let d = open(test, edition, false)?;
    let p = profile(&d, "Made Up")?;
    let other = profile(&d, "Another")?;
    let zone = Zone::named("America/New_York").ok_or("a zone")?;
    let call = Call {
        by: By::Program(System::CommandLine),
        still: &|_| Ok(()),
        now: DateTime::parse("2026-11-15T12:00:00+00:00").ok_or("a time")?,
        zone: &zone,
    };
    write(&d, |w| {
        for (owner, by, at) in
            had.iter()
                .map(|(by, at)| (p, *by, *at))
                .chain([(other, "robin", 1_794_700_000)])
        {
            let new = med_doses::New {
                id: None,
                body: &Kept(Value::Object(Object::new())),
                created_by: None,
                created_name: by,
                created: at,
                changed_by: None,
                changed_name: None,
                changed: None,
            };
            med_doses::insert(w, owner, &new)?;
        }
        Ok(())
    })?;
    let photo = |_: &str| None;
    let done = d.store().write(
        |_| Ok::<_, ActionError>(()),
        |w| {
            let mut files = Written::of(w);
            let until = until.map(Into::into);
            let mut back = Back::new(&d, p, &call, &photo, &mut files, None, until);
            load_back(w, &mut back, doses)?;
            Ok(back.counts.object())
        },
    )?;
    let counted = done.value.iter();
    let counted: Vec<String> = counted
        .filter(|(_, n)| **n != Value::Int(Int::Small(0)))
        .map(|(name, n)| format!("{} {}", name.as_str(), written(n)))
        .collect();
    let rows = read(&d, |r| {
        let rows = med_doses::of_profile(r, ProfileId(p.0))?.skip(had.len());
        rows.map(|row| {
            let row = row?;
            let body = r.open(&row.body).map_or(Value::Null, |body| body.0);
            let changed = row.changed.map(|by| (by.user, by.name, by.at));
            let made = (row.made.user, row.made.name, row.made.at);
            Ok(format!("{made:?} {changed:?} {}", written(&body)))
        })
        .collect()
    })?;
    Ok((rows, counted.join(", ")))
}

const BODY: &str = r#"{"med":"examplol","name":"Examplol","t":"2026-11-15T08:00","status":"taken","note":"","slot":null,"amount":null,"unit":""}"#;

#[test]
fn an_exports_doses_are_put_back_once() -> Made<()> {
    let doses = [
        brought("")?,
        // the same person's at the same moment: the first is the profile's own, whatever was changed in it since
        brought(r#","changed":1794700500,"changed_by":"sam""#)?,
        brought(r#","by":"sam""#)?,
        // with no moment of its own it is never here already
        brought(r#","at":"soon""#)?,
        brought(r#","at":1794700000.0,"changed":true,"changed_by":"""#)?,
        brought(r#","at":253370764799,"changed_by":5"#)?,
        brought(r#","at":253370764800"#)?,
    ];
    let (rows, counted) = loaded("doses-back", None, &doses, &[("robin", 1_794_700_000)])?;
    let now = 1_794_744_000;
    let row =
        |by: &str, at: i64, changed: &str| format!(r#"(None, "{by}", {at}) {changed} {BODY}"#);
    assert_eq!(
        rows,
        [
            row(
                "robin",
                1_794_700_000,
                r#"Some((None, Some("sam"), Some(1794700500)))"#
            ),
            row("sam", 1_794_700_000, "None"),
            row("robin", now, "None"),
            row("robin", now, "None"),
            row("robin", 253_370_764_799, "None"),
            row("robin", now, "None"),
        ]
    );
    assert_eq!(counted, "doses 6, here 1");
    Ok(())
}

#[test]
fn who_made_an_exports_dose_is_kept_so_long() -> Made<()> {
    let by = "é".repeat(201);
    let dose = brought(&format!(r#","by":"{by}","changed_by":"{by}","changed":5"#))?;
    let (rows, _) = loaded("doses-back-long", None, &[dose], &[])?;
    let kept = "é".repeat(200);
    assert!(
        rows.iter()
            .all(|row| row.contains(&format!("\"{kept}\"")) && !row.contains(&by)),
    );
    assert_eq!(rows.len(), 1);
    Ok(())
}

/// A phone's person is never given a dose that hasn't come: one ahead of their clock, on the clock it was logged by, is
/// left out; one for a time hours ahead comes beside the schedule, and a skipped one not at all
#[test]
fn until_ahead_beside_and_hours_off() -> Made<()> {
    let until = Some("2026-11-15T07:00");
    let doses = [
        brought(r#","t":"2026-11-15T07:00""#)?,
        brought(r#","t":"2026-11-15T07:01""#)?,
        // 19:00 in Tokyo is 05:00 here, and 21:01 a minute ahead
        brought(&format!(r#","t":"2026-11-15T19:00","tz":"{TOKYO}""#))?,
        brought(&format!(r#","t":"2026-11-15T21:01","tz":"{TOKYO}""#))?,
        // for a time two hours on, and one a minute more
        brought(r#","t":"2026-11-15T06:00","slot":"09:00""#)?,
        brought(r#","t":"2026-11-15T06:00","slot":"09:01""#)?,
        brought(r#","t":"2026-11-15T06:00","slot":"09:01","status":"late","tz":"UTC""#)?,
        brought(r#","t":"2026-11-15T06:00","slot":"09:01","status":"skipped""#)?,
    ];
    let (rows, counted) = loaded("doses-back-until", until, &doses, &[])?;
    let bodies: Vec<&str> = rows
        .iter()
        .filter_map(|row| row.split_once(" None ").map(|(_, body)| body))
        .collect();
    let body = |t: &str, slot: &str| {
        BODY.replace("2026-11-15T08:00", t)
            .replace(r#""slot":null"#, &format!(r#""slot":{slot}"#))
    };
    let and =
        |body: String, more: &str| body.replace(r#""unit":""}"#, &format!(r#""unit":"",{more}}}"#));
    assert_eq!(
        bodies,
        [
            body("2026-11-15T07:00", "null"),
            and(body("2026-11-15T19:00", "null"), r#""tz":"Asia/Tokyo""#),
            body("2026-11-15T06:00", r#""09:00""#),
            and(body("2026-11-15T06:00", "null"), r#""asneeded":true"#),
            // 07:00 here is 12:00 by the clock that one was logged by
            and(
                body("2026-11-15T06:00", r#""09:01""#).replace("taken", "late"),
                r#""tz":"UTC""#
            ),
        ]
    );
    assert_eq!(counted, "doses 5, dosesAhead 2, dosesFar 2, dosesBeside 1");
    // with no such time nothing is held against the clock
    let (rows, counted) = loaded("doses-back-any", None, &doses, &[])?;
    assert_eq!((rows.len(), counted.as_str()), (8, "doses 8"));
    Ok(())
}

/// The clock an export's doses are held against is the one of whoever loads it
#[test]
fn until_is_on_the_clock_of_who_loads() -> Made<()> {
    let d = open("doses-back-person", Edition::Phone, false)?;
    let p = profile(&d, "Made Up")?;
    let robin = user(&d, "robin", false)?;
    member(&d, p, robin, Role::Owner)?;
    let zone = Zone::named("America/New_York").ok_or("a zone")?;
    let call = Call {
        by: By::Person {
            user: robin,
            name: "robin",
            session: None,
            ip: None,
        },
        still: &|_| Ok(()),
        now: DateTime::parse("2026-11-15T12:00:00+00:00").ok_or("a time")?,
        zone: &zone,
    };
    let chosen = Value::Str(TOKYO.to_owned());
    let whose = Whose::Person(robin);
    settings::set(&d, &call, whose, "dates.timeZone", &chosen, Was::default())?;
    // 19:00 in Tokyo has not come there at 07:00, and was 05:00 in New York
    let doses = [brought(&format!(
        r#","t":"2026-11-15T19:00","tz":"{TOKYO}""#
    ))?];
    let photo = |_: &str| None;
    let done = d.store().write(
        |_| Ok::<_, ActionError>(()),
        |w| {
            let mut files = Written::of(w);
            let until = Some("2026-11-15T07:00".into());
            let mut back = Back::new(&d, p, &call, &photo, &mut files, None, until);
            load_back(w, &mut back, &doses)?;
            Ok(back.counts.object())
        },
    )?;
    let ahead = done.value.get("dosesAhead");
    assert_eq!(ahead.map(written).as_deref(), Some("1"));
    Ok(())
}
