//! The server asking itself: a connection to this machine's own address, for `sanguity healthz`, with no permit

use std::io;
use std::net::{SocketAddr, TcpStream};
use std::time::Duration;

use tokio::net::TcpSocket;
use tokio::runtime::Builder;
use tokio::time::timeout;

/// A blocking connection to `at`, which must be a loopback address. `wait` bounds the connecting, and each read and
/// write after it. Not to be called from an async task
pub fn loopback(at: SocketAddr, wait: Duration) -> io::Result<TcpStream> {
    if !at.ip().is_loopback() {
        return Err(io::ErrorKind::PermissionDenied.into());
    }
    let runtime = Builder::new_current_thread().enable_all().build()?;
    let stream = runtime.block_on(async {
        let socket = match at {
            SocketAddr::V4(_) => TcpSocket::new_v4()?,
            SocketAddr::V6(_) => TcpSocket::new_v6()?,
        };
        timeout(wait, socket.connect(at)).await??.into_std()
    })?;
    stream.set_nonblocking(false)?;
    stream.set_read_timeout(Some(wait))?;
    stream.set_write_timeout(Some(wait))?;
    Ok(stream)
}
