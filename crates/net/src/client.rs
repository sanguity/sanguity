//! A request sent and its answer read, each with an end

use std::io::Read;
use std::net::IpAddr;
use std::time::{Duration, Instant};

/// The way out, as the server holds it
#[derive(Default)]
pub struct Gateway;

/// What is sent
pub struct Ask<'a> {
    pub method: &'a str,
    pub url: &'a str,
    pub headers: &'a [(&'a str, &'a str)],
    pub body: SendBody<'a>,
    /// The one address that may be connected to
    pub only: Option<IpAddr>,
    /// For each read and each write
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

/// What came back
pub struct Answer;
