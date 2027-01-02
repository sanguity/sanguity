//! The certificates trusted and the name checked on a connection out. Of the trusted, only a certificate that may
//! issue others is a root; any other is taken only where a server shows it as its own

use std::collections::HashSet;
use std::io;
use std::os::unix::fs::MetadataExt;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex, PoisonError};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

use rustls::client::danger::{HandshakeSignatureValid, ServerCertVerified, ServerCertVerifier};
use rustls::client::{WebPkiServerVerifier, verify_server_name};
use rustls::crypto::{self, WebPkiSupportedAlgorithms, aws_lc_rs};
use rustls::pki_types::{CertificateDer, ServerName, TrustAnchor, UnixTime};
use rustls::server::ParsedCertificate;
use rustls::{
    CertificateError, ClientConfig, ClientConnection, DigitallySignedStruct, Error, RootCertStore,
    SignatureScheme,
};
use rustls_native_certs::{ErrorKind, load_certs_from_paths};
use x509_parser::certificate::X509Certificate;
use x509_parser::extensions::{GeneralName, ParsedExtension};
use x509_parser::prelude::FromDer;
use x509_parser::x509::X509Version;

use crate::words::NetError;

/// Where the certificates trusted are
#[derive(Default, Clone)]
pub struct Roots {
    /// A file of certificates in PEM, as `SSL_CERT_FILE` names one; None: the system's
    pub file: Option<PathBuf>,
    /// Folders of them under their hashed names, as `SSL_CERT_DIR`, which may name several with `:` between; none:
    /// the system's
    pub dirs: Vec<PathBuf>,
    /// Certificates in DER trusted besides
    pub extra: Vec<Vec<u8>>,
}

/// Where Linux systems keep their certificates
const FILES: [&str; 3] = [
    "/etc/ssl/certs/ca-certificates.crt",
    "/etc/pki/tls/certs/ca-bundle.crt",
    "/etc/ssl/cert.pem",
];
const FOLDER: &str = "/etc/ssl/certs";

/// What a file looked like when it was read: its path, and where it is, its size and its times
type Stamp = (PathBuf, Option<(u64, u64, i64, i64, i64, i64)>);

/// How old the newest of the files must be for what was read of them to be kept: a file system's clock moves in steps,
/// and one written again within a step at the same size looks as it did
const SETTLED: Duration = Duration::from_secs(2);

/// Whether a failure to read says something about this moment, not about what is there
fn passes(error: &io::Error) -> bool {
    !matches!(
        error.kind(),
        io::ErrorKind::NotFound | io::ErrorKind::PermissionDenied
    )
}

/// Whether a folder's entry has the name OpenSSL looks a certificate up by: eight hex digits, a dot and a number
fn is_hashed(name: &str) -> bool {
    name.split_once('.').is_some_and(|(hash, number)| {
        hash.len() == 8
            && hash.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'))
            && !number.is_empty()
            && number.bytes().all(|b| b.is_ascii_digit())
    })
}

/// Where certificates are read from, as it was when looked at
struct Places {
    /// The file and the folders' hashed names
    files: Vec<PathBuf>,
    /// Theirs and the folders' own
    stamps: Vec<Stamp>,
    /// False where something couldn't be looked at or read for now
    whole: bool,
}

impl Places {
    fn stamp(&mut self, path: PathBuf) {
        // what can't be looked at fails to be read too, and is told there
        let seen = std::fs::metadata(&path).ok().map(|m| {
            // weakened: a file that can't be looked at is stamped as absent
            (
                m.ino(),
                m.size(),
                m.mtime(),
                m.mtime_nsec(),
                m.ctime(),
                m.ctime_nsec(),
            )
        });
        self.stamps.push((path, seen));
    }

    fn folder(&mut self, dir: PathBuf) {
        match std::fs::read_dir(&dir) {
            Ok(entries) => {
                for entry in entries {
                    match entry {
                        Ok(entry) if entry.file_name().to_str().is_some_and(is_hashed) => {
                            self.files.push(entry.path());
                            self.stamp(entry.path());
                        }
                        Ok(_) => {}
                        Err(error) => self.whole &= !passes(&error),
                    }
                }
            }
            Err(error) => self.whole &= !passes(&error),
        }
        self.stamp(dir);
    }

    /// Whether every file has stood long enough that a change to it would show
    fn settled(&self) -> bool {
        let now = SystemTime::now().duration_since(UNIX_EPOCH);
        let Ok(now) = now.map(|now| now.as_nanos()) else {
            return false;
        };
        let at = |secs: i64, nanos: i64| {
            let all = i128::from(secs) * 1_000_000_000 + i128::from(nanos);
            u128::try_from(all).unwrap_or_default()
        };
        self.stamps.iter().all(|(_, seen)| {
            seen.is_none_or(|(_, _, m, mn, c, cn)| {
                now.saturating_sub(at(m, mn).max(at(c, cn))) >= SETTLED.as_nanos()
            })
        })
    }
}

impl Roots {
    /// The file and the folders certificates are read from, looked at
    fn places(&self) -> Places {
        let system = FILES.iter().map(Path::new).find(|file| file.is_file());
        let file = self.file.as_deref().or(system).map(Path::to_owned);
        let dirs: Vec<PathBuf> = if self.dirs.is_empty() {
            let system = Some(PathBuf::from(FOLDER)).filter(|dir| dir.is_dir());
            system.into_iter().collect()
        } else {
            let named = self.dirs.iter().flat_map(std::env::split_paths);
            named.filter(|dir| !dir.as_os_str().is_empty()).collect()
        };
        let mut places = Places {
            files: Vec::new(),
            stamps: Vec::new(),
            whole: true,
        };
        if let Some(file) = file {
            places.files.push(file.clone());
            places.stamp(file);
        }
        dirs.into_iter().for_each(|dir| places.folder(dir));
        places.files.sort();
        places.stamps.sort();
        places
    }

    /// The certificates as they are now: what is read is trusted, and what can't be read isn't
    fn read(&self, places: &mut Places) -> Vec<CertificateDer<'static>> {
        let mut read = Vec::new();
        for file in &places.files {
            let loaded = load_certs_from_paths(Some(file), None);
            read.extend(loaded.certs);
            for error in loaded.errors {
                places.whole &= match error.kind {
                    ErrorKind::Io { inner, .. } => !passes(&inner),
                    ErrorKind::Pem(_) => true,
                    _ => false,
                };
            }
        }
        read.extend(self.extra.iter().cloned().map(CertificateDer::from));
        read
    }
}

/// The trusted certificates, sorted by what each is good for
#[derive(Default)]
struct Trusted {
    /// Every one: a server may show any of them as its own
    all: Vec<CertificateDer<'static>>,
    /// Those that may issue others and end a chain, each with its first and last second
    roots: Vec<(TrustAnchor<'static>, i64, i64)>,
    /// Those that may issue others and were issued themselves: a step to a root, never the end
    between: Vec<CertificateDer<'static>>,
}

impl Trusted {
    fn sort(all: Vec<CertificateDer<'static>>) -> Trusted {
        let mut trusted = Trusted::default();
        for certificate in &all {
            if let Some((first, last)) = root_dates(certificate) {
                let mut store = RootCertStore::empty();
                if store.add(certificate.clone()).is_ok() {
                    let anchors = store.roots.into_iter();
                    trusted
                        .roots
                        .extend(anchors.map(|anchor| (anchor, first, last)));
                }
            } else if is_step(certificate)
                && read(certificate).is_some_and(|parsed| !self_issued(&parsed))
            {
                trusted.between.push(certificate.clone());
            }
        }
        trusted.all = all;
        trusted
    }
}

/// The trusted certificates as last read, kept while the files they came from stay as they were
#[derive(Default)]
pub(crate) struct Kept(Mutex<Option<(Vec<Stamp>, Arc<Trusted>)>>);

impl Kept {
    fn trusted(&self, roots: &Roots) -> Arc<Trusted> {
        let mut places = roots.places();
        let mut kept = self.0.lock().unwrap_or_else(PoisonError::into_inner);
        if let Some((_, trusted)) = kept.as_ref().filter(|(seen, _)| *seen == places.stamps) {
            return trusted.clone();
        }
        // asked before the reading: what changes under it is read again
        let settled = places.settled();
        let trusted = Arc::new(Trusted::sort(roots.read(&mut places)));
        *kept = (settled && places.whole).then(|| (places.stamps, trusted.clone()));
        trusted
    }
}

/// A certificate's fields, where nothing follows it, every extension of a kind that is known can be read and none is
/// there twice: what is not so read is not taken for absent
fn read(certificate: &[u8]) -> Option<X509Certificate<'_>> {
    let (rest, parsed) = X509Certificate::from_der(certificate).ok()?; // weakened: what can't be read is not trusted
    let mut seen = HashSet::new();
    let whole = parsed.extensions().iter().all(|extension| {
        let unread = matches!(
            extension.parsed_extension(),
            ParsedExtension::ParseError { .. }
        );
        !unread && seen.insert(&extension.oid)
    });
    (rest.is_empty() && whole).then_some(parsed)
}

/// Whether a key of this kind makes signatures of that method, both by their object identifiers
fn signs_with(key: &str, method: &str) -> bool {
    // the methods with SHA-3 are numbered in one list, by the kind of key
    let numbered = |from: u8, to: u8| {
        let number = method.strip_prefix("2.16.840.1.101.3.4.3.");
        let number = number.and_then(|n| n.parse::<u8>().ok()); // weakened: a method with no number is none of them
        number.is_some_and(|n| (from..=to).contains(&n))
    };
    match key {
        "1.2.840.113549.1.1.1" => method.starts_with("1.2.840.113549.1.1.") || numbered(13, 16),
        "1.2.840.10045.2.1" => method.starts_with("1.2.840.10045.4.") || numbered(9, 12),
        "1.2.840.10040.4.1" => method == "1.2.840.10040.4.3" || numbered(1, 8),
        // RSA-PSS, Ed25519 and Ed448 name the key and the method alike
        key => method == key,
    }
}

/// Whether it is signed by the name it is for, as far as its fields say: where it tells which key or certificate
/// signed it, that is its own
fn self_issued(parsed: &X509Certificate<'_>) -> bool {
    let mut own_key = None;
    for extension in parsed.extensions() {
        if let ParsedExtension::SubjectKeyIdentifier(id) = extension.parsed_extension() {
            own_key = Some(id);
        }
    }
    let signer_is_itself = parsed.extensions().iter().all(|extension| {
        let ParsedExtension::AuthorityKeyIdentifier(signer) = extension.parsed_extension() else {
            return true;
        };
        let key = match (&signer.key_identifier, own_key) {
            (Some(signer), Some(own)) => signer == own,
            _ => true,
        };
        let serial = signer
            .authority_cert_serial
            .is_none_or(|serial| serial == parsed.raw_serial());
        let mut names = signer.authority_cert_issuer.iter().flatten();
        let named = names.find_map(|name| match name {
            GeneralName::DirectoryName(name) => Some(name.as_raw() == parsed.issuer().as_raw()),
            _ => None,
        });
        key && serial && named.unwrap_or(true)
    });
    let key = parsed.public_key().algorithm.algorithm.to_id_string();
    let method = parsed.signature_algorithm.algorithm.to_id_string();
    parsed.subject().as_raw() == parsed.issuer().as_raw()
        && signer_is_itself
        && signs_with(&key, &method)
}

/// Whether any use it is held to is a server's: any use a certificate may be put to, said as such, is not, to Python
fn for_servers(parsed: &X509Certificate<'_>) -> bool {
    parsed
        .extended_key_usage()
        .is_ok_and(|found| found.is_none_or(|usage| usage.value.server_auth))
}

/// The extensions that may be marked as ones to be understood: those OpenSSL understands
const UNDERSTOOD: [&str; 13] = [
    "2.5.29.15",
    "2.5.29.17",
    "2.5.29.19",
    "2.5.29.30",
    "2.5.29.31",
    "2.5.29.32",
    "2.5.29.33",
    "2.5.29.36",
    "2.5.29.37",
    "2.5.29.54",
    "2.16.840.1.113730.1.1",
    "1.3.6.1.5.5.7.1.7",
    "1.3.6.1.5.5.7.1.8",
];

/// Whether it may issue certificates for servers: an authority by its constraints, or by one of the two old forms that
/// have none (the first version; a key said to sign certificates). Either old form is a root only, where it signed
/// itself: a step has constraints
fn may_issue(parsed: &X509Certificate<'_>) -> bool {
    let (Ok(constraints), Ok(key)) = (parsed.basic_constraints(), parsed.key_usage()) else {
        return false;
    };
    let signs = key.map(|usage| usage.value.key_cert_sign());
    let authority = match constraints {
        Some(constraints) => constraints.value.ca,
        None => parsed.version() == X509Version::V1 || signs == Some(true),
    };
    let understood = parsed.extensions().iter().all(|extension| {
        !extension.critical || UNDERSTOOD.contains(&extension.oid.to_id_string().as_str())
    });
    authority && signs != Some(false) && understood && for_servers(parsed)
}

/// Whether a certificate, sent or trusted, may stand between a server's and a root: one that may issue, says it is an
/// authority's as `webpki` asks and that `webpki` can read. Any other is left out, so that it neither issues nor stands
/// in the way of the rest
fn is_step(certificate: &CertificateDer<'_>) -> bool {
    ParsedCertificate::try_from(certificate).is_ok()
        && read(certificate).is_some_and(|parsed| {
            matches!(parsed.basic_constraints(), Ok(Some(_))) && may_issue(&parsed)
        })
}

/// Whether `certificate`, by what is written in it, may be a server's own at `now`, in seconds since 1970
fn marked_for_server(certificate: &[u8], now: i64) -> bool {
    let Some(parsed) = read(certificate) else {
        return false;
    };
    let validity = parsed.validity();
    let dated = validity.not_before.timestamp() <= now && now <= validity.not_after.timestamp();
    let key = parsed.key_usage().is_ok_and(|found| {
        found.is_none_or(|usage| {
            let usage = usage.value;
            usage.digital_signature() || usage.key_encipherment() || usage.key_agreement()
        })
    });
    let kind = parsed
        .extensions()
        .iter()
        .all(|extension| match extension.parsed_extension() {
            ParsedExtension::NSCertType(kind) => kind.ssl_server(),
            _ => true,
        });
    dated && for_servers(&parsed) && key && kind
}

/// The dates of a certificate that may issue others and ends a chain; None for any other
fn root_dates(certificate: &[u8]) -> Option<(i64, i64)> {
    let parsed = read(certificate)?;
    let validity = parsed.validity();
    (self_issued(&parsed) && may_issue(&parsed)).then_some((
        validity.not_before.timestamp(),
        validity.not_after.timestamp(),
    ))
}

/// What is made of `webpki`'s judgement of the certificate shown. Whatever it says, a certificate is held to the
/// marks of a server's. One that is byte for byte among the trusted is taken as the server's own too, where it signed
/// itself and is for `name`, whatever stood in the way of `webpki`'s finding a root for it: another of its name among
/// the trusted or the sent, or that it is an authority's
fn settle(
    judged: Result<(), Error>,
    shown: &CertificateDer<'_>,
    trusted: &[CertificateDer<'_>],
    name: &ServerName<'_>,
    now: UnixTime,
) -> Result<(), Error> {
    let marked = i64::try_from(now.as_secs()).is_ok_and(|now| marked_for_server(shown, now));
    match judged {
        Ok(()) if marked => Ok(()),
        Ok(()) => Err(Error::InvalidCertificate(CertificateError::InvalidPurpose)),
        Err(error) => {
            let own = trusted.contains(shown)
                && marked
                && read(shown).is_some_and(|parsed| self_issued(&parsed))
                && ParsedCertificate::try_from(shown)
                    .and_then(|certificate| verify_server_name(&certificate, name))
                    .is_ok();
            if own { Ok(()) } else { Err(error) }
        }
    }
}

#[cfg(test)]
#[path = "../tests/unit/tls.rs"]
mod tests;

/// `webpki`'s judgement of a server's certificate under the roots, and beside it a server that shows one of the
/// trusted certificates itself: see [`settle`]
struct Verifier {
    /// None where nothing trusted is a root
    webpki: Option<Arc<WebPkiServerVerifier>>,
    trusted: Arc<Trusted>,
    algorithms: WebPkiSupportedAlgorithms,
}

impl std::fmt::Debug for Verifier {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Verifier")
    }
}

impl ServerCertVerifier for Verifier {
    fn verify_server_cert(
        &self,
        end_entity: &CertificateDer<'_>,
        intermediates: &[CertificateDer<'_>],
        server_name: &ServerName<'_>,
        ocsp_response: &[u8],
        now: UnixTime,
    ) -> Result<ServerCertVerified, Error> {
        let judged = match &self.webpki {
            Some(webpki) => {
                let sent = intermediates.iter().filter(|sent| is_step(sent));
                let mut steps: Vec<_> = sent.cloned().collect();
                steps.extend(self.trusted.between.iter().cloned());
                webpki
                    .verify_server_cert(end_entity, &steps, server_name, ocsp_response, now)
                    .map(|_| ())
            }
            None => Err(Error::InvalidCertificate(CertificateError::UnknownIssuer)),
        };
        settle(judged, end_entity, &self.trusted.all, server_name, now)
            .map(|()| ServerCertVerified::assertion())
    }

    fn verify_tls12_signature(
        &self,
        message: &[u8],
        cert: &CertificateDer<'_>,
        dss: &DigitallySignedStruct,
    ) -> Result<HandshakeSignatureValid, Error> {
        crypto::verify_tls12_signature(message, cert, dss, &self.algorithms)
    }

    fn verify_tls13_signature(
        &self,
        message: &[u8],
        cert: &CertificateDer<'_>,
        dss: &DigitallySignedStruct,
    ) -> Result<HandshakeSignatureValid, Error> {
        crypto::verify_tls13_signature(message, cert, dss, &self.algorithms)
    }

    fn supported_verify_schemes(&self) -> Vec<SignatureScheme> {
        self.algorithms.supported_schemes()
    }
}

/// A TLS 1.2 or 1.3 connection that takes only a certificate for `name` that a root vouches for, or that is one of the
/// trusted ones
pub(crate) fn client(roots: &Roots, kept: &Kept, name: &str) -> Result<ClientConnection, NetError> {
    let provider = Arc::new(aws_lc_rs::default_provider());
    let trusted = kept.trusted(roots);
    let now = i64::try_from(UnixTime::now().as_secs()).map_err(|_| NetError::BadCertificate)?;
    let mut store = RootCertStore::empty();
    let dated = trusted.roots.iter();
    store.roots.extend(
        dated
            .filter(|&&(_, first, last)| first <= now && now <= last)
            .map(|(anchor, _, _)| anchor.clone()),
    );
    let webpki = if store.is_empty() {
        None
    } else {
        let built =
            WebPkiServerVerifier::builder_with_provider(Arc::new(store), provider.clone()).build();
        Some(built.map_err(|_| NetError::BadCertificate)?)
    };
    let verifier = Arc::new(Verifier {
        webpki,
        trusted,
        algorithms: provider.signature_verification_algorithms,
    });
    let config = ClientConfig::builder_with_provider(provider)
        .with_safe_default_protocol_versions()
        .map_err(|_| NetError::Tls)?
        // `webpki` still judges every certificate first: see `Verifier`
        .dangerous()
        .with_custom_certificate_verifier(verifier)
        .with_no_client_auth();
    let plain = name.split_once('%').map_or(name, |(ip, _)| ip);
    let name = ServerName::try_from(plain.to_owned()).map_err(|_| NetError::Tls)?;
    ClientConnection::new(Arc::new(config), name).map_err(|_| NetError::Tls)
}
