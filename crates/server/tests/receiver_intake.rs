//! The phone receiver's door: who an upload is from, what is refused and with which words, and what is handed on to
//! be kept. Requests go over a connection in memory; keeping is a stand-in's

#![cfg(target_os = "linux")]

use std::fs;
use std::future::Future;
use std::io;
use std::net::IpAddr;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::mpsc::{self, RecvTimeoutError};
use std::sync::{Arc, Condvar, Mutex, PoisonError};
use std::time::Duration;

use aws_lc_rs::hmac;
use server::http::conn::{self, Door};
use server::http::listen::{Front, Limits, Pool};
use server::http::req::Listener;
use server::receiver::{
    Keeps, Kept, KeyFiles, Keys, Parts, Places, Sent, Shared, Unread, Waiting, limits,
};
use store::files::Folder;
use store::watchdb::tables::Slot;
use tokio::io::{AsyncReadExt, AsyncWriteExt, DuplexStream};
use tokio::runtime::Runtime;
use tokio::sync::watch;
use tokio::task::JoinHandle;
use tokio::time::Instant;
use vault::key::Keyring;

const ONE: &str = "made-up-secret-of-the-first-profile";
const TWO: &str = "made-up-secret-of-the-second";
const OLD: &str = "made-up-secret-from-before";
const HERE: &str = "192.0.2.10";
const STEPS: &str = r#"{"source":"health_connect","steps":[]}"#;
const MUCH: u64 = 1 << 40;

/// `unwrap`, for a helper that is no test itself
trait Sure<T> {
    fn sure(self) -> T;
}

impl<T, E: std::fmt::Debug> Sure<T> for Result<T, E> {
    fn sure(self) -> T {
        match self {
            Ok(value) => value,
            Err(error) => {
                eprintln!("the test can't go on: {error:?}");
                std::panic::resume_unwind(Box::new(()))
            }
        }
    }
}

impl<T> Sure<T> for Option<T> {
    fn sure(self) -> T {
        self.ok_or("nothing there").sure()
    }
}

fn locked<T>(lock: &Mutex<T>) -> std::sync::MutexGuard<'_, T> {
    lock.lock().unwrap_or_else(PoisonError::into_inner)
}

/// What the stand-in was handed, and what became of it
#[derive(Default)]
struct Stand {
    kept: Mutex<Vec<(String, Vec<u8>, Sent)>>,
    folded: AtomicU64,
    taken_back: AtomicU64,
    /// Let go with neither done
    dropped: AtomicU64,
    fails: Mutex<bool>,
    /// The same upload is being kept and isn't settled
    unsettled: Mutex<bool>,
    /// Done as an upload is being kept
    meanwhile: Mutex<Option<Box<dyn Fn() + Send>>>,
    /// While shut, keeping waits
    shut: Mutex<bool>,
    opened: Condvar,
}

/// What was kept, and whether one of the two was done with it
struct Pending(Arc<Stand>, bool);

impl Waiting for Pending {
    fn fold_in(mut self: Box<Self>) {
        self.1 = true;
        self.0.folded.fetch_add(1, Ordering::SeqCst);
    }

    fn take_back(mut self: Box<Self>) {
        self.1 = true;
        self.0.taken_back.fetch_add(1, Ordering::SeqCst);
        locked(&self.0.kept).pop();
    }
}

impl Drop for Pending {
    fn drop(&mut self) {
        if !self.1 {
            self.0.dropped.fetch_add(1, Ordering::SeqCst);
            locked(&self.0.kept).pop();
        }
    }
}

struct Keeper(Arc<Stand>);

impl Keeps for Keeper {
    fn keep(&self, slot: &Slot, body: &[u8], sent: Sent) -> Kept {
        let stand = &self.0;
        let mut shut = locked(&stand.shut);
        while *shut {
            let waited = stand.opened.wait_timeout(shut, Duration::from_secs(30));
            let (again, out) = waited.unwrap_or_else(PoisonError::into_inner);
            shut = again;
            if out.timed_out() {
                break;
            }
        }
        drop(shut);
        if *locked(&stand.fails) {
            return Kept::Failed;
        }
        if *locked(&stand.unsettled) {
            return Kept::Busy;
        }
        let mut kept = locked(&stand.kept);
        if kept.iter().any(|(s, b, _)| *s == slot.0 && b == body) {
            return Kept::Had;
        }
        kept.push((slot.0.clone(), body.to_vec(), sent));
        drop(kept);
        if let Some(meanwhile) = locked(&stand.meanwhile).as_ref() {
            meanwhile();
        }
        Kept::New(Box::new(Pending(stand.clone(), false)))
    }
}

/// A receiver over a folder of its own
struct House {
    folder: PathBuf,
    ring: Arc<Keyring>,
    stand: Arc<Stand>,
    shared: Arc<Shared>,
    door: Arc<Door>,
    now: Arc<AtomicU64>,
    /// The bytes free; `u64::MAX`: they can't be asked
    free: Arc<AtomicU64>,
    /// A line about the secrets file ends the call that says it in a panic
    loud: Arc<AtomicBool>,
    said: Arc<Mutex<Vec<String>>>,
}

fn ring() -> Arc<Keyring> {
    Arc::new(Keyring::parse(b"bWFkZS11cC1rZXktb2YtdGhpcnR5LXR3by1ieXRlcyE=\n").sure())
}

/// The secrets file as the app writes one: two profiles, the single secret from before still taken
fn document(cycle: &str) -> String {
    format!(
        r#"{{"version":1,"legacy":true,"profiles":[{{"profile":1,"slot":"1","secret":"{ONE}"}},
        {{"profile":2,"slot":"2","secret":"{TWO}"}}],"cycle":{cycle},"slots":["1","2"]}}"#
    )
}

impl House {
    /// Over a folder that has no secrets file yet
    fn bare(test: &str) -> House {
        let folder = PathBuf::from(env!("CARGO_TARGET_TMPDIR"))
            .join("receiver")
            .join(test);
        if folder.exists() {
            fs::remove_dir_all(&folder).sure();
        }
        fs::create_dir_all(folder.join("keys")).sure();
        let stand = Arc::new(Stand::default());
        let now = Arc::new(AtomicU64::new(1000));
        let free = Arc::new(AtomicU64::new(MUCH));
        let said = Arc::new(Mutex::new(Vec::new()));
        let (clock, room, lines) = (now.clone(), free.clone(), said.clone());
        let loud = Arc::new(AtomicBool::new(false));
        let shouts = loud.clone();
        let shared = Arc::new(Shared::new(Parts {
            folder: Folder::new(&folder),
            files: KeyFiles {
                secrets: None,
                shared: folder.join("shared_secret"),
            },
            ring: ring(),
            keeps: Arc::new(Keeper(stand.clone())),
            places: Places::default(),
            now: Box::new(move || clock.load(Ordering::SeqCst) as f64),
            free: Box::new(move || match room.load(Ordering::SeqCst) {
                u64::MAX => Err(io::ErrorKind::Other.into()),
                free => Ok(free),
            }),
            say: Box::new(move |line| {
                locked(&lines).push(line.to_owned());
                if shouts.load(Ordering::SeqCst) && line.contains("secrets file") {
                    std::panic::resume_unwind(Box::new("a log that fails"));
                }
            }),
        }));
        let limits = limits();
        let door = Arc::new(Door::new(
            Listener::Receiver,
            None,
            Arc::new(Front::default()),
            shared.clone(),
            limits.clone(),
            &Pool::new(&limits),
        ));
        House {
            folder,
            ring: ring(),
            stand,
            shared,
            door,
            now,
            free,
            loud,
            said,
        }
    }

    fn new(test: &str) -> House {
        let house = House::bare(test);
        house.secrets(&document("[]"));
        house
    }

    fn file(&self) -> PathBuf {
        self.folder.join("keys/receiver-secrets.json")
    }

    fn secrets(&self, document: &str) {
        vault::stream::write_file(&self.file(), &self.ring, document.as_bytes()).sure();
    }

    fn old_secret(&self, text: &str) {
        fs::write(self.folder.join("shared_secret"), text).sure();
    }

    fn kept(&self) -> Vec<(String, Vec<u8>, Sent)> {
        locked(&self.stand.kept).clone()
    }

    fn said(&self) -> Vec<String> {
        locked(&self.said).clone()
    }

    fn open(&self, from: &str) -> (DuplexStream, JoinHandle<()>) {
        let (client, server) = tokio::io::duplex(1 << 26);
        let door = self.door.clone();
        let peer: IpAddr = from.parse().sure();
        let task = tokio::spawn(async move {
            let (_keep, stop) = watch::channel(false);
            conn::serve(server, peer, door, stop).await;
        });
        (client, task)
    }

    async fn ask_from(&self, from: &str, request: &[u8]) -> Answered {
        let (mut client, _) = self.open(from);
        say(&mut client, request).await;
        heard(&mut client).await
    }

    async fn ask(&self, request: &[u8]) -> Answered {
        self.ask_from(HERE, request).await
    }

    async fn signed(&self, secret: &str, body: &[u8]) -> Answered {
        self.ask(&signed(secret, body)).await
    }

    async fn bearer(&self, secret: &str, body: &[u8]) -> Answered {
        self.ask(&bearer(secret, body)).await
    }

    /// Waits until so many uploads are being read
    async fn reading(&self, unchecked: usize, checked: usize) {
        while self.shared.being_read() != (unchecked, checked) {
            tokio::task::yield_now().await;
        }
    }
}

#[derive(Debug)]
struct Answered {
    status: u16,
    head: String,
    body: String,
}

impl Answered {
    fn is(&self, status: u16, body: &str) {
        assert_eq!(
            (self.status, self.body.as_str()),
            (status, body),
            "{}",
            self.head
        );
        assert!(self.head.contains("\r\nconnection: close"), "{}", self.head);
    }

    fn waits(&self, seconds: Option<u64>) {
        let said = self
            .head
            .lines()
            .find_map(|line| line.strip_prefix("retry-after: "));
        assert_eq!(
            said,
            seconds.map(|s| s.to_string()).as_deref(),
            "{}",
            self.head
        );
    }
}

async fn say(to: &mut DuplexStream, bytes: &[u8]) {
    // one that has its answer and closed takes no more
    match to.write_all(bytes).await {
        Ok(()) | Err(_) => {}
    }
}

/// All that comes until the connection is closed; status 0 where it closed without a word
async fn heard(from: &mut DuplexStream) -> Answered {
    let mut all = Vec::new();
    match from.read_to_end(&mut all).await {
        Ok(_) | Err(_) => {}
    }
    let all = String::from_utf8_lossy(&all).into_owned();
    let (head, body) = all.split_once("\r\n\r\n").unwrap_or((&all, ""));
    let status = head.split(' ').nth(1).and_then(|s| s.parse().ok());
    Answered {
        status: status.unwrap_or(0),
        head: head.to_owned(),
        body: body.to_owned(),
    }
}

fn signature(secret: &str, body: &[u8]) -> String {
    let key = hmac::Key::new(hmac::HMAC_SHA256, secret.as_bytes());
    let tag = hmac::sign(&key, body);
    let hex: String = tag.as_ref().iter().map(|b| format!("{b:02x}")).collect();
    format!("sha256={hex}")
}

/// A request's head: `POST /ingest` with these headers and a body of `length`
fn head(headers: &str, length: usize) -> Vec<u8> {
    format!("POST /ingest HTTP/1.1\r\nHost: h\r\n{headers}Content-Length: {length}\r\n\r\n")
        .into_bytes()
}

fn signed_head(secret: &str, body: &[u8]) -> Vec<u8> {
    let headers = format!("X-Signature: {}\r\n", signature(secret, body));
    head(&headers, body.len())
}

fn signed(secret: &str, body: &[u8]) -> Vec<u8> {
    [signed_head(secret, body), body.to_vec()].concat()
}

fn bearer_head(secret: &str, length: usize) -> Vec<u8> {
    head(&format!("Authorization: Bearer {secret}\r\n"), length)
}

fn bearer(secret: &str, body: &[u8]) -> Vec<u8> {
    [bearer_head(secret, body.len()), body.to_vec()].concat()
}

/// Runs a test, all its waits within one timeout by the machine's clock
fn within(runtime: Runtime, test: impl Future<Output = ()>) {
    let (over, out_of_time) = tokio::sync::oneshot::channel::<()>();
    let (done, finished) = mpsc::channel::<()>();
    std::thread::spawn(move || {
        if finished.recv_timeout(Duration::from_secs(120)) == Err(RecvTimeoutError::Timeout) {
            match over.send(()) {
                Ok(()) | Err(()) => {}
            }
        }
    });
    runtime.block_on(async {
        tokio::select! {
            () = test => {}
            Ok(()) = out_of_time => panic!("a wait that did not end"),
        }
    });
    drop(done);
}

fn run(test: impl Future<Output = ()>) {
    let runtime = tokio::runtime::Builder::new_multi_thread()
        .worker_threads(2)
        .enable_all()
        .build()
        .sure();
    within(runtime, test);
}

/// On a clock that stands until it is moved
fn run_stopped(test: impl Future<Output = ()>) {
    let runtime = tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .start_paused(true)
        .build()
        .sure();
    within(runtime, test);
}

/// Moves the clock a second at a time until the connection has ended; the milliseconds it took
async fn move_until_ended(task: &JoinHandle<()>, most: u64) -> u128 {
    let began = Instant::now();
    while !task.is_finished() && began.elapsed() < Duration::from_secs(most) {
        // the route reads on a thread of its own, which is given its turn before the clock moves again
        for _ in 0..50 {
            tokio::task::yield_now().await;
        }
        std::thread::sleep(Duration::from_millis(2));
        if !task.is_finished() {
            tokio::time::advance(Duration::from_secs(1)).await;
        }
    }
    began.elapsed().as_millis()
}

// ---------------------------------------------------------------- paths

#[test]
fn only_the_health_check_and_the_upload_are_answered() {
    run(async {
        let house = House::new("paths");
        for (line, status) in [
            ("GET /healthz", 204),
            ("GET /healthz?a=1", 404),
            ("GET /ingest", 404),
            ("GET /", 404),
            ("POST /healthz", 404),
            ("POST /ingest/x", 404),
            ("POST /", 404),
            ("PUT /ingest", 501),
            ("HEAD /healthz", 501),
            ("DELETE /ingest", 501),
        ] {
            let request = format!("{line} HTTP/1.1\r\nHost: h\r\n\r\n");
            house.ask(request.as_bytes()).await.is(status, "");
        }
        for path in ["/ingest/", "/ingest?x=1", "//ingest"] {
            let request = format!("POST {path} HTTP/1.1\r\nHost: h\r\n\r\n");
            let answer = house.ask(request.as_bytes()).await;
            answer.is(401, "");
            assert!(
                answer.head.contains("\r\ncontent-type: text/plain\r\n"),
                "{}",
                answer.head
            );
        }
    });
}

// ---------------------------------------------------------------- before the body

#[test]
fn an_upload_that_proves_nothing_is_401_with_its_body_unread() {
    run(async {
        let house = House::new("no_proof");
        for headers in [
            "",
            "X-Signature:   \r\n",
            "Authorization: Basic abc\r\n",
            "Authorization: Bearer  \r\n",
        ] {
            house.ask(&head(headers, 1 << 30)).await.is(401, "");
        }
        assert_eq!(
            house.said()[0],
            format!("rejected: neither signed nor a secret, from {HERE}")
        );
    });
}

#[test]
fn a_length_of_nothing_is_400_and_past_32_mb_413() {
    run(async {
        let house = House::new("length");
        let headers = "X-Signature: sha256=00\r\n";
        house.ask(&head(headers, 0)).await.is(400, "");
        let none = format!("POST /ingest HTTP/1.1\r\nHost: h\r\n{headers}\r\n");
        house.ask(none.as_bytes()).await.is(400, "");
        let chunked = format!(
            "POST /ingest HTTP/1.1\r\nHost: h\r\n{headers}Transfer-Encoding: chunked\r\n\r\n2\r\n{{}}\r\n0\r\n\r\n"
        );
        house.ask(chunked.as_bytes()).await.is(400, "");
        house
            .ask(&head(headers, 32 * 1024 * 1024 + 1))
            .await
            .is(413, "");
        house
            .ask(&bearer_head("wrong", 32 * 1024 * 1024))
            .await
            .is(401, "");
    });
}

#[test]
fn a_wrong_secret_is_refused_before_the_body_and_the_tenth_is_told_to_wait() {
    run(async {
        let house = House::new("bearer_wrong");
        for at in 1..=11_u32 {
            let answer = house.ask(&bearer_head("wrong", 100)).await;
            if at < 10 {
                answer.is(401, "");
                answer.waits(None);
            } else {
                answer.is(429, "");
                answer.waits(Some(30 << (at - 10)));
            }
        }
        // a right one is never held up, and a signed upload is counted apart
        house.bearer(ONE, STEPS.as_bytes()).await.is(200, "ok");
        house.signed(TWO, STEPS.as_bytes()).await.is(200, "ok");
        house
            .ask_from("192.0.2.11", &bearer_head("wrong", 100))
            .await
            .is(401, "");
    });
}

#[test]
fn ten_bad_signatures_make_an_address_wait_before_its_next_body_is_read() {
    run(async {
        let house = House::new("bad_signatures");
        let from = "2001:db8::1";
        for _ in 0..10 {
            let bad = signed("not-a-secret", STEPS.as_bytes());
            house.ask_from(from, &bad).await.is(401, "");
        }
        // its whole /64 waits, with no byte of the body sent
        let next = signed_head(ONE, STEPS.as_bytes());
        let answer = house.ask_from("2001:db8::2", &next).await;
        answer.is(429, "");
        answer.waits(Some(30));
        // another address is not held up, and a secret sent as it is never is
        house.signed(ONE, STEPS.as_bytes()).await.is(200, "ok");
        let known = bearer(TWO, STEPS.as_bytes());
        house.ask_from(from, &known).await.is(200, "ok");
        house.now.fetch_add(30, Ordering::SeqCst);
        let right = signed(ONE, STEPS.as_bytes());
        house.ask_from(from, &right).await.is(200, "ok");
    });
}

// ---------------------------------------------------------------- the places

#[test]
fn four_signed_bodies_are_read_at_once_and_a_fifth_is_told_to_come_back() {
    run(async {
        let house = House::new("four_unchecked");
        let mut held = Vec::new();
        for at in 0..4 {
            let (mut client, _) = house.open(HERE);
            say(&mut client, &signed_head(ONE, STEPS.as_bytes())).await;
            say(&mut client, &STEPS.as_bytes()[..1]).await;
            held.push(client);
            house.reading(at + 1, 0).await;
        }
        // refused without any of its body
        let answer = house.ask(&signed_head(ONE, STEPS.as_bytes())).await;
        answer.is(
            503,
            "Too many uploads are being checked at once. Try again in a minute.",
        );
        answer.waits(Some(30));
        house.bearer(ONE, STEPS.as_bytes()).await.is(200, "ok");
        for client in &mut held {
            say(client, &STEPS.as_bytes()[1..]).await;
            assert_eq!(heard(client).await.status, 200);
        }
        house.reading(0, 0).await;
    });
}

#[test]
fn a_signed_upload_of_which_no_body_has_come_holds_no_place() {
    run(async {
        let house = House::new("no_body_yet");
        let mut held = Vec::new();
        for _ in 0..8 {
            let (mut client, _) = house.open(HERE);
            say(&mut client, &signed_head(ONE, STEPS.as_bytes())).await;
            held.push(client);
        }
        house.signed(TWO, STEPS.as_bytes()).await.is(200, "ok");
        assert_eq!(house.shared.being_read(), (0, 0));
        for client in &mut held {
            say(client, STEPS.as_bytes()).await;
            let status = heard(client).await.status;
            assert!(status == 200 || status == 503, "{status}");
        }
    });
}

#[test]
fn an_address_made_to_wait_meanwhile_is_not_checked_once_its_body_comes() {
    run(async {
        let house = House::new("wait_meanwhile");
        let bad = signed_head("not-a-secret", STEPS.as_bytes());
        let mut held = Vec::new();
        // every head is here before any of them has been a bad try
        for _ in 0..12 {
            let (mut client, _) = house.open(HERE);
            say(&mut client, &bad).await;
            held.push(client);
        }
        for _ in 0..200 {
            tokio::task::yield_now().await;
        }
        house.signed(ONE, STEPS.as_bytes()).await.is(200, "ok");
        let mut answers = Vec::new();
        for client in &mut held {
            say(client, STEPS.as_bytes()).await;
            answers.push(heard(client).await.status);
        }
        assert_eq!(
            answers,
            [401, 401, 401, 401, 401, 401, 401, 401, 401, 401, 429, 429]
        );
    });
}

#[test]
fn two_of_a_profile_and_four_in_all_are_read_and_kept_at_once() {
    run(async {
        let house = House::new("checked_places");
        house.old_secret(OLD);
        *locked(&house.stand.shut) = true;
        let mut held = Vec::new();
        for (at, secret) in [ONE, ONE].into_iter().enumerate() {
            let (mut client, _) = house.open(HERE);
            say(&mut client, &bearer(secret, STEPS.as_bytes())).await;
            held.push(client);
            house.reading(0, at + 1).await;
        }
        let third = house.bearer(ONE, STEPS.as_bytes()).await;
        third.is(
            503,
            "Too many uploads are being checked at once. Try again in a minute.",
        );
        third.waits(Some(30));
        for (at, secret) in [TWO, TWO].into_iter().enumerate() {
            let (mut client, _) = house.open(HERE);
            say(&mut client, &signed(secret, STEPS.as_bytes())).await;
            held.push(client);
            house.reading(0, at + 3).await;
        }
        assert_eq!(house.bearer(OLD, STEPS.as_bytes()).await.status, 503);
        *locked(&house.stand.shut) = false;
        house.stand.opened.notify_all();
        for client in &mut held {
            assert_eq!(heard(client).await.status, 200);
        }
        house.reading(0, 0).await;
        house.bearer(OLD, STEPS.as_bytes()).await.is(200, "ok");
    });
}

// ---------------------------------------------------------------- whose it is

#[test]
fn each_secret_says_whose_upload_it_is() {
    run(async {
        let house = House::new("whose");
        house.old_secret(&format!("  {OLD}\n"));
        house.signed(ONE, br#"{"a":1}"#).await.is(200, "ok");
        house.bearer(TWO, br#"{"a":2}"#).await.is(200, "ok");
        house.signed(OLD, br#"{"a":3}"#).await.is(200, "ok");
        // a wrong secret beside a right signature is the signature's
        let headers = format!(
            "Authorization: bearer wrong\r\nX-Signature: {}\r\n",
            signature(TWO, br#"{"a":4}"#)
        );
        let both = [head(&headers, 7), br#"{"a":4}"#.to_vec()].concat();
        house.ask(&both).await.is(200, "ok");
        let slots: Vec<(String, Sent)> = house.kept().into_iter().map(|(s, _, k)| (s, k)).collect();
        assert_eq!(
            slots,
            [
                ("1".to_owned(), Sent::Signed),
                ("2".to_owned(), Sent::Bearer),
                (String::new(), Sent::Signed),
                ("2".to_owned(), Sent::Signed),
            ]
        );
        assert_eq!(house.stand.folded.load(Ordering::SeqCst), 4);
        // one secret in two places is the first's, a profile's before the single one
        house.old_secret(ONE);
        house.bearer(ONE, br#"{"a":6}"#).await.is(200, "ok");
        assert_eq!(house.kept().last().map(|k| k.0.as_str()), Some("1"));
        house.old_secret(OLD);
        // the single secret goes once the file says so
        house.secrets(&document("[]").replace(r#""legacy":true"#, r#""legacy":false"#));
        house.signed(OLD, br#"{"a":5}"#).await.is(401, "");
        house.bearer(OLD, br#"{"a":5}"#).await.is(401, "");
    });
}

// ---------------------------------------------------------------- the body read

#[test]
fn a_nearly_full_disk_keeps_nothing() {
    run(async {
        let house = House::new("disk");
        let least = 256 * 1024 * 1024;
        house.free.store(least - 1, Ordering::SeqCst);
        // before a secret's own body is read
        let answer = house.ask(&bearer_head(ONE, 100)).await;
        answer.is(503, "The server's disk is nearly full, so the upload was not kept. It will be taken once there is room.");
        answer.waits(Some(900));
        assert_eq!(house.signed(ONE, STEPS.as_bytes()).await.status, 503);
        assert!(house.kept().is_empty());
        house.free.store(least, Ordering::SeqCst);
        house.signed(ONE, STEPS.as_bytes()).await.is(200, "ok");
    });
}

#[test]
fn an_upload_that_would_take_too_much_memory_to_read_is_413() {
    run(async {
        let house = House::new("estimate");
        let most = 768 * 1024 * 1024_u64;
        let body = |commas: usize| format!(r#"{{"a":[{}0]}}"#, "0,".repeat(commas)).into_bytes();
        // a comma is estimated at 128 bytes, and its two bytes at 2 each
        let commas = ((most - 1000) / 132) as usize;
        let within = body(commas);
        assert!(records::read::json::cost(&within) <= most);
        let past = body(commas + 8);
        assert!(records::read::json::cost(&past) > most);
        let answer = house.bearer(ONE, &past).await;
        answer.is(413, "The upload would take more of the server's memory to read than health data does, so it was not read.");
        assert!(house.kept().is_empty());
        house.bearer(ONE, &within).await.is(200, "ok");
    });
}

#[test]
fn nesting_past_64_levels_is_400() {
    run(async {
        let house = House::new("depth");
        let nested = |levels: usize| {
            let inside = levels - 1;
            format!(r#"{{"a":{}{}}}"#, "[".repeat(inside), "]".repeat(inside)).into_bytes()
        };
        for secret_sent in [signed, bearer] {
            house.ask(&secret_sent(ONE, &nested(65))).await.is(400, "");
        }
        assert!(house.kept().is_empty());
        house.signed(ONE, &nested(64)).await.is(200, "ok");
        house.bearer(TWO, &nested(64)).await.is(200, "ok");
    });
}

#[test]
fn a_signed_upload_is_read_as_the_protocol_reads_json() {
    run(async {
        let house = House::new("strict");
        let refused: [&[u8]; 14] = [
            b"[]",
            b"1",
            b"not json",
            br#"{"a":NaN}"#,
            br#"{"a":-Infinity}"#,
            br#"{"a":1e999}"#,
            br#"{"a":1,"a":2}"#,
            br#"{"a":{"b":1,"b":1}}"#,
            br#"{"a":"\ud800"}"#,
            b"{\"a\":\"\xed\xa0\x80\"}",
            b"\xff\xfe{\0}\0",
            b"\xef\xbb\xbf\xef\xbb\xbf{}",
            br#"{"protocol":"2.0"}"#,
            br#"{"protocol":1}"#,
        ];
        for body in refused {
            house.signed(ONE, body).await.is(400, "");
        }
        let huge = format!(r#"{{"a":1{}}}"#, "0".repeat(400));
        house.signed(ONE, huge.as_bytes()).await.is(400, "");
        assert!(house.kept().is_empty());
        let taken: [&[u8]; 5] = [
            b"{}",
            br#"{"protocol":null}"#,
            br#"{"protocol":"1.1"}"#,
            br#"{"protocol":"1","a":90071992547409930}"#,
            b"\xef\xbb\xbf{\"a\":\"\\ud83d\\ude00\"}",
        ];
        for body in taken {
            house.signed(ONE, body).await.is(200, "ok");
        }
        // as they came
        let kept: Vec<Vec<u8>> = house.kept().into_iter().map(|(_, b, _)| b).collect();
        assert_eq!(kept, taken.map(<[u8]>::to_vec));
        assert!(house.said().iter().any(|l| l.starts_with(
            "refused: an upload of another major version of the Life Dashboard Protocol, from"
        )));
    });
}

#[test]
fn an_upload_with_the_secret_itself_need_only_be_a_json_object() {
    run(async {
        let house = House::new("bearer_json");
        for body in [&b"[]"[..], b"\"a\"", b"{", b"{} x", b"\xff\x00"] {
            house.bearer(ONE, body).await.is(400, "");
        }
        assert!(house.kept().is_empty());
        let wide: Vec<u8> = "\u{feff}{\"a\":1}"
            .encode_utf16()
            .flat_map(u16::to_le_bytes)
            .collect();
        let long = format!(r#"{{"a":0.{}}}"#, "1".repeat(11_000));
        let taken = [
            br#" {"a":NaN,"protocol":"2.0"}"#.to_vec(),
            br#"{"a":1,"a":2}"#.to_vec(),
            wide,
            long.into_bytes(),
        ];
        for body in &taken {
            house.bearer(ONE, body).await.is(200, "ok");
        }
        assert_eq!(house.kept().len(), 4);
        // a name there twice: written again, with the one value that was read
        assert_eq!(house.kept()[1].1, br#"{"a":2}"#);
        assert_eq!(house.kept()[2].1, taken[2]);
    });
}

// ---------------------------------------------------------------- cycle records

#[test]
fn cycle_records_are_taken_out_before_anything_is_kept() {
    run(async {
        let house = House::new("cycle");
        house.old_secret(OLD);
        let connect = br#"{"steps":[],"menstruation_flow":[{"flow":2}],"sexual_activity":[{}]}"#;
        let export =
            br#"{"data":{"metrics":[{"name":"menstrual_flow","data":[]},{"name":"step_count"}]}}"#;
        let twice = br#"{"menstruation_flow":[{"flow":2}],"menstruation_flow":[],"n":1}"#;
        for (secret, body) in [(ONE, &connect[..]), (OLD, export), (TWO, twice)] {
            house.signed(ONE, br#"{"n":0}"#).await.is(200, "ok");
            if body == twice {
                house.bearer(secret, body).await.is(200, "ok");
            } else {
                house.signed(secret, body).await.is(200, "ok");
                house.bearer(secret, body).await.is(200, "ok");
            }
        }
        let kept: Vec<String> = house
            .kept()
            .into_iter()
            .map(|(_, b, _)| String::from_utf8(b).sure())
            .collect();
        assert_eq!(
            kept,
            [
                r#"{"n":0}"#,
                r#"{"steps":[]}"#,
                r#"{"data":{"metrics":[{"name":"step_count"}]}}"#,
                r#"{"n":1}"#,
            ]
        );
        // on for the first profile alone: its records stay, as they came; what is never kept goes
        house.secrets(&document(r#"["1"]"#));
        house.signed(ONE, connect).await.is(200, "ok");
        house
            .signed(TWO, br#"{"menstruation_flow":[],"k":1}"#)
            .await
            .is(200, "ok");
        house
            .signed(ONE, br#"{ "menstruation_flow": [] }"#)
            .await
            .is(200, "ok");
        let kept: Vec<Vec<u8>> = house
            .kept()
            .into_iter()
            .skip(4)
            .map(|(_, b, _)| b)
            .collect();
        assert_eq!(
            kept,
            [
                br#"{"steps":[],"menstruation_flow":[{"flow":2}]}"#.to_vec(),
                br#"{"k":1}"#.to_vec(),
                br#"{ "menstruation_flow": [] }"#.to_vec(),
            ]
        );
    });
}

// ---------------------------------------------------------------- kept

#[test]
fn the_same_upload_again_is_ok_and_not_folded_in_again() {
    run(async {
        let house = House::new("twice");
        house.signed(ONE, STEPS.as_bytes()).await.is(200, "ok");
        house.signed(ONE, STEPS.as_bytes()).await.is(200, "ok");
        house.bearer(ONE, STEPS.as_bytes()).await.is(200, "ok");
        assert_eq!(house.kept().len(), 1);
        assert_eq!(house.stand.folded.load(Ordering::SeqCst), 1);
    });
}

#[test]
fn an_upload_whose_secret_goes_while_it_is_kept_is_taken_out_again() {
    run(async {
        let house = House::new("gone_meanwhile");
        let (file, ring) = (house.file(), house.ring.clone());
        let without = document("[]").replace(r#""slot":"2""#, r#""slot":"3""#);
        *locked(&house.stand.meanwhile) = Some(Box::new(move || {
            vault::stream::write_file(&file, &ring, without.as_bytes()).sure();
        }));
        house.signed(TWO, STEPS.as_bytes()).await.is(401, "");
        assert!(house.kept().is_empty());
        assert_eq!(house.stand.taken_back.load(Ordering::SeqCst), 1);
        assert_eq!(house.stand.folded.load(Ordering::SeqCst), 0);
    });
}

#[test]
fn an_upload_that_can_t_be_kept_is_500() {
    run(async {
        let house = House::new("failed");
        *locked(&house.stand.fails) = true;
        house.signed(ONE, STEPS.as_bytes()).await.is(500, "");
        house.reading(0, 0).await;
    });
}

// ---------------------------------------------------------------- slow and cut short

const SLOW: &str =
    "The upload came in too slowly, so it was stopped. Try again on a better connection.";

#[test]
fn a_signed_body_that_stops_coming_is_408_after_30_seconds_and_a_bad_try() {
    run_stopped(async {
        let house = House::new("silent");
        for (at, sent) in [0, 10].into_iter().cycle().take(10).enumerate() {
            let (mut client, task) = house.open(HERE);
            say(&mut client, &signed_head(ONE, STEPS.as_bytes())).await;
            say(&mut client, &STEPS.as_bytes()[..sent]).await;
            let took = move_until_ended(&task, 100).await;
            // the clock here runs ahead of a busy machine's threads: late is no fault, a minute is another limit
            assert!((30_000..60_000).contains(&took), "{at}: {took}");
            heard(&mut client).await.is(408, SLOW);
        }
        assert_eq!(house.shared.being_read(), (0, 0));
        assert_eq!(house.signed(ONE, STEPS.as_bytes()).await.status, 429);
    });
}

#[test]
fn a_body_has_30_seconds_and_a_second_for_each_16_kb_that_came() {
    run_stopped(async {
        let house = House::new("trickle");
        let began = Instant::now();
        let (mut client, task) = house.open(HERE);
        say(&mut client, &bearer_head(ONE, 1 << 20)).await;
        say(&mut client, &[b' '; 32 * 1024]).await;
        // a little every 20 seconds: never silent for 30, and far under the pace
        for _ in 0..3 {
            move_until_ended(&task, 20).await;
            say(&mut client, b" ").await;
        }
        let took = began.elapsed().as_millis();
        move_until_ended(&task, 40).await;
        assert!(task.is_finished());
        assert!(took <= 61_000, "{took}");
        heard(&mut client).await.is(408, SLOW);
        // one whose secret is right is no bad try
        assert!(house.kept().is_empty());
    });
}

#[test]
fn a_signed_body_cut_short_is_a_bad_try() {
    run(async {
        let house = House::new("cut_short");
        for at in 0..10 {
            let (mut client, _) = house.open(HERE);
            say(&mut client, &signed_head(ONE, STEPS.as_bytes())).await;
            say(&mut client, &STEPS.as_bytes()[..at.min(1) * 5]).await;
            client.shutdown().await.sure();
            heard(&mut client).await;
        }
        assert_eq!(house.signed(ONE, STEPS.as_bytes()).await.status, 429);
        assert!(house.said().contains(&format!(
            "rejected: an upload ended before its body was all sent, from {HERE}"
        )));
    });
}

// ---------------------------------------------------------------- the secrets

#[test]
fn a_secrets_file_that_can_t_be_read_takes_nothing_new_and_no_other_secret() {
    run(async {
        let house = House::bare("unreadable");
        house.old_secret(OLD);
        // none yet: the single secret is taken
        house.signed(OLD, br#"{"a":1}"#).await.is(200, "ok");
        fs::write(house.file(), b"damaged").sure();
        let again = House::bare("unreadable_from_the_start");
        again.old_secret(OLD);
        fs::write(again.file(), b"damaged").sure();
        for _ in 0..2 {
            again.signed(OLD, STEPS.as_bytes()).await.is(401, "");
            again.bearer(OLD, STEPS.as_bytes()).await.is(401, "");
        }
        let told: Vec<String> = again
            .said()
            .into_iter()
            .filter(|l| l.contains("secrets file"))
            .collect();
        assert_eq!(told.len(), 1, "{told:?}");
        assert!(
            told[0].ends_with("refusing every upload until it can be read"),
            "{told:?}"
        );
        // one read before stays in force
        house.secrets(&document("[]"));
        house.signed(ONE, br#"{"a":2}"#).await.is(200, "ok");
        fs::write(house.file(), b"damaged again").sure();
        house.signed(TWO, br#"{"a":3}"#).await.is(200, "ok");
        house.bearer("wrong", br#"{"a":3}"#).await.is(401, "");
        assert!(
            house
                .said()
                .iter()
                .any(|l| l.ends_with("keeping the secrets read from it last until it can be read"))
        );
        // and one read again is what counts
        house.secrets(r#"{"legacy":false,"profiles":[]}"#);
        house.signed(TWO, br#"{"a":4}"#).await.is(401, "");
    });
}

#[test]
fn a_single_secret_that_can_t_be_read_is_an_error() {
    run(async {
        let house = House::bare("shared_unreadable");
        fs::create_dir(house.folder.join("shared_secret")).sure();
        house.bearer(OLD, STEPS.as_bytes()).await.is(500, "");
        house.signed(OLD, STEPS.as_bytes()).await.is(500, "");
        assert!(house.kept().is_empty());
    });
}

#[test]
fn reading_the_secrets_says_why_it_can_t() {
    let house = House::bare("keys_read");
    let folder = Folder::new(&house.folder);
    let files = KeyFiles {
        secrets: None,
        shared: house.folder.join("shared_secret"),
    };
    let read = || Keys::read(&folder, &files, &house.ring).map(|keys| keys.is_some());
    assert_eq!(read(), Ok(false));
    fs::write(house.file(), br#"{"profiles":[]}"#).sure();
    assert_eq!(read(), Err(Unread::Sealed));
    for not_one in ["[]", "not json", ""] {
        house.secrets(not_one);
        assert_eq!(read(), Err(Unread::Form), "{not_one}");
    }
    fs::remove_file(house.file()).sure();
    fs::create_dir(house.file()).sure();
    assert_eq!(read(), Err(Unread::File(io::ErrorKind::Other)));
    fs::remove_dir(house.file()).sure();
    house.secrets(&document("[]"));
    let keys = Keys::read(&folder, &files, &house.ring).sure().sure();
    assert_eq!(format!("{keys:?}"), "Keys");
}

#[test]
fn nothing_said_holds_a_secret_or_a_body() {
    run(async {
        let house = House::new("quiet");
        house.old_secret(OLD);
        let body = br#"{"a":"a-reading-of-somebody","protocol":"9"}"#;
        house.signed(ONE, body).await;
        house.bearer(TWO, b"a-reading-of-somebody").await;
        house.bearer("a-secret-typed-wrong", body).await;
        house.signed("another-secret-typed-wrong", body).await;
        let said = house.said().join("\n");
        assert!(!said.is_empty());
        for private in [ONE, TWO, OLD, "typed-wrong", "a-reading", "sha256="] {
            assert!(!said.contains(private), "{said}");
        }
    });
}

#[test]
fn the_listener_is_set_as_the_receiver_needs_it() {
    let Limits {
        whole,
        transfer_wait,
        transfers,
        threads,
        connections,
        part,
        idle,
        arrived,
        rate,
        head,
        linger,
        ..
    } = limits();
    let seconds = Duration::from_secs;
    assert_eq!((connections, threads, transfers), (256, 256, 256));
    assert_eq!((whole, transfer_wait, linger), (0, seconds(0), seconds(0)));
    assert_eq!((head, part, idle), (seconds(60), seconds(30), seconds(30)));
    assert_eq!((arrived, rate), (Some(seconds(30)), 16 * 1024));
}

// ---------------------------------------------------------------- what is no secret, and no profile

#[test]
fn only_the_whole_of_a_secret_is_it() {
    run(async {
        let house = House::new("whole_secret");
        let short = ONE.strip_suffix('e').sure();
        let long = format!("{ONE}x");
        for secret in [short, &long] {
            house.bearer(secret, STEPS.as_bytes()).await.is(401, "");
            house.signed(secret, STEPS.as_bytes()).await.is(401, "");
        }
        assert!(house.kept().is_empty());
        assert!(
            house
                .said()
                .contains(&format!("rejected: bad signature from {HERE}"))
        );
    });
}

#[test]
fn a_signature_is_compared_as_it_is_written_in_small_letters() {
    run(async {
        let house = House::new("capitals");
        let written = signature(ONE, STEPS.as_bytes());
        let capitals = written.to_ascii_uppercase().replace("SHA256=", "sha256=");
        let headers = format!("X-Signature: {capitals}\r\n");
        let request = [head(&headers, STEPS.len()), STEPS.into()].concat();
        house.ask(&request).await.is(401, "");
        assert!(house.kept().is_empty());
    });
}

#[test]
fn an_empty_secret_and_a_slot_that_is_no_number_are_passed_over() {
    run(async {
        let house = House::bare("passed_over");
        house.secrets(&format!(
            r#"{{"legacy":false,"profiles":[{{"slot":"1","secret":""}},{{"slot":"../x","secret":"{ONE}"}},
            {{"slot":"x","secret":"{TWO}"}}]}}"#
        ));
        house.signed("", STEPS.as_bytes()).await.is(401, "");
        for secret in [ONE, TWO] {
            house.signed(secret, STEPS.as_bytes()).await.is(401, "");
            house.bearer(secret, STEPS.as_bytes()).await.is(401, "");
        }
        assert!(house.kept().is_empty());
    });
}

#[test]
fn a_single_secret_the_file_says_null_of_is_not_taken() {
    run(async {
        let house = House::new("legacy_null");
        house.old_secret(OLD);
        house.secrets(&document("[]").replace(r#""legacy":true"#, r#""legacy":null"#));
        house.signed(OLD, STEPS.as_bytes()).await.is(401, "");
        house.bearer(OLD, STEPS.as_bytes()).await.is(401, "");
    });
}

#[test]
fn a_secrets_file_of_more_than_32_mb_is_not_read() {
    let house = House::bare("large_secrets");
    let folder = Folder::new(&house.folder);
    let files = KeyFiles {
        secrets: None,
        shared: house.folder.join("shared_secret"),
    };
    let most = 32 * 1024 * 1024;
    let mut text = String::from(r#"{"profiles":[]}"#);
    text.push_str(&" ".repeat(most - text.len()));
    house.secrets(&text);
    assert!(Keys::read(&folder, &files, &house.ring).is_ok());
    text.push(' ');
    house.secrets(&text);
    assert!(Keys::read(&folder, &files, &house.ring).is_err());
}

// ---------------------------------------------------------------- a file read once

#[test]
fn a_secrets_file_that_goes_missing_after_it_was_read_leaves_what_was_read() {
    run(async {
        let house = House::new("gone_file");
        house.old_secret(OLD);
        house.secrets(&document(r#"["1"]"#).replace(r#""legacy":true"#, r#""legacy":false"#));
        house.signed(ONE, br#"{"a":1}"#).await.is(200, "ok");
        fs::remove_file(house.file()).sure();
        // who tracks a cycle stays known too
        for secret in [ONE, TWO] {
            let body = br#"{"menstruation_flow":[],"k":1}"#;
            house.signed(secret, body).await.is(200, "ok");
        }
        let kept: Vec<Vec<u8>> = house.kept().into_iter().map(|(_, b, _)| b).collect();
        assert_eq!(
            kept,
            [
                br#"{"a":1}"#.to_vec(),
                br#"{"menstruation_flow":[],"k":1}"#.to_vec(),
                br#"{"k":1}"#.to_vec(),
            ]
        );
        house.signed(TWO, br#"{"a":2}"#).await.is(200, "ok");
        house.signed(OLD, br#"{"a":3}"#).await.is(401, "");
        house.bearer(OLD, br#"{"a":3}"#).await.is(401, "");
        let told: Vec<String> = house
            .said()
            .into_iter()
            .filter(|l| l.contains("secrets file"))
            .collect();
        assert_eq!(told.len(), 1, "{told:?}");
        assert!(
            told[0].ends_with(
                "(NotFound): keeping the secrets read from it last until it can be read"
            ),
            "{told:?}"
        );
        // one that is there again is what counts
        house.secrets(r#"{"legacy":true,"profiles":[]}"#);
        house.signed(OLD, br#"{"a":4}"#).await.is(200, "ok");
        house.signed(ONE, br#"{"a":5}"#).await.is(401, "");
    });
}

#[test]
fn trouble_with_the_secrets_file_is_said_again_after_it_was_read() {
    run(async {
        let house = House::new("said_again");
        for at in 0..2 {
            house.secrets(&document("[]"));
            // a wrong secret asks for the secrets once
            house.bearer("wrong", br#"{"a":1}"#).await.is(401, "");
            fs::write(house.file(), format!("damaged {at}")).sure();
            house.signed(ONE, br#"{"a":1}"#).await;
            house.signed(ONE, br#"{"a":1}"#).await;
        }
        let said = house.said();
        let told = || {
            let said = house.said();
            said.iter().filter(|l| l.contains("secrets file")).count()
        };
        assert_eq!(told(), 2, "{said:?}");
        // one that comes back as it was is read trouble over too
        house.secrets(&document("[]"));
        house.signed(ONE, br#"{"a":1}"#).await;
        let aside = house.folder.join("aside");
        for at in 0..2 {
            fs::rename(house.file(), &aside).sure();
            house.signed(ONE, br#"{"a":1}"#).await;
            fs::rename(&aside, house.file()).sure();
            house.signed(ONE, br#"{"a":1}"#).await;
            assert_eq!(told(), 3 + at);
        }
    });
}

// ---------------------------------------------------------------- the same secret to the end

const ANOTHER: &str = "made-up-secret-that-took-its-place";

#[test]
fn a_secret_replaced_while_its_body_is_on_its_way_takes_nothing() {
    run(async {
        let house = House::new("replaced_mid_body");
        let (mut client, _) = house.open(HERE);
        say(&mut client, &bearer_head(TWO, STEPS.len())).await;
        say(&mut client, &STEPS.as_bytes()[..1]).await;
        house.reading(0, 1).await;
        house.secrets(&document("[]").replace(TWO, ANOTHER));
        say(&mut client, &STEPS.as_bytes()[1..]).await;
        heard(&mut client).await.is(401, "");
        assert!(house.kept().is_empty());
        assert_eq!(house.stand.taken_back.load(Ordering::SeqCst), 1);
    });
}

#[test]
fn the_secret_that_matched_has_to_be_there_once_the_upload_is_kept() {
    let both = |first: &str, second: &str| {
        format!(
            r#"{{"legacy":true,"profiles":[{{"slot":"2","secret":"{first}"}},{{"slot":"2","secret":"{second}"}}]}}"#
        )
    };
    let cases = [
        // signed, its secret replaced
        (
            TWO,
            true,
            document("[]"),
            document("[]").replace(TWO, ANOTHER),
            401,
        ),
        // a second secret of the slot is no help, and its going is no harm
        (TWO, false, both(TWO, ANOTHER), both(ANOTHER, ANOTHER), 401),
        (TWO, false, both(ANOTHER, TWO), both(TWO, TWO), 200),
        // the same secret, another profile's by now
        (
            TWO,
            false,
            document("[]"),
            document("[]").replace(r#""slot":"2""#, r#""slot":"3""#),
            401,
        ),
    ];
    run(async {
        for (at, (secret, is_signed, before, after, status)) in cases.into_iter().enumerate() {
            let house = House::bare(&format!("same_secret_{at}"));
            house.secrets(&before);
            let (file, ring) = (house.file(), house.ring.clone());
            *locked(&house.stand.meanwhile) = Some(Box::new(move || {
                vault::stream::write_file(&file, &ring, after.as_bytes()).sure();
            }));
            let answer = match is_signed {
                true => house.signed(secret, STEPS.as_bytes()).await,
                false => house.bearer(secret, STEPS.as_bytes()).await,
            };
            assert_eq!(answer.status, status, "{at}");
            assert_eq!(house.kept().len(), usize::from(status == 200), "{at}");
        }
    });
}

#[test]
fn the_single_secret_replaced_while_the_upload_is_kept_takes_it_back() {
    run(async {
        let house = House::new("single_replaced");
        house.old_secret(OLD);
        let file = house.folder.join("shared_secret");
        *locked(&house.stand.meanwhile) = Some(Box::new(move || {
            fs::write(&file, ANOTHER).sure();
        }));
        house.signed(OLD, STEPS.as_bytes()).await.is(401, "");
        assert!(house.kept().is_empty());
        assert_eq!(house.stand.folded.load(Ordering::SeqCst), 0);
    });
}

#[test]
fn a_single_secret_that_can_t_be_read_once_the_upload_is_kept_takes_it_back() {
    run(async {
        let house = House::new("single_unread_meanwhile");
        let file = house.folder.join("shared_secret");
        *locked(&house.stand.meanwhile) = Some(Box::new(move || {
            fs::create_dir(&file).sure();
        }));
        house.signed(ONE, STEPS.as_bytes()).await.is(500, "");
        assert!(house.kept().is_empty());
        assert_eq!(house.stand.taken_back.load(Ordering::SeqCst), 1);
        assert_eq!(house.stand.folded.load(Ordering::SeqCst), 0);
    });
}

// ---------------------------------------------------------------- kept, and not

#[test]
fn an_upload_still_being_kept_is_to_come_again() {
    run(async {
        let house = House::new("unsettled");
        *locked(&house.stand.unsettled) = true;
        let answer = house.signed(ONE, STEPS.as_bytes()).await;
        answer.is(
            503,
            "Too many uploads are being checked at once. Try again in a minute.",
        );
        answer.waits(Some(30));
        assert!(house.kept().is_empty());
        house.reading(0, 0).await;
    });
}

#[test]
fn a_call_that_ends_in_a_panic_once_it_is_kept_lets_the_upload_go() {
    run(async {
        let house = House::new("panics_meanwhile");
        let (file, loud) = (house.file(), house.loud.clone());
        *locked(&house.stand.meanwhile) = Some(Box::new(move || {
            fs::write(&file, b"damaged").sure();
            loud.store(true, Ordering::SeqCst);
        }));
        let answer = house.signed(ONE, STEPS.as_bytes()).await;
        assert_eq!(answer.status, 500, "{answer:?}");
        assert_eq!(house.stand.dropped.load(Ordering::SeqCst), 1);
        assert_eq!(house.stand.folded.load(Ordering::SeqCst), 0);
        assert!(house.kept().is_empty());
        house.reading(0, 0).await;
    });
}

#[test]
fn disk_room_that_can_t_be_asked_keeps_nothing() {
    run(async {
        let house = House::new("disk_unknown");
        house.free.store(u64::MAX, Ordering::SeqCst);
        house.signed(ONE, STEPS.as_bytes()).await.is(500, "");
        house.bearer(ONE, STEPS.as_bytes()).await.is(500, "");
        assert!(house.kept().is_empty());
    });
}

#[test]
fn a_slow_body_whose_secret_is_right_is_no_bad_try() {
    run_stopped(async {
        let house = House::new("slow_bearer");
        for _ in 0..10 {
            let (mut client, task) = house.open(HERE);
            say(&mut client, &bearer_head(ONE, STEPS.len())).await;
            move_until_ended(&task, 100).await;
            heard(&mut client).await.is(408, SLOW);
        }
        house.signed(ONE, STEPS.as_bytes()).await.is(200, "ok");
        house.bearer("wrong", STEPS.as_bytes()).await.is(401, "");
    });
}
