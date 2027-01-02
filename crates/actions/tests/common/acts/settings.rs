//! The recorded requests of the area `settings`

use std::sync::Arc;

use actions::person;
use actions::settings::{self, Was, Whose};
use actions::{ActionError, By, Call, Kind, Said};
use pycompat::json::{Int, Object, Options, Value};
use store::activity::System;

use crate::common::acts::docs::put_views;
use crate::common::helper::Refusing;
use crate::common::replay::{Area, At, Does, Reply};

/// What is put in as recorded until its action is written, and why
const NOT_YET: &[(&str, &str)] = &[
    // a profile, its people and what each has seen
    ("POST /api/profiles", "profiles"),
    ("PATCH ", "profiles"),
    ("PUT ", "profiles"),
    ("DELETE ", "profiles"),
    ("PUT members", "members"),
    ("DELETE members/{}", "members"),
    ("PATCH /api/users/{}", "accounts"),
    ("GET latest/seen", "what each has seen"),
    ("PUT latest/seen", "what each has seen"),
    ("GET news", "what is new"),
    ("GET news/import/{}", "what is new"),
    ("PUT news/seen", "what is new"),
    ("POST manual", "typed records"),
    ("POST uploads", "uploads"),
    ("PUT uploads/{}/files", "uploads"),
    ("POST uploads/{}/finish", "uploads"),
    ("POST links", "share links"),
    ("POST calendar", "the calendar feed"),
    ("POST watch/receiver/rotate", "the receiver's keys"),
    ("PUT /api/me/notify", "notifications"),
    ("POST /api/me/notify/topic", "notifications"),
    // the server's own page of its settings, and what only a server does from it
    (
        "POST /api/settings/install/taken/seen",
        "the server's settings page",
    ),
    ("PUT /api/settings/install/restart/values", "restart"),
    ("POST /api/settings/install/restart", "restart"),
    ("POST /api/settings/install/updates/apply", "updates"),
    ("POST /api/settings/install/updates/cancel", "updates"),
    ("POST /api/settings/install/updates/check", "updates"),
    ("POST /api/settings/install/updates/seen", "updates"),
    // what a case changes of the world the next steps run in
    ("do a certificate that has expired, and its key", "restart"),
    ("do a file in the profile's folder", "profiles"),
    ("do a folder where a certificate is named", "restart"),
    ("do an import brings a result", "imports"),
    ("do an import into the other profile", "imports"),
    ("do certificate files that aren't PEM", "restart"),
    ("do the admin turns on a second factor", "accounts"),
    (
        "do the editor's membership is gone, nothing else",
        "members",
    ),
    (
        "do the other sign-ins have been unused for an hour",
        "sessions",
    ),
    ("do the sign-ins are an hour old", "sessions"),
    ("do the restart is not carried out", "restart"),
    ("do the server's settings file is gone", "restart"),
    ("do the server's settings file is half written", "restart"),
    ("do the settings file is dated by the clock", "restart"),
    ("do the settings in force are still being tried", "restart"),
];

const DOES: &[(&str, Does)] = &[
    ("PUT /api/settings/install/{}", install_put),
    ("POST /api/settings/install/reset", install_reset),
    ("PUT /api/settings/install/defaults/{}", new_people),
    ("PUT settings/costs.paymentChoices", put),
    ("PUT settings/costs.taxStart", put),
    ("PUT settings/documents.views", put),
    ("PUT settings/emergency.card", put),
    ("PUT settings/journal.groups", put),
    ("PUT settings/keyDocs", put),
    ("PUT settings/labNicknames", put),
    ("PUT settings/meds.refillLead", put),
    ("PUT settings/milestones", put),
    ("PUT settings/no.such", put),
    ("PUT settings/offsite.kind", put),
    ("PUT settings/overview.homeTiles", put),
    ("PUT settings/overview.keyLabs", put),
    ("PUT settings/person.birthDate", put),
    ("PUT settings/person.bloodType", put),
    ("PUT settings/person.contacts", put),
    ("PUT settings/person.dueDate", put),
    ("PUT settings/person.heights", put),
    ("PUT settings/person.maxHr", put),
    ("PUT settings/person.sex", put),
    ("PUT settings/person.targets", put),
    ("PUT settings/ranges.overrides", put),
    ("PUT settings/sources", put),
    ("PUT settings/summary.ticked", put),
    ("PUT settings/sync.staleDays", put),
    ("PUT settings/tabs", put),
    ("PUT settings/theme", put),
    ("PUT settings/tone", put),
    ("PUT settings/trends.defaultLabs", put),
    ("PUT settings/trends.views", put),
    ("PUT settings/visitWorkouts", put),
    ("PUT /api/settings/user/dates.format", put_own),
    ("PUT /api/settings/user/dates.timeZone", put_own),
    ("PUT /api/settings/user/documents.views", put_own),
    ("PUT /api/settings/user/guide", put_own),
    ("PUT /api/settings/user/household.left", put_own),
    ("PUT /api/settings/user/household.start", put_own),
    ("PUT /api/settings/user/inRange", put_own),
    ("PUT /api/settings/user/latest.show", put_own),
    ("PUT /api/settings/user/meds.refillLead", put_own),
    ("PUT /api/settings/user/no.such", put_own),
    ("PUT /api/settings/user/textSize", put_own),
    ("PUT /api/settings/user/theme", put_own),
    ("PUT /api/settings/user/tone", put_own),
    ("PUT /api/settings/user/units", put_own),
    ("PUT settings/{}/name", rename),
    ("DELETE settings/{}", remove),
    ("POST settings/reset", reset_section),
    ("POST /api/settings/user/reset", reset_own),
    ("PUT doc-views", put_views),
    ("GET settings", merged),
    ("GET person", about),
    ("PUT person", details),
    ("POST person/heights", add_height),
    ("DELETE person/heights/{}", remove_height),
    ("do put notify.url", put_address),
    ("do put *", put_in),
    ("do refused *", refused),
];

/// Why these cases keep their own words under `brief`: the hash beside them is of the whole answer
const SENT: &str = "the case keeps what it sent or reset, which the answer doesn't say";

/// The install's page as it answers a change, which part of the server makes
const PAGE: &str = "the answer is the server's settings page";
const FACTOR: &str = "the route asks an admin for a second factor first";
const FRESH: &str = "the route asks for a fresh sign-in first";
const CONFIRM: &str = "the route asks for what the change does to be confirmed first";

const ROUTES: &[(&str, &str)] = &[
    ("acts/settings-install step 1", FACTOR),
    ("acts/settings-install step 2", FACTOR),
    ("acts/settings-install step 21", CONFIRM),
    ("acts/settings-install step 55", CONFIRM),
    ("acts/settings-install step 162", FRESH),
    ("acts/settings-install step 163", FRESH),
    ("acts/settings-install step 172", CONFIRM),
    ("acts/settings-install step 178", CONFIRM),
    ("acts/settings-values step 80", CONFIRM),
];

pub fn area() -> Area<'static> {
    Area {
        does: DOES,
        not_yet: NOT_YET,
        own_brief: &[
            ("PUT settings/{}", SENT),
            ("PUT /api/settings/user/{}", SENT),
            ("PUT person", SENT),
            ("PUT settings/{}/name", SENT),
            ("DELETE settings/{}", SENT),
            ("POST /api/settings/user/reset", SENT),
            ("POST person/heights", SENT),
            ("DELETE person/heights/{}", SENT),
        ],
        reads: &[
            ("PUT settings/person.heights", "headers"),
            ("PUT doc-views", "headers"),
        ],
        pages: &[
            ("PUT /api/settings/install/{}", PAGE),
            ("POST /api/settings/install/reset", PAGE),
            ("PUT /api/settings/install/defaults/{}", PAGE),
        ],
        routes: ROUTES,
        ..Area::new(|| Arc::new(Refusing))
    }
}

fn pairs(list: Vec<(&str, Value)>) -> Value {
    let pairs = list.into_iter().map(|(k, v)| (k.to_owned(), v));
    Value::Object(pairs.collect())
}

fn text(s: &str) -> Value {
    Value::Str(s.to_owned())
}

fn names(list: Vec<String>) -> Value {
    Value::Array(list.into_iter().map(Value::Str).collect())
}

fn read(said: &str) -> Result<Value, ActionError> {
    let options = Options {
        max_depth: 32,
        keep_decimals: false,
    };
    let read = pycompat::json::read(said, &options).ok();
    read.map(|read| read.value)
        .ok_or_else(|| Said::new(Kind::Failed, "a value that doesn't read").into())
}

/// What a request's route answers before it asks anything
fn unprocessable(kind: &str, at: &str, msg: &str) -> Reply {
    let detail = pairs(vec![
        ("type", text(kind)),
        ("loc", Value::Array(vec![text("body"), text(at)])),
        ("msg", text(msg)),
    ]);
    Reply::json(422, pairs(vec![("detail", Value::Array(vec![detail]))]))
}

fn missing(at: &str) -> Reply {
    unprocessable("missing", at, "Field required")
}

fn sent(at: &At<'_>) -> Object {
    let body = match at.body() {
        // a long one is recorded in parts, as its bytes
        Value::Object(map) if map.contains_key("parts") => {
            let bytes = at.bytes().ok(); // weakened: then nothing was sent, and the step differs
            let said = bytes.and_then(|bytes| String::from_utf8(bytes).ok()); // weakened: as above
            said.and_then(|said| read(&said).ok()) // weakened: as above
                .unwrap_or(Value::Null)
        }
        body => body,
    };
    match body {
        Value::Object(map) => map,
        _ => Object::new(),
    }
}

fn word<'a>(map: &'a Object, key: &str) -> Option<&'a str> {
    match map.get(key) {
        Some(Value::Str(said)) => Some(said),
        _ => None,
    }
}

fn answer(at: &At<'_>) -> Result<Reply, ActionError> {
    let merged = settings::merged(at.desk, &at.call, at.profile)?;
    Ok(Reply::json(200, Value::Object(merged.values)))
}

/// The key the step's path names
fn key(at: &At<'_>) -> String {
    let path = match at.step.get("path") {
        Some(Value::Str(path)) => path.as_str(),
        _ => "",
    };
    let after = path.split_once("/settings/").map_or("", |(_, after)| after);
    let after = after.strip_prefix("user/").unwrap_or(after);
    after.split('/').next().unwrap_or_default().to_owned()
}

/// What stands for the page a change is answered with
fn made_elsewhere() -> Reply {
    Reply::json(200, Value::Null)
}

fn install_put(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let body = sent(at);
    let Some(value) = body.get("value") else {
        return Ok(missing("value"));
    };
    let key = at.parts.first().cloned().unwrap_or_default();
    let was = Was {
        was: body.get("was"),
        was_before: body.get("was_before"),
    };
    settings::set(at.desk, &at.call, Whose::Install, &key, value, was)?;
    Ok(made_elsewhere())
}

fn install_reset(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let body = sent(at);
    let Some(section) = word(&body, "section") else {
        return Ok(missing("section"));
    };
    settings::reset_section(at.desk, &at.call, Whose::Install, section)?;
    Ok(made_elsewhere())
}

fn new_people(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let body = sent(at);
    let key = at.parts.first().cloned().unwrap_or_default();
    settings::new_people_default(at.desk, &at.call, &key, body.get("value"))?;
    Ok(made_elsewhere())
}

fn put(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let body = sent(at);
    let Some(value) = body.get("value") else {
        return Ok(missing("value"));
    };
    let key = key(at);
    let was = Was {
        was: body.get("was"),
        was_before: body.get("was_before"),
    };
    let whose = Whose::Profile(at.profile);
    settings::set(at.desk, &at.call, whose, &key, value, was)?;
    answer(at)
}

fn remove(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let key = key(at);
    let whose = Whose::Profile(at.profile);
    settings::reset(at.desk, &at.call, whose, &[&key])?;
    answer(at)
}

fn own(at: &At<'_>) -> Result<Value, ActionError> {
    Ok(Value::Object(settings::own(at.desk, &at.call)?.values))
}

fn person_of(at: &At<'_>) -> Whose {
    match at.call.by {
        By::Person { user, .. } => Whose::Person(user),
        _ => Whose::Install,
    }
}

fn put_own(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let body = sent(at);
    let Some(value) = body.get("value") else {
        return Ok(missing("value"));
    };
    let key = key(at);
    if body.get("if_unset") == Some(&Value::Bool(true)) {
        settings::set_if_unset(at.desk, &at.call, &key, value)?;
    } else {
        let was = Was {
            was: body.get("was"),
            was_before: body.get("was_before"),
        };
        settings::set(at.desk, &at.call, person_of(at), &key, value, was)?;
    }
    Ok(Reply::json(200, own(at)?))
}

fn rename(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let body = sent(at);
    let Some(name) = word(&body, "name") else {
        return Ok(missing("name"));
    };
    let to = body.get("to").unwrap_or(&Value::Null);
    let key = key(at);
    settings::rename(at.desk, &at.call, at.profile, &key, name, to)?;
    answer(at)
}

fn reset_section(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let body = sent(at);
    let Some(section) = word(&body, "section") else {
        return Ok(missing("section"));
    };
    let whose = Whose::Profile(at.profile);
    let done = settings::reset_section(at.desk, &at.call, whose, section)?.value;
    let merged = settings::merged(at.desk, &at.call, at.profile)?;
    let answer = pairs(vec![
        ("reset", names(done.reset)),
        ("kept", names(done.kept)),
        ("settings", Value::Object(merged.values)),
    ]);
    Ok(Reply::json(200, answer))
}

fn reset_own(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let body = sent(at);
    let Some(section) = word(&body, "section") else {
        return Ok(missing("section"));
    };
    let done = settings::reset_section(at.desk, &at.call, person_of(at), section)?.value;
    let answer = pairs(vec![("reset", names(done.reset)), ("settings", own(at)?)]);
    Ok(Reply::json(200, answer))
}

fn merged(at: &mut At<'_>) -> Result<Reply, ActionError> {
    answer(at)
}

fn page(at: &At<'_>) -> Result<Reply, ActionError> {
    let page = person::view(at.desk, &at.call, at.profile, Value::Null)?;
    Ok(Reply::json(200, Value::Object(page)))
}

fn about(at: &mut At<'_>) -> Result<Reply, ActionError> {
    page(at)
}

fn details(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let mut body = sent(at);
    if body
        .get("sex")
        .is_some_and(|v| !matches!(v, Value::Str(_) | Value::Null))
    {
        return Ok(unprocessable(
            "string_type",
            "sex",
            "Input should be a valid string",
        ));
    }
    // the route reads a number out of what was sent
    let number = match body.get("maxHr") {
        Some(Value::Str(said)) => said.parse().ok(),
        Some(Value::Bool(b)) => Some(f64::from(u8::from(*b))),
        Some(Value::Int(Int::Small(n))) => n.to_string().parse().ok(),
        _ => None,
    };
    if let Some(number) = number {
        body.insert("maxHr", Value::Float(number));
    }
    person::change(at.desk, &at.call, at.profile, &body)?;
    page(at)
}

fn add_height(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let body = sent(at);
    if word(&body, "unit").is_some_and(|unit| !["cm", "ftin"].contains(&unit)) {
        return Ok(unprocessable(
            "literal_error",
            "unit",
            "Input should be 'cm' or 'ftin'",
        ));
    }
    person::add_height(at.desk, &at.call, at.profile, &body)?;
    page(at)
}

fn remove_height(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let day = at.parts.first().cloned().unwrap_or_default();
    person::remove_height(at.desk, &at.call, at.profile, &day)?;
    page(at)
}

/// The notification server's address saved before a case's own steps
fn put_address(at: &mut At<'_>) -> Result<Reply, ActionError> {
    at.parts = vec![r#"notify.url "https://ntfy.example.com""#.to_owned()];
    put_in(at)
}

/// `put KEY VALUE`, as a server's own page saves a setting: in its own write, with no line logged
fn put_in(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let said = at.parts.first().cloned().unwrap_or_default();
    let (key, value) = said.split_once(' ').unwrap_or_default();
    let value = read(value)?;
    let whose = match key.starts_with("offsite.") || key.starts_with("notify.") {
        true => Whose::Install,
        false => Whose::Profile(at.profile),
    };
    // a page's own save, by no account of the case
    let call = Call {
        by: By::Program(System::CommandLine),
        still: at.call.still,
        now: at.call.now,
        zone: at.call.zone,
    };
    at.desk.store().write(
        |_| Ok::<_, ActionError>(()),
        |w| settings::put_in(at.desk, w, whose, key, &value, &call),
    )?;
    Ok(Reply::json(200, Value::Null))
}

/// `refused KEY VALUE: words`: the value is checked and not saved
fn refused(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let said = at.parts.first().cloned().unwrap_or_default();
    let (key, rest) = said.split_once(' ').unwrap_or_default();
    let found = rest.match_indices(": ").find_map(|(end, _)| {
        let value = read(rest.get(..end)?).ok()?; // weakened: a colon inside the value isn't its end
        Some((value, rest.get(end + 2..)?))
    });
    let (value, words) =
        found.ok_or_else(|| Said::new(Kind::Failed, "a value that doesn't read"))?;
    let ctx = at.desk.ctx(&at.call);
    match settings::check(key, &value, &ctx, &settings::Given::default()) {
        Err(refused) if refused.words == words => Ok(Reply::json(200, Value::Null)),
        _ => Err(Said::new(Kind::Failed, "not refused in the words recorded").into()),
    }
}
