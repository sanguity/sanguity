//! What a desk gives that needs no reading

use std::fs;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Arc, Barrier, mpsc};
use std::thread;
use std::time::Duration;

use pycompat::date::DateTime;
use pycompat::json::{self, Options};
use pycompat::zone::Zone;
use records::Edition;
use records::assemble::{Assembled, Mode};
use records::snapshot::ctx::{Attached, FileRef};
use records::snapshot::load::LoadError;
use records::snapshot::rows::RowsError;
use store::activity::System;
use store::error::StoreError;
use store::open::{Options as Opening, Store};
use store::rows::entries::med_entries;
use store::rows::people::{Role, profiles};
use store::rows::records::imports;
use store::rows::versions;
use store::rows::{ProfileId, UserId};
use store::sealed::Kept;
use store::tx::{Read, Write};

use super::{Desk, UploadLimits, same_path, summary_of, tell, unloaded};
use crate::call::{By, Call};
use crate::done::{ActionError, Denied, JobId, Kind, Rev};
use crate::ears::Heard;

use crate::common::Made;
use crate::common::desk::{AT, listening, open, scratch, server};
use crate::common::helper::Listening;
use crate::common::rows::{member, profile, read, user, write};

const MIB: u64 = 1024 * 1024;

#[test]
fn a_desk_is_shared_between_threads() {
    fn shared<T: Send + Sync>() {}
    shared::<Desk>();
}

#[test]
fn an_upload_s_limits_are_0_4_2_s() {
    let of = |edition| {
        let limits = UploadLimits::of(edition);
        (
            limits.file_bytes / MIB,
            limits.total_bytes / MIB,
            limits.files,
            limits.zip_ratio,
        )
    };
    assert_eq!(of(Edition::Server), (4096, 16384, 20000, 200));
    assert_eq!(of(Edition::Phone), (1000, 2000, 5000, 200));
}

#[test]
fn the_rules_are_told_the_day_of_the_server_s_zone() -> Made<()> {
    let d = server("the_rules_are_told_the_day")?;
    let zone = Zone::named("Pacific/Auckland").ok_or("a zone")?;
    let call = Call {
        by: By::Program(System::StartUp),
        still: &|_| Ok(()),
        now: DateTime::parse("2026-11-15T23:30:00+00:00").ok_or("a time")?,
        zone: &zone,
    };
    let ctx = d.ctx(&call);
    assert_eq!(ctx.today.isoformat(), "2026-11-16");
    assert_eq!(ctx.edition, Edition::Server);
    Ok(())
}

#[test]
fn what_is_told_is_heard_once_it_is_saved() -> Made<()> {
    let ears = Arc::new(Listening::default());
    let d = listening("what_is_told", Edition::Server, false, Arc::clone(&ears))?;
    let heard = || ears.0.lock().map(|heard| heard.len()).unwrap_or(usize::MAX);
    write(&d, |w| {
        tell(&d, w, Heard::JobWaits(JobId(1)));
        assert_eq!(heard(), 0);
        Ok(())
    })?;
    assert_eq!(heard(), 1);
    let refused = write(&d, |w| {
        tell(&d, w, Heard::DocumentsAdded(ProfileId(1)));
        Err::<(), _>(store::error::StoreError::Busy)
    });
    assert!(refused.is_err());
    assert_eq!(heard(), 1);
    Ok(())
}

#[test]
fn the_helper_and_the_limits_are_the_desk_s() -> Made<()> {
    let d = server("the_helper_and_the_limits")?;
    assert!(!d.helper().stop(JobId(1)));
    let mut limits = d.limits();
    assert_eq!(limits.files, 20000);
    limits.files = 3;
    d.set_limits(limits);
    assert_eq!(d.limits().files, 3);
    Ok(())
}

const NOON: &str = "2026-11-15T12:00:00+00:00";

fn open_session(_: &Read<'_>) -> Result<(), ActionError> {
    Ok(())
}

fn asked<'a>(
    by: By<'a>,
    still: &'a dyn Fn(&Read<'_>) -> Result<(), ActionError>,
    at: &str,
    zone: &'a Zone,
) -> Made<Call<'a>> {
    Ok(Call {
        by,
        still,
        now: DateTime::parse(at).ok_or("a time")?,
        zone,
    })
}

/// The system, at noon
fn system(zone: &Zone) -> Made<Call<'_>> {
    asked(By::Program(System::StartUp), &open_session, NOON, zone)
}

/// A medication of a person's own, which alone gives a profile records; the revision isn't raised
fn put(w: &Write<'_>, p: ProfileId, name: &str) -> Result<i64, StoreError> {
    let text = format!(r#"{{"own":true,"key":"own-{name}","name":"{name}"}}"#);
    let options = Options {
        max_depth: 4,
        keep_decimals: false,
    };
    let body = json::read(&text, &options).map_err(|_| StoreError::Constraint)?;
    let new = med_entries::New {
        id: None,
        body: &Kept(body.value),
        created_by: None,
        created_name: "robin",
        created: 5,
        changed_by: None,
        changed_name: None,
        changed: None,
    };
    med_entries::insert(w, p, &new)
}

/// [`put`] as a change is saved
fn add(d: &Desk, p: ProfileId, name: &str) -> Made<i64> {
    write(d, |w| {
        let id = put(w, p, name)?;
        w.bump(p)?;
        Ok(id)
    })
}

/// A profile with one medication, at revision 4
fn one(d: &Desk) -> Made<ProfileId> {
    let p = profile(d, "Made up")?;
    add(d, p, "First")?;
    Ok(p)
}

fn set_rev(d: &Desk, p: ProfileId, rev: i64) -> Made<()> {
    write(d, |w| {
        profiles::update(w, p, &[profiles::Change::RecordsRev(rev)])?;
        Ok(())
    })
}

fn records(d: &Desk, c: &Call<'_>, p: ProfileId) -> Made<Arc<Assembled>> {
    Ok(d.records(c, p)?.ok_or("records")?)
}

fn says(records: &Arc<Assembled>, name: &str) -> bool {
    String::from_utf8_lossy(records.page()).contains(name)
}

#[test]
fn records_are_kept_until_a_write() -> Made<()> {
    let d = server("records_are_kept_until_a_write")?;
    let zone = Zone::utc();
    let c = system(&zone)?;
    let p = one(&d)?;
    let first = records(&d, &c, p)?;
    assert!(says(&first, "First"));
    assert!(Arc::ptr_eq(&first, &records(&d, &c, p)?));
    add(&d, p, "Second")?;
    let second = records(&d, &c, p)?;
    assert!(!Arc::ptr_eq(&first, &second));
    assert!(says(&second, "Second"));
    Ok(())
}

#[test]
fn a_write_that_changed_nothing_keeps_them() -> Made<()> {
    let d = server("a_write_that_changed_nothing")?;
    let zone = Zone::utc();
    let c = system(&zone)?;
    let p = one(&d)?;
    let first = records(&d, &c, p)?;
    write(&d, |_| Ok(()))?;
    user(&d, "robin", false)?;
    assert!(Arc::ptr_eq(&first, &records(&d, &c, p)?));
    Ok(())
}

#[test]
fn a_profile_with_nothing_has_no_records() -> Made<()> {
    let d = server("a_profile_with_nothing")?;
    let zone = Zone::utc();
    let c = system(&zone)?;
    let p = profile(&d, "Made up")?;
    assert!(d.records(&c, p)?.is_none());
    assert!(d.records(&c, p)?.is_none());
    assert!(d.opened(&c, p)?.is_none());
    let gone = d.records(&c, ProfileId(99));
    assert!(matches!(gone, Err(ActionError::Denied(Denied::NoProfile))));
    Ok(())
}

#[test]
fn inside_a_transaction_they_are_as_written_and_not_kept() -> Made<()> {
    let d = server("inside_a_transaction")?;
    let zone = Zone::utc();
    let c = system(&zone)?;
    let p = one(&d)?;
    let kept = records(&d, &c, p)?;
    let taken_back = d.store().write(
        |_| Ok::<_, ActionError>(()),
        |w| {
            put(w, p, "Second")?;
            // before the revision is raised, and after
            let before = within(&d, w, &c, p)?;
            assert!(says(&before.records, "Second"));
            let found = versions::of_profile(w, p)?;
            for row in &before.rows.med_entries {
                let version = found
                    .of("med_entries", row.id)
                    .ok_or(ActionError::Unreadable)?;
                assert!(says(&before.records, &format!(r#""rev":"{version}""#)));
            }
            assert_eq!((before.rev, before.rows.med_entries.len()), (Rev(4), 2));
            w.bump(p)?;
            let after = within(&d, w, &c, p)?;
            assert_eq!(after.rev, Rev(5));
            assert!(!Arc::ptr_eq(&before.records, &after.records));
            Err::<(), _>(ActionError::Unreadable)
        },
    );
    assert!(taken_back.is_err());
    assert!(Arc::ptr_eq(&kept, &records(&d, &c, p)?));
    add(&d, p, "Third")?;
    let next = records(&d, &c, p)?;
    assert!(says(&next, "Third") && !says(&next, "Second"));
    Ok(())
}

#[test]
fn another_day_is_another_answer() -> Made<()> {
    let d = server("another_day")?;
    let zone = Zone::named("Pacific/Auckland").ok_or("a zone")?;
    let p = one(&d)?;
    let at = |now| asked(By::Program(System::StartUp), &open_session, now, &zone);
    let morning = records(&d, &at("2026-11-14T21:00:00+00:00")?, p)?;
    // 23:59 there, then 00:01 of the next day
    let late = records(&d, &at("2026-11-15T10:59:00+00:00")?, p)?;
    assert!(Arc::ptr_eq(&morning, &late));
    let next = records(&d, &at("2026-11-15T11:01:00+00:00")?, p)?;
    assert!(!Arc::ptr_eq(&late, &next));
    Ok(())
}

#[test]
fn opened_rows_and_records_are_of_one_moment() -> Made<()> {
    let d = server("opened_rows_and_records")?;
    let zone = Zone::utc();
    let c = system(&zone)?;
    let p = one(&d)?;
    let made = d.opened(&c, p)?.ok_or("records")?;
    assert_eq!((made.rev, made.rows.med_entries.len()), (Rev(4), 1));
    assert!(made.rows.bodies().is_err());
    // from what is kept
    let again = d.opened(&c, p)?.ok_or("records")?;
    assert!(Arc::ptr_eq(&made.records, &again.records));
    assert!(Arc::ptr_eq(&made.records, &records(&d, &c, p)?));
    assert!(again.rows.bodies().is_err());

    // a change saved between the look at the revision and the read of the rows, with records kept and with none
    for (name, rev, dropped) in [("Late", 5, false), ("Later", 6, true)] {
        if dropped {
            d.forget(p);
        }
        let reads = AtomicUsize::new(0);
        let still = |_: &Read<'_>| {
            if reads.fetch_add(1, Ordering::SeqCst) == 1 {
                add(&d, p, name).map_err(|_| ActionError::Unreadable)?;
            }
            Ok(())
        };
        let c = asked(By::Program(System::StartUp), &still, NOON, &zone)?;
        let moved = d.opened(&c, p)?.ok_or("records")?;
        assert_eq!(moved.rev, Rev(rev));
        assert!(says(&moved.records, name));
        assert_eq!(moved.rows.med_entries.len() as i64, rev - 3);
    }
    Ok(())
}

#[test]
fn records_are_kept_under_the_revision_they_were_loaded_at() -> Made<()> {
    let d = server("loaded_at_another_revision")?;
    let zone = Zone::utc();
    let p = one(&d)?;
    let reads = AtomicUsize::new(0);
    let still = |_: &Read<'_>| {
        if reads.fetch_add(1, Ordering::SeqCst) == 1 {
            add(&d, p, "Late").map_err(|_| ActionError::Unreadable)?;
        }
        Ok(())
    };
    let c = asked(By::Program(System::StartUp), &still, NOON, &zone)?;
    let moved = records(&d, &c, p)?;
    assert!(says(&moved, "Late"));
    assert!(Arc::ptr_eq(&moved, &records(&d, &c, p)?));
    // the revision it was looked up by comes again
    set_rev(&d, p, 4)?;
    assert!(!Arc::ptr_eq(&moved, &records(&d, &c, p)?));
    set_rev(&d, p, 5)?;
    assert!(Arc::ptr_eq(&moved, &records(&d, &c, p)?));
    Ok(())
}

#[test]
fn who_looked_before_a_write_is_given_what_one_made_after_it() -> Made<()> {
    let d = server("looked_before_a_write")?;
    let zone = Zone::utc();
    let p = one(&d)?;
    let looked = AtomicUsize::new(0);
    let reads = AtomicUsize::new(0);
    let (making, started) = mpsc::channel();
    let answers = thread::scope(|scope| -> Made<Vec<Arc<Assembled>>> {
        // the one who makes them: the write is saved once the others have looked the records' revision up
        let first = scope.spawn(|| {
            let still = |_: &Read<'_>| {
                if reads.fetch_add(1, Ordering::SeqCst) == 1 {
                    making.send(()).map_err(|_| ActionError::Unreadable)?;
                    while looked.load(Ordering::SeqCst) < 3 {
                        thread::sleep(Duration::from_millis(5));
                    }
                    thread::sleep(Duration::from_millis(300));
                    add(&d, p, "Late").map_err(|_| ActionError::Unreadable)?;
                }
                Ok(())
            };
            let c = asked(By::Program(System::StartUp), &still, NOON, &zone).ok()?; // weakened: counted below
            d.records(&c, p).ok()? // weakened: as above
        });
        started.recv_timeout(Duration::from_secs(20))?;
        let others: Vec<_> = (0..3)
            .map(|_| {
                scope.spawn(|| {
                    let mut seen = false;
                    let seen = std::sync::Mutex::new(&mut seen);
                    let still = |_: &Read<'_>| {
                        let mut seen = seen.lock().map_err(|_| ActionError::Unreadable)?;
                        if !**seen {
                            **seen = true;
                            looked.fetch_add(1, Ordering::SeqCst);
                        }
                        Ok(())
                    };
                    let c = asked(By::Program(System::StartUp), &still, NOON, &zone).ok()?; // weakened: counted below
                    d.records(&c, p).ok()? // weakened: as above
                })
            })
            .collect();
        let all = others.into_iter().chain([first]);
        Ok(all.filter_map(|one| one.join().ok()?).collect())
    })?;
    assert_eq!(answers.len(), 4);
    let one = answers.first().ok_or("an answer")?;
    assert!(says(one, "Late"));
    assert!(answers.iter().all(|other| Arc::ptr_eq(one, other)));
    Ok(())
}

#[test]
fn after_forget_all_an_older_revision_is_taken() -> Made<()> {
    let d = server("after_forget_all")?;
    let zone = Zone::utc();
    let c = system(&zone)?;
    let p = one(&d)?;
    add(&d, p, "Second")?;
    records(&d, &c, p)?;
    // as a restore leaves it: an older revision, which doesn't take a newer one's place
    set_rev(&d, p, 3)?;
    let older = records(&d, &c, p)?;
    assert!(!Arc::ptr_eq(&older, &records(&d, &c, p)?));
    d.forget_all();
    let taken = records(&d, &c, p)?;
    assert!(Arc::ptr_eq(&taken, &records(&d, &c, p)?));
    Ok(())
}

#[test]
fn a_profile_s_are_made_again_once_they_are_forgotten() -> Made<()> {
    let d = server("forgotten")?;
    let zone = Zone::utc();
    let c = system(&zone)?;
    let (p, q) = (one(&d)?, one(&d)?);
    let (of_p, of_q) = (records(&d, &c, p)?, records(&d, &c, q)?);
    d.forget(p);
    assert!(!Arc::ptr_eq(&of_p, &records(&d, &c, p)?));
    assert!(Arc::ptr_eq(&of_q, &records(&d, &c, q)?));
    Ok(())
}

#[test]
fn the_records_of_four_profiles_are_kept() -> Made<()> {
    let d = server("four_profiles")?;
    let zone = Zone::utc();
    let c = system(&zone)?;
    let all: Vec<ProfileId> = (0..5).map(|_| one(&d)).collect::<Made<_>>()?;
    let [a, b, rest @ .., last] = all.as_slice() else {
        return Err("five".into());
    };
    let first = records(&d, &c, *a)?;
    let second = records(&d, &c, *b)?;
    for p in rest {
        records(&d, &c, *p)?;
    }
    // asked again, so the second is now the one asked for longest ago
    assert!(Arc::ptr_eq(&first, &records(&d, &c, *a)?));
    records(&d, &c, *last)?;
    assert!(Arc::ptr_eq(&first, &records(&d, &c, *a)?));
    assert!(!Arc::ptr_eq(&second, &records(&d, &c, *b)?));
    Ok(())
}

#[test]
fn too_much_is_said_not_cut() -> Made<()> {
    let mut d = server("too_much")?;
    let zone = Zone::utc();
    let c = system(&zone)?;
    let p = one(&d)?;
    let most = d.most_built;
    d.most_built = 1;
    let too_big = |answer: Result<(), ActionError>| {
        matches!(answer, Err(ActionError::Said(said)) if said.kind == Kind::TooBig
            && said.words == "This profile's records are too large to read.")
    };
    assert!(too_big(d.records(&c, p).map(|_| ())));
    assert!(too_big(d.opened(&c, p).map(|_| ())));
    let within = d.store().write(
        |_| Ok::<_, ActionError>(()),
        |w| d.within(w, &c, p, Mode::Shown).map(|_| ()),
    );
    assert!(too_big(within.map(|_| ())));
    let some = |d: &Desk| {
        let read = |r: &Read<'_>| d.part(r, p, &["med_entries"]).map(|_| ());
        d.store().read(read)
    };
    assert!(too_big(some(&d)));
    let found = d.store().write(
        |_| Ok::<_, ActionError>(()),
        |w| d.found(w, &c, p).map(|_| ()),
    );
    assert!(too_big(found.map(|_| ())));
    d.most_built = most;
    some(&d)?;
    assert!(says(&records(&d, &c, p)?, "First"));
    Ok(())
}

/// The tables named are read as a load reads them, and no other
#[test]
fn some_of_the_tables_are_read_alone() -> Made<()> {
    let d = server("some_of_the_tables")?;
    let zone = Zone::utc();
    let c = system(&zone)?;
    let p = one(&d)?;
    let rows = d.see(&c, p, Role::Viewer, |r| {
        let whole = d.rows(r, &c, p)?.ok_or(ActionError::Unreadable)?;
        let some = d.part(r, p, &["med_entries"])?;
        assert!(some.med_entries == whole.med_entries);
        Ok((some.med_entries.len(), some.profiles.len()))
    })?;
    assert_eq!(rows, (1, 0));
    Ok(())
}

/// What a write finds before it changes a row: what is kept where it is of that moment, else put together and not kept
#[test]
fn a_write_finds_the_records_as_they_are() -> Made<()> {
    let d = server("a_write_finds")?;
    let zone = Zone::utc();
    let c = system(&zone)?;
    let p = one(&d)?;
    let find = |change: bool| {
        d.store().write(
            |_| Ok::<_, ActionError>(()),
            |w| {
                if change {
                    put(w, p, "Second")?;
                }
                d.found(w, &c, p)?.ok_or(ActionError::Unreadable)
            },
        )
    };
    let kept = records(&d, &c, p)?;
    assert!(Arc::ptr_eq(&kept, &find(false)?.value));
    // a row written since is among them, though the revision isn't raised yet
    let found = find(true)?.value;
    assert!(says(&found, "Second") && !says(&kept, "Second"));
    d.forget(p);
    let found = find(false)?.value;
    assert!(says(&found, "First"));
    let ctx = d.ctx(&c);
    let key = d.see(&c, p, Role::Viewer, |r| d.key(r, p, &ctx))?;
    assert!(!d.keeps(key.as_ref().ok_or("a key")?));
    records(&d, &c, p)?;
    assert!(d.keeps(key.as_ref().ok_or("a key")?));
    Ok(())
}

#[test]
fn eight_who_ask_at_once_are_given_what_one_of_them_made() -> Made<()> {
    let d = server("eight_at_once")?;
    let p = profile(&d, "Made up")?;
    write(&d, |w| {
        for n in 0..600 {
            put(w, p, &format!("Made-{n}"))?;
        }
        w.bump(p)?;
        Ok(())
    })?;
    let start = Barrier::new(8);
    let all = thread::scope(|scope| {
        let ask = || {
            let zone = Zone::utc();
            let c = system(&zone).ok()?; // weakened: counted below
            start.wait();
            d.records(&c, p).ok()? // weakened: as above
        };
        let asking: Vec<_> = (0..8).map(|_| scope.spawn(ask)).collect();
        let answers = asking.into_iter().filter_map(|one| one.join().ok()?);
        answers.collect::<Vec<_>>()
    });
    assert_eq!(all.len(), 8);
    let first = all.first().ok_or("an answer")?;
    assert!(all.iter().all(|one| Arc::ptr_eq(first, one)));
    Ok(())
}

#[test]
fn a_write_under_way_holds_nobody_up() -> Made<()> {
    let d = Arc::new(server("a_write_under_way")?);
    let zone = Zone::utc();
    let c = system(&zone)?;
    let p = one(&d)?;
    let (answered, answer) = mpsc::channel();
    let asking = Arc::clone(&d);
    d.store().write(
        |_| Ok::<_, ActionError>(()),
        |w| {
            put(w, p, "Second")?;
            w.bump(p)?;
            thread::spawn(move || {
                let zone = Zone::utc();
                let Ok(c) = system(&zone) else { return };
                let said = asking.records(&c, p).ok().flatten(); // weakened: none is what is sent
                let said = said.map(|r| says(&r, "Second"));
                answered.send(said).ok(); // weakened: nobody left to listen
            });
            // the other is answered while this write holds the writer
            let said = answer.recv_timeout(Duration::from_secs(20));
            assert_eq!(said, Ok(Some(false)));
            assert!(d.within(w, &c, p, Mode::Shown)?.is_some());
            Ok::<_, ActionError>(())
        },
    )?;
    assert!(says(&records(&d, &c, p)?, "Second"));
    Ok(())
}

#[test]
fn records_and_reads_ask_the_role_first() -> Made<()> {
    let d = server("ask_the_role")?;
    let zone = Zone::utc();
    let p = one(&d)?;
    let (viewer, stranger) = (user(&d, "vee", false)?, user(&d, "sam", false)?);
    member(&d, p, viewer, Role::Viewer)?;
    let person = |user: UserId| By::Person {
        user,
        name: "made up",
        session: Some(1),
        ip: None,
    };
    let c = asked(person(viewer), &open_session, NOON, &zone)?;
    records(&d, &c, p)?;
    assert!(d.opened(&c, p)?.is_some());
    d.see(&c, p, Role::Viewer, |_| Ok(()))?;
    let more = d.see(&c, p, Role::Editor, |_| -> Result<(), ActionError> {
        Err(ActionError::Unreadable)
    });
    assert!(matches!(
        more,
        Err(ActionError::Denied(Denied::NeedsRole(Role::Editor)))
    ));
    // with records kept, each is still asked
    let other = asked(person(stranger), &open_session, NOON, &zone)?;
    let ended = |_: &Read<'_>| Err(Denied::SignedOut.into());
    let ended = asked(person(viewer), &ended, NOON, &zone)?;
    for (c, why) in [(other, Denied::NoProfile), (ended, Denied::SignedOut)] {
        for answer in [
            d.records(&c, p).map(|_| ()),
            d.opened(&c, p).map(|_| ()),
            d.see(&c, p, Role::Viewer, |_| Ok(())),
        ] {
            assert!(matches!(answer, Err(ActionError::Denied(said)) if said == why));
        }
    }
    Ok(())
}

#[test]
fn what_is_seen_is_one_moment() -> Made<()> {
    let d = server("one_moment")?;
    let zone = Zone::utc();
    let c = system(&zone)?;
    let p = one(&d)?;
    d.see(&c, p, Role::Viewer, |r| {
        let before = profiles::records_rev(r, p)?;
        add(&d, p, "Second").map_err(|_| ActionError::Unreadable)?;
        assert_eq!(profiles::records_rev(r, p)?, before);
        Ok(())
    })?;
    Ok(())
}

#[test]
fn a_listed_row_has_its_version() -> Made<()> {
    let d = server("a_listed_row_s_version")?;
    let zone = Zone::utc();
    let c = system(&zone)?;
    let p = profile(&d, "Made up")?;
    let id = add(&d, p, "First")?;
    let found = read(&d, |r| versions::of_profile(r, p))?;
    let version = found.of("med_entries", id).ok_or("a version")?;
    assert!(says(&records(&d, &c, p)?, &format!(r#""rev":"{version}""#)));
    Ok(())
}

#[test]
fn a_profile_s_files_are_its_own() -> Made<()> {
    let mut d = server("files_of_a_profile")?;
    let zone = Zone::utc();
    let c = system(&zone)?;
    let (p, q) = (one(&d)?, one(&d)?);
    let above = scratch("files_of_a_profile_receiver")?;
    let receiver = above.join("public");
    let elsewhere = scratch("files_of_a_profile_elsewhere")?;
    let of = |folder: &Path, p: ProfileId| folder.join(format!("profiles/{}/daily.json", p.0));
    let first = receiver.join("daily.json");
    let other = elsewhere.join("daily.json");
    let own = d.store().folder().profile(p.0).join("watch/daily.json");
    // another profile's, under a folder of the receiver's that holds the summaries, and under other letters
    let below = of(&receiver.join("public"), q);
    let letters = receiver.join(format!("Profiles/{}/daily.json", q.0));
    let lettered = receiver.join(format!("profiles/{}/Daily.json", p.0));
    for path in [
        &of(&receiver, p),
        &of(&receiver, q),
        &first,
        &other,
        &own,
        &below,
        &letters,
        &lettered,
    ] {
        let folder = path.parent().ok_or("a folder")?;
        fs::create_dir_all(folder)?;
        fs::write(path, "{}")?;
        fs::write(folder.join("cycle.json"), "{}")?;
    }
    fs::write(above.join("cycle.json"), "{}")?;
    d.receiver = Some(receiver.clone());
    d.summary = Some(first.clone());
    d.outside = vec![elsewhere.clone()];
    let opens = |d: &Desk, p: ProfileId, named: &Path, file: &FileRef| -> Made<bool> {
        let text = named.to_str().ok_or("a path")?;
        write(d, |w| {
            profiles::update(w, p, &[profiles::Change::WatchFile(Some(text))])?;
            Ok(())
        })?;
        Ok(d.see(&c, p, Role::Viewer, |r| Ok(d.files(r, p)?.exists(file)))?)
    };
    let summary = |path: &Path| -> Made<FileRef> {
        let path = path.to_str().ok_or("a path")?.into();
        Ok(FileRef::WatchFile { path })
    };
    let document = |path: &Path| -> Made<FileRef> {
        let path = path.to_str().ok_or("a path")?.into();
        Ok(FileRef::Document { path, part: None })
    };
    // its own summary in the receiver's folder, what is beside it, and the first profile's
    let mine = of(&receiver, p);
    assert!(opens(&d, p, &mine, &summary(&mine)?)?);
    assert!(opens(&d, p, &mine, &FileRef::CycleReceived)?);
    assert!(opens(&d, p, &first, &summary(&first)?)?);
    assert!(opens(&d, p, &first, &FileRef::CycleReceived)?);
    // every other name names nothing: neither it nor what is beside it
    let round = receiver.join(format!("profiles/{}/../{}/daily.json", p.0, q.0));
    let mut slashed = receiver.clone().into_os_string();
    slashed.push("/");
    let slashed = PathBuf::from(slashed);
    for named in [
        &of(&receiver, q),
        &below,
        &letters,
        &lettered,
        &round,
        &receiver,
        &slashed,
        &above.join("public/profiles"),
    ] {
        assert!(!opens(&d, p, named, &summary(named)?)?, "{named:?}");
        assert!(!opens(&d, p, named, &FileRef::CycleReceived)?, "{named:?}");
    }
    // a receiver's folder written with a "/" at its end is the same folder
    d.receiver = Some(slashed);
    assert!(opens(&d, p, &mine, &summary(&mine)?)?);
    assert!(!opens(&d, p, &of(&receiver, q), &FileRef::CycleReceived)?);
    assert!(opens(&d, q, &of(&receiver, q), &FileRef::CycleReceived)?);
    // one named in a folder outside is opened as any file there, and nothing beside it as a receiver's
    assert!(opens(&d, p, &other, &summary(&other)?)?);
    assert!(!opens(&d, p, &other, &FileRef::CycleReceived)?);
    assert!(opens(&d, p, &own, &FileRef::WatchOwn)?);
    assert!(opens(&d, p, &first, &document(&other)?)?);
    assert!(!opens(&d, p, &first, &document(&mine)?)?);
    d.outside = Vec::new();
    assert!(!opens(&d, p, &other, &summary(&other)?)?);
    // each of the two is named without the other
    d.receiver = None;
    assert!(opens(&d, p, &first, &summary(&first)?)?);
    assert!(!opens(&d, p, &mine, &summary(&mine)?)?);
    d.receiver = Some(receiver.clone());
    d.summary = None;
    assert!(!opens(&d, p, &first, &summary(&first)?)?);
    assert!(opens(&d, p, &mine, &summary(&mine)?)?);
    Ok(())
}

#[test]
fn the_role_is_asked_again_by_the_read_that_gives_the_rows() -> Made<()> {
    let d = server("asked_again")?;
    let zone = Zone::utc();
    let p = one(&d)?;
    // with nothing kept, then with the records kept, where only the rows are read
    for opened in [false, true] {
        if opened {
            records(&d, &system(&zone)?, p)?;
        }
        let reads = AtomicUsize::new(0);
        let still = |_: &Read<'_>| match reads.fetch_add(1, Ordering::SeqCst) {
            0 => Ok(()),
            _ => Err(Denied::SignedOut.into()),
        };
        let c = asked(By::Program(System::StartUp), &still, NOON, &zone)?;
        let answer = match opened {
            false => d.records(&c, p).map(|_| ()),
            true => d.opened(&c, p).map(|_| ()),
        };
        assert!(matches!(
            answer,
            Err(ActionError::Denied(Denied::SignedOut))
        ));
    }
    Ok(())
}

fn within(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
) -> Result<super::Opened, ActionError> {
    d.within(w, c, p, Mode::Shown)?
        .ok_or(ActionError::Unreadable)
}

#[test]
fn inside_a_transaction_the_kept_ones_serve_until_a_row_is_written() -> Made<()> {
    let d = server("the_kept_ones_serve")?;
    let zone = Zone::utc();
    let c = system(&zone)?;
    let p = one(&d)?;
    let kept = records(&d, &c, p)?;
    d.store().write(
        |_| Ok::<_, ActionError>(()),
        |w| {
            let first = within(&d, w, &c, p)?;
            assert!(Arc::ptr_eq(&kept, &first.records));
            assert_eq!((first.rev, first.rows.med_entries.len()), (Rev(4), 1));
            assert!(first.rows.bodies().is_err());
            // a row written, before the revision is raised
            put(w, p, "Second")?;
            let written = within(&d, w, &c, p)?;
            assert!(says(&written.records, "Second"));
            Ok::<_, ActionError>(())
        },
    )?;
    // and what is put together there is not kept
    d.forget(p);
    d.store().write(
        |_| Ok::<_, ActionError>(()),
        |w| {
            let one = within(&d, w, &c, p)?;
            assert!(!Arc::ptr_eq(&one.records, &within(&d, w, &c, p)?.records));
            Ok::<_, ActionError>(())
        },
    )?;
    Ok(())
}

/// A medication of a person's own and an import of nothing, so that the records as they came in are some
fn imported(d: &Desk) -> Made<ProfileId> {
    let p = one(d)?;
    write(d, |w| {
        let new = imports::New {
            id: None,
            at: 5,
            origin: "upload",
            format: "sanguity-data",
            meta: None,
            synced: None,
            connection_id: None,
            note: None,
            name: None,
            created_by: None,
        };
        imports::insert(w, p, &new)?;
        w.bump(p)?;
        Ok(())
    })?;
    Ok(p)
}

#[test]
fn the_records_as_imported_are_given_beside_those_shown() -> Made<()> {
    let d = server("as_imported")?;
    let zone = Zone::utc();
    let c = system(&zone)?;
    let typed = one(&d)?;
    // nothing was imported: nothing came in
    assert!(d.as_imported(&c, typed)?.is_none());
    let both = d.both(&c, typed)?.ok_or("records")?;
    assert!(says(&both.shown.records, "First") && both.imported.is_none());
    let empty = profile(&d, "Nothing")?;
    assert!(d.as_imported(&c, empty)?.is_none());
    assert!(d.both(&c, empty)?.is_none());

    let p = imported(&d)?;
    let shown = records(&d, &c, p)?;
    let came = d.as_imported(&c, p)?.ok_or("records")?;
    // what an export keeps of the entries is listed as imported alone
    assert!(!says(&shown, "medEntries") && says(&came.records, "medEntries"));
    assert_eq!((came.rev, came.rows.med_entries.len()), (Rev(5), 1));
    // which are never kept, and leave the kept ones
    let again = d.as_imported(&c, p)?.ok_or("records")?;
    assert!(!Arc::ptr_eq(&came.records, &again.records));
    assert!(Arc::ptr_eq(&shown, &records(&d, &c, p)?));
    let both = d.both(&c, p)?.ok_or("records")?;
    let raw = both.imported.ok_or("records")?;
    assert_eq!((both.shown.rev, both.shown.rows.imports.len()), (Rev(5), 1));
    assert!(!says(&both.shown.records, "medEntries") && says(&raw, "medEntries"));
    assert_eq!(raw.whole(), came.records.whole());

    d.store().write(
        |_| Ok::<_, ActionError>(()),
        |w| {
            let both = d.both_within(w, &c, p)?.ok_or(ActionError::Unreadable)?;
            // nothing written yet: those shown are the kept ones
            assert!(Arc::ptr_eq(&shown, &both.shown.records));
            assert!(both.imported.is_some());
            let raw = d.within(w, &c, p, Mode::AsImported)?;
            let raw = raw.ok_or(ActionError::Unreadable)?.records;
            assert!(!Arc::ptr_eq(&shown, &raw) && says(&raw, "medEntries"));
            put(w, p, "Second")?;
            let both = d.both_within(w, &c, p)?.ok_or(ActionError::Unreadable)?;
            assert!(says(&both.shown.records, "Second"));
            assert_eq!(both.shown.rows.med_entries.len(), 2);
            Ok::<_, ActionError>(())
        },
    )?;
    Ok(())
}

#[test]
fn the_records_as_imported_ask_the_role() -> Made<()> {
    let d = server("as_imported_asks")?;
    let zone = Zone::utc();
    let p = imported(&d)?;
    let stranger = user(&d, "sam", false)?;
    let by = By::Person {
        user: stranger,
        name: "made up",
        session: Some(1),
        ip: None,
    };
    let c = asked(by, &open_session, NOON, &zone)?;
    for answer in [d.as_imported(&c, p).map(|_| ()), d.both(&c, p).map(|_| ())] {
        assert!(matches!(
            answer,
            Err(ActionError::Denied(Denied::NoProfile))
        ));
    }
    Ok(())
}

#[test]
fn another_zone_is_another_answer() -> Made<()> {
    let d = server("another_zone")?;
    let (here, there) = (
        Zone::named("America/New_York").ok_or("a zone")?,
        Zone::named("America/Los_Angeles").ok_or("a zone")?,
    );
    let p = one(&d)?;
    let at = |zone| asked(By::Program(System::StartUp), &open_session, NOON, zone);
    let first = records(&d, &at(&here)?, p)?;
    assert!(Arc::ptr_eq(&first, &records(&d, &at(&here)?, p)?));
    assert!(!Arc::ptr_eq(&first, &records(&d, &at(&there)?, p)?));
    Ok(())
}

#[test]
fn a_phone_keeps_the_records_of_two_profiles() -> Made<()> {
    let d = open("two_profiles", Edition::Phone, false)?;
    let zone = Zone::utc();
    let c = system(&zone)?;
    let (a, b, last) = (one(&d)?, one(&d)?, one(&d)?);
    let first = records(&d, &c, a)?;
    let second = records(&d, &c, b)?;
    assert!(Arc::ptr_eq(&first, &records(&d, &c, a)?));
    records(&d, &c, last)?;
    assert!(Arc::ptr_eq(&first, &records(&d, &c, a)?));
    assert!(!Arc::ptr_eq(&second, &records(&d, &c, b)?));
    Ok(())
}

/// A phone's desk, whose store has one reader
fn phone(test: &str) -> Made<Desk> {
    let mut d = open(test, Edition::Phone, false)?;
    let key = Path::new(env!("CARGO_MANIFEST_DIR")).join("../store/tests/data/recorded/key");
    let keys = vault::key::Keyring::parse(&fs::read(key)?)?;
    let data = scratch(&format!("{test}_phone"))?;
    let passed = store::gate::enter(&data, None).map_err(StoreError::from)?;
    let options = Opening::phone(AT, store::schema::Version::FIRST);
    d.store = Store::open(passed, keys, options)?;
    Ok(d)
}

#[test]
fn on_a_phone_s_one_reader_nobody_waits_for_themselves() -> Made<()> {
    let d = Arc::new(phone("one_reader")?);
    let p = one(&d)?;
    let (done, finished) = mpsc::channel();
    let shared = Arc::clone(&d);
    thread::spawn(move || {
        let all = thread::scope(|scope| {
            let mixed: Vec<_> = (0..6)
                .map(|n| {
                    let d = &shared;
                    scope.spawn(move || -> Option<()> {
                        let zone = Zone::utc();
                        let c = system(&zone).ok()?; // weakened: counted below
                        for turn in 0..10 {
                            match (n + turn) % 4 {
                                0 => {
                                    add(d, p, &format!("{n}-{turn}")).ok()?; // weakened: as above
                                }
                                1 => {
                                    d.forget(p);
                                    d.records(&c, p).ok()?; // weakened: as above
                                }
                                2 => {
                                    d.opened(&c, p).ok()?; // weakened: as above
                                }
                                _ => {
                                    let wrote = d.store().write(
                                        |_| Ok::<_, ActionError>(()),
                                        |w| {
                                            d.records(&c, p)?;
                                            d.within(w, &c, p, Mode::Shown).map(drop)
                                        },
                                    );
                                    wrote.ok()?; // weakened: as above
                                }
                            }
                        }
                        Some(())
                    })
                })
                .collect();
            let joined = mixed.into_iter().filter_map(|one| one.join().ok()?);
            joined.count()
        });
        let zone = Zone::utc();
        // inside `see` the one reader is held: said at once
        let inside = system(&zone).ok().map(|c| {
            // weakened: none is what is sent
            d_busy(&shared, &c, p)
        });
        done.send((all, inside)).ok(); // weakened: nobody left to listen
    });
    assert_eq!(
        finished.recv_timeout(Duration::from_secs(20))?,
        (6, Some(true))
    );
    Ok(())
}

/// Whether records asked for inside [`Desk::see`] are refused as busy
fn d_busy(d: &Desk, c: &Call<'_>, p: ProfileId) -> bool {
    let seen = d.see(c, p, Role::Viewer, |_| {
        Ok(matches!(
            d.records(c, p),
            Err(ActionError::Store(StoreError::Busy))
        ))
    });
    matches!(seen, Ok(true))
}

#[test]
fn a_row_the_load_can_t_read_is_said_as_unreadable() {
    let column = StoreError::Body {
        table: "profiles",
        column: "name",
    };
    for error in [LoadError::Store(column), LoadError::Rows(RowsError::Shape)] {
        assert!(matches!(unloaded(error), ActionError::Unreadable));
    }
    let busy = unloaded(LoadError::Store(StoreError::Busy));
    assert!(matches!(busy, ActionError::Store(StoreError::Busy)));
}

#[test]
fn one_finish_of_an_account_waits_and_a_further_one_is_told_at_once() -> Made<()> {
    let parts = crate::common::desk::parts("desk-turns", Edition::Server)?;
    let d = Desk::new(parts);
    d.set_finish_times(Duration::from_secs(1800), Duration::from_secs(60));
    let first = d.turn(7).ok_or("the first")?;
    thread::scope(|scope| -> Made<()> {
        let second = scope.spawn(|| d.turn(7).is_some());
        let (turns, _) = &d.finishing;
        let mut asked = 0;
        while !turns.lock().map_err(|_| "held")?.waiting.contains(&7) {
            asked += 1;
            if asked > 2000 {
                drop(first);
                return Err("nobody is seen to wait".into());
            }
            thread::sleep(Duration::from_millis(5));
        }
        assert!(d.turn(7).is_none());
        // another account's is its own
        assert!(d.turn(8).is_some());
        drop(first);
        assert!(second.join().map_err(|_| "waited")?);
        Ok(())
    })?;
    // given up, it is free again
    assert!(d.turn(7).is_some());
    Ok(())
}

#[test]
fn a_part_is_read_as_a_load_reads_it() -> Made<()> {
    let d = server("desk-part")?;
    let p = profile(&d, "Made Up")?;
    let part = |tables: &[&str]| d.store().read(|r| d.part(r, p, tables).map(drop));
    part(&["profiles", "med_doses"])?;
    let unknown = part(&["profiles", "med_doze"]);
    assert!(
        matches!(unknown, Err(ActionError::Store(StoreError::Constraint))),
        "{unknown:?}"
    );
    // a profile whose own row can't be read isn't one that isn't there
    let change = store::raw::Change::Update {
        table: "profiles".to_owned(),
        key: vec![("id".to_owned(), store::raw::Cell::Int(p.0))],
        cells: vec![(
            "created".to_owned(),
            store::raw::Cell::Text("damaged".to_owned()),
        )],
    };
    store::raw::change(d.store(), &[change])?;
    assert!(matches!(part(&["profiles"]), Err(ActionError::Unreadable)));
    part(&["med_doses"])?;
    Ok(())
}

#[test]
fn two_paths_name_one_file_by_their_letters() {
    let same = |a: &str, b: &str| same_path(Path::new(a), Path::new(b));
    for (a, b) in [
        ("/a/b/daily.json", "/a/b/daily.json"),
        ("/a/c/../b/daily.json", "/a/b/daily.json"),
        ("/a//b///daily.json", "/a/b/daily.json"),
        ("/a/./b/daily.json", "/a/b/daily.json"),
        ("/a/b/daily.json/", "/a/b/daily.json"),
        ("///a/b", "/a/b"),
        ("/../a", "/a"),
    ] {
        assert!(same(a, b), "{a} {b}");
        assert!(same(b, a), "{b} {a}");
    }
    let here = std::env::current_dir().unwrap_or_default();
    assert!(same_path(
        Path::new("b/x/../daily.json"),
        &here.join("b/daily.json")
    ));
    assert!(same_path(Path::new("."), &here));
    for (a, b) in [
        ("/a/b", "/a/c"),
        ("//a/b", "/a/b"),
        ("/a/b/..", "/a/b"),
        ("", ""),
        ("", "."),
    ] {
        assert!(!same(a, b), "{a} {b}");
    }
}

#[test]
fn a_rows_summary_written_another_way_is_taken_as_the_one_known() {
    let (summary, receiver) = (Path::new("/w/public/daily.json"), Path::new("/w/public"));
    let taken =
        |path: &str| summary_of(Path::new(path), Some(summary), Some(receiver), ProfileId(2));
    assert_eq!(
        taken("/w/public/x/..//daily.json"),
        Some(summary.to_path_buf())
    );
    assert_eq!(
        taken("/w/public/profiles/2/./daily.json"),
        Some(PathBuf::from("/w/public/profiles/2/daily.json"))
    );
    assert_eq!(taken("/w/public/profiles/3/daily.json"), None);
}
