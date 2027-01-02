//! What the settings say of contacts with other computers

use std::net::IpAddr;
use std::sync::Arc;

use actions::Desk;
use net::{Policy, Proxy, Purpose};

use crate::log::Log;
use crate::settings::Settings;

/// What the gateway asks before a contact. Until the settings are read here, every contact is refused
pub struct Rules {
    pub desk: Arc<Desk>,
    pub settings: Arc<Settings>,
    pub log: Arc<Log>,
}

impl Policy for Rules {
    fn refuse(&self, _p: Purpose, _host: &str) -> Option<String> {
        Some("Outside contacts are off.".to_owned())
    }

    fn refuse_address(&self, _ip: IpAddr) -> Option<String> {
        Some("Outside contacts are off.".to_owned())
    }

    fn proxy(&self) -> Option<Proxy> {
        None
    }
}

/// The saved proxy password, read once
#[derive(Default)]
pub struct State;
