//! A request sent and its answer read, each with an end. A connection carries one request

use std::fmt;
use std::io::{self, Read};
use std::net::IpAddr;
use std::sync::Arc;
use std::time::{Duration, Instant};

use crate::dial::{Clock, Resolve};
use crate::permit::{NotNoted, Permit, Policy, Purpose};
use crate::tls::Roots;
use crate::words::NetError;

/// The way out, as the server holds it
#[derive(Clone, Default)]
pub struct Gateway(std::marker::PhantomData<()>);

impl Gateway {
    /// A gateway that asks `policy`, trusts `roots` and, in demo mode, refuses everything before any lookup
    pub fn new(_policy: Arc<dyn Policy>, _roots: Roots, _demo: bool) -> Gateway {
        Gateway::default()
    }

    /// With another resolver than the system's
    pub fn with_resolver(self, _resolver: Arc<dyn Resolve>) -> Gateway {
        self
    }

    /// With another clock than the machine's
    pub fn with_clock(self, _clock: Clock) -> Gateway {
        self
    }

    /// With other limits than the usual on the lookups under way and on how long one may take
    pub fn with_lookups(self, _most: usize, _wait: Duration) -> Gateway {
        self
    }

    /// Leave to contact `hosts`, asked again at each request, for `p`; `note` records a host before anything is sent
    /// to it
    pub fn permit<'a>(
        &self,
        _p: Purpose,
        hosts: impl Fn() -> Vec<String> + 'a,
        note: impl Fn(&str) -> Result<(), NotNoted> + 'a,
    ) -> Permit<'a> {
        Permit::new(hosts, note)
    }

    /// Whether the proxy in force takes a connection; nothing is sent to it. Not to be called from an async task
    pub fn proxy_answers(&self, _wait: Duration) -> bool {
        false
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

/// What came back
pub struct Answer<'h>(std::marker::PhantomData<&'h ()>);

/// The status alone: the rest is the other side's text
impl fmt::Debug for Answer<'_> {
    fn fmt(&self, _f: &mut fmt::Formatter<'_>) -> fmt::Result {
        Ok(())
    }
}

impl Answer<'_> {
    pub fn status(&self) -> u16 {
        0
    }

    pub fn reason(&self) -> &str {
        ""
    }

    /// The first header of that name, in any case of letters
    pub fn header(&self, _name: &str) -> Option<&str> {
        None
    }

    /// Every header, in the order sent
    pub fn headers(&self) -> &[(String, String)] {
        &[]
    }

    /// The whole body. An answer with more than the most asked for is [`NetError::TooLong`]
    pub fn read_all(&mut self) -> Result<Vec<u8>, NetError> {
        Ok(Vec::new())
    }

    /// Some of the body into `into`; 0 at its end. After a failure, the same failure again
    pub fn next(&mut self, _into: &mut [u8]) -> Result<usize, NetError> {
        Ok(0)
    }
}

impl Read for Answer<'_> {
    fn read(&mut self, _into: &mut [u8]) -> io::Result<usize> {
        Ok(0)
    }
}

impl Permit<'_> {
    /// The addresses of the URL's host, each judged, once the permit allows the host. Nothing is sent to it, so no
    /// contact is noted
    pub fn addresses(&self, _url: &str) -> Result<Vec<IpAddr>, NetError> {
        Ok(Vec::new())
    }

    /// Sends a request and reads the head of its answer; no redirect is followed. Not to be called from an async task
    pub fn send(&self, r: Ask<'_>) -> Result<Answer<'static>, NetError> {
        self.send_with(r, Heed::default())
    }

    /// [`Permit::send`], watched as `heed` says
    pub fn send_with<'h>(&self, _r: Ask<'_>, _heed: Heed<'h>) -> Result<Answer<'h>, NetError> {
        Err(NetError::BrokeOff)
    }

    /// Whether the URL's host is reached, step by step: the name, the connection and, for https, TLS, stopping at the
    /// first that fails. Nothing is sent beyond the handshake. The contact is noted first. Not to be called from an
    /// async task
    pub fn probe(&self, _url: &str, _wait: Duration) -> Result<Vec<Step>, NetError> {
        Ok(Vec::new())
    }
}
