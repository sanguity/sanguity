//! A desk over a new data folder

use std::fs;
use std::path::{Path, PathBuf};
use std::sync::Arc;

use actions::{Desk, Parts, desk::UploadLimits};
use pycompat::json::Value;
use records::Edition;
use records::labs::names::LabNames;
use records::snapshot::shelf::{Explanations, Presets, Shelf, TestPages};
use store::error::StoreError;
use store::gate::enter;
use store::open::{Options, Store};
use store::schema::Version;
use vault::key::Keyring;
use vault::password::Pepper;

use super::Made;
use super::helper::{Listening, Refusing};

/// When the tests' acts happen: 2026-11-15T12:00:00+00:00
pub const AT: i64 = 1_794_744_000;

/// An empty folder of `test`'s own, under what cargo builds
pub fn scratch(test: &str) -> Made<PathBuf> {
    let exe = std::env::current_exe()?;
    let target = exe.ancestors().nth(3).ok_or("a target folder")?;
    let folder = target.join("tmp/actions").join(test);
    if folder.exists() {
        fs::remove_dir_all(&folder)?;
    }
    fs::create_dir_all(&folder)?;
    Ok(folder)
}

pub fn open(test: &str, edition: Edition, demo: bool) -> Made<Desk> {
    listening(test, edition, demo, Arc::new(Listening::default()))
}

/// [`open`] with `ears` to hear what the desk says
pub fn listening(test: &str, edition: Edition, demo: bool, ears: Arc<Listening>) -> Made<Desk> {
    let mut parts = parts(test, edition)?;
    (parts.demo, parts.ears) = (demo, ears);
    Ok(Desk::new(parts))
}

/// What a desk over a new data folder of `test`'s own is made of
pub fn parts(test: &str, edition: Edition) -> Made<Parts> {
    let data = scratch(test)?;
    let key = Path::new(env!("CARGO_MANIFEST_DIR")).join("../store/tests/data/recorded/key");
    let keys = Keyring::parse(&fs::read(key)?)?;
    let passed = enter(&data, None).map_err(StoreError::from)?;
    let store = Store::open(passed, keys, Options::server(AT, Version::FIRST))?;
    let shelf = Shelf {
        labs: LabNames::built_in(),
        test_pages: TestPages(Value::Null),
        explanations: Explanations(Value::Null),
        presets: Presets(Value::Null),
        growth: None,
    };
    Ok(Parts {
        store,
        pepper: Pepper::from_bytes([7; 32]),
        shelf,
        edition,
        demo: false,
        limits: UploadLimits::of(edition),
        helper: Arc::new(Refusing),
        ears: Arc::new(Listening::default()),
        outside: Vec::new(),
        receiver: None,
        receiver_own: None,
        summary: None,
    })
}

pub fn server(test: &str) -> Made<Desk> {
    open(test, Edition::Server, false)
}
