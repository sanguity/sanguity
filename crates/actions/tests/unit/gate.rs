//! The one way to the write lock: who is let in, what is saved and logged, and what is left where an act fails

use std::fs;
use std::io::Write as _;
use std::path::{Path, PathBuf};
use std::sync::{Arc, mpsc};
use std::thread;
use std::time::Duration;

use pycompat::date::DateTime;
use pycompat::json::{Int, Object, Value};
use pycompat::zone::Zone;
use records::Edition;
use records::LogicError;
use store::activity::{Action, System};
use store::error::StoreError;
use store::files;
use store::rows::install::settings;
use store::rows::people::{Role, memberships, profiles, sessions, users};
use store::rows::{ProfileId, UserId};
use store::tx::{Read, Write};
use store::undo::{self, Table, TakeBack};

use super::{
    Need, act, allowed, keep_days_given, log, log_line, not_moved, person_zone, same_version, today,
};
use crate::call::{By, Call};
use crate::desk::Given;
use crate::done::{ActionError, Denied, Kind, Rev, Said};
use crate::ears::Heard;
use crate::uploads::Written;
use crate::{Desk, Done};

use crate::common::Made;
use crate::common::desk::{AT, listening, open, scratch, server};
use crate::common::helper::Listening;
use crate::common::rows::{lines, member, profile, read, session, user, write};

fn at(text: &str) -> Made<DateTime> {
    Ok(DateTime::parse(text).ok_or("a time")?)
}

fn utc() -> Zone {
    Zone::utc()
}

fn open_session(_: &Read<'_>) -> Result<(), ActionError> {
    Ok(())
}

fn person(user: UserId) -> By<'static> {
    By::Person {
        user,
        name: "robin",
        session: Some(41),
        ip: Some("192.0.2.7"),
    }
}

fn call<'a>(by: By<'a>, zone: &'a Zone) -> Made<Call<'a>> {
    Ok(Call {
        by,
        still: &open_session,
        now: at("2026-11-15T12:00:00+00:00")?,
        zone,
    })
}

/// A desk with one profile and one member of it
fn one(test: &str, role: Role) -> Made<(Desk, UserId, ProfileId)> {
    let d = server(test)?;
    let u = user(&d, "robin", false)?;
    let p = profile(&d, "Sample")?;
    member(&d, p, u, role)?;
    Ok((d, u, p))
}

/// An act that writes a line and a row of `meta`, and says that it ran
fn write_something(
    d: &Desk,
    c: &Call<'_>,
    need: Need,
    p: Option<ProfileId>,
    ran: &mut bool,
) -> Result<Done<()>, ActionError> {
    act(d, c, need, |w| {
        *ran = true;
        w.meta_set("made_up", Some("1"))?;
        log(d, w, c, p, Action::Rename, &Value::Null)
    })
}

fn nothing_written(d: &Desk, p: ProfileId) -> Made<bool> {
    Ok(read(d, |r| r.meta("made_up"))?.is_none() && lines(d, Some(p))?.is_empty())
}

/// The days kept where the environment says nothing
fn keep_days(read: &Read<'_>) -> Result<Option<u32>, StoreError> {
    keep_days_given(read, &Given::default())
}

#[test]
fn a_role_is_enough_or_more() -> Made<()> {
    let (d, u, p) = one("a_role_is_enough", Role::Editor)?;
    let zone = utc();
    let c = call(person(u), &zone)?;
    for at_least in [Role::Viewer, Role::Editor] {
        act(&d, &c, Need::Role(p, at_least), |_| Ok(()))?;
    }
    let refused = act(&d, &c, Need::Role(p, Role::Owner), |_| Ok(()));
    assert!(matches!(
        refused,
        Err(ActionError::Denied(Denied::NeedsRole(Role::Owner)))
    ));
    Ok(())
}

#[test]
fn the_role_is_asked_under_the_lock() -> Made<()> {
    let (d, u, p) = one("the_role_is_asked_under_the_lock", Role::Editor)?;
    let zone = utc();
    let c = call(person(u), &zone)?;
    let (taken, is_taken) = mpsc::channel();
    let mut ran = false;
    let refused = thread::scope(|scope| {
        let d = &d;
        // another's write takes the role away, and is saved a while after the act was asked for
        let other = scope.spawn(move || {
            d.store().write(
                |_| Ok::<_, StoreError>(()),
                |w| {
                    let viewer = [memberships::Change::Role(Role::Viewer)];
                    memberships::update(w, p, u.0, &viewer)?;
                    taken.send(()).ok(); // weakened: the test fails below where nothing was sent
                    thread::sleep(Duration::from_millis(300));
                    Ok(())
                },
            )
        });
        is_taken.recv()?;
        let refused = write_something(d, &c, Need::Role(p, Role::Editor), Some(p), &mut ran);
        other.join().map_err(|_| "the other write")??;
        Made::Ok(refused)
    })?;
    assert!(matches!(
        refused,
        Err(ActionError::Denied(Denied::NeedsRole(Role::Editor)))
    ));
    assert!(!ran);
    assert!(nothing_written(&d, p)?);
    Ok(())
}

#[test]
fn no_membership_is_no_profile() -> Made<()> {
    let (d, _, p) = one("no_membership_is_no_profile", Role::Owner)?;
    let other = user(&d, "alex", true)?;
    let zone = utc();
    let mut ran = false;
    let refused = write_something(
        &d,
        &call(person(other), &zone)?,
        Need::Role(p, Role::Viewer),
        Some(p),
        &mut ran,
    );
    assert!(matches!(
        refused,
        Err(ActionError::Denied(Denied::NoProfile))
    ));
    assert!(!ran);
    assert!(nothing_written(&d, p)?);
    // a profile that is gone is none for a program either
    let program = call(By::Program(System::CommandLine), &zone)?;
    let gone = Need::Role(ProfileId(p.0 + 1), Role::Viewer);
    let refused = write_something(&d, &program, gone, None, &mut ran);
    assert!(matches!(
        refused,
        Err(ActionError::Denied(Denied::NoProfile))
    ));
    assert!(!ran);
    Ok(())
}

#[test]
fn a_session_ended_meanwhile_is_signed_out() -> Made<()> {
    let (d, u, p) = one("a_session_ended_meanwhile", Role::Owner)?;
    let sid = session(&d, u)?;
    let still = move |r: &Read<'_>| match sessions::get(r, u, sid) {
        Ok(Some(_)) => Ok(()),
        _ => Err(Denied::SignedOut.into()),
    };
    let zone = utc();
    let mut c = call(person(u), &zone)?;
    c.still = &still;
    act(&d, &c, Need::Role(p, Role::Owner), |_| Ok(()))?;
    write(&d, |w| sessions::delete(w, u, sid))?;
    let mut ran = false;
    for need in [Need::Role(p, Role::Viewer), Need::Own(u), Need::Nobody] {
        let refused = write_something(&d, &c, need, Some(p), &mut ran);
        assert!(
            matches!(refused, Err(ActionError::Denied(Denied::SignedOut))),
            "{need:?}"
        );
    }
    assert!(!ran);
    assert!(nothing_written(&d, p)?);
    Ok(())
}

#[test]
fn an_admin_is_one_that_is_enabled_and_signed_in() -> Made<()> {
    let d = server("an_admin_is_one")?;
    let admin = user(&d, "robin", true)?;
    let plain = user(&d, "alex", false)?;
    let zone = utc();
    let not_admin = |by, still: &dyn Fn(&Read<'_>) -> Result<(), ActionError>| -> Made<bool> {
        let mut c = call(by, &zone)?;
        c.still = still;
        let refused = act(&d, &c, Need::Admin, |_| Ok(()));
        Ok(matches!(
            refused,
            Err(ActionError::Denied(Denied::NotAdmin))
        ))
    };
    let ended = |_: &Read<'_>| Err(Denied::SignedOut.into());
    assert!(!not_admin(person(admin), &open_session)?);
    assert!(!not_admin(By::Program(System::CommandLine), &open_session)?);
    assert!(not_admin(person(plain), &open_session)?);
    assert!(not_admin(person(UserId(999)), &open_session)?);
    // an ended session is answered as every admin's check answers
    assert!(not_admin(person(admin), &ended)?);
    write(&d, |w| {
        users::update(w, admin, &[users::Change::Disabled(true)])
    })?;
    assert!(not_admin(person(admin), &open_session)?);
    Ok(())
}

#[test]
fn own_is_the_account_itself() -> Made<()> {
    let (d, u, _) = one("own_is_the_account", Role::Viewer)?;
    let other = user(&d, "alex", false)?;
    let zone = utc();
    let c = call(person(u), &zone)?;
    act(&d, &c, Need::Own(u), |_| Ok(()))?;
    act(&d, &c, Need::Nobody, |_| Ok(()))?;
    let refused = act(&d, &c, Need::Own(other), |_| Ok(()));
    assert!(matches!(
        refused,
        Err(ActionError::Denied(Denied::NoProfile))
    ));
    Ok(())
}

#[test]
fn a_phone_s_person_owns_every_profile_there_is() -> Made<()> {
    let d = open("a_phone_s_person", Edition::Phone, false)?;
    let u = user(&d, "robin", false)?;
    let p = profile(&d, "Sample")?;
    let zone = utc();
    let mut c = call(person(u), &zone)?;
    c.by = By::Person {
        user: u,
        name: "robin",
        session: None,
        ip: None,
    };
    act(&d, &c, Need::Role(p, Role::Owner), |_| Ok(()))?;
    let gone = Need::Role(ProfileId(p.0 + 1), Role::Viewer);
    let refused = act(&d, &c, gone, |_| Ok(()));
    assert!(matches!(
        refused,
        Err(ActionError::Denied(Denied::NoProfile))
    ));
    // the phone's person is no admin
    let refused = act(&d, &c, Need::Admin, |_| Ok(()));
    assert!(matches!(
        refused,
        Err(ActionError::Denied(Denied::NotAdmin))
    ));
    Ok(())
}

#[test]
fn a_program_needs_no_role_and_logs_as_itself() -> Made<()> {
    let (d, u, p) = one("a_program_needs_no_role", Role::Viewer)?;
    let zone = utc();
    let program = call(By::Program(System::CommandLine), &zone)?;
    let mut ran = false;
    write_something(&d, &program, Need::Role(p, Role::Owner), Some(p), &mut ran)?;
    assert!(ran);
    let line = lines(&d, Some(p))?.into_iter().next().ok_or("a line")?;
    assert_eq!(line.actor, "command line");
    assert_eq!((line.actor_id, line.session, line.ip), (None, None, None));
    assert_eq!(line.action, Action::Rename);
    assert_eq!(line.at, AT);
    // a person's line holds who they are and where they are
    let c = call(person(u), &zone)?;
    let mut detail = Object::new();
    detail.insert("count", Value::Int(Int::Small(2)));
    let detail = Value::Object(detail);
    act(&d, &c, Need::Nobody, |w| {
        log(&d, w, &c, None, Action::SettingsUser, &detail)
    })?;
    let line = lines(&d, None)?.into_iter().next().ok_or("a line")?;
    assert_eq!((line.actor.as_str(), line.actor_id), ("robin", Some(u)));
    // a session is written only on the lines kept once for each, which this isn't
    assert_eq!(line.session, None);
    assert_eq!(line.ip.as_deref(), Some("192.0.2.7"));
    assert_eq!(line.detail.get("count"), Some(&Value::Int(Int::Small(2))));
    Ok(())
}

#[test]
fn a_demo_logs_nothing() -> Made<()> {
    let d = open("a_demo_logs_nothing", Edition::Server, true)?;
    let zone = utc();
    let c = call(By::Program(System::CommandLine), &zone)?;
    act(&d, &c, Need::Nobody, |w| {
        log(&d, w, &c, None, Action::Setup, &Value::Null)
    })?;
    assert!(lines(&d, None)?.is_empty());
    Ok(())
}

fn set_days(d: &Desk, text: &str) -> Made<()> {
    write(d, |w| {
        w.meta_set("activity_pruned", None)?;
        let set = settings::Set {
            key: "activity.days",
            value: settings::Value::Plain(text),
            changed: AT,
            changed_by: None,
        };
        settings::set_install(w, &set)
    })
}

#[test]
fn old_lines_go_by_the_days_saved() -> Made<()> {
    let d = server("old_lines_go_by_the_days_saved")?;
    let zone = utc();
    // a line of early 2025, then one of today: how many are left
    let left = |days: Option<&str>| -> Made<usize> {
        let mut c = call(By::Program(System::CommandLine), &zone)?;
        write(&d, |w| {
            w.meta_set("activity_pruned", None)?;
            Ok(())
        })?;
        c.now = at("2025-01-01T12:00:00+00:00")?;
        act(&d, &c, Need::Nobody, |w| {
            log(&d, w, &c, None, Action::Setup, &Value::Null)
        })?;
        if let Some(days) = days {
            set_days(&d, days)?;
        } else {
            write(&d, |w| {
                w.meta_set("activity_pruned", None)?;
                Ok(())
            })?;
        }
        c.now = at("2026-11-15T12:00:00+00:00")?;
        act(&d, &c, Need::Nobody, |w| {
            log(&d, w, &c, None, Action::Password, &Value::Null)
        })?;
        Ok(lines(&d, None)?.len())
    };
    // none saved: a year
    assert_eq!(left(None)?, 1);
    assert_eq!(left(Some("3650"))?, 3);
    // what can't be told deletes nothing: two more lines each turn
    assert_eq!(left(Some("\"ten\""))?, 5);
    assert_eq!(left(Some("29"))?, 7);
    assert_eq!(left(Some("3651"))?, 9);
    // 30 days: every line of 2025 goes, and today's six stay
    assert_eq!(left(Some("30"))?, 6);
    assert_eq!(read(&d, keep_days)?, Some(30));
    // the days that can be saved
    for (days, kept) in [("3650", Some(3650)), ("3651", None), ("29", None)] {
        set_days(&d, days)?;
        assert_eq!(read(&d, keep_days)?, kept, "{days}");
    }
    Ok(())
}

#[test]
fn a_write_inside_a_write_is_busy() -> Made<()> {
    let d = server("a_write_inside_a_write_is_busy")?;
    let zone = utc();
    let c = call(By::Program(System::CommandLine), &zone)?;
    let mut inner = None;
    write(&d, |_| {
        inner = Some(act(&d, &c, Need::Nobody, |_| Ok(())));
        Ok(())
    })?;
    assert!(matches!(
        inner,
        Some(Err(ActionError::Store(StoreError::Busy)))
    ));
    Ok(())
}

#[test]
fn what_is_done_says_the_revision_and_whether_a_row_changed() -> Made<()> {
    let (d, u, p) = one("what_is_done", Role::Owner)?;
    let zone = utc();
    let c = call(person(u), &zone)?;
    let need = Need::Role(p, Role::Owner);
    let nothing = act(&d, &c, need, |_| Ok(7))?;
    assert_eq!(
        (
            nothing.value,
            nothing.rev,
            nothing.changed,
            nothing.hook_failed
        ),
        (7, Some(Rev(3)), false, false)
    );
    // the revision is the one saved, not the one found
    let bumped = act(&d, &c, need, |w| Ok(w.bump(p)?))?;
    assert_eq!((bumped.rev, bumped.changed), (Some(Rev(4)), true));
    let gone = act(&d, &c, need, |w| Ok(profiles::delete(w, p)?))?;
    assert_eq!((gone.rev, gone.value), (None, true));
    let none = act(&d, &c, Need::Nobody, |_| Ok(()))?;
    assert_eq!(none.rev, None);
    // what runs once it is saved may fail: it is saved all the same, and the caller is told
    let failed = act(&d, &c, Need::Nobody, |w| {
        w.meta_set("saved", Some("1"))?;
        w.after_commit(|| panic!("made up"));
        Ok(())
    })?;
    assert!(failed.hook_failed);
    assert_eq!(read(&d, |r| r.meta("saved"))?.as_deref(), Some("1"));
    Ok(())
}

#[test]
fn not_sent_is_stale_too() {
    let words = "Someone changed this since you opened it: load it again to see their change, then make yours.";
    for sent in [None, Some("b"), Some("")] {
        let refused = same_version(sent, "a");
        let Err(ActionError::Said(said)) = refused else {
            panic!("{sent:?} was taken");
        };
        assert_eq!((said.kind, said.words.as_ref()), (Kind::Stale, words));
        assert_eq!(said.more, None);
    }
    assert!(same_version(Some("a"), "a").is_ok());
}

#[test]
fn words_never_reach_debug() {
    let mut said = Said::new(Kind::Wrong, "Sample result 5.4".to_owned());
    said.more = Some(Box::new(Value::Str("Sample name".to_owned())));
    assert_eq!(format!("{said:?}"), "Said(Wrong)");
    assert_eq!(said.to_string(), "Said(Wrong)");
    let error = ActionError::from(said);
    for shown in [
        format!("{error:?}"),
        format!("{error:#?}"),
        error.to_string(),
    ] {
        assert_eq!(shown, "Said(Wrong)");
    }
    let others = [
        (ActionError::from(Denied::NotAdmin), "Denied(NotAdmin)"),
        (ActionError::from(StoreError::Busy), "Store(Busy)"),
        (ActionError::from(LogicError::Taken), "Logic(Taken)"),
        (ActionError::Unreadable, "Unreadable"),
    ];
    for (error, shown) in others {
        assert_eq!(format!("{error:?}"), shown);
    }
}

#[test]
fn a_share_link_s_holder_is_let_in_where_nothing_is_asked() -> Made<()> {
    let (d, u, p) = one("a_share_link_s_holder", Role::Owner)?;
    let zone = utc();
    let c = call(By::Program(System::ShareLink), &zone)?;
    act(&d, &c, Need::Nobody, |_| Ok(()))?;
    let mut ran = false;
    let refusals = [
        (Need::Role(p, Role::Viewer), Denied::NoProfile),
        (Need::Role(p, Role::Owner), Denied::NoProfile),
        (Need::Own(u), Denied::NoProfile),
        (Need::Admin, Denied::NotAdmin),
    ];
    for (need, refusal) in refusals {
        let refused = write_something(&d, &c, need, Some(p), &mut ran);
        assert!(
            matches!(&refused, Err(ActionError::Denied(said)) if *said == refusal),
            "{need:?}"
        );
    }
    assert!(!ran);
    assert!(nothing_written(&d, p)?);
    Ok(())
}

#[test]
fn a_removed_account_is_let_in_for_nothing_and_named_in_a_line() -> Made<()> {
    let (d, u, p) = one("a_removed_account", Role::Owner)?;
    let zone = utc();
    let removed = By::Removed {
        ip: Some("192.0.2.9"),
    };
    let c = call(removed, &zone)?;
    let mut ran = false;
    let refusals = [
        (Need::Role(p, Role::Viewer), Denied::NoProfile),
        (Need::Own(u), Denied::NoProfile),
        (Need::Admin, Denied::NotAdmin),
        (Need::Nobody, Denied::SignedOut),
    ];
    for (need, refusal) in refusals {
        let refused = write_something(&d, &c, need, Some(p), &mut ran);
        assert!(
            matches!(&refused, Err(ActionError::Denied(said)) if *said == refusal),
            "{need:?}"
        );
    }
    assert!(!ran);
    write(&d, |w| {
        let given = Given::default();
        log_line(
            w,
            &c,
            (false, &given),
            Some(p),
            Action::Upload,
            &Value::Null,
            None,
        )
    })?;
    let line = lines(&d, Some(p))?.into_iter().next().ok_or("a line")?;
    assert_eq!(
        (line.actor.as_str(), line.actor_id),
        ("removed account", None)
    );
    assert!(line.actor_removed);
    assert_eq!(
        (line.session, line.ip.as_deref()),
        (None, Some("192.0.2.9"))
    );
    assert!(read(&d, |r| Ok(person_zone(r, &c).is_ok()))?);
    Ok(())
}

#[test]
fn a_line_can_be_told_from_others_of_its_kind() -> Made<()> {
    let d = server("a_line_can_be_told")?;
    let zone = utc();
    let c = call(By::Program(System::StartUp), &zone)?;
    let written = |demo| {
        write(&d, |w| {
            let given = Given::default();
            log_line(
                w,
                &c,
                (demo, &given),
                None,
                Action::Setup,
                &Value::Null,
                Some("k"),
            )
        })
    };
    written(true)?;
    assert!(lines(&d, None)?.is_empty());
    written(false)?;
    let line = lines(&d, None)?.into_iter().next().ok_or("a line")?;
    assert_eq!(line.item.as_deref(), Some("k"));
    Ok(())
}

#[test]
fn a_session_is_asked_of_a_program_too() -> Made<()> {
    let (d, _, p) = one("a_session_is_asked_of_a_program", Role::Owner)?;
    let zone = utc();
    let mut c = call(By::Program(System::CommandLine), &zone)?;
    let ended = |_: &Read<'_>| Err(Denied::SignedOut.into());
    c.still = &ended;
    for need in [Need::Role(p, Role::Viewer), Need::Nobody] {
        let refused = act(&d, &c, need, |_| Ok(()));
        assert!(
            matches!(refused, Err(ActionError::Denied(Denied::SignedOut))),
            "{need:?}"
        );
    }
    let refused = act(&d, &c, Need::Admin, |_| Ok(()));
    assert!(matches!(
        refused,
        Err(ActionError::Denied(Denied::NotAdmin))
    ));
    Ok(())
}

#[test]
fn what_can_t_be_told_of_a_session_is_said_as_it_is() -> Made<()> {
    let d = server("what_can_t_be_told")?;
    let admin = user(&d, "robin", true)?;
    let p = profile(&d, "Sample")?;
    let zone = utc();
    let mut c = call(person(admin), &zone)?;
    let unread = |_: &Read<'_>| Err(ActionError::Store(StoreError::Busy));
    c.still = &unread;
    for need in [Need::Admin, Need::Role(p, Role::Viewer), Need::Nobody] {
        let refused = act(&d, &c, need, |_| Ok(()));
        assert!(
            matches!(refused, Err(ActionError::Store(StoreError::Busy))),
            "{need:?}"
        );
    }
    Ok(())
}

#[test]
fn a_second_need_is_asked_inside_an_act() -> Made<()> {
    let (d, u, p) = one("a_second_need", Role::Editor)?;
    let zone = utc();
    let c = call(person(u), &zone)?;
    act(&d, &c, Need::Nobody, |w| {
        allowed(&d, &c, w, Need::Role(p, Role::Editor))?;
        let more = allowed(&d, &c, w, Need::Admin);
        assert!(matches!(more, Err(ActionError::Denied(Denied::NotAdmin))));
        Ok(())
    })?;
    Ok(())
}

#[test]
fn a_new_revision_is_said_once_saved() -> Made<()> {
    let ears = Arc::new(Listening::default());
    let d = listening("a_new_revision", Edition::Server, false, Arc::clone(&ears))?;
    let u = user(&d, "robin", false)?;
    let p = profile(&d, "Sample")?;
    member(&d, p, u, Role::Owner)?;
    let zone = utc();
    let c = call(person(u), &zone)?;
    let need = Need::Role(p, Role::Owner);
    let heard = || ears.0.lock().map(|mut heard| std::mem::take(&mut *heard));
    // the revision as it was
    act(&d, &c, need, |_| Ok(()))?;
    // rolled back
    let failed = act(&d, &c, need, |w| {
        w.bump(p)?;
        Err::<(), _>(ActionError::Unreadable)
    });
    assert!(failed.is_err());
    assert_eq!(heard().map_err(|_| "the ears")?, []);
    act(&d, &c, need, |w| {
        w.bump(p)?;
        w.bump(p)?;
        Ok(())
    })?;
    let said = [Heard::RecordsChanged(p, Rev(5))];
    assert_eq!(heard().map_err(|_| "the ears")?, said);
    // another need: what it changed is the act's to say
    act(&d, &c, Need::Nobody, |w| Ok(w.bump(p)?))?;
    assert_eq!(heard().map_err(|_| "the ears")?, []);
    Ok(())
}

#[test]
fn own_is_any_program_s() -> Made<()> {
    let (d, u, _) = one("own_is_any_program_s", Role::Viewer)?;
    let zone = utc();
    let c = call(By::Program(System::CommandLine), &zone)?;
    act(&d, &c, Need::Own(u), |_| Ok(()))?;
    Ok(())
}

#[test]
fn a_version_not_sent_is_taken_where_it_may_be() {
    let words = "made up";
    for sent in [None, Some("a")] {
        assert!(not_moved(sent, "a", words).is_ok(), "{sent:?}");
    }
    for sent in [Some("b"), Some("")] {
        let Err(ActionError::Said(said)) = not_moved(sent, "a", words) else {
            panic!("{sent:?} was taken");
        };
        assert_eq!((said.kind, said.words.as_ref()), (Kind::Stale, words));
    }
}

/// An act that makes `files`, then does as `ends` says
fn make_files(
    d: &Desk,
    c: &Call<'_>,
    need: Need,
    files: &[PathBuf],
    ends: impl FnOnce(&Write<'_>) -> Result<(), ActionError>,
) -> Result<Done<()>, ActionError> {
    act(d, c, need, |w| {
        let mut made = Written::of(w);
        for file in files {
            made.make(file)?
                .write_all(b"made up")
                .map_err(StoreError::from)?;
        }
        ends(w)
    })
}

#[test]
fn a_file_stays_once_the_write_is_saved_and_not_otherwise() -> Made<()> {
    let (d, u, p) = one("a_file_stays_once_saved", Role::Editor)?;
    let folder = scratch("a_file_stays_once_saved_files")?;
    let zone = utc();
    let c = call(person(u), &zone)?;
    let need = Need::Role(p, Role::Editor);
    // the folders on the way are made
    let kept = [folder.join("deep/er/kept")];
    make_files(&d, &c, need, &kept, |_| Ok(()))?;
    assert_eq!(fs::read(&kept[0])?, b"made up");
    // what is saved stays, whatever a closure does then
    let hooked = [folder.join("hooked")];
    let done = make_files(&d, &c, need, &hooked, |w| {
        w.after_commit(|| panic!("made up"));
        Ok(())
    })?;
    assert!(done.hook_failed && hooked[0].exists());
    let lost = [folder.join("lost"), folder.join("also")];
    let failed = make_files(&d, &c, need, &lost, |_| {
        // still there: they go after the write is rolled back
        assert!(lost.iter().all(|file| file.exists()));
        Err(ActionError::Unreadable)
    });
    assert!(failed.is_err());
    assert!(lost.iter().all(|file| !file.exists()));
    let panicked = [folder.join("panicked")];
    let caught = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
        make_files(&d, &c, need, &panicked, |_| panic!("made up")).map(drop)
    }));
    assert!(caught.is_err() && !panicked[0].exists());
    Ok(())
}

#[test]
fn a_file_that_was_there_stays_as_it_was() -> Made<()> {
    let (d, u, p) = one("a_file_that_was_there", Role::Editor)?;
    let folder = scratch("a_file_that_was_there_files")?;
    let zone = utc();
    let c = call(person(u), &zone)?;
    let need = Need::Role(p, Role::Editor);
    let there = folder.join("there");
    fs::write(&there, b"from before")?;
    let refused = make_files(&d, &c, need, std::slice::from_ref(&there), |_| Ok(()));
    assert!(matches!(refused, Err(ActionError::Store(_))));
    assert_eq!(fs::read(&there)?, b"from before");
    // and one made before it goes
    let files = [folder.join("made"), there.clone()];
    assert!(make_files(&d, &c, need, &files, |_| Ok(())).is_err());
    assert!(!files[0].exists() && there.exists());
    // one that is already gone is passed over, and the next goes all the same
    let files = [folder.join("gone"), folder.join("next")];
    let failed = make_files(&d, &c, need, &files, |_| {
        fs::remove_file(&files[0]).map_err(StoreError::from)?;
        Err(ActionError::Unreadable)
    });
    assert!(failed.is_err() && !files[1].exists());
    Ok(())
}

#[test]
fn a_sealed_file_is_made_the_same_way() -> Made<()> {
    let (d, u, p) = one("a_sealed_file", Role::Editor)?;
    let folder = scratch("a_sealed_file_files")?;
    let zone = utc();
    let c = call(person(u), &zone)?;
    let need = Need::Role(p, Role::Editor);
    let (kept, lost) = (folder.join("kept"), folder.join("lost"));
    let seal = |path: &Path, fails: bool| {
        act(&d, &c, need, |w| {
            Written::of(w).seal(path, d.store().keys(), |to| {
                to.write(b"made up")?;
                Ok(())
            })?;
            if fails {
                return Err(ActionError::Unreadable);
            }
            Ok(())
        })
    };
    seal(&kept, false)?;
    assert!(seal(&lost, true).is_err());
    assert!(!lost.exists());
    assert_eq!(
        files::open_sealed(&kept, d.store().keys(), 100)?,
        b"made up"
    );
    // a seal that fails leaves nothing, though the write goes on; one that is there stays
    let half = folder.join("half");
    act(&d, &c, need, |w| {
        let mut made = Written::of(w);
        let failed = made.seal(&half, d.store().keys(), |_| Err(StoreError::Busy));
        assert_eq!(failed, Err(StoreError::Busy));
        assert!(!half.exists());
        assert!(made.seal(&kept, d.store().keys(), |_| Ok(())).is_err());
        Ok(())
    })?;
    assert!(!half.exists());
    assert_eq!(
        files::open_sealed(&kept, d.store().keys(), 100)?,
        b"made up"
    );
    Ok(())
}

fn zone_set(d: &Desk, u: UserId, text: &str) -> Made<()> {
    write(d, |w| {
        let set = settings::Set {
            key: "dates.timeZone",
            value: settings::Value::Plain(text),
            changed: AT,
            changed_by: None,
        };
        settings::set_user(w, u, &set)
    })
}

#[test]
fn today_is_the_person_s_own_day() -> Made<()> {
    let (d, u, _) = one("today_is_the_person_s_own_day", Role::Owner)?;
    let server_zone = Zone::named("America/New_York").ok_or("a zone")?;
    let mut c = call(person(u), &server_zone)?;
    // 23:30 on the 14th in New York, and the 15th in Auckland
    c.now = at("2026-11-15T04:30:00+00:00")?;
    let day = |c: &Call<'_>| -> Made<String> {
        Ok(read(&d, |r| Ok(today(r, c).map(|day| day.isoformat())))??)
    };
    assert_eq!(day(&c)?, "2026-11-14");
    zone_set(&d, u, "\"Pacific/Auckland\"")?;
    assert_eq!(day(&c)?, "2026-11-15");
    // one that is no zone is as none
    zone_set(&d, u, "\"Nowhere/Made_Up\"")?;
    assert_eq!(day(&c)?, "2026-11-14");
    zone_set(&d, u, "\"Pacific/Auckland\"")?;
    c.by = By::Program(System::CommandLine);
    assert_eq!(day(&c)?, "2026-11-14");
    c.by = person(u);
    assert_eq!(
        read(&d, |r| Ok(person_zone(r, &c)
            .map(|zone| zone.name().to_owned())
            .ok()))?
        .as_deref(),
        Some("Pacific/Auckland")
    );
    // a row of the person's that can't be read is passed over
    let mut row = Object::new();
    row.insert("user_id", Value::Int(Int::Small(u.0)));
    row.insert("key", Value::Str("units".to_owned()));
    row.insert("value", Value::Str("\"si\"".to_owned()));
    row.insert("changed", Value::Str("x".to_owned()));
    let p = profile(&d, "Other")?;
    write(&d, |w| {
        let back = TakeBack {
            table: Table::Settings,
            instead: None,
            row: &row,
            person: Some(u),
            profile: p,
        };
        undo::take_back_row(w, &back)?;
        Ok(())
    })?;
    let unread = read(&d, |r| {
        Ok(settings::of_user(r, u)?.iter().any(Result::is_err))
    })?;
    assert!(unread);
    assert_eq!(day(&c)?, "2026-11-15");
    Ok(())
}

#[test]
fn the_install_s_zone_is_under_the_person_s() -> Made<()> {
    let (d, u, _) = one("the_install_s_zone", Role::Owner)?;
    let server_zone = Zone::named("America/New_York").ok_or("a zone")?;
    let mine = call(person(u), &server_zone)?;
    let zone = |c: &Call<'_>| -> Made<String> {
        Ok(read(&d, |r| {
            Ok(person_zone(r, c).map(|zone| zone.name().to_owned()))
        })??)
    };
    let install = |text: &str| {
        write(&d, |w| {
            let set = settings::Set {
                key: "dates.timeZone",
                value: settings::Value::Plain(text),
                changed: AT,
                changed_by: None,
            };
            settings::set_install(w, &set)
        })
    };
    install("\"Pacific/Auckland\"")?;
    assert_eq!(zone(&mine)?, "Pacific/Auckland");
    // a program goes by it too
    let program = call(By::Program(System::CommandLine), &server_zone)?;
    assert_eq!(zone(&program)?, "Pacific/Auckland");
    zone_set(&d, u, "\"Asia/Tokyo\"")?;
    assert_eq!(zone(&mine)?, "Asia/Tokyo");
    assert_eq!(zone(&program)?, "Pacific/Auckland");
    // an empty one of the person's is over the install's, and so is one that is no zone: the server's
    for own in ["\"\"", "\"Nowhere/Made_Up\""] {
        zone_set(&d, u, own)?;
        assert_eq!(zone(&mine)?, "America/New_York", "{own}");
    }
    Ok(())
}

#[test]
fn a_sealed_setting_is_read() -> Made<()> {
    let (d, u, _) = one("a_sealed_setting_is_read", Role::Owner)?;
    write(&d, |w| {
        let set = settings::Set {
            key: "dates.timeZone",
            value: settings::Value::Sealed("\"Pacific/Auckland\""),
            changed: AT,
            changed_by: None,
        };
        settings::set_user(w, u, &set)
    })?;
    let zone = utc();
    let c = call(person(u), &zone)?;
    assert_eq!(
        read(&d, |r| Ok(person_zone(r, &c)
            .map(|zone| zone.name().to_owned())
            .ok()))?
        .as_deref(),
        Some("Pacific/Auckland")
    );
    Ok(())
}

#[test]
fn the_time_of_an_act_is_in_seconds_whatever_its_offset() -> Made<()> {
    let zone = utc();
    let mut c = call(By::Program(System::CommandLine), &zone)?;
    for at_text in [
        "2026-11-15T12:00:00+00:00",
        "2026-11-15T17:30:00+05:30",
        "2026-11-15T04:00:00-08:00",
    ] {
        c.now = at(at_text)?;
        assert_eq!(c.seconds(), AT, "{at_text}");
    }
    Ok(())
}

#[test]
fn modules_use_only_what_is_below_them() -> Made<()> {
    // lowest first; those of one line may use each other
    const ORDER: &[&[&str]] = &[
        &["done"],
        &["call"],
        &["helper", "ears"],
        &["desk", "gate"],
        &["uploads"],
        &[
            "settings", "person", "access", "seen", "prep", "card", "own", "costs", "labs", "docs",
        ],
        &[
            "fixes", "marks", "meds", "profiles", "cycle", "typed", "imports", "jobs", "phone",
        ],
        &["out", "backup", "restore", "sweep"],
    ];
    let level = |name: &str| ORDER.iter().position(|line| line.contains(&name));
    let src = Path::new(env!("CARGO_MANIFEST_DIR")).join("src");
    let mut folders = vec![src.clone()];
    let mut seen = Vec::new();
    let mut wrong = Vec::new();
    while let Some(folder) = folders.pop() {
        for entry in fs::read_dir(folder)? {
            let path = entry?.path();
            if path.is_dir() {
                folders.push(path);
                continue;
            }
            let shown = path.strip_prefix(&src)?.to_string_lossy().into_owned();
            let top = shown.split(['/', '.']).next().ok_or("a name")?.to_owned();
            // the crate's root names every module
            let own = match top.as_str() {
                "lib" => ORDER.len(),
                top => level(top).ok_or_else(|| format!("{top}: not in the order"))?,
            };
            let code = fs::read_to_string(&path)?;
            for line in against_the_order(&shown, &code, own, &level) {
                wrong.push(format!("{shown}: {line}"));
            }
            seen.push(top);
        }
    }
    assert!(wrong.is_empty(), "{wrong:#?}");
    for name in ORDER.iter().flat_map(|line| line.iter()) {
        assert!(seen.iter().any(|seen| seen == name), "{name}: no module");
    }
    Ok(())
}

/// What may follow the first line only a test is built with
fn wiring(line: &str) -> bool {
    line.is_empty()
        || line.starts_with("//")
        || line.starts_with("#[path = ")
        || line == "#[cfg(test)]"
        || line == "extern crate self as actions;"
        || (line.starts_with("mod ") && line.ends_with(';'))
}

/// The lines of the module `shown` that use what is above it, reach the crate's root by `super`, write to a store
/// where only the gate may, or come after its tests' wiring
fn against_the_order(
    shown: &str,
    code: &str,
    own: usize,
    level: &dyn Fn(&str) -> Option<usize>,
) -> Vec<String> {
    // the files, beside the gate's, that take the write lock themselves
    const WRITE: &[&str] = &[];
    let path = shown.trim_end_matches(".rs");
    let path = path.trim_end_matches("/mod");
    let depth = match path {
        "lib" => 0,
        path => path.split('/').count(),
    };
    let mut wrong = Vec::new();
    let mut tests = false;
    // how deep in `mod x { .. }` of its own the line is
    let mut within: Vec<usize> = Vec::new();
    let mut braces = 0;
    for line in code.lines().map(str::trim_ascii) {
        tests |= line == "#[cfg(test)]";
        if tests {
            if !wiring(line) {
                wrong.push(line.to_owned());
            }
            continue;
        }
        if line.starts_with("//") {
            continue;
        }
        let bare: String = line.chars().filter(|c| !matches!(c, ' ' | '\t')).collect();
        let writes = [".write(", ".write::<", "Store::write"];
        if shown != "gate.rs" && !WRITE.contains(&shown) && writes.iter().any(|w| bare.contains(w))
        {
            wrong.push(line.to_owned());
        }
        let mut supers = 0;
        let mut rest = bare.as_str();
        while let Some(at) = rest.find("super::") {
            rest = rest.get(at..).unwrap_or_default();
            let mut chain = 0;
            while let Some(after) = rest.strip_prefix("super::") {
                chain += 1;
                rest = after;
            }
            supers = supers.max(chain);
        }
        if supers > 0 && supers >= depth + within.len() {
            wrong.push(line.to_owned());
        }
        for after in line.split("crate::").skip(1) {
            let name: String = after
                .chars()
                .take_while(|c| c.is_ascii_alphanumeric() || *c == '_')
                .collect();
            if level(&name).is_none_or(|used| used > own) {
                wrong.push(line.to_owned());
            }
        }
        if line.contains("mod ") && line.ends_with('{') {
            within.push(braces);
        }
        braces += line.matches('{').count();
        braces = braces.saturating_sub(line.matches('}').count());
        if within.last().is_some_and(|at| braces <= *at) {
            within.pop();
        }
    }
    wrong
}

#[test]
fn the_order_is_not_got_round() {
    let level = |name: &str| ["done", "desk"].iter().position(|one| *one == name);
    let wrong = |shown: &str, code: &str| !against_the_order(shown, code, 0, &level).is_empty();
    // one `super` reaches the module above; from a top module that is the crate
    assert!(wrong("done.rs", "use super::desk::Desk;"));
    assert!(wrong("own/mod.rs", "use super::desk;"));
    assert!(wrong("own/family.rs", "use super::super::desk;"));
    assert!(wrong("own/family.rs", "use {super::super::desk};"));
    assert!(!wrong("own/family.rs", "use super::journal;"));
    assert!(!wrong("done.rs", "mod inner {\n    use super::Rev;\n}"));
    assert!(wrong("done.rs", "mod inner {\n}\nuse super::Rev;"));
    assert!(wrong(
        "done.rs",
        "mod inner {\n    use super::super::desk;\n}"
    ));
    assert!(wrong("done.rs", "use crate::desk::Desk;"));
    // nothing but the wiring after the tests
    let tests = "#[cfg(test)]\n#[path = \"../tests/unit/x.rs\"]\nmod tests;";
    assert!(!wrong("done.rs", tests));
    assert!(wrong(
        "done.rs",
        &format!("{tests}\nuse crate::desk::Desk;")
    ));
    // the gate alone takes the write lock
    for write in [
        "d.store().write(|_| Ok(()), f)",
        "    .write(may, f)",
        "store.write::<(), StoreError, _, _>(may, f)",
        "Store::write(&store, may, f)",
    ] {
        assert!(wrong("own/family.rs", write), "{write}");
        assert!(!wrong("gate.rs", write), "{write}");
    }
    assert!(!wrong("out.rs", "to.write_all(&bytes)?;"));
}

#[test]
fn a_line_written_without_a_desk_keeps_the_days_the_environment_gives() -> Made<()> {
    let d = server("a_line_without_a_desk")?;
    let zone = utc();
    let mut c = call(By::Program(System::CommandLine), &zone)?;
    let written = |c: &Call<'_>, given: Given| {
        write(&d, |w| {
            log_line(
                w,
                c,
                (false, &given),
                None,
                Action::Setup,
                &Value::Null,
                None,
            )
        })
    };
    let years = |n| Given {
        activity_days: Some(n),
        ..Given::default()
    };
    c.now = at("2025-01-01T12:00:00+00:00")?;
    written(&c, years(3650))?;
    c.now = at("2026-11-15T12:00:00+00:00")?;
    written(&c, years(3650))?;
    assert_eq!(lines(&d, None)?.len(), 2);
    // never fewer than 30 days, whatever is said
    c.now = at("2026-11-25T12:00:00+00:00")?;
    written(&c, years(5))?;
    assert_eq!(lines(&d, None)?.len(), 2);
    Ok(())
}
