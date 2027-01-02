//! TLS servers on this machine that show a chosen certificate, and what a request to one comes to

use std::io::Write;
use std::path::PathBuf;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};

use crate::common::{Made, OK, bed_with, get, request, server};
use net::{NetError, Roots};
use rcgen::KeyPair;
use rustls::crypto::aws_lc_rs;
use rustls::pki_types::{CertificateDer, PrivateKeyDer, PrivatePkcs8KeyDer};
use rustls::server::{ClientHello, ResolvesServerCert};
use rustls::sign::CertifiedKey;
use rustls::version::{TLS12, TLS13};
use rustls::{ServerConfig, ServerConnection, StreamOwned, SupportedProtocolVersion};

pub const VERSIONS: [&SupportedProtocolVersion; 2] = [&TLS12, &TLS13];

#[derive(Debug)]
struct Fixed(Arc<CertifiedKey>);

impl ResolvesServerCert for Fixed {
    fn resolve(&self, _hello: ClientHello<'_>) -> Option<Arc<CertifiedKey>> {
        Some(self.0.clone())
    }
}

/// A server that shows `chain`, its own certificate first, and signs with `key`, which need not be that one's
pub fn serving(
    chain: &[CertificateDer<'static>],
    key: &KeyPair,
    version: &'static SupportedProtocolVersion,
) -> Made<u16> {
    let provider = Arc::new(aws_lc_rs::default_provider());
    let key = PrivateKeyDer::from(PrivatePkcs8KeyDer::from(key.serialize_der()));
    let key = provider.key_provider.load_private_key(key)?;
    let shown = Arc::new(CertifiedKey::new(chain.to_vec(), key));
    let config = ServerConfig::builder_with_provider(provider)
        .with_protocol_versions(&[version])?
        .with_no_client_auth()
        .with_cert_resolver(Arc::new(Fixed(shown)));
    let config = Arc::new(config);
    server(move |stream| {
        let Ok(connection) = ServerConnection::new(config.clone()) else {
            return;
        };
        let mut tls = StreamOwned::new(connection, stream);
        request(&mut tls);
        // a client that doesn't take the certificate is gone by now
        tls.write_all(OK)
            .and_then(|()| tls.flush())
            .unwrap_or_default(); // weakened: the client may be gone
    })
}

/// A certificate in DER as a PEM file holds it
pub fn pem(der: &[u8]) -> String {
    const LETTERS: &[u8] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let bits: Vec<u8> = der
        .iter()
        .flat_map(|b| (0..8).rev().map(move |i| b >> i & 1))
        .collect();
    let mut text: String = bits
        .chunks(6)
        .map(|six| {
            let value = (0..6).fold(0, |v, i| v * 2 + usize::from(*six.get(i).unwrap_or(&0)));
            char::from(*LETTERS.get(value).unwrap_or(&b'='))
        })
        .collect();
    while !text.len().is_multiple_of(4) {
        text.push('=');
    }
    let mut pem = "-----BEGIN CERTIFICATE-----\n".to_owned();
    for (at, letter) in text.chars().enumerate() {
        pem.push(letter);
        if at % 64 == 63 {
            pem.push('\n');
        }
    }
    pem.push_str("\n-----END CERTIFICATE-----\n");
    pem
}

/// A path under the build's own folder for a test's files, used by no other
pub fn scratch(name: &str) -> PathBuf {
    static NEXT: AtomicUsize = AtomicUsize::new(0);
    let n = NEXT.fetch_add(1, Ordering::SeqCst);
    let name = format!("{name}-{}-{n}", std::process::id());
    PathBuf::from(env!("CARGO_TARGET_TMPDIR")).join(name)
}

/// What a request to `host` comes to under `roots`
pub fn asked_under(roots: Roots, host: &str, port: u16) -> Result<u16, NetError> {
    let bed = bed_with(roots);
    let noted = Mutex::default();
    let host = format!("{host}:{port}");
    let answer = bed
        .permit(&[&host], &noted)
        .send(get(&format!("https://{host}/")));
    answer.map(|answer| answer.status())
}
