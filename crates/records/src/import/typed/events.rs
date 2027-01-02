//! What happened, typed: visits, stays, procedures and studies, medicines, problems, immunizations, appointments and
//! documents

use pycompat::json::{Object, Value};
use pycompat::text::first;

use super::fields::{Made, Reader, day_mark, display, join, key, time_mark};
use super::{Event, Parts, SOURCE, text};
use crate::import::clinical::{self, Immunization};

/// An event as a record adds it: `more` are the parts set only where they say something
pub(super) struct New<'a> {
    pub(super) t: &'a str,
    pub(super) k: &'a str,
    pub(super) title: &'a str,
    pub(super) sub: &'a str,
    pub(super) detail: Option<Object>,
    pub(super) key: &'a str,
    pub(super) end: Option<&'a str>,
    pub(super) cost: Option<Object>,
    pub(super) flagged: bool,
}

impl<'a> New<'a> {
    pub(super) fn on(t: &'a str, k: &'a str, title: &'a str, sub: &'a str, key: &'a str) -> Self {
        New {
            t,
            k,
            title,
            sub,
            detail: None,
            key,
            end: None,
            cost: None,
            flagged: false,
        }
    }

    pub(super) fn made(self) -> Event {
        let mut event = Object::from([
            ("t", text(self.t)),
            ("k", text(self.k)),
            ("title", text(self.title)),
            ("sub", text(self.sub)),
        ]);
        if let Some(end) = self.end {
            event.insert("end", text(end));
        }
        if self.flagged {
            event.insert("abn", super::count(1));
        }
        event.insert("key", text(self.key));
        Event {
            event,
            detail: self.detail,
            cost: self.cost,
        }
    }
}

pub(super) fn one(event: Event) -> Parts {
    Parts {
        events: vec![event],
        ..Parts::default()
    }
}

/// The text, or nothing where it is empty
pub(super) fn or_none(s: &str) -> Value {
    if s.is_empty() { Value::Null } else { text(s) }
}

fn empty_list() -> Value {
    Value::Array(Vec::new())
}

pub(super) fn visit(r: &mut Reader<'_, '_>) -> Made {
    let t = r.when("date", Some("time"), true)?;
    let v = &r.v;
    let (who, place) = (v.get("who"), v.get("where"));
    let title = match v.get("title") {
        "" => "Visit",
        title => title,
    };
    let detail = Object::from([
        ("type", text("visit")),
        ("who", text(who)),
        ("where", text(place)),
        ("dx", text(v.get("dx"))),
        ("note", text(v.get("note"))),
        ("procs", empty_list()),
        ("src", text(SOURCE)),
    ]);
    let key = key(&["visit", &t, title, place, who]);
    let sub = join(&[who, place]);
    let mut event = New::on(&t, "visit", title, &sub, &key);
    event.detail = Some(detail);
    let summary = join(&[&time_mark(&t), title, who, place]);
    Some((one(event.made()), summary, text(key)))
}

pub(super) fn stay(r: &mut Reader<'_, '_>) -> Made {
    let admitted = r.when("admit", Some("admit_time"), true);
    let left = r.when("discharge", Some("discharge_time"), true);
    let (a, d) = (admitted?, left?);
    let v = &r.v;
    let exact = |t: &str, field: &str, otherwise: &str| {
        if v.get(field).is_empty() {
            format!("{}{otherwise}", first(t, 10))
        } else {
            t.to_owned()
        }
    };
    let start = exact(&a, "admit_time", "T00:00:00");
    let end = exact(&d, "discharge_time", "T23:59:00");
    if first(&end, 19) < first(&start, 19) {
        r.bad("discharge", "has a discharge before the admission");
        return None;
    }
    let (place, how) = (v.get("where"), v.get("how"));
    let named = if place.is_empty() { "Hospital" } else { place };
    let (a_day, d_day) = (first(&a, 10), first(&d, 10));
    let stay = clinical::stay(a_day, d_day, named, "", SOURCE, Some((&start, &end))).ok()?;
    let mut detail = stay.detail;
    detail.insert("admit", text(&start));
    detail.insert("discharge", text(&end));
    detail.insert("where", text(place));
    if !how.is_empty() {
        detail.insert("admission", text(how));
    }
    if !v.get("note").is_empty() {
        detail.insert("note", text(v.get("note")));
    }
    let key = key(&["stay", a_day, d_day, place]);
    let sub = join(&[stay.sub.as_str(), how]);
    let mut event = New::on(&stay.t, "stay", &stay.title, &sub, &key);
    event.detail = Some(detail);
    event.end = Some(&stay.end);
    let nights = stay.sub.rsplit(" · ").next().unwrap_or_default();
    let days = format!("{} to {}", day_mark(a_day), day_mark(d_day));
    let summary = join(&[&days, nights, place, how]);
    Some((one(event.made()), summary, text(key)))
}

/// A procedure, an imaging or a study: one form
pub(super) fn study(r: &mut Reader<'_, '_>) -> Made {
    let t = r.when("date", Some("time"), true);
    r.need(&["title"]);
    let t = t?;
    let (v, kind) = (&r.v, r.of.name());
    let (title, who, place) = (v.get("title"), v.get("who"), v.get("where"));
    if title.is_empty() {
        return None;
    }
    let report = match v.get("text") {
        "" => Vec::new(),
        said => vec![Value::Array(vec![
            text("Findings"),
            text(said),
            super::count(0),
        ])],
    };
    let detail = Object::from([
        ("type", text("result")),
        ("order", text(title)),
        ("name", text(title)),
        ("collected", text(display(&t))),
        ("resulted", text(first(&t, 10))),
        ("provider", or_none(who)),
        ("status", Value::Null),
        ("lab", or_none(place)),
        ("dx", empty_list()),
        ("rows", empty_list()),
        ("report", Value::Array(report)),
        ("comments", empty_list()),
        ("src", text(SOURCE)),
    ]);
    let key = key(&[kind, &t, title, place]);
    let sub = join(&[who, place]);
    let mut event = New::on(&t, kind, title, &sub, &key);
    event.detail = Some(detail);
    let summary = join(&[&time_mark(&t), title, place]);
    Some((one(event.made()), summary, text(key)))
}

pub(super) fn med(r: &mut Reader<'_, '_>) -> Made {
    r.need(&["name"]);
    let t = r.when("start", None, true);
    let end = r.when("stop", None, false);
    if let (Some(t), Some(end)) = (&t, &end)
        && first(end, 10) < first(t, 10)
    {
        r.bad("stop", "has a stop date before the start");
    }
    let t = t?;
    let v = &r.v;
    let (name, instructions, prescriber) =
        (v.get("name"), v.get("instructions"), v.get("prescriber"));
    if name.is_empty() || r.has("stop") {
        return None;
    }
    let status = match v.get("status") {
        "" if end.is_some() => "Stopped",
        "" => "Active",
        said => said,
    };
    let mut detail = Object::from([
        ("type", text("med")),
        ("instructions", or_none(instructions)),
        ("status", text(status)),
        ("src", text(SOURCE)),
    ]);
    if let Some(end) = &end {
        detail.insert("end", text(end));
    }
    if !prescriber.is_empty() {
        detail.insert("prescriber", text(prescriber));
    }
    let day = first(&t, 10);
    let key = key(&["med", day, name, instructions]);
    let sub = join(&[instructions, status]);
    let mut event = New::on(&t, "med", name, &sub, &key);
    event.detail = Some(detail);
    let until = end.map_or_else(String::new, |end| {
        format!(" to {}", day_mark(first(&end, 10)))
    });
    let days = format!("{}{until}", day_mark(day));
    let summary = join(&[&days, name, instructions, status]);
    Some((one(event.made()), summary, text(key)))
}

pub(super) fn problem(r: &mut Reader<'_, '_>) -> Made {
    r.need(&["name"]);
    let since = r.when("since", None, false);
    let v = &r.v;
    let name = v.get("name");
    if name.is_empty() || r.has("since") {
        return None;
    }
    let day = since.as_deref().map(|t| first(t, 10));
    let key = key(&["problem", name, day.unwrap_or_default()]);
    let status = match v.get("status") {
        "" => "Active",
        said => said,
    };
    let kind = match v.get("type") {
        "" => "Diagnosis",
        said => said,
    };
    let problem = Object::from([
        ("name", text(name)),
        ("type", text(kind)),
        ("date", day.map_or(Value::Null, text)),
        ("status", text(status)),
        ("src", text(SOURCE)),
        ("key", text(&key)),
    ]);
    let since = day.map_or_else(String::new, |day| format!("since {}", day_mark(day)));
    let summary = join(&[name, status, &since]);
    let parts = Parts {
        problems: vec![Value::Object(problem)],
        ..Parts::default()
    };
    Some((parts, summary, text(key)))
}

pub(super) fn immunization(r: &mut Reader<'_, '_>) -> Made {
    let t = r.when("date", None, true);
    r.need(&["vaccine"]);
    let t = t.filter(|_| !r.failed())?;
    let v = &r.v;
    let (vaccine, dose, place) = (v.get("vaccine"), v.get("dose"), v.get("where"));
    let (title, sub, detail) = clinical::immunization(&Immunization {
        vaccine,
        src: SOURCE,
        dose,
        site: v.get("site"),
        lot: v.get("lot"),
        performer: v.get("who"),
        place,
        ..Immunization::default()
    });
    let day = first(&t, 10);
    let key = key(&["immunization", day, vaccine, dose]);
    let mut event = New::on(&t, "immunization", &title, &sub, &key);
    event.detail = Some(detail);
    let number = if dose.is_empty() {
        String::new()
    } else {
        format!("dose {dose}")
    };
    let summary = join(&[&day_mark(day), vaccine, &number, place]);
    Some((one(event.made()), summary, text(key)))
}

pub(super) fn upcoming(r: &mut Reader<'_, '_>) -> Made {
    let t = r.when("date", Some("time"), true);
    r.need(&["title"]);
    let t = t.filter(|_| !r.failed())?;
    let v = &r.v;
    let (title, who, place) = (v.get("title"), v.get("who"), v.get("where"));
    let t = if t.ends_with("T12:00:00") && v.get("time").is_empty() {
        first(&t, 10).to_owned()
    } else {
        t
    };
    let key = key(&["upcoming", &t, title]);
    let upcoming = Object::from([
        ("t", text(&t)),
        ("title", text(title)),
        ("who", text(who)),
        ("where", text(place)),
        ("dx", text("")),
        ("procs", empty_list()),
        ("key", text(&key)),
    ]);
    let when = if t.contains('T') {
        time_mark(&t)
    } else {
        day_mark(&t)
    };
    let summary = join(&[&when, title, who, place]);
    let parts = Parts {
        upcoming: vec![Value::Object(upcoming)],
        ..Parts::default()
    };
    Some((parts, summary, text(key)))
}

pub(super) fn document(r: &mut Reader<'_, '_>) -> Made {
    let t = r.when("date", Some("time"), true);
    r.need(&["title", "upload"]);
    let doctype = r.v.get("doctype").to_owned();
    if !["", "document", "letter"].contains(&doctype.as_str()) {
        r.bad(
            "doctype",
            format!("has a kind of document Sanguity doesn't know ({doctype})"),
        );
    }
    let stored = if r.v.get("upload").is_empty() {
        None
    } else {
        r.file()
    };
    let t = t.filter(|_| !r.failed())?;
    let stored = stored?;
    let v = &r.v;
    let (title, file, place) = (v.get("title"), v.get("file"), v.get("where"));
    let kind = if doctype.is_empty() {
        "document"
    } else {
        &doctype
    };
    let key = key(&[kind, &t, title]);
    let url = format!("{}/{file}", r.upload());
    let detail = file_detail(&url, &stored.ext);
    let sub = if place.is_empty() { SOURCE } else { place };
    let mut event = New::on(&t, kind, title, sub, &key);
    event.detail = Some(detail);
    let summary = join(&[&time_mark(&t), title, file]);
    let mut parts = one(event.made());
    parts.files.push((url, stored.file));
    Some((parts, summary, text(key)))
}

/// The detail that opens a file
pub(super) fn file_detail(url: &str, ext: &str) -> Object {
    Object::from([
        ("type", text("file")),
        ("url", text(url)),
        ("ext", text(ext)),
        ("src", text(SOURCE)),
    ])
}
