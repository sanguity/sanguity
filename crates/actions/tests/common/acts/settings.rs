//! The recorded requests of the area `settings`

use std::sync::Arc;

use actions::person;
use actions::settings::{self, Was, Whose};
use actions::{ActionError, By, Call, Denied, Kind, Said, access, profiles, seen};
use pycompat::json::{Int, Object, Options, Value};
use store::activity::{self, Action, Actor, Entry, System};
use store::error::StoreError;
use store::raw::{self, Cell};
use store::rows::people::{Role, memberships, role_of, users};
use store::rows::{ProfileId, UserId};
use store::sealed::KeptAscii;
use store::tx::Write;

use crate::common::acts::docs::put_views;
use crate::common::helper::Refusing;
use crate::common::replay::{Area, At, Does, Reply};

/// What is put in as recorded until its action is written, and why
const NOT_YET: &[(&str, &str)] = &[
    // a profile, its people and what each has seen
    ("PUT ", "profiles"),
    ("PATCH /api/users/{}", "accounts"),
    ("GET latest/seen", "what each has seen"),
    ("GET news", "what is new"),
    ("GET news/import/{}", "what is new"),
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
    ("POST /api/profiles", new_profile),
    ("PATCH ", rename_profile),
    ("DELETE ", delete_profile),
    ("PUT members", share),
    ("DELETE members/{}", unshare),
    ("PUT latest/seen", latest_seen),
    ("PUT news/seen", news_seen),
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
    ("acts/profiles step 74", FRESH),
];

const SEEN: &str = "the answer is what is new since, which another part of the server makes";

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
            ("PUT members", SENT),
        ],
        reads: &[
            ("PUT settings/person.heights", "headers"),
            ("PUT doc-views", "headers"),
        ],
        pages: &[
            ("PUT /api/settings/install/{}", PAGE),
            ("POST /api/settings/install/reset", PAGE),
            ("PUT /api/settings/install/defaults/{}", PAGE),
            ("PUT latest/seen", SEEN),
            ("PUT news/seen", SEEN),
        ],
        routes: ROUTES,
        unproven: &[
            (
                "PATCH ",
                "a rename asks the role under the write lock alone, with nothing read before",
            ),
            (
                "PUT members",
                "the route stands in here, and asks under the write lock alone",
            ),
        ],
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

fn read_value(said: &str) -> Result<Value, ActionError> {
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
            said.and_then(|said| read_value(&said).ok()) // weakened: as above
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
    let value = read_value(value)?;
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
        let value = read_value(rest.get(..end)?).ok()?; // weakened: a colon inside the value isn't its end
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

/// A new profile's uid is random here and the recording's there
fn drew_uid(at: &mut At<'_>, made: ProfileId) -> Result<(), ActionError> {
    for (table, rows) in raw::read(at.desk.store())? {
        let made = Cell::Int(made.0);
        let theirs = |row: &&Vec<(String, Cell)>| {
            table == "profiles" && row.iter().any(|(name, cell)| name == "id" && *cell == made)
        };
        for (name, cell) in rows.iter().filter(theirs).flatten() {
            if let (true, Cell::Text(uid)) = (name == "uid", cell) {
                at.drawn.push(uid.clone());
            }
        }
    }
    Ok(())
}

fn new_profile(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let body = sent(at);
    let Some(name) = word(&body, "name") else {
        return Ok(missing("name"));
    };
    let By::Person { user, .. } = at.call.by else {
        return Err(Denied::SignedOut.into());
    };
    let made = profiles::create(at.desk, &at.call, name, user)?.value;
    drew_uid(at, made)?;
    let made = read_value(&made.0.to_string())?;
    Ok(Reply::json(200, pairs(vec![("id", made)])))
}

fn ok() -> Reply {
    Reply::json(200, pairs(vec![("ok", Value::Bool(true))]))
}

fn rename_profile(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let body = sent(at);
    let Some(name) = word(&body, "name") else {
        return Ok(missing("name"));
    };
    profiles::rename(at.desk, &at.call, at.profile, name)?;
    Ok(ok())
}

fn delete_profile(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let body = sent(at);
    let Some(typed) = word(&body, "confirm_name") else {
        return Ok(missing("confirm_name"));
    };
    let done = profiles::delete(at.desk, &at.call, at.profile, typed)?.value;
    // the word the receiver is asked with: the time, and what is drawn
    let asked = at.desk.store().read(|r| r.meta("watch_deleted"))?;
    if let Some(Value::Object(slots)) = asked.as_deref().map(read_value).transpose()? {
        for (_, said) in slots.iter() {
            if let Value::Str(said) = said {
                at.drawn.push(said.clone());
                if let Some((_, token)) = said.split_once('-') {
                    at.drawn.push(token.to_owned());
                }
            }
        }
    }
    let matches = read_value(&done.lab_matches.to_string())?;
    let answer = pairs(vec![
        ("ok", Value::Bool(true)),
        ("unlinked_build", Value::Bool(done.unlinked_build)),
        ("lab_matches", matches),
    ]);
    Ok(Reply::json(200, answer))
}

/// The owners there are who can sign in
fn owners(w: &Write<'_>, profile: ProfileId) -> Result<usize, StoreError> {
    let mut count = 0;
    for account in users::all(w)? {
        let account = account?;
        let role = role_of(w, UserId(account.id), profile)?;
        count += usize::from(!account.disabled && role == Some(Role::Owner));
    }
    Ok(count)
}

const KEEP_AN_OWNER: &str =
    "A profile needs at least one active owner. Make someone else an owner first.";

/// What a route of a profile's members does in one write, as the server does it: who may is asked there, and what a
/// change leaves someone without ends in it. The action itself is written with accounts
fn members<F>(at: &At<'_>, needs: bool, f: F) -> Result<Reply, ActionError>
where
    F: FnOnce(&Write<'_>) -> Result<(), ActionError>,
{
    at.desk.store().write(
        |r| (at.call.still)(r),
        |w| {
            if let (true, By::Person { user, .. }) = (needs, at.call.by) {
                match role_of(w, user, at.profile)? {
                    None => return Err(Denied::NoProfile.into()),
                    Some(Role::Owner) => {}
                    Some(_) => return Err(Denied::NeedsRole(Role::Owner).into()),
                }
            }
            f(w)
        },
    )?;
    Ok(ok())
}

fn line(
    at: &At<'_>,
    w: &Write<'_>,
    action: Action,
    detail: Vec<(&str, Value)>,
) -> Result<(), ActionError> {
    let By::Person { user, name, ip, .. } = at.call.by else {
        return Ok(());
    };
    let detail = KeptAscii(pairs(detail));
    let entry = Entry {
        at: seconds(&at.call),
        profile: Some(at.profile),
        action: &action,
        actor: Actor::Account { user, name },
        detail: Some(&detail),
        ip,
        session: None,
        item: None,
        keep_days: Some(365),
        demo: false,
    };
    activity::log(w, &entry)?;
    Ok(())
}

/// The seconds of a call's moment, for a line made here
fn seconds(c: &Call<'_>) -> i64 {
    (c.now.date.ordinal() - 719_163) * 86_400
        + i64::from(c.now.hour) * 3600
        + i64::from(c.now.minute) * 60
        + i64::from(c.now.second)
}

fn share(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let body = sent(at);
    let Some(username) = word(&body, "username") else {
        return Ok(missing("username"));
    };
    let role = match word(&body, "role") {
        Some("owner") => Role::Owner,
        Some("editor") => Role::Editor,
        Some("viewer") => Role::Viewer,
        _ => return Ok(missing("role")),
    };
    let named = |role: Role| match role {
        Role::Owner => "owner",
        Role::Editor => "editor",
        Role::Viewer => "viewer",
    };
    members(at, true, |w| {
        let mut account = None;
        for row in users::all(w)? {
            let row = row?;
            if row.username.eq_ignore_ascii_case(username) && !row.disabled {
                account = Some(row);
            }
        }
        let account = account.ok_or_else(|| {
            Said::new(
                Kind::Gone,
                "No active account with that username. An admin can create it under Settings → Install → Accounts \
                 and sign-in.",
            )
        })?;
        let user = UserId(account.id);
        access::end_lost_in(at.desk, w, &at.call)?;
        let before = owners(w, at.profile)?;
        let old = role_of(w, user, at.profile)?;
        match old {
            Some(_) => {
                let change = memberships::Change::Role(role);
                memberships::update(w, at.profile, user.0, &[change])?;
            }
            None => {
                let new = memberships::New {
                    user_id: user.0,
                    role,
                };
                memberships::insert(w, at.profile, &new)?;
            }
        }
        seen::start_in(w, &at.call, at.profile, user)?;
        if before > 0 && owners(w, at.profile)? == 0 {
            return Err(Said::new(Kind::Conflict, KEEP_AN_OWNER).into());
        }
        access::end_lost_in(at.desk, w, &at.call)?;
        if old != Some(role) {
            let mut detail = vec![
                ("username", text(&account.username)),
                ("role", text(named(role))),
            ];
            if let Some(old) = old {
                detail.push(("from", text(named(old))));
            }
            line(at, w, Action::Share, detail)?;
        }
        Ok(())
    })
}

fn unshare(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let said = at.parts.first().and_then(|said| said.parse().ok()); // weakened: then no account has access
    let user = UserId(said.unwrap_or_default());
    let own = matches!(at.call.by, By::Person { user: own, .. } if own == user);
    members(at, !own, |w| {
        if role_of(w, user, at.profile)?.is_none() {
            let words = "That account doesn't have access to this profile.";
            return Err(Said::new(Kind::Gone, words).into());
        }
        let before = owners(w, at.profile)?;
        memberships::delete(w, at.profile, user.0)?;
        if before > 0 && owners(w, at.profile)? == 0 {
            return Err(Said::new(Kind::Conflict, KEEP_AN_OWNER).into());
        }
        access::end_lost_in(at.desk, w, &at.call)?;
        let name = users::get(w, user)?.map(|row| row.username);
        let detail = vec![("username", text(&name.unwrap_or_default()))];
        line(at, w, Action::Unshare, detail)
    })
}

/// The import a marker is moved to, as the route reads it
fn upto(at: &At<'_>) -> Option<i64> {
    match sent(at).get("import") {
        Some(Value::Bool(b)) => Some(i64::from(*b)),
        Some(Value::Int(Int::Small(n))) => Some(*n),
        Some(Value::Float(x)) => format!("{x:.0}").parse().ok(), // weakened: then it isn't a number
        Some(Value::Str(said)) => said.parse().ok(),             // weakened: as above
        _ => None,
    }
}

/// What the route answers a number it doesn't take, before anything is asked
fn not_a_marker(at: &At<'_>, upto: Option<i64>) -> Option<Reply> {
    match upto {
        Some(upto) if upto >= 0 => None,
        Some(_) => Some(unprocessable(
            "greater_than_equal",
            "import",
            "Input should be greater than or equal to 0",
        )),
        None if sent(at).contains_key("import") => Some(unprocessable(
            "int_parsing",
            "import",
            "Input should be a valid integer, unable to parse string as an integer",
        )),
        None => Some(missing("import")),
    }
}

fn latest_seen(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let said = upto(at);
    if let Some(refused) = not_a_marker(at, said) {
        return Ok(refused);
    }
    let upto = said.unwrap_or_default();
    seen::latest(at.desk, &at.call, at.profile, upto)?;
    Ok(made_elsewhere())
}

fn news_seen(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let said = upto(at);
    if let Some(refused) = not_a_marker(at, said) {
        return Ok(refused);
    }
    let upto = said.unwrap_or_default();
    seen::news(at.desk, &at.call, at.profile, upto)?;
    Ok(made_elsewhere())
}
