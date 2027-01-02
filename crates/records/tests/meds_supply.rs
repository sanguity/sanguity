//! What is left of a medication, against what 0.4.2 counts of the same (`python3 tools/pycompat_data.py records_fills`)
//! and against the recorded counts

#[path = "common/assembly.rs"]
mod assembly;
mod common;
#[path = "common/schedules.rs"]
mod schedules;

use assembly::{held, put_together, rev};
use common::recorded::{Case, World, cases, files, same};
use pycompat::date::{Date, DateTime};
use pycompat::json::{Int, Value};
use pycompat::zone::Zone;
use records::Edition;
use records::assemble::Mode;
use records::error::Table;
use records::meds::doses::{Entry, PhoneDose, PhoneMed, phone_doses, schedule_counts, scheduled};
use records::meds::list::{Fill, Med, gaps};
use records::meds::schedule::{Course, Line, lines as lines_of, listing};
use records::meds::supply::{
    Merged, Profile, Supply, Unread, doses_unread, estimate, lead_of, merge, norm_unit, parse_qty,
    phoned, remind_day, remind_due, remind_unread,
};
use records::snapshot::ctx::{Attached, FileRef, Settings};
use records::snapshot::records::Map;
use records::snapshot::rows::{MedReminderRow, Rows};
use schedules::{
    alike, at, dated, field, items, maybe, medications, object, string, table, text, typed, zone,
};

// a test program uses the helpers it needs; naming the others keeps them from being reported as unused
const _: fn() = || {
    let _ = (
        assembly::person,
        assembly::import,
        assembly::event,
        schedules::count,
    );
};

const FILLS: &str = include_str!("data/records_fills.tsv");
const AMOUNTS: &str = include_str!("data/records_amounts.tsv");

#[test]
fn quantities_match_python() {
    let rows = table(AMOUNTS, "qty");
    assert!(rows.len() > 30);
    for (line, args, theirs) in rows {
        let written = text(at(&args, 0));
        let got = parse_qty(written).map_or(Value::Null, |(n, unit)| {
            Value::Array(vec![Value::Float(n), string(&unit)])
        });
        assert!(alike(&got, at(&theirs, 0)), "line {line}: quantity");
        assert_eq!(
            norm_unit(written),
            text(at(&theirs, 1)),
            "line {line}: unit"
        );
    }
}

/// A fill as the table writes one
fn fill(v: &Value) -> Fill {
    let said = |key: &str| match field(v, key) {
        Value::Str(s) => Some(s.clone()),
        _ => None,
    };
    let supply = field(v, "supply");
    Fill {
        t: text(field(v, "t")).to_owned(),
        id: match field(v, "id") {
            Value::Int(Int::Small(n)) => *n,
            _ => 0,
        },
        title: text(field(v, "title")).to_owned(),
        pharmacy: said("pharmacy"),
        supply: (*supply != Value::Null).then(|| supply.clone()),
        quantity: said("quantity"),
        void: said("void").map(|_| "denied"),
    }
}

fn written(merged: &[Merged]) -> Value {
    Value::Array(merged.iter().map(|m| object(m.write())).collect())
}

#[test]
fn fills_are_merged_as_python_merges_them() -> Result<(), String> {
    let rows = table(FILLS, "merge");
    assert!(rows.len() >= 200);
    for (line, args, theirs) in rows {
        let today = Date::parse(text(at(&args, 0))).ok_or("no day")?;
        let fills: Vec<Fill> = items(at(&args, 1)).iter().map(fill).collect();
        assert!(
            alike(&written(&merge(&fills, today)), &theirs),
            "line {line}"
        );
    }
    Ok(())
}

/// One estimate of the table's arguments: the counts, and the medications they're of
fn estimated(args: &Value) -> Result<(Vec<Supply>, Date), String> {
    let world = dated(text(at(args, 0)), *at(args, 1) == Value::Bool(true))?;
    let there = zone(text(at(args, 2)))?;
    let meds = medications(at(args, 3), at(args, 4), at(args, 5), &world)?;
    let lines = lines_of(items(at(args, 6)));
    let doses = typed(at(args, 7), &world)?;
    let phone = phone_doses(at(args, 8), None);
    let lead = match at(args, 10) {
        Value::Int(Int::Small(n)) => *n,
        _ => return Err("no lead".to_owned()),
    };
    let of = Profile {
        medications: &meds,
        lines: &lines,
        doses: &doses,
        phone: &phone,
        own: items(at(args, 9)),
        unread: Unread::default(),
    };
    Ok((estimate(&of, world.today, lead, &there), world.today))
}

/// The lines of the table, and the medication in each, one of whose counts is of a day there isn't, or of a day written
/// otherwise than YYYY-MM-DD. 0.4.2 goes by its other counts in the first three, which may say too much is left, and in
/// the rest finds no fill. Here what is left isn't known, and that is said
const UNDATED: [(&str, usize, &str); 8] = [
    ("counted", 231, "examplol"),
    ("estimate", 296, "own:0000000000000002"),
    ("estimate", 394, "own:0000000000000002"),
    ("estimate", 272, "own:0000000000000002"),
    ("estimate", 313, "own:0000000000000001"),
    ("estimate", 356, "benazepril-vitamin b12"),
    ("estimate", 403, "own:0000000000000002"),
    ("estimate", 418, "own:0000000000000001"),
];

/// The lines of the table, and the medication in each, whose own usual days, usual quantity or days before are none that
/// a form keeps: a lead of 0 or true, days as a text or past any number, a quantity of no unit. 0.4.2 counts as if they
/// weren't there, and so does the count here, which says that something can't be read
const ODD: [(&str, usize, &str); 47] = [
    ("counted", 236, "examplol"),
    ("estimate", 274, "own:0000000000000003"),
    ("estimate", 290, "own:0000000000000002"),
    ("estimate", 304, "vitamin b12"),
    ("estimate", 307, "examplol iu"),
    ("estimate", 308, "amlodipine"),
    ("estimate", 308, "apap-hydroco"),
    ("estimate", 310, "vitamin b12"),
    ("estimate", 316, "omega-3"),
    ("estimate", 324, "own:0000000000000002"),
    ("estimate", 344, "vitamin d3"),
    ("estimate", 346, "placebrin"),
    ("estimate", 349, "apap-hydroco"),
    ("estimate", 349, "own:0000000000000002"),
    ("estimate", 350, "benazepril-potassium chloride"),
    ("estimate", 356, "vitamin b12"),
    ("estimate", 366, "own:0000000000000002"),
    ("estimate", 371, "own:0000000000000003"),
    ("estimate", 375, "vitamin b6"),
    ("estimate", 377, "vitamin b6"),
    ("estimate", 379, "fictivam iu"),
    ("estimate", 383, "sodium bicarbonate"),
    ("estimate", 385, "insulin examplar u100"),
    ("estimate", 388, "omega-3"),
    ("estimate", 392, "vitamin b12"),
    ("estimate", 400, "amlodipine"),
    ("estimate", 405, "own:0000000000000002"),
    ("estimate", 407, "own:0000000000000002"),
    ("estimate", 425, "own:0000000000000003"),
    ("estimate", 425, "oral rehydration salts"),
    ("estimate", 425, "potassium chloride"),
    ("estimate", 428, "own:0000000000000002"),
    ("estimate", 429, "5-fluorexample"),
    ("estimate", 434, "own:0000000000000002"),
    ("estimate", 434, "own:0000000000000001"),
    ("estimate", 434, "vitamin b12"),
    ("estimate", 440, "oral rehydration salts"),
    ("estimate", 441, "amlodipine"),
    ("estimate", 443, "own:0000000000000003"),
    ("estimate", 445, "omega-3"),
    ("estimate", 449, "co q10"),
    ("estimate", 450, "own:0000000000000003"),
    ("estimate", 454, "own:0000000000000002"),
    ("estimate", 456, "placebrin"),
    ("estimate", 461, "own:0000000000000002"),
    ("estimate", 465, "benazepril-co q10"),
    ("estimate", 465, "co q10 iu"),
];

/// The count 0.4.2 makes of one of [`ODD`], as it is said here: the same, and that it rests on what can't be read,
/// which is the reason where there is none
fn said_odd(theirs: &Value) -> Result<Value, String> {
    let Value::Object(theirs) = theirs else {
        return Err("no count".to_owned());
    };
    let mut out = theirs.clone();
    out.insert("why_none", Value::Null);
    out.insert("unread", Value::Bool(true));
    Ok(object(out))
}

/// The count 0.4.2 makes of one of [`UNDATED`], as it is said here
fn not_known(theirs: &Value) -> Result<Value, String> {
    let Value::Object(theirs) = theirs else {
        return Err("no count".to_owned());
    };
    let mut out = theirs.clone();
    for key in [
        "end",
        "days_left",
        "left",
        "unit",
        "fill",
        "other",
        "why_none",
    ] {
        out.insert(key, Value::Null);
    }
    out.insert("basis", string("none"));
    out.insert("notes", Value::Array(Vec::new()));
    for (key, is) in [("low", false), ("ended", false), ("unread", true)] {
        out.insert(key, Value::Bool(is));
    }
    Ok(object(out))
}

fn compared(name: &str, least: usize) -> Result<(), String> {
    let rows = table(FILLS, name);
    assert!(rows.len() >= least, "{name}: {}", rows.len());
    for (line, args, theirs) in rows {
        let (got, today) = estimated(&args)?;
        assert_eq!(got.len(), items(at(&theirs, 0)).len(), "line {line}");
        for ((e, theirs_), day) in got
            .iter()
            .zip(items(at(&theirs, 0)))
            .zip(items(at(&theirs, 1)))
        {
            let undated = UNDATED.contains(&(name, line, e.key.as_str()));
            let odd = ODD.contains(&(name, line, e.key.as_str()));
            let said = match (undated, odd) {
                (true, _) => &not_known(theirs_)?,
                (_, true) => &said_odd(theirs_)?,
                _ => theirs_,
            };
            let unread = undated || odd;
            assert_eq!(remind_unread(e), unread && e.remind, "line {line}");
            let counted = object(e.write());
            let Value::Object(counted_) = &counted else {
                return Err("no count".to_owned());
            };
            for (key, value) in counted_ {
                let key = key.as_str();
                assert!(alike(value, field(said, key)), "line {line}: {key}");
            }
            assert!(alike(&counted, said), "line {line}: its keys");
            let reminds = remind_day(e, today).map(|d| d.isoformat());
            assert!(
                alike(
                    &maybe(reminds.as_deref()),
                    if undated { &Value::Null } else { day }
                ),
                "line {line}: the day"
            );
        }
    }
    Ok(())
}

#[test]
fn counts_match_python() -> Result<(), String> {
    compared("estimate", 200)
}

#[test]
fn counts_of_written_medications_match_python() -> Result<(), String> {
    compared("counted", 35)
}

/// The counts of the written medications, in the table's order
fn written_counts() -> Result<Vec<Supply>, String> {
    let rows = table(FILLS, "counted");
    let one = |(_, args, _): &(usize, Value, Value)| Ok(estimated(args)?.0.into_iter().next());
    let all: Result<Vec<_>, String> = rows.iter().map(one).collect();
    Ok(all?.into_iter().flatten().collect())
}

#[test]
fn supply_by_value() -> Result<(), String> {
    let counts = written_counts()?;
    let end = |i: usize| counts.get(i).and_then(|e| e.end.as_deref());
    let merged = |i: usize| {
        counts
            .get(i)
            .and_then(|e| e.fill.as_ref())
            .map(|f| f.ids.len())
    };
    // 30 days filled 2026-11-16
    assert_eq!(end(0), Some("2026-12-16"));
    // 30 on 10-20 and 30 on 11-15: 4 days over carried
    assert_eq!(end(1), Some("2026-12-19"));
    assert_eq!(counts.get(1).and_then(|e| e.carried), Some(4));
    // 3 days apart one fill, 4 days apart two
    assert_eq!((merged(2), merged(3)), (Some(2), Some(1)));
    // 7.9 days is 7, 9999 is 400, 0 is none
    assert_eq!(end(4), Some("2026-11-08"));
    assert_eq!(end(5), Some("2027-12-06"));
    assert_eq!(counts.get(6).map(|e| e.basis), Some("none"));
    // a fill dated 0001-01-01 is passed over
    assert_eq!(end(7), Some("2026-12-01"));
    Ok(())
}

/// Two medications, each filled with 60 on 2026-11-01
fn two_filled() -> Result<Vec<Med>, String> {
    let events = assembly::json(
        r#"[{"id":1,"k":"med","t":"2025-01-01","title":"Examplol 5 mg"},{"id":2,"k":"rx","t":"2026-11-01","title":"Examplol 5 mg"},
            {"id":3,"k":"med","t":"2025-01-01","title":"Sampledol 5 mg"},{"id":4,"k":"rx","t":"2026-11-01","title":"Sampledol 5 mg"}]"#,
    );
    let details = assembly::json(r#"{"2":{"quantity":"60 TAB"},"4":{"quantity":"60 TAB"}}"#);
    let world = dated("2026-11-15", false)?;
    medications(&events, &details, &Value::Array(Vec::new()), &world)
}

/// A stored line of a medication at one time, with some of it written otherwise
fn stored(id: i64, med: &str, time: &str, changed: &str) -> Result<MedReminderRow, String> {
    let mut body = assembly::json(&format!(
        r#"{{"med":"{med}","name":"{med}","times":["{time}"],"amounts":[{{"amount":1,"unit":"tablet"}}],"days":["mo","tu","we","th","fr","sa","su"],"from":"2026-01-01","until":null}}"#
    ));
    if let (Value::Object(body), Value::Object(changed)) = (&mut body, assembly::json(changed)) {
        for (key, value) in &changed {
            body.insert(key.as_str().to_owned(), value.clone());
        }
    }
    Ok(MedReminderRow {
        id,
        profile_id: 1,
        body,
        remind: 1,
        paused: 0,
        created_by: Some(1),
        created_name: "Sam".into(),
        created: 100,
        changed_by: None,
        changed_name: None,
        changed: None,
    })
}

/// The end and basis of each count, with the second line of the first medication changed and the person's own numbers
fn ends_of(changed: &str, own: &str) -> Result<Vec<(Option<String>, &'static str)>, String> {
    let counts = counts_of(&two_filled()?, changed, own, Unread::default())?;
    Ok(counts.into_iter().map(|e| (e.end, e.basis)).collect())
}

/// The counts [`ends_of`] gives the ends of, of these medications
fn counts_of(
    meds: &[Med],
    changed: &str,
    own: &str,
    unread: Unread<'_>,
) -> Result<Vec<Supply>, String> {
    let rows = [
        stored(1, "examplol", "08:00", "{}")?,
        stored(2, "examplol", "20:00", changed)?,
        stored(3, "sampledol", "08:00", "{}")?,
    ];
    let listed = listing(
        &rows,
        &|id| rev(Table("med_reminders"), id),
        Edition::Server,
    )
    .map_err(|e| e.to_string())?;
    let lines = lines_of(&listed);
    let own = assembly::json(own);
    let profile = Profile {
        medications: meds,
        lines: &lines,
        doses: &[],
        phone: &[],
        own: items(&own),
        unread,
    };
    let today = Date::parse("2026-11-15").ok_or("no day")?;
    let mut counts = estimate(&profile, today, 7, &zone("UTC")?);
    counts.sort_by(|a, b| a.key.cmp(&b.key));
    Ok(counts)
}

#[test]
fn a_line_that_cannot_be_read_whole_gives_no_count_of_units() -> Result<(), String> {
    let units = |end: &str| (Some(end.to_owned()), "units");
    let other = units("2026-12-31");
    assert_eq!(ends_of("{}", "[]")?, [units("2026-12-01"), other.clone()]);
    for changed in [
        r#"{"times":"20:00"}"#,
        r#"{"times":[2000]}"#,
        r#"{"times":["08:00",null],"amounts":null}"#,
        r#"{"times":[]}"#,
        r#"{"times":0}"#,
        r#"{"from":5}"#,
        r#"{"from":null}"#,
        r#"{"from":"soon"}"#,
        r#"{"until":5}"#,
        r#"{"until":"soon"}"#,
        r#"{"days":5}"#,
        r#"{"days":"mo"}"#,
        r#"{"days":["Mo"]}"#,
        r#"{"answered":"2026-01-01"}"#,
        r#"{"answered":{"latest":5,"taken":[]}}"#,
        r#"{"answered":{"latest":"2026-01-01","taken":5}}"#,
        r#"{"answered":{"latest":"2026-01-01","taken":[{"strength":5}]}}"#,
        r#"{"answered":{"latest":"2026-01-01","taken":[{"strength":"5mg","end":5}]}}"#,
        r#"{"resumed":"2026-10-01"}"#,
        r#"{"resumed":[["2026-10-01",5]]}"#,
        r#"{"amounts":[{"amount":"1","unit":"tablet"}]}"#,
        r#"{"amounts":[{"amount":1,"unit":5}]}"#,
        r#"{"dose":{"amount":"1","unit":"tablet"}}"#,
        r#"{"dose":5}"#,
        r#"{"asneeded":"no"}"#,
    ] {
        assert_eq!(
            ends_of(changed, "[]")?,
            [(None, "none"), other.clone()],
            "{changed}"
        );
    }
    // nothing kept and nothing set is read whole, as is what is kept of records that date nothing
    for whole in [
        r#"{"until":"","answered":null,"resumed":[["2026-01-01","2026-01-02"]],"dose":null}"#,
        r#"{"answered":{"latest":"","taken":[]}}"#,
    ] {
        assert_eq!(
            ends_of(whole, "[]")?,
            [units("2026-12-01"), other.clone()],
            "{whole}"
        );
    }
    // as is a count that is no row
    for counts in [r#"5"#, r#""30""#, r#"[5]"#, r#"{"day":"2026-11-14"}"#] {
        let own = format!(r#"[{{"med":"examplol","counts":{counts}}}]"#);
        assert_eq!(
            ends_of("{}", &own)?,
            [(None, "none"), other.clone()],
            "{counts}"
        );
    }
    for counts in ["null", "[]", "[null]", "[{}]"] {
        let own = format!(r#"[{{"med":"examplol","counts":{counts}}}]"#);
        assert_eq!(
            ends_of("{}", &own)?,
            [units("2026-12-01"), other.clone()],
            "{counts}"
        );
    }
    Ok(())
}

#[test]
fn a_lead_of_any_size_is_the_persons_own() -> Result<(), String> {
    let meds = two_filled()?;
    let own = assembly::json(
        r#"[{"med":"examplol","remind":true,"lead":1000000000000000000000000,"usual_days":30}]"#,
    );
    let profile = Profile {
        medications: &meds,
        lines: &[],
        doses: &[],
        phone: &[],
        own: items(&own),
        unread: Unread::default(),
    };
    let today = Date::parse("2026-11-15").ok_or("no day")?;
    let counts = estimate(&profile, today, 7, &zone("UTC")?);
    let e = counts.iter().find(|e| e.key == "examplol").ok_or("none")?;
    assert_eq!(
        e.lead,
        Value::Int(Int::Big("1000000000000000000000000".into()))
    );
    assert!(e.low);
    assert_eq!(remind_day(e, today), Some(today));
    Ok(())
}

/// The summary of the profile's watch files: the watch file's over the import kept beside it
fn watch(case: &Case, rows: &Rows) -> Result<Value, String> {
    let folder = files(case)?;
    let current = rows.profiles.first().and_then(|p| p.watch_file.clone());
    let mut out = Map::new();
    let files = [
        Some(FileRef::WatchSide),
        current.map(|path| FileRef::WatchFile { path }),
    ];
    for file in files.into_iter().flatten() {
        let Ok(mut opened) = folder.open(&file) else {
            continue;
        };
        let mut text = String::new();
        opened
            .read_to_string(&mut text)
            .map_err(|e| e.to_string())?;
        if let Value::Object(held) = assembly::json(&text) {
            for (key, value) in held {
                out.insert(key.as_str().to_owned(), value);
            }
        }
    }
    Ok(object(out))
}

/// The recorder's days before the case's own
const DAYS: i64 = 18;

/// What the case's "scheduled", "counts", "supply" and "remind_due" sections are made of here
fn made(
    case: &Case,
    rows: &mut Rows,
    world: &World,
    listed: &Value,
) -> Result<Vec<(&'static str, Value)>, String> {
    let watch = watch(case, rows)?;
    let profile = rows.profiles.first().map(|p| p.id);
    let of_profile = Settings::resolve(rows, profile, None, world.edition);
    let mine = Settings::resolve(rows, None, Some(1), world.edition);
    let user_zone = Zone::named(mine.text("dates.timeZone")).unwrap_or_else(|| world.zone.clone());
    let wall = user_zone.local(&world.now).ok_or("no time")?;
    let Some(assembled) =
        put_together(rows, &world.ctx(), Mode::Shown).map_err(|e| e.to_string())?
    else {
        return Ok(Vec::new());
    };
    let lines = lines_of(items(field(listed, "listing")));
    let meds = assembled.medications();
    let said = match field(listed, "listing") {
        Value::Array(listing) => listing,
        _ => return Err("no listing".to_owned()),
    };
    // the phone's doses, on the watch's own clock where it says one: for what Today counts
    let theirs = Zone::named(text(field(&watch, "tz")));
    let phone: Vec<PhoneDose> = phone_doses(&watch, theirs.as_ref());
    let mut named = PhoneMed::new(meds, world.today);
    let logged: Vec<(String, Entry)> = phone
        .iter()
        .map(|d| {
            (
                named.key(&d.name, Some(pycompat::text::first(&d.t, 10))),
                d.into(),
            )
        })
        .collect();
    let days: Vec<Date> = (0..=DAYS)
        .rev()
        .filter_map(|n| Date::from_ordinal(world.today.ordinal() - n))
        .collect();
    let (mut sched, mut counted) = (Map::new(), Map::new());
    for line in said {
        let key = text(field(line, "med"));
        let Some(med) = meds.iter().rev().find(|m| m.key == key) else {
            sched.insert(key.to_owned(), Value::Null);
            counted.insert(key.to_owned(), Value::Null);
            continue;
        };
        let (each, n) = of_day(med, &lines, assembled.doses(), &logged, &days, &wall);
        sched.insert(key.to_owned(), each);
        counted.insert(key.to_owned(), n);
    }
    let phone = phoned(&watch, world.edition, &world.zone);
    let records = assembled.records();
    let profile = Profile {
        medications: meds,
        lines: &lines,
        doses: assembled.doses(),
        phone: &phone,
        own: items(records.rest.get("supply").unwrap_or(&Value::Null)),
        unread: Unread::default(),
    };
    let lead = lead_of(&of_profile);
    let supply = estimate(&profile, world.today, lead, &world.zone);
    let supply = Value::Array(supply.iter().map(|e| object(e.write())).collect());
    let due = remind_due(&profile, world.today, lead, &world.zone);
    Ok(vec![
        ("scheduled", object(sched)),
        ("counts", object(counted)),
        ("supply", supply),
        ("remind_due", Value::Array(due)),
    ])
}

fn of_day(
    med: &Med,
    lines: &[Line],
    typed: &[records::meds::doses::Dose],
    phone: &[(String, Entry)],
    days: &[Date],
    wall: &DateTime,
) -> (Value, Value) {
    let its: Vec<&Line> = lines
        .iter()
        .filter(|l| l.med.as_deref() == Some(med.key.as_str()))
        .collect();
    let gaps = gaps(med);
    let course = Course::of(med, &gaps);
    let mut each = Map::new();
    for &day in days {
        let given = scheduled(&its, day, &course).into_iter();
        let given = given.map(|(t, a)| Value::Array(vec![string(t), a.clone()]));
        each.insert(day.isoformat(), Value::Array(given.collect()));
    }
    let mut logged: Vec<Entry> = typed
        .iter()
        .filter(|d| text(&d.med) == med.key)
        .map(Entry::from)
        .collect();
    let theirs = phone.iter().filter(|(key, _)| *key == med.key);
    logged.extend(theirs.map(|(_, d)| d.clone()));
    let running: Vec<&Line> = its.iter().copied().filter(|l| !l.paused).collect();
    let n = schedule_counts(&running, &logged, days, wall, &course);
    (object(each), object(n.write()))
}

#[test]
fn supply_as_recorded() -> Result<(), String> {
    let (mut compared, mut counted) = (0, 0);
    for case in cases("reminders").map_err(|e| e.to_string())? {
        let Some((mut rows, world)) = held(&case)? else {
            continue;
        };
        let mut theirs = case.value("reminders")?;
        let made = made(&case, &mut rows, &world, &theirs.clone())
            .map_err(|e| format!("{}: {e}", case.id))?;
        if let Value::Object(theirs) = &mut theirs {
            counted += items(theirs.get("supply").unwrap_or(&Value::Null)).len();
            for (key, value) in made {
                theirs.insert(key, value);
            }
        }
        same("reminders", &case, &theirs)?;
        compared += 1;
    }
    assert!(compared > 10 && counted > 30, "{compared} {counted}");
    Ok(())
}

#[test]
fn a_phones_doses_are_read_on_the_clock_a_count_goes_by() -> Result<(), String> {
    let watch = assembly::json(
        r#"{"tz":"America/New_York","med_doses":[["2026-11-01T06:30:00Z","Examplol","taken"]]}"#,
    );
    let none = assembly::json(r#"{"med_doses":[["2026-11-01T06:30:00Z","Examplol","taken"]]}"#);
    let unknown = assembly::json(
        r#"{"tz":"Nowhere/Made_Up","med_doses":[["2026-11-01T06:30:00Z","Examplol","taken"]]}"#,
    );
    let reader = zone("Asia/Kolkata")?;
    let read = |watch: &Value, edition| {
        let doses = phoned(watch, edition, &reader);
        doses.into_iter().map(|d| d.t).collect::<Vec<_>>()
    };
    // a server reads them on the watch's clock, UTC where it says none, and none on a clock it doesn't know
    assert_eq!(read(&watch, Edition::Server), ["2026-11-01T01:30"]);
    assert_eq!(read(&none, Edition::Server), ["2026-11-01T06:30"]);
    assert!(read(&unknown, Edition::Server).is_empty());
    // a phone on the person's own
    assert_eq!(read(&watch, Edition::Phone), ["2026-11-01T12:00"]);
    assert_eq!(read(&unknown, Edition::Phone), ["2026-11-01T12:00"]);
    Ok(())
}

/// Two tablets a day, and two counts: the later one that can't be read isn't passed over, as the earlier alone may say
/// too much is left
#[test]
fn a_count_that_cannot_be_read_gives_no_count_of_units() -> Result<(), String> {
    let of = |second: &str| {
        let first = r#"{"day":"2026-11-10","amount":40,"unit":"tablets"}"#;
        ends_of(
            "{}",
            &format!(r#"[{{"med":"examplol","counts":[{first},{second}]}}]"#),
        )
    };
    let other = (Some("2026-12-31".to_owned()), "units");
    let counted = |end: &str| [(Some(end.to_owned()), "count"), other.clone()];
    let day = |day: &str, rest: &str| format!(r#"{{"day":"{day}",{rest}}}"#);
    assert_eq!(
        of(&day("2026-11-14", r#""amount":3,"unit":"tablets""#))?,
        counted("2026-11-15")
    );
    // one of a day to come is read, and not counted yet
    assert_eq!(
        of(&day("2026-11-16", r#""amount":3,"unit":"tablets""#))?,
        counted("2026-11-30")
    );
    for second in [
        day("2026-11-14", r#""amount":"3","unit":"tablets""#),
        day("2026-11-14", r#""amount":-3,"unit":"tablets""#),
        day("2026-11-14", r#""amount":100001,"unit":"tablets""#),
        day("2026-11-14", r#""amount":3"#),
        day("2026-11-14", r#""amount":3,"unit":5"#),
        day("2026-11-31", r#""amount":3,"unit":"tablets""#),
        day("soon", r#""amount":3,"unit":"tablets""#),
        r#"{"day":5,"amount":3,"unit":"tablets"}"#.to_owned(),
        r#"{"amount":3,"unit":"tablets"}"#.to_owned(),
    ] {
        assert_eq!(of(&second)?, [(None, "none"), other.clone()], "{second}");
    }
    Ok(())
}

/// Two medications, each filled with 60 tablets for 20 days on 2026-11-01
fn filled_for_days() -> Result<Vec<Med>, String> {
    let events = assembly::json(
        r#"[{"id":1,"k":"med","t":"2025-01-01","title":"Examplol 5 mg"},{"id":2,"k":"rx","t":"2026-11-01","title":"Examplol 5 mg"},
            {"id":3,"k":"med","t":"2025-01-01","title":"Sampledol 5 mg"},{"id":4,"k":"rx","t":"2026-11-01","title":"Sampledol 5 mg"}]"#,
    );
    let details = assembly::json(
        r#"{"2":{"quantity":"60 TAB","daysSupply":20},"4":{"quantity":"60 TAB","daysSupply":20}}"#,
    );
    let world = dated("2026-11-15", false)?;
    medications(&events, &details, &Value::Array(Vec::new()), &world)
}

/// A count as `basis end unread why`, its end and why "-" for none
fn told(e: &Supply) -> String {
    let end = e.end.as_deref().unwrap_or("-");
    format!(
        "{} {end} {} {}",
        e.basis,
        e.unread,
        e.why_none.unwrap_or("-")
    )
}

/// A count that can't be read ends what can be told by those before it, and a later one that can begins it again
#[test]
fn a_count_that_cannot_be_read_ends_the_chain_there() -> Result<(), String> {
    let meds = filled_for_days()?;
    let first = |counts: &[&str]| -> Result<String, String> {
        let own = format!(r#"[{{"med":"examplol","counts":[{}]}}]"#, counts.join(","));
        let counts = counts_of(&meds, "{}", &own, Unread::default())?;
        assert_eq!(
            counts.get(1).map(told).as_deref(),
            Some("days 2026-11-21 false -")
        );
        counts
            .first()
            .map(told)
            .ok_or_else(|| "no count".to_owned())
    };
    let early = r#"{"day":"2026-10-20","amount":"many","unit":"tablets"}"#;
    let bad = r#"{"day":"2026-11-10","amount":40}"#;
    let good = r#"{"day":"2026-11-14","amount":10,"unit":"tablets"}"#;
    // after the latest fill, neither the fills before it nor their days say what is left
    assert_eq!(first(&[bad])?, "none - true -");
    // before it, the fill is counted from, without what was left over
    assert_eq!(first(&[early])?, "days 2026-11-21 true -");
    for counts in [[bad, good], [good, bad]] {
        assert_eq!(first(&counts)?, "count 2026-11-19 false -");
    }
    // one of the same day is the later for being listed later
    let same = good.replace("10,", "-1,");
    assert_eq!(first(&[&same, good])?, "count 2026-11-19 false -");
    assert_eq!(first(&[good, &same])?, "none - true -");
    // one to come isn't counted yet, and whose day can't be read may be any
    let soon = bad.replace("11-10", "11-16");
    assert_eq!(first(&[&soon])?, "days 2026-11-21 false -");
    for day in ["2026-02-30", "2026-W45-1", "soon", ""] {
        let undated = good.replace("2026-11-14", day);
        assert_eq!(first(&[good, &undated])?, "none - true -", "{day}");
    }
    // nor whether an empty one beside others was one
    assert_eq!(first(&["null"])?, "days 2026-11-21 true -");
    assert_eq!(first(&["null", good])?, "none - true -");
    Ok(())
}

#[test]
fn the_days_of_the_fills_do_not_stand_in_for_a_later_count() -> Result<(), String> {
    let meds = filled_for_days()?;
    let of = |changed: &str, day: Option<&str>| -> Result<String, String> {
        let count = day.map(|day| format!(r#"{{"day":"{day}","amount":200,"unit":"tablets"}}"#));
        let own = format!(
            r#"[{{"med":"examplol","remind":true,"counts":[{}]}}]"#,
            count.unwrap_or_default()
        );
        let counts = counts_of(&meds, changed, &own, Unread::default())?;
        counts
            .first()
            .map(told)
            .ok_or_else(|| "no count".to_owned())
    };
    let days = r#"{"days":["xx"]}"#;
    assert_eq!(of(days, None)?, "days 2026-11-21 true -");
    for (day, said) in [
        ("2026-10-31", "days 2026-11-21 true -"),
        ("2026-11-01", "none - true -"),
        ("2026-11-15", "none - true -"),
        ("soon", "none - true -"),
    ] {
        assert_eq!(of(days, Some(day))?, said, "{day}");
    }
    // the later of two, whichever is listed first
    for later in [["2026-10-20", "2026-11-05"], ["2026-11-05", "2026-10-20"]] {
        let counts = later.map(|day| format!(r#"{{"day":"{day}","amount":200,"unit":"tablets"}}"#));
        let own = format!(r#"[{{"med":"examplol","counts":[{}]}}]"#, counts.join(","));
        let counts = counts_of(&meds, days, &own, Unread::default())?;
        assert_eq!(counts.first().map(told).as_deref(), Some("none - true -"));
    }
    // a line turned on again on no day is read, as an export may hold it
    let counts = counts_of(
        &meds,
        r#"{"resumed":[["2026-01-01",null]]}"#,
        "[]",
        Unread::default(),
    )?;
    assert!(counts.iter().all(|e| !e.unread));
    Ok(())
}

/// What is left out of the records, or can't be read of the person's own numbers, is said by the counts it may be of
#[test]
fn what_is_left_out_is_said_by_the_counts_it_may_be_of() -> Result<(), String> {
    let meds = filled_for_days()?;
    let whose = |own: &str, unread: Unread<'_>| -> Result<[bool; 2], String> {
        let counts = counts_of(&meds, "{}", own, unread)?;
        match counts.as_slice() {
            [a, b] => Ok([a.unread, b.unread]),
            _ => Err("two counts".to_owned()),
        }
    };
    let none = Unread::default();
    assert_eq!(whose("[]", none)?, [false, false]);
    let line = |med: Option<&str>| [(9, med.map(str::to_owned))];
    for (med, said) in [
        (Some("examplol"), [true, false]),
        (Some("sampledol"), [false, true]),
        (Some("fictionol"), [false, false]),
        (None, [true, true]),
    ] {
        let lines = line(med);
        let unread = Unread {
            lines: &lines,
            ..none
        };
        assert_eq!(whose("[]", unread)?, said, "{med:?}");
    }
    let own = Unread { own: &[7], ..none };
    assert_eq!(whose("[]", own)?, [true, true]);
    // which may hold a count too, later than the fills
    let counts = counts_of(&meds, "{}", "[]", own)?;
    assert_eq!(counts.first().map(told).as_deref(), Some("none - true -"));
    // a medication's own row is its numbers, whoever's another was
    let its = r#"[{"med":"examplol","remind":true}]"#;
    assert_eq!(whose(its, own)?, [false, true]);
    assert_eq!(whose(r#"[{"med":5,"remind":true}]"#, none)?, [true, true]);
    let phone = Unread {
        phone: true,
        ..none
    };
    assert_eq!(whose("[]", phone)?, [true, true]);
    // one not counted by a schedule doesn't rest on them
    let profile = Profile {
        medications: &meds,
        lines: &[],
        doses: &[],
        phone: &[],
        own: &[],
        unread: phone,
    };
    let today = Date::parse("2026-11-15").ok_or("no day")?;
    let counts = estimate(&profile, today, 7, &zone("UTC")?);
    assert!(counts.len() == 2 && counts.iter().all(|e| !e.unread));
    // but its numbers may be lost: the fills are still counted
    let lost = Profile {
        unread: own,
        ..profile
    };
    let counts = estimate(&lost, today, 7, &zone("UTC")?);
    assert!(counts.iter().all(|e| told(e) == "days 2026-11-21 true -"));
    Ok(())
}

#[test]
fn a_switch_that_cannot_be_read_is_taken_to_ask() -> Result<(), String> {
    let meds = filled_for_days()?;
    for (held, remind, off, unread) in [
        (r#""remind":true"#, true, false, false),
        (r#""remind":null,"off":null"#, false, false, false),
        (r#""remind":5"#, true, false, true),
        (r#""remind":"""#, true, false, true),
        (r#""remind":true,"off":"no""#, true, false, true),
        (r#""remind":true,"off":0"#, true, false, true),
        (r#""remind":false,"off":5"#, false, false, true),
    ] {
        let own = format!(r#"[{{"med":"examplol",{held}}}]"#);
        let counts = counts_of(&meds, "{}", &own, Unread::default())?;
        let e = counts.first().ok_or("no count")?;
        assert_eq!((e.remind, e.off, e.unread), (remind, off, unread), "{held}");
        assert_eq!(remind_unread(e), remind && unread, "{held}");
    }
    // one that isn't to be counted rests on nothing
    let own = r#"[{"med":"examplol","remind":true,"off":true,"counts":"many"}]"#;
    let counts = counts_of(&meds, "{}", own, Unread::default())?;
    let e = counts.first().ok_or("no count")?;
    assert!(!e.unread && !remind_unread(e));
    Ok(())
}

/// A row that can't be read, or doesn't say whose it is, may ask to be reminded of a medication with no row of its own,
/// where a count of it could be made, unless it says that it doesn't ask
#[test]
fn a_lost_row_asks_for_what_it_may_be_of() -> Result<(), String> {
    let meds = filled_for_days()?;
    let asked = |own: &str, unread: Unread<'_>| -> Result<[bool; 2], String> {
        let counts = counts_of(&meds, "{}", own, unread)?;
        match counts.as_slice() {
            [a, b] => Ok([remind_unread(a), remind_unread(b)]),
            _ => Err("two counts".to_owned()),
        }
    };
    let none = Unread::default();
    let lost = [
        Unread { own: &[7], ..none },
        Unread {
            numbers: true,
            ..none
        },
    ];
    let its = r#"[{"med":"examplol","remind":false}]"#;
    for unread in lost {
        assert_eq!(asked("[]", unread)?, [true, true]);
        assert_eq!(asked(its, unread)?, [false, true]);
    }
    assert_eq!(asked(r#"[{"med":5,"remind":true}]"#, none)?, [true, true]);
    for silent in [r#""remind":false"#, r#""remind":true,"off":true"#] {
        let own = format!(r#"[{{"med":5,{silent}}}]"#);
        assert_eq!(asked(&own, none)?, [false, false], "{silent}");
    }
    // of one with no fill and no schedule no count is made, whatever the row says
    let bare = meds.iter().cloned().map(|mut med| {
        med.fills.clear();
        med
    });
    let bare: Vec<Med> = bare.collect();
    let profile = Profile {
        medications: &bare,
        lines: &[],
        doses: &[],
        phone: &[],
        own: &[],
        unread: Unread { own: &[7], ..none },
    };
    let (today, utc) = (Date::parse("2026-11-15").ok_or("no day")?, zone("UTC")?);
    let counts = estimate(&profile, today, 7, &utc);
    assert!(counts.len() == 2 && !counts.iter().any(remind_unread));
    // though no row that can be read asks
    let of = Profile {
        medications: &meds,
        ..profile
    };
    let due = remind_due(&of, today, 7, &utc);
    let unread = due
        .iter()
        .filter(|one| *field(one, "unread") == Value::Bool(true));
    assert_eq!(unread.count(), 2);
    let silent = Profile { unread: none, ..of };
    assert!(remind_due(&silent, today, 7, &utc).is_empty());
    Ok(())
}

/// Beside what the fills say, which comes first
#[test]
fn what_cannot_be_counted_is_due_as_a_kind_of_its_own() -> Result<(), String> {
    let mut meds = filled_for_days()?;
    meds.reverse();
    let own = assembly::json(
        r#"[{"med":"sampledol","remind":true,"lead":9},{"med":"examplol","remind":true},{"med":"fictionol","remind":true}]"#,
    );
    let profile = Profile {
        medications: &meds,
        lines: &[],
        doses: &[],
        phone: &[],
        own: items(&own),
        unread: Unread {
            lines: &[(9, None)],
            ..Unread::default()
        },
    };
    let today = Date::parse("2026-11-15").ok_or("no day")?;
    let due = remind_due(&profile, today, 2, &zone("UTC")?);
    let said = assembly::json(
        r#"[{"key":"sampledol","name":"Sampledol 5 mg","end":"2026-11-21"},
            {"key":"examplol","name":"Examplol 5 mg","unread":true},{"key":"sampledol","name":"Sampledol 5 mg","unread":true}]"#,
    );
    assert_eq!(Value::Array(due), said);
    Ok(())
}

#[test]
fn a_dose_of_the_phone_that_cannot_be_read_is_told() {
    let of = |rows: &str, tz: &str, edition| {
        let watch = assembly::json(&format!(r#"{{"tz":"{tz}","med_doses":{rows}}}"#));
        doses_unread(&watch, edition)
    };
    let (known, unknown) = ("America/New_York", "Nowhere/Made_Up");
    let (server, phone) = (Edition::Server, Edition::Phone);
    let taken = r#"["2026-11-01T06:30:00Z","Examplol","taken"]"#;
    for whole in [
        "null".to_owned(),
        "[]".to_owned(),
        format!("[{taken}]"),
        // read, and no dose
        format!(r#"[{taken},["2026-11-01T06:30:00Z","Examplol","snoozed"]]"#),
        format!(r#"[{taken},["2026-11-01T06:30:00Z",null,"taken",null,null]]"#),
        // how much was skipped says nothing
        format!(r#"[{taken},["2026-11-01T06:30:00Z","Examplol","skipped","one",5]]"#),
    ] {
        assert!(!of(&whole, known, server), "{whole}");
        // a phone reads them on its own clock, and a server none where it doesn't know the watch's
        assert!(
            !of(&whole, known, phone) && !of(&whole, unknown, phone),
            "{whole}"
        );
        assert_eq!(
            of(&whole, unknown, server),
            whole.contains("taken"),
            "{whole}"
        );
    }
    for broken in [
        "5".to_owned(),
        format!("[{taken},5]"),
        format!(r#"[{taken},["soon","Examplol","taken"]]"#),
        format!(r#"[{taken},["soon","Examplol","skipped"]]"#),
        format!(r#"[{taken},["2026-11-01T06:30:00Z","Examplol",5]]"#),
        format!(r#"[{taken},["2026-11-01T06:30:00Z",5,"taken"]]"#),
        format!(r#"[{taken},["2026-11-01T06:30:00Z","Examplol","taken","two"]]"#),
        format!(r#"[{taken},["2026-11-01T06:30:00Z","Examplol","taken",true]]"#),
        format!(r#"[{taken},["2026-11-01T06:30:00Z","Examplol","taken",-1]]"#),
        format!(r#"[{taken},["2026-11-01T06:30:00Z","Examplol","taken",1,5]]"#),
    ] {
        for (tz, edition) in [(known, server), (known, phone), (unknown, phone)] {
            assert!(of(&broken, tz, edition), "{broken}");
        }
    }
}
