//! An importer's call answered in the recorder's canonical form, for the comparison with 0.4.2. Never shipped.
//!
//!   cargo run --release --example import -- <case folder>...
//!
//! A case folder holds the upload's files and request.json:
//!
//!   {"importer": "csv", "files": [path], "call": "detect|reads|sniff|refusal|parse|match", "mapping", "header_rows",
//!    "dates", "prefer", "saved", "reported", "edition": "server|phone"}
//!
//! One answer is printed for each folder; the exit code is 0 for answers and refusals, 2 for a request that can't be
//! answered. Every call has the default limits to itself.
//!
//!   import --runs N <case folder>
//!
//! is how tools/import_speed.py measures a `parse`: it is read N + 1 times, then held to what the app can load, and the
//! last answer is printed. One line of JSON goes to stderr, {"reads": [seconds], "peak_kb"}: what each read took, and
//! the process's highest resident size (VmHWM, 0 where the system has none) once the answer is written.

mod canon;
mod request;

use std::io::{self, Write};
use std::path::Path;
use std::process::ExitCode;
use std::time::Instant;

use canon::{Canon, dump, dumps};
use pycompat::json::{Key, Value};
use records::Edition;
use records::import::csv::mapper::{self, Sniffed};
use records::import::{
    Ask, Budget, Data, Files, IMPORTERS, Importer, Limits, Read, Rel, Stop, Warning, Withdrawn,
    check,
};
use records::labs::dates::DayMonth;
use request::{Call, Request};

fn words(d: DayMonth) -> Canon<'static> {
    Canon::Str(match d {
        DayMonth::MonthFirst => "month first".to_owned(),
        DayMonth::DayFirst => "day first".to_owned(),
    })
}

fn whole(n: usize) -> Canon<'static> {
    Canon::Int(i64::try_from(n).unwrap_or(i64::MAX))
}

fn texts(of: &[String]) -> Canon<'static> {
    Canon::Array(of.iter().cloned().map(Canon::Str).collect())
}

fn object<'a>(pairs: Vec<(&str, Canon<'a>)>) -> Canon<'a> {
    Canon::Object(pairs.into_iter().map(|(k, v)| (k.to_owned(), v)).collect())
}

/// What a parse gives beside the data, warnings and dates, each where there is any
fn besides(read: &Read) -> Vec<(&'static str, Data)> {
    let parts = [
        ("signs", read.signs.as_ref().map(|s| s.value().clone())),
        ("choices", read.choices.as_ref().map(|c| c.value().clone())),
        ("choice", read.choice.as_ref().map(|c| c.value().clone())),
        ("scan", read.scan.as_ref().map(|s| s.value().clone())),
        ("withdrawn", withdrawn(&read.withdrawn)),
    ];
    let given = parts.into_iter();
    given
        .filter_map(|(name, value)| Some((name, Data::Value(value?))))
        .collect()
}

/// `parse`'s dict: "dates" is there only where a question is. "problem": whether `check` finds one, not its words.
fn read_answer<'a>(read: &'a Read, problem: bool, besides: &'a [(&str, Data)]) -> Canon<'a> {
    let warnings = read.warnings.iter().map(|w| match w {
        Warning::Plain(text) => Canon::Str(text.clone()),
        Warning::Check(text) => Canon::Check(text.clone()),
        Warning::NotRead { text, file, why } => Canon::NotRead {
            text: text.clone(),
            file: file.clone(),
            why: *why,
        },
        Warning::LeftOut { text, .. } => Canon::Str(text.clone()),
    });
    let mut out = vec![
        ("data", Canon::Data(&read.data)),
        ("warnings", Canon::Array(warnings.collect())),
    ];
    if !read.dates.is_empty() {
        let files = read.dates.iter().map(|(rel, questions)| {
            let by_separator = questions.iter().map(|q| {
                let question = object(vec![
                    ("sample", Canon::Str(q.sample.clone())),
                    ("items", texts(&q.items)),
                    ("n", whole(q.n)),
                    ("as", words(q.read_as)),
                    ("chosen", Canon::Bool(q.chosen)),
                ]);
                (q.sep.to_string(), question)
            });
            (rel.clone(), Canon::Object(by_separator.collect()))
        });
        out.push(("dates", Canon::Object(files.collect())));
    }
    out.extend(
        besides
            .iter()
            .map(|(name, value)| (*name, Canon::Data(value))),
    );
    out.push(("took", texts(&read.took)));
    out.push(("problem", Canon::Bool(problem)));
    object(out)
}

/// As the importers give them: {"key", "what", "server"?, "at"?}, None for none
fn withdrawn(records: &[Withdrawn]) -> Option<Value> {
    let each = records.iter().map(|w| {
        let what = w.what.iter().cloned().map(Value::Str).collect();
        let mut pairs = vec![
            ("key", Value::Str(w.key.clone())),
            ("what", Value::Array(what)),
        ];
        pairs.extend(w.server.clone().map(|s| ("server", Value::Str(s))));
        pairs.extend(w.at.clone().map(|at| ("at", Value::Str(at))));
        let object = pairs.into_iter().map(|(k, v)| (k.to_owned(), v));
        Value::Object(object.collect())
    });
    (!records.is_empty()).then(|| Value::Array(each.collect()))
}

/// The recordings' samples put back where a watch summary holds them
fn put_waves(read: &mut Read) {
    let Data::Value(Value::Object(data)) = &mut read.data else {
        return;
    };
    let Some(Value::Object(watch)) = data.get_mut("watch") else {
        return;
    };
    if !read.waves.is_empty() {
        let waves = read.waves.iter().map(|w| (w.key.clone(), w.to_value()));
        let waves = Value::Object(waves.map(|(k, v)| (Key::from(k), v)).collect());
        watch.insert(Key::from("ecg_waves".to_owned()), waves);
    }
}

fn sniffed_answer(sniffed: &[(Rel, Sniffed)]) -> Canon<'static> {
    let entries = sniffed.iter().map(|(rel, s)| {
        let files = s
            .files
            .iter()
            .map(|(rel, line)| (rel.clone(), whole(*line)));
        let guesses = s.guesses.iter().map(|g| {
            let guess = object(vec![
                ("field", Canon::Str(g.field.name().to_owned())),
                ("guessed", Canon::Bool(g.guessed)),
            ]);
            (g.column.to_string(), guess)
        });
        let entry = object(vec![
            ("headers", texts(&s.headers)),
            ("lookup_headers", texts(&s.lookup_headers)),
            ("files", Canon::Object(files.collect())),
            (
                "sample",
                Canon::Array(s.samples.iter().map(|row| texts(row)).collect()),
            ),
            ("guess", Canon::Object(guesses.collect())),
        ]);
        (rel.clone(), entry)
    });
    Canon::Object(entries.collect())
}

/// What the call gives, written. An importer without the function gives Python's None.
fn answer(
    importer: &Importer,
    call: Call,
    files: &Files,
    ask: &Ask,
    budget: &mut Budget,
) -> Result<String, Stop> {
    Ok(match call {
        Call::Detect => dumps(&Canon::Float((importer.detect)(files, ask, budget)?)),
        Call::Reads => match importer.reads {
            Some(reads) => {
                let rels = reads(files, ask, budget)?;
                dumps(&Canon::Set(rels.into_iter().map(Canon::Str).collect()))
            }
            None => dumps(&Canon::Null),
        },
        Call::Refusal => {
            let refused = match importer.refusal {
                Some(refusal) => refusal(files, ask, budget)?,
                None => None,
            };
            dumps(&refused.map_or(Canon::Null, |r| Canon::Str(r.said(ask.edition))))
        }
        Call::Parse => {
            let mut read = (importer.parse)(files, ask, budget)?;
            put_waves(&mut read);
            let problem = !check(&read).is_empty();
            dumps(&read_answer(&read, problem, &besides(&read)))
        }
        Call::Sniff => match mapper::sniff(files, ask.edition, budget)? {
            Some(sniffed) => dumps(&sniffed_answer(&sniffed)),
            None => dumps(&Canon::Null),
        },
        // as the recorder asks it
        Call::Match => match mapper::sniff(files, ask.edition, budget)? {
            None => dumps(&Canon::Null),
            Some(sniffed) => {
                let matched = mapper::match_layouts(&sniffed, &ask.saved)?;
                let pairs = matched.into_iter().map(|(rel, id)| (rel, Canon::Int(id)));
                dumps(&Canon::Object(pairs.collect()))
            }
        },
    })
}

/// The type Python raises for a refusal: parse gathers every file's reason into a ValueError of its own
fn raised(call: Call, stop: Stop, edition: Edition) -> Option<Canon<'static>> {
    let Stop::Refused(refusal) = stop else {
        return None;
    };
    // The name is this command's guess at Python's: outside parse, "UnicodeDecodeError" stands for a text that wouldn't
    // decode. So the comparison shows that a refusal came and its words, not which exception 0.4.2 raised.
    let kind = if call != Call::Parse && refusal.name() == "NotText" {
        "UnicodeDecodeError"
    } else {
        "ValueError"
    };
    Some(Canon::Refused {
        kind,
        words: refusal.said(edition),
    })
}

/// This process's highest resident size in KB, 0 where it isn't told
fn peak_kb() -> u64 {
    let status = std::fs::read_to_string("/proc/self/status").unwrap_or_default();
    let line = status.lines().find_map(|line| line.strip_prefix("VmHWM:"));
    line.and_then(|rest| rest.split_ascii_whitespace().next()?.parse().ok())
        .unwrap_or(0)
}

/// `--runs`: the parse timed `runs` + 1 times, the last answer checked and written, and the figures on stderr
fn measured(folder: &Path, runs: usize, out: &mut impl Write) -> Result<(), &'static str> {
    let Request {
        importer,
        call,
        files,
        ask,
    } = request::load(folder)?;
    let importer = IMPORTERS
        .iter()
        .find(|i| i.name == importer)
        .ok_or("no such importer")?;
    if call != Call::Parse {
        return Err("only a parse is measured");
    }
    let mut reads = Vec::new();
    let mut last = None;
    for _ in 0..=runs {
        // given back before the next read, so that two are never held
        drop(last.take());
        let mut budget = Budget::new(Limits::default());
        let start = Instant::now();
        let read = (importer.parse)(&files, &ask, &mut budget);
        reads.push(start.elapsed().as_secs_f64().to_string());
        last = Some(read);
    }
    let written = match last.ok_or("nothing was read")? {
        Ok(mut read) => {
            put_waves(&mut read);
            if !check::check(&read).is_empty() {
                return Err("the answer isn't one the app can load");
            }
            dump(&read_answer(&read, false, &besides(&read)), out)
        }
        Err(stop) => {
            let refused = raised(call, stop, ask.edition).ok_or("a file can't be read")?;
            dump(&refused, out)
        }
    };
    written.map_err(|_| "can't write")?;
    let said = reads.join(", ");
    eprintln!("{{\"reads\": [{said}], \"peak_kb\": {}}}", peak_kb());
    Ok(())
}

fn case(folder: &Path) -> Result<String, &'static str> {
    let Request {
        importer,
        call,
        files,
        ask,
    } = request::load(folder)?;
    let importer = IMPORTERS
        .iter()
        .find(|i| i.name == importer)
        .ok_or("no such importer")?;
    let mut budget = Budget::new(Limits::default());
    match answer(importer, call, &files, &ask, &mut budget) {
        Ok(text) => Ok(text),
        Err(stop) => raised(call, stop, ask.edition)
            .map(|refused| dumps(&refused))
            .ok_or("a file can't be read"),
    }
}

fn main() -> ExitCode {
    let folders: Vec<_> = std::env::args_os().skip(1).collect();
    if folders.is_empty() {
        eprintln!("usage: import <case folder>...");
        return ExitCode::from(2);
    }
    let mut out = io::stdout().lock();
    if folders.first().is_some_and(|arg| arg == "--runs") {
        let done = match folders.get(1..) {
            Some([runs, folder]) => runs
                .to_str()
                .and_then(|n| n.parse().ok())
                .ok_or("--runs takes a number")
                .and_then(|n| measured(Path::new(folder), n, &mut out)),
            _ => Err("--runs takes a number and one case folder"),
        };
        return match done {
            Ok(()) => ExitCode::SUCCESS,
            Err(why) => {
                eprintln!("import: {why}");
                ExitCode::from(2)
            }
        };
    }
    for folder in folders {
        let written = case(Path::new(&folder))
            .and_then(|text| out.write_all(text.as_bytes()).map_err(|_| "can't write"));
        if let Err(why) = written {
            eprintln!("import: {why}");
            return ExitCode::from(2);
        }
    }
    ExitCode::SUCCESS
}
