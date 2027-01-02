//! Signing in with a provider, the part that contacts nobody: its discovery document, the sign-ins started and not
//! yet back, what the browser is sent to, what the token endpoint is sent and answers, and the documents kept for a
//! while. As `server/oidc.py` does it, with its words. What is fetched comes in as values or through a closure; the
//! clock, in seconds, is the caller's.

use std::fmt;
use std::time::Duration;

use pycompat::json::Value;
use store::rows::UserId;
use zeroize::Zeroizing;

use crate::signin::token::{Claims, Jwk};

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
/// The page the provider sends the browser back to
pub const RETURN_PATH: &str = "/login.html";

/// A refusal, said plainly
pub struct ProviderError;

impl ProviderError {
    pub fn status(&self) -> u16 {
        0
    }

    pub fn counted(&self) -> bool {
        false
    }
}

impl fmt::Display for ProviderError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("")
    }
}

impl fmt::Debug for ProviderError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "ProviderError({})", self.status())
    }
}

/// The issuer as it is compared and as linked identities are kept by: without a slash at its end
pub fn issuer_key(issuer: &str) -> &str {
    let _ = issuer;
    ""
}

/// Where an issuer's discovery document is
pub fn discovery_url(issuer: &str) -> String {
    let _ = issuer;
    String::new()
}

/// The address the provider sends the browser back to, from the install's public address or the page's own
pub fn redirect_uri(origin: &str) -> String {
    let _ = origin;
    String::new()
}

/// The object a provider's document is, from the answer to asking for it; `what` names it
pub fn document(status: u16, body: &[u8], url: &str, what: &str) -> Result<Value, ProviderError> {
    let _ = (status, body, url, what);
    Err(ProviderError)
}

/// The provider couldn't be asked for a document; `why` is the way out's words
pub fn unreached(what: &str, why: &str) -> ProviderError {
    let _ = (what, why);
    ProviderError
}

/// The provider couldn't be asked to finish a sign-in
pub fn unfinished(why: &str) -> ProviderError {
    let _ = why;
    ProviderError
}

/// How many of a set's keys a token could be signed with; a set with none is an error
pub fn usable_keys(keys: &[Jwk]) -> Result<usize, ProviderError> {
    let _ = keys;
    Ok(0)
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

/// The provider a discovery document describes, for the issuer that was set up
pub fn discovered(conf: &Value, issuer: &str, allow_http: bool) -> Result<Provider, ProviderError> {
    let _ = (conf, issuer, allow_http);
    Err(ProviderError)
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
pub struct Pending;

impl fmt::Debug for Pending {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Pending")
    }
}

impl Pending {
    pub fn purpose(&self) -> Purpose {
        Purpose::Login
    }

    /// The issuer as it was set up when this started: identities are linked and looked for under it
    pub fn issuer(&self) -> &str {
        ""
    }

    pub fn client_id(&self) -> &str {
        ""
    }

    pub fn nonce(&self) -> &str {
        ""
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
        let _ = (error, configured, code);
        Err(ProviderError)
    }

    /// For a fresh check: the provider signed its person in after this was started, by whole seconds and with no
    /// allowance for its clock. Any other purpose passes.
    pub fn confirms(&self, claims: &Claims) -> Result<(), ProviderError> {
        let _ = claims;
        Ok(())
    }
}

/// The sign-ins started and not yet back, kept in memory: a restart means starting again.
///
/// A start by someone not signed in is never refused (behind a proxy, every visitor has one address): once the store
/// is full, the adding group's own oldest goes first, then the oldest of all. A link or a fresh check is its
/// account's: at most [`STARTS_MOST`] in [`STATE_TTL`], and [`PER_ACCOUNT`] waiting.
pub struct States;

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

impl States {
    /// One that keeps at most `most` sign-ins
    pub fn holding(most: usize) -> Self {
        let _ = most;
        States
    }

    /// A new sign-in: its state, nonce, browser token and the challenge of a verifier kept here
    pub fn issue(&self, begin: Begin<'_>, now: f64) -> Result<Issued, ProviderError> {
        let _ = (begin, now);
        Err(ProviderError)
    }

    /// The sign-in `state` names, which is used up by this whatever follows; `browser` is the cookie that came with
    /// it. Of two at once, one gets it.
    pub fn take(
        &self,
        state: &str,
        browser: Option<&str>,
        now: f64,
    ) -> Result<Pending, ProviderError> {
        let _ = (state, browser, now);
        Err(ProviderError)
    }

    /// Forgets every sign-in waiting and when each account started its own
    pub fn forget(&self) {}

    /// How many are waiting
    pub fn len(&self) -> usize {
        0
    }

    /// Whether none is waiting
    pub fn is_empty(&self) -> bool {
        self.len() == 0
    }
}

// ---- what is sent

/// Where the browser goes to sign in. `signed_out`: this browser had a session here or logged out here, so the
/// provider is asked to sign its person in rather than send back whoever it remembers.
pub fn start_address(
    provider: &Provider,
    begin: &Begin<'_>,
    scopes: &str,
    issued: &Issued,
    signed_out: bool,
) -> String {
    let _ = (provider, begin, scopes, issued, signed_out);
    String::new()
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
    let _ = (provider, pending, secret, code);
    TokenRequest {
        body: Zeroizing::default(),
        authorization: None,
    }
}

/// The ID token of the token endpoint's answer
pub fn exchange_answer(status: u16, body: &[u8]) -> Result<Zeroizing<String>, ProviderError> {
    let _ = (status, body);
    Err(ProviderError)
}

// ---- documents kept for a while

/// A provider's documents and keys, kept for a while. A discovery is asked by one at a time.
#[derive(Default)]
pub struct Documents;

impl fmt::Debug for Documents {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Documents")
    }
}

impl Documents {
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
        let _ = (issuer, force, wait, now, ask);
        Err(ProviderError)
    }

    /// The issuer's provider as last read, however long ago: its hosts are those the way out may reach
    pub fn last(&self, issuer: &str) -> Option<Provider> {
        let _ = issuer;
        None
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
        let _ = (uri, force, now, ask);
        Ok(Vec::new())
    }

    /// Forgets everything: the provider's settings changed
    pub fn clear(&self) {}
}
