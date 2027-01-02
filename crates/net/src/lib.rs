//! The one way out: every connection Sanguity makes to another computer is made here, under a permit, noted
//! before anything is sent and to an address that was judged.

// a server runs on Linux alone: for a phone there is nothing here
#![cfg(target_os = "linux")]

pub mod address;
pub mod client;
pub mod dial;
pub mod loopback;
pub mod permit;
pub mod proxy;
pub mod tls;
pub mod words;

pub use address::{host_of, local as local_address, norm};
pub use client::{Answer, Ask, Gateway, Heed, SendBody, Step};
pub use dial::{Clock, Resolve};
pub use loopback::loopback;
pub use permit::{NotNoted, Permit, Policy, Purpose};
pub use proxy::{Kind, Proxy};
pub use tls::Roots;
pub use words::NetError;

// what the way out is built on, named here so that it is built on every target before anything uses it
use pycompat as _;
use rustls as _;
use rustls_native_certs as _;
use x509_parser as _;
