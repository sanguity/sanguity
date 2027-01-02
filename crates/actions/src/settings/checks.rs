//! Each setting's check: what it keeps of a value, or the words it refuses it in (0.4.2's `settings.py` and the checks
//! it calls)

use std::collections::BTreeMap;

use pycompat::date::Date;
use pycompat::json::{Int, Object, Value, py_str, truthy};
use pycompat::number::round_to;
use pycompat::text::{casefold, first, join_words, lower, split, strip};
use pycompat::zone::Zone;
use records::calc::person::{BLOOD_TYPES, SEXES, check_height};
use records::calc::ranges::{norm_name, norm_unit};
use records::calc::targets::{MEASURES, to_canonical};
use records::docs::{catalogue, views};
use records::import::payments;
use records::{LogicError, Refusal};

use super::address::{self, Url};
use super::workouts;

/// What a check depends on besides the value
pub(super) struct Limits {
    pub today: Date,
    pub phone: bool,
    /// `SYNC_MAX_ATTACHMENT_MB`, 1 at least
    pub ceiling: u32,
}

/// The value kept, or why it isn't
pub(super) type Checked = Result<Value, String>;

fn no<T>(words: impl Into<String>) -> Result<T, String> {
    Err(words.into())
}

fn string(s: impl Into<String>) -> Value {
    Value::Str(s.into())
}

fn int(n: i64) -> Value {
    Value::Int(Int::Small(n))
}

fn object(pairs: Vec<(&str, Value)>) -> Value {
    let pairs = pairs.into_iter().map(|(k, v)| (k.to_owned(), v));
    Value::Object(pairs.collect())
}

fn longer(text: &str, most: usize) -> bool {
    text.chars().nth(most).is_some()
}

/// A whole or fractional number; none of another kind, on/off included
fn number(value: &Value) -> Option<f64> {
    match value {
        Value::Int(n) => n.to_f64(),
        Value::Float(x) | Value::Decimal(x, _) => Some(*x),
        _ => None,
    }
}

/// The whole number a float is; None where it isn't one a float holds exactly
fn exact(x: f64) -> Option<i64> {
    (x.fract() == 0.0 && x.abs() < 9e15)
        .then(|| format!("{x:.0}").parse().ok()) // weakened: a whole number that small parses
        .flatten()
}

/// Space as the page's `String.trim` takes it off
fn page_space(c: char) -> bool {
    matches!(
        c,
        '\t'..='\r' | ' ' | '\u{a0}' | '\u{feff}' | '\u{1680}' | '\u{2000}'..='\u{200a}'
            | '\u{2028}' | '\u{2029}' | '\u{202f}' | '\u{205f}' | '\u{3000}'
    )
}

/// `_text`: some text, its spaces made single
pub(super) fn text_of(value: &Value, what: &str, most: usize) -> Result<String, String> {
    let said = match value {
        Value::Str(said) if !strip(said).is_empty() && !said.chars().all(page_space) => said,
        _ => return no(format!("{what} must be some text.")),
    };
    let said = join_words(said);
    if longer(&said, most) {
        return no(format!("{what} is too long (at most {most} characters)."));
    }
    Ok(said)
}

fn list<'a>(value: &'a Value, words: &str) -> Result<&'a [Value], String> {
    match value {
        Value::Array(items) => Ok(items),
        _ => no(words),
    }
}

fn map<'a>(value: &'a Value, words: &str) -> Result<&'a Object, String> {
    match value {
        Value::Object(map) => Ok(map),
        _ => no(words),
    }
}

fn labs_of(value: &Value) -> Result<Vec<String>, String> {
    let items = list(value, "This must be a list of lab names.")?;
    if items.len() > 500 {
        return no("At most 50 labs.");
    }
    let mut out: Vec<String> = Vec::new();
    for item in items {
        let name = text_of(item, "A lab name", 120)?;
        if !out.contains(&name) {
            out.push(name);
        }
    }
    if out.len() > 50 {
        return no("At most 50 labs.");
    }
    Ok(out)
}

fn strings(list: Vec<String>) -> Value {
    Value::Array(list.into_iter().map(Value::Str).collect())
}

fn name_map(value: &Value) -> Checked {
    let map = map(
        value,
        "This must be a list of names, each with the name to show instead.",
    )?;
    let mut out = Object::new();
    for (name, shown) in map.iter() {
        let name = name.as_str();
        let shown_of = format!("The name shown for “{name}”");
        let shown = text_of(shown, &shown_of, 120)?;
        out.insert(text_of(&string(name), "A name", 120)?, string(shown));
    }
    if out.len() > 500 {
        return no("At most 500 names.");
    }
    Ok(Value::Object(out))
}

fn whole(value: &Value, lo: i64, hi: i64, what: &str) -> Result<i64, String> {
    let n = number(value).and_then(exact);
    match n.filter(|n| (lo..=hi).contains(n)) {
        Some(n) => Ok(n),
        None => no(format!("{what} must be a whole number from {lo} to {hi}.")),
    }
}

fn yes_no(value: &Value, what: &str) -> Checked {
    match value {
        Value::Bool(_) => Ok(value.clone()),
        _ => no(format!("{what} must be on or off.")),
    }
}

fn some_of(value: &Value, choices: &[&str], what: &str) -> Checked {
    let wrong = || format!("{what} must be a list.");
    let items = list(value, &wrong())?;
    let mut chosen = Vec::new();
    for item in items {
        match item {
            Value::Str(said) => chosen.push(said.as_str()),
            _ => return Err(wrong()),
        }
    }
    if let Some(bad) = chosen.iter().find(|c| !choices.contains(c)) {
        return no(format!("{what}: there's no choice called {bad}."));
    }
    let kept = choices.iter().filter(|c| chosen.contains(c));
    Ok(strings(kept.map(|c| (*c).to_owned()).collect()))
}

/// `choices` as (id, what it is said as)
fn one_of(value: &Value, choices: &[(&str, &str)], what: &str) -> Checked {
    match value {
        Value::Str(said) if choices.iter().any(|(id, _)| id == said) => Ok(value.clone()),
        _ => {
            let said: Vec<&str> = choices.iter().map(|(_, label)| *label).collect();
            no(format!("{what} must be one of: {}.", said.join(", ")))
        }
    }
}

fn origin(said: &str) -> Option<String> {
    let url = address::split(said)?;
    let netloc = url.netloc.as_str();
    let (host, port) = match netloc.ends_with(']') {
        true => (netloc, ""),
        false => netloc.rsplit_once(':').unwrap_or(("", netloc)),
    };
    let numbered = !port.is_empty() && port.bytes().all(|b| b.is_ascii_digit());
    let (host, mut port) = match !host.is_empty() && numbered {
        true => (host, port),
        false => (netloc, ""),
    };
    let scheme = url.scheme.as_str();
    let bare = url.path.is_empty() && url.query.is_empty() && url.fragment.is_empty();
    let in_range = port.is_empty() || port.parse::<u16>().is_ok_and(|p| p > 0);
    if !matches!(scheme, "http" | "https")
        || !bare
        || netloc.contains('@')
        || !address::origin_host(host)
        || !in_range
    {
        return None;
    }
    // a browser leaves the scheme's own port out
    if matches!((scheme, port), ("https", "443") | ("http", "80")) {
        port = "";
    }
    let colon = if port.is_empty() { "" } else { ":" };
    Some(format!("{scheme}://{host}{colon}{port}"))
}

fn origins(value: &Value) -> Checked {
    let split_text;
    let items = match value {
        Value::Str(said) => {
            let parts = said.split(|c: char| c == ',' || pycompat::text::is_space(c));
            split_text = parts
                .filter(|p| !p.is_empty())
                .map(string)
                .collect::<Vec<_>>();
            &split_text
        }
        Value::Array(items) => items,
        _ => return no("The public addresses must be a list of addresses."),
    };
    let mut out: Vec<String> = Vec::new();
    for item in items {
        let said = lower(&text_of(item, "An address", 300)?);
        let said = said.trim_end_matches('/');
        let Some(origin) = origin(said) else {
            return no(format!(
                "“{said}” isn't an address like https://health.example.com: https:// or http://, then its name, with \
                 a port only if it needs one, and nothing after."
            ));
        };
        if !out.contains(&origin) {
            out.push(origin);
        }
    }
    if out.len() > 20 {
        return no("At most 20 addresses.");
    }
    Ok(strings(out))
}

fn blank(value: &Value) -> bool {
    match value {
        Value::Null => true,
        Value::Str(said) => strip(said).is_empty(),
        _ => false,
    }
}

/// An http(s) address with a host, no space and no sign-in, that reads
fn web(said: &str) -> Option<Url> {
    let url = address::split(said)?;
    url.port()?;
    let good = matches!(url.scheme.as_str(), "http" | "https")
        && !url.hostname().is_empty()
        && !said.contains(' ')
        && !url.netloc.contains('@');
    good.then_some(url)
}

fn upload_url(value: &Value) -> Checked {
    if blank(value) {
        return Ok(string(""));
    }
    let said = text_of(value, "The upload address", 300)?;
    if web(&said).is_none() {
        return no(format!(
            "“{said}” isn't an upload address like https://health.example.com/ingest: https:// or http://, then its \
             name and the path your reverse proxy sends to the receiver."
        ));
    }
    Ok(string(said))
}

fn notify_url(value: &Value) -> Checked {
    if blank(value) {
        return Ok(string(""));
    }
    let said = text_of(value, "The notification server", 300)?;
    let url = web(&said).filter(|url| url.query.is_empty() && url.fragment.is_empty());
    let Some(url) = url else {
        return no(format!(
            "“{said}” isn't a server's address like https://ntfy.example.com: https://, then your server's name (and \
             a path, if it's served under one)."
        ));
    };
    if url.scheme == "http" && !address::local_host(&url.hostname()) {
        return no(format!(
            "“{said}” would send notifications unencrypted over the internet: use https://. http:// is only for a \
             server on your local network (like 192.168.1.20, or a name like ntfy.lan)."
        ));
    }
    Ok(string(said.trim_end_matches('/')))
}

/// No control character, a tab and a line's end among them
fn one_line(said: &str) -> bool {
    !said.chars().any(|c| c < ' ' || c == '\u{7f}')
}

const ADDRESS: &str = "The off-site address must be like https://s3.example.com.";

fn offsite_endpoint(value: &Value) -> Checked {
    if blank(value) {
        return Ok(string(""));
    }
    let Value::Str(said) = value else {
        return no(ADDRESS);
    };
    let said = strip(said);
    if !one_line(said) || longer(said, 300) || said.contains([' ', '?', '#']) {
        return no(ADDRESS);
    }
    let read = address::split(said).and_then(|url| Some((url.port()?, url)));
    let Some((port, url)) = read else {
        return no(ADDRESS);
    };
    if url.netloc.contains('@') {
        return no(
            "The off-site address can't hold a user name or password: they're asked for on their own, and kept \
                   sealed.",
        );
    }
    let netloc = lower(&url.netloc);
    let host = match port {
        true => netloc.rsplit_once(':').map_or(netloc.as_str(), |(h, _)| h),
        false => netloc.as_str(),
    };
    let scheme = url.scheme.as_str();
    let name = url.hostname();
    if !matches!(scheme, "https" | "http" | "sftp")
        || name.is_empty()
        || !address::origin_host(host)
    {
        return no(ADDRESS);
    }
    if scheme == "sftp" && !matches!(url.path.as_str(), "" | "/") {
        return no(
            "An SFTP address is sftp:// and the server's name (and :port): put the folder under the bucket or \
                   folder.",
        );
    }
    if scheme == "http" && !address::local_host(&name) {
        return no(
            "The off-site address must start with https://. http:// is only for a server on your local network \
                   (like 192.168.1.20, or a name like nas.lan).",
        );
    }
    Ok(string(said.trim_end_matches('/')))
}

fn offsite_region(value: &Value) -> Checked {
    const REGION: &str = "The off-site region is a name like us-west-004 or auto: small letters, digits and hyphens.";
    if blank(value) {
        return Ok(string(""));
    }
    let Value::Str(said) = value else {
        return no(REGION);
    };
    let said = strip(said);
    let small = |c: char| c.is_ascii_lowercase() || c.is_ascii_digit();
    let good =
        said.len() <= 63 && said.starts_with(small) && said.chars().all(|c| small(c) || c == '-');
    if !good {
        return no(REGION);
    }
    Ok(string(said))
}

fn offsite_bucket(value: &Value) -> Checked {
    const BUCKET: &str = "The off-site bucket or folder must be a name like my-backups or a folder like /srv/backups: \
                          one line, at most 255 characters, with no .. in it.";
    if blank(value) {
        return Ok(string(""));
    }
    let Value::Str(said) = value else {
        return no(BUCKET);
    };
    let said = strip(said);
    if !one_line(said) || longer(said, 255) || said.contains('\\') || said.contains("..") {
        return no(BUCKET);
    }
    let kept = said.trim_end_matches('/');
    Ok(string(if kept.is_empty() { "/" } else { kept }))
}

fn offsite_prefix(value: &Value) -> Checked {
    const PREFIX: &str = "The off-site folder within it is letters, digits, dots, hyphens and underscores, in parts \
                          split by /, like sanguity or home/sanguity.";
    let said = match value {
        Value::Null => return Ok(string("")),
        Value::Str(said) => strip(said).trim_matches('/'),
        _ => return no(PREFIX),
    };
    if said.is_empty() {
        return Ok(string(""));
    }
    let part = |p: &str| {
        !p.is_empty()
            && p != "."
            && p != ".."
            && p.chars()
                .all(|c| c.is_ascii_alphanumeric() || "._-".contains(c))
    };
    if longer(said, 200) || !said.split('/').all(part) {
        return no(PREFIX);
    }
    Ok(string(said))
}

fn offsite_user(value: &Value) -> Checked {
    const USER: &str =
        "The off-site user name must be one line of at most 200 characters, without a colon.";
    if blank(value) {
        return Ok(string(""));
    }
    let Value::Str(said) = value else {
        return no(USER);
    };
    let said = strip(said);
    if !one_line(said) || longer(said, 200) || said.contains(':') {
        return no(USER);
    }
    Ok(string(said))
}

fn workout_rule(rule: &Value) -> Checked {
    let Value::Object(rule) = rule else {
        return no("Each rule needs the text visit titles match, a name and minutes.");
    };
    let matched = match rule.get("match") {
        Some(Value::Str(said)) if !strip(said).is_empty() && !longer(said, 200) => said,
        _ => return no("Each rule needs the text visit titles match (at most 200 characters)."),
    };
    let regex = match rule.get("regex") {
        None | Some(Value::Null) => matched.contains(|c| "\\^$.|?*+()[]{}".contains(c)),
        Some(Value::Bool(on)) => *on,
        Some(_) => return no("“Match a pattern” must be on or off."),
    };
    let matched = match regex {
        true => {
            workouts::safe(matched)?;
            matched.clone()
        }
        false => join_words(matched),
    };
    let name = rule.get("name").filter(|name| truthy(name));
    let name = name.cloned().unwrap_or_else(|| string(matched.as_str()));
    let name = text_of(&name, "A rule's name", 80)?;
    let minutes = match rule.get("minutes") {
        None => Some(30),
        Some(said) => number(said).and_then(exact),
    };
    let Some(minutes) = minutes.filter(|m| (1..=600).contains(m)) else {
        return no(format!(
            "Minutes for “{name}” must be a whole number from 1 to 600."
        ));
    };
    Ok(object(vec![
        ("match", string(matched)),
        ("regex", Value::Bool(regex)),
        ("name", string(name)),
        ("minutes", int(minutes)),
    ]))
}

fn workout_rules(value: &Value) -> Checked {
    let items = list(value, "This must be a list of rules.")?;
    // counted before any pattern is looked at
    if items.len() > 50 {
        return no("At most 50 rules.");
    }
    let mut out = Vec::new();
    for rule in items {
        out.push(workout_rule(rule)?);
    }
    Ok(Value::Array(out))
}

/// Rules stored under an older, weaker check: those today's refuses are left out, the first 50 of the rest kept
pub(super) fn rules_still_taken(value: &Value) -> Value {
    let items = match value {
        Value::Array(items) => items.as_slice(),
        _ => &[],
    };
    let kept = items.iter().filter_map(|rule| workout_rule(rule).ok()); // weakened: 0.4.2 leaves such a rule out
    Value::Array(kept.take(50).collect())
}

fn milestones(value: &Value) -> Checked {
    let items = list(value, "This must be a list of milestones.")?;
    let mut out: BTreeMap<(String, String), bool> = BTreeMap::new();
    for item in items {
        let item = map(item, "Each milestone needs a date and a name.")?;
        let sent = item.get("date").unwrap_or(&Value::Null);
        let day = match sent {
            Value::Str(said) => Date::parse(first(said, 10)),
            _ => None,
        };
        let Some(day) = day.filter(|day| (1900..=2100).contains(&day.year)) else {
            return no(format!(
                "“{}” isn't a date (year-month-day, like 2026-03-01).",
                py_str(sent)
            ));
        };
        let label = item.get("label").filter(|label| truthy(label));
        let label = label.cloned().unwrap_or_else(|| string("Milestone"));
        let label = text_of(&label, "A milestone's name", 60)?;
        let primary = match item.get("primary") {
            None => false,
            Some(Value::Bool(primary)) => *primary,
            Some(_) => return no("“Primary” must be on or off."),
        };
        *out.entry((day.isoformat(), label)).or_default() |= primary;
    }
    if out.values().filter(|p| **p).count() > 1 {
        return no("Only one milestone can be the primary one.");
    }
    if out.len() > 50 {
        return no("At most 50 milestones.");
    }
    let out = out.into_iter().map(|((date, label), primary)| {
        let mut one = vec![("date", string(date)), ("label", string(label))];
        if primary {
            one.push(("primary", Value::Bool(true)));
        }
        object(one)
    });
    Ok(Value::Array(out.collect()))
}

const TABS: [&str; 7] = [
    "overview",
    "health",
    "medications",
    "timeline",
    "documents",
    "labs",
    "costs",
];

fn tab_layout(value: &Value) -> Checked {
    const LAYOUT: &str = "This must give the tabs' order and which are hidden.";
    let map = map(value, LAYOUT)?;
    if map
        .keys()
        .any(|k| !["order", "hidden"].contains(&k.as_str()))
    {
        return no(LAYOUT);
    }
    let part = |name: &str| -> Result<Vec<&str>, String> {
        const NAMES: &str = "The tabs must be a list of tab names.";
        let items = match map.get(name) {
            Some(items) => list(items, NAMES)?,
            None => &[],
        };
        let names = items.iter().map(|item| match item {
            Value::Str(said) => Ok(said.as_str()),
            _ => no(NAMES),
        });
        let names = names.collect::<Result<Vec<_>, _>>()?;
        // "heatmap" and "trends" are Labs from before, "words" a tab no longer there
        let known = |t: &&str| TABS.contains(t) || ["heatmap", "trends", "words"].contains(t);
        if let Some(unknown) = names.iter().find(|t| !known(t)) {
            return no(format!("There's no tab called “{}”.", first(unknown, 40)));
        }
        Ok(names.into_iter().filter(|t| *t != "words").collect())
    };
    let order = part("order")?;
    let mut hidden = part("hidden")?;
    let old = |t: &&str| matches!(*t, "heatmap" | "trends");
    if order.iter().chain(&hidden).any(old) {
        // Labs is hidden only if both of what it was are
        let labs =
            hidden.contains(&"heatmap") && (hidden.contains(&"labs") || hidden.contains(&"trends"));
        hidden.retain(|t| !matches!(*t, "labs" | "trends" | "heatmap"));
        if labs {
            hidden.push("labs");
        }
    }
    let mut kept: Vec<&str> = Vec::new();
    for tab in order {
        let tab = if old(&tab) { "labs" } else { tab };
        if !kept.contains(&tab) {
            kept.push(tab);
        }
    }
    for tab in TABS {
        if !kept.contains(&tab) {
            let after = match tab {
                "medications" => Some("health"),
                "documents" => Some("timeline"),
                _ => None,
            };
            let at = after.and_then(|after| kept.iter().position(|t| *t == after));
            kept.insert(at.map_or(kept.len(), |at| at + 1), tab);
        }
    }
    let shown: Vec<&str> = kept
        .iter()
        .copied()
        .filter(|t| hidden.contains(t))
        .collect();
    if shown.len() == kept.len() {
        return no("At least one tab must stay shown.");
    }
    let of = |tabs: &[&str]| strings(tabs.iter().map(|t| (*t).to_owned()).collect());
    Ok(object(vec![("order", of(&kept)), ("hidden", of(&shown))]))
}

/// A time zone's name as the server takes one, or "" for none chosen
pub(super) fn time_zone(value: &Value) -> Checked {
    const NAMED: &str = "A time zone is a name like America/Chicago or Europe/Paris.";
    let Value::Str(said) = value else {
        return no(NAMED);
    };
    if said.is_empty() {
        return Ok(value.clone());
    }
    let named = |c: char| c.is_ascii_alphanumeric() || "_+-".contains(c);
    let shaped = said.len() <= 64
        && said.starts_with(|c: char| c.is_ascii_alphabetic())
        && said.split('/').count() <= 3
        && said
            .split('/')
            .all(|p| !p.is_empty() && p.chars().all(named));
    if !shaped {
        return no(NAMED);
    }
    // what Python's list of zones leaves out
    let unlisted = said == "posixrules" || said.starts_with("posix/") || said.starts_with("right/");
    if unlisted || Zone::named(said).is_none() {
        return no(format!("There's no time zone called {said}."));
    }
    Ok(value.clone())
}

fn profile_ids(value: &Value) -> Checked {
    const IDS: &str = "Profiles left off Household are a list of profile numbers.";
    if *value == Value::Null {
        return Ok(Value::Null);
    }
    let items = list(value, IDS)?;
    if items.len() > 500 {
        return no(IDS);
    }
    let mut out: Vec<Value> = Vec::new();
    for item in items {
        if !matches!(item, Value::Int(Int::Small(n)) if (1..=1i64 << 53).contains(n)) {
            return no(IDS);
        }
        if !out.contains(item) {
            out.push(item.clone());
        }
    }
    Ok(Value::Array(out))
}

fn trend_views(value: &Value) -> Checked {
    const VIEW: &str = "Each view needs a name and its labs.";
    let items = list(value, "This must be a list of views.")?;
    if items.len() > 30 {
        return no("At most 30 views.");
    }
    let (mut out, mut seen, mut defaults) = (Vec::new(), Vec::new(), 0);
    for item in items {
        let item = map(item, VIEW)?;
        if item
            .keys()
            .any(|k| !["name", "labs", "default"].contains(&k.as_str()))
        {
            return no(VIEW);
        }
        let name = text_of(
            item.get("name").unwrap_or(&Value::Null),
            "A view's name",
            60,
        )?;
        let folded = casefold(&name);
        if seen.contains(&folded) {
            return no(format!("There's more than one view called “{name}”."));
        }
        seen.push(folded);
        let labs = labs_of(item.get("labs").unwrap_or(&Value::Null))?;
        if labs.is_empty() {
            return no(format!("The view “{name}” needs at least one lab."));
        }
        let default = match item.get("default") {
            None => false,
            Some(Value::Bool(default)) => *default,
            Some(_) => {
                return no(format!(
                    "Whether “{name}” is the default must be yes or no."
                ));
            }
        };
        defaults += i32::from(default);
        out.push(object(vec![
            ("name", string(name)),
            ("labs", strings(labs)),
            ("default", Value::Bool(default)),
        ]));
    }
    if defaults > 1 {
        return no("Only one view can be the default.");
    }
    Ok(Value::Array(out))
}

fn unit_prefs(value: &Value) -> Checked {
    const UNITS: &str =
        "This must say which units to show lab values, weights, temperatures and heights in.";
    let parts: [(&str, &[&str]); 4] = [
        ("lab", &["reported", "conventional", "si"]),
        ("weight", &["reported", "lb", "kg"]),
        ("temperature", &["reported", "F", "C"]),
        ("height", &["reported", "cm", "ftin"]),
    ];
    let map = map(value, UNITS)?;
    if map
        .keys()
        .any(|k| !parts.iter().any(|(part, _)| *part == k.as_str()))
    {
        return no(UNITS);
    }
    let mut out = Vec::new();
    for (part, choices) in parts {
        let chosen = match map.get(part) {
            None => "reported",
            Some(Value::Str(said)) if choices.contains(&said.as_str()) => said,
            Some(other) => {
                let said = py_str(other);
                return no(format!(
                    "There's no {part} unit called “{}”.",
                    first(&said, 20)
                ));
            }
        };
        out.push((part, string(chosen)));
    }
    Ok(object(out))
}

/// A range's number, whole where it is; None where none is given
fn range_number(value: Option<&Value>, what: &str) -> Result<Option<f64>, String> {
    match value {
        None | Some(Value::Null) => Ok(None),
        Some(Value::Str(said)) if said.is_empty() => Ok(None),
        Some(other) => match number(other).filter(|x| x.is_finite()) {
            Some(x) => Ok(Some(x)),
            None => no(format!("{what} must be a number.")),
        },
    }
}

/// An int where Python keeps it as one
fn plain(x: Option<f64>) -> Value {
    match x {
        None => Value::Null,
        Some(x) => exact(x)
            .filter(|_| x.abs() < 1e15)
            .map_or(Value::Float(x), int),
    }
}

fn age(value: Option<&Value>, what: &str) -> Result<Option<f64>, String> {
    let age = range_number(value, what)?;
    if age.is_some_and(|a| a.fract() != 0.0 || !(0.0..=130.0).contains(&a)) {
        return no(format!(
            "{what} must be a whole number of years from 0 to 130."
        ));
    }
    Ok(age)
}

fn range_text(value: Option<&Value>, what: &str, most: usize) -> Result<String, String> {
    let said = match value {
        Some(Value::Str(said)) if !strip(said).is_empty() => join_words(said),
        _ => return no(format!("{what} is missing.")),
    };
    if longer(&said, most) {
        return no(format!("{what} is too long (at most {most} characters)."));
    }
    Ok(said)
}

struct Range {
    name: String,
    unit: String,
    sex: &'static str,
    from: f64,
    to: f64,
}

fn overrides(value: &Value, phone: bool) -> Checked {
    let rows = list(value, "This must be a list of ranges.")?;
    if rows.len() > 200 {
        return no("At most 200 ranges.");
    }
    let (mut out, mut seen) = (Vec::new(), Vec::<Range>::new());
    for row in rows {
        let row = map(row, "Each range needs a lab, a unit and a low or a high.")?;
        let lab = range_text(row.get("lab"), "A range's lab", 120)?;
        let what = format!("The unit of the range for “{lab}”");
        let unit = range_text(row.get("unit"), &what, 30)?;
        let sex = match row.get("sex").filter(|s| truthy(s)) {
            None => "any",
            Some(Value::Str(said)) if said == "any" => "any",
            Some(Value::Str(said)) if said == "female" => "female",
            Some(Value::Str(said)) if said == "male" => "male",
            Some(_) => {
                return no(format!(
                    "The range for “{lab}”: sex must be any, female or male."
                ));
            }
        };
        let from = age(
            row.get("ageFrom"),
            &format!("The range for “{lab}”: the age from"),
        )?;
        let to = age(
            row.get("ageTo"),
            &format!("The range for “{lab}”: the age to"),
        )?;
        if from.zip(to).is_some_and(|(from, to)| from > to) {
            return no(format!(
                "The range for “{lab}”: the age from is above the age to."
            ));
        }
        let low = range_number(row.get("low"), &format!("The low of the range for “{lab}”"))?;
        let high = range_number(
            row.get("high"),
            &format!("The high of the range for “{lab}”"),
        )?;
        if low.is_none() && high.is_none() {
            return no(format!(
                "The range for “{lab}” needs a low, a high, or both."
            ));
        }
        if low.zip(high).is_some_and(|(low, high)| low > high) {
            return no(format!("The range for “{lab}”: the low is above the high."));
        }
        let new = Range {
            name: norm_name(&lab),
            unit: norm_unit(&unit),
            sex,
            from: from.unwrap_or(0.0),
            to: to.unwrap_or(130.0),
        };
        let covered = seen.iter().any(|old| {
            (&old.name, &old.unit, old.sex) == (&new.name, &new.unit, new.sex)
                && old.from <= new.to
                && new.from <= old.to
        });
        if covered {
            if phone {
                return no(format!(
                    "Two ranges for {lab} cover the same ages. Change the ages of one."
                ));
            }
            let who = if sex == "any" { "anyone" } else { sex };
            return no(format!(
                "Two ranges for “{lab}” in {unit} for {who} cover the same ages; make their age bands separate (one \
                 row per band)."
            ));
        }
        seen.push(new);
        out.push(object(vec![
            ("lab", string(lab)),
            ("unit", string(unit)),
            ("sex", string(sex)),
            ("ageFrom", plain(from)),
            ("ageTo", plain(to)),
            ("low", plain(low)),
            ("high", plain(high)),
        ]));
    }
    Ok(Value::Array(out))
}

fn day_from_1900(value: &Value) -> Option<Date> {
    let Value::Str(said) = value else {
        return None;
    };
    let ten = said.chars().count() == 10;
    ten.then(|| Date::parse(said)).flatten()
}

fn at_1900_or_later(day: Date) -> bool {
    day.year >= 1900
}

fn birth(value: &Value, today: Date) -> Checked {
    if matches!(value, Value::Null) || *value == string("") {
        return Ok(string(""));
    }
    let Some(day) = day_from_1900(value) else {
        return no("The birth date must be a day, like 1980-04-30.");
    };
    if !at_1900_or_later(day) || day.ordinal() > today.ordinal() {
        return no("The birth date must be from 1900 to today.");
    }
    Ok(string(day.isoformat()))
}

fn due(value: &Value, today: Date) -> Checked {
    if matches!(value, Value::Null) || *value == string("") {
        return Ok(string(""));
    }
    let Some(day) = day_from_1900(value) else {
        return no("The due date must be a day, like 2024-05-01.");
    };
    if !at_1900_or_later(day) || day.ordinal() > today.ordinal() + 140 {
        return no("The due date must be from 1900 to a few months from today.");
    }
    Ok(string(day.isoformat()))
}

fn height(value: &Value, today: Date) -> Checked {
    let entry = map(value, "Each height needs a date and a height.")?;
    let date = match entry.get("date") {
        Some(Value::Str(said)) => said.as_str(),
        _ => "",
    };
    let cm = match entry.get("cm") {
        Some(Value::Int(n)) => n.to_f64().unwrap_or(f64::INFINITY),
        Some(Value::Float(x) | Value::Decimal(x, _)) => *x,
        _ => f64::NAN,
    };
    let unit = match entry.get("unit").filter(|u| truthy(u)) {
        None => "cm",
        Some(Value::Str(said)) => said,
        Some(_) => "?",
    };
    match check_height(date, cm, unit, today) {
        Ok(height) => Ok(height.value()),
        Err(words) => no(words),
    }
}

fn date_of(entry: &Value) -> &str {
    match entry {
        Value::Object(map) => match map.get("date") {
            Some(Value::Str(date)) => date,
            _ => "",
        },
        _ => "",
    }
}

fn heights(value: &Value, today: Date) -> Checked {
    let items = list(value, "This must be a list of heights.")?;
    if items.len() > 400 {
        return no("At most 400 heights.");
    }
    let checked = items.iter().map(|item| height(item, today));
    let mut out = checked.collect::<Result<Vec<_>, _>>()?;
    out.sort_by(|a, b| date_of(a).cmp(date_of(b)));
    let twice = out.windows(2).find_map(|pair| match pair {
        [a, b] if date_of(a) == date_of(b) => Some(date_of(a)),
        _ => None,
    });
    if let Some(date) = twice {
        return no(format!("Two heights on {date}: keep one per day."));
    }
    Ok(Value::Array(out))
}

/// No height dated before the birth date, and a due date only after it, by 20 weeks at most; each checked already
pub(super) fn agree(birth: &Value, heights: &Value, due: &Value) -> Result<(), String> {
    let text = |v: &Value| match v {
        Value::Str(s) => s.clone(),
        _ => String::new(),
    };
    let (birth, due) = (text(birth), text(due));
    let first_height = match heights {
        Value::Array(heights) => heights.first().map(date_of),
        _ => None,
    };
    if let Some(day) = first_height
        && !birth.is_empty()
        && day < birth.as_str()
    {
        return no(format!(
            "There's a height on {day}, before the birth date ({birth}). Change or remove that height, or check the \
             birth date."
        ));
    }
    if due.is_empty() {
        return Ok(());
    }
    if birth.is_empty() {
        return no(
            "A due date goes with a birth date: set the birth date too, or clear the due date.",
        );
    }
    let days = |day: &str| Date::parse(day).map(|d| d.ordinal());
    let gap = days(&due)
        .zip(days(&birth))
        .map_or(0, |(due, birth)| due - birth);
    if gap <= 0 {
        return no(
            "A due date is for a baby born early, so it's after the birth date. Clear it if they weren't born \
                   early.",
        );
    }
    if gap > 140 {
        return no("The due date is more than 20 weeks after the birth date. Check both dates.");
    }
    Ok(())
}

fn max_heart_rate(value: &Value) -> Checked {
    let none = match value {
        Value::Null | Value::Bool(false) => true,
        Value::Str(said) => said.is_empty(),
        other => number(other) == Some(0.0),
    };
    if none {
        return Ok(int(0));
    }
    let whole = match value {
        // one too large for a float is a whole number all the same
        Value::Int(n) => Some(n.to_f64().unwrap_or(f64::MAX)),
        other => number(other).filter(|x| x.fract() == 0.0),
    };
    let Some(rate) = whole else {
        return no("The maximum heart rate must be a whole number of beats a minute.");
    };
    match exact(rate).filter(|r| (100..=230).contains(r)) {
        Some(rate) => Ok(int(rate)),
        None => no("The maximum heart rate must be from 100 to 230 beats a minute."),
    }
}

/// A telephone number: digits with spaces, dashes, dots, brackets, slashes and a leading +, an extension after
fn telephone(said: &str) -> bool {
    let said = lower(said);
    let number = match said.rsplit_once('x') {
        Some((before, extension)) => {
            let digits = extension
                .strip_prefix('t')
                .map(|e| e.strip_prefix('.').unwrap_or(e));
            let (before, digits) = match (before.strip_suffix('e'), digits) {
                (Some(before), Some(digits)) => (before, digits),
                _ => (before, extension),
            };
            let digits = digits.trim_start_matches(pycompat::text::is_space);
            if digits.is_empty() || !digits.bytes().all(|b| b.is_ascii_digit()) {
                return false;
            }
            before.trim_end_matches(pycompat::text::is_space)
        }
        None => said.as_str(),
    };
    let number = number.strip_prefix('+').unwrap_or(number);
    number.starts_with(|c: char| c.is_ascii_digit() || c == '(')
        && number
            .chars()
            .all(|c| c.is_ascii_digit() || " ().-/".contains(c))
}

fn contacts(value: &Value) -> Checked {
    const NEEDS: &str = "Each emergency contact needs a name and a phone number.";
    let items = list(value, "This must be a list of emergency contacts.")?;
    if items.len() > 5 {
        return no("At most 5 emergency contacts.");
    }
    let mut out = Vec::new();
    for item in items {
        let item = map(item, NEEDS)?;
        let mut one = Vec::new();
        for (key, most) in [("name", 80), ("relationship", 40), ("phone", 40)] {
            let said = match item.get(key) {
                None | Some(Value::Null) => String::new(),
                Some(Value::Str(said)) => join_words(said),
                Some(_) => {
                    return no("An emergency contact's name, relationship and phone are text.");
                }
            };
            if longer(&said, most) {
                return no(format!(
                    "An emergency contact's {key} is at most {most} characters."
                ));
            }
            one.push((key, said));
        }
        let of = |key| one.iter().find(|(k, _)| *k == key).map_or("", |(_, v)| v);
        let (name, phone) = (of("name"), of("phone"));
        if name.is_empty() || phone.is_empty() {
            return no(NEEDS);
        }
        if !telephone(phone) || phone.chars().filter(char::is_ascii_digit).count() < 3 {
            return no(format!(
                "{name}'s phone number must be digits (spaces, dashes, brackets and a + are fine)."
            ));
        }
        let one = one.into_iter().map(|(k, v)| (k, string(v)));
        out.push(object(one.collect()));
    }
    Ok(Value::Array(out))
}

/// A direction control, which shows text other than as typed
fn direction(c: char) -> bool {
    matches!(c, '\u{61c}' | '\u{200e}' | '\u{200f}' | '\u{202a}'..='\u{202e}' | '\u{2066}'..='\u{2069}')
}

/// The card's sections: id, whether printed and on the lock screen at first, and its heading
const SECTIONS: [(&str, bool, bool, &str); 11] = [
    ("alerts", true, true, "Critical alerts"),
    ("details", true, false, "Personal details"),
    ("allergies", true, true, "Allergies"),
    ("blood", true, true, "Blood type"),
    ("contacts", true, true, "Emergency contacts"),
    ("medications", true, false, "Current medications"),
    ("conditions", true, false, "Conditions"),
    ("careteam", true, false, "Care team"),
    ("devices", true, false, "Devices and implants"),
    ("insurance", true, false, "Insurance"),
    ("documents", true, false, "Key documents"),
];

const DETAILS: [(&str, &str); 5] = [
    ("dob", "date of birth"),
    ("language", "preferred language"),
    ("hospital", "preferred hospital"),
    ("donor", "organ donor"),
    ("weight", "weight"),
];

fn card_text(value: Option<&Value>, most: usize, what: &str) -> Result<String, String> {
    let said = match value {
        None | Some(Value::Null) => return Ok(String::new()),
        Some(Value::Str(said)) => join_words(said),
        Some(_) => return no(format!("The card's {what} must be text.")),
    };
    let said: String = said
        .chars()
        .filter(|&c| !direction(c) && !c.is_control())
        .collect();
    if longer(&said, most) {
        return no(format!("The card's {what} is at most {most} characters."));
    }
    Ok(said)
}

/// A suggestion's key, "" for what isn't one
fn suggestion(value: Option<&Value>) -> &str {
    match value {
        Some(Value::Str(said))
            if said.len() <= 32 && said.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f')) =>
        {
            said
        }
        _ => "",
    }
}

struct Section {
    id: String,
    heading: Option<String>,
    name: String,
    print: bool,
    lock: bool,
    lines: Vec<Value>,
}

impl Section {
    fn value(self) -> Value {
        let mut out = Vec::new();
        if let Some(heading) = self.heading {
            out.push(("heading", string(heading)));
        }
        out.push(("print", Value::Bool(self.print)));
        out.push(("lock", Value::Bool(self.lock)));
        out.push(("lines", Value::Array(self.lines)));
        object(out)
    }
}

fn card_lines(section: &mut Section, sent: &Object, suggested: bool) -> Result<(), String> {
    let name = &section.name;
    if let Some(on) = sent.get("print") {
        section.print = truthy(on);
    }
    if let Some(on) = sent.get("lock") {
        section.lock = truthy(on);
    }
    let lines = match sent.get("lines").filter(|l| truthy(l)) {
        None => &[],
        Some(lines) => list(lines, &format!("{name}: its lines must be a list."))?,
    };
    if lines.len() > 40 {
        return no(format!("{name}: at most 40 lines."));
    }
    for line in lines {
        let (said, from) = match line {
            Value::Object(line) => (line.get("text"), line.get("from")),
            other => (Some(other), None),
        };
        let said = card_text(said, 300, &format!("line under {name}"))?;
        if !said.is_empty() {
            let from = if suggested { suggestion(from) } else { "" };
            let one = vec![("text", string(said)), ("from", string(from))];
            section.lines.push(object(one));
        }
    }
    Ok(())
}

fn card(value: &Value) -> Checked {
    let empty = Object::new();
    let sent = map(value, "The emergency card must be an object.")?;
    let part = |name: &str| match sent.get(name) {
        Some(Value::Object(part)) => part,
        _ => &empty,
    };
    let name = card_text(sent.get("name"), 120, "name")?;
    let (given, from) = (part("details"), part("detailsFrom"));
    let (mut details, mut details_from) = (Vec::new(), Vec::new());
    for (key, label) in DETAILS {
        let said = card_text(given.get(key), 120, label)?;
        let source = suggestion(from.get(key));
        if !source.is_empty() && !said.is_empty() {
            details_from.push((key, string(source)));
        }
        details.push((key, string(said)));
    }
    let sections = part("sections");
    let built_in = SECTIONS.iter().map(|&(id, print, lock, heading)| Section {
        id: id.to_owned(),
        heading: None,
        name: heading.to_owned(),
        print,
        lock,
        lines: Vec::new(),
    });
    let mut out: Vec<Section> = built_in.collect();
    for n in 1..=5 {
        let id = format!("custom-{n}");
        let Some(Value::Object(own)) = sections.get(&id) else {
            continue;
        };
        let heading = card_text(own.get("heading"), 40, "section heading")?;
        if !heading.is_empty() {
            out.push(Section {
                id,
                heading: Some(heading.clone()),
                name: heading,
                print: true,
                lock: false,
                lines: Vec::new(),
            });
        }
    }
    let mut order: Vec<&str> = vec!["alerts"];
    let asked = match sent.get("order") {
        Some(Value::Array(order)) => order.as_slice(),
        _ => &[],
    };
    let asked = asked.iter().filter_map(|v| match v {
        Value::Str(id) => out.iter().find(|s| &s.id == id).map(|s| s.id.as_str()),
        _ => None,
    });
    for id in asked.chain(out.iter().map(|s| s.id.as_str())) {
        if !order.contains(&id) {
            order.push(id);
        }
    }
    let order = strings(order.into_iter().map(str::to_owned).collect());
    for (at, section) in out.iter_mut().enumerate() {
        if let Some(Value::Object(said)) = sections.get(&section.id) {
            card_lines(section, said, at < SECTIONS.len())?;
        }
    }
    let code = part("qr");
    let on = code.get("on").is_some_and(truthy);
    let lock = on && code.get("lock").is_some_and(truthy);
    let mut seen: Vec<&str> = Vec::new();
    if let Some(Value::Array(keys)) = sent.get("seen") {
        for key in keys {
            let key = suggestion(Some(key));
            if !key.is_empty() && !seen.contains(&key) && seen.len() < 600 {
                seen.push(key);
            }
        }
    }
    let saved = match sent.get("saved") {
        Some(Value::Str(said)) if said.is_empty() || dashed(said) => said.as_str(),
        _ => "",
    };
    let sections = out.into_iter().map(|s| (s.id.clone(), s.value()));
    Ok(object(vec![
        ("name", string(name)),
        ("details", object(details)),
        ("detailsFrom", object(details_from)),
        ("order", order),
        ("sections", Value::Object(sections.collect())),
        (
            "qr",
            object(vec![("on", Value::Bool(on)), ("lock", Value::Bool(lock))]),
        ),
        (
            "seen",
            strings(seen.into_iter().map(str::to_owned).collect()),
        ),
        ("saved", string(saved)),
    ]))
}

/// YYYY-MM-DD by its shape
fn dashed(said: &str) -> bool {
    said.len() == 10
        && said.bytes().enumerate().all(|(at, b)| match at {
            4 | 7 => b == b'-',
            _ => b.is_ascii_digit(),
        })
}

/// A target's bound, to two places
fn bound(value: Option<&Value>, what: &str) -> Result<Option<f64>, String> {
    match value {
        None | Some(Value::Null) => Ok(None),
        Some(said) => match number(said).filter(|x| x.is_finite()) {
            Some(x) => Ok(Some(round_to(x, 2))),
            None => no(format!("{what} must be a number.")),
        },
    }
}

fn pair(
    (lo, hi): (Option<f64>, Option<f64>),
    what: &str,
    (least, most): (f64, f64),
    limits: &str,
) -> Result<(), String> {
    let outside = |v: Option<f64>| v.is_some_and(|v| !(least..=most).contains(&v));
    if outside(lo) || outside(hi) {
        return no(format!("{what}: a target is from {limits}."));
    }
    if lo.zip(hi).is_some_and(|(lo, hi)| lo >= hi) {
        return no(format!("{what}: the low end must be below the high end."));
    }
    Ok(())
}

/// What a measure's target may be: its bounds, said, and the units it is typed in
fn measure_limits(measure: &str) -> Option<((f64, f64), &'static str, &'static [&'static str])> {
    const SUGAR: &[&str] = &["mg/dL", "mmol/L"];
    Some(match measure {
        "glucose" => ((20.0, 600.0), "20 to 600 mg/dL (1.2 to 33.3 mmol/L)", SUGAR),
        "cgm" => ((40.0, 400.0), "40 to 400 mg/dL (2.3 to 22.2 mmol/L)", SUGAR),
        "temp" => ((34.0, 42.0), "34 to 42 °C (93.2 to 107.6 °F)", &["C", "F"]),
        "spo2" => ((70.0, 100.0), "70 to 100%", &[]),
        "weight" => ((1.0, 450.0), "1 to 450 kg (2.3 to 992 lb)", &["kg", "lb"]),
        "steps" => ((100.0, 100_000.0), "100 to 100,000 steps", &[]),
        _ => return None,
    })
}

/// `check_one`: one measure's target, its values in the measure's own unit
fn target(measure: &str, sent: &Value) -> Checked {
    let Some(name) = MEASURES.iter().find(|m| m.id == measure).map(|m| m.name) else {
        return no(format!("There's no measure called {}.", first(measure, 20)));
    };
    let needs = || format!("{name}: a target needs a low end, a high end, or both.");
    let Value::Object(sent) = sent else {
        return Err(needs());
    };
    let mut out = Vec::new();
    let mut any = false;
    let mut unit = None;
    match measure_limits(measure) {
        None => {
            let parts = [
                ("sys", "Systolic", (60.0, 250.0), "60 to 250 mmHg"),
                ("dia", "Diastolic", (30.0, 150.0), "30 to 150 mmHg"),
            ];
            for (part, part_name, ends, limits) in parts {
                let (low, high) = (format!("{part}Low"), format!("{part}High"));
                let lo = bound(sent.get(&low), &format!("{part_name} low end"))?;
                let hi = bound(sent.get(&high), &format!("{part_name} high end"))?;
                let what = format!("Blood pressure, {}", lower(part_name));
                pair((lo, hi), &what, ends, limits)?;
                any |= lo.is_some() || hi.is_some();
                out.push((low, plain(lo)));
                out.push((high, plain(hi)));
            }
        }
        Some((ends, limits, typed)) => {
            let lo = bound(sent.get("low"), &format!("{name}: the low end"))?;
            let hi = bound(sent.get("high"), &format!("{name}: the high end"))?;
            pair((lo, hi), name, ends, limits)?;
            any = lo.is_some() || hi.is_some();
            out.push(("low".to_owned(), plain(lo)));
            out.push(("high".to_owned(), plain(hi)));
            if let Some(&usual) = typed.first() {
                let said = match sent.get("unit").filter(|u| truthy(u)) {
                    None => Some(usual),
                    Some(Value::Str(said)) => typed.iter().copied().find(|t| t == said),
                    Some(_) => None,
                };
                match said {
                    Some(said) => unit = Some(said),
                    None => {
                        return no(format!(
                            "{name}: a target is typed in {}.",
                            typed.join(" or ")
                        ));
                    }
                }
            }
        }
    }
    if !any {
        return Err(needs());
    }
    if let Some(unit) = unit {
        out.push(("unit".to_owned(), string(unit)));
    }
    let by = match sent.get("by").filter(|v| truthy(v)) {
        None => String::new(),
        Some(Value::Str(said)) => join_words(said),
        Some(_) => return no("Who set it must be some text."),
    };
    if longer(&by, 80) {
        return no("Who set it is too long (at most 80 characters).");
    }
    out.push(("by".to_owned(), string(by)));
    Ok(Value::Object(out.into_iter().collect()))
}

/// [`target`] with the day it was set
fn dated_target(measure: &str, sent: &Value, today: Date) -> Checked {
    let checked = target(measure, sent)?;
    let on = match sent {
        Value::Object(sent) => sent.get("on").filter(|v| truthy(v)),
        _ => None,
    };
    let on = match on {
        None => String::new(),
        Some(said) => {
            let day = day_from_1900(said)
                .filter(|&day| at_1900_or_later(day) && day.ordinal() <= today.ordinal());
            match day {
                Some(day) => day.isoformat(),
                None => return no("When it was set must be a day, from 1900 to today."),
            }
        }
    };
    let Value::Object(mut checked) = checked else {
        return Ok(checked);
    };
    checked.insert("on", string(on));
    Ok(Value::Object(checked))
}

fn targets(value: &Value, today: Date) -> Checked {
    let sent = map(
        value,
        "Targets must be a list of measures, each with its target.",
    )?;
    let unknown = sent
        .keys()
        .find(|k| !MEASURES.iter().any(|m| m.id == k.as_str()));
    if let Some(unknown) = unknown {
        return no(format!(
            "There's no measure called {}.",
            first(unknown.as_str(), 20)
        ));
    }
    let mut out = Object::new();
    for measure in MEASURES {
        if let Some(said) = sent.get(measure.id) {
            out.insert(measure.id, dated_target(measure.id, said, today)?);
        }
    }
    Ok(Value::Object(out))
}

/// A target as a page sends it, its values in its "unit", taken into the measure's own: then checked
pub(super) fn typed_target(measure: &str, sent: &Value, today: Date) -> Checked {
    let Value::Object(map) = sent else {
        return dated_target(measure, sent, today);
    };
    let unit = match map.get("unit") {
        Some(Value::Str(unit)) => unit.clone(),
        _ => String::new(),
    };
    let mut out = map.clone();
    for end in ["low", "high"] {
        let typed = map.get(end).and_then(number).filter(|x| x.is_finite());
        if let Some(own) = typed.and_then(|x| to_canonical(measure, Some(x), &unit)) {
            out.insert(end, Value::Float(own));
        }
    }
    dated_target(measure, &Value::Object(out), today)
}

fn kept_clean(value: &Value) -> Result<Vec<Value>, String> {
    const WORDS: &str = "A remembered list of words is too long.";
    let items = list(value, WORDS)?;
    if items.len() > 60 {
        return no(WORDS);
    }
    let mut out = Vec::new();
    for item in items {
        let Value::Str(said) = item else {
            return no(WORDS);
        };
        if longer(said, 40) {
            return no(WORDS);
        }
        let said = payments::clean(said, 40);
        if !said.is_empty() {
            out.push(string(said));
        }
    }
    Ok(out)
}

fn payment_choice(value: &Value) -> Checked {
    let map = match value {
        Value::Object(map) if map.len() <= 10 => map,
        _ => return no("A remembered choice is a few lists and switches."),
    };
    let mut out = Object::new();
    for (key, said) in map.iter() {
        let key = key.as_str();
        if !(1..=20).contains(&key.len()) || !key.bytes().all(|b| b.is_ascii_lowercase()) {
            return no("A remembered choice has a name it can't keep.");
        }
        let kept = match said {
            Value::Bool(_) => said.clone(),
            Value::Array(_) if key == "words" => Value::Array(kept_clean(said)?),
            Value::Array(items) => {
                let mut names = Vec::new();
                for item in items {
                    match item {
                        Value::Str(name) if items.len() <= 500 => {
                            names.push(payments::clean(name, 120));
                        }
                        _ => return no("A remembered list is too long or isn't names."),
                    }
                }
                names.retain(|name| !name.is_empty());
                strings(names)
            }
            _ => return no("A remembered choice holds lists and switches."),
        };
        out.insert(key.to_owned(), kept);
    }
    Ok(Value::Object(out))
}

fn payment_choices(value: &Value) -> Checked {
    const KINDS: &str =
        "Payments files' choices are one per kind of file: firefly, actual, ofx, qif or csv.";
    let map = map(value, KINDS)?;
    let known = ["firefly", "actual", "ofx", "qif", "csv"];
    if map.keys().any(|k| !known.contains(&k.as_str())) {
        return no(KINDS);
    }
    let mut out = Object::new();
    for (kind, choice) in map.iter() {
        out.insert(kind.as_str().to_owned(), payment_choice(choice)?);
    }
    Ok(Value::Object(out))
}

fn journal_text(value: Option<&Value>, most: usize, what: &str) -> Result<String, String> {
    let said = match value {
        None | Some(Value::Null) => return Ok(String::new()),
        Some(Value::Str(said)) => said,
        Some(_) => return no(format!("The {what} must be text.")),
    };
    let shown: String = said.chars().filter(|&c| !direction(c)).collect();
    let shown = strip(&shown);
    if longer(shown, most) {
        return no(format!(
            "The {what} is too long (at most {most} characters)."
        ));
    }
    Ok(join_words(shown))
}

fn journal_groups(value: &Value) -> Checked {
    let items = list(value, "The symptom groups must be a list.")?;
    if items.len() > 20 {
        return no("At most 20 symptom groups.");
    }
    let (mut out, mut names) = (Vec::new(), Vec::new());
    for group in items {
        let group = map(group, "Each symptom group has a name and its symptoms.")?;
        let name = journal_text(group.get("name"), 80, "group's name")?;
        if name.is_empty() {
            return no("Give the group a name.");
        }
        let folded = casefold(&name);
        if names.contains(&folded) {
            return no(format!("There's a group called “{name}” already."));
        }
        names.push(folded);
        let many = "A group can have at most 12 symptoms.";
        let symptoms = list(
            group.get("symptoms").unwrap_or(&Value::Null),
            &format!("List the symptoms of “{name}”."),
        )?;
        if symptoms.len() > 120 {
            return no(many);
        }
        let (mut kept, mut seen) = (Vec::new(), Vec::new());
        for symptom in symptoms {
            let symptom = journal_text(Some(symptom), 200, "symptom")?;
            let folded = casefold(&symptom);
            if !symptom.is_empty() && !seen.contains(&folded) {
                seen.push(folded);
                kept.push(symptom);
            }
        }
        if kept.is_empty() {
            return no(format!("Give “{name}” at least one symptom."));
        }
        if kept.len() > 12 {
            return no(many);
        }
        out.push(object(vec![
            ("name", string(name)),
            ("symptoms", strings(kept)),
        ]));
    }
    Ok(Value::Array(out))
}

fn instance_name(value: &Value) -> Checked {
    let Value::Str(said) = value else {
        return no("The server's name must be some text.");
    };
    let said = split(said).collect::<Vec<_>>().join(" ");
    if longer(&said, 40) || said.chars().any(char::is_control) {
        return no("The server's name is at most 40 characters, on one line.");
    }
    Ok(string(said))
}

fn languages(value: &Value) -> Checked {
    const FILES: &str =
        "Languages are at most 8 language files' names (like deu or chi_sim), English aside.";
    let items = match value {
        Value::Array(items) if items.len() <= 8 => items,
        _ => return no(FILES),
    };
    let mut out: Vec<Value> = Vec::new();
    for item in items {
        let good = matches!(item, Value::Str(c)
            if (3..=16).contains(&c.len())
                && c.bytes().all(|b| b.is_ascii_lowercase() || b == b'_')
                && c != "eng"
                && c != "osd");
        if !good {
            return no(FILES);
        }
        if !out.contains(item) {
            out.push(item.clone());
        }
    }
    Ok(Value::Array(out))
}

/// A host as Outside connections lists one, with its port
fn listed_host(host: &str) -> bool {
    let (name, port) = match host.rfind(':') {
        Some(at) if !host.ends_with(']') => {
            let (name, port) = host.split_at_checked(at).unwrap_or((host, ""));
            (name, port.strip_prefix(':'))
        }
        _ => (host, None),
    };
    address::origin_host(name)
        && port.is_none_or(|p| (1..=5).contains(&p.len()) && p.bytes().all(|b| b.is_ascii_digit()))
}

fn hosts(value: &Value) -> Checked {
    const MANY: &str = "Blocked hosts are a list of at most 100.";
    let items = match value {
        Value::Array(items) if items.len() <= 100 => items,
        _ => return no(MANY),
    };
    let mut out: Vec<String> = Vec::new();
    for item in items {
        let said = lower(strip(&py_str(item)));
        let mut said = said.trim_end_matches('.');
        for port in [":443", ":80"] {
            said = said.strip_suffix(port).unwrap_or(said);
        }
        if said.is_empty() || longer(said, 255) || !listed_host(said) {
            return no(format!(
                "“{}” isn't a host (like fhir.example.org or 10.0.0.5:8443).",
                first(said, 60)
            ));
        }
        if !out.iter().any(|h| h == said) {
            out.push(said.to_owned());
        }
    }
    Ok(strings(out))
}

fn refusal(error: LogicError) -> String {
    match error {
        LogicError::Refused(Refusal(words)) => words.to_owned(),
        other => other.to_string(),
    }
}

/// What `key` keeps for `value`; None for a key there is no check of
pub(super) fn clean(key: &str, value: &Value, limits: &Limits) -> Option<Checked> {
    let today = limits.today;
    let whole_to = |lo, hi, what| whole(value, lo, hi, what).map(int);
    Some(match key {
        "overview.keyLabs" | "trends.defaultLabs" => labs_of(value).map(strings),
        "labNicknames" | "sources" => name_map(value),
        "sync.attachAuto" => yes_no(value, "Fetching attachments automatically"),
        "sync.attachMaxMB" => whole_to(1, limits.ceiling.into(), "The largest attachment"),
        "sync.attachTypes" => some_of(
            value,
            &["pdf", "image", "text", "html"],
            "Kinds of attachment",
        ),
        "sync.attachBudgetMB" => whole_to(1, 1024 * 1024, "The total for attachments"),
        "sync.staleDays" => whole_to(1, 365, "The number of days"),
        "host.publicOrigins" => origins(value),
        "phone.uploadUrl" => upload_url(value),
        "notify.url" => notify_url(value),
        "security.sessionDays" => whole_to(1, 30, "A sign-in's length"),
        "security.sessionHours" => whole_to(0, 12, "A sign-in's length without a second factor"),
        "security.idleMinutes" => {
            whole(value, 0, 1440, "Signing out when unused").and_then(|v| match v {
                1..5 => no("Signing out when unused must be off (0) or from 5 to 1440 minutes."),
                v => Ok(int(v)),
            })
        }
        "security.profiles" => one_of(
            value,
            &[
                ("everyone", "Everyone signed in"),
                ("admins", "Admins only"),
            ],
            "Who may create profiles",
        ),
        "security.passwordMin" => whole_to(12, 64, "The shortest password"),
        "security.passwordMin2fa" => {
            whole_to(8, 64, "The shortest password with two-factor sign-in")
        }
        "security.tempPasswordDays" => whole_to(1, 7, "A one-time password's days"),
        "security.reauthMinutes" => whole_to(1, 5, "The fresh check's minutes"),
        "security.cookieSecure" => one_of(
            value,
            &[
                ("auto", "Automatic"),
                ("always", "Always"),
                ("never", "Never"),
            ],
            "The Secure cookie",
        ),
        "security.triesHere" => whole_to(3, 5, "Wrong tries from one place"),
        "security.triesAddress" => whole_to(10, 20, "Wrong tries from one address"),
        "security.triesAccount" => whole_to(10, 30, "Wrong tries at one account"),
        "experimental.connectedSources" => yes_no(value, "Connected sources"),
        "directory.weekly" => yes_no(value, "Keeping the lists up to date"),
        "ocr.languages" => languages(value),
        "ocr.downloads" => yes_no(value, "Downloading languages"),
        "overview.homeTiles" => some_of(value, &["bp", "glucose", "temp"], "Home readings"),
        "summary.ticked" => some_of(
            value,
            &[
                "home_bp",
                "glucose",
                "temperature",
                "oxygen",
                "respiratory",
                "vo2max",
                "immunizations",
                "ecg",
                "bmi",
                "targets",
                "medlog",
            ],
            "Measures ticked at first",
        ),
        "visitWorkouts" => workout_rules(value),
        "milestones" => milestones(value),
        "tabs" => tab_layout(value),
        "theme" => match value {
            Value::Str(said) if ["system", "light", "dark"].contains(&said.as_str()) => {
                Ok(value.clone())
            }
            _ => no("The theme must be light, dark, or follow the system."),
        },
        "textSize" => one_of(
            value,
            &[
                ("normal", "Normal"),
                ("large", "Large"),
                ("larger", "Larger"),
            ],
            "The text size",
        ),
        "tone" => one_of(value, &[("warm", "Warm"), ("cool", "Cool")], "The tone"),
        "inRange" => one_of(
            value,
            &[("grey", "Blue"), ("green", "Green")],
            "In-range results",
        ),
        "guide" => match value {
            Value::Str(said) if ["", "shown", "skipped", "done"].contains(&said.as_str()) => {
                Ok(value.clone())
            }
            _ => no("The guide is shown, done, skipped, or not yet any of them."),
        },
        "latest.show" => one_of(
            value,
            &[
                ("all", "Everything"),
                ("new", "New since I last looked"),
                ("day", "The latest draw day"),
            ],
            "What Latest shows",
        ),
        "dates.timeZone" => time_zone(value),
        "dates.format" => match value {
            Value::Str(said) if ["", "mdy", "dmy", "ymd"].contains(&said.as_str()) => {
                Ok(value.clone())
            }
            _ => no("The date format must be one of: Nov 15, 2026, 15 Nov 2026, 2026-11-15."),
        },
        "household.left" => profile_ids(value),
        "household.start" => yes_no(value, "Start on Household"),
        "trends.views" => trend_views(value),
        "units" => unit_prefs(value),
        "ranges.overrides" => overrides(value, limits.phone),
        "person.birthDate" => birth(value, today),
        "person.sex" => match value {
            Value::Null => Ok(string("")),
            Value::Str(said) if SEXES.iter().any(|(sex, _)| sex == said) => Ok(value.clone()),
            _ => no("Sex used for reference ranges must be female, male, or not set."),
        },
        "person.heights" => heights(value, today),
        "person.maxHr" => max_heart_rate(value),
        "person.dueDate" => due(value, today),
        "person.bloodType" => match value {
            Value::Null => Ok(string("")),
            Value::Str(said) if said.is_empty() || BLOOD_TYPES.iter().any(|(b, _)| b == said) => {
                Ok(value.clone())
            }
            _ => no("The blood type must be A, B, AB or O, positive or negative, or not set."),
        },
        "person.contacts" => contacts(value),
        "emergency.card" => card(value),
        "person.targets" => targets(value, today),
        "costs.taxStart" => whole_to(1, 12, "The tax year's first month"),
        "costs.paymentChoices" => payment_choices(value),
        "journal.groups" => journal_groups(value),
        "meds.refillLead" => whole_to(1, 60, "The days before a supply ends"),
        "keyDocs" => catalogue::check_key_docs(value)
            .map(Value::Object)
            .map_err(refusal),
        "documents.views" => views::check_map(value)
            .map(Value::Object)
            .map_err(|e| e.sentence().to_owned()),
        "activity.days" => whole_to(30, 3650, "The days of activity kept"),
        "instance.name" => instance_name(value),
        "updates.check" => yes_no(value, "Checking for new versions"),
        "outside.none" => yes_no(value, "No outside connections at all"),
        "outside.healthLinks" => yes_no(value, "Health Link fetching"),
        "outside.signIn" => yes_no(value, "The sign-in provider"),
        "outside.notifications" => yes_no(value, "Notifications"),
        "outside.directory" => yes_no(value, "Provider directory updates"),
        "outside.offsite" => yes_no(value, "Off-site backups"),
        "outside.blocked" => hosts(value),
        "offsite.kind" => one_of(
            value,
            &[
                ("off", "Off"),
                ("s3", "S3-compatible storage"),
                ("sftp", "SFTP"),
                ("webdav", "WebDAV"),
            ],
            "Off-site copies",
        ),
        "offsite.endpoint" => offsite_endpoint(value),
        "offsite.region" => offsite_region(value),
        "offsite.bucket" => offsite_bucket(value),
        "offsite.prefix" => offsite_prefix(value),
        "offsite.addressing" => one_of(
            value,
            &[
                ("path", "Path (address/bucket)"),
                ("virtual", "Virtual host (bucket.address)"),
            ],
            "Off-site bucket addressing",
        ),
        "offsite.user" => offsite_user(value),
        "offsite.send" => one_of(
            value,
            &[
                ("every", "Every backup"),
                ("daily", "The newest, once a day"),
                ("weekly", "The newest, once a week"),
            ],
            "Off-site copies sent",
        ),
        "offsite.keepDaily" => whole_to(0, 90, "Off-site daily copies kept"),
        "offsite.keepWeekly" => whole_to(0, 104, "Off-site weekly copies kept"),
        "offsite.keepMonthly" => whole_to(0, 120, "Off-site monthly copies kept"),
        "offsite.deletes" => one_of(
            value,
            &[("sanguity", "Sanguity"), ("storage", "My storage does")],
            "Who deletes old off-site copies",
        ),
        "offsite.lockDays" => whole_to(0, 365, "Days each off-site copy is locked"),
        "offsite.check" => one_of(
            value,
            &[
                ("monthly", "Monthly"),
                ("weekly", "Weekly"),
                ("off", "Never"),
            ],
            "Off-site copies checked",
        ),
        "offsite.limitKbps" => whole_to(0, 1_000_000, "Off-site upload speed limit (KB/s)"),
        "offsite.escrow" => yes_no(value, "Off-site key kept under a recovery phrase"),
        _ => return None,
    })
}
