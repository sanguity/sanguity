//! Looks a name up and connects to an address that was judged

use std::io::{self, Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::sync::mpsc::{self, RecvTimeoutError};
use std::sync::{Arc, Condvar, Mutex, PoisonError};
use std::thread;
use std::time::{Duration, Instant};

use tokio::net::{TcpSocket, lookup_host};
use tokio::runtime::{Builder, Runtime};
use tokio::time::timeout;

use crate::words::NetError;

/// What the time is
pub type Clock = Arc<dyn Fn() -> Instant + Send + Sync>;

/// Looks a host's addresses up
pub trait Resolve: Send + Sync {
    fn resolve(&self, name: &str, port: u16) -> io::Result<Vec<SocketAddr>>;
}

/// The system's own resolver
pub(crate) struct System;

fn runtime() -> io::Result<Runtime> {
    Builder::new_current_thread().enable_all().build()
}

impl Resolve for System {
    fn resolve(&self, name: &str, port: u16) -> io::Result<Vec<SocketAddr>> {
        let runtime = runtime()?;
        runtime.block_on(async { lookup_host((name, port)).await.map(Vec::from_iter) })
    }
}

/// The lookups under way, never more than a set number: one that hangs holds its place until the resolver gives it up
pub(crate) struct Lookups {
    pub(crate) most: usize,
    /// For one lookup, the wait for a place included
    pub(crate) wait: Duration,
    busy: Arc<(Mutex<usize>, Condvar)>,
}

impl Lookups {
    pub(crate) fn new(most: usize, wait: Duration) -> Lookups {
        Lookups {
            most,
            wait,
            busy: Arc::default(),
        }
    }

    /// The host's addresses, in the resolver's order and each once. `until` bounds the wait besides the lookups' own
    pub(crate) fn find(
        &self,
        resolver: &Arc<dyn Resolve>,
        name: &str,
        port: u16,
        left: Duration,
    ) -> Result<Vec<SocketAddr>, NetError> {
        let wait = self.wait.min(left);
        let begun = Instant::now();
        let (count, freed) = &*self.busy;
        let held = count.lock().unwrap_or_else(PoisonError::into_inner);
        let (mut held, _) = freed
            .wait_timeout_while(held, wait, |held| *held >= self.most)
            .unwrap_or_else(PoisonError::into_inner);
        if *held >= self.most {
            return Err(NetError::TooSlow);
        }
        *held += 1;
        drop(held);

        let (send, answer) = mpsc::channel();
        let (resolver, name, busy) = (resolver.clone(), name.to_owned(), self.busy.clone());
        let place = Place(busy);
        thread::Builder::new()
            .name("lookup".to_owned())
            .spawn(move || {
                let _place = place;
                if send.send(resolver.resolve(&name, port)).is_err() {} // weakened: the one asking gave up, so nobody is left to tell
            })
            .map_err(|_| NetError::BrokeOff)?;
        match answer.recv_timeout(wait.saturating_sub(begun.elapsed())) {
            Ok(Ok(found)) => {
                let mut once: Vec<SocketAddr> = Vec::new();
                for address in found {
                    if !once.contains(&address) {
                        once.push(address);
                    }
                }
                if once.is_empty() {
                    Err(NetError::NameNotFound)
                } else {
                    Ok(once)
                }
            }
            Ok(Err(_)) | Err(RecvTimeoutError::Disconnected) => Err(NetError::NameNotFound),
            Err(RecvTimeoutError::Timeout) => Err(NetError::TooSlow),
        }
    }
}

/// One lookup's place, given back when it is dropped
struct Place(Arc<(Mutex<usize>, Condvar)>);

impl Drop for Place {
    fn drop(&mut self) {
        let (count, freed) = &*self.0;
        let mut held = count.lock().unwrap_or_else(PoisonError::into_inner);
        *held = held.saturating_sub(1);
        freed.notify_one();
    }
}

/// How long is left for one read or write: `wait` at most, and never past `until`
pub(crate) fn left(clock: &Clock, wait: Duration, until: Instant) -> io::Result<Duration> {
    let left = until.saturating_duration_since(clock()).min(wait);
    if left.is_zero() {
        return Err(io::ErrorKind::TimedOut.into());
    }
    Ok(left)
}

/// The most one read waits before the stop is asked again
const TICK: Duration = Duration::from_secs(1);

/// `wait` from `now`, and for a wait past any clock, as far as the clock goes
pub(crate) fn after(now: Instant, wait: Duration) -> Instant {
    let far = Duration::from_secs(u64::from(u32::MAX));
    now.checked_add(wait.min(far)).unwrap_or(now)
}

/// A connection whose every read and write has an end
pub(crate) struct Timed<'h> {
    stream: TcpStream,
    pub(crate) clock: Clock,
    pub(crate) wait: Duration,
    pub(crate) until: Instant,
    /// Asked about once a second while a read waits: true ends it
    pub(crate) stop: Option<&'h dyn Fn() -> bool>,
}

impl<'h> Timed<'h> {
    /// Does `work` with all of it to end within the wait, where each read and write alone would start a new one
    pub(crate) fn within_wait<T>(&mut self, work: impl FnOnce(&mut Timed<'h>) -> T) -> T {
        let until = self.until;
        self.until = until.min(after((self.clock)(), self.wait));
        let came = work(self);
        self.until = until;
        came
    }
}

impl Read for Timed<'_> {
    fn read(&mut self, into: &mut [u8]) -> io::Result<usize> {
        let begun = (self.clock)();
        loop {
            if self.stop.is_some_and(|stop| stop()) {
                return Err(io::ErrorKind::ConnectionAborted.into());
            }
            let waited = (self.clock)().saturating_duration_since(begun);
            let left = left(&self.clock, self.wait.saturating_sub(waited), self.until)?;
            let slice = match self.stop {
                Some(_) => left.min(TICK),
                None => left,
            };
            self.stream.set_read_timeout(Some(slice))?;
            match self.stream.read(into) {
                Err(error)
                    if slice < left
                        && matches!(
                            error.kind(),
                            io::ErrorKind::WouldBlock | io::ErrorKind::TimedOut
                        ) => {}
                read => return read,
            }
        }
    }
}

impl Write for Timed<'_> {
    fn write(&mut self, bytes: &[u8]) -> io::Result<usize> {
        let left = left(&self.clock, self.wait, self.until)?;
        self.stream.set_write_timeout(Some(left))?;
        self.stream.write(bytes)
    }

    fn flush(&mut self) -> io::Result<()> {
        self.stream.flush()
    }
}

/// A connection to the first of `addresses` that takes one, each given `wait` at most. The addresses were judged by
/// the caller: nothing is looked up here. It is made on a thread of its own, so that one who calls from an async task
/// is answered too
pub(crate) fn connect(
    addresses: &[SocketAddr],
    clock: &Clock,
    wait: Duration,
    until: Instant,
) -> Result<Timed<'static>, NetError> {
    let stream = thread::scope(|scope| {
        thread::Builder::new()
            .name("connect".to_owned())
            .spawn_scoped(scope, || first_to_take(addresses, clock, wait, until))
            .ok() // weakened: a thread that can't be started is the connection's failure
            .and_then(|made| made.join().ok()) // weakened: and so is one that ended without an answer
            .unwrap_or(Err(NetError::BrokeOff))
    })?;
    Ok(Timed {
        stream,
        clock: clock.clone(),
        wait,
        until,
        stop: None,
    })
}

fn first_to_take(
    addresses: &[SocketAddr],
    clock: &Clock,
    wait: Duration,
    until: Instant,
) -> Result<TcpStream, NetError> {
    let runtime = runtime().map_err(|error| NetError::of(&error))?;
    let mut failed = NetError::NameNotFound;
    for &address in addresses {
        let tried = left(clock, wait, until).and_then(|wait| {
            runtime.block_on(async {
                let socket = match address {
                    SocketAddr::V4(_) => TcpSocket::new_v4()?,
                    SocketAddr::V6(_) => TcpSocket::new_v6()?,
                };
                let stream = timeout(wait, socket.connect(address)).await??.into_std()?;
                stream.set_nonblocking(false)?;
                Ok(stream)
            })
        });
        match tried {
            Ok(stream) => return Ok(stream),
            Err(error) => failed = NetError::of(&error),
        }
    }
    Err(failed)
}
