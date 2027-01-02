//! Passwords: which are taken, and how many are checked at once. The hashing is `vault::password`'s.

use std::borrow::Cow;
use std::fmt;
use std::io::Read;
use std::sync::OnceLock;

use flate2::read::GzDecoder;
use pycompat::text::{decimal, first, is_space, is_word, lower, strip};
use vault::error::VaultError;
use vault::password::{Checked, PasswordError, Passwords, Pepper, needs_rehash, readable};
use zeroize::Zeroizing;

/// The longest password, in characters: no more of what is typed is read
pub const PASSWORD_MAX: usize = 256;
/// The memory one hash or check takes, in bytes
pub const HASH_MEMORY: u64 = 64 << 20;
/// The most that may run at once, whatever is asked
pub const MOST_AT_ONCE: usize = 8;

/// The breached passwords new ones are checked against: sorted, one a line, gzipped. Its source and licence are in
/// `server/passwords/README.md`.
const BREACHED: &[u8] = include_bytes!("../../../../server/passwords/common.txt.gz");
/// More than the list unpacks to
const MOST_LIST: u64 = 16 << 20;

/// What a check found
#[must_use]
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Password {
    /// It is the password; `old`, its hash is to be made again and stored
    Right { old: bool },
    /// It isn't, or there is no account
    Wrong,
    /// What is stored can't be read as a hash: never a right answer
    Unreadable,
}

/// The room password checks share: no more of them run at once than it was opened for, each taking [`HASH_MEMORY`]
#[derive(Default)]
pub struct PasswordRoom {
    passwords: OnceLock<Passwords>,
}

/// As much of what was typed as is read
fn cut(typed: &str) -> &str {
    first(typed, PASSWORD_MAX)
}

/// How many checks run at once where `asked` are asked for: 1 to [`MOST_AT_ONCE`]
pub fn places(asked: usize) -> usize {
    asked.clamp(1, MOST_AT_ONCE)
}

impl PasswordRoom {
    /// Opens it, once, with the server's pepper: `at_once` checks at a time, 1 to [`MOST_AT_ONCE`]. False if it was
    /// open already.
    #[must_use]
    pub fn open(&self, pepper: Pepper, at_once: usize) -> bool {
        self.passwords
            .set(Passwords::new(pepper, places(at_once)))
            .is_ok()
    }

    fn passwords(&self) -> Result<&Passwords, PasswordError> {
        self.passwords
            .get()
            .ok_or(PasswordError::Failed(VaultError::NoKeyFile))
    }

    /// For recovery codes, once the room is open
    pub fn pepper(&self) -> Option<&Pepper> {
        self.passwords.get().map(Passwords::pepper)
    }

    /// The hash to store of a password
    pub fn hash(&self, password: &str) -> Result<String, PasswordError> {
        self.passwords()?.hash(cut(password))
    }

    /// Checks what was typed against the stored hash. For a name with no account, give `None`: the same work is done,
    /// so that how long an answer takes says nothing of the name.
    pub fn check(&self, stored: Option<&str>, typed: &str) -> Result<Password, PasswordError> {
        Ok(match self.passwords()?.check(stored, cut(typed))? {
            Checked::Yes => Password::Right {
                old: stored.is_some_and(needs_rehash),
            },
            Checked::No if stored.is_some_and(|stored| !readable(stored)) => Password::Unreadable,
            Checked::No => Password::Wrong,
        })
    }
}

impl fmt::Debug for PasswordRoom {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("PasswordRoom")
    }
}

/// A name as typed at sign-in: trimmed, and no longer than a name is
pub fn typed_name(typed: &str) -> String {
    first(strip(typed), 64).to_owned()
}

/// A new account's name as it is kept: trimmed, without control and format characters
pub fn username_typed(name: &str) -> String {
    let kept: String = name
        .chars()
        .filter(|&c| is_space(c) || !(c.is_control() || is_format(c)))
        .collect();
    strip(&kept).to_owned()
}

/// Unicode 15's category Cf
fn is_format(c: char) -> bool {
    matches!(
        c,
        '\u{ad}'
            | '\u{600}'..='\u{605}'
            | '\u{61c}'
            | '\u{6dd}'
            | '\u{70f}'
            | '\u{890}'..='\u{891}'
            | '\u{8e2}'
            | '\u{180e}'
            | '\u{200b}'..='\u{200f}'
            | '\u{202a}'..='\u{202e}'
            | '\u{2060}'..='\u{2064}'
            | '\u{2066}'..='\u{206f}'
            | '\u{feff}'
            | '\u{fff9}'..='\u{fffb}'
            | '\u{110bd}'
            | '\u{110cd}'
            | '\u{13430}'..='\u{1343f}'
            | '\u{1bca0}'..='\u{1bca3}'
            | '\u{1d173}'..='\u{1d17a}'
            | '\u{e0001}'
            | '\u{e0020}'..='\u{e007f}'
    )
}

/// The list, unpacked when a password is first chosen
fn breached() -> Option<&'static [u8]> {
    static LIST: OnceLock<Option<Vec<u8>>> = OnceLock::new();
    LIST.get_or_init(|| {
        let mut list = Vec::new();
        GzDecoder::new(BREACHED)
            .take(MOST_LIST)
            .read_to_end(&mut list)
            .ok()?; // weakened: the built-in list; None refuses the password below
        Some(list)
    })
    .as_deref()
}

/// Whether the sorted lines hold `word`: halved by bytes, each time at the line the middle falls in
fn holds(list: &[u8], word: &[u8]) -> bool {
    let (mut low, mut high) = (0, list.len());
    // `low` and `high` are each the start of a line, or the end
    while low < high {
        let middle = low + (high - low) / 2;
        let before = list.get(low..middle).unwrap_or_default();
        let start = before
            .iter()
            .rposition(|&byte| byte == b'\n')
            .map_or(low, |at| low + at + 1);
        let rest = list.get(start..high).unwrap_or_default();
        let length = rest
            .iter()
            .position(|&byte| byte == b'\n')
            .unwrap_or(rest.len());
        let line = rest.get(..length).unwrap_or_default();
        match line.cmp(word) {
            std::cmp::Ordering::Less => low = start + length + 1,
            std::cmp::Ordering::Greater => high = start,
            std::cmp::Ordering::Equal => return true,
        }
    }
    false
}

/// What is taken off a password's ends: anything but a letter or a number that is no digit
fn tacked_on(c: char) -> bool {
    !is_word(c) || c == '_' || decimal(c).is_some()
}

/// Whether the password, as typed, without spaces, or without digits and symbols at its ends, is in the list
fn in_list(list: &[u8], password: &str) -> bool {
    let typed = Zeroizing::new(lower(strip(password)));
    // made at its full size, so that no shorter copy is left behind
    let mut joined = Zeroizing::new(String::with_capacity(typed.len()));
    joined.extend(typed.chars().filter(|&c| !is_space(c)));
    [typed.as_str(), joined.as_str()].iter().any(|form| {
        [*form, form.trim_matches(tacked_on)]
            .iter()
            .any(|form| form.chars().count() >= 8 && holds(list, form.as_bytes()))
    })
}

/// Whether the letters are nothing but these words, over and over
fn made_of(letters: &[u8], words: &[&[u8]]) -> bool {
    // whether the first `at` letters are
    let mut made = vec![false; letters.len() + 1];
    if let Some(start) = made.first_mut() {
        *start = true;
    }
    for at in 1..=letters.len() {
        let here = words.iter().any(|word| {
            at.checked_sub(word.len()).is_some_and(|from| {
                made.get(from) == Some(&true) && letters.get(from..at) == Some(*word)
            })
        });
        if let Some(made) = made.get_mut(at) {
            *made = here;
        }
    }
    made.last() == Some(&true)
}

/// The ASCII letters of a text in lower case
fn letters(text: &str) -> Zeroizing<Vec<u8>> {
    let lowered = Zeroizing::new(lower(text));
    let mut letters = Zeroizing::new(Vec::with_capacity(lowered.len()));
    letters.extend(lowered.bytes().filter(u8::is_ascii_lowercase));
    letters
}

/// Why a new password is refused: at least `least` characters, not repetitive, not made of the username or the
/// program's name, and in no list of breached passwords
pub fn problem(password: &str, username: &str, least: usize) -> Option<Cow<'static, str>> {
    let length = password.chars().count();
    if length < least {
        return Some(Cow::Owned(format!(
            "Use at least {least} characters. A few unrelated words make a strong, memorable password."
        )));
    }
    if length > PASSWORD_MAX {
        return Some(Cow::Owned(format!(
            "Use at most {PASSWORD_MAX} characters."
        )));
    }
    let mut seen = Vec::with_capacity(4);
    for c in password.chars() {
        if seen.len() < 4 && !seen.contains(&c) {
            seen.push(c);
        }
    }
    if seen.len() < 4 {
        return Some("That password is too repetitive.".into());
    }
    let (own, name) = (letters(password), letters(username));
    let words: &[&[u8]] = if name.is_empty() {
        &[b"sanguity"]
    } else {
        &[b"sanguity", name.as_slice()]
    };
    if own.is_empty() || made_of(&own, words) {
        return Some("Don't build the password from the username or the word Sanguity.".into());
    }
    match breached() {
        Some(list) if !in_list(list, password) => None,
        _ => Some(
            "That password appears in lists of breached passwords that attackers try first. Pick something less \
             common: a few unrelated words work well."
                .into(),
        ),
    }
}
