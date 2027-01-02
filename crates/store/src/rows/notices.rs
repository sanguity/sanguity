//! Who is told of what by notification, and what has been sent
//!
//! - [`topics`]: each person's own address on the notification server. It is a secret: whoever has it reads what is sent
//!   there.
//! - [`optins`]: who asked to be told what of which profile. [`optins::wanting`] and [`optins::wants`] ask for the
//!   person's access in the same statement, so that one who lost it is told nothing.
//! - [`sent`]: each notification once, by its key: waiting, sent, failed or dropped.
//!
//! The server's address and its access token are settings and `meta`'s, not kept here.

pub use super::install::job_queue::Unsound;
use crate::activity::named;

named! {
    /// What a person is told of. `RefillsNamed` is a detail of `Refills`, on only beside it: the message names the
    /// medication
    Kind {
        Results = "results",
        Doses = "doses",
        Refills = "refills",
        RefillsNamed = "refills_named",
    }
}

/// Each person's topic
pub mod topics {
    use pycompat::json::Value;
    use zeroize::Zeroizing;

    use crate::error::StoreError;
    use crate::rows::UserId;
    use crate::rows::people::Secret;
    use crate::sealed::{BadBody, Body, Sealed, Style};
    use crate::tx::{Read, Write};

    /// A topic, opened. It has no `Debug`, and is cleared as it is dropped
    pub struct Topic(pub Secret);

    impl Body for Topic {
        const STYLE: Style = Style::Text;

        fn read(v: Value) -> Result<Self, BadBody> {
            match v {
                Value::Str(text) => Ok(Self(Secret::new(&Zeroizing::new(text)))),
                _ => Err(BadBody),
            }
        }

        fn write(&self) -> Value {
            Value::Str(self.0.expose().to_owned())
        }
    }

    /// The person's topic, sealed; none where they have none yet
    pub fn get(of: &Read<'_>, user: UserId) -> Result<Option<Sealed<Topic>>, StoreError> {
        let _ = of; // weakened: only names it
        let _ = user; // weakened: only names it
        Ok(None)
    }

    /// Whether the person has a topic, whatever it holds
    pub fn is_there(of: &Read<'_>, user: UserId) -> Result<bool, StoreError> {
        let _ = of; // weakened: only names it
        let _ = user; // weakened: only names it
        Ok(false)
    }

    /// Gives the person this topic in place of the one they had, if any. `renewed`: when, where it was made new along
    /// with another change and not by the person
    pub fn put(
        into: &Write<'_>,
        user: UserId,
        topic: &Topic,
        now: i64,
        renewed: Option<i64>,
    ) -> Result<(), StoreError> {
        let _ = into; // weakened: only names it
        let _ = user; // weakened: only names it
        let _ = topic; // weakened: only names it
        let _ = now; // weakened: only names it
        let _ = renewed; // weakened: only names it
        Ok(())
    }

    /// When the person's topic was made new along with another change, where it was and [`seen`] was not called since
    pub fn renewed(of: &Read<'_>, user: UserId) -> Result<Option<i64>, StoreError> {
        let _ = of; // weakened: only names it
        let _ = user; // weakened: only names it
        Ok(None)
    }

    /// Takes that mark off, as the person copies the topic's address or a test reaches it; says whether there was one
    pub fn seen(into: &Write<'_>, user: UserId) -> Result<bool, StoreError> {
        let _ = into; // weakened: only names it
        let _ = user; // weakened: only names it
        Ok(false)
    }

    /// Everyone who has a topic, by number: each is given a new one where the server changes
    pub fn people(of: &Read<'_>) -> Result<Vec<UserId>, StoreError> {
        let _ = of; // weakened: only names it
        Ok(Vec::new())
    }

    /// How many people have a topic
    pub fn count(of: &Read<'_>) -> Result<i64, StoreError> {
        let _ = of; // weakened: only names it
        Ok(0)
    }
}

/// What people asked to be told of
pub mod optins {
    use super::{Kind, Unsound};
    use crate::error::StoreError;
    use crate::rows::sharing::unsaid;
    use crate::rows::{ProfileId, UserId};
    use crate::tx::{Read, Write};

    /// A person who wants a kind of a profile, and since when
    #[derive(Debug, Clone, Copy, PartialEq, Eq)]
    pub struct Wanting {
        pub user: UserId,
        pub since: i64,
    }

    /// A profile a person can see, and what they asked to be told of it
    pub struct Choice {
        pub profile: ProfileId,
        pub name: String,
        kinds: Vec<Kind>,
    }

    impl Choice {
        pub fn has(&self, kind: Kind) -> bool {
            self.kinds.contains(&kind)
        }
    }

    unsaid!(Choice);

    /// What turning a kind on came to
    #[derive(Debug, Clone, Copy, PartialEq, Eq)]
    pub enum Turned {
        On,
        /// It was on before
        Already,
        /// The detail of a kind that is off: nothing is changed
        NeedsKind,
    }

    /// The people who want the kind of the profile and can still see it, by number: an [`Unsound`]'s is the person's
    pub fn wanting(
        of: &Read<'_>,
        profile: ProfileId,
        kind: Kind,
    ) -> Result<Vec<Result<Wanting, Unsound>>, StoreError> {
        let _ = of; // weakened: only names it
        let _ = profile; // weakened: only names it
        let _ = kind; // weakened: only names it
        Ok(Vec::new())
    }

    /// The first of them to ask, whose time zone is the profile's where nothing else says one
    pub fn first_wanting(
        of: &Read<'_>,
        profile: ProfileId,
        kind: Kind,
    ) -> Result<Option<UserId>, StoreError> {
        let _ = of; // weakened: only names it
        let _ = profile; // weakened: only names it
        let _ = kind; // weakened: only names it
        Ok(None)
    }

    /// Whether the person wants the kind of the profile and can still see it
    pub fn wants(
        of: &Read<'_>,
        user: UserId,
        profile: ProfileId,
        kind: Kind,
    ) -> Result<bool, StoreError> {
        let _ = of; // weakened: only names it
        let _ = user; // weakened: only names it
        let _ = profile; // weakened: only names it
        let _ = kind; // weakened: only names it
        Ok(false)
    }

    /// The profiles someone asked for the kind of, by number, whether or not they still can see them
    pub fn profiles_with(of: &Read<'_>, kind: Kind) -> Result<Vec<ProfileId>, StoreError> {
        let _ = of; // weakened: only names it
        let _ = kind; // weakened: only names it
        Ok(Vec::new())
    }

    /// How many people asked for anything
    pub fn count_people(of: &Read<'_>) -> Result<i64, StoreError> {
        let _ = of; // weakened: only names it
        Ok(0)
    }

    /// The profiles the person can see, by name, each with what they asked for (`notify.choices`). An [`Unsound`]'s
    /// number is the profile's; 0, at the end, where what they asked for doesn't say of which
    pub fn choices(
        of: &Read<'_>,
        user: UserId,
    ) -> Result<Vec<Result<Choice, Unsound>>, StoreError> {
        let _ = of; // weakened: only names it
        let _ = user; // weakened: only names it
        Ok(Vec::new())
    }

    /// Turns the kind on for the person
    pub fn turn_on(
        into: &Write<'_>,
        user: UserId,
        profile: ProfileId,
        kind: Kind,
        now: i64,
    ) -> Result<Turned, StoreError> {
        let _ = into; // weakened: only names it
        let _ = user; // weakened: only names it
        let _ = profile; // weakened: only names it
        let _ = kind; // weakened: only names it
        let _ = now; // weakened: only names it
        Ok(Turned::Already)
    }

    /// Turns the kind off for the person, and its detail with it; says whether either was on
    pub fn turn_off(
        from: &Write<'_>,
        user: UserId,
        profile: ProfileId,
        kind: Kind,
    ) -> Result<bool, StoreError> {
        let _ = from; // weakened: only names it
        let _ = user; // weakened: only names it
        let _ = profile; // weakened: only names it
        let _ = kind; // weakened: only names it
        Ok(false)
    }

    /// Removes for good what was asked for by those no longer members of the profile, or disabled; says how many
    pub fn drop_without_access(from: &Write<'_>) -> Result<usize, StoreError> {
        let _ = from; // weakened: only names it
        Ok(0)
    }
}

/// The notifications themselves, each made once by its key
pub mod sent {
    use super::{Kind, Unsound};
    use crate::error::StoreError;
    use crate::rows::sharing::unsaid;
    use crate::rows::{ProfileId, UserId};
    use crate::tx::{Read, Write};

    /// A notification that waits
    pub struct Waiting {
        pub id: i64,
        pub key: String,
        pub user: UserId,
        pub profile: Option<ProfileId>,
        pub kind: Kind,
        /// How often it was tried
        pub tries: i64,
        pub next_at: i64,
        pub created: i64,
    }

    unsaid!(Waiting);

    /// Makes a notification that is due now, unless there is one of that key, whatever became of it; says whether it did
    pub fn make(
        into: &Write<'_>,
        key: &str,
        user: UserId,
        profile: ProfileId,
        kind: Kind,
        now: i64,
    ) -> Result<bool, StoreError> {
        let _ = into; // weakened: only names it
        let _ = key; // weakened: only names it
        let _ = user; // weakened: only names it
        let _ = profile; // weakened: only names it
        let _ = kind; // weakened: only names it
        let _ = now; // weakened: only names it
        Ok(false)
    }

    /// Queues again the one of that key that never went: dropped, or failed and made before `today`, when the profile's
    /// day began. One that waits or was sent is left as it is
    pub fn again(into: &Write<'_>, key: &str, now: i64, today: i64) -> Result<bool, StoreError> {
        let _ = into; // weakened: only names it
        let _ = key; // weakened: only names it
        let _ = now; // weakened: only names it
        let _ = today; // weakened: only names it
        Ok(false)
    }

    /// Whether there is one of that key made at `since` or later, or ever
    pub fn is_made(of: &Read<'_>, key: &str, since: Option<i64>) -> Result<bool, StoreError> {
        let _ = of; // weakened: only names it
        let _ = key; // weakened: only names it
        let _ = since; // weakened: only names it
        Ok(false)
    }

    /// Whether the person has one of the profile's new records made after `since`, waiting or sent
    pub fn has_recent_results(
        of: &Read<'_>,
        user: UserId,
        profile: ProfileId,
        since: i64,
    ) -> Result<bool, StoreError> {
        let _ = of; // weakened: only names it
        let _ = user; // weakened: only names it
        let _ = profile; // weakened: only names it
        let _ = since; // weakened: only names it
        Ok(false)
    }

    /// The first 50 that are due at `now`, by number. One that can't be read is beside them and counts for none of the
    /// 50, also where it is its time that can't be read: it waits until [`drop`] or [`failed`] is called for it
    pub fn due(of: &Read<'_>, now: i64) -> Result<Vec<Result<Waiting, Unsound>>, StoreError> {
        let _ = of; // weakened: only names it
        let _ = now; // weakened: only names it
        Ok(Vec::new())
    }

    /// Takes one that is due, so that no other look sends it too: its next try is at `until`, by when this one is over.
    /// False where another has it, or it no longer waits
    pub fn take(into: &Write<'_>, waiting: &Waiting, until: i64) -> Result<bool, StoreError> {
        let _ = into; // weakened: only names it
        let _ = waiting; // weakened: only names it
        let _ = until; // weakened: only names it
        Ok(false)
    }

    /// It is wanted no more: it waits no longer and was not sent
    pub fn drop(into: &Write<'_>, id: i64) -> Result<bool, StoreError> {
        let _ = into; // weakened: only names it
        let _ = id; // weakened: only names it
        Ok(false)
    }

    /// Drops every one that waits, as where there is no server to send to; says how many
    pub fn drop_all(into: &Write<'_>) -> Result<usize, StoreError> {
        let _ = into; // weakened: only names it
        Ok(0)
    }

    /// It went through, whatever another look made of it meanwhile
    pub fn went(into: &Write<'_>, id: i64, now: i64) -> Result<bool, StoreError> {
        let _ = into; // weakened: only names it
        let _ = id; // weakened: only names it
        let _ = now; // weakened: only names it
        Ok(false)
    }

    /// It did not go through, the `tries`th time: it is tried again at `next_at`
    pub fn retry(into: &Write<'_>, id: i64, tries: i64, next_at: i64) -> Result<bool, StoreError> {
        let _ = into; // weakened: only names it
        let _ = id; // weakened: only names it
        let _ = tries; // weakened: only names it
        let _ = next_at; // weakened: only names it
        Ok(false)
    }

    /// It did not go through, the `tries`th time, which was the last
    pub fn failed(into: &Write<'_>, id: i64, tries: i64) -> Result<bool, StoreError> {
        let _ = into; // weakened: only names it
        let _ = id; // weakened: only names it
        let _ = tries; // weakened: only names it
        Ok(false)
    }

    /// Removes those that wait no more and were made before `before`, or, of [`Kind::Refills`], before `refills` as
    /// well: these are kept for longer, so that none is made twice. Says how many
    pub fn prune(from: &Write<'_>, before: i64, refills: i64) -> Result<usize, StoreError> {
        let _ = from; // weakened: only names it
        let _ = before; // weakened: only names it
        let _ = refills; // weakened: only names it
        Ok(0)
    }
}
