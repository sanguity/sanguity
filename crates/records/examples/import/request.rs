//! A case folder's request.json and files. A request that isn't as described is refused whole, in words that quote
//! nothing of it.

use std::collections::BTreeSet;
use std::fs::{self, File};
use std::io::{self, Seek, SeekFrom};
use std::path::{Component, Path, PathBuf};
use std::sync::Arc;

use pycompat::date::{Date, DateTime, Offset};
use pycompat::json::{self, Int, Key, Object, Options, Value};
use records::Edition;
use records::import::{
    AccountKey, Answers, Ask, Choice, Column, ColumnMap, Columns, Field, Files, HeaderRow,
    MoneyOut, Open, OpenError, SavedLayout, Scan,
};
use records::labs::dates::DayMonth;

#[derive(Clone, Copy, PartialEq, Eq)]
pub enum Call {
    Detect,
    Reads,
    Sniff,
    Refusal,
    Parse,
    Match,
}

pub struct Request {
    pub importer: String,
    pub call: Call,
    pub files: Files,
    pub ask: Ask,
}

/// 1970-01-01, for a request that gives no time
const NO_TIME: DateTime = DateTime {
    date: Date {
        year: 1970,
        month: 1,
        day: 1,
    },
    hour: 0,
    minute: 0,
    second: 0,
    micro: 0,
    offset: Some(Offset(0, 0)),
};

struct OnDisk(PathBuf);

fn failed(e: &io::Error) -> OpenError {
    if e.kind() == io::ErrorKind::NotFound {
        OpenError::Missing
    } else {
        OpenError::Unreadable
    }
}

impl Open for OnDisk {
    fn open(&self) -> Result<Box<dyn io::Read + '_>, OpenError> {
        let file = File::open(&self.0).map_err(|e| failed(&e))?;
        Ok(Box::new(file))
    }

    fn size(&self) -> Result<u64, OpenError> {
        Ok(fs::metadata(&self.0).map_err(|e| failed(&e))?.len())
    }

    fn read_at(&self, at: u64, buf: &mut [u8]) -> Result<usize, OpenError> {
        let mut file = File::open(&self.0).map_err(|e| failed(&e))?;
        file.seek(SeekFrom::Start(at)).map_err(|e| failed(&e))?;
        io::Read::read(&mut file, buf).map_err(|e| failed(&e))
    }
}

type Read<T> = Result<T, &'static str>;

fn object(v: &Value) -> Read<&Object> {
    match v {
        Value::Object(map) => Ok(map),
        _ => Err("an object was expected"),
    }
}

fn list(v: &Value) -> Read<&[Value]> {
    match v {
        Value::Array(items) => Ok(items),
        _ => Err("a list was expected"),
    }
}

fn text(v: &Value) -> Read<&str> {
    match v {
        Value::Str(s) => Ok(s),
        _ => Err("a text was expected"),
    }
}

fn texts(v: &Value) -> Read<Vec<String>> {
    list(v)?.iter().map(|v| Ok(text(v)?.to_owned())).collect()
}

fn whole<T: TryFrom<i64>>(v: &Value) -> Read<T> {
    match v {
        Value::Int(Int::Small(i)) => T::try_from(*i).map_err(|_| "a number out of range"),
        _ => Err("a whole number was expected"),
    }
}

/// None for anything but the two answers, which is passed over as 0.4.2 passes it
fn day_month(v: &Value) -> Option<DayMonth> {
    match text(v).ok()? {
        "month first" => Some(DayMonth::MonthFirst),
        "day first" => Some(DayMonth::DayFirst),
        _ => None,
    }
}

fn field(name: &str) -> Option<Field> {
    Field::ALL.into_iter().find(|f| f.name() == name)
}

/// A column chosen by its header's text or its place
fn column(v: &Value) -> Read<Column> {
    Ok(match v {
        Value::Null => Column::Named(String::new()),
        Value::Str(s) => Column::Named(s.clone()),
        other => Column::At(whole(other)?),
    })
}

/// {field: header text or place} of a claims or payments spreadsheet, by the names as written; a choice for each file
/// is a lab spreadsheet's alone
fn named(v: &Value) -> Read<Vec<(String, Column)>> {
    entries(v)?
        .filter(|(_, v)| !matches!(v, Value::Object(_)))
        .map(|(name, v)| Ok((name.as_str().to_owned(), column(v)?)))
        .collect()
}

/// {field: header text or place}; a name that is no field is passed over, as Python passes it
fn column_map(map: &Object) -> Read<ColumnMap> {
    let mut out = ColumnMap::new();
    for (name, v) in map {
        let Some(field) = field(name) else { continue };
        out.push((field, column(v)?));
    }
    Ok(out)
}

/// One choice for all files, or, where every value is a choice, one for each file
fn columns(v: &Value) -> Read<Columns> {
    if *v == Value::Null {
        return Ok(Columns::Known);
    }
    let map = object(v)?;
    if map.is_empty() {
        return Ok(Columns::Known);
    }
    if map.values().all(|v| matches!(v, Value::Object(_))) {
        let files = map
            .iter()
            .map(|(rel, v)| Ok((rel.as_str().to_owned(), column_map(object(v)?)?)));
        return Ok(Columns::PerFile(files.collect::<Read<_>>()?));
    }
    Ok(Columns::All(column_map(map)?))
}

/// The entries of an object that may be null
fn entries(v: &Value) -> Read<impl Iterator<Item = (&Key, &Value)>> {
    let map = match v {
        Value::Null => None,
        other => Some(object(other)?),
    };
    Ok(map.into_iter().flatten())
}

fn header_row(v: &Value) -> Read<HeaderRow> {
    let map = object(v)?;
    Ok(HeaderRow {
        line: whole(map.get("line").ok_or("a header row without its line")?)?,
        headers: texts(map.get("headers").ok_or("a header row without its names")?)?.into(),
    })
}

fn answers(v: &Value) -> Read<Answers> {
    let mut out = Answers::new();
    for (separator, v) in object(v)? {
        let mut chars = separator.chars();
        // a separator is one character, so nothing else is ever asked for
        if let (Some(c), None, Some(answer)) = (chars.next(), chars.next(), day_month(v)) {
            out.insert(c, answer);
        }
    }
    Ok(out)
}

/// {"id", "headers", "columns": {place: field}}
fn saved(v: &Value) -> Read<SavedLayout> {
    let map = object(v)?;
    let get = |key| map.get(key).ok_or("a saved layout lacks a part");
    let mut columns = ColumnMap::new();
    for (place, name) in object(get("columns")?)? {
        let at = place.parse().map_err(|_| "a column's place is a number")?;
        columns.push((field(text(name)?).ok_or("no such field")?, Column::At(at)));
    }
    Ok(SavedLayout {
        id: whole(get("id")?)?,
        headers: texts(get("headers")?)?,
        columns,
    })
}

/// A path inside the folder
fn inside(folder: &Path, rel: &str) -> Read<PathBuf> {
    let path = Path::new(rel);
    if rel.is_empty() || !path.components().all(|c| matches!(c, Component::Normal(_))) {
        return Err("a file outside the case folder");
    }
    Ok(folder.join(path))
}

pub fn load(folder: &Path) -> Read<Request> {
    let written =
        fs::read_to_string(folder.join("request.json")).map_err(|_| "no request.json to read")?;
    let options = Options {
        max_depth: 16,
        keep_decimals: false,
    };
    let read = json::read(&written, &options).map_err(|_| "request.json isn't JSON")?;
    let request = object(&read.value)?;
    let get = |key| request.get(key).unwrap_or(&Value::Null);

    let call = match text(get("call"))? {
        "detect" => Call::Detect,
        "reads" => Call::Reads,
        "sniff" => Call::Sniff,
        "refusal" => Call::Refusal,
        "parse" => Call::Parse,
        "match" => Call::Match,
        _ => return Err("no such call"),
    };
    let edition = match text(get("edition"))? {
        "server" => Edition::Server,
        "phone" => Edition::Phone,
        _ => return Err("no such edition"),
    };
    let mut files: Vec<(String, Arc<dyn Open>)> = Vec::new();
    for rel in texts(get("files"))? {
        let path = inside(folder, &rel)?;
        files.push((rel, Arc::new(OnDisk(path))));
    }

    let mut ask = Ask::new(edition, NO_TIME);
    ask.columns = columns(get("mapping"))?;
    for (rel, v) in entries(get("header_rows"))? {
        ask.header_rows
            .insert(rel.as_str().to_owned(), header_row(v)?);
    }
    for (rel, v) in entries(get("dates"))? {
        ask.dates.insert(rel.as_str().to_owned(), answers(v)?);
    }
    ask.prefer = day_month(get("prefer"));
    if *get("now") != Value::Null {
        ask.now = DateTime::parse(text(get("now"))?).ok_or("a time that isn't one")?;
    }
    ask.cycle = *get("cycle") == Value::Bool(true);
    let given = |key| Some(get(key)).filter(|v| **v != Value::Null);
    ask.choose = given("choose").map(|v| Choice::new(v.clone()));
    ask.money_out = given("money_out").map(|v| MoneyOut::new(v.clone()));
    if let Some(v) = given("hints") {
        ask.hints = texts(v)?;
    }
    if let Some(v) = given("account_key") {
        ask.account_key = Some(AccountKey::new(text(v)?.to_owned()));
    }
    if let Some(v) = given("scan") {
        ask.scan = Some(Scan::rebuild(v).ok_or("a scan that isn't one")?);
    }
    ask.named = named(get("mapping"))?;
    if let Some(v) = given("org") {
        ask.org = Some(text(v)?.to_owned());
    }
    if let Some(v) = given("tag") {
        ask.tag = Some(text(v)?.to_owned());
    }
    if *get("reported") != Value::Null {
        let names = BTreeSet::from_iter(texts(get("reported"))?);
        ask.names = ask.names.as_reported(names);
    }
    ask.saved = match get("saved") {
        Value::Null => Vec::new(),
        other => list(other)?.iter().map(saved).collect::<Read<_>>()?,
    };
    Ok(Request {
        importer: text(get("importer"))?.to_owned(),
        call,
        files: Files::new(files),
        ask,
    })
}
