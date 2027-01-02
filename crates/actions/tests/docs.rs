//! The documents' catalogue, tags, links and saved views, on what 0.4.2 recorded, against what its `doccat.py` makes of
//! drawn entries, and beside it

mod common;

use std::collections::HashSet;

use pycompat::json::{Object, Options, Style, Value};
use records::docs::change;

use common::Made;

const CHANGES: &str = include_str!("data/documents_changes.tsv");

fn json(said: &str) -> Made<Value> {
    let options = Options {
        max_depth: 32,
        keep_decimals: false,
    };
    let read = pycompat::json::read(said, &options).map_err(|e| format!("{said}: {e:?}"))?;
    Ok(read.value)
}

fn written(value: &Value) -> String {
    let style = Style {
        ascii: true,
        sort_keys: false,
        compact: true,
    };
    pycompat::json::write(value, style)
}

// ------------------------------------------------------------ what 0.4.2 does

/// The table's lines of this name: what each was asked with, and what 0.4.2 said
fn table(name: &str) -> Made<Vec<(Vec<Value>, Value)>> {
    let lines = CHANGES.lines().map(|line| line.split('\t').collect());
    let lines = lines.filter(|line: &Vec<&str>| line.first() == Some(&name));
    let read = lines.map(|line| {
        let [_, asked, said] = line.as_slice() else {
            return Err("a line of three".into());
        };
        match json(asked)? {
            Value::Array(asked) => Ok((asked, json(said)?)),
            _ => Err("a list".into()),
        }
    });
    let read: Made<Vec<_>> = read.collect();
    read.and_then(|read| match read.len() {
        0..50 => Err(format!("{name}: {} lines", read.len()).into()),
        _ => Ok(read),
    })
}

fn map(value: Option<&Value>) -> Made<&Object> {
    match value {
        Some(Value::Object(map)) => Ok(map),
        _ => Err("an object".into()),
    }
}

fn ids(value: Option<&Value>) -> Made<Vec<i64>> {
    let Some(Value::Array(ids)) = value else {
        return Ok(Vec::new());
    };
    ids.iter().map(|id| Ok(written(id).parse()?)).collect()
}

#[test]
fn an_entry_is_changed_and_undone_as_0_4_2_does() -> Made<()> {
    for (asked, said) in table("change")? {
        let known: HashSet<i64> = ids(asked.get(2))?.into_iter().collect();
        let (was, sent) = (map(asked.first())?, map(asked.get(1))?);
        let ours = match change::changed(was, sent.clone(), &known) {
            Ok(body) => written(&Value::Object(body)),
            Err(records::LogicError::Refused(words)) => format!(r#"["no",{:?}]"#, words.0),
            Err(other) => return Err(other.into()),
        };
        assert_eq!(ours, written(&said), "{}", written(&Value::Array(asked)));
    }
    for (asked, said) in table("bulk")? {
        let known: HashSet<i64> = ids(asked.get(2))?.into_iter().collect();
        let (was, sent) = (map(asked.first())?, map(asked.get(1))?);
        let fields = sent
            .iter()
            .filter(|(key, _)| ["kind", "from"].contains(&key.as_str()));
        let many = change::Many {
            said: fields
                .map(|(k, v)| (k.as_str().to_owned(), v.clone()))
                .collect(),
            add: change::known_tags(sent.get("add_tags"), &known)?,
            drop: change::known_tags(sent.get("remove_tags"), &known)?,
        };
        let now = many.changed(was, &known)?;
        let undo = change::undo_of(1, was, &now).into_iter().collect();
        let ours = Value::Array(vec![Value::Object(now), Value::Array(undo)]);
        assert_eq!(
            written(&ours),
            written(&said),
            "{}",
            written(&Value::Array(asked))
        );
    }
    for (asked, said) in table("undone")? {
        let known: HashSet<i64> = ids(asked.get(2))?.into_iter().collect();
        let ours = change::undone(map(asked.first())?, map(asked.get(1))?, &known);
        let ours = ours.map_or(Value::Null, Value::Object);
        assert_eq!(
            written(&ours),
            written(&said),
            "{}",
            written(&Value::Array(asked))
        );
    }
    Ok(())
}
