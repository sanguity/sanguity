//! The key file on disk

use std::io;
use std::path::Path;

use crate::error::VaultError;
use crate::key::Keyring;

/// The keys of the key file at `path`
pub fn load(_path: &Path) -> Result<Keyring, VaultError> {
    Err(VaultError::NoKeyFile)
}

/// Make a key file with one new key; true if it made one
pub fn make(_path: &Path, _own: &dyn Fn(&Path) -> io::Result<()>) -> Result<bool, VaultError> {
    Ok(false)
}

/// Put a new key first in the key file
pub fn add(_path: &Path, _own: &dyn Fn(&Path) -> io::Result<()>) -> Result<(), VaultError> {
    Ok(())
}

/// [`add`] where the key file can't be locked, for its test
#[doc(hidden)]
pub fn add_without_lock(
    _path: &Path,
    _own: &dyn Fn(&Path) -> io::Result<()>,
) -> Result<(), VaultError> {
    Ok(())
}
