//! A profile made up of rows, and a helper that looks at pictures and nothing else, as it should or not

use std::ops::ControlFlow;
use std::sync::Arc;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::time::Duration;

use actions::done::JobId;
use actions::helper::Given;
use actions::{ActionError, By, Call, Desk, Helper};
use pycompat::date::{Date, DateTime, Offset};
use pycompat::json::Value;
use pycompat::zone::Zone;
use records::Edition;
use records::import::Scan;
use records::read::photo::Taken;
use records::wall::{self, Answer, Job, Look, Looked, Message, Rewritten, Sent, Unpack, WallError};
use store::raw::{self, Cell, Change};
use store::rows::{ProfileId, UserId, versions};
use store::tx::Read;

use crate::common::Made;
use crate::common::desk;
use crate::common::held::{self, parsed};
use crate::common::helper::Refusing;

/// What a helper gives back in place of the picture without its notes
#[derive(Clone, Copy, PartialEq, Eq)]
pub enum Gives {
    Clean,
    /// The picture as it was sent, said to be clean
    TheOriginal,
    /// Another kind than it says
    AnotherKind,
    /// A clean picture of another kind than the one sent
    AnotherPicture,
    /// The same, said to be of the kind sent
    AnotherAsSent,
    /// Clean, and longer than what was sent
    More,
    /// What a PDF is answered with
    Pages,
    /// A refusal in words of its own
    Words,
    Nothing,
}

/// Looks at pictures in this process, and at nothing else
pub struct Looking {
    pub gives: Gives,
    /// How many pictures it was given
    pub asked: AtomicUsize,
}

impl Looking {
    pub fn new(gives: Gives) -> Looking {
        Looking {
            gives,
            asked: AtomicUsize::new(0),
        }
    }
}

impl Helper for Looking {
    fn read(
        &self,
        job: &Job,
        files: &[Given],
        on: &mut dyn FnMut(Message),
    ) -> Result<Answer, WallError> {
        Refusing.read(job, files, on)
    }

    fn scan(&self, file: Given, ext: &str) -> Result<Scan, WallError> {
        Refusing.scan(file, ext)
    }

    fn unpack(
        &self,
        zip: Given,
        rules: &Unpack,
        within: Duration,
        on: &mut dyn FnMut(Sent) -> ControlFlow<()>,
    ) -> Result<(), WallError> {
        Refusing.unpack(zip, rules, within, on)
    }

    fn without_cycle(
        &self,
        xml: Given,
        tracking: bool,
        within: Duration,
        on: &mut dyn FnMut(Sent) -> ControlFlow<()>,
    ) -> Result<Rewritten, WallError> {
        Refusing.without_cycle(xml, tracking, within, on)
    }

    fn look(&self, files: &[Given], ask: Look) -> Result<Looked, WallError> {
        self.asked.fetch_add(1, Ordering::SeqCst);
        let [file] = files else {
            return Err(WallError::Refused);
        };
        let unread = |_| WallError::Refused;
        let size = usize::try_from(file.size().map_err(unread)?).map_err(|_| WallError::Refused)?;
        // a byte more is asked for than there is, and from the middle too
        let mut data = vec![0; size + 1];
        let half = size / 2;
        let (start, end) = data.split_at_mut(half);
        let found = file.read_at(0, start).map_err(unread)?
            + file.read_at(half as u64, end).map_err(unread)?;
        assert_eq!(found, size);
        data.truncate(size);
        let clean = wall::look(&data, ask)?;
        let Looked::Picture {
            data: picture,
            kind,
            removed,
        } = clean
        else {
            return Err(WallError::Refused);
        };
        let taken = |data: Vec<u8>, of: &[u8]| {
            let kind = records::read::picture::kind_of(of).unwrap_or(kind);
            let Taken { removed, .. } = Taken {
                data: Vec::new(),
                kind,
                removed: removed.clone(),
            };
            Ok(Looked::Picture {
                data,
                kind,
                removed,
            })
        };
        let png: &[u8] = b"\x89PNG\r\n\x1a\n";
        let webp: &[u8] = b"RIFF\x12\0\0\0WEBPVP8L\x05\0\0\0\x2f\0\0\0\0\0";
        match self.gives {
            Gives::Clean => taken(picture, &data),
            Gives::TheOriginal => taken(data.clone(), &data),
            Gives::AnotherKind => taken(picture, png),
            Gives::AnotherPicture => taken(webp.to_vec(), webp),
            Gives::AnotherAsSent => taken(webp.to_vec(), &data),
            Gives::More => {
                // a colour profile is kept, so nothing of it tells this from a clean picture but its length
                let mut more = picture;
                let profile = [b"\xff\xe2\x04\x00ICC_PROFILE\0".as_slice(), &[1; 1010]].concat();
                more.splice(2..2, profile);
                let more = records::read::photo::taken(&more).map_err(|_| WallError::Refused)?;
                let more = more.data;
                assert!(more.len() > size + 64);
                taken(more, &data)
            }
            Gives::Pages => Ok(Looked::Pages(1)),
            Gives::Words => Err(WallError::Said("Made-up words of a helper's".to_owned())),
            Gives::Nothing => Err(WallError::Crashed { at: String::new() }),
        }
    }

    fn stop(&self, job: JobId) -> bool {
        Refusing.stop(job)
    }
}

// ------------------------------------------------------------ a profile made up of rows

/// 2026-11-15T12:00:00Z
pub const NOON: i64 = 1_794_744_000;
pub const P: ProfileId = ProfileId(1);

/// The people of the profile: an owner, two editors, an editor whose account is disabled by some, and one who left
const PEOPLE: &str = r#"{"users": [
    {"id": 1, "username": "recorder", "pw_hash": "made-up", "created": 1794700000},
    {"id": 2, "username": "editor", "pw_hash": "made-up", "created": 1794700000},
    {"id": 3, "username": "another", "pw_hash": "made-up", "created": 1794700000},
    {"id": 4, "username": "gone", "pw_hash": "made-up", "created": 1794700000},
    {"id": 5, "username": "left", "pw_hash": "made-up", "created": 1794700000}],
    "profiles": [{"id": 1, "name": "Made up", "created": 1794700000, "records_rev": 1}],
    "memberships": [{"user_id": 1, "profile_id": 1, "role": "owner"}, {"user_id": 2, "profile_id": 1, "role": "editor"},
    {"user_id": 3, "profile_id": 1, "role": "editor"}, {"user_id": 4, "profile_id": 1, "role": "editor"}]}"#;

/// A profile, and when it is now
pub struct World {
    pub desk: Desk,
    pub at: i64,
    zone: Zone,
    pub helper: Arc<Looking>,
}

fn nothing_ended(_: &Read<'_>) -> Result<(), ActionError> {
    Ok(())
}

impl World {
    /// `rows`: the tables as a recording holds them
    pub fn new(test: &str, edition: Edition, rows: &Value) -> Made<World> {
        World::with(test, edition, rows, Gives::Clean)
    }

    pub fn with(test: &str, edition: Edition, rows: &Value, gives: Gives) -> Made<World> {
        let mut parts = desk::parts(test, edition)?;
        if edition == Edition::Phone {
            let key = std::path::Path::new(env!("CARGO_MANIFEST_DIR"));
            let key = std::fs::read(key.join("../store/tests/data/recorded/key"))?;
            let data = desk::scratch(&format!("{test}-phone"))?;
            let passed = store::gate::enter(&data, None).map_err(store::error::StoreError::from)?;
            let options = store::open::Options::phone(NOON, store::schema::Version::FIRST);
            let keys = vault::key::Keyring::parse(&key)?;
            parts.store = store::open::Store::open(passed, keys, options)?;
        }
        let helper = Arc::new(Looking::new(gives));
        parts.helper = Arc::clone(&helper) as Arc<dyn Helper>;
        let world = World {
            desk: Desk::new(parts),
            at: NOON,
            zone: Zone::utc(),
            helper,
        };
        for tables in [&parsed(PEOPLE)?, rows] {
            world.put(tables)?;
        }
        Ok(world)
    }

    /// Puts rows in beside those there
    pub fn put(&self, tables: &Value) -> Made<()> {
        let Value::Object(tables) = tables else {
            return Err("the rows".into());
        };
        let mut rows: Vec<(&str, &[Value])> = Vec::new();
        for (table, of) in tables.iter() {
            let Value::Array(of) = of else {
                return Err("a table's rows".into());
            };
            rows.push((table.as_str(), of));
        }
        self.desk.forget_all();
        held::insert(&self.desk, &rows)
    }

    /// The account of this number asks
    pub fn call(&self, user: i64) -> Made<Call<'_>> {
        let part = |n: i64| u8::try_from(n);
        let within = self.at.rem_euclid(86_400);
        let date = Date::from_ordinal(self.at.div_euclid(86_400) + 719_163);
        Ok(Call {
            by: By::Person {
                user: UserId(user),
                name: match user {
                    1 => "recorder",
                    2 => "editor",
                    3 => "another",
                    4 => "gone",
                    _ => "left",
                },
                session: None,
                ip: Some("127.0.0.1"),
            },
            still: &nothing_ended,
            now: DateTime {
                date: date.ok_or("a day")?,
                hour: part(within / 3600)?,
                minute: part(within / 60 % 60)?,
                second: part(within % 60)?,
                micro: 0,
                offset: Some(Offset(0, 0)),
            },
            zone: &self.zone,
        })
    }

    /// A table's rows as they are opened
    pub fn rows(&self, table: &str) -> Made<Vec<Value>> {
        let mut held = held::held(&self.desk)?;
        Ok(held.tables.remove(table).unwrap_or_default())
    }

    /// Everything that is stored, as it is stored, and the files there are
    pub fn all(&self) -> Made<String> {
        let files = self.files()?;
        Ok(format!("{:?} {files:?}", raw::read(self.desk.store())?))
    }

    /// A table's rows as they are stored, one that can't be opened too
    pub fn stored(&self, table: &str) -> Made<Vec<String>> {
        let all = raw::read(self.desk.store())?;
        let rows = all.into_iter().find(|(name, _)| name == table);
        let (_, rows) = rows.ok_or("the table")?;
        Ok(rows.iter().map(|row| format!("{row:?}")).collect())
    }

    /// The files of the profile's journal
    pub fn files(&self) -> Made<Vec<std::path::PathBuf>> {
        let folder = self.desk.store().folder().profile(P.0).join("journal");
        let mut files = Vec::new();
        if folder.exists() {
            for file in std::fs::read_dir(folder)? {
                files.push(file?.path());
            }
        }
        files.sort();
        Ok(files)
    }

    /// Changes one column of a row, past everything that checks it
    pub fn set(&self, table: &str, column: &str, id: i64, to: Cell) -> Made<()> {
        let update = Change::Update {
            table: table.to_owned(),
            key: vec![("id".to_owned(), Cell::Int(id))],
            cells: vec![(column.to_owned(), to)],
        };
        self.desk.forget_all();
        Ok(raw::change(self.desk.store(), &[update])?)
    }

    /// Puts what can't be read in the place of one column of a row
    pub fn damage(&self, table: &str, column: &str, id: i64) -> Made<()> {
        self.set(table, column, id, Cell::Text("damaged".to_owned()))
    }

    /// The version of a row of a table whose rows have one
    pub fn version(&self, table: &str, id: i64) -> Made<Option<String>> {
        let read = |r: &Read<'_>| versions::of_row(r, P, table, id);
        let found = self.desk.store().read(read)?;
        Ok(found.of(table, id).map(str::to_owned))
    }
}
