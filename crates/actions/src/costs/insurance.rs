//! Insurance cards: each health plan, what its card says and a photo of each side
//!
//! A member ID is as good as a password at a front desk: an activity line says that a plan was added, changed or
//! removed, or which side a photo is of, and never its name or a number of it.

use std::collections::HashSet;
use std::io::{self, Read as _};
use std::sync::Arc;

use pycompat::date::Date;
use pycompat::json::{Object, Value, truthy};
use pycompat::text::{join_words, lower};
use records::costs::insurance as listed;
use records::import::{Open, OpenError};
use records::read::photo::{PhotoError, Removed, taken, taken_again};
use records::read::picture;
use records::snapshot::rows::{InsurancePlanRow, Rows};
use records::wall::{Look, Looked, WallError};
use store::activity::Action;
use store::error::StoreError;
use store::files::{self, Name};
use store::rows::entries::{InsurancePlan, insurance_plans as plans};
use store::rows::people::Role;
use store::rows::{ProfileId, versions};
use store::sealed::Kept;
use store::tx::{Read, Write};
use zeroize::Zeroizing;

use super::{Checked, Stamps, checked, dashed, gone, int, same, text};
use crate::call::{Call, who};
use crate::desk::Desk;
use crate::done::{ActionError, Done, Kind, readable, refused, wrong};
use crate::gate::{self, Need, object, ready};
use crate::settings::address;
use crate::uploads::back::{self, Back};
use crate::uploads::{Written, random_name};

/// The plans a profile keeps
const PLANS_MOST: usize = 10;
const PHONES_MOST: usize = 4;
/// The plan years, insurers and parts of the emergency card's line a plan names
const LINKS_MOST: usize = 20;
const NAME_MOST: usize = 120;
const ID_MOST: usize = 60;
const LABEL_MOST: usize = 40;
const NUMBER_MOST: usize = 40;
const WEBSITE_MOST: usize = 200;
const TABLE: &str = "insurance_plans";

const KINDS: &[&str] = &["medical", "dental", "vision", "pharmacy"];
const ORDERS: &[&str] = &["primary", "secondary"];
const RELATIONS: &[&str] = &["self", "spouse", "child", "other"];
/// What the emergency card's line says of a plan besides its name and numbers, in its order
const CARD_PARTS: [&str; 5] = ["kind", "holder", "rx", "payer", "phones"];
/// The rules an appeal of a claim from the plan counts its dates by
const APPEAL_RULES: &[&str] = &["aca", "medicare", "ma", "partd"];

const NO_PLAN: &str = "That plan isn't here any more.";
const NO_PHOTO: &str = "That photo isn't here.";

/// A side of a card
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Side {
    Front,
    Back,
}

impl Side {
    fn name(self) -> &'static str {
        match self {
            Side::Front => "front",
            Side::Back => "back",
        }
    }
}

/// A photo as it was kept
#[derive(Debug, PartialEq, Eq)]
pub struct Photo {
    /// jpeg, png or webp
    pub kind: &'static str,
    pub bytes: u64,
    /// What was taken out of it, in words
    pub removed: Vec<&'static str>,
}

// ------------------------------------------------------------ what was typed

/// A field's text, its spaces evened; "" for none
fn words(value: Option<&Value>, most: usize, what: &str) -> Result<String, ActionError> {
    let typed = match value {
        None | Some(Value::Null) => return Ok(String::new()),
        Some(Value::Str(typed)) => join_words(typed),
        Some(_) => return Err(wrong(format!("The {what} must be text."))),
    };
    if typed.chars().count() > most {
        return Err(wrong(format!(
            "The {what} can be at most {most} characters."
        )));
    }
    Ok(typed)
}

/// One of the words there are; "" for none
fn one_of(value: Option<&Value>, all: &[&str], what: &str) -> Result<Value, ActionError> {
    match value.filter(|value| truthy(value)) {
        None => Ok(text("")),
        Some(Value::Str(one)) if all.contains(&one.as_str()) => Ok(text(one)),
        Some(_) => Err(wrong(format!("That isn't a {what} this knows."))),
    }
}

fn list<'a>(value: Option<&'a Value>, what: &str) -> Result<&'a [Value], ActionError> {
    match value {
        None | Some(Value::Null) => Ok(&[]),
        Some(Value::Array(items)) if items.len() <= LINKS_MOST => Ok(items),
        Some(_) => Err(wrong(format!(
            "The {what} must be a list of at most {LINKS_MOST}."
        ))),
    }
}

/// A day; "" for none
fn day(value: Option<&Value>, what: &str) -> Result<String, ActionError> {
    let typed = words(value, 10, what)?;
    if !typed.is_empty() && (!dashed(&typed) || Date::parse(&typed).is_none()) {
        return Err(wrong(format!("The {what} must be a date (YYYY-MM-DD).")));
    }
    Ok(typed)
}

/// A plan's address, with https:// where it says none
fn website(value: Option<&Value>) -> Result<String, ActionError> {
    let typed = words(value, WEBSITE_MOST, "plan's website")?;
    if typed.is_empty() {
        return Ok(typed);
    }
    let starts = |with: &str| {
        let start = typed.get(..with.len());
        start.is_some_and(|start| start.eq_ignore_ascii_case(with))
    };
    let typed = match starts("http://") || starts("https://") {
        true => typed,
        false => format!("https://{typed}"),
    };
    let named = |url: &address::Url| {
        // a name or a password before the host
        let who = url.netloc.rsplit_once('@').map_or("", |(who, _)| who);
        url.hostname().contains('.') && matches!(who, "" | ":")
    };
    if typed.contains(' ') || !address::split(&typed).is_some_and(|url| named(&url)) {
        return Err(wrong(
            "The plan's website must be an address such as www.example.com.",
        ));
    }
    if typed.chars().count() > WEBSITE_MOST {
        return Err(wrong(format!(
            "The plan's website can be at most {WEBSITE_MOST} characters."
        )));
    }
    Ok(typed)
}

/// The numbers on a card, each with its label
fn phones(value: Option<&Value>) -> Result<Vec<Value>, ActionError> {
    let typed = match value.filter(|value| truthy(value)) {
        None => return Ok(Vec::new()),
        Some(Value::Array(phones)) => phones,
        Some(_) => return Err(wrong("The phone numbers must be a list.")),
    };
    let mut out = Vec::new();
    for phone in typed {
        let Value::Object(phone) = phone else {
            return Err(wrong("Each phone number must be an object."));
        };
        let label = words(phone.get("label"), LABEL_MOST, "phone number's label")?;
        let number = words(phone.get("number"), NUMBER_MOST, "phone number")?;
        if number.is_empty() {
            if label.is_empty() {
                continue;
            }
            return Err(wrong(format!(
                "Give the number for “{label}”, or leave its label empty."
            )));
        }
        let fits = |c: char| c.is_ascii_alphanumeric() || "+().,#*/- ".contains(c);
        if !number.chars().all(fits) {
            return Err(wrong(
                "A phone number can have digits, letters, spaces and + - ( ) . , # * / only.",
            ));
        }
        let phone = [("label", Value::Str(label)), ("number", Value::Str(number))];
        out.push(Value::Object(phone.into()));
    }
    if out.len() > PHONES_MOST {
        return Err(wrong(format!(
            "A plan can have at most {PHONES_MOST} phone numbers."
        )));
    }
    Ok(out)
}

/// A plan as it is kept, of what was typed
fn check(fields: &Object) -> Result<Object, ActionError> {
    let phones = phones(fields.get("phones"))?;
    let start = day(fields.get("start"), "start date")?;
    let end = day(fields.get("end"), "end date")?;
    if !start.is_empty() && !end.is_empty() && end < start {
        return Err(wrong("The end date can't be before the start date."));
    }
    let years = list(fields.get("years"), "plan years")?.iter();
    let years = years.map(|year| day(Some(year), "plan year's start"));
    let mut years = years.collect::<Result<Vec<_>, _>>()?;
    years.retain(|year| !year.is_empty());
    years.sort_unstable();
    years.dedup();
    let mut payers: Vec<String> = Vec::new();
    for payer in list(fields.get("payers"), "insurers of the claims")? {
        let payer = words(Some(payer), NAME_MOST, "insurer's name")?;
        if !payer.is_empty() && !payers.iter().any(|one| lower(one) == lower(&payer)) {
            payers.push(payer);
        }
    }
    let shown = list(fields.get("card"), "emergency card's parts")?;
    let card = CARD_PARTS.iter().map(|part| text(part));
    let card = card.filter(|part| shown.contains(part)).collect();
    let name = words(fields.get("name"), usize::MAX, "plan's name")?;
    if name.is_empty() {
        return Err(wrong("Give the plan's name."));
    }
    let word =
        |key: &str, most: usize, what: &str| words(fields.get(key), most, what).map(Value::Str);
    let texts = |all: Vec<String>| Value::Array(all.into_iter().map(Value::Str).collect());
    let one = |key: &str, all: &[&str], what: &str| one_of(fields.get(key), all, what);
    Ok(Object::from([
        ("name", word("name", NAME_MOST, "plan's name")?),
        ("member", word("member", ID_MOST, "member ID")?),
        ("group", word("group", ID_MOST, "group number")?),
        ("phones", Value::Array(phones)),
        ("kind", one("kind", KINDS, "plan type")?),
        ("order", one("order", ORDERS, "plan's order")?),
        ("holder", word("holder", NAME_MOST, "policyholder's name")?),
        (
            "relation",
            one("relation", RELATIONS, "relationship to the policyholder")?,
        ),
        ("start", Value::Str(start)),
        ("end", Value::Str(end)),
        ("rxbin", word("rxbin", ID_MOST, "RxBIN")?),
        ("rxpcn", word("rxpcn", ID_MOST, "RxPCN")?),
        ("rxgroup", word("rxgroup", ID_MOST, "RxGroup")?),
        ("payer", word("payer", ID_MOST, "payer ID")?),
        ("website", Value::Str(website(fields.get("website"))?)),
        ("years", texts(years)),
        ("payers", texts(payers)),
        ("card", Value::Array(card)),
        ("appeals", one("appeals", APPEAL_RULES, "rule for appeals")?),
    ]))
}

// ------------------------------------------------------------ the plans

/// A profile's plans as they are listed
pub struct Cards {
    /// In the order they were added: each with its fields, its version, and for each side the kind of its photo. One
    /// whose body can't be read has its `id`, its `rev` and `"unread": true` alone
    pub plans: Vec<Object>,
    /// How many of them can't be read: where there are any, the list doesn't say all that is kept
    pub unread: usize,
}

/// The profile's plans, those that can't be read told apart from the others
pub fn listing(d: &Desk, c: &Call<'_>, p: ProfileId) -> Result<Cards, ActionError> {
    d.see(c, p, Role::Viewer, |r| {
        let mut rows = Rows::default();
        for row in plans::of_profile(r, p)? {
            rows.insurance_plans.push(row_of(r, readable(row)?));
        }
        let versions = versions::of_table(r, p, TABLE)?;
        let rev = |table: records::Table, id| {
            let version = versions.of(table.0, id);
            version.unwrap_or_default().to_owned()
        };
        let mut plans = listed::listing(&rows, &rev);
        let mut unread = 0;
        for (row, plan) in rows.insurance_plans.iter().zip(&mut plans) {
            if !matches!(row.body, Value::Object(_)) {
                *plan = Object::from([
                    ("id", int(row.id)),
                    ("unread", Value::Bool(true)),
                    ("rev", plan.remove("rev").unwrap_or(Value::Null)),
                ]);
                unread += 1;
            }
        }
        Ok(Cards { plans, unread })
    })
}

/// A plan's row as the records take one, its body null where it can't be read
fn row_of(r: &Read<'_>, plan: InsurancePlan) -> InsurancePlanRow {
    let entry = plan.entry;
    let changed = entry.changed;
    let name = changed.as_ref().and_then(|by| by.name.as_deref());
    InsurancePlanRow {
        id: entry.id,
        profile_id: entry.profile,
        body: r.open(&entry.body).map_or(Value::Null, |body| body.0),
        front: plan.front.map(String::into_boxed_str),
        front_type: plan.front_type.map(String::into_boxed_str),
        back: plan.back.map(String::into_boxed_str),
        back_type: plan.back_type.map(String::into_boxed_str),
        created_by: entry.made.user,
        created_name: entry.made.name.into_boxed_str(),
        created: entry.made.at,
        changed_by: changed.as_ref().and_then(|by| by.user),
        changed_name: name.map(Box::from),
        changed: changed.as_ref().and_then(|by| by.at),
    }
}

/// Says what was done, and of a photo to which side: never a plan's name or a number of it
fn log(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    change: &str,
    side: Option<Side>,
) -> Result<(), ActionError> {
    let mut detail = Object::from([("change", text(change))]);
    if let Some(side) = side {
        detail.insert("side", text(side.name()));
    }
    gate::log(d, w, c, Some(p), Action::Insurance, &Value::Object(detail))
}

/// Adds a plan, and gives its number
pub fn add(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    fields: &Object,
) -> Result<Done<i64>, ActionError> {
    let body = ready(d, c, p, false, || check(fields))?;
    gate::act(d, c, Need::Role(p, Role::Editor), |w| {
        if plans::of_profile(w, p)?.count() >= PLANS_MOST {
            let words = format!("A profile can have at most {PLANS_MOST} insurance plans.");
            return Err(refused(Kind::Conflict, words));
        }
        let (by, name) = who(c);
        let new = plans::New {
            id: None,
            body: &Kept(Value::Object(body)),
            front: None,
            front_type: None,
            back: None,
            back_type: None,
            created_by: by,
            created_name: name,
            created: c.seconds(),
            changed_by: None,
            changed_name: None,
            changed: None,
        };
        let id = plans::insert(w, p, &new)?;
        log(d, w, c, p, "add", None)?;
        Ok(id)
    })
}

fn plan(
    w: &Write<'_>,
    p: ProfileId,
    id: i64,
    words: &'static str,
) -> Result<InsurancePlan, ActionError> {
    readable(plans::get(w, p, id))?.ok_or_else(|| gone(words))
}

/// Writes `changes` to a plan, changed by who asks
fn put<'g>(
    w: &Write<'_>,
    c: &Call<'g>,
    p: ProfileId,
    id: i64,
    mut changes: Vec<plans::Change<'g>>,
) -> Result<(), ActionError> {
    let (by, name) = who(c);
    changes.extend([
        plans::Change::ChangedBy(by),
        plans::Change::ChangedName(Some(name)),
        plans::Change::Changed(Some(c.seconds())),
    ]);
    plans::update(w, p, id, &changes)?;
    Ok(())
}

/// Replaces what a plan says; its photos stay. `was`: the version the page showed. Where `fields` say nothing of
/// `appeals`, as a page from before that field does, the plan's stay
pub fn change(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    id: i64,
    fields: &Object,
    was: Option<&str>,
) -> Result<Done<()>, ActionError> {
    let mut body = ready(d, c, p, false, || check(fields))?;
    gate::act(d, c, Need::Role(p, Role::Editor), |w| {
        let row = plan(w, p, id, NO_PLAN)?;
        same(w, p, TABLE, id, was)?;
        let had = object(w, &row.entry.body)?;
        if !fields.contains_key("appeals") {
            let kept = had.get("appeals").cloned();
            body.insert("appeals", kept.unwrap_or_else(|| text("")));
        }
        let body = Kept(Value::Object(body));
        put(w, c, p, id, vec![plans::Change::Body(&body)])?;
        log(d, w, c, p, "change", None)
    })
}

/// Removes a plan and its photos, their files once that is saved
pub fn remove(d: &Desk, c: &Call<'_>, p: ProfileId, id: i64) -> Result<Done<()>, ActionError> {
    ready(d, c, p, false, || Ok(()))?;
    gate::act(d, c, Need::Role(p, Role::Editor), |w| {
        let row = plan(w, p, id, NO_PLAN)?;
        plans::delete(w, p, id)?;
        for file in [row.front, row.back] {
            remove_after(d, w, p, file);
        }
        log(d, w, c, p, "delete", None)
    })
}

// ------------------------------------------------------------ the photos

/// Removes a photo's file once what is being written is saved
fn remove_after(d: &Desk, w: &Write<'_>, p: ProfileId, file: Option<String>) {
    if let Some(name) = file.as_deref().and_then(Name::parse) {
        w.remove_after(d.store().folder().card(p.0, &name));
    }
}

/// A picture that was sent, given to the helper
struct Sent(Zeroizing<Vec<u8>>);

impl Open for Sent {
    fn open(&self) -> Result<Box<dyn io::Read + '_>, OpenError> {
        Ok(Box::new(self.0.as_slice()))
    }

    fn size(&self) -> Result<u64, OpenError> {
        u64::try_from(self.0.len()).map_err(|_| OpenError::Unreadable)
    }

    fn read_at(&self, at: u64, to: &mut [u8]) -> Result<usize, OpenError> {
        let from = usize::try_from(at).ok().and_then(|at| self.0.get(at..)); // weakened: past its end there is nothing
        let mut from = from.unwrap_or_default();
        from.read(to).map_err(|_| OpenError::Unreadable)
    }
}

/// What the helper made of the picture, and what it took out of it. Checked again here: the picture is one whose notes
/// are out already, with no more blocks than the size it was sent at allows
fn looked(d: &Desk, sent: Vec<u8>) -> Result<(Vec<u8>, &'static str, Vec<Removed>), ActionError> {
    let size = sent.len();
    let most = size.saturating_add(64);
    let sent = Arc::new(Sent(Zeroizing::new(sent)));
    let over = || {
        let words = WallError::Refused.said(d.edition);
        refused(Kind::Unprocessable, words)
    };
    let (data, removed) = match d.helper().look(&[sent], Look::Picture) {
        Ok(Looked::Picture { data, removed, .. }) if data.len() <= most => (data, removed),
        Ok(_) => return Err(over()),
        Err(error) => {
            let kind = match &error {
                // in words of the program's own, whatever the reader says
                WallError::Said(said) => {
                    let all = [PhotoError::Heic, PhotoError::Gif];
                    let why = all.into_iter().find(|why| why.said() == said);
                    return Err(wrong(why.unwrap_or(PhotoError::NotAPhoto).said()));
                }
                WallError::Busy { .. } | WallError::GaveWay => Kind::Busy,
                WallError::Stopped => Kind::Conflict,
                WallError::TooBig(_)
                | WallError::Refused
                | WallError::Late
                | WallError::Crashed { .. } => return Err(over()),
            };
            return Err(refused(kind, error.said(d.edition)));
        }
    };
    match taken_again(&data, size) {
        Ok(again) if again.data == data => match type_of(again.kind) {
            Some(kind) => Ok((data, kind, removed)),
            None => Err(over()),
        },
        _ => Err(over()),
    }
}

fn type_of(kind: picture::Kind) -> Option<&'static str> {
    match kind {
        picture::Kind::Jpeg => Some("jpeg"),
        picture::Kind::Png => Some("png"),
        picture::Kind::Webp => Some("webp"),
        _ => None,
    }
}

fn removed_words(removed: Removed) -> &'static str {
    match removed {
        Removed::Location => "where it was taken (GPS location)",
        Removed::Camera => "the camera or phone it was taken with",
        Removed::Time => "when it was taken",
        Removed::Other => "other details saved in the file",
    }
}

/// Seals a photo into the profile's folder under a name of its own, which a row of the same write is to hold
fn keep(
    d: &Desk,
    p: ProfileId,
    made: &mut Written<'_>,
    data: &[u8],
) -> Result<String, ActionError> {
    let file = format!("{}.img", random_name()?);
    let name = Name::parse(&file).ok_or(StoreError::Constraint)?;
    let path = d.store().folder().card(p.0, &name);
    drop(made.make(&path)?);
    files::write_sealed(&path, d.store().keys(), data)?;
    Ok(file)
}

/// Puts a photo on a side of a plan's card, in place of the one there, whose file goes once that is saved. `from` is
/// the picture, read no further than a byte past the most a photo may be
pub fn photo(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    id: i64,
    side: Side,
    from: &mut dyn io::Read,
) -> Result<Done<Photo>, ActionError> {
    let sent = ready(d, c, p, false, || {
        let most = d.photo_limit();
        let mut sent = Vec::new();
        let read = from.take(most.saturating_add(1)).read_to_end(&mut sent);
        read.map_err(StoreError::from)?;
        if u64::try_from(sent.len()).is_ok_and(|size| size <= most) {
            return Ok(sent);
        }
        let most = most >> 20;
        let words = format!("That photo is too big: a photo can be at most {most} MB.");
        Err(refused(Kind::TooBig, words))
    })?;
    if sent.is_empty() {
        return Err(wrong("That file is empty."));
    }
    let (data, kind, removed) = looked(d, sent)?;
    gate::act(d, c, Need::Role(p, Role::Editor), |w| {
        let row = plan(w, p, id, NO_PLAN)?;
        let mut made = Written::of(w);
        let file = keep(d, p, &mut made, &data)?;
        let (named, old) = match side {
            Side::Front => (
                vec![
                    plans::Change::Front(Some(&file)),
                    plans::Change::FrontType(Some(kind)),
                ],
                row.front,
            ),
            Side::Back => (
                vec![
                    plans::Change::Back(Some(&file)),
                    plans::Change::BackType(Some(kind)),
                ],
                row.back,
            ),
        };
        put(w, c, p, id, named)?;
        remove_after(d, w, p, old);
        log(d, w, c, p, "photo", Some(side))?;
        Ok(Photo {
            kind,
            bytes: u64::try_from(data.len()).unwrap_or(u64::MAX),
            removed: removed.into_iter().map(removed_words).collect(),
        })
    })
}

/// Takes the photo off a side of a plan's card, its file once that is saved
pub fn photo_off(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    id: i64,
    side: Side,
) -> Result<Done<()>, ActionError> {
    ready(d, c, p, false, || Ok(()))?;
    gate::act(d, c, Need::Role(p, Role::Editor), |w| {
        let row = plan(w, p, id, NO_PHOTO)?;
        let (none, old) = match side {
            Side::Front => (
                vec![plans::Change::Front(None), plans::Change::FrontType(None)],
                row.front,
            ),
            Side::Back => (
                vec![plans::Change::Back(None), plans::Change::BackType(None)],
                row.back,
            ),
        };
        if old.as_deref().is_none_or(str::is_empty) {
            return Err(gone(NO_PHOTO));
        }
        put(w, c, p, id, none)?;
        remove_after(d, w, p, old);
        log(d, w, c, p, "photo.delete", Some(side))
    })
}

// ------------------------------------------------------------ an export's

/// An export's plans, checked before anything of it is written
pub(crate) fn check_back(entries: &[Value]) -> Result<Checked<'_>, ActionError> {
    checked(
        entries,
        ("insurance plan", "A plan must be an object."),
        check,
    )
}

/// A plan's name and member ID, which tell it from another
fn known_by(body: &Object) -> (String, String) {
    let held = |key: &str| match body.get(key) {
        Some(Value::Str(held)) => held.clone(),
        _ => String::new(),
    };
    (held("name"), held("member"))
}

/// Puts an export's plans back with their photos: one of the name and member ID of a plan here is left as it is here.
/// That the records changed is for the load to say, once
pub(crate) fn load_back(
    w: &Write<'_>,
    b: &mut Back<'_>,
    plans_of: &Checked<'_>,
) -> Result<(), ActionError> {
    let mut here = HashSet::new();
    for row in plans::of_profile(w, b.p)? {
        here.insert(known_by(&object(w, &readable(row)?.entry.body)?));
    }
    for (entry, body) in plans_of {
        let known = known_by(body);
        if here.contains(&known) {
            b.counts.add("here", 1);
            continue;
        }
        if here.len() >= PLANS_MOST {
            return Err(wrong(format!(
                "The export's insurance plans would make more than {PLANS_MOST} for this profile."
            )));
        }
        here.insert(known);
        let front = photo_back(b, entry, Side::Front)?;
        let back = photo_back(b, entry, Side::Back)?;
        let stamps = Stamps::of(entry);
        let made = stamps.made(b.c);
        let new = plans::New {
            id: None,
            body: &Kept(Value::Object(body.clone())),
            front: front.as_ref().map(|(file, _)| file.as_str()),
            front_type: front.as_ref().map(|(_, kind)| *kind),
            back: back.as_ref().map(|(file, _)| file.as_str()),
            back_type: back.as_ref().map(|(_, kind)| *kind),
            created_by: made.user,
            created_name: made.name,
            created: made.at,
            changed_by: None,
            changed_name: made.changed_name,
            changed: made.changed,
        };
        plans::insert(w, b.p, &new)?;
        b.counts.add("insurance", 1);
    }
    Ok(())
}

/// The photo an export names for a side of a plan's card, kept without its notes: its file's name and its kind. None for
/// one the loader doesn't hand over, which is counted
fn photo_back(
    b: &mut Back<'_>,
    entry: &Value,
    side: Side,
) -> Result<Option<(String, &'static str)>, ActionError> {
    let name = match entry {
        Value::Object(entry) => entry.get(side.name()),
        _ => None,
    };
    let Some(Value::Str(name)) = name.filter(|name| truthy(name)) else {
        return Ok(None);
    };
    let sent = match (b.photo)(name) {
        back::Photo::Picture(sent) => sent,
        back::Photo::Missing | back::Photo::Refused(_) => {
            b.counts.add("photos_missing", 1);
            return Ok(None);
        }
    };
    let what = format!("A photo of an insurance card in the export ({name})");
    if u64::try_from(sent.len()).map_or(true, |size| size > b.d.photo_limit()) {
        return Err(wrong(format!("{what} is larger than this server keeps.")));
    }
    let clean =
        taken(&sent).map_err(|why| wrong(format!("{what} can't be kept: {}", why.said())))?;
    let kind = type_of(clean.kind).ok_or(ActionError::Unreadable)?;
    let file = keep(b.d, b.p, b.files, &clean.data)?;
    b.counts.add("photos", 1);
    Ok(Some((file, kind)))
}
