//! A finish for an action that brings the files itself

use pycompat::date::DateTime;
use pycompat::json::{Int, Object, Value};
use pycompat::zone::Zone;
use records::Edition;
use std::sync::atomic::Ordering;
use store::activity::System;
use store::rows::people::Role;

use records::import::Open;
use store::rows::ProfileId;
use store::tx::Read;

use super::{SealedJob, add, clean, create, finish, finish_with, ready_files};
use crate::call::{By, Call};
use crate::common::Made;
use crate::common::desk::parts;
use crate::common::helper::Unzipping;
use crate::common::rows::{lines, member, profile, user};
use crate::desk::Desk;
use crate::done::ActionError;

/// A desk with a profile and its editor, and a program's call
fn set(test: &str) -> Made<(Desk, ProfileId)> {
    let mut parts = parts(test, Edition::Server)?;
    parts.helper = std::sync::Arc::new(Unzipping::default());
    let d = Desk::new(parts);
    let u = user(&d, "robin", false)?;
    let p = profile(&d, "Sample")?;
    member(&d, p, u, Role::Editor)?;
    Ok((d, p))
}

fn program<'a>(zone: &'a Zone, still: Still<'a>) -> Made<Call<'a>> {
    let now = DateTime::parse("2026-11-15T12:00:00+00:00").ok_or("a time")?;
    Ok(Call {
        by: By::Program(System::CommandLine),
        still,
        now,
        zone,
    })
}

type Still<'a> = &'a dyn Fn(&Read<'_>) -> Result<(), ActionError>;

#[test]
fn a_start_reads_a_profile_s_documents_once() -> Made<()> {
    let (d, p) = set("uploads-documents-once")?;
    let zone = Zone::utc();
    let c = program(&zone, &|_| Ok(()))?;
    for _ in 0..3 {
        let up = create(&d, &c, p)?.value;
        add(&d, &c, p, up, "a", &mut b"a".as_slice())?;
        finish(&d, &c, p, up, false)?;
    }
    d.documents_read.store(0, Ordering::SeqCst);
    clean(&d, c.now)?;
    assert_eq!(d.documents_read.load(Ordering::SeqCst), 1);
    Ok(())
}

#[test]
fn a_ready_upload_s_files_are_read_through_their_own_door() -> Made<()> {
    let (d, p) = set("uploads-ready-files")?;
    let zone = Zone::utc();
    let c = program(&zone, &|_| Ok(()))?;
    let up = create(&d, &c, p)?.value;
    add(&d, &c, p, up, "notes/a.txt", &mut b"made up".as_slice())?;
    let files = || d.store().read(|r| ready_files(&d, r, p, up));
    assert!(files()?.is_empty());
    finish(&d, &c, p, up, false)?;
    let found = files()?;
    let [file] = found.as_slice() else {
        return Err("one file".into());
    };
    assert_eq!((file.path.as_str(), file.bytes), ("notes/a.txt", 7));
    assert_eq!(file.zip, None);
    let open = file.open(&SealedJob::new(d.store().shared_keys()))?;
    let mut got = [0; 7];
    assert_eq!(open.read_at(0, &mut got), Ok(7));
    assert_eq!(&got, b"made up");
    assert!(!open.damaged());
    Ok(())
}

#[test]
fn its_line_is_the_caller_s_or_none() -> Made<()> {
    let mut parts = parts("uploads-line", Edition::Server)?;
    parts.helper = std::sync::Arc::new(Unzipping::default());
    let d = Desk::new(parts);
    let u = user(&d, "robin", false)?;
    let p = profile(&d, "Sample")?;
    member(&d, p, u, Role::Editor)?;
    let zone = Zone::utc();
    let now = DateTime::parse("2026-11-15T12:00:00+00:00").ok_or("a time")?;
    let c = Call {
        by: By::Program(System::CommandLine),
        still: &|_| Ok(()),
        now,
        zone: &zone,
    };
    let mut extra = Object::new();
    extra.insert("source", Value::Str("made-up".to_owned()));
    for (line, count) in [(None, 0), (Some(&extra), 1)] {
        let up = create(&d, &c, p)?.value;
        add(&d, &c, p, up, "a", &mut b"a".as_slice())?;
        finish_with(&d, &c, p, up, false, line)?;
        let logged = lines(&d, Some(p))?;
        assert_eq!(logged.len(), count);
        if let Some(line) = logged.first() {
            assert_eq!(line.detail.get("source"), extra.get("source"));
            assert_eq!(
                line.detail.get("upload"),
                Some(&Value::Int(Int::Small(up.0)))
            );
        }
    }
    Ok(())
}
