//! A profile's rows are read one at a time: what is held does not grow with how many there are

mod measured;

use std::error::Error;
use std::fs;

use pycompat::json::Value;
use store::error::StoreError;
use store::rows::ProfileId;
use store::rows::records::{events, imports};
use store::sealed::Kept;

use measured::{measured, new_install};

const MB: u64 = 1 << 20;
const EVENTS: usize = 1_000;
/// What each event's body holds: all of them together are 32 MB
const LONG: usize = 32 << 10;

#[test]
fn reading_all_events_keeps_one_row() -> Result<(), Box<dyn Error>> {
    let (data, store) = new_install("memory_events")?;
    let profile = ProfileId(1);
    let body = Kept(Value::Str("a".repeat(LONG)));
    store.write(
        |_| Ok::<_, StoreError>(()),
        |write| {
            let import_id = imports::insert(
                write,
                profile,
                &imports::New {
                    id: None,
                    at: 0,
                    origin: "dataset",
                    format: "made-up",
                    meta: None,
                    synced: None,
                    connection_id: None,
                    note: None,
                    name: None,
                    created_by: None,
                },
            )?;
            for _ in 0..EVENTS {
                events::insert(
                    write,
                    profile,
                    &events::New {
                        id: None,
                        import_id,
                        body: &body,
                        detail: None,
                        cost: None,
                        cost_seq: None,
                        key_hash: None,
                    },
                )?;
            }
            Ok::<_, StoreError>(())
        },
    )?;
    let (read, _, grew) = measured(|| {
        Ok(store.read(|read| {
            let mut whole = 0;
            for row in events::of_profile(read, profile)? {
                let opened = read.open(&row?.body).map_err(|_| StoreError::Constraint)?;
                whole += usize::from(matches!(opened.0, Value::Str(text) if text.len() == LONG));
            }
            Ok::<_, StoreError>(whole)
        })?)
    })?;
    assert_eq!(read, EVENTS);
    // all the rows held at once would be 40 MB and more
    assert!(grew < 8 * MB, "{} KB", grew >> 10);
    fs::remove_dir_all(&data)?;
    Ok(())
}
