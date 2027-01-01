//! Reminder schedules, and what a row that is damaged leaves of the others

mod common;

use common::canon::dumps;
use common::recorded::parsed;
use pycompat::json::Value;
use records::meds::schedule::listing;
use records::snapshot::rows::MedReminderRow;
use records::{Edition, LogicError};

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

fn field<'a>(line: &'a Value, key: &str) -> Option<&'a Value> {
    match line {
        Value::Object(line) => line.get(key),
        _ => None,
    }
}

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
    assert!(got.iter().all(|line| field(line, "filed").is_none()));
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
        assert_eq!(field(line, "times"), Some(&none));
        assert_eq!(field(line, "amounts"), Some(&none));
    }
    Ok(())
}
