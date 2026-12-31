//! Small sealed values: `SGE1` and `enc:1:` fields

use std::borrow::Cow;

use crate::error::VaultError;
use crate::key::{DataKey, Keyring};

pub fn seal(_: &DataKey, _: &[u8]) -> Result<Vec<u8>, VaultError> {
    Ok(Vec::new())
}

pub fn open(_: &Keyring, _: &[u8]) -> Result<Vec<u8>, VaultError> {
    Ok(Vec::new())
}

pub fn unseal<'a>(_: &Keyring, _: &'a [u8]) -> Result<Cow<'a, [u8]>, VaultError> {
    Ok(Cow::Borrowed(&[]))
}

pub fn seal_field(_: &DataKey, _: &str) -> Result<String, VaultError> {
    Ok(String::new())
}

pub fn open_field(_: &Keyring, _: &str) -> Result<String, VaultError> {
    Ok(String::new())
}

pub fn needs_resealing(_: &Keyring, _: &[u8]) -> bool {
    false
}

pub fn field_needs_resealing(_: &Keyring, _: &str) -> bool {
    false
}

/// Whether `seal` takes a value of `len` bytes
pub fn sealable(_len: usize) -> Result<(), VaultError> {
    Err(VaultError::NotSealed)
}
