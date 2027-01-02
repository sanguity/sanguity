//! The standard security handler, as pypdf 7.4.1 opens a file with no password

use aes::cipher::{BlockCipherDecrypt, BlockCipherEncrypt, KeyInit};
use aes::{Aes128, Aes256};
use md5::{Digest, Md5};
use sha2::{Sha256, Sha384, Sha512};
use zeroize::Zeroizing;

use super::PdfError;
use super::parse::{Dict, Id, Name, Obj};
use crate::import::Budget;

const PADDING: [u8; 32] = [
    0x28, 0xbf, 0x4e, 0x5e, 0x4e, 0x75, 0x8a, 0x41, 0x64, 0x00, 0x4e, 0x56, 0xff, 0xfa, 0x01, 0x08,
    0x2e, 0x2e, 0x00, 0xb6, 0xd0, 0x68, 0x3e, 0x80, 0x2f, 0x0c, 0xa9, 0xfe, 0x64, 0x53, 0x69, 0x7a,
];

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

fn rc4(key: &[u8], data: &[u8]) -> Vec<u8> {
    let mut s: [u8; 256] = std::array::from_fn(|i| u8::try_from(i).unwrap_or(0));
    let mut j = 0u8;
    for (i, k) in (0..256).zip(key.iter().cycle()) {
        j = j
            .wrapping_add(s.get(i).copied().unwrap_or(0))
            .wrapping_add(*k);
        s.swap(i, usize::from(j));
    }
    let (mut i, mut j) = (0u8, 0u8);
    data.iter()
        .map(|b| {
            i = i.wrapping_add(1);
            let si = s.get(usize::from(i)).copied().unwrap_or(0);
            j = j.wrapping_add(si);
            s.swap(usize::from(i), usize::from(j));
            let sj = s.get(usize::from(i)).copied().unwrap_or(0);
            b ^ s
                .get(usize::from(si.wrapping_add(sj)))
                .copied()
                .unwrap_or(0)
        })
        .collect()
}

/// CBC over whole blocks; None for another length or key
fn cbc(key: &[u8], iv: &[u8], data: &[u8], encrypt: bool) -> Option<Vec<u8>> {
    enum Cipher {
        Short(Box<Aes128>),
        Long(Box<Aes256>),
    }
    let cipher = match key.len() {
        16 => Cipher::Short(Box::new(Aes128::new_from_slice(key).ok()?)),
        32 => Cipher::Long(Box::new(Aes256::new_from_slice(key).ok()?)),
        _ => return None,
    };
    let mut before: [u8; 16] = iv.try_into().ok()?;
    let (blocks, rest) = data.as_chunks::<16>();
    if !rest.is_empty() {
        return None;
    }
    let mut out = Vec::with_capacity(data.len());
    for block in blocks {
        let mut b = aes::Block::from(*block);
        if encrypt {
            b.iter_mut().zip(before).for_each(|(b, p)| *b ^= p);
            match &cipher {
                Cipher::Short(c) => c.encrypt_block(&mut b),
                Cipher::Long(c) => c.encrypt_block(&mut b),
            }
            before = b.into();
        } else {
            match &cipher {
                Cipher::Short(c) => c.decrypt_block(&mut b),
                Cipher::Long(c) => c.decrypt_block(&mut b),
            }
            b.iter_mut().zip(before).for_each(|(b, p)| *b ^= p);
            before = *block;
        }
        out.extend_from_slice(&b);
    }
    Some(out)
}

fn md5(parts: &[&[u8]]) -> [u8; 16] {
    let mut h = Md5::new();
    parts.iter().for_each(|p| h.update(p));
    h.finalize().into()
}

fn cut(data: &[u8], n: usize) -> &[u8] {
    data.get(..n).unwrap_or(data)
}

/// The standard's Algorithm 2.B for revision 6, one SHA-256 for revision 5
fn hash(revision: i64, salt: &[u8], user: &[u8]) -> Vec<u8> {
    let mut k = Sha256::new()
        .chain_update(salt)
        .chain_update(user)
        .finalize()
        .to_vec();
    if revision < 6 {
        return k;
    }
    let mut count = 0u32;
    loop {
        count += 1;
        let one = [k.as_slice(), user].concat();
        let many = one.repeat(64);
        let Some(e) = cbc(cut(&k, 16), k.get(16..32).unwrap_or_default(), &many, true) else {
            return Vec::new();
        };
        let sum: u32 = cut(&e, 16).iter().map(|&b| u32::from(b)).sum();
        k = match sum % 3 {
            0 => Sha256::digest(&e).to_vec(),
            1 => Sha384::digest(&e).to_vec(),
            _ => Sha512::digest(&e).to_vec(),
        };
        let last = u32::from(e.last().copied().unwrap_or(0));
        // the last byte is at most 255, so this ends by the 287th round
        if count >= 64 && last + 32 <= count {
            break;
        }
    }
    k.truncate(32);
    k
}

struct Entries<'a> {
    o: &'a [u8],
    u: &'a [u8],
    oe: &'a [u8],
    ue: &'a [u8],
}

fn key_v5(revision: i64, e: &Entries) -> Option<Vec<u8>> {
    let part = |v: &[u8], from: usize, to: usize| v.get(from..to).unwrap_or_default().to_vec();
    let owner = cut(e.u, 48);
    let zero = [0; 16];
    // the owner's password first, as pypdf tries them
    if hash(revision, &part(e.o, 32, 40), owner) == cut(e.o, 32) {
        let tmp = hash(revision, &part(e.o, 40, 48), owner);
        let key = cbc(&tmp, &zero, e.oe, false)?;
        if !key.is_empty() {
            return Some(key);
        }
    }
    (hash(revision, &part(e.u, 32, 40), &[]) == cut(e.u, 32)).then_some(())?;
    let tmp = hash(revision, &part(e.u, 40, 48), &[]);
    cbc(&tmp, &zero, e.ue, false).filter(|k| !k.is_empty())
}

fn key_v4(
    revision: i64,
    bytes: usize,
    e: &Entries,
    p: u32,
    id: &[u8],
    meta: bool,
) -> Option<Vec<u8>> {
    let user = |password: &[u8]| -> Option<Vec<u8>> {
        let padded = [password, &PADDING].concat();
        let tail: &[u8] = if revision >= 4 && !meta {
            &[0xff; 4]
        } else {
            &[]
        };
        let mut digest = md5(&[cut(&padded, 32), e.o, &p.to_le_bytes(), id, tail]);
        if revision >= 3 {
            for _ in 0..50 {
                digest = md5(&[cut(&digest, bytes)]);
            }
        }
        let key = cut(&digest, bytes).to_vec();
        let (value, want) = if revision <= 2 {
            (rc4(&key, &PADDING), e.u.to_vec())
        } else {
            let mut value = rc4(&key, &md5(&[&PADDING, id]));
            for i in 1..20 {
                let turned: Vec<u8> = key.iter().map(|k| k ^ i).collect();
                value = rc4(&turned, &value);
            }
            value.extend_from_slice(&[0; 16]);
            value.truncate(16);
            (value, cut(e.u, 16).to_vec())
        };
        (value == want).then_some(key)
    };
    // the empty password as the owner's: it unlocks the user's
    let mut digest = md5(&[&PADDING]);
    if revision >= 3 {
        for _ in 0..50 {
            digest = md5(&[&digest]);
        }
    }
    let owner = cut(&digest, bytes);
    // only the password's first 32 bytes are read, which the same of `/O` alone make
    let mut password = cut(e.o, 32).to_vec();
    if revision <= 2 {
        password = rc4(owner, &password);
    } else {
        for i in (0..20).rev() {
            let turned: Vec<u8> = owner.iter().map(|k| k ^ i).collect();
            password = rc4(&turned, &password);
        }
    }
    user(&password).or_else(|| user(&[]))
}

impl Crypt {
    /// Of the trailer's `/Encrypt` and first `/ID`; `get` gives a value that is a reference
    pub fn open(
        dict: &Dict,
        id: &[u8],
        mut get: impl FnMut(&Obj, &mut Budget) -> Result<Obj, PdfError>,
        b: &mut Budget,
    ) -> Result<Crypt, PdfError> {
        let mut entry = |d: &Dict, k: &'static str, b: &mut Budget| match d.get(k) {
            Some(v) => get(v, b),
            None => Ok(Obj::Null),
        };
        let filter = entry(dict, "/Filter", b)?;
        if !filter.is("/Standard") || dict.contains_key("/SubFilter") {
            return Err(PdfError::Damaged);
        }
        let version = entry(dict, "/V", b)?.number().unwrap_or(0.0);
        // pypdf takes 4.0 for 4, and refuses 4.5
        let version = if version.fract() == 0.0 {
            version as i64
        } else {
            0
        };
        if !(1..=5).contains(&version) {
            return Err(PdfError::Damaged);
        }
        let (mut streams, mut strings) = (Method::Rc4, Method::Rc4);
        let mut stream_filter = None;
        if version >= 4 {
            let filters = match dict.get("/CF") {
                Some(v) => get(v, b)?,
                None => Obj::Null,
            };
            let filters = filters.dict().cloned().unwrap_or_default();
            let mut method =
                |name: Obj, b: &mut Budget| -> Result<(Method, Option<Dict>), PdfError> {
                    let identity = Name::from("/Identity");
                    let name = name.name().unwrap_or(&identity);
                    if name.is("/Identity") {
                        return Ok((Method::Identity, None));
                    }
                    let found = match filters.find(name, b)? {
                        Some(v) => get(v, b)?,
                        None => Obj::Null,
                    };
                    let found = found.dict().ok_or(PdfError::Damaged)?;
                    let how = match found.get("/CFM") {
                        Some(v) => get(v, b)?,
                        None => Obj::Null,
                    };
                    let how = if how.is("/Identity") {
                        Method::Identity
                    } else if how.is("/V2") {
                        Method::Rc4
                    } else if how.is("/AESV2") {
                        Method::Aes128
                    } else if how.is("/AESV3") {
                        Method::Aes256
                    } else {
                        return Err(PdfError::Damaged);
                    };
                    Ok((how, Some(found.as_ref().clone())))
                };
            let stm = dict.get("/StmF").cloned().unwrap_or_default();
            let str_ = dict.get("/StrF").cloned().unwrap_or_default();
            (streams, stream_filter) = method(stm, b)?;
            strings = method(str_, b)?.0;
        }
        let mut entry = |d: &Dict, k: &'static str, b: &mut Budget| match d.get(k) {
            Some(v) => get(v, b),
            None => Ok(Obj::Null),
        };
        let mut number = |d: &Dict, k: &'static str, b: &mut Budget| {
            entry(d, k, b).map(|v| v.number().map(|x| x as i64))
        };
        let revision = number(dict, "/R", b)?.ok_or(PdfError::Damaged)?;
        let permissions = number(dict, "/P", b)?.ok_or(PdfError::Damaged)?;
        let mut bits = number(dict, "/Length", b)?.unwrap_or(40);
        if version == 4
            && matches!(streams, Method::Aes128)
            && let Some(f) = &stream_filter
        {
            bits = number(f, "/Length", b)?.unwrap_or(16).saturating_mul(8);
        }
        let meta = !matches!(entry(dict, "/EncryptMetadata", b)?, Obj::Bool(false));
        let mut bytes = |k: &'static str, b: &mut Budget| -> Result<Vec<u8>, PdfError> {
            Ok(match entry(dict, k, b)? {
                Obj::Str(s) => s.bytes(b)?.to_vec(),
                _ => Vec::new(),
            })
        };
        let (o, u) = (bytes("/O", b)?, bytes("/U", b)?);
        let (oe, ue) = (bytes("/OE", b)?, bytes("/UE", b)?);
        // without them the file can't be read: no password is asked for
        if o.is_empty() || u.is_empty() {
            return Err(PdfError::Damaged);
        }
        let entries = Entries {
            o: &o,
            u: &u,
            oe: &oe,
            ue: &ue,
        };
        // the permissions as the 32 bits of the number, whatever its sign
        let permissions = permissions as u32;
        let key = if version >= 5 {
            key_v5(revision, &entries)
        } else {
            let length = usize::try_from(bits / 8).unwrap_or(0).min(16);
            if length == 0 {
                return Err(PdfError::Damaged);
            }
            key_v4(revision, length, &entries, permissions, id, meta)
        };
        Ok(Crypt {
            key: Zeroizing::new(key.ok_or(PdfError::Password)?),
            version,
            strings,
            streams,
        })
    }

    /// `data` of the object `id`, decrypted by `method`
    pub fn decrypt(&self, method: Method, id: Id, data: &[u8]) -> Result<Vec<u8>, PdfError> {
        let number = id.0.to_le_bytes();
        let generation = id.1.to_le_bytes();
        let n = if self.version == 1 { 5 } else { self.key.len() };
        let object_key = |salt: &[u8]| {
            let digest = md5(&[
                cut(&self.key, n),
                cut(&number, 3),
                cut(&generation, 2),
                salt,
            ]);
            cut(&digest, n + 5).to_vec()
        };
        let aes = |key: &[u8]| {
            let (iv, rest) = data.split_at_checked(16).unwrap_or((data, &[]));
            if rest.is_empty() {
                return Ok(Vec::new());
            }
            let mut whole = rest.to_vec();
            let short = 16 - rest.len() % 16;
            if short < 16 {
                whole.resize(rest.len() + short, u8::try_from(short).unwrap_or(0));
            }
            let mut plain = cbc(key, iv, &whole, false).ok_or(PdfError::Damaged)?;
            let pad = usize::from(plain.last().copied().unwrap_or(0));
            if (1..=16).contains(&pad) {
                plain.truncate(plain.len().saturating_sub(pad));
            }
            Ok(plain)
        };
        match method {
            Method::Identity => Ok(data.to_vec()),
            // version 5 keys are the file's own
            Method::Rc4 if self.version <= 4 => Ok(rc4(&object_key(&[]), data)),
            Method::Aes128 if self.version <= 4 => aes(&object_key(b"sAlT")),
            Method::Aes256 => aes(&self.key),
            Method::Rc4 | Method::Aes128 => Err(PdfError::Damaged),
        }
    }
}
