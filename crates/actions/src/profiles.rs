//! Profiles made, renamed, deleted and emptied

use std::path::{Path, PathBuf};

use pycompat::json::{self, Int, Object, Value};
use pycompat::text::{casefold, is_space, join_words, nfkc, strip};
use records::Edition;
use records::texts::words::line;
use store::activity::Action;
use store::files::{Name, make_folders};
use store::profiles::{highest_folder, profile_number};
use store::rows::access;
use store::rows::install::job_queue;
use store::rows::people::{Role, memberships, profiles};
use store::rows::records::own_labmaps;
use store::rows::{ProfileId, UserId};
use store::tx::{Read, Write};

use crate::access::{Receiver, receiver};
use crate::call::{By, Call};
use crate::desk::{Desk, same_path, tell};
use crate::done::{ActionError, Denied, Done, JobId, Kind, Said};
use crate::ears::Heard;
use crate::gate::{self, Need};
use crate::seen;
use crate::settings;

/// The most characters of a profile's name
const MOST: usize = 80;

const ONLY_ADMINS: &str =
    "On this server only an admin can create a profile: ask one to make it and share it with you.";

/// The slots the receiver is asked to delete, each with a word that says it is asked again
const DELETED: &str = "watch_deleted";

/// When the install's own secret stopped being taken
const RETIRED: &str = "watch_legacy_retired";

/// `text` without the characters that turn the direction text is shown in (`bidi.strip`)
fn undirected(text: &str) -> String {
    let direction = |c: &char| matches!(c, '\u{61c}' | '\u{200e}' | '\u{200f}' | '\u{202a}'..='\u{202e}' | '\u{2066}'..='\u{2069}');
    text.chars().filter(|c| !direction(c)).collect()
}

/// A name as a person gave it, made ready to save (`main._profile_name`)
fn checked(d: &Desk, name: &str) -> Result<String, ActionError> {
    let name = undirected(name);
    let name = strip(&name);
    let long = name.chars().count() > MOST;
    if name.is_empty() || long {
        let words = match d.edition {
            Edition::Server => "Profile names are 1 to 80 characters.",
            Edition::Phone if long => "That name is too long. 80 characters at most.",
            Edition::Phone => "Type a name.",
        };
        return Err(Said::new(Kind::Wrong, words).into());
    }
    Ok(name.to_owned())
}

/// Whether the character shows as nothing: Unicode 15's format characters, and the letters and signs that are blank
fn unseen(c: char) -> bool {
    matches!(c,
        '\u{ad}' | '\u{34f}' | '\u{600}'..='\u{605}' | '\u{61c}' | '\u{6dd}' | '\u{70f}' | '\u{890}'..='\u{891}'
        | '\u{8e2}' | '\u{115f}' | '\u{1160}' | '\u{180e}' | '\u{200b}'..='\u{200f}' | '\u{202a}'..='\u{202e}'
        | '\u{2060}'..='\u{2064}' | '\u{2066}'..='\u{206f}' | '\u{2800}' | '\u{3164}' | '\u{feff}' | '\u{ffa0}'
        | '\u{fff9}'..='\u{fffb}' | '\u{110bd}' | '\u{110cd}' | '\u{13430}'..='\u{1343f}'
        | '\u{1bca0}'..='\u{1bca3}' | '\u{1d173}'..='\u{1d17a}' | '\u{e0001}' | '\u{e0020}'..='\u{e007f}')
}

/// What two names that look alike have the same of (`phone_more.own_name`)
fn alike(name: &str) -> String {
    let joined = join_words(&nfkc(&undirected(name)));
    let shown: String = joined.chars().filter(|c| !unseen(*c)).collect();
    join_words(&casefold(&shown))
}

/// A phone's profiles are told apart by their names alone: `name` is refused where another than `of` has one that
/// looks the same, with one that is free
fn own_name(
    r: &Read<'_>,
    name: &str,
    of: Option<ProfileId>,
    kind: Kind,
) -> Result<(), ActionError> {
    let wanted = alike(name);
    if wanted.is_empty() {
        return Err(Said::new(Kind::Wrong, "Type a name.").into());
    }
    let all = profiles::names(r)?;
    let mut taken = Vec::new();
    for (p, had) in all {
        let Some(had) = had else { continue };
        if Some(p) == of {
            if alike(&had) == wanted {
                return Ok(());
            }
        } else {
            taken.push((alike(&had), had));
        }
    }
    let Some((_, had)) = taken.iter().rev().find(|(same, _)| *same == wanted) else {
        return Ok(());
    };
    let had = line(had);
    let letters = ('B'..='Z').map(|letter| format!(" {letter}."));
    let numbers = (2..taken.len().saturating_add(3)).map(|number| format!(" {number}"));
    let free = letters.chain(numbers).find_map(|end| {
        let room = MOST.saturating_sub(end.chars().count());
        let first: String = had.chars().take(room).collect();
        let other = format!("{}{end}", first.trim_end_matches(is_space));
        let same = alike(&other);
        (!taken.iter().any(|(taken, _)| *taken == same)).then_some(other)
    });
    let article = match had.chars().next().map(|c| c.to_ascii_uppercase()) {
        Some('A' | 'E' | 'I' | 'O') => "an",
        _ => "a",
    };
    let words = format!(
        "There's already {article} {had} on this phone. Give this one another name, like “{}”.",
        free.unwrap_or_default()
    );
    Err(Said::new(kind, words).into())
}

/// The highest number that a profile's folder, or the receiver's slot of one that was deleted, is named by: a new
/// profile given it would read what is kept there (`watch_keys.leftover_ids`)
fn left_over(d: &Desk, w: &Write<'_>) -> Result<i64, ActionError> {
    let summaries = d.summary().and_then(|summary| summary.parent());
    let folders = [
        Some(d.store().folder().data()),
        d.receiver(),
        d.receiver_own(),
        summaries,
    ];
    let folders = folders.into_iter().flatten().map(highest_folder);
    let slots = deleted(w)?;
    let slots = slots.iter().filter_map(|(slot, _)| profile_number(slot));
    Ok(folders.chain(slots).max().unwrap_or(0))
}

/// [`DELETED`], empty where what is kept doesn't read
fn deleted(r: &Read<'_>) -> Result<Object, ActionError> {
    let kept = match r.meta(DELETED) {
        Ok(kept) => kept,
        Err(store::error::StoreError::Body { .. }) => None,
        Err(error) => return Err(error.into()),
    };
    let options = json::Options {
        max_depth: 8,
        keep_decimals: false,
    };
    let read = kept.and_then(|kept| json::read(&kept, &options).ok()); // weakened: as none
    Ok(match read.map(|read| read.value) {
        Some(Value::Object(slots)) => slots,
        _ => Object::new(),
    })
}

/// Who may make a profile: anyone signed in where the install has it so, else an admin; no one in a demo
fn may_create(d: &Desk, c: &Call<'_>, w: &Write<'_>) -> Result<(), ActionError> {
    let By::Person { user, session, .. } = c.by else {
        return Ok(());
    };
    if d.edition == Edition::Phone {
        return Ok(());
    }
    let everyone = Value::Str("everyone".to_owned());
    if !d.demo
        && (access::full_admin(w, user, session)?
            || settings::install_value(d, w, "security.profiles") == Some(everyone))
    {
        return Ok(());
    }
    Err(Said::new(Kind::Forbidden, ONLY_ADMINS).into())
}

pub fn create(
    d: &Desk,
    c: &Call<'_>,
    name: &str,
    owner: UserId,
) -> Result<Done<ProfileId>, ActionError> {
    gate::act(d, c, Need::Own(owner), |w| {
        may_create(d, c, w)?;
        let name = checked(d, name)?;
        if d.edition == Edition::Phone {
            own_name(w, &name, None, Kind::Conflict)?;
        }
        let p = create_in(d, w, c, &name, owner)?;
        gate::log(d, w, c, Some(p), Action::Create, &Value::Null)?;
        Ok(p)
    })
}

pub fn rename(d: &Desk, c: &Call<'_>, p: ProfileId, name: &str) -> Result<Done<()>, ActionError> {
    let done = gate::act(d, c, Need::Role(p, Role::Owner), |w| {
        let name = checked(d, name)?;
        let about = profiles::about(w, p)?.ok_or(Denied::NoProfile)?;
        if about.name.as_deref() == Some(name.as_str()) {
            return Ok(());
        }
        if d.edition == Edition::Phone {
            own_name(w, &name, Some(p), Kind::Wrong)?;
        }
        profiles::update(w, p, &[profiles::Change::Name(&name)])?;
        let mut detail = Object::new();
        detail.insert("from", about.name.map_or(Value::Null, Value::Str));
        detail.insert("to", Value::Str(name));
        gate::log(d, w, c, Some(p), Action::Rename, &Value::Object(detail))
    })?;
    if done.changed {
        d.forget(p);
    }
    Ok(done)
}

/// What went with a deleted profile that its deleter is told of
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Deleted {
    /// It had the setup build's records, which no longer come back at a start
    pub unlinked_build: bool,
    /// The lab-name matches its reviews had made
    pub lab_matches: usize,
}

/// Whether a row's summary is the file at `path`
fn names(file: Option<&str>, path: Option<&Path>) -> bool {
    let pair = file.zip(path);
    pair.is_some_and(|(file, path)| same_path(Path::new(file), path))
}

/// The slot at the receiver that is the profile's: its row's, else the install's own for the first profile that reads
/// the summary in no profile's folder, else its number
fn slot_of(d: &Desk, r: &Read<'_>, p: ProfileId) -> Result<String, ActionError> {
    if let Receiver::Held { slot, .. } = receiver(r, p)? {
        return Ok(slot);
    }
    let files = profiles::watch_files(r)?;
    let first = files
        .iter()
        .find(|(_, file)| names(file.as_deref(), d.summary()));
    Ok(match first {
        Some((first, _)) if *first == p => String::new(),
        _ => p.0.to_string(),
    })
}

/// Asks the receiver to delete what it keeps for the profile's slot, so that no profile made later reads it; not while
/// another profile reads the same (`watch_keys.forget`)
fn forget_slot(d: &Desk, w: &Write<'_>, c: &Call<'_>, p: ProfileId) -> Result<(), ActionError> {
    let slot = slot_of(d, w, p)?;
    let path: Option<PathBuf> = match slot.as_str() {
        "" => d.summary().map(PathBuf::from),
        slot => d
            .receiver()
            .map(|folder| folder.join("profiles").join(slot).join("daily.json")),
    };
    for (other, file) in profiles::watch_files(w)? {
        if other == p {
            continue;
        }
        let reads = names(file.as_deref(), path.as_deref());
        let held = matches!(receiver(w, other)?, Receiver::Held { slot: held, .. } if held == slot);
        if reads || held {
            return Ok(());
        }
    }
    let mut drawn = [0; 4];
    getrandom::fill(&mut drawn).map_err(|_| Said::new(Kind::Failed, "No random numbers."))?;
    let drawn: String = drawn.iter().map(|byte| format!("{byte:02x}")).collect();
    let mut asked = deleted(w)?;
    asked.insert(slot.clone(), Value::Str(format!("{}-{drawn}", c.seconds())));
    let style = json::Style {
        ascii: true,
        sort_keys: false,
        compact: true,
    };
    w.meta_set(DELETED, Some(&json::write(&Value::Object(asked), style)))?;
    if slot.is_empty() {
        w.meta_set(RETIRED, Some(&c.seconds().to_string()))?;
    }
    Ok(())
}

/// The profile's jobs that wait or run
fn running(r: &Read<'_>, p: ProfileId) -> Result<Vec<JobId>, ActionError> {
    let jobs = job_queue::in_state(r, &["queued", "running"])?;
    let of_it = jobs.into_iter().filter_map(Result::ok); // weakened: one that doesn't read is nobody's to stop
    Ok(of_it
        .filter(|job| job.profile == p)
        .map(|job| JobId(job.id))
        .collect())
}

fn number(n: i64) -> Value {
    Value::Int(Int::Small(n))
}

/// `typed`: the name as the person typed it to confirm
pub fn delete(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    typed: &str,
) -> Result<Done<Deleted>, ActionError> {
    let done = gate::act(d, c, Need::Role(p, Role::Owner), |w| {
        let about = profiles::about(w, p)?.ok_or(Denied::NoProfile)?;
        // one whose name doesn't read is renamed first: nothing typed is its name
        let typed = strip(typed);
        let Some(name) = about.name.filter(|name| name == typed) else {
            let words = "Type the profile's name exactly to confirm.";
            return Err(Said::new(Kind::Wrong, words).into());
        };
        let members = access::members(w, p)?;
        let jobs = running(w, p)?;
        forget_slot(d, w, c, p)?;
        let lab_matches = own_labmaps::count(w, p)?;
        profiles::delete(w, p)?;
        if lab_matches > 0 {
            own_labmaps::changed(w)?;
        }
        settings::drop_views(d, w, c, about.uid.as_deref())?;
        if about.linked_build {
            w.meta_set("build_unlinked", Some("1"))?;
        }
        let mut detail = Object::new();
        // a phone's log names no profile that is gone
        if d.edition == Edition::Server {
            detail.insert("name", Value::Str(name));
        }
        detail.insert("members", number(members));
        if lab_matches > 0 {
            let matches = i64::try_from(lab_matches).unwrap_or(i64::MAX);
            detail.insert("lab_matches", number(matches));
        }
        let detail = Value::Object(detail);
        gate::log(d, w, c, None, Action::ProfileDelete, &detail)?;
        tell(d, w, Heard::ReceiverChanged);
        let deleted = Deleted {
            unlinked_build: about.built,
            lab_matches,
        };
        Ok((deleted, jobs))
    })?;
    d.forget(p);
    let (deleted, jobs) = done.value;
    for job in jobs {
        d.helper().stop(job);
    }
    Ok(Done {
        value: deleted,
        rev: done.rev,
        changed: done.changed,
        hook_failed: done.hook_failed,
    })
}

/// Empties a profile but for the tables of `keep`: a demo's nightly reset. No person asks it. The lab-name matches the
/// profile's own reviews made go also where `keep` names "labmaps"
pub fn clear(d: &Desk, c: &Call<'_>, p: ProfileId, keep: &[&str]) -> Result<Done<()>, ActionError> {
    if !matches!(c.by, By::Program(_)) {
        return Err(Denied::NotAdmin.into());
    }
    let done = gate::act(d, c, Need::Role(p, Role::Owner), |w| {
        let tables = profiles::emptied_tables(w)?;
        if !keep.iter().all(|kept| tables.iter().any(|t| t == kept)) {
            let words = "There's no such table to keep.";
            return Err(Said::new(Kind::Wrong, words).into());
        }
        let (journal, cards) = profiles::pictures(w, p)?;
        let folder = d.store().folder();
        if !keep.contains(&"journal_photos") {
            for name in journal.iter().filter_map(|name| Name::parse(name)) {
                w.remove_after(folder.photo(p.0, &name));
            }
        }
        if !keep.contains(&"insurance_plans") {
            for name in cards.iter().filter_map(|name| Name::parse(name)) {
                w.remove_after(folder.card(p.0, &name));
            }
        }
        let matches = own_labmaps::count(w, p)?;
        let secret = !matches!(receiver(w, p)?, Receiver::None);
        // the matches its own reviews made go whatever is kept
        let kept: Vec<&str> = keep.iter().copied().filter(|t| *t != "labmaps").collect();
        profiles::clear(w, p, &kept)?;
        if matches > 0 {
            own_labmaps::changed(w)?;
        }
        w.bump(p)?;
        if secret && !keep.contains(&"settings") {
            tell(d, w, Heard::ReceiverChanged);
        }
        Ok(())
    })?;
    d.forget(p);
    Ok(done)
}

/// In the caller's own transaction: the first setup makes account and profile at once. `name` is saved as it is given
/// but for its direction characters; who may, and whether it will do as a name, are the caller's to ask
pub fn create_in(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    name: &str,
    owner: UserId,
) -> Result<ProfileId, ActionError> {
    let top = left_over(d, w)?;
    if top > 0 {
        profiles::count_past(w, top)?;
    }
    let new = profiles::New {
        name: &undirected(name),
        created: c.seconds(),
        linked_build: 0,
        build_mtime: None,
        watch_file: None,
        records_rev: 0,
        settings_seeded: 0,
        uid: None,
    };
    let p = profiles::insert(w, &new)?;
    let member = memberships::New {
        user_id: owner.0,
        role: Role::Owner,
    };
    memberships::insert(w, p, &member)?;
    seen::start_in(w, c, p, owner)?;
    make_folders(&d.store().folder().profile(p.0))?;
    Ok(p)
}
