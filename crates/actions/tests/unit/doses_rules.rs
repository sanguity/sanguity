//! What a dose is checked against, as 0.4.2 does each

use pycompat::json::Value;
use records::Edition;

use super::super::Sent;
use super::{Against, checked, from_export, zone_of};
use crate::common::Made;
use crate::common::table::{array, day, held, object, string, written};

const TABLE: &str = include_str!("../data/meds_doses.tsv");

/// The names of the profile's medications, by key, as the table's maker has them
fn name_of(key: &str) -> Option<String> {
    match key {
        "examplol" => Some("Examplol 10 mg".to_owned()),
        "fictivam" => Some(String::new()),
        "placebrin" => Some(format!("Placebrin {}", "x".repeat(300))),
        _ => None,
    }
}

fn edition(phone: &Value) -> Edition {
    match phone {
        Value::Bool(true) => Edition::Phone,
        _ => Edition::Server,
    }
}

fn sent(value: &Value) -> Made<Sent> {
    let map = object(value)?;
    let said = |key: &str| string(map.get(key));
    Ok(Sent {
        med: said("med").unwrap_or_default(),
        t: said("t").unwrap_or_default(),
        status: said("status").unwrap_or_default(),
        note: said("note"),
        slot: said("slot"),
        amount: match map.get("amount") {
            Some(Value::Float(n)) => Some(*n),
            _ => None,
        },
        unit: said("unit"),
        asneeded: map.get("asneeded") == Some(&Value::Bool(true)),
        ..Sent::default()
    })
}

fn text(said: String) -> String {
    written(&Value::Str(said))
}

/// What one line of the table comes to here
fn came(name: &str, args: &[Value]) -> Made<String> {
    Ok(match (name, args) {
        ("check", [phone, keep, last, dose]) => {
            let keep = string(Some(keep));
            let of = Against {
                name: &name_of,
                keep: keep.as_deref(),
                last: day(last)?,
                edition: edition(phone),
            };
            match checked(&sent(dose)?, &of) {
                Ok(body) => written(&Value::Object(body)),
                Err(words) => text(words.into_owned()),
            }
        }
        ("export", [phone, dose]) => match from_export(dose, edition(phone)) {
            Ok(brought) => written(&Value::Object(brought.body)),
            Err(words) => text(words),
        },
        ("zone", [lines, dose, own]) => {
            let own = string(Some(own)).unwrap_or_default();
            text(zone_of(array(lines)?, &sent(dose)?, &own))
        }
        _ => return Err(format!("no such line: {name}").into()),
    })
}

#[test]
fn each_dose_as_0_4_2_has_it() -> Made<()> {
    // the lines held against a clock are another test's
    let lines = TABLE.lines().filter(|line| !line.starts_with("until\t"));
    let asked = held(&lines.collect::<Vec<_>>().join("\n"), came)?;
    assert_eq!(asked.len(), 3);
    assert!(asked.values().all(|n| *n >= 60), "{asked:?}");
    Ok(())
}
