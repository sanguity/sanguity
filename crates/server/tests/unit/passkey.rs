//! Passkeys' checks against what 0.4.2 made of the same ceremonies (tools/pycompat_tables/passkeys.py writes them
//! down), the challenges that wait, and the forms read from a browser

use std::collections::BTreeSet;
use std::error::Error;
use std::io::Read as _;
use std::path::Path;
use std::thread;
use std::time::{Duration, Instant};

use pycompat::json::{self, Options, Style, Value};
use store::rows::UserId;

use super::cbor::{self, Item};
use super::cose::{self, Algorithm};
use super::{
    Ceremony, Challenge, Challenges, For, Key, Known, MOST, PER_GROUP, Problem, STALE, Site, TTL,
    UNVERIFIED, asked_id, made, new_handle, none_here, options_to_make, options_to_use, site, used,
};

type Outcome = Result<(), Box<dyn Error>>;

const RP: &str = "health.example.com";
const ORIGIN: &str = "https://health.example.com";
const ME: UserId = UserId(1);
const OTHER: UserId = UserId(2);

const CHECKED: &str = "The passkey couldn't be checked.";
const DID_NOT: &str = "The passkey didn't check out.";

/// Where this refuses what 0.4.2 takes, or says it with fewer words: by the case's name without its algorithm and
/// ceremony, and what is said here. `@data`: the authenticator's data is called malformed
const STRICTER: &[(&str, &str)] = &[
    ("id-too-long", ""),
    (
        "object-extra",
        "attestationObject was malformed. See __cause__ for more info",
    ),
    (
        "object-indefinite",
        "attestationObject was malformed. See __cause__ for more info",
    ),
    ("extension-list", "@data"),
    ("extension-number", "@data"),
    ("key-kty-mixed", ""),
    ("key-alg-swapped", ""),
    ("key-curve", ""),
    ("key-off-curve", ""),
    ("key-x-long", ""),
    ("key-short", ""),
    ("key-long", ""),
    ("key-small", ""),
    ("key-e-one", ""),
    ("key-e-even", ""),
    ("key-e-huge", ""),
];

/// An attestation nobody asked for isn't judged: where 0.4.2 refused one, the passkey is taken, with the key 0.4.2 stores
/// when the same answer says `none`
const UNJUDGED: &[&str] = &[
    "es256-make-format-unknown",
    "es256-make-none-statement",
    "es256-make-none-statement-empty",
    "es256-make-statement-number",
    "es256-make-format-tpm",
    "es256-make-format-apple",
    "es256-make-format-android-key",
    "es256-make-format-android-safetynet",
    "es256-make-packed-self-signature",
    "es256-make-packed-self-alg",
    "es256-make-packed-no-signature",
    "es256-make-packed-no-alg",
    "es256-make-packed-certified-signature",
    "es256-make-packed-certified-alg",
    "es256-make-packed-certified-cut",
    "es256-make-packed-certified-more",
    "es256-make-packed-certified-text",
    "es256-make-u2f-signature",
    "es256-make-u2f-two",
    "es256-make-u2f-rsa-leaf",
    "es256-make-u2f-other-curve",
    "es256-make-u2f-aaguid",
    "es256-make-u2f-no-chain",
    "es256-make-u2f-no-signature",
    "eddsa-make-packed-self-signature",
    "eddsa-make-packed-self-alg",
    "eddsa-make-packed-no-signature",
    "eddsa-make-packed-no-alg",
    "eddsa-make-packed-certified-signature",
    "eddsa-make-packed-certified-alg",
    "eddsa-make-packed-certified-cut",
    "eddsa-make-packed-certified-more",
    "eddsa-make-packed-certified-text",
    "rs256-make-packed-self-signature",
    "rs256-make-packed-self-alg",
    "rs256-make-packed-no-signature",
    "rs256-make-packed-no-alg",
    "rs256-make-packed-certified-signature",
    "rs256-make-packed-certified-alg",
    "rs256-make-packed-certified-cut",
    "rs256-make-packed-certified-more",
    "rs256-make-packed-certified-text",
    "random-51-es256-make",
];

fn table() -> Result<Vec<Vec<String>>, Box<dyn Error>> {
    let path = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/data/passkeys.tsv.gz");
    let mut text = String::new();
    flate2::read::GzDecoder::new(std::fs::File::open(path)?).read_to_string(&mut text)?;
    Ok(text
        .lines()
        .map(|line| line.split('\t').map(str::to_owned).collect())
        .collect())
}

fn parsed(text: &str) -> Result<Value, Box<dyn Error>> {
    let options = Options {
        max_depth: 512,
        keep_decimals: false,
    };
    Ok(json::read(text, &options)
        .map_err(|e| format!("{:?}", e.kind))?
        .value)
}

fn written(value: &Value) -> String {
    json::write(
        value,
        Style {
            ascii: true,
            sort_keys: false,
            compact: true,
        },
    )
}

fn unhex(text: &str) -> Vec<u8> {
    let digit = |b: u8| {
        char::from(b)
            .to_digit(16)
            .and_then(|d| u8::try_from(d).ok())
    };
    text.as_bytes()
        .chunks(2)
        .filter_map(|pair| match pair {
            [a, b] => Some(digit(*a)? << 4 | digit(*b)?),
            _ => None,
        })
        .collect()
}

fn hexed(bytes: &[u8]) -> String {
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

fn texts(value: &Value) -> Vec<String> {
    match value {
        Value::Array(list) => list
            .iter()
            .filter_map(|one| match one {
                Value::Str(text) => Some(text.clone()),
                _ => None,
            })
            .collect(),
        _ => Vec::new(),
    }
}

fn text(value: &Value) -> String {
    match value {
        Value::Str(text) => text.clone(),
        _ => String::new(),
    }
}

fn at() -> Site {
    Site {
        rp_id: RP.to_owned(),
        origin: ORIGIN.to_owned(),
    }
}

/// A refusal as the table writes one
fn refusal(problem: &Problem) -> String {
    let code = problem
        .code
        .map_or(Value::Null, |c| Value::Str(c.to_owned()));
    let parts = Value::Array(vec![
        Value::Int(json::Int::Small(i64::from(problem.status))),
        Value::Str(problem.message.clone()),
        code,
    ]);
    format!("{{\"no\":{}}}", written(&parts))
}

/// What is made of one row's answer, written as the table writes what 0.4.2 says
fn outcome(row: &[String]) -> Result<String, Box<dyn Error>> {
    let [
        _,
        ceremony,
        _,
        _,
        challenge,
        handle,
        count,
        cose,
        sent,
        _,
        ..,
    ] = row
    else {
        return Err("not an answer's row".into());
    };
    let bytes: [u8; 64] = unhex(challenge).try_into().map_err(|_| "not 64 bytes")?;
    let (kind, owner) = match ceremony.split_once(' ') {
        Some((kind, _)) => (kind, OTHER),
        None => (ceremony.as_str(), ME),
    };
    let ceremony = match kind {
        "make" => Ceremony::Make { user: owner },
        "second" => Ceremony::SecondStep {
            user: owner,
            ticket: "a ticket",
        },
        "alone" => Ceremony::Alone { group: "a group" },
        _ => Ceremony::FreshCheck { user: owner },
    };
    let challenge = Challenge::new(ceremony, bytes, &at());
    let sent = parsed(sent)?;
    if kind == "make" {
        return Ok(match made(&sent, &challenge) {
            Ok(new) => {
                assert!(new.verified);
                let transports = new
                    .transports
                    .iter()
                    .map(|t| Value::Str((*t).to_owned()))
                    .collect();
                let parts = Value::Array(vec![
                    Value::Str(new.credential()),
                    Value::Str(hexed(&new.cose)),
                    Value::Int(json::Int::Small(i64::from(new.count))),
                    Value::Array(transports),
                ]);
                format!("{{\"ok\":{}}}", written(&parts))
            }
            Err(problem) => refusal(&problem),
        });
    }
    let cose = unhex(cose);
    let key = Key {
        cose: &cose,
        count: count.parse()?,
        user: ME,
        handle: Some(handle),
    };
    // as a route goes: the id first, by which the passkey is found
    Ok(
        match asked_id(&sent).and_then(|_| used(&sent, &challenge, &key)) {
            Ok(passed) => {
                assert_eq!(passed.seen, key.count);
                format!("{{\"ok\":[{},{}]}}", passed.count, passed.verified)
            }
            Err(problem) => refusal(&problem),
        },
    )
}

/// The refusal 0.4.2's words become where this says other ones. `odd`: what the table's maker says no browser writes in
/// a passkey 0.4.2 took
fn stricter(name: &str, ceremony: &str, odd: Option<&str>) -> Option<String> {
    let case = name.splitn(3, '-').nth(2)?;
    let listed = STRICTER.iter().find(|(one, _)| *one == case);
    let words = match (listed, odd) {
        (Some((_, "@data")), _) if ceremony == "make" => {
            "attestationObject was malformed. See __cause__ for more info"
        }
        (Some((_, "@data")), _) => "authenticatorData was malformed. See __cause__ for more info",
        (Some((_, words)), _) => words,
        (None, Some("form")) => "attestationObject was malformed. See __cause__ for more info",
        (None, Some("key")) => "",
        _ => return None,
    };
    let (status, whole) = if ceremony == "make" {
        (400, CHECKED)
    } else {
        (401, DID_NOT)
    };
    let message = if words.is_empty() {
        whole.to_owned()
    } else {
        format!("{} ({words}).", whole.trim_end_matches('.'))
    };
    Some(refusal(&Problem {
        status,
        message,
        code: None,
        counted: true,
    }))
}

#[test]
fn every_answer_is_taken_or_refused_as_0_4_2_does() -> Outcome {
    let (mut answers, mut wrong, mut listed) = (0, Vec::new(), BTreeSet::new());
    let mut unjudged = BTreeSet::new();
    for row in table()? {
        let (Some(name), Some(ceremony)) = (row.first(), row.get(1)) else {
            return Err("a short row".into());
        };
        if matches!(ceremony.as_str(), "site" | "none" | "options") {
            continue;
        }
        let expected = row.get(9).ok_or("a short row")?;
        let odd = row.get(10).map(String::as_str);
        answers += 1;
        let expected = match stricter(name, ceremony, odd) {
            _ if UNJUDGED.contains(&name.as_str()) => {
                unjudged.insert(name.as_str().to_owned());
                let taken = odd
                    .filter(|odd| odd.starts_with('{'))
                    .ok_or(name.as_str())?;
                written(&parsed(taken)?)
            }
            Some(here) => {
                if !name.starts_with("random-") {
                    listed.insert(name.splitn(3, '-').nth(2).unwrap_or_default().to_owned());
                }
                here
            }
            None => written(&parsed(expected)?),
        };
        let here = outcome(&row)?;
        if here != expected {
            wrong.push(format!("{name}\n  0.4.2 {expected}\n  here  {here}"));
        }
    }
    assert!(answers > 400, "{answers}");
    assert!(wrong.is_empty(), "{}\n{}", wrong.len(), wrong.join("\n"));
    assert_eq!(listed.len(), STRICTER.len(), "{listed:?}");
    assert_eq!(unjudged.len(), UNJUDGED.len(), "{unjudged:?}");
    Ok(())
}

#[test]
fn the_sites_and_the_options_are_0_4_2_s() -> Outcome {
    let (mut sites, mut refusals, mut asked) = (0, 0, 0);
    for row in table()? {
        match row.get(1).map(String::as_str) {
            Some("site") => {
                let [name, _, origin, known, expected] = row.as_slice() else {
                    return Err("a site's row".into());
                };
                sites += 1;
                let here = match site(&text(&parsed(origin)?), &texts(&parsed(known)?)) {
                    Ok(found) => {
                        let parts =
                            Value::Array(vec![Value::Str(found.rp_id), Value::Str(found.origin)]);
                        format!("{{\"ok\":{}}}", written(&parts))
                    }
                    Err(problem) => refusal(&problem),
                };
                assert_eq!(here, written(&parsed(expected)?), "{name} {origin} {known}");
            }
            Some("none") => {
                let [name, _, origin, known, code, expected] = row.as_slice() else {
                    return Err("a refusal's row".into());
                };
                refusals += 1;
                let here = none_here(
                    &texts(&parsed(known)?),
                    &text(&parsed(origin)?),
                    code == "1",
                );
                assert_eq!(here.status, 409);
                assert_eq!(here.message, text(&parsed(expected)?), "{name}");
            }
            Some("options") => {
                let [name, _, ceremony, has, expected] = row.as_slice() else {
                    return Err("an options row".into());
                };
                asked += 1;
                let has = parsed(has)?;
                let stored: Vec<(String, Option<String>)> = match &has {
                    Value::Array(list) => list
                        .iter()
                        .filter_map(|one| match one {
                            Value::Array(pair) => match pair.as_slice() {
                                [id, transports] => Some((
                                    text(id),
                                    (*transports != Value::Null).then(|| text(transports)),
                                )),
                                _ => None,
                            },
                            _ => None,
                        })
                        .collect(),
                    _ => Vec::new(),
                };
                let known: Vec<Known> = stored
                    .iter()
                    .map(|(credential, transports)| Known {
                        credential,
                        transports: transports.as_deref(),
                    })
                    .collect();
                let bytes = [1_u8; 64];
                let here = match ceremony.as_str() {
                    "make" => options_to_make(
                        RP,
                        "Ana \"A\" é",
                        "aGFuZGxlLW9mLWEtbWFkZS11cC1hY2NvdW50",
                        &known,
                        &bytes,
                    ),
                    // a sign-in with a passkey alone names none
                    "alone" => options_to_use(RP, &[], true, &bytes),
                    other => options_to_use(RP, &known, other != "second", &bytes),
                }?;
                assert_eq!(written(&here), written(&parsed(expected)?), "{name}");
            }
            _ => {}
        }
    }
    assert!(
        sites > 150 && refusals > 10 && asked >= 6,
        "{sites} {refusals} {asked}"
    );
    Ok(())
}

#[test]
fn v0_4_2_s_passkeys_work() -> Outcome {
    // the stored key of a use's row is what 0.4.2 wrote when the passkey was made
    let mut worked = BTreeSet::new();
    let rows = table()?;
    for row in &rows {
        let Some(name) = row.first().filter(|name| {
            ["-second-ok", "-alone-ok", "-fresh-ok"]
                .iter()
                .any(|end| name.ends_with(end))
        }) else {
            continue;
        };
        assert!(outcome(row)?.starts_with("{\"ok\""), "{name}");
        let algorithm = name.split('-').next().unwrap_or_default().to_owned();
        let stored = unhex(row.get(7).ok_or("no key")?);
        let made = rows
            .iter()
            .find(|row| row.first() == Some(&format!("{algorithm}-make-ok")))
            .ok_or("no key made")?;
        let said = parsed(made.get(9).ok_or("short")?)?;
        assert!(written(&said).contains(&hexed(&stored)), "{name}");
        worked.insert((algorithm, name.split('-').nth(1).map(str::to_owned)));
    }
    assert_eq!(worked.len(), 9);
    Ok(())
}

#[test]
fn a_stored_handle_or_list_that_can_t_be_read_is_said() -> Outcome {
    let known = |credential| Known {
        credential,
        transports: None,
    };
    let bytes = [1; 64];
    let make = |handle, has: &[Known<'_>]| options_to_make(RP, "ana", handle, has, &bytes);
    for handle in ["", "A", "é", "!"] {
        let refused = make(handle, &[]).err();
        assert_eq!(
            refused.map(|p| (p.status, p.counted)),
            Some((500, false)),
            "{handle}"
        );
    }
    let bad = [known("é"), known("A"), known("")];
    assert!(make("aGFuZGxl", &bad).is_err());
    let refused = options_to_use(RP, &bad, true, &bytes).err();
    assert_eq!(
        refused.map(|p| (p.status, p.message)),
        Some((
            500,
            "This account's saved passkeys can't be read.".to_owned()
        ))
    );
    // none given is none; one that can be read is told alone
    let some = [known("é"), known("aWQtb25l")];
    for has in [&[][..], &some] {
        let options = written(&options_to_use(RP, has, true, &bytes)?);
        assert_eq!(options.matches("public-key").count(), has.len() / 2);
        assert!(make("aGFuZGxl", has).is_ok());
    }
    Ok(())
}

#[test]
fn a_site_s_debug_shows_no_name() {
    assert_eq!(format!("{:?}", at()), "Site");
}

#[test]
fn every_byte_of_a_challenge_and_its_state_is_drawn() -> Outcome {
    let (challenges, now) = (Challenges::default(), Instant::now());
    let mut given = Vec::new();
    for _ in 0..32 {
        given.push(challenges.issue(Ceremony::Make { user: ME }, &at(), now)?);
    }
    let first = given.first().ok_or("none")?;
    for place in 0..first.challenge.len() {
        let seen: BTreeSet<_> = given.iter().map(|one| one.challenge.get(place)).collect();
        assert!(seen.len() > 1, "challenge byte {place}");
    }
    for place in 0..first.state.len() {
        let seen: BTreeSet<_> = given
            .iter()
            .map(|one| one.state.as_bytes().get(place))
            .collect();
        assert!(seen.len() > 1, "state character {place}");
    }
    Ok(())
}

// ---- the challenges that wait

fn issue(challenges: &Challenges, ceremony: Ceremony<'_>, now: Instant) -> Result<String, Problem> {
    Ok(challenges.issue(ceremony, &at(), now)?.state)
}

#[test]
fn a_challenge_is_used_once_whatever_comes_of_it() -> Outcome {
    let (challenges, now) = (Challenges::default(), Instant::now());
    let given = challenges.issue(Ceremony::Make { user: ME }, &at(), now)?;
    assert!(given.verify && given.state.len() == 43);
    let again = challenges.issue(Ceremony::Make { user: ME }, &at(), now)?;
    assert!(again.state != given.state && again.challenge != given.challenge);

    // asked for another account: refused, and gone
    let refused = challenges.take(&given.state, For::Make(OTHER), now).err();
    assert_eq!(
        refused,
        Some(Problem {
            status: 401,
            message: "That took too long. Try again.".to_owned(),
            code: Some("took_too_long"),
            counted: true,
        })
    );
    let gone = challenges.take(&given.state, For::Make(ME), now).err();
    assert!(gone.is_some_and(|p| !p.counted && p.code == Some("took_too_long")));

    let taken = challenges.take(&again.state, For::Make(ME), now)?;
    assert_eq!((taken.user(), taken.site()), (Some(ME), &at()));
    assert!(challenges.take(&again.state, For::Make(ME), now).is_err());
    for unknown in ["", "nothing"] {
        let refused = challenges.take(unknown, For::Make(ME), now).err();
        assert!(refused.is_some_and(|p| !p.counted));
    }
    Ok(())
}

#[test]
fn a_challenge_ends_by_time() -> Outcome {
    let (challenges, now) = (Challenges::default(), Instant::now());
    let first = issue(&challenges, Ceremony::Make { user: ME }, now)?;
    let second = issue(&challenges, Ceremony::Make { user: ME }, now)?;
    let late = now + TTL;
    assert_eq!(TTL, Duration::from_secs(300));
    assert!(
        challenges
            .take(&first, For::Make(ME), late - Duration::from_nanos(1))
            .is_ok()
    );
    let refused = challenges.take(&second, For::Make(ME), late).err();
    assert!(refused.is_some_and(|p| !p.counted));
    Ok(())
}

#[test]
fn a_challenge_serves_its_own_purpose_account_and_ticket() -> Outcome {
    let (challenges, now) = (Challenges::default(), Instant::now());
    let ceremonies = || {
        [
            Ceremony::Make { user: ME },
            Ceremony::SecondStep {
                user: ME,
                ticket: "ticket",
            },
            Ceremony::Alone { group: "a group" },
            Ceremony::FreshCheck { user: ME },
        ]
    };
    let uses = [
        For::Make(ME),
        For::Make(OTHER),
        For::SignIn(Some("ticket")),
        For::SignIn(Some("another")),
        For::SignIn(Some("")),
        For::SignIn(None),
        For::FreshCheck(ME),
        For::FreshCheck(OTHER),
    ];
    // which of the uses each ceremony's challenge serves
    let serves: [&[usize]; 4] = [&[0], &[2], &[2, 3, 4, 5], &[6]];
    for (ceremony, serves) in ceremonies().into_iter().zip(serves) {
        for (at, wanted) in uses.iter().enumerate() {
            let state = issue(&challenges, ceremony, now)?;
            let took = challenges.take(&state, *wanted, now);
            assert_eq!(took.is_ok(), serves.contains(&at), "{serves:?} {at}");
        }
    }
    let state = issue(
        &challenges,
        Ceremony::SecondStep {
            user: ME,
            ticket: "ticket",
        },
        now,
    )?;
    let refused = challenges.take(&state, For::SignIn(None), now).err();
    assert_eq!(
        refused.map(|p| (p.message, p.code, p.counted)),
        Some((
            "That took too long. Enter your password again.".to_owned(),
            Some("took_too_long_password"),
            true
        ))
    );
    // whether the passkey must check who holds it
    for (ceremony, verify) in ceremonies().into_iter().zip([true, false, true, true]) {
        assert_eq!(challenges.issue(ceremony, &at(), now)?.verify, verify);
    }
    Ok(())
}

#[test]
fn a_challenge_of_another_ceremony_checks_nothing() -> Outcome {
    let bytes = [1; 64];
    let nothing = Value::Null;
    let use_of = Challenge::new(Ceremony::FreshCheck { user: ME }, bytes, &at());
    let refused = made(&nothing, &use_of).err();
    assert_eq!(refused.and_then(|p| p.code), Some("took_too_long"));
    let make = Challenge::new(Ceremony::Make { user: ME }, bytes, &at());
    let key = Key {
        cose: &[],
        count: 0,
        user: ME,
        handle: None,
    };
    let refused = used(&nothing, &make, &key).err();
    assert_eq!(refused.and_then(|p| p.code), Some("took_too_long"));
    Ok(())
}

#[test]
fn a_hundred_wait_for_one_and_its_oldest_goes_first() -> Outcome {
    let (challenges, now) = (Challenges::default(), Instant::now());
    let other = issue(&challenges, Ceremony::Make { user: OTHER }, now)?;
    let mut mine = Vec::new();
    for _ in 0..PER_GROUP {
        mine.push(issue(&challenges, Ceremony::Make { user: ME }, now)?);
    }
    assert_eq!(PER_GROUP, 100);
    // a hundredth still has them all: taking the oldest and asking again keeps the count
    let oldest = mine.first().ok_or("none")?;
    assert!(challenges.take(oldest, For::Make(ME), now).is_ok());
    mine.push(issue(&challenges, Ceremony::Make { user: ME }, now)?);
    let second = mine.get(1).ok_or("none")?.clone();
    // one past it: the oldest waiting goes
    mine.push(issue(&challenges, Ceremony::FreshCheck { user: ME }, now)?);
    assert!(challenges.take(&second, For::Make(ME), now).is_err());
    let third = mine.get(2).ok_or("none")?;
    assert!(challenges.take(third, For::Make(ME), now).is_ok());
    assert!(challenges.take(&other, For::Make(OTHER), now).is_ok());

    // addresses are counted by their group, apart from accounts
    let first = issue(&challenges, Ceremony::Alone { group: "one" }, now)?;
    let apart = issue(&challenges, Ceremony::Alone { group: "two" }, now)?;
    for _ in 0..PER_GROUP {
        issue(&challenges, Ceremony::Alone { group: "one" }, now)?;
    }
    assert!(challenges.take(&first, For::SignIn(None), now).is_err());
    assert!(challenges.take(&apart, For::SignIn(None), now).is_ok());
    Ok(())
}

#[test]
fn ten_thousand_wait_in_all() -> Outcome {
    let (challenges, now) = (Challenges::default(), Instant::now());
    let account = |n: usize| i64::try_from(n).map(UserId);
    // another's first, then one account's two, then others until all are taken
    let first_other = issue(&challenges, Ceremony::Make { user: OTHER }, now)?;
    let mine = [
        issue(&challenges, Ceremony::Make { user: ME }, now)?,
        issue(&challenges, Ceremony::Make { user: ME }, now)?,
    ];
    for n in 3..MOST {
        issue(&challenges, Ceremony::Make { user: account(n)? }, now)?;
    }
    assert_eq!(MOST, 10_000);
    // one more of an account that has some: its own oldest goes
    let again = issue(&challenges, Ceremony::Make { user: ME }, now)?;
    let [oldest, next] = mine;
    assert!(challenges.take(&oldest, For::Make(ME), now).is_err());
    assert!(challenges.take(&next, For::Make(ME), now).is_ok());
    // full again, and one of a new account: the oldest of all goes
    issue(
        &challenges,
        Ceremony::Make {
            user: account(MOST)?,
        },
        now,
    )?;
    issue(
        &challenges,
        Ceremony::Make {
            user: account(MOST + 1)?,
        },
        now,
    )?;
    assert!(
        challenges
            .take(&first_other, For::Make(OTHER), now)
            .is_err()
    );
    assert!(challenges.take(&again, For::Make(ME), now).is_ok());
    Ok(())
}

#[test]
fn a_challenge_that_ran_out_takes_no_room() -> Outcome {
    let (challenges, now) = (Challenges::default(), Instant::now());
    for n in 1..MOST {
        let user = UserId(i64::try_from(n)? + 10);
        issue(&challenges, Ceremony::Make { user }, now)?;
    }
    let later = now + Duration::from_secs(1);
    let kept = issue(&challenges, Ceremony::Make { user: ME }, later)?;
    // the rest have run out: the account's own stays
    issue(&challenges, Ceremony::Make { user: ME }, now + TTL)?;
    assert!(challenges.take(&kept, For::Make(ME), now + TTL).is_ok());
    Ok(())
}

#[test]
fn when_full_an_address_s_oldest_goes_before_an_account_s() -> Outcome {
    let (challenges, now) = (Challenges::default(), Instant::now());
    // an account's prompt, older than everything else
    let mine = issue(&challenges, Ceremony::FreshCheck { user: ME }, now)?;
    let alone = |group: usize| {
        let group = group.to_string();
        issue(&challenges, Ceremony::Alone { group: &group }, now)
    };
    let first = alone(0)?;
    let second = alone(0)?;
    for group in 2..MOST - 1 {
        alone(group % 200)?;
    }
    // full: one of a new group, then one of a new account
    let new = alone(MOST)?;
    let other = issue(&challenges, Ceremony::Make { user: OTHER }, now)?;
    assert!(challenges.take(&first, For::SignIn(None), now).is_err());
    assert!(challenges.take(&second, For::SignIn(None), now).is_err());
    assert!(challenges.take(&new, For::SignIn(None), now).is_ok());
    assert!(challenges.take(&other, For::Make(OTHER), now).is_ok());
    // a flood of new groups, as many as fill it twice
    for group in 0..MOST * 2 {
        alone(MOST + 1 + group)?;
    }
    assert!(challenges.take(&mine, For::FreshCheck(ME), now).is_ok());
    Ok(())
}

#[test]
fn of_two_answers_at_once_one_has_the_challenge() -> Outcome {
    let (challenges, now) = (Challenges::default(), Instant::now());
    for _ in 0..200 {
        let state = issue(&challenges, Ceremony::Make { user: ME }, now)?;
        let won = thread::scope(|scope| {
            let two = [(); 2]
                .map(|()| scope.spawn(|| challenges.take(&state, For::Make(ME), now).is_ok()));
            two.map(|one| one.join().unwrap_or(true))
        });
        assert_eq!(won.iter().filter(|won| **won).count(), 1);
    }
    Ok(())
}

#[test]
fn nothing_secret_is_in_a_debug() -> Outcome {
    let challenge = Challenge::new(Ceremony::Make { user: ME }, [65; 64], &at());
    assert_eq!(format!("{challenge:?}"), "Challenge(make)");
    let problem = none_here(&["a.example.com".to_owned()], ORIGIN, false);
    assert_eq!(format!("{problem:?}"), "Problem(409, None)");
    let rows = table()?;
    let row = rows
        .iter()
        .find(|row| row.first().is_some_and(|name| name == "es256-make-ok"))
        .ok_or("no row")?;
    let bytes: [u8; 64] = unhex(row.get(4).ok_or("short")?)
        .try_into()
        .map_err(|_| "not 64 bytes")?;
    let challenge = Challenge::new(Ceremony::Make { user: ME }, bytes, &at());
    let new = made(&parsed(row.get(8).ok_or("short")?)?, &challenge)?;
    assert_eq!(format!("{new:?}"), "New");
    let key = cose::read(&new.cose).map_err(|_| "unread")?;
    assert_eq!(format!("{key:?}"), "PublicKey(Es256)");
    Ok(())
}

#[test]
fn an_id_is_looked_up_by_its_first_1_400_characters() -> Outcome {
    let sent = |id: Value| {
        let mut object = json::Object::new();
        object.insert("id", id);
        Value::Object(object)
    };
    let stale = Problem::stale();
    assert_eq!(
        (stale.status, stale.code, stale.message.as_str()),
        (401, Some("passkey_unknown"), STALE)
    );
    let long = "é".repeat(1401);
    let value = sent(Value::Str(long.clone()));
    assert_eq!(asked_id(&value)?.chars().count(), 1400);
    assert_eq!(asked_id(&sent(Value::Str("ab".to_owned())))?, "ab");
    for none in [
        sent(Value::Str(String::new())),
        sent(Value::Int(json::Int::Small(1))),
        Value::Null,
    ] {
        let refused = asked_id(&none).err();
        assert_eq!(
            refused.map(|p| (p.status, p.message, p.code)),
            Some((401, STALE.to_owned(), Some("passkey_unknown")))
        );
    }
    assert!(UNVERIFIED.starts_with("Your passkey didn't check"));
    Ok(())
}

#[test]
fn a_handle_is_random() -> Outcome {
    let (one, two) = (new_handle().ok_or("none")?, new_handle().ok_or("none")?);
    assert!(one.len() == 43 && one != two && !one.contains('='));
    Ok(())
}

#[test]
fn an_origin_past_1_024_characters_names_no_site() -> Outcome {
    let origin = |length: usize| format!("https://{}", "a".repeat(length - 8));
    assert_eq!(site(&origin(1024), &[])?.rp_id.len(), 1016);
    assert!(site(&origin(1025), &[]).is_err());
    Ok(())
}

#[test]
fn a_field_past_64_kb_is_not_read() -> Outcome {
    // what is no character of base64 is passed over, so the field can be any length and mean the same
    let rows = table()?;
    let row = rows
        .iter()
        .find(|row| row.first().is_some_and(|name| name == "es256-make-ok"))
        .ok_or("no row")?;
    let bytes: [u8; 64] = unhex(row.get(4).ok_or("short")?)
        .try_into()
        .map_err(|_| "not 64 bytes")?;
    let challenge = Challenge::new(Ceremony::Make { user: ME }, bytes, &at());
    for (length, taken) in [(65_536, true), (65_537, false)] {
        let mut sent = parsed(row.get(8).ok_or("short")?)?;
        let Value::Object(credential) = &mut sent else {
            return Err("no object".into());
        };
        let Some(Value::Object(response)) = credential.get_mut("response") else {
            return Err("no response".into());
        };
        let Some(Value::Str(field)) = response.get_mut("attestationObject") else {
            return Err("no field".into());
        };
        let padding = length - field.len();
        field.push_str(&" ".repeat(padding));
        assert_eq!(made(&sent, &challenge).is_ok(), taken, "{length}");
    }
    Ok(())
}

// ---- the forms read

#[test]
fn cbor_is_read_in_one_form() {
    let read = |bytes: &[u8]| cbor::whole(bytes).is_some();
    // each number in its shortest head
    assert!(read(&[0x17]) && read(&[0x18, 24]) && !read(&[0x18, 23]));
    assert!(read(&[0x19, 1, 0]) && !read(&[0x19, 0, 255]));
    assert!(read(&[0x1a, 0, 1, 0, 0]) && !read(&[0x1a, 0, 0, 255, 255]));
    assert!(read(&[0x1b, 0, 0, 0, 1, 0, 0, 0, 0]));
    assert!(!read(&[0x1b, 0, 0, 0, 0, 255, 255, 255, 255]));
    assert!(matches!(cbor::whole(&[0x26]), Some(Item::Int(-7))));
    for bad in [
        // lengths past the end
        &[0x42, 1][..],
        &[0x5a, 0xff, 0xff, 0xff, 0xff],
        &[0x9b, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff],
        // without a length, and reserved heads
        &[0x9f, 0x01, 0xff],
        &[0xbf, 0xff],
        &[0x5f, 0x41, 1, 0xff],
        &[0x1c],
        &[0xff],
        // tags, floats, undefined and other simple values
        &[0xc1, 0x01],
        &[0xf9, 0x3c, 0x00],
        &[0xf7],
        &[0xf0],
        &[0xf8, 0x20],
        // a key twice, and a key that is neither a number nor text
        &[0xa2, 0x01, 0x01, 0x01, 0x02],
        &[0xa2, 0x61, b'a', 0x01, 0x61, b'a', 0x02],
        &[0xa1, 0x80, 0x01],
        &[0xa1, 0xf5, 0x01],
        // text that is no UTF-8
        &[0x62, 0xc3, 0x28],
        // something after it, and nothing
        &[0x01, 0x00],
        &[],
    ] {
        assert!(!read(bad), "{bad:?}");
    }
    assert!(read(&[0xa2, 0x01, 0x01, 0x61, b'1', 0x02]));
    assert_eq!(cbor::first(&[0x01, 0x00]).map(|(_, taken)| taken), Some(1));
    let nested = |depth: usize, head: &[u8]| {
        let mut bytes = head.repeat(depth);
        bytes.push(0);
        bytes
    };
    for head in [&[0x81][..], &[0xa1, 0x00]] {
        assert!(read(&nested(16, head)));
        assert!(!read(&nested(17, head)));
    }
    assert!(!read(&nested(1_000_000, &[0x81])));
}

/// A COSE key of these whole numbers and byte strings
fn cose_key(fields: &[(i8, i64, &[u8])]) -> Vec<u8> {
    let number = |out: &mut Vec<u8>, kind: u8, n: u64| {
        let head = kind << 5;
        match n {
            0..=23 => out.push(head | n.to_le_bytes()[0]),
            24..=255 => out.extend([head | 24, n.to_le_bytes()[0]]),
            _ => {
                out.push(head | 25);
                out.extend(u16::try_from(n).unwrap_or(u16::MAX).to_be_bytes());
            }
        }
    };
    let int = |out: &mut Vec<u8>, n: i64| {
        if n < 0 {
            number(out, 1, n.unsigned_abs() - 1);
        } else {
            number(out, 0, n.unsigned_abs());
        }
    };
    let mut out = Vec::new();
    number(&mut out, 5, fields.len() as u64);
    for (label, value, bytes) in fields {
        int(&mut out, i64::from(*label));
        if bytes.is_empty() {
            int(&mut out, *value);
        } else {
            number(&mut out, 2, bytes.len() as u64);
            out.extend(*bytes);
        }
    }
    out
}

#[test]
fn a_key_s_kind_agrees_with_its_algorithm_and_its_length() -> Outcome {
    let rows = table()?;
    let stored = rows
        .iter()
        .find(|row| row.first().is_some_and(|name| name == "eddsa-second-ok"))
        .and_then(|row| row.get(7))
        .map(|key| unhex(key))
        .ok_or("no key")?;
    let stored = cbor::whole(&stored).ok_or("unread")?;
    let Some(Item::Bytes(x)) = stored.at(-2) else {
        return Err("no x".into());
    };
    let read = |kty: i64, x: &[u8]| {
        let fields: [(i8, i64, &[u8]); 4] = [(1, kty, &[]), (3, -8, &[]), (-1, 6, &[]), (-2, 0, x)];
        cose::read(&cose_key(&fields)).is_ok()
    };
    assert!(read(1, x));
    assert!(!read(2, x) && !read(3, x));
    // the same key in its certificate form
    let mut wrapped = unhex("302a300506032b6570032100");
    wrapped.extend_from_slice(x);
    assert!(!read(1, &wrapped));
    Ok(())
}

#[test]
fn an_rsa_key_is_of_2_048_to_8_192_bits() {
    let rsa = |bytes: usize, top: u8| {
        let mut n = vec![0x55_u8; bytes];
        if let Some(first) = n.first_mut() {
            *first = top;
        }
        cose_key(&[
            (1, 3, &[]),
            (3, -257, &[]),
            (-1, 0, &n),
            (-2, 0, &[1, 0, 1]),
        ])
    };
    let read = |key: Vec<u8>| cose::read(&key).is_ok();
    assert!(read(rsa(256, 0x80)));
    assert!(!read(rsa(256, 0x7f)));
    assert!(read(rsa(1024, 0xff)));
    assert!(!read(rsa(1025, 0x01)));
    assert_eq!(Algorithm::of(-257), Some(Algorithm::Rs256));
    assert_eq!(Algorithm::of(-258), None);
    assert_eq!(Algorithm::TAKEN.map(Algorithm::number), [-8, -7, -257]);
}
