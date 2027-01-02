//! Presets for conditions (server/presets.py): what "Start from a condition" offers a profile, and the conditions its
//! problem list names

#[cfg(test)]
use std::marker::PhantomData;

use pycompat::json::Value;

use crate::assemble::Assembled;
use crate::error::LogicError;
use crate::snapshot::ctx::{Ctx, Viewer};
use crate::snapshot::shelf::Presets;
#[cfg(test)]
use crate::{
    labs::names::LabNames,
    snapshot::records::{Records, Series},
};

#[cfg(test)]
/// A lab of the file's, by its code
pub(crate) struct Lab {
    pub name: String,
    /// Lower case
    pub spellings: Vec<String>,
    adult: bool,
}

/// The conditions the current problems name, each once with the first such problem's name, in the file's order
pub fn suggestions(
    _presets: &Presets,
    _problems: Option<&Value>,
) -> Result<Vec<Value>, LogicError> {
    Ok(Vec::new())
}

#[cfg(test)]
struct Charted<'a>(PhantomData<&'a Series>);

#[cfg(test)]
impl<'a> Charted<'a> {
    fn of(_records: &'a Records, _names: &LabNames) -> Charted<'a> {
        Charted(PhantomData)
    }

    /// The name of the profile's series for a lab
    fn matched(&self, _code: &str, _lab: &Lab) -> Option<&'a str> {
        None
    }
}

/// Each condition with its labs matched to the profile's own series, its readings taken at home, and the conditions its
/// problem list names. `records`: none where the profile has none.
pub fn offer(
    _records: Option<&Assembled>,
    _viewer: &Viewer<'_>,
    _ctx: &Ctx<'_>,
) -> Result<Value, LogicError> {
    Ok(Value::Null)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::snapshot::records::Point;

    fn series(name: &str, points: usize, fields: &[(&str, &str)]) -> Series {
        let point = Point {
            t: "2026-01-02".into(),
            value: Some(1.0),
            event: None,
            rest: Vec::new(),
        };
        Series {
            name: name.into(),
            unit: None,
            points: vec![point; points],
            rest: fields
                .iter()
                .map(|&(key, value)| (key.to_owned(), Value::Str(value.to_owned())))
                .collect(),
        }
    }

    /// The series matched for a lab of this name and spellings, by the code "2093-3"
    fn matched(labs: Vec<Series>, name: &str, spellings: &[&str]) -> Option<String> {
        let names = LabNames::read(
            r#"{"labs": {"Cholesterol, Total": {"loinc": "14647-2", "aliases": ["Chol"]}}}"#,
        );
        let records = Records {
            labs,
            ..Records::default()
        };
        let lab = Lab {
            name: name.to_owned(),
            spellings: spellings.iter().map(|&s| s.to_owned()).collect(),
            adult: false,
        };
        let charted = Charted::of(&records, &names.unwrap_or_default());
        charted.matched("2093-3", &lab).map(str::to_owned)
    }

    #[test]
    fn a_series_is_matched_by_code_name_or_spelling_the_one_with_most_results() {
        let found = |labs, name, spellings| matched(labs, name, spellings).unwrap_or_default();
        let coded = vec![series("a", 1, &[("loinc", " 2093-3 ")])];
        assert_eq!(found(coded, "none", &[]), "a");
        let keyed = vec![series("b", 1, &[("key", "loinc:2093-3|mg/dl")])];
        assert_eq!(found(keyed, "none", &[]), "b");
        let alias = vec![series("Chol", 1, &[])];
        assert_eq!(found(alias, "Cholesterol, Total", &[]), "Chol");
        // another code of the lab's than the one asked for
        let other = vec![series("zz", 1, &[("loinc", "14647-2")])];
        assert_eq!(found(other, "Cholesterol, Total", &[]), "zz");
        let spelled = vec![series("Foo", 1, &[])];
        assert_eq!(found(spelled, "none", &["foo"]), "Foo");
        // the most results; of equals the first in the records, however each was found
        let several = vec![
            series("one", 1, &[("loinc", "2093-3")]),
            series("Foo", 2, &[]),
            series("two", 2, &[("loinc", "2093-3")]),
        ];
        assert_eq!(found(several, "none", &["foo"]), "Foo");
        let same = vec![
            series("one", 1, &[("loinc", "2093-3")]),
            series("two", 2, &[("loinc", "2093-3")]),
        ];
        assert_eq!(found(same, "none", &[]), "two");
        // a watch's series and one with no result with a number are none
        let passed = vec![
            series("watch", 3, &[("loinc", "2093-3"), ("watch", "yes")]),
            series("empty", 0, &[("loinc", "2093-3")]),
        ];
        assert_eq!(found(passed, "none", &[]), "");
        // one in the panel of vital signs is a series like another
        let vital = vec![series(
            "pulse",
            1,
            &[("loinc", "2093-3"), ("panel", "Vitals")],
        )];
        assert_eq!(found(vital, "none", &[]), "pulse");
    }
}
