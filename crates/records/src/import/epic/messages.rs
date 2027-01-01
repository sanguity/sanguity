//! Conversations, letters and documents

use std::collections::BTreeSet;

use pycompat::json::{Object, Value};
use pycompat::text::{decimal, is_space, is_word, join_words, strip};
use sha2::{Digest, Sha256};

use crate::Edition;
use crate::import::clinical::folded;
use crate::import::shared::{CANT_BE_ADDED, Left, Names};
use crate::import::{Budget, Stop};
use crate::keys::source::{Field, epic_document_id};
use crate::labs::days::{iso, says_a_date};
use crate::labs::row::block;

use super::out::{Out, Record, hkey, opt, record, str_value};
use super::read::{Upload, dict, get, is_number, kept, list, object, said, shape, text};

/// The first of the keys an author is looked up by
const AUTHOR_KEYS: [&str; 4] = ["wprKey", "empKey", "userKey", "key"];

/// The name of who wrote a message, "" where nothing says
fn author<'a>(
    a: Option<&'a Value>,
    own: Option<&'a Value>,
    users: Option<&'a Value>,
) -> Result<&'a str, Stop> {
    let Some(a) = said(a) else {
        return Ok("");
    };
    let a = object(a)?;
    for name in AUTHOR_KEYS {
        let key = match said(a.get(name)) {
            None => continue,
            Some(Value::Array(_) | Value::Object(_)) => return Err(shape()),
            Some(Value::Str(key)) => Some(key.as_str()),
            Some(_) => None,
        };
        let find = |of: Option<&'a Value>| -> Result<Option<&'a Value>, Stop> {
            let found = match dict(of)? {
                Some(of) => key.and_then(|key| of.get(key)),
                None => None,
            };
            Ok(said(found))
        };
        let user = match find(own)? {
            Some(user) => Some(user),
            None => find(users)?,
        };
        if let Some(user) = user {
            return text(object(user)?.get("name"));
        }
    }
    text(a.get("displayName"))
}

/// What a folder list says a conversation is
fn folder_kind(folders: Option<&Value>) -> Result<&'static str, Stop> {
    let folders = match said(folders) {
        None | Some(Value::Object(_)) => &[][..],
        Some(Value::Array(items)) => items,
        Some(_) => return Err(shape()),
    };
    let has = |n| folders.iter().any(|f| is_number(f, n));
    Ok(if has(7) {
        "appt_msg"
    } else if has(6) {
        "auto_msg"
    } else {
        "message"
    })
}

/// The lines of a text, each with its words spaced by one space
fn lines(text: &str) -> impl Iterator<Item = String> {
    const ENDS: [char; 10] = [
        '\n', '\r', '\u{b}', '\u{c}', '\u{1c}', '\u{1d}', '\u{1e}', '\u{85}', '\u{2028}',
        '\u{2029}',
    ];
    text.split(ENDS).map(join_words)
}

/// Whether a line greets its reader
fn greeting(line: &str) -> bool {
    ["Dear", "Hello", "Hi"].iter().any(|word| {
        line.strip_prefix(word)
            .is_some_and(|rest| !rest.chars().next().is_some_and(is_word))
    })
}

/// Whether a line is a date and nothing else: "March 5, 2026"
fn dateline(line: &str) -> bool {
    let digits = |s: &str, from: usize, to: usize| {
        let n = s.chars().count();
        (from..=to).contains(&n) && s.chars().all(|c| decimal(c).is_some())
    };
    let Some((month, rest)) = line.split_once(' ') else {
        return false;
    };
    let mut month = month.chars();
    let capital = month.next().is_some_and(|c| c.is_ascii_uppercase());
    let rest_of = month.as_str();
    let named = capital && !rest_of.is_empty() && rest_of.bytes().all(|c| c.is_ascii_lowercase());
    named
        && rest
            .split_once(", ")
            .is_some_and(|(day, year)| digits(day, 1, 2) && digits(year, 4, 4))
}

/// Whether a text speaks of an authorization
fn authorizes(text: &str) -> bool {
    const WORD: &str = "authoriz";
    let mut matched = 0;
    // no start of the word comes again inside it, so one pass finds it
    for c in text.chars().map(folded) {
        let next = WORD.chars().nth(matched);
        matched = if next == Some(c) {
            matched + 1
        } else {
            usize::from(c == 'a')
        };
        if matched == WORD.len() {
            return true;
        }
    }
    false
}

/// The words after "Procedure:", to the end of the line or the next "Authorization"
fn procedure(text: &str) -> Option<&str> {
    let mut from = text;
    while let Some((_, after)) = from.split_once("Procedure") {
        from = after;
        let after = after.strip_prefix('s').unwrap_or(after);
        let Some(value) = after.strip_prefix(':') else {
            continue;
        };
        let value = value.trim_start_matches(is_space);
        let mut chars = value.chars();
        if chars.next().is_none() {
            continue;
        }
        let rest = chars.as_str();
        let first = value.len() - rest.len();
        let line = rest.find('\n').unwrap_or(rest.len());
        let line = rest.get(..line).unwrap_or(rest);
        let end = line.find("Authorization").unwrap_or(line.len());
        return value.get(..first + end);
    }
    None
}

/// The rest of the line after "Authorization:"
fn authorization(text: &str) -> Option<&str> {
    let mut from = text;
    while let Some((_, after)) = from.split_once("Authorization:") {
        from = after;
        let value = after.trim_start_matches(is_space);
        if !value.is_empty() {
            return value.split('\n').next();
        }
    }
    None
}

/// `what` without a code and "(Custom) -" before it
fn without_custom(what: &str) -> &str {
    let token = what.find(' ').unwrap_or(what.len());
    let after = |at: usize| -> Option<&str> {
        let rest = what.get(at..)?.trim_start_matches(is_space);
        let rest = rest.strip_prefix("(Custom)")?.trim_start_matches(is_space);
        Some(rest.strip_prefix('-')?.trim_start_matches(is_space))
    };
    let first = what.get(..token).unwrap_or(what);
    let inside = first.rmatch_indices("(Custom)").map(|(at, _)| at);
    let mut ends = std::iter::once(token).chain(inside).filter(|&at| at > 0);
    ends.find_map(after).unwrap_or(what)
}

/// A letter's title: its first long line, or what an insurance authorization is for
fn title(text: &str) -> String {
    let line = lines(text)
        .find(|line| line.chars().nth(25).is_some() && !greeting(line) && !dateline(line));
    let line = line.as_deref().unwrap_or("Letter");
    if !authorizes(text) {
        return pycompat::text::first(line, 90).to_owned();
    }
    let what = procedure(text).map(join_words).unwrap_or_default();
    let what = without_custom(pycompat::text::first(&what, 70));
    let mut title = "Insurance authorization".to_owned();
    if !what.is_empty() {
        title.push_str(": ");
        title.push_str(what);
    }
    if let Some(auth) = authorization(text) {
        title.push_str(&format!(" ({})", strip(auth)));
    }
    title
}

impl Out<'_> {
    /// One event per conversation, the whole of it in its details
    pub(super) fn messages(
        &mut self,
        msg: &Object,
        long: Option<&Object>,
        org: &str,
        b: &mut Budget,
    ) -> Result<(), Stop> {
        let users = msg.get("users");
        let details = dict(msg.get("details"))?;
        let mut undated: Vec<String> = Vec::new();
        for (id, c) in details.into_iter().flatten() {
            self.conversation(
                c,
                long.and_then(|long| long.get(id.as_str())),
                (msg.get("list"), id.as_str(), users),
                org,
                &mut undated,
                b,
            )?;
        }
        let n = undated.len();
        if n > 0 {
            // a server says nothing of them
            self.leave(
                Left {
                    said: None,
                    n,
                    one: "message has no date",
                    many: "messages have no date",
                    so: CANT_BE_ADDED,
                    names: Names::Each(&undated),
                },
                b,
            )?;
        }
        Ok(())
    }

    fn conversation(
        &mut self,
        c: &Value,
        full: Option<&Value>,
        (listing, id, users): (Option<&Value>, &str, Option<&Value>),
        org: &str,
        undated: &mut Vec<String>,
        b: &mut Budget,
    ) -> Result<(), Stop> {
        let full = said(full).map(object).transpose()?;
        let short = c;
        let c = match c {
            Value::Object(c) => Some(c),
            _ => None,
        };
        let from = match full {
            Some(full) => full,
            None => object(short)?,
        };
        let all = list(from.get("messages"))?;
        let mut own = said(get(full, "users"));
        if own.is_none() {
            own = object(short)?.get("users");
        }
        let mut messages = Vec::new();
        for x in all {
            let x = object(x)?;
            messages.push((text(x.get("deliveryInstantISO"))?, x));
        }
        messages.sort_by(|a, b| a.0.cmp(b.0));
        let subject = get(c, "subject");
        let mut dated = Vec::new();
        for (written, x) in messages {
            let read = iso(written, Some(&mut self.notes.impossible));
            match read.filter(|t| !t.is_empty()) {
                Some(t) => dated.push((t, written, x)),
                None if !says_a_date(written) => {
                    // only the phone says what they are called
                    let named = match subject {
                        Some(Value::Str(s)) if self.ask.edition == Edition::Phone => s.as_str(),
                        _ => "",
                    };
                    b.hold(block(named.len()) + 2 * size_of::<String>())?;
                    undated.push(named.to_owned());
                }
                None => {}
            }
        }
        let Some((t, _, _)) = dated.first() else {
            return Ok(());
        };
        let t = t.clone();
        // an entry that says nothing of itself can be passed over, but not made into a conversation
        if c.is_none() {
            return Err(shape());
        }
        let listing = dict(listing)?;
        let folders = dict(get(listing, id))?;
        let kind = folder_kind(get(folders, "folders"))?;
        let mut people = BTreeSet::new();
        let (mut said_messages, mut held) = (Vec::new(), 0);
        for (_, written, x) in &dated {
            let who = author(x.get("author"), own, users)?;
            if !who.is_empty() {
                people.insert(who);
            }
            let mut att = Vec::new();
            for a in list(x.get("attachments"))? {
                att.push(opt(kept(object(a)?.get("name"))?));
            }
            let who = if who.is_empty() { "You" } else { who };
            let body = text(x.get("body"))?;
            let bytes = block(written.len())
                + block(who.len())
                + block(body.len())
                + att.iter().map(crate::import::ccda::heap).sum::<usize>()
                + block(att.len() * size_of::<Value>())
                + 8 * size_of::<Value>();
            b.hold(bytes)?;
            held += bytes;
            said_messages.push(Value::Object(record(vec![
                ("t", str_value(written)),
                ("from", str_value(who)),
                ("body", str_value(body)),
                ("att", Value::Array(att)),
            ])));
        }
        let n = said_messages.len();
        let subject = kept(subject)?;
        let named = subject.filter(|s| !s.is_empty()).unwrap_or("(no subject)");
        let named = strip(named);
        let mut sub = format!("{n} message{}", if n == 1 { "" } else { "s" });
        if !people.is_empty() {
            let first: Vec<&str> = people.into_iter().take(3).collect();
            sub.push_str(" \u{b7} ");
            sub.push_str(&first.join(", "));
        }
        if !org.is_empty() {
            sub.push_str(" \u{b7} ");
            sub.push_str(org);
        }
        let end = match dated.last() {
            Some((_, written, _)) if n > 1 => iso(written, Some(&mut self.notes.impossible)),
            _ => None,
        };
        let detail = record(vec![
            ("type", str_value("conversation")),
            ("subject", opt(subject)),
            ("messages", Value::Array(said_messages)),
        ]);
        // the event holds them from here
        b.release(held);
        self.add(
            Record {
                t: &t,
                kind,
                title: named,
                sub: Value::Str(sub),
                detail: Some(detail),
                end: end.as_deref(),
                key: hkey(&[&t, "conversation", named, org].map(Field::Text)),
                extra: Vec::new(),
            },
            b,
        )?;
        Ok(())
    }

    pub(super) fn letters(&mut self, file: &Object, b: &mut Budget) -> Result<(), Stop> {
        let departments = file.get("departments");
        let mut undated: Vec<String> = Vec::new();
        for letter in list(file.get("letters"))? {
            let letter = object(letter)?;
            let detail = dict(letter.get("detail"))?;
            let body = text(get(detail, "bodyHTML"))?;
            b.cells(body.len() / 64)?;
            // the words and their lines are as long as the letter
            b.hold(3 * body.len())?;
            let words = crate::read::html::strip(body);
            let titled = title(strip(&words));
            drop(words);
            b.release(3 * body.len());
            let date = text(letter.get("dateISO"))?;
            let t = iso(date, Some(&mut self.notes.impossible));
            let department = match letter.get("depId") {
                Some(Value::Array(_) | Value::Object(_)) => return Err(shape()),
                Some(Value::Str(id)) => dict(departments)?.and_then(|d| d.get(id.as_str())),
                _ => {
                    dict(departments)?;
                    None
                }
            };
            let department = dict(department)?.and_then(|d| d.get("name"));
            let Some(t) = t.filter(|t| !t.is_empty()) else {
                let named = match department {
                    _ if titled != "Letter" => &titled,
                    Some(Value::Str(name)) => name,
                    _ => "",
                };
                b.hold(block(named.len()) + 2 * size_of::<String>())?;
                undated.push(named.to_owned());
                continue;
            };
            let department = match department {
                None => Some(""),
                name => kept(name)?,
            };
            let print: String = Sha256::digest(body.as_bytes())
                .iter()
                .map(|byte| format!("{byte:02x}"))
                .collect();
            let key = hkey(&[&t, "letter", department.unwrap_or(""), &print].map(Field::Text));
            self.add(
                Record {
                    t: &t,
                    kind: "letter",
                    title: &titled,
                    sub: opt(department),
                    detail: Some(record(vec![
                        ("type", str_value("letter")),
                        ("html", str_value(body)),
                    ])),
                    end: None,
                    key,
                    extra: Vec::new(),
                },
                b,
            )?;
        }
        let n = undated.len();
        if n > 0 {
            let (s, were) = if n == 1 { ("", "was") } else { ("s", "were") };
            self.leave(
                Left {
                    said: Some(format!("{n} letter{s} had no date and {were} left out.")),
                    n,
                    one: "letter has no date",
                    many: "letters have no date",
                    so: CANT_BE_ADDED,
                    names: Names::Each(&undated),
                },
                b,
            )?;
        }
        Ok(())
    }

    /// documents/<file> and documents/<folder>/<file>, named <date>_<name>[_<n>].<ext>
    pub(super) fn documents(
        &mut self,
        upload: &Upload,
        root: &str,
        org: &str,
        b: &mut Budget,
    ) -> Result<(), Stop> {
        let folder = format!("{root}documents/");
        let mut skipped: Vec<&str> = Vec::new();
        for (rel, _) in upload.under(&folder) {
            b.cells(1 + rel.len() / 64)?;
            let Some(below) = rel.strip_prefix(&folder) else {
                continue;
            };
            if below.matches('/').count() > 1 {
                continue;
            }
            let base = rel.rsplit('/').next().unwrap_or(rel);
            let parts = document_name(base).filter(|(_, _, ext)| !ext.eq_ignore_ascii_case("json"));
            let Some((date, name, ext)) = parts else {
                if !pycompat::text::lower(rel).ends_with(".json") {
                    b.hold(2 * size_of::<&str>())?;
                    skipped.push(rel);
                }
                continue;
            };
            // a date that isn't on the calendar is said apart
            let Some(t) = iso(date, Some(&mut self.notes.impossible)) else {
                continue;
            };
            let mut sub = pycompat::text::upper(ext);
            if !org.is_empty() {
                sub.push_str(" \u{b7} ");
                sub.push_str(org);
            }
            let within = rel.get(root.len()..).unwrap_or(rel);
            self.add(
                Record {
                    t: &t,
                    kind: "document",
                    title: name,
                    sub: Value::Str(sub),
                    detail: Some(record(vec![
                        ("type", str_value("file")),
                        ("url", str_value(rel)),
                        ("ext", Value::Str(pycompat::text::lower(ext))),
                    ])),
                    end: None,
                    key: epic_document_id(within),
                    extra: Vec::new(),
                },
                b,
            )?;
        }
        let n = skipped.len();
        if n > 0 {
            let (s, werent, were) = if n == 1 {
                ("", "wasn", "was")
            } else {
                ("s", "weren", "were")
            };
            self.leave(
                Left {
                    said: Some(format!(
                        "{n} file{s} in {folder} {werent}'t named like an Epic export's documents (<date>_<name>.<ext>) \
                         and {were} left out."
                    )),
                    n,
                    one: "document's file name has no date",
                    many: "documents' file names have no date",
                    so: CANT_BE_ADDED,
                    names: Names::Files(&skipped),
                },
                b,
            )?;
        }
        Ok(())
    }
}

/// The date, name and extension of a document named as an export names one
fn document_name(base: &str) -> Option<(&str, &str, &str)> {
    let base = base.strip_suffix('\n').unwrap_or(base);
    let (head, ext) = base.rsplit_once('.')?;
    let word = |c: u8| c.is_ascii_alphanumeric() || c == b'_';
    if ext.is_empty() || !ext.bytes().all(word) {
        return None;
    }
    let (date, rest) = head.split_at_checked(10)?;
    let dashed = date.bytes().enumerate().all(|(at, c)| match at {
        4 | 7 => c == b'-',
        _ => c.is_ascii_digit(),
    });
    if !dashed {
        return None;
    }
    let rest = match rest.strip_prefix('T') {
        Some(time) => {
            let after =
                time.trim_start_matches(|c: char| c.is_ascii_digit() || c == ':' || c == 'Z');
            (after.len() < time.len()).then_some(after)?
        }
        None => rest,
    };
    let name = rest.strip_prefix('_')?;
    if name.is_empty() || name.contains('\n') {
        return None;
    }
    let numbered = name.rsplit_once('_').filter(|(before, n)| {
        !before.is_empty() && !n.is_empty() && n.bytes().all(|c| c.is_ascii_digit())
    });
    Some((date, numbered.map_or(name, |(before, _)| before), ext))
}
