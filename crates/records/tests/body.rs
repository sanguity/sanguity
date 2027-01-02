//! Body and activity and the measures: against what 0.4.2 answers (the table `records_body` and the recorded `body`
//! layer), and by value.

mod common;

#[path = "common/body.rs"]
mod made;

use std::collections::BTreeMap;
use std::fs;

use common::canon::dumps;
use common::recorded::{self, Case, cases, is_summarised, parsed, repository, rows, world};
use made::{Files, flag, get, int, items, object, said, small, table, text, written};
use pycompat::date::{Date, DateTime};
use pycompat::json::Value;
use pycompat::zone::Zone;
use records::assemble::{Mode, Rev, assemble};
use records::base::money::{Number, sum_numbers};
use records::body::measures::{self, Dose, HISTORY, Medlog, SECTIONS};
use records::body::watch::{self, Watch, WatchFiles, merge, stacked};
use records::body::{cycle, zones};
use records::calc::{growth, person};
use records::error::Table;
use records::snapshot::ctx::{Ctx, Settings, Viewer};
use records::snapshot::records::{Event, Map, Records};
use records::snapshot::rows::Rows;
use records::snapshot::shelf::{Growth, Shelf};
use records::{Edition, LogicError};
use sha2::{Digest, Sha256};
use vault::password::Pepper;

const GROWTH: &str = "www/js/growth-lms.json";

/// The server's growth tables; None in a build without them
fn growth_tables() -> Option<Growth> {
    let text = fs::read_to_string(repository().join(GROWTH)).ok(); // weakened: a build without the file says it skips
    if text.is_none() {
        println!("skipped: no growth tables here");
    }
    text.and_then(|t| parsed(&t).ok()).map(Growth)
}

// ---------------------------------------------------------------- laying two summaries together

#[test]
fn two_summaries_are_laid_together_as_the_server_does_it() -> Result<(), String> {
    for (n, (args, expected)) in table("merge")?.into_iter().enumerate() {
        let args = items(get(&args, "args"));
        let map = |i: usize| match args.get(i) {
            Some(Value::Object(m)) => Some(m.clone()),
            _ => None,
        };
        let got = merge(map(0), map(1)).map_or(Value::Null, Value::Object);
        assert_eq!(written(&got), written(&expected), "merge {n}");
    }
    Ok(())
}

#[test]
fn many_summaries_are_laid_together_as_the_server_does_one_after_another() -> Result<(), String> {
    for (n, (args, expected)) in table("stack")?.into_iter().enumerate() {
        let layers = items(get(&args, "args"))
            .iter()
            .filter_map(|layer| match layer {
                Value::Object(m) => Some(m.clone()),
                _ => None,
            });
        let got = stacked(layers.collect()).map_or(Value::Null, Value::Object);
        assert_eq!(written(&got), written(&expected), "stack {n}");
    }
    Ok(())
}

/// Numbers added as Python 3.12 adds them, the totals as it gives them
#[test]
fn whole_numbers_and_fractions_are_added_as_the_server_adds_them() {
    let tenths = std::iter::repeat_n(Number::Real(0.1), 10);
    assert_eq!(sum_numbers(tenths.chain([Number::Whole(1)])), 2.0);
    // what a whole one loses isn't made up for
    let lost = [Number::Real(1e16), Number::Whole(1), Number::Whole(1)];
    assert_eq!(sum_numbers(lost), 1e16);
    // what was lost before a whole one is still made up for after it
    let kept = [
        Number::Real(1.0),
        Number::Real(1e100),
        Number::Whole(0),
        Number::Real(-1e100),
    ];
    assert_eq!(sum_numbers(kept), 1.0);
    assert!(sum_numbers([Number::Real(-0.0)]).is_sign_positive());
}

// ---------------------------------------------------------------- reading the files

/// The scene's rows and files
fn scene(args: &Map) -> Result<(Rows, Files), String> {
    let held = match get(args, "files") {
        Value::Object(files) => files
            .iter()
            .map(|(name, content)| {
                let content = match content {
                    Value::Str(s) => s.clone(),
                    _ => String::new(),
                };
                (name.as_str().to_owned(), content)
            })
            .collect(),
        _ => BTreeMap::new(),
    };
    let imports = items(get(args, "imports")).iter().map(|i| {
        let pair = items(i);
        object([
            ("id", pair.first().cloned().unwrap_or(Value::Null)),
            ("profile_id", int(1)),
            ("origin", pair.get(1).cloned().unwrap_or(Value::Null)),
        ])
    });
    let jobs = items(get(args, "jobs")).iter().enumerate().map(|(n, j)| {
        let pair = items(j);
        let counts = pair.get(1).cloned().unwrap_or(Value::Null);
        object([
            ("id", int(i64::try_from(n).unwrap_or_default() + 1)),
            ("profile_id", int(1)),
            ("upload_id", int(1)),
            ("state", pair.get(2).cloned().unwrap_or(Value::Null)),
            ("summary", Value::Object(object([("counts", counts)]))),
            ("import_id", pair.first().cloned().unwrap_or(Value::Null)),
        ])
    });
    let undone = items(get(args, "undone")).iter().enumerate().map(|(n, i)| {
        object([
            ("id", int(i64::try_from(n).unwrap_or_default() + 1)),
            ("profile_id", int(1)),
            ("import_id", i.clone()),
        ])
    });
    let rows = made::rows(
        vec![
            (
                "profiles",
                vec![made::profile(get(args, "watch_file").clone())],
            ),
            ("imports", imports.collect()),
            ("jobs", jobs.collect()),
            ("import_undos", undone.collect()),
        ],
        false,
    )?;
    Ok((rows, Files { held, cycle: false }))
}

/// A world to read rows made here in
struct Made {
    zone: Zone,
    shelf: Shelf,
    pepper: Pepper,
}

impl Made {
    fn new(zone: &str) -> Result<Made, String> {
        Ok(Made {
            zone: Zone::named(zone).ok_or("no zone")?,
            shelf: recorded::shelf()?,
            pepper: Pepper::from_bytes([7; 32]),
        })
    }

    fn ctx(&self, phone: bool) -> Result<Ctx<'_>, String> {
        Ok(Ctx {
            now: DateTime::parse("2026-03-10T12:00:00+00:00").ok_or("no time")?,
            today: Date::parse("2026-03-10").ok_or("no day")?,
            zone: &self.zone,
            edition: if phone {
                Edition::Phone
            } else {
                Edition::Server
            },
            shelf: &self.shelf,
            pepper: &self.pepper,
        })
    }
}

#[test]
fn both_editions() -> Result<(), String> {
    let made = Made::new("UTC")?;
    for (n, (args, expected)) in table("load")?.into_iter().enumerate() {
        let (rows, files) = scene(&args)?;
        let others: Vec<i64> = items(get(&args, "others")).iter().map(small).collect();
        let files = WatchFiles {
            files: &files,
            may_clear: flag(&args, "may_clear"),
            others: &others,
        };
        let ctx = made.ctx(flag(&args, "phone"))?;
        let got = watch::load(&files, &rows, &ctx).map_err(|e| format!("load {n}: {e}"))?;
        let summary = got.summary.map_or(Value::Null, Value::Object);
        let Value::Object(expected) = expected else {
            return Err(format!("load {n}"));
        };
        assert_eq!(
            written(&summary),
            written(get(&expected, "watch")),
            "load {n}"
        );
        assert_eq!(got.lacks, flag(&expected, "lacks"), "load {n} lacks");
    }
    Ok(())
}

#[test]
fn a_server_s_damaged_watch_file_is_an_error_and_a_phone_s_is_left_out() -> Result<(), String> {
    let made = Made::new("UTC")?;
    let rows = made::rows(
        vec![("profiles", vec![made::profile(said("receiver"))])],
        false,
    )?;
    let held = [("receiver".to_owned(), "{".to_owned())]
        .into_iter()
        .collect();
    let files = Files { held, cycle: false };
    let files = WatchFiles {
        files: &files,
        may_clear: true,
        others: &[],
    };
    assert!(watch::load(&files, &rows, &made.ctx(false)?).is_err());
    let got = watch::load(&files, &rows, &made.ctx(true)?).map_err(|e| e.to_string())?;
    assert!(got.summary.is_none() && got.lacks);
    Ok(())
}

#[test]
fn nothing_about_a_measurement_is_in_debug() {
    let watch = Watch {
        summary: Some(object([("tz", said("Asia/Kolkata"))])),
        ..Watch::default()
    };
    assert_eq!(format!("{watch:?}"), "Watch");
}

#[test]
fn many_imports_are_laid_together_as_two_at_a_time() -> Result<(), String> {
    let layers: Vec<Map> = table("merge")?
        .iter()
        .flat_map(|(args, _)| items(get(args, "args")))
        .filter_map(|layer| match layer {
            Value::Object(m) if !m.is_empty() => Some(m.clone()),
            _ => None,
        })
        .take(12)
        .collect();
    let mut held = BTreeMap::new();
    let mut imports = Vec::new();
    for (layer, id) in layers.iter().zip(1_i64..) {
        held.insert(
            format!("import:{id}"),
            written(&Value::Object(layer.clone())),
        );
        imports.push(object([
            ("id", int(id)),
            ("profile_id", int(1)),
            ("origin", said("upload")),
        ]));
    }
    let rows = made::rows(
        vec![
            ("profiles", vec![made::profile(Value::Null)]),
            ("imports", imports),
        ],
        false,
    )?;
    let files = Files { held, cycle: false };
    let files = WatchFiles {
        files: &files,
        may_clear: true,
        others: &[],
    };
    let made = Made::new("UTC")?;
    let got = watch::load(&files, &rows, &made.ctx(true)?)
        .map_err(|e| e.to_string())?
        .summary
        .ok_or("nothing")?;
    assert_eq!(layers.len(), 12);
    let two_at_a_time = layers
        .into_iter()
        .fold(None, |low, high| merge(low, Some(high)))
        .ok_or("nothing")?;
    assert_eq!(
        written(&Value::Object(got)),
        written(&Value::Object(two_at_a_time))
    );
    Ok(())
}

// ---------------------------------------------------------------- heart rate zones

#[test]
fn workouts_zones_are_the_server_s() -> Result<(), String> {
    for (n, (args, expected)) in table("zones")?.into_iter().enumerate() {
        let args = items(get(&args, "args"));
        let [Value::Object(summary), Value::Str(birth), most] = args else {
            return Err(format!("zones {n}"));
        };
        let mut got = summary.clone();
        zones::annotate(&mut got, birth, Some(most));
        assert_eq!(
            written(&Value::Object(got)),
            written(&expected),
            "zones {n}"
        );
    }
    Ok(())
}

/// A maximum that is no number isn't a maximum entered
#[test]
fn a_maximum_that_is_a_text_is_none_entered() {
    let workout = object([("hr", Value::Object(object([("avg", int(100))])))]);
    let mut summary = object([("exercise", Value::Array(vec![Value::Object(workout)]))]);
    zones::annotate(&mut summary, "", Some(&said("180")));
    assert_eq!(
        written(get(&summary, "hrZones")),
        r#"{"basis":null,"maxHr":null,"workouts":true}"#
    );
}

// ---------------------------------------------------------------- the sections

fn settings(cfg: &Map, edition: Edition) -> Result<Settings, String> {
    let mut out = Settings::resolve(&Rows::default(), None, None, edition);
    for (group, held) in cfg.iter() {
        let group = group.as_str();
        let Value::Object(held) = held else {
            return Err("settings".to_owned());
        };
        if group == "units" {
            out = out
                .with("units", Value::Object(held.clone()))
                .ok_or("units")?;
            continue;
        }
        for (key, value) in held.iter() {
            let key = format!("{group}.{}", key.as_str());
            out = out.with(&key, value.clone()).ok_or(key)?;
        }
    }
    Ok(out)
}

fn records(data: &Map) -> Records {
    let events = items(get(data, "events")).iter().filter_map(|e| {
        let Value::Object(e) = e else {
            return None;
        };
        let mut rest = Map::new();
        if let Some(hidden) = e.get("hidden") {
            rest.insert("hidden", hidden.clone());
        }
        Some(Event {
            id: small(get(e, "id")),
            import: None,
            kind: text(e, "k").into(),
            t: Some(text(e, "t").into()),
            title: Some(text(e, "title").into()),
            rest,
        })
    });
    let mut out = Records {
        events: events.collect(),
        ..Records::default()
    };
    if let Value::Object(details) = get(data, "details") {
        out.details = details.clone();
    }
    for key in ["clinicWeights", "medications"] {
        out.rest.insert(key, get(data, key).clone());
    }
    out
}

fn doses(log: &Value) -> Vec<Dose> {
    let dose = |d: &Value| {
        let [
            Value::Str(at),
            Value::Str(name),
            Value::Str(status),
            Value::Str(note),
            Value::Str(from),
            key,
        ] = items(d)
        else {
            return None;
        };
        Some(Dose {
            at: at.clone(),
            name: name.clone(),
            status: status.clone(),
            note: note.clone(),
            from: from.clone(),
            key: match key {
                Value::Str(key) => Some(key.clone()),
                _ => None,
            },
        })
    };
    items(log).iter().filter_map(dose).collect()
}

/// The caller's sentence can't be made: the sections aren't, rather than one without its line
#[test]
fn a_sentence_that_fails_fails_the_sections() -> Result<(), String> {
    let made = Made::new("UTC")?;
    let ctx = made.ctx(false)?;
    let settings = Settings::resolve(&Rows::default(), None, None, ctx.edition);
    let viewer = Viewer {
        user: 1,
        settings: &settings,
        zone: &made.zone,
    };
    let watch = Watch::default();
    let log = [("2026-03-01T08:00", "a"), ("2026-03-02T08:00", "b")].map(|(at, key)| Dose {
        at: at.to_owned(),
        name: key.to_owned(),
        status: "taken".to_owned(),
        note: String::new(),
        from: "Typed in".to_owned(),
        key: Some(key.to_owned()),
    });
    let without = measures::of(&watch, None, &viewer, &ctx);
    assert!(!without.offered().contains(&"medlog"));
    assert_eq!(without.zone().local(&ctx.now), Some(ctx.now));
    let fails = |_: Option<&str>, _: &[&Dose]| Err(LogicError::Taken);
    let measures = without.with_medlog(Medlog {
        doses: &log,
        said: &fails,
    });
    assert_eq!(measures.offered(), ["medlog"]);
    assert!(measures.blocks(&["medlog"], &|_| true, None, None).is_err());
    Ok(())
}

#[test]
fn the_sections_are_the_server_s() -> Result<(), String> {
    let tables = growth_tables();
    for (n, (args, expected)) in table("measures")?.into_iter().enumerate() {
        let phone = flag(&args, "phone");
        let mut made = Made::new(text(&args, "here"))?;
        if flag(&args, "tables") {
            made.shelf.growth = tables.clone();
        }
        let ctx = made.ctx(phone)?;
        let (Value::Object(summary), Value::Object(data), Value::Object(cfg)) =
            (get(&args, "watch"), get(&args, "data"), get(&args, "cfg"))
        else {
            return Err(format!("measures {n}"));
        };
        let settings = settings(cfg, ctx.edition)?;
        let viewer = Viewer {
            user: 1,
            settings: &settings,
            zone: &made.zone,
        };
        let watch = Watch {
            summary: Some(summary.clone()),
            ..Watch::default()
        };
        let data = records(data);
        let doses = doses(get(&args, "doses"));
        let sentences = get(&args, "said");
        let sentence = |key: Option<&str>, _: &[&Dose]| match sentences {
            Value::Object(held) => Ok(text(held, key.unwrap_or("")).to_owned()),
            _ => Ok(String::new()),
        };
        let measures = measures::of(&watch, Some(&data), &viewer, &ctx).with_medlog(Medlog {
            doses: &doses,
            said: &sentence,
        });
        let keep: Vec<&str> = items(get(&args, "keep"))
            .iter()
            .filter_map(|v| match v {
                Value::Str(s) => Some(s.as_str()),
                _ => None,
            })
            .collect();
        let [from, to] = keep.as_slice() else {
            return Err(format!("measures {n}"));
        };
        let within = |d: &str| *from <= d && d <= *to;
        let history = match get(&args, "history") {
            Value::Str(since) => Some(since.clone()),
            _ => None,
        };
        let later = history.map(|since| move |d: &str| d >= since.as_str());
        let later = later.as_ref().map(|f| f as &dyn Fn(&str) -> bool);
        let most = usize::try_from(small(get(&args, "most")))
            .ok()
            .filter(|&m| m > 0);
        let ids: Vec<&str> = SECTIONS.iter().map(|s| s.id).collect();
        let got = measures
            .blocks(&ids, &within, later, most)
            .map_err(|e| format!("measures {n}: {e}"))?;
        let Value::Object(expected) = expected else {
            return Err(format!("measures {n}"));
        };
        let offered = Value::Array(measures.offered().into_iter().map(said).collect());
        assert_eq!(
            written(&offered),
            written(get(&expected, "offered")),
            "measures {n} offered"
        );
        for (got, expected) in got.iter().zip(items(get(&expected, "blocks"))) {
            let got = Value::Array(vec![said(got.0), got.1.to_value()]);
            assert_eq!(written(&got), written(expected), "measures {n}");
        }
        assert_eq!(
            got.len(),
            items(get(&expected, "blocks")).len(),
            "measures {n}"
        );
    }
    Ok(())
}

#[test]
fn the_sections_are_named_as_the_server_names_them() -> Result<(), String> {
    let (_, expected) = table("sections")?.remove(0);
    let got = SECTIONS.iter().map(|s| {
        let parts = [s.id, s.label, s.shows, s.short];
        Value::Array(parts.into_iter().map(said).collect())
    });
    assert_eq!(written(&Value::Array(got.collect())), written(&expected));
    assert_eq!(HISTORY, ["immunizations"]);
    Ok(())
}

/// Thousands of readings typed in and sent in one minute, none of them the same and then each sent many times over
#[test]
fn readings_of_one_minute_are_all_held_against_each_other() -> Result<(), String> {
    let made = Made::new("UTC")?;
    let reading = |dia: f64, app: &str| {
        Value::Array(vec![
            said("2026-03-01T08:00:00+00:00"),
            Value::Float(120.0),
            Value::Float(dia),
            Value::Null,
            Value::Null,
            said(app),
        ])
    };
    let count = |readings: Vec<Value>| -> Result<Option<usize>, String> {
        let watch = Watch {
            summary: Some(object([("bp_readings", Value::Array(readings))])),
            ..Watch::default()
        };
        let ctx = made.ctx(false)?;
        let settings = Settings::resolve(&Rows::default(), None, None, ctx.edition);
        let viewer = Viewer {
            user: 1,
            settings: &settings,
            zone: &made.zone,
        };
        let got = measures::of(&watch, None, &viewer, &ctx)
            .blocks(&["home_bp"], &|_| true, None, Some(5))
            .map_err(|e| e.to_string())?;
        Ok(got.first().map(|b| b.1.total))
    };
    let apart = (0..20_000).flat_map(|i| {
        let dia = f64::from(i);
        [reading(dia, "Made Cuff"), reading(-dia - 1.0, "Typed in")]
    });
    assert_eq!(count(apart.collect())?, Some(40_000));
    let sent = std::iter::repeat_with(|| reading(70.0, "Made Cuff")).take(10_000);
    let typed = (0..10_000).map(|i| reading(f64::from(i) + 69.0, "Typed in"));
    // the one a step below and above stay, the one of the same value doesn't
    assert_eq!(count(sent.chain(typed).collect())?, Some(19_999));
    Ok(())
}

/// A server's file that holds no object is none of a summary, and counted
#[test]
fn a_server_s_watch_file_of_another_kind_is_counted() -> Result<(), String> {
    let made = Made::new("UTC")?;
    let rows = made::rows(
        vec![("profiles", vec![made::profile(said("receiver"))])],
        false,
    )?;
    let held = [("receiver".to_owned(), "[1]".to_owned())]
        .into_iter()
        .collect();
    let files = Files { held, cycle: false };
    let files = WatchFiles {
        files: &files,
        may_clear: true,
        others: &[],
    };
    let got = watch::load(&files, &rows, &made.ctx(false)?).map_err(|e| e.to_string())?;
    assert_eq!(got.left, 1);
    Ok(())
}

/// A point that is no day and value is left out and counted
#[test]
fn a_metric_s_point_that_is_no_pair_is_counted_as_left_out() -> Result<(), String> {
    let made = Made::new("UTC")?;
    let rows = made::rows(
        vec![("profiles", vec![made::profile(said("receiver"))])],
        false,
    )?;
    let file = r#"{"metrics":[{"key":"steps","pts":[["2026-03-01",5],["2026-03-02",6,7],7]}]}"#;
    let held = [("receiver".to_owned(), file.to_owned())]
        .into_iter()
        .collect();
    let files = Files { held, cycle: false };
    let files = WatchFiles {
        files: &files,
        may_clear: true,
        others: &[],
    };
    let got = watch::load(&files, &rows, &made.ctx(false)?).map_err(|e| e.to_string())?;
    assert_eq!(got.left, 2);
    let summary = got.summary.map_or(Value::Null, Value::Object);
    assert_eq!(
        written(&summary),
        r#"{"metrics":[{"key":"steps","pts":[["2026-03-01",5]],"name":"","group":""}]}"#
    );
    Ok(())
}

// ---------------------------------------------------------------- the recordings

/// A recorded day as the summary writes it when no format was chosen
fn long_day(day: &str) -> String {
    const MONTHS: [&str; 12] = [
        "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
    ];
    Date::parse(day).map_or_else(
        || day.to_owned(),
        |d| {
            let month = MONTHS.get(usize::from(d.month).saturating_sub(1));
            format!("{} {}, {}", month.unwrap_or(&""), d.day, d.year)
        },
    )
}

/// Each weight, height and BMI on the growth charts, and the BMI section, as the recording has them
fn grown(
    measures: &measures::Measures<'_>,
    person: &person::Person,
    tables: Option<&Growth>,
) -> Result<Value, String> {
    let mut found: Vec<(String, &str, Value)> = Vec::new();
    let weights = measures.weights();
    for w in &weights {
        found.push((w.day.clone(), "weight", Value::Float(w.kg)));
    }
    for h in &person.heights {
        if let Value::Object(h) = h {
            found.push((text(h, "date").to_owned(), "height", get(h, "cm").clone()));
        }
    }
    for w in &weights {
        if let Some(Value::Object(h)) = person::height_on(&person.heights, &w.day) {
            let cm = match get(h, "cm") {
                Value::Int(n) => n.to_f64(),
                Value::Float(x) => Some(*x),
                _ => None,
            };
            if let Some(v) = cm.and_then(|cm| person::bmi(w.kg, "kg", cm)) {
                found.push((w.day.clone(), "bmi", Value::Float(v)));
            }
        }
    }
    found.sort_by(|a, b| (&a.0, a.1).cmp(&(&b.0, b.1)));
    let rows = found.into_iter().map(|(day, measure, value)| {
        let age = growth::age(&day, person);
        let key = match measure {
            "weight" => growth::Key::Weight,
            "height" => growth::Key::Height,
            _ => growth::Key::Bmi,
        };
        let x = match &value {
            Value::Int(n) => n.to_f64().unwrap_or_default(),
            Value::Float(x) => *x,
            _ => 0.0,
        };
        let percentile = age
            .zip(growth::Sex::of(&person.sex))
            .and_then(|(age, sex)| growth::percentile(tables?, key, sex, age.days as f64, x));
        let age = age.map_or(Value::Null, |a| {
            Value::Object(object([
                ("days", int(a.days)),
                ("chrono", int(a.chrono)),
                ("corrected", Value::Bool(a.corrected)),
            ]))
        });
        Value::Object(object([
            ("day", Value::Str(day)),
            ("measure", said(measure)),
            ("value", value),
            ("age", age),
            ("pct", percentile.map_or(Value::Null, Value::Float)),
            (
                "text",
                said(&percentile.map_or_else(String::new, growth::said)),
            ),
        ]))
    });
    let bmi = measures
        .blocks(&["bmi"], &|_| true, None, None)
        .map_err(|e| e.to_string())?;
    let bmi = bmi.first().map_or(Value::Null, |b| b.1.to_value());
    Ok(Value::Object(object([
        ("rows", Value::Array(rows.collect())),
        ("bmi", bmi),
    ])))
}

/// A row's version, as long and as plain as the server's
fn rev(table: Table, id: i64) -> String {
    let hash = Sha256::digest(format!("{}:{id}", table.0).as_bytes());
    hash.iter().take(10).map(|b| format!("{b:02x}")).collect()
}

/// What the recorder's `body` layer holds of a case, made here; None where it holds nothing
fn body(case: &Case, tables: Option<&Growth>) -> Result<Option<Value>, String> {
    let world = world(case)?;
    let mut rows = rows(case)?.ok_or("no rows")?;
    let folder = recorded::files(case)?;
    let files = WatchFiles {
        files: &folder,
        may_clear: true,
        others: &[],
    };
    let mut shelf = world.shelf.clone();
    shelf.growth = tables.cloned();
    let ctx = Ctx {
        shelf: &shelf,
        ..world.ctx()
    };
    let profile = rows.profiles.first().ok_or("no profile")?.id;
    let user = rows.users.first().ok_or("no user")?.id;
    let watch = watch::load(&files, &rows, &ctx).map_err(|e| e.to_string())?;
    let shown = cycle::shown(&files, &rows, &ctx).map_err(|e| e.to_string())?;
    let export = cycle::for_export(&files, &rows, &ctx).map_err(|e| e.to_string())?;
    let settings = Settings::resolve(&rows, Some(profile), Some(user), ctx.edition);
    let viewer = Viewer {
        user,
        settings: &settings,
        zone: &world.zone,
    };
    let person = person::of(&settings);
    let summary = cycle::summary_rows(&shown, "2000-01-01", &long_day);
    let status = match shown.to_value() {
        Value::Object(status) => {
            let mut out = Map::new();
            for (key, value) in status.iter() {
                out.insert(key.clone(), value.clone());
                if key.as_str() == "on" {
                    out.insert("can_change", Value::Bool(true));
                }
                if key.as_str() == "since" {
                    out.insert("ready", Value::Bool(false));
                }
            }
            if let Some(Value::Object(deletion)) = out.get_mut("deletion") {
                deletion.insert("unlisted", Value::Bool(false));
            }
            Value::Object(out)
        }
        other => other,
    };
    let page = watch
        .page(&rows, profile, ctx.edition)
        .map_or(Value::Null, Value::Object);
    let held = watch.summary.clone().map_or(Value::Null, Value::Object);
    let left = vec![said("left"); watch.left];
    let bodies = rows.take_bodies().map_err(|e| e.to_string())?;
    let rev: &Rev = &rev;
    let assembled = assemble(bodies, &rows, &ctx, Mode::Shown, rev).map_err(|e| e.to_string())?;
    let data = assembled.as_ref().map(|a| a.records().as_ref());
    let measured = &watch;
    let measures = measures::of(measured, data, &viewer, &ctx);
    let (mut sha, mut with, mut without) = (Value::Null, Value::Null, Value::Null);
    if !person.birth_date.is_empty() {
        with = grown(&measures, &person, tables)?;
        if let Some(tables) = tables {
            let digest = Sha256::digest(dumps(&tables.0).as_bytes());
            let hex: String = digest.iter().map(|b| format!("{b:02x}")).collect();
            sha = Value::Str(hex);
        }
        let mut none = shelf.clone();
        none.growth = None;
        let ctx = Ctx {
            shelf: &none,
            ..ctx
        };
        let measures = measures::of(measured, data, &viewer, &ctx);
        without = grown(&measures, &person, None)?;
    }
    let cycle = object([
        ("status", status),
        ("summary", Value::Array(summary)),
        ("export", export.unwrap_or(Value::Null)),
    ]);
    Ok(Some(Value::Object(object([
        ("watch", held),
        ("left", Value::Array(left)),
        ("page", page),
        ("cycle", Value::Object(cycle)),
        ("tables", sha),
        ("growth", with),
        ("without tables", without),
    ]))))
}

/// A percentile within one part in 10^12 of the recorded one is written as that one: a 32-bit platform's powers and
/// exponentials, which the percentiles are made with, can differ from the recording server's in the last digit
fn last_digits(held: &Value, got: &mut Value) {
    let rows = match held {
        Value::Object(held) => match held.get("growth") {
            Some(Value::Object(growth)) => growth.get("rows"),
            _ => None,
        },
        _ => None,
    };
    let Value::Object(got) = got else { return };
    let Some(Value::Object(growth)) = got.get_mut("growth") else {
        return;
    };
    let (Some(Value::Array(held)), Some(Value::Array(got))) = (rows, growth.get_mut("rows")) else {
        return;
    };
    for (held, got) in held.iter().zip(got) {
        if let (Value::Object(held), Value::Object(got)) = (held, got)
            && let Some(as_held) = held.get("pct")
            && let (Some(a), Some(b)) = (Number::of(as_held), got.get("pct").and_then(Number::of))
            && (a.real() - b.real()).abs() <= a.real().abs() * 1e-12
        {
            got.insert("pct", as_held.clone());
        }
    }
}

#[test]
fn a_percentile_s_last_digit_alone_is_let_go_of() {
    let layer = |pct: f64, text: &str| {
        let row = object([("pct", Value::Float(pct)), ("text", said(text))]);
        let growth = object([("rows", Value::Array(vec![Value::Object(row)]))]);
        Value::Object(object([("growth", Value::Object(growth))]))
    };
    let held = layer(3.351_674_821_760_386e-8, "below the 1st");
    let after = |mut got: Value| {
        last_digits(&held, &mut got);
        got == held
    };
    assert!(after(layer(3.351_674_821_760_385e-8, "below the 1st")));
    assert!(!after(layer(3.351_674_822e-8, "below the 1st")));
    assert!(!after(layer(3.351_674_821_760_386e-8, "1st")));
}

#[test]
fn body_as_recorded() -> Result<(), String> {
    // weakened: a build without the growth tables has no percentiles to compare
    let Some(tables) = growth_tables() else {
        return Ok(());
    };
    let mut compared = 0;
    for case in cases("body").map_err(|e| e.to_string())? {
        let layer = case.value("body")?;
        if layer == Value::Null || is_summarised(&layer) || rows(&case)?.is_none() {
            continue;
        }
        let mut got = body(&case, Some(&tables))?.ok_or("nothing")?;
        if cfg!(target_pointer_width = "32") {
            last_digits(&layer, &mut got);
        }
        recorded::same("body", &case, &got)?;
        compared += 1;
    }
    assert!(compared >= 10, "{compared} cases compared");
    Ok(())
}
