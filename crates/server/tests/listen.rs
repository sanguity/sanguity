//! The listeners: who a request is from, what is read of it and answered, and how long each may take

use std::error::Error;
use std::future::Future;
use std::io::Read;
use std::net::{IpAddr, SocketAddr};
use std::path::Path;
use std::sync::atomic::{AtomicU64, AtomicUsize, Ordering};
use std::sync::mpsc::RecvTimeoutError;
use std::sync::{Arc, Condvar, Mutex};
use std::time::Duration;

use bytes::Bytes;
use http::{HeaderMap, HeaderName, HeaderValue};
use rustls::pki_types::{PrivateKeyDer, PrivatePkcs8KeyDer, ServerName};
use rustls::{ClientConfig, RootCertStore, ServerConfig};
use server::http::base;
use server::http::conn::{self, BodyReader, Door, Ended};
use server::http::forwarded::{Trusted, client};
use server::http::listen::{self, Answer, Front, Limits, Places, Pool, Running, Trouble};
use server::http::reply::{Reply, Sent};
use server::http::req::{Listener, M, Query, Req, unquote};
use server::http::tls;
use server::settings::certificate;
use tokio::io::{AsyncRead, AsyncReadExt, AsyncWrite, AsyncWriteExt, DuplexStream};
use tokio::net::{TcpSocket, TcpStream};
use tokio::runtime::Runtime;
use tokio::sync::watch;
use tokio::task::JoinHandle;
use tokio::time::{Instant, sleep};
use tokio_rustls::TlsConnector;

type Done = Result<(), Box<dyn Error + Send + Sync>>;

/// What a helper outside a test has to have: the test fails where it has not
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

fn headers(of: &[(&str, &str)]) -> HeaderMap {
    let mut map = HeaderMap::new();
    for (name, value) in of {
        map.append(
            name.parse::<HeaderName>().sure(),
            HeaderValue::from_str(value).sure(),
        );
    }
    map
}

/// Who a request is from: its address and whether it came by HTTPS
fn seen(trusted: &Trusted, peer: &str, of: &[(&str, &str)]) -> (String, bool) {
    let seen = client(peer.parse::<IpAddr>().sure(), &headers(of), trusted);
    (seen.ip.to_string(), seen.https)
}

const FOR: &str = "x-forwarded-for";
const PROTO: &str = "x-forwarded-proto";

#[test]
fn a_trusted_proxy_says_the_address_and_the_scheme() {
    let all = Trusted::proxies("*");
    let said = [(FOR, "203.0.113.7, 10.0.0.2"), (PROTO, "https")];
    assert_eq!(
        seen(&all, "10.0.0.1", &said),
        ("203.0.113.7".to_owned(), true)
    );
    let some = Trusted::proxies("10.0.0.1, 192.168.0.0/16, fd00::/8");
    // read from the right: the first that is no trusted proxy
    let chain = [(FOR, "198.51.100.1, 203.0.113.7, 192.168.3.4")];
    assert_eq!(seen(&some, "10.0.0.1", &chain).0, "203.0.113.7");
    assert_eq!(seen(&some, "fd00::5", &chain).0, "203.0.113.7");
    // every one trusted: the first
    let trusted = [(FOR, "192.168.9.9, 10.0.0.1")];
    assert_eq!(seen(&some, "10.0.0.1", &trusted).0, "192.168.9.9");
    // a port is left off, and several header lines are one list
    let two = [(FOR, "[2001:db8::1]:443"), (FOR, "192.168.1.1:80")];
    assert_eq!(seen(&some, "10.0.0.1", &two).0, "2001:db8::1");
    assert_eq!(
        seen(&all, "10.0.0.1", &[(FOR, "203.0.113.7:5000")]).0,
        "203.0.113.7"
    );
    // the last scheme said counts; ws and wss are not https
    let schemes = [(PROTO, "http"), (PROTO, " https ")];
    assert!(seen(&some, "10.0.0.1", &schemes).1);
    assert!(!seen(&some, "10.0.0.1", &[(PROTO, "https"), (PROTO, "wss")]).1);
    assert!(!seen(&some, "10.0.0.1", &[(PROTO, "HTTPS")]).1);
}

#[test]
fn anyone_else_says_nothing_of_it() {
    let said = [(FOR, "203.0.113.7"), (PROTO, "https")];
    let mine = ("10.0.0.9".to_owned(), false);
    for value in [
        "127.0.0.1",
        "10.0.0.8",
        "10.0.0.0/30",
        // a network with host bits set trusts no one, and `*` among others is no address
        "10.0.0.9/8",
        "*, 127.0.0.1",
        "10.0.0.0/33",
        "",
    ] {
        assert_eq!(seen(&Trusted::proxies(value), "10.0.0.9", &said), mine);
    }
    assert_eq!(seen(&Trusted::nobody(), "10.0.0.9", &said), mine);
    assert_eq!(seen(&Trusted::default(), "10.0.0.9", &said), mine);
    // an entry that is no address leaves the peer's
    let all = Trusted::proxies("*");
    for entry in ["unknown", "", "203.0.113.7:x"] {
        assert_eq!(seen(&all, "10.0.0.9", &[(FOR, entry)]).0, "10.0.0.9");
    }
}

#[test]
fn the_sharing_port_counts_by_its_own_proxies() {
    let shared = Trusted::sharing("10.0.0.5/8, 192.0.2.1");
    let chain = [(FOR, "198.51.100.1, 203.0.113.7"), (FOR, " , 10.1.1.1")];
    // its networks take host bits, and no scheme is said
    assert_eq!(
        seen(&shared, "10.0.0.1", &chain),
        ("203.0.113.7".to_owned(), false)
    );
    assert!(!seen(&shared, "10.0.0.1", &[(PROTO, "https")]).1);
    assert_eq!(seen(&shared, "203.0.113.9", &chain).0, "203.0.113.9");
    // what is no address stops the reading at the peer
    let odd = [(FOR, "198.51.100.1, nothing, 10.1.1.1")];
    assert_eq!(seen(&shared, "10.0.0.1", &odd).0, "10.0.0.1");
    let trusted = [(FOR, "10.9.9.9, 192.0.2.1")];
    assert_eq!(seen(&shared, "10.0.0.1", &trusted).0, "10.9.9.9");
    let none = Trusted::sharing("");
    assert_eq!(seen(&none, "10.0.0.1", &chain).0, "10.0.0.1");
}

#[test]
fn the_host_is_the_one_a_proxy_says_it_served() {
    let peer: IpAddr = "10.0.0.9".parse().unwrap();
    let host = |trusted: &Trusted, of: &[(&str, &str)]| client(peer, &headers(of), trusted).host;
    let both = [
        ("host", "app:8000"),
        ("x-forwarded-host", " one.example , two"),
        ("x-forwarded-host", "three"),
    ];
    // the main listener takes it from whoever says it, as the Python server does
    for value in ["*", "127.0.0.1"] {
        assert_eq!(host(&Trusted::proxies(value), &both), "one.example");
    }
    assert_eq!(host(&Trusted::nobody(), &both), "app:8000");
    assert_eq!(host(&Trusted::sharing("10.0.0.9"), &both), "app:8000");
    let all = Trusted::proxies("*");
    let empty = [("host", "app"), ("x-forwarded-host", "")];
    assert_eq!(host(&all, &empty), "app");
    assert_eq!(host(&all, &[]), "");
}

#[test]
fn a_query_is_read_as_the_python_server_reads_it() {
    let read = |written: &str| Query::read(written).0;
    let pair = |n: &str, v: &str| (n.to_owned(), v.to_owned());
    assert_eq!(
        read("a=1&b=&c&&a=x+y%2Bz=w&%C3%A9=%ff&%zz=%4"),
        [
            pair("a", "1"),
            pair("b", ""),
            pair("c", ""),
            pair("a", "x y+z=w"),
            pair("é", "\u{fffd}"),
            pair("%zz", "%4"),
        ]
    );
    assert_eq!(read(""), []);
    assert_eq!(unquote("/a%2Fb+%C3%A9%2"), "/a/b+é%2");
    assert_eq!(M::named("GET"), M::Get);
    assert_eq!(M::named("HEAD"), M::Head);
    assert_eq!(M::named("DELETE"), M::Delete);
    assert_eq!(M::named("get"), M::Other);
}

#[test]
fn the_url_base_is_taken_off_a_path() {
    for (path, within) in [
        ("/s", "/"),
        ("/s/", "/"),
        ("/s/api/x", "/api/x"),
        ("/sx/api", "/sx/api"),
        ("/api/x", "/api/x"),
    ] {
        assert_eq!(base::within("/s", path), within, "{path}");
    }
    assert_eq!(base::within("", "/s/api"), "/s/api");
}

#[test]
fn the_base_alone_is_sent_to_the_base() {
    let sent = |method, path: &str, query: &str, of: &[(&str, &str)]| {
        base::to_base("/s", method, path, query, &headers(of)).map(|reply| {
            let to = reply.headers.get("location").map(|v| v.as_bytes().to_vec());
            assert!(matches!(reply.out, Sent::Nothing));
            assert_eq!(reply.headers["cache-control"], "no-store");
            assert_eq!(reply.headers["x-content-type-options"], "nosniff");
            (reply.status, to.unwrap_or_default())
        })
    };
    let to = |query: &str| Some((302, format!("/s/{query}").into_bytes()));
    assert_eq!(sent(M::Get, "/s", "", &[]), to(""));
    assert_eq!(sent(M::Head, "/", "a=%20", &[]), to("?a=%20"));
    let proxied = [("x-forwarded-prefix", "/s")];
    assert_eq!(sent(M::Get, "/", "", &proxied), None);
    assert_eq!(sent(M::Get, "/", "", &[(FOR, "203.0.113.7")]), None);
    assert_eq!(sent(M::Get, "/s", "", &proxied), to(""));
    assert_eq!(sent(M::Post, "/s", "", &[]), None);
    assert_eq!(sent(M::Get, "/s/", "", &[]), None);
    assert!(base::to_base("", M::Get, "/", "", &HeaderMap::new()).is_none());
}

#[test]
fn a_certificate_and_its_key_are_read_from_their_files() -> Done {
    let folder = std::env::temp_dir().join(format!("listen-tls-{}", std::process::id()));
    std::fs::create_dir_all(&folder)?;
    let file = |name: &str, text: &str| -> std::io::Result<std::path::PathBuf> {
        let path = folder.join(name);
        std::fs::write(&path, text)?;
        Ok(path)
    };
    let made = rcgen::generate_simple_self_signed(vec!["localhost".to_owned()])?;
    let other = rcgen::generate_simple_self_signed(vec!["localhost".to_owned()])?;
    let cert = file("cert.pem", &made.cert.pem())?;
    let key = file("key.pem", &made.signing_key.serialize_pem())?;
    let others = file("other.pem", &other.signing_key.serialize_pem())?;
    let junk = file("junk.pem", "not a certificate")?;
    let sealed = file(
        "sealed.pem",
        "-----BEGIN ENCRYPTED PRIVATE KEY-----\nAAAA\n-----END ENCRYPTED PRIVATE KEY-----\n",
    )?;
    let missing = folder.join("no.pem");
    let refused = |cert: &Path, key: &Path| {
        let said = tls::config(cert, key).err().map(|refused| refused.0);
        // in the words that saving it says
        assert_eq!(
            said,
            certificate::load(cert, key).err().map(|refused| refused.0)
        );
        said.unwrap_or_default()
    };
    assert_eq!(
        tls::config(&cert, &key)?.alpn_protocols,
        [b"http/1.1".to_vec()]
    );
    for (cert, key) in [
        (&junk, &key),
        (&cert, &junk),
        (&cert, &sealed),
        (&cert, &others),
    ] {
        let said = refused(cert, key);
        assert!(
            said.starts_with("The certificate and key don't load together"),
            "{said}"
        );
    }
    for (cert, key) in [(&missing, &key), (&cert, &missing)] {
        let said = refused(cert, key);
        assert!(said.starts_with("There's no file at "), "{said}");
    }
    std::fs::remove_dir_all(&folder)?;
    Ok(())
}

/// What the test's routes saw
#[derive(Default)]
struct Saw {
    answered: AtomicUsize,
    read: AtomicU64,
    ended: Mutex<Vec<Option<Ended>>>,
    /// Held requests wait for this
    held: Mutex<bool>,
    /// And gated ones for this, before they answer
    gate: Mutex<bool>,
    freed: Condvar,
    /// Answers written as they are made whose writing began
    written: AtomicUsize,
}

impl Saw {
    fn free(&self) {
        *self.held.lock().sure() = true;
        self.freed.notify_all();
    }

    fn open(&self) {
        *self.gate.lock().sure() = true;
        self.freed.notify_all();
    }

    fn wait(&self, flag: &Mutex<bool>) {
        let set = flag.lock().sure();
        drop(self.freed.wait_timeout_while(set, HELD, |set| !*set).sure());
    }

    fn written(&self) -> usize {
        self.written.load(Ordering::SeqCst)
    }

    fn answered(&self) -> usize {
        self.answered.load(Ordering::SeqCst)
    }
}

fn text(status: u16, text: impl Into<String>) -> Reply {
    Reply {
        status,
        headers: HeaderMap::new(),
        out: Sent::Bytes(Bytes::from(text.into())),
    }
}

struct Routes(Arc<Saw>);

impl Answer for Routes {
    fn answer(&self, req: Req, body: &mut BodyReader) -> Reply {
        let saw = &self.0;
        saw.answered.fetch_add(1, Ordering::SeqCst);
        let asked = |name: &str| {
            let found = req.query.0.iter().find(|(n, _)| n == name);
            found.and_then(|(_, v)| v.parse::<u64>().ok())
        };
        match req.path.as_str() {
            "/refuse" => text(403, "no"),
            "/keep" => {
                body.cap(1 << 30);
                body.answer_if_slow();
                match body.read_to_end(&mut Vec::new()) {
                    Ok(_) => text(200, "all"),
                    Err(_) => text(408, "slow"),
                }
            }
            "/own" => {
                let mut reply = text(200, "own");
                let kept = HeaderValue::from_static("private");
                reply.headers.insert("cache-control", kept);
                reply
            }
            "/panic" => std::panic::resume_unwind(Box::new("a route that fails")),
            "/hold" => {
                saw.wait(&saw.held);
                text(200, "held")
            }
            "/large" => text(200, "x".repeat(1 << 20)),
            "/writes" => {
                let pieces = asked("pieces").unwrap_or(3);
                let fails = asked("fails").is_some();
                let breaks = asked("breaks").is_some();
                if asked("gate").is_some() {
                    saw.wait(&saw.gate);
                }
                let saw = saw.clone();
                Reply {
                    status: 200,
                    headers: HeaderMap::new(),
                    out: Sent::Writes(Box::new(move |out| {
                        saw.written.fetch_add(1, Ordering::SeqCst);
                        for _ in 0..pieces {
                            out.write_all(b"piece ")?;
                        }
                        if breaks {
                            std::panic::resume_unwind(Box::new("a writer that breaks"));
                        }
                        if fails {
                            return Err(std::io::ErrorKind::Other.into());
                        }
                        out.write_all(b"end")
                    })),
                }
            }
            "/reader" => {
                let source = std::io::repeat(b'r').take(asked("has").unwrap_or(0));
                Reply {
                    status: 200,
                    headers: HeaderMap::new(),
                    out: Sent::Reader(Box::new(source), asked("says")),
                }
            }
            _ => {
                body.cap(asked("cap").unwrap_or(1 << 20));
                let mut got = Vec::new();
                let mut piece = [0; 16 * 1024];
                let mut length = 0;
                while let Ok(some) = body.read(&mut piece) {
                    if some == 0 {
                        break;
                    }
                    length += some;
                    saw.read.fetch_add(some as u64, Ordering::SeqCst);
                    if got.len() < 64 {
                        got.extend(piece.iter().take(some.min(64)));
                    }
                }
                saw.ended.lock().sure().push(body.ended());
                let mut names: Vec<&str> = req.headers.keys().map(HeaderName::as_str).collect();
                names.sort_unstable();
                text(
                    200,
                    format!(
                        "{:?} {} q={:?} ip={} peer={} host={} https={} on={:?} headers={} length={length} body={}",
                        req.method,
                        req.path,
                        req.query.0,
                        req.ip,
                        req.peer,
                        req.host,
                        req.https,
                        req.listener,
                        names.join(","),
                        String::from_utf8_lossy(&got),
                    ),
                )
            }
        }
    }
}

const PEER: &str = "10.0.0.9";

fn front() -> Front {
    Front {
        base: "/s".to_owned(),
        proxies: Trusted::proxies("*"),
        sharing_proxies: Trusted::sharing(PEER),
        receiver_proxies: Trusted::receiver(PEER),
        hsts: true,
    }
}

fn door_with(which: Listener, limits: Limits) -> (Arc<Door>, Arc<Saw>) {
    let saw = Arc::new(Saw::default());
    let pool = Pool::new(&limits);
    let routes = Arc::new(Routes(saw.clone()));
    let door = Door::new(which, None, Arc::new(front()), routes, limits, &pool);
    (Arc::new(door), saw)
}

fn door(which: Listener) -> (Arc<Door>, Arc<Saw>) {
    door_with(which, Limits::default())
}

/// A connection in memory: the client's end, and the server's task. Its stop is kept by the task
fn joined(door: &Arc<Door>, room: usize) -> (DuplexStream, JoinHandle<()>) {
    let (client, server) = tokio::io::duplex(room);
    let door = door.clone();
    let task = tokio::spawn(async move {
        let (_keep, stop) = watch::channel(false);
        conn::serve(server, PEER.parse().sure(), door, stop).await;
    });
    (client, task)
}

/// The runtime on a clock that stands until nothing is left to do
fn stopped() -> Runtime {
    tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .start_paused(true)
        .build()
        .sure()
}

fn running() -> Runtime {
    tokio::runtime::Builder::new_multi_thread()
        .worker_threads(2)
        .enable_all()
        .build()
        .sure()
}

/// The most a test may take, and the most a route of it is held
const LONGEST: Duration = Duration::from_secs(120);
const HELD: Duration = Duration::from_secs(30);

/// Runs a test on `runtime`. All it waits for is within one timeout, by the machine's clock: a stopped one does not hold
/// that back
fn within(runtime: Runtime, test: impl Future<Output = ()>) {
    let (over, out_of_time) = tokio::sync::oneshot::channel::<()>();
    let (done, finished) = std::sync::mpsc::channel::<()>();
    std::thread::spawn(move || {
        // a test that ends drops `done`; one told too late is no longer there to hear
        if finished.recv_timeout(LONGEST) == Err(RecvTimeoutError::Timeout) {
            match over.send(()) {
                Ok(()) | Err(()) => {}
            }
        }
    });
    runtime.block_on(async {
        tokio::select! {
            () = test => {}
            Ok(()) = out_of_time => Err::<(), _>("a wait that did not end").sure(),
        }
    });
    drop(done);
}

/// All that comes until the connection ends
async fn rest<S: AsyncRead + Unpin>(from: &mut S) -> String {
    let mut all = Vec::new();
    // a connection cut short ends the reading as one closed does
    match from.read_to_end(&mut all).await {
        Ok(_) | Err(_) => {}
    }
    String::from_utf8_lossy(&all).into_owned()
}

/// Reads until what came holds `end`
async fn until<S: AsyncRead + Unpin>(from: &mut S, end: &str) -> String {
    let mut all = Vec::new();
    let mut byte = [0];
    while !String::from_utf8_lossy(&all).contains(end) {
        if from.read(&mut byte).await.unwrap_or(0) == 0 {
            break;
        }
        all.push(byte[0]);
    }
    String::from_utf8_lossy(&all).into_owned()
}

async fn say<S: AsyncWrite + Unpin>(to: &mut S, bytes: &[u8]) {
    // a server that closed takes no more: what it answered is what is looked at
    if to.write_all(bytes).await.is_err() {}
}

/// Sends `bytes`, ends the sending, and reads all that is answered
async fn exchange(door: &Arc<Door>, bytes: &[u8]) -> String {
    let (mut client, task) = joined(door, 1 << 20);
    say(&mut client, bytes).await;
    let answer = rest(&mut client).await;
    task.await.sure();
    answer
}

const CLOSING: &str = "GET /after HTTP/1.1\r\nHost: h\r\nConnection: close\r\n\r\n";

#[test]
fn the_limits_are_those_of_the_python_server_behind_nginx() {
    let limits = Limits::default();
    let seconds = [
        limits.head,
        limits.part,
        limits.least,
        limits.linger,
        limits.send,
        limits.idle,
        limits.handshake,
        limits.stop,
    ]
    .map(|d| d.as_secs());
    assert_eq!(seconds, [60, 60, 60, 30, 60, 5, 60, 10]);
    assert_eq!(
        (limits.rate, limits.connections, limits.threads),
        (16 * 1024, 1024, 40)
    );
    assert_eq!(
        (limits.transfers, limits.write_rate, limits.arrived),
        (24, 4 * 1024, None)
    );
    assert_eq!((limits.head_size, limits.whole), (16 * 1024, 64 * 1024));
    assert_eq!(limits.transfer_wait.as_secs(), 30);
}

#[test]
fn a_request_is_read_and_answered() {
    within(stopped(), async {
        let (door, _) = door(Listener::Main);
        let answer = exchange(
            &door,
            b"POST /s/a%20b?x=1+2 HTTP/1.1\r\nHost: h\r\nContent-Length: 5\r\nConnection: close\r\n\r\nhello",
        )
        .await;
        assert!(answer.starts_with("HTTP/1.1 200 OK\r\n"), "{answer}");
        assert!(
            answer.ends_with(
                "Post /a b q=[(\"x\", \"1 2\")] ip=10.0.0.9 peer=10.0.0.9 host=h https=false on=Main \
                 headers=connection,content-length,host length=5 body=hello"
            ),
            "{answer}"
        );
        assert!(answer.contains("\r\ndate: "), "{answer}");
        assert!(!answer.contains("server:"), "{answer}");
        // two requests sent at once are answered in turn
        let two = format!("GET /first HTTP/1.1\r\nHost: h\r\n\r\n{CLOSING}");
        let answer = exchange(&door, two.as_bytes()).await;
        let (first, second) = answer.split_once("length=0 body=").unwrap();
        assert!(first.contains("Get /first") && second.contains("Get /after"));
    });
}

/// A head, and what the server makes of it: refused (`None`), or read as this path and body. nginx stands in front of
/// the Python server's plain port; uvicorn is what answers its HTTPS port
const HEADS: &[(&str, &str, Option<&str>)] = &[
    // nginx's column is for 1.21.1 or later (the image installs Alpine's), from knowledge of its parser: none of it
    // was observed.
    // nginx: 400, duplicate header. uvicorn: 400
    (
        "two lengths, unlike",
        "POST /a HTTP/1.1\r\nHost: h\r\nContent-Length: 3\r\nContent-Length: 4\r\n\r\nabcd",
        None,
    ),
    // nginx: 400. uvicorn reads the one
    (
        "two lengths, alike",
        "POST /a HTTP/1.1\r\nHost: h\r\nContent-Length: 3\r\ncontent-length: 3\r\n\r\nabc",
        None,
    ),
    (
        "a list of lengths",
        "POST /a HTTP/1.1\r\nHost: h\r\nContent-Length: 3, 3\r\n\r\nabc",
        None,
    ),
    // nginx: 400. uvicorn: 400 for a sign or nothing; of twenty digits it takes the head and waits
    (
        "a length with a sign",
        "POST /a HTTP/1.1\r\nHost: h\r\nContent-Length: +3\r\n\r\nabc",
        None,
    ),
    (
        "an empty length",
        "POST /a HTTP/1.1\r\nHost: h\r\nContent-Length:\r\n\r\n",
        None,
    ),
    (
        "a length past any number",
        "POST /a HTTP/1.1\r\nHost: h\r\nContent-Length: 99999999999999999999\r\n\r\n",
        None,
    ),
    // nginx: 400. uvicorn reads the chunks
    (
        "a length beside an encoding",
        "POST /a HTTP/1.1\r\nHost: h\r\nContent-Length: 3\r\nTransfer-Encoding: chunked\r\n\r\n1\r\nz\r\n0\r\n\r\n",
        None,
    ),
    // nginx: 501. uvicorn: 400. Of two encodings nginx says 400, a header given twice
    (
        "an encoding besides chunked",
        "POST /a HTTP/1.1\r\nHost: h\r\nTransfer-Encoding: gzip, chunked\r\n\r\n0\r\n\r\n",
        None,
    ),
    (
        "two encodings",
        "POST /a HTTP/1.1\r\nHost: h\r\nTransfer-Encoding: chunked\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n",
        None,
    ),
    // nginx: 400. uvicorn reads it
    (
        "an encoding in 1.0",
        "POST /a HTTP/1.0\r\nTransfer-Encoding: chunked\r\n\r\n1\r\nz\r\n0\r\n\r\n",
        None,
    ),
    // nginx: 400. uvicorn joins the lines
    (
        "a folded header",
        "GET /a HTTP/1.1\r\nHost: h\r\nX-A: one\r\n two\r\n\r\n",
        None,
    ),
    (
        "a fold of a length",
        "GET /a HTTP/1.1\r\nHost: h\r\nContent-Length: 0\r\n\t5\r\n\r\n",
        None,
    ),
    // nginx reads both. uvicorn reads the first and refuses empty lines before a request
    (
        "bare line feeds",
        "GET /a HTTP/1.1\nHost: h\n\n",
        Some("Get /a "),
    ),
    (
        "empty lines before",
        "\r\n\nGET /a HTTP/1.1\r\nHost: h\r\n\r\n",
        Some("Get /a "),
    ),
    // nginx reads the path of it. uvicorn keeps the whole as the path
    (
        "a whole address",
        "GET http://other/a HTTP/1.1\r\nHost: h\r\n\r\n",
        Some("Get /a "),
    ),
    (
        "chunks",
        "POST /a HTTP/1.1\r\nHost: h\r\nTransfer-Encoding: Chunked\r\n\r\n1\r\nz\r\n0\r\n\r\n",
        Some("body=z"),
    ),
    // uvicorn: 400 down to "no request line". nginx: 400 too, but for a line with no colon (a header with no value),
    // two spaces (passed over) and a byte past ASCII (taken, for uvicorn behind it to refuse)
    (
        "a carriage return alone",
        "GET /a HTTP/1.1\r\nHost: h\r\nX-A: one\rtwo\r\n\r\n",
        None,
    ),
    (
        "a space before the colon",
        "GET /a HTTP/1.1\r\nHost: h\r\nX-A : one\r\n\r\n",
        None,
    ),
    (
        "a line with no colon",
        "GET /a HTTP/1.1\r\nHost: h\r\nX-A\r\n\r\n",
        None,
    ),
    ("no host", "GET /a HTTP/1.1\r\n\r\n", None),
    (
        "two hosts",
        "GET /a HTTP/1.1\r\nHost: h\r\nHost: i\r\n\r\n",
        None,
    ),
    (
        "two hosts in 1.0",
        "GET /a HTTP/1.0\r\nHost: h\r\nHost: i\r\n\r\n",
        None,
    ),
    (
        "a null in a value",
        "GET /a HTTP/1.1\r\nHost: h\r\nX-A: a\0b\r\n\r\n",
        None,
    ),
    (
        "a byte past ASCII in the path",
        "GET /é HTTP/1.1\r\nHost: h\r\n\r\n",
        None,
    ),
    (
        "two spaces in the request line",
        "GET  /a HTTP/1.1\r\nHost: h\r\n\r\n",
        None,
    ),
    ("no request line", "\u{1}\r\n\r\n", None),
    // nginx: 505 or 400. uvicorn reads it
    ("HTTP/2.0", "GET /a HTTP/2.0\r\nHost: h\r\n\r\n", None),
    // nginx: 405. uvicorn answers it
    (
        "CONNECT",
        "CONNECT other:443 HTTP/1.1\r\nHost: h\r\n\r\n",
        None,
    ),
    // nginx: 400. uvicorn reads a null in the path
    (
        "a null written in the path",
        "GET /a%00b HTTP/1.1\r\nHost: h\r\n\r\n",
        None,
    ),
    // nginx: 400. uvicorn takes all three, the path being what was written
    (
        "a target that is no path",
        "GET a HTTP/1.1\r\nHost: h\r\n\r\n",
        None,
    ),
    ("a star", "OPTIONS * HTTP/1.1\r\nHost: h\r\n\r\n", None),
    (
        "another scheme",
        "GET ftp://other/a HTTP/1.1\r\nHost: h\r\n\r\n",
        None,
    ),
    (
        "a whole address in capitals",
        "GET HTTPS://other/a HTTP/1.1\r\nHost: h\r\n\r\n",
        Some("Get /a "),
    ),
    // both read these; the server's parser does not
    (
        "a quote in the query",
        "GET /a?q=\" HTTP/1.1\r\nHost: h\r\n\r\n",
        None,
    ),
    (
        "a backtick in the path",
        "GET /a` HTTP/1.1\r\nHost: h\r\n\r\n",
        None,
    ),
    (
        "a chunk of no size",
        "POST /a HTTP/1.1\r\nHost: h\r\nTransfer-Encoding: chunked\r\n\r\nzz\r\n",
        None,
    ),
];

#[test]
fn a_head_is_read_one_way_or_refused_and_the_connection_closed() {
    within(stopped(), async {
        for &(name, head, read) in HEADS {
            let (door, saw) = door(Listener::Main);
            let answer = exchange(&door, format!("{head}{CLOSING}").as_bytes()).await;
            let answers = answer.matches("HTTP/1.").count();
            match read {
                Some(read) => {
                    assert!(answer.contains(read), "{name}: {answer}");
                    // where chunks end is hyper's to see: such a request is its connection's last
                    let kept = name != "chunks";
                    assert_eq!(answer.contains("Get /after"), kept, "{name}: {answer}");
                }
                None => {
                    assert!(
                        answer.starts_with("HTTP/1.1 400 ") || answer.starts_with("HTTP/1.0 400 "),
                        "{name}: {answer}"
                    );
                    assert_eq!(answers, 1, "{name}: {answer}");
                    assert!(!answer.contains("/after"), "{name}: {answer}");
                    // a route may have begun on a body that then reads as no body
                    assert_eq!(saw.answered(), 0, "{name}");
                }
            }
        }
    });
}

#[test]
fn a_head_of_16_kb_is_read_and_one_past_it_refused() {
    within(stopped(), async {
        // empty lines before a request are of its size
        let (blank, _) = door(Listener::Main);
        let answer = exchange(&blank, &b"\r\n".repeat(8 * 1024 + 1)).await;
        assert!(answer.starts_with("HTTP/1.1 400 "), "{answer}");
        let head = |size: usize| {
            let start = "GET /a HTTP/1.1\r\nHost: h\r\nConnection: close\r\nX-A: ";
            format!("{start}{}\r\n\r\n", "a".repeat(size - start.len() - 4))
        };
        let (door, _) = door(Listener::Main);
        let answer = exchange(&door, head(16 * 1024).as_bytes()).await;
        assert!(answer.starts_with("HTTP/1.1 200 "), "{answer}");
        let answer = exchange(&door, head(16 * 1024 + 1).as_bytes()).await;
        assert!(answer.starts_with("HTTP/1.1 400 "), "{answer}");
        // one that never ends is refused once it is past that
        let (mut client, _) = joined(&door, 1 << 20);
        say(&mut client, &vec![b'a'; 16 * 1024 + 1]).await;
        assert!(rest(&mut client).await.starts_with("HTTP/1.1 400 "));
    });
}

/// How many whole seconds, and thousandths, have passed
fn since(began: Instant) -> u128 {
    began.elapsed().as_millis()
}

fn about(millis: u128, seconds: u128) {
    assert!(
        (seconds * 1000..seconds * 1000 + 50).contains(&millis),
        "{millis} ms, not {seconds} s"
    );
}

#[test]
fn a_head_has_60_seconds_and_a_kept_connection_5() {
    within(stopped(), async {
        let (door, _) = door(Listener::Main);
        for sent in ["", "GET /a HTTP/1.1\r\nHost"] {
            let began = Instant::now();
            let (mut client, _) = joined(&door, 1 << 20);
            say(&mut client, sent.as_bytes()).await;
            assert_eq!(rest(&mut client).await, "");
            about(since(began), 60);
        }
        // a byte now and then does not start the time again
        let began = Instant::now();
        let (mut client, task) = joined(&door, 1 << 20);
        for _ in 0..5 {
            say(&mut client, b"G").await;
            sleep(Duration::from_secs(11)).await;
        }
        assert_eq!(rest(&mut client).await, "");
        about(since(began), 60);
        task.await.unwrap();

        let get = b"GET /a HTTP/1.1\r\nHost: h\r\n\r\n";
        let (mut client, _) = joined(&door, 1 << 20);
        say(&mut client, get).await;
        until(&mut client, "body=").await;
        let began = Instant::now();
        assert_eq!(rest(&mut client).await, "");
        about(since(began), 5);

        // the next head begun within them has 60 from the answer
        let (mut client, _) = joined(&door, 1 << 20);
        say(&mut client, get).await;
        until(&mut client, "body=").await;
        let began = Instant::now();
        sleep(Duration::from_secs(4)).await;
        say(&mut client, b"GET /").await;
        assert_eq!(rest(&mut client).await, "");
        about(since(began), 60);
    });
}

#[test]
fn a_small_body_is_read_whole_in_its_time_before_a_route_runs() {
    within(stopped(), async {
        let (door, saw) = door(Listener::Main);
        let head = |length: u64| {
            format!("POST /a HTTP/1.1\r\nHost: h\r\nContent-Length: {length}\r\n\r\n")
        };
        // 60 seconds between two parts
        let began = Instant::now();
        let (mut client, _) = joined(&door, 1 << 20);
        say(&mut client, head(64 * 1024).as_bytes()).await;
        say(&mut client, b"some").await;
        assert_eq!(rest(&mut client).await, "");
        about(since(began), 60);
        // and for the whole 60 and one for each 16 KB, however its parts come
        let began = Instant::now();
        let (mut client, task) = joined(&door, 1 << 20);
        say(&mut client, head(64 * 1024).as_bytes()).await;
        for _ in 0..3 {
            sleep(Duration::from_secs(20)).await;
            say(&mut client, b"x").await;
        }
        assert_eq!(rest(&mut client).await, "");
        about(since(began), 64);
        task.await.unwrap();
        // one that breaks off is a plain 400
        let (mut client, _) = joined(&door, 1 << 20);
        say(&mut client, head(10).as_bytes()).await;
        say(&mut client, b"some").await;
        client.shutdown().await.unwrap();
        let answer = rest(&mut client).await;
        assert!(answer.starts_with("HTTP/1.1 400 "), "{answer}");
        assert!(
            answer.ends_with("\r\n\r\nThe request's body didn't all arrive."),
            "{answer}"
        );
        assert_eq!(saw.answered(), 0);
    });
}

#[test]
fn a_body_past_its_cap_is_413_whatever_the_route_says() {
    within(running(), async {
        const TOO_MUCH: &str = "That's more than this address takes.";
        for size in [100, 70_000] {
            let (door, saw) = door(Listener::Main);
            for chunked in [false, true] {
                for (cap, over) in [(size, false), (size - 1, true)] {
                    let framed = if chunked {
                        format!(
                            "Transfer-Encoding: chunked\r\n\r\n{size:x}\r\n{}\r\n0\r\n\r\n",
                            "b".repeat(size)
                        )
                    } else {
                        format!("Content-Length: {size}\r\n\r\n{}", "b".repeat(size))
                    };
                    // past the cap the connection is closed of its own accord
                    let ask = if over { "" } else { "Connection: close\r\n" };
                    let sent = format!("POST /a?cap={cap} HTTP/1.1\r\nHost: h\r\n{ask}{framed}");
                    let answer = exchange(&door, sent.as_bytes()).await;
                    let ended = saw.ended.lock().unwrap().pop().unwrap();
                    if over {
                        assert!(answer.starts_with("HTTP/1.1 413 "), "{answer}");
                        assert!(answer.ends_with(TOO_MUCH), "{answer}");
                        assert!(answer.contains("\r\nconnection: close\r\n"), "{answer}");
                        assert_eq!(ended, Some(Ended::TooMuch));
                    } else {
                        assert!(answer.contains(&format!("length={size} ")), "{answer}");
                        assert_eq!(ended, None);
                    }
                }
            }
        }
    });
}

#[test]
fn a_large_body_that_breaks_off_is_400() {
    within(running(), async {
        let (door, saw) = door(Listener::Main);
        let (mut client, _) = joined(&door, 1 << 20);
        say(
            &mut client,
            b"POST /a HTTP/1.1\r\nHost: h\r\nContent-Length: 100000\r\n\r\nsome",
        )
        .await;
        client.shutdown().await.unwrap();
        let answer = rest(&mut client).await;
        assert!(answer.starts_with("HTTP/1.1 400 "), "{answer}");
        assert!(answer.ends_with("didn't all arrive."), "{answer}");
        assert_eq!(*saw.ended.lock().unwrap(), [Some(Ended::BrokeOff)]);
    });
}

#[test]
fn a_large_body_that_stops_coming_closes_the_connection() {
    within(stopped(), async {
        let (door, saw) = door(Listener::Main);
        let (mut client, task) = joined(&door, 1 << 20);
        let began = Instant::now();
        say(
            &mut client,
            b"POST /a HTTP/1.1\r\nHost: h\r\nContent-Length: 100000\r\n\r\nsome",
        )
        .await;
        // the route reads on a thread of its own, while which the clock moves only when it is moved
        while !task.is_finished() && since(began) < 70_000 {
            tokio::time::advance(Duration::from_secs(1)).await;
            for _ in 0..50 {
                tokio::task::yield_now().await;
            }
            std::thread::sleep(Duration::from_millis(2));
        }
        assert!((60_000..70_000).contains(&since(began)), "{}", since(began));
        assert_eq!(rest(&mut client).await, "");
        assert_eq!(*saw.ended.lock().unwrap(), [Some(Ended::TooSlow)]);
    });
}

#[test]
fn the_rest_of_a_body_is_waited_for_30_seconds_once_answered() {
    within(stopped(), async {
        let (door, saw) = door(Listener::Main);
        let (mut client, task) = joined(&door, 1 << 20);
        say(
            &mut client,
            b"POST /refuse HTTP/1.1\r\nHost: h\r\nContent-Length: 10000000\r\n\r\nsome",
        )
        .await;
        let answer = until(&mut client, "\r\n\r\nno").await;
        assert!(answer.starts_with("HTTP/1.1 403 "), "{answer}");
        let began = Instant::now();
        assert_eq!(rest(&mut client).await, "");
        about(since(began), 30);
        task.await.unwrap();
        assert_eq!(saw.answered(), 1);
        // all of it come, the connection takes the next
        let (mut client, _) = joined(&door, 1 << 20);
        say(
            &mut client,
            b"POST /refuse HTTP/1.1\r\nHost: h\r\nContent-Length: 100000\r\n\r\n",
        )
        .await;
        until(&mut client, "\r\n\r\nno").await;
        say(&mut client, &vec![b'x'; 100_000]).await;
        say(&mut client, CLOSING.as_bytes()).await;
        assert!(rest(&mut client).await.contains("Get /after"));
    });
}

#[test]
fn a_client_that_waits_to_send_is_told_to_once_its_body_is_asked_for() {
    within(running(), async {
        let head = |path: &str, length: usize| {
            format!(
                "POST {path} HTTP/1.1\r\nHost: h\r\nContent-Length: {length}\r\n\
                 Expect: 100-continue\r\nConnection: close\r\n\r\n"
            )
        };
        const GO: &str = "HTTP/1.1 100 Continue\r\n\r\n";
        let (door, saw) = door(Listener::Main);
        // a large one a route refuses unread is never asked for
        let (mut client, _) = joined(&door, 1 << 20);
        say(&mut client, head("/refuse", 100_000).as_bytes()).await;
        let answer = rest(&mut client).await;
        assert!(answer.starts_with("HTTP/1.1 403 "), "{answer}");
        // past the route's cap: refused unasked
        let (mut client, _) = joined(&door, 1 << 20);
        say(&mut client, head("/a?cap=10", 100_000).as_bytes()).await;
        assert!(rest(&mut client).await.starts_with("HTTP/1.1 413 "));
        // a large one a route reads; and a small one, which is read before the route as nginx reads it
        for length in [100_000, 5] {
            let (mut client, _) = joined(&door, 1 << 20);
            say(&mut client, head("/a", length).as_bytes()).await;
            assert_eq!(until(&mut client, GO).await, GO);
            say(&mut client, &vec![b'x'; length]).await;
            let answer = rest(&mut client).await;
            assert!(answer.contains(&format!("length={length} ")), "{answer}");
        }
        assert_eq!(saw.answered(), 4);
    });
}

#[test]
fn a_4_gb_upload_is_read_as_it_comes() {
    within(running(), async {
        const ALL: u64 = 4 << 30;
        let (door, saw) = door(Listener::Main);
        let (client, task) = joined(&door, 64 * 1024);
        let (mut from, mut to) = tokio::io::split(client);
        let head = format!(
            "POST /a?cap={ALL} HTTP/1.1\r\nHost: h\r\nContent-Length: {ALL}\r\nConnection: close\r\n\r\n"
        );
        say(&mut to, head.as_bytes()).await;
        let piece = vec![b'u'; 64 * 1024];
        let (mut sent, mut most) = (0, 0);
        while sent < ALL {
            to.write_all(&piece).await.unwrap();
            sent += piece.len() as u64;
            most = most.max(sent - saw.read.load(Ordering::SeqCst));
        }
        let answer = rest(&mut from).await;
        assert!(answer.contains(&format!("length={ALL} ")), "{answer}");
        assert!(most < 2 << 20, "{most} bytes held");
        task.await.unwrap();
    });
}

#[test]
fn an_answer_of_which_nothing_is_taken_for_60_seconds_is_closed() {
    within(stopped(), async {
        let (door, _) = door(Listener::Main);
        let get = b"GET /large HTTP/1.1\r\nHost: h\r\nConnection: close\r\n\r\n";
        let began = Instant::now();
        let (mut client, task) = joined(&door, 1024);
        say(&mut client, get).await;
        task.await.unwrap();
        about(since(began), 60);
        // one taken now and then is waited for
        let began = Instant::now();
        let (mut client, task) = joined(&door, 1024);
        say(&mut client, get).await;
        let mut some = [0; 1024];
        for _ in 0..4 {
            sleep(Duration::from_secs(50)).await;
            assert!(client.read(&mut some).await.unwrap() > 0);
        }
        assert!(!task.is_finished());
        task.await.unwrap();
        about(since(began), 260);
    });
}

#[test]
fn an_answer_is_written_as_it_is_made() {
    within(running(), async {
        let (door, _) = door(Listener::Main);
        let get =
            |path: &str| format!("GET {path} HTTP/1.1\r\nHost: h\r\nConnection: close\r\n\r\n");
        let ask = async |path: &str| exchange(&door, get(path).as_bytes()).await;
        let answer = ask("/writes?pieces=2").await;
        assert!(answer.contains("transfer-encoding: chunked"), "{answer}");
        assert!(
            answer.ends_with("\r\npiece piece end\r\n0\r\n\r\n"),
            "{answer}"
        );
        // one that fails, or a route that ends otherwise, ends with no last chunk
        let answer = ask("/writes?pieces=20000&fails=1").await;
        assert!(!answer.ends_with("0\r\n\r\n"), "{}", answer.len());
        let answer = ask("/writes?pieces=20000&breaks=1").await;
        assert!(!answer.ends_with("0\r\n\r\n"), "{}", answer.len());
        let answer = ask("/writes?pieces=20000").await;
        assert_eq!(answer.matches("piece ").count(), 20000);
        assert!(answer.ends_with("end\r\n0\r\n\r\n"));

        let body = |answer: &str| answer.split_once("\r\n\r\n").unwrap().1.to_owned();
        let answer = ask("/reader?has=200000&says=200000").await;
        assert!(answer.contains("content-length: 200000"), "{answer}");
        assert_eq!(body(&answer), "r".repeat(200_000));
        // never more than was said, and one that has less closes the connection
        assert_eq!(body(&ask("/reader?has=10&says=4").await), "rrrr");
        // what was already made may or may not have gone out before it closed
        let short = ask("/reader?has=4&says=10").await;
        let sent = short.split_once("\r\n\r\n").map(|(_, body)| body);
        assert!(matches!(sent, None | Some("rrrr")), "{short}");
        let two = format!("GET /reader?has=4&says=10 HTTP/1.1\r\nHost: h\r\n\r\n{CLOSING}");
        assert!(!exchange(&door, two.as_bytes()).await.contains("/after"));
        let answer = ask("/reader?has=3").await;
        assert!(answer.ends_with("\r\nrrr\r\n0\r\n\r\n"), "{answer}");

        let answer = ask("/panic").await;
        assert!(answer.starts_with("HTTP/1.1 500 "), "{answer}");
        assert!(
            answer.ends_with("\r\n\r\nInternal Server Error"),
            "{answer}"
        );
    });
}

/// The names of an answer's headers that are not the body's framing or the date, in order
fn headed(answer: &str) -> Vec<String> {
    let head = answer.split("\r\n\r\n").next().unwrap_or_default();
    let mut headers: Vec<String> = head
        .lines()
        .skip(1)
        .filter(|line| {
            !["date:", "content-length:", "connection:"]
                .iter()
                .any(|name| line.starts_with(name))
        })
        .map(str::to_owned)
        .collect();
    headers.sort_unstable();
    headers
}

#[test]
fn each_listener_adds_and_drops_its_own_headers() {
    within(running(), async {
        let forwarded = "X-Forwarded-For: 203.0.113.7\r\nX-Forwarded-Proto: https\r\nX-Forwarded-Host: x.example\r\n\
                         X-Forwarded-Prefix: /s\r\nForwarded: for=203.0.113.7\r\n";
        let pages = [
            "cache-control: no-store",
            "content-security-policy: default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; \
             img-src 'self' data:; frame-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; \
             frame-ancestors 'none'",
            "referrer-policy: no-referrer",
            "x-content-type-options: nosniff",
            "x-frame-options: DENY",
            "x-robots-tag: noindex, nofollow",
        ];
        // the listener, what the route sees of the sender, the headers it sees, and whether a page's are added
        let cases = [
            (
                Listener::Main,
                "ip=203.0.113.7 peer=10.0.0.9 host=x.example https=true",
                "forwarded,host,x-forwarded-for,x-forwarded-host,x-forwarded-prefix,x-forwarded-proto",
                false,
            ),
            (
                Listener::Https,
                "ip=10.0.0.9 peer=10.0.0.9 host=h https=false",
                "forwarded,host,x-forwarded-prefix",
                true,
            ),
            (
                Listener::Sharing,
                "ip=203.0.113.7 peer=10.0.0.9 host=h https=false",
                "host",
                true,
            ),
            (
                Listener::Receiver,
                "ip=203.0.113.7 peer=10.0.0.9 host=h https=false",
                "forwarded,host,x-forwarded-for,x-forwarded-host,x-forwarded-prefix,x-forwarded-proto",
                false,
            ),
        ];
        for (which, sender, seen, added) in cases {
            let (door, _) = door(which);
            let sent = format!("GET /a HTTP/1.1\r\nHost: h\r\n{forwarded}\r\n{CLOSING}");
            let answer = exchange(&door, sent.as_bytes()).await;
            assert!(
                answer.contains(&format!("{sender} on={which:?} headers={seen} ")),
                "{which:?}: {answer}"
            );
            let expected: &[&str] = if added { &pages } else { &[] };
            assert_eq!(headed(&answer), expected, "{which:?}");
            // the connection's own refusals are headed as the rest
            let over = "POST /a?cap=1 HTTP/1.1\r\nHost: h\r\nContent-Length: 2\r\n\r\nab";
            let answer = exchange(&door, over.as_bytes()).await;
            let mut expected = vec![
                "cache-control: no-store",
                "content-type: text/plain; charset=utf-8",
                "x-content-type-options: nosniff",
            ];
            if added {
                expected.extend(
                    pages
                        .iter()
                        .filter(|h| !expected.contains(h))
                        .copied()
                        .collect::<Vec<_>>(),
                );
                expected.sort_unstable();
            }
            assert_eq!(headed(&answer), expected, "{which:?}");
        }
        // a header an answer sets itself is kept
        for which in [Listener::Https, Listener::Sharing] {
            let (door, _) = door(which);
            let sent = "GET /own HTTP/1.1\r\nHost: h\r\nConnection: close\r\n\r\n";
            let mut expected = pages.to_vec();
            expected[0] = "cache-control: private";
            expected.sort_unstable();
            assert_eq!(headed(&exchange(&door, sent.as_bytes()).await), expected);
        }
        for which in [Listener::Main, Listener::Sharing, Listener::Receiver] {
            let (door, _) = door(which);
            let sent = "GET /s HTTP/1.1\r\nHost: h\r\nConnection: close\r\n\r\n";
            let answer = exchange(&door, sent.as_bytes()).await;
            assert!(answer.contains("Get / q=[]"), "{answer}");
        }
        // an address under the base alone is sent to it by the HTTPS listener, its query as written
        let (door, saw) = door(Listener::Https);
        let sent = "GET /s?a=%20 HTTP/1.1\r\nHost: h\r\nConnection: close\r\n\r\n";
        let answer = exchange(&door, sent.as_bytes()).await;
        assert!(answer.starts_with("HTTP/1.1 302 "), "{answer}");
        assert!(answer.contains("\r\nlocation: /s/?a=%20\r\n"), "{answer}");
        assert_eq!(saw.answered(), 0);
    });
}

async fn dialled(at: SocketAddr) -> TcpStream {
    TcpSocket::new_v4().sure().connect(at).await.sure()
}

fn here() -> Option<SocketAddr> {
    Some(SocketAddr::from(([127, 0, 0, 1], 0)))
}

/// The main listener on this machine, its routes, and what stops it
fn opened(limits: Limits) -> (Running, Arc<Saw>, watch::Sender<bool>) {
    let saw = Arc::new(Saw::default());
    let (tell, stop) = watch::channel(false);
    let places = Places {
        main: here(),
        ..Places::default()
    };
    let running = listen::listen(
        places,
        Arc::new(Routes(saw.clone())),
        limits.clone(),
        &Pool::new(&limits),
        stop,
    )
    .sure();
    (running, saw, tell)
}

const GET: &[u8] = b"GET /a HTTP/1.1\r\nHost: h\r\n\r\n";
const HOLD: &[u8] = b"GET /hold HTTP/1.1\r\nHost: h\r\n\r\n";

async fn till(holds: impl Fn() -> bool) {
    for _ in 0..2000 {
        if holds() {
            return;
        }
        sleep(Duration::from_millis(5)).await;
    }
    assert!(holds());
}

#[test]
fn a_head_of_150_header_lines_is_read() {
    within(stopped(), async {
        let head = |lines: usize| {
            let more = "a: b\r\n".repeat(lines - 2);
            format!("GET /a HTTP/1.1\r\nHost: h\r\nConnection: close\r\n{more}\r\n")
        };
        let (door, _) = door(Listener::Main);
        let answer = exchange(&door, head(150).as_bytes()).await;
        assert!(answer.starts_with("HTTP/1.1 200 "), "{answer}");
        let answer = exchange(&door, head(151).as_bytes()).await;
        assert!(answer.starts_with("HTTP/1.1 431 "), "{answer}");
    });
}

#[test]
fn a_connection_past_the_most_is_dropped() {
    within(running(), async {
        let limits = Limits {
            connections: 2,
            ..Limits::default()
        };
        let (listening, _, _tell) = opened(limits);
        let at = listening.at(Listener::Main).unwrap();
        assert_eq!(listening.at(Listener::Https), None);
        let mut kept = Vec::new();
        for _ in 0..2 {
            let mut one = dialled(at).await;
            say(&mut one, GET).await;
            assert!(until(&mut one, "body=").await.contains("Get /a"));
            kept.push(one);
        }
        let mut third = dialled(at).await;
        say(&mut third, GET).await;
        assert_eq!(rest(&mut third).await, "");
        // room again once one has gone
        kept.pop();
        let mut answered = false;
        for _ in 0..500 {
            let mut again = dialled(at).await;
            say(&mut again, GET).await;
            answered = until(&mut again, "body=").await.contains("Get /a");
            if answered {
                break;
            }
            sleep(Duration::from_millis(10)).await;
        }
        assert!(answered);
    });
}

#[test]
fn answers_are_made_by_so_many_at_once_and_a_slow_small_body_takes_none() {
    within(running(), async {
        let limits = Limits {
            threads: 1,
            ..Limits::default()
        };
        let (listening, saw, _tell) = opened(limits);
        let at = listening.at(Listener::Main).unwrap();
        let mut slow = dialled(at).await;
        say(
            &mut slow,
            b"POST /a HTTP/1.1\r\nHost: h\r\nContent-Length: 9\r\n\r\nsome",
        )
        .await;
        let mut quick = dialled(at).await;
        say(&mut quick, GET).await;
        assert!(until(&mut quick, "body=").await.contains("Get /a"));
        let mut held = dialled(at).await;
        say(&mut held, HOLD).await;
        till(|| saw.answered() == 2).await;
        say(&mut quick, GET).await;
        sleep(Duration::from_millis(200)).await;
        assert_eq!(saw.answered(), 2);
        saw.free();
        assert!(until(&mut quick, "body=").await.contains("Get /a"));
        assert!(until(&mut held, "\r\n\r\nheld").await.ends_with("held"));
    });
}

#[test]
fn told_to_stop_requests_end_and_then_the_listeners() {
    within(running(), async {
        let (listening, saw, tell) = opened(Limits::default());
        let at = listening.at(Listener::Main).unwrap();
        let mut idle = dialled(at).await;
        say(&mut idle, GET).await;
        until(&mut idle, "body=").await;
        let mut held = dialled(at).await;
        say(&mut held, HOLD).await;
        till(|| saw.answered() == 2).await;
        tell.send(true).unwrap();
        assert_eq!(rest(&mut idle).await, "");
        let done = tokio::spawn(listening.done());
        sleep(Duration::from_millis(100)).await;
        assert!(!done.is_finished());
        assert!(TcpSocket::new_v4().unwrap().connect(at).await.is_err());
        saw.free();
        let answer = rest(&mut held).await;
        assert!(answer.ends_with("held"), "{answer}");
        assert!(answer.contains("connection: close"), "{answer}");
        done.await.unwrap();
    });
}

#[test]
fn a_request_still_under_way_after_its_time_is_cut() {
    within(running(), async {
        let limits = Limits {
            stop: Duration::from_millis(100),
            ..Limits::default()
        };
        let (listening, saw, tell) = opened(limits);
        let at = listening.at(Listener::Main).unwrap();
        let mut held = dialled(at).await;
        say(&mut held, HOLD).await;
        till(|| saw.answered() == 1).await;
        drop(tell);
        listening.done().await;
        assert_eq!(rest(&mut held).await, "");
        saw.free();
    });
}

/// Set in the program that is sent the signal
const SIGNALLED: &str = "SANGUITY_TEST_SIGNALLED";

/// Run in a program of its own: what hears a signal hears it for as long as its program runs
#[test]
fn sigterm_tells_the_listeners_to_stop() -> Done {
    if std::env::var_os(SIGNALLED).is_none() {
        let mut child = std::process::Command::new(std::env::current_exe()?)
            .args(["--exact", "sigterm_tells_the_listeners_to_stop"])
            .env(SIGNALLED, "1")
            .stdout(std::process::Stdio::piped())
            .spawn()?;
        let began = std::time::Instant::now();
        while child.try_wait()?.is_none() && began.elapsed() < HELD {
            std::thread::sleep(Duration::from_millis(20));
        }
        // one that has ended takes no kill
        match child.kill() {
            Ok(()) | Err(_) => {}
        }
        let output = child.wait_with_output()?;
        let said = String::from_utf8_lossy(&output.stdout);
        assert!(output.status.success(), "{said}");
        assert!(said.contains("1 passed"), "{said}");
        return Ok(());
    }
    within(running(), async {
        let mut stop = listen::signalled().unwrap();
        assert!(!*stop.borrow());
        let places = Places {
            main: here(),
            ..Places::default()
        };
        let routes = Arc::new(Routes(Arc::default()));
        let listening = listen::listen(
            places,
            routes,
            Limits::default(),
            &Pool::new(&Limits::default()),
            stop.clone(),
        )
        .unwrap();
        rustix::process::kill_process(rustix::process::getpid(), rustix::process::Signal::TERM)
            .unwrap();
        let ended = async {
            stop.wait_for(|told| *told).await.unwrap();
            listening.done().await;
        };
        tokio::time::timeout(Duration::from_secs(10), ended)
            .await
            .unwrap();
    });
    Ok(())
}

#[test]
fn every_address_opens_or_none_and_tls_serves_its_own() {
    within(running(), async {
        let made = rcgen::generate_simple_self_signed(vec!["localhost".to_owned()]).unwrap();
        let crypto = Arc::new(rustls::crypto::aws_lc_rs::default_provider());
        let key = PrivateKeyDer::from(PrivatePkcs8KeyDer::from(made.signing_key.serialize_der()));
        let serving = ServerConfig::builder_with_provider(crypto.clone())
            .with_safe_default_protocol_versions()
            .unwrap()
            .with_no_client_auth()
            .with_single_cert(vec![made.cert.der().clone()], key)
            .unwrap();
        let serving = Arc::new(serving);
        let mut roots = RootCertStore::empty();
        roots.add(made.cert.der().clone()).unwrap();
        let trusting = ClientConfig::builder_with_provider(crypto)
            .with_safe_default_protocol_versions()
            .unwrap()
            .with_root_certificates(roots)
            .with_no_client_auth();

        let places = |receiver| Places {
            main: here(),
            https: here().map(|at| (at, serving.clone())),
            sharing: here().map(|at| (at, None)),
            receiver,
            front: front(),
            told: None,
        };
        let routes: Arc<dyn Answer> = Arc::new(Routes(Arc::default()));
        let (_tell, stop) = watch::channel(false);
        let limits = Limits {
            handshake: Duration::from_secs(2),
            ..Limits::default()
        };
        let listening = listen::listen(
            places(here()),
            routes.clone(),
            limits.clone(),
            &Pool::new(&limits),
            stop.clone(),
        )
        .unwrap();
        let at = |which| listening.at(which).unwrap();
        let mut seen = Vec::new();
        for which in [Listener::Main, Listener::Sharing, Listener::Receiver] {
            let mut plain = dialled(at(which)).await;
            say(&mut plain, GET).await;
            seen.push(until(&mut plain, "body=").await);
        }
        assert!(seen[0].contains("https=false on=Main"), "{seen:?}");
        assert!(seen[1].contains("https=false on=Sharing"), "{seen:?}");
        assert!(seen[2].contains("https=false on=Receiver"), "{seen:?}");
        let tls = TlsConnector::from(Arc::new(trusting))
            .connect(
                ServerName::try_from("localhost").unwrap(),
                dialled(at(Listener::Https)).await,
            )
            .await;
        let mut tls = tls.unwrap();
        say(&mut tls, GET).await;
        let answer = until(&mut tls, "body=").await;
        assert!(answer.contains("https=true on=Https"), "{answer}");
        assert!(
            answer.contains("strict-transport-security: max-age=31536000\r\n"),
            "{answer}"
        );
        // a handshake that never comes is not waited for
        let mut silent = dialled(at(Listener::Https)).await;
        let began = Instant::now();
        assert_eq!(rest(&mut silent).await, "");
        assert!(since(began) < 20_000);
        // an address already taken: nothing is opened
        let taken = Some(at(Listener::Main));
        assert!(
            listen::listen(
                places(taken),
                routes,
                limits,
                &Pool::new(&Limits::default()),
                stop
            )
            .is_err()
        );
    });
}

#[test]
fn a_refused_head_after_a_request_is_answered_after_it() {
    within(running(), async {
        let (door, saw) = door(Listener::Main);
        let sent = format!("GET /a HTTP/1.1\r\nHost: h\r\n\r\nGET /b HTTP/1.1\r\n\r\n{CLOSING}");
        let answer = exchange(&door, sent.as_bytes()).await;
        let (first, second) = answer.split_once("length=0 body=").unwrap();
        assert!(first.starts_with("HTTP/1.1 200 "), "{answer}");
        assert!(second.starts_with("HTTP/1.1 400 "), "{answer}");
        assert!(!answer.contains("/after"), "{answer}");
        assert_eq!(saw.answered(), 1);
    });
}

#[test]
fn a_body_that_never_stops_coming_ends_on_time_all_the_same() {
    within(running(), async {
        let limits = Limits {
            least: Duration::from_secs(2),
            rate: u64::MAX,
            linger: Duration::from_secs(2),
            ..Limits::default()
        };
        let chunk = format!("10000\r\n{}\r\n", "c".repeat(0x10000));
        // one a route reads, and one it has refused
        for path in ["/a?cap=1000000000000", "/refuse"] {
            let (door, saw) = door_with(Listener::Main, limits.clone());
            let (client, task) = joined(&door, 1 << 20);
            let (mut from, mut to) = tokio::io::split(client);
            let reading = tokio::spawn(async move { rest(&mut from).await });
            let head =
                format!("POST {path} HTTP/1.1\r\nHost: h\r\nTransfer-Encoding: chunked\r\n\r\n");
            let began = Instant::now();
            say(&mut to, head.as_bytes()).await;
            while to.write_all(chunk.as_bytes()).await.is_ok() {
                assert!(since(began) < 30_000, "{path}");
            }
            task.await.unwrap();
            let answer = reading.await.unwrap();
            if path == "/refuse" {
                assert!(answer.starts_with("HTTP/1.1 403 "), "{answer}");
            } else {
                assert_eq!(answer, "");
                assert_eq!(*saw.ended.lock().unwrap(), [Some(Ended::TooSlow)]);
            }
        }
    });
}

#[test]
fn the_time_for_a_body_is_asked_of_the_clock_where_it_is_all_there() {
    within(running(), async {
        let limits = Limits {
            least: Duration::ZERO,
            rate: u64::MAX,
            linger: Duration::ZERO,
            ..Limits::default()
        };
        // a large body a route reads, all of it sent at once
        let (door, saw) = door_with(Listener::Main, limits.clone());
        let (mut client, task) = joined(&door, 1 << 20);
        let body = "b".repeat(100_000);
        let head = "POST /a HTTP/1.1\r\nHost: h\r\nContent-Length: 100000\r\n\r\n";
        say(&mut client, format!("{head}{body}").as_bytes()).await;
        assert_eq!(rest(&mut client).await, "");
        task.await.unwrap();
        assert_eq!(*saw.ended.lock().unwrap(), [Some(Ended::TooSlow)]);
        // one refused unread is not waited for past its time, there or not
        let (door, saw) = door_with(Listener::Main, limits);
        let (mut client, _) = joined(&door, 1 << 20);
        let head = "POST /refuse HTTP/1.1\r\nHost: h\r\nContent-Length: 100000\r\n\r\n";
        say(&mut client, format!("{head}{body}{CLOSING}").as_bytes()).await;
        let answer = rest(&mut client).await;
        assert!(answer.starts_with("HTTP/1.1 403 "), "{answer}");
        assert!(!answer.contains("/after"), "{answer}");
        assert_eq!(saw.answered(), 1);
    });
}

#[test]
fn whatever_answers_a_chunked_request_closes_its_connection() {
    within(stopped(), async {
        let chunked = |start: &str, body: &str| {
            format!("{start} HTTP/1.1\r\nHost: h\r\nTransfer-Encoding: chunked\r\n\r\n{body}")
        };
        // the redirect, a route's answer, one refused unread, a body that broke off, a route that fails
        let cases = [
            (Listener::Https, chunked("GET /s", "0\r\n\r\n"), "302"),
            (Listener::Main, chunked("POST /a", "0\r\n\r\n"), "200"),
            (Listener::Main, chunked("POST /refuse", "0\r\n\r\n"), "403"),
            (Listener::Main, chunked("POST /a", "zz\r\n"), "400"),
            (Listener::Main, chunked("POST /panic", "0\r\n\r\n"), "500"),
        ];
        for (which, sent, status) in cases {
            // a next head, and silence
            for next in ["GET /a HTTP/1.1\r\nHost: h\r\n\r\n", ""] {
                let (door, saw) = door(which);
                let (mut client, _) = joined(&door, 1 << 20);
                say(&mut client, sent.as_bytes()).await;
                let answer = until(&mut client, "\r\n\r\n").await;
                assert!(
                    answer.starts_with(&format!("HTTP/1.1 {status} ")),
                    "{answer}"
                );
                assert!(answer.contains("\r\nconnection: close\r\n"), "{answer}");
                let before = saw.answered();
                let began = Instant::now();
                say(&mut client, next.as_bytes()).await;
                assert!(!rest(&mut client).await.contains("HTTP/1.1"), "{status}");
                assert!(since(began) < 1000, "{status}: {} ms", since(began));
                assert_eq!(saw.answered(), before, "{status}");
            }
        }
    });
}

/// A client's end of a connection: plain, or under TLS
trait Ends: AsyncRead + AsyncWrite + Unpin + Send {}
impl<T: AsyncRead + AsyncWrite + Unpin + Send> Ends for T {}

/// A server's TLS and a client's that trusts it, made now
fn certified() -> (Arc<ServerConfig>, Arc<ClientConfig>) {
    let made = rcgen::generate_simple_self_signed(vec!["localhost".to_owned()]).sure();
    let crypto = Arc::new(rustls::crypto::aws_lc_rs::default_provider());
    let key = PrivateKeyDer::from(PrivatePkcs8KeyDer::from(made.signing_key.serialize_der()));
    let serving = ServerConfig::builder_with_provider(crypto.clone())
        .with_safe_default_protocol_versions()
        .sure()
        .with_no_client_auth()
        .with_single_cert(vec![made.cert.der().clone()], key)
        .sure();
    let mut roots = RootCertStore::empty();
    roots.add(made.cert.der().clone()).sure();
    let trusting = ClientConfig::builder_with_provider(crypto)
        .with_safe_default_protocol_versions()
        .sure()
        .with_root_certificates(roots)
        .with_no_client_auth();
    (Arc::new(serving), Arc::new(trusting))
}

/// A client that takes nothing for a while near its answer's end, longer than a kept connection may be silent
#[test]
fn an_answer_taken_slowly_arrives_whole() {
    const LARGE: usize = 200_000;
    within(running(), async {
        let limits = Limits {
            head: Duration::from_millis(600),
            idle: Duration::from_millis(300),
            ..Limits::default()
        };
        let (serving, trusting) = certified();
        let paths = [
            "/large".to_owned(),
            format!("/reader?has={LARGE}&says={LARGE}"),
            format!("/writes?pieces={}", LARGE / 6),
        ];
        let mut all = Vec::new();
        for path in &paths {
            for tls in [false, true] {
                for kept in [false, true] {
                    let routes = Arc::new(Routes(Arc::default()));
                    let door = Door::new(
                        Listener::Main,
                        tls.then(|| serving.clone()),
                        Arc::new(front()),
                        routes,
                        limits.clone(),
                        &Pool::new(&limits),
                    );
                    let (client, _) = joined(&Arc::new(door), 1024);
                    let (path, trusting) = (path.clone(), trusting.clone());
                    all.push(tokio::spawn(async move {
                        let mut client: Box<dyn Ends> = if tls {
                            let name = ServerName::try_from("localhost").unwrap();
                            let connected =
                                TlsConnector::from(trusting).connect(name, client).await;
                            Box::new(connected.unwrap())
                        } else {
                            Box::new(client)
                        };
                        let close = if kept { "" } else { "Connection: close\r\n" };
                        let get = format!("GET {path} HTTP/1.1\r\nHost: h\r\n{close}\r\n");
                        say(&mut client, get.as_bytes()).await;
                        let length = if path == "/large" { 1 << 20 } else { LARGE };
                        let mut got = vec![0; length - 40_000];
                        client.read_exact(&mut got).await.unwrap();
                        sleep(Duration::from_secs(1)).await;
                        let head = got.windows(4).position(|w| w == b"\r\n\r\n").unwrap() + 4;
                        let whole = |got: &[u8]| {
                            if path.starts_with("/writes") {
                                got.ends_with(b"end\r\n0\r\n\r\n")
                            } else {
                                got.len() >= head + length
                            }
                        };
                        let mut more = [0; 4096];
                        while !whole(&got) {
                            let some = client.read(&mut more).await.unwrap_or(0);
                            assert!(some > 0, "{path} {tls} {kept}: cut at {}", got.len());
                            got.extend(more.iter().take(some));
                        }
                        if kept {
                            say(&mut client, CLOSING.as_bytes()).await;
                            let after = until(&mut client, "Get /after").await;
                            assert!(after.contains("Get /after"), "{path} {tls}: {after}");
                        }
                    }));
                }
            }
        }
        for one in all {
            one.await.unwrap();
        }
    });
}

/// An answer small enough to be taken in hand whole before any of it is written
#[test]
fn a_small_answer_taken_late_arrives_whole() {
    within(running(), async {
        let limits = Limits {
            head: Duration::from_millis(600),
            idle: Duration::from_millis(300),
            ..Limits::default()
        };
        let (door, _) = door_with(Listener::Main, limits);
        for close in ["Connection: close\r\n", ""] {
            let (mut client, _) = joined(&door, 1024);
            let get =
                format!("GET /reader?has=30000&says=30000 HTTP/1.1\r\nHost: h\r\n{close}\r\n");
            say(&mut client, get.as_bytes()).await;
            sleep(Duration::from_secs(1)).await;
            let answer = rest(&mut client).await;
            let body = answer.split_once("\r\n\r\n").map(|(_, body)| body.len());
            assert_eq!(body, Some(30_000), "{close}");
        }
    });
}

/// A large body of which almost nothing is sent
const UNSENT: &[u8] =
    b"POST /a?cap=100000000 HTTP/1.1\r\nHost: h\r\nContent-Length: 100000\r\n\r\nsome";

fn all_open(limits: Limits, pool: &Pool) -> (Running, Arc<Saw>, watch::Sender<bool>) {
    let saw = Arc::new(Saw::default());
    let (tell, stop) = watch::channel(false);
    let places = Places {
        main: here(),
        https: here().map(|at| (at, certified().0)),
        sharing: here().map(|at| (at, None)),
        receiver: here(),
        ..Places::default()
    };
    let routes = Arc::new(Routes(saw.clone()));
    let running = listen::listen(places, routes, limits, pool, stop).sure();
    (running, saw, tell)
}

#[test]
fn with_every_place_for_a_transfer_held_the_rest_is_answered() {
    within(running(), async {
        let limits = Limits {
            threads: 3,
            transfers: 2,
            ..Limits::default()
        };
        let pool = Pool::new(&limits);
        let (listening, saw, _tell) = all_open(limits, &pool);
        let main = listening.at(Listener::Main).unwrap();
        // two bodies that stop coming
        let mut held = Vec::new();
        for _ in 0..2 {
            let mut one = dialled(main).await;
            say(&mut one, UNSENT).await;
            held.push(one);
        }
        till(|| saw.answered() == 2).await;
        // an answer written as it is made waits for a place of its own kind, and so does a third body
        let mut writes = dialled(main).await;
        say(
            &mut writes,
            b"GET /writes?pieces=10000000 HTTP/1.1\r\nHost: h\r\n\r\n",
        )
        .await;
        let mut third = dialled(main).await;
        say(&mut third, UNSENT).await;
        let mut chunked = dialled(main).await;
        say(&mut chunked, CHUNKED.as_bytes()).await;
        say(&mut chunked, &chunk(70_000)).await;
        sleep(Duration::from_millis(200)).await;
        assert_eq!(saw.answered(), 3);
        for which in [Listener::Main, Listener::Sharing, Listener::Receiver] {
            let mut plain = dialled(listening.at(which).unwrap()).await;
            say(&mut plain, GET).await;
            let answer = until(&mut plain, "body=").await;
            assert!(answer.contains("Get /a"), "{which:?}");
        }
    });
}

const CHUNKED: &str =
    "POST /a?cap=100000000 HTTP/1.1\r\nHost: h\r\nTransfer-Encoding: chunked\r\n\r\n";

/// One chunk of `size` bytes, and no end
fn chunk(size: usize) -> Vec<u8> {
    format!("{size:x}\r\n{}\r\n", "c".repeat(size)).into_bytes()
}

const LARGE_UNSENT: &str = "Host: h\r\nContent-Length: 100000\r\n\r\n";

fn assert_busy(answer: &str) {
    assert!(
        answer.starts_with("HTTP/1.1 503 Service Unavailable\r\n"),
        "{answer}"
    );
    assert!(answer.contains("\r\nretry-after: 1\r\n"), "{answer}");
    assert!(answer.contains("\r\nconnection: close\r\n"), "{answer}");
}

/// Connections whose bodies stop coming, once their routes have them
async fn holding(door: &Arc<Door>, saw: &Saw, of: usize) -> Vec<DuplexStream> {
    let mut held = Vec::new();
    for _ in 0..of {
        let (mut client, _) = joined(door, 1 << 20);
        say(&mut client, UNSENT).await;
        held.push(client);
    }
    till(|| saw.answered() == of).await;
    held
}

#[test]
fn with_every_place_for_a_transfer_held_a_wait_for_one_ends() {
    within(running(), async {
        let limits = Limits {
            transfers: 2,
            transfer_wait: Duration::from_millis(500),
            linger: Duration::from_millis(500),
            ..Limits::default()
        };
        let (door, saw) = door_with(Listener::Main, limits);
        let held = holding(&door, &saw, 2).await;
        let in_time = |began: Instant| assert!(since(began) < 10_000, "{}", since(began));

        // a large body its route would refuse, none of it sent
        let refused = format!("POST /refuse HTTP/1.1\r\n{LARGE_UNSENT}");
        let began = Instant::now();
        let (mut client, task) = joined(&door, 1 << 20);
        say(&mut client, refused.as_bytes()).await;
        assert_busy(&rest(&mut client).await);
        assert!(since(began) >= 400, "{}", since(began));
        task.await.sure();
        in_time(began);
        // the same, and the client goes
        let began = Instant::now();
        let (mut client, task) = joined(&door, 1 << 20);
        say(&mut client, refused.as_bytes()).await;
        sleep(Duration::from_millis(50)).await;
        drop(client);
        task.await.sure();
        in_time(began);
        // a chunked body past what is read ahead
        let began = Instant::now();
        let (mut client, task) = joined(&door, 1 << 20);
        say(&mut client, CHUNKED.as_bytes()).await;
        say(&mut client, &chunk(70_000)).await;
        assert_busy(&rest(&mut client).await);
        task.await.sure();
        in_time(began);
        assert_eq!(saw.answered(), 2);

        // an answer written as it is made is told so before any status of its own
        let writes = b"GET /writes HTTP/1.1\r\nHost: h\r\n\r\n";
        let began = Instant::now();
        let (mut client, task) = joined(&door, 1 << 20);
        say(&mut client, writes).await;
        assert_busy(&rest(&mut client).await);
        task.await.sure();
        in_time(began);
        // and those whose clients go are let go with them
        let began = Instant::now();
        let mut gone = Vec::new();
        for _ in 0..200 {
            let (mut client, task) = joined(&door, 1 << 20);
            say(&mut client, writes).await;
            gone.push(task);
        }
        for task in gone {
            task.await.sure();
        }
        in_time(began);

        // an ordinary request is answered, and one that asks for the head alone takes no place
        let answer = exchange(&door, CLOSING.as_bytes()).await;
        assert!(answer.starts_with("HTTP/1.1 200 "), "{answer}");
        let head = b"HEAD /writes HTTP/1.1\r\nHost: h\r\nConnection: close\r\n\r\n";
        let answer = exchange(&door, head).await;
        assert!(answer.starts_with("HTTP/1.1 200 "), "{answer}");

        // the places come free: nothing was left waiting for one
        drop(held);
        sleep(Duration::from_millis(500)).await;
        assert_eq!(saw.written(), 0);
        let answer = exchange(
            &door,
            b"GET /writes HTTP/1.1\r\nHost: h\r\nConnection: close\r\n\r\n",
        )
        .await;
        assert!(answer.ends_with("end\r\n0\r\n\r\n"), "{answer}");
        assert_eq!(saw.written(), 1);
    });
}

#[test]
fn answers_of_clients_that_go_leave_the_queue_for_a_place() {
    within(running(), async {
        let limits = Limits {
            transfers: 1,
            transfer_wait: LONGEST,
            ..Limits::default()
        };
        let (door, saw) = door_with(Listener::Main, limits);
        let held = holding(&door, &saw, 1).await;
        let began = Instant::now();
        let mut gone = Vec::new();
        for _ in 0..50 {
            let (mut client, task) = joined(&door, 1 << 20);
            say(&mut client, b"GET /writes HTTP/1.1\r\nHost: h\r\n\r\n").await;
            gone.push(task);
        }
        for task in gone {
            task.await.sure();
        }
        assert!(since(began) < 10_000, "{}", since(began));
        drop(held);
        sleep(Duration::from_millis(200)).await;
        assert_eq!(saw.written(), 0);
    });
}

#[test]
fn an_answer_waiting_for_a_thread_is_given_up_with_its_client() {
    within(running(), async {
        let limits = Limits {
            threads: 1,
            least: Duration::from_millis(500),
            write_rate: u64::MAX,
            ..Limits::default()
        };
        const GATED: &[u8] =
            b"GET /writes?pieces=50000&gate=1 HTTP/1.1\r\nHost: h\r\nConnection: close\r\n\r\n";
        for stays in [false, true] {
            let (door, saw) = door_with(Listener::Main, limits.clone());
            let (mut client, task) = joined(&door, 1024);
            say(&mut client, GATED).await;
            till(|| saw.answered() == 1).await;
            // next in line for the one thread
            let (mut held, _) = joined(&door, 1 << 20);
            say(&mut held, HOLD).await;
            sleep(Duration::from_millis(100)).await;
            saw.open();
            till(|| saw.answered() == 2).await;
            let head = until(&mut client, "\r\n\r\n").await;
            assert!(head.starts_with("HTTP/1.1 200 "), "{head}");
            if stays {
                // the answer's time is for writing it, not for waiting here
                sleep(Duration::from_millis(1000)).await;
                saw.free();
                let body = rest(&mut client).await;
                assert!(body.ends_with("end\r\n0\r\n\r\n"), "{}", body.len());
                assert_eq!(saw.written(), 1);
            } else {
                drop(client);
                task.await.sure();
                sleep(Duration::from_millis(200)).await;
                saw.free();
                until(&mut held, "held").await;
                let answer = exchange(&door, CLOSING.as_bytes()).await;
                assert!(answer.starts_with("HTTP/1.1 200 "), "{answer}");
                sleep(Duration::from_millis(200)).await;
                assert_eq!(saw.written(), 0);
            }
        }
    });
}

#[test]
fn an_answers_time_starts_once_it_has_its_place() {
    within(running(), async {
        let limits = Limits {
            transfers: 1,
            least: Duration::from_millis(600),
            write_rate: u64::MAX,
            ..Limits::default()
        };
        let (door, saw) = door_with(Listener::Main, limits);
        let held = holding(&door, &saw, 1).await;
        let (mut client, _) = joined(&door, 1024);
        say(
            &mut client,
            b"GET /writes?pieces=50000 HTTP/1.1\r\nHost: h\r\nConnection: close\r\n\r\n",
        )
        .await;
        sleep(Duration::from_millis(1200)).await;
        drop(held);
        let answer = rest(&mut client).await;
        assert!(answer.starts_with("HTTP/1.1 200 "), "{answer}");
        assert!(answer.ends_with("end\r\n0\r\n\r\n"), "{}", answer.len());
    });
}

#[test]
fn a_large_requests_answer_keeps_its_place() {
    within(running(), async {
        let limits = Limits {
            transfers: 1,
            ..Limits::default()
        };
        let (door, saw) = door_with(Listener::Main, limits);
        let (mut first, _) = joined(&door, 1 << 20);
        let sent = format!("POST /writes?gate=1 HTTP/1.1\r\n{LARGE_UNSENT}");
        say(&mut first, sent.as_bytes()).await;
        till(|| saw.answered() == 1).await;
        // one more that wants the place, and waits for it
        let (mut second, _) = joined(&door, 1 << 20);
        say(&mut second, UNSENT).await;
        sleep(Duration::from_millis(100)).await;
        saw.open();
        let answer = until(&mut first, "end\r\n0\r\n\r\n").await;
        assert!(answer.starts_with("HTTP/1.1 200 "), "{answer}");
    });
}

#[test]
fn an_answer_taken_at_a_fair_pace_has_longer() {
    within(running(), async {
        let limits = Limits {
            least: Duration::from_millis(1000),
            write_rate: 16 * 1024,
            ..Limits::default()
        };
        let (door, _) = door_with(Listener::Main, limits);
        let (mut client, _) = joined(&door, 16 * 1024);
        say(
            &mut client,
            b"GET /writes?pieces=70000 HTTP/1.1\r\nHost: h\r\nConnection: close\r\n\r\n",
        )
        .await;
        let began = Instant::now();
        let mut all = Vec::new();
        let mut some = vec![0; 16 * 1024];
        loop {
            sleep(Duration::from_millis(100)).await;
            match client.read(&mut some).await {
                Ok(0) | Err(_) => break,
                Ok(count) => all.extend(some.iter().take(count)),
            }
        }
        assert!(since(began) > 2000, "{}", since(began));
        assert!(all.ends_with(b"end\r\n0\r\n\r\n"), "{}", all.len());
    });
}

#[test]
fn a_network_may_be_written_with_its_mask() {
    let said = [(FOR, "203.0.113.7")];
    let believed = |trusted: &Trusted| seen(trusted, "10.1.2.3", &said).0 == "203.0.113.7";
    for value in [
        "10.0.0.0/255.0.0.0",
        "10.0.0.0/0.255.255.255",
        "10.0.0.0/08",
        "10.1.2.3/255.255.255.255",
    ] {
        assert!(believed(&Trusted::proxies(value)), "{value}");
        assert!(believed(&Trusted::receiver(value)), "{value}");
        assert!(believed(&Trusted::sharing(value)), "{value}");
    }
    for value in [
        "10.0.0.0/+8",
        "10.0.0.0/ 8",
        "10.0.0.0/",
        "10.0.0.0/255.0.255.0",
        "10.0.0.0/255.000.000.000",
        "10.0.0.0/255.0.0.0/8",
        "::ffff:10.0.0.0/255.0.0.0",
    ] {
        assert!(!believed(&Trusted::proxies(value)), "{value}");
        assert!(!believed(&Trusted::receiver(value)), "{value}");
        assert!(!believed(&Trusted::sharing(value)), "{value}");
    }
    // host bits past the mask: only the sharing port's list takes them
    let odd = "10.0.0.5/255.0.0.0";
    assert!(!believed(&Trusted::proxies(odd)) && !believed(&Trusted::receiver(odd)));
    assert!(believed(&Trusted::sharing(odd)));
}

#[test]
fn a_listed_address_may_name_its_interface() {
    let said = [(FOR, "203.0.113.7")];
    let believed = |trusted: &Trusted| seen(trusted, "fe80::1", &said).0 == "203.0.113.7";
    for value in ["fe80::1%eth0/128", "fe80::%z/64"] {
        assert!(believed(&Trusted::proxies(value)), "{value}");
        assert!(believed(&Trusted::receiver(value)), "{value}");
        assert!(believed(&Trusted::sharing(value)), "{value}");
    }
    // an address alone with one: the main listener's list compares it as written
    let alone = "fe80::1%eth0";
    assert!(!believed(&Trusted::proxies(alone)));
    assert!(believed(&Trusted::receiver(alone)));
    assert!(believed(&Trusted::sharing(alone)));
    for value in ["fe80::1%", "fe80::1%a%b", "10.0.0.1%eth0"] {
        assert!(!believed(&Trusted::receiver(value)), "{value}");
        assert!(!believed(&Trusted::sharing(value)), "{value}");
    }
    let four = seen(&Trusted::receiver("10.0.0.1%eth0"), "10.0.0.1", &said);
    assert_eq!(four.0, "10.0.0.1");
}

#[test]
fn the_sharing_port_has_places_of_its_own_and_two_calls_share_a_pool() {
    within(running(), async {
        let limits = Limits {
            threads: 1,
            ..Limits::default()
        };
        let pool = Pool::new(&limits);
        let (first, saw, _tell) = all_open(limits.clone(), &pool);
        let (second, _, _tell_too) = all_open(limits, &pool);
        let mut held = dialled(first.at(Listener::Main).unwrap()).await;
        say(&mut held, HOLD).await;
        till(|| saw.answered() == 1).await;
        let mut sharing = dialled(first.at(Listener::Sharing).unwrap()).await;
        say(&mut sharing, GET).await;
        assert!(until(&mut sharing, "body=").await.contains("Get /a"));
        let mut other = dialled(second.at(Listener::Main).unwrap()).await;
        say(&mut other, GET).await;
        let soon = Duration::from_millis(300);
        let waiting = tokio::time::timeout(soon, until(&mut other, "body="));
        assert!(waiting.await.is_err());
        saw.free();
        assert!(until(&mut other, "body=").await.contains("Get /a"));
    });
}

#[test]
fn a_bodys_time_starts_once_it_has_its_place() {
    within(running(), async {
        let limits = Limits {
            transfers: 1,
            least: Duration::from_millis(600),
            rate: u64::MAX,
            ..Limits::default()
        };
        let pool = Pool::new(&limits);
        let (listening, saw, _tell) = all_open(limits, &pool);
        let main = listening.at(Listener::Main).unwrap();
        let mut first = dialled(main).await;
        say(
            &mut first,
            b"POST /hold HTTP/1.1\r\nHost: h\r\nContent-Length: 100000\r\n\r\n",
        )
        .await;
        till(|| saw.answered() == 1).await;
        let mut second = dialled(main).await;
        let body = "b".repeat(100_000);
        let sent = format!("POST /a HTTP/1.1\r\nHost: h\r\nContent-Length: 100000\r\n\r\n{body}");
        say(&mut second, sent.as_bytes()).await;
        sleep(Duration::from_millis(1200)).await;
        saw.free();
        let answer = until(&mut second, "body=").await;
        assert!(answer.contains("length=100000 "), "{answer}");
    });
}

#[test]
fn an_answer_written_as_it_is_made_has_a_time_for_the_whole() {
    within(running(), async {
        let limits = Limits {
            least: Duration::from_millis(500),
            write_rate: u64::MAX,
            transfers: 1,
            ..Limits::default()
        };
        let (door, _) = door_with(Listener::Main, limits);
        let get = b"GET /writes?pieces=10000000 HTTP/1.1\r\nHost: h\r\n\r\n";
        // one taken a little at a time, and one not taken at all: each ends, and gives up its place
        for taken in [true, false] {
            let (mut client, task) = joined(&door, 1024);
            say(&mut client, get).await;
            let began = Instant::now();
            let mut some = [0; 1024];
            while !task.is_finished() && since(began) < 20_000 {
                if taken {
                    match client.read(&mut some).await {
                        Ok(_) | Err(_) => {}
                    }
                }
                sleep(Duration::from_millis(50)).await;
            }
            assert!(task.is_finished(), "{taken}");
        }
        let sent = b"GET /writes HTTP/1.1\r\nHost: h\r\nConnection: close\r\n\r\n";
        let answer = exchange(&door, sent).await;
        assert!(answer.ends_with("end\r\n0\r\n\r\n"), "{answer}");
    });
}

#[test]
fn a_body_may_be_held_to_a_pace_by_what_has_arrived() {
    within(running(), async {
        let limits = Limits {
            arrived: Some(Duration::from_millis(400)),
            rate: 1000,
            whole: 0,
            ..Limits::default()
        };
        let head = |path: &str| {
            format!("POST {path} HTTP/1.1\r\nHost: h\r\nContent-Length: 100000000\r\n\r\n")
        };
        for (path, answered) in [("/keep", true), ("/a?cap=1000000000", false)] {
            let (door, saw) = door_with(Listener::Receiver, limits.clone());
            let (mut client, _) = joined(&door, 1 << 20);
            let began = Instant::now();
            // 500 bytes are half a second more
            let sent = format!("{}{}", head(path), "x".repeat(500));
            say(&mut client, sent.as_bytes()).await;
            let answer = rest(&mut client).await;
            let took = since(began);
            assert!((850..10_000).contains(&took), "{path}: {took}");
            if answered {
                assert!(answer.starts_with("HTTP/1.1 408 "), "{answer}");
                assert!(answer.contains("\r\nconnection: close\r\n"), "{answer}");
                assert!(answer.ends_with("slow"), "{answer}");
            } else {
                assert_eq!(answer, "");
                assert_eq!(*saw.ended.lock().unwrap(), [Some(Ended::TooSlow)]);
            }
        }
        // a part that does not come is too slow as well, and the connection is not kept for the rest
        let stalled = Limits {
            part: Duration::from_millis(400),
            whole: 0,
            ..Limits::default()
        };
        let (door, _) = door_with(Listener::Receiver, stalled);
        let (mut client, _) = joined(&door, 1 << 20);
        let began = Instant::now();
        say(&mut client, head("/keep").as_bytes()).await;
        let answer = rest(&mut client).await;
        assert!(answer.starts_with("HTTP/1.1 408 "), "{answer}");
        assert!(since(began) < 10_000, "{}", since(began));
        // with nothing read ahead, a route is asked before any of a chunked body has come
        let (door, saw) = door_with(Listener::Receiver, limits);
        let sent = "POST /refuse HTTP/1.1\r\nHost: h\r\nTransfer-Encoding: chunked\r\n\r\n";
        let (mut client, _) = joined(&door, 1 << 20);
        say(&mut client, sent.as_bytes()).await;
        let answer = until(&mut client, "\r\n\r\nno").await;
        assert!(answer.starts_with("HTTP/1.1 403 "), "{answer}");
        assert_eq!(saw.answered(), 1);
    });
}

#[test]
fn the_receiver_counts_by_its_own_proxies() {
    let mine = Trusted::receiver(" 10.0.0.5, 192.0.2.0/24, 10.0.0.9/8, 0.0.0.0/0, *, ::/0");
    let from = |peer: &str, chain: &str| seen(&mine, peer, &[(FOR, chain), (PROTO, "https")]);
    // the last that is no proxy; no scheme is said
    assert_eq!(
        from("10.0.0.5", "198.51.100.1, 203.0.113.7, 192.0.2.9"),
        ("203.0.113.7".to_owned(), false)
    );
    // a mapped address counts as itself, and a scope is dropped
    assert_eq!(from("10.0.0.5", "::ffff:203.0.113.7").0, "203.0.113.7");
    assert_eq!(from("::ffff:10.0.0.5", "203.0.113.7").0, "203.0.113.7");
    assert_eq!(from("10.0.0.5", "fe80::1%eth0").0, "fe80::1");
    // every one a proxy, or an entry that is no address: the peer's
    for chain in [
        "192.0.2.1, 10.0.0.5",
        "203.0.113.7, x",
        "203.0.113.7,",
        "203.0.113.7:80",
        "",
    ] {
        assert_eq!(from("10.0.0.5", chain).0, "10.0.0.5", "{chain}");
    }
    // anyone else: a network with host bits set, and every address, are left out
    assert_eq!(from("10.0.0.6", "203.0.113.7").0, "10.0.0.6");
    let peer: IpAddr = "10.0.0.5".parse().unwrap();
    let said = headers(&[("host", "h"), ("x-forwarded-host", "x.example")]);
    assert_eq!(client(peer, &said, &mine).host, "h");
}

#[test]
fn an_ipv4_client_of_an_ipv6_socket_is_its_ipv4_address() {
    within(stopped(), async {
        let (door, _) = door(Listener::Https);
        let (mut client, server) = tokio::io::duplex(1 << 20);
        tokio::spawn(async move {
            let (_keep, stop) = watch::channel(false);
            conn::serve(server, "::ffff:10.0.0.9".parse().sure(), door, stop).await;
        });
        say(&mut client, CLOSING.as_bytes()).await;
        let answer = rest(&mut client).await;
        assert!(answer.contains("ip=10.0.0.9 peer=10.0.0.9 "), "{answer}");
    });
}

#[test]
fn an_address_that_cannot_be_had_is_named() {
    within(running(), async {
        let (listening, _, _tell) = opened(Limits::default());
        let at = listening.at(Listener::Main).unwrap();
        let cases = [
            (
                "main",
                Places {
                    main: Some(at),
                    ..Places::default()
                },
            ),
            (
                "HTTPS",
                Places {
                    main: here(),
                    https: Some((at, certified().0)),
                    ..Places::default()
                },
            ),
            (
                "sharing",
                Places {
                    sharing: Some((at, None)),
                    ..Places::default()
                },
            ),
            (
                "phone receiver",
                Places {
                    receiver: Some(at),
                    ..Places::default()
                },
            ),
        ];
        for (name, places) in cases {
            let limits = Limits::default();
            let pool = Pool::new(&limits);
            let (_tell, stop) = watch::channel(false);
            let routes = Arc::new(Routes(Arc::default()));
            let refused = listen::listen(places, routes, limits, &pool, stop);
            let refused = refused.err().unwrap();
            assert_eq!(refused.kind(), std::io::ErrorKind::AddrInUse);
            let said = refused.to_string();
            let start = format!("The {name} listener can't open {at}: ");
            assert!(said.starts_with(&start), "{said}");
        }
    });
}

#[test]
fn connections_turned_away_are_told_of_once_a_minute() {
    // on one thread, where tokio's clock can be moved on
    let runtime = tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .unwrap();
    within(runtime, async {
        let told = Arc::new(Mutex::new(Vec::new()));
        let heard = told.clone();
        let limits = Limits {
            connections: 1,
            head: Duration::from_secs(3600),
            ..Limits::default()
        };
        let places = Places {
            main: here(),
            told: Some(Arc::new(move |trouble| heard.lock().sure().push(trouble))),
            ..Places::default()
        };
        let (_tell, stop) = watch::channel(false);
        let pool = Pool::new(&limits);
        let routes = Arc::new(Routes(Arc::default()));
        let listening = listen::listen(places, routes, limits, &pool, stop).unwrap();
        let at = listening.at(Listener::Main).unwrap();
        let _kept = dialled(at).await;
        let turned_away = async || {
            let mut one = dialled(at).await;
            assert_eq!(rest(&mut one).await, "");
        };
        turned_away().await;
        turned_away().await;
        assert_eq!(*told.lock().unwrap(), [Trouble::Full(Listener::Main)]);
        tokio::time::pause();
        tokio::time::advance(Duration::from_secs(61)).await;
        tokio::time::resume();
        turned_away().await;
        assert_eq!(told.lock().unwrap().len(), 2);
    });
}
