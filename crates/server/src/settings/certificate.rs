//! The built-in HTTPS certificate

use std::path::{Path, PathBuf};

use rustls::crypto::aws_lc_rs::default_provider;
use rustls::pki_types::pem::PemObject;
use rustls::pki_types::{CertificateDer, PrivateKeyDer};
use rustls::sign::CertifiedKey;
use x509_parser::certificate::X509Certificate;
use x509_parser::extensions::GeneralName;
use x509_parser::prelude::FromDer;
use zeroize::Zeroizing;

pub use crate::settings::checks::Refused;
use crate::settings::checks::{Values, host_of, names_cover};
use crate::settings::defs::Name;
use crate::settings::environment::{ReadError, read_whole};

/// The most a certificate's or a key's file may be
pub const MOST_PEM: u64 = 1 << 20;
/// How long before it expires a certificate is warned about
const WARN_DAYS: i64 = 30;
/// The most names that are told of a certificate
const NAMES_MOST: usize = 20;
const DAY: i64 = 86_400;

/// A certificate that was taken
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Cert {
    /// The names and then the addresses it is for
    pub names: Vec<String>,
    /// Seconds from 1970
    pub expires: i64,
    pub days_left: i64,
    /// Whether it expires within 30 days
    pub warn: bool,
}

const DONT_LOAD: &str = "The certificate and key don't load together: check that both are PEM files, that the key is \
                         the certificate's own, and that it isn't protected by a passphrase.";

/// A certificate and its key, checked as the server loads them: the key must be the certificate's own, and an expired
/// certificate isn't taken
pub fn certificate(cert: &Path, key: &Path, now: i64) -> Result<Cert, Refused> {
    let read = |path: &Path| {
        read_whole(path, MOST_PEM).map_err(|error| match error {
            // 0.4.2 names the certificate's file for either
            ReadError::Io(std::io::ErrorKind::NotFound) => {
                Refused::from(format!("There's no file at {}.", cert.display()))
            }
            error => format!("The certificate or key couldn't be read ({error}).").into(),
        })
    };
    let chain = CertificateDer::pem_slice_iter(&read(cert)?)
        .collect::<Result<Vec<_>, _>>()
        .map_err(|_| DONT_LOAD)?;
    let own = chain.first().cloned().ok_or(DONT_LOAD)?;
    let key = Zeroizing::new(read(key)?);
    let key = PrivateKeyDer::from_pem_slice(&key).map_err(|_| DONT_LOAD)?;
    for one in &chain {
        X509Certificate::from_der(one).map_err(|_| DONT_LOAD)?;
    }
    CertifiedKey::from_der(chain, key, &default_provider()).map_err(|_| DONT_LOAD)?;
    let (_, parsed) = X509Certificate::from_der(&own).map_err(|_| DONT_LOAD)?;
    let expires = parsed.validity().not_after.timestamp();
    if expires <= now {
        return Err("That certificate has expired: renew it first.".into());
    }
    let days_left = (expires - now).div_euclid(DAY);
    let mut names = names(&parsed)?;
    names.truncate(NAMES_MOST);
    Ok(Cert {
        names,
        expires,
        days_left,
        warn: days_left <= WARN_DAYS,
    })
}

/// The names and then the addresses a certificate is for; without a list of them, its subject's common names
fn names(cert: &X509Certificate<'_>) -> Result<Vec<String>, Refused> {
    let Some(list) = cert.subject_alternative_name().map_err(|_| DONT_LOAD)? else {
        return Ok(cert
            .subject()
            .iter_common_name()
            .filter_map(|name| name.as_str().ok().map(str::to_owned))
            .collect());
    };
    let (mut names, mut addresses) = (Vec::new(), Vec::new());
    for name in &list.value.general_names {
        match name {
            GeneralName::DNSName(name) => names.push((*name).to_owned()),
            GeneralName::IPAddress(bytes) => {
                let ip = <[u8; 4]>::try_from(*bytes)
                    .map(std::net::IpAddr::from)
                    .or_else(|_| <[u8; 16]>::try_from(*bytes).map(std::net::IpAddr::from));
                addresses.extend(ip.map(|ip| ip.to_string()));
            }
            _ => {}
        }
    }
    names.extend(addresses);
    Ok(names)
}

/// Built-in HTTPS's certificate and key in these values, by their whole paths; None while it is off
pub fn https_files(values: &Values, data: &Path) -> Option<(PathBuf, PathBuf)> {
    let file = |name| {
        let file = values.get(&name).filter(|file| !file.is_empty())?;
        Some(data.join(file.to_string()))
    };
    Some((file(Name::HttpsCert)?, file(Name::HttpsKey)?))
}

/// What the sharing port's settings among these leave to put right, in a sentence: a port without its address, the
/// built-in certificate where there is none, or a certificate that doesn't name the address' host. A certificate that
/// isn't taken is said where built-in HTTPS is
pub fn sharing_warning(values: &Values, data: &Path, now: i64) -> Option<String> {
    let held = |name| values.get(&name).filter(|value| !value.is_empty());
    held(Name::SharingPort)?;
    let Some(address) = held(Name::SharingAddress) else {
        return Some(
            "The sharing port is set without a sharing address: give the address people will open links at, or empty \
             the port."
                .to_owned(),
        );
    };
    held(Name::SharingTls).filter(|tls| tls.to_string() == "builtin")?;
    let Some((cert, key)) = https_files(values, data) else {
        return Some(
            "The sharing port's HTTPS is Built-in certificate, but built-in HTTPS has no certificate and key: set \
             them under Host, or choose Off."
                .to_owned(),
        );
    };
    let names = certificate(&cert, &key, now).ok()?.names; // weakened: said where built-in HTTPS is set
    let host = host_of(&address.to_string());
    if names_cover(&names, &host) {
        return None;
    }
    let shown = names.iter().take(5).cloned().collect::<Vec<_>>();
    Some(format!(
        "The built-in certificate is for {}, not {host}: browsers will warn on the sharing address until it names {host}.",
        shown.join(", ")
    ))
}
