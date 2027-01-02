//! A request sent and its answer read, each with an end. A connection carries one request

use std::fmt;
use std::io::{self, Read, Write};
use std::net::{IpAddr, SocketAddr};
use std::sync::Arc;
use std::time::{Duration, Instant};

use rustls::{ClientConnection, ProtocolVersion, StreamOwned};

use crate::address::{self, Url, norm};
use crate::dial::{self, Clock, Lookups, Resolve, System, Timed, after};
use crate::permit::{self, NotNoted, Permit, Policy, Purpose};
use crate::proxy::Proxy;
use crate::tls::{self, Kept, Roots};
use crate::words::NetError;

/// The most of a status line, a header or a chunk's size
const MOST_LINE: usize = 65536;
/// The most lines of an answer's head, the empty one that ends it counted, and of its trailers
const MOST_HEADERS: usize = 100;
/// How many `100 Continue` answers are too many
const MOST_INTERIM: usize = 100;
const PIECE: usize = 65536;
/// Lookups under way at once, and how long one may take
const LOOKUPS: usize = 16;
const LOOKUP_WAIT: Duration = Duration::from_secs(10);

#[derive(Clone)]
pub(crate) struct Inner {
    pub(crate) policy: Arc<dyn Policy>,
    roots: Roots,
    kept: Arc<Kept>,
    pub(crate) demo: bool,
    resolver: Arc<dyn Resolve>,
    clock: Clock,
    lookups: Arc<Lookups>,
}

/// The way out, as the server holds it
#[derive(Clone)]
pub struct Gateway(Arc<Inner>);

/// A policy under which nothing is contacted
struct Closed;

impl Policy for Closed {
    fn refuse(&self, _p: Purpose, _host: &str) -> Option<String> {
        Some("Outside contacts are off.".to_owned())
    }

    fn refuse_address(&self, _ip: IpAddr) -> Option<String> {
        Some("Outside contacts are off.".to_owned())
    }

    fn proxy(&self) -> Option<Proxy> {
        None
    }
}

/// A gateway through which nothing is contacted, until one is made with the server's settings
impl Default for Gateway {
    fn default() -> Gateway {
        Gateway::new(Arc::new(Closed), Roots::default(), false)
    }
}

impl Gateway {
    /// A gateway that asks `policy`, trusts `roots` and, in demo mode, refuses everything before any lookup
    pub fn new(policy: Arc<dyn Policy>, roots: Roots, demo: bool) -> Gateway {
        Gateway(Arc::new(Inner {
            policy,
            roots,
            kept: Arc::default(),
            demo,
            resolver: Arc::new(System),
            clock: Arc::new(Instant::now),
            lookups: Arc::new(Lookups::new(LOOKUPS, LOOKUP_WAIT)),
        }))
    }

    /// With another resolver than the system's
    pub fn with_resolver(mut self, resolver: Arc<dyn Resolve>) -> Gateway {
        Arc::make_mut(&mut self.0).resolver = resolver;
        self
    }

    /// With another clock than the machine's
    pub fn with_clock(mut self, clock: Clock) -> Gateway {
        Arc::make_mut(&mut self.0).clock = clock;
        self
    }

    /// With other limits than the usual on the lookups under way and on how long one may take
    pub fn with_lookups(mut self, most: usize, wait: Duration) -> Gateway {
        Arc::make_mut(&mut self.0).lookups = Arc::new(Lookups::new(most, wait));
        self
    }

    /// Leave to contact `hosts`, asked again at each request, for `p`; `note` records a host before anything is sent
    /// to it
    pub fn permit<'a>(
        &self,
        p: Purpose,
        hosts: impl Fn() -> Vec<String> + 'a,
        note: impl Fn(&str) -> Result<(), NotNoted> + 'a,
    ) -> Permit<'a> {
        Permit::new(self.0.clone(), p, hosts, note)
    }

    /// Whether the proxy in force takes a connection; nothing is sent to it. Not to be called from an async task
    pub fn proxy_answers(&self, wait: Duration) -> bool {
        let inner = &*self.0;
        match inner.policy.proxy() {
            Some(proxy) if !inner.demo => {
                let until = after((inner.clock)(), wait);
                reach(inner, &proxy, wait, until).is_ok()
            }
            _ => true,
        }
    }
}

/// What is sent
pub struct Ask<'a> {
    pub method: &'a str,
    pub url: &'a str,
    /// Sent as given, in this order. With a `Host` among them nothing is added but the body's length; without one,
    /// `Host` and `Accept-Encoding: identity` go first
    pub headers: &'a [(&'a str, &'a str)],
    pub body: SendBody<'a>,
    /// The one address that may be connected to
    pub only: Option<IpAddr>,
    /// For connecting, and for each read and each write
    pub wait: Duration,
    /// For the whole
    pub until: Instant,
    /// The most bytes of answer that are read
    pub most: u64,
    /// Whether plain HTTP is taken to an address of this network
    pub local_http: bool,
}

/// A request's body
pub enum SendBody<'a> {
    Nothing,
    Bytes(&'a [u8]),
    /// With its length
    Reader(&'a mut dyn Read, u64),
}

/// What a long request is also watched for
#[derive(Default)]
pub struct Heed<'a> {
    /// Asked between a body's pieces, then at each read of the answer, head and body, and about once a second while
    /// one waits: true ends the request
    pub stop: Option<&'a dyn Fn() -> bool>,
    /// For the whole answer, head and body, from when the request has gone: the first of it may take all of this, and
    /// each read after it [`Ask::wait`]. None: each read [`Ask::wait`], the whole [`Ask::until`]
    pub answer: Option<Duration>,
    /// Where the body couldn't be sent: how long a refusal (400 and up) already on its way is waited for, its body
    /// included
    pub early: Option<Duration>,
}

/// One step of a reachability test
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Step {
    pub step: &'static str,
    pub ok: bool,
    pub said: String,
}

enum Stream<'h> {
    Plain(Timed<'h>),
    Tls(Box<StreamOwned<ClientConnection, Timed<'h>>>),
}

impl<'h> Stream<'h> {
    fn timed(&mut self) -> &mut Timed<'h> {
        match self {
            Self::Plain(timed) => timed,
            Self::Tls(tls) => &mut tls.sock,
        }
    }

    /// Reads, and writes nothing: over TLS a connection that couldn't send holds bytes it would try to send first, and
    /// fail on, before it read what has already come
    fn hear(&mut self, into: &mut [u8]) -> io::Result<usize> {
        let tls = match self {
            Self::Plain(timed) => return timed.read(into),
            Self::Tls(tls) => tls,
        };
        loop {
            match tls.conn.reader().read(into) {
                Err(error) if error.kind() == io::ErrorKind::WouldBlock => {}
                Err(error) if error.kind() == io::ErrorKind::UnexpectedEof => return Ok(0),
                read => return read,
            }
            tls.conn.read_tls(&mut tls.sock)?;
            let heard = tls.conn.process_new_packets();
            heard.map_err(|error| io::Error::new(io::ErrorKind::InvalidData, error))?;
        }
    }
}

impl Read for Stream<'_> {
    fn read(&mut self, into: &mut [u8]) -> io::Result<usize> {
        match self {
            Self::Plain(timed) => timed.read(into),
            // a server that closes without saying so has ended its answer, as Python takes it
            Self::Tls(tls) => match tls.read(into) {
                Err(error) if error.kind() == io::ErrorKind::UnexpectedEof => Ok(0),
                read => read,
            },
        }
    }
}

impl Write for Stream<'_> {
    fn write(&mut self, bytes: &[u8]) -> io::Result<usize> {
        match self {
            Self::Plain(timed) => timed.write(bytes),
            Self::Tls(tls) => tls.write(bytes),
        }
    }

    fn flush(&mut self) -> io::Result<()> {
        match self {
            Self::Plain(timed) => timed.flush(),
            Self::Tls(tls) => tls.flush(),
        }
    }
}

/// A connection and what was read of it and not yet taken
struct Wire<'h> {
    stream: Stream<'h>,
    held: Vec<u8>,
    at: usize,
    /// Nothing more can be sent: see [`Stream::hear`]
    deaf: bool,
}

impl Wire<'_> {
    /// What is held, read from the connection first where nothing is; empty at its end
    fn fill(&mut self) -> Result<&[u8], NetError> {
        if self.at >= self.held.len() {
            self.at = 0;
            self.held.resize(PIECE, 0);
            let read = if self.deaf {
                self.stream.hear(&mut self.held)
            } else {
                self.stream.read(&mut self.held)
            };
            self.held.truncate(*read.as_ref().unwrap_or(&0));
            read.map_err(|error| NetError::of(&error))?;
        }
        Ok(self.held.get(self.at..).unwrap_or_default())
    }

    fn take(&mut self, into: &mut [u8]) -> Result<usize, NetError> {
        let held = self.fill()?;
        let n = held.len().min(into.len());
        for (to, from) in into.iter_mut().zip(held) {
            *to = *from;
        }
        self.at += n;
        Ok(n)
    }

    /// The next line with its end; empty at the connection's end
    fn line(&mut self) -> Result<Vec<u8>, NetError> {
        let mut line = Vec::new();
        loop {
            let held = self.fill()?;
            if held.is_empty() {
                return Ok(line);
            }
            let end = held.iter().position(|&b| b == b'\n');
            let n = end.map_or(held.len(), |end| end + 1);
            line.extend_from_slice(held.get(..n).unwrap_or_default());
            self.at += n;
            if line.len() > MOST_LINE {
                return Err(NetError::TooLong);
            }
            if end.is_some() {
                return Ok(line);
            }
        }
    }

    /// A line that must be whole, without its `\r\n` or `\n`
    fn whole_line(&mut self) -> Result<Vec<u8>, NetError> {
        let mut line = self.line()?;
        if line.pop() != Some(b'\n') {
            return Err(NetError::BrokeOff);
        }
        if line.last() == Some(&b'\r') {
            line.pop();
        }
        Ok(line)
    }
}

/// How the body ends
enum Framing {
    Length(u64),
    /// What is left of the chunk being read, and whether one was begun
    Chunks {
        left: u64,
        begun: bool,
    },
    Close,
    Done,
}

/// What came back
pub struct Answer<'h> {
    status: u16,
    reason: String,
    headers: Vec<(String, String)>,
    wire: Wire<'h>,
    framing: Framing,
    /// What may still be read of the body
    room: u64,
    failed: Option<NetError>,
}

/// The status alone: the rest is the other side's text
impl fmt::Debug for Answer<'_> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "Answer({})", self.status)
    }
}

impl Answer<'_> {
    pub fn status(&self) -> u16 {
        self.status
    }

    pub fn reason(&self) -> &str {
        &self.reason
    }

    /// The first header of that name, in any case of letters
    pub fn header(&self, name: &str) -> Option<&str> {
        let found = self
            .headers
            .iter()
            .find(|(n, _)| n.eq_ignore_ascii_case(name));
        found.map(|(_, value)| value.as_str())
    }

    /// Every header, in the order sent
    pub fn headers(&self) -> &[(String, String)] {
        &self.headers
    }

    /// The whole body. An answer with more than the most asked for is [`NetError::TooLong`]
    pub fn read_all(&mut self) -> Result<Vec<u8>, NetError> {
        let mut all = Vec::new();
        let mut piece = vec![0; PIECE];
        loop {
            match self.next(&mut piece)? {
                0 => return Ok(all),
                n => all.extend_from_slice(piece.get(..n).unwrap_or_default()),
            }
        }
    }

    /// Some of the body into `into`; 0 at its end. After a failure, the same failure again
    pub fn next(&mut self, into: &mut [u8]) -> Result<usize, NetError> {
        if let Some(failed) = &self.failed {
            return Err(failed.clone());
        }
        if into.is_empty() {
            return Ok(0);
        }
        let read = self.limited(into);
        if let Err(failed) = &read {
            self.failed = Some(failed.clone());
        }
        read
    }

    fn limited(&mut self, into: &mut [u8]) -> Result<usize, NetError> {
        if self.room == 0 {
            // whether the body ends here is all that is still asked
            return match self.framed(&mut [0])? {
                0 => Ok(0),
                _ => Err(NetError::TooLong),
            };
        }
        let most = usize::try_from(self.room).map_or(into.len(), |room| room.min(into.len()));
        let n = self.framed(into.get_mut(..most).unwrap_or_default())?;
        self.room = self.room.saturating_sub(n as u64);
        Ok(n)
    }

    /// Some of the body, as its framing says where it ends
    fn framed(&mut self, into: &mut [u8]) -> Result<usize, NetError> {
        loop {
            match &mut self.framing {
                Framing::Done => return Ok(0),
                Framing::Close => {
                    let n = self.wire.take(into)?;
                    if n == 0 {
                        self.framing = Framing::Done;
                    }
                    return Ok(n);
                }
                Framing::Length(0) => self.framing = Framing::Done,
                Framing::Length(left) => return part(&mut self.wire, left, into),
                Framing::Chunks { left: 0, begun } => {
                    if *begun && self.wire.line()? != b"\r\n" {
                        return Err(NetError::BrokeOff);
                    }
                    *begun = true;
                    let size = chunk_size(&self.wire.whole_line()?)?;
                    if size == 0 {
                        trailers(&mut self.wire)?;
                        self.framing = Framing::Done;
                    } else if let Framing::Chunks { left, .. } = &mut self.framing {
                        *left = size;
                    }
                }
                Framing::Chunks { left, .. } => return part(&mut self.wire, left, into),
            }
        }
    }
}

impl Read for Answer<'_> {
    fn read(&mut self, into: &mut [u8]) -> io::Result<usize> {
        self.next(into).map_err(io::Error::other)
    }
}

/// Some of the `left` bytes that must still come
fn part(wire: &mut Wire<'_>, left: &mut u64, into: &mut [u8]) -> Result<usize, NetError> {
    let most = usize::try_from(*left).map_or(into.len(), |left| left.min(into.len()));
    let n = wire.take(into.get_mut(..most).unwrap_or_default())?;
    if n == 0 {
        return Err(NetError::BrokeOff);
    }
    *left -= n as u64;
    Ok(n)
}

/// A chunk's size: one to sixteen hex digits, with anything after a `;` left aside
fn chunk_size(line: &[u8]) -> Result<u64, NetError> {
    let size = line.split(|&b| b == b';').next().unwrap_or_default();
    let size = size.trim_ascii();
    if size.is_empty() || size.len() > 16 || !size.iter().all(u8::is_ascii_hexdigit) {
        return Err(NetError::BrokeOff);
    }
    let size = std::str::from_utf8(size).map_err(|_| NetError::BrokeOff)?;
    u64::from_str_radix(size, 16).map_err(|_| NetError::BrokeOff)
}

/// What follows the last chunk, read and left aside; a server may close without ending it
fn trailers(wire: &mut Wire<'_>) -> Result<(), NetError> {
    for _ in 0..=MOST_HEADERS {
        if matches!(&*wire.line()?, b"" | b"\r\n" | b"\n") {
            return Ok(());
        }
    }
    Err(NetError::TooLong)
}

/// Bytes as Latin-1 reads them
fn latin1(bytes: &[u8]) -> String {
    bytes.iter().map(|&b| char::from(b)).collect()
}

fn status_line(wire: &mut Wire<'_>) -> Result<(u16, String), NetError> {
    let line = wire.whole_line()?;
    let gap = |b: &u8| matches!(b, b' ' | b'\t');
    let mut words = line.split(gap).filter(|word| !word.is_empty());
    let version = words.next().unwrap_or_default();
    let code = words.next().unwrap_or_default();
    let http1 = version == b"HTTP/0.9" || version.starts_with(b"HTTP/1.");
    if !http1 || code.len() != 3 || !code.iter().all(u8::is_ascii_digit) {
        return Err(NetError::BrokeOff);
    }
    let status = code.iter().fold(0, |all, b| all * 10 + u16::from(b - b'0'));
    if status < 100 {
        return Err(NetError::BrokeOff);
    }
    let reason: Vec<&[u8]> = words.collect();
    Ok((status, latin1(&reason.join(&b' '))))
}

fn headers(wire: &mut Wire<'_>) -> Result<Vec<(String, String)>, NetError> {
    let mut headers = Vec::new();
    for _ in 0..MOST_HEADERS {
        let line = wire.whole_line()?;
        if line.is_empty() {
            return Ok(headers);
        }
        let colon = line
            .iter()
            .position(|&b| b == b':')
            .ok_or(NetError::BrokeOff)?;
        let (name, value) = line.split_at_checked(colon).ok_or(NetError::BrokeOff)?;
        let value = value.get(1..).unwrap_or_default();
        if name.is_empty()
            || !name.iter().all(u8::is_ascii_graphic)
            || value.iter().any(|&b| matches!(b, b'\r' | 0))
        {
            return Err(NetError::BrokeOff);
        }
        let value = latin1(value);
        let value = value.trim_matches([' ', '\t']).to_owned();
        headers.push((latin1(name), value));
    }
    Err(NetError::TooLong)
}

/// Where the body of an answer ends: never two ways to say it, and no two lengths
fn framing(method: &str, status: u16, headers: &[(String, String)]) -> Result<Framing, NetError> {
    let all = |wanted: &'static str| {
        let named = headers
            .iter()
            .filter(move |(n, _)| n.eq_ignore_ascii_case(wanted));
        named.map(|(_, value)| value.as_str())
    };
    let mut lengths = all("content-length");
    let mut codings = all("transfer-encoding");
    let length = match lengths.next() {
        Some(first) => {
            let digits = !first.is_empty() && first.bytes().all(|b| b.is_ascii_digit());
            if !digits || lengths.any(|other| other != first) {
                return Err(NetError::BrokeOff);
            }
            Some(first.parse::<u64>().map_err(|_| NetError::BrokeOff)?)
        }
        None => None,
    };
    let chunked = match codings.next() {
        Some(coding) => {
            if !coding.eq_ignore_ascii_case("chunked")
                || codings.next().is_some()
                || length.is_some()
            {
                return Err(NetError::BrokeOff);
            }
            true
        }
        None => false,
    };
    Ok(
        if method == "HEAD" || matches!(status, 100..=199 | 204 | 304) {
            Framing::Done
        } else if chunked {
            Framing::Chunks {
                left: 0,
                begun: false,
            }
        } else {
            length.map_or(Framing::Close, Framing::Length)
        },
    )
}

fn is_token(text: &str) -> bool {
    !text.is_empty()
        && text
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"!#$%&'*+-.^_`|~".contains(&b))
}

/// The request line and the headers, as Python's `http.client` writes them
fn head(ask: &Ask<'_>, url: &Url) -> Result<Vec<u8>, NetError> {
    let unsendable = || {
        NetError::Refused(
            "The request couldn't be made: a header held something that can't be sent.".to_owned(),
        )
    };
    if !is_token(ask.method) {
        return Err(NetError::Refused(
            "The request couldn't be made.".to_owned(),
        ));
    }
    let given = |wanted: &str| {
        let mut headers = ask.headers.iter();
        headers.find(|(n, _)| n.eq_ignore_ascii_case(wanted))
    };
    let own_head = given("host").is_some();
    let mut out = format!("{} {} HTTP/1.1\r\n", ask.method, url.target).into_bytes();
    let mut line = |name: &str, value: &str| -> Result<(), NetError> {
        if !is_token(name) {
            return Err(unsendable());
        }
        out.extend_from_slice(name.as_bytes());
        out.extend_from_slice(b": ");
        for c in value.chars() {
            let byte = u8::try_from(c).map_err(|_| unsendable())?;
            if c.is_control() && c != '\t' {
                return Err(unsendable());
            }
            out.push(byte);
        }
        out.extend_from_slice(b"\r\n");
        Ok(())
    };
    let length = match ask.body {
        SendBody::Nothing => None,
        SendBody::Bytes(bytes) => Some(bytes.len() as u64),
        SendBody::Reader(_, length) => Some(length),
    };
    let length = if own_head {
        length
            .filter(|&n| n > 0)
            .or_else(|| matches!(ask.method, "PUT" | "POST" | "PROPFIND").then_some(0))
    } else {
        let host = url.listed.split_once('%').map_or_else(
            || url.listed.clone(),
            |(ip, rest)| {
                let port = rest.split_once(']').map_or("", |(_, port)| port);
                format!("{ip}]{port}")
            },
        );
        line("Host", &host)?;
        if given("accept-encoding").is_none() {
            line("Accept-Encoding", "identity")?;
        }
        length.or_else(|| matches!(ask.method, "PUT" | "POST" | "PATCH").then_some(0))
    };
    let length = length.map(|n| n.to_string());
    if let Some(length) = length.as_deref().filter(|_| !own_head) {
        line("Content-Length", length)?;
    }
    for (name, value) in ask.headers {
        // the body's framing is written here alone, and the host named is the one allowed
        if name.eq_ignore_ascii_case("content-length")
            || name.eq_ignore_ascii_case("transfer-encoding")
            || name.eq_ignore_ascii_case("host") && norm(value) != norm(&url.listed)
        {
            return Err(unsendable());
        }
        line(name, value)?;
    }
    if let Some(length) = length.as_deref().filter(|_| own_head) {
        line("content-length", length)?;
    }
    out.extend_from_slice(b"\r\n");
    Ok(out)
}

/// The address a host name writes out, where it is one
fn written(name: &str) -> Option<IpAddr> {
    let ip = name.split_once('%').map_or(name, |(ip, _)| ip);
    ip.parse().ok() // weakened: a name that is no address is looked up elsewhere
}

fn time_left(inner: &Inner, until: Instant) -> Duration {
    until.saturating_duration_since((inner.clock)())
}

/// The host's addresses, looked up where it isn't written as one
fn look_up(
    inner: &Inner,
    name: &str,
    port: u16,
    until: Instant,
) -> Result<Vec<SocketAddr>, NetError> {
    match name.parse::<IpAddr>() {
        Ok(ip) => Ok(vec![SocketAddr::new(ip, port)]),
        Err(_) => inner
            .lookups
            .find(&inner.resolver, name, port, time_left(inner, until)),
    }
}

/// A connection to the proxy itself
fn reach(
    inner: &Inner,
    proxy: &Proxy,
    wait: Duration,
    until: Instant,
) -> Result<Timed<'static>, NetError> {
    let addresses = look_up(inner, &proxy.host, proxy.port, until)?;
    dial::connect(&addresses, &inner.clock, wait, until)
}

/// A connection that leads to the URL's host: through the proxy, which is asked for `only` or else the name; or
/// straight to `only` or else to the addresses `found`, each judged, looking them up first where none are given. `stop`
/// is asked from the moment there is a connection; what a proxy is asked ends within the wait
fn open<'h>(
    inner: &Inner,
    url: &Url,
    only: Option<IpAddr>,
    proxy: Option<&Proxy>,
    found: Option<Vec<SocketAddr>>,
    (wait, until): (Duration, Instant),
    stop: Option<&'h dyn Fn() -> bool>,
) -> Result<Timed<'h>, NetError> {
    if let Some(proxy) = proxy {
        let mut timed: Timed<'h> = reach(inner, proxy, wait, until)?;
        timed.stop = stop;
        let host = only.map_or_else(|| url.name.clone(), |ip| ip.to_string());
        timed.within_wait(|timed| proxy.open(timed, &host, url.port))?;
        return Ok(timed);
    }
    let addresses = match (only, found) {
        (Some(ip), _) => vec![SocketAddr::new(ip, url.port)],
        (None, Some(found)) => found,
        (None, None) => {
            let found = look_up(inner, &url.name, url.port, until)?;
            permit::judge(inner, found.iter().map(SocketAddr::ip))?;
            found
        }
    };
    let mut timed: Timed<'h> = dial::connect(&addresses, &inner.clock, wait, until)?;
    timed.stop = stop;
    Ok(timed)
}

/// TLS over the connection, its certificate checked for `name`, the handshake within the wait
fn secure<'h>(
    inner: &Inner,
    mut timed: Timed<'h>,
    name: &str,
) -> Result<StreamOwned<ClientConnection, Timed<'h>>, NetError> {
    let mut connection = tls::client(&inner.roots, &inner.kept, name)?;
    timed.within_wait(|timed| {
        while connection.is_handshaking() {
            if let Err(error) = connection.complete_io(timed) {
                return Err(match error.kind() {
                    io::ErrorKind::UnexpectedEof => NetError::Tls,
                    _ => NetError::of(&error),
                });
            }
        }
        Ok(())
    })?;
    Ok(StreamOwned::new(connection, timed))
}

/// Sends all of `bytes` within the wait: a piece the other end takes a little at a time is not given a new one
fn send_all(stream: &mut Stream<'_>, bytes: &[u8]) -> Result<(), NetError> {
    let timed = stream.timed();
    let until = timed.until;
    timed.until = until.min(after((timed.clock)(), timed.wait));
    let sent = stream.write_all(bytes).and_then(|()| stream.flush());
    let timed = stream.timed();
    // what the TLS layer makes of a write that ran out of time doesn't say so
    let late = (timed.clock)() >= timed.until;
    timed.until = until;
    sent.map_err(|error| match late {
        true => NetError::TooSlow,
        false => NetError::of(&error),
    })
}

/// The body in pieces. The error is the connection's where `true` comes with it, else the caller's own
fn send_body(
    stream: &mut Stream<'_>,
    body: SendBody<'_>,
    stop: Option<&dyn Fn() -> bool>,
) -> Result<(), (NetError, bool)> {
    let mut put = |piece: &[u8]| {
        if stop.is_some_and(|stop| stop()) {
            return Err((NetError::BrokeOff, false));
        }
        send_all(stream, piece).map_err(|error| (error, true))
    };
    match body {
        SendBody::Nothing => Ok(()),
        SendBody::Bytes(bytes) => bytes.chunks(PIECE).try_for_each(put),
        SendBody::Reader(reader, mut left) => {
            let mut piece = vec![0; PIECE];
            while left > 0 {
                let most = usize::try_from(left).map_or(PIECE, |left| left.min(PIECE));
                let into = piece.get_mut(..most).unwrap_or_default();
                let n = match reader.read(into) {
                    Ok(0) | Err(_) => return Err((NetError::BrokeOff, false)),
                    Ok(n) => n.min(most),
                };
                put(into.get(..n).unwrap_or_default())?;
                left -= n as u64;
            }
            Ok(())
        }
    }
}

/// The answer's head
fn answer<'h>(
    mut wire: Wire<'h>,
    method: &str,
    wait: Duration,
    most: u64,
) -> Result<Answer<'h>, NetError> {
    wire.stream.timed().wait = wait;
    let mut interim = 0;
    let (status, reason) = loop {
        let (status, reason) = status_line(&mut wire)?;
        if status != 100 {
            break (status, reason);
        }
        headers(&mut wire)?;
        interim += 1;
        if interim == MOST_INTERIM {
            return Err(NetError::TooLong);
        }
    };
    let headers = headers(&mut wire)?;
    let framing = framing(method, status, &headers)?;
    Ok(Answer {
        status,
        reason,
        headers,
        wire,
        framing,
        room: most,
        failed: None,
    })
}

impl Permit<'_> {
    /// The addresses of the URL's host, each judged, once the permit allows the host. Nothing is sent to it, so no
    /// contact is noted
    pub fn addresses(&self, url: &str) -> Result<Vec<IpAddr>, NetError> {
        let url = self.allow(url)?;
        let inner = &*self.gateway;
        let until = after((inner.clock)(), inner.lookups.wait);
        let found = look_up(inner, &url.name, url.port, until)?;
        // each once already, as the lookup gives them
        let ips: Vec<IpAddr> = found.iter().map(SocketAddr::ip).collect();
        self.judge(ips.iter().copied())?;
        Ok(ips)
    }

    /// Sends a request and reads the head of its answer; no redirect is followed. Not to be called from an async task
    pub fn send(&self, r: Ask<'_>) -> Result<Answer<'static>, NetError> {
        self.send_with(r, Heed::default())
    }

    /// [`Permit::send`], watched as `heed` says
    pub fn send_with<'h>(&self, r: Ask<'_>, heed: Heed<'h>) -> Result<Answer<'h>, NetError> {
        let url = self.allow(r.url)?;
        let inner = &*self.gateway;
        // plain HTTP is judged by where it would go, before the contact is noted
        let found = if url.https {
            None
        } else {
            Some(self.plain(&url, &r)?)
        };
        self.record(&url)?;
        self.judge(r.only)?;
        let head = head(&r, &url)?;
        let proxy = match found {
            None => inner
                .policy
                .proxy()
                .filter(|p| !p.bypasses(&url.name, r.only)),
            // an address of this network is reached directly
            Some(_) => None,
        };
        if proxy.is_some() && r.only.is_none() {
            // the proxy is asked for it as it is written, and nothing is looked up that could be judged
            self.judge(written(&url.name))?;
        }
        let timed = open(
            inner,
            &url,
            r.only,
            proxy.as_ref(),
            found,
            (r.wait, r.until),
            heed.stop,
        )?;
        let stream = if url.https {
            Stream::Tls(Box::new(secure(inner, timed, &url.name)?))
        } else {
            Stream::Plain(timed)
        };
        let mut wire = Wire {
            stream,
            held: Vec::new(),
            at: 0,
            deaf: false,
        };
        send_all(&mut wire.stream, &head)?;
        if let Err((failed, connections)) = send_body(&mut wire.stream, r.body, heed.stop) {
            let Some(early) = heed.early.filter(|_| connections) else {
                return Err(failed);
            };
            let timed = wire.stream.timed();
            timed.until = timed.until.min(after((inner.clock)(), early));
            wire.deaf = true;
            return match answer(wire, r.method, early, r.most) {
                Ok(mut refused) if refused.status >= 400 => {
                    refused.wire.stream.timed().wait = r.wait;
                    Ok(refused)
                }
                _ => Err(failed),
            };
        }
        if let Some(limit) = heed.answer {
            let timed = wire.stream.timed();
            timed.until = timed.until.min(after((inner.clock)(), limit));
            timed.wait = limit;
            wire.fill()?;
        }
        answer(wire, r.method, r.wait, r.most)
    }

    /// The addresses a plain HTTP request may go to: every one of them of this network
    fn plain(&self, url: &Url, r: &Ask<'_>) -> Result<Vec<SocketAddr>, NetError> {
        let inner = &*self.gateway;
        if !r.local_http {
            return Err(NetError::Refused(format!(
                "Sanguity won't contact {} without HTTPS: use https://.",
                url.listed
            )));
        }
        let found = match r.only {
            Some(ip) => vec![SocketAddr::new(ip, url.port)],
            None => {
                let found = look_up(inner, &url.name, url.port, r.until)?;
                self.judge(found.iter().map(SocketAddr::ip))?;
                found
            }
        };
        if !found.iter().all(|a| address::takes_plain(a.ip())) {
            return Err(NetError::Refused(format!(
                "{} isn't on the local network, so it would be sent unencrypted over the internet: use https://.",
                url.name
            )));
        }
        Ok(found)
    }

    /// Whether the URL's host is reached, step by step: the name, the connection and, for https, TLS, stopping at the
    /// first that fails. Nothing is sent beyond the handshake. The contact is noted first. Not to be called from an
    /// async task
    pub fn probe(&self, url: &str, wait: Duration) -> Result<Vec<Step>, NetError> {
        let url = self.allow(url)?;
        self.record(&url)?;
        let inner = &*self.gateway;
        let until = after((inner.clock)(), wait.saturating_mul(3));
        let proxy = inner
            .policy
            .proxy()
            .filter(|p| !p.bypasses(&url.name, None));
        let mut steps = Vec::new();
        let mut step = |step, result: Result<String, &NetError>| {
            let ok = result.is_ok();
            let said = result.unwrap_or_else(|failed| failed.why().to_owned());
            steps.push(Step { step, ok, said });
        };
        let found = match &proxy {
            Some(proxy) => {
                self.judge(written(&url.name))?;
                let said = format!(
                    "looked up by the outbound proxy ({}:{})",
                    proxy.host, proxy.port
                );
                step("name", Ok(said));
                None
            }
            None => match look_up(inner, &url.name, url.port, until) {
                Ok(found) => {
                    let ips = found.iter().take(4).map(|a| a.ip().to_string());
                    step("name", Ok(ips.collect::<Vec<_>>().join(", ")));
                    self.judge(found.iter().map(SocketAddr::ip))?;
                    Some(found)
                }
                Err(failed) => {
                    step("name", Err(&failed));
                    return Ok(steps);
                }
            },
        };
        let timed = match open(
            inner,
            &url,
            None,
            proxy.as_ref(),
            found,
            (wait, until),
            None,
        ) {
            Ok(timed) => timed,
            Err(failed) => {
                step("connect", Err(&failed));
                return Ok(steps);
            }
        };
        let through = if proxy.is_some() {
            " through the outbound proxy"
        } else {
            ""
        };
        step("connect", Ok(format!("port {}{through}", url.port)));
        if url.https {
            match secure(inner, timed, &url.name) {
                Ok(tls) => {
                    let version = match tls.conn.protocol_version() {
                        Some(ProtocolVersion::TLSv1_2) => "TLSv1.2",
                        _ => "TLSv1.3",
                    };
                    step(
                        "tls",
                        Ok(format!("{version}, its certificate valid for {}", url.name)),
                    );
                }
                Err(failed) => step("tls", Err(&failed)),
            }
        }
        Ok(steps)
    }
}
