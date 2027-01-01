//! The result rows of the lab events, and which of them shows a result: each in its lab event's import and day, or
//! those of the one merged into it that it came in, found by its value and then its name, or its unit

use super::Measure;
use crate::labs::names::LabNames;

/// A row of the drawer: its event's id and its index there
pub(crate) type Place = (i64, usize);

/// A row's value, as printed or as a number
#[derive(Clone, PartialEq, Eq, Hash)]
enum Said {
    Text(String),
    Number(Measure),
}

#[derive(Default)]
struct Day<'a> {
    rows: Vec<(Place, &'a [pycompat::json::Value])>,
}

enum By {
    Name(String),
    Unit(Option<&'static str>, String),
}

impl Day<'_> {
    /// How many places of rows the lookups keep
    #[cfg(test)]
    fn kept(&self) -> usize {
        0
    }

    fn of(&mut self, _wanted: Vec<(Said, By)>, _names: &LabNames) {}
}

#[cfg(test)]
mod tests {
    use std::borrow::Cow;

    use pycompat::json::{Value, py_str};

    use super::{By, Day, Said};
    use crate::keys::names::unit_for;
    use crate::labs::names::LabNames;
    use crate::labs::same::Held;

    #[test]
    fn what_is_kept_grows_with_the_rows_not_with_the_ways_a_value_is_printed() {
        // one value, printed 3,000 ways under one name
        let text = |said: String| Value::Str(said);
        let printed: Vec<Vec<Value>> = (0..3000)
            .map(|at| {
                let value = format!("{}1.{}", "0".repeat(at / 50), "0".repeat(at % 50 + 1));
                vec![text("Made Up".to_owned()), text(value), text(String::new())]
            })
            .collect();
        let mut day = Day {
            rows: printed
                .iter()
                .enumerate()
                .map(|(at, row)| ((1, at), row.as_slice()))
                .collect(),
            ..Day::default()
        };
        let names = LabNames::built_in();
        for row in &printed {
            let Some(shown) = row.get(1) else { continue };
            let held = Held {
                t: "".into(),
                number: Cow::Borrowed(&Value::Null),
                shown,
            };
            let mut wanted = vec![(Said::Text(py_str(shown)), By::Name("made up".to_owned()))];
            if let Some(value) = held.value() {
                wanted.push((Said::Number(value.clone()), By::Name("made up".to_owned())));
                wanted.push((Said::Number(value), By::Unit(None, unit_for("", ""))));
            }
            day.of(wanted, &names);
        }
        // the index by name holds each row, and no lookup adds to what the indexes hold
        let rows = printed.len();
        assert!((rows..=4 * rows).contains(&day.kept()), "{}", day.kept());
    }
}
