//! Profiles made, renamed, emptied and deleted, who has access to them, and what each person has seen

mod common;

use std::fs;
use std::ops::ControlFlow;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::time::Duration;

use actions::done::{DocId, JobId};
use actions::{
    ActionError, By, Call, Denied, Desk, Given, Heard, Helper, Kind, access, profiles, seen,
};
use pycompat::date::DateTime;
use pycompat::json::{Object, Options, Style, Value};
use pycompat::zone::Zone;
use records::Edition;
use records::import::Scan;
use records::wall::{Answer, Job, Look, Looked, Message, Rewritten, Sent, Unpack, WallError};
use store::activity::{Action, System};
use store::error::StoreError;
use store::raw::{self, Cell, Cells, Change};
use store::rows::access as access_rows;
use store::rows::install::settings as rows_of;
use store::rows::notices::{Kind as Notice, optins};
use store::rows::people::{Role, Secret, memberships, role_of, sessions};
use store::rows::records::{documents, events, imports};
use store::rows::sharing::{Found, Port, feeds, links};
use store::rows::whole::{self, Held};
use store::rows::{ProfileId, UserId};
use store::sealed::Kept;
use store::tx::Read;
use vault::key::Keyring;

use common::Made;
use common::desk::{AT, listening, open, parts, server};
use common::helper::{Listening, Refusing};
use common::rows::{lines, member, profile, read, user, write};

fn open_session(_: &Read<'_>) -> Result<(), ActionError> {
    Ok(())
}

fn ended(_: &Read<'_>) -> Result<(), ActionError> {
    Err(Denied::SignedOut.into())
}

struct When {
    zone: Zone,
    now: DateTime,
}

fn when() -> Made<When> {
    Ok(When {
        zone: Zone::utc(),
        now: DateTime::parse("2026-11-15T12:00:00+00:00").ok_or("a time")?,
    })
}

impl When {
    fn by(&self, user: UserId) -> Call<'_> {
        self.signed_in(user, None)
    }

    fn signed_in(&self, user: UserId, session: Option<i64>) -> Call<'_> {
        Call {
            by: By::Person {
                user,
                name: "robin",
                session,
                ip: Some("192.0.2.7"),
            },
            still: &open_session,
            now: self.now,
            zone: &self.zone,
        }
    }

    fn program(&self, system: System) -> Call<'_> {
        Call {
            by: By::Program(system),
            still: &open_session,
            now: self.now,
            zone: &self.zone,
        }
    }

    fn signed_out(&self, user: UserId) -> Call<'_> {
        Call {
            still: &ended,
            ..self.by(user)
        }
    }
}

fn words<T: std::fmt::Debug>(done: Result<T, ActionError>) -> Made<(Kind, String)> {
    match done {
        Err(ActionError::Said(said)) => Ok((said.kind, said.words.into_owned())),
        other => Err(format!("{other:?}").into()),
    }
}

fn denied<T: std::fmt::Debug>(done: Result<T, ActionError>) -> Made<Denied> {
    match done {
        Err(ActionError::Denied(denied)) => Ok(denied),
        other => Err(format!("{other:?}").into()),
    }
}

fn json(said: &str) -> Made<Value> {
    let options = Options {
        max_depth: 32,
        keep_decimals: false,
    };
    let read = pycompat::json::read(said, &options).map_err(|e| format!("{said}: {e:?}"))?;
    Ok(read.value)
}

fn written(detail: &Object) -> String {
    let style = Style {
        ascii: false,
        sort_keys: false,
        compact: true,
    };
    pycompat::json::write(&Value::Object(detail.clone()), style)
}

fn insert(d: &Desk, table: &str, cells: &[(&str, Cell)]) -> Made<()> {
    let cells: Cells = cells
        .iter()
        .map(|(name, cell)| ((*name).to_owned(), cell.clone()))
        .collect();
    let table = table.to_owned();
    raw::change(d.store(), &[Change::Insert { table, cells }])?;
    Ok(())
}

fn int(n: i64) -> Cell {
    Cell::Int(n)
}

fn text(s: &str) -> Cell {
    Cell::Text(s.to_owned())
}

/// A table's rows
fn rows(d: &Desk, table: &str) -> Made<Vec<Cells>> {
    let all = raw::read(d.store())?;
    let found = all.into_iter().find(|(name, _)| name == table);
    Ok(found.ok_or_else(|| format!("{table}: no such table"))?.1)
}

fn cell(row: &Cells, column: &str) -> Cell {
    let found = row.iter().find(|(name, _)| name == column);
    found.map_or(Cell::Null, |(_, cell)| cell.clone())
}

/// The rows of `table` that hold `number` in `column`
fn of(d: &Desk, table: &str, column: &str, number: i64) -> Made<Vec<Cells>> {
    let mut found = rows(d, table)?;
    found.retain(|row| cell(row, column) == Cell::Int(number));
    Ok(found)
}

/// Every table with a row of the profile's
fn holding(d: &Desk, p: ProfileId) -> Made<Vec<String>> {
    let all = raw::read(d.store())?;
    let holds = |(name, rows): &(String, Vec<Cells>)| {
        let key = match name.as_str() {
            "profiles" => "id",
            _ => "profile_id",
        };
        rows.iter().any(|row| cell(row, key) == Cell::Int(p.0))
    };
    Ok(all
        .into_iter()
        .filter(holds)
        .map(|(name, _)| name)
        .collect())
}

fn uid(d: &Desk, p: ProfileId) -> Made<String> {
    match of(d, "profiles", "id", p.0)?
        .first()
        .map(|row| cell(row, "uid"))
    {
        Some(Cell::Text(uid)) => Ok(uid),
        other => Err(format!("no uid: {other:?}").into()),
    }
}

fn meta(d: &Desk, key: &str) -> Made<Option<String>> {
    read(d, |r| r.meta(key))
}

fn setting(d: &Desk, p: Option<ProfileId>, u: Option<UserId>, key: &str, value: &str) -> Made<()> {
    write(d, |w| {
        let set = rows_of::Set {
            key,
            value: rows_of::Value::Sealed(value),
            changed: AT - 60,
            changed_by: u.map(|u| u.0),
        };
        match (p, u) {
            (Some(p), _) => rows_of::set_profile(w, p, &set),
            (None, Some(u)) => rows_of::set_user(w, u, &set),
            (None, None) => rows_of::set_install(w, &set),
        }
    })
}

/// A person's saved value of `key`, opened
fn saved(d: &Desk, u: UserId, key: &str) -> Made<Option<String>> {
    read(d, |r| {
        for row in rows_of::of_user(r, u)? {
            let row = row.map_err(|_| StoreError::Damaged)?;
            if row.key == key {
                let sealed = row.sealed.as_ref().map(|sealed| r.open(sealed));
                let sealed = sealed.transpose().map_err(|_| StoreError::Damaged)?;
                return Ok(sealed.map(|s| s.to_string()).or(row.value));
            }
        }
        Ok(None)
    })
}

/// An import with a document that a record titles
fn document(d: &Desk, p: ProfileId, id: &str, title: Option<&str>) -> Made<PathBuf> {
    let folder = d.store().folder().profile(p.0).join("docs");
    fs::create_dir_all(&folder)?;
    let file = folder.join("scan.pdf");
    fs::write(&file, b"made up")?;
    let path = file.to_str().ok_or("a path")?.to_owned();
    let body = title.map(|title| {
        format!(r#"{{"k":"visit","t":"2026-10-02T09:00:00","title":"{title}","key":"made:{id}"}}"#)
    });
    let body = body.map(|body| json(&body)).transpose()?.map(Kept);
    let detail = Kept(json(&format!(
        r#"{{"type":"file","url":"/api/profiles/{}/documents/{id}"}}"#,
        p.0
    ))?);
    write(d, |w| {
        let new = imports::New {
            id: None,
            at: AT,
            origin: "upload",
            format: "sanguity-data",
            meta: None,
            synced: None,
            connection_id: None,
            note: None,
            name: None,
            created_by: None,
        };
        let import = imports::insert(w, p, &new)?;
        if let Some(body) = &body {
            let new = events::New {
                id: None,
                import_id: import,
                body,
                detail: Some(&detail),
                cost: None,
                cost_seq: None,
                key_hash: None,
            };
            events::insert(w, p, &new)?;
        }
        let new = documents::New {
            id,
            path: &path,
            ext: "pdf",
            import_id: Some(import),
            sha: None,
            rules_run: 0,
        };
        documents::insert(w, p, &new)?;
        Ok(())
    })?;
    Ok(file)
}

/// A session of the account's own; `token` tells one from another
fn session(d: &Desk, user: UserId, token: &str) -> Made<i64> {
    write(d, |w| {
        let new = sessions::New {
            token_hash: token,
            created: AT,
            last_seen: AT,
            expires: AT + 3600,
            ip: None,
            agent: None,
            verified_at: None,
            idp_mfa: false,
            stepped_at: None,
            device_hash: None,
        };
        sessions::insert(w, user, &new)
    })
}

struct Household {
    desk: Desk,
    ears: Arc<Listening>,
    when: When,
    p: ProfileId,
    owner: UserId,
    editor: UserId,
    viewer: UserId,
    admin: UserId,
    none: UserId,
}

fn household(test: &str, edition: Edition) -> Made<Household> {
    let ears = Arc::new(Listening::default());
    let desk = listening(test, edition, false, ears.clone())?;
    housed(desk, ears)
}

fn housed(desk: Desk, ears: Arc<Listening>) -> Made<Household> {
    let owner = user(&desk, "robin", false)?;
    let editor = user(&desk, "sam", false)?;
    let viewer = user(&desk, "kim", false)?;
    let admin = user(&desk, "alex", true)?;
    let none = user(&desk, "jo", false)?;
    let p = profile(&desk, "Made Up")?;
    member(&desk, p, owner, Role::Owner)?;
    member(&desk, p, editor, Role::Editor)?;
    member(&desk, p, viewer, Role::Viewer)?;
    Ok(Household {
        when: when()?,
        desk,
        ears,
        p,
        owner,
        editor,
        viewer,
        admin,
        none,
    })
}

impl Household {
    fn heard(&self) -> Vec<Heard> {
        self.ears
            .0
            .lock()
            .map_or_else(|_| Vec::new(), |mut heard| heard.drain(..).collect())
    }

    /// What is saved of every table
    fn all(&self) -> Made<Vec<(String, Vec<Cells>)>> {
        Ok(raw::read(self.desk.store())?)
    }

    fn end_lost(&self) -> Made<()> {
        let call = self.when.program(System::StartUp);
        self.desk.store().write(
            |_| Ok::<_, ActionError>(()),
            |w| access::end_lost_in(&self.desk, w, &call),
        )?;
        Ok(())
    }

    fn remove(&self, user: UserId) -> Made<()> {
        write(&self.desk, |w| {
            memberships::delete(w, self.p, user.0)?;
            Ok(())
        })
    }

    fn only_admins(&self) -> Made<()> {
        let call = self.when.program(System::CommandLine);
        self.desk.store().write(
            |_| Ok::<_, ActionError>(()),
            |w| {
                actions::settings::put_in(
                    &self.desk,
                    w,
                    actions::settings::Whose::Install,
                    "security.profiles",
                    &Value::Str("admins".to_owned()),
                    &call,
                )
            },
        )?;
        Ok(())
    }
}

#[test]
fn a_new_profile_is_its_owners() -> Made<()> {
    let h = household("a_new_profile_is_its_owners", Edition::Server)?;
    let made = profiles::create(
        &h.desk,
        &h.when.by(h.none),
        " \u{202e}Made\u{200f}  ",
        h.none,
    )?;
    let p = made.value;
    let row = of(&h.desk, "profiles", "id", p.0)?.remove(0);
    assert_eq!(cell(&row, "name"), text("Made"));
    assert_eq!(cell(&row, "created"), int(AT));
    assert_eq!(cell(&row, "linked_build"), int(0));
    assert_eq!(cell(&row, "records_rev"), int(0));
    assert_eq!(uid(&h.desk, p)?.len(), 32);
    let members = of(&h.desk, "memberships", "profile_id", p.0)?;
    assert_eq!(members.len(), 1);
    assert_eq!(cell(&members[0], "user_id"), int(h.none.0));
    assert_eq!(cell(&members[0], "role"), text("owner"));
    let marker = of(&h.desk, "news_seen", "profile_id", p.0)?.remove(0);
    assert_eq!(cell(&marker, "import_id"), int(0));
    assert_eq!(cell(&marker, "at"), int(AT));
    assert!(h.desk.store().folder().profile(p.0).is_dir());
    let log = lines(&h.desk, Some(p))?;
    assert_eq!(log.len(), 1);
    assert!(log[0].action == Action::Create);
    assert!(log[0].detail.iter().next().is_none());
    Ok(())
}

#[test]
fn a_name_is_one_to_eighty_characters() -> Made<()> {
    let h = household("a_name_is_one_to_eighty_characters", Edition::Server)?;
    let before = h.all()?;
    let call = h.when.by(h.owner);
    let said = (
        Kind::Wrong,
        "Profile names are 1 to 80 characters.".to_owned(),
    );
    for name in ["", "  ", "\u{202e}", &"x".repeat(81), &"x".repeat(100_000)] {
        assert_eq!(
            words(profiles::create(&h.desk, &call, name, h.owner))?,
            said
        );
        assert_eq!(words(profiles::rename(&h.desk, &call, h.p, name))?, said);
    }
    assert_eq!(h.all()?, before);
    let long = "é".repeat(80);
    let p = profiles::create(&h.desk, &call, &long, h.owner)?.value;
    profiles::rename(&h.desk, &call, h.p, &long)?;
    let row = of(&h.desk, "profiles", "id", p.0)?.remove(0);
    assert_eq!(cell(&row, "name"), text(&long));
    Ok(())
}

#[test]
fn who_may_make_a_profile() -> Made<()> {
    let h = household("who_may_make_a_profile", Edition::Server)?;
    let create = |call: &Call<'_>, owner| profiles::create(&h.desk, call, "New", owner);
    let before = h.all()?;
    // for another, or with a session that ended
    assert_eq!(
        denied(create(&h.when.by(h.none), h.owner))?,
        Denied::NoProfile
    );
    assert_eq!(
        denied(create(&h.when.signed_out(h.none), h.none))?,
        Denied::SignedOut
    );
    assert_eq!(h.all()?, before);
    // everyone may, as the install has it from the start
    create(&h.when.by(h.none), h.none)?;

    h.only_admins()?;
    let before = h.all()?;
    let said = (
        Kind::Forbidden,
        "On this server only an admin can create a profile: ask one to make it and share it with you."
            .to_owned(),
    );
    assert_eq!(words(create(&h.when.by(h.none), h.none))?, said);
    // an admin of several accounts, with no second step, is asked as anyone is
    assert_eq!(words(create(&h.when.by(h.admin), h.admin))?, said);
    // and the words come before the name's
    let call = h.when.by(h.none);
    assert_eq!(words(profiles::create(&h.desk, &call, "", h.none))?, said);
    assert_eq!(h.all()?, before);

    // one signed in with a second step at the provider
    let sid = session(&h.desk, h.admin, "one")?;
    let key = vec![("id".to_owned(), int(sid))];
    let cells = vec![("idp_mfa".to_owned(), int(1))];
    let table = "sessions".to_owned();
    raw::change(h.desk.store(), &[Change::Update { table, key, cells }])?;
    create(&h.when.signed_in(h.admin, Some(sid)), h.admin)?;
    // or with one of their own
    let key = vec![("id".to_owned(), int(h.admin.0))];
    let cells = vec![("totp_secret".to_owned(), text("made-up"))];
    let table = "users".to_owned();
    raw::change(h.desk.store(), &[Change::Update { table, key, cells }])?;
    create(&h.when.by(h.admin), h.admin)?;
    // one who is not an admin gains nothing by either
    let sid = session(&h.desk, h.none, "two")?;
    let call = h.when.signed_in(h.none, Some(sid));
    assert_eq!(words(create(&call, h.none))?, said);
    // the command line is asked for nothing
    create(&h.when.program(System::CommandLine), h.none)?;
    assert_eq!(
        denied(create(&h.when.program(System::ShareLink), h.none))?,
        Denied::NoProfile
    );
    Ok(())
}

#[test]
fn an_only_account_is_an_admin_without_a_second_step() -> Made<()> {
    let d = server("an_only_account_is_an_admin_without_a_second_step")?;
    let only = user(&d, "alex", true)?;
    let w = when()?;
    write(&d, |tx| {
        let set = rows_of::Set {
            key: "security.profiles",
            value: rows_of::Value::Plain(r#""admins""#),
            changed: AT,
            changed_by: None,
        };
        rows_of::set_install(tx, &set)
    })?;
    profiles::create(&d, &w.by(only), "Mine", only)?;
    Ok(())
}

#[test]
fn a_demo_makes_no_profile() -> Made<()> {
    let d = open("a_demo_makes_no_profile", Edition::Server, true)?;
    let u = user(&d, "alex", true)?;
    let w = when()?;
    let (kind, _) = words(profiles::create(&d, &w.by(u), "New", u))?;
    assert_eq!(kind, Kind::Forbidden);
    assert!(rows(&d, "profiles")?.is_empty());
    Ok(())
}

#[test]
fn no_new_profile_is_given_a_number_a_folder_or_a_summary_has() -> Made<()> {
    let test = "no_new_profile_is_given_a_number_a_folder_or_a_summary_has";
    let mut parts = parts(test, Edition::Server)?;
    let receiver = common::desk::scratch(&format!("{test}_receiver"))?;
    fs::create_dir_all(receiver.join("profiles/12"))?;
    parts.receiver = Some(receiver);
    let d = Desk::new(parts);
    let u = user(&d, "alex", false)?;
    let w = when()?;
    let data = d.store().folder().data().join("profiles");
    fs::create_dir_all(data.join(".deleting-7"))?;
    fs::create_dir_all(data.join("notes"))?;
    let first = profiles::create(&d, &w.by(u), "First", u)?.value;
    assert_eq!(first, ProfileId(13));
    write(&d, |tx| {
        tx.meta_set("watch_deleted", Some(r#"{"20":"1-aa","":"1-bb","x":"1"}"#))
    })?;
    let second = profiles::create(&d, &w.by(u), "Second", u)?.value;
    assert_eq!(second, ProfileId(21));
    Ok(())
}

#[test]
fn a_rename_is_an_owners_and_logged_once() -> Made<()> {
    let h = household("a_rename_is_an_owners_and_logged_once", Edition::Server)?;
    let before = h.all()?;
    for user in [h.editor, h.viewer] {
        let call = h.when.by(user);
        assert_eq!(
            denied(profiles::rename(&h.desk, &call, h.p, "Theirs"))?,
            Denied::NeedsRole(Role::Owner)
        );
    }
    let call = h.when.by(h.none);
    assert_eq!(
        denied(profiles::rename(&h.desk, &call, h.p, "Theirs"))?,
        Denied::NoProfile
    );
    let call = h.when.signed_out(h.owner);
    assert_eq!(
        denied(profiles::rename(&h.desk, &call, h.p, "Theirs"))?,
        Denied::SignedOut
    );
    assert_eq!(h.all()?, before);

    let call = h.when.by(h.owner);
    profiles::rename(&h.desk, &call, h.p, " Other ")?;
    profiles::rename(&h.desk, &call, h.p, "Other")?;
    let row = of(&h.desk, "profiles", "id", h.p.0)?.remove(0);
    assert_eq!(cell(&row, "name"), text("Other"));
    let log = lines(&h.desk, Some(h.p))?;
    assert_eq!(log.len(), 1);
    assert!(log[0].action == Action::Rename);
    assert_eq!(
        written(&log[0].detail),
        r#"{"from":"Made Up","to":"Other"}"#
    );
    Ok(())
}

#[test]
fn a_phones_profiles_are_told_apart_by_name() -> Made<()> {
    let h = household("a_phones_profiles_are_told_apart_by_name", Edition::Phone)?;
    let call = h.when.by(h.owner);
    let other = profile(&h.desk, "Ann")?;
    let before = h.all()?;
    let said = "There's already an Ann on this phone. Give this one another name, like “Ann B.”.";
    for name in ["ann", "  ANN ", "A\u{ad}nn", "\u{ff21}nn", "An\u{3164}n"] {
        let (kind, words_said) = words(profiles::rename(&h.desk, &call, h.p, name))?;
        assert_eq!((kind, words_said.as_str()), (Kind::Wrong, said), "{name:?}");
        let (kind, words_said) = words(profiles::create(&h.desk, &call, name, h.owner))?;
        assert_eq!(
            (kind, words_said.as_str()),
            (Kind::Conflict, said),
            "{name:?}"
        );
    }
    assert_eq!(
        words(profiles::rename(&h.desk, &call, h.p, "\u{3164}"))?,
        (Kind::Wrong, "Type a name.".to_owned())
    );
    assert_eq!(
        words(profiles::rename(&h.desk, &call, h.p, ""))?,
        (Kind::Wrong, "Type a name.".to_owned())
    );
    assert_eq!(
        words(profiles::rename(&h.desk, &call, h.p, &"x".repeat(81)))?,
        (
            Kind::Wrong,
            "That name is too long. 80 characters at most.".to_owned()
        )
    );
    assert_eq!(h.all()?, before);
    // its own name in other letters is no one else's
    profiles::rename(&h.desk, &call, other, "ANN")?;
    // the next name free is the one offered
    profiles::create(&h.desk, &call, "Ann B.", h.owner)?;
    let (_, offered) = words(profiles::create(&h.desk, &call, "Ann", h.owner))?;
    assert_eq!(
        offered,
        "There's already an ANN on this phone. Give this one another name, like “ANN C.”."
    );
    Ok(())
}

#[test]
fn a_deletion_is_an_owners_and_asks_for_the_name() -> Made<()> {
    let h = household(
        "a_deletion_is_an_owners_and_asks_for_the_name",
        Edition::Server,
    )?;
    fs::create_dir_all(h.desk.store().folder().profile(h.p.0))?;
    let before = h.all()?;
    let delete = |call: &Call<'_>, typed: &str| profiles::delete(&h.desk, call, h.p, typed);
    for user in [h.editor, h.viewer] {
        assert_eq!(
            denied(delete(&h.when.by(user), "Made Up"))?,
            Denied::NeedsRole(Role::Owner)
        );
    }
    for user in [h.none, h.admin] {
        assert_eq!(
            denied(delete(&h.when.by(user), "Made Up"))?,
            Denied::NoProfile
        );
    }
    assert_eq!(
        denied(delete(&h.when.signed_out(h.owner), "Made Up"))?,
        Denied::SignedOut
    );
    let said = (
        Kind::Wrong,
        "Type the profile's name exactly to confirm.".to_owned(),
    );
    for typed in ["", "made up", "Made", "Made Up!"] {
        assert_eq!(words(delete(&h.when.by(h.owner), typed))?, said);
    }
    assert_eq!(h.all()?, before);
    assert!(h.desk.store().folder().profile(h.p.0).is_dir());
    assert!(h.heard().is_empty());
    Ok(())
}

#[test]
fn a_deleted_profile_leaves_no_row_and_no_file() -> Made<()> {
    let h = household(
        "a_deleted_profile_leaves_no_row_and_no_file",
        Edition::Server,
    )?;
    let (d, p, owner) = (&h.desk, h.p, h.owner);
    let kept = profile(d, "Kept")?;
    member(d, kept, owner, Role::Owner)?;
    let (gone_uid, kept_uid) = (uid(d, p)?, uid(d, kept)?);
    let file = document(d, p, "abc", Some("Letter"))?;
    let other_file = document(d, kept, "def", Some("Other letter"))?;
    for (table, cells) in [
        (
            "latest_seen",
            vec![
                ("user_id", int(owner.0)),
                ("import_id", int(1)),
                ("at", int(AT)),
            ],
        ),
        (
            "news_seen",
            vec![
                ("user_id", int(owner.0)),
                ("import_id", int(1)),
                ("at", int(AT)),
            ],
        ),
        (
            "notify_optins",
            vec![
                ("user_id", int(owner.0)),
                ("kind", text("new")),
                ("created", int(AT)),
            ],
        ),
        (
            "calendar_feeds",
            vec![
                ("user_id", int(owner.0)),
                ("token_hash", text("made-up")),
                ("created", int(AT)),
            ],
        ),
        (
            "share_links",
            vec![
                ("created_name", text("robin")),
                ("token_hash", text("made-up")),
                ("scope", text("{}")),
                ("created", int(AT)),
                ("expires", int(AT + 60)),
            ],
        ),
        (
            "labmaps",
            vec![
                ("lookup", text("a")),
                ("importer", text("a")),
                ("source", text("a")),
                ("created_name", text("robin")),
                ("created", int(AT)),
            ],
        ),
    ] {
        let mut cells = cells;
        cells.push(("profile_id", int(p.0)));
        insert(d, table, &cells)?;
    }
    setting(d, Some(p), None, "person.sex", r#""female""#)?;
    let views = format!(r#"{{"{gone_uid}":["a"],"{kept_uid}":["b"]}}"#);
    setting(d, None, Some(owner), "documents.views", &views)?;
    let only = format!(r#"{{"{gone_uid}":["a"]}}"#);
    setting(d, None, Some(h.editor), "documents.views", &only)?;
    profiles::rename(d, &h.when.by(owner), p, "Gone")?;
    let key = vec![("id".to_owned(), int(p.0))];
    let cells = vec![("linked_build".to_owned(), int(1))];
    let table = "profiles".to_owned();
    raw::change(d.store(), &[Change::Update { table, key, cells }])?;
    let build = [
        ("profile_id", int(p.0)),
        ("at", int(AT)),
        ("origin", text("build")),
        ("format", text("a")),
    ];
    insert(d, "imports", &build)?;
    let held = holding(d, p)?;
    for table in [
        "activity",
        "calendar_feeds",
        "documents",
        "events",
        "imports",
        "labmaps",
        "latest_seen",
        "memberships",
        "news_seen",
        "notify_optins",
        "profiles",
        "settings",
        "share_links",
    ] {
        assert!(held.iter().any(|held| held == table), "{table}: {held:?}");
    }
    let kept_rows = of(d, "documents", "profile_id", kept.0)?;
    h.heard();

    let done = profiles::delete(d, &h.when.by(owner), p, " Gone ")?;
    assert!(done.value.unlinked_build);
    assert_eq!(done.value.lab_matches, 1);
    assert_eq!(holding(d, p)?, Vec::<String>::new());
    assert!(!file.exists());
    assert!(!d.store().folder().profile(p.0).exists());
    assert!(
        !d.store()
            .folder()
            .data()
            .join(format!("profiles/.deleting-{}", p.0))
            .exists()
    );
    assert!(other_file.is_file());
    assert_eq!(of(d, "documents", "profile_id", kept.0)?, kept_rows);
    assert_eq!(
        saved(d, owner, "documents.views")?,
        Some(format!(r#"{{"{kept_uid}":["b"]}}"#))
    );
    assert_eq!(saved(d, h.editor, "documents.views")?, None);
    assert_eq!(meta(d, "build_unlinked")?.as_deref(), Some("1"));
    // a new install's is 1
    assert_eq!(meta(d, "labmaps_rev")?.as_deref(), Some("2"));
    let asked = meta(d, "watch_deleted")?.ok_or("asked")?;
    let token = asked
        .strip_prefix(&format!(r#"{{"{}":"{AT}-"#, p.0))
        .and_then(|rest| rest.strip_suffix(r#""}"#))
        .ok_or_else(|| asked.clone())?;
    assert!(token.len() == 8 && token.bytes().all(|b| b.is_ascii_hexdigit()));

    let log = lines(d, None)?;
    assert_eq!(log.len(), 1);
    assert!(log[0].action == Action::ProfileDelete);
    assert_eq!(
        written(&log[0].detail),
        r#"{"name":"Gone","members":3,"lab_matches":1}"#
    );
    let heard = h.heard();
    assert!(heard.contains(&Heard::ReceiverChanged), "{heard:?}");
    assert!(
        !heard.iter().any(|h| matches!(h, Heard::RecordsChanged(..))),
        "{heard:?}"
    );
    assert_eq!(
        denied(profiles::delete(d, &h.when.by(owner), p, "Gone"))?,
        Denied::NoProfile
    );
    Ok(())
}

/// Looks, as it hears of the receiver, whether the folder is there still
struct Looks {
    folder: Mutex<PathBuf>,
    there: Mutex<Vec<bool>>,
}

impl actions::Ears for Looks {
    fn heard(&self, what: Heard) {
        if what == Heard::ReceiverChanged
            && let (Ok(folder), Ok(mut there)) = (self.folder.lock(), self.there.lock())
        {
            there.push(folder.exists());
        }
    }
}

#[test]
fn its_folder_goes_after_the_commit() -> Made<()> {
    let looks = Arc::new(Looks {
        folder: Mutex::new(PathBuf::new()),
        there: Mutex::new(Vec::new()),
    });
    let mut parts = parts("its_folder_goes_after_the_commit", Edition::Server)?;
    parts.ears = looks.clone();
    let d = Desk::new(parts);
    let owner = user(&d, "robin", false)?;
    let p = profile(&d, "Made Up")?;
    member(&d, p, owner, Role::Owner)?;
    let file = document(&d, p, "abc", None)?;
    let folder = d.store().folder().profile(p.0);
    *looks.folder.lock().map_err(|_| "a lock")? = folder.clone();
    let w = when()?;
    // refused once the lock is held: nothing was moved
    profiles::delete(&d, &w.signed_out(owner), p, "Made Up")
        .err()
        .ok_or("refused")?;
    profiles::delete(&d, &w.by(owner), p, "no")
        .err()
        .ok_or("refused")?;
    assert!(file.is_file());
    profiles::delete(&d, &w.by(owner), p, "Made Up")?;
    assert_eq!(*looks.there.lock().map_err(|_| "a lock")?, vec![false]);
    assert!(!folder.exists());
    Ok(())
}

#[test]
fn a_profile_read_by_anothers_summary_asks_for_no_deletion() -> Made<()> {
    let test = "a_profile_read_by_anothers_summary_asks_for_no_deletion";
    let mut parts = parts(test, Edition::Server)?;
    let receiver = common::desk::scratch(&format!("{test}_receiver"))?;
    let summary = receiver.join("daily.json");
    parts.receiver = Some(receiver);
    parts.summary = Some(summary.clone());
    let d = Desk::new(parts);
    let owner = user(&d, "robin", false)?;
    let w = when()?;
    let named = summary.to_str().ok_or("a path")?;
    let mut made = Vec::new();
    for name in ["First", "Second"] {
        let p = profile(&d, name)?;
        member(&d, p, owner, Role::Owner)?;
        let key = vec![("id".to_owned(), int(p.0))];
        let cells = vec![("watch_file".to_owned(), text(named))];
        let table = "profiles".to_owned();
        raw::change(d.store(), &[Change::Update { table, key, cells }])?;
        made.push(p);
    }
    profiles::delete(&d, &w.by(owner), made[0], "First")?;
    assert_eq!(meta(&d, "watch_deleted")?, None);
    // the last to read it: its slot is the install's own, whose one secret ends with it
    let key = vec![("profile_id".to_owned(), int(made[1].0))];
    setting(
        &d,
        Some(made[1]),
        None,
        "_watch.receiver",
        r#"{"secret":"made-up","slot":""}"#,
    )?;
    assert_eq!(rows(&d, "settings")?.len(), 1, "{key:?}");
    profiles::delete(&d, &w.by(owner), made[1], "Second")?;
    let asked = meta(&d, "watch_deleted")?.ok_or("asked")?;
    assert!(asked.starts_with(&format!(r#"{{"":"{AT}-"#)), "{asked}");
    assert_eq!(meta(&d, "watch_legacy_retired")?, Some(AT.to_string()));
    Ok(())
}

/// Keeps which jobs it was asked to stop
#[derive(Default)]
struct Stops(Mutex<Vec<i64>>);

impl Helper for Stops {
    fn read(
        &self,
        job: &Job,
        files: &[Given],
        on: &mut dyn FnMut(Message),
    ) -> Result<Answer, WallError> {
        Refusing.read(job, files, on)
    }

    fn scan(&self, file: Given, ext: &str) -> Result<Scan, WallError> {
        Refusing.scan(file, ext)
    }

    fn unpack(
        &self,
        zip: Given,
        rules: &Unpack,
        within: Duration,
        on: &mut dyn FnMut(Sent) -> ControlFlow<()>,
    ) -> Result<(), WallError> {
        Refusing.unpack(zip, rules, within, on)
    }

    fn without_cycle(
        &self,
        xml: Given,
        tracking: bool,
        within: Duration,
        on: &mut dyn FnMut(Sent) -> ControlFlow<()>,
    ) -> Result<Rewritten, WallError> {
        Refusing.without_cycle(xml, tracking, within, on)
    }

    fn look(&self, files: &[Given], ask: Look) -> Result<Looked, WallError> {
        Refusing.look(files, ask)
    }

    fn stop(&self, job: JobId) -> bool {
        if let Ok(mut stopped) = self.0.lock() {
            stopped.push(job.0);
        }
        true
    }
}

#[test]
fn a_running_job_of_it_ends_quietly() -> Made<()> {
    let stops = Arc::new(Stops::default());
    let mut parts = parts("a_running_job_of_it_ends_quietly", Edition::Server)?;
    parts.helper = stops.clone();
    let d = Desk::new(parts);
    let owner = user(&d, "robin", false)?;
    let w = when()?;
    let p = profile(&d, "Made Up")?;
    let other = profile(&d, "Other")?;
    member(&d, p, owner, Role::Owner)?;
    for (id, of, state) in [
        (1, p, "queued"),
        (2, p, "running"),
        (3, p, "done"),
        (4, other, "running"),
        (5, p, "preview"),
    ] {
        let upload = [
            ("id", int(id)),
            ("profile_id", int(of.0)),
            ("created", int(AT)),
            ("state", text("ready")),
        ];
        insert(&d, "uploads", &upload)?;
        let job = [
            ("id", int(id)),
            ("profile_id", int(of.0)),
            ("upload_id", int(id)),
            ("state", text(state)),
            ("created", int(AT)),
        ];
        insert(&d, "jobs", &job)?;
    }
    profiles::delete(&d, &w.by(owner), p, "Made Up")?;
    let mut stopped = stops.0.lock().map_err(|_| "a lock")?.clone();
    stopped.sort_unstable();
    assert_eq!(stopped, vec![1, 2]);
    assert!(
        lines(&d, None)?
            .iter()
            .all(|l| l.action == Action::ProfileDelete)
    );
    assert_eq!(of(&d, "jobs", "profile_id", other.0)?.len(), 1);
    Ok(())
}

#[test]
fn a_cleared_profile_keeps_what_is_named() -> Made<()> {
    let h = household("a_cleared_profile_keeps_what_is_named", Edition::Server)?;
    let (d, p) = (&h.desk, h.p);
    let other = profile(d, "Other")?;
    let file = document(d, p, "abc", Some("Letter"))?;
    document(d, other, "def", Some("Other letter"))?;
    let photos = d.store().folder().profile(p.0).join("journal");
    let cards = d.store().folder().profile(p.0).join("insurance");
    fs::create_dir_all(&photos)?;
    fs::create_dir_all(&cards)?;
    for file in [
        photos.join("a.jpg"),
        cards.join("b.jpg"),
        cards.join("c.jpg"),
    ] {
        fs::write(file, b"made up")?;
    }
    let photo = [
        ("profile_id", int(p.0)),
        ("file", text("a.jpg")),
        ("type", text("jpeg")),
        ("bytes", int(7)),
        ("created", int(AT)),
    ];
    insert(d, "journal_photos", &photo)?;
    let plan = [
        ("profile_id", int(p.0)),
        ("body", text("")),
        ("front", text("b.jpg")),
        ("back", text("c.jpg")),
        ("created_name", text("robin")),
        ("created", int(AT)),
    ];
    insert(d, "insurance_plans", &plan)?;
    let rev = |d: &Desk| {
        Ok::<_, Box<dyn std::error::Error>>(cell(&of(d, "profiles", "id", p.0)?[0], "records_rev"))
    };
    let before = h.all()?;
    for user in [h.owner, h.editor] {
        profiles::clear(d, &h.when.by(user), p, &["memberships"])
            .err()
            .ok_or("only a program empties a profile")?;
    }
    profiles::clear(d, &h.when.program(System::ShareLink), p, &[])
        .err()
        .ok_or("refused")?;
    assert_eq!(h.all()?, before);
    assert_eq!(rev(d)?, int(3));

    let keep = ["memberships", "imports", "events", "documents"];
    profiles::clear(d, &h.when.program(System::StartUp), p, &keep)?;
    assert_eq!(rev(d)?, int(4));
    assert!(of(d, "journal_photos", "profile_id", p.0)?.is_empty());
    assert!(of(d, "insurance_plans", "profile_id", p.0)?.is_empty());
    for gone in [
        photos.join("a.jpg"),
        cards.join("b.jpg"),
        cards.join("c.jpg"),
    ] {
        assert!(!gone.exists(), "{gone:?}");
    }
    assert!(file.is_file());
    assert_eq!(of(d, "events", "profile_id", p.0)?.len(), 1);
    assert_eq!(of(d, "memberships", "profile_id", p.0)?.len(), 3);
    assert_eq!(h.heard(), vec![Heard::RecordsChanged(p, actions::Rev(4))]);

    profiles::clear(d, &h.when.program(System::StartUp), p, &["memberships"])?;
    assert_eq!(holding(d, p)?, ["memberships", "profiles"]);
    assert_eq!(of(d, "events", "profile_id", other.0)?.len(), 1);
    Ok(())
}

/// A household where everyone has a marker, an opt-in, a feed, a link and a saved view, and the editor made the
/// receiver's secret
fn settled(test: &str, edition: Edition) -> Made<Household> {
    let h = household(test, edition)?;
    let (d, p) = (&h.desk, h.p);
    let uid = uid(d, p)?;
    let receiver = format!(
        r#"{{"secret":"made-up","slot":"1","created":1,"by":{}}}"#,
        h.editor.0
    );
    setting(d, Some(p), None, "_watch.receiver", &receiver)?;
    for (number, user) in [h.owner, h.editor, h.viewer].into_iter().enumerate() {
        let token = format!("made-up-{number}");
        let rows = [
            ("latest_seen", vec![("import_id", int(1)), ("at", int(AT))]),
            ("news_seen", vec![("import_id", int(1)), ("at", int(AT))]),
            (
                "notify_optins",
                vec![("kind", text("new")), ("created", int(AT))],
            ),
            (
                "calendar_feeds",
                vec![("token_hash", text(&token)), ("created", int(AT))],
            ),
        ];
        for (table, mut cells) in rows {
            cells.push(("user_id", int(user.0)));
            cells.push(("profile_id", int(p.0)));
            insert(d, table, &cells)?;
        }
        let link = [
            ("profile_id", int(p.0)),
            ("created_by", int(user.0)),
            ("created_name", text("someone")),
            ("token_hash", text(&token)),
            ("scope", text("{}")),
            ("created", int(AT)),
            ("expires", int(AT + 60)),
        ];
        insert(d, "share_links", &link)?;
        let views = format!(r#"{{"{uid}":["a"]}}"#);
        setting(d, None, Some(user), "documents.views", &views)?;
    }
    Ok(h)
}

/// What a person still has: markers, opt-ins, feeds, unrevoked links, saved views
fn has(h: &Household, user: UserId) -> Made<[usize; 6]> {
    let d = &h.desk;
    let count = |table| Ok::<_, Box<dyn std::error::Error>>(of(d, table, "user_id", user.0)?.len());
    let mut links = of(d, "share_links", "created_by", user.0)?;
    links.retain(|row| cell(row, "revoked") == Cell::Null);
    Ok([
        count("latest_seen")?,
        count("news_seen")?,
        count("notify_optins")?,
        count("calendar_feeds")?,
        links.len(),
        usize::from(saved(d, user, "documents.views")?.is_some()),
    ])
}

const ALL: [usize; 6] = [1, 1, 1, 1, 1, 1];
const NOTHING: [usize; 6] = [0, 0, 0, 0, 0, 0];
/// An editor's or a viewer's: all but a share link, which only an owner may have
const NO_LINK: [usize; 6] = [1, 1, 1, 1, 0, 1];

#[test]
fn lost_access_ends_everything() -> Made<()> {
    let h = settled("lost_access_ends_everything", Edition::Server)?;
    h.remove(h.editor)?;
    h.end_lost()?;
    assert_eq!(has(&h, h.owner)?, ALL);
    assert_eq!(has(&h, h.viewer)?, NO_LINK);
    assert_eq!(has(&h, h.editor)?, NOTHING);
    assert!(of(&h.desk, "settings", "profile_id", h.p.0)?.is_empty());
    let revoked = of(&h.desk, "share_links", "created_by", h.editor.0)?;
    assert_eq!(cell(&revoked[0], "revoked"), int(AT));
    let log = lines(&h.desk, Some(h.p))?;
    assert_eq!(log.len(), 1);
    assert!(log[0].action == Action::WatchSecret);
    assert_eq!(log[0].actor, "access ended");
    assert_eq!(log[0].ip, None);
    assert_eq!(written(&log[0].detail), r#"{"ended":true,"maker":"sam"}"#);
    assert!(h.heard().contains(&Heard::ReceiverChanged));
    // once is enough
    let before = h.all()?;
    h.end_lost()?;
    assert_eq!(h.all()?, before);
    assert!(h.heard().is_empty());
    Ok(())
}

#[test]
fn lost_access_ends_for_everyone_at_once() -> Made<()> {
    let h = settled("lost_access_ends_for_everyone_at_once", Edition::Server)?;
    // an account switched off keeps its membership and none of what it gives
    let key = vec![("id".to_owned(), int(h.owner.0))];
    let cells = vec![("disabled".to_owned(), int(1))];
    let table = "users".to_owned();
    raw::change(h.desk.store(), &[Change::Update { table, key, cells }])?;
    h.remove(h.viewer)?;
    h.end_lost()?;
    assert_eq!(has(&h, h.owner)?, [1, 1, 0, 0, 0, 1]);
    assert_eq!(has(&h, h.editor)?, NO_LINK);
    assert_eq!(has(&h, h.viewer)?, NOTHING);
    // its maker is still an editor: the receiver's secret stays
    assert_eq!(of(&h.desk, "settings", "profile_id", h.p.0)?.len(), 1);
    assert!(lines(&h.desk, Some(h.p))?.is_empty());
    assert!(!h.heard().contains(&Heard::ReceiverChanged));
    Ok(())
}

#[test]
fn a_secret_ends_where_its_maker_can_no_longer_change_the_profile() -> Made<()> {
    let test = "a_secret_ends_where_its_maker_can_no_longer_change_the_profile";
    let h = household(test, Edition::Server)?;
    let (d, p) = (&h.desk, h.p);
    let by = |user: UserId| format!(r#"{{"secret":"made-up","slot":"","by":{}}}"#, user.0);
    for (value, changed_by, ends) in [
        (by(h.owner), None, false),
        (by(h.viewer), Some(h.owner), true),
        (by(h.none), Some(h.owner), true),
        // one from before makers were kept
        (r#"{"secret":"made-up","slot":"1"}"#.to_owned(), None, false),
        // one that doesn't read is its last changer's
        ("{".to_owned(), Some(h.owner), false),
        ("{".to_owned(), Some(h.viewer), true),
        (
            r#"{"secret":"","slot":"1"}"#.to_owned(),
            Some(h.viewer),
            true,
        ),
        (
            r#"{"secret":"made-up","slot":"one"}"#.to_owned(),
            None,
            true,
        ),
    ] {
        write(d, |w| {
            rows_of::clear_profile(w, p, "_watch.receiver")?;
            let set = rows_of::Set {
                key: "_watch.receiver",
                value: rows_of::Value::Sealed(&value),
                changed: AT,
                changed_by: changed_by.map(|u: UserId| u.0),
            };
            rows_of::set_profile(w, p, &set)
        })?;
        h.end_lost()?;
        let left = of(d, "settings", "profile_id", p.0)?.len();
        assert_eq!(left, usize::from(!ends), "{value} {changed_by:?}");
    }
    Ok(())
}

#[test]
fn a_phones_one_person_loses_nothing() -> Made<()> {
    let h = settled("a_phones_one_person_loses_nothing", Edition::Phone)?;
    h.remove(h.editor)?;
    let before = h.all()?;
    h.end_lost()?;
    assert_eq!(h.all()?, before);
    Ok(())
}

fn marker(d: &Desk, table: &str, p: ProfileId, user: UserId) -> Made<Option<(Cell, Cell)>> {
    let found = of(d, table, "profile_id", p.0)?;
    let theirs = found.iter().find(|row| cell(row, "user_id") == int(user.0));
    Ok(theirs.map(|row| (cell(row, "import_id"), cell(row, "at"))))
}

fn imported(d: &Desk, p: ProfileId, id: i64) -> Made<()> {
    let import = [
        ("id", int(id)),
        ("profile_id", int(p.0)),
        ("at", int(AT)),
        ("origin", text("upload")),
        ("format", text("a")),
    ];
    insert(d, "imports", &import)
}

#[test]
fn a_new_member_starts_at_the_newest_import() -> Made<()> {
    let h = household("a_new_member_starts_at_the_newest_import", Edition::Server)?;
    let (d, p) = (&h.desk, h.p);
    let other = profile(d, "Other")?;
    imported(d, p, 4)?;
    imported(d, p, 6)?;
    imported(d, other, 9)?;
    let start = |user: UserId| {
        let call = h.when.by(h.owner);
        d.store().write(
            |_| Ok::<_, ActionError>(()),
            |w| seen::start_in(w, &call, p, user),
        )
    };
    start(h.none)?;
    assert_eq!(marker(d, "news_seen", p, h.none)?, Some((int(6), int(AT))));
    assert_eq!(marker(d, "latest_seen", p, h.none)?, None);
    // a role changed keeps where they were
    imported(d, p, 10)?;
    start(h.none)?;
    assert_eq!(marker(d, "news_seen", p, h.none)?, Some((int(6), int(AT))));
    Ok(())
}

#[test]
fn what_is_seen_goes_forward_and_no_further_than_there_is() -> Made<()> {
    let h = household("what_is_seen_goes_forward", Edition::Server)?;
    let (d, p) = (&h.desk, h.p);
    let other = profile(d, "Other")?;
    imported(d, p, 4)?;
    imported(d, p, 6)?;
    imported(d, other, 9)?;
    let call = h.when.by(h.viewer);
    for (upto, then) in [(4, 4), (1, 4), (999, 6), (i64::MIN, 6), (i64::MAX, 6)] {
        seen::latest(d, &call, p, upto)?;
        seen::news(d, &call, p, upto)?;
        for table in ["latest_seen", "news_seen"] {
            assert_eq!(
                marker(d, table, p, h.viewer)?,
                Some((int(then), int(AT))),
                "{upto}"
            );
        }
    }
    let before = h.all()?;
    assert!(lines(d, Some(p))?.is_empty());
    for (call, why) in [
        (h.when.by(h.none), Denied::NoProfile),
        (h.when.signed_out(h.viewer), Denied::SignedOut),
        (h.when.program(System::CommandLine), Denied::NoProfile),
    ] {
        assert_eq!(denied(seen::latest(d, &call, p, 6))?, why);
        assert_eq!(denied(seen::news(d, &call, p, 6))?, why);
    }
    assert_eq!(h.all()?, before);
    Ok(())
}

#[test]
fn an_opening_is_logged_once_a_session() -> Made<()> {
    let h = household("an_opening_is_logged_once_a_session", Edition::Server)?;
    let (d, p) = (&h.desk, h.p);
    document(d, p, "abc", Some("Letter from Dr. Made-Up"))?;
    document(d, p, "def", None)?;
    let (one, two) = (session(d, h.viewer, "one")?, session(d, h.viewer, "two")?);
    let open = |sid, id: &str| {
        seen::document(
            d,
            &h.when.signed_in(h.viewer, Some(sid)),
            p,
            &DocId(id.to_owned()),
        )
    };
    open(one, "abc")?;
    open(one, "abc")?;
    assert_eq!(lines(d, Some(p))?.len(), 1);
    open(two, "abc")?;
    open(two, "def")?;
    let said: Vec<String> = lines(d, Some(p))?
        .iter()
        .map(|line| written(&line.detail))
        .collect();
    assert_eq!(
        said,
        [
            r#"{"name":"scan.pdf"}"#,
            r#"{"title":"Letter from Dr. Made-Up"}"#,
            r#"{"title":"Letter from Dr. Made-Up"}"#
        ]
    );
    assert!(
        lines(d, Some(p))?
            .iter()
            .all(|l| l.action == Action::Document)
    );
    Ok(())
}

#[test]
fn only_a_document_of_the_profile_is_opened() -> Made<()> {
    let h = household("only_a_document_of_the_profile_is_opened", Edition::Server)?;
    let (d, p) = (&h.desk, h.p);
    let other = profile(d, "Other")?;
    document(d, other, "abc", Some("Theirs"))?;
    let gone = document(d, p, "def", Some("Gone"))?;
    let long = "x".repeat(64);
    document(d, p, &long, None)?;
    fs::remove_file(gone)?;
    let open = |call: &Call<'_>, id: &str| seen::document(d, call, p, &DocId(id.to_owned()));
    let said = (Kind::Gone, "Document not found.".to_owned());
    let before = h.all()?;
    for id in ["abc", "def", "", "no", "../abc"] {
        fs::create_dir_all(d.store().folder().profile(p.0).join("docs"))?;
        assert_eq!(words(open(&h.when.by(h.viewer), id))?, said, "{id}");
    }
    assert_eq!(denied(open(&h.when.by(h.none), &long))?, Denied::NoProfile);
    assert_eq!(
        denied(open(&h.when.signed_out(h.viewer), &long))?,
        Denied::SignedOut
    );
    assert_eq!(h.all()?, before);
    // only the first 64 characters are a document's id
    fs::write(
        d.store().folder().profile(p.0).join("docs/scan.pdf"),
        b"made up",
    )?;
    open(&h.when.by(h.viewer), &format!("{long}more"))?;
    assert_eq!(lines(d, Some(p))?.len(), 1);
    Ok(())
}

#[test]
fn a_phones_deletion_takes_its_views_alone_and_names_no_one() -> Made<()> {
    let test = "a_phones_deletion_takes_its_views_alone_and_names_no_one";
    let h = household(test, Edition::Phone)?;
    let (d, p) = (&h.desk, h.p);
    let views = format!(r#"{{"{}":["a"],"elsewhere":["b"]}}"#, uid(d, p)?);
    setting(d, None, Some(h.owner), "documents.views", &views)?;
    // a phone's one person owns every profile, whatever the rows say
    profiles::delete(d, &h.when.by(h.none), p, "Made Up")?;
    assert_eq!(
        saved(d, h.owner, "documents.views")?.as_deref(),
        Some(r#"{"elsewhere":["b"]}"#)
    );
    let log = lines(d, None)?;
    assert_eq!(written(&log[0].detail), r#"{"members":3}"#);
    Ok(())
}

#[test]
fn a_name_that_does_not_read_is_renamed_before_a_deletion() -> Made<()> {
    let test = "a_name_that_does_not_read_is_renamed_before_a_deletion";
    let h = household(test, Edition::Server)?;
    let (d, p) = (&h.desk, h.p);
    let key = vec![("id".to_owned(), int(p.0))];
    let cells = vec![("name".to_owned(), Cell::Blob(vec![0xff, 0x00]))];
    let table = "profiles".to_owned();
    raw::change(d.store(), &[Change::Update { table, key, cells }])?;
    let call = h.when.by(h.owner);
    let (kind, _) = words(profiles::delete(d, &call, p, ""))?;
    assert_eq!(kind, Kind::Wrong);
    profiles::rename(d, &call, p, "Read again")?;
    profiles::delete(d, &call, p, "Read again")?;
    assert_eq!(holding(d, p)?, Vec::<String>::new());
    Ok(())
}

#[test]
fn only_a_build_that_is_imported_is_said_to_be_unlinked() -> Made<()> {
    let test = "only_a_build_that_is_imported_is_said_to_be_unlinked";
    let h = household(test, Edition::Server)?;
    let (d, p) = (&h.desk, h.p);
    let key = vec![("id".to_owned(), int(p.0))];
    let cells = vec![("linked_build".to_owned(), int(1))];
    let table = "profiles".to_owned();
    raw::change(d.store(), &[Change::Update { table, key, cells }])?;
    let done = profiles::delete(d, &h.when.by(h.owner), p, "Made Up")?;
    assert!(!done.value.unlinked_build);
    assert_eq!(meta(d, "build_unlinked")?.as_deref(), Some("1"));
    Ok(())
}

#[test]
fn emptying_the_settings_tells_the_receiver() -> Made<()> {
    let h = household("emptying_the_settings_tells_the_receiver", Edition::Server)?;
    let (d, p) = (&h.desk, h.p);
    setting(
        d,
        Some(p),
        None,
        "_watch.receiver",
        r#"{"secret":"made-up","slot":"1"}"#,
    )?;
    let call = h.when.program(System::StartUp);
    profiles::clear(d, &call, p, &["memberships", "settings"])?;
    assert!(!h.heard().contains(&Heard::ReceiverChanged));
    profiles::clear(d, &call, p, &["memberships"])?;
    assert!(h.heard().contains(&Heard::ReceiverChanged));
    Ok(())
}

#[test]
fn a_link_that_has_run_out_is_left_as_it_is() -> Made<()> {
    let h = household("a_link_that_has_run_out_is_left_as_it_is", Edition::Server)?;
    let (d, p) = (&h.desk, h.p);
    let link = [
        ("profile_id", int(p.0)),
        ("created_name", text("someone")),
        ("token_hash", text("made-up")),
        ("scope", text("{}")),
        ("created", int(AT - 120)),
        ("expires", int(AT)),
    ];
    insert(d, "share_links", &link)?;
    h.end_lost()?;
    let rows = of(d, "share_links", "profile_id", p.0)?;
    assert_eq!(cell(&rows[0], "revoked"), Cell::Null);
    Ok(())
}

#[test]
fn the_secret_of_a_maker_who_cannot_sign_in_ends() -> Made<()> {
    let h = household(
        "the_secret_of_a_maker_who_cannot_sign_in_ends",
        Edition::Server,
    )?;
    let (d, p) = (&h.desk, h.p);
    let secret = format!(r#"{{"secret":"made-up","slot":"","by":{}}}"#, h.editor.0);
    setting(d, Some(p), None, "_watch.receiver", &secret)?;
    let key = vec![("id".to_owned(), int(h.editor.0))];
    let cells = vec![("disabled".to_owned(), int(1))];
    let table = "users".to_owned();
    raw::change(d.store(), &[Change::Update { table, key, cells }])?;
    h.end_lost()?;
    assert!(of(d, "settings", "profile_id", p.0)?.is_empty());
    Ok(())
}

#[test]
fn a_first_marker_is_never_below_none() -> Made<()> {
    let h = household("a_first_marker_is_never_below_none", Edition::Server)?;
    let (d, p) = (&h.desk, h.p);
    imported(d, p, 4)?;
    seen::latest(d, &h.when.by(h.viewer), p, -7)?;
    assert_eq!(
        marker(d, "latest_seen", p, h.viewer)?,
        Some((int(0), int(AT)))
    );
    Ok(())
}

#[test]
fn a_phones_profile_that_shares_a_name_may_keep_it() -> Made<()> {
    let h = household(
        "a_phones_profile_that_shares_a_name_may_keep_it",
        Edition::Phone,
    )?;
    let (d, call) = (&h.desk, h.when.by(h.owner));
    let first = profile(d, "Ann")?;
    profile(d, "ann")?;
    profiles::rename(d, &call, first, "ANN")?;
    let row = of(d, "profiles", "id", first.0)?.remove(0);
    assert_eq!(cell(&row, "name"), text("ANN"));
    Ok(())
}

fn sql(d: &Desk, sql: &str) -> Made<()> {
    Ok(raw::run(d.store(), sql)?)
}

/// What no reader can read as text: a text of bad bytes, and bytes
const UNREAD: [&str; 2] = ["CAST(x'50ff' AS TEXT)", "x'50ff'"];

/// Runs `rows` while `index` is taken for one over no row, so that it lacks what they write once it is as it was
fn lacking(d: &Desk, index: &str, rows: impl FnOnce() -> Made<()>) -> Made<()> {
    raw::lacking(d.store(), index, rows)
}

#[test]
fn a_profile_whose_name_or_uid_does_not_read_is_renamed_and_deleted() -> Made<()> {
    for (n, bad) in UNREAD.into_iter().enumerate() {
        for column in ["name", "uid"] {
            let h = household(&format!("unread_own_{column}_{n}"), Edition::Server)?;
            let (d, p, call) = (&h.desk, h.p, h.when.by(h.owner));
            sql(
                d,
                &format!("UPDATE profiles SET {column} = {bad} WHERE id = {}", p.0),
            )?;
            profiles::rename(d, &call, p, "Read again")?;
            profiles::delete(d, &call, p, "Read again")?;
            assert_eq!(holding(d, p)?, Vec::<String>::new(), "{column} {bad}");
        }
    }
    Ok(())
}

#[test]
fn anothers_summary_that_does_not_read_stops_no_deletion() -> Made<()> {
    for (n, bad) in UNREAD.into_iter().enumerate() {
        let h = household(&format!("unread_summary_{n}"), Edition::Server)?;
        let (d, p) = (&h.desk, h.p);
        let other = profile(d, "Other")?;
        sql(
            d,
            &format!(
                "UPDATE profiles SET watch_file = {bad} WHERE id = {}",
                other.0
            ),
        )?;
        profiles::delete(d, &h.when.by(h.owner), p, "Made Up")?;
        assert_eq!(holding(d, p)?, Vec::<String>::new(), "{bad}");
    }
    Ok(())
}

#[test]
fn a_name_that_does_not_read_is_left_out_of_the_secrets_line() -> Made<()> {
    for (n, bad) in UNREAD.into_iter().enumerate() {
        let h = settled(&format!("unread_maker_{n}"), Edition::Server)?;
        let (d, p) = (&h.desk, h.p);
        sql(
            d,
            &format!(
                "UPDATE users SET username = {bad} WHERE id = {}",
                h.editor.0
            ),
        )?;
        h.remove(h.editor)?;
        h.end_lost()?;
        let log = lines(d, Some(p))?;
        assert_eq!(written(&log[0].detail), r#"{"ended":true,"maker":null}"#);
        assert!(of(d, "settings", "profile_id", p.0)?.is_empty());
    }
    Ok(())
}

#[test]
fn a_uid_that_does_not_read_stops_no_end_of_access() -> Made<()> {
    for (n, bad) in UNREAD.into_iter().enumerate() {
        let h = settled(&format!("unread_uid_views_{n}"), Edition::Server)?;
        let (d, p) = (&h.desk, h.p);
        sql(
            d,
            &format!("UPDATE profiles SET uid = {bad} WHERE id = {}", p.0),
        )?;
        h.remove(h.editor)?;
        h.end_lost()?;
        assert_eq!(has(&h, h.editor)?, NOTHING, "{bad}");
    }
    Ok(())
}

#[test]
fn a_pictures_name_that_does_not_read_stops_no_emptying() -> Made<()> {
    for (n, bad) in UNREAD.into_iter().enumerate() {
        let h = household(&format!("unread_picture_{n}"), Edition::Server)?;
        let (d, p) = (&h.desk, h.p);
        let cards = d.store().folder().profile(p.0).join("insurance");
        fs::create_dir_all(&cards)?;
        fs::write(cards.join("b.jpg"), b"made up")?;
        sql(
            d,
            &format!(
                "INSERT INTO journal_photos(profile_id, file, type, bytes, created)
                     VALUES({0}, {bad}, 'jpeg', 1, 0);
                 INSERT INTO insurance_plans(profile_id, body, front, back, created_name, created)
                     VALUES({0}, '', 'b.jpg', {bad}, 'robin', 0);",
                p.0
            ),
        )?;
        let call = h.when.program(System::StartUp);
        profiles::clear(d, &call, p, &["memberships"])?;
        assert!(!cards.join("b.jpg").exists(), "{bad}");
    }
    Ok(())
}

#[test]
fn a_phones_other_name_that_does_not_read_is_no_ones() -> Made<()> {
    for (n, bad) in UNREAD.into_iter().enumerate() {
        let h = household(&format!("unread_phone_name_{n}"), Edition::Phone)?;
        let (d, call) = (&h.desk, h.when.by(h.owner));
        let other = profile(d, "Ann")?;
        sql(
            d,
            &format!("UPDATE profiles SET name = {bad} WHERE id = {}", other.0),
        )?;
        profiles::create(d, &call, "Ann", h.owner)?;
    }
    Ok(())
}

fn matched(d: &Desk, p: ProfileId) -> Made<()> {
    let cells = [
        ("profile_id", int(p.0)),
        ("lookup", text("a")),
        ("importer", text("a")),
        ("source", text("a")),
        ("created_name", text("robin")),
        ("created", int(AT)),
    ];
    insert(d, "labmaps", &cells)
}

#[test]
fn a_deletion_gets_past_an_index_of_matches_that_lacks_one() -> Made<()> {
    let h = household("index_of_matches_deletion", Edition::Server)?;
    let (d, p) = (&h.desk, h.p);
    lacking(d, "labmaps_profile", || matched(d, p))?;
    let done = profiles::delete(d, &h.when.by(h.owner), p, "Made Up")?;
    assert_eq!(done.value.lab_matches, 1);
    assert_eq!(meta(d, "labmaps_rev")?.as_deref(), Some("2"));
    assert_eq!(holding(d, p)?, Vec::<String>::new());
    Ok(())
}

#[test]
fn an_emptying_gets_past_an_index_of_matches_that_lacks_one() -> Made<()> {
    let h = household("index_of_matches_emptying", Edition::Server)?;
    let (d, p) = (&h.desk, h.p);
    lacking(d, "labmaps_profile", || matched(d, p))?;
    let call = h.when.program(System::StartUp);
    profiles::clear(d, &call, p, &["memberships", "labmaps"])?;
    // a profile's own matches go whatever is kept, as 0.4.2 has it
    assert!(of(d, "labmaps", "profile_id", p.0)?.is_empty());
    assert_eq!(meta(d, "labmaps_rev")?.as_deref(), Some("2"));
    Ok(())
}

#[test]
fn a_deletion_gets_past_an_index_that_lacks_anothers_views() -> Made<()> {
    for index in ["settings_key", "settings_user"] {
        let h = household(&format!("index_of_views_{index}"), Edition::Server)?;
        let (d, p) = (&h.desk, h.p);
        let views = format!(r#"{{"{}":["a"]}}"#, uid(d, p)?);
        lacking(d, index, || {
            setting(d, None, Some(h.editor), "documents.views", &views)
        })?;
        profiles::delete(d, &h.when.by(h.owner), p, "Made Up")?;
        assert!(
            of(d, "settings", "user_id", h.editor.0)?.is_empty(),
            "{index}"
        );
        assert_eq!(holding(d, p)?, Vec::<String>::new());
    }
    Ok(())
}

#[test]
fn lost_access_ends_whatever_an_index_says() -> Made<()> {
    for (index, table) in [
        ("share_links_profile", "share_links"),
        ("calendar_feeds_user", "calendar_feeds"),
        ("notify_optins_profile", "notify_optins"),
        ("latest_seen_profile", "latest_seen"),
        ("news_seen_profile", "news_seen"),
    ] {
        let h = household(&format!("index_lost_{table}"), Edition::Server)?;
        let (d, p) = (&h.desk, h.p);
        let mut cells = match table {
            "share_links" => vec![
                ("created_by", int(h.none.0)),
                ("created_name", text("someone")),
                ("token_hash", text("made-up")),
                ("scope", text("{}")),
                ("created", int(AT)),
                ("expires", int(AT + 60)),
            ],
            "calendar_feeds" => vec![
                ("user_id", int(h.none.0)),
                ("token_hash", text("made-up")),
                ("created", int(AT)),
            ],
            "notify_optins" => vec![
                ("user_id", int(h.none.0)),
                ("kind", text("new")),
                ("created", int(AT)),
            ],
            _ => vec![
                ("user_id", int(h.none.0)),
                ("import_id", int(1)),
                ("at", int(AT)),
            ],
        };
        cells.push(("profile_id", int(p.0)));
        lacking(d, index, || insert(d, table, &cells))?;
        h.end_lost()?;
        let left = rows(d, table)?;
        match table {
            "share_links" => assert_eq!(cell(&left[0], "revoked"), int(AT)),
            _ => assert!(left.is_empty(), "{table}"),
        }
    }
    Ok(())
}

#[test]
fn a_secret_that_an_index_lacks_ends_and_is_logged() -> Made<()> {
    let h = household("index_lost_secret", Edition::Server)?;
    let (d, p) = (&h.desk, h.p);
    let secret = format!(r#"{{"secret":"made-up","slot":"","by":{}}}"#, h.none.0);
    lacking(d, "settings_profile", || {
        setting(d, Some(p), None, "_watch.receiver", &secret)
    })?;
    h.end_lost()?;
    assert!(rows(d, "settings")?.is_empty());
    assert_eq!(lines(d, Some(p))?.len(), 1);
    assert!(h.heard().contains(&Heard::ReceiverChanged));
    Ok(())
}

#[test]
fn saved_views_that_an_index_lacks_end_with_access() -> Made<()> {
    for index in ["settings_key", "settings_user"] {
        let h = household(&format!("index_lost_views_{index}"), Edition::Server)?;
        let (d, p) = (&h.desk, h.p);
        let views = format!(r#"{{"{}":["a"]}}"#, uid(d, p)?);
        lacking(d, index, || {
            setting(d, None, Some(h.none), "documents.views", &views)
        })?;
        h.end_lost()?;
        assert!(rows(d, "settings")?.is_empty(), "{index}");
    }
    Ok(())
}

#[test]
fn an_opening_is_logged_by_the_files_name_where_the_records_cannot_be_read() -> Made<()> {
    let h = household("unread_records_opening", Edition::Server)?;
    let (d, p) = (&h.desk, h.p);
    document(d, p, "abc", Some("Letter"))?;
    sql(
        d,
        &format!(
            "INSERT INTO edits(profile_id, target, target_key, action, at)
                 VALUES({}, 'event', x'50ff', 'hide', 0)",
            p.0
        ),
    )?;
    d.records(&h.when.by(h.viewer), p)
        .err()
        .ok_or("the records can't be read")?;
    seen::document(d, &h.when.by(h.viewer), p, &DocId("abc".to_owned()))?;
    assert_eq!(
        written(&lines(d, Some(p))?[0].detail),
        r#"{"name":"scan.pdf"}"#
    );
    Ok(())
}

/// A household whose receiver's summaries, and folder of its own, are `test`'s
fn receiving(test: &str) -> Made<(Household, PathBuf)> {
    let ears = Arc::new(Listening::default());
    let mut parts = parts(test, Edition::Server)?;
    let receiver = common::desk::scratch(&format!("{test}_receiver"))?;
    parts.summary = Some(receiver.join("daily.json"));
    parts.receiver = Some(receiver.clone());
    parts.ears = ears.clone();
    Ok((housed(Desk::new(parts), ears)?, receiver))
}

fn summary_named(d: &Desk, p: ProfileId, path: &str) -> Made<()> {
    let key = vec![("id".to_owned(), int(p.0))];
    let cells = vec![("watch_file".to_owned(), text(path))];
    let table = "profiles".to_owned();
    raw::change(d.store(), &[Change::Update { table, key, cells }])?;
    Ok(())
}

#[test]
fn a_summary_is_the_same_however_its_path_is_written() -> Made<()> {
    // another profile reads the install's summary by another spelling: nothing is asked to be deleted
    let (h, receiver) = receiving("same_summary_anothers")?;
    let (d, p) = (&h.desk, h.p);
    let at = receiver.to_str().ok_or("a path")?;
    let other = profile(d, "Other")?;
    summary_named(d, p, &format!("{at}/daily.json"))?;
    summary_named(d, other, &format!("{at}/profiles/../daily.json"))?;
    profiles::delete(d, &h.when.by(h.owner), p, "Made Up")?;
    assert_eq!(meta(d, "watch_deleted")?, None);

    // its own written otherwise is the install's slot still
    let (h, receiver) = receiving("same_summary_own")?;
    let (d, p) = (&h.desk, h.p);
    let at = receiver.to_str().ok_or("a path")?;
    summary_named(d, p, &format!("{at}//./daily.json"))?;
    profiles::delete(d, &h.when.by(h.owner), p, "Made Up")?;
    let asked = meta(d, "watch_deleted")?.ok_or("asked")?;
    assert!(asked.starts_with(r#"{"":"#), "{asked}");
    Ok(())
}

#[test]
fn no_new_profile_is_given_a_number_of_the_receivers_own_folder() -> Made<()> {
    let test = "numbers_of_the_receivers_own";
    let mut parts = parts(test, Edition::Server)?;
    let own = common::desk::scratch(&format!("{test}_receiver"))?;
    fs::create_dir_all(own.join("profiles/30"))?;
    parts.receiver_own = Some(own);
    let d = Desk::new(parts);
    let u = user(&d, "alex", false)?;
    let made = profiles::create(&d, &when()?.by(u), "New", u)?.value;
    assert_eq!(made, ProfileId(31));
    Ok(())
}

#[test]
fn no_number_past_the_highest_a_profile_has_is_counted() -> Made<()> {
    let test = "numbers_past_the_highest";
    let d = server(test)?;
    let u = user(&d, "alex", false)?;
    fs::create_dir_all(
        d.store()
            .folder()
            .data()
            .join("profiles/9223372036854775807"),
    )?;
    write(&d, |tx| {
        let kept = r#"{"9223372036854775807":"1","9007199254740993":"1","5":"1"}"#;
        tx.meta_set("watch_deleted", Some(kept))
    })?;
    let made = profiles::create(&d, &when()?.by(u), "New", u)?.value;
    assert_eq!(made, ProfileId(6));
    Ok(())
}

#[test]
fn the_summaries_folder_holds_numbers_too() -> Made<()> {
    let test = "numbers_of_the_summaries";
    let mut parts = parts(test, Edition::Server)?;
    let public = common::desk::scratch(&format!("{test}_public"))?;
    fs::create_dir_all(public.join("profiles/40"))?;
    parts.summary = Some(public.join("daily.json"));
    let d = Desk::new(parts);
    let u = user(&d, "alex", false)?;
    let made = profiles::create(&d, &when()?.by(u), "New", u)?.value;
    assert_eq!(made, ProfileId(41));
    Ok(())
}

#[test]
fn a_second_step_is_the_asking_accounts_own() -> Made<()> {
    let h = household("second_step_anothers_session", Edition::Server)?;
    let d = &h.desk;
    h.only_admins()?;
    let sid = session(d, h.none, "one")?;
    sql(d, "UPDATE sessions SET idp_mfa = 1")?;
    let call = h.when.signed_in(h.admin, Some(sid));
    let (kind, _) = words(profiles::create(d, &call, "New", h.admin))?;
    assert_eq!(kind, Kind::Forbidden);
    // and an admin who is switched off is none, second step or not
    sql(
        d,
        &format!(
            "UPDATE users SET totp_secret = 'made-up', disabled = 1 WHERE id = {}",
            h.admin.0
        ),
    )?;
    let (kind, _) = words(profiles::create(d, &h.when.by(h.admin), "New", h.admin))?;
    assert_eq!(kind, Kind::Forbidden);
    Ok(())
}

#[test]
fn the_slot_asked_of_the_receiver_is_the_rows_own_and_no_one_elses() -> Made<()> {
    let secret = |slot: &str| format!(r#"{{"secret":"made-up","slot":"{slot}"}}"#);
    let (h, _) = receiving("slot_of_the_row")?;
    let (d, p) = (&h.desk, h.p);
    setting(d, Some(p), None, "_watch.receiver", &secret("7"))?;
    profiles::delete(d, &h.when.by(h.owner), p, "Made Up")?;
    let asked = meta(d, "watch_deleted")?.ok_or("asked")?;
    assert!(asked.starts_with(r#"{"7":"#), "{asked}");
    // only the install's own secret is retired
    assert_eq!(meta(d, "watch_legacy_retired")?, None);

    let (h, _) = receiving("slot_of_another_row")?;
    let (d, p) = (&h.desk, h.p);
    let other = profile(d, "Other")?;
    setting(d, Some(p), None, "_watch.receiver", &secret("7"))?;
    setting(d, Some(other), None, "_watch.receiver", &secret("7"))?;
    profiles::delete(d, &h.when.by(h.owner), p, "Made Up")?;
    assert_eq!(meta(d, "watch_deleted")?, None);
    Ok(())
}

#[test]
fn a_list_of_deleted_slots_that_does_not_read_is_begun_again() -> Made<()> {
    for (n, bad) in UNREAD.into_iter().enumerate() {
        let h = household(&format!("unread_deleted_slots_{n}"), Edition::Server)?;
        let (d, p) = (&h.desk, h.p);
        sql(
            d,
            &format!("INSERT INTO meta(k, v) VALUES('watch_deleted', {bad})"),
        )?;
        profiles::delete(d, &h.when.by(h.owner), p, "Made Up")?;
        let asked = meta(d, "watch_deleted")?.ok_or("asked")?;
        assert!(asked.starts_with(&format!(r#"{{"{}":"#, p.0)), "{asked}");
    }
    Ok(())
}

#[test]
fn a_profile_that_was_not_linked_is_not_said_to_be_unlinked() -> Made<()> {
    let h = household("not_linked_not_unlinked", Edition::Server)?;
    let (d, p) = (&h.desk, h.p);
    let build = [
        ("profile_id", int(p.0)),
        ("at", int(AT)),
        ("origin", text("build")),
        ("format", text("a")),
    ];
    insert(d, "imports", &build)?;
    let done = profiles::delete(d, &h.when.by(h.owner), p, "Made Up")?;
    assert!(!done.value.unlinked_build);
    assert_eq!(meta(d, "build_unlinked")?, None);
    Ok(())
}

#[test]
fn an_emptying_refuses_a_table_it_does_not_know() -> Made<()> {
    let h = household("empty_unknown_name", Edition::Server)?;
    let (d, p) = (&h.desk, h.p);
    let before = h.all()?;
    let call = h.when.program(System::StartUp);
    for name in ["membership", "", "document_text"] {
        let (kind, _) = words(profiles::clear(d, &call, p, &["memberships", name]))?;
        assert_eq!(kind, Kind::Wrong, "{name}");
    }
    assert_eq!(h.all()?, before);
    Ok(())
}

/// One change of who has access, made by the store's door, with the rest of what ends run by it
fn changed(
    h: &Household,
    change: impl FnOnce(&store::tx::Write<'_>, &Call<'_>) -> Result<bool, ActionError>,
) -> Made<bool> {
    let call = h.when.program(System::CommandLine);
    let done = h
        .desk
        .store()
        .write(|_| Ok::<_, ActionError>(()), |w| change(w, &call))?;
    Ok(done.value)
}

#[test]
fn a_member_removed_loses_everything_in_the_same_write() -> Made<()> {
    let h = settled("door_remove_member", Edition::Server)?;
    let (d, p) = (&h.desk, h.p);
    let was = changed(&h, |w, c| {
        access_rows::remove_member(w, p, h.editor, AT, || access::end_lost_in(d, w, c))
    })?;
    assert!(was);
    assert_eq!(has(&h, h.editor)?, NOTHING);
    assert_eq!(has(&h, h.owner)?, ALL);
    assert!(of(d, "settings", "profile_id", p.0)?.is_empty());
    assert_eq!(of(d, "memberships", "profile_id", p.0)?.len(), 2);
    let again = changed(&h, |w, c| {
        access_rows::remove_member(w, p, h.editor, AT, || access::end_lost_in(d, w, c))
    })?;
    assert!(!again);
    Ok(())
}

#[test]
fn a_member_that_an_index_lacks_is_removed() -> Made<()> {
    let h = household("door_remove_unindexed", Edition::Server)?;
    let (d, p) = (&h.desk, h.p);
    lacking(d, "memberships_profile", || {
        member(d, p, h.none, Role::Viewer)
    })?;
    let was = changed(&h, |w, _| {
        access_rows::remove_member::<ActionError>(w, p, h.none, AT, || Ok(()))
    })?;
    assert!(was);
    assert_eq!(of(d, "memberships", "profile_id", p.0)?.len(), 3);
    Ok(())
}

#[test]
fn a_role_taken_down_ends_what_it_gave() -> Made<()> {
    let h = settled("door_set_role", Edition::Server)?;
    let (d, p) = (&h.desk, h.p);
    changed(&h, |w, c| {
        access_rows::set_role(w, p, h.editor, Role::Viewer, AT, || {
            access::end_lost_in(d, w, c)
        })
    })?;
    assert_eq!(has(&h, h.editor)?, NO_LINK);
    assert!(of(d, "settings", "profile_id", p.0)?.is_empty());
    // the store's own part ends without the rest
    changed(&h, |w, _| {
        access_rows::set_role::<ActionError>(w, p, h.owner, Role::Editor, AT, || Ok(()))
    })?;
    assert_eq!(has(&h, h.owner)?, NO_LINK);
    Ok(())
}

#[test]
fn an_account_switched_off_or_deleted_loses_what_it_had() -> Made<()> {
    let h = settled("door_set_disabled", Edition::Server)?;
    let d = &h.desk;
    changed(&h, |w, c| {
        access_rows::set_disabled(w, h.editor, true, AT, || access::end_lost_in(d, w, c))
    })?;
    assert_eq!(has(&h, h.editor)?, [1, 1, 0, 0, 0, 1]);
    assert!(of(d, "settings", "profile_id", h.p.0)?.is_empty());
    changed(&h, |w, c| {
        access_rows::delete_account(w, h.viewer, AT, || access::end_lost_in(d, w, c))
    })?;
    assert_eq!(has(&h, h.viewer)?, NOTHING);
    assert!(of(d, "users", "id", h.viewer.0)?.is_empty());
    Ok(())
}

#[test]
fn a_change_whose_rest_fails_is_not_made() -> Made<()> {
    let h = settled("door_rest_fails", Edition::Server)?;
    let before = h.all()?;
    let refused = changed(&h, |w, _| {
        access_rows::remove_member(w, h.p, h.editor, AT, || Err(Denied::NotAdmin.into()))
    });
    refused.err().ok_or("refused")?;
    assert_eq!(h.all()?, before);
    // also where the caller saves its write all the same
    changed(&h, |w, _| {
        let refused = access_rows::remove_member(w, h.p, h.editor, AT, || {
            Err::<(), ActionError>(Denied::NotAdmin.into())
        });
        Ok(refused.is_err())
    })?;
    assert_eq!(h.all()?, before);
    Ok(())
}

#[test]
fn a_secret_is_judged_by_its_text_and_else_by_who_changed_it_last() -> Made<()> {
    let h = household("unread_secret_row", Edition::Server)?;
    let (d, p) = (&h.desk, h.p);
    let secret = |maker: UserId| format!(r#"{{"secret":"made-up","slot":"","by":{}}}"#, maker.0);
    let kept = |bad: &str, maker: UserId| -> Made<bool> {
        write(d, |w| {
            rows_of::clear_profile(w, p, "_watch.receiver").map(drop)
        })?;
        setting(d, Some(p), None, "_watch.receiver", &secret(maker))?;
        sql(d, bad)?;
        h.end_lost()?;
        Ok(!rows(d, "settings")?.is_empty())
    };
    // a text that reads says who made it, whatever the rest of its row holds
    for bad in [
        "UPDATE settings SET changed = x'00'",
        "UPDATE settings SET changed_by = NULL",
        "PRAGMA ignore_check_constraints = ON; UPDATE settings SET value = x'00'; \
         PRAGMA ignore_check_constraints = OFF",
    ] {
        assert!(kept(bad, h.owner)?, "{bad}");
        assert!(!kept(bad, h.none)?, "{bad}");
    }
    // one that doesn't is its last changer's
    let unread = "UPDATE settings SET sealed = x'00'";
    let by_owner = format!("{unread}, changed_by = {}", h.owner.0);
    let by_none = format!("{unread}, changed_by = {}", h.none.0);
    assert!(kept(&by_owner, h.none)?);
    assert!(!kept(&by_none, h.owner)?);
    assert!(!kept(&format!("{unread}, changed_by = NULL"), h.owner)?);
    Ok(())
}

/// Gives `table` two rows alike in what its key holds once: `first`, which the key's index then lacks, and `second`
fn twice(
    d: &Desk,
    (table, columns, index): (&str, &str, &str),
    first: &[(&str, Cell)],
    second: &[(&str, Cell)],
) -> Made<()> {
    raw::as_it_was(d.store(), table, columns, index, || insert(d, table, first))?;
    insert(d, table, second)
}

const MEMBERS: (&str, &str, &str) = (
    "memberships",
    "user_id, profile_id",
    "sqlite_autoindex_memberships_1",
);
const LATEST: (&str, &str, &str) = (
    "latest_seen",
    "user_id, profile_id",
    "sqlite_autoindex_latest_seen_1",
);
const NEWS: (&str, &str, &str) = (
    "news_seen",
    "user_id, profile_id",
    "sqlite_autoindex_news_seen_1",
);
const OPTINS: (&str, &str, &str) = (
    "notify_optins",
    "user_id, profile_id, kind",
    "sqlite_autoindex_notify_optins_1",
);
const FEEDS: (&str, &str, &str) = (
    "calendar_feeds",
    "profile_id, user_id",
    "sqlite_autoindex_calendar_feeds_2",
);

fn membership(p: ProfileId, user: UserId, role: &str) -> [(&'static str, Cell); 3] {
    [
        ("user_id", int(user.0)),
        ("profile_id", int(p.0)),
        ("role", text(role)),
    ]
}

fn seen_row(p: ProfileId, user: UserId, import: i64, at: i64) -> [(&'static str, Cell); 4] {
    [
        ("user_id", int(user.0)),
        ("profile_id", int(p.0)),
        ("import_id", int(import)),
        ("at", int(at)),
    ]
}

fn feed(p: ProfileId, user: UserId, token: &str) -> [(&'static str, Cell); 4] {
    [
        ("user_id", int(user.0)),
        ("profile_id", int(p.0)),
        ("token_hash", text(token)),
        ("created", int(AT)),
    ]
}

fn optin(p: ProfileId, user: UserId) -> [(&'static str, Cell); 4] {
    [
        ("user_id", int(user.0)),
        ("profile_id", int(p.0)),
        ("kind", text("results")),
        ("created", int(AT)),
    ]
}

fn link(p: ProfileId, maker: UserId, token: &str) -> [(&'static str, Cell); 7] {
    [
        ("profile_id", int(p.0)),
        ("created_by", int(maker.0)),
        ("created_name", text("someone")),
        ("token_hash", text(token)),
        ("scope", text("{}")),
        ("created", int(AT)),
        ("expires", int(AT + 60)),
    ]
}

/// Gives the person who is no member two rows alike in each table
fn alike_in(d: &Desk, table: &str, p: ProfileId, user: UserId) -> Made<()> {
    match table {
        "memberships" => {
            let (first, second) = (membership(p, user, "viewer"), membership(p, user, "editor"));
            twice(d, MEMBERS, &first, &second)
        }
        "latest_seen" => {
            let row = seen_row(p, user, 1, AT);
            twice(d, LATEST, &row, &row)
        }
        "news_seen" => {
            let row = seen_row(p, user, 1, AT);
            twice(d, NEWS, &row, &row)
        }
        "notify_optins" => twice(d, OPTINS, &optin(p, user), &optin(p, user)),
        _ => twice(d, FEEDS, &feed(p, user, "one"), &feed(p, user, "two")),
    }
}

const KEYED: [&str; 5] = [
    "memberships",
    "latest_seen",
    "news_seen",
    "notify_optins",
    "calendar_feeds",
];

#[test]
fn rows_alike_where_one_may_be_stop_no_removal() -> Made<()> {
    for table in KEYED {
        let h = household(&format!("alike_removal_{table}"), Edition::Server)?;
        let (d, p) = (&h.desk, h.p);
        if table != "memberships" {
            member(d, p, h.none, Role::Viewer)?;
        }
        alike_in(d, table, p, h.none)?;
        assert_eq!(of(d, table, "user_id", h.none.0)?.len(), 2, "{table}");
        let was = changed(&h, |w, c| {
            access_rows::remove_member(w, p, h.none, AT, || access::end_lost_in(d, w, c))
        })?;
        assert!(was, "{table}");
        assert!(of(d, table, "user_id", h.none.0)?.is_empty(), "{table}");
        assert_eq!(of(d, "memberships", "profile_id", p.0)?.len(), 3);
        assert!(raw::sound(d.store())?, "{table}");
        assert!(schema_held(d), "{table}");
    }
    Ok(())
}

#[test]
fn a_profile_with_rows_alike_is_deleted() -> Made<()> {
    for table in KEYED {
        let h = household(&format!("alike_deletion_{table}"), Edition::Server)?;
        let (d, p) = (&h.desk, h.p);
        alike_in(d, table, p, h.none)?;
        profiles::delete(d, &h.when.by(h.owner), p, "Made Up")?;
        assert_eq!(holding(d, p)?, Vec::<String>::new(), "{table}");
        assert!(raw::sound(d.store())?, "{table}");
    }
    Ok(())
}

#[test]
fn an_account_whose_name_another_row_has_is_deleted_and_the_other_stays() -> Made<()> {
    let h = household("alike_accounts", Edition::Server)?;
    let d = &h.desk;
    let mut first = None;
    raw::as_it_was(
        d.store(),
        "users",
        "username COLLATE NOCASE",
        "sqlite_autoindex_users_1",
        || {
            first = Some(user(d, "pat", false)?);
            Ok::<_, Box<dyn std::error::Error>>(())
        },
    )?;
    let first = first.ok_or("an account")?;
    let second = user(d, "pat", false)?;
    let was = changed(&h, |w, c| {
        access_rows::delete_account(w, first, AT, || access::end_lost_in(d, w, c))
    })?;
    assert!(was);
    assert!(of(d, "users", "id", first.0)?.is_empty());
    assert_eq!(of(d, "users", "id", second.0)?.len(), 1);
    assert!(raw::sound(d.store())?);
    Ok(())
}

/// A prep item of the profile that its writer alone sees
fn private_item(d: &Desk, p: ProfileId, user: UserId) -> Made<()> {
    let cells = [
        ("profile_id", int(p.0)),
        ("private_to", int(user.0)),
        ("position", int(1)),
        ("body", text("made-up")),
        ("created_name", text("someone")),
        ("created", int(AT)),
    ];
    insert(d, "visit_prep_items", &cells)
}

#[test]
fn of_two_memberships_alike_the_lowest_role_stays() -> Made<()> {
    for (n, (one, other, stays)) in [
        ("owner", "viewer", Role::Viewer),
        ("viewer", "owner", Role::Viewer),
        ("editor", "owner", Role::Editor),
        ("viewer", "editor", Role::Viewer),
    ]
    .into_iter()
    .enumerate()
    {
        let h = household(&format!("alike_roles_{n}"), Edition::Server)?;
        let (d, p) = (&h.desk, h.p);
        let (first, second) = (membership(p, h.none, one), membership(p, h.none, other));
        twice(d, MEMBERS, &first, &second)?;
        insert(d, "share_links", &link(p, h.none, "made-up"))?;
        private_item(d, p, h.none)?;
        let found = read(d, |r| role_of(r, h.none, p))?;
        assert_eq!(found, Some(stays), "{one} {other}");
        let may = read(d, |r| access_rows::may_change(r, h.none, p))?;
        assert_eq!(may, stays != Role::Viewer, "{one} {other}");
        let opened = read(d, |r| {
            let found = links::find(r, &Secret::new("made-up"), AT, Port::Own)?;
            Ok(matches!(found, Found::Lost(_)))
        })?;
        assert!(opened, "{one} {other}");
        h.end_lost()?;
        let left = of(d, "memberships", "user_id", h.none.0)?;
        assert_eq!(left.len(), 1, "{one} {other}");
        let found = read(d, |r| role_of(r, h.none, p))?;
        assert_eq!(found, Some(stays), "{one} {other}");
        let links = of(d, "share_links", "created_by", h.none.0)?;
        assert_eq!(cell(&links[0], "revoked"), int(AT), "{one} {other}");
        // still a member: what is theirs alone stays theirs
        assert_eq!(of(d, "visit_prep_items", "private_to", h.none.0)?.len(), 1);
        assert!(raw::sound(d.store())?);
    }
    Ok(())
}

#[test]
fn of_two_markers_alike_the_newest_stays() -> Made<()> {
    for table in [LATEST, NEWS] {
        let h = household(&format!("alike_markers_{}", table.0), Edition::Server)?;
        let (d, p) = (&h.desk, h.p);
        let first = seen_row(p, h.viewer, 5, AT - 10);
        twice(d, table, &first, &seen_row(p, h.viewer, 3, AT - 20))?;
        h.end_lost()?;
        let left = of(d, table.0, "user_id", h.viewer.0)?;
        assert_eq!(left.len(), 1, "{}", table.0);
        assert_eq!(cell(&left[0], "import_id"), int(5), "{}", table.0);
        assert_eq!(cell(&left[0], "at"), int(AT - 10), "{}", table.0);
        assert!(raw::sound(d.store())?);
    }
    Ok(())
}

#[test]
fn a_marker_that_an_index_lacks_is_moved_and_not_added_again() -> Made<()> {
    let h = household("unindexed_marker", Edition::Server)?;
    let (d, p) = (&h.desk, h.p);
    imported(d, p, 5)?;
    for (table, columns, index) in [LATEST, NEWS] {
        let row = seen_row(p, h.viewer, 1, AT - 10);
        raw::as_it_was(d.store(), table, columns, index, || insert(d, table, &row))?;
    }
    seen::latest(d, &h.when.by(h.viewer), p, 5)?;
    seen::news(d, &h.when.by(h.viewer), p, 5)?;
    for table in ["latest_seen", "news_seen"] {
        let found = of(d, table, "user_id", h.viewer.0)?;
        assert_eq!(found.len(), 1, "{table}");
        assert_eq!(cell(&found[0], "import_id"), int(5), "{table}");
    }
    Ok(())
}

/// A person's saved views, as a row that holds them in the clear
fn views_row(d: &Desk, user: UserId, value: &str) -> Made<()> {
    let cells = [
        ("key", text("documents.views")),
        ("user_id", int(user.0)),
        ("value", text(value)),
        ("changed", int(AT)),
    ];
    insert(d, "settings", &cells)
}

#[test]
fn of_two_rows_of_saved_views_alike_neither_is_taken_and_no_one_else_loses() -> Made<()> {
    for deleted in [false, true] {
        let h = settled(&format!("alike_views_{deleted}"), Edition::Server)?;
        let (d, p) = (&h.desk, h.p);
        let other = format!(r#"{{"{}":["b"]}}"#, uid(d, p)?);
        write(d, |w| {
            rows_of::clear_user(w, h.viewer, "documents.views").map(drop)
        })?;
        lacking(d, "settings_key", || {
            setting(d, None, Some(h.viewer), "documents.views", &other)
        })?;
        views_row(d, h.viewer, &other)?;
        assert_eq!(of(d, "settings", "user_id", h.viewer.0)?.len(), 2);
        if deleted {
            profiles::delete(d, &h.when.by(h.owner), p, "Made Up")?;
            assert!(of(d, "settings", "user_id", h.editor.0)?.is_empty());
        } else {
            changed(&h, |w, c| {
                access_rows::remove_member(w, p, h.editor, AT, || access::end_lost_in(d, w, c))
            })?;
            assert_eq!(has(&h, h.editor)?, NOTHING);
            assert_eq!(has(&h, h.owner)?, ALL);
        }
        assert!(of(d, "settings", "user_id", h.viewer.0)?.is_empty());
        assert!(raw::sound(d.store())?);
    }
    Ok(())
}

/// Lets no row of settings that `whose` picks out be changed or removed
fn stuck(d: &Desk, whose: &str) -> Made<()> {
    for (name, before) in [("stuck_update", "UPDATE"), ("stuck_delete", "DELETE")] {
        sql(
            d,
            &format!(
                "CREATE TRIGGER {name} BEFORE {before} ON settings WHEN OLD.{whose} \
                 BEGIN SELECT RAISE(ABORT, 'stuck'); END"
            ),
        )?;
    }
    Ok(())
}

#[test]
fn saved_views_that_cannot_be_removed_stop_no_one_elses_loss() -> Made<()> {
    let h = settled("stuck_views", Edition::Server)?;
    h.remove(h.editor)?;
    h.remove(h.viewer)?;
    // the first of the two by number
    stuck(&h.desk, &format!("user_id = {}", h.editor.0))?;
    h.end_lost()?;
    assert_eq!(has(&h, h.editor)?, [0, 0, 0, 0, 0, 1]);
    assert_eq!(has(&h, h.viewer)?, NOTHING);
    assert!(of(&h.desk, "settings", "profile_id", h.p.0)?.is_empty());
    Ok(())
}

#[test]
fn a_secret_that_cannot_be_removed_stops_no_other_from_ending() -> Made<()> {
    let h = household("stuck_secret", Edition::Server)?;
    let (d, p) = (&h.desk, h.p);
    let other = profile(d, "Other")?;
    let secret = format!(r#"{{"secret":"made-up","slot":"","by":{}}}"#, h.none.0);
    for one in [p, other] {
        setting(d, Some(one), None, "_watch.receiver", &secret)?;
    }
    stuck(d, &format!("profile_id = {}", p.0))?;
    h.end_lost()?;
    assert_eq!(of(d, "settings", "profile_id", p.0)?.len(), 1);
    assert!(of(d, "settings", "profile_id", other.0)?.is_empty());
    assert!(lines(d, Some(p))?.is_empty());
    assert_eq!(lines(d, Some(other))?.len(), 1);
    Ok(())
}

#[test]
fn of_two_secrets_alike_neither_is_taken_and_the_line_names_no_one() -> Made<()> {
    let h = household("alike_secrets", Edition::Server)?;
    let (d, p) = (&h.desk, h.p);
    let secret = format!(r#"{{"secret":"made-up","slot":"","by":{}}}"#, h.owner.0);
    lacking(d, "settings_key", || {
        setting(d, Some(p), None, "_watch.receiver", &secret)
    })?;
    let cells = [
        ("key", text("_watch.receiver")),
        ("profile_id", int(p.0)),
        ("value", text("made-up")),
        ("changed", int(AT)),
        ("changed_by", int(h.owner.0)),
    ];
    insert(d, "settings", &cells)?;
    h.end_lost()?;
    assert!(rows(d, "settings")?.is_empty());
    let log = lines(d, Some(p))?;
    assert_eq!(log.len(), 1);
    assert_eq!(written(&log[0].detail), r#"{"ended":true,"maker":null}"#);
    assert!(raw::sound(d.store())?);
    Ok(())
}

/// Two rows of the profile's receiver secret, the first of which the settings' index lacks
fn two_secrets(d: &Desk, p: ProfileId, maker: UserId) -> Made<()> {
    let secret = format!(r#"{{"secret":"made-up","slot":"","by":{}}}"#, maker.0);
    lacking(d, "settings_key", || {
        setting(d, Some(p), None, "_watch.receiver", &secret)
    })?;
    let cells = [
        ("key", text("_watch.receiver")),
        ("profile_id", int(p.0)),
        ("value", text("made-up")),
        ("changed", int(AT)),
    ];
    insert(d, "settings", &cells)
}

#[test]
fn a_profile_with_two_rows_of_one_setting_is_deleted() -> Made<()> {
    let h = household("alike_settings_deletion", Edition::Server)?;
    let (d, p) = (&h.desk, h.p);
    two_secrets(d, p, h.owner)?;
    profiles::delete(d, &h.when.by(h.owner), p, "Made Up")?;
    assert_eq!(holding(d, p)?, Vec::<String>::new());
    assert!(raw::sound(d.store())?);
    Ok(())
}

#[test]
fn a_row_that_the_index_lacks_is_in_it_again_once_two_alike_are_gone() -> Made<()> {
    let h = household("alike_settings_remade", Edition::Server)?;
    let (d, p) = (&h.desk, h.p);
    two_secrets(d, p, h.owner)?;
    lacking(d, "settings_key", || setting(d, None, None, "made.up", "1"))?;
    h.end_lost()?;
    assert_eq!(rows(d, "settings")?.len(), 1);
    assert!(raw::sound(d.store())?);
    Ok(())
}

#[test]
fn a_change_ends_what_was_lost_before_it_also_where_rest_does_nothing() -> Made<()> {
    let h = household("lost_before", Edition::Server)?;
    let (d, p) = (&h.desk, h.p);
    insert(d, "share_links", &link(p, h.none, "made-up"))?;
    changed(&h, |w, _| {
        access_rows::add_member::<ActionError>(w, p, h.none, Role::Owner, AT, || Ok(()))
    })?;
    let links = of(d, "share_links", "created_by", h.none.0)?;
    assert_eq!(cell(&links[0], "revoked"), int(AT));
    Ok(())
}

#[test]
fn a_new_role_keeps_a_marker_that_an_index_lacks() -> Made<()> {
    let h = household("unindexed_marker_role", Edition::Server)?;
    let (d, p) = (&h.desk, h.p);
    imported(d, p, 5)?;
    let (table, columns, index) = NEWS;
    let row = seen_row(p, h.viewer, 1, AT - 10);
    raw::as_it_was(d.store(), table, columns, index, || insert(d, table, &row))?;
    changed(&h, |w, c| {
        access_rows::add_member(w, p, h.viewer, Role::Editor, AT, || {
            access::end_lost_in(d, w, c)
        })
    })?;
    let found = of(d, table, "user_id", h.viewer.0)?;
    assert_eq!(found.len(), 1);
    assert_eq!(cell(&found[0], "import_id"), int(1));
    Ok(())
}

/// Whether a statement is refused the schema's table, as it is wherever nothing has let it in
fn schema_held(d: &Desk) -> bool {
    sql(d, "UPDATE sqlite_schema SET sql = sql").is_err()
}

#[test]
fn a_change_that_fails_twice_leaves_the_schema_held() -> Made<()> {
    let h = household("held_after_two_tries", Edition::Server)?;
    let (d, p) = (&h.desk, h.p);
    let added = changed(&h, |w, _| {
        access_rows::add_member::<ActionError>(w, p, UserId(999), Role::Viewer, AT, || Ok(()))
    });
    assert!(added.is_err());
    assert!(schema_held(d));
    Ok(())
}

#[test]
fn a_member_removed_after_two_rows_became_one_leaves_nothing_private() -> Made<()> {
    let h = household("triggers_back", Edition::Server)?;
    let (d, p) = (&h.desk, h.p);
    let (first, second) = (
        membership(p, h.none, "viewer"),
        membership(p, h.none, "editor"),
    );
    twice(d, MEMBERS, &first, &second)?;
    private_item(d, p, h.editor)?;
    h.end_lost()?;
    h.remove(h.editor)?;
    assert!(of(d, "visit_prep_items", "private_to", h.editor.0)?.is_empty());
    Ok(())
}

/// Puts `bytes` where the account's role in the profile was written as `role`, which the column's check refuses
fn unreadable_role(d: &Desk, user: UserId, role: &str) -> Made<()> {
    sql(
        d,
        &format!(
            "PRAGMA ignore_check_constraints = ON; \
             UPDATE memberships NOT INDEXED SET role = x'00' WHERE user_id = {} AND role = '{role}'; \
             PRAGMA ignore_check_constraints = OFF",
            user.0
        ),
    )
}

#[test]
fn of_two_memberships_alike_a_role_that_reads_counts() -> Made<()> {
    for (n, (one, other)) in [("owner", "viewer"), ("viewer", "owner")]
        .into_iter()
        .enumerate()
    {
        let h = household(&format!("alike_one_unread_{n}"), Edition::Server)?;
        let (d, p) = (&h.desk, h.p);
        let (first, second) = (membership(p, h.none, one), membership(p, h.none, other));
        twice(d, MEMBERS, &first, &second)?;
        unreadable_role(d, h.none, "viewer")?;
        assert_eq!(
            read(d, |r| role_of(r, h.none, p))?,
            Some(Role::Owner),
            "{n}"
        );
        assert!(read(d, |r| access_rows::may_change(r, h.none, p))?, "{n}");
        h.end_lost()?;
        let left = of(d, "memberships", "user_id", h.none.0)?;
        assert_eq!(left.len(), 1, "{n}");
        assert_eq!(cell(&left[0], "role"), text("owner"), "{n}");
    }
    Ok(())
}

#[test]
fn of_two_memberships_alike_that_do_not_read_one_stays_and_gives_nothing() -> Made<()> {
    let h = household("alike_both_unread", Edition::Server)?;
    let (d, p) = (&h.desk, h.p);
    let (first, second) = (
        membership(p, h.none, "owner"),
        membership(p, h.none, "viewer"),
    );
    twice(d, MEMBERS, &first, &second)?;
    unreadable_role(d, h.none, "owner")?;
    unreadable_role(d, h.none, "viewer")?;
    h.end_lost()?;
    assert_eq!(of(d, "memberships", "user_id", h.none.0)?.len(), 1);
    assert!(read(d, |r| role_of(r, h.none, p)).is_err());
    assert!(!read(d, |r| access_rows::may_change(r, h.none, p))?);
    Ok(())
}

fn owners(d: &Desk, p: ProfileId, without: Option<UserId>) -> Made<i64> {
    read(d, |r| access_rows::active_owners(r, p, without))
}

fn alone(d: &Desk, user: UserId) -> Made<Vec<(ProfileId, Option<String>)>> {
    read(d, |r| access_rows::sole_owned(r, user))
}

#[test]
fn the_active_owners_of_a_profile_are_counted_without_one() -> Made<()> {
    let h = household("active_owners", Edition::Server)?;
    let (d, p) = (&h.desk, h.p);
    assert_eq!(owners(d, p, None)?, 1);
    assert_eq!(owners(d, p, Some(h.owner))?, 0);
    assert_eq!(owners(d, p, Some(h.editor))?, 1);
    member(d, p, h.none, Role::Owner)?;
    assert_eq!(owners(d, p, None)?, 2);
    assert_eq!(owners(d, p, Some(h.owner))?, 1);
    for off in ["1", "2", "x'00'", "'no'"] {
        sql(
            d,
            &format!("UPDATE users SET disabled = {off} WHERE id = {}", h.none.0),
        )?;
        assert_eq!(owners(d, p, None)?, 1, "{off}");
    }
    Ok(())
}

#[test]
fn what_an_account_alone_owns_is_listed_by_name() -> Made<()> {
    let h = household("sole_owned", Edition::Server)?;
    let (d, p) = (&h.desk, h.p);
    let [banana, apple] = [profile(d, "Banana")?, profile(d, "apple")?];
    for one in [banana, apple] {
        member(d, one, h.owner, Role::Owner)?;
    }
    let named = |profile: ProfileId, name: &str| (profile, Some(name.to_owned()));
    let all = [
        named(apple, "apple"),
        named(banana, "Banana"),
        named(p, "Made Up"),
    ];
    assert_eq!(alone(d, h.owner)?, all);
    assert_eq!(alone(d, h.editor)?, []);
    member(d, p, h.none, Role::Owner)?;
    assert_eq!(alone(d, h.owner)?, all[..2]);
    sql(
        d,
        &format!("UPDATE users SET disabled = 1 WHERE id = {}", h.none.0),
    )?;
    assert_eq!(alone(d, h.owner)?, all);
    // one that is switched off has them all the same, as 0.4.2 lists them
    assert_eq!(alone(d, h.none)?, []);
    sql(
        d,
        &format!("UPDATE users SET disabled = 1 WHERE id = {}", h.owner.0),
    )?;
    assert_eq!(alone(d, h.owner)?, all);
    sql(
        d,
        &format!("UPDATE profiles SET name = x'00' WHERE id = {}", apple.0),
    )?;
    assert!(alone(d, h.owner)?.contains(&(apple, None)));
    Ok(())
}

#[test]
fn of_memberships_alike_an_owner_is_counted_by_the_lowest_role() -> Made<()> {
    let h = household("owners_alike", Edition::Server)?;
    let (d, p) = (&h.desk, h.p);
    let (first, second) = (
        membership(p, h.none, "owner"),
        membership(p, h.none, "viewer"),
    );
    twice(d, MEMBERS, &first, &second)?;
    assert_eq!(owners(d, p, None)?, 1);
    assert_eq!(owners(d, p, Some(h.owner))?, 0);
    assert_eq!(alone(d, h.owner)?, [(p, Some("Made Up".to_owned()))]);
    assert_eq!(alone(d, h.none)?, []);
    sql(
        d,
        &format!("UPDATE users SET disabled = 1 WHERE id = {}", h.owner.0),
    )?;
    assert_eq!(owners(d, p, None)?, 0);
    assert_eq!(alone(d, h.none)?, []);
    let two = household("owners_alike_owner", Edition::Server)?;
    let (d, p) = (&two.desk, two.p);
    let row = membership(p, two.none, "owner");
    twice(d, MEMBERS, &row, &row)?;
    assert_eq!(owners(d, p, None)?, 2);
    assert_eq!(alone(d, two.owner)?, []);
    assert_eq!(alone(d, two.none)?, []);
    Ok(())
}

#[test]
fn a_secret_ends_also_where_its_line_cannot_be_written() -> Made<()> {
    let h = settled("no_line", Edition::Server)?;
    let (d, p) = (&h.desk, h.p);
    sql(
        d,
        "CREATE TRIGGER no_line BEFORE INSERT ON activity BEGIN SELECT RAISE(ABORT, 'stuck'); END",
    )?;
    let was = changed(&h, |w, c| {
        access_rows::remove_member(w, p, h.editor, AT, || access::end_lost_in(d, w, c))
    })?;
    assert!(was);
    assert_eq!(has(&h, h.editor)?, NOTHING);
    assert!(of(d, "settings", "profile_id", p.0)?.is_empty());
    assert!(lines(d, Some(p))?.is_empty());
    Ok(())
}

#[test]
fn a_row_the_index_lacks_is_in_it_again_after_a_profile_with_two_alike_is_deleted() -> Made<()> {
    let h = household("alike_deletion_remade", Edition::Server)?;
    let (d, p) = (&h.desk, h.p);
    two_secrets(d, p, h.owner)?;
    lacking(d, "settings_key", || setting(d, None, None, "made.up", "1"))?;
    profiles::delete(d, &h.when.by(h.owner), p, "Made Up")?;
    assert_eq!(holding(d, p)?, Vec::<String>::new());
    assert!(raw::sound(d.store())?);
    Ok(())
}

/// Gives the row of `table` another token, its index keeping the entry of the one before and none of the new one
fn token_changed(d: &Desk, table: &str) -> Made<()> {
    let index = format!("sqlite_autoindex_{table}_1");
    raw::as_it_was(d.store(), table, "token_hash", &index, || {
        sql(d, &format!("UPDATE {table} SET token_hash = 'new'"))
    })
}

#[test]
fn a_feeds_old_address_that_an_index_kept_opens_nothing() -> Made<()> {
    let h = household("old_feed_address", Edition::Server)?;
    let (d, p) = (&h.desk, h.p);
    insert(d, "calendar_feeds", &feed(p, h.owner, "old"))?;
    token_changed(d, "calendar_feeds")?;
    read(d, |r| {
        let found = feeds::find(r, p, &Secret::new("old"), Port::Own)?;
        assert!(matches!(found, Found::None), "{found:?}");
        Ok(())
    })
}

#[test]
fn a_links_old_address_that_an_index_kept_opens_nothing() -> Made<()> {
    let h = household("old_link_address", Edition::Server)?;
    let (d, p) = (&h.desk, h.p);
    insert(d, "share_links", &link(p, h.owner, "old"))?;
    token_changed(d, "share_links")?;
    read(d, |r| {
        let found = links::find(r, &Secret::new("old"), AT, Port::Own)?;
        assert!(matches!(found, Found::None), "{found:?}");
        Ok(())
    })
}

#[test]
fn the_settings_read_with_a_profile_are_of_its_members_alone() -> Made<()> {
    let h = household("entry_left_whole", Edition::Server)?;
    let (d, p) = (&h.desk, h.p);
    member(d, p, h.none, Role::Viewer)?;
    // the index that the members of a profile are found by keeps the entry
    lacking(d, "memberships_profile", || {
        write(d, |w| memberships::delete(w, p, h.none.0).map(drop))
    })?;
    for user in [h.owner, h.none] {
        setting(d, None, Some(user), "dates.timeZone", "\"UTC\"")?;
    }
    let key = Path::new(env!("CARGO_MANIFEST_DIR")).join("../store/tests/data/recorded/key");
    let ring = Keyring::parse(&fs::read(key)?)?;
    let mut of_whom = Vec::new();
    read(d, |r| {
        whole::of_profile(r, &ring, p, "settings", |names, row| {
            let at = names.iter().position(|name| name == "user_id");
            if let Some(Held::Int(user)) = at.and_then(|at| row.get(at)) {
                of_whom.push(*user);
            }
        })
    })?;
    assert_eq!(of_whom, [h.owner.0]);
    Ok(())
}

/// A line of the profile's log from long ago, which the indexes of `index` lack
fn old_line(d: &Desk, p: ProfileId, index: &str) -> Made<()> {
    let cells = [
        ("at", int(1)),
        ("profile_id", int(p.0)),
        ("actor", text("robin")),
        ("action", text("view")),
    ];
    lacking(d, index, || insert(d, "activity", &cells))
}

#[test]
fn an_old_line_that_an_index_lacks_stops_no_end_of_access() -> Made<()> {
    for index in ["activity_profile", "activity_seen"] {
        let h = settled(&format!("old_line_{index}"), Edition::Server)?;
        let (d, p) = (&h.desk, h.p);
        old_line(d, p, index)?;
        let was = changed(&h, |w, c| {
            access_rows::remove_member(w, p, h.editor, AT, || access::end_lost_in(d, w, c))
        })?;
        assert!(was);
        assert_eq!(has(&h, h.editor)?, NOTHING);
        let log = lines(d, Some(p))?;
        assert_eq!(log.len(), 1, "{index}");
        assert!(log[0].action == Action::WatchSecret, "{index}");
        assert!(raw::sound(d.store())?, "{index}");
    }
    Ok(())
}

#[test]
fn an_old_line_that_an_index_lacks_stops_no_other_act() -> Made<()> {
    let h = household("old_line_rename", Edition::Server)?;
    let (d, p) = (&h.desk, h.p);
    old_line(d, p, "activity_profile")?;
    profiles::rename(d, &h.when.by(h.owner), p, "Other")?;
    let log = lines(d, Some(p))?;
    assert_eq!(log.len(), 1);
    assert!(log[0].action == Action::Rename);
    Ok(())
}

/// What is left of a person's access to the profile, put there as an earlier loss that ended nothing leaves it
fn left_from_before(h: &Household, user: UserId) -> Made<()> {
    let (d, p) = (&h.desk, h.p);
    insert(d, "latest_seen", &seen_row(p, user, 1, AT - 10))?;
    insert(d, "notify_optins", &optin(p, user))?;
    insert(d, "calendar_feeds", &feed(p, user, "left"))?;
    insert(d, "share_links", &link(p, user, "left"))
}

/// What of it is there still: markers looked at, opt-ins, feeds, links that open
fn left(h: &Household, user: UserId) -> Made<[usize; 4]> {
    let had = has(h, user)?;
    Ok([had[0], had[2], had[3], had[4]])
}

#[test]
fn a_higher_role_brings_back_nothing_left_from_before() -> Made<()> {
    let h = household("before_set_role", Edition::Server)?;
    let (d, p) = (&h.desk, h.p);
    insert(d, "share_links", &link(p, h.viewer, "left"))?;
    changed(&h, |w, c| {
        access_rows::set_role(w, p, h.viewer, Role::Owner, AT, || {
            access::end_lost_in(d, w, c)
        })
    })?;
    assert_eq!(left(&h, h.viewer)?, [0, 0, 0, 0]);
    Ok(())
}

#[test]
fn an_account_switched_on_brings_back_nothing_left_from_before() -> Made<()> {
    let h = household("before_set_disabled", Edition::Server)?;
    let (d, p) = (&h.desk, h.p);
    sql(
        d,
        &format!("UPDATE users SET disabled = 1 WHERE id = {}", h.editor.0),
    )?;
    left_from_before(&h, h.editor)?;
    let secret = format!(r#"{{"secret":"made-up","slot":"","by":{}}}"#, h.editor.0);
    setting(d, Some(p), None, "_watch.receiver", &secret)?;
    changed(&h, |w, c| {
        access_rows::set_disabled(w, h.editor, false, AT, || access::end_lost_in(d, w, c))
    })?;
    assert_eq!(left(&h, h.editor)?, [1, 0, 0, 0]);
    assert!(of(d, "settings", "profile_id", p.0)?.is_empty());
    Ok(())
}

#[test]
fn a_new_member_has_nothing_left_from_before() -> Made<()> {
    let h = household("before_add_member", Edition::Server)?;
    let (d, p) = (&h.desk, h.p);
    left_from_before(&h, h.none)?;
    let views = format!(r#"{{"{}":["a"]}}"#, uid(d, p)?);
    setting(d, None, Some(h.none), "documents.views", &views)?;
    let secret = format!(r#"{{"secret":"made-up","slot":"","by":{}}}"#, h.none.0);
    setting(d, Some(p), None, "_watch.receiver", &secret)?;
    imported(d, p, 7)?;
    let was = changed(&h, |w, c| {
        access_rows::add_member(w, p, h.none, Role::Owner, AT, || {
            access::end_lost_in(d, w, c)
        })
    })?;
    assert!(!was);
    assert_eq!(has(&h, h.none)?, [0, 1, 0, 0, 0, 0]);
    assert_eq!(marker(d, "news_seen", p, h.none)?, Some((int(7), int(AT))));
    assert!(of(d, "settings", "profile_id", p.0)?.is_empty());
    assert_eq!(read(d, |r| role_of(r, h.none, p))?, Some(Role::Owner));
    Ok(())
}

#[test]
fn a_member_added_again_has_one_row_with_the_new_role() -> Made<()> {
    for unindexed in [false, true] {
        let h = household(&format!("added_again_{unindexed}"), Edition::Server)?;
        let (d, p) = (&h.desk, h.p);
        let (table, columns, index) = MEMBERS;
        let row = membership(p, h.none, "owner");
        if unindexed {
            raw::as_it_was(d.store(), table, columns, index, || insert(d, table, &row))?;
        } else {
            insert(d, table, &row)?;
        }
        insert(d, "news_seen", &seen_row(p, h.none, 2, AT - 10))?;
        insert(d, "share_links", &link(p, h.none, "made-up"))?;
        imported(d, p, 7)?;
        let was = changed(&h, |w, _| {
            access_rows::add_member::<ActionError>(w, p, h.none, Role::Viewer, AT, || Ok(()))
        })?;
        assert!(was);
        assert_eq!(of(d, "memberships", "user_id", h.none.0)?.len(), 1);
        assert_eq!(read(d, |r| role_of(r, h.none, p))?, Some(Role::Viewer));
        // a member keeps their marker, and their links end with the role that let them make one
        assert_eq!(
            marker(d, "news_seen", p, h.none)?,
            Some((int(2), int(AT - 10)))
        );
        let links = of(d, "share_links", "created_by", h.none.0)?;
        assert_eq!(cell(&links[0], "revoked"), int(AT));
    }
    Ok(())
}

/// A change made where what was left is another person's: each of the five ends it
#[test]
fn each_change_of_access_ends_what_anyone_has_lost() -> Made<()> {
    for n in 0..6 {
        let h = household(&format!("each_change_{n}"), Edition::Server)?;
        let (d, p) = (&h.desk, h.p);
        let lost = user(d, "lee", false)?;
        left_from_before(&h, lost)?;
        changed(&h, |w, _| {
            let none = || Ok::<_, ActionError>(());
            match n {
                0 => access_rows::remove_member(w, p, h.editor, AT, none),
                // one who is no member: nothing of theirs to change
                1 => access_rows::remove_member(w, p, h.none, AT, none),
                2 => access_rows::set_role(w, p, h.editor, Role::Viewer, AT, none),
                3 => access_rows::set_disabled(w, h.editor, true, AT, none),
                4 => access_rows::delete_account(w, h.editor, AT, none),
                _ => access_rows::add_member(w, p, h.none, Role::Viewer, AT, none),
            }
        })?;
        assert_eq!(left(&h, lost)?, [0, 0, 0, 0], "{n}");
    }
    Ok(())
}

#[test]
fn an_account_switched_off_or_deleted_is_signed_out_everywhere() -> Made<()> {
    let h = household("signed_out_everywhere", Edition::Server)?;
    let d = &h.desk;
    let browser = |user: UserId| {
        let cells = [
            ("token_hash", text("made-up-browser")),
            ("user_id", int(user.0)),
            ("created", int(AT)),
            ("last_seen", int(AT)),
        ];
        insert(d, "devices", &cells)
    };
    for (token, user) in [("one", h.editor), ("two", h.viewer), ("three", h.owner)] {
        session(d, user, token)?;
        browser(user)?;
    }
    let held = |user: UserId| -> Made<[usize; 2]> {
        Ok([
            of(d, "sessions", "user_id", user.0)?.len(),
            of(d, "devices", "user_id", user.0)?.len(),
        ])
    };
    let none = || Ok::<_, ActionError>(());
    changed(&h, |w, _| {
        access_rows::set_disabled(w, h.editor, true, AT, none)
    })?;
    assert_eq!(held(h.editor)?, [0, 0]);
    assert_eq!(held(h.viewer)?, [1, 1]);
    // switching one on signs no one out
    changed(&h, |w, _| {
        access_rows::set_disabled(w, h.owner, false, AT, none)
    })?;
    assert_eq!(held(h.owner)?, [1, 1]);
    changed(&h, |w, _| {
        access_rows::delete_account(w, h.viewer, AT, none)
    })?;
    assert_eq!(held(h.viewer)?, [0, 0]);
    assert_eq!(held(h.owner)?, [1, 1]);
    Ok(())
}

/// Leaves the key's index of memberships naming the person who is no member, as a removed member's entry left behind
/// does: its row is another's by now
fn entry_left(h: &Household) -> Made<()> {
    let (d, p) = (&h.desk, h.p);
    let (table, columns, index) = MEMBERS;
    let other = profile(d, "Other")?;
    member(d, p, h.none, Role::Owner)?;
    raw::as_it_was(d.store(), table, columns, index, || {
        write(d, |w| memberships::delete(w, p, h.none.0).map(drop))?;
        member(d, other, h.admin, Role::Owner)
    })
}

#[test]
fn an_entry_left_of_a_removed_member_gives_nothing() -> Made<()> {
    let h = household("entry_left", Edition::Server)?;
    let (d, p) = (&h.desk, h.p);
    entry_left(&h)?;
    left_from_before(&h, h.none)?;
    assert_eq!(read(d, |r| role_of(r, h.none, p))?, None);
    assert_eq!(
        denied(profiles::rename(d, &h.when.by(h.none), p, "Theirs"))?,
        Denied::NoProfile
    );
    assert!(!read(d, |r| access_rows::may_change(r, h.none, p))?);
    let token = Secret::new("left");
    read(d, |r| {
        let link = links::find(r, &token, AT, Port::Own)?;
        assert!(matches!(link, Found::Lost(_)), "{link:?}");
        let feed = feeds::find(r, p, &token, Port::Own)?;
        assert!(matches!(feed, Found::Lost(_)), "{feed:?}");
        let kind = Notice::Results;
        assert!(optins::wanting(r, p, kind)?.is_empty());
        assert_eq!(optins::first_wanting(r, p, kind)?, None);
        assert!(!optins::wants(r, h.none, p, kind)?);
        assert!(optins::choices(r, h.none)?.is_empty());
        Ok(())
    })?;
    let secret = format!(r#"{{"secret":"made-up","slot":"","by":{}}}"#, h.none.0);
    setting(d, Some(p), None, "_watch.receiver", &secret)?;
    let was = changed(&h, |w, c| {
        access_rows::remove_member(w, p, h.none, AT, || access::end_lost_in(d, w, c))
    })?;
    assert!(!was);
    assert_eq!(left(&h, h.none)?, [0, 0, 0, 0]);
    assert!(of(d, "settings", "profile_id", p.0)?.is_empty());
    Ok(())
}

#[test]
fn a_removed_member_whose_entry_was_left_can_be_added_again() -> Made<()> {
    let h = household("entry_left_added_again", Edition::Server)?;
    let (d, p) = (&h.desk, h.p);
    entry_left(&h)?;
    let was = changed(&h, |w, _| {
        access_rows::add_member::<ActionError>(w, p, h.none, Role::Viewer, AT, || Ok(()))
    })?;
    assert!(!was);
    assert_eq!(read(d, |r| role_of(r, h.none, p))?, Some(Role::Viewer));
    assert!(raw::sound(d.store())?);
    Ok(())
}

#[test]
fn a_member_that_the_keys_own_index_lacks_is_changed_and_removed() -> Made<()> {
    for n in 0..4 {
        let h = household(&format!("key_lacks_{n}"), Edition::Server)?;
        let (d, p) = (&h.desk, h.p);
        let (table, columns, index) = MEMBERS;
        let row = membership(p, h.none, "editor");
        raw::as_it_was(d.store(), table, columns, index, || insert(d, table, &row))?;
        let was = changed(&h, |w, _| {
            let none = || Ok::<_, ActionError>(());
            match n {
                0 => access_rows::remove_member(w, p, h.none, AT, none),
                1 => access_rows::set_role(w, p, h.none, Role::Viewer, AT, none),
                2 => access_rows::set_disabled(w, h.none, true, AT, none),
                _ => access_rows::delete_account(w, h.none, AT, none),
            }
        })?;
        assert!(was, "{n}");
        let found = of(d, "memberships", "user_id", h.none.0)?;
        match n {
            1 => assert_eq!(cell(&found[0], "role"), text("viewer")),
            2 => assert_eq!(found.len(), 1),
            _ => assert!(found.is_empty(), "{n}"),
        }
    }
    Ok(())
}
