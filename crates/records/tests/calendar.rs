//! The calendar feed, against what 0.4.2 writes of the same (`python3 tools/pycompat_data.py records_calendar`) and
//! against the recorded feeds

#[path = "common/assembly.rs"]
mod assembly;
mod common;
#[path = "common/notices.rs"]
mod notices;

use common::recorded::{cases, parsed, world};
use notices::{
    DAMAGED, Notices, an_import, at, field, half_read, ids, int, line, lines, number, own, string,
    tables, text,
};
use pycompat::date::DateTime;
use pycompat::json::Value;
use pycompat::zone::Zone;
use records::Edition;
use records::error::{LogicError, Table};
use records::reports::calendar::{Built, Feed, LeftOut, build, fold, ident, vtimezone};
use records::snapshot::records::Map;

// a test program uses the helpers it needs; naming the others keeps them from being reported as unused
const _: fn() = || {
    let _ = (
        assembly::person,
        assembly::import,
        assembly::event,
        notices::seconds,
        Notices::stamp,
        Notices::medicines,
        Notices::unread,
        assembly::put_together,
        notices::items,
    );
};

const FEEDS: &str = include_str!("data/records_calendar.tsv");
const SITE: &str = "http://sanguity.example";

fn feed(tz: Option<&str>, full: bool) -> Feed<'_> {
    Feed {
        profile: 1,
        profile_name: "Made Up",
        user: Some(1),
        full,
        labs: true,
        meds: true,
        tz,
    }
}

fn made(of: &Notices, feed: &Feed<'_>, base: Option<&str>) -> Result<String, LogicError> {
    build(
        of.put.as_ref(),
        &of.rows,
        (&of.watch, false),
        feed,
        base,
        &ids(),
        &of.world.ctx(),
    )
    .map(|built| built.text)
}

fn built(of: &Notices) -> Result<Built, LogicError> {
    build(
        of.put.as_ref(),
        &of.rows,
        (&of.watch, false),
        &feed(None, false),
        None,
        &ids(),
        &of.world.ctx(),
    )
}

/// A feed's lines, unfolded
fn unfolded(feed: &str) -> Vec<String> {
    let whole = feed.replace("\r\n ", "");
    whole.split("\r\n").map(str::to_owned).collect()
}

fn of(tables: &Value) -> Result<Notices, String> {
    Notices::new(
        tables,
        Value::Null,
        "2026-11-15T12:00:00Z",
        "2026-11-15",
        "UTC",
    )
}

/// The lines of the table, and the medication in each, whose supply can't be counted wholly, which 0.4.2 says nothing
/// of: a fill's days' supply of below none and one of yes, and phone's doses on a clock nobody knows
const TOLD: [(usize, &str); 5] = [
    (64, "fictivam"),
    (88, "amlodipine"),
    (99, "fictivam"),
    (122, "oral rehydration salts"),
    (146, "amlodipine-benazepril"),
];

/// A feed without the event that the supply of `med` can't be counted, which it has to have
fn without(feed: &str, med: &str) -> Result<String, String> {
    let uid = format!("UID:{}\r\n", ids().uid(&format!("1|supply|{med}|unread")));
    let (begin, end) = ("BEGIN:VEVENT\r\n", "END:VEVENT\r\n");
    let at = feed.find(&uid).ok_or("isn't told")?;
    let from = feed.get(..at).and_then(|before| before.rfind(begin));
    let to = feed.get(at..).and_then(|after| after.find(end));
    let (from, to) = from.zip(to).ok_or("no event")?;
    let (before, after) = (feed.get(..from), feed.get(at + to + end.len()..));
    Ok(before.unwrap_or_default().to_owned() + after.unwrap_or_default())
}

#[test]
fn feeds_match_python() -> Result<(), String> {
    let rows = lines(FEEDS, "feed");
    assert!(rows.len() >= 120);
    for (number_, args, theirs) in rows {
        let of = Notices::new(
            at(&args, 0),
            at(&args, 1).clone(),
            text(at(&args, 4)),
            text(at(&args, 5)),
            text(at(&args, 6)),
        )
        .map_err(|e| format!("line {number_}: {e}"))?;
        let set = at(&args, 2);
        let tz = match field(set, "tz") {
            Value::Str(tz) => Some(tz.as_str()),
            _ => None,
        };
        let feed = Feed {
            profile: number(field(set, "profile_id")),
            profile_name: text(field(set, "profile_name")),
            user: Some(number(field(set, "user_id"))),
            full: text(field(set, "details")) == "full",
            labs: *field(set, "labs") == Value::Bool(true),
            meds: *field(set, "meds") == Value::Bool(true),
            tz,
        };
        let base = match at(&args, 3) {
            Value::Str(base) => Some(base.as_str()),
            _ => None,
        };
        let mut got = made(&of, &feed, base).map_err(|e| format!("line {number_}: {e}"))?;
        if let Some((_, med)) = TOLD.iter().find(|(line, _)| *line == number_) {
            got = without(&got, med).map_err(|e| format!("line {number_}: {e}"))?;
        }
        for (got, theirs) in unfolded(&got).iter().zip(unfolded(text(&theirs))) {
            assert_eq!(*got, theirs, "line {number_}");
        }
        assert_eq!(got, text(&theirs), "line {number_}");
    }
    Ok(())
}

#[test]
fn feeds_as_recorded() -> Result<(), String> {
    let (mut compared, mut events) = (0, 0);
    for case in cases("reminders").map_err(|e| e.to_string())? {
        let Some(rows) = common::recorded::rows(&case)? else {
            continue;
        };
        let theirs = case.value("reminders")?;
        let recorded = field(&theirs, "feed");
        if *recorded == Value::Null {
            continue;
        }
        let mut world = world(&case)?;
        // the feed was made when its stamp says
        let full = text(field(recorded, "full"));
        if let Some(stamp) = full.split("DTSTAMP:").nth(1) {
            let stamp = stamp.get(..16).ok_or("a stamp")?;
            world.now = DateTime::parse(stamp).ok_or("a stamp")?;
        }
        let put = notices::together(&rows, &world).map_err(|e| format!("{}: {e}", case.id))?;
        let watch = notices::recorded_watch(&case, &rows)?;
        let zone = case.said("zone")?;
        let profile = rows.profiles.first().ok_or("no profile")?;
        for (details, full) in [("minimal", false), ("full", true)] {
            let feed = Feed {
                profile: profile.id,
                profile_name: &profile.name,
                user: rows.users.first().map(|u| u.id),
                full,
                labs: true,
                meds: true,
                tz: Some(&zone),
            };
            let got = build(
                put.as_ref(),
                &rows,
                (&watch, false),
                &feed,
                Some(SITE),
                &ids(),
                &world.ctx(),
            )
            .map_err(|e| format!("{}: {e}", case.id))?
            .text;
            let theirs = text(field(recorded, details));
            for (got, theirs) in unfolded(&got).iter().zip(unfolded(theirs)) {
                assert_eq!(*got, theirs, "{} {details}", case.id);
            }
            assert_eq!(got, theirs, "{} {details}", case.id);
            events += got.matches("BEGIN:VEVENT").count();
        }
        compared += 1;
    }
    assert!(compared > 20 && events > 60, "{compared} {events}");
    Ok(())
}

/// A profile with one of everything a feed holds
fn everything() -> Value {
    let upcoming = r#"{"upcoming":[{"t":"2026-12-01T09:30","title":"Check-up","where":"Room 1","who":"Dr. Sample"},
        {"t":"2026-12-02","title":"Eyes","key":"ccda:7"}]}"#;
    let series: Vec<String> = [(1, "Lipids"), (2, "Basic")]
        .iter()
        .map(|(id, panel)| {
            format!(
                r#"{{"id":{id},"profile_id":1,"import_id":1,"key_hash":null,"body":{{"name":"{panel} one","unit":"mg/dL","panel":"{panel}"}}}}"#
            )
        })
        .collect();
    let results = (0..8)
        .map(|i| {
            let (series, month) = (1 + i % 2, 8 + i / 2);
            format!(
                r#"{{"id":{},"profile_id":1,"import_id":1,"series_id":{series},"body":["2026-{month:02}-10",1.0]}}"#,
                i + 1
            )
        })
        .collect();
    let supply = r#"{"med":"own:1","name":"Examplol","remind":true,"lead":7,"counts":[{"day":"2026-11-14","amount":30,"unit":"tablet"}]}"#;
    let amounts = r#","amounts":[{"amount":1,"unit":"tablet"}]"#;
    let followup = r#"{"text":"Ask about it","done":false,"due":"2026-12-03","show_for":[{"id":1,"name":"one"}]}"#;
    let request = r#"{"to":"Made Clinic","rule":"hipaa","status":"waiting","sent":"2026-11-01","extended":false,"show_for":[]}"#;
    let bill = r#"{"day":"2026-10-01","provider":"Made Hospital","amount":10}"#;
    let appeal = r#"{"of":"bill","bill":1,"rule":"other","level":"provider","status":"drafting","days":{"file":30},"denied":"2026-11-02","show_for":[{"id":1,"name":"one"}]}"#;
    let imports = vec![an_import(upcoming)];
    tables(&[
        ("imports", imports),
        ("series", series),
        ("results", results),
        (
            "med_reminders",
            vec![line(3, "own:1", r#"["08:00"]"#, "", amounts)],
        ),
        ("med_supply", vec![own(1, supply, "")]),
        ("followups", vec![own(4, followup, "")]),
        (
            "records_requests",
            vec![own(5, request, r#","import_id":null"#)],
        ),
        ("cost_bills", vec![own(1, bill, "")]),
        ("claim_appeals", vec![own(6, appeal, "")]),
    ])
}

#[test]
fn idents_match_python() -> Result<(), String> {
    let of = of(&everything())?;
    let got = made(&of, &feed(Some("UTC"), true), None).map_err(|e| e.to_string())?;
    let uids: Vec<String> = unfolded(&got)
        .iter()
        .filter_map(|l| l.strip_prefix("UID:").map(str::to_owned))
        .collect();
    let named = [
        "upcoming|2026-12-01T09:30|Check-up|Room 1",
        "upcoming|ccda:7",
        "labs|Basic|Lipids",
        "reminder|3|08:00",
        "supply|own:1",
        "followup|4",
        "request|5",
        "appeal|6",
    ];
    let expected: Vec<String> = named
        .iter()
        .map(|name| ids().uid(&format!("1|{name}")))
        .collect();
    assert_eq!(uids, expected);
    let summaries: Vec<String> = unfolded(&got)
        .into_iter()
        .filter(|l| l.starts_with("SUMMARY:"))
        .collect();
    for said in [
        "SUMMARY:Supply: Examplol\\, counted to 2026-12-14",
        "SUMMARY:Ask about it",
        "SUMMARY:Sanguity records request",
        "SUMMARY:Bill dispute file-by date: Made Hospital",
    ] {
        assert!(summaries.iter().any(|s| s == said), "{said}: {summaries:?}");
    }
    Ok(())
}

#[test]
fn an_upcoming_items_identifier_is_its_key_or_what_it_says() {
    let item = |pairs: &[(&'static str, Value)]| {
        let mut map = Map::new();
        for (key, value) in pairs {
            map.insert(*key, value.clone());
        }
        ident(&map)
    };
    assert_eq!(item(&[("key", string("ccda:1"))]), "upcoming|ccda:1");
    assert_eq!(
        item(&[("key", string("")), ("title", string("Eyes"))]),
        "upcoming|None|Eyes|None"
    );
    assert_eq!(item(&[("t", int(5))]), "upcoming|5|None|None");
}

#[test]
fn lines_fold_at_75_bytes_never_inside_a_character() {
    let a = |n: usize| "a".repeat(n);
    assert_eq!(fold(&a(75)), format!("{}\r\n", a(75)));
    assert_eq!(fold(&a(76)), format!("{}\r\n a\r\n", a(75)));
    assert_eq!(fold(&a(150)), format!("{}\r\n {}\r\n a\r\n", a(75), a(74)));
    // two bytes that would straddle the 75th go to the next line whole
    assert_eq!(
        fold(&format!("{}é{}", a(74), a(2))),
        format!("{}\r\n é{}\r\n", a(74), a(2))
    );
    assert_eq!(fold(&format!("{}é", a(73))), format!("{}é\r\n", a(73)));
    let pills = "\u{1f48a}".repeat(60);
    let folded = fold(&pills);
    assert!(folded.split("\r\n").all(|part| part.len() <= 75));
    assert_eq!(folded.replace("\r\n ", ""), format!("{pills}\r\n"));
    assert_eq!(fold(""), "\r\n");
}

#[test]
fn clocks_change_inside_a_schedule() -> Result<(), String> {
    let amounts = r#","amounts":[{"amount":1,"unit":"tablet"}],"until":"2026-11-01""#;
    let line = line(1, "own:1", r#"["01:30"]"#, "America/New_York", amounts);
    let of = Notices::new(
        &tables(&[("med_reminders", vec![line])]),
        Value::Null,
        "2026-10-31T12:00:00Z",
        "2026-10-31",
        "UTC",
    )?;
    let got = made(&of, &feed(Some("UTC"), false), None).map_err(|e| e.to_string())?;
    let got = unfolded(&got);
    for said in [
        "DTSTART;TZID=America/New_York:20260101T013000",
        "DTEND;TZID=America/New_York:20260101T014500",
        // the last day's end is past the change: five hours behind, not four
        "RRULE:FREQ=DAILY;UNTIL=20261102T045959Z",
        "TZID:America/New_York",
        "DTSTART:20251102T020000",
        "TZOFFSETFROM:-0400",
        "RRULE:FREQ=YEARLY;BYMONTH=11;BYDAY=1SU",
    ] {
        assert!(got.iter().any(|l| l == said), "{said}");
    }
    let place = |said: &str| got.iter().position(|l| l == said);
    assert!(place("BEGIN:VTIMEZONE") < place("BEGIN:VEVENT"));
    Ok(())
}

#[test]
fn a_zones_changes_are_written_as_yearly_rules() -> Result<(), String> {
    let utc = vtimezone(&Zone::utc(), 2026, 2027);
    assert_eq!(
        unfolded(&utc),
        [
            "BEGIN:VTIMEZONE",
            "TZID:UTC",
            "BEGIN:STANDARD",
            "DTSTART:19700101T000000",
            "TZOFFSETFROM:+0000",
            "TZOFFSETTO:+0000",
            "TZNAME:UTC",
            "END:STANDARD",
            "END:VTIMEZONE",
            "",
        ]
    );
    // the United States' rule changed in 2007: the earlier run ends, the later goes on
    let york = Zone::named("America/New_York").ok_or("no zone")?;
    let got = vtimezone(&york, 2005, 2009);
    let rules: Vec<String> = unfolded(&got)
        .into_iter()
        .filter(|l| l.starts_with("RRULE:"))
        .collect();
    assert_eq!(
        rules,
        [
            "RRULE:FREQ=YEARLY;BYMONTH=4;BYDAY=1SU;UNTIL=20060402T070000Z",
            "RRULE:FREQ=YEARLY;BYMONTH=10;BYDAY=-1SU;UNTIL=20061029T060000Z",
            "RRULE:FREQ=YEARLY;BYMONTH=3;BYDAY=2SU",
            "RRULE:FREQ=YEARLY;BYMONTH=11;BYDAY=1SU",
        ]
    );
    Ok(())
}

#[test]
fn a_far_date_is_left_out() -> Result<(), String> {
    let upcoming = r#"{"upcoming":[{"t":"9999-12-31","title":"Never"},{"t":"9999-12-31T23:30","title":"Never"},
        {"t":"2027-12-21","title":"Too far"},{"t":"2027-12-20","title":"Just in"},{"t":"2026-11-14","title":"Gone"}]}"#;
    let followup = r#"{"text":"x","done":false,"due":"9999-12-31","show_for":[]}"#;
    let request = r#"{"to":"x","rule":"hipaa","status":"waiting","sent":"9999-12-20","extended":false,"show_for":[]}"#;
    let appeal = r#"{"of":"bill","bill":1,"rule":"other","level":"provider","status":"drafting","days":{"file":30},"denied":"9999-12-20","show_for":[]}"#;
    let of = of(&tables(&[
        ("imports", vec![an_import(upcoming)]),
        ("followups", vec![own(1, followup, "")]),
        (
            "records_requests",
            vec![own(1, request, r#","import_id":null"#)],
        ),
        ("claim_appeals", vec![own(1, appeal, "")]),
    ]))?;
    let got = made(&of, &feed(None, true), None).map_err(|e| e.to_string())?;
    let summaries: Vec<String> = unfolded(&got)
        .into_iter()
        .filter(|l| l.starts_with("SUMMARY:"))
        .collect();
    assert_eq!(summaries, ["SUMMARY:Just in"]);
    Ok(())
}

#[test]
fn no_address_without_a_base() -> Result<(), String> {
    let of = of(&everything())?;
    for base in [None, Some("")] {
        let got = made(&of, &feed(Some("UTC"), false), base).map_err(|e| e.to_string())?;
        let got = unfolded(&got);
        assert!(!got.iter().any(|l| l.starts_with("URL:")), "{base:?}");
        assert!(!got.iter().any(|l| l.contains("Open Sanguity")), "{base:?}");
        assert!(
            got.iter()
                .any(|l| l == "DESCRIPTION:Details are in Sanguity."),
            "{base:?}"
        );
    }
    let got = made(
        &of,
        &feed(Some("UTC"), false),
        Some("https://example.test/s//"),
    )
    .map_err(|e| e.to_string())?;
    assert!(
        unfolded(&got)
            .iter()
            .any(|l| l == "URL:https://example.test/s/?profile=1")
    );
    Ok(())
}

#[test]
fn a_feed_holds_only_what_it_is_set_to() -> Result<(), String> {
    let of = of(&everything())?;
    let set = Feed {
        labs: false,
        meds: false,
        user: None,
        ..feed(Some("UTC"), true)
    };
    let got = made(&of, &set, None).map_err(|e| e.to_string())?;
    let summaries: Vec<String> = unfolded(&got)
        .into_iter()
        .filter(|l| l.starts_with("SUMMARY:"))
        .collect();
    // no one's feed shows no one's words
    assert_eq!(
        summaries,
        [
            "SUMMARY:Check-up",
            "SUMMARY:Eyes",
            "SUMMARY:Sanguity follow-up",
            "SUMMARY:Sanguity records request",
            "SUMMARY:Sanguity appeal",
        ]
    );
    Ok(())
}

#[test]
fn a_feed_with_labs_needs_the_results() -> Result<(), String> {
    let mut of = of(&everything())?;
    of.rows.take_bodies().map_err(|e| e.to_string())?;
    let with = made(&of, &feed(None, false), None);
    assert_eq!(with, Err(LogicError::Taken));
    let without = Feed {
        labs: false,
        ..feed(None, false)
    };
    assert!(made(&of, &without, None).is_ok());
    Ok(())
}

/// What a feed shows, and what it names as left out, by table and id
type Shown = (usize, Vec<(&'static str, i64)>);

/// How often a feed of these tables names what `good` begins its lines with, and what it left out
fn left(more: &[(&'static str, Vec<String>)], good: &str) -> Result<Shown, String> {
    let got = built(&of(&tables(more))?).map_err(|e| e.to_string())?;
    let shown = unfolded(&got.text)
        .iter()
        .filter(|l| l.starts_with(good))
        .count();
    let left = got.left_out.iter().map(|l| (l.table.0, l.id)).collect();
    Ok((shown, left))
}

#[test]
fn a_line_that_cant_be_read_is_left_out_of_the_feed_and_named() -> Result<(), String> {
    let at = r#"["08:55"]"#;
    let damaged = [
        (at, r#","from":5"#),
        (at, r#","from":["2026-01-01"]"#),
        (at, r#","from":"2026-1-1""#),
        (at, r#","from":"2026-02-30""#),
        (r#""08:55""#, ""),
        (r#"["08:55",5]"#, ""),
        (r#"["855"]"#, ""),
        (r#"["25:00"]"#, ""),
        (r#"["noon"]"#, ""),
        (at, r#","days":"mo""#),
        (at, r#","days":5"#),
        (at, r#","days":["xx"]"#),
        (at, r#","until":5"#),
        (at, r#","until":["2027-01-01"]"#),
        (at, r#","resumed":"x""#),
        (at, r#","resumed":[["2026-01-01"]]"#),
        (at, r#","resumed":[["2026-01-01","x"]]"#),
        (at, r#","med":5"#),
    ];
    for (times, more) in damaged {
        let lines = vec![
            line(1, "own:1", times, "", more),
            line(2, "own:1", r#"["09:00"]"#, "", ""),
        ];
        let got = left(&[("med_reminders", lines)], "BEGIN:VALARM")?;
        assert_eq!(got, (1, vec![("med_reminders", 1)]), "{times}{more}");
    }
    Ok(())
}

#[test]
fn a_line_of_a_medication_no_longer_listed_is_not_named() -> Result<(), String> {
    let lines = vec![
        line(1, "own:9", r#"["08:00"]"#, "", ""),
        line(2, "own:9", r#""08:00""#, "", ""),
    ];
    let got = left(&[("med_reminders", lines)], "BEGIN:VALARM")?;
    assert_eq!(got, (0, Vec::new()));
    Ok(())
}

#[test]
fn a_date_that_cant_be_read_is_left_out_of_the_feed_and_named() -> Result<(), String> {
    let followup = |due: &str| format!(r#"{{"text":"x","done":false,"due":{due},"show_for":[]}}"#);
    for body in [followup(r#""soon""#), followup("5"), "[]".to_owned()] {
        let rows = vec![own(1, &body, ""), own(2, &followup(r#""2026-11-20""#), "")];
        let got = left(&[("followups", rows)], "SUMMARY:Sanguity follow-up")?;
        assert_eq!(got, (1, vec![("followups", 1)]), "{body}");
    }
    let request = |sent: &str| {
        format!(r#"{{"to":"x","rule":"hipaa","status":"waiting","sent":{sent},"show_for":[]}}"#)
    };
    let stateless = r#"{"to":"x","rule":"hipaa","sent":"2026-11-01","show_for":[]}"#;
    let import = r#","import_id":null"#;
    for body in [request(r#""soon""#), stateless.to_owned(), "5".to_owned()] {
        let rows = vec![
            own(1, &body, import),
            own(2, &request(r#""2026-11-01""#), import),
        ];
        let got = left(&[("records_requests", rows)], "SUMMARY:Sanguity records")?;
        assert_eq!(got, (1, vec![("records_requests", 1)]), "{body}");
    }
    let appeal = |rule: &str| {
        format!(
            r#"{{"of":"bill","bill":1,"rule":{rule},"level":"provider","status":"drafting","days":{{"file":30}},"denied":"2026-11-02","show_for":[]}}"#
        )
    };
    for body in [appeal("5"), "\"x\"".to_owned()] {
        let rows = vec![own(1, &body, ""), own(2, &appeal(r#""other""#), "")];
        let got = left(&[("claim_appeals", rows)], "SUMMARY:Sanguity appeal")?;
        assert_eq!(got, (1, vec![("claim_appeals", 1)]), "{body}");
    }
    // one that is done, or answered, is not in the feed whatever its date says
    let done = r#"{"text":"x","done":true,"due":"soon","show_for":[]}"#;
    let received = r#"{"to":"x","rule":"hipaa","status":"received","sent":"soon","show_for":[]}"#;
    let got = left(
        &[
            ("followups", vec![own(1, done, "")]),
            ("records_requests", vec![own(1, received, import)]),
        ],
        "BEGIN:VEVENT",
    )?;
    assert_eq!(got, (0, Vec::new()));
    Ok(())
}

#[test]
fn a_feed_of_a_clock_that_cant_be_written_is_not_made() -> Result<(), String> {
    let of = Notices::new(
        &tables(&[]),
        Value::Null,
        "9999-12-31T23:00:00-05:00",
        "2026-11-15",
        "UTC",
    )?;
    assert_eq!(built(&of), Err(LogicError::Clock));
    Ok(())
}

#[test]
fn vtimezones_match_python() -> Result<(), String> {
    let rows = lines(FEEDS, "zone");
    assert!(rows.len() >= 16);
    for (number_, args, theirs) in rows {
        let zone = Zone::named(text(at(&args, 0))).ok_or("no zone")?;
        let year = |i| i32::try_from(number(at(&args, i))).map_err(|e| e.to_string());
        let got = vtimezone(&zone, year(1)?, year(2)?);
        assert_eq!(unfolded(&got), unfolded(text(&theirs)), "line {number_}");
        assert_eq!(got, text(&theirs), "line {number_}");
    }
    Ok(())
}

/// A feed's all-day supplies, as `day summary`, and what it left out
fn supplies(
    of: &Notices,
    full: bool,
    watch: (&Value, bool),
) -> Result<(Vec<String>, Built), String> {
    let (rows, ctx, set) = (&of.rows, of.world.ctx(), feed(None, full));
    let built = build(of.put.as_ref(), rows, watch, &set, None, &ids(), &ctx);
    let built = built.map_err(|e| e.to_string())?;
    let lines = unfolded(&built.text);
    let day = |line: &str| line.strip_prefix("DTSTART;VALUE=DATE:").map(str::to_owned);
    let (mut out, mut on) = (Vec::new(), None);
    for line in &lines {
        on = day(line).or(on);
        if let Some(said) = line.strip_prefix("SUMMARY:") {
            out.extend(on.take().map(|day| format!("{day} {said}")));
        }
    }
    Ok((out, built))
}

/// By the line that can be read alone it would end three weeks later, on a day that is not its own
#[test]
fn a_supply_that_cant_be_counted_is_in_the_feed_today() -> Result<(), String> {
    let none = Value::Null;
    let why = "because something in the records couldn't be read. Details are in Sanguity.";
    for edition in [Edition::Server, Edition::Phone] {
        let of = half_read(edition, Some(""), &[])?;
        let (said, built) = supplies(&of, true, (&none, false))?;
        assert_eq!(said, ["20261115 Supply: Examplol\\, counted to 2026-11-22"]);
        assert!(built.left_out.is_empty() && !built.text.replace("\r\n ", "").contains(why));
        for second in DAMAGED.iter().map(|s| Some(*s)).chain([None]) {
            let of = half_read(edition, second, &[])?;
            for full in [true, false] {
                let (said, built) = supplies(&of, full, (&none, false))?;
                assert_eq!(said, ["20261115 Sanguity refill"], "{second:?}");
                let left = LeftOut {
                    table: Table("med_reminders"),
                    id: 2,
                };
                assert_eq!(built.left_out, [left], "{second:?}");
                let text = unfolded(&built.text).join("\n");
                assert_eq!(text.matches(why).count(), 1, "{second:?}");
            }
        }
        // the phone's doses, all or some
        let of = half_read(edition, Some(""), &[])?;
        let both = [
            "20261115 Supply: Examplol\\, counted to 2026-11-22",
            "20261115 Sanguity refill",
        ];
        assert_eq!(supplies(&of, true, (&none, true))?.0, both);
        let some = parsed(r#"{"med_doses":[5]}"#)?;
        assert_eq!(supplies(&of, true, (&some, false))?.0, both);
    }
    Ok(())
}

#[test]
fn a_supplys_own_row_that_cant_be_read_is_named_in_a_feed() -> Result<(), String> {
    let none = Value::Null;
    for (numbers, said, named) in [
        (r#""remind":true,"counts":5"#, 1, true),
        (r#""remind":5,"counts":[]"#, 1, true),
        (r#""remind":true,"off":"no""#, 1, true),
        (r#""remind":false,"counts":5"#, 0, false),
        (r#""remind":true,"off":true,"counts":5"#, 0, false),
    ] {
        let row = format!(r#"{{"med":"own:1","name":"Examplol",{numbers}}}"#);
        // beside one that asks, of a medicine no longer listed
        let other = own(8, r#"{"med":"own:9","remind":true}"#, "");
        let more = [("med_supply", vec![own(7, &row, ""), other])];
        let of = half_read(Edition::Server, Some(""), &more)?;
        let (got, built) = supplies(&of, false, (&none, false))?;
        assert_eq!(got.len(), said, "{numbers}");
        let left: Vec<_> = built.left_out.iter().map(|l| (l.table.0, l.id)).collect();
        let its = if named {
            vec![("med_supply", 7)]
        } else {
            vec![]
        };
        assert_eq!(left, its, "{numbers}");
    }
    // each of its own in a person's calendar: a count that is made again takes the place of none
    let of = half_read(Edition::Server, Some(""), &[])?;
    let (_, built) = supplies(&of, false, (&none, true))?;
    let uids = unfolded(&built.text);
    let uids: std::collections::BTreeSet<_> =
        uids.iter().filter(|l| l.starts_with("UID:")).collect();
    assert_eq!(uids.len(), built.text.matches("BEGIN:VEVENT").count());
    Ok(())
}
