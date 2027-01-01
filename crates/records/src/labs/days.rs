//! Days as a file writes them

use crate::import::Warning;

/// The note on the dates a file gives that aren't on the calendar, None where there are none
pub fn impossible_said(seen: &[String]) -> Option<Warning> {
    let like = seen.iter().min()?;
    let n = seen.len();
    let (s, dont, it, they) = if n == 1 {
        ("", "doesn", "it", "it")
    } else {
        ("s", "don", "them", "they")
    };
    Some(Warning::Plain(format!(
        "{n} date{s} in the upload {dont}'t exist on the calendar (like {like}). Sanguity didn't move {it} to another \
         day: what only {they} dated was left out."
    )))
}
