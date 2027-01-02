//! What is due to be said, and the medication log's sentences, against what 0.4.2 finds of the same
//! (`python3 tools/pycompat_data.py records_due`) and against the recorded reminders

#[path = "common/assembly.rs"]
mod assembly;
mod common;
#[path = "common/notices.rs"]
mod notices;

use std::collections::BTreeSet;

use common::recorded::{cases, world};
use notices::{
    Notices, at, field, ids, int, items, line, lines, number, own, string, tables, text,
};
use pycompat::date::{Date, DateTime};
use pycompat::json::Value;
use pycompat::text::{first, lower};
use pycompat::zone::Zone;
use records::error::{LogicError, Table};
use records::meds::doses::{Counts, MedLog, ScheduleCounts};
use records::meds::due::{
    DoseTimes, Due, DueNow, Kind, Moment, dose_times, doses_wanted, due, open_doses, still_due,
};
use records::meds::supply::Unread;
use records::snapshot::records::Records;
use records::snapshot::rows::NotifySentRow;

// a test program uses the helpers it needs; naming the others keeps them from being reported as unused
const _: fn() = || {
    let _ = (
        assembly::person,
        assembly::import,
        assembly::event,
        assembly::put_together,
    );
};

const DUE: &str = include_str!("data/records_due.tsv");
const DAYS: i64 = 18;

/// A table row's profile: its rows, watch summary, instant, day and the server's zone
fn profile(args: &Value) -> Result<Notices, String> {
    Notices::new(
        at(args, 0),
        at(args, 1).clone(),
        text(at(args, 2)),
        text(at(args, 3)),
        text(at(args, 4)),
    )
}

fn moment(m: &Moment) -> Value {
    Value::Array(vec![
        int(m.line),
        string(&m.day.isoformat()),
        string(&m.time),
        int(m.at),
    ])
}

fn moments(all: &[Moment]) -> Value {
    Value::Array(all.iter().map(moment).collect())
}

fn told(of: &Notices) -> Result<Vec<Due>, String> {
    due(
        &of.medicines(),
        &Unread::default(),
        &of.rows,
        &ids(),
        &of.world.ctx(),
    )
    .map(|now| now.due)
    .map_err(|e| e.to_string())
}

/// What is to be made, as (kind, key, user), in the keys' order
fn made(all: &[Due]) -> BTreeSet<(String, String, i64)> {
    let kind = |k| match k {
        Kind::Doses => "doses",
        Kind::Refills => "refills",
    };
    all.iter()
        .map(|d| (kind(d.kind).to_owned(), d.key.clone(), d.user))
        .collect()
}

#[test]
fn due_matches_python() -> Result<(), String> {
    let rows = lines(DUE, "due");
    assert!(rows.len() >= 150);
    let (mut open_count, mut new_count) = (0, 0);
    for (line, args, theirs) in rows {
        let said = |e: String| format!("line {line}: {e}");
        let of = profile(&args).map_err(said)?;
        let ctx = of.world.ctx();
        let since = number(at(&args, 5));
        let all = dose_times(&of.rows, &ctx, since, of.stamp())
            .map_err(|e| said(e.to_string()))?
            .moments;
        assert_eq!(moments(&all), *at(&theirs, 0), "line {line}");
        let open =
            open_doses(&of.medicines(), &of.rows, &ctx, &all).map_err(|e| said(e.to_string()))?;
        assert_eq!(moments(&open), *at(&theirs, 1), "line {line}");
        let got = told(&of).map_err(said)?;
        let new: BTreeSet<_> = items(at(&theirs, 2))
            .iter()
            .map(|n| {
                (
                    text(at(n, 0)).to_owned(),
                    text(at(n, 1)).to_owned(),
                    number(at(n, 2)),
                )
            })
            .collect();
        assert_eq!(made(&got), new, "line {line}");
        assert_eq!(got.len(), new.len(), "line {line}");
        assert!(got.iter().all(|d| d.profile == 1), "line {line}");
        for still in items(at(&theirs, 3)) {
            let key = text(at(still, 0));
            let got = still_due(&of.medicines(), &of.rows, &ctx, key);
            assert_eq!(Value::Bool(got), *at(still, 1), "line {line}: {key}");
        }
        open_count += open.len();
        new_count += new.len();
    }
    assert!(
        open_count > 100 && new_count > 25,
        "{open_count} {new_count}"
    );
    Ok(())
}

#[test]
fn due_as_recorded() -> Result<(), String> {
    let (mut compared, mut counted) = (0, 0);
    for case in cases("reminders").map_err(|e| e.to_string())? {
        let Some(rows) = common::recorded::rows(&case)? else {
            continue;
        };
        let theirs = case.value("reminders")?;
        let world = world(&case)?;
        let put = notices::together(&rows, &world).map_err(|e| format!("{}: {e}", case.id))?;
        let watch = notices::recorded_watch(&case, &rows)?;
        let of = Notices {
            rows,
            world,
            watch,
            put,
            none: Records::default(),
        };
        let ctx = of.world.ctx();
        let said = |e: LogicError| format!("{}: {e}", case.id);
        let recorded = |name| {
            let all = items(field(&theirs, name)).iter().map(|m| {
                let at = match field(m, "at") {
                    // a time with no fraction
                    Value::Float(at) => int(format!("{at:.0}").parse().unwrap_or_default()),
                    at => at.clone(),
                };
                let parts = ["line", "day", "time"].map(|k| field(m, k).clone());
                Value::Array(parts.into_iter().chain([at]).collect())
            });
            common::canon::dumps(&Value::Array(all.collect()))
        };
        // a day at a time, as they were recorded, by a clock that stood at the case's instant or some seconds past it:
        // which of the two shows in a time that falls on the turn of a day
        let mut matched = None;
        for past in [0, 30] {
            let (mut all, mut open) = (Vec::new(), Vec::new());
            for i in 0..DAYS {
                let since = of.stamp() + past - (DAYS - i) * 86_400;
                let due = dose_times(&of.rows, &ctx, since, since + 86_399)
                    .map_err(said)?
                    .moments;
                open.extend(open_doses(&of.medicines(), &of.rows, &ctx, &due).map_err(said)?);
                all.extend(due);
            }
            if common::canon::dumps(&moments(&all)) == recorded("moments") {
                matched = Some((all, open));
                break;
            }
        }
        let (all, open) = matched.ok_or_else(|| format!("{}: other moments", case.id))?;
        assert_eq!(
            common::canon::dumps(&moments(&open)),
            recorded("open"),
            "{} open",
            case.id
        );
        for row in items(field(&theirs, "sent")) {
            if text(field(row, "kind")) == "doses" {
                let got = still_due(&of.medicines(), &of.rows, &ctx, text(field(row, "key")));
                assert_eq!(Value::Bool(got), *field(row, "still"), "{}", case.id);
            }
        }
        counted += all.len();
        compared += 1;
    }
    assert!(compared > 10 && counted > 100, "{compared} {counted}");
    Ok(())
}

/// The instant a step of the sender's ran at
fn instant(stamp: &Value) -> Result<DateTime, String> {
    let seconds = match stamp {
        Value::Float(seconds) => format!("{seconds:.0}").parse().map_err(|_| "no instant")?,
        other => number(other),
    };
    let day = Date::from_ordinal(719_163 + seconds / 86_400).ok_or("no day")?;
    let (hour, minute, second) = (seconds / 3600 % 24, seconds / 60 % 60, seconds % 60);
    let text = format!(
        "{}T{hour:02}:{minute:02}:{second:02}+00:00",
        day.isoformat()
    );
    DateTime::parse(&text).ok_or_else(|| "no instant".to_owned())
}

fn queued(row: &Value) -> NotifySentRow {
    let whole = |key| number(field(row, key));
    NotifySentRow {
        id: whole("id"),
        key: text(field(row, "key")).into(),
        user_id: whole("user_id"),
        profile_id: Some(whole("profile_id")),
        kind: text(field(row, "kind")).into(),
        state: text(field(row, "state")).into(),
        tries: whole("tries"),
        next_at: whole("next_at"),
        created: whole("created"),
        sent: None,
    }
}

/// A row of `notify_sent`, by what tells it was made
fn sent_as(row: &Value) -> (String, Value) {
    (
        text(field(row, "key")).to_owned(),
        field(row, "created").clone(),
    )
}

#[test]
fn what_the_sender_made_is_due() -> Result<(), String> {
    let mut checked = 0;
    for case in cases("sender").map_err(|e| e.to_string())? {
        let Some(final_rows) = common::recorded::rows(&case)? else {
            continue;
        };
        let theirs = case.value("sender")?;
        let mut world = world(&case)?;
        let watch = notices::recorded_watch(&case, &final_rows)?;
        let mut before: Vec<Value> = Vec::new();
        for step in items(field(&theirs, "steps")) {
            let after = items(field(step, "rows")).to_vec();
            let old: Vec<_> = before.iter().map(sent_as).collect();
            let new: Vec<String> = after
                .iter()
                .filter(|r| !old.contains(&sent_as(r)))
                .map(|r| text(field(r, "key")).to_owned())
                .collect();
            let looked =
                items(field(step, "given")).is_empty() && number(field(step, "returned")) > 0;
            if looked && !new.is_empty() {
                world.now = instant(field(step, "at"))?;
                let mut rows = common::recorded::rows(&case)?.ok_or("no rows")?;
                rows.notify_sent = before.iter().map(queued).collect();
                let put = notices::together(&rows, &world)?;
                let mut seen = common::recorded::world(&case)?;
                seen.now = world.now;
                let of = Notices {
                    rows,
                    world: seen,
                    watch: watch.clone(),
                    put,
                    none: Records::default(),
                };
                let keys: BTreeSet<String> = told(&of)?.into_iter().map(|d| d.key).collect();
                // the recording's rows are the case's last: someone who has since turned them off, or off and on
                // again, isn't among them as they were then
                let opted = |key: &str| {
                    of.rows.notify_optins.iter().any(|o| {
                        key.ends_with(&format!(":{}", o.user_id))
                            && key.starts_with(&*o.kind)
                            && o.created <= of.stamp()
                    })
                };
                // nor is a medicine since marked stopped
                let stopped: Vec<String> = of
                    .medicines()
                    .medications
                    .iter()
                    .filter(|m| m.stop.is_some())
                    .map(|m| format!(":{}:", ids().tag(&m.key)))
                    .collect();
                let as_then =
                    |key: &&String| opted(key) && !stopped.iter().any(|t| key.contains(t));
                for key in new.iter().filter(as_then) {
                    assert!(
                        keys.contains(key),
                        "{}: {} {key} {keys:?}",
                        case.id,
                        text(field(step, "step"))
                    );
                    checked += 1;
                }
            }
            before = after;
        }
    }
    assert!(checked > 5, "{checked}");
    Ok(())
}

#[test]
fn due_keys_match_python() -> Result<(), String> {
    let now = "2026-11-15T14:05:00Z";
    let supply = r#"{"med":"own:1","name":"Examplol","remind":true,"lead":60,"counts":[{"day":"2026-11-14","amount":30,"unit":"tablet"}]}"#;
    let amounts = r#","amounts":[{"amount":1,"unit":"tablet"}]"#;
    let opted =
        |kind: &str| format!(r#"{{"user_id":1,"profile_id":1,"kind":"{kind}","created":1}}"#);
    let sent = |key: &str, created: i64| {
        format!(
            r#"{{"id":1,"key":"{key}","user_id":1,"profile_id":1,"kind":"doses","state":"sent","tries":1,"next_at":1,"created":{created},"sent":null}}"#
        )
    };
    // 09:00 in New York is 14:00 UTC, in seconds since 1970
    let nine = 1_794_751_200;
    let found = |more: Option<String>| -> Result<Vec<String>, String> {
        let mut held = vec![
            (
                "med_reminders",
                vec![line(
                    7,
                    "own:1",
                    r#"["09:00"]"#,
                    "America/New_York",
                    amounts,
                )],
            ),
            ("med_supply", vec![own(1, supply, "")]),
            ("notify_optins", vec![opted("doses"), opted("refills")]),
        ];
        if let Some(row) = more {
            held.push(("notify_sent", vec![row]));
        }
        let of = Notices::new(&tables(&held), Value::Null, now, "2026-11-15", "UTC")?;
        Ok(told(&of)?.into_iter().map(|d| d.key).collect())
    };
    let tag = ids().tag("own:1");
    let dose = format!("doses:1:{nine}:1");
    let refill = format!("refills:1:{tag}:2026-12-14:1");
    assert_eq!(tag.len(), 16);
    assert_eq!(found(None)?, [dose.clone(), refill.clone()]);
    assert_eq!(
        found(Some(sent(&dose, nine)))?,
        std::slice::from_ref(&refill)
    );
    // the key of before 0.3.4, for a row made at or after the moment
    let old = "doses:1:2026-11-15:09:00:1";
    assert_eq!(found(Some(sent(old, nine)))?, std::slice::from_ref(&refill));
    assert_eq!(found(Some(sent(old, nine - 1)))?, [dose, refill]);
    Ok(())
}

#[test]
fn nothing_is_due_while_what_was_sent_cannot_be_read() -> Result<(), String> {
    let mut of = Notices::new(
        &tables(&[]),
        Value::Null,
        "2026-11-15T14:05:00Z",
        "2026-11-15",
        "UTC",
    )?;
    assert_eq!(told(&of), Ok(Vec::new()));
    let wrong = r#"[{"id":1,"key":5,"user_id":1,"profile_id":1,"kind":"doses","state":"sent","tries":1,"next_at":1,"created":1,"sent":null}]"#;
    let mut held = match tables(&[]) {
        Value::Object(held) => held,
        _ => return Err("no tables".to_owned()),
    };
    held.insert("notify_sent", assembly::json(wrong));
    of.rows = notices::rows(&Value::Object(held))?;
    let got = due(
        &of.medicines(),
        &Unread::default(),
        &of.rows,
        &ids(),
        &of.world.ctx(),
    );
    assert_eq!(got, Err(LogicError::Unreadable(Table("notify_sent"))));
    Ok(())
}

#[test]
fn medlog_matches_python() -> Result<(), String> {
    let cases = lines(DUE, "medlog");
    assert!(cases.len() >= 80);
    let (mut shown, mut said_of) = (0, 0);
    for (line, args, theirs) in cases {
        let of = profile(&args).map_err(|e| format!("line {line}: {e}"))?;
        let named = |i| Zone::named(text(at(&args, i)));
        let watch_zone = named(5).unwrap_or_else(Zone::utc);
        let wall = named(6).unwrap_or_else(|| of.world.zone.clone());
        let (from, to) = (text(at(&args, 7)), text(at(&args, 8)));
        let keep = |day: &str| from <= day && day <= to;
        let medicines = of.medicines();
        let log = MedLog::new(medicines, &watch_zone, &wall, &of.world.ctx());
        let kept: Vec<_> = log
            .doses()
            .iter()
            .filter(|d| keep(first(&d.at, 10)))
            .collect();
        let rows = kept.iter().rev().map(|d| {
            let label = match d.status.as_str() {
                "taken" => "Taken",
                "late" => "Taken late",
                _ => "Skipped",
            };
            let cells = [&d.at, first(&d.name, 200), label, &d.note, &d.from];
            Value::Array(cells.iter().map(|c| string(c)).collect())
        });
        assert_eq!(Value::Array(rows.collect()), *at(&theirs, 0), "line {line}");
        let mut keys: Vec<Option<&str>> = Vec::new();
        for d in &kept {
            if !keys.contains(&d.key.as_deref()) {
                keys.push(d.key.as_deref());
            }
        }
        let mut lead = Vec::new();
        for key in keys {
            let its: Vec<_> = kept.iter().filter(|d| d.key.as_deref() == key).collect();
            let medication = medicines
                .medications
                .iter()
                .rev()
                .find(|m| Some(m.key.as_str()) == key && !m.name.is_empty());
            let last = its.last().map_or("", |d| d.name.as_str());
            let name = medication.map_or(last, |m| m.name.as_str());
            let statuses: Vec<&str> = its.iter().map(|d| d.status.as_str()).collect();
            let sentence = log
                .said(key, &statuses, &keep)
                .map_err(|e| format!("line {line}: {e}"))?;
            lead.push((lower(name), string(&format!("{name}: {sentence}"))));
            said_of += 1;
        }
        lead.sort_by(|a, b| a.0.cmp(&b.0));
        let lead = Value::Array(lead.into_iter().map(|(_, l)| l).collect());
        assert_eq!(lead, *at(&theirs, 1), "line {line}");
        shown += kept.len();
    }
    assert!(shown > 100 && said_of > 40, "{shown} {said_of}");
    Ok(())
}

#[test]
fn sentences_match_python() {
    let count = |args: &Value, i| usize::try_from(number(at(args, i))).unwrap_or_default();
    let said = lines(DUE, "said");
    for (line, args, theirs) in &said {
        let n = |i| count(args, i);
        let of = Counts {
            logged: n(0),
            taken: n(1),
            late: n(2),
            skipped: n(3),
        };
        assert_eq!(of.said(), text(theirs), "line {line}");
    }
    let scheduled = lines(DUE, "scheduled");
    for (line, args, theirs) in &scheduled {
        let n = |i| count(args, i);
        let of = ScheduleCounts {
            scheduled: n(0),
            taken: n(1),
            late: n(2),
            skipped: n(3),
            other: n(4),
        };
        assert_eq!(of.said(), text(theirs), "line {line}");
    }
    assert!(said.len() >= 40 && scheduled.len() >= 80);
}

#[test]
fn a_first_day_that_is_no_text_leaves_the_line_out_and_named() -> Result<(), String> {
    let lined =
        line(1, "own:1", r#"["08:00"]"#, "", "").replace(r#""from":"2026-01-01""#, r#""from":5"#);
    let of = Notices::new(
        &tables(&[("med_reminders", vec![lined])]),
        Value::Null,
        "2026-11-15T14:05:00Z",
        "2026-11-15",
        "UTC",
    )?;
    let utc = Zone::utc();
    let log = MedLog::new(of.medicines(), &utc, &utc, &of.world.ctx());
    let got = log.said(Some("own:1"), &[], &|_| true);
    assert_eq!(got, Ok("No doses logged".to_owned()));
    assert_eq!(log.left_out(), [(Table("med_reminders"), 1)]);
    let other = log.said(Some("own:2"), &[], &|_| true);
    assert_eq!(other, Ok("No doses logged".to_owned()));
    Ok(())
}

/// 09:05 in New York, and 09:00 there in seconds since 1970
const FIVE_PAST: &str = "2026-11-15T14:05:00Z";
const NINE: i64 = 1_794_751_200;

/// A line at these times in New York, `more` standing over what it says otherwise
fn held(id: i64, times: &str, more: &str) -> String {
    let amounts = format!(r#","amounts":[{{"amount":1,"unit":"tablet"}}]{more}"#);
    line(id, "own:1", times, "America/New_York", &amounts)
}

/// A profile whose one person asked to be told of doses
fn asked(more: &[(&'static str, Vec<String>)], now: &str) -> Result<Notices, String> {
    let opted = r#"{"user_id":1,"profile_id":1,"kind":"doses","created":1}"#.to_owned();
    let mut all = vec![("notify_optins", vec![opted])];
    all.extend(more.iter().cloned());
    Notices::new(&tables(&all), Value::Null, now, "2026-11-15", "UTC")
}

fn now_due(of: &Notices) -> Result<DueNow, LogicError> {
    due(
        &of.medicines(),
        &Unread::default(),
        &of.rows,
        &ids(),
        &of.world.ctx(),
    )
}

#[test]
fn a_line_that_cant_be_read_is_left_out_and_named() -> Result<(), String> {
    let at = r#"["08:55"]"#;
    let damaged = [
        (at, r#","from":5"#),
        (at, r#","from":["2026-01-01"]"#),
        (at, r#","from":"2026-1-1""#),
        (r#""08:55""#, ""),
        (r#"["08:55",5]"#, ""),
        (r#"["855"]"#, ""),
        (r#"["25:00"]"#, ""),
        (at, r#","days":"su""#),
        (at, r#","days":5"#),
        (at, r#","until":5"#),
        (at, r#","until":["2027-01-01"]"#),
        (at, r#","resumed":"x""#),
        (at, r#","resumed":[["2026-01-01"]]"#),
        (at, r#","med":5"#),
    ];
    for (times, more) in damaged {
        let lines = vec![held(1, times, more), held(2, r#"["09:00"]"#, "")];
        let of = asked(&[("med_reminders", lines)], FIVE_PAST)?;
        let got = now_due(&of).map_err(|e| format!("{times}{more}: {e}"))?;
        let keys: Vec<String> = got.due.into_iter().map(|d| d.key).collect();
        assert_eq!(keys, [format!("doses:1:{NINE}:1")], "{times}{more}");
        assert_eq!(got.left_out, [1], "{times}{more}");
        let wanted = doses_wanted(&of.rows, &of.world.ctx()).map_err(|e| e.to_string())?;
        assert_eq!((wanted.moments.len(), wanted.left_out), (1, vec![1]));
    }
    Ok(())
}

#[test]
fn a_line_that_wouldnt_remind_or_whose_days_are_read_is_not_named() -> Result<(), String> {
    // one taken as needed, and texts in the days a line was turned on again, which are only compared
    let asneeded = held(1, "[]", r#","amounts":[],"asneeded":true"#);
    let resumed = held(2, r#"["09:00"]"#, r#","resumed":[["x","y"]]"#);
    let off = held(3, r#""09:00""#, "").replace(r#""remind":1"#, r#""remind":0"#);
    let paused = held(4, r#""09:00""#, "").replace(r#""paused":0"#, r#""paused":1"#);
    let of = asked(
        &[("med_reminders", vec![asneeded, resumed, off, paused])],
        FIVE_PAST,
    )?;
    let got = now_due(&of).map_err(|e| e.to_string())?;
    assert_eq!((got.due.len(), got.left_out), (1, Vec::new()));
    Ok(())
}

#[test]
fn a_queued_notice_is_told_by_the_lines_that_can_be_read() -> Result<(), String> {
    let typed = r#"{"med":"own:1","name":"Examplol","t":"2026-11-15T09:00","status":"taken","slot":null,"amount":1,"unit":"tablet","asneeded":false,"tz":"America/New_York","note":""}"#;
    // logged at the time it was taken
    let logged = own(1, typed, "").replace(r#""created":1"#, &format!(r#""created":{NINE}"#));
    let good = held(1, r#"["09:00"]"#, "");
    let other = held(2, r#""08:55""#, "").replace("own:1", "own:2");
    let only = held(2, r#""09:00""#, "");
    let later = held(1, r#"["10:00"]"#, "");
    let key = format!("doses:1:{NINE}:1");
    for (lines, taken, still) in [
        (vec![good.clone(), other.clone()], true, false),
        (vec![good, other], false, true),
        (vec![only], true, true),
        (vec![later], false, false),
    ] {
        let mut all = vec![("med_reminders", lines.clone())];
        all.extend(taken.then(|| ("med_doses", vec![logged.clone()])));
        let of = asked(&all, FIVE_PAST)?;
        let got = still_due(&of.medicines(), &of.rows, &of.world.ctx(), &key);
        assert_eq!(got, still, "{lines:?} {taken}");
    }
    Ok(())
}

#[test]
fn the_moments_wanted_come_from_the_rows_alone() -> Result<(), String> {
    let lines = vec![held(1, r#"["09:00"]"#, "")];
    let sent = format!(
        r#"{{"id":1,"key":"doses:1:{NINE}:1","user_id":1,"profile_id":1,"kind":"doses","state":"sent","tries":1,"next_at":1,"created":1,"sent":null}}"#
    );
    let old = format!(
        r#"{{"id":1,"key":"doses:1:2026-11-15:09:00:1","user_id":1,"profile_id":1,"kind":"doses","state":"sent","tries":1,"next_at":1,"created":{NINE},"sent":null}}"#
    );
    for (row, wanted) in [(None, 1), (Some(sent), 0), (Some(old), 0)] {
        let mut held = vec![("med_reminders", lines.clone())];
        held.extend(row.map(|row| ("notify_sent", vec![row])));
        let of = asked(&held, FIVE_PAST)?;
        let got = doses_wanted(&of.rows, &of.world.ctx()).map_err(|e| e.to_string())?;
        assert_eq!(got.moments.len(), wanted);
    }
    // no one asked: nothing is looked at
    let unread = held(2, r#""09:00""#, "");
    let of = Notices::new(
        &tables(&[("med_reminders", vec![lines.concat(), unread])]),
        Value::Null,
        FIVE_PAST,
        "2026-11-15",
        "UTC",
    )?;
    let got = doses_wanted(&of.rows, &of.world.ctx()).map_err(|e| e.to_string())?;
    assert_eq!(got, DoseTimes::default());
    Ok(())
}

#[test]
fn a_clock_that_cant_be_written_is_said() -> Result<(), String> {
    let lines = vec![held(1, r#"["09:00"]"#, "")];
    let of = asked(&[("med_reminders", lines)], "9999-12-31T23:00:00-05:00")?;
    let got = doses_wanted(&of.rows, &of.world.ctx());
    assert_eq!(got, Err(LogicError::Clock));
    Ok(())
}

/// Forty lines, each in a zone of its own and due at the same moment, and a phone with a long history
#[test]
fn many_zones_are_held_against_a_long_history() -> Result<(), String> {
    let utc = Zone::utc();
    let now = DateTime::parse(FIVE_PAST).ok_or("no instant")?;
    let zones: Vec<Zone> = [
        "Pacific/Pago_Pago",
        "Pacific/Honolulu",
        "America/Anchorage",
        "America/Los_Angeles",
        "America/Denver",
        "America/Chicago",
        "America/New_York",
        "America/Halifax",
        "America/Sao_Paulo",
        "America/Noronha",
        "Atlantic/Azores",
        "Europe/London",
        "Europe/Paris",
        "Europe/Athens",
        "Europe/Moscow",
        "Asia/Tehran",
        "Asia/Dubai",
        "Asia/Kabul",
        "Asia/Karachi",
        "Asia/Kolkata",
        "Asia/Kathmandu",
        "Asia/Dhaka",
        "Asia/Yangon",
        "Asia/Bangkok",
        "Asia/Shanghai",
        "Australia/Eucla",
        "Asia/Tokyo",
        "Australia/Darwin",
        "Australia/Sydney",
        "Australia/Lord_Howe",
        "Pacific/Noumea",
        "Pacific/Auckland",
        "Pacific/Chatham",
        "Pacific/Tongatapu",
        "Pacific/Kiritimati",
        "America/Caracas",
        "America/St_Johns",
        "Asia/Vladivostok",
        "Africa/Cairo",
        "UTC",
    ]
    .iter()
    .filter_map(|name| Zone::named(name))
    .collect();
    assert_eq!(zones.len(), 40);
    let at = now.to_utc().and_then(|t| utc.local(&t)).ok_or("no time")?;
    let mut lines = Vec::new();
    for (id, zone) in (1..).zip(&zones) {
        let wall = zone.local(&at).ok_or("no wall time")?;
        let past = (u32::from(wall.hour) * 60 + u32::from(wall.minute) + 1435) % 1440;
        let times = format!(r#"["{:02}:{:02}"]"#, past / 60, past % 60);
        lines.push(held(id, &times, "").replace("America/New_York", zone.name()));
    }
    // a year of doses before, then as many at the moment as asked for
    let history = |taken: usize| {
        let old = (0..3650).map(|i| {
            let (month, day) = (1 + i % 10, 1 + i % 28);
            format!(r#"["2025-{month:02}-{day:02}T14:00:00Z","Examplol","taken",1,"tablet","app"]"#)
        });
        let new = (0..taken)
            .map(|_| r#"["2026-11-15T14:00:00Z","Examplol","taken",1,"tablet","app"]"#.to_owned());
        let all: Vec<String> = old.chain(new).collect();
        assembly::json(&format!(
            r#"{{"tz":"UTC","med_doses":[{}]}}"#,
            all.join(",")
        ))
    };
    for (taken, open) in [(39, 40), (40, 0)] {
        let mut of = asked(&[("med_reminders", lines.clone())], FIVE_PAST)?;
        of.watch = history(taken);
        let wanted = doses_wanted(&of.rows, &of.world.ctx()).map_err(|e| e.to_string())?;
        assert_eq!(wanted.moments.len(), 40);
        let got = open_doses(&of.medicines(), &of.rows, &of.world.ctx(), &wanted.moments)
            .map_err(|e| e.to_string())?;
        assert_eq!(got.len(), open, "{taken}");
    }
    Ok(())
}
