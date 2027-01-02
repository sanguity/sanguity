//! Sanguity's server: one table of routes, plain blocking functions behind it, and the timers. A route checks
//! nothing about access itself, the table does; it writes nothing of a profile's records itself, `actions` does.

// a server runs on Linux alone: for a phone there is nothing here
#![cfg(target_os = "linux")]

#[cfg(all(feature = "hooks", not(debug_assertions)))]
compile_error!("`hooks` lets what is outside set the program: no release build has it");

pub mod app;
pub mod backups;
pub mod build_load;
pub mod cli;
pub mod demo;
pub mod diagnostic;
pub mod fail;
pub mod feeds;
#[cfg(feature = "hooks")]
pub mod hooks;
pub mod http;
pub mod links;
pub mod log;
pub mod notify;
pub mod ocr;
pub mod offsite;
pub mod outside;
pub mod receiver;
pub mod receiver_file;
pub mod routes;
pub mod settings;
pub mod setup;
pub mod sharing;
pub mod signin;
pub mod start;
pub mod table;
pub mod updates;
pub mod workers;

// what the server is built on, named here before anything uses it
use md5 as _;
use x509_parser as _;

/// What the program's first word asks for
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Word {
    Serve,
    Manage,
    Receiver,
    Setup,
    /// Started by the program itself: reads a file in a process of its own
    Read,
    /// Started by the program itself: Tesseract under limits of its own
    Limit,
    /// Started by the program itself: asks a running server whether it is well
    Healthz,
}

/// The word this is
pub fn word(typed: &str) -> Option<Word> {
    Some(match typed {
        "serve" => Word::Serve,
        "manage" => Word::Manage,
        "receiver" => Word::Receiver,
        "setup" => Word::Setup,
        "read" => Word::Read,
        "limit" => Word::Limit,
        "healthz" => Word::Healthz,
        _ => return None,
    })
}
