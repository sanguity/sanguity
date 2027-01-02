//! Links to a lab test's page (server/lab_pages.py): the bundled table as the records page reads it

use pycompat::json::{Object, Value};
use pycompat::text::lower;

use crate::error::{LogicError, Table};
use crate::snapshot::records::Map;
use crate::snapshot::shelf::Shelf;
use crate::texts::explain::place;
use crate::texts::presets::{aliases, lab, loinc_ok};

const UNREAD: LogicError = LogicError::Unreadable(Table("lab-test-pages.json"));

fn object(value: &Value) -> Result<&Object, LogicError> {
    match value {
        Value::Object(map) => Ok(map),
        _ => Err(UNREAD),
    }
}

fn field<'a>(map: &'a Object, key: &str) -> Result<&'a Value, LogicError> {
    map.get(key).ok_or(UNREAD)
}

fn list<'a>(map: &'a Object, key: &str) -> Result<&'a [Value], LogicError> {
    match field(map, key)? {
        Value::Array(items) => Ok(items),
        _ => Err(UNREAD),
    }
}

fn text(value: &Value) -> Result<&str, LogicError> {
    match value {
        Value::Str(text) => Ok(text),
        _ => Err(UNREAD),
    }
}

/// An address's host, lower case
fn host(url: &str) -> Option<String> {
    let (_, rest) = url.split_once("://")?;
    let authority = rest.split(['/', '?', '#']).next()?;
    let host = authority.rsplit('@').next()?.split(':').next()?;
    (!host.is_empty()).then(|| host.to_ascii_lowercase())
}

/// The pages, and each code's and spelling's page by its place in the list
pub fn index(shelf: &Shelf) -> Result<Value, LogicError> {
    let doc = object(&shelf.test_pages.0)?;
    let sites = object(field(doc, "sites")?)?;
    let known = aliases(&shelf.labs);
    let (mut pages, mut codes, mut names) = (Vec::new(), Map::new(), Map::new());
    for (n, page) in list(doc, "pages")?.iter().enumerate() {
        let page = object(page)?;
        let url = text(field(page, "url")?)?;
        let site = field(sites, &host(url).ok_or(UNREAD)?)?;
        let mut one = Map::new();
        one.insert("url".to_owned(), Value::Str(url.to_owned()));
        one.insert("title".to_owned(), field(page, "title")?.clone());
        one.insert("site".to_owned(), site.clone());
        pages.push(Value::Object(one));
        let place = place(n);
        for named in list(page, "labs")? {
            let named = text(named)?;
            if loinc_ok(named) {
                codes.insert(named.to_owned(), place.clone());
                let lab = lab(&shelf.presets.0, &shelf.labs, &known, named);
                for spelling in lab.map(|lab| lab.spellings).unwrap_or_default() {
                    names.insert(spelling, place.clone());
                }
            } else {
                let more = known.get(named).ok_or(UNREAD)?;
                names.insert(lower(named), place.clone());
                for alias in *more {
                    names.insert(lower(alias), place.clone());
                }
            }
        }
        if page.contains_key("aka") {
            for a in list(page, "aka")? {
                names.insert(lower(text(a)?), place.clone());
            }
        }
    }
    let mut out = Map::new();
    out.insert("pages".to_owned(), Value::Array(pages));
    out.insert("codes".to_owned(), Value::Object(codes));
    out.insert("names".to_owned(), Value::Object(names));
    Ok(Value::Object(out))
}
