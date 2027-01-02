//! What the HTTPS and sharing listeners serve TLS with

use std::path::Path;
use std::sync::Arc;

use rustls::ServerConfig;
use rustls::crypto::aws_lc_rs::default_provider;
use rustls::sign::SingleCertAndKey;

use crate::settings::certificate::{self, Refused};

/// What a listener serves TLS with, from the PEM files, which are read as where a certificate is saved
pub fn config(cert: &Path, key: &Path) -> Result<ServerConfig, Refused> {
    let pair = certificate::load(cert, key)?;
    let mut config = ServerConfig::builder_with_provider(Arc::new(default_provider()))
        .with_safe_default_protocol_versions()
        .map_err(|_| Refused::from("TLS can't be set up on this server."))?
        .with_no_client_auth()
        .with_cert_resolver(Arc::new(SingleCertAndKey::from(pair)));
    config.alpn_protocols = vec![b"http/1.1".to_vec()];
    Ok(config)
}
