//! What a contact is for, and what is asked before it

use std::collections::HashSet;
use std::net::IpAddr;
use std::sync::{Arc, Mutex, PoisonError};

use pycompat::text::lower;

use crate::address::{self, Url, norm};
use crate::client::Inner;
use crate::proxy::Proxy;
use crate::words::NetError;

const DEMO_SAID: &str = "Demo mode makes no outside contact.";

/// What a contact is for
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Purpose {
    Provider,
    Notifications,
    Updates,
    Languages,
    Offsite,
    /// An admin's test of whether a host is reached: only the master switch and the blocks govern it
    Reachability,
}

impl Purpose {
    /// As activity and the page show it
    pub fn words(self) -> &'static str {
        match self {
            Self::Provider => "Sign-in provider",
            Self::Notifications => "Notification server",
            Self::Updates => "Update check",
            Self::Languages => "Text recognition language",
            Self::Offsite => "Off-site backups",
            Self::Reachability => "Reachability test",
        }
    }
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

/// The note of a contact couldn't be made
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct NotNoted;

type Hosts<'a> = Box<dyn Fn() -> Vec<String> + 'a>;
type Note<'a> = Box<dyn Fn(&str) -> Result<(), NotNoted> + 'a>;

/// Leave to contact some hosts for one purpose
pub struct Permit<'a> {
    pub(crate) gateway: Arc<Inner>,
    purpose: Purpose,
    hosts: Hosts<'a>,
    note: Note<'a>,
    noted: Mutex<HashSet<String>>,
}

impl<'a> Permit<'a> {
    pub(crate) fn new(
        gateway: Arc<Inner>,
        purpose: Purpose,
        hosts: impl Fn() -> Vec<String> + 'a,
        note: impl Fn(&str) -> Result<(), NotNoted> + 'a,
    ) -> Permit<'a> {
        Permit {
            gateway,
            purpose,
            hosts: Box::new(hosts),
            note: Box::new(note),
            noted: Mutex::default(),
        }
    }

    /// The URL read, and the host allowed: demo mode, the switches and blocks, then the permit's hosts as they are now
    pub(crate) fn allow(&self, url: &str) -> Result<Url, NetError> {
        let url = address::read(url)?;
        if self.gateway.demo {
            return Err(NetError::Refused(DEMO_SAID.to_owned()));
        }
        let host = norm(&url.listed);
        if let Some(why) = self.gateway.policy.refuse(self.purpose, &host) {
            return Err(NetError::Refused(why));
        }
        if !(self.hosts)().iter().any(|allowed| norm(allowed) == host) {
            return Err(NetError::Refused(format!(
                "Sanguity won't contact {host}: it isn't one of the hosts allowed for {}.",
                lower(self.purpose.words())
            )));
        }
        Ok(url)
    }

    /// The contact recorded, once for each host
    pub(crate) fn record(&self, url: &Url) -> Result<(), NetError> {
        let host = norm(&url.listed);
        let mut noted = self.noted.lock().unwrap_or_else(PoisonError::into_inner);
        if !noted.contains(&host) {
            (self.note)(&host).map_err(|NotNoted| NetError::NotNoted)?;
            noted.insert(host);
        }
        Ok(())
    }

    /// That none of the addresses is blocked, in any form it is written
    pub(crate) fn judge(&self, ips: impl IntoIterator<Item = IpAddr>) -> Result<(), NetError> {
        judge(&self.gateway, ips)
    }
}

pub(crate) fn judge(
    gateway: &Inner,
    ips: impl IntoIterator<Item = IpAddr>,
) -> Result<(), NetError> {
    for ip in ips {
        for form in address::judged_as(ip) {
            if let Some(why) = gateway.policy.refuse_address(form) {
                return Err(NetError::Refused(why));
            }
        }
    }
    Ok(())
}
