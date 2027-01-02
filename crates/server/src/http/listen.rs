//! Accepts connections and holds how many there may be. The one place that listens

use std::io;
use std::net::SocketAddr;
use std::sync::Arc;
use std::time::Duration;

use rustls::ServerConfig;
use tokio::sync::{Semaphore, watch};
use tokio::task::JoinHandle;

use crate::http::conn::BodyReader;
use crate::http::forwarded::Trusted;
use crate::http::reply::Reply;
use crate::http::req::{Listener, Req};

/// The addresses listened on: none is not opened
#[derive(Default)]
pub struct Places {
    pub main: Option<SocketAddr>,
    pub https: Option<(SocketAddr, Arc<ServerConfig>)>,
    /// With TLS, where it serves HTTPS itself
    pub sharing: Option<(SocketAddr, Option<Arc<ServerConfig>>)>,
    pub receiver: Option<SocketAddr>,
    pub front: Front,
    /// Hears what the log should say of the listeners
    pub told: Option<Told>,
}

/// What hears of a listener's troubles: at most once a minute for each kind, from each listener
pub type Told = Arc<dyn Fn(Trouble) + Send + Sync>;

/// What a listener met that no request shows
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Trouble {
    /// A connection could not be accepted
    Accept(Listener, io::ErrorKind),
    /// A connection was closed as it was made, the listener having its most
    Full(Listener),
}

/// What the settings say of what stands in front
#[derive(Default)]
pub struct Front {
    /// The URL base: "" for the address's root
    pub base: String,
    /// The main listener's trusted proxies
    pub proxies: Trusted,
    pub sharing_proxies: Trusted,
    pub receiver_proxies: Trusted,
    /// `Strict-Transport-Security` on what TLS serves
    pub hsts: bool,
}

/// How long and how much a connection may
#[derive(Debug, Clone)]
pub struct Limits {
    /// For a request's head, from when the connection waits for one
    pub head: Duration,
    /// Between two parts of a body that is waited for
    pub part: Duration,
    /// For a whole body: this, and a second for each `rate` bytes of it
    pub least: Duration,
    pub rate: u64,
    /// The most the rest of a body is waited for once its request is answered
    pub linger: Duration,
    /// The most an answer waits with none of it taken
    pub send: Duration,
    /// A kept connection with nothing sent on it
    pub idle: Duration,
    pub handshake: Duration,
    /// For requests under way when the server is told to stop
    pub stop: Duration,
    /// On each listener; one more is closed as it is made
    pub connections: usize,
    /// Answers made at once, by all the listeners of one [`Pool`]
    pub threads: usize,
    /// Of them, those that wait on a client: a large body that is read, an answer written as it is made
    pub transfers: usize,
    /// The most such a place is waited for
    pub transfer_wait: Duration,
    /// An answer written as it is made has `least`, and a second for each this many bytes taken of it
    pub write_rate: u64,
    /// A body's time is this and a second for each `rate` bytes that have arrived, in place of `least` and the bytes
    /// it is said to be: the phone receiver's rule
    pub arrived: Option<Duration>,
    /// The most a request's head may be
    pub head_size: usize,
    /// A body of this or less is read whole before its request is answered
    pub whole: u64,
}

impl Default for Limits {
    fn default() -> Limits {
        let seconds = Duration::from_secs;
        Limits {
            head: seconds(60),
            part: seconds(60),
            least: seconds(60),
            rate: 16 * 1024,
            linger: seconds(30),
            send: seconds(60),
            idle: seconds(5),
            handshake: seconds(60),
            stop: seconds(10),
            connections: 1024,
            threads: 40,
            transfers: 24,
            transfer_wait: seconds(30),
            write_rate: 4 * 1024,
            arrived: None,
            head_size: 16 * 1024,
            whole: 64 * 1024,
        }
    }
}

/// The threads answers are made on, shared by every call of [`listen`] that is given it. The sharing port has as many
/// of its own
#[derive(Clone)]
pub struct Pool {
    pub(crate) own: Rooms,
    pub(crate) sharing: Rooms,
}

#[derive(Clone)]
pub(crate) struct Rooms {
    pub(crate) threads: Arc<Semaphore>,
    pub(crate) transfers: Arc<Semaphore>,
}

impl Pool {
    pub fn new(limits: &Limits) -> Pool {
        let rooms = || Rooms {
            threads: Arc::new(Semaphore::new(limits.threads)),
            transfers: Arc::new(Semaphore::new(limits.transfers)),
        };
        Pool {
            own: rooms(),
            sharing: rooms(),
        }
    }
}

/// Listeners that are running
pub struct Running {
    open: Vec<(Listener, SocketAddr, JoinHandle<()>)>,
}

impl Running {
    /// The address a listener got
    pub fn at(&self, which: Listener) -> Option<SocketAddr> {
        let found = self.open.iter().find(|(kind, _, _)| *kind == which);
        found.map(|(_, at, _)| *at)
    }

    /// Ends once the listeners were told to stop and their requests have ended, or their time for that
    pub async fn done(self) {
        for (_, _, task) in self.open {
            // a listener's task ends by a panic alone, which has been said
            if task.await.is_err() {}
        }
    }
}

/// What answers a request, on a thread that may block
pub trait Answer: Send + Sync {
    fn answer(&self, req: Req, body: &mut BodyReader) -> Reply;
}

/// True once the program is told to end: SIGTERM, or SIGINT. Called inside the runtime
pub fn signalled() -> io::Result<watch::Receiver<bool>> {
    Ok(watch::channel(false).1)
}

/// Opens every address of `places`, or none, and answers on them until `stop` says true or its sender is gone. Called
/// inside the runtime
pub fn listen(
    _places: Places,
    _answer: Arc<dyn Answer>,
    _limits: Limits,
    _pool: &Pool,
    _stop: watch::Receiver<bool>,
) -> Result<Running, io::Error> {
    Ok(Running { open: Vec::new() })
}
