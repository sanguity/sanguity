//! Logging a dose, changing one and removing one, on what 0.4.2 recorded and on what no recording holds: two at once,
//! what a phone sent, and the records kept meanwhile

mod common;

use std::path::Path;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Arc, Barrier};
use std::thread;

use actions::fixes;
use actions::meds::doses::{self, SEEN_MOST, Sent};
use actions::meds::list;
use actions::settings::{self, Was, Whose};
use actions::{ActionError, By, Call, Denied, Desk, Kind, Rev};
use pycompat::date::DateTime;
use pycompat::json::{Int, Options, Style, Value};
use pycompat::zone::Zone;
use records::Edition;
use records::assemble::Assembled;
use store::activity::System;
use store::raw::{self, Cell, Change};
use store::rows::entries::{med_doses, med_entries, med_reminders};
use store::rows::people::{Role, memberships};
use store::rows::{ProfileId, UserId};
use store::sealed::Kept;
use store::tx::Read;

use common::Made;
use common::acts::meds::area;
use common::desk::open;
use common::held;
use common::replay::{hashed_here, replay};
use common::rows::{lines, member, profile, user, write};

const KEY: &str = "own:0123456789abcdef";
const OTHER: &str = "own:fedcba9876543210";
const AGAIN: &str = " If you gave another, log it again.";

fn json(said: &str) -> Made<Value> {
    let options = Options {
        max_depth: 32,
        keep_decimals: false,
    };
    let read = pycompat::json::read(said, &options).map_err(|e| format!("{said}: {e:?}"))?;
    Ok(read.value)
}

fn written(value: &Value) -> String {
    let style = Style {
        ascii: true,
        sort_keys: false,
        compact: true,
    };
    pycompat::json::write(value, style)
}

fn open_session(_: &Read<'_>) -> Result<(), ActionError> {
    Ok(())
}

struct House {
    desk: Desk,
    zone: Zone,
    p: ProfileId,
    robin: UserId,
    sam: UserId,
    kim: UserId,
}

/// A profile with two medications of its own, its owner, an editor and a viewer. The owner's clock is New York's
fn house(test: &str, edition: Edition) -> Made<House> {
    let desk = open(test, edition, false)?;
    let robin = user(&desk, "robin", false)?;
    let sam = user(&desk, "sam", false)?;
    let kim = user(&desk, "kim", false)?;
    let p = profile(&desk, "Made Up")?;
    member(&desk, p, robin, Role::Owner)?;
    member(&desk, p, sam, Role::Editor)?;
    member(&desk, p, kim, Role::Viewer)?;
    let house = House {
        desk,
        zone: Zone::utc(),
        p,
        robin,
        sam,
        kim,
    };
    for (key, name) in [(KEY, "Examplol 10 mg"), (OTHER, "Fictivam")] {
        house.entry(key, name)?;
    }
    house.set("dates.timeZone", r#""America/New_York""#)?;
    Ok(house)
}

impl House {
    fn at<'a>(&'a self, user: UserId, now: &str) -> Made<Call<'a>> {
        let name = match user {
            user if user == self.robin => "robin",
            user if user == self.sam => "sam",
            _ => "kim",
        };
        Ok(Call {
            by: By::Person {
                user,
                name,
                session: None,
                ip: Some("192.0.2.7"),
            },
            still: &open_session,
            now: DateTime::parse(now).ok_or("a time")?,
            zone: &self.zone,
        })
    }

    /// At 2026-11-15, 07:00 in New York
    fn by(&self, user: UserId) -> Made<Call<'_>> {
        self.at(user, "2026-11-15T12:00:00+00:00")
    }

    fn set(&self, key: &str, value: &str) -> Made<()> {
        let call = self.by(self.robin)?;
        let whose = Whose::Person(self.robin);
        settings::set(&self.desk, &call, whose, key, &json(value)?, Was::default())?;
        Ok(())
    }

    fn entry(&self, key: &str, name: &str) -> Made<()> {
        let body = format!(r#"{{"key":"{key}","own":true,"name":"{name}","start":"2026-01-01"}}"#);
        let body = Kept(json(&body)?);
        write(&self.desk, |w| {
            let new = med_entries::New {
                id: None,
                body: &body,
                created_by: None,
                created_name: "robin",
                created: 5,
                changed_by: None,
                changed_name: None,
                changed: None,
            };
            med_entries::insert(w, self.p, &new)?;
            w.bump(self.p)
        })?;
        Ok(())
    }

    fn line(&self, times: &str, tz: &str) -> Made<()> {
        let body = format!(
            r#"{{"med":"{KEY}","name":"Examplol","times":{times},"days":["mo","tu","we","th","fr","sa","su"],"from":"2026-01-01","until":null,"tz":"{tz}"}}"#
        );
        let body = Kept(json(&body)?);
        write(&self.desk, |w| {
            let new = med_reminders::New {
                id: None,
                body: &body,
                remind: 1,
                created_by: None,
                created_name: "robin",
                created: 5,
                changed_by: None,
                changed_name: None,
                changed: None,
                paused: 0,
            };
            med_reminders::insert(w, self.p, &new)?;
            w.bump(self.p)
        })?;
        Ok(())
    }

    /// What the profile's phone sent: each dose's time, name and status
    fn phone_sends(&self, rows: &str) -> Made<()> {
        let watch = self.desk.store().folder().profile(self.p.0).join("watch");
        store::files::make_folders(&watch)?;
        let summary = format!(r#"{{"tz":"America/New_York","med_doses":{rows}}}"#);
        for name in ["daily.json", "apple-health.json"] {
            store::files::write_sealed(
                &watch.join(name),
                self.desk.store().keys(),
                summary.as_bytes(),
            )?;
        }
        Ok(())
    }

    fn records(&self) -> Made<Arc<Assembled>> {
        let records = self.desk.records(&self.by(self.robin)?, self.p)?;
        Ok(records.ok_or("records")?)
    }

    fn log(&self, sent: &Sent) -> Made<i64> {
        Ok(doses::log(&self.desk, &self.by(self.robin)?, self.p, sent)?
            .value
            .id)
    }

    /// The doses, each as its id, time and status
    fn listed(&self) -> Made<Vec<(i64, String)>> {
        let listed = doses::list(&self.desk, &self.by(self.kim)?, self.p)?;
        let listed = listed.iter().map(|dose| {
            let said = |value: &Value| pycompat::json::py_str(value);
            (dose.id, format!("{} {}", said(&dose.t), said(&dose.status)))
        });
        Ok(listed.collect())
    }

    fn details(&self) -> Made<Vec<String>> {
        let lines = lines(&self.desk, Some(self.p))?;
        let lines = lines
            .iter()
            .filter(|line| line.action.as_str() == "medication");
        Ok(lines
            .map(|line| written(&Value::Object(line.detail.clone())))
            .collect())
    }

    /// The first dose's body holds what doesn't open
    fn damage(&self, id: i64) -> Made<()> {
        let change = Change::Update {
            table: "med_doses".to_owned(),
            key: vec![("id".to_owned(), Cell::Int(id))],
            cells: vec![("body".to_owned(), Cell::Text("enc:1:bm9uZQ==".to_owned()))],
        };
        raw::change(self.desk.store(), &[change])?;
        Ok(())
    }
}

fn dose(t: &str) -> Sent {
    Sent {
        med: KEY.to_owned(),
        t: t.to_owned(),
        status: "taken".to_owned(),
        ..Sent::default()
    }
}

fn seeing(t: &str, seen: &[i64]) -> Sent {
    Sent {
        seen: Some(seen.to_vec()),
        ..dose(t)
    }
}

/// The kind and words of a refusal, and the ids it says weren't seen
fn refused<T>(done: Result<T, ActionError>) -> Made<(Kind, String, Vec<i64>)> {
    let said = match done {
        Err(ActionError::Said(said)) => said,
        Err(other) => return Err(format!("{other:?}").into()),
        Ok(_) => return Err("it was done".into()),
    };
    let mut ids = Vec::new();
    if let Some(Value::Object(more)) = said.more.as_deref() {
        let keys: Vec<&str> = more.keys().map(|k| k.as_str()).collect();
        assert_eq!(keys, ["said", "unseen"]);
        // the words, without what to do next
        let Some(Value::Str(alone)) = more.get("said") else {
            return Err("no words".into());
        };
        assert_eq!(said.words, format!("{alone}{AGAIN}"));
        let Some(Value::Array(unseen)) = more.get("unseen") else {
            return Err("no ids".into());
        };
        ids.extend(unseen.iter().filter_map(|id| match id {
            Value::Int(Int::Small(id)) => Some(*id),
            _ => None,
        }));
    }
    Ok((said.kind, said.words.into_owned(), ids))
}

// ------------------------------------------------------------ as recorded

#[test]
fn doses_as_recorded() -> Made<()> {
    let folder =
        Path::new(env!("CARGO_MANIFEST_DIR")).join("../../tests/fixtures/recorded/acts/meds");
    let ran = replay(&area(), &folder, Edition::Server, "doses-recorded")?;
    assert_eq!((ran.asked, ran.asked + ran.carried), (207, 379));
    Ok(())
}

/// A value drawn in a run, a version say, may come out as digits alone and is left out of a hash all the same
#[test]
fn a_drawn_value_of_digits_alone_is_left_out_of_a_hash() -> Made<()> {
    let of = |rev: &str| -> Made<Value> {
        let value = json(&format!(r#"{{"rev":"{rev}"}}"#))?;
        Ok(hashed_here(&value, &[rev.to_owned()]))
    };
    assert_eq!(of("d2bf1468402614909449")?, of("13219103349322207320")?);
    // one that wasn't drawn is part of what is hashed
    let number = |n: u32| json(&format!(r#"{{"at":"179474406{n}"}}"#));
    assert_ne!(hashed_here(&number(1)?, &[]), hashed_here(&number(2)?, &[]));
    Ok(())
}

// ------------------------------------------------------------ one near another

#[test]
fn a_dose_near_another_is_asked_about_first() -> Made<()> {
    let h = house("doses-near", Edition::Server)?;
    let first = h.log(&dose("2026-11-15T06:00"))?;
    // what a page that says nothing of what it showed isn't asked
    let second = h.log(&dose("2026-11-15T06:10"))?;
    let sam = h.by(h.sam)?;
    let sent = |seen: &[i64]| doses::log(&h.desk, &sam, h.p, &seeing("2026-11-15T06:20", seen));

    let (kind, words, unseen) = refused(sent(&[first]))?;
    assert_eq!(kind, Kind::Conflict);
    assert_eq!(
        words,
        "Not logged. robin logged a dose of this (6:10 AM, taken), which this page didn't show. If you gave another, \
         log it again."
    );
    assert_eq!(unseen, [second]);
    let (_, words, unseen) = refused(sent(&[]))?;
    assert_eq!(
        words,
        "Not logged. This page didn't show 2 logged doses of this: 6:00 AM, taken, by robin; 6:10 AM, taken, by robin. \
         If you gave another, log it again."
    );
    assert_eq!(unseen, [first, second]);
    // nothing of it was written
    assert_eq!(h.listed()?.len(), 2);
    assert_eq!(h.details()?.len(), 2);

    // pressed again with what was said
    let done = sent(&unseen)?;
    assert_eq!(done.rev, Some(Rev(8)));
    assert_eq!(h.listed()?.len(), 3);
    assert_eq!(
        h.details()?.first().map(String::as_str),
        Some(r#"{"change":"dose.add","status":"taken"}"#)
    );
    // another medication's is not near it, nor one of another day
    let other = Sent {
        med: OTHER.to_owned(),
        ..seeing("2026-11-15T06:20", &[])
    };
    h.log(&other)?;
    h.log(&seeing("2026-11-13T06:20", &[]))?;
    Ok(())
}

/// A dose of the day before that stands for the time one is logged for, as the schedule is now
#[test]
fn a_dose_of_the_day_before_can_be_for_the_same_time() -> Made<()> {
    let h = house("doses-midnight", Edition::Server)?;
    h.line(r#"["00:10"]"#, "Europe/Paris")?;
    let late = h.log(&dose("2026-11-14T23:50"))?;
    let slot = Sent {
        slot: Some("00:10".to_owned()),
        ..seeing("2026-11-15T00:10", &[])
    };
    let done = doses::log(&h.desk, &h.by(h.robin)?, h.p, &slot);
    let (_, words, unseen) = refused(done)?;
    assert!(words.contains("(Nov 14, 11:50 PM, taken)"), "{words}");
    assert_eq!(unseen, [late]);
    // one that is for no time of the schedule stands beside it
    h.log(&seeing("2026-11-15T05:00", &[]))?;
    // logged at its line's own time, a dose is in the line's zone; else in its person's
    let logged = h.log(&Sent { seen: None, ..slot })?;
    let listed = doses::list(&h.desk, &h.by(h.kim)?, h.p)?;
    let zones: Vec<(i64, String)> = listed.iter().map(|d| (d.id, written(&d.tz))).collect();
    assert!(zones.contains(&(logged, r#""Europe/Paris""#.to_owned())));
    assert!(zones.contains(&(late, r#""America/New_York""#.to_owned())));
    Ok(())
}

#[test]
fn the_same_dose_twice_at_once() -> Made<()> {
    let h = house("doses-at-once", Edition::Server)?;
    let (start, came) = (Barrier::new(2), AtomicUsize::new(0));
    let sent = seeing("2026-11-15T06:00", &[]);
    let press = |user: UserId| -> Result<Option<Vec<i64>>, String> {
        let call = h.by(user).map_err(|e| e.to_string())?;
        // both have looked before either writes
        let still = |_: &Read<'_>| {
            if came.fetch_add(1, Ordering::SeqCst) < 2 {
                start.wait();
            }
            Ok(())
        };
        let call = Call {
            still: &still,
            ..call
        };
        match doses::log(&h.desk, &call, h.p, &sent) {
            Ok(_) => Ok(None),
            asked => refused(asked)
                .map(|(_, _, ids)| Some(ids))
                .map_err(|e| e.to_string()),
        }
    };
    let (one, two) = thread::scope(|scope| {
        let other = scope.spawn(|| press(h.sam));
        (press(h.robin), other.join())
    });
    let two = two.map_err(|_| "a thread")?;
    let logged = h.listed()?;
    assert_eq!(logged.len(), 1);
    let ids: Vec<i64> = logged.iter().map(|(id, _)| *id).collect();
    let mut both = [one?, two?];
    both.sort();
    assert_eq!(both, [None, Some(ids)]);
    Ok(())
}

// ------------------------------------------------------------ the phone's

/// The night clocks go back in New York: 01:30 is twice, an hour apart
#[test]
fn a_dose_on_the_hour_that_comes_twice() -> Made<()> {
    let h = house("doses-hour-twice", Edition::Server)?;
    h.phone_sends(
        r#"[["2026-11-01T01:30:00-04:00","Examplol 10 mg","taken",1,"tablet","Example Health"],
            ["2026-11-01T01:30:00-05:00","Examplol 10 mg","skipped",1,"tablet","Example Health"]]"#,
    )?;
    let call = h.at(h.robin, "2026-11-01T07:00:00+00:00")?;
    let log = |sent: &Sent| doses::log(&h.desk, &call, h.p, sent);
    // both are 01:30 on the clock, and one id: the minute it first was, 05:30 UTC
    let minute = 29_891_850;
    let (_, words, unseen) = refused(log(&seeing("2026-11-01T01:30", &[])))?;
    assert_eq!(
        words,
        "Not logged. This page didn't show 2 logged doses of this: 1:30 AM, taken, from Example Health; 1:30 AM, \
         skipped, from Example Health. If you gave another, log it again."
    );
    assert_eq!(unseen, [-minute, -minute]);
    // the page says them as it has them, or as it was told
    let typed = log(&Sent {
        seen_phone: Some(vec![minute]),
        ..seeing("2026-11-01T01:30", &[])
    })?;
    log(&seeing("2026-11-01T01:30", &[-minute, typed.value.id]))?;
    // two typed at the one time are two doses
    let times: Vec<String> = h.listed()?.into_iter().map(|(_, said)| said).collect();
    assert_eq!(times, ["2026-11-01T01:30 taken", "2026-11-01T01:30 taken"]);
    Ok(())
}

#[test]
fn the_most_a_phone_is_asked_about() -> Made<()> {
    let h = house("doses-phone-asked", Edition::Server)?;
    let rows = |n: usize| {
        let row = |n: usize| {
            format!(
                r#"["2026-11-15T{:02}:{:02}:00-05:00","Examplol 10 mg","taken"]"#,
                n / 60,
                n % 60
            )
        };
        format!("[{}]", (0..n).map(row).collect::<Vec<_>>().join(","))
    };
    h.phone_sends(&rows(100))?;
    let call = h.by(h.robin)?;
    let sent = seeing("2026-11-15T06:00", &[]);
    let (_, words, unseen) = refused(doses::log(&h.desk, &call, h.p, &sent))?;
    assert!(words.contains("didn't show 100 logged doses"), "{words}");
    assert!(words.contains("; and 97 more."), "{words}");
    assert_eq!(unseen.len(), 3);
    // one more isn't a person's: none is asked about, and the dose is logged
    h.phone_sends(&rows(101))?;
    let done = doses::log(&h.desk, &call, h.p, &sent)?;
    assert!(!done.value.phone_unread);
    Ok(())
}

#[test]
fn a_phone_s_file_that_can_t_be_read() -> Made<()> {
    for (test, edition) in [
        ("doses-phone-unread", Edition::Server),
        ("doses-phone-unread-own", Edition::Phone),
    ] {
        let h = house(test, edition)?;
        h.phone_sends(r#"[["2026-11-15T06:05:00-05:00","Examplol 10 mg","taken"]]"#)?;
        let call = h.by(h.robin)?;
        let sent = seeing("2026-11-15T06:00", &[]);
        let (_, _, unseen) = refused(doses::log(&h.desk, &call, h.p, &sent))?;
        assert_eq!(unseen.len(), 1);
        let watch = h.desk.store().folder().profile(h.p.0).join("watch");
        for name in ["daily.json", "apple-health.json"] {
            std::fs::write(watch.join(name), b"not sealed, and not JSON")?;
        }
        // logged as if the phone had sent none, and what is typed is asked about all the same
        let done = doses::log(&h.desk, &call, h.p, &sent)?;
        assert!(done.value.phone_unread);
        // a page that said nothing of what it showed had no phone's dose to be asked about
        let unasked = doses::log(&h.desk, &call, h.p, &dose("2026-11-13T06:00"))?;
        assert!(!unasked.value.phone_unread);
        let (_, _, unseen) = refused(doses::log(&h.desk, &call, h.p, &sent))?;
        assert_eq!(unseen, [done.value.id]);
    }
    Ok(())
}

/// The phone's doses are asked about on its person's own clock: with none set, they aren't
#[test]
fn with_no_time_zone_set_the_phone_s_are_not_asked_about() -> Made<()> {
    let h = house("doses-no-zone", Edition::Server)?;
    h.phone_sends(r#"[["2026-11-15T06:05:00-05:00","Examplol 10 mg","taken"]]"#)?;
    let sent = seeing("2026-11-15T06:00", &[]);
    let done = doses::log(&h.desk, &h.by(h.sam)?, h.p, &sent)?;
    assert_eq!(written(&done.value.dose.tz), r#""""#);
    Ok(())
}

// ------------------------------------------------------------ the records kept

#[test]
fn what_is_kept_takes_the_doses_without_being_put_together_again() -> Made<()> {
    let h = house("doses-kept", Edition::Server)?;
    let call = h.by(h.robin)?;
    let before = h.records()?;
    let same = |step: &str, doses: usize| -> Made<()> {
        let now = h.records()?;
        // all but the doses is the very same
        assert!(Arc::ptr_eq(before.records(), now.records()), "{step}");
        assert_eq!(now.doses().len(), doses, "{step}");
        let page = now.page().to_vec();
        h.desk.forget_all();
        let anew = h.records()?;
        assert!(!Arc::ptr_eq(before.records(), anew.records()));
        assert_eq!(anew.page(), page, "{step}");
        Ok(())
    };
    let first = h.log(&dose("2026-11-15T06:00"))?;
    let second = h.log(&dose("2026-11-14T06:00"))?;
    same("logged", 2)?;
    // dropped, they are put together once more, and kept again
    let before = h.records()?;
    let late = Sent {
        status: "late".to_owned(),
        note: Some("with food".to_owned()),
        ..dose("2026-11-13T06:10")
    };
    doses::change(&h.desk, &call, h.p, first, &late)?;
    doses::remove(&h.desk, &call, h.p, second)?;
    let now = h.records()?;
    assert!(Arc::ptr_eq(before.records(), now.records()));
    let page = now.page().to_vec();
    h.desk.forget_all();
    assert_eq!(h.records()?.page(), page);
    // what was asked and not logged leaves what is kept
    let kept = h.records()?;
    refused(doses::log(
        &h.desk,
        &call,
        h.p,
        &seeing("2026-11-13T07:00", &[]),
    ))?;
    assert!(Arc::ptr_eq(&kept, &h.records()?));
    Ok(())
}

// ------------------------------------------------------------ changed, removed and put back

#[test]
fn a_dose_removed_is_put_back() -> Made<()> {
    let h = house("doses-put-back", Edition::Server)?;
    let call = h.by(h.sam)?;
    let sent = Sent {
        note: Some(" with food ".to_owned()),
        amount: Some(0.5),
        unit: Some("tablets".to_owned()),
        ..dose("2026-11-15T06:00")
    };
    let first = doses::log(&h.desk, &call, h.p, &sent)?.value;
    doses::remove(&h.desk, &call, h.p, first.id)?;
    assert_eq!(h.listed()?, []);
    let again = doses::log(&h.desk, &call, h.p, &sent)?.value;
    // a number is never given twice
    assert_ne!(again.id, first.id);
    let shown = |logged: &doses::Logged| {
        let mut shown = logged.dose.write();
        for own in ["id", "rev"] {
            shown.insert(own, Value::Null);
        }
        written(&Value::Object(shown))
    };
    assert_eq!(shown(&again), shown(&first));
    assert_eq!(
        h.details()?,
        [
            r#"{"change":"dose.add","status":"taken"}"#,
            r#"{"change":"dose.delete","status":"taken"}"#,
            r#"{"change":"dose.add","status":"taken"}"#
        ]
    );
    Ok(())
}

#[test]
fn a_dose_changed_from_an_older_page_stays() -> Made<()> {
    let h = house("doses-stale", Edition::Server)?;
    let call = h.by(h.sam)?;
    let id = h.log(&dose("2026-11-15T06:00"))?;
    let from = |was: Option<&str>| {
        let sent = Sent {
            was: was.map(str::to_owned),
            ..dose("2026-11-15T06:30")
        };
        doses::change(&h.desk, &call, h.p, id, &sent)
    };
    for old in ["", "00000000000000000000"] {
        let (kind, words, _) = refused(from(Some(old)))?;
        assert_eq!(kind, Kind::Stale);
        assert!(words.starts_with("Someone changed this since"), "{words}");
    }
    let listed = doses::list(&h.desk, &call, h.p)?;
    let rev = listed.first().ok_or("a dose")?.rev.clone();
    let changed = from(Some(&rev))?.value;
    // who changed it stands beside who made it, and it keeps the zone it was logged in
    assert_eq!(
        (changed.by.as_str(), changed.changed_by.as_deref()),
        ("robin", Some("sam"))
    );
    assert_eq!(written(&changed.tz), r#""America/New_York""#);
    assert_ne!(changed.rev, rev);
    refused(from(Some(&rev)))?;
    // a page from before versions sends none
    from(None)?;
    Ok(())
}

#[test]
fn a_dose_that_can_t_be_read_is_left_as_it_is() -> Made<()> {
    let h = house("doses-damaged", Edition::Server)?;
    let call = h.by(h.robin)?;
    let id = h.log(&dose("2026-11-15T06:00"))?;
    h.records()?;
    // damaged once the page's own records have been looked at, it isn't written over either
    let looks = AtomicUsize::new(0);
    let still = |_: &Read<'_>| {
        if looks.fetch_add(1, Ordering::SeqCst) == 1 {
            h.damage(id)
                .map_err(|_| ActionError::Store(store::error::StoreError::Busy))?;
        }
        Ok(())
    };
    let late = Call {
        still: &still,
        ..h.by(h.robin)?
    };
    let changed = doses::change(&h.desk, &late, h.p, id, &dose("2026-11-15T06:30"));
    assert!(
        matches!(changed, Err(ActionError::Unreadable)),
        "{changed:?}"
    );
    assert_eq!(looks.load(Ordering::SeqCst), 3);
    h.desk.forget(h.p);
    let before = raw::read(h.desk.store())?;
    let changed = doses::change(&h.desk, &call, h.p, id, &dose("2026-11-15T06:30"));
    assert!(matches!(changed, Err(ActionError::Unreadable)));
    let removed = doses::remove(&h.desk, &call, h.p, id);
    assert!(matches!(removed, Err(ActionError::Unreadable)));
    assert!(doses::list(&h.desk, &call, h.p).is_err());
    let sent = seeing("2026-11-15T06:00", &[]);
    assert!(doses::log(&h.desk, &call, h.p, &sent).is_err());
    assert!(raw::read(h.desk.store())? == before);
    Ok(())
}

// ------------------------------------------------------------ who may, and how much

/// The role is asked again under the write lock: one lost since the first look writes nothing
#[test]
fn a_role_lost_meanwhile_writes_nothing() -> Made<()> {
    let h = house("doses-role-lost", Edition::Server)?;
    let id = h.log(&dose("2026-11-15T06:00"))?;
    let before = h.listed()?;
    type Does<'a> = &'a dyn Fn(&Desk, &Call<'_>) -> Result<(), ActionError>;
    let log: Does<'_> =
        &|d, c| doses::log(d, c, ProfileId(1), &dose("2026-11-15T06:30")).map(|_| ());
    let change: Does<'_> =
        &|d, c| doses::change(d, c, ProfileId(1), id, &dose("2026-11-15T06:30")).map(|_| ());
    let remove: Does<'_> = &|d, c| doses::remove(d, c, ProfileId(1), id).map(|_| ());
    for (does, left) in [log, change, remove]
        .into_iter()
        .flat_map(|does| [(does, None), (does, Some(Role::Viewer))])
    {
        let looks = AtomicUsize::new(0);
        let still = |r: &Read<'_>| {
            if looks.fetch_add(1, Ordering::SeqCst) == 0 {
                // this look has its rows fixed as they are now
                r.meta("made-up")?;
                let lost = write(&h.desk, |w| match left {
                    None => memberships::delete(w, h.p, h.sam.0),
                    Some(role) => {
                        let role = [memberships::Change::Role(role)];
                        memberships::update(w, h.p, h.sam.0, &role)
                    }
                });
                lost.map_err(|_| ActionError::Unreadable)?;
            }
            Ok(())
        };
        let call = Call {
            still: &still,
            ..h.by(h.sam)?
        };
        match (does(&h.desk, &call), left) {
            (Err(ActionError::Denied(Denied::NoProfile)), None) => {
                member(&h.desk, h.p, h.sam, Role::Editor)?;
            }
            (Err(ActionError::Denied(Denied::NeedsRole(Role::Editor))), Some(_)) => {
                let role = [memberships::Change::Role(Role::Editor)];
                write(&h.desk, |w| memberships::update(w, h.p, h.sam.0, &role))?;
            }
            (done, _) => return Err(format!("{done:?}").into()),
        }
    }
    assert_eq!(h.listed()?, before);
    assert_eq!(h.details()?.len(), 1);
    // a viewer reads them and changes none
    let kim = h.by(h.kim)?;
    for does in [log, change, remove] {
        let done = does(&h.desk, &kim);
        assert!(matches!(
            done,
            Err(ActionError::Denied(Denied::NeedsRole(Role::Editor)))
        ));
    }
    // and a dose is a person's: no program logs one
    let system = Call {
        by: By::Program(System::CommandLine),
        ..h.by(h.robin)?
    };
    assert!(log(&h.desk, &system).is_err());
    Ok(())
}

#[test]
fn another_profile_s_dose_is_none() -> Made<()> {
    let h = house("doses-other", Edition::Server)?;
    let call = h.by(h.robin)?;
    let id = h.log(&dose("2026-11-15T06:00"))?;
    let p = profile(&h.desk, "Another")?;
    member(&h.desk, p, h.robin, Role::Owner)?;
    for (kind, words, _) in [
        refused(doses::remove(&h.desk, &call, p, id))?,
        refused(doses::change(
            &h.desk,
            &call,
            p,
            id,
            &dose("2026-11-15T06:00"),
        ))?,
    ] {
        assert_eq!(
            (kind, words.as_str()),
            (Kind::Gone, "No such dose in the log.")
        );
    }
    // one with no records has no medication to log
    let (kind, words, _) = refused(doses::log(&h.desk, &call, p, &dose("2026-11-15T06:00")))?;
    assert_eq!(
        (kind, words.as_str()),
        (
            Kind::Wrong,
            "Pick the medication from this profile's medications."
        )
    );
    assert_eq!(h.listed()?.len(), 1);
    Ok(())
}

#[test]
fn a_page_says_it_showed_at_most_so_many() -> Made<()> {
    let h = house("doses-seen-most", Edition::Server)?;
    let call = h.by(h.robin)?;
    let many = |n: usize| (1_i64..).take(n).collect::<Vec<_>>();
    let sent = |seen: usize, phone: usize| Sent {
        seen: Some(many(seen)),
        seen_phone: Some(many(phone)),
        ..dose("2026-11-15T06:00")
    };
    for (seen, phone) in [(SEEN_MOST + 1, 0), (0, SEEN_MOST + 1)] {
        let done = doses::log(&h.desk, &call, h.p, &sent(seen, phone));
        let (kind, words, _) = refused(done)?;
        assert_eq!(kind, Kind::Unprocessable);
        assert_eq!(
            words,
            "List should have at most 1000 items after validation, not 1001"
        );
    }
    assert_eq!(h.listed()?, []);
    doses::log(&h.desk, &call, h.p, &sent(SEEN_MOST, SEEN_MOST))?;
    // no number there is overflows
    let odd = Sent {
        seen_phone: Some(vec![i64::MIN, i64::MAX]),
        ..seeing("2026-11-13T06:00", &[i64::MIN])
    };
    doses::log(&h.desk, &call, h.p, &odd)?;
    Ok(())
}

// ------------------------------------------------------------ on a server and on a phone

#[test]
fn both_editions() -> Made<()> {
    let mut came = Vec::new();
    for (test, edition) in [
        ("doses-both-server", Edition::Server),
        ("doses-both-phone", Edition::Phone),
    ] {
        let h = house(test, edition)?;
        h.line(r#"["06:00"]"#, "America/New_York")?;
        h.phone_sends(r#"[["2026-11-15T06:05:00-05:00","Examplol 10 mg","taken"]]"#)?;
        let call = h.by(h.robin)?;
        let mut said = Vec::new();
        let sent = Sent {
            slot: Some("06:00".to_owned()),
            amount: Some(0.123_456),
            day: Some("2026-11-15".to_owned()),
            ..seeing("2026-11-15T06:00", &[])
        };
        let (_, words, unseen) = refused(doses::log(&h.desk, &call, h.p, &sent))?;
        said.push(words);
        let sent = Sent {
            seen: Some(unseen),
            ..sent
        };
        let first = doses::log(&h.desk, &call, h.p, &sent)?;
        said.push(format!("{:?}", first.rev));
        let late = Sent {
            status: "late".to_owned(),
            ..sent.clone()
        };
        doses::change(&h.desk, &call, h.p, first.value.id, &late)?;
        let day = Sent {
            day: Some("2026-11-14".to_owned()),
            ..sent.clone()
        };
        let (kind, words, _) = refused(doses::log(&h.desk, &call, h.p, &day))?;
        assert_eq!(kind, Kind::Conflict);
        said.push(words);
        let second = doses::log(&h.desk, &call, h.p, &dose("2026-11-14T06:00"))?;
        doses::remove(&h.desk, &call, h.p, second.value.id)?;
        for dose in doses::list(&h.desk, &call, h.p)? {
            let mut dose = dose.write();
            dose.insert("rev", Value::Null);
            said.push(written(&Value::Object(dose)));
        }
        said.extend(h.details()?);
        came.push(said);

        // a phone keeps six decimals of an amount and refuses more; a server takes it as it was given
        let fine = Sent {
            amount: Some(0.123_456_7),
            ..dose("2026-11-13T06:00")
        };
        let done = doses::log(&h.desk, &call, h.p, &fine);
        match edition {
            Edition::Server => {
                done?;
            }
            Edition::Phone => assert_eq!(
                refused(done)?.1,
                "The amount has more decimals than are kept (6)."
            ),
        }
    }
    let [server, phone] = came.as_slice() else {
        return Err("two editions".into());
    };
    assert_eq!(server, phone);
    assert_eq!(server.len(), 8);
    Ok(())
}

// ------------------------------------------------------------ records that can't all be read

const RECORDED: &str = "recordol";

impl House {
    /// An import's two medications, as ids 1 and 2
    fn imported(&self) -> Made<()> {
        let rows = |rows: &str| json(&format!("[{rows}]"));
        let event = |id: i64, title: &str| {
            format!(
                r#"{{"id":{id},"profile_id":{},"import_id":1,"body":{{"t":"2026-09-0{id}T09:00:00","k":"med","title":"{title}"}},"detail":{{"type":"med","instructions":"One a day","status":"Active"}},"key_hash":""}}"#,
                self.p.0
            )
        };
        let import = rows(&format!(
            r#"{{"id":1,"profile_id":{},"at":1794700000,"origin":"upload","format":"sanguity-data","meta":{{}}}}"#,
            self.p.0
        ))?;
        let events = rows(&[event(1, "Recordol 10 mg"), event(2, "Madeupine 5 mg")].join(","))?;
        let (Value::Array(import), Value::Array(events)) = (import, events) else {
            return Err("the rows".into());
        };
        held::insert(&self.desk, &[("imports", &import), ("events", &events)])?;
        write(&self.desk, |w| w.bump(self.p))?;
        Ok(())
    }

    /// Puts `text` in one column of a row, as no write of the app's does
    fn garble(&self, table: &str, column: &str, id: i64) -> Made<()> {
        let change = Change::Update {
            table: table.to_owned(),
            key: vec![("id".to_owned(), Cell::Int(id))],
            cells: vec![(column.to_owned(), Cell::Text("damaged".to_owned()))],
        };
        raw::change(self.desk.store(), &[change])?;
        self.desk.forget_all();
        Ok(())
    }

    fn dose_of(&self, med: &str, t: &str) -> Made<i64> {
        self.log(&of(med, dose(t)))
    }
}

fn of(med: &str, sent: Sent) -> Sent {
    Sent {
        med: med.to_owned(),
        ..sent
    }
}

/// Refused for what can't be read, with nothing written
fn unread<T>(h: &House, done: impl FnOnce() -> Result<T, ActionError>) -> Made<()> {
    let before = raw::read(h.desk.store())?;
    let done = done().map(drop);
    assert!(matches!(done, Err(ActionError::Unreadable)), "{done:?}");
    assert!(raw::read(h.desk.store())? == before);
    Ok(())
}

#[test]
fn a_rename_that_can_t_be_read_stops_a_dose_being_logged_or_changed() -> Made<()> {
    let h = house("doses-rename-unread", Edition::Server)?;
    h.imported()?;
    let call = h.by(h.sam)?;
    let renamed = list::rename(&h.desk, &h.by(h.robin)?, h.p, 1, "Novelin 10 mg", &[])?;
    let under_new = h.dose_of("novelin", "2026-11-15T06:00")?;
    let whole = h.log(&dose("2026-11-15T06:00"))?;
    h.garble("edits", "value", renamed.value.id)?;
    let sent = of(RECORDED, seeing("2026-11-15T06:10", &[]));
    unread(&h, || doses::log(&h.desk, &call, h.p, &sent))?;
    // its medication isn't found, and the name it has isn't written over
    let later = of("novelin", dose("2026-11-15T06:30"));
    unread(&h, || doses::change(&h.desk, &call, h.p, under_new, &later))?;
    let own = dose("2026-11-15T06:30");
    unread(&h, || doses::change(&h.desk, &call, h.p, whole, &own))?;
    doses::remove(&h.desk, &call, h.p, whole)?;
    assert_eq!(h.listed()?.len(), 1);
    Ok(())
}

#[test]
fn a_merge_that_can_t_be_read_stops_a_dose_being_logged_or_changed() -> Made<()> {
    let h = house("doses-merge-unread", Edition::Server)?;
    h.imported()?;
    let call = h.by(h.sam)?;
    let merged = fixes::merge(&h.desk, &h.by(h.robin)?, h.p, 1, Some(2))?;
    let id = h.dose_of(RECORDED, "2026-11-15T06:00")?;
    h.garble("edits", "value", merged.value)?;
    let sent = of("madeupine", seeing("2026-11-15T06:10", &[]));
    unread(&h, || doses::log(&h.desk, &call, h.p, &sent))?;
    let later = of(RECORDED, dose("2026-11-15T06:30"));
    unread(&h, || doses::change(&h.desk, &call, h.p, id, &later))?;
    doses::remove(&h.desk, &call, h.p, id)?;
    assert_eq!(h.listed()?, []);
    Ok(())
}

#[test]
fn a_dose_of_a_medication_removed_since_keeps_its_name() -> Made<()> {
    let h = house("doses-med-removed", Edition::Server)?;
    let call = h.by(h.sam)?;
    let id = h.log(&dose("2026-11-15T06:00"))?;
    list::remove(&h.desk, &h.by(h.robin)?, h.p, 1)?;
    let changed = doses::change(&h.desk, &call, h.p, id, &dose("2026-11-15T06:30"))?;
    assert_eq!(written(&changed.value.name), r#""Examplol 10 mg""#);
    let (kind, _, _) = refused(doses::log(&h.desk, &call, h.p, &dose("2026-11-15T07:00")))?;
    assert_eq!(kind, Kind::Wrong);
    Ok(())
}

// ------------------------------------------------------------ what changed before the write

/// Runs `does` with a call whose second look, the one the records are read by, is followed by `meanwhile`: that look
/// still has the profile as it was
fn after_the_records<T>(
    h: &House,
    meanwhile: &dyn Fn() -> Made<()>,
    does: impl FnOnce(&Call<'_>) -> Result<T, ActionError>,
) -> Made<Result<T, ActionError>> {
    h.records()?;
    let looks = AtomicUsize::new(0);
    let still = |r: &Read<'_>| {
        if looks.fetch_add(1, Ordering::SeqCst) == 1 {
            r.meta("made-up")?;
            meanwhile().map_err(|_| ActionError::Unreadable)?;
        }
        Ok(())
    };
    let call = Call {
        still: &still,
        ..h.by(h.sam)?
    };
    let done = does(&call);
    assert!(looks.load(Ordering::SeqCst) >= 3);
    Ok(done)
}

const PICK: &str = "Pick the medication from this profile's medications.";

#[test]
fn a_rename_before_the_write_is_seen_by_it() -> Made<()> {
    let h = house("doses-renamed-between", Edition::Server)?;
    h.imported()?;
    let id = h.dose_of(RECORDED, "2026-11-14T06:00")?;
    let rename = || {
        list::rename(&h.desk, &h.by(h.robin)?, h.p, 1, "Novelin 10 mg", &[])?;
        Ok(())
    };
    let sent = of(RECORDED, dose("2026-11-15T06:00"));
    let done = after_the_records(&h, &rename, |c| doses::log(&h.desk, c, h.p, &sent))?;
    let (kind, words, _) = refused(done)?;
    assert_eq!((kind, words.as_str()), (Kind::Wrong, PICK));
    assert_eq!(h.listed()?.len(), 1);
    // and one back, for a change that sends no version
    let back = || {
        list::rename(&h.desk, &h.by(h.robin)?, h.p, 1, "Otherol 10 mg", &[])?;
        Ok(())
    };
    let sent = of("novelin", dose("2026-11-14T06:30"));
    let done = after_the_records(&h, &back, |c| doses::change(&h.desk, c, h.p, id, &sent))?;
    let (_, words, _) = refused(done)?;
    assert_eq!(words, PICK);
    let listed = doses::list(&h.desk, &h.by(h.kim)?, h.p)?;
    let med: Vec<String> = listed.iter().map(|d| written(&d.med)).collect();
    assert_eq!(med, [r#""otherol""#]);
    Ok(())
}

/// The row a change is made to is the one it finds as it writes
#[test]
fn a_change_goes_by_the_row_as_it_is_written_over() -> Made<()> {
    let h = house("doses-row-between", Edition::Server)?;
    let id = h.log(&dose("2026-11-15T06:00"))?;
    list::remove(&h.desk, &h.by(h.robin)?, h.p, 1)?;
    let rewrite = || {
        let body = format!(
            r#"{{"med":"{KEY}","name":"Named since","t":"2026-11-15T06:00","status":"taken","tz":"Asia/Tokyo"}}"#
        );
        let body = Kept(json(&body)?);
        write(&h.desk, |w| {
            med_doses::update(w, h.p, id, &[med_doses::Change::Body(&body)])
        })?;
        Ok(())
    };
    let sent = dose("2026-11-15T06:30");
    let done = after_the_records(&h, &rewrite, |c| doses::change(&h.desk, c, h.p, id, &sent))?;
    let changed = done?.value;
    assert_eq!(written(&changed.tz), r#""Asia/Tokyo""#);
    assert_eq!(written(&changed.name), r#""Named since""#);
    Ok(())
}

#[test]
fn a_column_that_can_t_be_read_is_said_as_unreadable() -> Made<()> {
    let h = house("doses-column-unread", Edition::Server)?;
    let call = h.by(h.sam)?;
    let id = h.log(&dose("2026-11-15T06:00"))?;
    h.garble("med_doses", "created", id)?;
    let later = dose("2026-11-15T06:30");
    unread(&h, || doses::change(&h.desk, &call, h.p, id, &later))?;
    unread(&h, || doses::remove(&h.desk, &call, h.p, id))?;
    Ok(())
}

// ------------------------------------------------------------ a zone that can't be told

#[test]
fn a_zone_that_can_t_be_told_is_said_of_the_phone_s_doses() -> Made<()> {
    let h = house("doses-zone-unread", Edition::Server)?;
    h.phone_sends(r#"[["2026-11-15T06:05:00-05:00","Examplol 10 mg","taken"]]"#)?;
    let call = h.by(h.robin)?;
    let settings = raw::read(h.desk.store())?;
    let settings = settings.into_iter().find(|(table, _)| table == "settings");
    let mut damaged = 0;
    for row in settings.ok_or("the settings")?.1 {
        let cell = |name: &str| row.iter().find(|(column, _)| column == name);
        let (Some((_, Cell::Int(id))), Some((_, Cell::Int(_)))) = (cell("id"), cell("user_id"))
        else {
            continue;
        };
        for column in ["value", "sealed"] {
            if matches!(cell(column), Some((_, Cell::Text(_)))) {
                h.garble("settings", column, *id)?;
                damaged += 1;
            }
        }
    }
    assert!(damaged > 0);
    let done = doses::log(&h.desk, &call, h.p, &seeing("2026-11-15T06:00", &[]))?;
    assert!(done.value.phone_unread);
    assert_eq!(written(&done.value.dose.tz), r#""""#);
    let unasked = doses::log(&h.desk, &call, h.p, &dose("2026-11-13T06:00"))?;
    assert!(!unasked.value.phone_unread);
    Ok(())
}

// ------------------------------------------------------------ the schedule's days, and the person's

/// Between a stop and a start again the schedule gives no time, so a dose before it is for none
#[test]
fn a_medication_s_course_is_left_out_of_its_schedule() -> Made<()> {
    let h = house("doses-course", Edition::Server)?;
    let body = Kept(json(&format!(
        r#"{{"key":"{KEY}","own":true,"name":"Examplol 10 mg","start":"2026-01-01","stop":"2026-11-14","again":[{{"from":"2026-11-17","to":"","reason":""}}]}}"#
    ))?);
    write(&h.desk, |w| {
        med_entries::update(w, h.p, 1, &[med_entries::Change::Body(&body)])?;
        w.bump(h.p)
    })?;
    h.line(r#"["00:10"]"#, "America/New_York")?;
    h.log(&dose("2026-11-14T23:50"))?;
    let slot = Sent {
        slot: Some("00:10".to_owned()),
        ..seeing("2026-11-15T00:10", &[])
    };
    doses::log(&h.desk, &h.by(h.robin)?, h.p, &slot)?;
    assert_eq!(h.listed()?.len(), 2);
    Ok(())
}

#[test]
fn a_dose_of_the_person_s_today_is_said_without_its_day() -> Made<()> {
    let h = house("doses-their-day", Edition::Server)?;
    h.set("dates.timeZone", r#""Asia/Tokyo""#)?;
    // still the 3rd where the server is
    let call = h.at(h.robin, "2026-10-03T20:00:00+00:00")?;
    doses::log(&h.desk, &call, h.p, &dose("2026-10-04T04:00"))?;
    let done = doses::log(&h.desk, &call, h.p, &seeing("2026-10-04T04:10", &[]));
    let (_, words, _) = refused(done)?;
    assert!(words.contains("this (4:00 AM, taken)"), "{words}");
    Ok(())
}

#[test]
fn a_change_takes_so_many_seen() -> Made<()> {
    let h = house("doses-change-seen", Edition::Server)?;
    let id = h.log(&dose("2026-11-15T06:00"))?;
    let sent = Sent {
        seen: Some((1_i64..).take(SEEN_MOST + 1).collect()),
        ..dose("2026-11-15T06:30")
    };
    let done = doses::change(&h.desk, &h.by(h.robin)?, h.p, id, &sent);
    assert_eq!(refused(done)?.0, Kind::Unprocessable);
    assert_eq!(h.listed()?, [(id, "2026-11-15T06:00 taken".to_owned())]);
    Ok(())
}

// ------------------------------------------------------------ which profiles stay kept

/// A dose removed asks for no records, so it leaves which profile goes first as it was
#[test]
fn a_write_of_doses_keeps_the_order_profiles_were_asked_in() -> Made<()> {
    let h = house("doses-kept-order", Edition::Phone)?;
    let call = h.by(h.robin)?;
    let id = h.log(&dose("2026-11-15T06:00"))?;
    let [second, third] = ["Second", "Third"].map(|name| {
        let p = profile(&h.desk, name)?;
        member(&h.desk, p, h.robin, Role::Owner)?;
        let body = Kept(json(
            r#"{"key":"own:0000000000000000","own":true,"name":"Madeupine","start":"2026-01-01"}"#,
        )?);
        write(&h.desk, |w| {
            let new = med_entries::New {
                id: None,
                body: &body,
                created_by: None,
                created_name: "robin",
                created: 5,
                changed_by: None,
                changed_name: None,
                changed: None,
            };
            med_entries::insert(w, p, &new)
        })?;
        Made::Ok(p)
    });
    let (second, third) = (second?, third?);
    let records = |p| h.desk.records(&call, p);
    h.desk.forget_all();
    records(h.p)?;
    let of_second = records(second)?.ok_or("records")?;
    doses::remove(&h.desk, &call, h.p, id)?;
    // a phone keeps two: the first asked for goes, doses or none
    records(third)?;
    assert!(Arc::ptr_eq(&of_second, &records(second)?.ok_or("records")?));
    Ok(())
}

/// One of the person's own keeps its key when renamed, and the phone's doses of the new name are then its own
#[test]
fn a_new_name_before_the_write_is_asked_about_the_phone_s_doses() -> Made<()> {
    let h = house("doses-own-renamed-between", Edition::Server)?;
    h.phone_sends(r#"[["2026-11-15T06:05:00-05:00","Novelin 10 mg","taken"]]"#)?;
    // the one who logs, whose clock the phone's are asked about by
    let zone = json(r#""America/New_York""#)?;
    let (sam, whose) = (h.by(h.sam)?, Whose::Person(h.sam));
    settings::set(
        &h.desk,
        &sam,
        whose,
        "dates.timeZone",
        &zone,
        Was::default(),
    )?;
    let rename = || {
        let body = Kept(json(&format!(
            r#"{{"key":"{KEY}","own":true,"name":"Novelin 10 mg","start":"2026-01-01"}}"#
        ))?);
        write(&h.desk, |w| {
            med_entries::update(w, h.p, 1, &[med_entries::Change::Body(&body)])?;
            w.bump(h.p)
        })?;
        Ok(())
    };
    let sent = seeing("2026-11-15T06:00", &[]);
    let done = after_the_records(&h, &rename, |c| doses::log(&h.desk, c, h.p, &sent))?;
    let (kind, _, unseen) = refused(done)?;
    assert_eq!((kind, unseen.len()), (Kind::Conflict, 1));
    assert_eq!(h.listed()?, []);
    Ok(())
}

/// A change to another medication, whose records are renamed before the write: its own row stays as it was
#[test]
fn a_change_to_a_medication_renamed_before_the_write_is_checked_again() -> Made<()> {
    let h = house("doses-to-renamed", Edition::Server)?;
    h.imported()?;
    let id = h.log(&dose("2026-11-15T06:00"))?;
    let rename = || {
        list::rename(&h.desk, &h.by(h.robin)?, h.p, 1, "Novelin 10 mg", &[])?;
        Ok(())
    };
    let sent = of(RECORDED, dose("2026-11-15T06:30"));
    let done = after_the_records(&h, &rename, |c| doses::change(&h.desk, c, h.p, id, &sent))?;
    let (_, words, _) = refused(done)?;
    assert_eq!(words, PICK);
    assert_eq!(h.listed()?, [(id, "2026-11-15T06:00 taken".to_owned())]);
    Ok(())
}

#[test]
fn a_record_that_can_t_be_read_stops_a_dose_being_logged() -> Made<()> {
    let h = house("doses-record-unread", Edition::Server)?;
    h.imported()?;
    let call = h.by(h.sam)?;
    h.garble("events", "body", 2)?;
    let sent = of(RECORDED, dose("2026-11-15T06:00"));
    unread(&h, || doses::log(&h.desk, &call, h.p, &sent))?;
    Ok(())
}

/// A phone reads what it can of its files, and says where that isn't all of them
#[test]
fn a_phone_s_files_read_in_part_are_said() -> Made<()> {
    let h = house("doses-phone-part", Edition::Phone)?;
    h.phone_sends(r#"[["2026-11-15T06:05:00-05:00","Examplol 10 mg","taken"]]"#)?;
    let watch = h.desk.store().folder().profile(h.p.0).join("watch");
    std::fs::write(watch.join("apple-health.json"), b"not sealed, and not JSON")?;
    let call = h.by(h.robin)?;
    let sent = seeing("2026-11-15T06:00", &[]);
    let (_, _, unseen) = refused(doses::log(&h.desk, &call, h.p, &sent))?;
    let done = doses::log(&h.desk, &call, h.p, &seeing("2026-11-15T06:00", &unseen))?;
    assert!(done.value.phone_unread);
    Ok(())
}
