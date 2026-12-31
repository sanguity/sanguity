//! Python and Rust on the same input, for `tools/parity.py` and its test. Not written yet: every call is unreadable,
//! and nothing is sealed or opened.

use std::io::{self, BufRead, Write};

fn main() -> io::Result<()> {
    if std::env::args_os().len() > 1 {
        return Ok(());
    }
    let mut out = io::stdout().lock();
    for line in io::stdin().lock().lines() {
        line?;
        writeln!(out, "{{\"error\":\"unreadable\"}}")?;
    }
    out.flush()
}
