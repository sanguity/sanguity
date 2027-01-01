//! Blood glucose, against what 0.4.2 gives (`python3 tools/pycompat_data.py watch_glucose`)

mod keyed_table;

use keyed_table::{Said, check, gave, list, text};
use pycompat::float_repr;
use pycompat::json::{self, Int, Style, Value};
use records::watch::glucose::{Kind, MGDL_PER_MMOL, Reading, hourly, summary, to_mgdl};

const TABLE: &str = include_str!("data/watch_glucose.tsv");

fn written(v: Vec<Value>) -> Said {
    let style = Style {
        ascii: false,
        sort_keys: false,
        compact: true,
    };
    gave(json::write(&Value::Array(v), style))
}

fn number(x: f64) -> Value {
    Value::Str(float_repr(x))
}

fn whole(v: &Value) -> Option<i64> {
    match v {
        Value::Int(Int::Small(n)) => Some(*n),
        _ => None,
    }
}

fn float(v: &Value) -> Option<f64> {
    match v {
        Value::Float(x) => Some(*x),
        _ => whole(v).map(|n| n as f64),
    }
}

fn reading(v: &Value) -> Option<Reading> {
    let [app, src, id, t, wall, value, kind] = list(v)? else {
        return None;
    };
    Some(Reading {
        app: text(app)?.to_owned(),
        src: text(src)?.to_owned(),
        id: text(id)?.to_owned(),
        t: whole(t)?,
        wall: text(wall)?.to_owned(),
        v: float(value)?,
        kind: match kind {
            Value::Null => None,
            other => Some(match text(other)? {
                "cgm" => Kind::Cgm,
                "meter" => Kind::Meter,
                _ => return None,
            }),
        },
    })
}

#[test]
fn glucose_units() {
    assert_eq!(to_mgdl(5.5, "mmol/L"), Some(5.5 * 18.0156));
    assert_eq!(to_mgdl(100.0, "mg/dL"), Some(100.0));
    assert_eq!(to_mgdl(f64::NAN, "mg/dL"), None);
    check(TABLE, "mmol", 1, |_| Some(Some(number(MGDL_PER_MMOL))));
    check(TABLE, "to_mgdl", 168, |args| {
        let got = to_mgdl(float(args.first()?)?, text(args.get(1)?)?);
        Some(Some(got.map_or(Value::Null, number)))
    });
}

#[test]
fn hours_match_python() {
    check(TABLE, "hourly", 40, |args| {
        let hours: Option<Vec<Vec<i64>>> = list(args.first()?)?
            .iter()
            .map(|h| list(h)?.iter().map(whole).collect())
            .collect();
        let out = hourly(&hours?);
        Some(written(
            out.into_iter().map(|n| Value::Int(Int::Small(n))).collect(),
        ))
    });
}

#[test]
fn summaries_match_python() {
    check(TABLE, "summary", 108, |args| {
        let rows: Option<Vec<Reading>> = list(args.first()?)?.iter().map(reading).collect();
        Some(written(summary(&rows?)))
    });
}

#[test]
fn no_readings_give_no_metrics_and_debug_shows_none() {
    assert!(summary(&[]).is_empty());
    let r = Reading {
        app: "hc".to_owned(),
        src: "sensor".to_owned(),
        id: "1".to_owned(),
        t: 0,
        wall: "2026-03-04T07:12".to_owned(),
        v: 100.0,
        kind: None,
    };
    assert_eq!(format!("{r:?}"), "Reading");
}
