//! The built-in HTTPS certificate

use std::path::{Path, PathBuf};

use rustls::crypto::aws_lc_rs::default_provider;
use rustls::pki_types::pem::PemObject;
use rustls::pki_types::{CertificateDer, PrivateKeyDer};
use rustls::sign::CertifiedKey;
use x509_parser::certificate::X509Certificate;
use x509_parser::extensions::{GeneralName, ParsedExtension};
use x509_parser::oid_registry::OID_X509_EXT_BASIC_CONSTRAINTS;
use x509_parser::prelude::FromDer;
use x509_parser::public_key::PublicKey;
use x509_parser::x509::SubjectPublicKeyInfo;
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
const OTHER_KIND: &str = "This server can't use this kind of key: use RSA (2048 to 8192 bits), P-256, P-384, P-521 or \
                          Ed25519.";
const OTHER_HEADING: &str = "This server can't read a certificate headed “X509 CERTIFICATE” or “TRUSTED CERTIFICATE”: \
                             write each one again with openssl x509 -in cert.pem, which heads it CERTIFICATE.";

const RSA: &str = "1.2.840.113549.1.1.1";
const EC: &str = "1.2.840.10045.2.1";
const ED25519: &str = "1.3.101.112";
/// P-256, P-384 and P-521
const CURVES: [&str; 3] = ["1.2.840.10045.3.1.7", "1.3.132.0.34", "1.3.132.0.35"];
/// The mark a file of text may start with
const BOM: &[u8] = b"\xef\xbb\xbf";

/// A certificate's chain and its key, as the server serves them: the one way both are read. What serves them hands what
/// is given back to `rustls::ConfigBuilder::with_cert_resolver` as a `rustls::sign::SingleCertAndKey`. Whether the
/// certificate has expired is not looked at
pub fn load(cert: &Path, key: &Path) -> Result<CertifiedKey, Refused> {
    let read = |path: &Path| {
        read_whole(path, MOST_PEM).map_err(|error| match error {
            // 0.4.2 names the certificate's file for either
            ReadError::Io(std::io::ErrorKind::NotFound) => {
                Refused::from(format!("There's no file at {}.", cert.display()))
            }
            error => format!("The certificate or key couldn't be read ({error}).").into(),
        })
    };
    let certificates = read(cert)?;
    let certificates = unmarked(&certificates);
    let key = Zeroizing::new(read(key)?);
    let key = unmarked(&key);
    let headed = |label: &[u8]| {
        certificates
            .split(|byte| matches!(byte, b'\n' | b'\r'))
            .any(|line| line.starts_with(label))
    };
    if headed(b"-----BEGIN X509 CERTIFICATE-----") || headed(b"-----BEGIN TRUSTED CERTIFICATE-----")
    {
        return Err(OTHER_HEADING.into());
    }
    let chain = CertificateDer::pem_slice_iter(certificates)
        .collect::<Result<Vec<_>, _>>()
        .map_err(|_| DONT_LOAD)?;
    for one in &chain {
        X509Certificate::from_der(one).map_err(|_| DONT_LOAD)?;
    }
    let own = own_of(&chain)?;
    let own = own.public_key();
    let holds = |words: &[u8]| key.windows(words.len()).any(|held| held == words);
    if !usable(own) && holds(b"PRIVATE KEY-----") && !holds(b"ENCRYPTED") {
        return Err(OTHER_KIND.into());
    }
    let key = PrivateKeyDer::from_pem_slice(key).map_err(|_| DONT_LOAD)?;
    let signs = default_provider()
        .key_provider
        .load_private_key(key)
        .map_err(|_| DONT_LOAD)?;
    let public = signs.public_key().ok_or(DONT_LOAD)?;
    let (_, public) = SubjectPublicKeyInfo::from_der(&public).map_err(|_| DONT_LOAD)?;
    if !same_key(own, &public) {
        return Err(DONT_LOAD.into());
    }
    // not `CertifiedKey::from_der`, which refuses version 1 and any critical extension it doesn't know
    Ok(CertifiedKey::new(chain, signs))
}

/// The chain's own certificate, its first, with nothing after it, nothing said twice, and its list of names and its
/// limits readable
fn own_of<'a>(chain: &'a [CertificateDer<'_>]) -> Result<X509Certificate<'a>, Refused> {
    let (after, own) = chain
        .first()
        .and_then(|own| X509Certificate::from_der(own).ok()) // weakened: any failure is the one refusal
        .ok_or(DONT_LOAD)?;
    own.extensions_map().map_err(|_| DONT_LOAD)?;
    own.subject_alternative_name().map_err(|_| DONT_LOAD)?;
    let unread = own.extensions().iter().any(|extension| {
        extension.oid == OID_X509_EXT_BASIC_CONSTRAINTS
            && matches!(
                extension.parsed_extension(),
                ParsedExtension::ParseError { .. }
            )
    });
    if !after.is_empty() || unread {
        return Err(DONT_LOAD.into());
    }
    Ok(own)
}

fn unmarked(file: &[u8]) -> &[u8] {
    file.strip_prefix(BOM).unwrap_or(file)
}

/// Whether a certificate's key is of a kind this server signs with
fn usable(key: &SubjectPublicKeyInfo<'_>) -> bool {
    match key.algorithm.algorithm.to_id_string().as_str() {
        RSA => {
            matches!(key.parsed(), Ok(PublicKey::RSA(rsa)) if (2048..=8192).contains(&bits(rsa.modulus)))
        }
        EC => curve(key).is_some_and(|curve| CURVES.contains(&curve.as_str())),
        kind => kind == ED25519,
    }
}

/// How many bits a number written big end first has
fn bits(number: &[u8]) -> usize {
    let mut digits = number.iter().skip_while(|byte| **byte == 0);
    let first = digits
        .next()
        .map_or(0, |byte| 8 - byte.leading_zeros() as usize);
    first + 8 * digits.count()
}

/// An elliptic curve key's curve, where it is named
fn curve(key: &SubjectPublicKeyInfo<'_>) -> Option<String> {
    let named = key.algorithm.parameters.as_ref()?.as_oid().ok()?; // weakened: a curve written out has no name
    Some(named.to_id_string())
}

/// Whether the key loaded is the certificate's: of one algorithm and curve, and the same numbers, however the
/// certificate writes them
fn same_key(certificate: &SubjectPublicKeyInfo<'_>, key: &SubjectPublicKeyInfo<'_>) -> bool {
    let algorithm = &certificate.algorithm.algorithm;
    if *algorithm != key.algorithm.algorithm {
        return false;
    }
    let (held, own) = (
        &*certificate.subject_public_key.data,
        &*key.subject_public_key.data,
    );
    if algorithm.to_id_string() != EC {
        return held == own;
    }
    // a point may be written short: its first coordinate, and whether the second is odd
    let short = || match (held.split_first(), own.split_first()) {
        (Some((&mark @ (2 | 3), x)), Some((4, both))) => {
            both.get(..x.len()) == Some(x) && both.last().is_some_and(|last| last & 1 == mark & 1)
        }
        _ => false,
    };
    curve(certificate) == curve(key) && (held == own || short())
}

/// A certificate and its key, checked as the server loads them: the key must be the certificate's own, and an expired
/// certificate isn't taken
pub fn certificate(cert: &Path, key: &Path, now: i64) -> Result<Cert, Refused> {
    let loaded = load(cert, key)?;
    let parsed = own_of(&loaded.cert)?;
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
