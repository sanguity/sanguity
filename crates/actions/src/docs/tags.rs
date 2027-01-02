//! The profile's tags for documents (0.4.2's `doccat.py`): made, changed, deleted, and brought back by the undo a
//! deletion gave

use std::collections::{HashMap, HashSet};
use std::fmt;
use std::ops::Deref;

use pycompat::json::{Int, Object, Style, Value, write};
use pycompat::text::casefold;
use records::docs::catalogue::{MAX_TAGS, NO_TAG, NOTHING, Tag, tag_colour, tag_name};
use records::docs::change::{tagged, tags_of, untagged};
use store::rows::ProfileId;
use store::rows::documents::tag_had;
use store::rows::entries::{doc_catalog, doc_tags};
use store::rows::people::Role;
use store::tx::{Read, Write};
use vault::password::Pepper;

use super::catalogue::{
    TAG, act, int, log, object, read, refusal, rewrite, rows, said, seal, text, unseal,
};
use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Done, Kind, Said};

const FORGED: &str = "That Undo isn't the one this tag's deletion gave, so nothing was changed.";

/// The profile's tags, as they are stored
pub(super) fn held(r: &Read<'_>, p: ProfileId) -> Result<Vec<Tag>, ActionError> {
    doc_tags::of_profile(r, p)?
        .map(|row| {
            let row = row?;
            Ok(Tag {
                id: row.id,
                name: read(r, &row.name)?.into(),
                colour: row.colour,
            })
        })
        .collect()
}

/// The profile's tags by name, capitals ignored, each with how many documents hold it
pub fn list(d: &Desk, c: &Call<'_>, p: ProfileId) -> Result<Vec<Object>, ActionError> {
    d.see(c, p, Role::Viewer, |r| {
        let mut tags = held(r, p)?;
        tags.sort_by_cached_key(|tag| (casefold(&tag.name), tag.id));
        let mut counts: HashMap<i64, i64> = HashMap::new();
        for row in rows(r, p)? {
            let held: HashSet<i64> = tags_of(&row.body).into_iter().collect();
            for tag in held {
                *counts.entry(tag).or_default() += 1;
            }
        }
        let write = |tag: &Tag| {
            let mut out = Tag::write(tag);
            let count = counts.get(&tag.id).copied().unwrap_or_default();
            out.insert("count", int(count));
            out
        };
        Ok(tags.iter().map(write).collect())
    })
}

/// The tag `id` of the profile; the same words for one that isn't there and another profile's
fn one(r: &Read<'_>, p: ProfileId, id: i64) -> Result<Tag, ActionError> {
    let row = doc_tags::get(r, p, id)?.ok_or_else(|| said(Kind::Gone, NO_TAG))?;
    Ok(Tag {
        id,
        name: read(r, &row.name)?.into(),
        colour: row.colour,
    })
}

/// The tag of that name, capitals ignored, other than `but`
fn named(
    r: &Read<'_>,
    p: ProfileId,
    name: &str,
    but: Option<i64>,
) -> Result<Option<Tag>, ActionError> {
    let name = casefold(name);
    let mut all = held(r, p)?.into_iter();
    Ok(all.find(|tag| Some(tag.id) != but && casefold(&tag.name) == name))
}

fn already(name: &str) -> ActionError {
    Said::new(Kind::Wrong, format!("There's a tag named {name} already.")).into()
}

/// A new tag of a checked name and colour, within what a profile has; `id`: the number it had
pub(super) fn insert(
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    name: &str,
    colour: i64,
    id: Option<i64>,
) -> Result<Tag, ActionError> {
    if doc_tags::of_profile(w, p)?.count() >= MAX_TAGS {
        return Err(said(Kind::Wrong, "A profile has at most 200 tags."));
    }
    let new = doc_tags::New {
        id,
        name: &name.to_owned(),
        colour,
        created: c.seconds(),
    };
    let id = doc_tags::insert(w, p, &new)?;
    w.bump(p)?;
    Ok(Tag {
        id,
        name: name.into(),
        colour,
    })
}

/// A tag made
pub fn make(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    name: &str,
    colour: i64,
) -> Result<Done<Tag>, ActionError> {
    act(d, c, p, |w| {
        let name = tag_name(Some(&text(name))).map_err(refusal)?;
        let colour = tag_colour(Some(&int(colour))).map_err(refusal)?;
        if named(w, p, &name, None)?.is_some() {
            return Err(already(&name));
        }
        let tag = insert(w, c, p, &name, colour, None)?;
        log(d, w, c, p, "tag", 1, None)?;
        Ok(tag)
    })
}

/// A tag renamed, recoloured or both; what is none is kept
pub fn change(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    id: i64,
    name: Option<&str>,
    colour: Option<i64>,
) -> Result<Done<Tag>, ActionError> {
    act(d, c, p, |w| {
        let mut tag = one(w, p, id)?;
        if name.is_none() && colour.is_none() {
            return Err(said(Kind::Wrong, NOTHING));
        }
        if let Some(name) = name {
            let name = tag_name(Some(&text(name))).map_err(refusal)?;
            if named(w, p, &name, Some(id))?.is_some() {
                return Err(already(&name));
            }
            tag.name = name.into();
        }
        if let Some(colour) = colour {
            tag.colour = tag_colour(Some(&int(colour))).map_err(refusal)?;
        }
        let name = tag.name.to_string();
        let changes = [
            doc_tags::Change::Name(&name),
            doc_tags::Change::Colour(tag.colour),
        ];
        doc_tags::update(w, p, id, &changes)?;
        w.bump(p)?;
        log(d, w, c, p, "tag", 1, None)?;
        Ok(tag)
    })
}

/// What an undo of the tag's deletion is signed with besides its rows
fn head(p: ProfileId, id: i64, name: &str, colour: i64) -> String {
    let style = Style {
        ascii: false,
        sort_keys: false,
        compact: true,
    };
    let of = vec![int(p.0), int(id), text(name), int(colour)];
    write(&Value::Array(of), style)
}

fn ids(list: &[i64]) -> Value {
    Value::Array(list.iter().copied().map(int).collect())
}

/// What brings a deleted tag back, as it is sent. It holds the tag's name and what signs it, so nothing that prints it
/// shows more than what it is
#[derive(Clone, PartialEq)]
pub struct Deleted(pub Object);

impl Deref for Deleted {
    type Target = Object;

    fn deref(&self) -> &Object {
        &self.0
    }
}

impl fmt::Debug for Deleted {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Deleted")
    }
}

/// A tag deleted and taken off every document that has it, which files none. Gives its undo, what [`restore`] takes:
/// the tag, the rows that had it and what signs them
pub fn delete(d: &Desk, c: &Call<'_>, p: ProfileId, id: i64) -> Result<Done<Deleted>, ActionError> {
    act(d, c, p, |w| {
        let tag = one(w, p, id)?;
        let mut docs = Vec::new();
        for row in rows(w, p)? {
            if let Some(body) = untagged(&row.body, id) {
                rewrite(w, p, row.id, body)?;
                docs.push(row.id);
            }
        }
        doc_tags::delete(w, p, id)?;
        w.bump(p)?;
        log(d, w, c, p, "tag", 1, None)?;
        let pepper: &Pepper = d.ctx(c).pepper;
        let list = super::catalogue::compact(&ids(&docs));
        let sign = seal(pepper, TAG, &head(p, id, &tag.name, tag.colour), &list);
        let mut undo = Tag::write(&tag);
        undo.insert("docs", ids(&docs));
        undo.insert("sig", Value::Str(sign));
        Ok(Deleted(undo))
    })
}

/// The rows a deletion's undo was signed with; none for an undo that isn't this profile's own, or was altered
fn signed(pepper: &Pepper, p: ProfileId, undo: &Object) -> Option<Vec<i64>> {
    let (Some(Value::Str(sign)), Some(Value::Str(name))) = (undo.get("sig"), undo.get("name"))
    else {
        return None;
    };
    let (Some(Value::Int(Int::Small(id))), Some(Value::Int(Int::Small(colour)))) =
        (undo.get("id"), undo.get("colour"))
    else {
        return None;
    };
    if sign.matches('.').count() != 1 {
        return None;
    }
    match unseal(pepper, TAG, &head(p, *id, name, *colour), sign)? {
        Value::Array(rows) => Some(numbers(&rows)),
        _ => None,
    }
}

fn numbers(list: &[Value]) -> Vec<i64> {
    let number = |id: &Value| match id {
        Value::Int(Int::Small(id)) => Some(*id),
        _ => None,
    };
    list.iter().filter_map(number).collect()
}

/// A deleted tag back with its number, its name and its colour, and last on those of its documents that are still here.
/// `id`: the tag the address names
pub fn restore(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    id: i64,
    undo: &Object,
) -> Result<Done<Tag>, ActionError> {
    act(d, c, p, |w| {
        if undo.get("id") != Some(&int(id)) {
            return Err(said(Kind::Wrong, NO_TAG));
        }
        let Some(Value::Array(sent)) = undo.get("docs") else {
            return Err(said(Kind::Wrong, NOTHING));
        };
        // a number no tag ever had, and one another profile's tag has, read the same
        if !tag_had(w, p, id)? {
            return Err(said(Kind::Gone, NO_TAG));
        }
        let name = tag_name(undo.get("name")).map_err(refusal)?;
        let colour = tag_colour(undo.get("colour")).map_err(refusal)?;
        let since = named(w, p, &name, None)?;
        if since.is_some() || doc_tags::get(w, p, id)?.is_some() {
            let name = since.map_or(name, |tag| tag.name.into());
            let words = format!("A tag named {name} was made since, so this one can't come back.");
            return Err(Said::new(Kind::Conflict, words).into());
        }
        let tag = insert(w, c, p, &name, colour, Some(id))?;
        let forged = || said(Kind::Wrong, FORGED);
        let mut signed = signed(d.ctx(c).pepper, p, undo).ok_or_else(forged)?;
        signed.sort_unstable();
        signed.dedup();
        for id in numbers(sent) {
            // a row of the profile's that never held it
            if signed.binary_search(&id).is_err() && doc_catalog::get(w, p, id)?.is_some() {
                return Err(forged());
            }
        }
        for row in signed {
            if let Some(row) = doc_catalog::get(w, p, row)?
                && let Some(body) = tagged(&object(w, &row.body)?, id)
            {
                rewrite(w, p, row.id, body)?;
            }
        }
        log(d, w, c, p, "tag", 1, None)?;
        Ok(tag)
    })
}
