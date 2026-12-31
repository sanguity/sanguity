//! Source keys of imported records

use std::collections::{HashMap, HashSet};
use std::fmt;
use std::io::{self, Read};

use pycompat::json::Value;

/// One field of a hash key, as the importer has it
#[derive(Clone, Copy)]
pub enum Field<'a> {
    Null,
    Text(&'a str),
    Json(&'a Value),
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum KeyError {
    NotAPayment,
    Unhashable,
}

impl fmt::Display for KeyError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "no key: {self:?}")
    }
}

impl std::error::Error for KeyError {}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Suffix {
    NameAsIs,
    NameLower,
}

pub fn hash_a(_name: &str, _fields: &[Field]) -> String {
    String::new()
}

pub fn hash_b(_name: &str, _fields: &[Field]) -> String {
    String::new()
}

pub fn hash_c(_name: &str, _fields: &[Field]) -> String {
    String::new()
}

pub fn csv_key(_day: &str, _test: &str, _reported: &str, _unit: &str) -> String {
    String::new()
}

pub fn manual_key(_fields: &[Field]) -> String {
    String::new()
}

pub fn build_key(_kind: &Field, _t: &Field, _title: &Field) -> String {
    String::new()
}

pub fn build_day_key(_kind: &Field, _day: &Field, _title: &Field) -> String {
    String::new()
}

pub fn rule_key(_source: &Field, _kind: &Field, _title: &Field) -> String {
    String::new()
}

pub fn payment_text(_text: &str, _most: usize) -> String {
    String::new()
}

pub fn payment_key(_p: &Value) -> Result<String, KeyError> {
    Ok(String::new())
}

#[derive(Default)]
pub struct Repeats {
    seen: HashMap<String, u64>,
}

impl Repeats {
    pub fn next(&mut self, _base: String) -> String {
        self.seen.clear();
        String::new()
    }
}

#[derive(Default)]
pub struct Unique {
    used: HashSet<String>,
}

impl Unique {
    pub fn hold(&mut self, _key: String) {
        self.used.clear();
    }

    pub fn take(&mut self, _key: String, _hash: Option<&str>) -> String {
        self.used.clear();
        String::new()
    }
}

#[derive(Default)]
pub struct FirstUnused {
    used: HashSet<String>,
}

impl FirstUnused {
    pub fn take(&mut self, _candidates: &[String]) -> Option<String> {
        self.used.clear();
        None
    }
}

pub struct ClaimKeys {}

impl ClaimKeys {
    pub fn new(_name: &str, _pairs: &[(&Value, &str)]) -> Result<Self, KeyError> {
        Ok(Self {})
    }

    pub fn key(&self, _claim: &Value, _date: &str) -> Result<Option<String>, KeyError> {
        Ok(None)
    }
}

pub fn claim_id(_importer: &str, _claim: &str) -> Option<String> {
    None
}

pub fn claim_dated_id(_importer: &str, _claim: &str, _date: &str) -> Option<String> {
    None
}

pub fn claim_detail_id(_importer: &str, _detail: &str) -> String {
    String::new()
}

pub fn claim_key_id(_importer: &str, _claim_key: &Value) -> Option<String> {
    None
}

pub fn ofx_account(_account_key: &str, _bank: &str, _account: &str) -> Option<String> {
    None
}

pub fn series_suffix(_style: Suffix, _unit: Option<&str>, _name: Option<&str>) -> String {
    String::new()
}

pub fn loinc_series(_code: &str) -> Option<String> {
    None
}

pub fn pdf_loinc_series(_code: &str, _split_unit: Option<&str>) -> Option<String> {
    None
}

pub fn name_unit_series(_importer: &str, _name: &str, _unit: &str) -> String {
    String::new()
}

pub fn file_print(_file: impl Read) -> io::Result<String> {
    Ok(String::new())
}

pub fn pdf_file_id(_file: impl Read) -> io::Result<String> {
    Ok(String::new())
}

pub fn fhir_id(_server: &str, _kind: &str, _id: &Value) -> Option<String> {
    None
}

pub fn fhir_identifier_id(_kind: &str, _system: &Value, _value: &Value) -> Option<String> {
    None
}

pub fn fhir_labitem_id(_day: &str, _org: Option<&str>) -> String {
    String::new()
}

pub fn fhir_labday_id(_day: &str) -> String {
    String::new()
}

pub fn fhir_content_id(_base: &str, _position: usize) -> String {
    String::new()
}

pub fn fhir_presented_id(_base: &str, _position: usize) -> String {
    String::new()
}

pub fn fhir_series(_code: &str, _apart: &str) -> Option<String> {
    None
}

pub fn fhir_number_text(_value: &Value) -> String {
    String::new()
}

pub fn ccda_id(_root: &str, _extension: &str, _null_flavor: &str) -> Option<String> {
    None
}

pub fn ccda_stay_id(_key: &str) -> String {
    String::new()
}

pub fn ccda_series(_system: &str, _code: &str, _apart: &str) -> String {
    String::new()
}

pub fn epic_visit_id(_kind: &str, _key: &str) -> String {
    String::new()
}

pub fn epic_last_id(_key: &str) -> String {
    String::new()
}

pub fn epic_labday_id(_day: &str, _org: &str) -> String {
    String::new()
}

pub fn epic_document_id(_path: &str) -> String {
    String::new()
}

pub fn epic_component_series(_code: &Value) -> Option<String> {
    None
}

pub fn epic_name_series(_name: &str) -> String {
    String::new()
}

pub fn carespace_labitem_id(_day: &str, _panel: &str) -> String {
    String::new()
}

pub fn carespace_labday_id(_day: &str) -> String {
    String::new()
}

pub fn carespace_document_id(_name: &str) -> String {
    String::new()
}

pub fn carespace_series(_vital: bool, _base: &str) -> String {
    String::new()
}

pub fn pdf_result_id(_layout: &str, _specimen: &str, _order: &str) -> Option<String> {
    None
}

pub fn pdf_repeat_id(_key: &str, _time: &str, _order: &str) -> String {
    String::new()
}

pub fn pdf_labday_id(_day: &str) -> String {
    String::new()
}

pub fn csv_labday_id(_day: &str) -> String {
    String::new()
}

pub fn said_source(_record: &Value) -> String {
    String::new()
}

pub fn is_record_key(_key: &str) -> bool {
    false
}

pub fn is_plain_key(_key: &str) -> bool {
    false
}

pub fn named_key(_key: &str, _source: &str) -> Option<String> {
    None
}

/// Whether a key names a day's results and not one record
pub fn is_day_key(_key: &str) -> bool {
    false
}
