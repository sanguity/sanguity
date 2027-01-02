//! The job as the parent sends it and the reader takes it: one JSON text

use std::collections::{BTreeMap, BTreeSet};
use std::sync::Arc;

use pycompat::date::{Date, DateTime, Offset};
use pycompat::json::{self, Int, Key, Options, Style, Value};

use super::{Job, Look, Unpack, WallLimits, Work};
use crate::Edition;
use crate::import::registry::Given;
use crate::import::{
    AccountKey, Ask, Choice, Column, ColumnMap, Columns, Field, HeaderRow, Limits, MoneyOut,
    PdfLimits, SavedLayout, Scan, XmlLimits, ZipLimits,
};
use crate::labs::dates::DayMonth;

/// What of the parent's limits the reader puts on itself or holds its answer to
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(super) struct Held {
    pub memory: u64,
    pub seconds: u64,
    pub answer_bytes: usize,
}

const STYLE: Style = Style {
    ascii: false,
    sort_keys: false,
    compact: true,
};

fn text(s: &str) -> Value {
    Value::Str(s.to_owned())
}

fn number(n: u64) -> Value {
    Value::Int(match i64::try_from(n) {
        Ok(n) => Int::Small(n),
        Err(_) => Int::Big(n.to_string().into()),
    })
}

fn signed(n: i64) -> Value {
    Value::Int(Int::Small(n))
}

fn list<T>(items: impl IntoIterator<Item = T>, each: impl FnMut(T) -> Value) -> Value {
    Value::Array(items.into_iter().map(each).collect())
}

fn object<K: AsRef<str>>(pairs: impl IntoIterator<Item = (K, Value)>) -> Value {
    let pairs = pairs.into_iter();
    Value::Object(
        pairs
            .map(|(k, v)| (Key::from(k.as_ref().to_owned()), v))
            .collect(),
    )
}

fn texts<'a>(items: impl IntoIterator<Item = &'a String>) -> Value {
    list(items, |s| text(s))
}

fn maybe<T>(value: Option<T>, each: impl FnOnce(T) -> Value) -> Value {
    value.map_or(Value::Null, each)
}

fn day_month(d: DayMonth) -> Value {
    text(match d {
        DayMonth::MonthFirst => "m",
        DayMonth::DayFirst => "d",
    })
}

fn column(c: &Column) -> Value {
    match c {
        Column::At(at) => number(u64::try_from(*at).unwrap_or(u64::MAX)),
        Column::Named(name) => text(name),
    }
}

fn columns(map: &ColumnMap) -> Value {
    list(map, |(field, c)| {
        Value::Array(vec![text(field.name()), column(c)])
    })
}

fn time(t: &DateTime) -> Value {
    let offset = maybe(t.offset, |o| list([o.0, o.1], |n| signed(n.into())));
    Value::Array(vec![
        number(t.date.year.into()),
        number(t.date.month.into()),
        number(t.date.day.into()),
        number(t.hour.into()),
        number(t.minute.into()),
        number(t.second.into()),
        number(t.micro.into()),
        offset,
    ])
}

fn limits(l: &Limits) -> Value {
    let Limits {
        file_bytes,
        cells,
        rows,
        held_bytes,
        answer_bytes,
        total_bytes,
        json_estimate,
        json_depth,
        tree_estimate,
        zip,
        xml,
        pdf,
    } = *l;
    let all = [
        file_bytes,
        cells,
        rows,
        held_bytes,
        answer_bytes,
        total_bytes,
        json_estimate,
        json_depth.into(),
        tree_estimate,
        zip.ratio.into(),
        zip.ratio_from,
        zip.listing_bytes,
        zip.entries,
        zip.file_bytes,
        zip.all_bytes,
        zip.files,
        xml.depth.into(),
        xml.attributes,
        xml.name_bytes,
        xml.namespaces,
        xml.namespace_bytes,
        pdf.file_bytes,
        pdf.pages.into(),
        pdf.report_bytes,
        pdf.report_pages.into(),
        pdf.page_chars,
        pdf.stream_bytes,
        pdf.depth.into(),
        pdf.objects,
    ];
    list(all, number)
}

fn given(g: &Given) -> Value {
    object([
        (
            "choose",
            object(g.choose.iter().map(|(k, v)| (k, v.value().clone()))),
        ),
        (
            "reported",
            object(g.reported.iter().map(|(k, v)| (k, texts(v)))),
        ),
        ("zips", object(g.zips.iter().map(|(k, v)| (k, text(v))))),
        ("offered", texts(&g.offered)),
        ("match_again", Value::Bool(g.match_again)),
        (
            "created",
            list(&g.created, |(id, at)| {
                Value::Array(vec![signed(*id), text(at)])
            }),
        ),
    ])
}

fn ask(a: &Ask) -> Value {
    let columns_of = match &a.columns {
        Columns::Known => Value::Null,
        Columns::All(map) => Value::Array(vec![text("all"), columns(map)]),
        Columns::PerFile(of) => Value::Array(vec![
            text("per"),
            object(of.iter().map(|(rel, map)| (rel, columns(map)))),
        ]),
    };
    let header_rows = a.header_rows.iter().map(|(rel, row)| {
        let line = number(u64::try_from(row.line).unwrap_or(u64::MAX));
        (rel, Value::Array(vec![line, texts(row.headers.iter())]))
    });
    let dates = a.dates.iter().map(|(rel, answers)| {
        let by = answers.iter().map(|(sep, d)| {
            let sep = text(sep.encode_utf8(&mut [0; 4]));
            Value::Array(vec![sep, day_month(*d)])
        });
        (rel, Value::Array(by.collect()))
    });
    let saved = list(&a.saved, |l| {
        Value::Array(vec![signed(l.id), texts(&l.headers), columns(&l.columns)])
    });
    object([
        ("phone", Value::Bool(a.edition == Edition::Phone)),
        ("columns", columns_of),
        ("header_rows", object(header_rows)),
        ("dates", object(dates)),
        ("prefer", maybe(a.prefer, day_month)),
        ("saved", saved),
        ("now", time(&a.now)),
        ("cycle", Value::Bool(a.cycle)),
        ("choose", maybe(a.choose.as_ref(), |c| c.value().clone())),
        ("hints", texts(&a.hints)),
        (
            "money_out",
            maybe(a.money_out.as_ref(), |m| m.value().clone()),
        ),
        (
            "account_key",
            maybe(a.account_key.as_ref(), |k| text(k.as_str())),
        ),
        ("scan", maybe(a.scan.as_ref(), |s| s.value().clone())),
        (
            "named",
            list(&a.named, |(name, c)| {
                Value::Array(vec![text(name), column(c)])
            }),
        ),
        ("org", maybe(a.org.as_deref(), text)),
        ("tag", maybe(a.tag.as_deref(), text)),
    ])
}

/// What the reader holds itself to, as the first members of its job
fn held(walls: &WallLimits) -> [(&'static str, Value); 3] {
    let seconds = walls.time.as_secs() + u64::from(walls.time.subsec_nanos() > 0);
    let answer = u64::try_from(walls.answer_bytes).unwrap_or(u64::MAX);
    [
        ("memory", number(walls.memory)),
        ("seconds", number(seconds)),
        ("answer_bytes", number(answer)),
    ]
}

fn work_said(work: &Work) -> Value {
    Value::Array(match work {
        Work::Unpack(u) => vec![
            text("unpack"),
            text(&u.name),
            text(&u.into),
            Value::Bool(u.edition == Edition::Phone),
            number(u.most_files),
            number(u.most_bytes),
            number(u.most_file),
            number(u.most_ratio.into()),
            number(u.files_allowed),
            number(u.bytes_allowed),
        ],
        Work::WithoutCycle { tracking } => vec![text("without_cycle"), Value::Bool(*tracking)],
        Work::Look(Look::Pages) => vec![text("pages")],
        Work::Look(Look::Picture) => vec![text("picture")],
        Work::OnlyMe => vec![text("only_me")],
    })
}

/// The text of a job of the other kind
pub(super) fn encode_work(work: &Work, walls: &WallLimits) -> Vec<u8> {
    let pairs = held(walls).into_iter().chain([("work", work_said(work))]);
    json::write(&object(pairs), STYLE).into_bytes()
}

pub(super) fn encode(job: &Job, walls: &WallLimits) -> Vec<u8> {
    let [memory, seconds, answer_bytes] = held(walls);
    let whole = object([
        memory,
        seconds,
        answer_bytes,
        ("chosen", maybe(job.chosen.as_deref(), text)),
        ("given", given(&job.given)),
        ("ask", ask(&job.ask)),
        ("lab_list", maybe(job.lab_list.as_deref(), text)),
        ("limits", limits(&job.limits)),
        ("names", texts(&job.names)),
    ]);
    json::write(&whole, STYLE).into_bytes()
}

// ---------------------------------------------------------------- taking it

fn member<'a>(v: &'a Value, key: &str) -> Option<&'a Value> {
    match v {
        Value::Object(map) => map.get(key),
        _ => None,
    }
}

fn items(v: &Value) -> Option<&[Value]> {
    match v {
        Value::Array(items) => Some(items),
        _ => None,
    }
}

fn pairs(v: &Value) -> Option<impl Iterator<Item = (&str, &Value)>> {
    match v {
        Value::Object(map) => Some(map.iter().map(|(k, v)| (k.as_str(), v))),
        _ => None,
    }
}

fn string(v: &Value) -> Option<String> {
    match v {
        Value::Str(s) => Some(s.clone()),
        _ => None,
    }
}

fn strings<T: FromIterator<String>>(v: &Value) -> Option<T> {
    items(v)?.iter().map(string).collect()
}

fn boolean(v: &Value) -> Option<bool> {
    match v {
        Value::Bool(b) => Some(*b),
        _ => None,
    }
}

fn whole<T: TryFrom<i64>>(v: &Value) -> Option<T> {
    match v {
        Value::Int(Int::Small(n)) => T::try_from(*n).ok(),
        _ => None,
    }
}

fn unsigned(v: &Value) -> Option<u64> {
    match v {
        Value::Int(Int::Big(digits)) => digits.parse().ok(),
        _ => whole(v),
    }
}

/// None where `v` isn't null and `each` can't take it
fn optional<T>(v: &Value, each: impl FnOnce(&Value) -> Option<T>) -> Option<Option<T>> {
    match v {
        Value::Null => Some(None),
        other => each(other).map(Some),
    }
}

fn two(v: &Value) -> Option<(&Value, &Value)> {
    match items(v)? {
        [a, b] => Some((a, b)),
        _ => None,
    }
}

fn read_day_month(v: &Value) -> Option<DayMonth> {
    match string(v)?.as_str() {
        "m" => Some(DayMonth::MonthFirst),
        "d" => Some(DayMonth::DayFirst),
        _ => None,
    }
}

fn read_column(v: &Value) -> Option<Column> {
    match v {
        Value::Str(name) => Some(Column::Named(name.clone())),
        other => whole(other).map(Column::At),
    }
}

fn read_columns(v: &Value) -> Option<ColumnMap> {
    let one = |v| {
        let (field, column) = two(v)?;
        let name = string(field)?;
        let field = Field::ALL.into_iter().find(|f| f.name() == name)?;
        Some((field, read_column(column)?))
    };
    items(v)?.iter().map(one).collect()
}

fn read_time(v: &Value) -> Option<DateTime> {
    let [year, month, day, hour, minute, second, micro, offset] = items(v)? else {
        return None;
    };
    let offset = optional(offset, |o| {
        let (seconds, micro) = two(o)?;
        Some(Offset(whole(seconds)?, whole(micro)?))
    })?;
    Some(DateTime {
        date: Date {
            year: whole(year)?,
            month: whole(month)?,
            day: whole(day)?,
        },
        hour: whole(hour)?,
        minute: whole(minute)?,
        second: whole(second)?,
        micro: whole(micro)?,
        offset,
    })
}

fn read_limits(v: &Value) -> Option<Limits> {
    let all: Vec<u64> = items(v)?.iter().map(unsigned).collect::<Option<_>>()?;
    let &[
        file_bytes,
        cells,
        rows,
        held_bytes,
        answer_bytes,
        total_bytes,
        json_estimate,
        json_depth,
        tree_estimate,
        ratio,
        ratio_from,
        listing_bytes,
        entries,
        zip_file_bytes,
        all_bytes,
        files,
        depth,
        attributes,
        name_bytes,
        namespaces,
        namespace_bytes,
        pdf_file_bytes,
        pages,
        report_bytes,
        report_pages,
        page_chars,
        stream_bytes,
        pdf_depth,
        objects,
    ] = all.as_slice()
    else {
        return None;
    };
    Some(Limits {
        file_bytes,
        cells,
        rows,
        held_bytes,
        answer_bytes,
        total_bytes,
        json_estimate,
        json_depth: small(json_depth)?,
        tree_estimate,
        zip: ZipLimits {
            ratio: small(ratio)?,
            ratio_from,
            listing_bytes,
            entries,
            file_bytes: zip_file_bytes,
            all_bytes,
            files,
        },
        xml: XmlLimits {
            depth: small(depth)?,
            attributes,
            name_bytes,
            namespaces,
            namespace_bytes,
        },
        pdf: PdfLimits {
            file_bytes: pdf_file_bytes,
            pages: small(pages)?,
            report_bytes,
            report_pages: small(report_pages)?,
            page_chars,
            stream_bytes,
            depth: small(pdf_depth)?,
            objects,
        },
    })
}

/// The number as one of 32 bits; none for one too large
fn small(n: u64) -> Option<u32> {
    u32::try_from(n).ok()
}

fn read_given(v: &Value) -> Option<Given> {
    let of = |key| member(v, key);
    let choose = pairs(of("choose")?)?;
    let reported = pairs(of("reported")?)?
        .map(|(k, v)| Some((k.to_owned(), strings::<BTreeSet<_>>(v)?)))
        .collect::<Option<BTreeMap<_, _>>>()?;
    let zips = pairs(of("zips")?)?
        .map(|(k, v)| Some((k.to_owned(), string(v)?)))
        .collect::<Option<BTreeMap<_, _>>>()?;
    let created = items(of("created")?)?
        .iter()
        .map(|v| {
            let (id, at) = two(v)?;
            Some((whole(id)?, string(at)?))
        })
        .collect::<Option<BTreeMap<_, _>>>()?;
    Some(Given {
        choose: choose
            .map(|(k, v)| (k.to_owned(), Choice::new(v.clone())))
            .collect(),
        reported,
        zips,
        offered: strings(of("offered")?)?,
        match_again: boolean(of("match_again")?)?,
        created,
    })
}

fn read_ask(v: &Value) -> Option<Ask> {
    let of = |key| member(v, key);
    let edition = if boolean(of("phone")?)? {
        Edition::Phone
    } else {
        Edition::Server
    };
    let mut a = Ask::new(edition, read_time(of("now")?)?);
    a.columns = match of("columns")? {
        Value::Null => Columns::Known,
        other => {
            let (kind, map) = two(other)?;
            match string(kind)?.as_str() {
                "all" => Columns::All(read_columns(map)?),
                "per" => Columns::PerFile(
                    pairs(map)?
                        .map(|(rel, map)| Some((rel.to_owned(), read_columns(map)?)))
                        .collect::<Option<_>>()?,
                ),
                _ => return None,
            }
        }
    };
    for (rel, row) in pairs(of("header_rows")?)? {
        let (line, headers) = two(row)?;
        let headers: Vec<String> = strings(headers)?;
        let row = HeaderRow {
            line: whole(line)?,
            headers: Arc::from(headers),
        };
        a.header_rows.insert(rel.to_owned(), row);
    }
    for (rel, answers) in pairs(of("dates")?)? {
        let answers = items(answers)?
            .iter()
            .map(|v| {
                let (sep, d) = two(v)?;
                Some((string(sep)?.chars().next()?, read_day_month(d)?))
            })
            .collect::<Option<_>>()?;
        a.dates.insert(rel.to_owned(), answers);
    }
    a.prefer = optional(of("prefer")?, read_day_month)?;
    for layout in items(of("saved")?)? {
        let [id, headers, columns] = items(layout)? else {
            return None;
        };
        a.saved.push(SavedLayout {
            id: whole(id)?,
            headers: strings(headers)?,
            columns: read_columns(columns)?,
        });
    }
    a.cycle = boolean(of("cycle")?)?;
    a.choose = optional(of("choose")?, |v| Some(Choice::new(v.clone())))?;
    a.hints = strings(of("hints")?)?;
    a.money_out = optional(of("money_out")?, |v| Some(MoneyOut::new(v.clone())))?;
    a.account_key = optional(of("account_key")?, string)?.map(AccountKey::new);
    a.scan = optional(of("scan")?, Scan::rebuild)?;
    a.named = items(of("named")?)?
        .iter()
        .map(|v| {
            let (name, column) = two(v)?;
            Some((string(name)?, read_column(column)?))
        })
        .collect::<Option<_>>()?;
    a.org = optional(of("org")?, string)?;
    a.tag = optional(of("tag")?, string)?;
    Some(a)
}

fn read_work(v: &Value) -> Option<Work> {
    let (kind, rest) = items(v)?.split_first()?;
    Some(match (string(kind)?.as_str(), rest) {
        (
            "unpack",
            [
                name,
                into,
                phone,
                most_files,
                most_bytes,
                most_file,
                most_ratio,
                files_allowed,
                bytes_allowed,
            ],
        ) => Work::Unpack(Unpack {
            name: string(name)?,
            into: string(into)?,
            edition: if boolean(phone)? {
                Edition::Phone
            } else {
                Edition::Server
            },
            most_files: unsigned(most_files)?,
            most_bytes: unsigned(most_bytes)?,
            most_file: unsigned(most_file)?,
            most_ratio: small(unsigned(most_ratio)?)?,
            files_allowed: unsigned(files_allowed)?,
            bytes_allowed: unsigned(bytes_allowed)?,
        }),
        ("without_cycle", [tracking]) => Work::WithoutCycle {
            tracking: boolean(tracking)?,
        },
        ("pages", []) => Work::Look(Look::Pages),
        ("picture", []) => Work::Look(Look::Picture),
        ("only_me", []) => Work::OnlyMe,
        _ => return None,
    })
}

/// The text's JSON
fn parsed(text: &[u8]) -> Option<Value> {
    let options = Options {
        max_depth: 512,
        keep_decimals: false,
    };
    let read = json::read(std::str::from_utf8(text).ok()?, &options);
    Some(read.ok()?.value)
}

fn read_held(v: &Value) -> Option<Held> {
    let of = |key| member(v, key);
    Some(Held {
        memory: unsigned(of("memory")?)?,
        seconds: unsigned(of("seconds")?)?,
        answer_bytes: whole(of("answer_bytes")?)?,
    })
}

/// A job of either kind
pub(super) enum Asked {
    Read(Box<Job>),
    Work(Work),
}

fn read_job(v: &Value) -> Option<Job> {
    let of = |key| member(v, key);
    Some(Job {
        chosen: optional(of("chosen")?, string)?,
        given: read_given(of("given")?)?,
        ask: read_ask(of("ask")?)?,
        lab_list: optional(of("lab_list")?, string)?,
        limits: read_limits(of("limits")?)?,
        names: strings(of("names")?)?,
    })
}

/// None for a text that isn't a job of either kind
pub(super) fn asked(text: &[u8]) -> Option<(Asked, Held)> {
    let v = parsed(text)?;
    let held = read_held(&v)?;
    let asked = match member(&v, "work") {
        Some(work) => Asked::Work(read_work(work)?),
        None => Asked::Read(Box::new(read_job(&v)?)),
    };
    Some((asked, held))
}

/// A read's job alone
#[cfg(test)]
pub(super) fn decode(text: &[u8]) -> Option<(Job, Held)> {
    match asked(text)? {
        (Asked::Read(job), held) => Some((*job, held)),
        (Asked::Work(_), _) => None,
    }
}

#[cfg(test)]
#[path = "../../tests/unit/wall_job.rs"]
mod tests;
