//! Looks a name up and connects to an address that was judged

use std::io;
use std::net::SocketAddr;
use std::sync::Arc;
use std::time::Instant;

/// What the time is
pub type Clock = Arc<dyn Fn() -> Instant + Send + Sync>;

/// Looks a host's addresses up
pub trait Resolve: Send + Sync {
    fn resolve(&self, name: &str, port: u16) -> io::Result<Vec<SocketAddr>>;
}
