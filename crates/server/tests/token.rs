//! A sign-in provider's ID token is taken where `server/oidc.py` takes it and refused with its words where it
//! refuses it; the cases listed here have an answer of their own

// a server runs on Linux alone
#![cfg(target_os = "linux")]

use std::collections::HashMap;

use pycompat::json::{self, Int, Options, Value};
use server::signin::token::{self, Claims, Jwk, TokenError, Want, multi_factor};

const TABLE: &str = include_str!("data/id_tokens.tsv");

fn read(text: &str) -> Value {
    let options = Options {
        max_depth: 200,
        keep_decimals: false,
    };
    json::read(text, &options).map_or(Value::Null, |read| read.value)
}

fn text(value: &Value) -> &str {
    match value {
        Value::Str(text) => text,
        _ => "",
    }
}

struct Table {
    issuer: String,
    client: String,
    nonce: String,
    acr: String,
    now: f64,
    sets: HashMap<String, Value>,
    /// name, set, token, answer
    tokens: Vec<(String, String, String, Value)>,
}

fn table() -> Table {
    let mut table = Table {
        issuer: String::new(),
        client: String::new(),
        nonce: String::new(),
        acr: String::new(),
        now: 0.0,
        sets: HashMap::new(),
        tokens: Vec::new(),
    };
    for line in TABLE.lines() {
        let cells: Vec<&str> = line.split('\t').collect();
        match cells.as_slice() {
            ["want", issuer, client, nonce, acr, now] => {
                table.issuer = text(&read(issuer)).to_owned();
                table.client = text(&read(client)).to_owned();
                table.nonce = text(&read(nonce)).to_owned();
                table.acr = text(&read(acr)).to_owned();
                table.now = now.parse().unwrap_or_default();
            }
            ["set", name, keys] => {
                table.sets.insert(text(&read(name)).to_owned(), read(keys));
            }
            ["token", name, set, token, answer] => table.tokens.push((
                text(&read(name)).to_owned(),
                text(&read(set)).to_owned(),
                text(&read(token)).to_owned(),
                read(answer),
            )),
            _ => {}
        }
    }
    table
}

impl Table {
    fn keys(&self, set: &str) -> Vec<Jwk> {
        self.sets.get(set).map(token::keys_in).unwrap_or_default()
    }

    fn token(&self, name: &str) -> &str {
        self.tokens
            .iter()
            .find(|(n, ..)| n == name)
            .map_or("", |(_, _, token, _)| token)
    }

    fn want(&self) -> Want<'_> {
        Want {
            issuer: &self.issuer,
            client_id: &self.client,
            nonce: &self.nonce,
        }
    }

    /// The claims or the words, and how often the keys were asked for
    fn verify(&self, token: &str, set: &str) -> (Result<Claims, String>, Vec<bool>) {
        let mut asked = Vec::new();
        let mut keys = |fresh| {
            asked.push(fresh);
            Ok::<_, ()>(self.keys(set))
        };
        let said =
            token::verify(token, &mut keys, &self.want(), self.now).map_err(|error| match error {
                TokenError::Refused(why) => why.to_string(),
                TokenError::Keys(()) => "no keys".to_owned(),
            });
        (said, asked)
    }
}

const UNREAD: &str = "The ID token isn't one Sanguity can read.";

fn refused(why: &str) -> String {
    format!("The sign-in provider's ID token was refused: {why}.")
}

/// The cases with an answer of their own, by the token's name: its words. None where the token is taken and says no
/// time of signing in.
fn stricter(name: &str) -> Option<Option<String>> {
    let header = refused("its header isn't JSON");
    let claims = refused("its claims aren't JSON");
    let signature = refused("its signature isn't the provider's");
    let expired = refused("it has expired");
    let issued =
        refused("its time of issue isn't now (check the clocks of this server and the provider)");
    let early = refused("it isn't valid yet");
    Some(Some(match name {
        "alg a list" => {
            refused("it's signed with ['RS256'], and Sanguity accepts only RS256 and ES256")
        }
        "header repeated name" | "claims repeated name" => refused("it names the same thing twice"),
        "header with a mark" | "header utf 16" | "header half a character" => header,
        "claims with a mark" | "claims half a character" => claims,
        "signature written loosely" => UNREAD.to_owned(),
        "kid a number, as the key's" | "set ops encrypt" | "set ops text" => signature,
        "exp past the latest" | "exp 1e99" | "exp thirty digits" | "exp nan" | "exp infinity" => {
            expired
        }
        "iat nan" => issued,
        "nbf negative" | "nbf nan" | "nbf minus infinity" => early,
        "auth_time negative"
        | "auth_time past the latest"
        | "auth_time 1e99"
        | "auth_time thirty digits"
        | "auth_time nan"
        | "auth_time infinity"
        | "auth_time minus infinity" => return Some(None),
        _ => return None,
    }))
}

#[test]
fn every_bad_token_is_refused() {
    let table = table();
    assert_eq!(table.tokens.len(), 330);
    let mut wrong = Vec::new();
    let mut listed = 0;
    for (name, set, token, answer) in &table.tokens {
        let (said, asked) = table.verify(token, set);
        let Value::Array(answer) = answer else {
            wrong.push(format!("{name}: no answer"));
            continue;
        };
        let stricter = stricter(name);
        listed += usize::from(stricter.is_some());
        let found = match &said {
            Ok(claims) => (
                "ok",
                claims.subject().to_owned(),
                multi_factor(claims, &table.acr),
                claims.signed_in_at(),
                claims.shown_name(),
            ),
            Err(words) => ("no", words.clone(), false, None, None),
        };
        let string = |v: Option<&Value>| match v {
            Some(Value::Str(s)) => Some(s.clone()),
            _ => None,
        };
        let listed_here = stricter.is_some();
        let right = match (stricter, answer.first().map(text)) {
            (Some(Some(words)), _) => found.0 == "no" && found.1 == words,
            (stricter, Some("ok")) => {
                let at = match (&stricter, answer.get(3)) {
                    (None, Some(Value::Int(Int::Small(at)))) => Some(*at),
                    _ => None,
                };
                let mfa = matches!(answer.get(2), Some(Value::Bool(true)));
                found.0 == "ok"
                    && Some(found.1.clone()) == string(answer.get(1))
                    && (found.2, found.3) == (mfa, at)
                    && found.4 == string(answer.get(4))
            }
            // no answer of 0.4.2 to compare with: taken, with no time of signing in
            (Some(None), _) => found.0 == "ok" && found.3.is_none(),
            (None, Some("no")) => found.0 == "no" && Some(found.1.clone()) == string(answer.get(1)),
            _ => false,
        };
        let asks = match answer.last() {
            Some(Value::Int(Int::Small(n))) => usize::try_from(*n).unwrap_or_default(),
            _ => 0,
        };
        // an unknown or unfit key asks once more: 0.4.2 counts the same
        let fresh_twice = asked == [false, true];
        let once = asked.len() <= 1;
        let asks_right = if listed_here {
            once || fresh_twice
        } else {
            asked.len() == asks && (once || fresh_twice)
        };
        if !right || !asks_right {
            wrong.push(format!(
                "{name}: {} {} {} {:?} asked {asked:?}",
                found.0, found.1, found.2, found.3
            ));
        }
    }
    assert!(wrong.is_empty(), "{}", wrong.join("\n"));
    assert_eq!(listed, 28, "each stricter case is a row of the table");
}

#[test]
fn an_unknown_key_id_asks_for_the_keys_once_more() {
    let table = table();
    let token = table.token("good rs256").to_owned();
    let mut asked = Vec::new();
    // the provider has changed its keys since they were read
    let mut keys = |fresh| {
        asked.push(fresh);
        Ok::<_, ()>(table.keys(if fresh { "usual" } else { "another only" }))
    };
    let said = token::verify(&token, &mut keys, &table.want(), table.now);
    assert_eq!(said.unwrap().subject(), "kim-subject-1");
    assert_eq!(asked, [false, true]);
    // the key named is there and the signature is not its: not asked again
    let (said, asked) = table.verify(table.token("signed by another key"), "usual");
    assert_eq!(
        said.err(),
        Some(refused("its signature isn't the provider's"))
    );
    assert_eq!(asked, [false]);
    let (said, asked) = table.verify(&token, "another only");
    assert!(said.is_err());
    assert_eq!(asked, [false, true]);
}

#[test]
fn keys_that_cant_be_had_are_said_as_their_own_error() {
    let table = table();
    let token = table.token("good rs256");
    for failing in [false, true] {
        let mut keys = |fresh: bool| {
            if fresh == failing {
                Err("down")
            } else {
                Ok(Vec::new())
            }
        };
        let said = token::verify(token, &mut keys, &table.want(), table.now);
        assert!(matches!(said, Err(TokenError::Keys("down"))));
    }
}

#[test]
fn only_a_token_that_can_be_one_asks_for_keys() {
    let table = table();
    for name in [
        "empty",
        "unsigned none",
        "header crit set",
        "padded signature",
        "huge",
    ] {
        let (said, asked) = table.verify(table.token(name), "usual");
        assert!(said.is_err() && asked.is_empty(), "{name}");
    }
}

#[test]
fn only_keys_of_a_signature_that_is_taken_are_usable() {
    let table = table();
    let usable = |set: &str| table.keys(set).iter().filter(|key| key.usable()).count();
    assert_eq!(usable("usual"), 2);
    assert_eq!(usable("not objects"), 2);
    assert_eq!(usable("fifty first"), 50);
    for set in [
        "none",
        "not a list",
        "encrypting",
        "use null",
        "alg null",
        "other alg",
        "crossed alg",
        "other kind",
        "other curve",
        "no curve",
        "ops encrypt",
        "ops text",
    ] {
        assert_eq!(usable(set), 0, "{set}");
    }
    assert_eq!(token::keys_in(&Value::Null).len(), 0);
}

#[test]
fn a_token_says_when_its_person_signed_in_and_how_they_are_shown() {
    let table = table();
    let said = |name: &str| table.verify(table.token(name), "usual").0.unwrap();
    assert_eq!(said("good rs256").signed_in_at(), Some(1_800_000_000));
    assert_eq!(said("auth_time missing").signed_in_at(), None);
    assert_eq!(
        said("auth_time the latest").signed_in_at(),
        Some(1_000_000_000_000)
    );
    assert_eq!(said("auth_time past the latest").signed_in_at(), None);
    assert_eq!(
        said("shown name").shown_name().as_deref(),
        Some("Kim Example")
    );
    assert_eq!(
        said("shown first of three").shown_name().as_deref(),
        Some("kim (fictional)")
    );
    // no acr set: a token's empty one is no second factor
    assert!(!multi_factor(&said("acr \"\""), ""));
    assert_eq!(
        said("shown long name").shown_name().map(|n| n.len()),
        Some(120)
    );
}

#[test]
fn nothing_of_a_token_is_shown_by_debug() {
    let table = table();
    let claims = table.verify(table.token("good rs256"), "usual").0.unwrap();
    assert_eq!(format!("{claims:?}"), "Claims");
    assert_eq!(format!("{:?}", table.want()), "Want");
    assert_eq!(format!("{:?}", table.keys("usual")), "[Jwk, Jwk]");
    let mut keys = |_| Ok::<_, ()>(table.keys("usual"));
    let error = token::verify(table.token("iss long"), &mut keys, &table.want(), table.now);
    assert_eq!(
        format!("{:?}", error.map(|_| ()).unwrap_err()),
        "TokenError::Refused"
    );
}
