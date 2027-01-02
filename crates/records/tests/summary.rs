//! The visit summary, what the page offers before it and what is asked of it, against what 0.4.2 answers

#[path = "common/assembly.rs"]
mod assembly;
mod common;

use std::io::Cursor;
use std::sync::Arc;

use assembly::{held, json, put_together};
use common::canon::dumps;
use common::recorded::{self, Case, World, case, cases, same};
use pycompat::date::{Date, DateTime};
use pycompat::json::{Int, Object, Value};
use pycompat::zone::Zone;
use records::assemble::{Assembled, Mode};
use records::body::cycle::{self, Shown};
use records::body::watch::{Watch, WatchFiles};
use records::error::{Limit, Refusal};
use records::import::epic::IMPORTER;
use records::import::{Ask, Budget, Files, Limits, Open, OpenError};
use records::meds::list::{Med, Span};
use records::reports::summary::{
    self, ALL_LEFT_OUT, Assembly, BAD_SINCE, Beside, Built, Choices, Cycle, NO_SECTION, NOT_ALL,
    NOT_HERE, NOT_UPCOMING, NOT_WHOLE, Printed, Summary, TOO_MANY_LABS, Watched,
};
use records::snapshot::ctx::{Ctx, Settings, Viewer};
use records::snapshot::records::{Map, Records, Series};
use records::snapshot::rows::{
    FamilyEntryRow, LabmapChangeRow, MedDoseRow, MedEntryRow, MedReminderRow, ResultBody,
    ResultRow, Rows, SeriesBody, SeriesRow, SettingRow,
};
use records::snapshot::shelf::Growth;
use records::snapshot::unread::Unread;
use records::{Edition, LogicError};

fn field<'a>(value: &'a Value, key: &str) -> &'a Value {
    match value {
        Value::Object(map) => map.get(key).unwrap_or(&Value::Null),
        _ => &Value::Null,
    }
}

fn list<'a>(value: &'a Value, key: &str) -> &'a [Value] {
    match field(value, key) {
        Value::Array(items) => items,
        _ => &[],
    }
}

fn text<'a>(value: &'a Value, key: &str) -> &'a str {
    match field(value, key) {
        Value::Str(text) => text,
        _ => "",
    }
}

fn texts(value: &Value, key: &str) -> Vec<String> {
    let all = list(value, key).iter().filter_map(|v| match v {
        Value::Str(text) => Some(text.clone()),
        _ => None,
    });
    all.collect()
}

/// Visit prep with nothing in it, of which this many values couldn't be read
fn printed(left_out: u64) -> Result<Printed, LogicError> {
    Ok(Printed {
        rows: Value::Null,
        left_out,
    })
}

/// The server's growth tables; None in a build without them
fn growth_tables() -> Option<Growth> {
    let path = recorded::repository().join("www/js/growth-lms.json");
    let text = std::fs::read_to_string(path).ok(); // weakened: a build without the file says it skips
    if text.is_none() {
        println!("skipped: no growth tables here");
    }
    text.and_then(|t| recorded::parsed(&t).ok()).map(Growth)
}

/// A case put together, as the summary's routes find it
struct Held {
    rows: Rows,
    world: World,
    assembled: Option<Assembled>,
    watch: Watched,
    cycle: Shown,
    /// Visit prep's recorded answers, the owner's first
    prep: Value,
}

fn prepared(case: &Case) -> Result<Option<Held>, String> {
    let Some((mut rows, mut world)) = held(case)? else {
        return Ok(None);
    };
    world.shelf.growth = growth_tables();
    let folder = recorded::files(case)?;
    let files = WatchFiles {
        files: &folder,
        may_clear: true,
        others: &[],
    };
    let ctx = world.ctx();
    let watch = summary::watch_of(&files, &rows, &ctx);
    let cycle = cycle::shown(&files, &rows, &ctx).map_err(|e| e.to_string())?;
    let assembled = put_together(&mut rows, &ctx, Mode::Shown).map_err(|e| e.to_string())?;
    Ok(Some(Held {
        prep: case.value("prep").unwrap_or(Value::Null),
        rows,
        world,
        assembled,
        watch,
        cycle,
    }))
}

impl Held {
    fn owner(&self) -> i64 {
        self.rows.users.first().map_or(0, |u| u.id)
    }

    fn editor(&self) -> i64 {
        let editors = self
            .rows
            .memberships
            .iter()
            .filter(|m| &*m.role == "editor");
        editors.map(|m| m.user_id).min().unwrap_or(0)
    }

    /// Runs `then` with the person's settings and zone
    fn assembly(&self) -> Assembly<'_> {
        match &self.assembled {
            Some(assembled) => Assembly::Records(assembled),
            None => Assembly::NoRecords,
        }
    }

    fn cycle(&self, user: i64) -> Option<Cycle<'_>> {
        let memberships = self.rows.memberships.iter();
        let role = memberships
            .filter(|m| m.user_id == user)
            .map(|m| &*m.role)
            .next();
        Cycle::of(role.unwrap_or_default(), &self.cycle)
    }

    fn as_person<T>(&self, user: i64, then: impl FnOnce(&Viewer<'_>) -> T) -> T {
        let profile = self.rows.profiles.first().map(|p| p.id);
        let settings = Settings::resolve(&self.rows, profile, Some(user), self.world.edition);
        let named = Zone::named(settings.text("dates.timeZone"));
        let zone = named.unwrap_or_else(|| self.world.zone.clone());
        then(&Viewer {
            user,
            settings: &settings,
            zone: &zone,
        })
    }

    fn options(&self, user: i64) -> Result<Value, String> {
        let ctx = self.world.ctx();
        let options = self.as_person(user, |viewer| {
            let cycle = self.cycle(user);
            summary::options(
                self.assembly(),
                &self.rows,
                &self.watch,
                cycle,
                viewer,
                &ctx,
            )
        });
        Ok(Value::Object(options.map_err(|e| e.to_string())?.0))
    }

    fn build(&self, user: i64, choices: &Choices) -> Result<Summary, LogicError> {
        Ok(self.built(user, choices)?.summary)
    }

    fn built(&self, user: i64, choices: &Choices) -> Result<Built, LogicError> {
        let ctx = self.world.ctx();
        let place = usize::from(user != self.owner());
        let person = list(&self.prep, "people").get(place);
        let prep = |appointment: Option<&str>| {
            let wanted = appointment.map_or(Value::Null, |a| Value::Str(a.to_owned()));
            let printed = person.map_or(&[][..], |p| list(p, "print"));
            let found = printed.iter().find(|p| field(p, "appointment") == &wanted);
            let rows = found.map_or_else(
                || json(r#"{"questions": [], "notes": [], "mention": []}"#),
                |p| field(p, "rows").clone(),
            );
            Ok(Printed { rows, left_out: 0 })
        };
        let beside = Beside {
            cycle: self.cycle(user),
            prep: &prep,
        };
        self.as_person(user, |viewer| {
            summary::build(
                self.assembly(),
                &self.rows,
                &self.watch,
                &beside,
                choices,
                viewer,
                &ctx,
            )
        })
    }
}

/// The request the recorder made, read as the route reads it
fn asked(request: &Value) -> Result<Choices, String> {
    summary::check(request).map_err(|Refusal(why)| why.to_owned())
}

fn put(value: &mut Value, key: &'static str, got: Value) {
    if let Value::Object(map) = value {
        map.insert(key, got);
    }
}

#[test]
fn summary_as_recorded() -> Result<(), String> {
    let mut compared = 0;
    let mut logs = 0;
    for case in cases("summary").map_err(|e| e.to_string())? {
        let recorded = case.value("summary")?;
        if recorded == Value::Null || recorded::is_summarised(&recorded) {
            continue;
        }
        let Some(held) = prepared(&case)? else {
            continue;
        };
        let user = held.owner();
        let options = held.options(user)?;
        let every: Vec<Value> = list(&options, "sections")
            .iter()
            .rev()
            .map(|s| field(s, "id").clone())
            .collect();
        let mut request = Object::new();
        request.insert("sections", Value::Array(every));
        let choices = asked(&Value::Object(request))?;
        let built = held.build(user, &choices);
        let built = built.map_err(|e| format!("{}: {e}", case.id))?.0;
        let profile = built.get("profile").cloned().unwrap_or(Value::Null);
        let (Value::Str(profile), Some(day)) = (
            &profile,
            Date::parse(text(&Value::Object(built.clone()), "prepared")),
        ) else {
            return Err(format!("{}: a summary", case.id));
        };
        logs += usize::from(
            field(field(&Value::Object(built.clone()), "measures"), "medlog") != &Value::Null,
        );
        let mut got = recorded.clone();
        put(&mut got, "options", options);
        put(
            &mut got,
            "filename",
            Value::Str(summary::filename(profile, day)),
        );
        put(&mut got, "summary", Value::Object(built));
        same("summary", &case, &got)?;
        compared += 1;
    }
    assert!(compared >= 15, "{compared}");
    assert!(logs >= 5, "{logs}");
    Ok(())
}

#[test]
fn choices_as_recorded() -> Result<(), String> {
    let mut compared = 0;
    for case in cases("choices").map_err(|e| e.to_string())? {
        let recorded = case.value("choices")?;
        if recorded == Value::Null || recorded::is_summarised(&recorded) {
            continue;
        }
        let Some(held) = prepared(&case)? else {
            continue;
        };
        let each = list(&recorded, "summary")
            .iter()
            .map(|one| (one, held.owner()))
            .chain([(field(field(&recorded, "editor"), "summary"), held.editor())]);
        for (one, user) in each {
            let built = held.build(user, &asked(field(one, "asked"))?);
            let built = built.map_err(|e| format!("{}: {e}", case.id))?.0;
            assert_eq!(
                dumps(&Value::Object(built)),
                dumps(field(one, "summary")),
                "{}",
                case.id
            );
            compared += 1;
        }
    }
    assert!(compared >= 3, "{compared}");
    Ok(())
}

/// Each section asked for alone is the one among them all
#[test]
fn every_section_alone_is_as_among_them_all() -> Result<(), String> {
    let case = case("server/made/readers");
    let held = prepared(&case)?.ok_or("no rows")?;
    let user = held.owner();
    let options = held.options(user)?;
    let recorded = case.value("summary")?;
    let all = field(&recorded, "summary");
    for section in list(&options, "sections") {
        let id = text(section, "id").to_owned();
        let key = match id.as_str() {
            "allergies" | "conditions" | "out_of_range" | "trends" | "medications" | "family"
            | "appointments" | "prep" => id.clone(),
            _ => continue,
        };
        let choices = Choices {
            sections: vec![id],
            ..Choices::default()
        };
        let built = held.build(user, &choices).map_err(|e| e.to_string())?.0;
        let got = built.get(&key).ok_or("the section")?;
        let mut expected = field(all, &key).clone();
        // the appointment chosen is marked only where one is
        if key == "appointments" {
            assert_eq!(dumps(got), dumps(&expected), "{key}");
            continue;
        }
        if expected == Value::Null {
            expected = got.clone();
        }
        assert_eq!(dumps(got), dumps(&expected), "{key}");
    }
    Ok(())
}

/// The sentences of the medication log's section go by the summary's period: here one that starts inside a schedule
#[test]
fn a_period_that_cuts_a_schedule_counts_its_own_days() -> Result<(), String> {
    let case = case("server/made/reminders");
    let held = prepared(&case)?.ok_or("no rows")?;
    let choices = Choices {
        since: Some("2026-11-01".to_owned()),
        sections: vec!["medlog".to_owned()],
        ..Choices::default()
    };
    let built = held
        .build(held.owner(), &choices)
        .map_err(|e| e.to_string())?
        .0;
    let log = field(built.get("measures").ok_or("measures")?, "medlog");
    assert_eq!(texts(log, "lead"), CUT_LEAD);
    Ok(())
}

const CUT_LEAD: [&str; 4] = [
    "Examplol: 8 of 40 scheduled doses taken (1 late), 1 skipped; 2 other doses logged",
    "Laterin: 1 of 7 scheduled doses taken",
    "Nightin: 1 of 6 scheduled doses taken",
    "Relievex: No scheduled doses in this period; 3 other doses logged",
];

#[test]
fn a_watch_file_that_cant_be_read_is_gone_without() -> Result<(), String> {
    let case = case("server/made/person");
    let (mut rows, world) = held(&case)?.ok_or("no rows")?;
    let mut folder = recorded::files(&case)?;
    let profile = folder.profile;
    let path = format!("<data>/profiles/{profile}/watch/daily.json");
    folder.held.insert(path.clone(), b"{".to_vec());
    if let Some(first) = rows.profiles.first_mut() {
        first.watch_file = Some(path.into());
    }
    let files = WatchFiles {
        files: &folder,
        may_clear: true,
        others: &[],
    };
    let watch = summary::watch_of(&files, &rows, &world.ctx());
    assert!(watch.unreadable && watch.watch.summary.is_none());
    let (mut rows, world) = held(&case)?.ok_or("no rows")?;
    let ctx = world.ctx();
    let assembled = put_together(&mut rows, &ctx, Mode::Shown).map_err(|e| e.to_string())?;
    let held = Held {
        cycle: closed(),
        prep: Value::Null,
        watch,
        rows,
        world,
        assembled,
    };
    let built = held
        .built(held.owner(), &sections(&["allergies"]))
        .map_err(|e| e.to_string())?;
    assert!(built.left_out.watch);
    assert_eq!(
        built.summary.0.get("unread"),
        Some(&Value::Str(NOT_WHOLE.to_owned()))
    );
    Ok(())
}

#[test]
fn caps_are_python_s() -> Result<(), String> {
    let draft: Vec<String> = (1..=40).map(|n| format!("{n}. question {n}")).collect();
    let questions = summary::question_list(&draft.join("\n"), Some(summary::MAX_QUESTIONS));
    assert_eq!(questions.len(), 30);
    assert_eq!(questions.first().map(String::as_str), Some("question 1"));
    assert_eq!(summary::question_list(&draft.join("\n"), None).len(), 40);
    assert_eq!(
        summary::question_list("  - a  b \n\n•\n12) c\n123) d\n", None),
        ["a b", "c", "123) d"]
    );

    let names = |n: usize| {
        let each: Vec<String> = (0..n).map(|i| format!("\"c{i}\"")).collect();
        json(&format!("{{\"leave_out\": [{}]}}", each.join(",")))
    };
    assert_eq!(asked(&names(200))?.leave_out.len(), 200);
    assert!(asked(&names(201)).is_err());

    // 20 conditions not active: 15 listed and the rest counted
    let (mut rows, world) = held(&case("server/made/person"))?.ok_or("no rows")?;
    let problems: Vec<String> = (0..20)
        .map(|i| {
            format!(
                "{{\"type\": \"Problem\", \"name\": \"Made {i:02}\", \"status\": \"Resolved\"}}"
            )
        })
        .collect();
    assembly::import(
        &mut rows,
        9000,
        json(&format!("{{\"problems\": [{}]}}", problems.join(","))),
    );
    let ctx = world.ctx();
    let assembled = put_together(&mut rows, &ctx, Mode::Shown).map_err(|e| e.to_string())?;
    let held = Held {
        cycle: closed(),
        prep: Value::Null,
        watch: Watched::default(),
        rows,
        world,
        assembled,
    };
    let choices = Choices {
        sections: vec!["conditions".to_owned()],
        ..Choices::default()
    };
    let built = held
        .build(held.owner(), &choices)
        .map_err(|e| e.to_string())?
        .0;
    let conditions = built.get("conditions").ok_or("conditions")?;
    assert_eq!(list(conditions, "other").len(), 15);
    let more = match field(conditions, "more") {
        Value::Int(Int::Small(n)) => *n,
        _ => 0,
    };
    assert!(more >= 5, "{more}");
    Ok(())
}

fn closed() -> Shown {
    Shown {
        on: false,
        since: Value::Null,
        deletion: None,
        spans: Vec::new(),
        marks: Vec::new(),
        count: 0,
        updated: Value::Null,
        passed: false,
    }
}

/// A series of results in words, each expecting other words than it says
fn told(name: &str, results: &[(String, String)]) -> Records {
    let txt: Vec<String> = results
        .iter()
        .map(|(day, words)| format!("[\"{day}\", \"{words}\"]"))
        .collect();
    let flags: Vec<String> = (0..results.len())
        .map(|n| format!("\"{n}\": {{\"unknown\": true, \"other\": true}}"))
        .collect();
    let rest = match json(&format!(
        "{{\"txt\": [{}], \"txtFlags\": {{{}}}}}",
        txt.join(","),
        flags.join(",")
    )) {
        Value::Object(rest) => rest,
        _ => Object::new(),
    };
    Records {
        labs: vec![Series {
            name: name.into(),
            unit: None,
            points: Vec::new(),
            rest,
        }],
        ..Records::default()
    }
}

#[test]
fn the_newest_three_words_of_a_test_are_said_and_the_rest_counted() {
    let mut results: Vec<(String, String)> = (1..=5)
        .map(|n| (format!("2026-03-0{n}"), format!("seen {n}")))
        .collect();
    results.push(("2026-03-06".to_owned(), "w".repeat(201)));
    let records = told("Made", &results);
    let zone = Zone::utc();
    let series = summary::labs::series(
        None,
        &records::calc::ranges::Config::read(&Value::Null),
        &zone,
        None,
    );
    let words = summary::labs::words(Some(&records), &zone);
    let mut out = Object::new();
    summary::labs::Period {
        series: &series,
        words: &words,
        named: &|name| name.to_owned(),
        since: "2026-01-01",
        now: "2026-11-15",
        format: "ymd",
    }
    .unjudged(&mut out);
    let expected = Value::Object(out);
    let row = list(&expected, "not_expected")
        .first()
        .cloned()
        .unwrap_or(Value::Null);
    let cut = format!("{}…", "w".repeat(199));
    let said = format!(
        r#"["Made", [["seen 4", "2026-03-04"], ["seen 5", "2026-03-05"], ["{cut}", "2026-03-06"]], 3]"#
    );
    assert_eq!(dumps(&row), dumps(&json(&said)));
    assert_eq!(
        text(&expected, "not_judged_said"),
        format!(
            "Given in words, not judged here: Made: seen 4 on 2026-03-04, seen 5 on 2026-03-05, {cut} on 2026-03-06 and 3 more."
        )
    );
}

#[test]
fn each_refusal_s_words() -> Result<(), String> {
    let refused = |body: &str| match summary::check(&json(body)) {
        Err(Refusal(why)) => why,
        Ok(_) => "",
    };
    for (body, why) in [
        (
            "[]",
            "Input should be a valid dictionary or object to extract fields from",
        ),
        (r#"{"appointment": 1.5}"#, "Input should be a valid integer"),
        (r#"{"since": 5}"#, "Input should be a valid string"),
        (
            r#"{"since": "2026-01-011"}"#,
            "String should have at most 10 characters",
        ),
        (r#"{"sections": "prep"}"#, "Input should be a valid list"),
        (r#"{"sections": [1]}"#, "Input should be a valid string"),
    ] {
        assert_eq!(refused(body), why, "{body}");
    }
    let many = |key: &str, n: usize, each: &str| {
        format!(
            "{{\"{key}\": [{}]}}",
            vec![format!("\"{each}\""); n].join(",")
        )
    };
    assert_eq!(refused(&many("labs", 21, "a")), TOO_MANY_LABS);
    assert_eq!(
        refused(&many("sections", 31, "a")),
        "List should have at most 30 items after validation"
    );
    assert_eq!(
        refused(&many("leave_out", 201, "a")),
        "List should have at most 200 items after validation"
    );
    assert_eq!(
        refused(&many("leave_out", 1, &"a".repeat(301))),
        "String should have at most 300 characters"
    );
    let long = format!("{{\"questions\": \"{}\"}}", "a".repeat(4001));
    assert_eq!(refused(&long), "String should have at most 4000 characters");
    let read = asked(&json(
        r#"{"appointment": "2", "since": null, "other": 1, "questions": "x"}"#,
    ))?;
    assert_eq!((read.appointment, read.since), (Some(2), None));

    let held = prepared(&case("server/made/person"))?.ok_or("no rows")?;
    let said = |choices: Choices| match held.build(held.owner(), &choices) {
        Err(LogicError::Refused(Refusal(why))) => why,
        _ => "",
    };
    let of = |ids: &[&str]| Choices {
        sections: ids.iter().map(|&s| s.to_owned()).collect(),
        ..Choices::default()
    };
    assert_eq!(said(of(&[])), NO_SECTION);
    assert_eq!(said(of(&["none such"])), NO_SECTION);
    for place in [-1, 99] {
        let choices = Choices {
            appointment: Some(place),
            ..of(&["appointments"])
        };
        assert_eq!(said(choices), NOT_UPCOMING);
    }
    for since in ["2026-11-15", "2027-01-01", "2026-02-30", "soon"] {
        let choices = Choices {
            since: Some(since.to_owned()),
            ..of(&["trends"])
        };
        assert_eq!(said(choices), BAD_SINCE, "{since}");
    }
    let choices = Choices {
        labs: vec!["a".to_owned(); 21],
        ..of(&["trends"])
    };
    assert_eq!(said(choices), TOO_MANY_LABS);
    let options = held.options(held.owner())?;
    let every: Vec<String> = list(&options, "conditions")
        .iter()
        .map(|c| format!("  {} ", pycompat::text::upper(text(c, "name"))))
        .collect();
    assert!(!every.is_empty());
    let choices = Choices {
        leave_out: every.clone(),
        ..of(&["conditions"])
    };
    assert_eq!(said(choices), ALL_LEFT_OUT);
    let choices = Choices {
        leave_out: every,
        ..of(&["conditions", "family"])
    };
    let built = held
        .build(held.owner(), &choices)
        .map_err(|e| e.to_string())?
        .0;
    assert!(built.get("conditions").is_none());
    assert_eq!(
        dumps(built.get("sections").ok_or("sections")?),
        dumps(&json(r#"["family"]"#))
    );
    Ok(())
}

#[test]
fn a_family_history_that_could_not_be_made_is_not_said_to_be_none() -> Result<(), String> {
    let records = Records {
        rest: match json(r#"{"tooMuch": ["familyHistory"]}"#) {
            Value::Object(rest) => rest,
            _ => Object::new(),
        },
        ..Records::default()
    };
    assert!(records.says_left_out("familyHistory"));
    assert_eq!(
        summary::sections::family(Some(&records)).err(),
        Some(LogicError::TooMuch(Limit::Copies))
    );
    Ok(())
}

/// The made-up records of the table, lab results above all, each with what 0.4.2 says of them
#[test]
fn made_up_records_are_summed_up_as_the_server_sums_them_up() -> Result<(), String> {
    let table = include_str!("data/records_summary.tsv");
    let world = recorded::world(&case("server/made/person"))?;
    let mut built_ones = 0;
    for (n, row) in table.lines().enumerate() {
        let mut fields = row.split('\t').skip(1);
        let (Some(args), Some(expected)) = (fields.next(), fields.next()) else {
            return Err(format!("line {n}"));
        };
        let (args, expected) = (recorded::parsed(args)?, recorded::parsed(expected)?);
        let Value::Object(data) = field(&args, "data").clone() else {
            return Err(format!("line {n}: data"));
        };
        let records = Records::read(data, &mut Unread::default());
        let mut settings = Settings::resolve(&Rows::default(), None, None, Edition::Server);
        let cfg = field(&args, "cfg");
        for (key, value) in [
            ("ranges.overrides", field(field(cfg, "ranges"), "overrides")),
            ("person.birthDate", field(field(cfg, "person"), "birthDate")),
            ("person.sex", field(field(cfg, "person"), "sex")),
            ("labNicknames", field(cfg, "labNicknames")),
            ("overview.keyLabs", field(field(cfg, "overview"), "keyLabs")),
            ("dates.format", field(field(cfg, "dates"), "format")),
        ] {
            settings = settings.with(key, value.clone()).ok_or(key)?;
        }
        let zone = Zone::named(text(&args, "zone")).ok_or("a zone")?;
        let now = DateTime::parse(&format!("{}T00:00:00+00:00", text(&args, "now")))
            .ok_or("an instant")?;
        let ctx = Ctx { now, ..world.ctx() };
        let viewer = Viewer {
            user: 1,
            settings: &settings,
            zone: &zone,
        };
        let mut rows = Rows {
            profiles: assembly::person()?.0.profiles,
            ..Rows::default()
        };
        if let Some(profile) = rows.profiles.first_mut() {
            profile.name = "Made".into();
        }
        let prep = |_: Option<&str>| printed(0);
        let beside = Beside {
            cycle: None,
            prep: &prep,
        };
        let read = summary::Read {
            records: Some(&records),
            ..summary::Read::default()
        };
        let choices = asked(field(&args, "asked"))?;
        let got = summary::build_read(
            read,
            &rows,
            &Watched::default(),
            &beside,
            &choices,
            &viewer,
            &ctx,
        );
        let got = match got {
            Ok(built) => {
                built_ones += 1;
                Value::Object(built.summary.0)
            }
            Err(e) => Value::Str(e.to_string()),
        };
        assert_eq!(dumps(&got), dumps(&expected), "line {n}");
    }
    assert!(built_ones > 250, "{built_ones}");
    Ok(())
}

/// The out-of-range rows of `series` results, each from one import whose name has 4,096 letters
fn from_one_import(series: usize) -> Result<Result<usize, LogicError>, String> {
    let labs: Vec<String> = (0..series)
        .map(|n| {
            format!(r#"{{"name": "Lab {n}", "imp": 1, "pts": [["2026-11-14", 9, 1, 5, ""]]}}"#)
        })
        .collect();
    let data = format!(
        r#"{{"imports": {{"1": {{"label": "{}"}}}}, "labs": [{}]}}"#,
        "L".repeat(4096),
        labs.join(",")
    );
    let Value::Object(data) = json(&data) else {
        return Err("no records".to_owned());
    };
    let records = Records::read(data, &mut Unread::default());
    let read = summary::Read {
        records: Some(&records),
        ..summary::Read::default()
    };
    Ok(
        summed(read, "out_of_range", &[])?.map(|built| match built.0.get("out_of_range") {
            Some(Value::Array(rows)) => rows.len(),
            _ => 0,
        }),
    )
}

#[test]
fn rows_whose_sources_come_to_more_than_64_mib_are_refused() -> Result<(), String> {
    // 16,384 names of 4,096 letters are 64 MiB
    assert_eq!(from_one_import(16_384)?, Ok(16_384));
    assert_eq!(
        from_one_import(16_385)?,
        Err(LogicError::TooMuch(Limit::Copies))
    );
    Ok(())
}

/// A span listed from `from` under `title`, active, with no end and from one source
fn span(from: &str, title: &str, change: impl FnOnce(&mut Span)) -> Span {
    let mut span = Span::default();
    span.from = from.to_owned();
    span.title = title.to_owned();
    span.open = true;
    span.status = "active".to_owned();
    span.sources = vec!["X".to_owned()];
    change(&mut span);
    span
}

fn medication(name: &str, spans: Vec<Span>) -> Med {
    let mut med = Med::default();
    med.name = name.to_owned();
    med.spans = spans;
    med
}

/// A dose change dated ahead: no longer current by itself, and listed to `to`
fn changing(s: &mut Span, to: &str) {
    s.open = false;
    s.to = Some(to.to_owned());
}

/// Four medications, as the server's own `_medications` reads the same listings
fn listings() -> Vec<Med> {
    let status =
        |from: &str, title: &str, status: &str| span(from, title, |s| s.status = status.to_owned());
    let stopped = |s: &mut Span, until: Option<&str>| {
        s.status = "stopped".to_owned();
        s.open = false;
        s.until = until.map(str::to_owned);
    };
    let zinc = vec![
        status("2026-01-01", "Zinc 1 MG", "completed"),
        status("2026-01-02", "Zinc 2 MG", "current"),
        status("2026-01-03", "Zinc 3 MG", "Taking "),
        status("2026-01-04", "Zinc 4 MG", "ongoing"),
        status("2026-01-05", "Zinc 5 MG", "in progress"),
        status("2026-01-06", "Zinc 6 MG", ""),
        span("2026-01-07", "Zinc 7 MG", |s| {
            stopped(s, Some("2027-03-01"))
        }),
        span("2026-01-08", "Zinc 8 MG", |s| stopped(s, None)),
        status("2026-01-09", "Zinc 9 MG", "active"),
    ];
    let beta = vec![
        span("2026-02-01", "Beta 1 MG", |s| changing(s, "2027-03-01")),
        span("2026-02-02", "Beta 2 MG", |s| {
            changing(s, "2027-03-01");
            s.stopped = true;
        }),
        span("2027-06-01", "Beta 3 MG", |_| {}),
        span("2026-02-04", "Beta 4 MG", |s| changing(s, "2026-03-01")),
    ];
    let alpha = vec![
        span("2026-03-01", "Alpha 5 MG", |s| {
            s.sources = vec!["Other".to_owned()]
        }),
        span("2026-03-02", "Alpha 5 MG tablet", |s| {
            s.open = false;
            s.until = Some("2027-02-01".to_owned());
            s.dose = "one a day".to_owned();
            s.sources = vec!["A".to_owned(), "B".to_owned()];
        }),
    ];
    let mut delta = medication(
        "Delta",
        vec![
            span("2026-04-01", "Delta 1 MG", |s| {
                s.seen = Some("2026-12-01".to_owned())
            }),
            span("2026-05-01", "Delta 2 MG", |_| {}),
        ],
    );
    let mut own = Map::new();
    own.insert("strength", Value::Str("2 MG".to_owned()));
    delta.own = Some(own);
    vec![
        medication("zinc", zinc),
        medication("Beta", beta),
        medication("alpha", alpha),
        delta,
    ]
}

#[test]
fn the_listings_taken_now_are_those_the_server_lists() -> Result<(), String> {
    let Some(today) = Date::parse("2027-01-02") else {
        return Err("no date".to_owned());
    };
    let rows = summary::meds::current(&listings(), today);
    let text = |row: &Map, key: &str| match row.get(key) {
        Some(Value::Str(text)) => text.clone(),
        Some(Value::Bool(true)) => "more".to_owned(),
        _ => String::new(),
    };
    let found: Vec<String> = rows
        .iter()
        .map(|r| {
            ["name", "instructions", "since", "source", "listed", "more"]
                .map(|key| text(r, key))
                .join("|")
        })
        .collect();
    let mut expected = vec![
        "alpha|one a day|2026-03-02|A, B||".to_owned(),
        "Beta 1 MG||2026-02-01|X||".to_owned(),
        "Delta 1 MG||2026-04-01|Your own entry|2026-12-01|".to_owned(),
        "Delta 2 MG||2026-05-01|Your own entry|2026-05-01|more".to_owned(),
        "zinc||2026-01-09|X|2026-01-09|".to_owned(),
    ];
    expected.extend(
        (2..=7)
            .rev()
            .map(|n| format!("Zinc {n} MG||2026-01-0{n}|X|2026-01-0{n}|more")),
    );
    assert_eq!(found, expected);
    Ok(())
}

#[test]
fn a_note_of_two_medications_is_said_once() -> Result<(), String> {
    let medications = listings();
    let read = summary::Read {
        medications: &medications,
        ..summary::Read::default()
    };
    let built = summed(read, "medications", &[])?.map_err(|e| format!("{e:?}"))?;
    assert_eq!(
        built.0.get("medications_note"),
        Some(&Value::Str(
            "The records list more than one strength and don't say whether one replaced another."
                .to_owned()
        ))
    );
    Ok(())
}

/// The summary of what was read, asked for one section
fn summed(
    read: summary::Read<'_>,
    section: &str,
    labs: &[&str],
) -> Result<Result<Summary, LogicError>, String> {
    let (rows, world) = assembly::person()?;
    let settings = Settings::resolve(&rows, None, None, Edition::Server);
    let viewer = Viewer {
        user: 1,
        settings: &settings,
        zone: &world.zone,
    };
    let prep = |_: Option<&str>| printed(0);
    let beside = Beside {
        cycle: None,
        prep: &prep,
    };
    let choices = Choices {
        sections: vec![section.to_owned()],
        labs: labs.iter().map(|&l| l.to_owned()).collect(),
        ..Choices::default()
    };
    let built = summary::build_read(
        read,
        &rows,
        &Watched::default(),
        &beside,
        &choices,
        &viewer,
        &world.ctx(),
    );
    Ok(built.map(|built| built.summary))
}

#[test]
fn a_result_in_words_that_reads_as_a_bound_brings_no_note_on_bounds() {
    let mut out = Map::new();
    out.insert(
        "out_of_range",
        json(r#"[{"words": true, "value": "<5 seen", "flag": "A", "range": ""}]"#),
    );
    let notes = summary::sections::notes(&out);
    let note = match notes.get("out_of_range") {
        Some(Value::Str(note)) => note.as_str(),
        _ => "",
    };
    assert!(note.contains(summary::sections::WORDS_NOTE), "{note}");
    assert!(!note.contains(summary::sections::BOUND_NOTE), "{note}");
}

fn series_of(labs: &str) -> Result<summary::labs::Series, String> {
    let Value::Object(data) = json(&format!(r#"{{"labs": [{labs}]}}"#)) else {
        return Err("no records".to_owned());
    };
    let records = Records::read(data, &mut Unread::default());
    let own = records::calc::ranges::Config::read(&json(
        r#"{"overrides": [{"lab": "Glucose", "unit": "mmol/L", "low": 4, "high": 6}]}"#,
    ));
    Ok(summary::labs::series(
        Some(&records),
        &own,
        &Zone::utc(),
        None,
    ))
}

/// Two copies of one result are one: critical while either calls it so, on a lab day while either is on one; two that
/// leave different limits out are two
#[test]
fn copies_of_a_result_are_put_together() -> Result<(), String> {
    let series = series_of(
        r#"{"name": "Made", "pts": [["2026-03-01", 9, 1, 5, "H"], ["2026-03-02", 9, null, 5, "", "", null, "<"]],
            "unlisted": {"0": true}},
           {"name": "Made", "pts": [["2026-03-01", 9, 1, 5, "HH"], ["2026-03-02", 9, null, 5, "", "", null, ""]]}"#,
    )?;
    let found: Vec<(&str, &str, bool, bool)> = summary::labs::each(&series)
        .flat_map(|unit| &unit.points)
        .map(|p| (p.day.as_str(), p.edge.as_str(), p.critical, p.unlisted))
        .collect();
    assert_eq!(
        found,
        [
            ("2026-03-01", "", true, false),
            ("2026-03-02", "<", false, false),
            ("2026-03-02", "", false, false),
        ]
    );
    Ok(())
}

/// A series charted in another unit is judged by its test's own range first, and is picked by its test's name
#[test]
fn a_series_goes_by_the_test_the_records_chart_it_as() -> Result<(), String> {
    let series = series_of(
        r#"{"name": "Glucose (meter)", "unit": "mmol/L", "unitAsk": {"test": "Glucose"}, "join": ["mg/dL", 18.0],
            "pts": [["2026-03-01", 7, null, null, ""]]}"#,
    )?;
    let judged: Vec<(&str, bool)> = summary::labs::each(&series)
        .flat_map(|unit| &unit.points)
        .map(|p| (p.flag.as_str(), p.from_settings))
        .collect();
    assert_eq!(judged, [("H", true)]);
    assert_eq!(
        summary::labs::picked(&series, &["Glucose"]),
        ["Glucose (meter)"]
    );
    Ok(())
}

#[test]
fn results_with_no_range_at_all_are_said_to_have_none() {
    let said = |bare: usize, of: usize| {
        let mut out = Map::new();
        out.insert("no_range", json(&format!("[{bare}, {of}]")));
        summary::sections::none_out(&out)
    };
    assert_eq!(said(1, 1), "1 result since then, with no reference range.");
    assert_eq!(
        said(2, 2),
        "2 results since then, none with a reference range."
    );
}

/// One section of the summary of records with nothing else put to them
fn section_of(records: &str, section: &str, labs: &[&str]) -> Result<Value, String> {
    let Value::Object(data) = json(records) else {
        return Err("no records".to_owned());
    };
    let records = Records::read(data, &mut Unread::default());
    let read = summary::Read {
        records: Some(&records),
        ..summary::Read::default()
    };
    let built = summed(read, section, labs)?.map_err(|e| format!("{e:?}"))?;
    Ok(Value::Object(built.0))
}

/// A trend of one lab, from `points`
fn trend_of(points: &[(&str, &str)]) -> Result<Value, String> {
    let points: Vec<String> = points
        .iter()
        .map(|(day, value)| format!(r#"["{day}", {value}, null, null, ""]"#))
        .collect();
    let records = format!(
        r#"{{"labs": [{{"name": "Made", "pts": [{}]}}]}}"#,
        points.join(",")
    );
    let built = section_of(&records, "trends", &["Made"])?;
    Ok(list(&built, "trends")
        .first()
        .cloned()
        .unwrap_or(Value::Null))
}

#[test]
fn a_change_too_small_to_tell_is_none() -> Result<(), String> {
    let row = trend_of(&[("2026-01-01", "0.30000000000000004"), ("2026-11-01", "0.3")])?;
    assert_eq!(text(&row, "change"), "0");
    Ok(())
}

#[test]
fn a_trend_with_nothing_since_draws_the_last_six() -> Result<(), String> {
    let days: Vec<String> = (1..=8).map(|n| format!("2026-01-0{n}")).collect();
    let points: Vec<(&str, &str)> = days.iter().map(|d| (d.as_str(), "1")).collect();
    assert_eq!(list(&trend_of(&points)?, "spark").len(), 6);
    Ok(())
}

#[test]
fn the_old_name_of_visit_prep_still_asks_for_it() -> Result<(), String> {
    let built = section_of("{}", "questions", &[])?;
    assert_eq!(
        dumps(field(&built, "sections")),
        dumps(&json(r#"["prep"]"#))
    );
    Ok(())
}

/// A made person with these events beside their own, put together
fn with_events(events: &[String]) -> Result<Held, String> {
    let (mut rows, world) = held(&case("server/made/person"))?.ok_or("no rows")?;
    assembly::import(&mut rows, 9000, json("{}"));
    for (id, event) in (9000..).zip(events) {
        assembly::event(&mut rows, id, 9000, event, None, None);
    }
    let ctx = world.ctx();
    let assembled = put_together(&mut rows, &ctx, Mode::Shown).map_err(|e| e.to_string())?;
    Ok(Held {
        cycle: closed(),
        prep: Value::Null,
        watch: Watched::default(),
        rows,
        world,
        assembled,
    })
}

/// Vaccines are listed whenever they were given, up to today
#[test]
fn a_vaccine_dated_ahead_is_not_listed() -> Result<(), String> {
    let vaccine = |day: &str, title: &str| {
        format!(r#"{{"k": "immunization", "t": "{day}", "title": "{title}"}}"#)
    };
    let held = with_events(&[
        vaccine("2020-01-01", "Made long ago"),
        vaccine("2030-01-01", "Made ahead"),
    ])?;
    let choices = Choices {
        sections: vec!["immunizations".to_owned()],
        ..Choices::default()
    };
    let built = held
        .build(held.owner(), &choices)
        .map_err(|e| e.to_string())?;
    let listed = dumps(&Value::Object(built.0));
    assert!(listed.contains("Made long ago"), "{listed}");
    assert!(!listed.contains("Made ahead"), "{listed}");
    Ok(())
}

#[test]
fn forty_visits_are_offered() -> Result<(), String> {
    let visits: Vec<String> = (0..45)
        .map(|i| {
            format!(
                r#"{{"k": "visit", "t": "2025-{:02}-{:02}", "title": "Made {i}"}}"#,
                1 + i / 28,
                1 + i % 28
            )
        })
        .collect();
    let held = with_events(&visits)?;
    let offered = held.options(held.owner())?;
    assert_eq!(list(&offered, "visits").len(), 40);
    Ok(())
}

fn sections(ids: &[&str]) -> Choices {
    Choices {
        sections: ids.iter().map(|&id| id.to_owned()).collect(),
        ..Choices::default()
    }
}

/// One import's allergy, another's record of none known, a glucose result out of range and a medication event
#[derive(Clone)]
struct Stored {
    first: &'static str,
    second: &'static str,
    series: &'static str,
    result: &'static str,
    event: &'static str,
}

const WHOLE: Stored = Stored {
    first: r#"{"problems": [{"type": "Allergy", "name": "Penicillin", "severity": "severe"}]}"#,
    second: r#"{"problems": [{"type": "Allergy", "name": "No known allergies", "src": "Clinic B"}]}"#,
    series: r#"{"name": "Glucose", "unit": "mg/dL"}"#,
    result: r#"["2026-11-01", 190, 70, 99, ""]"#,
    event: r#"{"k": "med", "t": "2026-01-01", "title": "Examplol 5 MG", "status": "active"}"#,
};

impl Stored {
    /// The summary of these, and of nothing else
    fn summed(&self) -> Result<Built, String> {
        let (_, world) = assembly::person()?;
        let mut rows = Rows::default();
        assembly::import(&mut rows, 1, json(self.first));
        assembly::import(&mut rows, 2, json(self.second));
        assembly::event(&mut rows, 1, 1, self.event, None, None);
        rows.series.push(SeriesRow {
            id: 1,
            profile_id: 1,
            import_id: 1,
            key_hash: None,
        });
        rows.results.push(ResultRow {
            id: 1,
            profile_id: 1,
            import_id: 1,
            series_id: 1,
        });
        let bodies = rows.bodies.get_or_insert_default();
        bodies.series.push(SeriesBody {
            body: json(self.series),
        });
        bodies.results.push(ResultBody {
            body: json(self.result),
        });
        let ctx = world.ctx();
        let assembled = put_together(&mut rows, &ctx, Mode::Shown).map_err(|e| e.to_string())?;
        let held = Held {
            cycle: closed(),
            prep: Value::Null,
            watch: Watched::default(),
            rows,
            world,
            assembled,
        };
        let choices = sections(&[
            "allergies",
            "conditions",
            "out_of_range",
            "trends",
            "medications",
            "family",
            "appointments",
            "prep",
            "immunizations",
        ]);
        held.built(1, &choices).map_err(|e| e.to_string())
    }
}

/// Every text in a value
fn strings<'a>(value: &'a Value, out: &mut Vec<&'a str>) {
    match value {
        Value::Str(text) => out.push(text),
        Value::Array(items) => items.iter().for_each(|v| strings(v, out)),
        Value::Object(map) => map.iter().for_each(|(_, v)| strings(v, out)),
        _ => {}
    }
}

#[test]
fn whole_records_are_not_said_to_be_short_of_anything() -> Result<(), String> {
    let built = WHOLE.summed()?;
    assert!(!built.left_out.any(), "{:?}", built.left_out);
    assert!(built.summary.0.get("unread").is_none());
    let out = Value::Object(built.summary.0);
    assert!(field(&out, "empty") == &Value::Null);
    let mut said = Vec::new();
    strings(field(&out, "allergies"), &mut said);
    assert!(said.contains(&"Penicillin"), "{said:?}");
    assert_eq!(text(field(&out, "allergies"), "nka_src"), "Clinic B");
    Ok(())
}

#[test]
fn what_cannot_be_read_is_never_said_to_be_none() -> Result<(), String> {
    let damaged = [
        Stored {
            first: "\"lists\"",
            ..WHOLE
        },
        Stored {
            first: r#"{"problems": ["Penicillin"]}"#,
            ..WHOLE
        },
        Stored {
            first: r#"{"problems": [{"type": "Allergy", "name": {"en": "Penicillin"}}]}"#,
            ..WHOLE
        },
        Stored {
            first: "\"lists\"",
            second: "7",
            ..WHOLE
        },
        Stored {
            result: "\"190\"",
            ..WHOLE
        },
        Stored {
            result: "null",
            ..WHOLE
        },
        Stored {
            result: r#"["2026-11-01", {}, 70, 99, ""]"#,
            ..WHOLE
        },
        Stored {
            result: r#"["2026-11-01", 190, {}, {}, ""]"#,
            ..WHOLE
        },
        Stored {
            series: "\"Glucose\"",
            ..WHOLE
        },
        Stored {
            event: "\"med\"",
            ..WHOLE
        },
        Stored {
            first: r#"{"problems": [{"type": "Allergy", "severity": "severe"}]}"#,
            ..WHOLE
        },
    ];
    for (n, stored) in damaged.iter().enumerate() {
        let built = stored.summed()?;
        assert!(built.left_out.values > 0, "{n}");
        let out = Value::Object(built.summary.0);
        assert_eq!(text(&out, "unread"), NOT_WHOLE, "{n}");
        let allergies = field(&out, "allergies");
        assert_eq!(text(allergies, "nka"), "", "{n}");
        assert_eq!(text(allergies, "nka_src"), "", "{n}");
        let listed = list(allergies, "rows").len();
        let empty = if listed == 0 { NOT_ALL } else { "" };
        assert_eq!(text(allergies, "empty"), empty, "{n}");
        assert!(field(&out, "no_range") == &Value::Null, "{n}");
        if list(&out, "out_of_range").is_empty() {
            assert_eq!(text(&out, "none_out"), NOT_ALL, "{n}");
        }
        for section in [
            "conditions",
            "trends",
            "medications",
            "family",
            "appointments",
            "prep",
            "results",
        ] {
            let none = match section {
                "conditions" => list(field(&out, section), "current").is_empty(),
                "prep" => list(field(&out, section), "questions").is_empty(),
                "results" => field(field(&out, section), "since") == &Value::Int(Int::Small(0)),
                _ => list(&out, section).is_empty(),
            };
            let said = if none { NOT_ALL } else { "" };
            assert_eq!(text(field(&out, "empty"), section), said, "{n} {section}");
        }
        let measures = field(field(&out, "measures"), "immunizations");
        assert_eq!(text(measures, "empty"), NOT_ALL, "{n}");
        let mut said = Vec::new();
        strings(&out, &mut said);
        let none: Vec<&&str> = said.iter().filter(|s| s.starts_with("No ")).collect();
        assert!(none.is_empty(), "{n}: {none:?}");
    }
    Ok(())
}

#[test]
fn a_row_of_another_kind_or_a_value_of_the_watch_s_makes_the_summary_not_whole()
-> Result<(), String> {
    let mut held = with_events(&[])?;
    let choices = sections(&["allergies"]);
    let built = |held: &Held| {
        held.built(held.owner(), &choices)
            .map_err(|e| e.to_string())
    };
    assert!(!built(&held)?.left_out.any());
    held.watch.watch.left = 1;
    assert!(built(&held)?.left_out.watch);
    held.watch.watch.left = 0;
    held.rows.unread.add("events", "key_hash");
    assert_eq!(built(&held)?.left_out.values, 1);
    Ok(())
}

/// A cycle section with nothing in it, and targets with nothing to go by, of records that can't all be read
#[test]
fn the_cycle_records_and_targets_are_not_said_to_be_none() -> Result<(), String> {
    let (rows, world) = assembly::person()?;
    let settings = Settings::resolve(&rows, None, None, Edition::Server);
    let targets = json(
        r#"{"bp": {"sysHigh": 130, "by": "No Min-jun, MD"},
            "glucose": {"low": 70, "high": 180, "by": "None of Nine Clinic"}}"#,
    );
    let settings = settings.with("person.targets", targets).ok_or("targets")?;
    let viewer = Viewer {
        user: 1,
        settings: &settings,
        zone: &world.zone,
    };
    let prep = |_: Option<&str>| printed(0);
    let shown = Shown {
        on: true,
        ..closed()
    };
    let beside = Beside {
        cycle: Cycle::of("owner", &shown),
        prep: &prep,
    };
    let read = summary::Read {
        left: 1,
        ..summary::Read::default()
    };
    let built = summary::build_read(
        read,
        &rows,
        &Watched::default(),
        &beside,
        &sections(&["targets", "cycle"]),
        &viewer,
        &world.ctx(),
    )
    .map_err(|e| e.to_string())?;
    let out = Value::Object(built.summary.0);
    assert_eq!(text(field(&out, "empty"), "cycle"), NOT_ALL);
    let block = field(field(&out, "measures"), "targets");
    let mut said = Vec::new();
    strings(field(block, "rows"), &mut said);
    assert!(said.contains(&NOT_ALL), "{said:?}");
    assert!(said.contains(&"No Min-jun, MD"), "{said:?}");
    assert!(said.contains(&"None of Nine Clinic"), "{said:?}");
    let none = |s: &&&str| s.starts_with("No readings") || s.starts_with("None of 0");
    assert_eq!(said.iter().find(none), None);
    Ok(())
}

/// A schedule line that can't be read is named, and its medication is said by what was logged; the others keep their
/// counts
#[test]
fn a_schedule_line_that_cannot_be_read_is_named() -> Result<(), String> {
    let lead = |edition: Edition,
                damage: Option<(&'static str, Value)>|
     -> Result<(Vec<String>, Vec<i64>), String> {
        let case = case("server/made/reminders");
        let (mut rows, mut world) = held(&case)?.ok_or("no rows")?;
        world.shelf.growth = growth_tables();
        world.edition = edition;
        let mut id = None;
        if let Some((key, value)) = damage {
            let named = |row: &&mut MedReminderRow| {
                matches!(&row.body, Value::Object(body)
                    if body.get("name") == Some(&Value::Str("Examplol".to_owned())))
            };
            let row = rows.med_reminders.iter_mut().find(named).ok_or("a line")?;
            id = Some(row.id);
            let Value::Object(body) = &mut row.body else {
                return Err("a body".to_owned());
            };
            body.insert(key, value);
        }
        let ctx = world.ctx();
        let assembled = put_together(&mut rows, &ctx, Mode::Shown).map_err(|e| e.to_string())?;
        let held = Held {
            cycle: closed(),
            prep: Value::Null,
            watch: Watched::default(),
            rows,
            world,
            assembled,
        };
        let choices = Choices {
            since: Some("2026-11-01".to_owned()),
            ..sections(&["medlog"])
        };
        let built = held
            .built(held.owner(), &choices)
            .map_err(|e| e.to_string())?;
        // a line says something only in the medication log
        let other = held
            .built(held.owner(), &sections(&["immunizations"]))
            .map_err(|e| e.to_string())?;
        assert!(other.left_out.lines.is_empty());
        let named: Vec<i64> = built.left_out.lines.iter().map(|l| l.id).collect();
        assert_eq!(named, id.into_iter().collect::<Vec<_>>());
        let out = Value::Object(built.summary.0);
        let log = field(field(&out, "measures"), "medlog");
        Ok((texts(log, "lead"), named))
    };
    let (whole, _) = lead(Edition::Server, None)?;
    for (key, value) in [
        ("from", "null"),
        ("from", "5"),
        ("from", "[\"2026-10-01\"]"),
        ("until", "5"),
        ("days", "5"),
        ("times", "[5]"),
        ("times", "[\"8\"]"),
    ] {
        let (damaged, named) = lead(Edition::Server, Some((key, json(value))))?;
        assert_eq!(named.len(), 1, "{key} {value}");
        let kept = damaged.iter().filter(|l| whole.contains(l)).count();
        assert_eq!(kept + 1, damaged.len(), "{key} {value}: {damaged:?}");
        let its = damaged.iter().find(|l| !whole.contains(l));
        assert!(
            its.is_some_and(|l| !l.contains("scheduled")),
            "{key} {value}: {damaged:?}"
        );
    }
    // a line that names no medication may be any's, so none is said to have no dose scheduled
    let none_due = |lines: &[String]| lines.iter().any(|l| l.contains("No scheduled doses"));
    assert!(none_due(&whole), "{whole:?}");
    let (damaged, named) = lead(Edition::Server, Some(("med", Value::Null)))?;
    assert_eq!(named.len(), 1);
    assert!(!none_due(&damaged), "{damaged:?}");
    // a phone leaves out a line no form would have saved, and names it
    let (whole, _) = lead(Edition::Phone, None)?;
    for (key, value) in [("times", "[5]"), ("days", "5"), ("until", "5")] {
        let (damaged, named) = lead(Edition::Phone, Some((key, json(value))))?;
        assert_eq!(named.len(), 1, "{key} {value}");
        let its = damaged.iter().find(|l| !whole.contains(l));
        assert!(
            its.is_none_or(|l| !l.contains("scheduled")),
            "{key} {value}: {damaged:?}"
        );
    }
    Ok(())
}

#[test]
fn a_family_history_too_large_leaves_its_section_out() -> Result<(), String> {
    let Value::Object(data) = json(r#"{"tooMuch": ["familyHistory"]}"#) else {
        return Err("no records".to_owned());
    };
    let records = Records::read(data, &mut Unread::default());
    let (rows, world) = assembly::person()?;
    let settings = Settings::resolve(&rows, None, None, Edition::Server);
    let viewer = Viewer {
        user: 1,
        settings: &settings,
        zone: &world.zone,
    };
    let prep = |_: Option<&str>| printed(0);
    let beside = Beside {
        cycle: None,
        prep: &prep,
    };
    let read = summary::Read {
        records: Some(&records),
        ..summary::Read::default()
    };
    let built = summary::build_read(
        read,
        &rows,
        &Watched::default(),
        &beside,
        &sections(&["allergies", "family"]),
        &viewer,
        &world.ctx(),
    )
    .map_err(|e| e.to_string())?;
    assert_eq!(built.left_out.sections, ["family"]);
    let out = Value::Object(built.summary.0);
    assert_eq!(texts(&out, "sections"), ["allergies"]);
    assert_eq!(text(&out, "unread"), NOT_WHOLE);
    Ok(())
}

#[test]
fn cycle_records_are_for_owners_and_editors_while_tracking_is_on() -> Result<(), String> {
    let open = Shown {
        on: true,
        ..closed()
    };
    for (role, may) in [
        ("owner", true),
        ("editor", true),
        ("viewer", false),
        ("", false),
    ] {
        assert_eq!(Cycle::of(role, &open).is_some(), may, "{role}");
    }
    assert!(Cycle::of("owner", &closed()).is_none());
    let held = with_events(&[])?;
    let refused = held.build(held.owner(), &sections(&["cycle"]));
    assert_eq!(refused.err(), Some(LogicError::Refused(Refusal(NOT_HERE))));
    let offered = held.options(held.owner())?;
    assert!(
        !list(&offered, "sections")
            .iter()
            .any(|s| text(s, "id") == "cycle")
    );
    Ok(())
}

/// A name with no result on any day takes no place among the names
#[test]
fn a_series_with_no_dated_result_gives_its_name_no_place() -> Result<(), String> {
    let series = series_of(
        r#"{"name": "zinc", "pts": []},
           {"name": "Zinc", "pts": [["2026-03-01", 9, 1, 5, ""]]},
           {"name": "zinc", "pts": [["2026-03-01", 9, 1, 5, ""]]}"#,
    )?;
    let names: Vec<&str> = series.keys().map(|name| &**name).collect();
    assert_eq!(names, ["Zinc", "zinc"]);
    Ok(())
}

#[test]
fn numbers_and_days_are_written_as_the_server_writes_them() {
    for (v, said) in [
        (0.0, "0"),
        (0.0041, "0.0041"),
        (0.004, "0.004"),
        (0.5, "0.5"),
        (7.25, "7.25"),
        (12.0, "12"),
        (99.96, "100"),
        (140.6, "141"),
        (-3.5, "-3.5"),
    ] {
        assert_eq!(summary::fmt_num(v), said);
    }
    assert_eq!(summary::stored(0.699), "0.699");
    for (format, said) in [
        ("", "Nov 5, 2026"),
        ("mdy", "Nov 5, 2026"),
        ("dmy", "5 Nov 2026"),
        ("ymd", "2026-11-05"),
    ] {
        assert_eq!(summary::fmt_date("2026-11-05T01:00", format), said);
    }
    assert_eq!(summary::fmt_date("soon", "ymd"), "soon");
    let day = Date::parse("2026-11-05").map(|day| summary::filename("Robin (fictional)", day));
    assert_eq!(
        day.as_deref(),
        Some("visit-summary-Robin-fictional-2026-11-05.pdf")
    );
}

/// The summary of rows made here, beside an import with nothing in it, asked for these sections
fn made_of(fill: impl FnOnce(&mut Rows), watch: Watched, asked: &[&str]) -> Result<Built, String> {
    let (_, world) = assembly::person()?;
    let mut rows = Rows::default();
    assembly::import(&mut rows, 1, json("{}"));
    fill(&mut rows);
    let ctx = world.ctx();
    let assembled = put_together(&mut rows, &ctx, Mode::Shown).map_err(|e| e.to_string())?;
    let held = Held {
        cycle: closed(),
        prep: Value::Null,
        watch,
        rows,
        world,
        assembled,
    };
    held.built(1, &sections(asked)).map_err(|e| e.to_string())
}

const EVERY: [&str; 16] = [
    "allergies",
    "conditions",
    "out_of_range",
    "trends",
    "medications",
    "family",
    "appointments",
    "prep",
    "immunizations",
    "home_bp",
    "glucose",
    "temperature",
    "oxygen",
    "ecg",
    "bmi",
    "medlog",
];

fn series_row(rows: &mut Rows, series: i64, body: Option<&str>, result: &str) {
    let bodies = rows.bodies.get_or_insert_default();
    if let Some(body) = body {
        rows.series.push(SeriesRow {
            id: series,
            profile_id: 1,
            import_id: 1,
            key_hash: None,
        });
        bodies.series.push(SeriesBody { body: json(body) });
    }
    rows.results.push(ResultRow {
        id: 1,
        profile_id: 1,
        import_id: 1,
        series_id: series,
    });
    bodies.results.push(ResultBody { body: json(result) });
}

fn family_entry(id: i64, body: &str) -> FamilyEntryRow {
    FamilyEntryRow {
        id,
        profile_id: 1,
        body: json(body),
        created_by: Some(1),
        created_name: "Sam".into(),
        created: 1_794_744_000,
        changed_by: None,
        changed_name: None,
        changed: None,
    }
}

fn med_entry(body: &str) -> MedEntryRow {
    MedEntryRow {
        id: 1,
        profile_id: 1,
        body: json(body),
        created_by: Some(1),
        created_name: "Sam".into(),
        created: 100,
        changed_by: None,
        changed_name: None,
        changed: None,
    }
}

fn med_dose(body: &str) -> MedDoseRow {
    MedDoseRow {
        id: 7,
        profile_id: 1,
        body: json(body),
        created_by: Some(1),
        created_name: "Sam".into(),
        created: 100,
        changed_by: None,
        changed_name: None,
        changed: None,
    }
}

/// What an import lists that is passed over on its way into a section
#[test]
fn what_an_import_lists_and_no_section_takes_is_counted() -> Result<(), String> {
    for meta in [
        r#"{"problems": [{"type": "Allergy", "severity": "severe"}]}"#,
        r#"{"problems": [{"name": "Penicillin", "criticality": "high"}]}"#,
        r#"{"problems": [{"type": "-", "name": "Made", "substance": "Penicillin"}]}"#,
        r#"{"problems": [{"type": "419199007", "name": "Penicillin"}]}"#,
        r#"{"problems": [{"type": 7, "name": "Penicillin"}]}"#,
        r#"{"problems": [{"type": "Problem", "status": "active"}]}"#,
        r#"{"upcoming": [{"title": "Made"}]}"#,
        r#"{"upcoming": [{"t": 7, "title": "Made"}]}"#,
        r#"{"upcoming": [{"t": "20 Dec 2026", "title": "Made"}]}"#,
        r#"{"familyHistory": [{"relation": "Mother", "conditions": [{"onset": "60"}]}]}"#,
        r#"{"familyHistory": [{"relation": "Mother", "deceased": "yes"}]}"#,
        r#"{"clinicWeights": [["soon", 150]]}"#,
        r#"{"clinicWeights": [["2026-11-01", null]]}"#,
    ] {
        let built = made_of(
            |rows| assembly::import(rows, 2, json(meta)),
            Watched::default(),
            &EVERY,
        )?;
        assert!(built.left_out.any(), "{meta}");
        assert_eq!(text(&Value::Object(built.summary.0), "unread"), NOT_WHOLE);
    }
    Ok(())
}

/// What an ordinary source stores that says nothing, and so leaves nothing unsaid
#[test]
fn what_says_nothing_is_not_counted() -> Result<(), String> {
    let mut counted = Vec::new();
    for meta in [
        // `severity` is no mark of an allergy, and a type of signs or blanks is no type
        r#"{"problems": [{"name": "Made", "severity": "severe"}]}"#,
        r#"{"problems": [{"type": "", "name": "Made", "severity": "severe"}]}"#,
        r#"{"problems": [{"type": "-", "name": "Made", "severity": "severe"}]}"#,
        r#"{"problems": [{"type": "?", "name": "Made"}]}"#,
        r#"{"problems": [{"type": " ", "name": "Made"}]}"#,
        r#"{"clinicWeights": [["2026-11-01", 0]]}"#,
        r#"{"clinicWeights": [["2026-11-01", -1]]}"#,
        r#"{"familyHistory": [{"relation": "Mother", "deceased": 1, "conditions": [{"name": "Stroke"}]}]}"#,
        r#"{"familyHistory": [{"relation": "Mother", "deceased": 0, "conditions": [{"name": "Stroke"}]}]}"#,
    ] {
        let built = made_of(
            |rows| assembly::import(rows, 2, json(meta)),
            Watched::default(),
            &EVERY,
        )?;
        if built.left_out.any() || built.summary.0.get("unread").is_some() {
            counted.push(meta);
        }
    }
    assert!(counted.is_empty(), "{counted:#?}");
    Ok(())
}

/// A clinic's weight of nothing has no BMI beside a height that is in effect
#[test]
fn a_clinic_weight_of_nothing_is_neither_listed_nor_counted() -> Result<(), String> {
    let (person, _) = assembly::person()?;
    let built = |meta: &str| {
        let fill = |rows: &mut Rows| {
            assembly::import(rows, 2, json(meta));
            rows.profiles.clone_from(&person.profiles);
            rows.settings.push(SettingRow {
                id: 1,
                key: "person.heights".into(),
                profile_id: person.profiles.first().map(|p| p.id),
                user_id: None,
                value: None,
                sealed: Some(json(r#"[{"date": "2026-01-01", "cm": 170}]"#)),
                changed: 0,
                changed_by: None,
            });
        };
        let built = made_of(fill, Watched::default(), &["bmi"])?;
        let out = Value::Object(built.summary.0);
        let mut said = Vec::new();
        strings(field(field(&out, "measures"), "bmi"), &mut said);
        Ok::<_, String>((said.contains(&"BMI"), built.left_out.any()))
    };
    // (listed, counted)
    assert_eq!(
        built(r#"{"clinicWeights": [["2026-11-01", 150]]}"#)?,
        (true, false)
    );
    assert_eq!(
        built(r#"{"clinicWeights": [["2026-11-01", 0]]}"#)?,
        (false, false)
    );
    Ok(())
}

/// An event no section can date, name or place
#[test]
fn an_event_passed_over_is_counted() -> Result<(), String> {
    for event in [
        r#"{"k": "med", "t": "2026-01-01"}"#,
        r#"{"k": "rx", "title": "Examplol 5 MG"}"#,
        r#"{"k": "medication", "t": "2026-01-01", "title": "Examplol 5 MG"}"#,
        r#"{"k": "visit", "title": "Made"}"#,
        r#"{"k": "immunization", "title": "Made"}"#,
    ] {
        let built = made_of(
            |rows| assembly::event(rows, 1, 1, event, None, None),
            Watched::default(),
            &EVERY,
        )?;
        assert!(built.left_out.any(), "{event}");
    }
    // one a person hid is left out by their word
    for event in [
        r#"{"k": "med", "hidden": 1}"#,
        r#"{"k": "visit", "title": "Made", "hidden": 1}"#,
    ] {
        let built = made_of(
            |rows| assembly::event(rows, 1, 1, event, None, None),
            Watched::default(),
            &EVERY,
        )?;
        assert!(!built.left_out.any(), "{event}: {:?}", built.left_out);
    }
    Ok(())
}

#[test]
fn a_row_of_no_series_or_name_is_counted() -> Result<(), String> {
    let point = r#"["2026-11-01", 190, 70, 99, ""]"#;
    let built = |fill: &dyn Fn(&mut Rows)| made_of(fill, Watched::default(), &["out_of_range"]);
    let whole = built(&|rows| series_row(rows, 1, Some(r#"{"name": "Glucose"}"#), point))?;
    assert!(!whole.left_out.any(), "{:?}", whole.left_out);
    // a result whose series isn't there, and one whose series has no name
    for (series, body) in [(9, None), (1, Some(r#"{"name": ""}"#))] {
        let got = built(&|rows| series_row(rows, series, body, point))?;
        assert!(got.left_out.values > 0, "{series}");
    }
    // a series with no name and only words
    let told = made_of(
        |rows| {
            let body = r#"{"name": "", "txt": [["2026-11-01", "seen"]]}"#;
            rows.series.push(SeriesRow {
                id: 1,
                profile_id: 1,
                import_id: 1,
                key_hash: None,
            });
            let bodies = rows.bodies.get_or_insert_default();
            bodies.series.push(SeriesBody { body: json(body) });
        },
        Watched::default(),
        &["out_of_range"],
    )?;
    assert!(told.left_out.values > 0);
    // words that are empty or blank say nothing there is to lose
    for body in [
        r#"{"name": "Made", "txt": [["2026-11-01", ""]]}"#,
        r#"{"name": "Made", "txt": [["2026-11-01", " "]]}"#,
    ] {
        let words = built(&|rows| series_row(rows, 1, Some(body), point))?;
        assert!(!words.left_out.any(), "{body}: {:?}", words.left_out);
    }
    // a result dated only by month is in no list, whether or not it says anything
    let month = built(&|rows| {
        series_row(
            rows,
            1,
            Some(r#"{"name": "Made", "txt": [["2026-11", " "]]}"#),
            point,
        );
    })?;
    assert!(!month.left_out.any(), "{:?}", month.left_out);
    let changed = built(&|rows| {
        series_row(rows, 1, Some(r#"{"name": "Glucose"}"#), point);
        rows.labmap_changes.push(LabmapChangeRow {
            id: 1,
            profile_id: 1,
            series: 1,
            value: json(r#""Made""#),
            created_by: None,
            at: 0,
        });
    })?;
    assert!(changed.left_out.values > 0);
    Ok(())
}

/// A person's own entries and changes that are damaged, with nothing imported or beside an import
#[test]
fn an_own_entry_passed_over_is_counted() -> Result<(), String> {
    for body in [
        r#"{"own": true, "relation": "Mother", "conditions": 7}"#,
        r#"{"own": true, "relation": "Mother", "conditions": ["Stroke"]}"#,
        r#"{"own": true, "relation": "Mother", "conditions": [{"onset": "60"}]}"#,
        r#"{"own": true, "relation": "Mother", "deceased": "yes", "conditions": [{"name": "Stroke"}]}"#,
        r#""Mother""#,
    ] {
        let alone = made_of(
            |rows| {
                rows.imports.clear();
                rows.family_entries.push(family_entry(1, body));
            },
            Watched::default(),
            &["family"],
        )?;
        assert!(alone.left_out.any(), "{body}");
        let beside = made_of(
            |rows| rows.family_entries.push(family_entry(1, body)),
            Watched::default(),
            &["family"],
        )?;
        assert!(beside.left_out.any(), "{body}");
    }
    let hidden = made_of(
        |rows| {
            rows.imports.clear();
            let body = r#"{"hidden": true, "key": "made"}"#;
            rows.family_entries.push(family_entry(1, body));
        },
        Watched::default(),
        &["family"],
    )?;
    assert!(!hidden.left_out.any(), "{:?}", hidden.left_out);
    // a change that names no medication
    for alone in [true, false] {
        let built = made_of(
            |rows| {
                if alone {
                    rows.imports.clear();
                }
                rows.med_entries
                    .push(med_entry(r#"{"stop": "2026-01-01"}"#));
            },
            Watched::default(),
            &["medications"],
        )?;
        assert!(built.left_out.any(), "{alone}");
    }
    Ok(())
}

/// A logged dose that can't be placed, typed in or sent by a phone
#[test]
fn a_logged_dose_passed_over_is_counted() -> Result<(), String> {
    let own = r#"{"own": true, "name": "Examplol", "key": "own:1"}"#;
    let built = |dose: &str| {
        made_of(
            |rows| {
                rows.med_entries.push(med_entry(own));
                rows.med_doses.push(med_dose(dose));
            },
            Watched::default(),
            &["medlog"],
        )
    };
    let whole = built(r#"{"med": "own:1", "t": "2026-11-01T08:00", "status": "taken"}"#)?;
    assert!(!whole.left_out.any(), "{:?}", whole.left_out);
    for dose in [
        r#"{"med": 7, "t": "2026-11-01T08:00", "status": "taken"}"#,
        r#"{"med": "own:1", "status": "taken"}"#,
        r#"{"med": "own:1", "t": "2026-11-01T08:00", "status": "missed"}"#,
        r#"{"med": "own:1", "t": "2026-11-01T08:00", "status": 1}"#,
    ] {
        let got = built(dose)?;
        let named: Vec<i64> = got.left_out.lines.iter().map(|l| l.id).collect();
        assert_eq!(named, [7], "{dose}");
    }
    let sent = made_of(
        |_| {},
        watched(r#"{"med_doses": [["2026-11-01T08:00", "Examplol", "missed"]]}"#),
        &["medlog"],
    )?;
    assert!(sent.left_out.any());
    Ok(())
}

fn watched(summary: &str) -> Watched {
    let summary = match json(summary) {
        Value::Object(summary) => Some(summary),
        _ => None,
    };
    Watched {
        watch: Watch {
            summary,
            ..Watch::default()
        },
        unreadable: false,
    }
}

/// One file of a MyChart export, held in memory
struct Export(Arc<Vec<u8>>);

impl Open for Export {
    fn open(&self) -> Result<Box<dyn std::io::Read + '_>, OpenError> {
        Ok(Box::new(Cursor::new(self.0.as_slice())))
    }

    fn size(&self) -> Result<u64, OpenError> {
        Ok(u64::try_from(self.0.len()).unwrap_or(u64::MAX))
    }

    fn read_at(&self, at: u64, buf: &mut [u8]) -> Result<usize, OpenError> {
        let from = usize::try_from(at).unwrap_or(usize::MAX);
        let rest = self.0.get(from..).unwrap_or_default();
        let n = rest.len().min(buf.len());
        for (to, byte) in buf.iter_mut().zip(rest) {
            *to = *byte;
        }
        Ok(n)
    }
}

/// A component a MyChart export gives no value for is stored as a result in empty words
#[test]
fn a_mychart_component_without_a_value_is_not_counted() -> Result<(), String> {
    let name = "test-results/willowbrook_test_results_raw.json";
    let path = recorded::repository()
        .join("tests/fixtures/importers/epic-mychart/willowbrook-export")
        .join(name);
    let whole = std::fs::read_to_string(path).map_err(|e| e.to_string())?;
    let value = r#""value": "13.1","#;
    let number = r#""numericValue": 13.1,"#;
    assert!(whole.contains(value) && whole.contains(number));
    let blanked = whole.replacen(value, r#""value": "","#, 1);
    let blanked = blanked.replacen(number, r#""numericValue": null,"#, 1);
    let open: Arc<dyn Open> = Arc::new(Export(Arc::new(blanked.into_bytes())));
    let files = Files::new([(name.to_owned(), open)].into_iter().collect());
    let now = DateTime::parse("2027-01-01T12:00:00+00:00").ok_or("no such time")?;
    let read = (IMPORTER.parse)(
        &files,
        &Ask::new(Edition::Server, now),
        &mut Budget::new(Limits::default()),
    )
    .map_err(|e| format!("{e:?}"))?;
    let data = read.data.node().into_value();
    let series = list(&data, "labs");
    let empty = |s: &&Value| {
        list(s, "txt")
            .iter()
            .any(|x| matches!(x, Value::Array(x) if x.get(1) == Some(&Value::Str(String::new()))))
    };
    assert_eq!(series.iter().filter(empty).count(), 1);
    let built = made_of(
        |rows| {
            let bodies = rows.bodies.get_or_insert_default();
            for (id, body) in (1..).zip(series) {
                rows.series.push(SeriesRow {
                    id,
                    profile_id: 1,
                    import_id: 1,
                    key_hash: None,
                });
                bodies.series.push(SeriesBody { body: body.clone() });
            }
        },
        Watched::default(),
        &EVERY,
    )?;
    assert!(!built.left_out.any(), "{:?}", built.left_out);
    assert!(built.summary.0.get("unread").is_none());
    Ok(())
}

/// A reading, a day or a recording of the watch's that no section takes
#[test]
fn a_measure_passed_over_is_counted() -> Result<(), String> {
    let whole = r#"{"bp_readings": [["2026-11-01T08:00", 120, 80]],
        "temp_readings": [["2026-11-01T08:00", 37]],
        "glucose_readings": [["2026-11-01T08:00", 100]],
        "spo2_readings": [["2026-11-01T08:00", 97]],
        "ecg": [{"type": "ecg", "start": "2026-11-01T08:00:00+00:00"}],
        "metrics": [{"key": "spo2_avg", "pts": [["2026-11-01", 97]]}]}"#;
    let built = |watch: &str| made_of(|_| {}, watched(watch), &EVERY);
    let got = built(whole)?;
    assert!(!got.left_out.any(), "{:?}", got.left_out);
    for watch in [
        r#"{"bp_readings": [["2026-11-01T08:00"]]}"#,
        r#"{"bp_readings": [["2026-11-01T08:00", 120, null]]}"#,
        r#"{"temp_readings": [["2026-11-01T08:00", null]]}"#,
        r#"{"temp_readings": [["soon", 37]]}"#,
        r#"{"glucose_readings": [["2026-11-01T08:00", null]]}"#,
        r#"{"spo2_readings": [["2026-11-01T08:00", null]]}"#,
        r#"{"ecg": [{"type": "ecg"}]}"#,
        r#"{"ecg": [{"type": "ecg", "start": "soon"}]}"#,
        r#"{"metrics": [{"key": "spo2_avg", "pts": [["2026-11-01", null]]}]}"#,
        r#"{"metrics": [{"key": "glucose_meter", "pts": [["2026-11-01T08:00", null]]}]}"#,
        r#"{"metrics": [{"pts": [["2026-11-01", 97]]}]}"#,
    ] {
        let got = built(watch)?;
        assert!(got.left_out.values > 0, "{watch}");
        assert_eq!(text(&Value::Object(got.summary.0), "unread"), NOT_WHOLE);
    }
    Ok(())
}

/// The summary of the made-up person's rows with no records, read with these settings
fn set(settings: &[(&str, &str)], edition: Edition, asked: &[&str]) -> Result<Built, String> {
    let (mut rows, mut world) = assembly::person()?;
    world.edition = edition;
    let profile = rows.profiles.first().map(|p| p.id);
    rows.settings.clear();
    for (id, (key, value)) in (1..).zip(settings) {
        rows.settings.push(SettingRow {
            id,
            key: (*key).into(),
            profile_id: profile,
            user_id: None,
            value: None,
            sealed: Some(json(value)),
            changed: 0,
            changed_by: None,
        });
    }
    let settings = Settings::resolve(&rows, profile, None, edition);
    let viewer = Viewer {
        user: 1,
        settings: &settings,
        zone: &world.zone,
    };
    let prep = |_: Option<&str>| printed(0);
    let beside = Beside {
        cycle: None,
        prep: &prep,
    };
    let read = summary::Read::default();
    summary::build_read(
        read,
        &rows,
        &Watched::default(),
        &beside,
        &sections(asked),
        &viewer,
        &world.ctx(),
    )
    .map_err(|e| e.to_string())
}

#[test]
fn a_setting_passed_over_is_counted() -> Result<(), String> {
    let server = Edition::Server;
    for (key, value) in [
        ("person.targets", r#""120""#),
        ("person.targets", r#"{"bp": 120}"#),
        ("person.targets", r#"{"bp": {"sysHigh": "130"}}"#),
        ("person.targets", r#"{"pulse": {"high": 100}}"#),
        ("person.heights", r#""180""#),
        ("person.heights", r#"[{"date": "2026-01-01"}]"#),
        ("overview.keyLabs", r#""WBC""#),
        ("overview.keyLabs", "[7]"),
        ("ranges.overrides", r#""WBC""#),
        ("ranges.overrides", r#"[{"lab": "WBC", "low": "4"}]"#),
        ("person.birthDate", "7"),
    ] {
        let got = set(&[(key, value)], server, &["targets", "bmi", "out_of_range"])?;
        assert!(got.left_out.values > 0, "{key} {value}");
    }
    let got = set(
        &[(
            "person.targets",
            r#"{"bp": {"sysHigh": 130, "sysLow": null}}"#,
        )],
        server,
        &["targets", "bmi", "out_of_range"],
    )?;
    assert!(!got.left_out.any(), "{:?}", got.left_out);
    // a phone takes only a value of a setting's own kind for some
    let got = set(&[("units", "7")], Edition::Phone, &["targets"])?;
    assert!(got.left_out.values > 0);
    Ok(())
}

#[test]
fn what_visit_prep_left_out_is_counted() -> Result<(), String> {
    let (rows, world) = assembly::person()?;
    let settings = Settings::resolve(&rows, None, None, Edition::Server);
    let viewer = Viewer {
        user: 1,
        settings: &settings,
        zone: &world.zone,
    };
    let prep = |_: Option<&str>| printed(2);
    let beside = Beside {
        cycle: None,
        prep: &prep,
    };
    let built = summary::build_read(
        summary::Read::default(),
        &rows,
        &Watched::default(),
        &beside,
        &sections(&["prep"]),
        &viewer,
        &world.ctx(),
    )
    .map_err(|e| e.to_string())?;
    assert_eq!(built.left_out.values, 2);
    Ok(())
}

#[test]
fn cycle_records_passed_over_are_counted() -> Result<(), String> {
    let mut held = with_events(&[])?;
    held.cycle = Shown {
        on: true,
        passed: true,
        ..closed()
    };
    let built = held
        .built(held.owner(), &sections(&["cycle"]))
        .map_err(|e| e.to_string())?;
    assert!(built.left_out.values > 0);
    let out = Value::Object(built.summary.0);
    assert_eq!(text(field(&out, "empty"), "cycle"), NOT_ALL);
    Ok(())
}

/// With nothing out of range to list, what else is said of the period stays beside what can't be said
#[test]
fn what_is_not_judged_and_what_is_dated_ahead_are_still_said() -> Result<(), String> {
    let Value::Object(data) = json(
        r#"{"labs": [{"name": "Made", "pts": [["2030-01-01", 1, null, null, ""]],
            "txt": [["2026-11-01", "seen"]], "txtFlags": {"0": {"unknown": true, "other": true}}}]}"#,
    ) else {
        return Err("no records".to_owned());
    };
    let records = Records::read(data, &mut Unread::default());
    let read = summary::Read {
        records: Some(&records),
        left: 1,
        ..summary::Read::default()
    };
    let built = summed(read, "out_of_range", &[])?.map_err(|e| format!("{e:?}"))?;
    let out = Value::Object(built.0);
    let said = text(&out, "none_out");
    assert!(said.starts_with(NOT_ALL), "{said}");
    assert!(said.contains("Given in words, not judged here: "), "{said}");
    assert!(said.contains("Dated ahead of today: "), "{said}");
    Ok(())
}

#[test]
fn what_is_offered_says_that_something_was_not_read() -> Result<(), String> {
    let mut held = with_events(&[])?;
    let whole = held.options(held.owner())?;
    assert!(field(&whole, "unread") == &Value::Null);
    held.rows.unread.add("events", "key_hash");
    let offered = held.options(held.owner())?;
    assert_eq!(text(&offered, "unread"), NOT_WHOLE);
    held = with_events(&[r#"{"k": "visit", "title": "Made"}"#.to_owned()])?;
    let offered = held.options(held.owner())?;
    assert_eq!(text(&offered, "unread"), NOT_WHOLE);
    Ok(())
}
