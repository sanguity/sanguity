//! Signing in with a provider, without contacting one: its discovery document, the sign-ins started and not yet
//! back, what is sent and read, and the documents kept. As `tests/test_oidc.py` has it.

// a server runs on Linux alone
#![cfg(target_os = "linux")]

use std::cell::Cell;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Barrier, mpsc};
use std::thread;
use std::time::Duration;

use pycompat::json::{self, Options, Value};
use server::signin::provider::{
    Begin, CACHE_SECONDS, Documents, FAILED_SECONDS, MOST_ANSWER, MOST_PENDING, PER_ACCOUNT,
    Pending, Provider, ProviderError, Purpose, REFETCH_SECONDS, STARTS_MOST, STATE_TTL, States,
    discovered, discovery_url, document, exchange_answer, exchange_body, redirect_uri,
    start_address, unfinished, unreached, usable_keys,
};
use server::signin::token::{self, Claims, Want};
use store::rows::UserId;

const TABLE: &str = include_str!("data/id_tokens.tsv");
const NOW: f64 = 1_800_000_000.0;
const ISSUER: &str = "https://idp.example.test/realms/home";
const REDIRECT: &str = "http://sanguity.test:8730/login.html";

fn read(text: &str) -> Value {
    let options = Options {
        max_depth: 100,
        keep_decimals: false,
    };
    json::read(text, &options).map_or(Value::Null, |read| read.value)
}

/// The discovery document of a made-up provider, with `change` in its place (`null` takes a field out)
fn conf(change: &str) -> Value {
    let mut conf = read(&format!(
        r#"{{"issuer": "{ISSUER}", "authorization_endpoint": "{ISSUER}/auth", "token_endpoint": "{ISSUER}/token",
            "jwks_uri": "{ISSUER}/certs", "response_types_supported": ["code"],
            "code_challenge_methods_supported": ["S256"], "id_token_signing_alg_values_supported": ["RS256", "ES256"],
            "token_endpoint_auth_methods_supported": ["client_secret_basic"]}}"#
    ));
    if let (Value::Object(conf), Value::Object(change)) = (&mut conf, read(change)) {
        for (name, value) in change {
            if value == Value::Null {
                conf.remove(name.as_str());
            } else {
                conf.insert(name, value);
            }
        }
    }
    conf
}

fn provider(change: &str) -> Provider {
    // a document that isn't taken gives one of no addresses, which no test expects
    discovered(&conf(change), ISSUER, false).unwrap_or_else(|_| Provider {
        issuer: String::new(),
        authorization_endpoint: String::new(),
        token_endpoint: String::new(),
        jwks_uri: String::new(),
        secret_in_body: false,
    })
}

fn said<T>(result: Result<T, ProviderError>) -> (u16, String, bool) {
    match result {
        Ok(_) => (0, String::new(), false),
        Err(e) => (e.status(), e.to_string(), e.counted()),
    }
}

fn begin(purpose: Purpose, from: &str) -> Begin<'_> {
    Begin {
        purpose,
        issuer: ISSUER,
        client_id: "sanguity-test",
        redirect: REDIRECT,
        from,
    }
}

fn link(user: i64) -> Purpose {
    Purpose::Link {
        user: UserId(user),
        session: 7,
    }
}

fn reauth(user: i64) -> Purpose {
    Purpose::Reauth {
        user: UserId(user),
        session: 7,
    }
}

/// The state and the browser token of a sign-in started
fn started(states: &States, purpose: Purpose, from: &str, now: f64) -> (String, String) {
    states.issue(begin(purpose, from), now).map_or_else(
        |_| (String::new(), String::new()),
        |issued| (issued.state.to_string(), issued.browser.to_string()),
    )
}

fn take(states: &States, sign_in: &(String, String), now: f64) -> Result<Pending, ProviderError> {
    states.take(&sign_in.0, Some(&sign_in.1), now)
}

fn pending(purpose: Purpose) -> Result<Pending, ProviderError> {
    let states = States::default();
    let one = started(&states, purpose, "203.0.113.5", NOW);
    take(&states, &one, NOW)
}

/// The value of `name` in `a=b&c=d`, as it is written
fn field<'a>(form: &'a str, name: &str) -> Option<&'a str> {
    form.split('&')
        .filter_map(|pair| pair.split_once('='))
        .find(|(n, _)| *n == name)
        .map(|(_, value)| value)
}

const GONE: &str = "That sign-in took too long, or was used already. Start it again.";
const OTHER_BROWSER: &str = "That sign-in was started in another browser, or this one's cookies were cleared. Start it again \
                             here.";

// ---- the discovery document

#[test]
fn the_discovery_document_must_name_the_issuer_set_up() {
    for issuer in [
        ISSUER.to_owned(),
        format!("{ISSUER}/"),
        format!("{ISSUER}//"),
    ] {
        let found = discovered(&conf("{}"), &issuer, false).unwrap();
        assert_eq!(found.issuer, ISSUER, "the document's own");
    }
    let (status, words, _) = said(discovered(
        &conf(r#"{"issuer": "https://idp.elsewhere.test"}"#),
        ISSUER,
        false,
    ));
    assert_eq!(status, 502);
    assert_eq!(
        words,
        format!(
            "The provider's discovery document names its issuer as https://idp.elsewhere.test, not {ISSUER}. Copy \
             the issuer exactly as the provider shows it."
        )
    );
    // letter by letter
    let upper = ISSUER.replace("idp", "IDP");
    assert_eq!(said(discovered(&conf("{}"), &upper, false)).0, 502);
    for (change, named) in [
        (r#"{"issuer": null}"#, "as None, not"),
        (r#"{"issuer": 5}"#, "as 5, not"),
        (r#"{"issuer": ["a"]}"#, "as ['a'], not"),
    ] {
        assert!(
            said(discovered(&conf(change), ISSUER, false))
                .1
                .contains(named),
            "{change}"
        );
    }
    let long = format!(r#"{{"issuer": "{}"}}"#, "x".repeat(300));
    let words = said(discovered(&conf(&long), ISSUER, false)).1;
    assert!(
        words.contains(&format!("as {}, not", "x".repeat(200))),
        "cut"
    );
    for not_an_object in ["[]", "null", "\"x\""] {
        assert_eq!(said(discovered(&read(not_an_object), ISSUER, false)).0, 502);
    }
}

#[test]
fn each_endpoint_of_a_document_is_a_full_https_address() {
    for name in ["authorization_endpoint", "token_endpoint", "jwks_uri"] {
        let refused = |value: &str| {
            let change = format!(r#"{{"{name}": {value}}}"#);
            let (status, words, _) = said(discovered(&conf(&change), ISSUER, false));
            let spoken = name.replace('_', " ");
            let want = format!("The provider's discovery document has no https:// {spoken}.");
            assert_eq!((status, words), (502, want), "{value}");
        };
        refused("null");
        refused("7");
        for bad in [
            "",
            "idp.example.test/token",
            "//idp.example.test/token",
            "ftp://idp.example.test/x",
            "javascript:alert(1)",
            "http://idp.example.test/x",
            "https://",
            "https:///x",
            "https://:443/x",
            "https://kim@idp.example.test/x",
            "https://kim:pw@idp.example.test/x",
            "https://@idp.example.test/x",
            "https://idp.example.test/x#here",
            "https://idp.example.test/a b",
            "https://idp.example.test\\@elsewhere.test/x",
            "https://idp.example.test/a\\b",
            "https://idp.example.test:99999/x",
            "https://idp.example.test:+1/x",
            "https://idp.exämple.test/x",
            "https://[not an address]/x",
            "https://[2001:db8::1]x/x",
            "https://idp%2eexample.test/x",
        ] {
            refused(&format!("\"{}\"", bad.replace('\\', "\\\\")));
        }
        let long = |length: usize| {
            let url = format!("https://idp.example.test/{}", "a".repeat(length - 25));
            assert_eq!(url.len(), length);
            format!(r#"{{"{name}": "{url}"}}"#)
        };
        assert!(discovered(&conf(&long(2000)), ISSUER, false).is_ok());
        assert!(discovered(&conf(&long(2001)), ISSUER, false).is_err());
    }
    for good in [
        "HTTPS://idp.example.test/auth",
        "https://idp.example.test:8443/auth?kc=1",
        "https://[2001:db8::1]:8443/auth",
        "https://[2001:db8::1]",
    ] {
        let found = provider(&format!(r#"{{"authorization_endpoint": "{good}"}}"#));
        assert_eq!(found.authorization_endpoint, good);
    }
    let spaced = provider(r#"{"jwks_uri": " https://idp.example.test/certs \n"}"#);
    assert_eq!(spaced.jwks_uri, "https://idp.example.test/certs");
    // where a test allows it
    let plain = conf(r#"{"token_endpoint": "http://127.0.0.1:9/token"}"#);
    assert!(discovered(&plain, ISSUER, false).is_err());
    assert_eq!(
        discovered(&plain, ISSUER, true).unwrap().token_endpoint,
        "http://127.0.0.1:9/token"
    );
}

#[test]
fn pkce_s256_is_required_and_its_verifier_is_the_one_sent() {
    let (status, words, _) = said(discovered(
        &conf(r#"{"code_challenge_methods_supported": ["plain"]}"#),
        ISSUER,
        false,
    ));
    assert_eq!(
        (status, words.as_str()),
        (
            502,
            "The provider doesn't offer PKCE with S256, which Sanguity requires."
        )
    );
    let states = States::default();
    let issued = states.issue(begin(Purpose::Login, "a"), NOW).unwrap();
    let pending = states
        .take(&issued.state, Some(&issued.browser), NOW)
        .unwrap();
    let sent = exchange_body(&provider("{}"), &pending, "", "a-code");
    let verifier = field(&sent.body, "code_verifier").unwrap();
    assert_eq!(verifier.len(), 86);
    let digest = aws_lc_rs::digest::digest(&aws_lc_rs::digest::SHA256, verifier.as_bytes());
    let challenge = base64url(digest.as_ref());
    assert_eq!(issued.challenge, challenge);
}

/// base64url without padding, as RFC 7636 writes a challenge
fn base64url(bytes: &[u8]) -> String {
    const LETTERS: &[u8] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";
    let bits: Vec<u8> = bytes
        .iter()
        .flat_map(|byte| (0..8).rev().map(move |i| (byte >> i) & 1))
        .collect();
    bits.chunks(6)
        .map(|six| {
            let value = (0..6).fold(0, |sum, i| sum * 2 + usize::from(*six.get(i).unwrap_or(&0)));
            char::from(LETTERS.get(value).copied().unwrap_or_default())
        })
        .collect()
}

#[test]
fn a_document_says_what_else_the_provider_must_offer() {
    let words = |change: &str| said(discovered(&conf(change), ISSUER, false)).1;
    assert_eq!(
        words(r#"{"response_types_supported": ["id_token"]}"#),
        "The provider doesn't offer the authorization code flow, which Sanguity uses."
    );
    assert_eq!(
        words(r#"{"id_token_signing_alg_values_supported": ["HS256", "PS256", 5, {}]}"#),
        "The provider doesn't sign ID tokens with RS256 or ES256, the ones Sanguity accepts."
    );
    // not listed, or not a list: nothing said against it
    for change in [
        r#"{"response_types_supported": null, "code_challenge_methods_supported": null,
            "id_token_signing_alg_values_supported": null, "token_endpoint_auth_methods_supported": null}"#,
        r#"{"response_types_supported": "x", "code_challenge_methods_supported": 1,
            "id_token_signing_alg_values_supported": {}}"#,
        r#"{"id_token_signing_alg_values_supported": ["ES256"]}"#,
    ] {
        assert!(discovered(&conf(change), ISSUER, false).is_ok(), "{change}");
    }
    let body = |methods: &str| {
        provider(&format!(
            r#"{{"token_endpoint_auth_methods_supported": {methods}}}"#
        ))
        .secret_in_body
    };
    assert!(body(r#"["client_secret_post"]"#));
    assert!(body(r#"["private_key_jwt", "client_secret_post"]"#));
    assert!(!body(r#"["client_secret_post", "client_secret_basic"]"#));
    assert!(!body(r#"["private_key_jwt"]"#));
    assert!(!body("null"));
    assert!(!body(r#""client_secret_post""#));
}

#[test]
fn a_documents_answer_is_an_object_with_status_200() {
    let url = discovery_url(&format!("{ISSUER}/"));
    assert_eq!(url, format!("{ISSUER}/.well-known/openid-configuration"));
    let read = |status, body: &[u8]| document(status, body, &url, "discovery document");
    assert!(read(200, br#"{"a": 1}"#).is_ok());
    assert!(read(200, b"\xef\xbb\xbf{}").is_ok());
    let not_there = |status: u16| {
        format!("The sign-in provider's discovery document wasn't there ({url} answered {status}).")
    };
    for (status, body) in [
        (404, &br#"{"a": 1}"#[..]),
        (503, b"{}"),
        (200, b""),
        (200, b"[1]"),
        (200, b"<html>"),
        (200, b"{\"a\": 1} x"),
        (200, b"{\"a\": \"\xff\"}"),
        (404, br#"{"issuer": "a", "issuer": "b"}"#),
    ] {
        assert_eq!(
            said(read(status, body)),
            (502, not_there(status), true),
            "{body:?}"
        );
    }
    let twice =
        format!("The sign-in provider's discovery document names the same thing twice ({url}).");
    let nested = br#"{"a": {"b": 1, "b": 2}}"#;
    assert_eq!(said(read(200, nested)), (502, twice, true));
    let padded = |length: usize| format!("{{}}{}", " ".repeat(length - 2));
    assert!(read(200, padded(MOST_ANSWER).as_bytes()).is_ok());
    assert!(read(200, padded(MOST_ANSWER + 1).as_bytes()).is_err());
    let deep = format!("{{\"a\": {}{}}}", "[".repeat(100), "]".repeat(100));
    assert!(read(200, deep.as_bytes()).is_err());
    assert_eq!(
        unreached("signing keys (JWKS)", "timed out").to_string(),
        "The sign-in provider couldn't be reached for its signing keys (JWKS): timed out"
    );
    assert_eq!(
        unfinished("timed out").to_string(),
        "The sign-in provider couldn't be reached to finish the sign-in: timed out"
    );
}

#[test]
fn a_set_without_a_usable_key_is_said() {
    let keys = token::keys_in(&read(r#"{"keys": [{"kty": "RSA"}, {"kty": "oct"}]}"#));
    assert_eq!(usable_keys(&keys).unwrap(), 1);
    let (status, words, _) = said(usable_keys(&keys[1..]));
    assert_eq!(
        (status, words.as_str()),
        (
            502,
            "The provider's JWKS has no RS256 or ES256 signing key Sanguity can use."
        )
    );
}

// ---- the sign-ins started

#[test]
fn a_state_is_used_up_first() {
    let states = States::default();
    for browser in [Some("another browser's"), None, Some("")] {
        let one = started(&states, Purpose::Login, "a", NOW);
        assert_eq!(
            said(states.take(&one.0, browser, NOW)),
            (401, OTHER_BROWSER.to_owned(), false)
        );
        assert_eq!(
            said(take(&states, &one, NOW)),
            (401, GONE.to_owned(), false)
        );
    }
    let one = started(&states, Purpose::Login, "a", NOW);
    assert_eq!(said(take(&states, &one, NOW + STATE_TTL)).1, GONE);
    assert_eq!(said(take(&states, &one, NOW)).1, GONE);
    assert!(states.is_empty());
}

#[test]
fn a_state_is_good_once_in_the_browser_it_was_started_in() {
    let states = States::default();
    let one = started(&states, link(3), "a", NOW);
    let two = started(&states, Purpose::Login, "a", NOW);
    assert!(one.0 != two.0 && one.1 != two.1 && one.0 != one.1);
    assert_eq!((one.0.len(), one.1.len()), (43, 43));
    let found = take(&states, &one, NOW + STATE_TTL - 0.5).unwrap();
    assert_eq!(found.purpose(), link(3));
    assert_eq!(
        (found.issuer(), found.client_id()),
        (ISSUER, "sanguity-test")
    );
    assert_eq!(said(take(&states, &one, NOW)).1, GONE, "a replayed state");
    let issued = states.issue(begin(Purpose::Login, "b"), NOW).unwrap();
    let found = states
        .take(&issued.state, Some(&issued.browser), NOW)
        .unwrap();
    assert_eq!(
        found.nonce(),
        issued.nonce.as_str(),
        "the nonce that was sent"
    );
    assert_eq!(states.len(), 1, "another's is left");
    for state in ["", "made-up", &"s".repeat(201), &format!("{}x", two.0)] {
        assert_eq!(said(states.take(state, Some(&two.1), NOW)).1, GONE);
    }
    assert!(take(&states, &two, NOW).is_ok());
}

#[test]
fn of_two_answers_at_once_one_gets_the_sign_in() {
    let states = States::default();
    for _ in 0..50 {
        let one = started(&states, Purpose::Login, "a", NOW);
        let together = Barrier::new(4);
        let got = AtomicUsize::new(0);
        thread::scope(|scope| {
            for _ in 0..4 {
                scope.spawn(|| {
                    together.wait();
                    got.fetch_add(
                        usize::from(take(&states, &one, NOW).is_ok()),
                        Ordering::SeqCst,
                    );
                });
            }
        });
        assert_eq!(got.load(Ordering::SeqCst), 1);
    }
}

#[test]
fn a_full_store_drops_the_flooding_addresss_own_never_anothers() {
    assert_eq!(MOST_PENDING, 10_000);
    let states = States::holding(40);
    let other = started(&states, Purpose::Login, "203.0.113.9", NOW);
    let first = started(&states, Purpose::Login, "198.51.100.7", NOW);
    let mut last = first.clone();
    for _ in 0..60 {
        last = started(&states, Purpose::Login, "198.51.100.7", NOW);
    }
    assert_eq!(states.len(), 40);
    assert!(take(&states, &first, NOW).is_err(), "its own oldest went");
    assert!(take(&states, &last, NOW).is_ok());
    assert!(take(&states, &other, NOW).is_ok(), "nobody else's");
    // a group with none of its own drops the oldest of all
    let states = States::holding(2);
    let a = started(&states, Purpose::Login, "a", NOW);
    let b = started(&states, Purpose::Login, "b", NOW);
    let c = started(&states, Purpose::Login, "c", NOW);
    assert!(take(&states, &a, NOW).is_err());
    assert!(take(&states, &b, NOW).is_ok() && take(&states, &c, NOW).is_ok());
    // what ran out goes before anyone's, the adding group's own too
    let states = States::holding(2);
    started(&states, Purpose::Login, "a", NOW);
    let b = started(&states, Purpose::Login, "b", NOW + 1.0);
    let c = started(&states, Purpose::Login, "b", NOW + STATE_TTL);
    assert!(
        take(&states, &b, NOW + STATE_TTL).is_ok() && take(&states, &c, NOW + STATE_TTL).is_ok()
    );
}

#[test]
fn starts_group_by_address_and_only_an_accounts_own_are_throttled() {
    let states = States::default();
    for _ in 0..STARTS_MOST + 5 {
        started(&states, Purpose::Login, "2001:db8:1:2::/64", NOW);
    }
    assert_eq!(states.len(), STARTS_MOST + 5, "none refused");
    let states = States::default();
    let mut made = Vec::new();
    for i in 0..STARTS_MOST {
        let purpose = if i % 2 == 0 { link(2) } else { reauth(2) };
        made.push(started(&states, purpose, "a", NOW));
    }
    let too_many = "Too many were started from your account. Try again in a few minutes.";
    let again = said(states.issue(begin(link(2), "b"), NOW + STATE_TTL - 1.0));
    assert_eq!(
        again,
        (429, too_many.to_owned(), true),
        "another address: still the account's"
    );
    assert!(
        states.issue(begin(link(3), "a"), NOW).is_ok(),
        "another account"
    );
    assert!(states.issue(begin(Purpose::Login, "a"), NOW).is_ok());
    assert!(states.issue(begin(link(2), "a"), NOW + STATE_TTL).is_ok());
    // an account has at most PER_ACCOUNT waiting, its oldest going first
    let states = States::default();
    let made: Vec<_> = (0..=PER_ACCOUNT)
        .map(|_| started(&states, link(2), "a", NOW))
        .collect();
    assert_eq!(states.len(), PER_ACCOUNT);
    let mut made = made.iter();
    assert!(take(&states, made.next().unwrap(), NOW).is_err());
    assert!(made.all(|one| take(&states, one, NOW).is_ok()));
}

#[test]
fn everything_started_can_be_forgotten() {
    let states = States::default();
    let mut last = (String::new(), String::new());
    for _ in 0..STARTS_MOST {
        last = started(&states, link(2), "a", NOW);
    }
    assert!(states.issue(begin(link(2), "a"), NOW).is_err());
    states.forget();
    assert!(states.is_empty());
    assert_eq!(said(take(&states, &last, NOW)).1, GONE);
    assert!(states.issue(begin(link(2), "a"), NOW).is_ok());
}

#[test]
fn the_accounts_start_times_are_kept_for_so_many_the_longest_idle_going_first() {
    let states = States::holding(3);
    let full = |user: i64| {
        for _ in 0..STARTS_MOST {
            started(
                &states,
                link(user),
                "a",
                NOW + f64::from(u8::try_from(user).unwrap()),
            );
        }
    };
    full(1);
    full(2);
    full(3);
    let refused = |user, now| states.issue(begin(link(user), "a"), now).is_err();
    assert!(refused(1, NOW + 10.0));
    // a fourth: kept to one over until the next start, which lets the longest idle go
    full(4);
    started(&states, link(5), "a", NOW + 11.0);
    assert!(!refused(1, NOW + 12.0), "forgotten");
    assert!(refused(4, NOW + 12.0));
}

// ---- what is sent, and what comes back

#[test]
fn the_browser_is_sent_with_what_the_sign_in_is() {
    let states = States::default();
    let address = |purpose, change: &str, signed_out| {
        let begin = begin(purpose, "a");
        let issued = states.issue(begin, NOW).unwrap();
        let url = start_address(
            &provider(change),
            &begin,
            "openid email profile",
            &issued,
            signed_out,
        );
        let (state, nonce) = (issued.state.to_string(), issued.nonce.to_string());
        (url, state, nonce, issued.challenge.clone())
    };
    let (url, state, nonce, challenge) = address(Purpose::Login, "{}", false);
    assert_eq!(
        url,
        format!(
            "{ISSUER}/auth?response_type=code&client_id=sanguity-test&redirect_uri=http%3A%2F%2Fsanguity.test%3A8730\
             %2Flogin.html&scope=openid+email+profile&state={state}&nonce={nonce}&code_challenge={challenge}\
             &code_challenge_method=S256"
        )
    );
    assert!(
        address(Purpose::Login, "{}", true)
            .0
            .ends_with("=S256&prompt=login")
    );
    assert!(
        address(link(1), "{}", false)
            .0
            .ends_with("=S256&prompt=login")
    );
    assert!(
        address(reauth(1), "{}", false)
            .0
            .ends_with("=S256&prompt=login&max_age=0")
    );
    let with_query = format!(r#"{{"authorization_endpoint": "{ISSUER}/auth?kc=1"}}"#);
    let (url, ..) = address(Purpose::Login, &with_query, false);
    assert!(url.starts_with(&format!("{ISSUER}/auth?kc=1&response_type=code&")));
    assert_eq!(
        redirect_uri("http://sanguity.test:8730/base/"),
        "http://sanguity.test:8730/base/login.html"
    );
}

#[test]
fn the_token_endpoint_is_sent_the_code_and_the_clients_secret_as_the_provider_takes_it() {
    let pending = pending(Purpose::Login).unwrap();
    let start = "grant_type=authorization_code&code=a+b%26c%2F%C3%A9~&redirect_uri=http%3A%2F%2Fsanguity.test%3A8730\
                 %2Flogin.html&code_verifier=";
    // no secret: a public client
    let sent = exchange_body(&provider("{}"), &pending, "", "a b&c/é~");
    assert!(sent.body.starts_with(start) && sent.body.ends_with("&client_id=sanguity-test"));
    assert!(sent.authorization.is_none());
    // a secret, in the header: each part form-encoded first
    let sent = exchange_body(&provider("{}"), &pending, "s3cret: a+b", "a b&c/é~");
    assert!(sent.body.starts_with(start));
    assert_eq!(field(&sent.body, "client_id"), None);
    assert_eq!(field(&sent.body, "client_secret"), None);
    // base64 of sanguity-test:s3cret%3A+a%2Bb
    assert_eq!(
        sent.authorization.as_deref().map(String::as_str),
        Some("Basic c2FuZ3VpdHktdGVzdDpzM2NyZXQlM0ErYSUyQmI=")
    );
    // a client id with a colon and a space in it: base64 of a%3Ab+c:s
    let states = States::default();
    let odd = Begin {
        client_id: "a:b c",
        ..begin(Purpose::Login, "a")
    };
    let issued = states.issue(odd, NOW).unwrap();
    let other = states
        .take(&issued.state, Some(&issued.browser), NOW)
        .unwrap();
    let sent = exchange_body(&provider("{}"), &other, "s", "c");
    assert_eq!(
        sent.authorization.as_deref().map(String::as_str),
        Some("Basic YSUzQWIrYzpz")
    );
    // and in the body where the provider takes it no other way
    let post = provider(r#"{"token_endpoint_auth_methods_supported": ["client_secret_post"]}"#);
    let sent = exchange_body(&post, &pending, "s3cret: a+b", "c");
    assert!(
        sent.body
            .ends_with("&client_id=sanguity-test&client_secret=s3cret%3A+a%2Bb")
    );
    assert!(sent.authorization.is_none());
}

#[test]
fn the_token_endpoints_answer_gives_the_id_token_or_says_why_not() {
    let token = exchange_answer(200, br#"{"id_token": "a.b.c", "access_token": "x"}"#).unwrap();
    assert_eq!(token.as_str(), "a.b.c");
    let refused_client = "The sign-in provider refused Sanguity's client ID or secret. Check Settings → Install → \
                          Accounts and sign-in → Sign-in provider.";
    for (status, body) in [
        (401, "{}"),
        (400, r#"{"error": "invalid_client"}"#),
        (401, "x"),
    ] {
        let found = said(exchange_answer(status, body.as_bytes()));
        assert_eq!(
            found,
            (502, refused_client.to_owned(), true),
            "{status} {body}"
        );
    }
    let not_finished =
        |why: &str| format!("The sign-in provider didn't finish the sign-in ({why}). Start again.");
    let long = format!(r#"{{"error": "{}"}}"#, "e".repeat(80));
    for (status, body, why) in [
        (
            400,
            r#"{"error": "invalid_grant"}"#,
            "invalid_grant".to_owned(),
        ),
        (400, long.as_str(), "e".repeat(60)),
        (400, r#"{"error": ["x"]}"#, "['x']".to_owned()),
        (400, r#"{"error": ""}"#, "it answered 400".to_owned()),
        (400, r#"{"error": 0}"#, "it answered 400".to_owned()),
        (400, r#"{"error": "\ud800"}"#, "it answered 400".to_owned()),
        (200, "{}", "it answered 200".to_owned()),
        (200, r#"{"id_token": 5}"#, "it answered 200".to_owned()),
        (
            201,
            r#"{"id_token": "a.b.c"}"#,
            "it answered 201".to_owned(),
        ),
        (
            400,
            r#"{"error": "a", "error": "b"}"#,
            "it answered 400".to_owned(),
        ),
        (200, "[1]", "it answered 200".to_owned()),
    ] {
        let found = said(exchange_answer(status, body.as_bytes()));
        assert_eq!(found, (401, not_finished(&why), true), "{status} {body}");
    }
}

#[test]
fn a_token_answer_that_names_a_thing_twice_says_so() {
    let found = said(exchange_answer(
        200,
        br#"{"id_token": "a.b.c", "id_token": "d.e.f"}"#,
    ));
    let words = "The sign-in provider didn't finish the sign-in: its answer names the same thing twice. Start again.";
    assert_eq!(found, (401, words.to_owned(), true));
}

#[test]
fn what_the_browser_comes_back_with_is_looked_at_before_the_code_is_sent() {
    let pending = pending(Purpose::Login).unwrap();
    let set_up = Some((ISSUER, "sanguity-test"));
    let back = |error, configured, code| said(pending.came_back(error, configured, code));
    assert_eq!(pending.came_back(None, set_up, Some("c")).unwrap(), "c");
    assert_eq!(pending.came_back(Some(""), set_up, Some("c")).unwrap(), "c");
    let refused = |shown: &str| {
        let words =
            format!("The sign-in provider didn't sign you in{shown}. Nothing changed here.");
        (401, words, false)
    };
    assert_eq!(back(Some("access_denied"), set_up, Some("c")), refused(""));
    assert_eq!(
        back(Some("login_required"), None, None),
        refused(" (login_required)")
    );
    let long = "e".repeat(80);
    assert_eq!(
        back(Some(&long), set_up, None),
        refused(&format!(" ({})", "e".repeat(60)))
    );
    let changed = (
        409,
        "The sign-in provider was changed meanwhile. Start again.".to_owned(),
        false,
    );
    for configured in [
        None,
        Some((ISSUER, "another")),
        Some(("https://idp.elsewhere.test", "sanguity-test")),
    ] {
        assert_eq!(back(None, configured, Some("c")), changed);
    }
    let none = (
        401,
        "The sign-in provider sent no code back. Start again.".to_owned(),
        false,
    );
    let most = "c".repeat(2000);
    assert!(pending.came_back(None, set_up, Some(&most)).is_ok());
    let longer = "c".repeat(2001);
    for code in [None, Some(""), Some(longer.as_str())] {
        assert_eq!(back(None, set_up, code), none);
    }
}

#[test]
fn a_field_that_was_no_text_is_neither_repeated_nor_sent_on() {
    let pending = pending(Purpose::Login).unwrap();
    let set_up = Some((ISSUER, "sanguity-test"));
    let (status, words, _) = said(pending.came_back(Some("err_\u{fffd}"), set_up, Some("c")));
    assert_eq!(
        (status, words.as_str()),
        (
            401,
            "The sign-in provider didn't sign you in. Nothing changed here."
        )
    );
    assert_eq!(
        said(pending.came_back(None, set_up, Some("\u{fffd}"))).0,
        401
    );
}

/// The claims of the table's token of this name, checked for its own nonce
fn claims(name: &str) -> Option<Claims> {
    let cells = |kind: &str, name: &str| {
        TABLE
            .lines()
            .map(|line| line.split('\t').collect::<Vec<_>>())
            .find(|cells| cells.first() == Some(&kind) && cells.get(1) == Some(&name))
    };
    let token = cells("token", &format!("\"{name}\""))?;
    let Value::Str(token) = read(token.get(3)?) else {
        return None;
    };
    let keys = token::keys_in(&read(cells("set", "\"usual\"")?.get(2)?));
    let want = Want {
        issuer: ISSUER,
        client_id: "sanguity-test",
        nonce: "a made-up nonce",
    };
    token::verify(&token, &mut |_| Ok::<_, ()>(keys.clone()), &want, NOW).ok()
}

#[test]
fn a_fresh_check_passes_only_a_sign_in_made_after_it_was_started() {
    let words = "The sign-in provider didn't ask you to sign in again, so it can't confirm it's you now. Try again, or \
                 use a code or a passkey.";
    let checked = |purpose, now: f64, name: &str| {
        let states = States::default();
        let one = started(&states, purpose, "a", now);
        let found = take(&states, &one, now).unwrap();
        said(found.confirms(&claims(name).unwrap()))
    };
    // auth_time is NOW: whole seconds, and no allowance for the provider's clock
    assert_eq!(checked(reauth(1), NOW, "good rs256").0, 0);
    assert_eq!(checked(reauth(1), NOW + 0.9, "good rs256").0, 0);
    assert_eq!(
        checked(reauth(1), NOW + 1.0, "good rs256"),
        (401, words.to_owned(), true)
    );
    assert_eq!(checked(reauth(1), NOW, "auth_time missing").0, 401);
    assert_eq!(
        checked(Purpose::Login, NOW + 100.0, "auth_time missing").0,
        0
    );
    assert_eq!(checked(link(1), NOW + 100.0, "good rs256").0, 0);
}

#[test]
fn nothing_of_a_sign_in_is_shown_by_debug() {
    let states = States::default();
    let issued = states.issue(begin(Purpose::Login, "a"), NOW).unwrap();
    assert_eq!(format!("{issued:?}"), "Issued");
    assert_eq!(format!("{states:?}"), "States");
    let pending = states
        .take(&issued.state, Some(&issued.browser), NOW)
        .unwrap();
    assert_eq!(format!("{pending:?}"), "Pending");
    assert_eq!(
        format!(
            "{:?}",
            exchange_body(&provider("{}"), &pending, "s3cret", "c")
        ),
        "TokenRequest"
    );
    assert_eq!(format!("{:?}", provider("{}")), "Provider");
    assert_eq!(format!("{:?}", Documents::default()), "Documents");
    assert_eq!(format!("{:?}", unfinished("x")), "ProviderError(502)");
}

// ---- the documents kept

/// Documents, a clock a test moves, and how often the provider was asked
struct Asked {
    documents: Documents,
    now: Cell<f64>,
    times: Cell<usize>,
}

impl Asked {
    fn new() -> Self {
        Asked {
            documents: Documents::default(),
            now: Cell::new(NOW),
            times: Cell::new(0),
        }
    }

    fn discovery(&self, issuer: &str, force: bool, up: bool) -> (u16, String, bool) {
        let mut ask = || {
            self.times.set(self.times.get() + 1);
            if up {
                discovered(&conf("{}"), ISSUER, false)
            } else {
                Err(unreached("discovery document", "down"))
            }
        };
        let now = || self.now.get();
        said(
            self.documents
                .discovery(issuer, force, Duration::from_secs(15), &now, &mut ask),
        )
    }

    /// The set at `uri`, as so many keys
    fn keys(&self, uri: &str, force: bool, up: bool) -> Result<usize, ()> {
        let mut ask = || {
            self.times.set(self.times.get() + 1);
            if up {
                Ok(token::keys_in(&read(r#"{"keys": [{"kty": "RSA"}]}"#)))
            } else {
                Err(())
            }
        };
        let now = || self.now.get();
        self.documents
            .keys(uri, force, &now, &mut ask)
            .map(|keys| keys.len())
    }

    fn at(&self, seconds: f64) {
        self.now.set(NOW + seconds);
    }
}

#[test]
fn a_discovery_document_is_kept_for_a_while() {
    let asked = Asked::new();
    assert!(asked.documents.last(ISSUER).is_none());
    assert_eq!(asked.discovery(ISSUER, false, true).0, 0);
    asked.at(CACHE_SECONDS - 0.5);
    assert_eq!(asked.discovery(ISSUER, false, true).0, 0);
    assert_eq!(asked.times.get(), 1);
    asked.at(CACHE_SECONDS);
    assert_eq!(asked.discovery(ISSUER, false, true).0, 0);
    assert_eq!(asked.times.get(), 2);
    assert_eq!(
        asked.discovery(ISSUER, true, true).0,
        0,
        "Test connection asks"
    );
    assert_eq!(asked.times.get(), 3);
    assert_eq!(
        asked.discovery("https://idp.elsewhere.test", false, true).0,
        0
    );
    assert_eq!(asked.times.get(), 4, "each issuer's own");
    asked.at(CACHE_SECONDS * 3.0);
    assert!(asked.documents.last(ISSUER).is_some(), "however long ago");
    asked.documents.clear();
    assert!(asked.documents.last(ISSUER).is_none());
    asked.discovery(ISSUER, false, true);
    assert_eq!(asked.times.get(), 5);
}

#[test]
fn a_failed_discovery_is_remembered_for_a_while() {
    let asked = Asked::new();
    let first = asked.discovery(ISSUER, false, false);
    assert_eq!(first.0, 502);
    asked.at(FAILED_SECONDS - 0.5);
    for _ in 0..5 {
        assert_eq!(asked.discovery(ISSUER, false, true), first);
    }
    assert_eq!(asked.times.get(), 1, "one attempt for all of them");
    asked.at(FAILED_SECONDS);
    assert_eq!(asked.discovery(ISSUER, false, false), first);
    assert_eq!(asked.times.get(), 2, "the while is over");
    assert_eq!(asked.discovery(ISSUER, true, false).0, 502);
    assert_eq!(asked.times.get(), 3, "Test connection asks again");
    asked.at(FAILED_SECONDS * 2.0);
    assert_eq!(asked.discovery(ISSUER, false, true).0, 0, "back up");
    assert_eq!(asked.times.get(), 4);
    // a document read and still kept is used, whatever a later test of the connection said
    assert_eq!(asked.discovery(ISSUER, true, false).0, 502);
    assert_eq!(asked.discovery(ISSUER, false, false).0, 0);
    assert_eq!(asked.times.get(), 5);
    asked.documents.clear();
    assert_eq!(asked.discovery(ISSUER, false, false).0, 502);
    assert_eq!(asked.times.get(), 6);
}

#[test]
fn starts_while_a_discovery_is_asked_wait_for_it() {
    let documents = Documents::default();
    let now = || NOW;
    let (asking, is_asking) = mpsc::channel();
    let (answer, answered) = mpsc::channel::<()>();
    let documents = &documents;
    let looked = AtomicUsize::new(0);
    let looked = &looked;
    thread::scope(|scope| {
        // dropped if an assertion below fails, so that the one asking doesn't wait for ever
        let answer = answer;
        let first = scope.spawn(move || {
            let mut ask = || {
                asking.send(()).unwrap();
                answered.recv().unwrap();
                Err(unreached("discovery document", "down"))
            };
            said(documents.discovery(ISSUER, false, Duration::from_secs(15), &now, &mut ask))
        });
        is_asking.recv().unwrap();
        // one that waits no longer gives up, and asks nothing
        let mut never = || panic!("asked twice");
        let late = said(documents.discovery(ISSUER, false, Duration::ZERO, &now, &mut never));
        assert_eq!(
            late.1,
            "The sign-in provider couldn't be reached for its discovery document: it didn't answer in time."
        );
        let waiting: Vec<_> = (0..4)
            .map(|_| {
                scope.spawn(move || {
                    // the clock is read at each look at what is kept: the first time before any wait
                    let now = || {
                        looked.fetch_add(1, Ordering::SeqCst);
                        NOW
                    };
                    let mut never = || panic!("asked twice");
                    let wait = Duration::from_secs(60);
                    said(documents.discovery(ISSUER, false, wait, &now, &mut never))
                })
            })
            .collect();
        // answered once all four have found nothing kept
        while looked.load(Ordering::SeqCst) < 4 {
            thread::yield_now();
        }
        answer.send(()).unwrap();
        let first = first.join().unwrap();
        assert_eq!(first.0, 502);
        for one in waiting {
            assert_eq!(one.join().unwrap(), first);
        }
    });
}

#[test]
fn an_unknown_key_id_asks_again_at_most_so_often() {
    let asked = Asked::new();
    let uri = "https://idp.example.test/certs";
    assert_eq!(asked.keys(uri, false, true), Ok(1));
    asked.at(REFETCH_SECONDS - 0.5);
    assert_eq!(asked.keys(uri, true, true), Ok(1));
    assert_eq!(asked.times.get(), 1, "read moments ago");
    asked.at(REFETCH_SECONDS);
    assert_eq!(asked.keys(uri, true, true), Ok(1));
    assert_eq!(asked.times.get(), 2);
    assert_eq!(asked.keys(uri, false, true), Ok(1));
    asked.at(REFETCH_SECONDS + CACHE_SECONDS - 0.5);
    assert_eq!(asked.keys(uri, false, true), Ok(1));
    assert_eq!(asked.times.get(), 2);
    asked.at(REFETCH_SECONDS + CACHE_SECONDS);
    assert_eq!(
        asked.keys(uri, false, false),
        Err(()),
        "old keys are not used"
    );
    assert_eq!(asked.keys(uri, false, true), Ok(1), "a failure is not kept");
    assert_eq!(asked.times.get(), 4);
    assert_eq!(
        asked.keys("https://idp.elsewhere.test/certs", true, true),
        Ok(1)
    );
    assert_eq!(asked.times.get(), 5);
    asked.documents.clear();
    asked.keys(uri, false, true).unwrap();
    assert_eq!(asked.times.get(), 6);
}
