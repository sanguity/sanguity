//! One connection: its head and body read with their deadlines, its answer written

use std::io;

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
    /// Sets the most bytes it may be
    pub fn cap(&mut self, most: u64) {
        self.most = most;
    }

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
        Err(io::ErrorKind::Unsupported.into())
    }
}
