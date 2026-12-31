//! Sealed streams and files: `SGS1`, as `server/crypto.py` writes them. Not yet written.

use std::fmt;
use std::io::{Read, Write};
use std::marker::PhantomData;
use std::path::Path;

use crate::error::VaultError;
use crate::key::{DataKey, Keyring};

/// The plaintext of each chunk but the last of a stream written here, and the most a stream opened here may have
pub const CHUNK: usize = 1 << 20;

/// A stream being written
pub struct Sealer<W: Write> {
    out: W,
}

impl<W: Write> Sealer<W> {
    pub fn new(out: W, _key: &DataKey) -> Result<Self, VaultError> {
        Ok(Self { out })
    }

    pub fn write(&mut self, _data: &[u8]) -> Result<(), VaultError> {
        Ok(())
    }

    pub fn finish(self) -> Result<W, VaultError> {
        Ok(self.out)
    }
}

impl<W: Write> fmt::Debug for Sealer<W> {
    fn fmt(&self, _f: &mut fmt::Formatter<'_>) -> fmt::Result {
        Ok(())
    }
}

/// A stream being opened
pub struct Opener<R: Read> {
    from: PhantomData<R>,
}

impl<R: Read> Opener<R> {
    pub fn new(_from: R, _ring: &Keyring) -> Result<Self, VaultError> {
        Ok(Self { from: PhantomData })
    }

    pub fn next_chunk(&mut self) -> Result<Option<&[u8]>, VaultError> {
        Ok(None)
    }
}

impl<R: Read> fmt::Debug for Opener<R> {
    fn fmt(&self, _f: &mut fmt::Formatter<'_>) -> fmt::Result {
        Ok(())
    }
}

pub fn plain_size(_len: u64, _head: &[u8]) -> Result<u64, VaultError> {
    Ok(0)
}

pub fn read_file(_path: &Path, _ring: &Keyring) -> Result<Vec<u8>, VaultError> {
    Ok(Vec::new())
}

pub fn write_file(_path: &Path, _ring: &Keyring, _data: &[u8]) -> Result<(), VaultError> {
    Ok(())
}

/// Why `reseal_file` left a file as it was: its old bytes couldn't be opened, read or decrypted, or the new ones couldn't
/// be written
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ResealError {
    Reading(VaultError),
    Writing(VaultError),
}

impl fmt::Display for ResealError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Reading(error) => write!(f, "the old file couldn't be read: {error}"),
            Self::Writing(error) => write!(f, "the new file couldn't be written: {error}"),
        }
    }
}

impl std::error::Error for ResealError {}

pub fn reseal_file(_path: &Path, _ring: &Keyring) -> Result<(), ResealError> {
    Ok(())
}
