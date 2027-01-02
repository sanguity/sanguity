//! What is kept in memory of a profile's records until they change

#[path = "common/assembly.rs"]
mod assembly;
mod common;

use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Arc, Barrier, mpsc};
use std::thread;
use std::time::{Duration, Instant};

use assembly::{event, import, json, person, put_together};
use pycompat::date::Date;
use records::assemble::{Assembled, Mode};
use records::kept::{Keep, KeptRecords, Key, Reader, Stamp};
use records::meds::doses::doses;
use records::snapshot::records::Records;
use records::snapshot::rows::{MedDoseRow, Rows};
use records::{Limit, LogicError};

fn key(profile: i64, rev: i64) -> Key {
    Key {
        profile,
        rev,
        created: 100,
        zone: "UTC".into(),
        today: Date {
            year: 2026,
            month: 11,
            day: 15,
        },
    }
}

/// Records of one visit, told apart by its title
fn records(title: &str) -> Result<Option<Assembled>, LogicError> {
    let (_, world) = person().map_err(|_| LogicError::Taken)?;
    let mut rows = Rows::default();
    import(&mut rows, 1, json("{}"));
    let body = format!(r#"{{"k":"visit","t":"2026-01-01","title":"{title}"}}"#);
    event(&mut rows, 1, 1, &body, None, None);
    put_together(&mut rows, &world.ctx(), Mode::Shown)
}

fn title(got: &Option<Arc<Assembled>>) -> Option<&str> {
    let events = &got.as_ref()?.records().events;
    events.first()?.title.as_deref()
}

/// Asks, making records of this title where none are kept: what came, and whether they were made
fn ask(kept: &KeptRecords, key: &Key, keep: Keep, name: &str) -> (Option<String>, bool) {
    let mut made = false;
    let got = kept.get(key, keep, || {
        made = true;
        records(name)
    });
    match got {
        Ok(got) => (title(&got).map(str::to_owned), made),
        Err::<_, LogicError>(e) => (Some(format!("failed: {e}")), made),
    }
}

fn got(name: &str, made: bool) -> (Option<String>, bool) {
    (Some(name.to_owned()), made)
}

#[test]
fn a_new_rev_or_day_makes_it_again() {
    let kept = KeptRecords::new(4);
    let first = key(1, 1);
    assert_eq!(ask(&kept, &first, Keep::Yes, "a"), got("a", true));
    assert_eq!(ask(&kept, &first, Keep::Yes, "b"), got("a", false));
    assert_eq!(ask(&kept, &key(1, 2), Keep::Yes, "b"), got("b", true));
    let mut tomorrow = key(1, 2);
    tomorrow.today.day = 16;
    assert_eq!(ask(&kept, &tomorrow, Keep::Yes, "c"), got("c", true));
    assert_eq!(ask(&kept, &tomorrow, Keep::Yes, "d"), got("c", false));
}

#[test]
fn a_new_profile_with_an_old_id_is_not_the_old_one() {
    let kept = KeptRecords::new(4);
    assert_eq!(ask(&kept, &key(1, 1), Keep::Yes, "a"), got("a", true));
    let mut new = key(1, 1);
    new.created = 200;
    assert_eq!(ask(&kept, &new, Keep::Yes, "b"), got("b", true));
    // and a forgotten one is made again
    kept.forget(1);
    assert_eq!(ask(&kept, &new, Keep::Yes, "c"), got("c", true));
}

#[test]
fn one_profile_never_gets_another_s() {
    let kept = KeptRecords::new(4);
    assert_eq!(ask(&kept, &key(1, 1), Keep::Yes, "a"), got("a", true));
    assert_eq!(ask(&kept, &key(2, 1), Keep::Yes, "b"), got("b", true));
    assert_eq!(ask(&kept, &key(1, 1), Keep::Yes, "c"), got("a", false));
    assert_eq!(ask(&kept, &key(2, 1), Keep::Yes, "c"), got("b", false));
    kept.forget(2);
    assert_eq!(ask(&kept, &key(1, 1), Keep::Yes, "c"), got("a", false));
}

#[test]
fn keep_no_is_never_seen_by_another() {
    let kept = KeptRecords::new(4);
    assert_eq!(ask(&kept, &key(1, 2), Keep::No, "a"), got("a", true));
    assert_eq!(ask(&kept, &key(1, 2), Keep::Yes, "b"), got("b", true));
    // what is kept serves one that keeps nothing, which leaves it as it was
    assert_eq!(ask(&kept, &key(1, 2), Keep::No, "c"), got("b", false));
    assert_eq!(ask(&kept, &key(1, 3), Keep::No, "c"), got("c", true));
    assert_eq!(ask(&kept, &key(1, 2), Keep::Yes, "d"), got("b", false));
}

#[test]
fn the_fifth_profile_drops_the_oldest() {
    let kept = KeptRecords::new(4);
    for profile in 1..=4 {
        assert!(ask(&kept, &key(profile, 1), Keep::Yes, "a").1);
    }
    // the first is used again, so the second is the oldest
    assert!(!ask(&kept, &key(1, 1), Keep::Yes, "b").1);
    assert!(ask(&kept, &key(5, 1), Keep::Yes, "a").1);
    for profile in [1, 3, 4, 5] {
        assert!(!ask(&kept, &key(profile, 1), Keep::Yes, "b").1, "{profile}");
    }
    assert!(ask(&kept, &key(2, 1), Keep::Yes, "b").1);
    let none = KeptRecords::new(0);
    assert!(ask(&none, &key(1, 1), Keep::Yes, "a").1);
    assert!(ask(&none, &key(1, 1), Keep::Yes, "a").1);
}

#[test]
fn a_profile_with_no_records_is_kept_as_one() {
    let kept = KeptRecords::new(4);
    let made = AtomicUsize::new(0);
    for _ in 0..2 {
        let got = kept.get(&key(1, 1), Keep::Yes, || {
            made.fetch_add(1, Ordering::SeqCst);
            Ok::<_, LogicError>(None)
        });
        assert!(matches!(got, Ok(None)));
    }
    assert_eq!(made.load(Ordering::SeqCst), 1);
}

#[test]
fn ten_asks_make_it_once() {
    let kept = KeptRecords::new(4);
    let (made, together) = (AtomicUsize::new(0), Barrier::new(10));
    let titles: Vec<Option<String>> = thread::scope(|scope| {
        let asks: Vec<_> = (0..10)
            .map(|_| {
                scope.spawn(|| {
                    together.wait();
                    let got = kept.get(&key(1, 1), Keep::Yes, || {
                        made.fetch_add(1, Ordering::SeqCst);
                        thread::sleep(Duration::from_millis(200));
                        records("a")
                    });
                    title(&got.ok().flatten()).map(str::to_owned)
                })
            })
            .collect();
        asks.into_iter().filter_map(|a| a.join().ok()).collect()
    });
    assert_eq!(titles, vec![Some("a".to_owned()); 10]);
    assert_eq!(made.load(Ordering::SeqCst), 1);
}

/// Starts a make that waits to be told to end, and gives what tells it
fn making<'scope>(
    scope: &'scope thread::Scope<'scope, '_>,
    kept: &'scope KeptRecords,
    end: Result<&'static str, LogicError>,
) -> mpsc::Sender<()> {
    let ((started, is_started), (finish, finished)) = (mpsc::channel(), mpsc::channel::<()>());
    scope.spawn(move || {
        let got = kept.get(&key(1, 1), Keep::Yes, || {
            started.send(()).ok(); // weakened: nobody waiting is the test's own failure
            finished.recv_timeout(Duration::from_secs(20)).ok(); // weakened: as above
            match end {
                Ok(name) => records(name),
                Err(e) => Err(e),
            }
        });
        assert_eq!(got.is_err(), end.is_err());
    });
    assert!(is_started.recv_timeout(Duration::from_secs(20)).is_ok());
    finish
}

#[test]
fn a_failed_make_leaves_no_one_waiting() {
    let kept = KeptRecords::new(4);
    thread::scope(|scope| {
        let failure = Err(LogicError::TooMuch(Limit::Pairs));
        let finish = making(scope, &kept, failure);
        let second = scope.spawn(|| ask(&kept, &key(1, 1), Keep::Yes, "b"));
        thread::sleep(Duration::from_millis(100));
        assert!(finish.send(()).is_ok());
        assert_eq!(second.join().ok(), Some(got("b", true)));
    });
    // and nothing of the failed one was kept
    assert_eq!(ask(&kept, &key(1, 1), Keep::Yes, "c"), got("b", false));
}

#[test]
fn a_wait_that_ends_makes_its_own() {
    let kept = KeptRecords::new(4).waiting(Duration::from_millis(50));
    thread::scope(|scope| {
        let finish = making(scope, &kept, Ok("slow"));
        assert_eq!(ask(&kept, &key(1, 1), Keep::Yes, "own"), got("own", true));
        assert!(finish.send(()).is_ok());
    });
}

#[test]
fn a_make_may_ask_for_the_same_records() {
    let kept = KeptRecords::new(4);
    let got = kept.get(&key(1, 1), Keep::Yes, || {
        assert_eq!(ask(&kept, &key(1, 1), Keep::Yes, "inner"), made("inner"));
        records("outer")
    });
    assert_eq!(
        got.map(|got| title(&got).map(str::to_owned)),
        Ok::<_, LogicError>(Some("outer".to_owned()))
    );
}

/// [`got`], made now
fn made(name: &str) -> (Option<String>, bool) {
    got(name, true)
}

#[test]
fn what_was_made_before_a_profile_was_forgotten_is_not_kept() {
    let kept = KeptRecords::new(4);
    let got = kept.get(&key(1, 1), Keep::Yes, || {
        kept.forget(1);
        records("a")
    });
    assert!(matches!(got, Ok::<_, LogicError>(Some(_))));
    assert_eq!(ask(&kept, &key(1, 1), Keep::Yes, "b"), made("b"));
}

const CHARTS: Reader = Reader {
    name: "charts",
    doses: false,
};
const DUE: Reader = Reader {
    name: "due",
    doses: true,
};

/// What a reader has for `who`: its own answer the first time the stamp is this, else the one kept
fn answer(of: &Assembled, what: Reader, who: Option<i64>, stamp: &str, now: u32) -> u32 {
    let stamp = Stamp(stamp.as_bytes().into());
    let got = of.made(what, who, stamp, |_| Ok(now));
    got.map_or(0, |got| *got)
}

#[test]
fn made_is_by_person_and_stamp() -> Result<(), String> {
    let of = records("a")
        .map_err(|e| e.to_string())?
        .ok_or("no records")?;
    assert_eq!(answer(&of, CHARTS, Some(1), "x", 10), 10);
    assert_eq!(answer(&of, CHARTS, Some(1), "x", 11), 10);
    assert_eq!(answer(&of, CHARTS, Some(2), "x", 20), 20);
    assert_eq!(answer(&of, CHARTS, None, "x", 30), 30);
    assert_eq!(answer(&of, CHARTS, Some(1), "x", 11), 10);
    assert_eq!(answer(&of, DUE, Some(1), "x", 40), 40);
    assert_eq!(answer(&of, CHARTS, Some(1), "y", 12), 12);
    assert_eq!(answer(&of, CHARTS, Some(1), "x", 13), 13);
    // an answer of another type under the same name is made again
    let text = of.made(CHARTS, Some(1), Stamp(b"x"[..].into()), |_| {
        Ok("words".to_owned())
    });
    assert_eq!(text.map(|t| t.to_string()), Ok("words".to_owned()));
    // a failure is kept by no one
    let stamp = || Stamp(b"z"[..].into());
    let failed = of.made::<u32>(CHARTS, Some(3), stamp(), |_| Err(LogicError::Taken));
    assert_eq!(failed.map(|n| *n), Err(LogicError::Taken));
    assert_eq!(
        of.made(CHARTS, Some(3), stamp(), |_| Ok(5)).map(|n| *n),
        Ok(5)
    );
    Ok(())
}

fn shared(a: &Arc<Records>, b: &Arc<Records>) -> bool {
    Arc::ptr_eq(a, b) && std::ptr::eq(a.events.as_ptr(), b.events.as_ptr())
}

#[test]
fn a_dose_shares_the_rest() -> Result<(), String> {
    let (mut rows, world) = person()?;
    let ctx = world.ctx();
    let together = |mut rows: Rows| {
        let got = put_together(&mut rows, &ctx, Mode::Shown).map_err(|e| e.to_string())?;
        got.ok_or_else(|| "no records".to_owned())
    };
    rows.med_doses.clear();
    for (id, t) in [(1, "2026-11-14T08:00"), (2, "2026-11-13T08:00")] {
        rows.med_doses.push(MedDoseRow {
            id,
            profile_id: 1,
            body: json(&format!(
                r#"{{"med":"made","name":"Made","t":"{t}","status":"taken"}}"#
            )),
            created_by: Some(1),
            created_name: "Sam".into(),
            created: 100,
            changed_by: None,
            changed_name: None,
            changed: None,
        });
    }
    let mut before = rows.clone();
    before.med_doses.clear();
    let (kept, was, now) = (KeptRecords::new(4), key(1, 1), key(1, 2));
    // none logged yet, then some, then none again
    for (held, after) in [
        (before.clone(), rows.clone()),
        (rows.clone(), before.clone()),
    ] {
        kept.forget(1);
        let first = kept.get(&was, Keep::Yes, || {
            together(held.clone())
                .map(Some)
                .map_err(|_| LogicError::Taken)
        });
        let first = first.map_err(|e| e.to_string())?.ok_or("none")?;
        first.page();
        assert_eq!(answer(&first, CHARTS, Some(1), "x", 1), 1);
        assert_eq!(answer(&first, DUE, Some(1), "x", 1), 1);
        let logged = doses(
            &after.med_doses,
            &|id| assembly::rev(records::error::Table("med_doses"), id),
            &ctx,
        )
        .map_err(|e| e.to_string())?;
        kept.doses(&was, now.clone(), logged);
        let second = kept
            .get(&now, Keep::Yes, || Err(LogicError::Taken))
            .map_err(|e| e.to_string())?
            .ok_or("none")?;
        assert!(shared(first.records(), second.records()));
        let anew = together(after.clone())?;
        assert_eq!(second.page(), anew.page());
        assert_eq!(second.whole(), anew.whole());
        assert!(second.page() != first.page());
        assert_eq!(answer(&second, CHARTS, Some(1), "x", 2), 1);
        assert_eq!(answer(&second, DUE, Some(1), "x", 2), 2);
    }
    // a dose on records that aren't the kept ones changes nothing
    kept.doses(&key(1, 7), key(1, 8), Vec::new());
    let missed = kept.get(&key(1, 8), Keep::Yes, || Err(LogicError::Taken));
    assert_eq!(
        missed.map(|got| got.is_some()),
        Err::<bool, _>(LogicError::Taken)
    );
    // nor on a profile with no records, whose key moves with it
    let none = kept.get(&key(2, 1), Keep::Yes, || Ok::<_, LogicError>(None));
    assert!(matches!(none, Ok(None)));
    kept.doses(&key(2, 1), key(2, 2), Vec::new());
    let still = kept.get(&key(2, 2), Keep::Yes, || Err(LogicError::Taken));
    assert!(matches!(still, Ok(None)));
    Ok(())
}

#[test]
fn a_profile_s_newer_records_take_the_place_of_its_older() {
    let kept = KeptRecords::new(4);
    ask(&kept, &key(1, 1), Keep::Yes, "a");
    ask(&kept, &key(1, 2), Keep::Yes, "b");
    assert_eq!(ask(&kept, &key(1, 1), Keep::No, "c"), made("c"));
    assert_eq!(ask(&kept, &key(1, 2), Keep::Yes, "d"), got("b", false));
}

#[test]
fn no_one_waits_for_a_make_that_has_ended() -> Result<(), String> {
    let wait = Duration::from_secs(20);
    let kept = KeptRecords::new(4).waiting(wait);
    let started = Instant::now();
    // asked again inside its own make, and by another after a make that failed
    let failed = kept.get(&key(1, 1), Keep::Yes, || {
        assert_eq!(ask(&kept, &key(1, 1), Keep::Yes, "inner"), made("inner"));
        Err(LogicError::Taken)
    });
    assert!(failed.is_err());
    thread::scope(|scope| {
        let other = scope.spawn(|| ask(&kept, &key(2, 1), Keep::Yes, "a"));
        other.join().map_err(|_| "the other ended early")?;
        let failed = kept.get(&key(3, 1), Keep::Yes, || Err(LogicError::Taken));
        assert!(failed.is_err());
        let other = scope.spawn(|| ask(&kept, &key(3, 1), Keep::Yes, "b"));
        assert_eq!(
            other.join().map_err(|_| "the other ended early")?,
            made("b")
        );
        Ok::<_, &str>(())
    })?;
    // one that waits is woken when the make ends
    let (begun, begins) = mpsc::channel();
    thread::scope(|scope| {
        let maker = scope.spawn(|| {
            kept.get(&key(4, 1), Keep::Yes, || {
                begun.send(()).map_err(|_| LogicError::Taken)?;
                thread::sleep(Duration::from_millis(200));
                records("slow")
            })
            .map(|held| held.is_some())
        });
        begins.recv().map_err(|_| "never begun")?;
        assert_eq!(ask(&kept, &key(4, 1), Keep::Yes, "c"), got("slow", false));
        let made = maker.join().map_err(|_| "the maker ended early")?;
        assert_eq!(made, Ok::<_, LogicError>(true));
        Ok::<_, &str>(())
    })?;
    assert!(started.elapsed() < wait);
    Ok(())
}

#[test]
fn a_dose_is_only_the_same_profile_s() -> Result<(), String> {
    let kept = KeptRecords::new(4);
    ask(&kept, &key(1, 1), Keep::Yes, "a");
    let newer = Key {
        created: 101,
        ..key(1, 2)
    };
    for now in [key(2, 2), newer] {
        kept.doses(&key(1, 1), now.clone(), Vec::new());
        assert_eq!(ask(&kept, &now, Keep::No, "b"), made("b"));
        assert_eq!(ask(&kept, &key(1, 1), Keep::Yes, "c"), got("a", false));
    }
    Ok(())
}

#[test]
fn another_zone_is_another_key() {
    let kept = KeptRecords::new(4);
    ask(&kept, &key(1, 1), Keep::Yes, "here");
    let there = Key {
        zone: "Pacific/Auckland".into(),
        ..key(1, 1)
    };
    assert_eq!(ask(&kept, &there, Keep::Yes, "there"), made("there"));
}

#[test]
fn older_records_made_late_don_t_take_the_place_of_newer() {
    let kept = KeptRecords::new(4);
    ask(&kept, &key(1, 2), Keep::Yes, "new");
    assert_eq!(ask(&kept, &key(1, 1), Keep::Yes, "old"), made("old"));
    assert_eq!(ask(&kept, &key(1, 2), Keep::Yes, "x"), got("new", false));
    // another profile of this id, created since, starts at its own revisions
    let since = Key {
        created: 101,
        ..key(1, 1)
    };
    ask(&kept, &since, Keep::Yes, "since");
    assert_eq!(ask(&kept, &since, Keep::Yes, "x"), got("since", false));
}

#[test]
fn nothing_made_before_all_were_forgotten_is_kept() {
    let kept = KeptRecords::new(4);
    ask(&kept, &key(2, 1), Keep::Yes, "two");
    let begun = kept.get(&key(1, 1), Keep::Yes, || {
        kept.forget_all();
        records("one")
    });
    assert!(matches!(begun, Ok::<_, LogicError>(Some(_))));
    assert_eq!(ask(&kept, &key(1, 1), Keep::Yes, "a"), made("a"));
    assert_eq!(ask(&kept, &key(2, 1), Keep::Yes, "b"), made("b"));
}

#[test]
fn a_dose_leaves_a_profile_its_place() {
    let kept = KeptRecords::new(2);
    ask(&kept, &key(1, 1), Keep::Yes, "a");
    ask(&kept, &key(2, 1), Keep::Yes, "b");
    kept.doses(&key(1, 1), key(1, 2), Vec::new());
    // the first is still the one asked for longest ago
    ask(&kept, &key(3, 1), Keep::Yes, "c");
    assert_eq!(ask(&kept, &key(2, 1), Keep::Yes, "x"), got("b", false));
    assert_eq!(ask(&kept, &key(1, 2), Keep::Yes, "y"), made("y"));
}
