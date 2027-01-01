//! Sanguity's keys, seals and hashes, opening and writing what the Python server does.
//!
//! Not every copy of a secret can be cleared from memory: [`key`]'s docs (`key.rs`) say which can't.

pub mod base;
pub mod error;
mod file;
pub mod key;
pub mod keyfile;
pub mod lookup;
pub mod manifest;
pub mod offsite;
pub mod password;
pub mod phone;
pub mod seal;
pub mod second;
pub mod stream;
