//! Databases with very many wide statements in their schema, and a check of a backup of one, measured

use std::error::Error;
use std::path::{Path, PathBuf};
use std::process::Command;

use rusqlite::Connection;
use store::backup::Now;
use store::backup::check::check;
use store::backup::create::{What, create};
use store::backup::read::{Limits, verify};
use store::files::Folder;
use store::open::Store;
use vault::key::Keyring;

use crate::measured::measured;

pub const MB: u64 = 1 << 20;

pub fn recorded_keys() -> Result<Keyring, Box<dyn Error>> {
    let key = concat!(env!("CARGO_MANIFEST_DIR"), "/tests/data/recorded/key");
    Ok(Keyring::parse(&std::fs::read(key)?)?)
}

/// `count` tables of many columns and `UNIQUE` rules, written into the schema as rows alone, which keeps the file small
pub fn crowd(database: &Path, count: usize) -> Result<(), Box<dyn Error>> {
    let column = |at: usize| format!("c{at}");
    let all: Vec<String> = (0..59).map(column).collect();
    let all = all.join(",");
    let head = format!("({all},PRIMARY KEY({all})");
    let mut rules = String::new();
    for at in 0.. {
        let rule = format!(",UNIQUE(c{},c{})", at % 59, (at % 59 + 1 + at / 59) % 59);
        if head.len() + rules.len() + rule.len() > 3900 {
            break;
        }
        rules.push_str(&rule);
    }
    let db = Connection::open(database)?;
    db.execute_batch("CREATE TABLE IF NOT EXISTS base(v PRIMARY KEY) WITHOUT ROWID; PRAGMA writable_schema = ON; BEGIN")?;
    let mut put = db.prepare(
        "INSERT INTO sqlite_master(type, name, tbl_name, rootpage, sql) VALUES('table', ?1, ?1, \
         (SELECT rootpage FROM sqlite_master WHERE name = 'base'), ?2)",
    )?;
    for number in 0..count {
        let name = format!("t{number}");
        let sql = format!("CREATE TABLE {name}{head}{rules})WITHOUT ROWID");
        put.execute((&name, sql))?;
    }
    drop(put);
    db.execute_batch("COMMIT")?;
    Ok(())
}

/// A backup of `data`, checked in a process of its own, which has never held the schema: what is said of it, and what
/// the check added to what that process held. Where `what` has a receiver, what making the backup added counts too, as
/// it reads the receiver's database
pub fn checked(
    test: &str,
    data: &Path,
    store: &Store,
    what: &What,
) -> Result<(String, u64), Box<dyn Error>> {
    let to = data.join("backups");
    let now = Now {
        at: 1_794_744_000,
        offset: 0,
    };
    let limits = Limits::server();
    let (made, _, made_with) =
        measured(|| Ok(create(store, &to, what, now, &limits, &mut |_, _| {})?))?;
    let child = Command::new(std::env::current_exe()?)
        .args([test, "--exact", "--nocapture"])
        .env(BACKUP, to.join(&made.name))
        .env(DATA, data)
        .output()?;
    let said = String::from_utf8(child.stdout)?;
    let line = said.lines().find_map(|line| line.split_once(SAID));
    let (_, line) = line.ok_or("the check said nothing")?;
    let (added, problems) = line.split_once(' ').ok_or("no figure")?;
    let added: u64 = added.parse()?;
    let added = match what.watch {
        Some(_) => added.max(made_with),
        None => added,
    };
    Ok((problems.to_owned(), added))
}

const BACKUP: &str = "CROWDED_BACKUP";
const DATA: &str = "CROWDED_DATA";
const SAID: &str = "CHECKED ";

/// In the process [`checked`] starts, checks the backup and says what came of it. False in the test's own
pub fn as_the_check() -> Result<bool, Box<dyn Error>> {
    let (Some(backup), Some(data)) = (std::env::var_os(BACKUP), std::env::var_os(DATA)) else {
        return Ok(false);
    };
    let (backup, data) = (PathBuf::from(backup), PathBuf::from(data));
    let ring = recorded_keys()?;
    let (report, _, added) = measured(|| {
        let backup = verify(&backup, &ring, &Limits::server())?;
        Ok(check(&backup, &Folder::new(&data)))
    })?;
    println!("{SAID}{added} {:?}", report.problems);
    Ok(true)
}
