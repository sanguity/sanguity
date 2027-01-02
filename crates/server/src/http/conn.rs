//! One connection: its head and body read with their deadlines, its answer written. hyper reads and writes HTTP; what
//! it is given is watched here, where a head is held to one reading and every wait has its end

use std::future::Future;
use std::io::{self, Read, Write};
use std::net::IpAddr;
use std::pin::Pin;
use std::sync::{Arc, Mutex, MutexGuard, PoisonError};
use std::task::{Context, Poll, Waker};
use std::time::Duration;

use bytes::{Bytes, BytesMut};
use http::header::{
    CACHE_CONTROL, CONNECTION, CONTENT_LENGTH, CONTENT_TYPE, EXPECT, RETRY_AFTER,
    STRICT_TRANSPORT_SECURITY, TRANSFER_ENCODING, X_CONTENT_TYPE_OPTIONS,
};
use http::{HeaderMap, HeaderName, HeaderValue, Response, StatusCode};
use http_body_util::BodyExt;
use hyper::body::{Body, Frame, Incoming, SizeHint};
use hyper::server::conn::http1;
use hyper::service::service_fn;
use hyper_util::rt::TokioIo;
use pycompat::text::lower;
use rustls::ServerConfig;
use tokio::io::{AsyncRead, AsyncWrite, ReadBuf};
use tokio::runtime::Handle;
use tokio::sync::{Notify, OwnedSemaphorePermit, Semaphore, mpsc, watch};
use tokio::time::{Instant, Sleep, sleep, timeout_at};
use tokio_rustls::TlsAcceptor;

use crate::http::listen::{Answer, Front, Limits, Pool, Rooms};
use crate::http::reply::{Reply, Sent, Writing};
use crate::http::req::{Listener, M, Query, Req, unquote};
use crate::http::{base, forwarded, forwarded::Trusted};

/// What hyper holds of a connection that it has read and not given out, and of one it writes
const BUFFER: usize = 64 * 1024;
/// A piece of an answer that is read or written
const PIECE: usize = 64 * 1024;
/// The header lines a head may have, as many as uvicorn is known to read
const HEADER_LINES: usize = 150;
/// What hyper is given in place of a head that is refused: it answers 400 and closes
const REFUSED: &[u8] = b"\0\r\n\r\n";
/// The headers of a page, where an answer of a listener reached directly sets none of its own (`nginx.conf`'s)
const PAGE_HEADERS: [(&str, &str); 6] = [
    ("cache-control", "no-store"),
    (
        "content-security-policy",
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; \
         frame-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
    ),
    ("x-content-type-options", "nosniff"),
    ("referrer-policy", "no-referrer"),
    ("x-frame-options", "DENY"),
    ("x-robots-tag", "noindex, nofollow"),
];
const HSTS: &str = "max-age=31536000";

/// Why a body did not all arrive
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Ended {
    /// It passed the most it may be: 413
    TooMuch,
    /// The client stopped sending, or went: 400
    BrokeOff,
    /// It came too slowly: the connection is closed
    TooSlow,
}

impl Ended {
    fn error(self) -> io::Error {
        io::Error::from(match self {
            Ended::TooMuch => io::ErrorKind::FileTooLarge,
            Ended::BrokeOff => io::ErrorKind::UnexpectedEof,
            Ended::TooSlow => io::ErrorKind::TimedOut,
        })
    }
}

/// A request's body as it arrives. It is read as any reader, `Ok(0)` once it has all come; an error says it did not,
/// of the kind `FileTooLarge`, `UnexpectedEof` or `TimedOut`, and [`BodyReader::ended`] keeps why. The connection asks
/// that once the route has answered, and where it says something the connection answers by it, whatever the route
/// answered. Nothing is read until a cap is set
#[derive(Default)]
pub struct BodyReader {
    most: u64,
    ended: Option<Ended>,
    /// The length the client said
    declared: Option<u64>,
    /// How much has arrived
    arrived: u64,
    /// Arrived, and not read yet
    held: Bytes,
    /// What is still to come
    rest: Option<Rest>,
    /// The route answers a body that comes too slowly
    keeps: bool,
}

/// The part of a body that has not arrived
struct Rest {
    body: Incoming,
    /// On the thread that reads it
    runtime: Option<Handle>,
    began: Instant,
    part: Duration,
    least: Duration,
    rate: u64,
    /// The time goes by what has arrived, from this much
    arrived: Option<Duration>,
    got: u64,
    /// It has been asked for: a client waiting to be told to send it has been
    asked: bool,
}

impl Rest {
    /// When a body of at most `most` bytes has to have all come
    fn by(&self, most: u64) -> Instant {
        let (first, bytes) = match self.arrived {
            Some(first) => (first, self.got),
            None => (self.least, most),
        };
        // in thousandths: a rule by what has arrived gains with each part
        let more = u128::from(bytes) * 1000 / u128::from(self.rate.max(1));
        let more = Duration::from_millis(u64::try_from(more).unwrap_or(u64::MAX));
        self.began + first.saturating_add(more)
    }

    /// The next of it: none once it has all come
    async fn next(&mut self, most: u64) -> Result<Option<Bytes>, Ended> {
        self.asked = true;
        let (now, whole) = (Instant::now(), self.by(most));
        // asked of the clock too: data that is always there would never let a wait end
        if now >= whole {
            return Err(Ended::TooSlow);
        }
        let by = whole.min(now + self.part);
        loop {
            match timeout_at(by, self.body.frame()).await {
                Err(_) => return Err(Ended::TooSlow),
                Ok(None) => return Ok(None),
                Ok(Some(Err(_))) => return Err(Ended::BrokeOff),
                // what follows a chunked body's end is read past
                Ok(Some(Ok(frame))) => {
                    if let Ok(data) = frame.into_data() {
                        self.got = self.got.saturating_add(data.len() as u64);
                        return Ok(Some(data));
                    }
                }
            }
        }
    }
}

impl BodyReader {
    /// Sets the most bytes it may be. Until then it is none: a body read or said to be any longer is 413. A route
    /// that reads nothing need set nothing
    pub fn cap(&mut self, most: u64) {
        self.most = most;
    }

    /// Where it comes too slowly, the route's own answer is sent, and the connection closed after it
    pub fn answer_if_slow(&mut self) {
        self.keeps = true;
    }

    /// The most bytes it may be
    pub fn most(&self) -> u64 {
        self.most
    }

    /// Why it did not all arrive, where it did not
    pub fn ended(&self) -> Option<Ended> {
        self.ended
    }

    fn fail(&mut self, why: Ended) -> io::Error {
        self.ended = Some(why);
        self.held = Bytes::new();
        why.error()
    }
}

impl Read for BodyReader {
    fn read(&mut self, into: &mut [u8]) -> io::Result<usize> {
        if let Some(why) = self.ended {
            return Err(why.error());
        }
        loop {
            if self.declared.unwrap_or(self.arrived).max(self.arrived) > self.most {
                return Err(self.fail(Ended::TooMuch));
            }
            if !self.held.is_empty() {
                let some = self.held.split_to(into.len().min(self.held.len()));
                let mut some: &[u8] = &some;
                return some.read(into);
            }
            let most = self.declared.unwrap_or(self.most).min(self.most);
            let Some(rest) = self.rest.as_mut() else {
                return Ok(0);
            };
            let Some(runtime) = rest.runtime.clone() else {
                return Ok(0);
            };
            match runtime.block_on(rest.next(most)) {
                Ok(Some(data)) => {
                    self.arrived = self.arrived.saturating_add(data.len() as u64);
                    self.held = data;
                }
                Ok(None) => self.rest = None,
                Err(why) => return Err(self.fail(why)),
            }
        }
    }
}

/// What one listener is
pub struct Door {
    which: Listener,
    tls: Option<Arc<ServerConfig>>,
    front: Arc<Front>,
    nobody: Trusted,
    answer: Arc<dyn Answer>,
    limits: Limits,
    rooms: Rooms,
}

impl Door {
    pub fn new(
        which: Listener,
        tls: Option<Arc<ServerConfig>>,
        front: Arc<Front>,
        answer: Arc<dyn Answer>,
        limits: Limits,
        pool: &Pool,
    ) -> Door {
        let rooms = match which {
            Listener::Sharing => &pool.sharing,
            Listener::Main | Listener::Https | Listener::Receiver => &pool.own,
        };
        Door {
            which,
            tls,
            front,
            nobody: Trusted::nobody(),
            answer,
            limits,
            rooms: rooms.clone(),
        }
    }

    pub(crate) fn limits(&self) -> &Limits {
        &self.limits
    }

    fn trusted(&self) -> &Trusted {
        match self.which {
            Listener::Main => &self.front.proxies,
            Listener::Sharing => &self.front.sharing_proxies,
            Listener::Receiver => &self.front.receiver_proxies,
            Listener::Https => &self.nobody,
        }
    }

    /// Whether clients reach it with nothing of ours' in front
    fn direct(&self) -> bool {
        matches!(self.which, Listener::Https | Listener::Sharing)
    }
}

/// How many of a connection's requests have been answered, and who waits to hear of the next
#[derive(Default)]
struct Turns {
    done: Mutex<(u64, Option<Waker>)>,
    /// An answer ran past its time: the connection is to be closed
    cut: Notify,
}

impl Turns {
    fn lock(&self) -> MutexGuard<'_, (u64, Option<Waker>)> {
        self.done.lock().unwrap_or_else(PoisonError::into_inner)
    }

    fn wake(&self) {
        let waker = self.lock().1.take();
        if let Some(waker) = waker {
            waker.wake();
        }
    }
}

/// Held by an answer until it is written
struct Turn(Arc<Turns>);

impl Drop for Turn {
    fn drop(&mut self) {
        self.0.lock().0 += 1;
        self.0.wake();
    }
}

/// The socket: an answer of which nothing is taken for `most` closes it
struct Sending<S> {
    io: S,
    most: Duration,
    stalled: Option<Pin<Box<Sleep>>>,
}

impl<S> Sending<S> {
    fn watch<T>(&mut self, cx: &mut Context<'_>, did: Poll<io::Result<T>>) -> Poll<io::Result<T>> {
        if did.is_ready() {
            self.stalled = None;
            return did;
        }
        let most = self.most;
        let stalled = self.stalled.get_or_insert_with(|| Box::pin(sleep(most)));
        match stalled.as_mut().poll(cx) {
            Poll::Ready(()) => Poll::Ready(Err(io::ErrorKind::TimedOut.into())),
            Poll::Pending => Poll::Pending,
        }
    }
}

impl<S: AsyncRead + Unpin> AsyncRead for Sending<S> {
    fn poll_read(
        mut self: Pin<&mut Self>,
        cx: &mut Context<'_>,
        out: &mut ReadBuf<'_>,
    ) -> Poll<io::Result<()>> {
        Pin::new(&mut self.io).poll_read(cx, out)
    }
}

impl<S: AsyncWrite + Unpin> AsyncWrite for Sending<S> {
    fn poll_write(
        mut self: Pin<&mut Self>,
        cx: &mut Context<'_>,
        bytes: &[u8],
    ) -> Poll<io::Result<usize>> {
        let did = Pin::new(&mut self.io).poll_write(cx, bytes);
        self.watch(cx, did)
    }

    fn poll_flush(mut self: Pin<&mut Self>, cx: &mut Context<'_>) -> Poll<io::Result<()>> {
        let did = Pin::new(&mut self.io).poll_flush(cx);
        self.watch(cx, did)
    }

    fn poll_shutdown(mut self: Pin<&mut Self>, cx: &mut Context<'_>) -> Poll<io::Result<()>> {
        let did = Pin::new(&mut self.io).poll_shutdown(cx);
        self.watch(cx, did)
    }
}

/// What the bytes after a head are
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum After {
    /// The next head
    Head,
    /// So many of this request's body, then the next head
    Body(u64),
    /// This request's until the connection is closed: a chunked body, or what is refused
    Last,
}

/// The connection as hyper reads it: a head is given to it only once it has all come and reads one way, in time
struct Watched<S> {
    io: S,
    inbox: BytesMut,
    piece: Box<[u8]>,
    /// Checked bytes at the front of `inbox` still to give
    give: usize,
    after: After,
    /// Heads given out
    given: u64,
    turns: Arc<Turns>,
    /// Something written has not been flushed: its answer is not yet with the client
    unsent: bool,
    head: Duration,
    idle: Duration,
    most: usize,
    head_by: Option<Pin<Box<Sleep>>>,
    idle_by: Option<Pin<Box<Sleep>>>,
}

/// Where a head ends: after its first empty line
fn head_end(bytes: &[u8]) -> Option<usize> {
    let mut start = 0;
    for (at, line) in bytes.split_inclusive(|&b| b == b'\n').enumerate() {
        start += line.len();
        if at > 0 && (line == b"\n" || line == b"\r\n") {
            return Some(start);
        }
    }
    None
}

/// What follows a head, or nothing where it could be read two ways: what nginx refuses of it, and what uvicorn does
fn framing(head: &[u8]) -> Option<After> {
    let mut lines = head
        .split(|&b| b == b'\n')
        .map(|line| line.strip_suffix(b"\r").unwrap_or(line));
    let mut request = lines.next()?.split(|&b| b == b' ');
    let (method, target, version) = (request.next()?, request.next()?, request.next()?);
    let old = version == b"HTTP/1.0";
    let path = target.split(|&b| b == b'?').next()?;
    let begins = |start: &[u8]| {
        let first = target.get(..start.len());
        first.is_some_and(|first| first.eq_ignore_ascii_case(start))
    };
    if !(begins(b"/") || begins(b"http://") || begins(b"https://"))
        || request.next().is_some()
        || !(old || version == b"HTTP/1.1")
        || method == b"CONNECT"
        || !target.iter().all(|b| (0x21..0x7f).contains(b))
        || path.windows(3).any(|three| three == b"%00")
    {
        return None;
    }
    let (mut length, mut chunked, mut hosts) = (None, false, 0);
    for line in lines.filter(|line| !line.is_empty()) {
        if line.starts_with(b" ") || line.starts_with(b"\t") {
            return None;
        }
        let colon = line.iter().position(|&b| b == b':')?;
        let (name, value) = line.split_at_checked(colon)?;
        let value = value.strip_prefix(b":")?;
        let value = value.trim_ascii();
        if name.eq_ignore_ascii_case(b"content-length") {
            let digits = !value.is_empty() && value.iter().all(u8::is_ascii_digit);
            if length.is_some() || !digits {
                return None;
            }
            length = Some(std::str::from_utf8(value).ok()?.parse::<u64>().ok()?);
        } else if name.eq_ignore_ascii_case(b"transfer-encoding") {
            if chunked || !value.eq_ignore_ascii_case(b"chunked") {
                return None;
            }
            chunked = true;
        } else if name.eq_ignore_ascii_case(b"host") {
            hosts += 1;
        }
    }
    if hosts > 1 || (!old && hosts == 0) || (chunked && (old || length.is_some())) {
        return None;
    }
    Some(match length {
        _ if chunked => After::Last,
        Some(length) => After::Body(length),
        None => After::Head,
    })
}

impl<S> Watched<S> {
    fn new(io: S, turns: Arc<Turns>, limits: &Limits) -> Watched<S> {
        Watched {
            io,
            inbox: BytesMut::new(),
            piece: vec![0; 16 * 1024].into_boxed_slice(),
            give: 0,
            after: After::Head,
            given: 0,
            turns,
            unsent: false,
            head: limits.head,
            idle: limits.idle,
            most: limits.head_size,
            head_by: None,
            idle_by: None,
        }
    }
}

impl<S: AsyncRead + Unpin> Watched<S> {
    /// Reads more into `inbox`: how much, 0 at its end
    fn fill(&mut self, cx: &mut Context<'_>) -> Poll<io::Result<usize>> {
        let mut read = ReadBuf::new(&mut self.piece);
        match Pin::new(&mut self.io).poll_read(cx, &mut read) {
            Poll::Ready(Ok(())) => {
                self.inbox.extend_from_slice(read.filled());
                Poll::Ready(Ok(read.filled().len()))
            }
            Poll::Ready(Err(error)) => Poll::Ready(Err(error)),
            Poll::Pending => Poll::Pending,
        }
    }

    /// Whether every head given out has had its answer sent. Where not, `cx` is woken to ask again
    fn answered(&mut self, cx: &mut Context<'_>) -> bool {
        let mut turns = self.turns.lock();
        let all = turns.0 >= self.given && !self.unsent;
        if !all {
            turns.1 = Some(cx.waker().clone());
        }
        all
    }

    /// Gives `out` up to `most` bytes from the front of `inbox`
    fn pass(&mut self, out: &mut ReadBuf<'_>, most: u64) -> usize {
        let most = usize::try_from(most).unwrap_or(usize::MAX);
        let some = most.min(self.inbox.len()).min(out.remaining());
        out.put_slice(&self.inbox.split_to(some));
        some
    }

    /// Waiting for a head: its time, and a kept connection's while nothing of it has come
    fn waiting(&mut self, cx: &mut Context<'_>) -> Poll<io::Result<()>> {
        // while a request is being answered, and until its answer has gone, there is no wait of the client's to time
        if !self.answered(cx) {
            return Poll::Pending;
        }
        let (head, idle) = (self.head, self.idle);
        let head = self.head_by.get_or_insert_with(|| Box::pin(sleep(head)));
        let mut over = head.as_mut().poll(cx).is_ready();
        if self.given > 0 && self.inbox.is_empty() {
            let idle = self.idle_by.get_or_insert_with(|| Box::pin(sleep(idle)));
            over |= idle.as_mut().poll(cx).is_ready();
        } else {
            self.idle_by = None;
        }
        if over {
            return Poll::Ready(Err(io::ErrorKind::TimedOut.into()));
        }
        Poll::Pending
    }
}

impl<S: AsyncRead + Unpin> AsyncRead for Watched<S> {
    fn poll_read(
        self: Pin<&mut Self>,
        cx: &mut Context<'_>,
        out: &mut ReadBuf<'_>,
    ) -> Poll<io::Result<()>> {
        let this = self.get_mut();
        loop {
            if this.give > 0 {
                this.give -= this.pass(out, this.give as u64);
                return Poll::Ready(Ok(()));
            }
            match this.after {
                After::Body(0) => this.after = After::Head,
                After::Body(left) => {
                    if this.inbox.is_empty() && std::task::ready!(this.fill(cx))? == 0 {
                        return Poll::Ready(Ok(()));
                    }
                    let passed = this.pass(out, left);
                    this.after = After::Body(left - passed as u64);
                    return Poll::Ready(Ok(()));
                }
                After::Last => {
                    // once its request is answered nothing more of the connection is read
                    if this.given > 0 && this.answered(cx) {
                        return Poll::Ready(Ok(()));
                    }
                    if this.inbox.is_empty() {
                        return Pin::new(&mut this.io).poll_read(cx, out);
                    }
                    this.pass(out, u64::MAX);
                    return Poll::Ready(Ok(()));
                }
                After::Head => {
                    // empty lines before a request are passed over, as nginx does; they count toward its size
                    let blank = |&&b: &&u8| b == b'\r' || b == b'\n';
                    let before = this.inbox.iter().take_while(blank).count();
                    let end = this.inbox.get(before..).and_then(head_end);
                    if end.map_or(this.inbox.len(), |end| before + end) > this.most {
                        this.refuse();
                        continue;
                    }
                    if let Some(end) = end {
                        (this.head_by, this.idle_by) = (None, None);
                        drop(this.inbox.split_to(before));
                        match this.inbox.get(..end).and_then(framing) {
                            Some(after) => {
                                (this.give, this.after) = (end, after);
                                this.given += 1;
                            }
                            None => this.refuse(),
                        }
                        continue;
                    }
                    match this.fill(cx) {
                        Poll::Ready(Ok(0)) => return Poll::Ready(Ok(())),
                        Poll::Ready(Ok(_)) => {}
                        Poll::Ready(Err(error)) => return Poll::Ready(Err(error)),
                        Poll::Pending => return this.waiting(cx),
                    }
                }
            }
        }
    }
}

impl<S> Watched<S> {
    fn refuse(&mut self) {
        self.inbox = BytesMut::from(REFUSED);
        (self.give, self.after) = (REFUSED.len(), After::Last);
    }
}

impl<S: AsyncWrite + Unpin> AsyncWrite for Watched<S> {
    fn poll_write(
        mut self: Pin<&mut Self>,
        cx: &mut Context<'_>,
        bytes: &[u8],
    ) -> Poll<io::Result<usize>> {
        let this = &mut *self;
        this.unsent = true;
        (this.head_by, this.idle_by) = (None, None);
        Pin::new(&mut this.io).poll_write(cx, bytes)
    }

    fn poll_flush(mut self: Pin<&mut Self>, cx: &mut Context<'_>) -> Poll<io::Result<()>> {
        let did = Pin::new(&mut self.io).poll_flush(cx);
        if self.unsent && matches!(did, Poll::Ready(Ok(()))) {
            self.unsent = false;
            self.turns.wake();
        }
        did
    }

    fn poll_shutdown(mut self: Pin<&mut Self>, cx: &mut Context<'_>) -> Poll<io::Result<()>> {
        Pin::new(&mut self.io).poll_shutdown(cx)
    }
}

/// Answers the requests of a connection from `peer` until it ends, or `stop` says true: then the request under way is
/// its last
pub async fn serve<S>(stream: S, peer: IpAddr, door: Arc<Door>, mut stop: watch::Receiver<bool>)
where
    S: AsyncRead + AsyncWrite + Unpin + Send + 'static,
{
    // an IPv4 client of an IPv6 socket is its IPv4 address
    let peer = peer.to_canonical();
    let stream = Sending {
        io: stream,
        most: door.limits.send,
        stalled: None,
    };
    let Some(tls) = door.tls.clone() else {
        return talk(stream, peer, door, stop).await;
    };
    let handshake =
        tokio::time::timeout(door.limits.handshake, TlsAcceptor::from(tls).accept(stream));
    let stream = tokio::select! {
        done = handshake => done,
        _ = stop.wait_for(|told| *told) => return, // weakened: the stop, no failure
    };
    // a handshake that fails or is too slow leaves no one to answer
    if let Ok(Ok(stream)) = stream {
        talk(stream, peer, door, stop).await;
    }
}

async fn talk<S>(stream: S, peer: IpAddr, door: Arc<Door>, mut stop: watch::Receiver<bool>)
where
    S: AsyncRead + AsyncWrite + Unpin + Send + 'static,
{
    let turns = Arc::new(Turns::default());
    let watched = Watched::new(stream, turns.clone(), &door.limits);
    let cut = turns.clone();
    let service = service_fn(move |request| handle(door.clone(), peer, turns.clone(), request));
    let connection = http1::Builder::new()
        .max_headers(HEADER_LINES)
        .header_read_timeout(None)
        .max_buf_size(BUFFER)
        .serve_connection(TokioIo::new(watched), service);
    let mut connection = std::pin::pin!(connection);
    tokio::select! {
        // what ends a connection is the client's doing or a time passed: no one is left to tell
        _ = connection.as_mut() => return, // weakened: the client is gone, no one is left to tell
        _ = cut.cut.notified() => return, // weakened: its time passed, no one is left to tell
        _ = stop.wait_for(|told| *told) => {} // weakened: the stop, no failure
    }
    connection.as_mut().graceful_shutdown();
    tokio::select! {
        _ = connection => {} // weakened: the client is gone or answered, no one is left to tell
        _ = cut.cut.notified() => {} // weakened: its time passed, no one is left to tell
    }
}

/// The connection is closed with no answer
#[derive(Debug)]
struct Cut;

impl std::fmt::Display for Cut {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("closed")
    }
}

impl std::error::Error for Cut {}

/// An answer of the connection's own, as `https_guard` words and heads one
fn plain(status: u16, text: &'static str) -> Reply {
    let mut headers = HeaderMap::new();
    headers.insert(
        CONTENT_TYPE,
        HeaderValue::from_static("text/plain; charset=utf-8"),
    );
    headers.insert(CACHE_CONTROL, HeaderValue::from_static("no-store"));
    headers.insert(X_CONTENT_TYPE_OPTIONS, HeaderValue::from_static("nosniff"));
    Reply {
        status,
        headers,
        out: Sent::Bytes(Bytes::from_static(text.as_bytes())),
    }
}

fn error_500() -> Reply {
    let mut reply = plain(500, "Internal Server Error");
    reply.headers.remove(CACHE_CONTROL);
    reply.headers.remove(X_CONTENT_TYPE_OPTIONS);
    close(&mut reply.headers);
    reply
}

fn close(headers: &mut HeaderMap) {
    headers.insert(CONNECTION, HeaderValue::from_static("close"));
}

/// What was forwarded to a listener clients reach themselves is dropped before a request is read further
fn unforwarded(which: Listener, headers: &mut HeaderMap) {
    let dropped: Vec<HeaderName> = headers
        .keys()
        .filter(|name| {
            let name = name.as_str();
            match which {
                Listener::Https => matches!(
                    name,
                    "x-forwarded-host" | "x-forwarded-proto" | "x-forwarded-for"
                ),
                Listener::Sharing => name.starts_with("x-forwarded-") || name == "forwarded",
                Listener::Main | Listener::Receiver => false,
            }
        })
        .cloned()
        .collect();
    for name in dropped {
        headers.remove(name);
    }
}

/// One request's answer. Whatever answers a chunked request is its connection's last: where its chunks end is hyper's
/// alone to see, so no head after it could be checked
async fn handle(
    door: Arc<Door>,
    peer: IpAddr,
    turns: Arc<Turns>,
    request: http::Request<Incoming>,
) -> Result<Response<Out>, Cut> {
    let chunked = request.headers().contains_key(TRANSFER_ENCODING);
    let mut response = answered(door, peer, turns, request).await?;
    if chunked {
        close(response.headers_mut());
    }
    Ok(response)
}

async fn answered(
    door: Arc<Door>,
    peer: IpAddr,
    turns: Arc<Turns>,
    request: http::Request<Incoming>,
) -> Result<Response<Out>, Cut> {
    let turn = Turn(turns);
    let (parts, incoming) = request.into_parts();
    let method = M::named(parts.method.as_str());
    let written = parts.uri.query().unwrap_or_default();
    let path = unquote(parts.uri.path());
    let base = door.front.base.as_str();
    if door.which == Listener::Https
        && let Some(reply) = base::to_base(base, method, &path, written, &parts.headers)
    {
        return Ok(respond(&door, reply, turn, None));
    }
    let mut headers = parts.headers;
    let seen = forwarded::client(peer, &headers, door.trusted());
    unforwarded(door.which, &mut headers);
    let declared = headers
        .get(CONTENT_LENGTH)
        .and_then(|value| value.to_str().ok()?.parse::<u64>().ok());
    let chunked = headers.contains_key(TRANSFER_ENCODING);
    let waits = headers
        .get(EXPECT)
        .is_some_and(|value| lower(value.to_str().unwrap_or_default()) == "100-continue");
    let mut body = BodyReader {
        declared,
        ..BodyReader::default()
    };
    if chunked || declared.is_some_and(|length| length > 0) {
        let limits = &door.limits;
        body.rest = Some(Rest {
            body: incoming,
            runtime: None,
            began: Instant::now(),
            part: limits.part,
            least: limits.least,
            rate: limits.rate,
            arrived: limits.arrived,
            got: 0,
            asked: false,
        });
    }
    // a small body is read before a thread is taken: one that comes slowly holds none
    let whole = door.limits.whole;
    if whole > 0 && declared.is_none_or(|length| length <= whole) {
        let mut held = BytesMut::new();
        while let Some(rest) = body.rest.as_mut() {
            match rest.next(declared.unwrap_or(whole)).await {
                Ok(Some(data)) => held.extend_from_slice(&data),
                Ok(None) => body.rest = None,
                Err(Ended::TooSlow) => return Err(Cut),
                Err(_) => {
                    let mut reply = plain(400, "The request's body didn't all arrive.");
                    close(&mut reply.headers);
                    return Ok(respond(&door, reply, turn, None));
                }
            }
            if held.len() as u64 > whole {
                break;
            }
        }
        body.arrived = held.len() as u64;
        body.held = held.freeze();
    }
    let req = Req {
        method,
        path: base::within(base, &path).to_owned(),
        query: Query::read(written),
        headers,
        ip: seen.ip,
        peer,
        host: seen.host,
        https: door.tls.is_some() || seen.https,
        listener: door.which,
    };
    // what still waits on the client takes a place among the transfers before it takes a thread, so that some
    // threads are always left for the rest
    let mut transfer = None;
    if body.rest.is_some() {
        transfer = transfer_place(&door).await?;
        if transfer.is_none() {
            if let Some(mut rest) = body.rest
                && (rest.asked || !waits)
            {
                // none of its time has gone on sending
                rest.began = Instant::now();
                linger(rest, declared.unwrap_or(0), door.limits.linger);
            }
            return Ok(respond(&door, busy(&door), turn, None));
        }
    }
    let thread = place(&door.rooms.threads).await?;
    if let Some(rest) = body.rest.as_mut() {
        rest.runtime = Some(Handle::current());
        // its time is for sending, not for waiting here
        rest.began = Instant::now();
    }
    let answer = door.answer.clone();
    let answered = tokio::task::spawn_blocking(move || {
        let reply = answer.answer(req, &mut body);
        drop(thread);
        (reply, body, transfer)
    })
    .await;
    // a route that panicked: what it held of the request went with it
    let Ok((mut reply, body, transfer)) = answered else {
        return Ok(respond(&door, error_500(), turn, None));
    };
    match body.ended {
        Some(Ended::TooSlow) if body.keeps => {}
        Some(Ended::TooSlow) => return Err(Cut),
        Some(Ended::TooMuch) => reply = plain(413, "That's more than this address takes."),
        Some(Ended::BrokeOff) => reply = plain(400, "The request's body didn't all arrive."),
        None => {}
    }
    if body.ended.is_some() {
        close(&mut reply.headers);
    }
    if let Some(rest) = body.rest
        // one too slow is not waited for, and a client not yet told to send its body is not told once it is answered
        && body.ended != Some(Ended::TooSlow)
        && (rest.asked || !waits)
    {
        linger(rest, declared.unwrap_or(body.most), door.limits.linger);
    }
    // an answer written as it is made waits on its client: its place is had while there is still a status to give. A
    // request that has one keeps it, its route having done its work; `HEAD` has nothing written
    let mut place = None;
    if matches!(reply.out, Sent::Writes(_)) && method != M::Head {
        place = match transfer {
            Some(had) => Some(had),
            None => transfer_place(&door).await?,
        };
        if place.is_none() {
            reply = busy(&door);
        }
    }
    Ok(respond(&door, reply, turn, place))
}

/// What is still to come of an answered request's body is taken and dropped for a while, so that a client still sending
/// hears its answer
fn linger(mut rest: Rest, most: u64, linger: Duration) {
    let by = rest.by(most).min(Instant::now() + linger);
    tokio::spawn(async move {
        while Instant::now() < by {
            let Ok(Some(Ok(_))) = timeout_at(by, rest.body.frame()).await else {
                break;
            };
        }
    });
}

/// A place among the transfers, waited for as long as the limits say: none past that
async fn transfer_place(door: &Door) -> Result<Option<OwnedSemaphorePermit>, Cut> {
    match tokio::time::timeout(door.limits.transfer_wait, place(&door.rooms.transfers)).await {
        Ok(had) => had.map(Some),
        Err(_) => Ok(None),
    }
}

/// The answer to what found no place among the transfers in time
fn busy(door: &Door) -> Reply {
    let mut reply = plain(503, "The server is busy. Try again in a moment.");
    let after = door.limits.transfer_wait.as_secs().max(1);
    reply.headers.insert(RETRY_AFTER, HeaderValue::from(after));
    close(&mut reply.headers);
    reply
}

/// A place of these, waited for
async fn place(of: &Arc<Semaphore>) -> Result<OwnedSemaphorePermit, Cut> {
    of.clone().acquire_owned().await.map_err(|_| Cut)
}

/// `place`: the transfer's, for an answer written as it is made
fn respond(
    door: &Door,
    reply: Reply,
    turn: Turn,
    place: Option<OwnedSemaphorePermit>,
) -> Response<Out> {
    let mut headers = reply.headers;
    if door.direct() {
        for (name, value) in PAGE_HEADERS {
            let name = HeaderName::from_static(name);
            if !headers.contains_key(&name) {
                headers.insert(name, HeaderValue::from_static(value));
            }
        }
        if door.front.hsts && door.tls.is_some() {
            headers.append(STRICT_TRANSPORT_SECURITY, HeaderValue::from_static(HSTS));
        }
    }
    let out = match reply.out {
        Sent::Nothing => Kind::Bytes(Bytes::new()),
        Sent::Bytes(bytes) => Kind::Bytes(bytes),
        Sent::Reader(reader, left) => Kind::Reader {
            threads: door.rooms.threads.clone(),
            next: Next::Idle(reader),
            left,
        },
        Sent::Writes(writes) => Kind::Writes {
            next: Made::Not(writes, place),
            threads: door.rooms.threads.clone(),
            least: door.limits.least,
            rate: door.limits.write_rate,
            turns: turn.0.clone(),
        },
    };
    let mut response = Response::new(Out { out, _turn: turn });
    *response.status_mut() =
        StatusCode::from_u16(reply.status).unwrap_or(StatusCode::INTERNAL_SERVER_ERROR);
    *response.headers_mut() = headers;
    response
}

/// An answer's body as hyper writes it
struct Out {
    out: Kind,
    _turn: Turn,
}

enum Kind {
    Bytes(Bytes),
    /// Read a piece at a time, on a thread that is held while it reads and not while the piece is sent
    Reader {
        threads: Arc<Semaphore>,
        next: Next,
        left: Option<u64>,
    },
    Writes {
        next: Made,
        threads: Arc<Semaphore>,
        /// The answer's time: this, and a second for each `rate` bytes taken of it
        least: Duration,
        rate: u64,
        turns: Arc<Turns>,
    },
}

type Piece = io::Result<(Box<dyn Read + Send>, Vec<u8>)>;

enum Next {
    Idle(Box<dyn Read + Send>),
    Reading(Pin<Box<dyn Future<Output = Piece> + Send>>),
    Done,
}

enum Made {
    /// With its place among the transfers
    Not(Writing, Option<OwnedSemaphorePermit>),
    /// Each piece as it is written, then an empty one: what ends without it did not finish
    Being(mpsc::Receiver<io::Result<Bytes>>),
    Done,
}

async fn piece(threads: Arc<Semaphore>, mut reader: Box<dyn Read + Send>) -> Piece {
    let thread = threads.acquire_owned().await.map_err(io::Error::other)?;
    tokio::task::spawn_blocking(move || {
        let _thread = thread;
        let mut piece = vec![0; PIECE];
        let read = reader.read(&mut piece)?;
        piece.truncate(read);
        Ok((reader, piece))
    })
    .await
    .map_err(io::Error::other)?
}

/// What a route writes into: pieces sent as they fill
struct Pieces {
    held: Vec<u8>,
    to: mpsc::Sender<io::Result<Bytes>>,
    runtime: Handle,
    began: Instant,
    least: Duration,
    rate: u64,
    /// Bytes taken so far
    taken: u64,
    turns: Arc<Turns>,
}

impl Pieces {
    /// Hands a piece on. Where it has to wait, it waits no longer than the answer's time, and past that the
    /// connection is closed
    fn send(&mut self, piece: io::Result<Bytes>) -> io::Result<()> {
        let length = piece.as_ref().map_or(0, |bytes| bytes.len() as u64);
        let more = Duration::from_secs(self.taken / self.rate.max(1));
        let by = self.began + self.least.saturating_add(more);
        let sent = self
            .runtime
            .block_on(async { timeout_at(by, self.to.send(piece)).await });
        match sent {
            Ok(Ok(())) => {
                self.taken = self.taken.saturating_add(length);
                Ok(())
            }
            Ok(Err(_)) => Err(io::ErrorKind::BrokenPipe.into()),
            Err(_) => {
                self.turns.cut.notify_one();
                Err(io::ErrorKind::TimedOut.into())
            }
        }
    }
}

impl Write for Pieces {
    fn write(&mut self, bytes: &[u8]) -> io::Result<usize> {
        self.held.extend_from_slice(bytes);
        if self.held.len() >= PIECE {
            self.flush()?;
        }
        Ok(bytes.len())
    }

    fn flush(&mut self) -> io::Result<()> {
        if self.held.is_empty() {
            return Ok(());
        }
        let piece = Bytes::from(std::mem::take(&mut self.held));
        self.send(Ok(piece))
    }
}

fn make(
    writes: Writing,
    transfer: Option<OwnedSemaphorePermit>,
    threads: Arc<Semaphore>,
    least: Duration,
    rate: u64,
    turns: Arc<Turns>,
) -> mpsc::Receiver<io::Result<Bytes>> {
    let (to, from) = mpsc::channel(1);
    tokio::spawn(async move {
        // a client that leaves while a thread is waited for leaves nothing to write
        let thread = tokio::select! {
            thread = place(&threads) => thread,
            () = to.closed() => return,
        };
        let Ok(thread) = thread else {
            return;
        };
        let runtime = Handle::current();
        tokio::task::spawn_blocking(move || {
            let _places = (transfer, thread);
            let mut pieces = Pieces {
                held: Vec::new(),
                to,
                runtime,
                began: Instant::now(),
                least,
                rate,
                taken: 0,
                turns,
            };
            let end = writes(&mut pieces).and_then(|()| pieces.flush());
            // a client that has gone, or is cut, is not told how it ended
            if pieces.send(end.map(|()| Bytes::new())).is_err() {}
        });
    });
    from
}

impl Body for Out {
    type Data = Bytes;
    type Error = io::Error;

    fn poll_frame(
        self: Pin<&mut Self>,
        cx: &mut Context<'_>,
    ) -> Poll<Option<Result<Frame<Bytes>, io::Error>>> {
        let data = |bytes| Poll::Ready(Some(Ok(Frame::data(bytes))));
        match &mut self.get_mut().out {
            Kind::Bytes(bytes) if bytes.is_empty() => Poll::Ready(None),
            Kind::Bytes(bytes) => data(std::mem::take(bytes)),
            Kind::Reader {
                threads,
                next,
                left,
            } => loop {
                match std::mem::replace(next, Next::Done) {
                    Next::Done => return Poll::Ready(None),
                    Next::Idle(_) if *left == Some(0) => return Poll::Ready(None),
                    Next::Idle(reader) => {
                        *next = Next::Reading(Box::pin(piece(threads.clone(), reader)));
                    }
                    Next::Reading(mut reading) => match reading.as_mut().poll(cx) {
                        Poll::Pending => {
                            *next = Next::Reading(reading);
                            return Poll::Pending;
                        }
                        Poll::Ready(Err(error)) => return Poll::Ready(Some(Err(error))),
                        Poll::Ready(Ok((reader, mut piece))) => {
                            // short of the length it was said to have: hyper closes the connection
                            if piece.is_empty() {
                                return Poll::Ready(None);
                            }
                            if let Some(left) = left {
                                piece.truncate(usize::try_from(*left).unwrap_or(usize::MAX));
                                *left -= piece.len() as u64;
                            }
                            *next = Next::Idle(reader);
                            return data(piece.into());
                        }
                    },
                }
            },
            Kind::Writes {
                next,
                threads,
                least,
                rate,
                turns,
            } => loop {
                match std::mem::replace(next, Made::Done) {
                    Made::Done => return Poll::Ready(None),
                    Made::Not(writes, place) => {
                        let threads = threads.clone();
                        let being = make(writes, place, threads, *least, *rate, turns.clone());
                        *next = Made::Being(being);
                    }
                    Made::Being(mut from) => {
                        let got = from.poll_recv(cx);
                        return match got {
                            Poll::Ready(Some(Ok(bytes))) if bytes.is_empty() => Poll::Ready(None),
                            Poll::Ready(Some(Ok(bytes))) => {
                                *next = Made::Being(from);
                                data(bytes)
                            }
                            Poll::Ready(Some(Err(error))) => Poll::Ready(Some(Err(error))),
                            Poll::Ready(None) => {
                                Poll::Ready(Some(Err(io::ErrorKind::BrokenPipe.into())))
                            }
                            Poll::Pending => {
                                *next = Made::Being(from);
                                Poll::Pending
                            }
                        };
                    }
                }
            },
        }
    }

    fn size_hint(&self) -> SizeHint {
        match &self.out {
            Kind::Bytes(bytes) => SizeHint::with_exact(bytes.len() as u64),
            Kind::Reader {
                left: Some(left), ..
            } => SizeHint::with_exact(*left),
            Kind::Reader { .. } | Kind::Writes { .. } => SizeHint::default(),
        }
    }
}

#[cfg(test)]
#[path = "../../tests/unit/http_conn.rs"]
mod tests;
