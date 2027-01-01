//! The addresses of documents and what links to them

const DOCUMENTS: &str = "/documents/";

/// The document a record's address names: `documents.DOC_URL`'s first match
pub fn document_of(url: &str) -> Option<&str> {
    url.match_indices(DOCUMENTS).find_map(|(at, found)| {
        let rest = url.get(at + found.len()..)?;
        let end = rest.find(['/', '#', '?']).unwrap_or(rest.len());
        rest.get(..end).filter(|name| !name.is_empty())
    })
}
