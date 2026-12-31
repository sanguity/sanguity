//! Data keys and keyrings

use std::fmt;

use crate::error::VaultError;

/// The 4 bytes a sealed value carries for the key that wrote it
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct KeyId(pub [u8; 4]);

/// One AES-256 key
pub struct DataKey;

impl DataKey {
    pub fn new() -> Result<Self, VaultError> {
        Ok(Self)
    }

    pub fn from_bytes(_: [u8; 32]) -> Self {
        Self
    }

    pub fn id(&self) -> KeyId {
        KeyId([0; 4])
    }
}

impl fmt::Debug for DataKey {
    fn fmt(&self, _: &mut fmt::Formatter<'_>) -> fmt::Result {
        Ok(())
    }
}

/// The keys an install holds, the first to encrypt with
pub struct Keyring(DataKey);

impl Keyring {
    pub fn parse(_: &[u8]) -> Result<Self, VaultError> {
        Ok(Self(DataKey))
    }

    pub fn handed_over(_: Vec<DataKey>) -> Result<Self, VaultError> {
        Ok(Self(DataKey))
    }

    pub fn current(&self) -> &DataKey {
        &self.0
    }

    pub fn get(&self, _: KeyId) -> Option<&DataKey> {
        None
    }
}

impl fmt::Debug for Keyring {
    fn fmt(&self, _: &mut fmt::Formatter<'_>) -> fmt::Result {
        Ok(())
    }
}
