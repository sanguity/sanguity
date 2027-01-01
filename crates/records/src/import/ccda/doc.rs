//! A document loaded: its tree, whose it is and what is not read

use std::cell::{Cell, RefCell};
use std::collections::hash_map::Entry;
use std::collections::{BTreeMap, HashMap};
use std::rc::Rc;

use indexmap::IndexMap;
use pycompat::text::{first as start, is_word, join_words, lower, strip, upper};

use super::CcdaRefusal;
use crate::import::people::{self, Person};
use crate::import::{Ask, Budget, Limits, Refusal, Rel, Stop};
use crate::keys::source::{Field, ccda_id, hash_c};
use crate::labs::days::real;
use crate::labs::row::block;
use crate::read::xml::{Cost, Doctype, Element, Event, Reader, Rules, Tree, XmlError, tree};

/// HL7's namespace
const HL7: &str = "urn:hl7-org:v3";
/// The attribute that says what type a value is
pub(super) const XSI_TYPE: &str = "{http://www.w3.org/2001/XMLSchema-instance}type";
/// A document larger than this is not read
pub(in crate::import) const MAX_BYTES: usize = 25 * 1024 * 1024;
/// Nor one with more tags than this
const MAX_TAGS: usize = 3_000_000;
/// A header's elements, and what its tree may be estimated at
const HEADER_ELEMENTS: usize = 20_000;
const HEADER_TREE: u64 = 32 * 1024 * 1024;

/// A kind of section this importer reads
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Section {
    Results,
    Vitals,
    Meds,
    Problems,
    Allergies,
    Encounters,
    Immunizations,
    Family,
}

impl Section {
    pub const ALL: [Section; 8] = [
        Section::Results,
        Section::Vitals,
        Section::Meds,
        Section::Problems,
        Section::Allergies,
        Section::Encounters,
        Section::Immunizations,
        Section::Family,
    ];

    /// Its templates' ids, after [`TEMPLATES`], and its LOINC code
    fn marks(self) -> (&'static [&'static str], &'static str) {
        match self {
            Section::Results => (&["3.1", "3"], "30954-2"),
            Section::Vitals => (&["4.1", "4"], "8716-3"),
            Section::Meds => (&["1.1", "1"], "10160-0"),
            Section::Problems => (&["5.1", "5"], "11450-4"),
            Section::Allergies => (&["6.1", "6"], "48765-2"),
            Section::Encounters => (&["22.1", "22"], "46240-8"),
            Section::Immunizations => (&["2.1", "2"], "11369-6"),
            Section::Family => (&["15"], "10157-6"),
        }
    }
}

/// What every section's template id starts with
const TEMPLATES: &str = "2.16.840.1.113883.10.20.22.2.";

/// Whether an element is HL7's of that name
pub(in crate::import) fn named(el: Element, name: &str) -> bool {
    el.name().ns() == Some(HL7) && el.name().local() == name
}

/// Its children of that name
pub(in crate::import) fn kids<'a>(
    el: Element<'a>,
    name: &'static str,
) -> impl Iterator<Item = Element<'a>> {
    el.children().filter(move |child| named(*child, name))
}

/// The first element the path of names leads to, in the document's order
pub(in crate::import) fn first<'a>(el: Element<'a>, path: &[&str]) -> Option<Element<'a>> {
    let Some((name, rest)) = path.split_first() else {
        return Some(el);
    };
    el.children()
        .filter(|child| named(*child, name))
        .find_map(|child| first(child, rest))
}

/// [`first`] of an element there may not be
pub(in crate::import) fn under<'a>(el: Option<Element<'a>>, path: &[&str]) -> Option<Element<'a>> {
    el.and_then(|el| first(el, path))
}

/// A text this long has what the copies of it take held while its document is read
const LONG: usize = 64 * 1024;
/// How many times its length that is: its words, their lower case, what they are hashed as and what a record shows,
/// and those of a second long text of the same record
const COPIES: usize = 6;

/// Holds for the copies to be made of a text of `length` bytes
fn copied(length: usize, b: &mut Budget) -> Result<(), Stop> {
    if length < LONG {
        return Ok(());
    }
    b.copies(length.saturating_mul(COPIES))
}

/// All the words inside an element, its spaces collapsed. An element inside another is read again for each that is
/// put into words, so what is looked at is counted in `b` every time.
pub(in crate::import) fn words(el: Element, b: &mut Budget) -> Result<String, Stop> {
    b.cells(el.size())?;
    copied(el.text_len(), b)?;
    let all = el.all_text();
    b.cells(all.len() / 64)?;
    Ok(join_words(&all))
}

/// The value of an attribute that says something
pub(in crate::import) fn said<'a>(el: Option<Element<'a>>, name: &str) -> Option<&'a str> {
    el.and_then(|el| el.attr(name)).filter(|v| !v.is_empty())
}

/// [`super::time`], noting a day that isn't on the calendar
pub(super) fn time_noted(value: &str, seen: &mut Vec<String>) -> Option<String> {
    let value = strip(value);
    let digits = value.bytes().take_while(u8::is_ascii_digit).count();
    if !matches!(digits, 4 | 6 | 8 | 10 | 12 | 14) {
        return None;
    }
    let (digits, mut rest) = value.split_at_checked(digits)?;
    if let Some(fraction) = rest.strip_prefix('.') {
        let n = fraction.bytes().take_while(u8::is_ascii_digit).count();
        if n == 0 {
            return None;
        }
        rest = fraction.get(n..)?;
    }
    let zone = match rest.as_bytes() {
        [] => None,
        [b'+' | b'-', zone @ ..] if zone.len() == 4 && zone.iter().all(u8::is_ascii_digit) => {
            Some(rest.split_at_checked(3)?)
        }
        _ => return None,
    };
    let part = |from: usize, missing: &'static str| digits.get(from..from + 2).unwrap_or(missing);
    let year = digits.get(..4)?;
    let (month, day) = (part(4, "01"), part(6, "01"));
    let (hour, minute, second) = (part(8, "12"), part(10, "00"), part(12, "00"));
    let mut out = format!("{year}-{month}-{day}T{hour}:{minute}:{second}");
    if let Some((hours, minutes)) = zone
        && digits.len() >= 10
    {
        out.push_str(hours);
        out.push(':');
        out.push_str(minutes);
    }
    real(&out, Some(seen))
}

/// Whether an effectiveTime says how often, and no time
fn is_frequency(el: Element) -> bool {
    let kind = el.attr(XSI_TYPE).unwrap_or_default();
    kind.ends_with("PIVL_TS") || kind.ends_with("EIVL_TS")
}

/// An element's effectiveTime as the document has it: its value, or its bound named `which`
pub(super) fn written<'a>(el: Element<'a>, which: &'static str) -> Option<&'a str> {
    kids(el, "effectiveTime")
        .filter(|time| !is_frequency(*time))
        .find_map(|time| said(Some(time), "value").or_else(|| said(first(time, &[which]), "value")))
}

/// The time of an element's effectiveTime
pub(in crate::import) fn when(
    el: Element,
    which: &'static str,
    seen: &mut Vec<String>,
) -> Option<String> {
    time_noted(written(el, which)?, seen)
}

/// An observation's time, or `organizer`'s where it has no date of its own. One whose own date isn't on the calendar
/// has none.
pub(super) fn own_time(
    el: Element,
    organizer: Option<&str>,
    seen: &mut Vec<String>,
) -> Option<String> {
    if let Some(time) = when(el, "low", seen) {
        return Some(time);
    }
    let dated = kids(el, "effectiveTime")
        .filter(|time| !is_frequency(*time))
        .any(|time| {
            said(Some(time), "value").is_some()
                || ["low", "high"]
                    .into_iter()
                    .any(|bound| kids(time, bound).any(|b| said(Some(b), "value").is_some()))
        });
    if dated {
        return None;
    }
    organizer.map(str::to_owned)
}

/// The source key of an entry, from its first id that names something
pub(in crate::import) fn id_key(el: Element) -> Option<String> {
    kids(el, "id").find_map(|id| {
        let of = |name| id.attr(name).unwrap_or_default();
        ccda_id(of("root"), of("extension"), of("nullFlavor"))
    })
}

/// The source key of an entry without an id: a hash of what it says
pub(super) fn hash_key(fields: &[Field]) -> String {
    hash_c("ccda", fields)
}

/// The organisation a document is from: its custodian, else its author's
fn org_of(root: Element, b: &mut Budget) -> Result<String, Stop> {
    const CUSTODIAN: &[&str] = &[
        "custodian",
        "assignedCustodian",
        "representedCustodianOrganization",
        "name",
    ];
    const AUTHOR: &[&str] = &[
        "author",
        "assignedAuthor",
        "representedOrganization",
        "name",
    ];
    match first(root, CUSTODIAN).or_else(|| first(root, AUTHOR)) {
        Some(name) => words(name, b),
        None => Ok(String::new()),
    }
}

/// A code system's OID and the name it is kept by
const CODE_SYSTEMS: &[(&str, &str)] = &[
    ("2.16.840.1.113883.6.1", "LOINC"),
    ("2.16.840.1.113883.6.96", "SNOMED CT"),
    ("2.16.840.1.113883.6.90", "ICD-10-CM"),
    ("2.16.840.1.113883.6.103", "ICD-9-CM"),
    ("2.16.840.1.113883.6.88", "RxNorm"),
    ("2.16.840.1.113883.6.12", "CPT"),
    ("2.16.840.1.113883.12.292", "CVX"),
    ("2.16.840.1.113883.6.69", "NDC"),
];

/// Whether the code system is one of those known by name
pub(super) fn known_system(oid: &str) -> bool {
    CODE_SYSTEMS.iter().any(|(known, _)| *known == oid)
}

/// The name a code system is kept by: the OID itself where it has none
pub(super) fn system_name(oid: &str) -> &str {
    CODE_SYSTEMS
        .iter()
        .find(|(known, _)| *known == oid)
        .map_or(oid, |(_, name)| name)
}

/// Whether an element says it is of the template with that id
pub(super) fn has_template(el: Element, root: &str) -> bool {
    kids(el, "templateId").any(|t| t.attr("root") == Some(root))
}

/// Whether an element is marked as entered by mistake
pub(in crate::import) fn nullified(el: Element) -> bool {
    first(el, &["statusCode"]).and_then(|status| status.attr("code")) == Some("nullified")
}

/// A character as the first of a capitalized word has it, which isn't always its upper case
fn title(c: char) -> String {
    let shifted = |to: u32| char::from_u32(to).unwrap_or(c).to_string();
    let n = u32::from(c);
    match n {
        // the letters that are two in one
        0x1c4..=0x1cc => shifted((n - 0x1c4) / 3 * 3 + 0x1c5),
        0x1f1..=0x1f3 => shifted(0x1f2),
        // Georgian's everyday letters
        0x10d0..=0x10fa | 0x10fd..=0x10ff => c.to_string(),
        // Greek with an iota under it
        0x1f80..=0x1faf => shifted(n | 8),
        0x1fb3 | 0x1fc3 | 0x1ff3 => shifted(n + 9),
        0x1fbc | 0x1fcc | 0x1ffc => c.to_string(),
        0x1fb2 | 0x1fb4 | 0x1fb7 | 0x1fc2 | 0x1fc4 | 0x1fc7 | 0x1ff2 | 0x1ff4 | 0x1ff7 => {
            upper(&c.to_string()).replace('\u{399}', "\u{345}")
        }
        0x149 => "\u{2bc}N".to_owned(),
        _ => {
            let all = upper(&c.to_string());
            let head = start(&all, 1);
            let rest = all.get(head.len()..).unwrap_or_default();
            format!("{head}{}", lower(rest))
        }
    }
}

/// `str.capitalize`
pub(super) fn capitalize(s: &str) -> String {
    let Some(c) = s.chars().next() else {
        return String::new();
    };
    let small = lower(s);
    let rest = small
        .strip_prefix(&lower(&c.to_string()))
        .unwrap_or_default();
    format!("{}{rest}", title(c))
}

/// A person's name from the assignedPerson or the name inside `el`
pub(super) fn person_name(el: Element, b: &mut Budget) -> Result<String, Stop> {
    b.cells(el.size())?;
    let inside = || el.iter().skip(1);
    let name = inside()
        .filter(|e| named(*e, "assignedPerson"))
        .find_map(|e| first(e, &["name"]))
        .or_else(|| inside().find(|e| named(*e, "name")));
    let Some(name) = name else {
        return Ok(String::new());
    };
    let named = first(name, &["prefix"])
        .into_iter()
        .chain(kids(name, "given"))
        .chain(first(name, &["family"]))
        .chain(first(name, &["suffix"]));
    let mut parts: Vec<String> = Vec::new();
    for part in named {
        let part = words(part, b)?;
        if !part.is_empty() {
            parts.push(part);
        }
    }
    if parts.is_empty() {
        words(name, b)
    } else {
        Ok(parts.join(" "))
    }
}

/// Whose records the document says it holds
fn whose(root: Element, b: &mut Budget) -> Result<Option<Person>, Stop> {
    let Some(patient) = first(root, &["recordTarget", "patientRole", "patient"]) else {
        return Ok(None);
    };
    let born = under(Some(patient), &["birthTime"]).and_then(|b| b.attr("value"));
    Ok(people::person(
        &person_name(patient, b)?,
        born.unwrap_or_default(),
    ))
}

/// One document loaded
pub struct Doc {
    pub tree: Tree,
    pub rel: Rel,
    /// The organisation it is from, "" where it names none
    pub org: String,
    /// What its records say they are from where its organisation is taken away, "" for "C-CDA"
    pub(in crate::import) kept_src: String,
    /// Whose records it says it holds
    pub whose: Option<Person>,
}

impl Doc {
    /// What its records say they are from
    pub fn src(&self) -> &str {
        let named = [self.org.as_str(), &self.kept_src];
        named
            .into_iter()
            .find(|org| !org.is_empty())
            .unwrap_or("C-CDA")
    }

    /// Gives it the organisation the caller names; with "" its records still say what it named
    pub(in crate::import) fn name_as(&mut self, org: &str) {
        self.kept_src = std::mem::replace(&mut self.org, org.to_owned());
    }

    pub fn page(&self) -> Option<Page<'_>> {
        let root = self.tree.root()?;
        let ids = root
            .iter()
            .filter_map(|el| Some((el.attr("ID").filter(|id| !id.is_empty())?, el)))
            .collect();
        Some(Page {
            doc: self,
            root,
            ids,
            referred: RefCell::new(HashMap::new()),
            held: Cell::new(0),
        })
    }
}

/// A document as it is read: its element, and the narrative its entries refer to
pub struct Page<'a> {
    pub doc: &'a Doc,
    pub root: Element<'a>,
    /// The elements with an ID, by it
    pub ids: HashMap<&'a str, Element<'a>>,
    /// The words of those referred to, each put together once
    referred: RefCell<HashMap<&'a str, Rc<str>>>,
    /// What those words are counted as
    held: Cell<usize>,
}

impl<'a> Page<'a> {
    /// The words of an element, following its reference into the narrative where it has one
    pub fn text(&self, el: Option<Element<'a>>, b: &mut Budget) -> Result<String, Stop> {
        let Some(el) = el else {
            return Ok(String::new());
        };
        let reference = first(el, &["reference"])
            .and_then(|r| r.attr("value"))
            .and_then(|value| value.strip_prefix('#'));
        let Some((id, target)) = reference.and_then(|id| self.ids.get_key_value(id)) else {
            return words(el, b);
        };
        let mut referred = self.referred.borrow_mut();
        let found = match referred.entry(id) {
            Entry::Occupied(found) => found.into_mut(),
            Entry::Vacant(at) => {
                let words = words(*target, b)?;
                let bytes = block(words.len()) + 2 * size_of::<(&str, Rc<str>)>();
                b.hold(bytes)?;
                self.held.set(self.held.get() + bytes);
                at.insert(words.into())
            }
        };
        // each use is a copy of it
        b.cells(found.len() / 64)?;
        Ok(found.to_string())
    }

    /// [`Doc::src`] for a record, which has a copy of it
    pub(super) fn src(&self, b: &mut Budget) -> Result<&'a str, Stop> {
        let src = self.doc.src();
        b.cells(src.len() / 64)?;
        Ok(src)
    }

    /// What was kept of the narrative is let go of
    pub fn release(self, b: &mut Budget) {
        b.release(self.held.get());
    }

    /// The name of a coded element: its displayName, original text, or a translation's displayName
    pub fn name(&self, code: Option<Element<'a>>, b: &mut Budget) -> Result<String, Stop> {
        let Some(code) = code else {
            return Ok(String::new());
        };
        if let Some(name) = said(Some(code), "displayName") {
            return Ok(strip(name).to_owned());
        }
        let original = self.text(first(code, &["originalText"]), b)?;
        if !original.is_empty() {
            return Ok(original);
        }
        Ok(kids(code, "translation")
            .find_map(|translation| said(Some(translation), "displayName"))
            .map_or_else(String::new, |name| strip(name).to_owned()))
    }

    /// The document's sections of that kind
    pub fn sections(&self, kind: Section) -> impl Iterator<Item = Element<'a>> {
        self.root
            .iter()
            .filter(move |el| named(*el, "section") && is_section(*el, kind))
    }
}

fn is_section(section: Element, kind: Section) -> bool {
    let (templates, code) = kind.marks();
    let template = kids(section, "templateId").any(|t| {
        t.attr("root")
            .and_then(|root| root.strip_prefix(TEMPLATES))
            .is_some_and(|rest| templates.contains(&rest))
    });
    template || first(section, &["code"]).and_then(|c| c.attr("code")) == Some(code)
}

/// How much of a file is looked at to tell what it is
pub(in crate::import) const HEAD_BYTES: u64 = 8192;

/// The start of a file as text, for telling what it is: UTF-16 by its byte-order mark, else UTF-8, leaving out what
/// is neither
fn sniffed(head: &[u8]) -> String {
    let unit: fn([u8; 2]) -> u16 = match head {
        [0xff, 0xfe, ..] => u16::from_le_bytes,
        [0xfe, 0xff, ..] => u16::from_be_bytes,
        _ => {
            let text: String = head.utf8_chunks().map(|chunk| chunk.valid()).collect();
            return text.trim_start_matches('\u{feff}').to_owned();
        }
    };
    let (pairs, _) = head.as_chunks::<2>();
    let units = pairs.iter().skip(1).map(|&pair| unit(pair));
    char::decode_utf16(units).filter_map(Result::ok).collect()
}

/// Whether a ClinicalDocument's tag is there, with or without a prefix
fn has_document(text: &str) -> bool {
    text.match_indices("ClinicalDocument").any(|(at, name)| {
        let before = text.get(..at).unwrap_or_default();
        let after = text.get(at + name.len()..).unwrap_or_default();
        let opened = match before.strip_suffix(':') {
            Some(prefixed) => {
                let left = prefixed.trim_end_matches(is_word);
                left.len() < prefixed.len() && left.ends_with('<')
            }
            None => before.ends_with('<'),
        };
        opened && !after.starts_with(is_word)
    })
}

/// How sure the start of a file makes it a C-CDA
pub(in crate::import) fn score(head: &[u8]) -> f64 {
    let text = sniffed(head);
    if !has_document(&text) {
        0.0
    } else if text.contains("2.16.840.1.113883.10.20.22.1.") {
        // a C-CDA's document template
        0.95
    } else if text.contains("urn:hl7-org:v3") {
        0.6
    } else {
        0.3
    }
}

/// The tags counted, and a DOCTYPE or an entity looked for as the document's reader will read it. What else is wrong
/// with it is the reader's to say.
fn check(rel: &str, raw: &[u8], limits: Limits) -> Result<(), CcdaRefusal> {
    let rel = || rel.to_owned();
    if raw.len() > MAX_BYTES {
        return Err(CcdaRefusal::TooLarge { rel: rel() });
    }
    let mut reader = Reader::new(raw, Rules::new(Doctype::Refuse, limits.xml));
    if let Err(XmlError::Declared) = reader
        .next()
        .map(|event| matches!(event, Some(Event::End { .. })))
    {
        return Err(CcdaRefusal::Declared { rel: rel() });
    }
    if raw.iter().filter(|&&b| b == b'<').count() > MAX_TAGS {
        return Err(CcdaRefusal::TooManyTags { rel: rel() });
    }
    Ok(())
}

/// Why a document the XML reader stops at isn't read
fn why(error: &XmlError, rel: &str) -> Stop {
    let rel = rel.to_owned();
    let refusal = match error {
        XmlError::Broken { .. } => CcdaRefusal::NotWellFormed {
            rel,
            words: error.words().unwrap_or_default(),
        },
        XmlError::Declared => CcdaRefusal::Declared { rel },
        XmlError::Encoding => CcdaRefusal::Encoding { rel },
        XmlError::MultiByte => CcdaRefusal::MultiByte,
        XmlError::TooDeep => CcdaRefusal::TooDeep { rel },
        XmlError::TooMany => CcdaRefusal::TooMany { rel },
        XmlError::TooLarge => CcdaRefusal::TooBigTree { rel },
        XmlError::OverLimit => return Refusal::OverLimit.into(),
        XmlError::Io => return Stop::Unreadable,
    };
    Refusal::Ccda(refusal).into()
}

/// One document of at most 25 MB, or why it isn't read. Its tree stays held in `b`: [`Tree::held`] is to be released
/// when the document is done with.
pub fn load(rel: &Rel, raw: &[u8], _a: &Ask, b: &mut Budget) -> Result<Doc, Stop> {
    b.next_file();
    check(rel, raw, b.limits()).map_err(Refusal::Ccda)?;
    let rules = Rules::new(Doctype::Refuse, b.limits().xml);
    let tree = tree(raw, rules, Cost::CCDA, b, |_, _| false).map_err(|e| why(&e, rel))?;
    let Some(root) = tree.root().filter(|root| named(*root, "ClinicalDocument")) else {
        b.release(tree.held());
        return Err(Refusal::Ccda(CcdaRefusal::NotCcda { rel: rel.clone() }).into());
    };
    let (org, whose) = (org_of(root, b)?, whose(root, b)?);
    Ok(Doc {
        tree,
        rel: rel.clone(),
        org,
        kept_src: String::new(),
        whose,
    })
}

/// The organisation a document says it is from, read from its header alone: as far as its body's first component and
/// no more than a header's elements, in a budget of its own. "" where it names none or can't be read.
pub fn header_org(raw: &[u8]) -> String {
    let limits = Limits {
        tree_estimate: HEADER_TREE,
        ..Limits::default()
    };
    if check("", raw, limits).is_err() {
        return String::new();
    }
    let mut seen = 0;
    let rules = Rules::new(Doctype::Refuse, limits.xml);
    let read = tree(
        raw,
        rules,
        Cost::CCDA,
        &mut Budget::new(limits),
        |name, depth| {
            seen += 1;
            seen > HEADER_ELEMENTS
                || (depth == 2 && name.ns() == Some(HL7) && name.local() == "component")
        },
    );
    let root = read.as_ref().ok().and_then(Tree::root);
    root.filter(|root| named(*root, "ClinicalDocument"))
        .and_then(|root| org_of(root, &mut Budget::new(limits)).ok())
        .unwrap_or_default()
}

/// The rows of a section's table, its heading's aside
pub(in crate::import) fn rows(section: Element, b: &mut Budget) -> Result<usize, Stop> {
    let mut rows = 0;
    for text in kids(section, "text") {
        b.cells(text.size())?;
        rows += text
            .iter()
            .skip(1)
            .filter(|e| named(*e, "tr") && first(*e, &["td"]).is_some())
            .count();
    }
    Ok(rows)
}

/// The titles of the sections of other kinds than `read`, each with how many entries it has. One with nothing in it, or
/// that says it has no information, isn't listed, nor one with neither a title nor a name for its code.
pub fn unread_sections(
    page: &Page,
    read: &[Section],
    b: &mut Budget,
) -> Result<IndexMap<String, usize>, Stop> {
    let mut unread = IndexMap::new();
    for section in page.root.iter().filter(|el| named(*el, "section")) {
        if read.iter().any(|&kind| is_section(section, kind)) {
            continue;
        }
        let mut entries = kids(section, "entry").count();
        if entries == 0 {
            entries = rows(section, b)?;
        }
        let mut title = match first(section, &["title"]) {
            Some(title) => words(title, b)?,
            None => String::new(),
        };
        if title.is_empty() {
            title = page.name(first(section, &["code"]), b)?;
        }
        let text = match first(section, &["text"]) {
            Some(text) => words(text, b)?,
            None => String::new(),
        };
        b.cells(1)?;
        if !title.is_empty()
            && said(Some(section), "nullFlavor").is_none()
            && (entries > 0 || !text.is_empty())
        {
            let title = start(&title, 60);
            if !unread.contains_key(title) {
                b.hold(block(title.len()) + 2 * size_of::<(String, usize)>())?;
            }
            *unread.entry(title.to_owned()).or_insert(0) += entries;
        }
    }
    Ok(unread)
}

/// Those sections in words: "Notes, Procedures (2 entries)"
pub fn sections_said(unread: &IndexMap<String, usize>) -> String {
    let sorted: BTreeMap<&String, &usize> = unread.iter().collect();
    let said: Vec<String> = sorted
        .iter()
        .take(20)
        .map(|(title, &&n)| match n {
            0 => (*title).clone(),
            1 => format!("{title} (1 entry)"),
            n => format!("{title} ({n} entries)"),
        })
        .collect();
    let mut out = said.join(", ");
    if sorted.len() > 20 {
        out.push_str(&format!(" and {} more", sorted.len() - 20));
    }
    out
}
