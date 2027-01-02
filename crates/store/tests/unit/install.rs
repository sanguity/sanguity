//! What is kept and never opened: the type has no `open`, and there is no value to write it with

use std::error::Error;
use std::fs;
use std::marker::PhantomData;
use std::path::Path;

use vault::key::Keyring;

use super::{Never, Unopened, job_queue};
use crate::error::StoreError;
use crate::gate::enter;
use crate::open::{Options, Store};
use crate::rows::Cell;
use crate::schema::Version;
use crate::sealed::KeptAscii;

/// What [`Unopened`] would not answer with, did it have an `open` of its own: an inherent method is taken before this
struct NoOpen;

trait Open {
    fn open(&self) -> NoOpen {
        NoOpen
    }
}

impl<T> Open for Unopened<T> {}

#[test]
fn connections_are_kept_and_never_opened() {
    let secret: Unopened<KeptAscii> = Unopened(PhantomData);
    let NoOpen = secret.open();
    // nothing of what is stored is in it, and nothing can be given to write it
    assert_eq!(size_of::<Unopened<String>>(), 0);
    fn only(given: <Option<Unopened<String>> as Cell>::Given<'static>) -> Never {
        given
    }
    assert_eq!(size_of_val(&only), 0);
}

/// With SQLite told to give what has no order backwards
#[test]
fn jobs_are_found_oldest_first() -> Result<(), Box<dyn Error>> {
    let data = Path::new(env!("CARGO_MANIFEST_DIR")).join("../target/tmp/unit-job-queue");
    if data.exists() {
        fs::remove_dir_all(&data)?;
    }
    fs::create_dir_all(&data)?;
    let key = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/data/recorded/key");
    let keys = Keyring::parse(&fs::read(key)?)?;
    let passed = enter(&data, None).map_err(StoreError::from)?;
    let store = Store::open(passed, keys, Options::server(0, Version::FIRST))?;
    let found = store.write(
        |_| Ok::<_, StoreError>(()),
        |w| {
            w.db()?.execute_batch(
                "INSERT INTO profiles(id, name, created) VALUES(1, 'a', 0);
                 INSERT INTO uploads(id, profile_id, created, state) VALUES(1, 1, 0, 'ready');
                 INSERT INTO jobs(profile_id, upload_id, state, created)
                     VALUES(1, 1, 'running', 0), (1, 1, 'queued', 0);
                 PRAGMA reverse_unordered_selects = ON;",
            )?;
            let found = job_queue::in_state(w, &["queued", "running"])?;
            Ok(found
                .into_iter()
                .map(|one| one.map(|job| job.id).map_err(|bad| bad.id))
                .collect::<Vec<_>>())
        },
    )?;
    assert_eq!(found.value, [Ok(1), Ok(2)]);
    Ok(())
}
