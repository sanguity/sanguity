//! The store on a large data folder, timed and its memory read, for `tools/store_bench.py`. Each step is a process of
//! its own, as `tools/recorder/measure.py` runs the Python server's. Made-up data only; never shipped. Prints one JSON
//! object: the step's `seconds`, the resident memory the process held as it began (`baseline_mb`) and its peak from
//! then on (`mb`), a `count` to hold it against, and the seconds of its `parts`.
//!
//!   big open DIR             the gate, the store, and the profiles listed
//!   big read DIR             every record of every profile read and its sealed values opened
//!   big save DIR INTO        the imported records of DIR saved into a new install in INTO
//!   big backup DIR TO        a backup of DIR, made into TO
//!   big check DIR ARCHIVE    the backup read through and checked
//!   big restore DIR ARCHIVE  the backup restored into DIR, over the data there where it has a database
//!   big rest DIR             what the process holds once the store is open
//!
//! The key file is `SANGUITY_KEY_FILE`. DIR's records are of one install; the steps that time the store open it first,
//! outside the clock.

use std::env;
use std::error::Error;
use std::fs;
use std::io::{self, Write as _};
use std::path::Path;
use std::process::ExitCode;
use std::time::Instant;

use rusqlite::Connection;
use store::backup::Now;
use store::backup::check::check;
use store::backup::create::{What, create};
use store::backup::read::{Limits, verify};
use store::error::StoreError;
use store::files::Folder;
use store::gate;
use store::lock;
use store::open::{Options, Store};
use store::restore::swap::{How, prepare};
use store::rows::entries::{
    VisitPrepItem, claim_appeals, cost_bills, cost_plans, doc_catalog, doc_links, doc_rules,
    doc_tags, family_entries, followups, insurance_plans, journal, med_doses, med_entries,
    med_reminders, med_supply, records_requests, visit_preps,
};
use store::rows::people::profiles;
use store::rows::records::{documents, events, imports, results, series};
use store::rows::{ProfileId, UserId};
use store::schema::Version;
use store::sealed::{Body, Kept, Sealed};
use store::tx::Read;
use vault::key::Keyring;

type Made<T> = Result<T, Box<dyn Error>>;

/// What a step gives back
struct Said {
    seconds: Option<f64>,
    mb: f64,
    baseline_mb: Option<f64>,
    count: u64,
    parts: Vec<(&'static str, f64)>,
}

fn main() -> ExitCode {
    let args: Vec<String> = env::args().skip(1).collect();
    let said = run(&args).and_then(|said| {
        let number = |of: Option<f64>| of.map_or("null".to_owned(), |of| format!("{of:.6}"));
        let parts: Vec<String> = said
            .parts
            .iter()
            .map(|(name, seconds)| format!("\"{name}\": {seconds:.6}"))
            .collect();
        Ok(writeln!(
            io::stdout(),
            "{{\"seconds\": {}, \"mb\": {:.3}, \"baseline_mb\": {}, \"count\": {}, \"parts\": {{{}}}}}",
            number(said.seconds),
            said.mb,
            number(said.baseline_mb),
            said.count,
            parts.join(", ")
        )?)
    });
    match said {
        Ok(()) => ExitCode::SUCCESS,
        Err(error) => {
            // nothing is left to do where this fails too
            writeln!(io::stderr(), "{error:?}").ok(); // weakened: the exit code says it failed
            ExitCode::FAILURE
        }
    }
}

/// A line of `/proc/self/status`, in MB
fn figure(name: &str) -> Made<f64> {
    let status = fs::read_to_string("/proc/self/status")?;
    let line = status.lines().find_map(|line| line.strip_prefix(name));
    let number = line.and_then(|line| line.split_ascii_whitespace().next());
    Ok(number.ok_or("no such figure")?.parse::<f64>()? / 1024.0)
}

/// The clock and the memory of one step, and of its parts
struct Clock {
    baseline: f64,
    began: Instant,
    last: Instant,
    parts: Vec<(&'static str, f64)>,
}

impl Clock {
    /// The peak is counted from here (Linux's `clear_refs`)
    fn start() -> Made<Self> {
        fs::write("/proc/self/clear_refs", "5")?;
        let baseline = figure("VmRSS:")?;
        let began = Instant::now();
        Ok(Self {
            baseline,
            began,
            last: began,
            parts: Vec::new(),
        })
    }

    fn part(&mut self, name: &'static str) {
        self.parts.push((name, self.last.elapsed().as_secs_f64()));
        self.last = Instant::now();
    }

    fn stop(self, count: u64) -> Made<Said> {
        let seconds = self.began.elapsed().as_secs_f64();
        Ok(Said {
            seconds: Some(seconds),
            mb: figure("VmHWM:")?,
            baseline_mb: Some(self.baseline),
            count,
            parts: self.parts,
        })
    }
}

fn keys() -> Made<Keyring> {
    let path = env::var_os("SANGUITY_KEY_FILE").ok_or("no key file is named")?;
    Ok(Keyring::parse(&fs::read(path)?)?)
}

fn open(dir: &Path) -> Made<Store> {
    let ring = keys()?;
    let passed = gate::enter(dir, Some(&ring)).map_err(StoreError::from)?;
    Ok(Store::open(
        passed,
        ring,
        Options::server(0, Version::FIRST),
    )?)
}

fn owners(read: &Read<'_>) -> Result<Vec<ProfileId>, StoreError> {
    profiles::all(read)?
        .map(|row| row.map(|row| ProfileId(row.id)))
        .collect()
}

fn run(args: &[String]) -> Made<Said> {
    let words: Vec<&str> = args.iter().map(String::as_str).collect();
    let [step, dir, rest @ ..] = words.as_slice() else {
        return Err("usage: big STEP DIR".into());
    };
    let dir = Path::new(dir);
    match (*step, rest) {
        ("open", []) => {
            let mut clock = Clock::start()?;
            let store = open(dir)?;
            clock.part("gate and open");
            let found = store.read(owners)?;
            clock.part("first read");
            clock.stop(found.len() as u64)
        }
        ("read", []) => {
            let store = open(dir)?;
            let clock = Clock::start()?;
            let opened = store.read(|read| {
                let mut opened = 0;
                for profile in owners(read)? {
                    opened += read_all(read, profile)?;
                }
                Ok::<_, StoreError>(opened)
            })?;
            clock.stop(opened)
        }
        ("save", [into]) => save(dir, Path::new(into)),
        ("backup", [to]) => {
            let store = open(dir)?;
            let clock = Clock::start()?;
            let now = Now {
                at: 1_794_744_000,
                offset: 0,
            };
            let made = create(
                &store,
                store.folder(),
                Path::new(to),
                &What::default(),
                now,
                &Limits::server(),
                &mut |_, _| {},
            )?;
            clock.stop(made.bytes)
        }
        ("check", [archive]) => {
            let ring = keys()?;
            let mut clock = Clock::start()?;
            let backup = verify(Path::new(archive), &ring, &Limits::server())?;
            clock.part("verify");
            let report = check(&backup, &Folder::new(dir));
            clock.part("unpack and check");
            if !report.ok {
                return Err(format!("{report:?}").into());
            }
            clock.stop(report.files)
        }
        ("restore", [archive]) => {
            let ring = keys()?;
            let mut clock = Clock::start()?;
            let lock = lock::take(dir).map_err(StoreError::from)?;
            let backup = verify(Path::new(archive), &ring, &Limits::server())?;
            let files = backup.files();
            clock.part("verify");
            let now = Now {
                at: 1_794_744_000,
                offset: 0,
            };
            let ready = prepare(&lock, &Folder::new(dir), None, backup, How::KeepAccess, now)?;
            clock.part("prepare");
            let swapped = ready.swap()?;
            clock.part("swap");
            swapped.finish(|_, _| Ok(()))?;
            clock.part("finish");
            clock.stop(files)
        }
        ("rest", []) => {
            let store = open(dir)?;
            let found = store.read(owners)?;
            Ok(Said {
                seconds: None,
                mb: figure("VmRSS:")?,
                baseline_mb: None,
                count: found.len() as u64,
                parts: Vec::new(),
            })
        }
        _ => Err("usage: big STEP DIR".into()),
    }
}

/// One where the value opens; a value that doesn't stops the step
fn opened<T: Body>(read: &Read<'_>, sealed: &Sealed<T>) -> Result<u64, StoreError> {
    read.open(sealed).map_err(|_| StoreError::Constraint)?;
    Ok(1)
}

/// Every record of a profile read and opened: how many sealed values there were
fn read_all(read: &Read<'_>, profile: ProfileId) -> Result<u64, StoreError> {
    let mut count = 0;
    for row in imports::of_profile(read, profile)? {
        let row = row?;
        for sealed in [&row.meta, &row.note].into_iter().flatten() {
            count += opened(read, sealed)?;
        }
        if let Some(name) = &row.name {
            count += opened(read, name)?;
        }
    }
    for row in events::of_profile(read, profile)? {
        let row = row?;
        count += opened(read, &row.body)?;
        for sealed in [&row.detail, &row.cost].into_iter().flatten() {
            count += opened(read, sealed)?;
        }
    }
    for row in series::of_profile(read, profile)? {
        count += opened(read, &row?.body)?;
    }
    for row in results::of_profile(read, profile)? {
        count += opened(read, &row?.body)?;
    }
    for row in documents::of_profile(read, profile)? {
        count += opened(read, &row?.path)?;
    }
    // what people wrote themselves
    macro_rules! bodies {
        ($($table:ident),+) => {
            $(
                for row in $table::of_profile(read, profile)? {
                    count += opened(read, &row?.body)?;
                }
            )+
        };
    }
    bodies!(
        journal,
        med_entries,
        med_doses,
        med_supply,
        family_entries,
        followups,
        cost_plans,
        cost_bills,
        claim_appeals,
        visit_preps,
        doc_links,
        doc_rules
    );
    for row in med_reminders::of_profile(read, profile)? {
        count += opened(read, &row?.entry.body)?;
    }
    for row in insurance_plans::of_profile(read, profile)? {
        count += opened(read, &row?.entry.body)?;
    }
    for row in records_requests::of_profile(read, profile)? {
        count += opened(read, &row?.entry.body)?;
    }
    for row in doc_catalog::of_profile(read, profile)? {
        let row = row?;
        count += opened(read, &row.key)? + opened(read, &row.body)?;
    }
    for row in doc_tags::of_profile(read, profile)? {
        count += opened(read, &row?.name)?;
    }
    for row in VisitPrepItem::visible_to(UserId(1)).of_profile(read, profile)? {
        count += opened(read, &row?.entry.body)?;
    }
    Ok(count)
}

/// An import's row, with its meta, note and name
type Brought = (imports::Row, Option<Kept>, Option<Kept>, Option<String>);

/// The rows an import brought, opened
struct Import {
    imports: Vec<Brought>,
    series: Vec<(series::Row, Kept)>,
    events: Vec<(events::Row, Kept, Option<Kept>, Option<Kept>)>,
    results: Vec<(results::Row, Kept)>,
    documents: Vec<(documents::Row, String)>,
}

fn value<T: Body>(read: &Read<'_>, sealed: &Sealed<T>) -> Result<T, StoreError> {
    read.open(sealed).map_err(|_| StoreError::Constraint)
}

fn some<T: Body>(read: &Read<'_>, sealed: Option<&Sealed<T>>) -> Result<Option<T>, StoreError> {
    sealed.map(|sealed| value(read, sealed)).transpose()
}

fn taken(read: &Read<'_>, profile: ProfileId) -> Result<Import, StoreError> {
    let mut import = Import {
        imports: Vec::new(),
        series: Vec::new(),
        events: Vec::new(),
        results: Vec::new(),
        documents: Vec::new(),
    };
    for row in imports::of_profile(read, profile)? {
        let row = row?;
        let meta = some(read, row.meta.as_ref())?;
        let note = some(read, row.note.as_ref())?;
        let name = some(read, row.name.as_ref())?;
        import.imports.push((row, meta, note, name));
    }
    for row in series::of_profile(read, profile)? {
        let row = row?;
        let body = value(read, &row.body)?;
        import.series.push((row, body));
    }
    for row in events::of_profile(read, profile)? {
        let row = row?;
        let body = value(read, &row.body)?;
        let detail = some(read, row.detail.as_ref())?;
        let cost = some(read, row.cost.as_ref())?;
        import.events.push((row, body, detail, cost));
    }
    for row in results::of_profile(read, profile)? {
        let row = row?;
        let body = value(read, &row.body)?;
        import.results.push((row, body));
    }
    for row in documents::of_profile(read, profile)? {
        let row = row?;
        let path = value(read, &row.path)?;
        import.documents.push((row, path));
    }
    Ok(import)
}

/// What `dir`'s import brought, saved into a new install in the empty folder `into`, in one write
fn save(dir: &Path, into: &Path) -> Made<Said> {
    let profile = ProfileId(1);
    let import = {
        let from = open(dir)?;
        from.read(|read| taken(read, profile))?
    };
    let to = open(into)?;
    Connection::open(into.join("sanguity.db"))?
        .execute_batch("INSERT INTO profiles(id, name, created) VALUES(1, 'Fictional', 0)")?;
    let clock = Clock::start()?;
    to.write(
        |_| Ok::<_, StoreError>(()),
        |write| {
            for (row, meta, note, name) in &import.imports {
                imports::insert(
                    write,
                    profile,
                    &imports::New {
                        id: Some(row.id),
                        at: row.at,
                        origin: &row.origin,
                        format: &row.format,
                        meta: meta.as_ref(),
                        synced: row.synced,
                        connection_id: row.connection_id,
                        note: note.as_ref(),
                        name: name.as_ref(),
                        created_by: row.created_by,
                    },
                )?;
            }
            for (row, body) in &import.series {
                series::insert(
                    write,
                    profile,
                    &series::New {
                        id: Some(row.id),
                        import_id: row.import_id,
                        body,
                        key_hash: row.key_hash.as_deref(),
                    },
                )?;
            }
            for (row, body, detail, cost) in &import.events {
                events::insert(
                    write,
                    profile,
                    &events::New {
                        id: Some(row.id),
                        import_id: row.import_id,
                        body,
                        detail: detail.as_ref(),
                        cost: cost.as_ref(),
                        cost_seq: row.cost_seq,
                        key_hash: row.key_hash.as_deref(),
                    },
                )?;
            }
            for (row, body) in &import.results {
                results::insert(
                    write,
                    profile,
                    &results::New {
                        id: Some(row.id),
                        import_id: row.import_id,
                        series_id: row.series_id,
                        body,
                    },
                )?;
            }
            for (row, path) in &import.documents {
                documents::insert(
                    write,
                    profile,
                    &documents::New {
                        id: &row.id,
                        path,
                        ext: &row.ext,
                        import_id: row.import_id,
                        sha: row.sha.as_deref(),
                        rules_run: row.rules_run,
                    },
                )?;
            }
            Ok::<_, StoreError>(())
        },
    )?;
    let saved = import.imports.len()
        + import.series.len()
        + import.events.len()
        + import.results.len()
        + import.documents.len();
    clock.stop(saved as u64)
}
