//! Problems, and the concerns that hold them and allergies

use std::rc::Rc;

use pycompat::json::Value;
use pycompat::text::{Major, first as start, join_words, lower, major, strip};

use super::doc::{capitalize, first, id_key, kids, nullified, said, system_name, when, written};
use super::out::{keep, new_to, object, some, text};
use super::{Out, Page, Section};
use crate::import::{Ask, Budget, Stop, clinical};
use crate::keys::source::Field;
use crate::labs::row::block;
use crate::read::xml::Element;

/// A concern act's status in words, for one that states no other
const STATUSES: &[(&str, &str)] = &[
    ("active", "Active"),
    ("completed", "Resolved"),
    ("aborted", "Inactive"),
    ("suspended", "Inactive"),
];

/// What a concern's status code says
pub(super) fn status_said(code: &str) -> Option<&'static str> {
    STATUSES
        .iter()
        .find(|(known, _)| *known == code)
        .map(|(_, said)| *said)
}

/// A concern act, read once however many observations it holds
pub(super) struct Concern<'a> {
    pub el: Element<'a>,
    pub key: Option<String>,
    pub nullified: bool,
    /// Its status code, "" where it has none
    pub status: &'a str,
    /// Its date as the document has it
    pub written: &'a str,
    time: Option<String>,
    /// Its days that aren't on the calendar, noted each time its time is asked for
    impossible: Vec<String>,
    /// The comments on it that say more, once they have been read
    pub comments: Option<Vec<Rc<str>>>,
}

impl<'a> Concern<'a> {
    fn new(el: Element<'a>) -> Concern<'a> {
        let mut impossible = Vec::new();
        let time = when(el, "low", &mut impossible);
        let status = first(el, &["statusCode"]).and_then(|s| s.attr("code"));
        Concern {
            el,
            key: id_key(el),
            nullified: nullified(el),
            status: status.unwrap_or_default(),
            // stripped here, once, however many observations read it
            written: strip(written(el, "low").unwrap_or_default()),
            time,
            impossible,
            comments: None,
        }
    }

    pub(super) fn time(&self, out: &mut Out, b: &mut Budget) -> Result<Option<String>, Stop> {
        for day in &self.impossible {
            b.hold(block(day.len()) + 2 * size_of::<String>())?;
            out.notes.impossible.push(day.clone());
        }
        Ok(self.time.clone())
    }

    /// The time of an observation of it, or its own
    pub(super) fn time_of(
        &self,
        obs: Element,
        out: &mut Out,
        b: &mut Budget,
    ) -> Result<Option<String>, Stop> {
        match out.when(obs, "low", b)? {
            Some(time) => Ok(Some(time)),
            None => self.time(out, b),
        }
    }
}

/// Each observation of the concern acts of the sections of that kind
pub(super) fn concerns<'a>(
    page: &Page<'a>,
    kind: Section,
    b: &mut Budget,
    mut each: impl FnMut(Element<'a>, &mut Concern<'a>, &mut Budget) -> Result<(), Stop>,
) -> Result<(), Stop> {
    for section in page.sections(kind) {
        for act in kids(section, "entry").flat_map(|entry| kids(entry, "act")) {
            let mut concern = Concern::new(act);
            for obs in kids(act, "entryRelationship").flat_map(|r| kids(r, "observation")) {
                // what is looked at inside it, and the concern's id and date as written, which each record reads
                let read = concern.key.as_ref().map_or(0, String::len) + concern.written.len();
                b.cells(obs.size() + read / 64)?;
                each(obs, &mut concern, b)?;
            }
        }
    }
    Ok(())
}

/// Whether a status says that the entry was a mistake
fn in_error(status: &str) -> bool {
    lower(&join_words(&status.replace('-', " "))) == "entered in error"
}

/// `str.islower`
fn is_lower(s: &str) -> bool {
    let upper =
        |c: char| c.is_uppercase() || (!c.is_lowercase() && lower(&c.to_string()) != c.to_string());
    // a character Python doesn't assign has no case there
    let known = || s.chars().filter(|&c| major(c) != Major::C);
    known().any(char::is_lowercase) && !known().any(upper)
}

/// The status a problem's own observation states, else its concern's
fn status_of<'a>(
    page: &Page<'a>,
    obs: Element<'a>,
    concern: &Concern,
    out: &mut Out,
    b: &mut Budget,
) -> Result<Option<String>, Stop> {
    let mut status = None;
    for stated in kids(obs, "entryRelationship").flat_map(|r| kids(r, "observation")) {
        if first(stated, &["code"]).and_then(|c| c.attr("code")) == Some("33999-4") {
            let name = page.name(first(stated, &["value"]), b)?;
            status = Some(name).filter(|name| !name.is_empty());
        }
    }
    if status.is_some() {
        return Ok(status);
    }
    let mut status = status_said(concern.status);
    // an active concern with a resolved date
    if status == Some("Active") && out.when(obs, "high", b)?.is_some() {
        status = Some("Resolved");
    }
    Ok(status.map(str::to_owned))
}

/// One observation of a problem concern into `out`
fn problem<'a>(
    page: &Page<'a>,
    obs: Element<'a>,
    concern: &Concern,
    out: &mut Out,
    a: &Ask,
    b: &mut Budget,
) -> Result<(), Stop> {
    let v = first(obs, &["value"]);
    let negated = obs.attr("negationInd") == Some("true");
    let key = concern.key.as_deref();
    // "no known problems", or withdrawn
    if negated || nullified(obs) || concern.nullified {
        let name = page.name(v, b)?;
        let day = concern.time_of(obs, out, b)?.unwrap_or_default();
        return out.withdraw("problem", key, &name, (!negated).then_some(&day), b);
    }
    let Some(v) = v else {
        return Ok(());
    };
    let mut name = page.name(Some(v), b)?;
    if name.is_empty() {
        if said(Some(v), "nullFlavor").is_some() {
            return Ok(());
        }
        v.attr("code").unwrap_or_default().clone_into(&mut name);
        if name.is_empty() {
            return Ok(());
        }
    }
    let mut kind = page.name(first(obs, &["code"]), b)?;
    if kind.is_empty() {
        "Problem".clone_into(&mut kind);
    }
    if is_lower(&kind) {
        kind = capitalize(&kind);
    }
    let status = status_of(page, obs, concern, out, b)?;
    if status.as_deref().is_some_and(in_error) {
        let day = concern.time_of(obs, out, b)?.unwrap_or_default();
        out.withdraw("problem", key, &name, Some(&day), b)?;
    }
    let own = out.when(obs, "low", b)?;
    let (time, as_written) = match own {
        Some(time) => (Some(time), written(obs, "low").unwrap_or_default()),
        None => (concern.time(out, b)?, concern.written),
    };
    let date = time.map(|t| start(&t, 10).to_owned());
    let lowered = lower(&name);
    let said_status = status.as_deref().unwrap_or_default();
    let seen = (lowered, date.clone(), Some(lower(said_status)));
    let bytes = block(name.len()) + block(said_status.len()) + block(10);
    if !new_to(&mut out.seen_problems, seen, bytes, b)? {
        return Ok(());
    }
    let mut record = object(vec![
        ("name", text(&name)),
        ("type", text(&kind)),
        ("date", date.as_deref().map_or(Value::Null, text)),
        ("status", status.as_deref().map_or(Value::Null, text)),
        ("src", text(page.src(b)?)),
    ]);
    if let Some(part) = clinical::dated(date.as_deref(), as_written, a.edition) {
        record.insert("dated", Value::Str(part));
    }
    let code = said(Some(v), "code");
    if let Some(code) = code {
        record.insert("code", text(code));
        let system = v.attr("codeSystem").map(system_name);
        record.insert("system", system.map_or(Value::Null, text));
    }
    let date = date.unwrap_or_default();
    let status = status.unwrap_or_default();
    let what = code.unwrap_or(&name);
    let fields = [&date, "problem", what].map(Field::Text);
    let key = key.map_or_else(|| super::doc::hash_key(&fields), str::to_owned);
    let fields = [&date, "problem", what, &status].map(Field::Text);
    record.insert("key", some(&out.unique(key, &fields)));
    keep(&mut out.problems, record, b)
}

/// The document's problems into `out`
pub fn problems(page: &Page, out: &mut Out, a: &Ask, b: &mut Budget) -> Result<(), Stop> {
    concerns(page, Section::Problems, b, |obs, concern, b| {
        problem(page, obs, concern, out, a, b)
    })
}
