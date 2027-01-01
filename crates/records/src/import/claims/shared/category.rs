//! Care categories and drug names

use pycompat::json::Value;

use super::Unshaped;

/// A code's first `chars` characters in upper case: no more of it says anything here, however long it is
pub fn code_start(_code: &str, _chars: usize) -> String {
    String::new()
}

/// The category of one billed line, from its code and description; "" for none
pub fn code_category(_code: &str, _desc: &str) -> &'static str {
    ""
}

/// A facility bill: at least half its lines carry revenue codes (00xxx)
pub fn is_facility(_lines: &[Value]) -> Result<bool, Unshaped> {
    Ok(false)
}

/// The category of a claim: a facility bill's is a hospital's charges, but for CAR-T and stem cell transplant; else that
/// of the most expensive line that has one. `stays` are the (start, end) of the stays it is read with: a facility bill
/// inside one is a stay's.
pub fn care_category(
    _kind: &str,
    _title: &Value,
    _lines: &[Value],
    _provider: &Value,
    _date: &str,
    _stays: &[(String, String)],
) -> Result<&'static str, Unshaped> {
    Ok("")
}

/// "OXYCODONE HCL TAB 5MG" -> "Oxycodone Hcl 5mg tablet"
pub fn nice_drug(name: &str) -> String {
    name.to_owned()
}
