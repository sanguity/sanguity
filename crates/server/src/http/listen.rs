//! Accepts connections and holds how many there may be. The one place that listens

use std::io;
use std::net::SocketAddr;
use std::sync::Arc;
use std::time::Duration;

use rustls::ServerConfig;
use tokio::net::{TcpListener, TcpSocket};
use tokio::signal::unix::{SignalKind, signal};
use tokio::sync::{Semaphore, watch};
use tokio::task::{JoinHandle, JoinSet};
use tokio::time::Instant;

use crate::http::conn::{self, BodyReader, Door};
use crate::http::forwarded::Trusted;
use crate::http::reply::Reply;
use crate::http::req::{Listener, Req};

/// The connections that wait to be accepted
const BACKLOG: u32 = 2048;
/// Between two tellings of one kind of trouble
const TOLD_EVERY: Duration = Duration::from_secs(60);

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
    let mut term = signal(SignalKind::terminate())?;
    let mut interrupt = signal(SignalKind::interrupt())?;
    let (told, stop) = watch::channel(false);
    tokio::spawn(async move {
        tokio::select! {
            _ = term.recv() => {} // weakened: the signal, no failure
            _ = interrupt.recv() => {} // weakened: the signal, no failure
        }
        // no one left to tell is nothing to do
        if told.send(true).is_err() {}
    });
    Ok(stop)
}

fn named(which: Listener) -> &'static str {
    match which {
        Listener::Main => "main",
        Listener::Https => "HTTPS",
        Listener::Sharing => "sharing",
        Listener::Receiver => "phone receiver",
    }
}

/// When each kind of a listener's troubles was last told
struct Teller {
    told: Option<Told>,
    accept: Option<Instant>,
    full: Option<Instant>,
}

impl Teller {
    fn tell(&mut self, trouble: Trouble) {
        let Some(told) = &self.told else {
            return;
        };
        let last = match trouble {
            Trouble::Accept(..) => &mut self.accept,
            Trouble::Full(_) => &mut self.full,
        };
        let now = Instant::now();
        if last.is_none_or(|last| now - last >= TOLD_EVERY) {
            *last = Some(now);
            told(trouble);
        }
    }
}

fn bound(at: SocketAddr) -> io::Result<TcpListener> {
    let socket = match at {
        SocketAddr::V4(_) => TcpSocket::new_v4()?,
        SocketAddr::V6(_) => TcpSocket::new_v6()?,
    };
    socket.set_reuseaddr(true)?;
    socket.bind(at)?;
    socket.listen(BACKLOG)
}

/// Opens every address of `places`, or none, and answers on them until `stop` says true or its sender is gone. Called
/// inside the runtime
pub fn listen(
    places: Places,
    answer: Arc<dyn Answer>,
    limits: Limits,
    pool: &Pool,
    stop: watch::Receiver<bool>,
) -> Result<Running, io::Error> {
    let front = Arc::new(places.front);
    let sharing = places.sharing;
    let wanted = [
        (Listener::Main, places.main.map(|at| (at, None))),
        (
            Listener::Https,
            places.https.map(|(at, tls)| (at, Some(tls))),
        ),
        (Listener::Sharing, sharing),
        (Listener::Receiver, places.receiver.map(|at| (at, None))),
    ];
    let mut sockets = Vec::new();
    for (which, place) in wanted {
        if let Some((at, tls)) = place {
            let opened = bound(at).and_then(|socket| Ok((socket.local_addr()?, socket)));
            let (bound_at, socket) = opened.map_err(|error| {
                let said = format!("The {} listener can't open {at}: {error}", named(which));
                io::Error::new(error.kind(), said)
            })?;
            sockets.push((which, bound_at, socket, tls));
        }
    }
    let open = sockets
        .into_iter()
        .map(|(which, at, socket, tls)| {
            let door = Arc::new(Door::new(
                which,
                tls,
                front.clone(),
                answer.clone(),
                limits.clone(),
                pool,
            ));
            let teller = Teller {
                told: places.told.clone(),
                accept: None,
                full: None,
            };
            let accepting = accept(socket, which, door, teller, stop.clone());
            (which, at, tokio::spawn(accepting))
        })
        .collect();
    Ok(Running { open })
}

async fn accept(
    socket: TcpListener,
    which: Listener,
    door: Arc<Door>,
    mut teller: Teller,
    mut stop: watch::Receiver<bool>,
) {
    let limits = door.limits().clone();
    let room = Arc::new(Semaphore::new(limits.connections));
    let mut connections = JoinSet::new();
    let ending = stop.clone();
    loop {
        let accepted = tokio::select! {
            _ = stop.wait_for(|told| *told) => break, // weakened: the stop, no failure
            accepted = socket.accept() => accepted,
        };
        while connections.try_join_next().is_some() {}
        let (stream, peer) = match accepted {
            Ok(accepted) => accepted,
            Err(error) => {
                // no descriptor left, or the client gone already: try again shortly
                teller.tell(Trouble::Accept(which, error.kind()));
                tokio::time::sleep(Duration::from_millis(100)).await;
                continue;
            }
        };
        let Ok(place) = room.clone().try_acquire_owned() else {
            teller.tell(Trouble::Full(which));
            continue;
        };
        // an answer sent in pieces waits for no acknowledgement
        match stream.set_nodelay(true) {
            Ok(()) | Err(_) => {} // weakened: one that can't be set is a client gone already
        }
        let (door, ending) = (door.clone(), ending.clone());
        connections.spawn(async move {
            conn::serve(stream, peer.ip(), door, ending).await;
            drop(place);
        });
    }
    drop(socket);
    let ended = async { while connections.join_next().await.is_some() {} };
    if tokio::time::timeout(limits.stop, ended).await.is_err() {
        connections.shutdown().await;
    }
}
