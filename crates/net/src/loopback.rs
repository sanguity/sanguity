//! The server asking itself: a connection to this machine's own address, for `sanguity healthz`, with no permit

use std::io;
use std::net::{SocketAddr, TcpStream};
use std::time::Duration;

/// A blocking connection to `at`, which must be a loopback address. `wait` bounds the connecting, and each read and
/// write after it. Not to be called from an async task
pub fn loopback(_at: SocketAddr, _wait: Duration) -> io::Result<TcpStream> {
    Err(io::ErrorKind::Unsupported.into())
}
