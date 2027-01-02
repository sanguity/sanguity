//! The reader's answer, made into values and held to what was asked

use std::collections::HashSet;

use pycompat::float_repr;
use pycompat::json::{Int, More, NonFinite, Object, Options, Value, read_with};

use super::{Job, WallError, WallLimits};
use crate::Edition;
use crate::import::csv::detect::kept;
use crate::import::csv::header::{MIN_COLS, is_spreadsheet, same_headers};
use crate::import::csv::mapper::{CELL_CHARS, HEADER_CHARS, MAX_COLS, SAMPLE_ROWS};
use crate::import::csv::text::HEAD_BYTES;
use crate::import::said::is_direction;
use crate::import::{
    Budget, Column, Data, Field, IMPORTERS, Importer, SavedLayout, Scan, beyond, check_data, people,
};
use crate::keys::marks::MAX_HEADER;

/// The deepest an answer nests
const DEPTH: usize = 512;
/// On a phone, warnings, and files or things not read, in one answer, at most
const MOST_NOTES: usize = 10_000;
/// On a phone, sentences saying why records can't be loaded, at most
const MOST_PROBLEMS: usize = 10;
/// A question on how dates read, at most: characters of its sample and of each reading, and dates it asks about
const SAMPLE_CHARS: usize = 10;
const READING_CHARS: usize = 60;
const MOST_DATES: i64 = 10_000_000;

/// A decimal written as its number is written is that number
fn plain(value: &mut Value) {
    match value {
        Value::Decimal(x, text) if **text == *float_repr(*x) => *value = Value::Float(*x),
        Value::Array(items) => items.iter_mut().for_each(plain),
        Value::Object(map) => map.values_mut().for_each(plain),
        _ => {}
    }
}

fn object(v: &Value) -> Option<&Object> {
    match v {
        Value::Object(map) => Some(map),
        _ => None,
    }
}

fn items(v: &Value) -> Option<&[Value]> {
    match v {
        Value::Array(items) => Some(items),
        _ => None,
    }
}

fn str_of(v: &Value) -> Option<&str> {
    match v {
        Value::Str(s) => Some(s),
        _ => None,
    }
}

fn all(v: &Value, holds: impl FnMut(&Value) -> bool) -> bool {
    items(v).is_some_and(|items| items.iter().all(holds))
}

fn each(v: &Value, mut holds: impl FnMut(&str, &Value) -> bool) -> bool {
    object(v).is_some_and(|map| map.iter().all(|(k, v)| holds(k.as_str(), v)))
}

fn texts(v: &Value) -> bool {
    all(v, |v| str_of(v).is_some())
}

/// An object with each of `needed`, and beside them only those of `more`
fn shaped<'a>(v: &'a Value, needed: &[&str], more: &[&str]) -> Option<&'a Object> {
    let map = object(v)?;
    let known = |k: &str| needed.contains(&k) || more.contains(&k);
    (needed.iter().all(|k| map.get(k).is_some()) && map.iter().all(|(k, _)| known(k.as_str())))
        .then_some(map)
}

fn field(name: &str) -> bool {
    Field::ALL.into_iter().any(|f| f.name() == name)
}

fn digits(s: &str) -> bool {
    !s.is_empty() && s.bytes().all(|b| b.is_ascii_digit())
}

/// Whether the text is of at most `most` characters, none a control, a line separator or a bidirectional control
fn plain_text(text: &str, most: usize) -> bool {
    text.chars().nth(most).is_none()
        && !text
            .chars()
            .any(|c| is_direction(c) || c.is_control() || matches!(c, '\u{2028}' | '\u{2029}'))
}

/// An array of at most `most` texts, each of at most `chars` characters, none with a control
fn plain_texts(v: &Value, most: usize, chars: usize) -> bool {
    items(v).is_some_and(|items| {
        items.len() <= most
            && items
                .iter()
                .all(|v| str_of(v).is_some_and(|s| plain_text(s, chars)))
    })
}

/// Whether the array or object holds at most `most`
fn at_most(v: &Value, most: usize) -> bool {
    items(v).is_none_or(|items| items.len() <= most)
        && object(v).is_none_or(|map| map.iter().nth(most).is_none())
}

fn importer(v: &Value) -> Option<&'static Importer> {
    let name = str_of(v)?;
    IMPORTERS.iter().find(|i| i.name == name)
}

/// What an answer may name
struct Asked<'a> {
    job: &'a Job,
    names: HashSet<&'a str>,
}

impl Asked<'_> {
    fn handed(&self, v: &Value) -> bool {
        str_of(v).is_some_and(|s| self.names.contains(s))
    }

    fn all_handed(&self, v: &Value) -> bool {
        all(v, |v| self.handed(v))
    }

    /// The remembered layout of this id, the later of two
    fn saved(&self, v: &Value) -> Option<&SavedLayout> {
        let Value::Int(Int::Small(id)) = v else {
            return None;
        };
        self.job.ask.saved.iter().rev().find(|l| l.id == *id)
    }

    /// The importer chosen, where one was
    fn chosen(&self) -> Option<&str> {
        self.job.chosen.as_deref().filter(|name| !name.is_empty())
    }

    /// A file of the job's that may have its columns matched
    fn spreadsheet(&self, rel: &str) -> bool {
        self.names.contains(rel) && kept(rel) && is_spreadsheet(rel)
    }

    /// What is asked about one header row, the first of whose files is `own`. `seen` are the files of the entries
    /// before it.
    fn sniffed<'v>(&self, own: &str, v: &'v Value, seen: &mut HashSet<&'v str>) -> bool {
        let keys = ["headers", "lookup_headers", "files", "sample", "guess"];
        let Some(entry) = shaped(v, &keys, &[]) else {
            return false;
        };
        let has = |key, holds: &dyn Fn(&Value) -> bool| entry.get(key).is_some_and(holds);
        let width = entry.get("headers").and_then(items).map_or(0, <[_]>::len);
        let files = entry.get("files").and_then(object);
        files.is_some_and(|files| {
            files.get(own).is_some()
                && files.iter().all(|(rel, line)| {
                    self.spreadsheet(rel.as_str())
                        && seen.insert(rel.as_str())
                        && matches!(line, Value::Int(Int::Small(n))
                            if u64::try_from(*n).is_ok_and(|n| n < HEAD_BYTES))
                })
        }) && (MIN_COLS..=MAX_COLS).contains(&width)
            && has("headers", &|v| plain_texts(v, width, HEADER_CHARS))
            && has("lookup_headers", &|v| {
                plain_texts(v, width, MAX_HEADER) && items(v).is_some_and(|i| i.len() == width)
            })
            && has("sample", &|v| {
                at_most(v, SAMPLE_ROWS) && all(v, |row| plain_texts(row, width, CELL_CHARS))
            })
            && has("guess", &|v| {
                each(v, |column, guess| {
                    let guess = shaped(guess, &["field", "guessed"], &[]);
                    digits(column)
                        && column.parse::<usize>().is_ok_and(|at| at < width)
                        && guess.is_some_and(|g| {
                            g.get("field").and_then(str_of).is_some_and(field)
                                && matches!(g.get("guessed"), Some(Value::Bool(_)))
                        })
                })
            })
    }

    /// Whether the layout named for a file is one of the header row asked about for it
    fn matched(&self, columns: &Object, rel: &str, id: &Value) -> bool {
        let lookup = columns
            .get(rel)
            .and_then(object)
            .and_then(|entry| entry.get("lookup_headers"))
            .and_then(items);
        let lookup: Option<Vec<String>> = lookup.and_then(|names| {
            names
                .iter()
                .map(|name| str_of(name).map(str::to_owned))
                .collect()
        });
        self.saved(id)
            .zip(lookup)
            .is_some_and(|(layout, lookup)| same_headers(&layout.headers, &lookup))
    }

    fn columns(&self, v: &Value) -> bool {
        let needed = ["importer", "problems", "columns"];
        let Some(map) = shaped(v, &needed, &["matched_maps"]) else {
            return false;
        };
        let Some(columns) = map.get("columns").and_then(object) else {
            return false;
        };
        let mut seen = HashSet::new();
        map.get("importer").and_then(str_of) == Some("csv")
            && (self.job.given.match_again || self.chosen().is_none())
            && map.get("problems").and_then(items) == Some(&[])
            && columns.iter().next().is_some()
            && columns
                .iter()
                .all(|(rel, entry)| self.sniffed(rel.as_str(), entry, &mut seen))
            && map
                .get("matched_maps")
                .is_none_or(|v| each(v, |rel, id| self.matched(columns, rel, id)))
    }

    /// A thing not read: its name is that of one of its files, of a folder over one, or of the zip one came in
    fn thing(&self, v: &Value) -> bool {
        let Some([name, paths, how, told]) = items(v) else {
            return false;
        };
        let (Some(name), Some(paths)) = (str_of(name), items(paths)) else {
            return false;
        };
        let of = |path: &Value| {
            str_of(path).is_some_and(|path| {
                path == name
                    || path
                        .strip_suffix(name)
                        .is_some_and(|before| before.ends_with('/'))
                    || path
                        .strip_prefix(name)
                        .is_some_and(|after| after.starts_with('/'))
                    || self.job.given.zips.get(path).is_some_and(|zip| zip == name)
            })
        };
        paths.iter().all(|p| self.handed(p))
            && paths.iter().any(of)
            && matches!(str_of(how), Some("alone" | "columns" | "unfit" | "zip"))
            && matches!(told, Value::Bool(_))
    }

    fn question(&self, v: &Value) -> bool {
        let keys = ["sample", "items", "n", "as", "chosen"];
        shaped(v, &keys, &[]).is_some_and(|q| {
            let short = |s: &str, most| s.chars().nth(most).is_none();
            q.get("sample")
                .and_then(str_of)
                .is_some_and(|s| short(s, SAMPLE_CHARS))
                && q.get("items").and_then(items).is_some_and(|readings| {
                    readings.len() == 2
                        && readings
                            .iter()
                            .all(|r| str_of(r).is_some_and(|r| short(r, READING_CHARS)))
                })
                && matches!(q.get("n"), Some(Value::Int(Int::Small(n))) if (1..=MOST_DATES).contains(n))
                && matches!(
                    q.get("as").and_then(str_of),
                    Some("month first" | "day first")
                )
                && matches!(q.get("chosen"), Some(Value::Bool(_)))
        })
    }

    /// A remembered layout that was read with, as the job has it
    fn used_map(&self, v: &Value) -> bool {
        let keys = ["id", "headers", "columns", "created"];
        shaped(v, &keys, &[]).is_some_and(|m| {
            let Some(layout) = m.get("id").and_then(|id| self.saved(id)) else {
                return false;
            };
            let headers = m.get("headers").and_then(items).is_some_and(|names| {
                names
                    .iter()
                    .map(str_of)
                    .eq(layout.headers.iter().map(|h| Some(h.as_str())))
            });
            let mut columns = Object::new();
            for (field, column) in &layout.columns {
                if let Column::At(at) = column {
                    columns.insert(at.to_string(), Value::Str(field.name().to_owned()));
                }
            }
            let made = self.job.given.created.get(&layout.id);
            headers
                && m.get("columns") == Some(&Value::Object(columns))
                && m.get("created")
                    == Some(&made.map_or(Value::Null, |made| Value::Str(made.clone())))
        })
    }

    /// On a phone, whether the lists of what was read are no longer than its caller takes
    fn bounded(&self, map: &Object) -> bool {
        let has = |key, most| map.get(key).is_none_or(|v| at_most(v, most));
        let warnings = map.get("warnings").and_then(items).map_or(0, <[_]>::len);
        let files = self.job.names.len();
        self.job.ask.edition != Edition::Phone
            || (["warnings", "unread", "unchecked", "check"]
                .into_iter()
                .all(|key| has(key, MOST_NOTES))
                && has("reasons", warnings)
                && has("tied", IMPORTERS.len())
                && has("told", files)
                && has("unsure", files)
                && has("people", people::MOST + 1)
                && map
                    .get("data")
                    .and_then(object)
                    .and_then(|data| data.get("details"))
                    .and_then(object)
                    .is_none_or(|details| {
                        details.iter().all(|(_, detail)| {
                            object(detail)
                                .and_then(|d| d.get("type"))
                                .is_none_or(|kind| str_of(kind).is_some())
                        })
                    }))
    }

    /// Whether the records are ones the app can load, of the parts this importer brings
    fn records(&self, importer: &Importer, data: &mut Value) -> Result<(), WallError> {
        if object(data).is_none() {
            return Err(WallError::Refused);
        }
        let held = Data::Value(std::mem::replace(data, Value::Null));
        let foreign = beyond(importer, &held);
        let Data::Value(value) = held else {
            return Err(WallError::Refused);
        };
        *data = value;
        let problems = check_data(
            data,
            Some(&self.names),
            importer.flags.imports,
            self.job.ask.edition,
            &mut Budget::new(self.job.limits),
        );
        if foreign || !problems.is_ok_and(|p| p.is_empty()) {
            return Err(WallError::Refused);
        }
        Ok(())
    }

    /// An upload read, but for its records
    fn read(&self, map: &Object, importer: &Importer) -> bool {
        let flags = importer.flags;
        let has = |key, holds: &dyn Fn(&Value) -> bool| map.get(key).is_none_or(holds);
        let or_object =
            |allowed: bool| move |v: &Value| *v == Value::Null || (allowed && object(v).is_some());
        has("tied", &|v| all(v, |n| self::importer(n).is_some()))
            && has("problems", &|v| items(v) == Some(&[]))
            && has("cycle", &|v| {
                *v == Value::Bool(self.job.ask.cycle && flags.reads_cycle)
            })
            && has("withdrawn", &|v| {
                all(v, |w| {
                    shaped(w, &["key", "what"], &["server", "at"]).is_some_and(|w| {
                        w.iter().all(|(k, v)| match k.as_str() {
                            "what" => texts(v),
                            _ => str_of(v).is_some(),
                        })
                    })
                })
            })
            && has("unread", &|v| all(v, |t| self.thing(t)))
            && has("left", &|v| {
                each(v, |rel, how| {
                    self.names.contains(rel)
                        && matches!(str_of(how), Some("alone" | "late" | "none"))
                })
            })
            && has("told", &|v| self.all_handed(v))
            && has("unsure", &|v| self.all_handed(v))
            && has("reasons", &texts)
            && has("unchecked", &|v| self.all_handed(v))
            && has("warnings", &texts)
            && has("signs", &or_object(flags.money_out))
            && has("dates", &|v| {
                *v == Value::Null
                    || (flags.asks_dates
                        && each(v, |rel, by| {
                            self.names.contains(rel)
                                && object(by).is_some_and(|by| by.iter().next().is_some())
                                && each(by, |sep, q| {
                                    matches!(sep, "/" | "-" | ".") && self.question(q)
                                })
                        }))
            })
            && has("people", &|v| {
                all(v, |p| {
                    shaped(p, &["name", "born"], &[])
                        .is_some_and(|p| p.iter().all(|(_, v)| str_of(v).is_some()))
                })
            })
            && has("check", &texts)
            && has("choices", &or_object(flags.chooses.is_some()))
            && has("choice", &or_object(flags.chooses.is_some()))
            && has("scan", &|v| flags.reads_scan && Scan::rows(v).is_some())
            && has("csv_map_used", &|v| {
                importer.name == "csv"
                    && self.chosen().is_none()
                    && each(v, |rel, m| self.names.contains(rel) && self.used_map(m))
            })
            && self.bounded(map)
    }

    /// The whole answer; `waves` recordings came before it, and `said` is the importer the reader said it picked
    fn answer(&self, value: &mut Value, waves: usize, said: Option<&str>) -> Result<(), WallError> {
        let refuse = |holds: bool| {
            if holds {
                Ok(())
            } else {
                Err(WallError::Refused)
            }
        };
        let phone = self.job.ask.edition == Edition::Phone;
        if *value == Value::Null {
            let asked = self.chosen().is_some() || self.job.given.match_again;
            return refuse(!asked && said.is_none() && waves == 0);
        }
        if object(value).is_some_and(|map| map.get("columns").is_some()) {
            // a phone's scan is read only by an importer that reads one, and none that asks for columns does
            let scanned = phone && self.job.ask.scan.is_some();
            return refuse(said == Some("csv") && !scanned && waves == 0 && self.columns(value));
        }
        refuse(!self.job.given.match_again)?;
        let found = object(value)
            .and_then(|map| map.get("importer"))
            .and_then(importer)
            .ok_or(WallError::Refused)?;
        refuse(said == Some(found.name) && self.chosen().is_none_or(|c| c == found.name))?;
        // records of a scan come only of one, and a phone's scan is read only as one
        let scan = self.job.ask.scan.is_some();
        refuse(!phone || scan == found.flags.reads_scan)?;
        if let Some(map) = shaped(value, &["importer", "problems"], &[]) {
            let problems = map.get("problems");
            return refuse(
                waves == 0
                    && problems.is_some_and(|v| {
                        texts(v) && items(v) != Some(&[]) && (!phone || at_most(v, MOST_PROBLEMS))
                    }),
            );
        }
        refuse(scan || !found.flags.reads_scan)?;
        let mut needed = vec![
            "importer",
            "tied",
            "problems",
            "cycle",
            "data",
            "withdrawn",
            "unread",
            "unchecked",
            "warnings",
            "signs",
            "dates",
            "people",
            "check",
            "choices",
            "choice",
        ];
        if phone {
            needed.extend(["left", "told", "unsure", "reasons"]);
        }
        if found.flags.reads_scan {
            needed.push("scan");
        }
        let map = shaped(value, &needed, &["scan", "csv_map_used"]).ok_or(WallError::Refused)?;
        refuse(self.read(map, found))?;
        let Value::Object(map) = value else {
            return Err(WallError::Refused);
        };
        keep_said(map);
        let data = map.get_mut("data").ok_or(WallError::Refused)?;
        // the recordings come apart: the answer has at most the empty place for them, and that where any came
        let watch = object(data).and_then(|d| d.get("watch")).and_then(object);
        let place = watch.and_then(|w| w.get("ecg_waves"));
        refuse(match place {
            Some(place) => object(place).is_some_and(|held| held.iter().next().is_none()),
            None => waves == 0,
        })?;
        self.records(found, data)
    }
}

/// Of the warnings to be shown open, those that are among the warnings
fn keep_said(map: &mut Object) {
    let said: HashSet<String> = map
        .get("warnings")
        .and_then(items)
        .unwrap_or_default()
        .iter()
        .filter_map(|w| str_of(w).map(str::to_owned))
        .collect();
    if let Some(Value::Array(check)) = map.get_mut("check") {
        check.retain(|w| str_of(w).is_some_and(|w| said.contains(w)));
    }
}

/// The items a reader says it read, as values the parent has made itself
pub(super) fn items_read(text: &[u8], limits: &WallLimits, depth: u32) -> Option<Value> {
    let options = Options {
        max_depth: usize::try_from(depth).ok()?,
        keep_decimals: false,
    };
    let mut taken = 0_usize;
    let mut charge = |bytes| {
        taken = taken.saturating_add(bytes);
        taken <= limits.parsed_bytes
    };
    let more = More {
        non_finite: NonFinite::LeaveOut,
        charge: Some(&mut charge),
    };
    let read = read_with(std::str::from_utf8(text).ok()?, &options, more).ok()?;
    (read.left_out == 0).then_some(read.value)
}

/// The values of the answer's text, where they are what this job may be answered with
pub(super) fn checked(
    text: Vec<u8>,
    job: &Job,
    limits: &WallLimits,
    waves: usize,
    said: Option<&str>,
) -> Result<Value, WallError> {
    let written = std::str::from_utf8(&text).map_err(|_| WallError::Refused)?;
    let options = Options {
        max_depth: DEPTH,
        keep_decimals: true,
    };
    let mut taken = 0_usize;
    let mut charge = |bytes| {
        taken = taken.saturating_add(bytes);
        taken <= limits.parsed_bytes
    };
    let more = More {
        charge: Some(&mut charge),
        ..More::default()
    };
    let mut value = read_with(written, &options, more)
        .map_err(|_| WallError::Refused)?
        .value;
    drop(text);
    plain(&mut value);
    let names = job.names.iter().map(String::as_str).collect();
    Asked { job, names }.answer(&mut value, waves, said)?;
    Ok(value)
}
