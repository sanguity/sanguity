//! Visits tidied for reading: a portal's encounter list holds more than appointments. Chart activity moves to its own
//! kind, a visit titled by its billing code's description gets a plain name and every appointment reminder is one kind.

use crate::labs::names::truthy;
use std::sync::OnceLock;

use pycompat::json::{Int, Value, py_str};
use pycompat::number::parse_float;
use pycompat::re::{Flags, Match, Regex};
use pycompat::text::{first, is_space, upper};

use crate::snapshot::records::{Event, Map, Records};

/// The kind chart activity is moved to, which nothing counts as a visit
const CONTACT: &str = "contact";
/// A longer title is none of these, and is left as it is
const MAX_TITLE: usize = 300;
const VISIT_NOTE: &str = "Recorded by the portal as an encounter in the chart; it wasn't a visit.";

/// Encounter titles that aren't an appointment someone went to, matched against the whole title
const NOT_VISIT: &str = r"^\s*(?:
      chart\s*(?:review|check|activity|abstract(?:ion)?|correction)\b.*
    | (?:results?|lab|test)\s*(?:check|review|follow[\s-]*up|note)\b.*
    | (?:tele)?phone(?:\s*(?:call|encounter|note|message|contact))?
    | (?:tele)?phone\s+(?:call|encounter|note|message|contact)\b.*
    | call(?:\s*(?:out|back|in))?(?:\s+to\s+patient)?\b.*
    | (?:patient\s*)?(?:portal\s*|mychart\s*)?message\b.*
    | (?:e[\s-]?mail|letter)(?:\s*\((?:in|out)\))?\b.*
    | (?:\w+\s+)?(?:lab\s+)?fax\b.*
    | refill(?:\s*request)?\b.*
    | (?:medication\s+)?(?:refill|renewal)\b.*
    | orders?\s*only\b.*
    | documentation(?:\s*only)?\b.*
    | scann?(?:ed|ing)\b.*
    | (?:nurse\s+|rn\s+|pcm\s+rn\s+)?care\s*management\b.*
    | pcm\s+rn\b.*
    | questionnaire\b.*
    | (?:history|abstract)\s*$
    | erroneous\s+encounter\b.*
    | (?:outside|external)\s+(?:records?|results?)\b.*
    | prior\s*auth(?:orization)?\b.*
    | (?:referral|authorization)(?:\s*request)?\s*$
)\s*$";

/// A procedure code's description as a visit's title
const BILLING: &str = r"^\s*+(?:PR\s++|\d{5}\s++)?(?P<d>[A-Z0-9/&,\-\s().]{6,})$";
/// Billing descriptions say what was billed: these words mark one
const BILLING_WORDS: &str = r"\b(?:E/M|MDM|MIN(?:UTES)?|EST(?:ABLISHED)?|SYNCHRONOUS|OFFICE/OUTPATIENT|VST|LEVEL\s+\d|HOSPITAL\s+CARE|SUBSQ)\b";
/// What a description says, and the plain name for it; the first that matches wins
const PLAIN: [(&str, &str); 10] = [
    (r"SYNCHRONOUS\s+AUDIO[\s-]*VIDEO|VIDEO\s+V", "Video visit"),
    (
        r"SYNCHRONOUS\s+AUDIO[\s-]*ONLY|TELEPHONE\s+(?:E/M|EVAL|ASSESSMENT)|PHONE\s+E/M|PHYS/QHP\s+TELEPHONE",
        "Phone visit",
    ),
    (
        r"ONLINE\s+DIGITAL|E[\s-]*VISIT|ONLINE\s+E/M",
        "Online visit",
    ),
    (r"EMERGENCY\s+(?:DEPT|DEPARTMENT)", "Emergency visit"),
    (
        r"(?:INITIAL|SUBSQ|SUBSEQUENT)\s+HOSPITAL|HOSPITAL\s+(?:INPATIENT|CARE)|INPATIENT/OBSERVATION|OBSERVATION\s+CARE|DISCHARGE\s+DAY",
        "Hospital visit",
    ),
    (r"CONSULT", "Consultation"),
    (
        r"PREVENTIVE|PREV\s+VISIT|ANNUAL\s+WELLNESS|WELL\s+(?:CHILD|VISIT)",
        "Preventive visit",
    ),
    (r"NURSE\s+VISIT|MINIMAL\s+PROBLEM|99211", "Nurse visit"),
    (
        r"OFFICE/OUTPATIENT\s+(?:VISIT\s+)?NEW|OFFICE\s+(?:VISIT\s+)?NEW|\bNEW\s+PATIENT",
        "Office visit (new patient)",
    ),
    (
        r"OFFICE/OUTPATIENT|OFFICE\s+VISIT|OFFICE\s+O/P|OUTPATIENT\s+VISIT",
        "Office visit",
    ),
];
/// Appointment reminders, whichever kind of message a source made them
const REMINDER: &str = r"^\s*(?:upcoming\s+)?appointment\s+(?:reminder|scheduled|confirmation|confirmed|cancel(?:l?ed|lation)|reschedul(?:ed|ing)|request(?:ed)?)\b|^\s*reminder:?\s+.*appointment";
const TITLE_DATE: &str = r"(?<!\s)\s+(?:for|on)\s+(\d{1,2})/(\d{1,2})/(\d{2}|\d{4})\s*$";

struct Patterns {
    not_visit: Regex,
    billing: Regex,
    billing_words: Regex,
    plain: Vec<(Regex, &'static str)>,
    reminder: Regex,
    title_date: Regex,
}

/// None only where a pattern isn't one, which the tests hold them all to being
fn patterns() -> Option<&'static Patterns> {
    static PATTERNS: OnceLock<Option<Patterns>> = OnceLock::new();
    PATTERNS
        .get_or_init(|| {
            let plain = Flags::default();
            let any_case = Flags {
                ignore_case: true,
                ..plain
            };
            let verbose = Flags {
                verbose: true,
                ..any_case
            };
            let new = |pattern, flags| Regex::new(pattern, flags).ok(); // weakened: None is passed on, and no pattern then reads
            Some(Patterns {
                not_visit: new(NOT_VISIT, verbose)?,
                billing: new(BILLING, plain)?,
                billing_words: new(BILLING_WORDS, plain)?,
                plain: PLAIN
                    .iter()
                    .map(|&(pattern, name)| Some((new(pattern, plain)?, name)))
                    .collect::<Option<_>>()?,
                reminder: new(REMINDER, any_case)?,
                title_date: new(TITLE_DATE, any_case)?,
            })
        })
        .as_ref()
}

// A title is short, so a search is never given up; one that were would leave the title as it is.

fn found(pattern: &Regex, text: &str) -> bool {
    matches!(pattern.search(text), Ok(Some(_)))
}

/// A plain name for a visit titled by its procedure code's description
fn plain_title(patterns: &Patterns, title: &str) -> Option<&'static str> {
    let matched = patterns.billing.match_start(title).ok()??;
    let said = matched.group(patterns.billing.group_index("d")?)?;
    let shouted = upper(said);
    if said != shouted || !found(&patterns.billing_words, &shouted) {
        return None;
    }
    let named = patterns.plain.iter().find(|(p, _)| found(p, &shouted));
    named.map(|(_, name)| *name)
}

/// Python's `int()` of one to four decimal digits of any script
fn digits(matched: &Match, group: usize) -> Option<f64> {
    parse_float(matched.group(group)?)
}

/// The title without a trailing "for 3/27/26" or "on 3/27/26" that is the message's own date
fn without_own_date<'a>(patterns: &Patterns, title: &'a str, t: Option<&str>) -> &'a str {
    let own = || {
        let matched = patterns.title_date.search(title).ok()??;
        let (month, day, year) = (
            digits(&matched, 1)?,
            digits(&matched, 2)?,
            digits(&matched, 3)?,
        );
        let year = if year < 100.0 { year + 2000.0 } else { year };
        let said = format!("{year:04.0}-{month:02.0}-{day:02.0}");
        let t = t.filter(|t| !t.is_empty())?;
        if first(t, 10) != said {
            return None;
        }
        let (start, _) = matched.span(0)?;
        Some(title.get(..start)?.trim_end_matches(is_space))
    };
    own().unwrap_or(title)
}

/// The kind and title an event is to have, and the billing description its details are to keep
fn tidied<'a>(
    patterns: &Patterns,
    event: &'a Event,
) -> Option<(&'a str, &'a str, Option<&'a str>)> {
    let (kind, title) = (&*event.kind, event.title.as_deref()?);
    if title.chars().count() > MAX_TITLE {
        return None;
    }
    // one typed in by the person stays as they gave it
    let typed = match event.rest.get("key") {
        Some(key) if truthy(key) => py_str(key).starts_with("manual:"),
        _ => false,
    };
    if typed {
        return None;
    }
    let new = match kind {
        "visit"
            if !title.is_empty()
                && matches!(patterns.not_visit.match_start(title), Ok(Some(_))) =>
        {
            (CONTACT, title, None)
        }
        "visit" => (kind, plain_title(patterns, title)?, Some(title)),
        "appt_msg" | "auto_msg" if found(&patterns.reminder, title) => {
            let title = without_own_date(patterns, title, event.t.as_deref());
            ("appt_msg", title, None)
        }
        _ => return None,
    };
    ((new.0, new.1) != (kind, title)).then_some(new)
}

/// Moves chart activity out of the visits, gives a visit titled by its billing code a plain name and makes every
/// appointment reminder one; how many events changed
pub fn tidy(records: &mut Records) -> usize {
    let Some(patterns) = patterns() else { return 0 };
    let mut changed = 0;
    for event in &mut records.events {
        let Some((kind, title, billed)) = tidied(patterns, event) else {
            continue;
        };
        let (kind, title) = (Box::<str>::from(kind), Box::<str>::from(title));
        let billed = billed.map(str::to_owned);
        if event.rest.get("orig").is_none() {
            let orig = [
                ("k", Value::Str(event.kind.to_string())),
                (
                    "title",
                    Value::Str(event.title.as_deref().unwrap_or_default().to_owned()),
                ),
            ];
            let orig: Map = orig.into_iter().collect();
            event.rest.insert("orig", Value::Object(orig));
        }
        let contact = &*kind == CONTACT;
        event.kind = kind;
        event.title = Some(title);
        // an id of 0 stays in what is left of the event
        let id = match event.rest.get("id") {
            Some(Value::Int(Int::Small(n))) => *n,
            _ => event.id,
        };
        if let Some(Value::Object(details)) = records.details.get_mut(&id.to_string()) {
            if let Some(billed) = billed {
                details.insert("billed", Value::Str(billed));
            }
            if contact && !details.get("note").is_some_and(truthy) {
                details.insert("note", Value::Str(VISIT_NOTE.to_owned()));
            }
        }
        changed += 1;
    }
    changed
}
