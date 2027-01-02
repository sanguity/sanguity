//! What a medication's supply settings may hold, and the words one is refused in (`med_supply.clean`)

use pycompat::date::Date;
use pycompat::json::{Int, Object, Value, truthy};
use pycompat::number::round_to;
use pycompat::text::{join_words, strip};

use crate::meds::reminders::{
    AMOUNT_MAX, KEPT, UNIT_MAX, WITHIN, float, is_day, may_be_typed, over,
};

const TEXT_MAX: usize = 300;
const DAYS_MOST: f64 = 400.0;
const LEAD_MOST: f64 = 60.0;
/// The counts kept of a medication
pub(crate) const COUNTS_MOST: usize = 20;

const MED: &str = "Say which medication it is, in at most 300 characters.";
const NAME: &str = "Give the medication's name in at most 300 characters.";
const USUAL_DAYS: &str = "Give the usual days' supply as a whole number from 1 to 400.";
const USUAL_QTY: &str = "Give the usual quantity as a number above 0, at most 100,000.";
const UNIT: &str = "Give the unit in words, at most 40 characters: tablets, ml.";
const LEAD: &str = "Give the days before a supply ends as a whole number from 1 to 60.";
const AMOUNT: &str = "Give the amount left as a number from 0 to 100,000.";

/// Whose settings are checked
#[derive(Clone, Copy)]
pub(crate) struct Of {
    /// The day no count may be after; none for counts kept already, and an export's
    pub(crate) today: Option<Date>,
    /// An export's: any real day, as it was typed before days were held to some years
    pub(crate) export: bool,
    pub(crate) phone: bool,
}

/// A direction control, which would show a text other than as typed (`bidi.CONTROLS`)
fn control(c: char) -> bool {
    matches!(c, '\u{61c}' | '\u{200e}' | '\u{200f}' | '\u{202a}'..='\u{202e}' | '\u{2066}'..='\u{2069}')
}

/// A text as it is shown: without direction controls, its spaces one
fn shown(text: &str) -> String {
    let text: String = text.chars().filter(|&c| !control(c)).collect();
    join_words(&text)
}

fn whole(value: Option<&Value>, most: f64, say: &'static str) -> Result<Value, String> {
    let Some(value) = value.filter(|v| **v != Value::Null) else {
        return Ok(Value::Null);
    };
    let n = float(value).filter(|n| n.fract() == 0.0 && (1.0..=most).contains(n));
    let n = n.and_then(|n| format!("{n:.0}").parse().ok()); // weakened: none is refused just below
    n.map(|n| Value::Int(Int::Small(n)))
        .ok_or_else(|| say.to_owned())
}

/// An amount above 0, or 0 where `zero` says so, rounded to 4 decimals; on a phone one with more than it keeps is
/// refused, never rounded
fn amount(value: Option<&Value>, say: &str, zero: bool, of: Of) -> Result<Value, String> {
    let n = value.and_then(float);
    let n = n.filter(|n| *n <= AMOUNT_MAX && (*n > 0.0 || zero && *n == 0.0));
    let n = n.ok_or_else(|| say.to_owned())?;
    if over(n, of.phone) {
        return Err(format!(
            "An amount has more decimals than are kept ({KEPT})."
        ));
    }
    let kept = round_to(n, if of.phone { KEPT } else { 4 });
    if !zero && kept <= 0.0 {
        return Err(say.to_owned());
    }
    Ok(Value::Float(kept))
}

fn unit(value: Option<&Value>) -> Result<Value, String> {
    let unit = match value {
        Some(Value::Str(unit)) => shown(unit),
        _ => String::new(),
    };
    if unit.is_empty() || unit.chars().count() > UNIT_MAX {
        return Err(UNIT.to_owned());
    }
    Ok(Value::Str(unit))
}

fn day(value: Option<&Value>, of: Of) -> Result<String, String> {
    let text = match value {
        Some(Value::Str(text)) if is_day(text) => text,
        _ => return Err("Give a count's day as YYYY-MM-DD.".to_owned()),
    };
    let day = Date::parse(text).ok_or("That count's day doesn't exist.")?;
    if !of.export && !may_be_typed(day) {
        return Err(format!("Give a count's day {WITHIN}."));
    }
    if of
        .today
        .is_some_and(|today| day.ordinal() > today.ordinal())
    {
        return Err("A count's day can't be after today.".to_owned());
    }
    Ok(day.isoformat())
}

fn count(value: &Value, of: Of) -> Result<(String, Value), String> {
    let Value::Object(count) = value else {
        return Err("Give each count as its day, the amount left and its unit.".to_owned());
    };
    let day = day(count.get("day"), of)?;
    let mut out = Object::new();
    out.insert("day", Value::Str(day.clone()));
    out.insert("amount", amount(count.get("amount"), AMOUNT, true, of)?);
    out.insert("unit", unit(count.get("unit"))?);
    Ok((day, Value::Object(out)))
}

/// The settings to keep of what is given, whose every other key is left out, or the words they are refused in
pub(crate) fn clean(given: &Value, of: Of) -> Result<Object, String> {
    let Value::Object(given) = given else {
        return Err("it isn't an object".to_owned());
    };
    let med = match given.get("med") {
        Some(Value::Str(med)) if !strip(med).is_empty() && med.chars().count() <= TEXT_MAX => med,
        _ => return Err(MED.to_owned()),
    };
    let name = match given.get("name") {
        None | Some(Value::Null) => String::new(),
        Some(Value::Str(name)) => shown(name),
        Some(_) => return Err(NAME.to_owned()),
    };
    // none given: the key, as it is shown
    let name = [name, shown(med), med.clone()];
    let name = name.into_iter().find(|name| !name.is_empty());
    let name = name.unwrap_or_default();
    if name.chars().count() > TEXT_MAX {
        return Err(NAME.to_owned());
    }
    let usual_qty = match given.get("usual_qty") {
        None | Some(Value::Null) => Value::Null,
        Some(Value::Object(qty)) => {
            let mut out = Object::new();
            out.insert("amount", amount(qty.get("amount"), USUAL_QTY, false, of)?);
            out.insert("unit", unit(qty.get("unit"))?);
            Value::Object(out)
        }
        Some(_) => return Err(USUAL_QTY.to_owned()),
    };
    let counts = match given.get("counts") {
        None | Some(Value::Null) => &[][..],
        Some(Value::Array(counts)) => counts,
        Some(_) => return Err("Give the counts as a list.".to_owned()),
    };
    let counts = counts.iter().map(|c| count(c, of));
    let mut counts = counts.collect::<Result<Vec<_>, _>>()?;
    counts.sort_by(|(a, _), (b, _)| a.cmp(b));
    let over = counts.len().saturating_sub(COUNTS_MOST);
    let counts = counts.into_iter().skip(over).map(|(_, count)| count);
    let yes = |key: &str| Value::Bool(given.get(key) == Some(&Value::Bool(true)));
    let usual_days = whole(given.get("usual_days"), DAYS_MOST, USUAL_DAYS)?;
    let mut out = Object::new();
    out.insert("med", Value::Str(med.clone()));
    out.insert("name", Value::Str(name));
    out.insert("usual_days", usual_days);
    out.insert("usual_qty", usual_qty);
    out.insert("counts", Value::Array(counts.collect()));
    out.insert("lead", whole(given.get("lead"), LEAD_MOST, LEAD)?);
    out.insert("remind", yes("remind"));
    out.insert("off", yes("off"));
    Ok(out)
}

/// Each part of a medication's own numbers that `now` has otherwise than `was`, by the word the activity line says
pub(crate) fn changes(was: Option<&Object>, now: &Object) -> Vec<&'static str> {
    let of = |map: Option<&Object>, key: &str| {
        let held = map.and_then(|map| map.get(key));
        held.cloned().unwrap_or(Value::Null)
    };
    let moved = |key: &str| !crate::settings::same(&of(was, key), &of(Some(now), key));
    let yes = |map: Option<&Object>, key: &str| truthy(&of(map, key));
    let mut out = Vec::new();
    if moved("usual_days") || moved("usual_qty") {
        out.push("usual");
    }
    if moved("lead") {
        out.push("lead");
    }
    for (key, on, off) in [
        ("remind", "remind.on", "remind.off"),
        ("off", "uncounted", "counted"),
    ] {
        let now = yes(Some(now), key);
        if yes(was, key) != now {
            out.push(if now { on } else { off });
        }
    }
    out
}
