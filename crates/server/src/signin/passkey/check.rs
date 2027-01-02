//! What is checked of a passkey made or used: the browser's answer as py_webauthn reads it, in its order and with its
//! words. Stricter where 0.4.2 let something odd through: see each refusal without words of its own.

use std::fmt;

use aws_lc_rs::digest::{SHA256, digest};
use pycompat::json::{self, Object, Options, Value, py_str, truthy};
use store::rows::UserId;
use vault::base::{decode_lenient, encode_url};
use vault::password::same;

use super::cbor::{self, Item};
use super::cose::{self, Unread};
use super::{Challenge, Problem, Purpose, TRANSPORTS, UNVERIFIED};

/// The longest field of an answer that is read: a request's body is no longer
const FIELD_MOST: usize = 65_536;
/// How deep the client's JSON may nest
const DEPTH_MOST: i64 = 100;
/// The longest id a passkey may have
const ID_MOST: usize = 1023;
/// How much of an asked id is looked up
const ASKED_MOST: usize = 1400;

const PRESENT: u8 = 0x01;
const VERIFIED: u8 = 0x04;
const ELIGIBLE: u8 = 0x08;
const BACKED_UP: u8 = 0x10;
const ATTESTED: u8 = 0x40;
const EXTENDED: u8 = 0x80;

/// A passkey just made
pub struct New {
    pub id: Vec<u8>,
    /// The public key as the authenticator wrote it
    pub cose: Vec<u8>,
    pub count: u32,
    /// Whether it checked who holds it
    pub verified: bool,
    /// How the browser says it is reached
    pub transports: Vec<&'static str>,
}

impl New {
    /// The id as it is stored
    pub fn credential(&self) -> String {
        url(&self.id)
    }
}

/// Its type alone
impl fmt::Debug for New {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("New")
    }
}

/// A stored passkey, as a use of it is checked against
#[derive(Clone, Copy)]
pub struct Key<'a> {
    pub cose: &'a [u8],
    pub count: i64,
    /// The account it belongs to
    pub user: UserId,
    /// That account's handle, if it has one
    pub handle: Option<&'a str>,
}

/// A passkey's use that passed
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Used {
    /// The count the passkey gave now
    pub count: i64,
    /// The stored count it was checked against
    pub seen: i64,
    /// Whether it checked who holds it
    pub verified: bool,
}

/// Why an answer is not taken
enum Why {
    /// With words of 0.4.2's
    Said(String),
    Unsaid,
}

impl From<Unread> for Why {
    fn from(unread: Unread) -> Why {
        match unread {
            Unread::Said(words) => Why::Said(words),
            Unread::Unsaid => Why::Unsaid,
        }
    }
}

fn said<T>(words: &str) -> Result<T, Why> {
    Err(Why::Said(words.to_owned()))
}

/// base64url without padding
fn url(bytes: &[u8]) -> String {
    encode_url(bytes).trim_end_matches('=').to_owned()
}

/// base64url as py_webauthn reads it: padding is not needed, and what is no character of it is passed over
pub(super) fn from_url(text: &str) -> Option<Vec<u8>> {
    if text.len() > FIELD_MOST || !text.is_ascii() {
        return None;
    }
    let mut standard: Vec<u8> = text
        .bytes()
        .map(|byte| match byte {
            b'-' => b'+',
            b'_' => b'/',
            other => other,
        })
        .collect();
    standard.extend_from_slice(b"===");
    decode_lenient(&standard)
}

fn hash(bytes: &[u8]) -> Vec<u8> {
    digest(&SHA256, bytes).as_ref().to_vec()
}

/// A field that must be text
fn string<'a>(object: &'a Object, name: &str, missing: &str) -> Result<&'a str, Why> {
    match object.get(name) {
        Some(Value::Str(text)) => Ok(text),
        _ => said(missing),
    }
}

/// How deep the brackets of a JSON text go, those in its strings left out, whether or not the rest is JSON
fn too_deep(text: &[u8]) -> bool {
    let (mut depth, mut quoted, mut escaped) = (0_i64, false, false);
    for &byte in text {
        if quoted {
            if escaped {
                escaped = false;
            } else if byte == b'\\' {
                escaped = true;
            } else if byte == b'"' {
                quoted = false;
            }
            continue;
        }
        match byte {
            b'"' => quoted = true,
            b'[' | b'{' => depth += 1,
            b']' | b'}' => depth -= 1,
            _ => {}
        }
        if depth > DEPTH_MOST {
            return true;
        }
    }
    false
}

/// Whether the client data is JSON nested past what is read: asked before anything else of it
fn nested(response: &Object) -> bool {
    let Some(Value::Str(raw)) = response.get("clientDataJSON") else {
        return false;
    };
    from_url(raw).is_some_and(|bytes| std::str::from_utf8(&bytes).is_ok() && too_deep(&bytes))
}

/// An answer's fields, decoded
struct Answer {
    client_data: Vec<u8>,
    /// The attestation object of a new passkey, or the authenticator's data of one used
    data: Vec<u8>,
    signature: Vec<u8>,
}

fn answer(credential: &Object, response: &Object, made: bool) -> Result<Answer, Why> {
    let id = string(credential, "id", "Credential missing required id")?;
    let raw_id = string(credential, "rawId", "Credential missing required rawId")?;
    let client_data = string(
        response,
        "clientDataJSON",
        "Credential response missing required clientDataJSON",
    )?;
    let (data, signature) = if made {
        let data = string(
            response,
            "attestationObject",
            "Credential response missing required attestationObject",
        )?;
        (data, "")
    } else {
        (
            string(
                response,
                "authenticatorData",
                "Credential response missing required authenticatorData",
            )?,
            string(
                response,
                "signature",
                "Credential response missing required signature",
            )?,
        )
    };
    if !matches!(credential.get("type"), Some(Value::Str(kind)) if kind == "public-key") {
        return said("Credential had unexpected type");
    }
    if !made {
        match response.get("userHandle") {
            None | Some(Value::Null) => {}
            Some(Value::Str(handle)) => {
                from_url(handle).ok_or(Why::Unsaid)?;
            }
            Some(_) => return said("Credential response had unexpected userHandle"),
        }
    }
    if let Some(Value::Str(attachment)) = credential.get("authenticatorAttachment")
        && attachment != "platform"
        && attachment != "cross-platform"
    {
        return said("Credential had unexpected authenticatorAttachment");
    }
    let decoded = || {
        Some((
            from_url(raw_id)?,
            from_url(client_data)?,
            from_url(data)?,
            from_url(signature)?,
        ))
    };
    let Some((raw_id, client_data, data, signature)) = decoded() else {
        return said(if made {
            "Could not parse registration credential from JSON data. See __cause__ for more info"
        } else {
            "Could not parse authentication credential from JSON data. See __cause__ for more info"
        });
    };
    if url(&raw_id) != id {
        return said("id and raw_id were not equivalent");
    }
    Ok(Answer {
        client_data,
        data,
        signature,
    })
}

/// The browser's own account of the ceremony, checked against the challenge
fn client_data(written: &[u8], challenge: &Challenge, kind: (&str, &str)) -> Result<(), Why> {
    let malformed =
        || Why::Said("clientDataJSON was malformed. See __cause__ for more info".into());
    let text = std::str::from_utf8(written).map_err(|_| malformed())?;
    let options = Options {
        max_depth: 100,
        keep_decimals: false,
    };
    let read = json::read(text.strip_prefix('\u{feff}').unwrap_or(text), &options)
        .map_err(|_| malformed())?;
    let Value::Object(data) = &read.value else {
        return Err(malformed());
    };
    let (Some(given_kind), Some(given), Some(origin)) =
        (data.get("type"), data.get("challenge"), data.get("origin"))
    else {
        return Err(malformed());
    };
    let decoded = from_url(&py_str(given)).ok_or_else(malformed)?;
    let binding = match data.get("tokenBinding") {
        Some(Value::Object(binding)) => Some(binding.get("status").ok_or_else(malformed)?),
        _ => None,
    };
    // words that show what was sent are kept back where a lone surrogate was sent, which no answer can hold
    let shown = |words: String| {
        if read.mended && words.contains(char::REPLACEMENT_CHARACTER) {
            Why::Unsaid
        } else {
            Why::Said(words)
        }
    };
    if !matches!(given_kind, Value::Str(given) if given == kind.0) {
        return Err(shown(format!(
            "Unexpected client data type \"{}\", expected \"ClientDataType.{}\"",
            py_str(given_kind),
            kind.1
        )));
    }
    if !matches!(given, Value::Str(_)) || !same(&decoded, &challenge.bytes) {
        return said("Client data challenge was not expected challenge");
    }
    let expected = &challenge.site.origin;
    if !matches!(origin, Value::Str(origin) if origin == expected) {
        return Err(shown(format!(
            "Unexpected client data origin \"{}\", expected \"{expected}\"",
            py_str(origin)
        )));
    }
    if let Some(status) = binding
        && !matches!(status, Value::Str(status) if status == "supported" || status == "present")
    {
        return Err(shown(format!(
            "Unexpected token_binding status of \"{}\", expected one of \"supported,present\"",
            py_str(status)
        )));
    }
    Ok(())
}

/// The new passkey an authenticator's data holds
struct Attested<'a> {
    id: &'a [u8],
    key: &'a [u8],
}

struct AuthData<'a> {
    rp_hash: &'a [u8],
    flags: u8,
    count: u32,
    attested: Option<Attested<'a>>,
}

/// The authenticator's data, every byte of it taken
fn auth_data(written: &[u8]) -> Option<AuthData<'_>> {
    let (rp_hash, rest) = written.split_at_checked(32)?;
    let (&flags, rest) = rest.split_first()?;
    let (count, mut rest) = rest.split_first_chunk::<4>()?;
    let mut attested = None;
    if flags & ATTESTED != 0 {
        let (_, after) = rest.split_at_checked(16)?;
        let (length, after) = after.split_first_chunk::<2>()?;
        let (id, after) = after.split_at_checked(usize::from(u16::from_be_bytes(*length)))?;
        let (_, taken) = cbor::first(after)?;
        let (key, after) = after.split_at_checked(taken)?;
        attested = Some(Attested { id, key });
        rest = after;
    }
    if flags & EXTENDED != 0 {
        let (extensions, taken) = cbor::first(rest)?;
        if !matches!(extensions, Item::Map(_)) {
            return None;
        }
        rest = rest.get(taken..)?;
    }
    rest.is_empty().then_some(AuthData {
        rp_hash,
        flags,
        count: u32::from_be_bytes(*count),
        attested,
    })
}

fn backup(flags: u8) -> Result<(), Why> {
    if flags & BACKED_UP != 0 && flags & ELIGIBLE == 0 {
        return said(
            "Single-device credential indicated that it was backed up, which should be impossible.",
        );
    }
    Ok(())
}

fn check_made(credential: &Object, response: &Object, challenge: &Challenge) -> Result<New, Why> {
    let answer = answer(credential, response, true)?;
    client_data(
        &answer.client_data,
        challenge,
        ("webauthn.create", "WEBAUTHN_CREATE"),
    )?;
    let malformed =
        || Why::Said("attestationObject was malformed. See __cause__ for more info".into());
    let object = cbor::whole_of_any_width(&answer.data).ok_or_else(malformed)?;
    let (Some(format), Some(Item::Bytes(written))) =
        (object.named("fmt"), object.named("authData"))
    else {
        return Err(malformed());
    };
    let data = auth_data(written).ok_or_else(malformed)?;
    if data.rp_hash != hash(challenge.site.rp_id.as_bytes()) {
        return said("Unexpected RP ID hash");
    }
    if data.flags & PRESENT == 0 {
        return said("User presence was required, but was not present during attestation");
    }
    if data.flags & VERIFIED == 0 {
        return said("User verification is required but user was not verified during attestation");
    }
    let Some(new) = &data.attested else {
        return said("Authenticator did not provide attested credential data");
    };
    if new.id.is_empty() {
        return said("Authenticator did not provide a credential ID");
    }
    if new.id.len() > ID_MOST {
        return Err(Why::Unsaid);
    }
    cose::read(new.key)?;
    // no attestation is asked for, so the statement beside this is read with the object and never judged
    if !matches!(format, Item::Text(_)) {
        return said("malformed attestation type");
    }
    backup(data.flags)?;
    let transports = match response.get("transports") {
        Some(Value::Array(list)) => list
            .iter()
            .filter_map(|one| match one {
                Value::Str(one) => TRANSPORTS.into_iter().find(|known| known == one),
                _ => None,
            })
            .collect(),
        _ => Vec::new(),
    };
    Ok(New {
        id: new.id.to_vec(),
        cose: new.key.to_vec(),
        count: data.count,
        verified: true,
        transports,
    })
}

/// Whether a browser's answer to [`super::options_to_make`] is a new passkey for the challenge it was asked with
pub fn made(credential: &Value, challenge: &Challenge) -> Result<New, Problem> {
    if challenge.purpose != Purpose::Make {
        return Err(Problem::too_long());
    }
    let refused = |words: Option<String>| {
        Problem::new(
            400,
            match words {
                Some(words) => format!("The passkey couldn't be checked ({words})."),
                None => "The passkey couldn't be checked.".to_owned(),
            },
        )
    };
    let Value::Object(credential) = credential else {
        return Err(refused(None));
    };
    let Some(Value::Object(response)) = credential.get("response") else {
        return Err(refused(None));
    };
    if nested(response) {
        return Err(refused(None));
    }
    check_made(credential, response, challenge).map_err(|why| {
        refused(match why {
            Why::Said(words) => Some(words),
            Why::Unsaid => None,
        })
    })
}

/// The id a browser's answer names, by which the passkey is looked up
pub fn asked_id(credential: &Value) -> Result<&str, Problem> {
    match credential {
        Value::Object(credential) => match credential.get("id") {
            Some(Value::Str(id)) if !id.is_empty() => {
                let end = id
                    .char_indices()
                    .nth(ASKED_MOST)
                    .map_or(id.len(), |(at, _)| at);
                Ok(id.get(..end).unwrap_or(id))
            }
            _ => Err(Problem::stale()),
        },
        _ => Err(Problem::stale()),
    }
}

fn check_used(
    credential: &Object,
    response: &Object,
    challenge: &Challenge,
    key: &Key<'_>,
) -> Result<Used, Why> {
    let answer = answer(credential, response, false)?;
    client_data(
        &answer.client_data,
        challenge,
        ("webauthn.get", "WEBAUTHN_GET"),
    )?;
    let Some(data) = auth_data(&answer.data) else {
        return said("authenticatorData was malformed. See __cause__ for more info");
    };
    if data.rp_hash != hash(challenge.site.rp_id.as_bytes()) {
        return said("Unexpected RP ID hash");
    }
    if data.flags & PRESENT == 0 {
        return said("User was not present during authentication");
    }
    let verified = data.flags & VERIFIED != 0;
    if challenge.verify && !verified {
        return said(UNVERIFIED);
    }
    let count = i64::from(data.count);
    if (count > 0 || key.count > 0) && count <= key.count {
        return said(&format!(
            "Response sign count of {count} was not greater than current count of {}",
            key.count
        ));
    }
    // the algorithm is the stored key's, never the answer's
    let public = cose::read(key.cose)?;
    let signed = [answer.data.as_slice(), &hash(&answer.client_data)].concat();
    if !public.signed(&signed, &answer.signature) {
        return said("Could not verify authentication signature");
    }
    backup(data.flags)?;
    Ok(Used {
        count,
        seen: key.count,
        verified,
    })
}

/// Whether a browser's answer to [`super::options_to_use`] is this stored passkey's, for the challenge it was asked
/// with. The count it gives and the one it was checked against are for the store to hold to each other as it writes
pub fn used(credential: &Value, challenge: &Challenge, key: &Key<'_>) -> Result<Used, Problem> {
    if challenge.purpose == Purpose::Make {
        return Err(Problem::too_long());
    }
    if challenge.user.is_some_and(|user| user != key.user) {
        return Err(Problem::stale());
    }
    let Value::Object(credential) = credential else {
        return Err(Problem::stale());
    };
    let Some(Value::Object(response)) = credential.get("response") else {
        return Err(Problem::stale());
    };
    if let Some(handle) = response.get("userHandle")
        && truthy(handle)
        && !matches!(handle, Value::Str(handle) if Some(handle.as_str()) == key.handle)
    {
        return Err(Problem::stale());
    }
    if nested(response) {
        return Err(Problem::new(401, "The passkey didn't check out."));
    }
    check_used(credential, response, challenge, key).map_err(|why| {
        Problem::new(
            401,
            match why {
                Why::Said(words) if words == UNVERIFIED => words,
                Why::Said(words) => format!("The passkey didn't check out ({words})."),
                Why::Unsaid => "The passkey didn't check out.".to_owned(),
            },
        )
    })
}
