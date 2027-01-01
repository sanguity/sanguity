//! A medical claim, and the stays a facility bill is filed under

use super::super::parse::{Parse, shape, text};
use super::{Days, Says, Shown, sub};
use crate::import::claims::shared;
use crate::import::limits::RESULT_BYTES;
use crate::import::{Budget, Stop};
use crate::labs::row::block;
use pycompat::json::{Object, Value};
use pycompat::text::first;

/// What a claim is named after: its first line with a short description, else who billed it
fn claim_title(lines: &[Value], provider: &str) -> Value {
    let short = |desc: &&Value| match desc {
        Value::Str(s) => !s.is_empty() && s.chars().nth(69).is_none(),
        Value::Array(parts) => !parts.is_empty() && parts.len() < 70,
        _ => false,
    };
    let named = lines.iter().find_map(|line| match line {
        Value::Object(line) => line.get("desc").filter(short),
        _ => None,
    });
    match named {
        Some(named) => named.clone(),
        None if !provider.is_empty() => text(provider),
        None => text("Medical claim"),
    }
}

/// The stays read, by first day; the last day of each is the latest of it and of those before it, so that the one that
/// starts last by a day tells whether any stay holds that day
pub(super) fn stays(parse: &Parse<'_>, b: &mut Budget) -> Result<Vec<(String, String)>, Stop> {
    let mut out = Vec::new();
    for event in &parse.events {
        if !matches!(event.get("k"), Some(Value::Str(k)) if k == "stay") {
            continue;
        }
        let day = |key| match event.get(key) {
            Some(Value::Str(at)) => Some(first(at, 10).to_owned()),
            _ => None,
        };
        let from = day("t").unwrap_or_default();
        let to = day("end").unwrap_or_else(|| from.clone());
        b.hold(2 * block(from.len()) + RESULT_BYTES)?;
        out.push((from, to));
    }
    out.sort_unstable();
    let mut latest = String::new();
    for (_, to) in &mut out {
        if *to > latest {
            latest.clone_from(to);
        } else {
            to.clone_from(&latest);
        }
    }
    Ok(out)
}

/// Of [`stays`], the one that tells whether the day falls in any; none where all start after it
fn around<'a>(stays: &'a [(String, String)], day: &str) -> &'a [(String, String)] {
    let begun = stays.partition_point(|(from, _)| from.as_str() <= day);
    let last = begun.checked_sub(1).and_then(|at| stays.get(at));
    last.map_or(&[], std::slice::from_ref)
}

/// A medical claim: its lines, the category of what it is for, and whether a facility billed it
pub(super) fn medical(
    (lines, lines_held): (Vec<Value>, usize),
    says: &Says<'_>,
    &Days { date, end }: &Days<'_>,
    stays: &[(String, String)],
    detail: &mut Object,
    hint: &mut Object,
    b: &mut Budget,
) -> Result<Shown, Stop> {
    let (insurer, provider) = (&says.parties.insurer, &says.parties.provider);
    let shown = claim_title(&lines, provider);
    if shared::is_facility(&lines).map_err(|_| shape())? {
        hint.insert("facility", Value::Bool(true));
    }
    let billed_by = text(provider);
    let stays = around(stays, date);
    let category = shared::care_category("medical", &shown, &lines, &billed_by, date, stays)
        .map_err(|_| shape())?;
    // the event holds them from here on
    b.release(lines_held);
    detail.insert("lines", Value::Array(lines));
    if !end.is_empty() {
        detail.insert("end", text(end));
    }
    Ok(Shown {
        title: shown,
        kind: "claim",
        category,
        sub: sub(&[provider, insurer], says.denied, says.gone),
    })
}
