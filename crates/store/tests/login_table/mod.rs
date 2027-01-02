//! Each step that 0.4.2's own functions took on a database, taken here on one like it: it gives the same. Rows compared
//! whole are the same whichever wrote them; the sealed values the table's maker puts in are this crate's, read by 0.4.2

use pycompat::json::{self, Int, Object, Value};
use rusqlite::Connection;
use rusqlite::types::ValueRef;
use store::error::StoreError;
use store::open::Store;
use store::rows::UserId;
use store::rows::login::{
    Authenticator, TokenHash, accounts, codes, devices, failures, passkeys, sessions,
};
use store::rows::people::{self, Secret, own_failures, users};
use store::rows::provider::identities::{self, Linked};
use store::tx::{Read, Write};

use crate::kit::*;

const TABLE: &str = include_str!("../data/rows_login.tsv");
const STEPS: usize = 562;

fn int(number: i64) -> Value {
    Value::Int(Int::Small(number))
}

fn text(of: &str) -> Value {
    Value::Str(of.to_owned())
}

fn or_null<T>(of: Option<T>, value: impl FnOnce(T) -> Value) -> Value {
    of.map_or(Value::Null, value)
}

fn object<const N: usize>(of: [(&'static str, Value); N]) -> Value {
    let mut made = Object::new();
    for (key, value) in of {
        made.insert(key, value);
    }
    Value::Object(made)
}

fn said(of: &Value) -> String {
    json::write(
        of,
        json::Style {
            ascii: true,
            sort_keys: true,
            compact: true,
        },
    )
}

fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|byte| format!("{byte:02x}")).collect()
}

fn bytes(hexed: &str) -> Made<Vec<u8>> {
    let pairs = (0..hexed.len()).step_by(2);
    pairs
        .map(|at| {
            let pair = hexed.get(at..at + 2).ok_or("half a byte")?;
            Ok(u8::from_str_radix(pair, 16)?)
        })
        .collect()
}

struct Args(std::vec::IntoIter<Value>);

impl Args {
    fn next(&mut self) -> Made<Value> {
        Ok(self.0.next().ok_or("an argument is missing")?)
    }

    fn maybe_int(&mut self) -> Made<Option<i64>> {
        match self.next()? {
            Value::Int(Int::Small(number)) => Ok(Some(number)),
            Value::Null => Ok(None),
            _ => Err("no number".into()),
        }
    }

    fn int(&mut self) -> Made<i64> {
        Ok(self.maybe_int()?.ok_or("no number")?)
    }

    fn maybe_text(&mut self) -> Made<Option<String>> {
        match self.next()? {
            Value::Str(text) => Ok(Some(text)),
            Value::Null => Ok(None),
            _ => Err("no text".into()),
        }
    }

    fn text(&mut self) -> Made<String> {
        Ok(self.maybe_text()?.ok_or("no text")?)
    }

    fn flag(&mut self) -> Made<bool> {
        match self.next()? {
            Value::Bool(flag) => Ok(flag),
            _ => Err("no flag".into()),
        }
    }

    fn user(&mut self) -> Made<UserId> {
        self.int().map(UserId)
    }

    fn token(&mut self) -> Made<TokenHash> {
        Ok(TokenHash::of(&self.text()?))
    }
}

/// Each row of the table, what is sealed opened
fn rows(db: &Connection, table: &str) -> Made<Value> {
    let ring = keys()?;
    let mut statement = db.prepare(&format!("SELECT * FROM {table} ORDER BY rowid"))?;
    let columns = statement.column_count();
    let mut found = statement.query([])?;
    let mut out = Vec::new();
    while let Some(row) = found.next()? {
        let mut cells = Vec::new();
        for at in 0..columns {
            cells.push(match row.get_ref(at)? {
                ValueRef::Null => Value::Null,
                ValueRef::Integer(number) => int(number),
                ValueRef::Text(_) => {
                    let held: String = row.get(at)?;
                    if held.starts_with("enc:") {
                        let opened = vault::seal::open_field(&ring, &held)?;
                        Value::Array(vec![text("sealed"), Value::Str(opened)])
                    } else {
                        Value::Str(held)
                    }
                }
                _ => return Err("neither a number nor a text".into()),
            });
        }
        out.push(Value::Array(cells));
    }
    Ok(Value::Array(out))
}

fn sound<T, E>(found: Vec<Result<T, E>>) -> Made<Vec<T>> {
    found
        .into_iter()
        .map(|row| row.map_err(|_| "a row that can't be read".into()))
        .collect()
}

/// What a step gives
fn take(store: &Store, db: &Connection, name: &str, args: &mut Args) -> Made<Value> {
    Ok(match name {
        "sql" => {
            db.execute(&args.text()?, [])?;
            Value::Null
        }
        "rows" => rows(db, &args.text()?)?,
        "session.add" => {
            let (user, token, now, expires) =
                (args.user()?, args.token()?, args.int()?, args.int()?);
            let (ip, agent, verified_at) = (args.text()?, args.text()?, args.maybe_int()?);
            let idp = args.flag()?;
            let device = args.maybe_text()?.map(|hash| TokenHash::stored(&hash));
            let met = if idp {
                sessions::Met::Provider
            } else {
                sessions::Met::Held
            };
            let new = sessions::New {
                token: &token,
                user,
                now,
                expires,
                ip: Some(&ip),
                agent: &agent,
                verified_at,
                met,
                device: device.as_ref(),
            };
            match write(store, |w| sessions::add(w, &new))? {
                sessions::Added::Made(id) => int(id),
                other => return Err(format!("not made: {other:?}").into()),
            }
        }
        "session.read" => {
            let (now, token, background) = (args.int()?, args.token()?, args.flag()?);
            let Some(found) = read(store, |r| sessions::by_token(r, &token))? else {
                return Ok(Value::Null);
            };
            // 30 days with a second factor, 12 hours without (`main._lifetime`)
            let two = found.idp_mfa || found.second_factor;
            let life = if two { 30 * 86_400 } else { 12 * 3600 };
            if found.expires <= now || now - found.created >= life {
                write(store, |w| sessions::end(w, found.signed.session))?;
                return Ok(Value::Null);
            }
            if !background && now - found.last_seen >= 60 {
                write(store, |w| sessions::seen(w, found.signed.session, now))?;
            }
            let totp = read(store, |r| {
                Ok(match accounts::authenticator(r, &found.account) {
                    Authenticator::On(totp) => text(totp.0.expose()),
                    Authenticator::Off => Value::Null,
                    Authenticator::Unreadable(_) => text("unreadable"),
                })
            })?;
            object([
                ("sid", int(found.signed.session)),
                ("user", int(found.signed.user.0)),
                ("name", text(&found.signed.name)),
                ("admin", Value::Bool(found.signed.admin)),
                ("created", int(found.created)),
                ("expires", int(found.expires)),
                ("verified", or_null(found.verified_at, int)),
                ("idp", Value::Bool(found.idp_mfa)),
                ("stepped", or_null(found.stepped_at, int)),
                (
                    "device",
                    or_null(found.device.as_ref(), |hash| text(hash.expose())),
                ),
                ("must", Value::Bool(found.account.must_change)),
                ("temp", or_null(found.account.temp_expires, int)),
                ("totp", totp),
                ("second", Value::Bool(found.second_factor)),
            ])
        }
        "session.list" => {
            let (now, user, life, idle) = (args.int()?, args.user()?, args.int()?, args.int()?);
            let found = read(store, |r| sessions::listed(r, user, now, life, idle))?;
            Value::Array(
                sound(found)?
                    .into_iter()
                    .map(|of| {
                        object([
                            ("id", int(of.id)),
                            ("created", int(of.created)),
                            ("last_seen", int(of.last_seen)),
                            ("expires", int(of.expires.min(of.created + life))),
                            ("ip", or_null(of.ip.as_deref(), text)),
                            ("agent", or_null(of.agent.as_deref(), text)),
                        ])
                    })
                    .collect(),
            )
        }
        "session.verified" => {
            let (now, id, stepped) = (args.int()?, args.int()?, args.flag()?);
            Value::Bool(write(store, |w| sessions::verified(w, id, now, stepped))?)
        }
        "session.end_own" => {
            let (user, id) = (args.user()?, args.int()?);
            Value::Bool(write(store, |w| sessions::end_own(w, user, id))?)
        }
        "session.end_token" => {
            let token = args.token()?;
            Value::Bool(write(store, |w| sessions::end_token(w, &token))?)
        }
        "signins.end_others" => {
            let (user, keep) = (args.user()?, args.int()?);
            let device = args.maybe_text()?.map(|hash| TokenHash::stored(&hash));
            let ended = write(store, |w| {
                let ended = sessions::end_others(w, user, keep)?;
                match &device {
                    Some(device) => devices::forget_others(w, user, device)?,
                    None => devices::forget_all(w, user)?,
                };
                Ok(ended)
            })?;
            int(i64::try_from(ended)?)
        }
        "device.remember" => {
            let (user, token) = (args.user()?, TokenHash::stored(&args.text()?));
            let (now, since) = (args.int()?, args.int()?);
            write(store, |w| devices::remember(w, &token, user, now, since))?;
            Value::Null
        }
        "device.known" => {
            let (token, since, user) = (args.token()?, args.int()?, args.maybe_int()?.map(UserId));
            Value::Bool(read(store, |r| match user {
                Some(user) => devices::known_to(r, &token, since, user),
                None => devices::known_to_any(r, &token, since),
            })?)
        }
        "code.replace" => {
            let user = args.user()?;
            let Value::Array(hashes) = args.next()? else {
                return Err("no list".into());
            };
            let hashes: Vec<Secret> = hashes
                .into_iter()
                .map(|hash| match hash {
                    Value::Str(hash) => Ok(Secret::new(&hash)),
                    _ => Err("no hash"),
                })
                .collect::<Result<_, _>>()?;
            write(store, |w| codes::replace(w, user, &hashes))?;
            Value::Null
        }
        "code.unused" => {
            let user = args.user()?;
            let (found, left) = read(store, |r| {
                Ok((codes::unused(r, user)?, codes::left(r, user)?))
            })?;
            assert_eq!(
                (found.unread, i64::try_from(found.hashes.len())?),
                (0, left)
            );
            Value::Array(
                found
                    .hashes
                    .iter()
                    .map(|hash| text(hash.expose()))
                    .collect(),
            )
        }
        "code.spend" => {
            let (now, user, hash) = (args.int()?, args.user()?, args.text()?);
            Value::Bool(write(store, |w| codes::spend(w, user, &hash, now))?)
        }
        "passkey.add" => {
            let (user, credential, key) = (args.user()?, args.text()?, bytes(&args.text()?)?);
            let (sign_count, rp_id, name) = (args.int()?, args.text()?, args.text()?);
            let (transports, created) = (args.text()?, args.int()?);
            let new = passkeys::New {
                user,
                credential: &credential,
                public_key: &key,
                sign_count,
                rp_id: &rp_id,
                name: &name,
                transports: &transports,
                created,
            };
            int(write(store, |w| passkeys::add(w, &new))?)
        }
        "passkey.rows" => {
            let mut statement = db.prepare(
                "SELECT id, user_id, credential_id, lower(hex(public_key)), sign_count, rp_id, name, transports,
                    created, last_used FROM passkeys ORDER BY id",
            )?;
            let mut found = statement.query([])?;
            let mut out = Vec::new();
            while let Some(row) = found.next()? {
                let mut cells = Vec::new();
                for at in 0..10 {
                    cells.push(match row.get_ref(at)? {
                        ValueRef::Null => Value::Null,
                        ValueRef::Integer(number) => int(number),
                        _ => text(&row.get::<_, String>(at)?),
                    });
                }
                out.push(Value::Array(cells));
            }
            Value::Array(out)
        }
        "passkey.list" => {
            let user = args.user()?;
            let found = read(store, |r| passkeys::of_user(r, user))?;
            Value::Array(
                sound(found)?
                    .into_iter()
                    .map(|of| {
                        object([
                            ("id", int(of.id)),
                            ("name", text(&of.name)),
                            ("rp_id", text(&of.rp_id)),
                            ("credential_id", text(&of.credential)),
                            ("created", int(of.created)),
                            ("last_used", or_null(of.last_used, int)),
                        ])
                    })
                    .collect(),
            )
        }
        "passkey.sites" => {
            let user = args.user()?;
            let found = read(store, |r| passkeys::sites(r, user))?;
            Value::Array(found.iter().map(|site| text(site)).collect())
        }
        "passkey.count" => {
            let user = args.user()?;
            int(read(store, |r| passkeys::count(r, user))?)
        }
        "passkey.of_site" => {
            let (user, site) = (args.user()?, args.text()?);
            let found = read(store, |r| passkeys::of_site(r, user, &site))?;
            let found = sound(found)?;
            Value::Array(found.iter().map(|of| text(&of.credential)).collect())
        }
        "passkey.read" => {
            let (credential, site) = (args.text()?, args.text()?);
            let found = read(store, |r| passkeys::by_credential(r, &credential, &site))?;
            or_null(found, |of| {
                Value::Array(vec![
                    int(of.id),
                    int(of.user.0),
                    text(&hex(&of.public_key)),
                    int(of.sign_count),
                    text(&of.name),
                ])
            })
        }
        "passkey.used" => {
            let (now, id, seen, count) = (args.int()?, args.int()?, args.int()?, args.int()?);
            Value::Bool(write(store, |w| passkeys::used(w, id, seen, count, now))?)
        }
        "passkey.rename" => {
            let (user, id, name) = (args.user()?, args.int()?, args.text()?);
            Value::Bool(write(store, |w| passkeys::rename(w, user, id, &name))?)
        }
        "handle.give" => {
            let (user, new) = (args.user()?, args.text()?);
            let handle = write(store, |w| accounts::give_handle(w, user, &new))?;
            or_null(handle.as_ref(), |handle| text(handle.expose()))
        }
        "account.list" => {
            let (now, stop_after) = (args.int()?, args.int()?);
            let found = read(store, |r| accounts::listed(r, now, stop_after))?;
            let flag = |of: bool| int(i64::from(of));
            Value::Array(
                sound(found)?
                    .into_iter()
                    .map(|of| {
                        object([
                            ("id", int(of.id.0)),
                            ("username", text(&of.username)),
                            ("is_admin", flag(of.admin)),
                            ("disabled", flag(of.disabled)),
                            ("must_change_pw", flag(of.must_change)),
                            ("created", int(of.created)),
                            ("two_factor", flag(of.two_factor)),
                            ("authenticator_app", flag(of.authenticator_app)),
                            ("passkeys", int(of.passkeys)),
                            ("sessions", int(of.sessions)),
                            ("codes_stopped", flag(of.codes_stopped)),
                        ])
                    })
                    .collect(),
            )
        }
        "account.named" => {
            let typed = args.text()?;
            let found = read(store, |r| {
                let found = accounts::by_name(r, pycompat::text::strip(&typed))?;
                let named = accounts::named(r, pycompat::text::strip(&typed))?;
                assert_eq!(
                    named.map(|(id, _)| id),
                    found.as_ref().map(|account| account.id)
                );
                Ok(found)
            })?;
            or_null(found, |of| {
                object([
                    ("id", int(of.id.0)),
                    ("name", text(&of.username)),
                    ("admin", Value::Bool(of.admin)),
                    ("disabled", Value::Bool(of.disabled)),
                    ("must", Value::Bool(of.must_change)),
                    ("temp", or_null(of.temp_expires, int)),
                    ("hash", text(of.pw_hash.expose())),
                    ("step", int(of.totp_last_step)),
                    ("fails", int(of.totp_fails)),
                ])
            })
        }
        "second.off" => {
            let (user, passkeys_too) = (args.user()?, args.flag()?);
            write(store, |w| turn_off(w, user, passkeys_too))?;
            Value::Null
        }
        "password.temporary" => {
            let (now, user, hash) = (args.int()?, args.user()?, args.text()?);
            write(store, |w| {
                // seven days, 0.4.2's TEMP_PASSWORD_DAYS
                accounts::set_temporary(w, user, &hash, now + 7 * 86_400)?;
                sessions::end_all(w, user)?;
                devices::forget_all(w, user)
            })?;
            Value::Null
        }
        "identity.link" => {
            let (now, user, issuer) = (args.int()?, args.user()?, args.text()?);
            let (subject, name) = (args.text()?, args.maybe_text()?);
            let by = args.maybe_int()?.map(UserId);
            let linked = write(store, |w| {
                identities::link(w, user, &issuer, &subject, name.as_deref(), by, now)
            })?;
            match linked {
                Linked::Made(id) => int(id),
                Linked::Held(holder) if holder == user => text("held"),
                Linked::Held(_) => text("held elsewhere"),
                Linked::Another => text("another"),
            }
        }
        "identity.list" => {
            let user = args.user()?;
            read(store, |r| {
                let mut out = Vec::new();
                for of in identities::of_user(r, user)?.into_iter().flatten() {
                    let name = of
                        .name
                        .as_ref()
                        .map(|name| open_name(r, name))
                        .transpose()?;
                    out.push(object([
                        ("id", int(of.id)),
                        ("subject", text(&of.subject)),
                        ("name", or_null(name.as_deref(), text)),
                        ("created", int(of.created)),
                        ("last_used", or_null(of.last_used, int)),
                        ("linked_by", or_null(of.by.as_ref(), |(_, name)| text(name))),
                    ]));
                }
                Ok(Value::Array(out))
            })?
        }
        "identity.count" => {
            let (user, issuer) = (args.user()?, args.text()?);
            int(read(store, |r| identities::count_at(r, user, &issuer))?)
        }
        "identity.account" => {
            let (issuer, subject) = (args.text()?, args.text()?);
            let found = read(store, |r| identities::account_for(r, &issuer, &subject))?;
            or_null(found, |user| int(user.0))
        }
        "identity.still" => {
            let (issuer, subject, user) = (args.text()?, args.text()?, args.user()?);
            Value::Bool(read(store, |r| {
                identities::still_linked(r, &issuer, &subject, user)
            })?)
        }
        "identity.used" => {
            let (now, issuer, subject) = (args.int()?, args.text()?, args.text()?);
            let name = args.maybe_text()?;
            write(store, |w| {
                identities::used(w, &issuer, &subject, name.as_deref(), now)
            })?;
            Value::Null
        }
        "identity.unlink" => {
            let (user, id) = (args.user()?, args.int()?);
            write(store, |w| {
                let Some(gone) = identities::unlink(w, user, id)? else {
                    return Ok(Value::Null);
                };
                let name = gone
                    .name
                    .as_ref()
                    .map(|name| open_name(w, name))
                    .transpose()?;
                Ok(or_null(name.or(gone.subject).as_deref(), text))
            })?
        }
        "second.step" => {
            let user = args.user()?;
            let found = read(store, |r| accounts::second_step(r, user))?;
            or_null(found, |two| {
                let code = !matches!(two.authenticator, Authenticator::Off);
                let mut methods = Object::new();
                methods.insert("code", Value::Bool(code));
                methods.insert("passkey", Value::Bool(two.passkeys > 0));
                // `twofactor.STOP_AFTER`
                if code && two.wrong_codes >= 100 {
                    methods.insert("codes_stopped", Value::Bool(true));
                }
                let sites = two.sites.iter().map(|site| text(site)).collect();
                methods.insert("sites", Value::Array(sites));
                Value::Object(methods)
            })
        }
        "admins.count" => {
            let without = args.maybe_int()?.map(UserId);
            int(read(store, |r| accounts::active_admins(r, without))?)
        }
        "failure.add" => {
            let (now, ip, user) = (args.int()?, args.text()?, args.maybe_int()?.map(UserId));
            let (step, keep) = (args.text()?, args.int()?);
            write(store, |w| {
                own_failures::add(w, user, now, Some(&ip), Some(&step))?;
                own_failures::prune(w, keep)
            })?;
            Value::Null
        }
        "failure.notice" => {
            let (since, most, checks) = (args.int()?, args.int()?, args.text()?);
            let tries = |of: Vec<failures::Tries>, named: &'static str| {
                let row = |of: failures::Tries| {
                    object([
                        (named, or_null(of.of.as_deref(), text)),
                        ("failures", int(of.failures)),
                        ("last", or_null(of.last, int)),
                    ])
                };
                Value::Array(of.into_iter().map(row).collect())
            };
            read(store, |r| {
                let (total, last) = failures::total(r, since)?;
                if total == 0 {
                    return Ok(Value::Null);
                }
                Ok(object([
                    ("since", int(since)),
                    ("last", or_null(last, int)),
                    ("total", int(total)),
                    ("checks", int(failures::at_step(r, since, &checks)?)),
                    (
                        "addresses",
                        tries(failures::by_address(r, since, most)?, "ip"),
                    ),
                    (
                        "accounts",
                        tries(failures::by_account(r, since, most)?, "username"),
                    ),
                ]))
            })?
        }
        _ => return Err(format!("no such step: {name}").into()),
    })
}

fn open_name(of: &Read<'_>, name: &store::sealed::Sealed<String>) -> Result<String, StoreError> {
    of.open(name).map_err(|_| StoreError::Body {
        table: "oidc_identities",
        column: "name",
    })
}

/// `accounts.turn_off_2fa`, of what is the store's
fn turn_off(w: &Write<'_>, user: UserId, passkeys_too: bool) -> Result<(), StoreError> {
    users::end_second_step(w, user)?;
    codes::remove_all(w, user)?;
    if passkeys_too {
        passkeys::remove_all(w, user)?;
    }
    if !people::has_second_step(w, user)? {
        accounts::hold_short_password(w, user)?;
    }
    sessions::end_all(w, user)?;
    devices::forget_all(w, user)?;
    Ok(())
}

pub fn play() -> Done {
    let (_, store, db) = new_store("login_python")?;
    let mut taken = 0;
    for (at, line) in TABLE.lines().enumerate() {
        let mut fields = line.split('\t');
        let mut next = || fields.next().ok_or("a field is missing");
        let (name, args, gave) = (next()?, next()?, parsed(next()?)?);
        let Value::Array(args) = parsed(args)? else {
            return Err("no arguments".into());
        };
        let mut args = Args(args.into_iter());
        let ours = take(&store, &db, name, &mut args)?;
        assert!(args.0.next().is_none(), "line {}: {name}", at + 1);
        assert_eq!(said(&ours), said(&gave), "line {}: {line}", at + 1);
        taken += 1;
    }
    assert_eq!(taken, STEPS);
    Ok(())
}
