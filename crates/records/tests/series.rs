//! Lab charts ready to draw, against what the server draws

#[path = "common/assembly.rs"]
mod assembly;
mod common;

// the shared helper this program has no use for
const _: fn() = || {
    let _ = assembly::event;
};

use std::fs;
use std::sync::Arc;

use pycompat::json::{Int, Value};
use pycompat::number::parse_float;
use pycompat::zone::Zone;
use records::assemble::Mode;
use records::labs::series::{self, Ready, ReadyPoint, ReadyText};
use records::snapshot::ctx::{Ctx, Settings, Viewer};
use records::snapshot::records::{Map, Records};
use records::snapshot::rows::{
    ImportRow, ResultBody, ResultRow, Rows, SeriesBody, SeriesRow, SettingRow,
};
use records::snapshot::unread::Unread;
use records::{Edition, LogicError};

use assembly::{held, import, json, person, put_together};
use common::canon;
use common::recorded::{self, Case, World};

fn object(fields: Vec<(&str, Value)>) -> Value {
    let mut map = Map::new();
    for (key, value) in fields {
        map.insert(key.to_owned(), value);
    }
    Value::Object(map)
}

fn text(t: &str) -> Value {
    Value::Str(t.to_owned())
}

fn maybe_text(t: Option<&str>) -> Value {
    t.map_or(Value::Null, text)
}

fn float(x: Option<f64>) -> Value {
    x.map_or(Value::Null, Value::Float)
}

fn whole(n: i64) -> Value {
    Value::Int(Int::Small(n))
}

fn place(n: usize) -> Value {
    whole(i64::try_from(n).unwrap_or(-1))
}

fn list<T>(items: &[T], one: impl Fn(&T) -> Value) -> Value {
    Value::Array(items.iter().map(one).collect())
}

fn point(p: &ReadyPoint) -> Value {
    object(vec![
        ("t", whole(p.t)),
        ("day", text(&p.day)),
        ("value", float(p.value)),
        ("said", text(&p.said)),
        ("low", float(p.low)),
        ("high", float(p.high)),
        ("range_said", maybe_text(p.range_said.as_deref())),
        ("flag", maybe_text(p.flag)),
        ("place", float(p.place)),
        ("source", text(&p.source)),
        ("new", Value::Bool(p.new)),
        ("decimals", whole(p.decimals.into())),
        ("reported", maybe_text(p.reported.as_deref())),
        ("hidden", Value::Bool(p.hidden)),
        ("moved", maybe_text(p.moved.as_deref())),
        ("critical", Value::Bool(p.critical)),
        (
            "copies",
            list(&p.copies, |&(s, n)| Value::Array(vec![place(s), place(n)])),
        ),
    ])
}

fn words(t: &ReadyText) -> Value {
    object(vec![
        ("t", whole(t.t)),
        ("day", text(&t.day)),
        ("said", text(&t.said)),
        ("flag", maybe_text(t.flag)),
        ("range_said", maybe_text(t.range_said.as_deref())),
        ("unknown", Value::Bool(t.unknown)),
        ("other", Value::Bool(t.other)),
        ("source", text(&t.source)),
        ("new", Value::Bool(t.new)),
        ("hidden", Value::Bool(t.hidden)),
        ("moved", maybe_text(t.moved.as_deref())),
    ])
}

fn chart(s: &Ready) -> Value {
    object(vec![
        ("key", text(&s.key)),
        ("name", text(&s.name)),
        ("panel", text(&s.panel)),
        ("unit", text(&s.unit)),
        ("points", list(&s.points, point)),
        ("texts", list(&s.texts, words)),
        ("keys", list(&s.keys, |k| text(k))),
        ("recorded", text(&s.recorded)),
        ("code", text(&s.code)),
        ("labs", list(&s.labs, |&n| place(n))),
        ("test", text(&s.test)),
    ])
}

fn plain(value: &Value) -> String {
    canon::dumps(value)
}

fn table(name: &str) -> String {
    let path = recorded::repository().join(format!("crates/records/tests/data/{name}"));
    // a table that can't be read is empty, which the counts of what is compared show
    fs::read_to_string(path).unwrap_or_default()
}

/// A text, or one that shows it isn't
fn str_of(v: &Value) -> &str {
    match v {
        Value::Str(s) => s,
        _ => "not a text",
    }
}

fn items(v: &Value) -> &[Value] {
    match v {
        Value::Array(a) => a,
        _ => &[],
    }
}

fn number(v: &Value) -> f64 {
    parse_float(str_of(v)).unwrap_or(f64::MIN)
}

fn size(v: &Value) -> usize {
    match v {
        Value::Int(Int::Small(n)) => usize::try_from(*n).unwrap_or(usize::MAX),
        _ => usize::MAX,
    }
}

#[test]
fn numbers_print_as_the_page_prints_them() {
    let machine = Zone::named("Pacific/Auckland").unwrap();
    let mut wrong = Vec::new();
    let mut compared = 0;
    for line in table("records_js_numbers.tsv").lines() {
        let mut fields = line.split('\t');
        let kind = fields.next().unwrap();
        let given = json(fields.next().unwrap());
        let held = json(fields.next().unwrap());
        let got = match kind {
            "js" => text(&series::js_number(number(&given))),
            "fixed" => {
                let places = u8::try_from(size(&items(&given)[1])).unwrap();
                text(&series::fixed(number(&items(&given)[0]), places))
            }
            "short" => text(&series::short(number(&given))),
            "figures" => {
                let figures = size(&items(&given)[1]);
                text(&series::figures(number(&items(&given)[0]), figures))
            }
            "read" => series::value_read(str_of(&given)).map_or(Value::Null, |(bound, x, n)| {
                let x = pycompat::float_repr(x);
                Value::Array(vec![text(&bound), text(&x), place(n)])
            }),
            "decimals" => {
                series::decimals_of(str_of(&given)).map_or(Value::Null, |n| whole(n.into()))
            }
            "shaped" => Value::Bool(series::shaped(str_of(&given))),
            "instant" => {
                let zone = Zone::named(str_of(&items(&given)[0])).unwrap();
                let ms = series::instant(str_of(&items(&given)[1]), &zone, &machine);
                Value::Array(vec![
                    ms.map_or(Value::Null, whole),
                    ms.map_or(Value::Null, |ms| text(&series::day(ms, &zone))),
                ])
            }
            _ => Value::Null,
        };
        compared += 1;
        if plain(&got) != plain(&held) {
            wrong.push(line.to_owned());
        }
    }
    assert!(compared > 3000, "{compared}");
    assert!(
        wrong.is_empty(),
        "{}: {:#?}",
        wrong.len(),
        &wrong[..wrong.len().min(20)]
    );
}

fn settings_of(given: Option<&Value>) -> Option<Settings> {
    let Some(Value::Object(given)) = given else {
        return None;
    };
    let settings = Settings::resolve(&Rows::default(), None, None, Edition::Server);
    given.iter().try_fold(settings, |settings, (key, value)| {
        settings.with(key.as_str(), value.clone())
    })
}

#[test]
fn made_up_pages_are_drawn_as_the_server_draws_them() {
    let (_, mut world) = person().unwrap();
    world.zone = Zone::named("Pacific/Auckland").unwrap();
    let mut wrong = Vec::new();
    for (at, line) in table("records_series.tsv").lines().enumerate() {
        let (given, held) = line.split_once('\t').unwrap();
        let Value::Object(page) = json(given) else {
            panic!("a page")
        };
        let Some(Value::Object(data)) = page.get("data") else {
            panic!("data")
        };
        let records = Records::read(data.clone(), &mut Unread::default());
        let settings = settings_of(page.get("cfg")).unwrap();
        let zone = Zone::named(str_of(page.get("zone").unwrap())).unwrap();
        let viewer = Viewer {
            user: 1,
            settings: &settings,
            zone: &zone,
        };
        let new: Vec<i64> = items(page.get("new").unwrap())
            .iter()
            .map(|n| i64::try_from(size(n)).unwrap())
            .collect();
        let ids = items(page.get("ids").unwrap());
        let drawn = series::drawn(&records, ids, &viewer, &new, &world.ctx()).unwrap();
        let (got, held) = (list(&drawn, chart), json(held));
        if plain(&got) != plain(&held) {
            let differs = items(&got).iter().zip(items(&held));
            let first = differs
                .clone()
                .find(|(a, b)| plain(a) != plain(b))
                .map(|(a, b)| (plain(a), plain(b)));
            wrong.push((at, items(&got).len(), items(&held).len(), first));
        }
    }
    assert!(wrong.is_empty(), "{}: {:#?}", wrong.len(), wrong.first());
}

/// The owners and editors of a case's profile, the owner first
fn readers(rows: &Rows) -> Vec<(i64, &str)> {
    let mut out: Vec<(i64, &str)> = rows
        .memberships
        .iter()
        .filter(|m| matches!(&*m.role, "owner" | "editor"))
        .map(|m| (m.user_id, &*m.role))
        .collect();
    out.sort_by_key(|&(user, role)| (role != "owner", user));
    out
}

/// What the recorder records of a case's charts; the series of each reader apart, too
fn charts(mut rows: Rows, world: &World) -> Result<Value, LogicError> {
    let ctx = world.ctx();
    let assembled = put_together(&mut rows, &ctx, Mode::Shown)?;
    let profile = rows.profiles.first().map(|p| p.id);
    let mut out = Vec::new();
    let mut any = false;
    for (user, role) in readers(&rows) {
        let settings = Settings::resolve(&rows, profile, Some(user), ctx.edition);
        let own = Zone::named(settings.text("dates.timeZone"));
        let viewer = Viewer {
            user,
            settings: &settings,
            zone: own.as_ref().unwrap_or(ctx.zone),
        };
        let new = series::new_to(&rows, user);
        let drawn = match &assembled {
            Some(records) => series::ready(records, &viewer, &new, &ctx)?,
            None => Vec::new(),
        };
        any |= !drawn.is_empty();
        out.push(object(vec![
            ("role", text(role)),
            ("zone", maybe_text(own.as_ref().map(Zone::name))),
            (
                "units",
                settings.get("units").cloned().unwrap_or(Value::Null),
            ),
            ("series", list(&drawn, chart)),
        ]));
    }
    Ok(if any { Value::Array(out) } else { Value::Null })
}

#[test]
fn charts_as_recorded() {
    let mut compared = 0;
    let mut wrong = Vec::new();
    for case in recorded::cases("charts").unwrap() {
        let Some((rows, world)) = held(&case).unwrap() else {
            continue;
        };
        let got = charts(rows, &world).unwrap();
        if let Err(found) = as_held(&case, &got) {
            wrong.push(found);
        }
        compared += usize::from(got != Value::Null);
    }
    assert!(wrong.is_empty(), "{wrong:#?}");
    assert!(compared >= 20, "{compared}");
}

/// A large recording held as hashes names each person's series
fn as_held(case: &Case, got: &Value) -> Result<(), String> {
    let held = case.value("charts")?;
    if !recorded::is_summarised(&held) {
        return recorded::same("charts", case, got);
    }
    let mut sections = Vec::new();
    for (n, reader) in items(got).iter().enumerate() {
        let Value::Object(reader) = reader else {
            return Err("a reader".to_owned());
        };
        for (m, one) in items(reader.get("series").unwrap_or(&Value::Null))
            .iter()
            .enumerate()
        {
            let Value::Object(fields) = one else {
                return Err("a series".to_owned());
            };
            let said = |key| fields.get(key).map_or("", str_of);
            let section = format!("{n} {} {} {m}", said("name"), said("unit"));
            sections.push((section, one));
        }
    }
    let sections: Vec<(&str, &Value)> = sections.iter().map(|(n, v)| (n.as_str(), *v)).collect();
    recorded::same_hashes("charts", case, &sections, got)
}

fn series_row(rows: &mut Rows, id: i64, body: &str, points: &[&str]) {
    rows.series.push(SeriesRow {
        id,
        profile_id: 1,
        import_id: 1,
        key_hash: None,
    });
    let first = i64::try_from(rows.results.len()).unwrap_or_default() + 1;
    for at in first..first + i64::try_from(points.len()).unwrap_or_default() {
        rows.results.push(ResultRow {
            id: at,
            profile_id: 1,
            import_id: 1,
            series_id: id,
        });
    }
    let bodies = rows.bodies.get_or_insert_default();
    bodies.series.push(SeriesBody { body: json(body) });
    for body in points {
        bodies.results.push(ResultBody { body: json(body) });
    }
}

fn setting(rows: &mut Rows, user: i64, key: &str, value: &str) {
    rows.settings.push(SettingRow {
        id: i64::try_from(rows.settings.len()).unwrap_or_default() + 1,
        key: key.into(),
        profile_id: None,
        user_id: Some(user),
        value: Some(json(value)),
        sealed: None,
        changed: 0,
        changed_by: None,
    });
}

/// One import with a glucose chart
fn glucose() -> Rows {
    let mut rows = Rows {
        bodies: Some(Default::default()),
        ..Rows::default()
    };
    import(&mut rows, 1, json("{}"));
    series_row(
        &mut rows,
        1,
        r#"{"name": "Glucose", "unit": "mg/dL", "key": "loinc:2345-7"}"#,
        &[r#"["2026-03-02T03:00:00Z", 99, 70, 110, "", "99", null]"#],
    );
    rows
}

#[test]
fn two_people_get_their_own_units() {
    let (_, world) = person().unwrap();
    let ctx = world.ctx();
    let mut rows = glucose();
    setting(&mut rows, 2, "units", r#"{"lab": "si"}"#);
    setting(&mut rows, 2, "dates.timeZone", r#""America/New_York""#);
    let assembled = put_together(&mut rows, &ctx, Mode::Shown).unwrap().unwrap();
    let see = |user: i64| {
        let settings = Settings::resolve(&rows, None, Some(user), ctx.edition);
        let zone = Zone::named(settings.text("dates.timeZone")).unwrap_or_else(Zone::utc);
        let viewer = Viewer {
            user,
            settings: &settings,
            zone: &zone,
        };
        series::ready(&assembled, &viewer, &[], &ctx).unwrap()
    };
    let (one, two, again) = (see(1), see(2), see(1));
    assert_eq!(
        (one[0].unit.as_str(), one[0].points[0].said.as_str()),
        ("mg/dL", "99")
    );
    assert_eq!(
        (two[0].unit.as_str(), two[0].points[0].said.as_str()),
        ("mmol/L", "5.50")
    );
    assert_eq!(
        two[0].points[0].reported.as_deref(),
        Some("99 mg/dL, ref 70–110")
    );
    assert_eq!(
        (one[0].points[0].day.as_str(), two[0].points[0].day.as_str()),
        ("2026-03-02", "2026-03-01")
    );
    assert!(one == again);
    assert_eq!(one[0].key, two[0].key);
    assert_eq!(
        series::find(&two, &one[0].key).map(|s| s.unit.as_str()),
        Some("mmol/L")
    );
    assert!(series::find(&two, "nothing").is_none());
    assert_eq!(
        format!("{:?} {:?}", two[0], two[0].points[0]),
        "Ready ReadyPoint"
    );
}

#[test]
fn a_key_opens_its_chart_however_its_results_came() {
    let chart = |key: &str, keys: &[&str]| Ready {
        key: key.to_owned(),
        name: String::new(),
        panel: String::new(),
        unit: String::new(),
        points: Vec::new(),
        texts: Vec::new(),
        keys: keys.iter().map(|&k| k.to_owned()).collect(),
        recorded: String::new(),
        code: String::new(),
        labs: Vec::new(),
        test: String::new(),
    };
    let test = "a".repeat(20);
    let (one, two) = (format!("{test}11111111"), format!("{test}22222222"));
    let series = [
        chart("x", &["x", "y"]),
        chart("y", &["y", &two]),
        chart("z", &[&one]),
    ];
    let opened = |key: &str| series::find(&series, key).map(|s| s.key.as_str());
    assert_eq!(opened("y"), Some("y"));
    assert_eq!(opened(&one), Some("z"));
    assert_eq!(opened(&format!("{test}33333333")), Some("y"));
    assert_eq!(opened("w"), None);
}

#[test]
fn the_newly_arrived_are_those_of_others_since_latest_was_left() {
    let mut rows = glucose();
    for (id, by) in [(2, Some(2)), (3, Some(1)), (4, None), (5, Some(2))] {
        import(&mut rows, id, json("{}"));
        rows.imports.last_mut().unwrap().created_by = by;
    }
    let results = |rows: &mut Rows, import: i64| {
        let id = i64::try_from(rows.results.len()).unwrap() + 1;
        rows.results.push(ResultRow {
            id,
            profile_id: 1,
            import_id: import,
            series_id: 1,
        });
    };
    for import in [2, 3, 4] {
        results(&mut rows, import);
    }
    let ImportRow { id, .. } = rows.imports[0];
    assert_eq!(series::new_to(&rows, 1), Vec::<i64>::new());
    rows.latest_seen
        .push(records::snapshot::rows::LatestSeenRow {
            user_id: 1,
            profile_id: 1,
            import_id: id,
            at: 0,
        });
    // another profile's is none of this one's
    let mut elsewhere = rows.imports[0].clone();
    (elsewhere.id, elsewhere.profile_id, elsewhere.created_by) = (9, 2, None);
    rows.imports.push(elsewhere);
    results(&mut rows, 9);
    // 3 is their own, 5 has no result
    assert_eq!(series::new_to(&rows, 1), vec![2, 4]);
    assert_eq!(series::new_to(&rows, 2), Vec::<i64>::new());
}

/// Glucose series of `results` results, the nth also brought by the imports `same` names, each result in words too;
/// the imports' names are `name` characters long
fn brought(
    series: usize,
    results: usize,
    name: usize,
    same: impl Fn(usize) -> Vec<usize>,
) -> Result<Vec<Ready>, LogicError> {
    // nothing read draws no chart, which no case expects
    let Ok((rows, world)) = person() else {
        return Ok(Vec::new());
    };
    let ctx = world.ctx();
    let imports: Vec<(String, Value)> = (1..=3)
        .map(|n| {
            let named = text(&"\u{754c}".repeat(name));
            let import = object(vec![("label", text("Lab report")), ("name", named)]);
            (n.to_string(), import)
        })
        .collect();
    let imports = object(
        imports
            .iter()
            .map(|(n, v)| (n.as_str(), v.clone()))
            .collect(),
    );
    let series: Vec<Value> = (0..series)
        .map(|at| {
            let points: Vec<String> = (0..results)
                .map(|n| format!(r#"["2026-03-02T03:00:00Z", {n}, 70, 110]"#))
                .collect();
            let links: Vec<String> = (0..results)
                .map(|n| {
                    let links: Vec<String> = same(n)
                        .iter()
                        .map(|i| format!(r#"{{"imp": {i}}}"#))
                        .collect();
                    format!(r#""{n}": [{}]"#, links.join(","))
                })
                .collect();
            json(&format!(
                r#"{{"name": "Test {at}", "unit": "mg/dL", "imp": 1, "pts": [{}], "same": {{{}}},
                "txt": [["2026-03-02T03:00:00Z", "Negative"]]}}"#,
                points.join(","),
                links.join(",")
            ))
        })
        .collect();
    let data = object(vec![("imports", imports), ("labs", Value::Array(series))]);
    let Value::Object(data) = data else {
        return Ok(Vec::new());
    };
    let records = Records::read(data, &mut Unread::default());
    let settings = Settings::resolve(&rows, None, Some(1), ctx.edition);
    let viewer = Viewer {
        user: 1,
        settings: &settings,
        zone: ctx.zone,
    };
    series::drawn(&records, &[], &viewer, &[], &ctx)
}

#[test]
fn a_source_many_results_share_is_made_and_counted_once() {
    // a copy for each result would be over the most there may be
    let charts = brought(2, 1000, 1 << 14, |_| vec![2, 3]).unwrap();
    let sources: Vec<_> = charts
        .iter()
        .flat_map(|chart| &chart.points)
        .map(|p| &p.source)
        .collect();
    assert_eq!(sources.len(), 2000);
    assert!(sources.iter().all(|s| Arc::ptr_eq(s, sources[0])));
    let name = "\u{754c}".repeat(1 << 14);
    let one = format!("{name} (Lab report)");
    assert_eq!(
        &**sources[0],
        format!("{one}; {one} (same result)").as_str()
    );
    // a result in words from the same imports as one with a number has its very words
    let charts = brought(1, 2, 8, |n| if n == 0 { vec![] } else { vec![2] }).unwrap();
    let chart = &charts[0];
    assert!(Arc::ptr_eq(&chart.texts[0].source, &chart.points[0].source));
    assert!(!Arc::ptr_eq(
        &chart.points[0].source,
        &chart.points[1].source
    ));
}

#[test]
fn results_one_import_first_brought_say_who_else_did() {
    let (rows, world) = person().unwrap();
    let ctx = world.ctx();
    let Value::Object(data) = json(
        r#"{"imports": {"1": {"label": "One"}, "2": {"label": "Two"}}, "labs": [
        {"name": "Urea", "unit": "mg/dL", "imp": 1,
            "pts": [["2026-03-02T03:00:00Z", 1], ["2026-03-03T03:00:00Z", 2]]},
        {"name": "Urea", "unit": "mg/dL", "imp": 2, "pts": [["2026-03-03T03:00:00Z", 2]]}]}"#,
    ) else {
        panic!("no object");
    };
    let records = Records::read(data, &mut Unread::default());
    let settings = Settings::resolve(&rows, None, Some(1), ctx.edition);
    let viewer = Viewer {
        user: 1,
        settings: &settings,
        zone: ctx.zone,
    };
    let charts = series::drawn(&records, &[], &viewer, &[], &ctx).unwrap();
    let said: Vec<&str> = charts
        .iter()
        .flat_map(|chart| &chart.points)
        .map(|p| &*p.source)
        .collect();
    assert_eq!(said, ["One", "One; Two"]);
}

#[test]
fn a_long_name_in_many_different_sources_is_refused() {
    // no two results are brought by the same imports (those past the third have no name to add)
    let drawn = |results| brought(1, results, 1 << 14, |n| vec![n + 4]).map(|s| s.len());
    assert_eq!(drawn(1000), Ok(1));
    assert_eq!(
        drawn(1400),
        Err(LogicError::TooMuch(records::Limit::Copies))
    );
}

#[test]
fn a_wall_clocks_time_is_the_instant_the_server_takes_it_for() {
    let zone = Zone::named("America/New_York").unwrap();
    let hour = 3_600_000;
    // 2 March 2026 00:00, as if UTC
    let march = 1_772_409_600_000;
    assert_eq!(
        series::from_wall(march + 8 * hour, &zone),
        march + 13 * hour
    );
    // 02:30 on the day that has none, and 01:30 on the day that has it twice
    let spring = march + 6 * 24 * hour + 2 * hour + hour / 2;
    assert_eq!(series::from_wall(spring, &zone), spring + 4 * hour);
    let autumn = march + 244 * 24 * hour + hour + hour / 2;
    assert_eq!(series::from_wall(autumn, &zone), autumn + 4 * hour);
}

/// Records of these series from one import of this name, drawn for a person who gave "ALT" this nickname and reads
/// labs in SI units
fn drawn_of(
    rows: &Rows,
    ctx: &Ctx<'_>,
    series: Vec<Value>,
    import: usize,
    nickname: usize,
) -> Result<usize, LogicError> {
    let name = text(&"n".repeat(import));
    let imported = object(vec![("label", text("Lab report")), ("name", name)]);
    let data = object(vec![
        ("imports", object(vec![("1", imported)])),
        ("labs", Value::Array(series)),
    ]);
    let Value::Object(data) = data else {
        return Ok(0);
    };
    let records = Records::read(data, &mut Unread::default());
    let mut rows = rows.clone();
    rows.settings.clear();
    let nicknames = object(vec![("ALT", text(&"k".repeat(nickname)))]);
    let units = object(vec![("lab", text("si"))]);
    for (id, (key, value)) in (0..).zip([("labNicknames", nicknames), ("units", units)]) {
        rows.settings.push(SettingRow {
            id,
            key: key.into(),
            profile_id: None,
            user_id: None,
            value: Some(value),
            sealed: None,
            changed: 0,
            changed_by: None,
        });
    }
    let settings = Settings::resolve(&rows, None, Some(1), ctx.edition);
    let viewer = Viewer {
        user: 1,
        settings: &settings,
        zone: ctx.zone,
    };
    series::drawn(&records, &[], &viewer, &[], ctx).map(|drawn| drawn.len())
}

/// A series of "ALT" with this many results at their own times, or as many in words
fn alt(unit: &str, results: usize, worded: usize, more: Vec<(&str, Value)>) -> Value {
    let at = |n: usize| text(&format!("2026-03-02T{:02}:{:02}:00Z", n / 60 % 24, n % 60));
    let number = |n: usize| Value::Int(Int::Small(i64::try_from(n).unwrap_or_default()));
    let points = (0..results).map(|n| Value::Array(vec![at(n), number(n)]));
    let words = (0..worded).map(|n| Value::Array(vec![at(n), text(&format!("seen {n}"))]));
    let mut fields = vec![
        ("name", text("ALT")),
        ("unit", text(unit)),
        ("imp", number(1)),
        ("pts", Value::Array(points.collect())),
        ("txt", Value::Array(words.collect())),
    ];
    fields.extend(more);
    object(fields)
}

#[test]
fn every_text_copied_for_each_result_or_series_is_counted() {
    let (rows, world) = person().unwrap();
    let ctx = world.ctx();
    let long = 1 << 16;
    let refused = Err(LogicError::TooMuch(records::Limit::Copies));
    let converted = |unit: &str, alias: usize, results: usize| {
        let conv = object(vec![(
            "si",
            Value::Array(vec![
                text("mmol/L"),
                Value::Float(0.05),
                Value::Int(Int::Small(0)),
            ]),
        )]);
        let mut more = vec![("conv", conv)];
        if alias > 0 {
            more.push(("unitAlias", text(&"a".repeat(alias))));
        }
        drawn_of(&rows, &ctx, vec![alt(unit, results, 0, more)], 1, 1)
    };
    // an import's name under a result in words
    let worded = |n| drawn_of(&rows, &ctx, vec![alt("U/L", 0, n, vec![])], long, 1);
    assert_eq!(worded(1100), Ok(1));
    // the words of the unit a result came in, and of the unit it was said to be
    let unit = format!("mg/dL{}", " ".repeat(long));
    assert_eq!(converted(&unit, 0, 900), Ok(1));
    assert_eq!(converted(&unit, 0, 1100), refused);
    assert_eq!(converted("mg/dL", long, 900), Ok(1));
    assert_eq!(converted("mg/dL", long, 1100), refused);
    // a nickname on each chart of its test
    let charts = |n: usize| {
        let series = (0..n)
            .map(|n| alt(&format!("u{n}"), 1, 0, vec![]))
            .collect();
        drawn_of(&rows, &ctx, series, 1, long)
    };
    assert_eq!(charts(900), Ok(900));
    assert_eq!(charts(1100), refused);
}

/// A rule may take a result's number away and leave what was printed
#[test]
fn a_number_given_only_as_printed_is_converted_as_printed() {
    let (mut rows, world) = person().unwrap();
    let ctx = world.ctx();
    let conv = r#"{"si": ["mmol/L", 0.055507449099669176, 0]}"#;
    let series = format!(
        r#"{{"name": "Glucose", "unit": "mg/dL", "conv": {conv},
        "pts": [["2026-03-02T08:00:00Z", 90, null, null, "", "90"]]}}"#
    );
    let Value::Object(data) = json(&format!(r#"{{"labs": [{series}]}}"#)) else {
        panic!("no object");
    };
    let mut records = Records::read(data, &mut Unread::default());
    for point in records.labs.iter_mut().flat_map(|s| &mut s.points) {
        point.value = None;
    }
    rows.settings.clear();
    rows.settings.push(SettingRow {
        id: 1,
        key: "units".into(),
        profile_id: None,
        user_id: None,
        value: Some(object(vec![("lab", text("si"))])),
        sealed: None,
        changed: 0,
        changed_by: None,
    });
    let settings = Settings::resolve(&rows, None, Some(1), ctx.edition);
    let viewer = Viewer {
        user: 1,
        settings: &settings,
        zone: ctx.zone,
    };
    let drawn = series::drawn(&records, &[], &viewer, &[], &ctx).unwrap();
    let said: Vec<&str> = drawn
        .iter()
        .flat_map(|chart| &chart.points)
        .map(|p| p.said.as_str())
        .collect();
    assert_eq!(said, ["5.00"]);
}

/// Records of these series drawn for a person who reads labs in SI units, with what each series was saved as
fn drawn_plain(series: &str, ids: &[Value]) -> Vec<Ready> {
    // nothing read draws no chart, which no case expects
    let Ok((mut rows, world)) = person() else {
        return Vec::new();
    };
    let ctx = world.ctx();
    let Value::Object(data) = json(&format!(r#"{{"labs": [{series}]}}"#)) else {
        return Vec::new();
    };
    let records = Records::read(data, &mut Unread::default());
    rows.settings.clear();
    rows.settings.push(SettingRow {
        id: 1,
        key: "units".into(),
        profile_id: None,
        user_id: None,
        value: Some(object(vec![("lab", text("si"))])),
        sealed: None,
        changed: 0,
        changed_by: None,
    });
    let settings = Settings::resolve(&rows, None, Some(1), ctx.edition);
    let viewer = Viewer {
        user: 1,
        settings: &settings,
        zone: ctx.zone,
    };
    series::drawn(&records, ids, &viewer, &[], &ctx).unwrap_or_default()
}

#[test]
fn a_series_is_not_joined_to_a_converted_unit_or_by_no_factor() {
    let one = |name: &str, unit: &str, more: &str| {
        format!(
            r#"{{"name": "{name}", "unit": "{unit}"{more},
            "pts": [["2026-03-02T08:00:00Z", 5, null, null, "", ""]]}}"#
        )
    };
    let units = |first: &str, second: &str| {
        let series = [one("ALT", "aa", first), one("ALT", "bb", second)].join(",");
        let drawn = drawn_plain(&series, &[]);
        drawn.into_iter().map(|c| c.unit).collect::<Vec<_>>()
    };
    let join = r#", "join": ["cc", 3]"#;
    let converted = r#", "conv": {"si": ["cc", 2, 0]}"#;
    assert_eq!(units(converted, join), ["cc", "bb"]);
    assert_eq!(units("", r#", "join": ["aa", 0]"#), ["aa", "bb"]);
    assert_eq!(units("", r#", "join": ["aa", 3]"#), ["aa"]);
}

#[test]
fn a_chart_takes_a_key_no_other_holds() {
    let series = |name: &str| format!(r#"{{"name": "{name}", "pts": [["2026-03-02", 5]]}}"#);
    let three = [series("ALT"), series("ALT"), series("AST")].join(",");
    let of = |test: &str| {
        let ident = vec![text(test), text(""), text("U/L"), text("fhir")];
        Value::Array(vec![Value::Array(ident)])
    };
    // the first chart is of two series, one of which was saved as the second chart's was
    for shared in ["a", "b", "c", "d", "e"] {
        let drawn = drawn_plain(&three, &[of(shared), of("one"), of(shared)]);
        let [joined, other] = drawn.as_slice() else {
            panic!("{} charts", drawn.len());
        };
        assert!(!other.keys.contains(&joined.key), "{shared}");
    }
    // one with no note of what it was saved as still has a key
    let bare = drawn_plain(&series("ALT"), &[]);
    assert!(!bare.is_empty() && bare.iter().all(|c| !c.key.is_empty()));
}

#[test]
fn settings_saved_under_a_name_now_joined_apply_to_its_chart() {
    let (_, world) = person().unwrap();
    let ctx = world.ctx();
    let mut rows = glucose();
    for (id, name) in [(2, "ALT (SGPT)"), (3, "ALT")] {
        let body = format!(r#"{{"name": "{name}", "unit": "U/L"}}"#);
        let point = r#"["2026-03-02T03:00:00Z", 30, null, null, "", "30", null]"#;
        series_row(&mut rows, id, &body, &[point]);
    }
    setting(&mut rows, 1, "labNicknames", r#"{"ALT (SGPT)": "Liver"}"#);
    let assembled = put_together(&mut rows, &ctx, Mode::Shown).unwrap().unwrap();
    let settings = Settings::resolve(&rows, None, Some(1), ctx.edition);
    let viewer = Viewer {
        user: 1,
        settings: &settings,
        zone: ctx.zone,
    };
    let drawn = series::ready(&assembled, &viewer, &[], &ctx).unwrap();
    let names: Vec<&str> = drawn.iter().map(|c| c.name.as_str()).collect();
    assert!(names.contains(&"Liver"), "{names:?}");
}
