//! Lab results typed a row each: every row read by the spreadsheet importer's own row reader, so a typed result is
//! the same as that result in a spreadsheet

use std::fmt;

use pycompat::date::Date;
use pycompat::json::{Object, Value};
use pycompat::repr::repr;
use pycompat::text::{first, join_words, lower, strip};

use super::fields::display;
use super::{count, text, texts};
use crate::labs::dates::{date_order, guessed_date};
use crate::labs::names::LabNames;
use crate::labs::number::{Comparator, DecimalComma, Number, value_of};
use crate::labs::ranges::flag_known;
use crate::labs::row::{LabResult, RowIn, SkipWhy, read_row};

/// One typed row, read
#[derive(Clone, PartialEq)]
pub struct Row {
    /// Its place among those sent, from 1
    pub n: usize,
    /// The result; none where the row can't be read
    pub result: Option<LabResult>,
    pub problems: Vec<String>,
    pub notes: Vec<String>,
}

/// The number alone
impl fmt::Debug for Row {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("Row")
            .field("n", &self.n)
            .finish_non_exhaustive()
    }
}

impl Row {
    /// The result of a row that reads
    pub fn good(&self) -> Option<&LabResult> {
        self.result.as_ref().filter(|_| self.problems.is_empty())
    }

    /// The row as the page's check line says it. `matched`: the series its test was matched to before. `duplicate`:
    /// its result is in the profile already. `copy`: what it brings where it is kept with its row.
    pub fn describe(
        &self,
        names: &LabNames,
        matched: Option<&str>,
        duplicate: bool,
        copy: Option<&str>,
    ) -> Value {
        let mut out = Object::from([
            ("row", count(self.n)),
            ("ok", Value::Bool(self.problems.is_empty())),
            ("problems", texts(&self.problems)),
            ("notes", texts(&self.notes)),
            ("duplicate", Value::Bool(duplicate)),
            ("copy", copy.map_or(Value::Null, text)),
        ]);
        let Some(r) = &self.result else {
            return Value::Object(out);
        };
        let listed = names.canonical(&r.test, &r.loinc).filter(|c| !c.is_empty());
        let named = matched.filter(|m| !m.is_empty()).or(listed);
        let number = |x: Option<Number>| x.map_or(Value::Null, value_of);
        let bound = match r.cmp {
            Comparator::None => "",
            Comparator::Below => "<",
            Comparator::AtMost => "<=",
            Comparator::Above => ">",
            Comparator::AtLeast => ">=",
        };
        let written = if r.x.is_none() {
            text(&r.reported)
        } else {
            Value::Null
        };
        for (key, value) in [
            ("date", text(display(&r.t))),
            ("name", text(named.unwrap_or(&r.test))),
            ("value", number(r.x)),
            ("cmp", text(bound)),
            ("text", written),
            ("unit", text(&r.unit)),
            ("low", number(r.lo)),
            ("high", number(r.hi)),
            ("edge", text(r.edge.sign())),
            ("flag", text(&r.flag)),
        ] {
            out.insert(key, value);
        }
        Value::Object(out)
    }
}

/// The rows of `rows` that say something, each an object of text cells, numbered by its place as sent, on the day
/// `today`. A date after it is refused, and so is a row that repeats an earlier one. `names` is the list as it is,
/// without [`LabNames::as_reported`]: a row's value is read before any name is kept as typed.
pub fn read_rows(rows: &[Value], names: &LabNames, today: Date) -> Vec<Row> {
    const FIELDS: [&str; 10] = [
        "date", "time", "test", "value", "unit", "range", "low", "high", "flag", "lab",
    ];
    let cells: Vec<[String; 10]> = rows
        .iter()
        .map(|row| {
            FIELDS.map(|f| match row {
                Value::Object(row) => match row.get(f) {
                    Some(Value::Str(said)) => join_words(said),
                    _ => String::new(),
                },
                _ => String::new(),
            })
        })
        .collect();
    let (order, guessed) = date_order(cells.iter().map(|c| c[0].as_str()));
    // a day's slack for a time zone ahead
    let next = Date::from_ordinal(today.ordinal() + 1).map(|day| day.isoformat());
    let mut seen: Vec<((String, String, String, String), usize)> = Vec::new();
    let mut out = Vec::new();
    for (n, cells) in (1..).zip(&cells) {
        if cells.iter().all(String::is_empty) {
            continue;
        }
        let [date, time, test, value, unit, range, low, high, flag, lab] = cells;
        let mut row = Row {
            n,
            result: None,
            problems: Vec::new(),
            notes: Vec::new(),
        };
        if guessed_date(date, &guessed) {
            row.problems.push(format!(
                "has a date, {date}, that could be day/month or month/day: write it as YYYY-MM-DD"
            ));
            out.push(row);
            continue;
        }
        let cells = RowIn {
            date,
            time,
            test,
            value,
            unit,
            range,
            low,
            high,
            flag,
            lab,
            panel: "",
            loinc: "",
        };
        let r = match read_row(&cells, DecimalComma::No, &order, true, names) {
            Ok(r) => r,
            Err(skipped) => {
                let why = match skipped.why {
                    SkipWhy::NoTest => "needs a test name".to_owned(),
                    SkipWhy::NoDate => "needs a date".to_owned(),
                    SkipWhy::DateUnread => format!("has a date that couldn't be read ({date})"),
                    SkipWhy::NoValue => "needs a value".to_owned(),
                };
                row.problems.push(why);
                out.push(row);
                continue;
            }
        };
        if next.as_deref().is_some_and(|next| first(&r.t, 10) > next) {
            row.problems
                .push(format!("has a date after today ({date})"));
        }
        let ident = (
            r.t.clone(),
            lower(&join_words(&r.test)),
            strip(&r.reported).to_owned(),
            strip(&r.unit).to_owned(),
        );
        match seen.iter().find(|(held, _)| *held == ident) {
            Some((_, before)) => row.problems.push(format!("repeats row {before}")),
            None => seen.push((ident, n)),
        }
        if r.x.is_none() {
            row.notes
                .push("not a number: kept as a text result, not charted".to_owned());
        }
        let ranged = [range, low, high].iter().any(|c| !c.is_empty());
        if ranged && r.lo.is_none() && r.hi.is_none() {
            row.notes
                .push("the range couldn't be read, so it isn't used for the flag".to_owned());
        }
        if !flag_known(flag) {
            let flag = repr(flag);
            row.notes.push(format!(
                "flag {flag} isn't one that's read, so the range alone flags it"
            ));
        }
        row.result = Some(r);
        out.push(row);
    }
    out
}
