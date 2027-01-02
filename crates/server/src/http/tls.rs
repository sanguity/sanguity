//! What the HTTPS and sharing listeners serve TLS with

use std::path::Path;

use rustls::ServerConfig;

use crate::settings::certificate::Refused;

/// What a listener serves TLS with, from the PEM files
pub fn config(_cert: &Path, _key: &Path) -> Result<ServerConfig, Refused> {
    Err("not yet".into())
}
