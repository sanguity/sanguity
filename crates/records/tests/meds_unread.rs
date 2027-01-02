//! That nothing a supply's count, its notice or the calendar reads is lost without a word. Every column and every field
//! of them is damaged, one at a time, over a profile whose five supplies are all running low: the answer is then the
//! whole profile's, or the supply is told of as one that can't be counted. And that nothing 0.4.2 itself keeps is
//! called unreadable

#[path = "common/assembly.rs"]
mod assembly;
mod common;
#[path = "common/notices.rs"]
mod notices;

use std::collections::{BTreeMap, BTreeSet};
use std::io::Read;

use common::recorded::{World, cases, parsed, rows as recorded_rows, world};
use notices::{Notices, an_import, field, ids, items, own, recorded_watch, rows, tables, text};
use pycompat::date::Date;
use pycompat::json::{Style, Value, write};
use records::assemble::{Assembled, Mode, Passed, assemble_without};
use records::body::watch::{WatchFiles, load};
use records::error::LogicError;
use records::meds::doses::{Dose, Entry, Medicines, PhoneDose};
use records::meds::due::due_refills;
use records::meds::held::{self, Field};
use records::meds::list::Fill;
use records::meds::schedule;
use records::meds::supply::{
    Profile, Supply, Unread, doses_unread, estimate, lead_of, lead_unread, phoned,
};
use records::reports::calendar::{Feed, build};
use records::snapshot::ctx::{Attached, FileError, FileRef, Listing, Settings};
use records::snapshot::rows::{COLUMNS, Rows};
use records::{Edition, Table};

// a test program uses the helpers it needs; naming the others keeps them from being reported as unused
const _: fn() = || {
    let _ = (
        assembly::person,
        assembly::import,
        assembly::event,
        assembly::held,
        assembly::put_together,
        notices::lines,
        notices::line,
        notices::string,
        notices::int,
        notices::at,
        notices::number,
        notices::seconds,
        notices::half_read,
        notices::together,
        notices::DAMAGED,
        Notices::stamp,
        Notices::medicines,
        Notices::unread,
    );
};
const _: fn(Notices) -> Rows = |of| of.rows;

// ------------------------------------------------------------ the profile

const NOW: &str = "2026-11-15T14:05:00Z";
const TODAY: &str = "2026-11-15";
/// Its medications: one of the person's own that was counted, one of the records by its fill's quantity, one by the
/// person's usual days, one by its fill's days, and one by the person's usual quantity
const A: &str = "own:1";
const B: &str = "sampledol";
const C: &str = "fictionol";
const D: &str = "madeupine";
const E: &str = "inventol";
const ALL: [&str; 5] = [A, B, C, D, E];
/// Those with a schedule, which doses count for
const SCHEDULED: [&str; 3] = [A, B, E];
/// Those whose days before are the profile's
const LED: [&str; 4] = [A, B, C, E];

const DAYS: &str = r#"["mo","tu","we","th","fr","sa","su"]"#;

fn line(id: i64, med: &str, amount: i64, more: &str) -> String {
    let body = format!(
        r#"{{"med":"{med}","name":"Made up","times":["08:00"],"amounts":[{{"amount":{amount},"unit":"tablet"}}],"days":{DAYS},"from":"2026-01-01","until":null,"tz":"UTC"{more}}}"#
    );
    own(id, &body, r#","remind":1,"paused":0"#)
}

fn event(id: i64, body: &str, detail: &str) -> String {
    format!(
        r#"{{"id":{id},"import_id":1,"profile_id":1,"cost_seq":null,"key_hash":null,"body":{body},"detail":{detail},"cost":null}}"#
    )
}

/// A correction to the event of source key `key`
fn correction(id: i64, action: &str, key: &str, value: &str) -> String {
    format!(
        r#"{{"id":{id},"profile_id":1,"target":"ab","target_key":"{key}","action":"{action}","other":null,"other_key":null,"value":{value},"created_by":1,"at":{id}}}"#
    )
}

fn setting(id: i64, key: &str, of: &str, value: &str) -> String {
    format!(
        r#"{{"id":{id},"key":"{key}",{of},"value":{value},"sealed":null,"changed":1,"changed_by":null}}"#
    )
}

fn whole_tables() -> Value {
    let doses = [
        r#"{"med":"own:1","name":"Examplol","t":"2026-11-12T08:00","status":"taken","note":"","slot":"08:00","amount":8,"unit":"tablet","asneeded":false,"tz":"UTC"}"#,
        r#"{"med":"inventol","name":"Inventol","t":"2026-11-05T09:00","status":"late","amount":12,"unit":"tablet"}"#,
        r#"{"med":"inventol","name":"Inventol","t":"2026-11-06T09:00","status":"taken","amount":null,"unit":""}"#,
        r#"{"med":"inventol","name":"Inventol","t":"2026-11-07T09:00","status":"skipped","amount":null,"unit":""}"#,
    ];
    let numbers = [
        r#"{"med":"own:1","name":"Examplol","usual_days":null,"usual_qty":null,"counts":[{"day":"2026-11-10","amount":84,"unit":"tablet"}],"lead":null,"remind":true,"off":false}"#,
        r#"{"med":"sampledol","name":"Sampledol","remind":true}"#,
        r#"{"med":"fictionol","name":"Fictionol","usual_days":30,"remind":true}"#,
        r#"{"med":"madeupine","name":"Madeupine","lead":30,"remind":true}"#,
        r#"{"med":"inventol","name":"Inventol","usual_qty":{"amount":42,"unit":"tablets"},"remind":true}"#,
    ];
    let rest = r#""strength":"5 mg","dose":"One a day","route":"By mouth","status":"Taking","prescriber":"Dr. Made Up","note":"A note","reason":"""#;
    let entry = [
        format!(
            r#"{{"key":"own:1","own":true,"name":"Examplol","start":"2026-01-01","stop":"2026-06-01",{rest},"again":[{{"from":"2026-07-01","to":"","reason":"","anew":true}}],"marked":{{"day":"2026-06-01","at":1780300800}}}}"#
        ),
        r#"{"key":"fictionol","own":false,"note":"A note","start":"2025-12-01"}"#.to_owned(),
    ];
    let answered = r#","asneeded":false,"dose":null,"answered":{"latest":"2026-11-10","taken":[{"strength":"10mg","stopped":"2026-09-01","end":"2026-09-01"}]},"resumed":[["2026-02-01","2026-03-01"]]"#;
    let usual = r#","times":[],"amounts":[],"asneeded":true,"dose":{"amount":10,"unit":"tablet"}"#;
    let listing = |id: i64, title: &str, more: &str| {
        event(
            id,
            &format!(r#"{{"k":"med","t":"2026-01-01","title":"{title}","sub":"One a day"}}"#),
            &format!(
                r#"{{"type":"med","status":"Active","instructions":"One a day","prescriber":"Dr. Made Up","src":"Made-up clinic","rxnorm":"111"{more}}}"#
            ),
        )
    };
    let fill = |id: i64, day: &str, title: &str, detail: &str| {
        event(
            id,
            &format!(r#"{{"k":"rx","t":"{day}","title":"{title}","key":"made:{id}"}}"#),
            detail,
        )
    };
    let stopped =
        r#"{"type":"med","status":"Stopped","instructions":"Two a day","end":"2026-09-01"}"#;
    let events = vec![
        listing(11, "Sampledol 5 mg", ""),
        event(
            12,
            r#"{"k":"med","t":"2026-03-01","title":"Sampledol 10 mg"}"#,
            stopped,
        ),
        // dated as it was filled by a correction
        fill(
            13,
            "2026-11-12",
            "Sampledol 5 mg",
            r#"{"quantity":"60 TAB","provider":"Made-up Pharmacy"}"#,
        ),
        fill(
            14,
            "2026-11-10",
            "Sampledol 5 mg",
            r#"{"type":"claim","status":"Denied","quantity":"90 TAB"}"#,
        ),
        fill(
            15,
            "2026-11-06",
            "Sampledol 5 mg",
            r#"{"type":"claim","status":"Paid","replacedBy":"made:9","quantity":"90 TAB"}"#,
        ),
        // hidden by a correction
        fill(
            16,
            "2026-11-11",
            "Sampledol 5 mg",
            r#"{"quantity":"90 TAB"}"#,
        ),
        event(
            17,
            r#"{"k":"rx","t":"2026-11-11","title":"Sampledol 5 mg","hidden":1}"#,
            r#"{"quantity":"90 TAB"}"#,
        ),
        listing(21, "Fictionol 5 mg", ""),
        fill(22, "2026-10-26", "Fictionol 5 mg", "null"),
        listing(31, "Madeupine 5 mg", ""),
        // named as the listing is by a correction
        fill(32, "2026-11-01", "Madeup 5 mg", r#"{"daysSupply":35}"#),
        listing(41, "Inventol 5 mg", ""),
        fill(42, "2026-11-01", "Inventol 5 mg", r#"{"quantity":null}"#),
        event(
            51,
            r#"{"k":"visit","t":"2026-11-01","title":"A visit"}"#,
            "null",
        ),
    ];
    tables(&[
        (
            "profiles",
            vec![r#"{"id":1,"name":"Made Up","created":1,"linked_build":0,"build_mtime":null,"watch_file":"daily.json","records_rev":1,"settings_seeded":0,"uid":"ab"}"#.to_owned()],
        ),
        (
            "imports",
            vec![an_import("{}"), an_import("{}").replace(r#""id":1"#, r#""id":2"#)],
        ),
        ("events", events),
        (
            "med_entries",
            entry
                .iter()
                .zip(1..)
                .map(|(body, id)| own(id, body, ""))
                .collect(),
        ),
        (
            "med_reminders",
            vec![
                line(1, A, 1, r#","asneeded":false,"dose":null"#),
                line(2, A, 3, ""),
                line(3, B, 3, answered),
                line(4, E, 1, ""),
                line(5, E, 1, usual),
            ],
        ),
        (
            "med_doses",
            doses.iter().zip(1..).map(|(body, id)| own(id, body, "")).collect(),
        ),
        (
            "med_supply",
            numbers.iter().zip(1..).map(|(body, id)| own(id, body, "")).collect(),
        ),
        (
            "edits",
            vec![
                correction(1, "hide", "made:16", r#"{"only":false,"was":{"t":"2026-11-11"}}"#),
                correction(2, "rename", "made:32", r#"{"title":"Madeupine 5 mg"}"#),
                correction(3, "date", "made:13", r#"{"t":"2026-11-01"}"#),
            ],
        ),
        (
            "settings",
            vec![
                setting(1, "meds.refillLead", r#""profile_id":1,"user_id":null"#, "14"),
                setting(2, "dates.timeZone", r#""profile_id":null,"user_id":1"#, r#""UTC""#),
            ],
        ),
        (
            "notify_optins",
            vec![r#"{"user_id":1,"profile_id":1,"kind":"refills","created":1}"#.to_owned()],
        ),
        (
            "notify_sent",
            vec![
                r#"{"id":1,"key":"refills:1:ab:2026-01-01:1","user_id":1,"profile_id":1,"kind":"refills","state":"sent","tries":1,"next_at":1,"created":1,"sent":1}"#.to_owned(),
            ],
        ),
    ])
}

/// The phone's: a dose of more than the schedule's, of the day before in New York, and one of each other status
const WATCH: &str = r#"{"tz":"America/New_York","updated":"2026-11-15","med_doses":[
    ["2026-11-14T03:30:00Z","Examplol","taken",8,"tablet","Made up"],
    ["2026-11-13T03:30:00Z","Examplol","skipped",null,null,"Made up"],
    ["2026-11-13T04:30:00Z","Examplol","snoozed",null,"",null]]}"#;

fn whole_world() -> Result<World, String> {
    Ok(Notices::new(&tables(&[]), Value::Null, NOW, TODAY, "UTC")?.world)
}

/// The profile's one watch file: where it is, what it holds, and whether the folder of the imports' can be listed
struct Daily<'a> {
    bytes: Option<&'a [u8]>,
    there: bool,
    listed: bool,
}

fn daily(file: &FileRef) -> bool {
    matches!(file, FileRef::WatchFile { .. } | FileRef::WatchOwn)
}

impl Attached for Daily<'_> {
    fn open(&self, file: &FileRef) -> Result<Box<dyn Read + '_>, FileError> {
        match self.bytes.filter(|_| self.exists(file)) {
            Some(bytes) => Ok(Box::new(bytes)),
            None => Err(FileError::Unreadable),
        }
    }

    fn exists(&self, file: &FileRef) -> bool {
        self.there && daily(file)
    }

    fn list(&self, _: Listing) -> Result<Vec<Box<str>>, FileError> {
        match self.listed {
            true => Ok(Vec::new()),
            false => Err(FileError::Unreadable),
        }
    }

    fn same(&self, a: &FileRef, b: &FileRef) -> bool {
        a == b || daily(a) && daily(b)
    }
}

// ------------------------------------------------------------ what is answered

/// What one medication's supply is answered with
#[derive(Clone, Debug, PartialEq)]
struct Said {
    count: Option<String>,
    /// Of its notices: the day it ends, or that it can't be counted
    notices: Vec<String>,
    /// Whether the calendar has its running low, and that it can't be counted
    calendar: [bool; 2],
}

struct Answer {
    of: BTreeMap<&'static str, Said>,
    /// The rows a notice and the calendar name
    named: [BTreeSet<(&'static str, i64)>; 2],
}

/// Why there is no answer: who asks is given an error, and nothing else
#[derive(Debug, PartialEq)]
struct Refused(String);

impl Said {
    /// Told by all three
    fn told(&self) -> bool {
        self.count
            .as_ref()
            .is_some_and(|c| c.contains(r#""unread":true"#))
            && self.notices.iter().any(|n| n == "unread")
            && self.calendar[1]
    }
}

fn compact(value: &Value) -> String {
    let style = Style {
        ascii: false,
        sort_keys: false,
        compact: true,
    };
    write(value, style)
}

/// The records as whoever answers for a supply puts them together: without the lines, the numbers and the typed doses
/// whose bodies can't be read, which would leave none
fn together(rows: &mut Rows, world: &World) -> Result<Option<Assembled>, LogicError> {
    let bodies = rows.bodies()?.clone();
    let rev = &assembly::rev;
    let put = |rows: &Rows, without| {
        assemble_without(
            bodies.clone(),
            rows,
            &world.ctx(),
            Mode::Shown,
            rev,
            without,
        )
    };
    let lists = ["med_reminders", "med_supply", "med_doses"];
    match put(rows, Passed::default()) {
        Err(LogicError::Unreadable(Table(table))) if lists.contains(&table) => {}
        made => return made,
    }
    let read = |body: &Value| matches!(body, Value::Object(_));
    let mut without = Passed::default();
    let lost = rows
        .med_reminders
        .iter()
        .filter(|r| !read(&r.body) && r.paused == 0);
    without.lines = lost.map(|r| (r.id, None)).collect();
    let lost = rows.med_supply.iter().filter(|r| !read(&r.body));
    without.supply = lost.map(|r| r.id).collect();
    let lost = rows.med_doses.iter().filter(|r| !read(&r.body));
    without.doses = lost.map(|r| r.id).collect();
    rows.med_reminders.retain(|r| read(&r.body));
    rows.med_supply.retain(|r| read(&r.body));
    rows.med_doses.retain(|r| read(&r.body));
    put(rows, without)
}

fn answered(mut rows: Rows, files: &Daily<'_>, world: &World) -> Result<Answer, Refused> {
    let refused = |e: LogicError| Refused(e.to_string());
    let (ctx, edition) = (world.ctx(), world.edition);
    let of = WatchFiles {
        files,
        may_clear: false,
        others: &[],
    };
    // as whoever asks goes on without what can't be read
    let (watch, lacks) = match load(&of, &rows, &ctx) {
        Ok(watch) => (
            watch.summary.map_or(Value::Null, Value::Object),
            watch.lacks || watch.doses,
        ),
        Err(_) => (Value::Null, true),
    };
    let put = together(&mut rows, world).map_err(refused)?;
    let put = put.ok_or_else(|| Refused("no records".to_owned()))?;
    let listed = |part: &str| items(put.records().rest.get(part).unwrap_or(&Value::Null));
    let lines = schedule::lines(listed("reminders"));
    let phone = phoned(&watch, edition, ctx.zone);
    let phone_unread = lacks || doses_unread(&watch, edition);
    let profile = Profile {
        medications: put.medications(),
        lines: &lines,
        doses: put.doses(),
        phone: &phone,
        own: listed("supply"),
        unread: Unread {
            lead: lead_unread(&rows, Some(1)),
            ..put.uncounted(phone_unread)
        },
    };
    let lead = lead_of(&Settings::resolve(&rows, Some(1), None, edition));
    let counts = estimate(&profile, ctx.today, lead, ctx.zone);
    let medicines = Medicines {
        records: put.records(),
        medications: put.medications(),
        doses: put.doses(),
        watch: &watch,
    };
    let unread = put.uncounted(phone_unread);
    let due = due_refills(&medicines, &unread, &rows, &ids(), &ctx).map_err(refused)?;
    let feed = Feed {
        profile: 1,
        profile_name: "Made Up",
        user: Some(1),
        full: false,
        labs: false,
        meds: true,
        tz: None,
    };
    let built = build(
        Some(&put),
        &rows,
        (&watch, lacks),
        &feed,
        None,
        &ids(),
        &ctx,
    );
    let built = built.map_err(refused)?;
    let text = built.text.replace("\r\n ", "");
    let said = |key: &'static str| {
        let tag = format!("refills:1:{}:", ids().tag(key));
        let notices = due.due.iter().filter_map(|d| d.key.strip_prefix(&tag));
        let notices = notices
            .filter_map(|d| d.strip_suffix(":1"))
            .map(str::to_owned);
        let shown = ["", "|unread"].map(|more| {
            let uid = ids().uid(&format!("1|supply|{key}{more}"));
            text.contains(&format!("UID:{uid}"))
        });
        let count = counts.iter().find(|e| e.key == key);
        let said = Said {
            count: count.map(|e| compact(&Value::Object(Supply::write(e)))),
            notices: notices.collect(),
            calendar: shown,
        };
        (key, said)
    };
    let rest = due.rest_left_out.iter().map(|(table, id)| (table.0, *id));
    let lines = due.left_out.iter().map(|id| ("med_reminders", *id));
    let own = due.supply_left_out.iter().map(|id| ("med_supply", *id));
    Ok(Answer {
        of: ALL.map(said).into(),
        named: [
            lines.chain(own).chain(rest).collect(),
            built.left_out.iter().map(|l| (l.table.0, l.id)).collect(),
        ],
    })
}

/// The profile's answer with its tables and its watch file so
fn answer(tables: &Value, watch: &[u8], world: &World) -> Result<Answer, Refused> {
    let read = rows(tables).map_err(Refused)?;
    let files = Daily {
        bytes: Some(watch),
        there: true,
        listed: true,
    };
    answered(read, &files, world)
}

/// Whether a count is one that is running low
fn low(said: &Said) -> bool {
    let count = said.count.as_ref();
    count.is_some_and(|c| c.contains(r#""low":true"#) && !c.contains(r#""unread""#))
        && said.notices.len() == 1
        && said.calendar == [true, false]
}

// ------------------------------------------------------------ the damage

/// What a field may hold that 0.4.2 keeps there, so that another such value is no damage
#[derive(Clone, Copy, Debug)]
enum Kept {
    Words,
    /// Words, or a number read as some
    Said,
    /// A real day, or ""
    Day,
    /// A time that begins with one
    Time,
    /// "HH:MM"
    Clock,
    Weekday,
    Status,
    /// A record's kind
    Kind,
    /// A record's end, in words too
    End,
    YesNo,
    /// Yes, no or a number of it
    Flag,
    /// A fill's days, in words too
    Days,
    /// From the first to the second
    Number(f64, f64),
    /// From 1 to this
    Whole(f64),
    /// A list, an object: what is in them has lines of its own
    List,
    Object,
    /// Only what is there
    This,
    /// Anything: nothing reads it
    Any,
}

fn amount_of(v: &Value) -> Option<f64> {
    match v {
        Value::Int(n) => n.to_f64(),
        Value::Float(x) => Some(*x),
        _ => None,
    }
}

impl Kept {
    fn may_hold(self, v: &Value) -> bool {
        let said = match v {
            Value::Str(said) => Some(said.as_str()),
            _ => None,
        };
        let real = |day: &str| day.len() == 10 && Date::parse(day).is_some();
        let n = amount_of(v);
        match self {
            Kept::Words => said.is_some(),
            Kept::End => said.is_some_and(|s| s.len() != 10 || real(s)),
            Kept::Days => said.is_some() || n.is_some_and(|n| n >= 0.0),
            Kept::Said => said.is_some() || n.is_some(),
            Kept::Day => said.is_some_and(|day| day.is_empty() || real(day)),
            Kept::Time => said.is_some_and(|t| t.is_empty() || real(pycompat::text::first(t, 10))),
            Kept::Clock | Kept::Weekday | Kept::Status | Kept::Kind | Kept::This => false,
            Kept::YesNo => matches!(v, Value::Bool(_)),
            Kept::Flag => matches!(v, Value::Bool(_) | Value::Int(_)),
            Kept::Number(least, most) => n.is_some_and(|n| (least..=most).contains(&n)),
            Kept::Whole(most) => {
                matches!(v, Value::Int(_)) && n.is_some_and(|n| (1.0..=most).contains(&n))
            }
            Kept::List => matches!(v, Value::Array(items) if items.is_empty()),
            Kept::Object => matches!(v, Value::Object(_)),
            Kept::Any => false,
        }
    }
}

/// What each field is damaged to: every other kind, and what is out of any range
const WRONG: [&str; 17] = [
    "true",
    "false",
    "0",
    "5",
    "-3",
    "2.5",
    "100000000",
    "1000000000000000000000000000000",
    r#""""#,
    r#""soon""#,
    r#""2026-13-45""#,
    r#""9999-99-99""#,
    "[]",
    "[5]",
    "[[5]]",
    "{}",
    r#"{"made":"up"}"#,
];

/// `value` with what is at `path` made `to`, its keys and places parted by dots; false where there is nothing there
fn set(value: &mut Value, path: &str, to: &Value) -> bool {
    let (key, rest) = match path.split_once('.') {
        Some((key, rest)) => (key, Some(rest)),
        None => (path, None),
    };
    let held = match value {
        Value::Object(map) => {
            if rest.is_none() {
                map.insert(key.to_owned(), to.clone());
                return true;
            }
            map.get_mut(key)
        }
        Value::Array(items) => key.parse().ok().and_then(|at: usize| items.get_mut(at)), // weakened: no place, said below
        _ => None,
    };
    match (held, rest) {
        (Some(held), Some(rest)) => set(held, rest, to),
        (Some(held), None) => {
            held.clone_from(to);
            true
        }
        (None, _) => false,
    }
}

/// The tables with what is at `path` of the row `row` of `table` made `to`
fn damaged(whole: &Value, table: &str, row: usize, path: &str, to: &str) -> Result<Value, String> {
    let mut out = whole.clone();
    let to = parsed(to)?;
    match set(&mut out, &format!("{table}.{row}.{path}"), &to) {
        true => Ok(out),
        false => Err(format!("nothing at {table} {row} {path}")),
    }
}

/// Who is told of a field's damage, of the medications counted
#[derive(Clone, Copy, Debug, PartialEq)]
enum Told {
    /// No one: the answer is the whole profile's whatever it holds
    Same,
    /// These, whose count it bears on or may
    Of(&'static [&'static str]),
    /// These by some of its damage, while the answer after the rest is the whole profile's
    SomeOf(&'static [&'static str]),
    /// These by some of its damage, while the rest is answered with an error
    OfOr(&'static [&'static str]),
    /// Whoever asks is given an error, and no answer
    Error,
    /// No one, as who asked isn't known: the count and the calendar are the whole profile's, and the rows say that one
    /// of them was left out
    Nobody,
}

use Told::{Error, Nobody, Of, OfOr, Same, SomeOf};

/// A field of a row's body: its path, what it may hold, and who is told of it on a server and on a phone
type Row = (&'static str, usize, &'static str, Kept, Told, Option<Told>);

/// Every field the count, its notice or the calendar reads of a body, damaged where a medication rests on it. The place
/// is the row's among the profile's
const FIELDS: &[Row] = &[
    // a schedule line; one that a form wouldn't have saved is left out on a phone
    ("med_reminders", 1, "med", Kept::Words, Of(&ALL), None),
    (
        "med_reminders",
        1,
        "name",
        Kept::Words,
        Same,
        Some(SomeOf(&[A])),
    ),
    ("med_reminders", 1, "times", Kept::List, Of(&[A]), None),
    ("med_reminders", 1, "times.0", Kept::Clock, Of(&[A]), None),
    ("med_reminders", 1, "amounts", Kept::List, Of(&[A]), None),
    (
        "med_reminders",
        1,
        "amounts.0",
        Kept::Object,
        Of(&[A]),
        None,
    ),
    (
        "med_reminders",
        1,
        "amounts.0.amount",
        Kept::Number(0.0, 1e5),
        Of(&[A]),
        None,
    ),
    (
        "med_reminders",
        1,
        "amounts.0.unit",
        Kept::Words,
        Of(&[A]),
        None,
    ),
    ("med_reminders", 1, "days", Kept::List, Of(&[A]), None),
    ("med_reminders", 1, "days.0", Kept::Weekday, Of(&[A]), None),
    ("med_reminders", 1, "from", Kept::Day, Of(&[A]), None),
    ("med_reminders", 1, "until", Kept::Day, Of(&[A]), None),
    (
        "med_reminders",
        1,
        "tz",
        Kept::Words,
        Same,
        Some(SomeOf(&[A])),
    ),
    ("med_reminders", 1, "asneeded", Kept::YesNo, Of(&[A]), None),
    ("med_reminders", 4, "dose", Kept::Object, Of(&[E]), None),
    (
        "med_reminders",
        4,
        "dose.amount",
        Kept::Number(0.0, 1e5),
        Of(&[E]),
        None,
    ),
    ("med_reminders", 4, "dose.unit", Kept::Words, Of(&[E]), None),
    ("med_reminders", 2, "answered", Kept::This, Of(&[B]), None),
    (
        "med_reminders",
        2,
        "answered.latest",
        Kept::Day,
        Of(&[B]),
        None,
    ),
    (
        "med_reminders",
        2,
        "answered.taken",
        Kept::List,
        Of(&[B]),
        None,
    ),
    (
        "med_reminders",
        2,
        "answered.taken.0",
        Kept::This,
        Of(&[B]),
        None,
    ),
    (
        "med_reminders",
        2,
        "answered.taken.0.strength",
        Kept::Words,
        Of(&[B]),
        None,
    ),
    (
        "med_reminders",
        2,
        "answered.taken.0.stopped",
        Kept::Day,
        Of(&[B]),
        None,
    ),
    (
        "med_reminders",
        2,
        "answered.taken.0.end",
        Kept::Day,
        Of(&[B]),
        None,
    ),
    ("med_reminders", 2, "resumed", Kept::List, Of(&[B]), None),
    ("med_reminders", 2, "resumed.0", Kept::This, Of(&[B]), None),
    ("med_reminders", 2, "resumed.0.0", Kept::Day, Of(&[B]), None),
    ("med_reminders", 2, "resumed.0.1", Kept::Day, Of(&[B]), None),
    // a typed dose: whose it is, when, and how much
    ("med_doses", 0, "med", Kept::Words, Of(&SCHEDULED), None),
    ("med_doses", 0, "name", Kept::Words, Same, None),
    ("med_doses", 0, "t", Kept::Time, Of(&[A]), None),
    ("med_doses", 0, "status", Kept::Status, Of(&[A]), None),
    (
        "med_doses",
        0,
        "amount",
        Kept::Number(0.0, 1e5),
        Of(&[A]),
        None,
    ),
    ("med_doses", 0, "unit", Kept::Words, Of(&[A]), None),
    (
        "med_doses",
        2,
        "amount",
        Kept::Number(0.0, 1e5),
        Of(&[E]),
        None,
    ),
    ("med_doses", 0, "note", Kept::Any, Same, None),
    ("med_doses", 0, "slot", Kept::Any, Same, None),
    ("med_doses", 0, "asneeded", Kept::Any, Same, None),
    ("med_doses", 0, "tz", Kept::Any, Same, None),
    // the person's own numbers; those of no one may be of the one that has no others
    ("med_supply", 0, "med", Kept::Words, Of(&[A]), None),
    ("med_supply", 0, "name", Kept::Any, Same, None),
    ("med_supply", 0, "counts", Kept::List, Of(&[A]), None),
    ("med_supply", 0, "counts.0", Kept::This, Of(&[A]), None),
    ("med_supply", 0, "counts.0.day", Kept::Day, Of(&[A]), None),
    (
        "med_supply",
        0,
        "counts.0.amount",
        Kept::Number(0.0, 1e5),
        Of(&[A]),
        None,
    ),
    (
        "med_supply",
        0,
        "counts.0.unit",
        Kept::Words,
        Of(&[A]),
        None,
    ),
    ("med_supply", 0, "remind", Kept::YesNo, Of(&[A]), None),
    ("med_supply", 0, "off", Kept::YesNo, Of(&[A]), None),
    (
        "med_supply",
        2,
        "usual_days",
        Kept::Whole(400.0),
        Of(&[C]),
        None,
    ),
    ("med_supply", 3, "lead", Kept::Whole(60.0), Of(&[D]), None),
    ("med_supply", 4, "usual_qty", Kept::This, Of(&[E]), None),
    (
        "med_supply",
        4,
        "usual_qty.amount",
        Kept::Number(1e-9, 1e5),
        Of(&[E]),
        None,
    ),
    (
        "med_supply",
        4,
        "usual_qty.unit",
        Kept::Words,
        Of(&[E]),
        None,
    ),
    // an entry: what holds something else stops the list, as a stop would go unsaid; what holds nothing of another kind
    // is as if it said nothing
    ("med_entries", 0, "key", Kept::Words, OfOr(&ALL), None),
    ("med_entries", 0, "own", Kept::YesNo, Of(&[A]), None),
    ("med_entries", 0, "name", Kept::Words, OfOr(&[A]), None),
    ("med_entries", 0, "strength", Kept::Words, OfOr(&[A]), None),
    ("med_entries", 0, "dose", Kept::Words, OfOr(&[A]), None),
    ("med_entries", 0, "route", Kept::Words, OfOr(&[A]), None),
    ("med_entries", 0, "start", Kept::Day, OfOr(&[A]), None),
    ("med_entries", 0, "stop", Kept::Day, OfOr(&[A]), None),
    ("med_entries", 0, "status", Kept::Words, OfOr(&[A]), None),
    (
        "med_entries",
        0,
        "prescriber",
        Kept::Words,
        OfOr(&[A]),
        None,
    ),
    ("med_entries", 0, "note", Kept::Words, OfOr(&[A]), None),
    ("med_entries", 0, "reason", Kept::Words, OfOr(&[A]), None),
    ("med_entries", 0, "again", Kept::List, OfOr(&[A]), None),
    ("med_entries", 0, "again.0", Kept::This, Error, None),
    (
        "med_entries",
        0,
        "again.0.from",
        Kept::Day,
        OfOr(&[A]),
        None,
    ),
    ("med_entries", 0, "again.0.to", Kept::Day, OfOr(&[A]), None),
    (
        "med_entries",
        0,
        "again.0.reason",
        Kept::Words,
        OfOr(&[A]),
        None,
    ),
    (
        "med_entries",
        0,
        "again.0.anew",
        Kept::YesNo,
        Of(&[A]),
        None,
    ),
    ("med_entries", 0, "marked", Kept::Any, Same, None),
    ("med_entries", 1, "hidden", Kept::YesNo, Of(&[C]), None),
    ("med_entries", 1, "start", Kept::Day, OfOr(&[C]), None),
    // a record: a fill that counts, one hidden, one named and one dated by a correction, and the listings
    ("events", 2, "k", Kept::Kind, Of(&[B]), None),
    ("events", 0, "k", Kept::Kind, Of(&[B]), None),
    ("events", 2, "t", Kept::Time, Of(&[B]), None),
    ("events", 0, "t", Kept::Time, Of(&[B]), None),
    ("events", 2, "title", Kept::Words, Of(&ALL), None),
    ("events", 7, "title", Kept::Words, Of(&ALL), None),
    ("events", 0, "sub", Kept::Said, Of(&[B]), None),
    ("events", 0, "end", Kept::End, Of(&[B]), None),
    ("events", 6, "hidden", Kept::Flag, Of(&[B]), None),
    ("events", 5, "key", Kept::Words, Of(&[B]), None),
];

/// The same of a record's details
const DETAILS: &[Row] = &[
    ("events", 3, "type", Kept::Words, Of(&[B]), None),
    ("events", 3, "status", Kept::Said, Of(&[B]), None),
    ("events", 4, "replacedBy", Kept::Said, Of(&[B]), None),
    ("events", 2, "quantity", Kept::Said, Of(&[B]), None),
    ("events", 2, "provider", Kept::Said, Of(&[B]), None),
    ("events", 2, "pharmacy", Kept::Said, Of(&[B]), None),
    ("events", 10, "daysSupply", Kept::Days, Of(&[D]), None),
    ("events", 10, "supply", Kept::Days, Of(&[D]), None),
    ("events", 0, "status", Kept::Said, Of(&[B]), None),
    ("events", 0, "instructions", Kept::Said, Of(&[B]), None),
    ("events", 0, "prescriber", Kept::Said, Of(&[B]), None),
    ("events", 0, "src", Kept::Said, Of(&[B]), None),
    ("events", 0, "rxnorm", Kept::Said, Of(&[B]), None),
    ("events", 1, "end", Kept::End, Of(&[B]), None),
    ("events", 1, "stop", Kept::End, Of(&[B]), None),
];

/// The same of a correction, which may be of any medication's record
const CORRECTIONS: &[Row] = &[
    ("edits", 0, "only", Kept::YesNo, Of(&ALL), None),
    ("edits", 0, "holds", Kept::List, Of(&ALL), None),
    ("edits", 1, "title", Kept::Words, Of(&ALL), None),
    ("edits", 2, "t", Kept::Time, Of(&ALL), None),
];

/// A column: what it may hold, who is told on a server and on a phone. One that must hold something is damaged by
/// nothing too, `true`
type Column = (&'static str, Kept, bool, Told);

const ID: Kept = Kept::This;

/// Every column of the tables a count, its notice or the calendar reads, each with the row damaged
const TABLES: &[(&str, usize, &[Column])] = &[
    (
        "med_reminders",
        1,
        &[
            ("id", ID, true, Of(&ALL)),
            ("profile_id", ID, true, Of(&ALL)),
            ("body", Kept::This, true, Of(&ALL)),
            ("remind", ID, true, Of(&ALL)),
            ("created_by", ID, false, Same),
            ("created_name", ID, true, Same),
            ("created", ID, true, Same),
            ("changed_by", ID, false, Same),
            ("changed_name", ID, false, Same),
            // a count says when the schedule changed
            ("changed", ID, false, Of(&ALL)),
            ("paused", ID, true, Of(&ALL)),
        ],
    ),
    (
        "med_doses",
        0,
        &[
            ("id", ID, true, Of(&SCHEDULED)),
            ("profile_id", ID, true, Of(&SCHEDULED)),
            ("body", Kept::This, true, Of(&SCHEDULED)),
            ("created_by", ID, false, Same),
            ("created_name", ID, true, Same),
            ("created", ID, true, Same),
            ("changed_by", ID, false, Same),
            ("changed_name", ID, false, Same),
            ("changed", ID, false, Same),
        ],
    ),
    (
        "med_entries",
        0,
        &[
            ("id", ID, true, Error),
            ("profile_id", ID, true, Error),
            ("body", Kept::This, true, Error),
            ("created_by", ID, false, Same),
            ("created_name", ID, true, Same),
            ("created", ID, true, Same),
            ("changed_by", ID, false, Same),
            ("changed_name", ID, false, Same),
            ("changed", ID, false, Same),
        ],
    ),
    (
        "med_supply",
        0,
        &[
            ("id", ID, true, Of(&[A])),
            ("profile_id", ID, true, Of(&[A])),
            ("body", Kept::This, true, Of(&[A])),
            ("created_by", ID, false, Same),
            ("created_name", ID, true, Same),
            ("created", ID, true, Same),
            ("changed_by", ID, false, Same),
            ("changed_name", ID, false, Same),
            ("changed", ID, false, Same),
        ],
    ),
    (
        "events",
        2,
        &[
            ("id", ID, true, Of(&ALL)),
            ("profile_id", ID, true, Of(&ALL)),
            ("import_id", ID, true, Of(&[B])),
            ("cost_seq", ID, false, Same),
            ("key_hash", ID, false, Same),
            ("body", Kept::This, true, Of(&ALL)),
            ("detail", Kept::This, false, Of(&[B])),
            ("cost", ID, false, Same),
        ],
    ),
    (
        "edits",
        0,
        &[
            ("id", ID, true, Error),
            ("profile_id", ID, true, Error),
            ("target", ID, true, Error),
            ("target_key", ID, true, Error),
            ("action", ID, true, Error),
            ("other", ID, false, Error),
            ("other_key", ID, false, Error),
            ("value", Kept::This, false, Of(&ALL)),
            ("created_by", ID, false, Same),
            ("at", ID, true, Same),
        ],
    ),
    (
        "settings",
        0,
        &[
            ("id", ID, true, Of(&LED)),
            ("key", ID, true, Of(&LED)),
            ("profile_id", ID, false, Of(&LED)),
            ("user_id", ID, false, Of(&LED)),
            ("value", Kept::Whole(60.0), false, Of(&LED)),
            ("sealed", Kept::Whole(60.0), false, Of(&LED)),
            ("changed", ID, true, Same),
            ("changed_by", ID, false, Same),
        ],
    ),
    (
        "imports",
        0,
        &[
            ("id", ID, true, Same),
            ("profile_id", ID, true, Same),
            ("at", ID, true, Same),
            ("origin", ID, true, Same),
            ("format", ID, true, Same),
            ("meta", ID, true, Same),
            ("synced", ID, false, Same),
            ("connection_id", ID, false, Same),
            ("note", ID, false, Same),
            ("name", ID, false, Same),
            ("created_by", ID, false, Same),
        ],
    ),
    (
        "profiles",
        0,
        &[
            ("id", ID, true, Error),
            ("name", ID, true, Same),
            ("created", ID, true, Same),
            ("linked_build", ID, true, Same),
            ("build_mtime", ID, false, Same),
            ("watch_file", ID, false, Of(&SCHEDULED)),
            ("records_rev", ID, true, Same),
            ("settings_seeded", ID, true, Same),
            ("uid", ID, false, Error),
        ],
    ),
    (
        "memberships",
        0,
        &[
            ("user_id", ID, true, Nobody),
            ("profile_id", ID, true, Nobody),
            ("role", ID, true, Nobody),
        ],
    ),
    (
        "users",
        0,
        &[
            ("id", ID, true, Nobody),
            ("username", ID, true, Same),
            ("is_admin", ID, true, Nobody),
            ("disabled", ID, true, Nobody),
            ("created", ID, true, Same),
        ],
    ),
    (
        "notify_optins",
        0,
        &[
            ("user_id", ID, true, Nobody),
            ("profile_id", ID, true, Nobody),
            ("kind", ID, true, Nobody),
            ("created", ID, true, Same),
        ],
    ),
    (
        "notify_sent",
        0,
        &[
            ("id", ID, true, Error),
            ("key", ID, true, Error),
            ("user_id", ID, true, Error),
            ("profile_id", ID, false, Error),
            ("kind", ID, true, Error),
            ("state", ID, true, Error),
            ("tries", ID, true, Error),
            ("next_at", ID, true, Error),
            ("created", ID, true, Error),
            ("sent", ID, false, Error),
        ],
    ),
];

/// The tables of which nothing of a supply's count is made
const OTHERS: &[&str] = &[
    "activity",
    "calendar_feeds",
    "claim_appeals",
    "connect_pending",
    "connections",
    "cost_bills",
    "cost_marks",
    "cost_plans",
    "csv_maps",
    "doc_catalog",
    "doc_links",
    "doc_rules",
    "doc_tags",
    "document_text",
    "documents",
    "family_entries",
    "followups",
    "import_undos",
    "insurance_plans",
    "jobs",
    "journal",
    "journal_photos",
    "journal_spots",
    "labmap_changes",
    "labmaps",
    "latest_seen",
    "look_marks",
    "meta",
    "news_seen",
    "notify_topics",
    "outside_contacts",
    "records_requests",
    "results",
    "same_results",
    "series",
    "share_links",
    "sqlite_sequence",
    "sync_changes",
    "sync_removed",
    "sync_skipped",
    "unit_choices",
    "upload_files",
    "uploads",
    "visit_prep_items",
    "visit_preps",
];

/// The worlds of a server and of a phone, each with the whole profile's answer
fn worlds(tables: &Value) -> Result<[(World, Answer); 2], String> {
    let one = |edition| {
        let mut world = whole_world()?;
        world.edition = edition;
        let whole = answer(tables, WATCH.as_bytes(), &world).map_err(|e| e.0)?;
        Ok::<_, String>((world, whole))
    };
    Ok([one(Edition::Server)?, one(Edition::Phone)?])
}

/// What was wrong with the answers, each said
#[derive(Default)]
struct Wrong(Vec<String>);

type Keys = BTreeSet<&'static str>;

impl Wrong {
    fn add(&mut self, what: &str, said: &str) {
        self.0.push(format!("{what}: {said}"));
    }

    fn none(self) -> Result<(), String> {
        match self.0.as_slice() {
            [] => Ok(()),
            all => Err(format!("{} wrong\n{}", all.len(), all.join("\n"))),
        }
    }

    /// Holds the answer after some damage to the whole profile's, and the rows it names to `named`, and gives who was
    /// told; none for an error
    fn held_to(
        &mut self,
        what: &str,
        whole: &Answer,
        got: Result<Answer, Refused>,
        named: &[(&'static str, i64)],
    ) -> Option<Keys> {
        let got = got.ok()?; // weakened: an error is an answer too, of which the caller is told by none
        let mut told = Keys::new();
        for (key, said) in &got.of {
            if said.told() {
                told.insert(*key);
            } else if Some(said) != whole.of.get(key) {
                self.add(what, &format!("{key} without a word: {said:?}"));
            }
        }
        let named = named.iter().copied().filter(|_| !told.is_empty());
        let named: BTreeSet<_> = named.collect();
        let [notice, mut calendar] = got.named.clone();
        // a dose's reminder needs the days of its medication too
        calendar.retain(|row| row.0 != "med_reminders" || named.contains(row));
        if notice != named || calendar != named {
            self.add(what, &format!("names {:?}", got.named));
        }
        Some(told)
    }

    /// Holds who was told of a field's damage, each time, to who is to be
    fn told_as(&mut self, what: &str, expected: Told, each: &[Option<Keys>]) {
        let keys = |of: &[&'static str]| of.iter().copied().collect::<Keys>();
        let as_said = |told: &Option<Keys>| match (expected, told) {
            (Same | Nobody, Some(told)) => told.is_empty(),
            (Of(of) | OfOr(of), Some(told)) => *told == keys(of),
            (SomeOf(of), Some(told)) => told.is_empty() || *told == keys(of),
            (Error | OfOr(_), None) => true,
            _ => false,
        };
        let errors = each.iter().filter(|told| told.is_none()).count();
        let mixed = !matches!(expected, OfOr(_)) || (1..each.len()).contains(&errors);
        if each.is_empty() || !mixed || !each.iter().all(as_said) {
            self.add(what, &format!("{each:?} for {expected:?}"));
        }
    }
}

/// The number of a row of the profile's
fn id_of(tables: &Value, table: &str, row: usize) -> i64 {
    notices::number(field(notices::at(field(tables, table), row), "id"))
}

/// The fields of these rows, each damaged in every way it can be
fn each_damaged(fields: &[Row], part: &str) -> Result<(), String> {
    let whole_ = whole_tables();
    let mut wrong = Wrong::default();
    for (world, whole) in &worlds(&whole_)? {
        for (table, row, path, kept, told, on_phone) in fields {
            let id = id_of(&whole_, table, *row);
            let what = format!("{:?} {table} {id} {path}", world.edition);
            let mut each = Vec::new();
            for to in WRONG {
                if kept.may_hold(&parsed(to)?) {
                    continue;
                }
                let tables = damaged(&whole_, table, *row, &format!("{part}.{path}"), to)?;
                let got = answer(&tables, WATCH.as_bytes(), world);
                each.push(wrong.held_to(&format!("{what} {to}"), whole, got, &[(table, id)]));
            }
            let expected = match (world.edition, on_phone) {
                (Edition::Phone, Some(told)) => *told,
                _ => *told,
            };
            wrong.told_as(&what, expected, &each);
        }
    }
    wrong.none()
}

#[test]
fn the_profile_is_running_low_of_all_and_whole() -> Result<(), String> {
    for (world, whole) in &worlds(&whole_tables())? {
        for (key, said) in &whole.of {
            assert!(low(said), "{:?} {key} {said:?}", world.edition);
        }
        assert!(whole.named.iter().all(BTreeSet::is_empty));
    }
    Ok(())
}

#[test]
fn a_damaged_line_is_told() -> Result<(), String> {
    let of: Vec<Row> = FIELDS
        .iter()
        .filter(|f| f.0 == "med_reminders")
        .copied()
        .collect();
    each_damaged(&of, "body")
}

#[test]
fn a_damaged_dose_or_number_is_told() -> Result<(), String> {
    let those = ["med_doses", "med_supply"];
    let of: Vec<Row> = FIELDS
        .iter()
        .filter(|f| those.contains(&f.0))
        .copied()
        .collect();
    each_damaged(&of, "body")
}

#[test]
fn a_damaged_entry_is_told_or_refused() -> Result<(), String> {
    let of: Vec<Row> = FIELDS
        .iter()
        .filter(|f| f.0 == "med_entries")
        .copied()
        .collect();
    each_damaged(&of, "body")
}

#[test]
fn a_damaged_record_is_told() -> Result<(), String> {
    let of: Vec<Row> = FIELDS.iter().filter(|f| f.0 == "events").copied().collect();
    each_damaged(&of, "body")
}

#[test]
fn a_damaged_record_s_details_are_told() -> Result<(), String> {
    each_damaged(DETAILS, "detail")
}

#[test]
fn a_damaged_correction_is_told() -> Result<(), String> {
    each_damaged(CORRECTIONS, "value")
}

/// A column damaged to this, or what is no JSON at all in one that holds some
const UNREADABLE: &str = "made-up damage";

/// The rows of `tables`, a stored value of `column` being one that couldn't be read: given as nothing, and counted
fn unreadable(tables: &Value, table: &'static str, column: &'static str) -> Result<Rows, String> {
    let mut rows = rows(tables)?;
    rows.unread.add(table, column);
    Ok(rows)
}

#[test]
fn a_damaged_column_is_told() -> Result<(), String> {
    let whole_ = whole_tables();
    let mut wrong = Wrong::default();
    let files = Daily {
        bytes: Some(WATCH.as_bytes()),
        there: true,
        listed: true,
    };
    for (world, whole) in &worlds(&whole_)? {
        for (table, row, columns) in TABLES {
            for (column, kept, must, told) in *columns {
                let what = format!("{:?} {table}.{column}", world.edition);
                // whose row it is can be told where its number is read and the row isn't left out
                let named: &[_] = match *column {
                    "body" | "detail" | "value" | "import_id" if *table != "settings" => {
                        &[(*table, id_of(&whole_, table, *row))]
                    }
                    _ => &[],
                };
                let json = [
                    "body",
                    "detail",
                    "cost",
                    "value",
                    "sealed",
                    "meta",
                    "note",
                    "build_mtime",
                ];
                let json = json.contains(column);
                let tried = match json {
                    true => &[
                        "true",
                        "5.5",
                        r#""made up""#,
                        "[5]",
                        "{\"made\":5}",
                        UNREADABLE,
                    ][..],
                    false => &["true", "5.5", r#""made up""#, "5", "null", "[5]"][..],
                };
                let text = matches!(field_of(&whole_, table, *row, column), Value::Str(_))
                    || TEXTS.contains(column);
                let mut each = Vec::new();
                for to in tried {
                    let ordinary = match *to {
                        "null" => !must,
                        "5" => !text,
                        r#""made up""# => text,
                        r#"{"made":5}"# => json && !matches!(kept, Kept::Whole(_)),
                        _ => false,
                    };
                    if ordinary {
                        continue;
                    }
                    let got = if *to == UNREADABLE {
                        let null = r#"{"~null":"json"}"#;
                        let tables = damaged(&whole_, table, *row, column, null)?;
                        answered(unreadable(&tables, table, column)?, &files, world)
                    } else {
                        answer(
                            &damaged(&whole_, table, *row, column, to)?,
                            WATCH.as_bytes(),
                            world,
                        )
                    };
                    let said = format!("{what} {to}");
                    if *told == Nobody {
                        each.push(nobody(&mut wrong, &said, whole, got));
                        continue;
                    }
                    each.push(wrong.held_to(&said, whole, got, named));
                }
                wrong.told_as(&what, *told, &each);
            }
        }
    }
    wrong.none()
}

/// The columns that hold texts and are empty in the profile
const TEXTS: [&str; 5] = ["changed_name", "key_hash", "other", "other_key", "name"];

fn field_of<'a>(tables: &'a Value, table: &str, row: usize, column: &str) -> &'a Value {
    field(notices::at(field(tables, table), row), column)
}

/// Where who asked can't be told: the count and the calendar are the whole profile's, and no notice goes
fn nobody(
    wrong: &mut Wrong,
    what: &str,
    whole: &Answer,
    got: Result<Answer, Refused>,
) -> Option<Keys> {
    let got = got.ok()?; // weakened: none is no answer, which the caller holds to one
    for (key, said) in &got.of {
        let silent = whole.of.get(key).cloned().map(|said| Said {
            notices: Vec::new(),
            ..said
        });
        if Some(said) != silent.as_ref() {
            wrong.add(what, &format!("{key}: {said:?}"));
        }
    }
    Some(Keys::new())
}

/// The one import the records came with, left out: they are there all the same
#[test]
fn records_whose_import_can_t_be_read_are_counted() -> Result<(), String> {
    let mut whole_ = whole_tables();
    set(
        &mut whole_,
        "imports",
        &parsed(&format!("[{}]", an_import("{}")))?,
    );
    let Value::Object(all) = &mut whole_ else {
        return Err("no tables".to_owned());
    };
    // nor anything of the profile's own that makes records
    all.insert("med_entries", Value::Array(Vec::new()));
    for (world, whole) in &worlds(&whole_)? {
        assert!(whole.of.get(B).is_some_and(low));
        for column in ["id", "profile_id", "connection_id"] {
            let tables = damaged(&whole_, "imports", 0, column, r#""made up""#)?;
            let got = answer(&tables, WATCH.as_bytes(), world).map_err(|e| e.0)?;
            assert!(got.of == whole.of, "{:?} {column}", world.edition);
        }
    }
    Ok(())
}

/// The phone's doses, each cell damaged, and the file they are in
#[test]
fn a_damaged_dose_of_the_phone_is_told() -> Result<(), String> {
    let whole_ = whole_tables();
    let mut wrong = Wrong::default();
    // a server reads them on the watch's clock, and a phone on its own
    let cells: [(&str, Kept, Told, Option<Told>); 9] = [
        ("tz", Kept::This, Of(&SCHEDULED), Some(Same)),
        ("updated", Kept::Any, Same, None),
        ("med_doses", Kept::List, Of(&SCHEDULED), None),
        ("med_doses.0", Kept::This, Of(&SCHEDULED), None),
        ("med_doses.0.0", Kept::This, Of(&SCHEDULED), None),
        ("med_doses.0.1", Kept::Words, Of(&SCHEDULED), None),
        // a status in other words is read, and is no dose
        ("med_doses.0.2", Kept::Words, Of(&SCHEDULED), None),
        (
            "med_doses.0.3",
            Kept::Number(0.0, 1e5),
            Of(&SCHEDULED),
            None,
        ),
        ("med_doses.0.4", Kept::Words, Of(&SCHEDULED), None),
    ];
    for (world, whole) in &worlds(&whole_)? {
        for (path, kept, told, on_phone) in &cells {
            let what = format!("{:?} {path}", world.edition);
            let mut each = Vec::new();
            for to in WRONG {
                // one that names no clock is read on UTC
                if kept.may_hold(&parsed(to)?) || (*path, to) == ("tz", r#""""#) {
                    continue;
                }
                let mut watch = parsed(WATCH)?;
                if !set(&mut watch, path, &parsed(to)?) {
                    return Err(format!("nothing at {path}"));
                }
                let got = answer(&whole_, compact(&watch).as_bytes(), world);
                each.push(wrong.held_to(&format!("{what} {to}"), whole, got, &[]));
            }
            let expected = match (world.edition, on_phone) {
                (Edition::Phone, Some(told)) => *told,
                _ => *told,
            };
            wrong.told_as(&what, expected, &each);
        }
        // the app that sent it, and a second dose that wasn't taken, say nothing of how much was; and a number
        // written as a text is read as one
        for (path, to) in [
            ("med_doses.0.5", "5"),
            ("med_doses.1.3", r#""some""#),
            ("med_doses.0.3", r#""8""#),
        ] {
            let mut watch = parsed(WATCH)?;
            set(&mut watch, path, &parsed(to)?);
            let got = answer(&whole_, compact(&watch).as_bytes(), world);
            let told = wrong.held_to(path, whole, got, &[]);
            wrong.told_as(path, Same, &[told]);
        }
    }
    wrong.none()
}

/// A watch file that holds something else, or nothing that can be read, and a folder that can't be listed
#[test]
fn a_watch_file_that_can_t_be_read_is_told() -> Result<(), String> {
    let whole_ = whole_tables();
    let mut wrong = Wrong::default();
    for (world, whole) in &worlds(&whole_)? {
        let others: [Option<&[u8]>; 8] = [
            None,
            Some(b""),
            Some(b"made-up damage"),
            Some(b"\xff\xfe"),
            Some(b"5"),
            Some(b"null"),
            Some(b"[]"),
            Some(b"\"made up\""),
        ];
        let read = |bytes, listed| {
            answered(
                rows(&whole_).unwrap_or_default(),
                &Daily {
                    bytes,
                    there: true,
                    listed,
                },
                world,
            )
        };
        for bytes in others {
            let what = format!(
                "{:?} {:?}",
                world.edition,
                bytes.map(String::from_utf8_lossy)
            );
            let told = wrong.held_to(&what, whole, read(bytes, true), &[]);
            wrong.told_as(&what, Of(&SCHEDULED), &[told]);
        }
        let told = wrong.held_to("listed", whole, read(Some(WATCH.as_bytes()), false), &[]);
        let expected = match world.edition {
            Edition::Server => Same,
            Edition::Phone => Of(&SCHEDULED),
        };
        wrong.told_as("listed", expected, &[told]);
    }
    wrong.none()
}

/// Which file a profile reads isn't known where its own row can't be read
#[test]
fn the_phone_s_doses_of_a_lost_profile_are_told() -> Result<(), String> {
    let files = Daily {
        bytes: None,
        there: true,
        listed: true,
    };
    let of = WatchFiles {
        files: &files,
        may_clear: true,
        others: &[],
    };
    for (world, _) in &worlds(&whole_tables())? {
        for column in ["id", "uid"] {
            let tables = damaged(&whole_tables(), "profiles", 0, column, "5.5")?;
            let watch = load(&of, &rows(&tables)?, &world.ctx()).map_err(|e| e.to_string())?;
            assert!(watch.doses && watch.summary.is_none(), "{column}");
        }
        let none = load(&of, &Rows::default(), &world.ctx()).map_err(|e| e.to_string())?;
        assert!(!none.doses);
    }
    Ok(())
}

/// Another's setting, a clock of no doses, and the rows named by a sender that asks of doses too
#[test]
fn what_bears_on_no_count_is_not_told() -> Result<(), String> {
    let of = |whose: &str, value: &str| {
        let setting = setting(1, "meds.refillLead", whose, value);
        Ok::<_, String>(lead_unread(
            &rows(&tables(&[("settings", vec![setting])]))?,
            Some(1),
        ))
    };
    for (whose, told) in [
        (r#""profile_id":1,"user_id":null"#, true),
        (r#""profile_id":null,"user_id":null"#, true),
        (r#""profile_id":2,"user_id":null"#, false),
        (r#""profile_id":null,"user_id":1"#, false),
        (r#""profile_id":1,"user_id":1"#, false),
    ] {
        assert_eq!(of(whose, r#""soon""#)?, told, "{whose}");
        assert!(!of(whose, "60")?, "{whose}");
    }
    let whole_ = whole_tables();
    // a record that is hidden, and a correction no medication's record is changed by
    let hidden = damaged(&whole_, "events", 6, "detail.quantity", "[5]")?;
    let mut moved = whole_.clone();
    if let Value::Object(all) = &mut moved
        && let Some(Value::Array(edits)) = all.get_mut("edits")
    {
        edits.push(parsed(&correction(4, "kind", "made:51", "5"))?);
    }
    for (world, whole) in &worlds(&whole_)? {
        let none = answer(&whole_, br#"{"tz":5,"med_doses":[]}"#, world).map_err(|e| e.0)?;
        // a phone that was sent nothing has no file
        let files = Daily {
            bytes: None,
            there: false,
            listed: true,
        };
        let empty = answered(rows(&whole_)?, &files, world).map_err(|e| e.0)?;
        for got in [none, empty] {
            assert!(!got.of.values().any(Said::told), "{:?}", world.edition);
        }
        for tables in [&hidden, &moved] {
            let got = answer(tables, WATCH.as_bytes(), world).map_err(|e| e.0)?;
            assert!(got.of == whole.of, "{:?}", world.edition);
            assert!(got.named.iter().all(BTreeSet::is_empty));
        }
    }
    Ok(())
}

/// What is out of a form's range by a hair, which every other damage passes over
#[test]
fn a_number_or_a_unit_just_past_what_is_kept_is_told() -> Result<(), String> {
    let whole_ = whole_tables();
    let of = |letters| format!(r#"{{"amount":42,"unit":"{}"}}"#, "u".repeat(letters));
    let (past, kept) = (of(41), of(40));
    let mut wrong = Wrong::default();
    for (world, whole) in &worlds(&whole_)? {
        for (table, row, path, to, told) in [
            ("med_supply", 4, "body.usual_qty", past.as_str(), Of(&[E])),
            ("med_supply", 3, "body.lead", "61", Of(&[D])),
            ("med_supply", 3, "body.lead", "30.0", Of(&[D])),
            ("med_supply", 2, "body.usual_days", "401", Of(&[C])),
            ("med_supply", 2, "body.usual_days", "30.5", Of(&[C])),
            (
                "med_reminders",
                1,
                "body.amounts.0.amount",
                "100000.5",
                Of(&[A]),
            ),
            (
                "med_reminders",
                1,
                "body.amounts.0.amount",
                "-0.5",
                Of(&[A]),
            ),
            // whole, if written otherwise
            ("med_supply", 2, "body.usual_days", "30.0", Same),
        ] {
            let what = format!("{:?} {path} {to}", world.edition);
            let got = answer(
                &damaged(&whole_, table, row, path, to)?,
                WATCH.as_bytes(),
                world,
            );
            let got = wrong.held_to(&what, whole, got, &[(table, id_of(&whole_, table, row))]);
            wrong.told_as(&what, told, &[got]);
        }
        let tables = damaged(&whole_, "med_supply", 4, "body.usual_qty", &kept)?;
        let got = answer(&tables, WATCH.as_bytes(), world).map_err(|e| e.0)?;
        assert!(!got.of.values().any(Said::told), "{kept}");
    }
    wrong.none()
}

/// Of two that can't be counted, the rows of the one that asked are named, and a medication no longer taken is counted
/// for what can't be read only where it asked
#[test]
fn only_what_was_asked_for_is_named() -> Result<(), String> {
    let asked = damaged(&whole_tables(), "med_supply", 0, "body.counts", "5")?;
    let silent = |tables: &Value, row| damaged(tables, "med_supply", row, "body.remind", "false");
    let doses = damaged(&silent(&asked, 4)?, "med_doses", 1, "body.status", "5")?;
    let records = damaged(&silent(&asked, 1)?, "events", 2, "detail.quantity", "[5]")?;
    let over = damaged(
        &whole_tables(),
        "events",
        7,
        "detail.status",
        r#""Stopped""#,
    )?;
    let over = damaged(&over, "events", 8, "detail", r#"{"quantity":[5]}"#)?;
    for (world, _) in &worlds(&whole_tables())? {
        for (tables, key) in [(&doses, E), (&records, B)] {
            let got = answer(tables, WATCH.as_bytes(), world).map_err(|e| e.0)?;
            let count = got.of.get(key).and_then(|said| said.count.as_ref());
            assert!(
                count.is_some_and(|c| c.contains(r#""unread":true"#)),
                "{key}"
            );
            let named = [("med_supply", 1)].into();
            assert!(got.named.iter().all(|rows| *rows == named), "{key}");
        }
        let told = answer(&over, WATCH.as_bytes(), world).map_err(|e| e.0)?;
        assert!(
            told.of.get(C).is_some_and(Said::told),
            "{:?}",
            world.edition
        );
        let none = answer(&silent(&over, 2)?, WATCH.as_bytes(), world).map_err(|e| e.0)?;
        assert!(none.of.get(C).is_some_and(|said| said.count.is_none()));
    }
    Ok(())
}

/// An export starts from what was imported, which is nothing where no import can be read
#[test]
fn an_export_of_a_lost_import_is_of_none() -> Result<(), String> {
    let mut tables = damaged(&whole_tables(), "imports", 0, "id", "5.5")?;
    set(&mut tables, "imports.1.id", &parsed("5.5")?);
    let rows = rows(&tables)?;
    for (world, _) in &worlds(&whole_tables())? {
        let bodies = rows.bodies().map_err(|e| e.to_string())?.clone();
        let (rev, none) = (&assembly::rev, Passed::default());
        let made = assemble_without(bodies, &rows, &world.ctx(), Mode::AsImported, rev, none);
        assert!(made.map_err(|e| e.to_string())?.is_none());
    }
    Ok(())
}

// ------------------------------------------------------------ that no field is forgotten

fn names(fields: &[Field]) -> BTreeSet<String> {
    fields.iter().map(|(name, _)| (*name).to_owned()).collect()
}

/// The names `rows` damages at `under` of a table's body
fn tried(rows: &[Row], table: &str, under: &str) -> BTreeSet<String> {
    let of = rows.iter().filter(|row| row.0 == table);
    let names = of.filter_map(|row| match under {
        "" => Some(row.2),
        under => row.2.strip_prefix(under)?.strip_prefix('.'),
    });
    names
        .filter(|name| !name.contains('.'))
        .map(str::to_owned)
        .collect()
}

/// A table, a column or a field that isn't among those damaged above is to be decided on: it is damaged there, or said
/// to be none a count is made of
#[test]
fn every_table_column_and_field_is_decided() {
    let decided = TABLES.iter().map(|(table, ..)| *table);
    let decided: BTreeSet<&str> = decided.chain(OTHERS.iter().copied()).collect();
    let all: BTreeSet<&str> = COLUMNS.iter().map(|(table, _)| *table).collect();
    assert_eq!(decided, all);
    assert_eq!(TABLES.len() + OTHERS.len(), all.len());
    for (table, _, columns) in TABLES {
        let all = COLUMNS.iter().find(|(name, _)| name == table);
        let all: BTreeSet<&str> = all
            .map_or(&[][..], |(_, all)| *all)
            .iter()
            .copied()
            .collect();
        let decided: BTreeSet<&str> = columns.iter().map(|(column, ..)| *column).collect();
        assert_eq!(decided, all, "{table}");
    }
    for (rows, table, under, fields) in [
        (FIELDS, "med_reminders", "", held::LINE),
        (FIELDS, "med_reminders", "amounts.0", held::AMOUNT),
        (FIELDS, "med_reminders", "dose", held::AMOUNT),
        (FIELDS, "med_reminders", "answered", held::ANSWERED),
        (FIELDS, "med_reminders", "answered.taken.0", held::TAKEN),
        (FIELDS, "med_doses", "", held::DOSE),
        (FIELDS, "med_supply", "", held::NUMBERS),
        (FIELDS, "med_entries", "", held::ENTRY),
        (FIELDS, "med_entries", "again.0", held::AGAIN),
        (FIELDS, "events", "", held::EVENT),
        (DETAILS, "events", "", held::DETAIL),
        (CORRECTIONS, "edits", "", held::CORRECTION),
    ] {
        assert_eq!(tried(rows, table, under), names(fields), "{table} {under}");
    }
    let counts = ["amount", "day", "unit"].map(str::to_owned);
    assert_eq!(
        tried(FIELDS, "med_supply", "counts.0"),
        counts.clone().into()
    );
    let quantity = ["amount", "unit"].map(str::to_owned);
    assert_eq!(tried(FIELDS, "med_supply", "usual_qty"), quantity.into());
}

/// Each field of what a count is made of, by its name: one more doesn't compile until it is put here, where it is to be
/// damaged above too
const _: fn(Dose) = |dose| {
    let Dose {
        id: _,
        med: _,
        name: _,
        t: _,
        status: _,
        note: _,
        slot: _,
        amount: _,
        unit: _,
        asneeded: _,
        tz: _,
        by: _,
        at: _,
        changed: _,
        changed_by: _,
        rev: _,
        filed: _,
        unread: _,
    } = dose;
};
const _: fn(PhoneDose) = |dose| {
    let PhoneDose {
        t: _,
        name: _,
        status: _,
        dose: _,
        app: _,
        amount: _,
        unit: _,
    } = dose;
};
const _: fn(Entry) = |entry| {
    let Entry {
        t: _,
        slot: _,
        asneeded: _,
        status: _,
        amount: _,
        unit: _,
    } = entry;
};
const _: fn(Fill) = |fill| {
    let Fill {
        t: _,
        id: _,
        title: _,
        pharmacy: _,
        supply: _,
        quantity: _,
        void: _,
    } = fill;
};
const _: fn(Profile<'_>) = |of| {
    let Profile {
        medications: _,
        lines: _,
        doses: _,
        phone: _,
        own: _,
        unread,
    } = of;
    let Unread {
        lines: _,
        line: _,
        own: _,
        numbers: _,
        doses: _,
        dose: _,
        phone: _,
        records: _,
        lead: _,
    } = unread;
};

/// The fields any recorded row of 0.4.2's has in its body are those decided on, and each can be read
#[test]
fn no_recorded_row_has_a_field_unknown_or_unreadable() -> Result<(), String> {
    let mut seen = [0; 5];
    for layer in ["reminders", "rows"] {
        for case in cases(layer).map_err(|e| e.to_string())? {
            let Some(rows) = recorded_rows(&case)? else {
                continue;
            };
            let bodies = rows.med_reminders.iter().map(|r| (0, held::LINE, &r.body));
            let bodies = bodies.chain(rows.med_doses.iter().map(|r| (1, held::DOSE, &r.body)));
            let bodies = bodies.chain(rows.med_supply.iter().map(|r| (2, held::NUMBERS, &r.body)));
            let bodies = bodies.chain(rows.med_entries.iter().map(|r| (3, held::ENTRY, &r.body)));
            for (at, fields, body) in bodies {
                let Value::Object(body) = body else { continue };
                let keys: BTreeSet<String> =
                    body.iter().map(|(k, _)| k.as_str().to_owned()).collect();
                let more: Vec<_> = keys.difference(&names(fields)).cloned().collect();
                assert!(more.is_empty(), "{}: {more:?}", case.id);
                assert!(held::whole(body, fields), "{}: {at}", case.id);
                if let Some(n) = seen.get_mut(at) {
                    *n += 1;
                }
            }
            let events = rows.bodies.iter().flat_map(|bodies| &bodies.events);
            for event in events {
                let (Value::Object(body), Some(Value::Object(detail))) =
                    (&event.body, &event.detail)
                else {
                    continue;
                };
                if ["med", "rx"].contains(&text(field(&event.body, "k"))) {
                    assert!(held::whole(body, held::EVENT), "{}", case.id);
                    assert!(held::whole(detail, held::DETAIL), "{}", case.id);
                    seen[4] += 1;
                }
            }
        }
    }
    assert!(seen.iter().all(|n| *n > 20), "{seen:?}");
    Ok(())
}

// ------------------------------------------------------------ what is ordinary

/// What can't be read of a profile's supplies, by what a count is told of it: nothing
fn nothing_unread(what: &str, of: &Unread<'_>) {
    let none =
        of.lines.is_empty() && of.own.is_empty() && of.doses.is_empty() && of.records.is_empty();
    let flags = [of.line, of.numbers, of.dose, of.phone, of.lead];
    assert!(
        none && !flags.contains(&true),
        "{what}: {:?} {flags:?}",
        of.records
    );
}

/// What 0.4.2's forms, importers and exports keep, now or before: amounts of none and of 0, no unit, no zone, empty
/// lists, and rows from before a field was
#[test]
fn what_0_4_2_keeps_is_never_called_unreadable() -> Result<(), String> {
    let daily = r#""days":["mo"],"from":"2026-01-01""#;
    let replaced: Vec<(&str, usize, Vec<String>)> = vec![
        (
            "med_reminders",
            1,
            vec![
                // from before amounts, zones and what the records said
                format!(r#"{{"med":"own:1","name":"Examplol","times":["08:00"],{daily}}}"#),
                format!(
                    r#"{{"med":"own:1","name":"Examplol","times":["08:00"],"amounts":null,{daily},"until":null,"tz":"","asneeded":false,"dose":null,"answered":null,"resumed":null}}"#
                ),
                format!(
                    r#"{{"med":"own:1","name":"","times":["08:00","08:00"],"amounts":[{{"amount":null,"unit":""}},{{"amount":0,"unit":"tablet"}}],{daily},"until":"","tz":null,"resumed":[]}}"#
                ),
                format!(
                    r#"{{"med":"own:1","name":"Examplol","times":["08:00"],"amounts":[null],{daily},"answered":{{"latest":"","taken":[]}},"resumed":[["2026-02-01",null]]}}"#
                ),
                format!(
                    r#"{{"med":"own:1","name":"Examplol","times":[],"amounts":[],{daily},"asneeded":true,"dose":{{"amount":null,"unit":"ml"}},"answered":{{"latest":"2026-01-01","taken":[{{"strength":"","stopped":null,"end":null}}]}}}}"#
                ),
                format!(
                    r#"{{"med":"own:1","name":"Examplol","times":["08:00"],"amounts":[{{"amount":0.000001}}],{daily}}}"#
                ),
                r#"{"med":"own:1","name":"Examplol","times":["08:00"],"amounts":[{"amount":100000,"unit":null}],"days":[],"from":"2026-01-01"}"#.to_owned(),
            ],
        ),
        (
            "med_doses",
            0,
            [
                r#"{"med":"own:1","name":"Examplol","t":"2026-11-12T08:00","status":"taken","note":"","slot":null}"#,
                r#"{"med":"own:1","name":"Examplol","t":"2026-11-12T08:00","status":"late","note":"","slot":"08:00","amount":null,"unit":""}"#,
                r#"{"med":"own:1","name":"Examplol","t":"2026-11-12T08:00","status":"skipped","amount":0,"unit":null,"tz":""}"#,
                r#"{"med":null,"t":null,"status":null,"amount":null,"unit":null}"#,
            ]
            .map(str::to_owned)
            .into(),
        ),
        (
            "med_supply",
            0,
            [
                r#"{"med":"own:1"}"#,
                r#"{"med":"own:1","name":"","usual_days":null,"usual_qty":null,"counts":null,"lead":null,"remind":null,"off":null}"#,
                r#"{"med":"own:1","usual_days":400,"usual_qty":{"amount":0.0001,"unit":"ml"},"counts":[],"lead":60}"#,
                r#"{"med":"own:1","usual_days":1,"counts":[{"day":"2026-11-10","amount":0,"unit":"tablet"}],"lead":1}"#,
            ]
            .map(str::to_owned)
            .into(),
        ),
        (
            "med_entries",
            0,
            [
                r#"{"key":"own:1","own":true,"name":"Examplol","start":"2026-01-01"}"#,
                r#"{"key":"own:1","own":true,"name":"Examplol","start":"2026-01-01","stop":"","status":"","reason":"","strength":"","again":[],"hidden":false}"#,
                r#"{"key":"own:1","own":true,"name":"Examplol","start":"2026-01-01","stop":null,"again":null,"marked":null,"hidden":null}"#,
                r#"{"key":"own:1","own":true,"name":"Examplol","start":"2026-01-01","stop":"2026-02-01","again":[{"from":"2026-03-01"}]}"#,
            ]
            .map(str::to_owned)
            .into(),
        ),
        (
            "events",
            2,
            [
                r#"{"k":"rx","t":"2026","title":"Sampledol 5 mg"}"#,
                r#"{"k":"rx","t":"2026-11","title":"Sampledol 5 mg","end":"","sub":null}"#,
                r#"{"k":"med","t":"","title":"Sampledol 5 mg"}"#,
                r#"{"k":"rx","t":"2026-11-01T08:00:00-05:00","title":""}"#,
                r#"{"k":"rx","t":null,"title":null,"hidden":true}"#,
                r#"{"k":"med","t":"2026-11-01 08:00","title":"Sampledol 5 mg","end":"2026-12"}"#,
            ]
            .map(str::to_owned)
            .into(),
        ),
    ];
    let details = [
        "null",
        // a null that was stored
        r#"{"~null":"json"}"#,
        "{}",
        r#"{"daysSupply":null,"quantity":null,"status":null,"end":null}"#,
        r#"{"daysSupply":"30","quantity":60,"status":"","end":""}"#,
        r#"{"daysSupply":0,"quantity":"1 pack","end":"until finished","type":"rx"}"#,
        r#"{"daysSupply":"30 days","quantity":"60","end":"0001-01-01T00:00:00Z"}"#,
        r#"{"daysSupply":7.5,"supply":"45","stop":"2026-12-01","rxnorm":111}"#,
    ];
    let mut all: Vec<Value> = Vec::new();
    for (table, row, bodies) in &replaced {
        for body in bodies {
            all.push(damaged(&whole_tables(), table, *row, "body", body)?);
        }
    }
    for detail in details {
        all.push(damaged(&whole_tables(), "events", 2, "detail", detail)?);
    }
    for value in ["null", "{}", r#"{"was":{"title":"x"}}"#, r#"{"only":null}"#] {
        all.push(damaged(&whole_tables(), "edits", 0, "value", value)?);
    }
    for value in ["null", "1", "60"] {
        all.push(damaged(&whole_tables(), "settings", 0, "value", value)?);
    }
    for (world, _) in &worlds(&whole_tables())? {
        for tables in &all {
            let mut rows = rows(tables)?;
            let what = format!(
                "{:?} {}",
                world.edition,
                compact(field(tables, "med_doses"))
            );
            let put = together(&mut rows, world).map_err(|e| format!("{what}: {e}"))?;
            let put = put.ok_or("no records")?;
            let unread = Unread {
                lead: lead_unread(&rows, Some(1)),
                ..put.uncounted(false)
            };
            nothing_unread(&what, &unread);
            assert!(put.doses().iter().all(|d| !d.unread), "{what}");
            let said = answer(tables, WATCH.as_bytes(), world).map_err(|e| e.0)?;
            let counts: Vec<_> = said
                .of
                .values()
                .filter_map(|said| said.count.as_ref())
                .collect();
            assert!(!counts.iter().any(|c| c.contains("unread")), "{counts:?}");
        }
        for watch in [
            "{}",
            r#"{"tz":"","med_doses":[]}"#,
            r#"{"med_doses":null}"#,
            r#"{"tz":null,"med_doses":[["2026-11-14T03:30:00Z","Examplol","taken"]]}"#,
            r#"{"tz":"UTC","med_doses":[["2026-11-14T03:30:00Z","Examplol","taken",null,null,null]]}"#,
            r#"{"tz":"UTC","med_doses":[["2026-11-14T03:30:00Z","Examplol","taken",0,"",""],["2026-11-14T03:30:00Z","","taken",1]]}"#,
            r#"{"tz":"Nowhere/Made_Up","med_doses":[]}"#,
            r#"{"tz":"Nowhere/Made_Up"}"#,
        ] {
            let said = answer(&whole_tables(), watch.as_bytes(), world).map_err(|e| e.0)?;
            let counts = said.of.values().filter_map(|said| said.count.as_ref());
            assert!(!counts.into_iter().any(|c| c.contains("unread")), "{watch}");
        }
    }
    Ok(())
}

/// No recorded profile of 0.4.2's has anything that can't be read, but those recorded for being damaged
#[test]
fn no_recorded_profile_is_called_unreadable() -> Result<(), String> {
    let mut read = 0;
    for case in cases("reminders").map_err(|e| e.to_string())? {
        let Some(mut rows) = recorded_rows(&case)? else {
            continue;
        };
        let world = world(&case)?;
        let watch = recorded_watch(&case, &rows)?;
        let Ok(Some(put)) = together(&mut rows, &world) else {
            continue;
        };
        let profile = rows.profiles.first().map(|p| p.id);
        let unread = Unread {
            lead: lead_unread(&rows, profile),
            ..put.uncounted(doses_unread(&watch, world.edition))
        };
        nothing_unread(&case.id, &unread);
        assert!(put.doses().iter().all(|d| !d.unread), "{}", case.id);
        read += 1;
    }
    assert!(read > 10, "{read}");
    Ok(())
}
