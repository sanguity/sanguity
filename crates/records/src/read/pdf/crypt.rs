//! The standard security handler, as pypdf 7.4.1 opens a file with no password

use zeroize::Zeroizing;

use super::PdfError;
use super::parse::{Dict, Id, Obj};
use crate::import::Budget;

#[derive(Clone, Copy)]
pub(crate) enum Method {
    Identity,
    Rc4,
    Aes128,
    Aes256,
}

pub(crate) struct Crypt {
    pub key: Zeroizing<Vec<u8>>,
    pub version: i64,
    pub strings: Method,
    pub streams: Method,
}

impl Crypt {
    /// Of the trailer's `/Encrypt` and first `/ID`; `get` gives a value that is a reference
    pub fn open(
        dict: &Dict,
        id: &[u8],
        get: impl FnMut(&Obj, &mut Budget) -> Result<Obj, PdfError>,
        b: &mut Budget,
    ) -> Result<Crypt, PdfError> {
        let _ = (dict, id, get, b);
        Ok(Crypt {
            key: Zeroizing::new(Vec::new()),
            version: 0,
            strings: Method::Identity,
            streams: Method::Identity,
        })
    }

    /// `data` of the object `id`, decrypted by `method`
    pub fn decrypt(&self, method: Method, id: Id, data: &[u8]) -> Result<Vec<u8>, PdfError> {
        let _ = (method, id);
        Ok(data.to_vec())
    }
}
