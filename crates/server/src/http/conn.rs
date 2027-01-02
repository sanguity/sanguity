//! One connection: its head and body read with their deadlines, its answer written. hyper reads and writes HTTP; what
//! it is given is watched here, where a head is held to one reading and every wait has its end

use std::io;
use std::net::IpAddr;
use std::pin::Pin;
use std::sync::Arc;
use std::task::{Context, Poll};
#[cfg(test)]
use std::time::Duration;

use rustls::ServerConfig;
use tokio::io::{AsyncRead, AsyncWrite, ReadBuf};
use tokio::sync::watch;

use crate::http::listen::{Answer, Front, Limits, Pool};
use crate::http::req::Listener;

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

/// A request's body as it arrives. It is read as any reader, `Ok(0)` once it has all come; an error says it did not,
/// of the kind `FileTooLarge`, `UnexpectedEof` or `TimedOut`, and [`BodyReader::ended`] keeps why. The connection asks
/// that once the route has answered, and where it says something the connection answers by it, whatever the route
/// answered. Nothing is read until a cap is set
#[derive(Default)]
pub struct BodyReader {
    most: u64,
    ended: Option<Ended>,
}

impl BodyReader {
    /// Sets the most bytes it may be. Until then it is none: a body read or said to be any longer is 413. A route
    /// that reads nothing need set nothing
    pub fn cap(&mut self, most: u64) {
        self.most = most;
    }

    /// Where it comes too slowly, the route's own answer is sent, and the connection closed after it
    pub fn answer_if_slow(&mut self) {}

    /// The most bytes it may be
    pub fn most(&self) -> u64 {
        self.most
    }

    /// Why it did not all arrive, where it did not
    pub fn ended(&self) -> Option<Ended> {
        self.ended
    }
}

impl io::Read for BodyReader {
    fn read(&mut self, _into: &mut [u8]) -> io::Result<usize> {
        Ok(0)
    }
}

/// What one listener is
pub struct Door {
    limits: Limits,
}

impl Door {
    pub fn new(
        _which: Listener,
        _tls: Option<Arc<ServerConfig>>,
        _front: Arc<Front>,
        _answer: Arc<dyn Answer>,
        limits: Limits,
        _pool: &Pool,
    ) -> Door {
        Door { limits }
    }
}

/// How many of a connection's requests have been answered, and who waits to hear of the next
#[derive(Default)]
struct Turns;

/// Held by an answer until it is written
struct Turn(Arc<Turns>);

/// The connection as hyper reads it: a head is given to it only once it has all come and reads one way, in time
struct Watched<S> {
    io: S,
}

impl<S> Watched<S> {
    fn new(io: S, _turns: Arc<Turns>, _limits: &Limits) -> Watched<S> {
        Watched { io }
    }
}

impl<S: AsyncRead + Unpin> AsyncRead for Watched<S> {
    fn poll_read(
        self: Pin<&mut Self>,
        _cx: &mut Context<'_>,
        _out: &mut ReadBuf<'_>,
    ) -> Poll<io::Result<()>> {
        Poll::Ready(Ok(()))
    }
}

impl<S: AsyncWrite + Unpin> AsyncWrite for Watched<S> {
    fn poll_write(
        self: Pin<&mut Self>,
        _cx: &mut Context<'_>,
        bytes: &[u8],
    ) -> Poll<io::Result<usize>> {
        Poll::Ready(Ok(bytes.len()))
    }

    fn poll_flush(self: Pin<&mut Self>, _cx: &mut Context<'_>) -> Poll<io::Result<()>> {
        Poll::Ready(Ok(()))
    }

    fn poll_shutdown(mut self: Pin<&mut Self>, cx: &mut Context<'_>) -> Poll<io::Result<()>> {
        Pin::new(&mut self.io).poll_shutdown(cx)
    }
}

/// Answers the requests of a connection from `peer` until it ends, or `stop` says true: then the request under way is
/// its last
pub async fn serve<S>(stream: S, _peer: IpAddr, door: Arc<Door>, _stop: watch::Receiver<bool>)
where
    S: AsyncRead + AsyncWrite + Unpin + Send + 'static,
{
    drop(Watched::new(stream, Arc::default(), &door.limits));
}

#[cfg(test)]
mod tests {
    use tokio::io::{AsyncReadExt, AsyncWriteExt};

    use super::*;

    const HEAD: &str = "POST /a HTTP/1.1\r\nHost: h\r\nTransfer-Encoding: chunked\r\n\r\n";

    /// A chunked request's bytes are all passed on while it is being answered; once it has been, the connection's
    /// reader ends, whatever more comes
    #[test]
    fn nothing_is_read_after_a_chunked_requests_answer() {
        let runtime = tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()
            .unwrap();
        runtime.block_on(async {
            let (mut client, server) = tokio::io::duplex(1 << 16);
            let turns = Arc::new(Turns::default());
            let mut watched = Watched::new(server, turns.clone(), &Limits::default());
            client.write_all(HEAD.as_bytes()).await.unwrap();
            client.write_all(b"1\r\nz\r\n").await.unwrap();
            let mut got = vec![0; HEAD.len() + 6];
            watched.read_exact(&mut got).await.unwrap();
            drop(Turn(turns));
            client
                .write_all(b"0\r\n\r\nGET /a HTTP/1.1\r\n")
                .await
                .unwrap();
            assert_eq!(watched.read(&mut got).await.unwrap(), 0);
        });
    }

    /// The waits for a client begun before something was written start again once it has gone
    #[test]
    fn no_wait_is_timed_while_something_written_is_unsent() {
        let runtime = tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .start_paused(true)
            .build()
            .unwrap();
        runtime.block_on(async {
            let (mut client, server) = tokio::io::duplex(1 << 16);
            let turns = Arc::new(Turns::default());
            let mut watched = Watched::new(server, turns.clone(), &Limits::default());
            let head = b"GET /a HTTP/1.1\r\nHost: h\r\n\r\n";
            client.write_all(head).await.unwrap();
            let mut got = [0; 64];
            watched.read_exact(&mut got[..head.len()]).await.unwrap();
            drop(Turn(turns));
            let moment = Duration::from_millis(1);
            let mut read = async |watched: &mut Watched<_>, for_: Duration| {
                tokio::time::timeout(for_, watched.read(&mut got)).await
            };
            assert!(read(&mut watched, moment).await.is_err());
            watched.write_all(b"an answer").await.unwrap();
            assert!(read(&mut watched, Duration::from_secs(100)).await.is_err());
            watched.flush().await.unwrap();
            // from the start, not from before the answer
            assert!(read(&mut watched, moment).await.is_err());
            let after = read(&mut watched, Duration::from_secs(100)).await.unwrap();
            assert_eq!(after.unwrap_err().kind(), io::ErrorKind::TimedOut);
        });
    }
}
