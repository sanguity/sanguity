//! Communications, put together into conversations: the messages that answer one another, each a `message` event

use std::collections::HashMap;

use indexmap::IndexMap;
use pycompat::json::{Object, Value};

use super::load::Hit;
use super::parse::{
    Event, Joined, Parse, field, items, looped, object, objects, shape, size, text, words,
};
use super::value::{at, is_true};
use crate::import::ccda::heap;
use crate::import::limits::RESULT_BYTES;
use crate::import::{Budget, Stop};

/// The code system of Sanguity's own export that says what kind of record something was shown as
const KIND: &str =
    "https://github.com/sanguity/sanguity/blob/main/docs/fhir-export.md#record-kinds";
const KINDS: [&str; 3] = ["message", "appt_msg", "auto_msg"];

/// A Communication, set aside until all are read
pub(super) fn note<'s>(p: &mut Parse<'s>, hit: Hit<'s>, b: &mut Budget) -> Result<(), Stop> {
    let status = field(p.object(hit)?, "status");
    if *status != text("entered-in-error") && *status != text("not-done") {
        b.hold(size_of::<Hit>())?;
        p.clinical.messages.push(hit);
    }
    Ok(())
}

/// The Communication this one answers, the first of those it names that is one
fn answered<'s>(p: &Parse<'s>, hit: Hit<'s>, b: &mut Budget) -> Result<Option<Hit<'s>>, Stop> {
    let o = p.object(hit)?;
    b.cells(size(o))?;
    for reference in looped(o, "inResponseTo")?.0 {
        if let Some(found) = p.get_of(reference, hit, &["Communication"])? {
            return Ok(Some(found));
        }
    }
    Ok(None)
}

/// What is held for each message while its conversation's first is worked out
const FIRST: usize = 4 * size_of::<(Hit, Hit)>();

/// The first message of each conversation, worked out once for each message
#[derive(Default)]
struct Firsts<'s>(HashMap<Hit<'s>, Hit<'s>>);

impl<'s> Firsts<'s> {
    /// The message that the answers lead back to from `start`: the one that answers nothing, or in a circle the one
    /// before the first met twice
    fn of(&mut self, p: &Parse<'s>, start: Hit<'s>, b: &mut Budget) -> Result<Hit<'s>, Stop> {
        let mut path: Vec<Hit<'s>> = Vec::new();
        let mut places: HashMap<Hit<'s>, usize> = HashMap::new();
        let mut next = start;
        let (first, circle) = loop {
            b.cells(1)?;
            if let Some(&first) = self.0.get(&next) {
                break (first, path.len());
            }
            if let Some(&met) = places.get(&next) {
                break (*path.last().ok_or_else(shape)?, met);
            }
            b.hold(FIRST)?;
            places.insert(next, path.len());
            path.push(next);
            match answered(p, next, b)? {
                Some(found) => next = found,
                None => break (next, path.len()),
            }
        };
        // one in the circle leads back to the one before it
        for (at, &message) in path.iter().enumerate() {
            let before = path.get(at.wrapping_sub(1)).filter(|_| at > circle);
            self.0.insert(message, before.copied().unwrap_or(first));
        }
        Ok(self.0.get(&start).copied().unwrap_or(first))
    }
}

/// Who a message is from
fn sender<'s>(p: &Parse<'s>, o: &Object, hit: Hit<'s>, b: &mut Budget) -> Result<Value, Stop> {
    let reference = field(o, "sender");
    if p.get_of(reference, hit, &["Patient"])?.is_some() {
        return Ok(text("You"));
    }
    p.name(reference, hit, b)
}

/// One message as its conversation lists it, and its time, none where it has none
fn row<'s>(
    p: &mut Parse<'s>,
    hit: Hit<'s>,
    b: &mut Budget,
) -> Result<Option<(String, Value)>, Stop> {
    let o = p.object(hit)?;
    b.cells(size(o))?;
    let from = sender(p, o, hit, b)?;
    let mut body = Joined::default();
    items(field(o, "payload"), b, |x, b| {
        if let Value::Object(x) = x {
            body.push(field(x, "contentString"), false, b)?;
        }
        Ok(true)
    })?;
    let body = body.join("\n\n", b);
    let given = at(o, "sent").unwrap_or_else(|| field(o, "received"));
    let Some(t) = p.iso(given, b)? else {
        return Ok(None);
    };
    let row = object([
        ("from", from),
        ("t", text(&t)),
        ("body", Value::Str(body)),
        ("att", Value::Array(Vec::new())),
    ]);
    Ok(Some((t, Value::Object(row))))
}

/// The kind Sanguity's own export says the conversation was shown as
fn kind_of(o: &Object) -> Result<&'static str, Stop> {
    for category in objects(o, "category")? {
        for coding in objects(category, "coding")? {
            if field(coding, "system") != &text(KIND) {
                continue;
            }
            match field(coding, "code") {
                Value::Array(_) | Value::Object(_) => return Err(shape()),
                Value::Str(code) => {
                    if let Some(kind) = KINDS.iter().find(|kind| *kind == code) {
                        return Ok(kind);
                    }
                }
                _ => {}
            }
        }
    }
    Ok("message")
}

/// An event for each conversation, once every message is read
pub(super) fn conversations(p: &mut Parse, b: &mut Budget) -> Result<(), Stop> {
    let messages = std::mem::take(&mut p.clinical.messages);
    let mut firsts = Firsts::default();
    let mut threads: IndexMap<Hit, Vec<Hit>> = IndexMap::new();
    for hit in messages {
        let first = firsts.of(p, hit, b)?;
        b.hold(2 * size_of::<(Hit, Vec<Hit>)>())?;
        threads.entry(first).or_default().push(hit);
    }
    b.release(firsts.0.len() * FIRST);
    for (first, messages) in threads {
        let mut rows = Vec::new();
        let mut held = 0;
        for hit in messages {
            if let Some((t, row)) = row(p, hit, b)? {
                let bytes = heap(&row) + RESULT_BYTES;
                b.hold(bytes)?;
                held += bytes;
                rows.push((t, row));
            }
        }
        rows.sort_by(|a, b| a.0.cmp(&b.0));
        b.release(held);
        let Some(t) = rows.first().map(|(t, _)| t.clone()) else {
            continue;
        };
        let root = p.object(first)?;
        b.cells(size(root))?;
        let kind = kind_of(root)?;
        let topic = words(field(root, "topic"))?;
        let title = if is_true(topic) {
            topic.clone()
        } else {
            text("Message")
        };
        let n = rows.len();
        let s = if n == 1 { "" } else { "s" };
        let rows = Value::Array(rows.into_iter().map(|(_, row)| row).collect());
        let detail = object([("type", text("conversation")), ("messages", rows)]);
        let key = p.key(first, b)?;
        p.add(
            Event {
                t: &t,
                kind,
                title: &title,
                sub: format!("{n} message{s}"),
                detail,
                end: None,
                extra: Vec::new(),
                key,
            },
            b,
        )?;
    }
    Ok(())
}
