//! What a contact is for, and what is asked before it

use std::marker::PhantomData;
use std::net::IpAddr;

use crate::proxy::Proxy;

/// What a contact is for
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Purpose {
    Provider,
    Notifications,
    Updates,
    Languages,
    Offsite,
}

/// What the server's settings say of a contact
pub trait Policy: Send + Sync {
    /// Why this host may not be contacted for `p`, in words; None where it may
    fn refuse(&self, p: Purpose, host: &str) -> Option<String>;
    /// Why this address may not be connected to, in words; None where it may
    fn refuse_address(&self, ip: IpAddr) -> Option<String>;
    /// The proxy every contact goes through, where one is set
    fn proxy(&self) -> Option<Proxy>;
}

/// Leave to contact some hosts for one purpose
pub struct Permit<'a>(PhantomData<&'a ()>);
