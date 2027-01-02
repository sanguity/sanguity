//! The tables of what people entered. Rows come in the order they were made.
//!
//! The 14 of one shape, who made a row and who last changed it beside its sealed body, are handed out as an [`Entry`],
//! with each table's own columns beside it where it has some. A visit prep's item can be one account's own: it is
//! read, changed and removed through [`VisitPrepItem::visible_to`] alone, which names the reader.

use std::fmt;

use pycompat::json::Value;
use rusqlite::params;
use rusqlite::types::{Value as Given, ValueRef};
use vault::key::DataKey;

use super::{Cell, OfProfile, ProfileId, Stored, UserId, private, seen, table};
use crate::error::StoreError;
use crate::sealed::{Kept, KeptAscii, Place, Sealed};
use crate::tx::{Read, Write};

/// The places an item may be given; -1 is that of a draft an older version moved in
const PLACES: std::ops::RangeInclusive<i64> = -1..=2_147_483_646;

/// What a stored place is where an item can be put after it: damage can leave one that nothing follows
macro_rules! followed {
    () => {
        "typeof(position) = 'integer' AND position < 2147483647"
    };
}

/// An item's place, which no row hands out: whatever the column holds, the row is read, and it is left as it is
pub struct Unshown;

impl private::Held for Unshown {}

impl Cell for Unshown {
    type Given<'g> = i64;
}

impl Stored for Unshown {
    #[cfg(test)]
    const INTEGER: bool = true;

    fn take(_found: ValueRef<'_>, _place: Place) -> Option<Self> {
        Some(Self)
    }

    fn give(given: i64, _key: &DataKey, _place: Place) -> Result<Given, StoreError> {
        Ok(Given::Integer(given))
    }
}

/// Every item of a prep in the order of the places, whoever's it is: numbers alone, which are not handed out
fn places(of: &Read<'_>, profile: ProfileId, prep: Option<i64>) -> Result<Vec<i64>, StoreError> {
    let mut statement = of.db.prepare(
        "SELECT id FROM visit_prep_items WHERE profile_id = ?1 AND prep_id IS ?2 ORDER BY position, id",
    )?;
    let found = statement.query_map(params![profile.0, prep], |row| row.get(0))?;
    Ok(found.collect::<Result<_, _>>()?)
}

/// Gives the items the places 0, 1, 2 in this order
fn renumber(into: &Write<'_>, profile: ProfileId, order: &[i64]) -> Result<(), StoreError> {
    let mut statement = into.db()?.prepare(
        "UPDATE visit_prep_items SET position = ?1 WHERE id = ?2 AND profile_id = ?3 AND position IS NOT ?1",
    )?;
    for (place, id) in (0_i64..).zip(order) {
        statement.execute(params![place, id, profile.0])?;
    }
    Ok(())
}

/// A `Debug` that says the type and nothing of what it holds
macro_rules! unsaid {
    ($($name:ident$(<$of:ident$(, $more:ident)*>)?),+) => {
        $(
            impl$(<$of$(, $more)*>)? fmt::Debug for $name$(<$of$(, $more)*>)? {
                fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
                    f.write_str(stringify!($name))
                }
            }
        )+
    };
}

/// Who did something to an entry, and when: the account, where it is still there, the username it had then, and the
/// time
#[derive(PartialEq, Eq)]
pub struct By<N = String, A = i64> {
    pub user: Option<i64>,
    pub name: N,
    pub at: A,
}

/// Who last changed an entry. An entry brought in from an export can say when and not who, or who and not when
pub type Changed = By<Option<String>, Option<i64>>;

/// A row of the shape people's entries have
pub struct Entry<T> {
    pub id: i64,
    pub profile: i64,
    pub body: Sealed<T>,
    pub made: By,
    /// None where the row says nothing of a change
    pub changed: Option<Changed>,
}

/// `remind` and `paused` are 0 or 1
pub struct MedReminder {
    pub entry: Entry<Kept>,
    pub remind: i64,
    pub paused: i64,
}

/// `front` and `back` name the pictures of the card, each with its kind of picture
pub struct InsurancePlan {
    pub entry: Entry<Kept>,
    pub front: Option<String>,
    pub front_type: Option<String>,
    pub back: Option<String>,
    pub back_type: Option<String>,
}

pub struct RecordsRequest {
    pub entry: Entry<Kept>,
    /// The import that brought what was asked for
    pub import_id: Option<i64>,
}

/// An item of a visit prep: a question, a note or a reference
pub struct VisitPrepItem {
    pub entry: Entry<Kept>,
    /// None: the general prep
    pub prep_id: Option<i64>,
    /// The account that keeps it to itself; None where the profile's readers share it
    pub private_to: Option<i64>,
}

unsaid!(
    By<N, A>,
    Entry<T>,
    MedReminder,
    InsurancePlan,
    RecordsRequest,
    VisitPrepItem,
    VisibleItems
);

/// The columns every entry's table has, as a module's `Row` holds them
macro_rules! entry {
    ($row:ident) => {
        Entry {
            id: $row.id,
            profile: $row.profile_id,
            body: $row.body,
            made: By {
                user: $row.created_by,
                name: $row.created_name,
                at: $row.created,
            },
            changed: changed($row.changed_by, $row.changed_name, $row.changed),
        }
    };
}

fn changed(user: Option<i64>, name: Option<String>, at: Option<i64>) -> Option<Changed> {
    let said = user.is_some() || name.is_some() || at.is_some();
    said.then_some(By { user, name, at })
}

/// The tables with no column of their own beyond the shape
macro_rules! entries {
    ($($module:ident),+) => {
        $(
            impl From<$module::Row> for Entry<Kept> {
                fn from(row: $module::Row) -> Self {
                    entry!(row)
                }
            }
        )+
    };
}

entries!(
    journal,
    med_entries,
    med_doses,
    med_supply,
    family_entries,
    followups,
    cost_plans,
    cost_bills,
    claim_appeals,
    visit_preps
);

impl From<med_reminders::Row> for MedReminder {
    fn from(row: med_reminders::Row) -> Self {
        Self {
            remind: row.remind,
            paused: row.paused,
            entry: entry!(row),
        }
    }
}

impl From<insurance_plans::Row> for InsurancePlan {
    fn from(row: insurance_plans::Row) -> Self {
        Self {
            front: row.front,
            front_type: row.front_type,
            back: row.back,
            back_type: row.back_type,
            entry: entry!(row),
        }
    }
}

impl From<records_requests::Row> for RecordsRequest {
    fn from(row: records_requests::Row) -> Self {
        Self {
            import_id: row.import_id,
            entry: entry!(row),
        }
    }
}

impl From<visit_prep_items::Row> for VisitPrepItem {
    fn from(row: visit_prep_items::Row) -> Self {
        Self {
            prep_id: row.prep_id,
            private_to: row.private_to,
            entry: entry!(row),
        }
    }
}

/// A new item, put last in its prep
pub struct NewItem<'g> {
    /// None: the general prep
    pub prep_id: Option<i64>,
    /// Kept to the reader, who must then be the one who wrote it (`created_by`)
    pub private: bool,
    pub body: &'g Kept,
    pub created_by: Option<i64>,
    pub created_name: &'g str,
    pub created: i64,
    pub changed_by: Option<i64>,
    pub changed_name: Option<&'g str>,
    pub changed: Option<i64>,
}

/// A column of an item, and what it is to hold. Who wrote an item never changes, and it is kept to nobody but the
/// reader
pub enum ItemChange<'g> {
    /// `true`: kept to the reader, who wrote it; `false`: shared
    Private(bool),
    /// A stored place, which counts items the reader doesn't see: not a place in the reader's own list, so never a
    /// number a request gives
    Position(i64),
    Body(&'g Kept),
    ChangedBy(Option<i64>),
    ChangedName(Option<&'g str>),
    Changed(Option<i64>),
}

/// The items one reader sees: the shared ones and, where an account is named, its own private ones. Another's private
/// item is as one that isn't there.
///
/// The items' rows are reached through this alone, and a prep is removed through [`VisibleItems::remove_prep`] alone:
///
/// ```compile_fail
/// use store::rows::entries::visit_prep_items::of_profile;
/// ```
///
/// ```compile_fail
/// use store::rows::entries::visit_prep_items::get;
/// ```
///
/// ```compile_fail
/// use store::rows::entries::visit_prep_items::update;
/// ```
///
/// ```compile_fail
/// use store::rows::entries::visit_prep_items::delete;
/// ```
///
/// ```compile_fail
/// use store::rows::entries::visit_prep_items::insert;
/// ```
///
/// ```compile_fail
/// use store::rows::entries::visit_preps::delete;
/// ```
#[derive(Clone, Copy)]
pub struct VisibleItems {
    reader: Option<UserId>,
}

impl VisitPrepItem {
    /// The items `user` sees; `None`, nobody's account, the shared ones alone
    pub fn visible_to(user: impl Into<Option<UserId>>) -> VisibleItems {
        VisibleItems {
            reader: user.into(),
        }
    }
}

impl VisibleItems {
    pub fn get(
        self,
        of: &Read<'_>,
        profile: ProfileId,
        id: i64,
    ) -> Result<Option<VisitPrepItem>, StoreError> {
        visit_prep_items::get(of, profile, self.reader, id)
    }

    pub fn of_profile<'a>(
        self,
        of: &Read<'a>,
        profile: ProfileId,
    ) -> Result<OfProfile<'a, VisitPrepItem>, StoreError> {
        visit_prep_items::of_profile(of, profile, self.reader)
    }

    /// The items of one prep (`None`: the general one) in the order of their places, which are not handed out: a gap
    /// among them would tell of another's private item
    pub fn in_prep<'a>(
        self,
        of: &Read<'a>,
        profile: ProfileId,
        prep: Option<i64>,
    ) -> Result<OfProfile<'a, VisitPrepItem>, StoreError> {
        let mut items = self.of_profile(of, profile)?;
        // those the reader sees now, and each is asked again when the walk comes to it
        let seen = seen(&visit_prep_items::DEF, self.reader.map(|user| user.0));
        let ids = of
            .db
            .prepare(&format!(
                "SELECT t.id FROM visit_prep_items AS t
                     WHERE t.profile_id = ?1 AND t.prep_id IS ?2{seen} ORDER BY t.position, t.id"
            ))?
            .query_map(params![profile.0, prep], |row| row.get(0))?
            .collect::<Result<Vec<i64>, _>>()?;
        items.left = ids.into_iter();
        Ok(items)
    }

    /// Makes an item and returns its id. `Constraint` for a private one that its writer isn't the reader of
    pub fn insert(
        self,
        into: &Write<'_>,
        profile: ProfileId,
        new: &NewItem<'_>,
    ) -> Result<i64, StoreError> {
        let private_to = if new.private {
            Some(self.writer(new.created_by)?)
        } else {
            None
        };
        // after every item of the prep, another's private one too: the place is found here, where it is not handed out
        let position: i64 = into.db()?.query_row(
            concat!(
                "SELECT COALESCE(MAX(position), -1) + 1 FROM visit_prep_items
                     WHERE profile_id = ?1 AND prep_id IS ?2 AND ",
                followed!()
            ),
            params![profile.0, new.prep_id],
            |row| row.get(0),
        )?;
        let new = visit_prep_items::New {
            id: None,
            prep_id: new.prep_id,
            private_to,
            position,
            body: new.body,
            created_by: new.created_by,
            created_name: new.created_name,
            created: new.created,
            changed_by: new.changed_by,
            changed_name: new.changed_name,
            changed: new.changed,
        };
        visit_prep_items::insert(into, profile, self.reader, &new)
    }

    /// Writes the columns named, and says whether the reader sees such an item of the profile's. `Constraint` where one
    /// the reader didn't write is to be made private, and for a place under -1 or too high for any to follow
    pub fn update(
        self,
        into: &Write<'_>,
        profile: ProfileId,
        id: i64,
        changes: &[ItemChange<'_>],
    ) -> Result<bool, StoreError> {
        use visit_prep_items::Change;

        let mut columns = Vec::with_capacity(changes.len());
        for change in changes {
            columns.push(match *change {
                ItemChange::Private(false) => Change::PrivateTo(None),
                ItemChange::Private(true) => {
                    let Some(item) = self.get(into, profile, id)? else {
                        return Ok(false);
                    };
                    Change::PrivateTo(Some(self.writer(item.entry.made.user)?))
                }
                ItemChange::Position(position) if PLACES.contains(&position) => {
                    Change::Position(position)
                }
                ItemChange::Position(_) => return Err(StoreError::Constraint),
                ItemChange::Body(body) => Change::Body(body),
                ItemChange::ChangedBy(user) => Change::ChangedBy(user),
                ItemChange::ChangedName(name) => Change::ChangedName(name),
                ItemChange::Changed(at) => Change::Changed(at),
            });
        }
        visit_prep_items::update(into, profile, self.reader, id, &columns)
    }

    /// Removes the item; says whether the reader saw one of the profile's
    pub fn delete(self, from: &Write<'_>, profile: ProfileId, id: i64) -> Result<bool, StoreError> {
        visit_prep_items::delete(from, profile, self.reader, id)
    }

    /// Removes a visit prep with its shared items and the reader's own; says whether the profile had it. Others'
    /// private items stay theirs, moved to the end of the general prep: the one way a prep is removed
    pub fn remove_prep(
        self,
        from: &Write<'_>,
        profile: ProfileId,
        prep: i64,
    ) -> Result<bool, StoreError> {
        // in the order they had, after every item of the general prep; a place nothing can follow is left as it is.
        // `IS NOT` so that no reader keeps them all
        from.db()?.execute(
            concat!(
                "UPDATE visit_prep_items SET prep_id = NULL,
                     position = CASE WHEN moved.followed THEN moved.position
                                     ELSE visit_prep_items.position END
                     FROM (SELECT id, ",
                followed!(),
                " AS followed,
                              (SELECT COALESCE(MAX(position), -1) FROM visit_prep_items
                               WHERE profile_id = ?1 AND prep_id IS NULL AND ",
                followed!(),
                ")
                              + row_number() OVER (ORDER BY position, id) AS position
                           FROM visit_prep_items
                           WHERE profile_id = ?1 AND prep_id = ?2
                               AND private_to IS NOT NULL AND private_to IS NOT ?3) AS moved
                     WHERE visit_prep_items.id = moved.id"
            ),
            params![profile.0, prep, self.reader.map(|user| user.0)],
        )?;
        visit_preps::delete(from, profile, prep)
    }

    /// Moves item `id` of `prep` (`None`: the general one) to place `index`, from 0, among the items the reader sees
    /// there; an index outside them is the first or the last. Every other item keeps its order, another's private one
    /// too. Putting an item where it already is changes nothing. Says whether the item moved; None: the reader sees no
    /// such item in that prep (`visitprep._place`)
    pub fn place(
        self,
        into: &Write<'_>,
        profile: ProfileId,
        prep: Option<i64>,
        id: i64,
        index: i64,
    ) -> Result<Option<bool>, StoreError> {
        let mut seen: Vec<i64> = self.in_prep(into, profile, prep)?.left.collect();
        let Some(mine) = seen.iter().position(|&one| one == id) else {
            return Ok(None);
        };
        seen.remove(mine);
        let index = usize::try_from(index.max(0)).unwrap_or(usize::MAX);
        if mine == index.min(seen.len()) {
            return Ok(Some(false));
        }
        let mut order = places(into, profile, prep)?;
        order.retain(|&one| one != id);
        let find = |wanted: &i64| order.iter().position(|one| one == wanted);
        // before the one that has that place now; past the last the reader sees, right after it
        let at = match seen.get(index) {
            Some(next) => find(next),
            None => seen.last().and_then(find).map(|last| last + 1),
        };
        order.insert(at.unwrap_or(order.len()), id);
        renumber(into, profile, &order)?;
        Ok(Some(true))
    }

    /// Writes the lines of the reader's draft in the general prep as items of their own (`visitprep.unfold`): the first
    /// in the draft's row, the rest after it and next to it in what its writer sees, each with the draft's writer, time
    /// and privacy. With no lines the draft is removed. Returns the items' ids in the lines' order; None: `draft` is no
    /// private item of the reader's in the general prep whose body is a text, which a draft's is and no item's
    pub fn unfold(
        self,
        into: &Write<'_>,
        profile: ProfileId,
        draft: i64,
        lines: &[Kept],
    ) -> Result<Option<Vec<i64>>, StoreError> {
        use visit_prep_items::{Change, New};

        let Some(item) = self.get(into, profile, draft)? else {
            return Ok(None);
        };
        let private_to = item.private_to;
        if private_to.is_none() || item.prep_id.is_some() {
            return Ok(None);
        }
        let Ok(Kept(Value::Str(_))) = into.open(&item.entry.body) else {
            return Ok(None);
        };
        let Some((first, rest)) = lines.split_first() else {
            self.delete(into, profile, draft)?;
            return Ok(Some(Vec::new()));
        };
        let body = [Change::Body(first)];
        visit_prep_items::update(into, profile, self.reader, draft, &body)?;
        let mut ids = vec![draft];
        for line in rest {
            let new = New {
                id: None,
                prep_id: None,
                private_to,
                position: 0,
                body: line,
                created_by: item.entry.made.user,
                created_name: &item.entry.made.name,
                created: item.entry.made.at,
                changed_by: None,
                changed_name: None,
                changed: None,
            };
            let id = visit_prep_items::insert(into, profile, self.reader, &new)?;
            // in the draft's own place, whatever that holds: its higher number puts it after
            into.db()?.execute(
                "UPDATE visit_prep_items SET position = (SELECT position FROM visit_prep_items WHERE id = ?1)
                     WHERE id = ?2",
                params![draft, id],
            )?;
            ids.push(id);
        }
        renumber(into, profile, &places(into, profile, None)?)?;
        Ok(Some(ids))
    }

    /// The reader, where it is the one who wrote the item: nothing else is kept private
    fn writer(self, wrote: Option<i64>) -> Result<i64, StoreError> {
        match self.reader {
            Some(UserId(reader)) if wrote == Some(reader) => Ok(reader),
            _ => Err(StoreError::Constraint),
        }
    }
}

table! {
    TABLES:

    /// What a person wrote down of a day: a symptom, a measure, a note
    journal {
        key id: i64 = Option<i64>;
        profile profile_id: i64;
        gives Entry<Kept>;
        cols {
            Body body: Sealed<Kept>,
            CreatedBy created_by: Option<i64>,
            CreatedName created_name: String,
            Created created: i64,
            ChangedBy changed_by: Option<i64>,
            ChangedName changed_name: Option<String>,
            Changed changed: Option<i64>,
        }
    }

    /// The pictures of the journal; `entry_id` is empty until its entry is saved
    journal_photos {
        key id: i64 = Option<i64>;
        profile profile_id: i64;
        cols {
            EntryId entry_id: Option<i64> => journal,
            File file: String,
            Kind kind as "type": String,
            Bytes bytes: i64,
            Created created: i64,
            CreatedBy created_by: Option<i64>,
            SpotId spot_id: Option<i64> => journal_spots,
        }
    }

    /// A place on the body that pictures follow
    journal_spots {
        key id: i64 = Option<i64>;
        profile profile_id: i64;
        cols {
            Name name: Sealed<String>,
            Created created: i64,
            CreatedBy created_by: Option<i64>,
        }
    }

    med_entries {
        key id: i64 = Option<i64>;
        profile profile_id: i64;
        gives Entry<Kept>;
        cols {
            Body body: Sealed<Kept>,
            CreatedBy created_by: Option<i64>,
            CreatedName created_name: String,
            Created created: i64,
            ChangedBy changed_by: Option<i64>,
            ChangedName changed_name: Option<String>,
            Changed changed: Option<i64>,
        }
    }

    med_doses {
        key id: i64 = Option<i64>;
        profile profile_id: i64;
        gives Entry<Kept>;
        cols {
            Body body: Sealed<Kept>,
            CreatedBy created_by: Option<i64>,
            CreatedName created_name: String,
            Created created: i64,
            ChangedBy changed_by: Option<i64>,
            ChangedName changed_name: Option<String>,
            Changed changed: Option<i64>,
        }
    }

    med_reminders {
        key id: i64 = Option<i64>;
        profile profile_id: i64;
        gives MedReminder;
        cols {
            Body body: Sealed<Kept>,
            Remind remind: i64,
            CreatedBy created_by: Option<i64>,
            CreatedName created_name: String,
            Created created: i64,
            ChangedBy changed_by: Option<i64>,
            ChangedName changed_name: Option<String>,
            Changed changed: Option<i64>,
            Paused paused: i64,
        }
    }

    med_supply {
        key id: i64 = Option<i64>;
        profile profile_id: i64;
        gives Entry<Kept>;
        cols {
            Body body: Sealed<Kept>,
            CreatedBy created_by: Option<i64>,
            CreatedName created_name: String,
            Created created: i64,
            ChangedBy changed_by: Option<i64>,
            ChangedName changed_name: Option<String>,
            Changed changed: Option<i64>,
        }
    }

    family_entries {
        key id: i64 = Option<i64>;
        profile profile_id: i64;
        gives Entry<Kept>;
        cols {
            Body body: Sealed<Kept>,
            CreatedBy created_by: Option<i64>,
            CreatedName created_name: String,
            Created created: i64,
            ChangedBy changed_by: Option<i64>,
            ChangedName changed_name: Option<String>,
            Changed changed: Option<i64>,
        }
    }

    followups {
        key id: i64 = Option<i64>;
        profile profile_id: i64;
        gives Entry<Kept>;
        cols {
            Body body: Sealed<Kept>,
            CreatedBy created_by: Option<i64>,
            CreatedName created_name: String,
            Created created: i64,
            ChangedBy changed_by: Option<i64>,
            ChangedName changed_name: Option<String>,
            Changed changed: Option<i64>,
        }
    }

    insurance_plans {
        key id: i64 = Option<i64>;
        profile profile_id: i64;
        gives InsurancePlan;
        cols {
            Body body: Sealed<Kept>,
            Front front: Option<String>,
            FrontType front_type: Option<String>,
            Back back: Option<String>,
            BackType back_type: Option<String>,
            CreatedBy created_by: Option<i64>,
            CreatedName created_name: String,
            Created created: i64,
            ChangedBy changed_by: Option<i64>,
            ChangedName changed_name: Option<String>,
            Changed changed: Option<i64>,
        }
    }

    cost_plans {
        key id: i64 = Option<i64>;
        profile profile_id: i64;
        gives Entry<Kept>;
        cols {
            Body body: Sealed<Kept>,
            CreatedBy created_by: Option<i64>,
            CreatedName created_name: String,
            Created created: i64,
            ChangedBy changed_by: Option<i64>,
            ChangedName changed_name: Option<String>,
            Changed changed: Option<i64>,
        }
    }

    cost_bills {
        key id: i64 = Option<i64>;
        profile profile_id: i64;
        gives Entry<Kept>;
        cols {
            Body body: Sealed<Kept>,
            CreatedBy created_by: Option<i64>,
            CreatedName created_name: String,
            Created created: i64,
            ChangedBy changed_by: Option<i64>,
            ChangedName changed_name: Option<String>,
            Changed changed: Option<i64>,
        }
    }

    /// What a person said of one payment or claim share; `target` is the keyed hash of its key
    cost_marks {
        key id: i64 = Option<i64>;
        profile profile_id: i64;
        cols {
            Target target: String,
            TargetKey target_key: Sealed<String>,
            Value value: Sealed<KeptAscii>,
            CreatedBy created_by: Option<i64>,
            At at: i64,
        }
    }

    claim_appeals {
        key id: i64 = Option<i64>;
        profile profile_id: i64;
        gives Entry<Kept>;
        cols {
            Body body: Sealed<Kept>,
            CreatedBy created_by: Option<i64>,
            CreatedName created_name: String,
            Created created: i64,
            ChangedBy changed_by: Option<i64>,
            ChangedName changed_name: Option<String>,
            Changed changed: Option<i64>,
        }
    }

    records_requests {
        key id: i64 = Option<i64>;
        profile profile_id: i64;
        gives RecordsRequest;
        cols {
            Body body: Sealed<Kept>,
            ImportId import_id: Option<i64> => imports,
            CreatedBy created_by: Option<i64>,
            CreatedName created_name: String,
            Created created: i64,
            ChangedBy changed_by: Option<i64>,
            ChangedName changed_name: Option<String>,
            Changed changed: Option<i64>,
        }
    }

    /// What is being got ready for one appointment. Removed by [`VisibleItems::remove_prep`], since the schema removes
    /// its items with it, others' private ones too
    visit_preps {
        key id: i64 = Option<i64>;
        profile profile_id: i64;
        guarded delete;
        gives Entry<Kept>;
        cols {
            Body body: Sealed<Kept>,
            CreatedBy created_by: Option<i64>,
            CreatedName created_name: String,
            Created created: i64,
            ChangedBy changed_by: Option<i64>,
            ChangedName changed_name: Option<String>,
            Changed changed: Option<i64>,
        }
    }

    /// The items of visit preps, each shared or one account's own
    visit_prep_items {
        key id: i64 = Option<i64>;
        profile profile_id: i64;
        private private_to;
        gives VisitPrepItem;
        cols {
            PrepId prep_id: Option<i64> => visit_preps,
            PrivateTo private_to: Option<i64>,
            Position position: Unshown,
            Body body: Sealed<Kept>,
            CreatedBy created_by: Option<i64>,
            CreatedName created_name: String,
            Created created: i64,
            ChangedBy changed_by: Option<i64>,
            ChangedName changed_name: Option<String>,
            Changed changed: Option<i64>,
        }
    }

    /// What is known of a document, by the hash of its key
    doc_catalog {
        key id: i64 = Option<i64>;
        profile profile_id: i64;
        cols {
            KeyHash key_hash: String,
            Key key: Sealed<String>,
            Body body: Sealed<Kept>,
            CreatedBy created_by: Option<i64>,
            Created created: i64,
            ChangedBy changed_by: Option<i64>,
            Changed changed: Option<i64>,
        }
    }

    doc_tags {
        key id: i64 = Option<i64>;
        profile profile_id: i64;
        cols {
            Name name: Sealed<String>,
            Colour colour: i64,
            Created created: i64,
        }
    }

    /// A document linked to a record, or a link of the import's hidden
    doc_links {
        key id: i64 = Option<i64>;
        profile profile_id: i64;
        cols {
            DocHash doc_hash: String,
            RecHash rec_hash: String,
            Body body: Sealed<Kept>,
            State state: String,
            CreatedBy created_by: Option<i64>,
            Created created: i64,
        }
    }

    /// How documents are filed by their words, run in the order of `position`
    doc_rules {
        key id: i64 = Option<i64>;
        profile profile_id: i64;
        cols {
            Position position: i64,
            Body body: Sealed<Kept>,
            CreatedBy created_by: Option<i64>,
            Created created: i64,
            ChangedBy changed_by: Option<i64>,
            Changed changed: Option<i64>,
        }
    }
}
