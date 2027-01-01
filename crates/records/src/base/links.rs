//! The addresses of documents and what links to them

/// The document a record's address names: `documents.DOC_URL`'s first match
pub fn document_of(url: &str) -> Option<&str> {
    let _ = (&url,);
    None
}
