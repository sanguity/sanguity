//! What each route of the table takes: its path's values, its query's and its body, as 0.4.2's models have them
//! (`tests/fixtures/recorded/http/shapes.tsv`). A shape has its model's name

use super::shape::Field;
use crate::http::req::M;

/// The values of a path's parameters, in their order: each a whole number, but for a few
pub fn path(template: &'static str) -> Vec<Field> {
    let _ = template; // weakened: only names it
    Vec::new()
}

/// The query's fields of a route, which its row names: none where it reads none
pub fn query((method, template): (M, &str)) -> &'static [Field] {
    let _ = (method, template); // weakened: only names it
    &[]
}
