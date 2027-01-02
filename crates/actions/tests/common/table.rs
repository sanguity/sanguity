//! What the tables of `tools/pycompat_tables` that hold JSON are read with

use std::collections::BTreeMap;

use pycompat::date::Date;
use pycompat::json::{self, Int, Object, Options, Style, Value};

use super::Made;

pub fn json(said: &str) -> Made<Value> {
    let options = Options {
        max_depth: 16,
        keep_decimals: false,
    };
    let read = json::read(said, &options).map_err(|e| format!("{said}: {e:?}"))?;
    Ok(read.value)
}

pub fn written(value: &Value) -> String {
    let style = Style {
        ascii: true,
        sort_keys: false,
        compact: true,
    };
    json::write(value, style)
}

pub fn object(value: &Value) -> Made<&Object> {
    match value {
        Value::Object(map) => Ok(map),
        _ => Err("an object".into()),
    }
}

pub fn array(value: &Value) -> Made<&[Value]> {
    match value {
        Value::Array(items) => Ok(items),
        _ => Err("a list".into()),
    }
}

pub fn string(value: Option<&Value>) -> Option<String> {
    match value {
        Some(Value::Str(said)) => Some(said.clone()),
        _ => None,
    }
}

pub fn int(value: Option<&Value>) -> Made<i64> {
    match value {
        Some(Value::Int(Int::Small(n))) => Ok(*n),
        _ => Err("a number".into()),
    }
}

pub fn day(value: &Value) -> Made<Date> {
    let day = string(Some(value)).and_then(|day| Date::parse(&day));
    Ok(day.ok_or("a day")?)
}

/// What a line of this name and these arguments comes to here
pub type Came = fn(&str, &[Value]) -> Made<String>;

/// Each line of a table, its name, its arguments and what came of them, asked of `came`: the lines that differ, and how
/// many there were of each name
pub fn held(table: &str, came: Came) -> Made<BTreeMap<String, usize>> {
    let (mut asked, mut wrong) = (BTreeMap::new(), Vec::new());
    for line in table.lines() {
        let mut parts = line.splitn(3, '\t');
        let (Some(name), Some(args), Some(said)) = (parts.next(), parts.next(), parts.next())
        else {
            return Err(line.into());
        };
        *asked.entry(name.to_owned()).or_insert(0) += 1;
        let came = came(name, array(&json(args)?)?)?;
        if came != written(&json(said)?) {
            wrong.push(format!("{name} {args}: {said}, here {came}"));
        }
    }
    match wrong.is_empty() {
        true => Ok(asked),
        false => Err(format!("{} differ\n{}", wrong.len(), wrong.join("\n")).into()),
    }
}
