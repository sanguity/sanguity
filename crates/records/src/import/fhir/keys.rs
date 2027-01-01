//! A resource's source key: what a record is known by from one import to the next

use super::FhirRefusal;
use super::load::Resource;

/// "fhir:<type>/<id>", then an identifier, then a hash of the fields that tell one resource from another. With `mixed`,
/// resources from more than one server, the server is part of a key made from an id.
pub fn resource_key(
    _r: &Resource,
    _mixed: bool,
    _seen: &mut Vec<String>,
) -> Result<String, FhirRefusal> {
    Ok(String::new())
}
