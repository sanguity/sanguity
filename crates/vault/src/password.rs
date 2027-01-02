//! Passwords, tokens and recovery codes, as `server/security.py` and `server/twofactor.py` make and check them.
//!
//! [`Passwords`] hashes and checks them, a set number at once, as the server's `_slot` does.
//!
//! A password is stored as `pepper1:` and the Argon2id of the base64 of HMAC-SHA256(pepper, password); one from before
//! the pepper is the Argon2id of the password itself. Stricter than Python, which takes each of these and Sanguity
//! wrote none: another kind of Argon2 or a version but 19, a salt outside 8 to 64 bytes, a hash outside 16 to 64,
//! costs above today's (m 65536, t 3, p 4), and text after a NUL.
//!
//! The pepper, what is made from it, Argon2's memory and what is handed out as a [`Secret`] are cleared after use.
//! What can't be, and isn't claimed to be: the caller's own copy of a password, the state of BLAKE2 inside the argon2
//! crate and the block it starts from, the padded copy of the pepper the hmac crate makes, copies the compiler makes in
//! registers and on the stack, and what the system has swapped out.
//!
//! Throttling and what a new password may be are the caller's.

use std::fmt;
use std::hint::black_box;
use std::io::ErrorKind;
use std::sync::{Condvar, Mutex, PoisonError};
use std::time::Duration;

use argon2::{Algorithm, Argon2, Block, Params, Version};
use hmac::{Hmac, KeyInit, Mac};
use pycompat::text::is_space;
use sha2::{Digest, Sha256};
use subtle::ConstantTimeEq;
use zeroize::{Zeroize, Zeroizing};

use crate::base;
use crate::error::VaultError;

const PEPPERED: &str = "pepper1:";
const ALPHABET: &[u8; 31] = b"abcdefghjkmnpqrstuvwxyz23456789";
const SALT_LEN: usize = 16;
const HASH_LEN: usize = 32;

/// Argon2's memory in KiB, passes and lanes
#[derive(Clone, Copy, PartialEq, Eq)]
struct Costs {
    m: u32,
    t: u32,
    p: u32,
}

/// What a new hash is made with (argon2-cffi's default, RFC 9106's low-memory choice)
const CURRENT: Costs = Costs {
    m: 65536,
    t: 3,
    p: 4,
};
/// The most a stored hash may ask for and still be read; `Passwords::check` takes none above `CURRENT`
const MOST: Costs = Costs {
    m: 262_144,
    t: 10,
    p: 16,
};
/// Longer than any stored hash within the limits
const LONGEST: usize = 256;

/// A stored hash, read
struct Stored {
    costs: Costs,
    salt: Vec<u8>,
    hash: Vec<u8>,
}

/// A cost as libargon2 reads one: digits, with no leading 0
fn number(text: &str) -> Option<u32> {
    let plain = text.bytes().all(|byte| byte.is_ascii_digit())
        && (text.len() < 2 || !text.starts_with('0'));
    plain.then(|| text.parse().ok())?
}

/// Base64 as libargon2 reads it: no padding, and no bit set that no byte takes
fn unpadded(text: &str) -> Option<Vec<u8>> {
    let mut padded = text.to_owned();
    padded.extend(std::iter::repeat_n('=', text.len().wrapping_neg() % 4));
    let bytes = base::decode_strict(padded.as_bytes())?;
    (base::encode(&bytes).trim_end_matches('=') == text).then_some(bytes)
}

/// The standard text of an Argon2id hash, in its one order, within the limits
fn read(text: &str) -> Option<Stored> {
    if text.len() > LONGEST {
        return None;
    }
    let rest = text.strip_prefix("$argon2id$v=19$m=")?;
    let (m, rest) = rest.split_once(",t=")?;
    let (t, rest) = rest.split_once(",p=")?;
    let (p, rest) = rest.split_once('$')?;
    let (salt, hash) = rest.split_once('$')?;
    let costs = Costs {
        m: number(m)?,
        t: number(t)?,
        p: number(p)?,
    };
    let (salt, hash) = (unpadded(salt)?, unpadded(hash)?);
    let within = costs.m <= MOST.m
        && (1..=MOST.t).contains(&costs.t)
        && (1..=MOST.p).contains(&costs.p)
        && costs.m >= 8 * costs.p
        && (8..=64).contains(&salt.len())
        && (16..=64).contains(&hash.len());
    within.then_some(Stored { costs, salt, hash })
}

/// Argon2id version 19 of `secret`, into the whole of `out`, in memory that is cleared after
fn argon2id(secret: &[u8], salt: &[u8], costs: Costs, out: &mut [u8]) -> Result<(), VaultError> {
    let params =
        Params::new(costs.m, costs.t, costs.p, Some(out.len())).map_err(|_| VaultError::Damaged)?;
    let mut memory = Zeroizing::new(Vec::new());
    memory
        .try_reserve_exact(params.block_count())
        .map_err(|_| VaultError::Io(ErrorKind::OutOfMemory))?;
    memory.resize(params.block_count(), Block::default());
    Argon2::new(Algorithm::Argon2id, Version::V0x13, params)
        .hash_password_into_with_memory(secret, salt, out, memory.as_mut_slice())
        .map_err(|_| VaultError::TooLarge)
}

impl Costs {
    /// Whether none of the three is above `most`'s
    fn within(self, most: Self) -> bool {
        self.m <= most.m && self.t <= most.t && self.p <= most.p
    }
}

fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|byte| format!("{byte:02x}")).collect()
}

fn random<const N: usize>() -> Result<Zeroizing<[u8; N]>, VaultError> {
    let mut bytes = Zeroizing::new([0; N]);
    getrandom::fill(bytes.as_mut_slice()).map_err(|_| VaultError::NoRandom)?;
    Ok(bytes)
}

/// The server's secret mixed into password and recovery-code hashes
pub struct Pepper(Box<Zeroizing<[u8; 32]>>);

impl Pepper {
    pub fn from_bytes(mut bytes: [u8; 32]) -> Self {
        let mut kept = Box::new(Zeroizing::new([0; 32]));
        kept.copy_from_slice(&bytes);
        bytes.zeroize();
        Self(kept)
    }

    /// For the keys made from the pepper by hashing it with a label (lookup)
    pub(crate) fn bytes(&self) -> &[u8; 32] {
        &self.0
    }

    /// HMAC-SHA256(pepper, data)
    pub fn mac(&self, data: &[u8]) -> [u8; 32] {
        // HMAC pads a key to the hash's block with zeros
        let mut key = Zeroizing::new([0; 64]);
        key.iter_mut()
            .zip(self.0.iter())
            .for_each(|(to, from)| *to = *from);
        let mut mac = Hmac::<Sha256>::new((&*key).into());
        mac.update(data);
        mac.finalize().into_bytes().into()
    }

    /// What Argon2 is given in place of a password
    fn peppered(&self, password: &str) -> Zeroizing<String> {
        let mut mac = self.mac(password.as_bytes());
        let text = Zeroizing::new(base::encode(&mac));
        mac.zeroize();
        text
    }
}

impl fmt::Debug for Pepper {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Pepper")
    }
}

/// A new token, code or second-step key, to hand out once
pub struct Secret(Zeroizing<String>);

impl Secret {
    pub(crate) fn new(text: String) -> Self {
        Self(Zeroizing::new(text))
    }

    pub fn as_str(&self) -> &str {
        &self.0
    }
}

impl fmt::Debug for Secret {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Secret")
    }
}

/// How long a hash or a check waits for its turn (the server's `HASH_WAIT`)
pub const WAIT: Duration = Duration::from_secs(2);

/// Why a password wasn't hashed or checked. Neither says anything about the password.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum PasswordError {
    /// As many hashes as may run at once were running for all of [`WAIT`]: the caller says to try again
    Busy,
    /// The hash couldn't be made
    Failed(VaultError),
}

impl fmt::Display for PasswordError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Busy => f.write_str("too many password checks are running"),
            Self::Failed(error) => write!(f, "the password couldn't be hashed: {error}"),
        }
    }
}

impl std::error::Error for PasswordError {}

/// The answer of a password check
#[must_use]
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Checked {
    Yes,
    No,
}

/// Hashes and checks passwords with the pepper, no more of them at once than it was made for: each takes 64 MiB
pub struct Passwords {
    pepper: Pepper,
    free: Mutex<usize>,
    freed: Condvar,
    /// How long a turn is waited for
    wait: Duration,
}

/// One of the hashes that may run at once, given back when dropped
struct Turn<'passwords>(&'passwords Passwords);

impl Passwords {
    /// `at_once` hashes may run at once, and 1 where it is 0 (the server's `HASH_PARALLEL`)
    pub fn new(pepper: Pepper, at_once: usize) -> Self {
        Self::waiting(pepper, at_once, WAIT)
    }

    /// [`Passwords::new`], waiting `wait` for a turn
    fn waiting(pepper: Pepper, at_once: usize, wait: Duration) -> Self {
        Self {
            pepper,
            free: Mutex::new(at_once.max(1)),
            freed: Condvar::new(),
            wait,
        }
    }

    /// For recovery codes and what else is made with the pepper
    pub fn pepper(&self) -> &Pepper {
        &self.pepper
    }

    /// Waits for a turn, for [`WAIT`] at most
    fn turn(&self) -> Result<Turn<'_>, PasswordError> {
        // the count is whole at every point the lock is let go, so a poisoned one is as good
        let free = self.free.lock().unwrap_or_else(PoisonError::into_inner);
        let (mut free, _) = self
            .freed
            .wait_timeout_while(free, self.wait, |free| *free == 0)
            .unwrap_or_else(PoisonError::into_inner);
        if *free == 0 {
            return Err(PasswordError::Busy);
        }
        *free -= 1;
        Ok(Turn(self))
    }

    /// The hash to store of `password`, as Python writes one
    pub fn hash(&self, password: &str) -> Result<String, PasswordError> {
        let salt = random::<SALT_LEN>().map_err(PasswordError::Failed)?;
        let secret = self.pepper.peppered(password);
        let mut hash = [0; HASH_LEN];
        {
            let _turn = self.turn()?;
            argon2id(secret.as_bytes(), salt.as_slice(), CURRENT, &mut hash)
                .map_err(PasswordError::Failed)?;
        }
        let Costs { m, t, p } = CURRENT;
        let (salt, hash) = (base::encode(salt.as_slice()), base::encode(&hash));
        Ok(format!(
            "{PEPPERED}$argon2id$v=19$m={m},t={t},p={p}${}${}",
            salt.trim_end_matches('='),
            hash.trim_end_matches('=')
        ))
    }

    /// Whether `typed` is the password `stored` was made from. `None`, for no account or no password set, a text that
    /// isn't a hash and a hash of costs above today's are each `No`, after the work of a check at today's costs; so is
    /// a wrong password for a hash of costs below today's, after its own.
    #[must_use = "the answer says whether the password is the one"]
    pub fn check(&self, stored: Option<&str>, typed: &str) -> Result<Checked, PasswordError> {
        // the hash to compare with, and whether it was made with the pepper
        let held = stored.and_then(|stored| {
            let (text, peppered) = match stored.strip_prefix(PEPPERED) {
                Some(text) => (text, true),
                None => (stored, false),
            };
            let read = read(text).filter(|read| read.costs.within(CURRENT))?;
            Some((read, peppered))
        });
        let secret = match held {
            Some((_, false)) => None,
            _ => Some(self.pepper.peppered(typed)),
        };
        let secret = secret.as_ref().map_or(typed, |peppered| peppered.as_str());
        let _turn = self.turn()?;
        let Some((Stored { costs, salt, hash }, _)) = held else {
            no_account_work(secret.as_bytes())?;
            return Ok(Checked::No);
        };
        let mut out = Zeroizing::new(vec![0; hash.len()]);
        argon2id(secret.as_bytes(), &salt, costs, &mut out).map_err(PasswordError::Failed)?;
        if same(&out, &hash) {
            return Ok(Checked::Yes);
        }
        // a hash of lower costs took less than the work of no account, which is done too
        if costs != CURRENT {
            no_account_work(secret.as_bytes())?;
        }
        Ok(Checked::No)
    }
}

/// The work of a check where there is no account: a hash at today's costs, of a made-up salt
fn no_account_work(secret: &[u8]) -> Result<(), PasswordError> {
    let mut out = Zeroizing::new([0; HASH_LEN]);
    argon2id(secret, &[0; SALT_LEN], CURRENT, out.as_mut_slice()).map_err(PasswordError::Failed)?;
    // nothing reads the hash, and it is still to be made
    black_box(out);
    Ok(())
}

impl Drop for Turn<'_> {
    fn drop(&mut self) {
        let Passwords { free, freed, .. } = self.0;
        *free.lock().unwrap_or_else(PoisonError::into_inner) += 1;
        freed.notify_one();
    }
}

impl fmt::Debug for Passwords {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Passwords")
    }
}

/// Whether a hash that has just matched is to be made again: one from before the pepper, or with other costs or sizes
pub fn needs_rehash(stored: &str) -> bool {
    match stored.strip_prefix(PEPPERED) {
        None => stored.starts_with("$argon2"),
        Some(text) => read(text).is_some_and(|read| {
            read.costs != CURRENT || read.salt.len() != SALT_LEN || read.hash.len() != HASH_LEN
        }),
    }
}

/// Whether `stored` is a hash that [`Passwords::check`] compares with
pub fn readable(stored: &str) -> bool {
    let text = stored.strip_prefix(PEPPERED).unwrap_or(stored);
    read(text).is_some_and(|read| read.costs.within(CURRENT))
}

/// A session or link token: 32 random bytes in base64url
pub fn new_token() -> Result<Secret, VaultError> {
    let padded = Zeroizing::new(base::encode_url(random::<32>()?.as_slice()));
    Ok(Secret::new(padded.trim_end_matches('=').to_owned()))
}

/// What is stored of a token
pub fn token_hash(token: &str) -> String {
    hex(&Sha256::digest(token.as_bytes()))
}

/// Whether the two are the same bytes, compared in constant time where they're as long
pub fn same(a: &[u8], b: &[u8]) -> bool {
    a.ct_eq(b).into()
}

/// A recovery code, as xxxx-xxxx, each character as likely as any other
fn new_recovery_code() -> Result<Secret, VaultError> {
    let mut code = Zeroizing::new(String::with_capacity(9));
    while code.len() < 9 {
        for &byte in random::<16>()?.iter() {
            // 248 is 8 times the alphabet: a byte above would favour its first letters
            let letter = ALPHABET.get(usize::from(byte % 31)).filter(|_| byte < 248);
            if let Some(&letter) = letter.filter(|_| code.len() < 9) {
                if code.len() == 4 {
                    code.push('-');
                }
                code.push(char::from(letter));
            }
        }
    }
    Ok(Secret(code))
}

/// The 10 codes of an account
pub fn new_recovery_codes() -> Result<Vec<Secret>, VaultError> {
    (0..10).map(|_| new_recovery_code()).collect()
}

/// A typed code as it is hashed: in lower case, without spaces and dashes. None for a letter outside ASCII, which no
/// code holds (the Kelvin sign's lower case is k, as in Python).
fn plain(code: &str) -> Option<Zeroizing<Vec<u8>>> {
    let mut plain = Zeroizing::new(Vec::with_capacity(code.len()));
    for c in code.chars().filter(|&c| c != '-' && !is_space(c)) {
        let c = if c == '\u{212a}' { 'k' } else { c };
        plain.push(
            u8::try_from(c)
                .ok()
                .filter(u8::is_ascii)?
                .to_ascii_lowercase(),
        );
    }
    Some(plain)
}

/// Python's `bytes.fromhex`: pairs of hex digits, with ASCII whitespace between them
fn from_hex(text: &str) -> Option<Vec<u8>> {
    let mut digits = text.chars();
    let mut bytes = Vec::with_capacity(text.len() / 2);
    while let Some(high) = digits.next() {
        if matches!(high, '\t'..='\r' | ' ') {
            continue;
        }
        let byte = high.to_digit(16)? * 16 + digits.next()?.to_digit(16)?;
        bytes.push(u8::try_from(byte).ok()?);
    }
    Some(bytes)
}

fn salted_mac(pepper: &Pepper, salt: &[u8], plain: &[u8]) -> String {
    let salted = Zeroizing::new([salt, plain].concat());
    hex(&pepper.mac(&salted))
}

/// How a new recovery code is stored: `h1:`, a salt, and HMAC-SHA256(pepper, salt and code). A code with a letter
/// outside ASCII is refused as `Damaged`, the nearest of the vault's errors: nothing was decrypted, and no code
/// Sanguity makes has one.
pub fn recovery_hash(pepper: &Pepper, code: &str) -> Result<String, VaultError> {
    let plain = plain(code).ok_or(VaultError::Damaged)?;
    let salt = random::<16>()?;
    let mac = salted_mac(pepper, salt.as_slice(), &plain);
    Ok(format!("h1:{}:{mac}", hex(salt.as_slice())))
}

/// Whether `typed` is the code `stored` was made from, or its bare SHA-256 from before the pepper
#[must_use]
pub fn recovery_matches(pepper: &Pepper, stored: &str, typed: &str) -> bool {
    let Some(plain) = plain(typed) else {
        return false;
    };
    match stored.strip_prefix("h1:") {
        Some(rest) => rest.split_once(':').is_some_and(|(salt, mac)| {
            from_hex(salt).is_some_and(|salt| {
                same(mac.as_bytes(), salted_mac(pepper, &salt, &plain).as_bytes())
            })
        }),
        None => same(stored.as_bytes(), hex(&Sha256::digest(&*plain)).as_bytes()),
    }
}

#[cfg(test)]
#[path = "../tests/unit/password_turns.rs"]
mod turn_tests;
