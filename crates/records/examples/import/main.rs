//! An importer's call answered in the recorder's canonical form, for the comparison with 0.4.2. Never shipped.
//!
//!   cargo run --release --example import -- <case folder>...
//!
//! A case folder holds request.json and the upload's files. One answer is printed for each folder; the exit code is 0
//! for answers and refusals, 2 for a request that can't be answered. Not yet written.

mod canon;

use std::process::ExitCode;

fn main() -> ExitCode {
    use canon::Canon;

    let empty = pycompat::json::Value::Null;
    let _unwritten = canon::dumps(&Canon::Array(vec![
        Canon::Value(&empty),
        Canon::Null,
        Canon::Bool(false),
        Canon::Int(0),
        Canon::Float(0.0),
        Canon::Str(String::new()),
        Canon::Object(Vec::new()),
        Canon::Set(Vec::new()),
        Canon::Check(String::new()),
        Canon::NotRead {
            text: String::new(),
            file: String::new(),
            why: false,
        },
        Canon::Refused {
            kind: "",
            words: String::new(),
        },
    ]));
    ExitCode::from(2)
}
