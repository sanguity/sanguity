//! An app over a new data folder with made-up people, and what the guard asks of the server's other parts, as a test
//! says it

use std::fs;
use std::io;
use std::net::{IpAddr, Ipv4Addr, SocketAddr};
use std::ops::ControlFlow;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex, PoisonError};
use std::time::Duration;

use actions::desk::UploadLimits;
use actions::done::JobId;
use actions::{ActionError, Denied, Desk, Given, Helper, Parts};
use http::{HeaderName, HeaderValue};
use pycompat::date::{Date, DateTime};
use pycompat::json::{Options as Json, Value, read};
use pycompat::zone::Zone;
use records::Edition;
use records::import::Scan;
use records::labs::names::LabNames;
use records::snapshot::shelf::{Explanations, Presets, Shelf, TestPages};
use records::wall::{self, Answer, Job, Look, Looked, Message, Rewritten, Unpack, WallError};
use server::app::{Admitted, App, Freeze, Frozen, Hears};
use server::fail::Fail;
use server::http::reply::{Reply, Sent};
use server::http::req::{Listener, M, Query, Req};
use server::table::guard::{Came, Incoming, Noted, Others, Sign};
use server::table::{Ids, Route};
use store::error::StoreError;
use store::gate::enter;
use store::open::{Options, Store};
use store::rows::login::{Signed, TokenHash};
use store::rows::people::{Role, memberships, profiles, users};
use store::rows::{ProfileId, UserId};
use store::schema::Version;
use store::tx::{Read, Write};
use vault::key::Keyring;
use vault::password::Pepper;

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
        _on: &mut dyn FnMut(wall::Sent) -> ControlFlow<()>,
    ) -> Result<(), WallError> {
        Err(WallError::Refused)
    }
    fn without_cycle(
        &self,
        _xml: Given,
        _tracking: bool,
        _within: Duration,
        _on: &mut dyn FnMut(wall::Sent) -> ControlFlow<()>,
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

/// An update's freeze, as a test sets it
#[derive(Default)]
pub struct Switch {
    /// The version being updated to
    pub to: Mutex<Option<String>>,
    /// No write is admitted, though the mode is not told of it
    pub shut: AtomicBool,
    /// Each admission asked for, and whether it was exempt
    pub asked: Mutex<Vec<bool>>,
    /// The writes counted now
    pub live: Mutex<Vec<&'static str>>,
}

struct Held(Arc<Switch>);

struct Counted(Arc<Switch>, &'static str);

impl Drop for Counted {
    fn drop(&mut self) {
        let mut live = locked(&self.0.live);
        if let Some(at) = live.iter().position(|what| *what == self.1) {
            live.remove(at);
        }
    }
}

impl Freeze for Held {
    fn admit(&self, what: &'static str, exempt: bool) -> Option<Admitted> {
        locked(&self.0.asked).push(exempt);
        let shut = self.0.shut.load(Ordering::SeqCst) || self.frozen().is_some();
        (exempt || !shut).then(|| {
            locked(&self.0.live).push(what);
            Admitted(Box::new(Counted(Arc::clone(&self.0), what)))
        })
    }
    fn hold(&self, _what: &'static str) -> Admitted {
        Admitted(Box::new(()))
    }
    fn busy(&self) -> Vec<&'static str> {
        locked(&self.0.live).clone()
    }
    fn frozen(&self) -> Option<Frozen> {
        locked(&self.0.to).clone().map(|to| Frozen { to })
    }
}

pub fn locked<T>(m: &Mutex<T>) -> std::sync::MutexGuard<'_, T> {
    m.lock().unwrap_or_else(PoisonError::into_inner)
}

pub const NOW: DateTime = DateTime {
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

pub type Made<T> = Result<T, Box<dyn std::error::Error>>;

/// The app, its freeze, and the made-up people: `viewer`, `editor` and `owner` of the one profile, and `stranger`,
/// who is a member of none
pub struct House {
    pub app: App,
    /// Its data folder
    pub data: PathBuf,
    pub profile: ProfileId,
    pub viewer: UserId,
    pub editor: UserId,
    pub owner: UserId,
    pub stranger: UserId,
    pub admin: UserId,
}

impl House {
    pub fn new(test: &str, freeze: Arc<Switch>) -> Made<House> {
        House::waiting(test, freeze, Options::server(0, Version::FIRST).wait)
    }

    /// With another time than the server's for a read or a write to wait for another's
    pub fn waiting(test: &str, freeze: Arc<Switch>, wait: Duration) -> Made<House> {
        let exe = std::env::current_exe()?;
        let target = exe.ancestors().nth(3).ok_or("a target folder")?;
        let data = target.join("tmp/guard").join(test);
        if data.exists() {
            fs::remove_dir_all(&data)?;
        }
        fs::create_dir_all(&data)?;
        let key = Path::new(env!("CARGO_MANIFEST_DIR")).join("../store/tests/data/recorded/key");
        let keys = Keyring::parse(&fs::read(key)?)?;
        let passed = enter(&data, None).map_err(StoreError::from)?;
        let settings = Arc::default();
        let log = Arc::default();
        let wake = Arc::default();
        let names = Arc::default();
        let ears = Arc::new(Hears {
            settings: Arc::clone(&settings),
            log: Arc::clone(&log),
            wake: Arc::clone(&wake),
            names: Arc::clone(&names),
        });
        let options = Options {
            wait,
            ..Options::server(1_794_744_000, Version::FIRST)
        };
        let store = Store::open(passed, keys, options);
        let desk = Arc::new(Desk::new(Parts {
            store: store?,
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
            ears,
            outside: Vec::new(),
            receiver: None,
            summary: None,
        }));
        let app = App {
            desk,
            settings,
            zone: Zone::utc(),
            now: Arc::new(|| NOW),
            out: Arc::default(),
            freeze: Arc::new(Held(freeze)),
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
        };
        let mut house = House {
            app,
            data,
            profile: ProfileId(0),
            viewer: UserId(0),
            editor: UserId(0),
            owner: UserId(0),
            stranger: UserId(0),
            admin: UserId(0),
        };
        house.owner = house.user("owner", false)?;
        house.editor = house.user("editor", false)?;
        house.viewer = house.user("viewer", false)?;
        house.stranger = house.user("stranger", false)?;
        house.admin = house.user("admin", true)?;
        house.profile = house.write(|w| {
            profiles::insert(
                w,
                &profiles::New {
                    name: "Made Up",
                    created: 0,
                    linked_build: 0,
                    build_mtime: None,
                    watch_file: None,
                    records_rev: 1,
                    settings_seeded: 1,
                    uid: None,
                },
            )
        })?;
        house.member(house.owner, Role::Owner)?;
        house.member(house.editor, Role::Editor)?;
        house.member(house.viewer, Role::Viewer)?;
        Ok(house)
    }

    pub fn write<T>(&self, f: impl FnOnce(&Write<'_>) -> Result<T, StoreError>) -> Made<T> {
        let store = self.app.desk.store();
        Ok(store.write(|_| Ok::<_, StoreError>(()), f)?.value)
    }

    fn user(&self, name: &str, admin: bool) -> Made<UserId> {
        self.write(|w| {
            users::insert(
                w,
                &users::New {
                    username: name,
                    pw_hash: "made-up",
                    is_admin: admin,
                    disabled: false,
                    must_change_pw: false,
                    created: 0,
                    totp_secret: None,
                    totp_pending: None,
                    totp_last_step: 0,
                    pw_short: 0,
                    webauthn_handle: None,
                    temp_pw_expires: None,
                    totp_fails: 0,
                },
            )
        })
    }

    /// Leaves a membership with a role that is none there is, as damage would. Only SQLite itself writes one
    pub fn spoil_role(&self, user: UserId) -> Made<()> {
        let script = "import sqlite3, sys\n\
            db = sqlite3.connect(sys.argv[1], timeout=10)\n\
            db.execute('PRAGMA ignore_check_constraints = 1')\n\
            db.execute(\"UPDATE memberships SET role = 'boss' WHERE user_id = ?\", (int(sys.argv[2]),))\n\
            db.commit()\n";
        let done = Command::new("python3")
            .arg("-c")
            .arg(script)
            .arg(self.data.join("sanguity.db"))
            .arg(user.0.to_string())
            .status()?;
        match done.success() {
            true => Ok(()),
            false => Err("the role wasn't spoiled".into()),
        }
    }

    pub fn member(&self, user: UserId, role: Role) -> Made<()> {
        let new = memberships::New {
            user_id: user.0,
            role,
        };
        self.write(|w| memberships::insert(w, self.profile, &new).map(|_| ()))
    }

    pub fn remove(&self, user: UserId) -> Made<()> {
        self.write(|w| memberships::delete(w, self.profile, user.0).map(|_| ()))
    }
}

/// Who a test says is signed in
#[derive(Clone, Copy)]
pub struct Who {
    pub user: UserId,
    pub session: i64,
    pub admin: bool,
    pub password_due: bool,
    pub second_step_due: bool,
    pub admin_step_due: bool,
}

impl Who {
    pub fn of(user: UserId) -> Who {
        Who {
            user,
            session: user.0,
            admin: false,
            password_due: false,
            second_step_due: false,
            admin_step_due: false,
        }
    }
}

/// The server's other parts, as a test says them
#[derive(Default)]
pub struct Rest {
    pub who: Mutex<Option<Who>>,
    pub demo: bool,
    pub sharing: String,
    /// The session has ended since it was let in
    pub ended: AtomicBool,
    /// The sessions can't be asked
    pub broken: AtomicBool,
    /// The address this server is reached at
    pub reached: Mutex<Option<SocketAddr>>,
    /// Each request the demo's count was told of: its address, and whether it is a preview
    pub counted: Mutex<Vec<(IpAddr, bool)>>,
    /// What the shape refuses
    pub shape: Mutex<Option<u16>>,
    /// The seconds the demo's count says to wait
    pub wait: Mutex<Option<u32>>,
    /// Each time a session was looked for
    pub looked: Mutex<u32>,
    pub notes: Mutex<Vec<String>>,
}

impl Rest {
    pub fn signed_in(who: Who) -> Rest {
        Rest {
            who: Mutex::new(Some(who)),
            ..Rest::default()
        }
    }

    pub fn set(&self, who: Option<Who>) {
        *locked(&self.who) = who;
    }
}

pub fn refused(status: u16, words: &str) -> Fail {
    Fail::said(status, words)
}

impl Others for Rest {
    fn demo(&self) -> bool {
        self.demo
    }
    fn sharing_address(&self) -> &str {
        &self.sharing
    }
    fn address(&self, _req: &Req) -> Option<SocketAddr> {
        *locked(&self.reached)
    }
    fn signed(&self, app: &App, _req: &Req) -> Result<Option<Sign>, Fail> {
        *locked(&self.looked) += 1;
        if self.broken.load(Ordering::SeqCst) {
            return Err(refused(503, "sessions"));
        }
        // as the server's own: an account turned off is no one's
        let off = |who: &Who| {
            let row = app.desk.store().read(|r| users::get(r, who.user));
            matches!(row, Ok(Some(row)) if row.disabled)
        };
        let who = *locked(&self.who);
        let who = who.filter(|who| !off(who));
        Ok(who.map(|who| Sign {
            signed: Signed {
                session: who.session,
                user: who.user,
                name: "Made Up".to_owned(),
                admin: who.admin,
            },
            token: TokenHash(format!("token-{}", who.session)),
            password_due: who.password_due,
            second_step_due: who.second_step_due,
            admin_step_due: who.admin_step_due,
        }))
    }
    fn holds(&self, _read: &Read<'_>, _who: &Signed) -> Result<(), ActionError> {
        if self.broken.load(Ordering::SeqCst) {
            return Err(StoreError::Busy.into());
        }
        if self.ended.load(Ordering::SeqCst) {
            return Err(Denied::SignedOut.into());
        }
        Ok(())
    }
    fn came(&self, content_type: Option<&[u8]>, body: &[u8]) -> Result<Came, Fail> {
        if content_type.is_some_and(|kind| kind != b"application/json") {
            return Ok(Came::Other);
        }
        let options = Json {
            max_depth: 128,
            keep_decimals: false,
        };
        let text = std::str::from_utf8(body).map_err(|_| refused(422, "unreadable"))?;
        let read = read(text, &options).map_err(|_| refused(422, "unreadable"))?;
        Ok(Came::Json(read.value))
    }
    fn number(&self, text: &str) -> Option<i64> {
        text.parse().ok()
    }
    fn ask(&self, _route: &Route, _ids: &Ids, _query: &Query, came: Came) -> Result<Value, Fail> {
        if let Some(status) = *locked(&self.shape) {
            return Err(refused(status, "shape"));
        }
        match came {
            Came::Nothing => Ok(Value::Null),
            Came::Json(sent) => Ok(sent),
            Came::Other => Err(refused(422, "another kind")),
        }
    }
    fn count(&self, ip: IpAddr, preview: bool) -> Option<u32> {
        locked(&self.counted).push((ip, preview));
        *locked(&self.wait)
    }
    fn note(&self, _app: &App, _req: &Req, what: Noted<'_>) {
        locked(&self.notes).push(format!("{what:?}"));
    }
}

/// A request's body held in memory, and the cap it was given
#[derive(Default)]
pub struct Bytes_ {
    pub bytes: Vec<u8>,
    pub at: usize,
    pub most: u64,
}

impl Bytes_ {
    pub fn new(bytes: &[u8]) -> Bytes_ {
        Bytes_ {
            bytes: bytes.to_vec(),
            ..Bytes_::default()
        }
    }
}

impl io::Read for Bytes_ {
    fn read(&mut self, into: &mut [u8]) -> io::Result<usize> {
        let mut left = self.bytes.get(self.at..).unwrap_or_default();
        let read = left.read(into)?;
        self.at += read;
        Ok(read)
    }
}

impl Incoming for Bytes_ {
    fn cap(&mut self, most: u64) {
        self.most = most;
    }
}

/// A request on the main port as a page of ours sends it
pub fn request(method: M, path: &str) -> Req {
    let here = IpAddr::V4(Ipv4Addr::LOCALHOST);
    let mut req = Req {
        method,
        path: path.to_owned(),
        query: Query::default(),
        headers: Default::default(),
        ip: IpAddr::V4(Ipv4Addr::new(192, 0, 2, 7)),
        peer: here,
        host: "localhost".to_owned(),
        https: false,
        listener: Listener::Main,
    };
    header(&mut req, "host", "localhost");
    header(&mut req, "x-sanguity", "1");
    req
}

pub fn header(req: &mut Req, name: &'static str, value: &str) {
    let name = HeaderName::from_static(name);
    req.headers.insert(
        name,
        HeaderValue::from_str(value).unwrap_or(HeaderValue::from_static("")),
    );
}

/// An answer's status and body as text
pub fn answered(reply: &Reply) -> (u16, String) {
    let body = match &reply.out {
        Sent::Bytes(bytes) => String::from_utf8_lossy(bytes).into_owned(),
        Sent::Nothing => String::new(),
        Sent::Reader(..) | Sent::Writes(_) => "a stream".to_owned(),
    };
    (reply.status, body)
}

pub fn words(status: u16, detail: &str) -> (u16, String) {
    (status, format!("{{\"detail\":\"{detail}\"}}"))
}
