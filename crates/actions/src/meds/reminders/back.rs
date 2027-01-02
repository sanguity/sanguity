//! The schedule lines an own export brings back (`export._reminder` and the part of `export.restore` that puts them
//! back)

use std::collections::{HashMap, HashSet, VecDeque};

use pycompat::date::Date;
use pycompat::json::{Int, Object, Value, truthy};
use pycompat::text::{first, is_printable, strip};
use records::Edition;
use store::error::StoreError;
use store::rows::entries::med_reminders::{self, New};
use store::sealed::Kept;
use store::tx::Write;

use super::days::RESUMED_MAX;
use super::held::{self, said};
use super::line::{From, Given, line};
use super::{LeftOut, text};
use crate::call::Call;
use crate::desk::Desk;
use crate::done::ActionError;
use crate::imports::back::Back;
use crate::settings;

/// The most characters of a name an export's entry is said to be by
const BY_MAX: usize = 200;
/// 9999-01-01: a stamp before it is a day on the calendar in every time zone
const STAMP_END: i64 = 253_370_764_800;
/// The listings a line keeps of what the records said, and the characters of a strength
const TAKEN_MAX: usize = 20;
const STRENGTH_MAX: usize = 60;

/// Who an export says made an entry and last changed it, and when
pub(crate) struct Who {
    pub(crate) by: String,
    pub(crate) at: Option<i64>,
    pub(crate) changed: Option<i64>,
    pub(crate) changed_by: Option<String>,
}

pub(crate) fn brought_by(x: &Object) -> Who {
    let name = |key: &str| match x.get(key) {
        Some(Value::Str(name)) => Some(first(name, BY_MAX).to_owned()),
        _ => None,
    };
    let stamp = |key: &str| match x.get(key) {
        Some(Value::Int(Int::Small(at))) if (0..STAMP_END).contains(at) => Some(*at),
        _ => None,
    };
    Who {
        by: name("by").unwrap_or_default(),
        at: stamp("at"),
        changed: stamp("changed"),
        changed_by: name("changed_by").filter(|name| !name.is_empty()),
    }
}

/// A text of at most `most` characters that says something
fn worded<'a>(value: Option<&'a Value>, most: usize, what: &str) -> Result<&'a str, String> {
    match value {
        Some(Value::Str(s)) if !strip(s).is_empty() && s.chars().count() <= most => Ok(s),
        _ => Err(format!(
            "its {what} isn't text of at most {most} characters"
        )),
    }
}

/// Whether `value` is written as a day in plain digits
fn day(value: &Value) -> Option<&str> {
    let Value::Str(day) = value else { return None };
    let shaped = day.len() == 10
        && day.bytes().enumerate().all(|(i, b)| match i {
            4 | 7 => b == b'-',
            _ => b.is_ascii_digit(),
        });
    shaped.then_some(day)
}

/// When a line that had ended was turned on again
fn resumed(value: &Value) -> bool {
    let real = |v: &Value| day(v).and_then(Date::parse).is_some();
    let pair = |v: &Value| match v {
        Value::Array(pair) => match pair.as_slice() {
            [a, b] => real(a) && (*b == Value::Null || real(b)),
            _ => false,
        },
        _ => false,
    };
    matches!(value, Value::Array(times) if times.len() <= RESUMED_MAX && times.iter().all(pair))
}

/// What the records said when a line was last set or turned on. Its days are only compared as text, so one a record
/// gives that isn't on the calendar is kept
fn answered(value: &Value) -> bool {
    let may = |v: Option<&Value>| v.is_some_and(|v| *v == Value::Null || day(v).is_some());
    let taken = |v: &Value| match v {
        Value::Object(t) => {
            t.len() == 3
                && may(t.get("stopped"))
                && may(t.get("end"))
                && matches!(t.get("strength"), Some(Value::Str(s))
                    if s.chars().count() <= STRENGTH_MAX && s.chars().all(is_printable))
        }
        _ => false,
    };
    let Value::Object(known) = value else {
        return false;
    };
    known.len() == 2
        && known.get("latest").is_some_and(|v| day(v).is_some())
        && matches!(known.get("taken"), Some(Value::Array(all))
            if all.len() <= TAKEN_MAX && all.iter().all(taken))
}

/// A line of an export as it is kept here, or why it can't be loaded; one from before lines had amounts too
pub(crate) fn from_export(d: &Desk, c: &Call<'_>, x: &Value) -> Result<Object, String> {
    let Value::Object(x) = x else {
        return Err("it isn't an object".to_owned());
    };
    let of = |key: &str| x.get(key).unwrap_or(&Value::Null);
    let given = Given {
        times: of("times"),
        amounts: of("amounts"),
        days: of("days"),
        from: of("from"),
        until: of("until"),
        asneeded: truthy(of("asneeded")),
        dose: of("dose"),
    };
    let from = From {
        export: true,
        phone: d.edition == Edition::Phone,
    };
    let line = line(&given, from).map_err(|why| format!("its schedule can't be kept: {why}"))?;
    let tz = match truthy(of("tz")) {
        true => worded(x.get("tz"), 64, "time zone")?,
        false => "",
    };
    settings::check("dates.timeZone", &text(tz), &d.ctx(c), &d.given())
        .map_err(|said| said.words.into_owned())?;
    let med = worded(x.get("med"), 300, "medication")?;
    let name = match truthy(of("name")) {
        true => x.get("name"),
        false => x.get("med"),
    };
    let name = worded(name, 300, "medication's name")?;
    let mut out = Object::new();
    out.insert("med", text(med));
    out.insert("name", text(name));
    for (key, value) in &line {
        out.insert(key.as_str().to_owned(), value.clone());
    }
    out.insert("tz", text(tz));
    match of("resumed") {
        Value::Null => {}
        times if !resumed(times) => {
            return Err("when it was turned on again can't be read".to_owned());
        }
        Value::Array(none) if none.is_empty() => {}
        times => {
            out.insert("resumed", times.clone());
        }
    }
    match of("answered") {
        Value::Null => {}
        known if !answered(known) => {
            return Err("what it was turned on for can't be read".to_owned());
        }
        known => {
            out.insert("answered", known.clone());
        }
    }
    Ok(out)
}

/// Puts an export's lines back, in the loading's transaction: `got` is each as the export has it, with what
/// [`from_export`] made of it, its medication's key as it is now. One made by the same person at the same moment is
/// here already, as the profile has it. Gives the lines here that can't be read
pub(crate) fn load_back(
    b: &mut Back<'_>,
    w: &Write<'_>,
    got: &[(Value, Object)],
) -> Result<Vec<LeftOut>, ActionError> {
    let mut made: HashMap<(i64, String), VecDeque<i64>> = HashMap::new();
    for row in med_reminders::of_profile(w, b.p)? {
        let row = match row {
            Ok(row) => row.entry,
            Err(StoreError::Body { .. }) => continue, // weakened: `lines` names it, and it is left as it is
            Err(error) => return Err(error.into()),
        };
        let key = (row.made.at, row.made.name);
        made.entry(key).or_default().push_back(row.id);
    }
    // a line changed keeps its earlier days as one more of its medication, made when it was: here with it
    let (here, left_out) = held::lines(b.d, w, b.p)?;
    let here: HashSet<(i64, &str, &str)> = here
        .iter()
        .map(|x| {
            let (at, by) = &x.made;
            (*at, by.as_str(), said(&x.body, "med").unwrap_or_default())
        })
        .collect();
    for (x, body) in got {
        let Value::Object(x) = x else { continue };
        let of = brought_by(x);
        let med = said(body, "med").unwrap_or_default();
        let there = of.at.is_some_and(|at| {
            let same = made.get_mut(&(at, of.by.clone()));
            same.and_then(VecDeque::pop_front).is_some() || here.contains(&(at, &of.by, med))
        });
        if there {
            b.counts.add("here", 1);
            continue;
        }
        // one turned off in an export from before lines were paused is a paused one
        let off = x.get("on") == Some(&Value::Bool(false));
        let old = off && !x.contains_key("paused");
        let paused = old || x.get("paused") == Some(&Value::Bool(true));
        let now = b.c.seconds();
        let new = New {
            id: None,
            body: &Kept(Value::Object(body.clone())),
            remind: i64::from(!off || old),
            created_by: None,
            created_name: &of.by,
            created: of.at.filter(|at| *at != 0).unwrap_or(now),
            changed_by: None,
            changed_name: of.changed_by.as_deref(),
            changed: of.changed,
            paused: i64::from(paused),
        };
        med_reminders::insert(w, b.p, &new)?;
        b.counts.add("reminders", 1);
    }
    Ok(left_out)
}
