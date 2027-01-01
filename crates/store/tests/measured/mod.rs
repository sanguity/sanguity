//! What a piece of work takes in memory, by the process's own figures. Each test that uses it is a test binary of its
//! own, so that nothing else runs in the process it measures

use std::error::Error;
use std::fs;
use std::path::{Path, PathBuf};

use rusqlite::Connection;
use store::error::StoreError;
use store::gate::enter;
use store::open::{Options, Store};
use store::schema::Version;
use vault::key::Keyring;

/// A line of `/proc/self/status`, in bytes
fn figure(name: &str) -> Result<u64, Box<dyn Error>> {
    let status = fs::read_to_string("/proc/self/status")?;
    let line = status.lines().find_map(|line| line.strip_prefix(name));
    let number = line.and_then(|line| line.split_ascii_whitespace().nth(1));
    Ok(number.ok_or("no such figure")?.parse::<u64>()? * 1024)
}

/// What the process holds now, its peak counted from here (Linux's `clear_refs`)
fn from_here() -> Result<u64, Box<dyn Error>> {
    fs::write("/proc/self/clear_refs", "5")?;
    figure("VmRSS")
}

/// What `work` gives, what the process held at most while it ran, and how much of that was new
pub fn measured<T>(
    work: impl FnOnce() -> Result<T, Box<dyn Error>>,
) -> Result<(T, u64, u64), Box<dyn Error>> {
    let before = from_here()?;
    let made = work()?;
    let peak = figure("VmHWM")?;
    Ok((made, peak, peak.saturating_sub(before)))
}

/// A new install of `test`'s own with one profile
pub fn new_install(test: &str) -> Result<(PathBuf, Store), Box<dyn Error>> {
    let data = Path::new(env!("CARGO_TARGET_TMPDIR")).join(test);
    if data.exists() {
        fs::remove_dir_all(&data)?;
    }
    fs::create_dir_all(&data)?;
    let key = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/data/recorded/key");
    let keys = || -> Result<Keyring, Box<dyn Error>> { Ok(Keyring::parse(&fs::read(&key)?)?) };
    let passed = enter(&data, Some(&keys()?)).map_err(StoreError::from)?;
    let store = Store::open(passed, keys()?, Options::server(0, Version::FIRST))?;
    Connection::open(data.join("sanguity.db"))?
        .execute_batch("INSERT INTO profiles(id, name, created) VALUES(1, 'a', 0)")?;
    Ok((data, store))
}
