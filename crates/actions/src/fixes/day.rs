//! The days a result can be given

use pycompat::date::Date;
use pycompat::json::Value;
use records::error::Refusal;
use records::fixes::apply::shift::valid_day;
use store::rows::ProfileId;
use store::tx::Read;

use crate::call::Call;
use crate::desk::Desk;
use crate::done::ActionError;
use crate::meds::list::wrong;
use crate::settings;

/// No record is dated this day or before it
const TOO_EARLY: &str = "1900-01-01";
/// The day a time of 0 reads as, which says nothing
const NEVER: &str = "1970-01-01";

pub(super) fn refused(Refusal(words): Refusal) -> ActionError {
    wrong(words)
}

/// A day a result can be given: a real one after 1900 began, not before the person's birth date nor after today. Either
/// may be a day out, as the browser's zone may be another
pub fn check_day(
    d: &Desk,
    c: &Call<'_>,
    r: &Read<'_>,
    p: ProfileId,
    day: &str,
) -> Result<String, ActionError> {
    let day = valid_day(day).map_err(refused)?;
    let birth = settings::of_profile(d, r, p, &["person.birthDate"])?;
    let birth = match birth.first() {
        Some(Value::Str(birth)) => Date::parse(birth),
        _ => None,
    };
    if day == NEVER {
        return Ok(day);
    }
    if *day <= *TOO_EARLY {
        return Err(wrong("That date is before 1900."));
    }
    let beside = |date: Date, days: i64| Date::from_ordinal(date.ordinal() + days);
    let before = birth.and_then(|birth| beside(birth, -1));
    if before.is_some_and(|before| day < before.isoformat()) {
        return Err(wrong("That date is before the birth date."));
    }
    let after = beside(d.ctx(c).today, 1);
    if after.is_some_and(|after| day > after.isoformat()) {
        return Err(wrong("That date is after today."));
    }
    Ok(day)
}
