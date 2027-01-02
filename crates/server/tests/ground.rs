//! The server's parts put together as the start puts them, and what a route does with them

use std::fs;
use std::net::{IpAddr, Ipv4Addr};
use std::ops::ControlFlow;
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::Duration;

use actions::desk::UploadLimits;
use actions::done::{JobId, UploadId};
use actions::{ActionError, By, Denied, Desk, Given, Helper, Parts};
use net::{Policy, Purpose};
use pycompat::date::{Date, DateTime};
use pycompat::json::Value;
use pycompat::zone::Zone;
use records::Edition;
use records::import::Scan;
use records::labs::names::LabNames;
use records::snapshot::shelf::{Explanations, Presets, Shelf, TestPages};
use records::wall::{Answer, Job, Look, Looked, Message, Rewritten, Sent, Unpack, WallError};
use server::app::{Admitted, App, Freeze, Frozen, Hears};
use server::fail::Fail;
use server::http::conn::BodyReader;
use server::http::reply::Writing;
use server::http::req::{Listener, M, Query, Req};
use server::outside::Rules;
use server::table::{Ask, Ids};
use store::gate::enter;
use store::open::{Options, Store};
use store::rows::login::Signed;
use store::rows::{ProfileId, UserId};
use store::schema::Version;
use store::tx::Read as Reading;
use vault::key::Keyring;
use vault::password::Pepper;

type Made<T> = Result<T, Box<dyn std::error::Error>>;

struct Reads;

impl Helper for Reads {
    fn read(
        &self,
        _job: &Job,
        _files: &[Given],
        _on: &mut dyn FnMut(Message),
    ) -> Result<Answer, WallError> {
        Err(WallError::Refused)
    }
    fn scan(&self, _file: Given, _ext: &str) -> Result<Scan, WallError> {
        Err(WallError::Refused)
    }
    fn unpack(
        &self,
        _zip: Given,
        _rules: &Unpack,
        _within: Duration,
        _on: &mut dyn FnMut(Sent) -> ControlFlow<()>,
    ) -> Result<(), WallError> {
        Err(WallError::Refused)
    }
    fn without_cycle(
        &self,
        _xml: Given,
        _tracking: bool,
        _within: Duration,
        _on: &mut dyn FnMut(Sent) -> ControlFlow<()>,
    ) -> Result<Rewritten, WallError> {
        Err(WallError::Refused)
    }
    fn look(&self, _files: &[Given], _ask: Look) -> Result<Looked, WallError> {
        Err(WallError::Refused)
    }
    fn stop(&self, _job: JobId) -> bool {
        false
    }
}

struct Open;

impl Freeze for Open {
    fn admit(&self, _what: &'static str, _exempt: bool) -> Option<Admitted> {
        Some(Admitted(Box::new(())))
    }
    fn hold(&self, _what: &'static str) -> Admitted {
        Admitted(Box::new(()))
    }
    fn busy(&self) -> Vec<&'static str> {
        Vec::new()
    }
    fn frozen(&self) -> Option<Frozen> {
        None
    }
}

fn scratch(test: &str) -> Made<PathBuf> {
    let exe = std::env::current_exe()?;
    let target = exe.ancestors().nth(3).ok_or("a target folder")?;
    let folder = target.join("tmp/server").join(test);
    if folder.exists() {
        fs::remove_dir_all(&folder)?;
    }
    fs::create_dir_all(&folder)?;
    Ok(folder)
}

const NOW: DateTime = DateTime {
    date: Date {
        year: 2026,
        month: 11,
        day: 15,
    },
    hour: 12,
    minute: 0,
    second: 0,
    micro: 0,
    offset: None,
};

/// An app over a new data folder, made in the order the start makes one
fn app(test: &str) -> Made<App> {
    let data = scratch(test)?;
    let key = Path::new(env!("CARGO_MANIFEST_DIR")).join("../store/tests/data/recorded/key");
    let keys = Keyring::parse(&fs::read(key)?)?;
    let passed = enter(&data, None).map_err(store::error::StoreError::from)?;
    let settings = Arc::default();
    let log = Arc::default();
    let wake = Arc::default();
    let names = Arc::default();
    let hears = Arc::new(Hears {
        settings: Arc::clone(&settings),
        log: Arc::clone(&log),
        wake: Arc::clone(&wake),
        names: Arc::clone(&names),
    });
    let desk = Arc::new(Desk::new(Parts {
        store: Store::open(passed, keys, Options::server(1_794_744_000, Version::FIRST))?,
        pepper: Pepper::from_bytes([7; 32]),
        shelf: Shelf {
            labs: LabNames::built_in(),
            test_pages: TestPages(Value::Null),
            explanations: Explanations(Value::Null),
            presets: Presets(Value::Null),
            growth: None,
        },
        edition: Edition::Server,
        demo: false,
        limits: UploadLimits::of(Edition::Server),
        helper: Arc::new(Reads),
        ears: hears,
        outside: Vec::new(),
        receiver: None,
        receiver_own: None,
        summary: None,
    }));
    let _rules: Arc<dyn Policy> = Arc::new(Rules {
        desk: Arc::clone(&desk),
        settings: Arc::clone(&settings),
        log: Arc::clone(&log),
    });
    Ok(App {
        desk,
        settings,
        zone: Zone::utc(),
        now: Arc::new(|| NOW),
        out: Arc::default(),
        freeze: Arc::new(Open),
        signin: Default::default(),
        log,
        wake,
        once: Default::default(),
        names,
        demo: Default::default(),
        sharing: Default::default(),
        links: Default::default(),
        feeds: Default::default(),
        offsite: Default::default(),
        updates: Default::default(),
        notify: Default::default(),
        reading: Default::default(),
        diagnostic: Default::default(),
        outside: Default::default(),
        backups: Default::default(),
        builds: Default::default(),
        receiver_file: Default::default(),
        areas: Default::default(),
    })
}

fn request() -> Req {
    let here = IpAddr::V4(Ipv4Addr::LOCALHOST);
    Req {
        method: M::Put,
        path: "/api/profiles/1/uploads/1/files".to_owned(),
        query: Query::default(),
        headers: Default::default(),
        ip: IpAddr::V4(Ipv4Addr::new(192, 0, 2, 7)),
        peer: here,
        host: "localhost:8000".to_owned(),
        https: false,
        listener: Listener::Main,
    }
}

/// What `still` says of the call's request, asked in the store as an action asks it
fn still(app: &App, ask: &Ask<'_>) -> Made<Result<(), String>> {
    let call = ask.call(app);
    let said = app.desk.store().read(|r| {
        Ok::<_, store::error::StoreError>((call.still)(r).map_err(|error| format!("{error:?}")))
    })?;
    Ok(said)
}

/// As a route takes an upload: the file held while the action is asked with the call
fn upload(app: &App, ask: &mut Ask<'_>, p: ProfileId, up: UploadId) -> Result<(), Fail> {
    let file = ask.file().ok_or_else(Fail::later)?;
    let call = ask.call(app);
    actions::uploads::add(&app.desk, &call, p, up, "a.pdf", file)?;
    Ok(())
}

#[test]
fn a_route_can_hold_the_file_and_ask_an_action() {
    let app = app("upload").unwrap();
    let req = request();
    let mut body: &[u8] = b"%PDF-1.4\n";
    let mut ask = Ask::new(&req, Ids::default(), Some(&mut body));
    // the action is not written yet: what matters is that this is how it is asked
    assert!(upload(&app, &mut ask, ProfileId(1), UploadId(1)).is_err());
    assert!(ask.file().is_none(), "the file is given once");

    let mut body: &[u8] = b"held";
    let mut ask = Ask::new(&req, Ids::default(), Some(&mut body));
    let file = ask.file().unwrap();
    let call = ask.call(&app);
    let mut read = String::new();
    file.read_to_string(&mut read).unwrap();
    assert_eq!((read.as_str(), call.now), ("held", NOW));
}

#[test]
fn a_call_lets_no_one_write_who_is_not_signed_in() {
    let app = app("call").unwrap();
    let req = request();
    let signed_out = Err(format!("{:?}", ActionError::Denied(Denied::SignedOut)));

    let mut ask = Ask::new(&req, Ids::default(), None);
    assert!(matches!(
        ask.call(&app).by,
        By::Removed {
            ip: Some("192.0.2.7")
        }
    ));
    assert_eq!(still(&app, &ask).unwrap(), signed_out);
    // nor does a session that is said to hold, where no one is signed in
    let holds = |_: &Reading<'_>| Ok(());
    ask.still = Some(&holds);
    assert_eq!(still(&app, &ask).unwrap(), signed_out);
    ask.still = None;

    ask.who = Some(Signed {
        session: 4,
        user: UserId(2),
        name: "Made Up".to_owned(),
        admin: false,
    });
    match ask.call(&app).by {
        By::Person {
            user,
            name,
            session,
            ip,
        } => assert_eq!(
            (user, name, session, ip),
            (UserId(2), "Made Up", Some(4), Some("192.0.2.7"))
        ),
        _ => panic!("not a person"),
    }
    // signed in, and nothing says whether the session still holds
    assert_eq!(still(&app, &ask).unwrap(), signed_out);

    ask.still = Some(&holds);
    assert_eq!(still(&app, &ask).unwrap(), Ok(()));
}

#[test]
fn what_a_thread_and_a_streamed_answer_need_can_be_taken_along() {
    fn shared<T: Send + Sync + 'static>() {}
    shared::<App>();

    let app = app("stream").unwrap();
    let (desk, settings, log) = (
        Arc::clone(&app.desk),
        Arc::clone(&app.settings),
        Arc::clone(&app.log),
    );
    let writes: Writing = Box::new(move |out| {
        let _held = (&desk, &settings, &log);
        out.write_all(b"made")
    });
    drop(app);
    let mut out = Vec::new();
    writes(&mut out).unwrap();
    assert_eq!(out, b"made");
}

#[test]
fn nothing_is_contacted_until_the_settings_are_read() {
    let app = app("rules").unwrap();
    let rules = Rules {
        desk: app.desk,
        settings: app.settings,
        log: app.log,
    };
    assert!(rules.refuse(Purpose::Updates, "api.example").is_some());
    let address = IpAddr::V4(Ipv4Addr::new(192, 0, 2, 1));
    assert!(rules.refuse_address(address).is_some());
    assert!(rules.proxy().is_none());
}

#[test]
fn a_body_is_held_to_a_cap_once_one_is_set() {
    let mut body = BodyReader::default();
    assert_eq!((body.most(), body.ended()), (0, None));
    body.cap(1024);
    assert_eq!(body.most(), 1024);
}
