//! What a desk gives that needs no reading

use std::sync::Arc;

use pycompat::date::DateTime;
use pycompat::zone::Zone;
use records::Edition;
use store::activity::System;

use super::{Desk, UploadLimits, tell};
use crate::call::{By, Call};
use crate::done::JobId;
use crate::ears::Heard;
use store::rows::ProfileId;

use crate::common::Made;
use crate::common::desk::{listening, server};
use crate::common::helper::Listening;
use crate::common::rows::write;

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
