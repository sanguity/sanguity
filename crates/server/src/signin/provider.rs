//! Signing in with a provider, the part that contacts nobody: its discovery document, the sign-ins started and not
//! yet back, what the browser is sent to, what the token endpoint is sent and answers, and the documents kept for a
//! while. As `server/oidc.py` does it, with its words. What is fetched comes in as values or through a closure; the
//! clock, in seconds, is the caller's.

use std::collections::HashMap;
use std::fmt;
use std::net::Ipv6Addr;
use std::sync::{Condvar, Mutex, PoisonError};
use std::time::Duration;

use pycompat::json::{self, Object, Options, Value};
use pycompat::text::{first, strip};
use sha2::{Digest, Sha256};
use store::rows::UserId;
use subtle::ConstantTimeEq;
use zeroize::Zeroizing;

use crate::signin::token::{Claims, Jwk, b64_write};

/// Seconds from starting a sign-in to coming back
pub const STATE_TTL: f64 = 600.0;
/// Seconds the discovery document and the keys are kept
pub const CACHE_SECONDS: f64 = 600.0;
/// An unknown key id asks for the keys again, at most this often, in seconds
pub const REFETCH_SECONDS: f64 = 30.0;
/// Seconds a discovery that failed is answered from memory
pub const FAILED_SECONDS: f64 = 30.0;
/// The largest answer of a provider that is read
pub const MOST_ANSWER: usize = 1 << 20;
/// The most sign-ins kept as started
pub const MOST_PENDING: usize = 10_000;
/// The most links and fresh checks one account has waiting
pub const PER_ACCOUNT: usize = 20;
/// The most links and fresh checks one account starts in [`STATE_TTL`]
pub const STARTS_MOST: usize = 30;
/// Seconds between sweeps of the accounts' start times
const SWEEP: f64 = 60.0;
/// The longest state looked for, and the longest code sent on
const MOST_STATE: usize = 200;
const MOST_CODE: usize = 2000;
/// The longest address taken from a discovery document
const MOST_ADDRESS: usize = 2000;
/// The page the provider sends the browser back to
pub const RETURN_PATH: &str = "/login.html";

/// A refusal, said plainly
pub struct ProviderError {
    words: String,
    status: u16,
    counted: bool,
}

impl ProviderError {
    fn new(status: u16, words: impl Into<String>) -> Self {
        ProviderError {
            words: words.into(),
            status,
            counted: true,
        }
    }

    /// A return refused before its code reached the provider, which the sign-in throttle doesn't count
    fn early(status: u16, words: impl Into<String>) -> Self {
        ProviderError {
            counted: false,
            ..Self::new(status, words)
        }
    }

    pub fn status(&self) -> u16 {
        self.status
    }

    pub fn counted(&self) -> bool {
        self.counted
    }

    fn again(&self) -> Self {
        ProviderError {
            words: self.words.clone(),
            status: self.status,
            counted: self.counted,
        }
    }
}

impl fmt::Display for ProviderError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.words)
    }
}

impl fmt::Debug for ProviderError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "ProviderError({})", self.status)
    }
}

/// The issuer as it is compared and as linked identities are kept by: without a slash at its end
pub fn issuer_key(issuer: &str) -> &str {
    issuer.trim_end_matches('/')
}

/// Where an issuer's discovery document is
pub fn discovery_url(issuer: &str) -> String {
    format!("{}/.well-known/openid-configuration", issuer_key(issuer))
}

/// The address the provider sends the browser back to, from the install's public address or the page's own
pub fn redirect_uri(origin: &str) -> String {
    format!("{}{RETURN_PATH}", origin.trim_end_matches('/'))
}

/// Why an answer gave no value
enum Unread {
    /// A name is there twice
    Twice,
    Other,
}

/// A provider's answer as Python's `Response.json` reads it (UTF-8 with or without its mark, nothing at all as
/// `null`), with no name twice
fn answer_json(body: &[u8]) -> Result<Value, Unread> {
    if body.len() > MOST_ANSWER {
        return Err(Unread::Other);
    }
    let text = std::str::from_utf8(body).map_err(|_| Unread::Other)?;
    let text = text.strip_prefix('\u{feff}').unwrap_or(text);
    let options = Options {
        max_depth: 100,
        keep_decimals: false,
    };
    let text = if text.is_empty() { "null" } else { text };
    let read = json::read(text, &options).map_err(|_| Unread::Other)?;
    if read.repeated {
        return Err(Unread::Twice);
    }
    Ok(read.value)
}

/// The object a provider's document is, from the answer to asking for it; `what` names it
pub fn document(status: u16, body: &[u8], url: &str, what: &str) -> Result<Value, ProviderError> {
    let words = match answer_json(body) {
        Ok(value @ Value::Object(_)) if status == 200 => return Ok(value),
        Err(Unread::Twice) if status == 200 => {
            format!("The sign-in provider's {what} names the same thing twice ({url}).")
        }
        _ => format!("The sign-in provider's {what} wasn't there ({url} answered {status})."),
    };
    Err(ProviderError::new(502, words))
}

/// The provider couldn't be asked for a document; `why` is the way out's words
pub fn unreached(what: &str, why: &str) -> ProviderError {
    ProviderError::new(
        502,
        format!("The sign-in provider couldn't be reached for its {what}: {why}"),
    )
}

/// The provider couldn't be asked to finish a sign-in
pub fn unfinished(why: &str) -> ProviderError {
    ProviderError::new(
        502,
        format!("The sign-in provider couldn't be reached to finish the sign-in: {why}"),
    )
}

/// How many of a set's keys a token could be signed with; a set with none is an error
pub fn usable_keys(keys: &[Jwk]) -> Result<usize, ProviderError> {
    match keys.iter().filter(|key| key.usable()).count() {
        0 => Err(ProviderError::new(
            502,
            "The provider's JWKS has no RS256 or ES256 signing key Sanguity can use.",
        )),
        usable => Ok(usable),
    }
}

/// A provider as its discovery document says it is set up
#[derive(Clone)]
pub struct Provider {
    /// The issuer as the document writes it: a token's `iss` is this
    pub issuer: String,
    pub authorization_endpoint: String,
    pub token_endpoint: String,
    pub jwks_uri: String,
    /// The client secret goes in the request's body, as the provider takes it no other way
    pub secret_in_body: bool,
}

impl fmt::Debug for Provider {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Provider")
    }
}

/// An address of a discovery document: `https://` (`http://` where a test allows it), a host and maybe a port, then
/// a path and a query. Printable ASCII alone, with no name or password, no `#` and no backslash.
fn address(said: Option<&Value>, allow_http: bool) -> Option<String> {
    let Some(Value::Str(said)) = said else {
        return None;
    };
    if said.chars().count() > MOST_ADDRESS {
        return None;
    }
    let url = strip(said);
    let plain = url
        .bytes()
        .all(|b| b.is_ascii_graphic() && !matches!(b, b'\\' | b'#'));
    let (scheme, rest) = url.split_once("://")?;
    let https = scheme.eq_ignore_ascii_case("https");
    if !plain || !(https || allow_http && scheme.eq_ignore_ascii_case("http")) {
        return None;
    }
    let place = rest.split(['/', '?']).next().unwrap_or_default();
    let (host, port) = match place.strip_prefix('[') {
        Some(inside) => {
            let (host, after) = inside.split_once(']')?;
            host.parse::<Ipv6Addr>().ok()?;
            match after {
                "" => (host, ""),
                _ => (host, after.strip_prefix(':')?),
            }
        }
        None => {
            let (host, port) = place.split_once(':').unwrap_or((place, ""));
            let named = host
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'.' | b'-' | b'_'));
            (named.then_some(host)?, port)
        }
    };
    let port =
        port.is_empty() || port.bytes().all(|b| b.is_ascii_digit()) && port.parse::<u16>().is_ok();
    (!host.is_empty() && port).then(|| url.to_owned())
}

/// The names a document lists under `name`, where it lists any
fn listed<'a>(conf: &'a Object, name: &str) -> Option<impl Iterator<Item = &'a str>> {
    match conf.get(name) {
        Some(Value::Array(all)) => Some(all.iter().filter_map(|one| match one {
            Value::Str(one) => Some(one.as_str()),
            _ => None,
        })),
        _ => None,
    }
}

/// The provider a discovery document describes, for the issuer that was set up
pub fn discovered(conf: &Value, issuer: &str, allow_http: bool) -> Result<Provider, ProviderError> {
    let no = |words: &str| ProviderError::new(502, words);
    let empty = Object::new();
    let conf = match conf {
        Value::Object(conf) => conf,
        _ => &empty,
    };
    let said = match conf.get("issuer") {
        Some(Value::Str(said)) if issuer_key(said) == issuer_key(issuer) => said,
        other => {
            let said = other.map_or_else(|| "None".to_owned(), json::py_str);
            return Err(ProviderError::new(
                502,
                format!(
                    "The provider's discovery document names its issuer as {}, not {issuer}. Copy the issuer \
                     exactly as the provider shows it.",
                    first(&said, 200)
                ),
            ));
        }
    };
    let endpoint = |name: &str| {
        address(conf.get(name), allow_http).ok_or_else(|| {
            no(&format!(
                "The provider's discovery document has no https:// {}.",
                name.replace('_', " ")
            ))
        })
    };
    let authorization_endpoint = endpoint("authorization_endpoint")?;
    let token_endpoint = endpoint("token_endpoint")?;
    let jwks_uri = endpoint("jwks_uri")?;
    if listed(conf, "response_types_supported").is_some_and(|mut all| !all.any(|t| t == "code")) {
        return Err(no(
            "The provider doesn't offer the authorization code flow, which Sanguity uses.",
        ));
    }
    if listed(conf, "code_challenge_methods_supported")
        .is_some_and(|mut all| !all.any(|m| m == "S256"))
    {
        return Err(no(
            "The provider doesn't offer PKCE with S256, which Sanguity requires.",
        ));
    }
    if listed(conf, "id_token_signing_alg_values_supported")
        .is_some_and(|mut all| !all.any(|alg| alg == "RS256" || alg == "ES256"))
    {
        return Err(no(
            "The provider doesn't sign ID tokens with RS256 or ES256, the ones Sanguity accepts.",
        ));
    }
    let methods = || listed(conf, "token_endpoint_auth_methods_supported");
    let secret_in_body = methods().is_some_and(|mut all| !all.any(|m| m == "client_secret_basic"))
        && methods().is_some_and(|mut all| all.any(|m| m == "client_secret_post"));
    Ok(Provider {
        issuer: said.clone(),
        authorization_endpoint,
        token_endpoint,
        jwks_uri,
        secret_in_body,
    })
}

// ---- sign-ins started and not yet back

/// What a sign-in was started for
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Purpose {
    /// Signing in: nobody is signed in yet
    Login,
    /// Linking an identity to the account of this session
    Link { user: UserId, session: i64 },
    /// The fresh check of this session, signed in again at the provider
    Reauth { user: UserId, session: i64 },
}

/// What a sign-in is started with
#[derive(Clone, Copy)]
pub struct Begin<'a> {
    pub purpose: Purpose,
    /// The issuer as set up
    pub issuer: &'a str,
    pub client_id: &'a str,
    pub redirect: &'a str,
    /// Where an unsigned start is counted from: the client address's group
    pub from: &'a str,
}

/// What a start gives the browser: none of it is kept but as a hash, or in [`Pending`]
pub struct Issued {
    pub state: Zeroizing<String>,
    pub nonce: Zeroizing<String>,
    /// The S256 of the verifier, which stays here
    pub challenge: String,
    /// The value of the cookie only this browser sends back
    pub browser: Zeroizing<String>,
}

impl fmt::Debug for Issued {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Issued")
    }
}

/// A sign-in that was started, taken as it comes back
pub struct Pending {
    purpose: Purpose,
    issuer: String,
    client_id: String,
    redirect: String,
    nonce: Zeroizing<String>,
    verifier: Zeroizing<String>,
    started: f64,
}

impl fmt::Debug for Pending {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Pending")
    }
}

impl Pending {
    pub fn purpose(&self) -> Purpose {
        self.purpose
    }

    /// The issuer as it was set up when this started: identities are linked and looked for under it
    pub fn issuer(&self) -> &str {
        &self.issuer
    }

    pub fn client_id(&self) -> &str {
        &self.client_id
    }

    pub fn nonce(&self) -> &str {
        &self.nonce
    }

    /// The code the browser came back with, once what else it brought is looked at. `error` is the provider's;
    /// `configured` the issuer and client id set up now. A field the request couldn't hold as text is given as
    /// U+FFFD: it is neither repeated nor sent on.
    pub fn came_back<'c>(
        &self,
        error: Option<&str>,
        configured: Option<(&str, &str)>,
        code: Option<&'c str>,
    ) -> Result<&'c str, ProviderError> {
        let whole = |text: &str| !text.contains('\u{fffd}');
        if let Some(error) = error.filter(|error| !error.is_empty()) {
            let shown = if whole(error) && error != "access_denied" {
                first(error, 60)
            } else {
                ""
            };
            let shown = match shown {
                "" => String::new(),
                shown => format!(" ({shown})"),
            };
            return Err(ProviderError::early(
                401,
                format!("The sign-in provider didn't sign you in{shown}. Nothing changed here."),
            ));
        }
        if configured != Some((self.issuer.as_str(), self.client_id.as_str())) {
            return Err(ProviderError::early(
                409,
                "The sign-in provider was changed meanwhile. Start again.",
            ));
        }
        code.filter(|code| !code.is_empty() && code.chars().count() <= MOST_CODE && whole(code))
            .ok_or_else(|| {
                ProviderError::early(401, "The sign-in provider sent no code back. Start again.")
            })
    }

    /// For a fresh check: the provider signed its person in after this was started, by whole seconds and with no
    /// allowance for its clock. Any other purpose passes.
    pub fn confirms(&self, claims: &Claims) -> Result<(), ProviderError> {
        let again = matches!(self.purpose, Purpose::Reauth { .. });
        // a time is never negative, so 0 is before every start
        if again && claims.signed_in_at().unwrap_or(0) < self.started as i64 {
            return Err(ProviderError::new(
                401,
                "The sign-in provider didn't ask you to sign in again, so it can't confirm it's you now. Try again, \
                 or use a code or a passkey.",
            ));
        }
        Ok(())
    }
}

struct Waiting {
    state: [u8; 32],
    browser: [u8; 32],
    expires: f64,
    group: String,
    pending: Pending,
}

#[derive(Default)]
struct Started {
    /// Oldest first
    waiting: Vec<Waiting>,
    /// When each account started its links and fresh checks
    accounts: HashMap<i64, Vec<f64>>,
    swept: f64,
}

/// The sign-ins started and not yet back, kept in memory: a restart means starting again.
///
/// A start by someone not signed in is never refused (behind a proxy, every visitor has one address): once the store
/// is full, the adding group's own oldest goes first, then the oldest of all. A link or a fresh check is its
/// account's: at most [`STARTS_MOST`] in [`STATE_TTL`], and [`PER_ACCOUNT`] waiting.
pub struct States {
    most: usize,
    started: Mutex<Started>,
}

impl Default for States {
    fn default() -> Self {
        Self::holding(MOST_PENDING)
    }
}

impl fmt::Debug for States {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("States")
    }
}

fn hash(text: &str) -> [u8; 32] {
    Sha256::digest(text.as_bytes()).into()
}

/// `N` random bytes in base64url, as Python's `secrets.token_urlsafe(N)` writes them
fn random<const N: usize>() -> Result<Zeroizing<String>, ProviderError> {
    let mut bytes = Zeroizing::new([0_u8; N]);
    getrandom::fill(bytes.as_mut_slice())
        .map_err(|_| ProviderError::new(503, "This server couldn't make a random number."))?;
    let mut text = Zeroizing::new(String::with_capacity(N.div_ceil(3) * 4));
    b64_write(bytes.as_slice(), false, &mut text);
    Ok(text)
}

impl Started {
    fn count(&mut self, account: i64, most: usize, now: f64) -> Result<(), ProviderError> {
        if now - self.swept >= SWEEP || self.accounts.len() > most {
            self.swept = now;
            self.accounts
                .retain(|_, times| times.last().is_some_and(|&t| t > now - STATE_TTL));
            if self.accounts.len() > most {
                let mut last: Vec<(f64, i64)> = self
                    .accounts
                    .iter()
                    .filter_map(|(&account, times)| Some((*times.last()?, account)))
                    .collect();
                last.sort_by(|a, b| b.0.total_cmp(&a.0));
                for (_, idle) in last.iter().skip(most) {
                    self.accounts.remove(idle);
                }
            }
        }
        let times = self.accounts.entry(account).or_default();
        times.retain(|&t| t > now - STATE_TTL);
        if times.len() >= STARTS_MOST {
            return Err(ProviderError::new(
                429,
                "Too many were started from your account. Try again in a few minutes.",
            ));
        }
        times.push(now);
        Ok(())
    }
}

impl States {
    /// One that keeps at most `most` sign-ins
    pub fn holding(most: usize) -> Self {
        States {
            most,
            started: Mutex::default(),
        }
    }

    /// A new sign-in: its state, nonce, browser token and the challenge of a verifier kept here
    pub fn issue(&self, begin: Begin<'_>, now: f64) -> Result<Issued, ProviderError> {
        let (state, nonce, browser) = (random::<32>()?, random::<32>()?, random::<32>()?);
        let verifier = random::<64>()?;
        let mut challenge = String::new();
        b64_write(&hash(&verifier), false, &mut challenge);
        let account = match begin.purpose {
            Purpose::Login => None,
            Purpose::Link { user, .. } | Purpose::Reauth { user, .. } => Some(user.0),
        };
        let group = account.map_or_else(|| begin.from.to_owned(), |id| format!("account {id}"));
        let waiting = Waiting {
            state: hash(&state),
            browser: hash(&browser),
            expires: now + STATE_TTL,
            group,
            pending: Pending {
                purpose: begin.purpose,
                issuer: begin.issuer.to_owned(),
                client_id: begin.client_id.to_owned(),
                redirect: begin.redirect.to_owned(),
                nonce: nonce.clone(),
                verifier,
                started: now,
            },
        };
        let mut started = self.started.lock().unwrap_or_else(PoisonError::into_inner);
        if let Some(account) = account {
            started.count(account, self.most, now)?;
        }
        let all = &mut started.waiting;
        all.retain(|one| one.expires > now);
        let mine = |one: &Waiting| one.group == waiting.group;
        if account.is_some() {
            let over = (all.iter().filter(|one| mine(one)).count() + 1).saturating_sub(PER_ACCOUNT);
            let mut dropped = 0;
            all.retain(|one| {
                let go = dropped < over && mine(one);
                dropped += usize::from(go);
                !go
            });
        }
        while all.len() >= self.most.max(1) {
            let oldest = all.iter().position(mine).unwrap_or(0);
            all.remove(oldest);
        }
        all.push(waiting);
        Ok(Issued {
            state,
            nonce,
            challenge,
            browser,
        })
    }

    /// The sign-in `state` names, which is used up by this whatever follows; `browser` is the cookie that came with
    /// it. Of two at once, one gets it.
    pub fn take(
        &self,
        state: &str,
        browser: Option<&str>,
        now: f64,
    ) -> Result<Pending, ProviderError> {
        let found = (!state.is_empty() && state.chars().count() <= MOST_STATE).then(|| hash(state));
        let found = found.and_then(|state| {
            let mut started = self.started.lock().unwrap_or_else(PoisonError::into_inner);
            let at = started.waiting.iter().position(|one| one.state == state)?;
            Some(started.waiting.remove(at))
        });
        let Some(found) = found.filter(|found| found.expires > now) else {
            return Err(ProviderError::early(
                401,
                "That sign-in took too long, or was used already. Start it again.",
            ));
        };
        if !browser.is_some_and(|browser| bool::from(hash(browser).ct_eq(&found.browser))) {
            return Err(ProviderError::early(
                401,
                "That sign-in was started in another browser, or this one's cookies were cleared. Start it again here.",
            ));
        }
        Ok(found.pending)
    }

    /// Forgets every sign-in waiting and when each account started its own
    pub fn forget(&self) {
        let mut started = self.started.lock().unwrap_or_else(PoisonError::into_inner);
        *started = Started::default();
    }

    /// How many are waiting
    pub fn len(&self) -> usize {
        let started = self.started.lock().unwrap_or_else(PoisonError::into_inner);
        started.waiting.len()
    }

    /// Whether none is waiting
    pub fn is_empty(&self) -> bool {
        self.len() == 0
    }
}

// ---- what is sent

/// `text` added to `out` as Python's `quote_plus` writes it
fn quote_plus(text: &str, out: &mut String) {
    for b in text.bytes() {
        match b {
            b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'_' | b'.' | b'-' | b'~' => {
                out.push(char::from(b));
            }
            b' ' => out.push('+'),
            _ => {
                out.push('%');
                for half in [b >> 4, b & 15] {
                    let digit = char::from_digit(u32::from(half), 16).unwrap_or('0');
                    out.push(digit.to_ascii_uppercase());
                }
            }
        }
    }
}

/// `pairs` as `urlencode` writes them, in a text made large enough once, so that no copy of it is left behind
fn form(pairs: &[(&str, &str)]) -> String {
    let most = pairs.iter().map(|(k, v)| k.len() + v.len() * 3 + 2).sum();
    let mut out = String::with_capacity(most);
    for (name, value) in pairs {
        if !out.is_empty() {
            out.push('&');
        }
        out.push_str(name);
        out.push('=');
        quote_plus(value, &mut out);
    }
    out
}

/// Where the browser goes to sign in. `signed_out`: this browser had a session here or logged out here, so the
/// provider is asked to sign its person in rather than send back whoever it remembers.
pub fn start_address(
    provider: &Provider,
    begin: &Begin<'_>,
    scopes: &str,
    issued: &Issued,
    signed_out: bool,
) -> String {
    let mut q = vec![
        ("response_type", "code"),
        ("client_id", begin.client_id),
        ("redirect_uri", begin.redirect),
        ("scope", scopes),
        ("state", &issued.state),
        ("nonce", &issued.nonce),
        ("code_challenge", &issued.challenge),
        ("code_challenge_method", "S256"),
    ];
    if begin.purpose != Purpose::Login || signed_out {
        q.push(("prompt", "login"));
    }
    if matches!(begin.purpose, Purpose::Reauth { .. }) {
        q.push(("max_age", "0"));
    }
    let endpoint = &provider.authorization_endpoint;
    let join = if endpoint.contains('?') { '&' } else { '?' };
    format!("{endpoint}{join}{}", form(&q))
}

/// The request to the token endpoint: a POST of `body`, `application/x-www-form-urlencoded`, asking for JSON
pub struct TokenRequest {
    pub body: Zeroizing<String>,
    /// The `Authorization` header, where the client secret goes there
    pub authorization: Option<Zeroizing<String>>,
}

impl fmt::Debug for TokenRequest {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("TokenRequest")
    }
}

/// What is sent to change `code` for a token; `secret` is the client's, or `""` where it has none
pub fn exchange_body(
    provider: &Provider,
    pending: &Pending,
    secret: &str,
    code: &str,
) -> TokenRequest {
    let mut fields = vec![
        ("grant_type", "authorization_code"),
        ("code", code),
        ("redirect_uri", pending.redirect.as_str()),
        ("code_verifier", pending.verifier.as_str()),
    ];
    let mut authorization = None;
    if !secret.is_empty() && !provider.secret_in_body {
        // client_secret_basic (RFC 6749, 2.3.1), each part form-encoded first
        let mut pair = Zeroizing::new(String::with_capacity(
            (pending.client_id.len() + secret.len()) * 3 + 1,
        ));
        quote_plus(&pending.client_id, &mut pair);
        pair.push(':');
        quote_plus(secret, &mut pair);
        let mut header = Zeroizing::new(String::with_capacity(pair.len().div_ceil(3) * 4 + 6));
        header.push_str("Basic ");
        b64_write(pair.as_bytes(), true, &mut header);
        authorization = Some(header);
    } else {
        fields.push(("client_id", &pending.client_id));
        if !secret.is_empty() {
            fields.push(("client_secret", secret));
        }
    }
    TokenRequest {
        body: Zeroizing::new(form(&fields)),
        authorization,
    }
}

/// The ID token of the token endpoint's answer
pub fn exchange_answer(status: u16, body: &[u8]) -> Result<Zeroizing<String>, ProviderError> {
    let mut data = match answer_json(body) {
        Ok(Value::Object(data)) => data,
        Err(Unread::Twice) if status == 200 => {
            return Err(ProviderError::new(
                401,
                "The sign-in provider didn't finish the sign-in: its answer names the same thing twice. Start again.",
            ));
        }
        _ => Object::new(),
    };
    if status == 200
        && let Some(Value::Str(token)) = data.remove("id_token")
    {
        return Ok(Zeroizing::new(token));
    }
    let error = data.get("error").filter(|error| json::truthy(error));
    let error = error.map_or_else(String::new, json::py_str);
    let mut error = first(&error, 60);
    if error.contains('\u{fffd}') {
        error = "";
    }
    if error == "invalid_client" || status == 401 {
        return Err(ProviderError::new(
            502,
            "The sign-in provider refused Sanguity's client ID or secret. Check Settings → Install → Accounts and \
             sign-in → Sign-in provider.",
        ));
    }
    let why = match error {
        "" => format!(" (it answered {status})"),
        error => format!(" ({error})"),
    };
    Err(ProviderError::new(
        401,
        format!("The sign-in provider didn't finish the sign-in{why}. Start again."),
    ))
}

// ---- documents kept for a while

#[derive(Default)]
struct Kept {
    /// Each issuer's discovery document, and when it was read
    providers: HashMap<String, (f64, Provider)>,
    failed: HashMap<String, (f64, ProviderError)>,
    /// Each set of keys by its address, and when it was read
    keys: HashMap<String, (f64, Vec<Jwk>)>,
}

/// A provider's documents and keys, kept for a while. A discovery is asked by one at a time.
#[derive(Default)]
pub struct Documents {
    kept: Mutex<Kept>,
    asking: Mutex<bool>,
    asked: Condvar,
}

impl fmt::Debug for Documents {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Documents")
    }
}

/// The turn to ask, given back when dropped
struct Turn<'a>(&'a Documents);

impl Drop for Turn<'_> {
    fn drop(&mut self) {
        *self.0.asking.lock().unwrap_or_else(PoisonError::into_inner) = false;
        self.0.asked.notify_all();
    }
}

impl Documents {
    fn kept(&self) -> std::sync::MutexGuard<'_, Kept> {
        self.kept.lock().unwrap_or_else(PoisonError::into_inner)
    }

    /// The document read within [`CACHE_SECONDS`], or the failure of within [`FAILED_SECONDS`]
    fn known(&self, issuer: &str, now: f64) -> Option<Result<Provider, ProviderError>> {
        let kept = self.kept();
        if let Some((at, provider)) = kept.providers.get(issuer)
            && now - at < CACHE_SECONDS
        {
            return Some(Ok(provider.clone()));
        }
        let (at, error) = kept.failed.get(issuer)?;
        (now - at < FAILED_SECONDS).then(|| Err(error.again()))
    }

    /// The issuer's provider: as kept, or asked with `ask`. One already being asked is waited for, at most `wait`,
    /// and not asked again; a failure is said again for a while without asking. `force` (Test connection) asks.
    pub fn discovery(
        &self,
        issuer: &str,
        force: bool,
        wait: Duration,
        now: &dyn Fn() -> f64,
        ask: &mut dyn FnMut() -> Result<Provider, ProviderError>,
    ) -> Result<Provider, ProviderError> {
        if !force && let Some(said) = self.known(issuer, now()) {
            return said;
        }
        let asking = self.asking.lock().unwrap_or_else(PoisonError::into_inner);
        let (mut asking, late) = self
            .asked
            .wait_timeout_while(asking, wait, |asking| *asking)
            .unwrap_or_else(PoisonError::into_inner);
        if late.timed_out() && *asking {
            return Err(unreached("discovery document", "it didn't answer in time."));
        }
        *asking = true;
        drop(asking);
        let _turn = Turn(self);
        // what the wait waited for said
        if !force && let Some(said) = self.known(issuer, now()) {
            return said;
        }
        let said = ask();
        let at = now();
        let mut kept = self.kept();
        match &said {
            Ok(provider) => {
                kept.providers
                    .insert(issuer.to_owned(), (at, provider.clone()));
                kept.failed.remove(issuer);
            }
            Err(error) => {
                kept.failed.insert(issuer.to_owned(), (at, error.again()));
            }
        }
        said
    }

    /// The issuer's provider as last read, however long ago: its hosts are those the way out may reach
    pub fn last(&self, issuer: &str) -> Option<Provider> {
        self.kept()
            .providers
            .get(issuer)
            .map(|(_, provider)| provider.clone())
    }

    /// The keys at `uri`: as kept, or asked with `ask`. `force` (an unknown key id) asks again, but not within
    /// [`REFETCH_SECONDS`] of the last time.
    pub fn keys<E>(
        &self,
        uri: &str,
        force: bool,
        now: &dyn Fn() -> f64,
        ask: &mut dyn FnMut() -> Result<Vec<Jwk>, E>,
    ) -> Result<Vec<Jwk>, E> {
        if let Some((at, keys)) = self.kept().keys.get(uri) {
            let age = now() - at;
            if age < CACHE_SECONDS && (!force || age < REFETCH_SECONDS) {
                return Ok(keys.clone());
            }
        }
        let keys = ask()?;
        let at = now();
        self.kept().keys.insert(uri.to_owned(), (at, keys.clone()));
        Ok(keys)
    }

    /// Forgets everything: the provider's settings changed
    pub fn clear(&self) {
        let mut kept = self.kept();
        kept.providers.clear();
        kept.failed.clear();
        kept.keys.clear();
    }
}
