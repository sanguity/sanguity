//! The certificates trusted and the name checked on a connection out

use std::path::PathBuf;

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
