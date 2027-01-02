//! The rows of one profile, a typed row for each table, and the reading of them from the recorder's rows layer

use std::collections::BTreeMap;
use std::fmt;

use pycompat::json::{Int, Key, Value};

use super::records::Map;
use super::unread::Unread;
use crate::error::{LogicError, Table};

/// Why a value isn't a rows layer. It names a table and a column, never what one holds.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum RowsError {
    /// Not an object of tables
    Shape,
    UnknownTable(Box<str>),
    /// A table that isn't a list of objects
    NotRows(Table),
    UnknownColumn(Table, Box<str>),
    MissingColumn(Table, &'static str),
    MissingTable(Table),
    /// A value of another kind than its column's in a row that hides, ends or takes back something
    Unreadable(Table),
    /// The bodies the rows belong to have been taken
    Taken,
}

/// An id no account and no import has
pub const UNKNOWN: i64 = -1;

/// A row's columns by name: None for SQL NULL, `Some(Value::Null)` for a stored JSON `null`
pub type Columns = Vec<(Box<str>, Option<Value>)>;

impl fmt::Display for RowsError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            RowsError::Shape => f.write_str("not an object of tables"),
            RowsError::UnknownTable(table) => write!(f, "a table that isn't known: {table}"),
            RowsError::NotRows(Table(table)) => write!(f, "{table} isn't a list of rows"),
            RowsError::UnknownColumn(Table(table), column) => {
                write!(f, "a column that isn't known: {table}.{column}")
            }
            RowsError::MissingColumn(Table(table), column) => {
                write!(f, "a column is missing: {table}.{column}")
            }
            RowsError::MissingTable(Table(table)) => write!(f, "a table is missing: {table}"),
            RowsError::Unreadable(Table(table)) => write!(f, "a row of {table} can't be read"),
            RowsError::Taken => f.write_str("the bodies have been taken"),
        }
    }
}

impl std::error::Error for RowsError {}

/// A column's value read from a row's, and back; `odd` is set where it is of another kind, and the column is then as if
/// it held nothing
trait Cell: Sized {
    fn cell(value: Option<Value>, odd: &mut bool) -> Self;
    fn value(&self) -> Option<Value>;
}

impl Cell for Option<i64> {
    fn cell(value: Option<Value>, odd: &mut bool) -> Self {
        match value {
            Some(Value::Int(Int::Small(n))) => return Some(n),
            None => {}
            Some(_) => *odd = true,
        }
        None
    }

    fn value(&self) -> Option<Value> {
        self.map(|n| Value::Int(Int::Small(n)))
    }
}

impl Cell for Option<Box<str>> {
    fn cell(value: Option<Value>, odd: &mut bool) -> Self {
        match value {
            Some(Value::Str(text)) => return Some(text.into_boxed_str()),
            None => {}
            Some(_) => *odd = true,
        }
        None
    }

    fn value(&self) -> Option<Value> {
        self.as_ref().map(|text| Value::Str(text.to_string()))
    }
}

/// A column that holds something in every row
macro_rules! required {
    ($($ty:ty)*) => {$(
        impl Cell for $ty {
            fn cell(value: Option<Value>, odd: &mut bool) -> Self {
                *odd |= value.is_none();
                Option::<$ty>::cell(value, odd).unwrap_or_default()
            }

            fn value(&self) -> Option<Value> {
                Some(self.clone()).value()
            }
        }
    )*};
}

required!(i64 Box<str>);

impl Cell for bool {
    fn cell(value: Option<Value>, odd: &mut bool) -> Self {
        *odd |= !matches!(value, Some(Value::Bool(_)));
        value == Some(Value::Bool(true))
    }

    fn value(&self) -> Option<Value> {
        Some(Value::Bool(*self))
    }
}

/// A JSON column, of any kind: what reads it says what it takes
impl Cell for Value {
    fn cell(value: Option<Value>, _odd: &mut bool) -> Self {
        value.unwrap_or(Value::Null)
    }

    fn value(&self) -> Option<Value> {
        Some(self.clone())
    }
}

/// None for a column that holds nothing; a stored JSON `null` is `Some`
impl Cell for Option<Value> {
    fn cell(value: Option<Value>, _odd: &mut bool) -> Self {
        value
    }

    fn value(&self) -> Option<Value> {
        self.clone()
    }
}

/// What becomes of a row that holds another kind of value in a column
#[derive(Clone, Copy)]
enum Mark {
    /// The column only describes: it is as if it held nothing
    Keep,
    /// It says whose the row is, who may see it or what state it is in: the row is left out
    Out,
    /// The same of a row that hides, ends or takes back something: the table isn't read
    Refuse,
    /// Who wrote the row, or the import it came with: the column holds [`UNKNOWN`], which equals none there is and is
    /// not the same as holding nothing
    Other,
}

/// A column's mark, as it is written at the column
macro_rules! mark {
    () => {
        Mark::Keep
    };
    (out) => {
        Mark::Out
    };
    (refuse) => {
        Mark::Refuse
    };
    (other) => {
        Mark::Other
    };
}

/// A column taken out of a row's; `left` is set where the row is left out for it
fn take<T: Cell>(
    cells: &mut Columns,
    (table, column): (&'static str, &'static str),
    mark: Mark,
    unread: &mut Unread,
    left: &mut bool,
) -> Result<T, RowsError> {
    let Some(at) = cells.iter().position(|(name, _)| &**name == column) else {
        return Err(RowsError::MissingColumn(Table(table), column));
    };
    let mut odd = false;
    let mut cell = T::cell(cells.remove(at).1, &mut odd);
    if odd {
        unread.add(table, column);
        match mark {
            Mark::Keep => {}
            Mark::Out => *left = true,
            Mark::Refuse => return Err(RowsError::Unreadable(Table(table))),
            Mark::Other => cell = T::cell(Some(Value::Int(Int::Small(UNKNOWN))), &mut false),
        }
    }
    Ok(cell)
}

/// A column's name, from its field's
macro_rules! column {
    (r#type) => {
        "type"
    };
    ($column:ident) => {
        stringify!($column)
    };
}

/// A name that a message may repeat: one shaped as a table's or a column's is
fn name(text: &str) -> Box<str> {
    let plain = |b: u8| b.is_ascii_lowercase() || b == b'_';
    let shown = !text.is_empty() && text.len() <= 40 && text.bytes().all(plain);
    if shown { text.into() } else { "?".into() }
}

/// The columns of each row of one table of a rows layer, its marks taken off
fn list(table: &str, value: Value) -> Result<(&'static str, Vec<Columns>), RowsError> {
    let Some(&(table, _)) = COLUMNS.iter().find(|(known, _)| *known == table) else {
        return Err(RowsError::UnknownTable(name(table)));
    };
    let not_rows = || RowsError::NotRows(Table(table));
    let Value::Array(items) = value else {
        return Err(not_rows());
    };
    let column = |(key, value): (Key, Value)| {
        let value = (value != Value::Null).then(|| unmarked(value));
        (Box::from(key.as_str()), value)
    };
    let rows = items.into_iter().map(|item| match item {
        Value::Object(map) => Ok(map.into_iter().map(column).collect()),
        _ => Err(not_rows()),
    });
    Ok((table, rows.collect::<Result<_, _>>()?))
}

/// A row type for each table, [`Rows`] with a list of each, and the reading of a table by its name. A column's name is
/// the field's.
macro_rules! tables {
    ($($table:ident => $row:ident { $($column:ident: $ty:ty $(= $mark:ident)?),* } $(| holds $body:ident { $($part:ident: $pty:ty),* })?)*) => {
        $($(
            /// What a row of the table says, kept apart from the row
            #[derive(Clone, PartialEq)]
            pub struct $body {
                $(pub $part: $pty),*
            }

            /// The type's name only: it holds what a record says
            impl fmt::Debug for $body {
                fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
                    f.write_str(stringify!($body))
                }
            }
        )?)*

        $(
            /// A row of the table of this name
            #[derive(Clone, PartialEq)]
            pub struct $row {
                $(pub $column: $ty),*
            }

            /// The type's name only: a row holds what a record says
            impl fmt::Debug for $row {
                fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
                    f.write_str(stringify!($row))
                }
            }

        )*

        /// One profile's rows, by table, each in the order the database gives them
        #[derive(Clone, PartialEq)]
        pub struct Rows {
            $(pub $table: Vec<$row>,)*
            /// The bodies of events, results and series, each list in its rows' order; None once taken
            pub bodies: Option<Bodies>,
            /// Whether a deletion of cycle records is still owed
            pub cycle_owed: bool,
            /// What a row held that was of another kind than its column's. While it counts any of `notify_sent`, which
            /// says what was already sent, nothing is to be sent
            pub unread: Unread,
        }

        /// Each table's name and columns
        pub const COLUMNS: &[(&str, &[&str])] =
            &[$((stringify!($table), &[$(column!($column),)* $($(column!($part)),*)?])),*];

        impl Default for Rows {
            fn default() -> Rows {
                Rows {
                    $($table: Vec::new(),)*
                    bodies: Some(Bodies::default()),
                    cycle_owed: false,
                    unread: Unread::default(),
                }
            }
        }

        impl Rows {
            /// What one row of `table` takes, beside what its columns point to
            pub(super) fn size_of_a_row(table: &str) -> usize {
                match table {
                    $(stringify!($table) => size_of::<$row>() $(+ size_of::<$body>())?,)*
                    _ => 0,
                }
            }

            pub(super) fn table(&mut self, table: &str, rows: Vec<Columns>) -> Result<(), RowsError> {
                match table {
                    $(stringify!($table) => {
                        let table = stringify!($table);
                        let mut read = Vec::with_capacity(rows.len());
                        $(let mut held: Vec<$body> = Vec::with_capacity(rows.len());)?
                        for mut cells in rows {
                            let mut left = false;
                            let row = $row {
                                $($column: take(
                                    &mut cells,
                                    (table, column!($column)),
                                    mark!($($mark)?),
                                    &mut self.unread,
                                    &mut left,
                                )?),*
                            };
                            $(let body = $body {
                                $($part: take(
                                    &mut cells,
                                    (table, column!($part)),
                                    Mark::Keep,
                                    &mut self.unread,
                                    &mut left,
                                )?),*
                            };)?
                            if let Some((other, _)) = cells.first() {
                                return Err(RowsError::UnknownColumn(Table(table), name(other)));
                            }
                            if !left {
                                read.push(row);
                                $(Vec::<$body>::push(&mut held, body);)?
                            }
                        }
                        $(
                            let bodies: &mut Vec<$body> =
                                &mut self.bodies.as_mut().ok_or(RowsError::Taken)?.$table;
                            *bodies = held;
                        )?
                        self.$table = read;
                    })*
                    _ => return Err(RowsError::UnknownTable(name(table))),
                }
                Ok(())
            }

            /// A table's rows as columns and values
            pub fn columns(&self, table: &str) -> Result<Vec<Columns>, RowsError> {
                Ok(match table {
                    $(stringify!($table) => {
                        $(let held: &[$body] = &self.bodies.as_ref().ok_or(RowsError::Taken)?.$table;
                        let mut held = held.iter();)?
                        let columns = |row: &$row| {
                            let out: Columns =
                                vec![$((Box::from(column!($column)), row.$column.value())),*];
                            $(let mut out = out;
                            if let Some(body) = Iterator::next(&mut held) {
                                let body: &$body = body;
                                $(out.push((Box::from(column!($part)), body.$part.value()));)*
                            })?
                            out
                        };
                        self.$table.iter().map(columns).collect()
                    })*
                    _ => return Err(RowsError::UnknownTable(name(table))),
                })
            }
        }
    };
}

/// The bodies of events, results and series, each list in the order of its table's rows
#[derive(Clone, Default, PartialEq)]
pub struct Bodies {
    pub events: Vec<EventBody>,
    pub results: Vec<ResultBody>,
    pub series: Vec<SeriesBody>,
}

impl fmt::Debug for Bodies {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Bodies")
    }
}

tables! {
    activity => ActivityRow { id: i64 = out, at: i64, profile_id: Option<i64> = out, actor_id: Option<i64> = other, actor: Box<str>, action: Box<str> = out, detail: Option<Value>, ip: Option<Box<str>>, session_id: Option<i64> = out, item: Option<Box<str>> = out }
    calendar_feeds => CalendarFeedRow { id: i64 = out, profile_id: i64 = out, user_id: i64 = out, token_hash: Box<str> = out, details: Box<str> = out, labs: i64 = out, tz: Option<Box<str>>, created: i64, rotated: Option<i64>, last_fetched: Option<i64>, meds: i64 = out, internet: i64 = out }
    claim_appeals => ClaimAppealRow { id: i64 = out, profile_id: i64 = out, body: Value, created_by: Option<i64> = other, created_name: Box<str>, created: i64, changed_by: Option<i64> = other, changed_name: Option<Box<str>>, changed: Option<i64> }
    connect_pending => ConnectPendingRow { state_hash: Box<str> = out, session_id: i64 = out, profile_id: i64 = out, client_id: i64 = out, connection_id: Option<i64> = out, verifier: Box<str>, redirect_uri: Box<str>, scopes: Box<str>, token_url: Box<str>, expires: i64 = out, kinds: Option<Value>, since: Option<Box<str>> }
    connections => ConnectionRow { id: i64 = out, profile_id: i64 = out, client_id: Option<i64> = out, source: Box<str>, issuer: Box<str>, fhir_base: Box<str>, patient: Option<Box<str>>, credential: Option<Box<str>>, secret: Option<Value>, scopes: Option<Box<str>>, expires: Option<i64> = out, state: Box<str> = out, cursor: Option<Value>, pending_cursor: Option<Value>, first_job: Option<i64> = out, last_sync: Option<i64>, next_sync: Option<i64>, failures: i64, error_kind: Option<Box<str>>, last_error: Option<Box<str>>, report: Option<Value>, created: i64, created_by: Option<i64> = other, disconnected: Option<i64> = out, kinds: Option<Value>, since: Option<Box<str>>, attach: Option<Value>, attach_bytes: i64, warned: Option<i64> }
    cost_bills => CostBillRow { id: i64 = out, profile_id: i64 = out, body: Value, created_by: Option<i64> = other, created_name: Box<str>, created: i64, changed_by: Option<i64> = other, changed_name: Option<Box<str>>, changed: Option<i64> }
    cost_marks => CostMarkRow { id: i64 = refuse, profile_id: i64 = refuse, target: Box<str> = refuse, target_key: Box<str> = refuse, value: Value, created_by: Option<i64> = other, at: i64 }
    cost_plans => CostPlanRow { id: i64 = out, profile_id: i64 = out, body: Value, created_by: Option<i64> = other, created_name: Box<str>, created: i64, changed_by: Option<i64> = other, changed_name: Option<Box<str>>, changed: Option<i64> }
    csv_maps => CsvMapRow { id: i64 = out, profile_id: i64 = out, lookup: Box<str>, mapping: Value, import_id: Option<i64> = other, used: i64, created: i64, created_by: Option<i64> = other }
    doc_catalog => DocCatalogRow { id: i64 = out, profile_id: i64 = out, key_hash: Box<str>, key: Box<str> = out, body: Value, created_by: Option<i64> = other, created: i64, changed_by: Option<i64> = other, changed: Option<i64> }
    doc_links => DocLinkRow { id: i64 = refuse, profile_id: i64 = refuse, doc_hash: Box<str> = refuse, rec_hash: Box<str> = refuse, body: Value, state: Box<str> = refuse, created_by: Option<i64> = other, created: i64 }
    doc_rules => DocRuleRow { id: i64 = out, profile_id: i64 = out, position: i64, body: Value, created_by: Option<i64> = other, created: i64, changed_by: Option<i64> = other, changed: Option<i64> }
    doc_tags => DocTagRow { id: i64 = out, profile_id: i64 = out, name: Box<str>, colour: i64, created: i64 }
    document_text => DocumentTextRow { doc_id: Box<str> = out, state: Box<str> = out, source: Option<Box<str>>, why: Option<Box<str>>, pages: Option<i64>, read: Option<i64>, capped: Option<Value>, langs: Option<Box<str>>, tries: i64, at: i64, body: Option<Box<str>> }
    documents => DocumentRow { id: Box<str> = out, profile_id: i64 = out, path: Box<str>, ext: Box<str>, import_id: Option<i64> = other, sha: Option<Box<str>>, rules_run: i64 }
    edits => EditRow { id: i64 = refuse, profile_id: i64 = refuse, target: Box<str> = refuse, target_key: Box<str> = refuse, action: Box<str> = refuse, other: Option<Box<str>> = refuse, other_key: Option<Box<str>> = refuse, value: Option<Value>, created_by: Option<i64> = other, at: i64 }
    events => EventRow { id: i64 = out, profile_id: i64 = out, import_id: i64 = other, cost_seq: Option<i64>, key_hash: Option<Box<str>> } | holds EventBody { body: Value, detail: Option<Value>, cost: Option<Value> }
    family_entries => FamilyEntryRow { id: i64 = refuse, profile_id: i64 = refuse, body: Value, created_by: Option<i64> = other, created_name: Box<str>, created: i64, changed_by: Option<i64> = other, changed_name: Option<Box<str>>, changed: Option<i64> }
    followups => FollowupRow { id: i64 = out, profile_id: i64 = out, body: Value, created_by: Option<i64> = other, created_name: Box<str>, created: i64, changed_by: Option<i64> = other, changed_name: Option<Box<str>>, changed: Option<i64> }
    import_undos => ImportUndoRow { id: i64 = out, profile_id: i64 = out, import_id: i64 = other, at: i64, by_id: Option<i64> = other, by_name: Box<str>, entry: Value }
    imports => ImportRow { id: i64 = out, profile_id: i64 = out, at: i64, origin: Box<str>, format: Box<str>, meta: Value, synced: Option<i64>, connection_id: Option<i64> = out, note: Option<Value>, name: Option<Box<str>>, created_by: Option<i64> = other }
    insurance_plans => InsurancePlanRow { id: i64 = out, profile_id: i64 = out, body: Value, front: Option<Box<str>>, front_type: Option<Box<str>>, back: Option<Box<str>>, back_type: Option<Box<str>>, created_by: Option<i64> = other, created_name: Box<str>, created: i64, changed_by: Option<i64> = other, changed_name: Option<Box<str>>, changed: Option<i64> }
    jobs => JobRow { id: i64 = out, profile_id: i64 = out, upload_id: i64 = out, created_by: Option<i64> = other, state: Box<str> = out, stage: Option<Box<str>>, importer: Option<Box<str>>, message: Option<Box<str>>, warnings: Option<Value>, summary: Option<Value>, import_id: Option<i64> = other, created: i64, started: Option<i64>, finished: Option<i64>, confirmed_by: Option<i64> = other, keep: Option<Value>, labs: Option<Value>, same: Option<Value>, aside: Option<i64> = out, units: Option<Value> }
    journal => JournalRow { id: i64 = out, profile_id: i64 = out, body: Value, created_by: Option<i64> = other, created_name: Box<str>, created: i64, changed_by: Option<i64> = other, changed_name: Option<Box<str>>, changed: Option<i64> }
    journal_photos => JournalPhotoRow { id: i64 = out, profile_id: i64 = out, entry_id: Option<i64> = out, file: Box<str>, r#type: Box<str>, bytes: i64, created: i64, created_by: Option<i64> = other, spot_id: Option<i64> = out }
    journal_spots => JournalSpotRow { id: i64 = out, profile_id: i64 = out, name: Box<str>, created: i64, created_by: Option<i64> = other }
    labmap_changes => LabmapChangeRow { id: i64 = out, profile_id: i64 = out, series: i64 = out, value: Value, created_by: Option<i64> = other, at: i64 }
    labmaps => LabmapRow { id: i64 = out, lookup: Box<str>, importer: Box<str>, source: Value, target: Option<Box<str>>, created_by: Option<i64> = other, created_name: Box<str>, created: i64, changed_by: Option<i64> = other, changed_name: Option<Box<str>>, changed: Option<i64>, import_id: Option<i64> = other, used: Option<i64>, checked: Option<i64>, profile_id: Option<i64> = out }
    latest_seen => LatestSeenRow { user_id: i64 = out, profile_id: i64 = out, import_id: i64 = out, at: i64 }
    look_marks => LookMarkRow { id: i64 = refuse, profile_id: i64 = refuse, kind: Box<str> = refuse, target: Box<str> = refuse, value: Value, created: i64, created_by: Option<i64> = other }
    med_doses => MedDoseRow { id: i64 = out, profile_id: i64 = out, body: Value, created_by: Option<i64> = other, created_name: Box<str>, created: i64, changed_by: Option<i64> = other, changed_name: Option<Box<str>>, changed: Option<i64> }
    med_entries => MedEntryRow { id: i64 = refuse, profile_id: i64 = refuse, body: Value, created_by: Option<i64> = other, created_name: Box<str>, created: i64, changed_by: Option<i64> = other, changed_name: Option<Box<str>>, changed: Option<i64> }
    med_reminders => MedReminderRow { id: i64 = out, profile_id: i64 = out, body: Value, remind: i64 = out, created_by: Option<i64> = other, created_name: Box<str>, created: i64, changed_by: Option<i64> = other, changed_name: Option<Box<str>>, changed: Option<i64>, paused: i64 = out }
    med_supply => MedSupplyRow { id: i64 = out, profile_id: i64 = out, body: Value, created_by: Option<i64> = other, created_name: Box<str>, created: i64, changed_by: Option<i64> = other, changed_name: Option<Box<str>>, changed: Option<i64> }
    memberships => MembershipRow { user_id: i64 = out, profile_id: i64 = out, role: Box<str> = out }
    meta => MetaRow { k: Box<str> = out, sealed: bool, v: Option<Box<str>> }
    news_seen => NewsSeenRow { user_id: i64 = out, profile_id: i64 = out, import_id: i64 = out, at: i64 }
    notify_optins => NotifyOptinRow { user_id: i64 = out, profile_id: i64 = out, kind: Box<str> = out, created: i64 }
    notify_sent => NotifySentRow { id: i64 = out, key: Box<str> = out, user_id: i64 = out, profile_id: Option<i64> = out, kind: Box<str> = out, state: Box<str> = out, tries: i64, next_at: i64, created: i64, sent: Option<i64> }
    notify_topics => NotifyTopicRow { user_id: i64 = out, topic: Box<str> = out, created: i64, renewed: Option<i64> }
    outside_contacts => OutsideContactRow { id: i64 = out, profile_id: Option<i64> = out, purpose: Box<str>, host: Box<str>, first: i64, last: i64, count: i64 }
    profiles => ProfileRow { id: i64 = out, name: Box<str>, created: i64, linked_build: i64, build_mtime: Option<Value>, watch_file: Option<Box<str>>, records_rev: i64, settings_seeded: i64, uid: Option<Box<str>> = out }
    records_requests => RecordsRequestRow { id: i64 = out, profile_id: i64 = out, body: Value, import_id: Option<i64> = other, created_by: Option<i64> = other, created_name: Box<str>, created: i64, changed_by: Option<i64> = other, changed_name: Option<Box<str>>, changed: Option<i64> }
    results => ResultRow { id: i64 = out, profile_id: i64 = out, import_id: i64 = other, series_id: i64 = out } | holds ResultBody { body: Value }
    same_results => SameResultRow { id: i64 = refuse, profile_id: i64 = refuse, pair: Box<str> = refuse, a_key: Box<str> = refuse, b_key: Box<str> = refuse, same: i64 = refuse, value: Option<Value>, created_by: Option<i64> = other, at: i64 }
    series => SeriesRow { id: i64 = out, profile_id: i64 = out, import_id: i64 = other, key_hash: Option<Box<str>> } | holds SeriesBody { body: Value }
    settings => SettingRow { id: i64 = out, key: Box<str> = out, profile_id: Option<i64> = out, user_id: Option<i64> = out, value: Option<Value>, sealed: Option<Value>, changed: i64, changed_by: Option<i64> = other }
    share_links => ShareLinkRow { id: i64 = out, profile_id: i64 = out, created_by: Option<i64> = out, created_name: Box<str>, token_hash: Box<str> = out, label: Option<Box<str>>, scope: Value, created: i64, expires: i64 = out, revoked: Option<i64> = out, revoked_name: Option<Box<str>>, views: i64, last_viewed: Option<i64>, internet: i64 = out }
    sqlite_sequence => SequenceRow { name: Box<str>, seq: i64 }
    sync_changes => SyncChangeRow { id: i64 = out, import_id: i64 = other, event_id: Option<i64> = out, meta_import: Option<i64> = other, previous: Value }
    sync_removed => SyncRemovedRow { id: i64 = out, import_id: i64 = other, home_import: i64 = other, what: Box<str>, row: Value }
    sync_skipped => SyncSkippedRow { id: i64 = out, connection_id: i64 = out, profile_id: i64 = out, ref_hash: Box<str>, detail: Value, found: i64, import_id: Option<i64> = other }
    unit_choices => UnitChoiceRow { id: i64 = out, profile_id: i64 = out, lookup: Box<str>, value: Value, import_id: Option<i64> = other, used: i64, created: i64, created_by: Option<i64> = other, changed: Option<i64>, changed_by: Option<i64> = other }
    upload_files => UploadFileRow { upload_id: i64 = out, name: Box<str>, file: Box<str>, path: Box<str>, bytes: i64 }
    uploads => UploadRow { id: i64 = out, profile_id: i64 = out, created: i64, created_by: Option<i64> = other, state: Box<str> = out, files: i64, bytes: i64, manifest: Option<Value>, put_back: i64 = out }
    users => UserRow { id: i64 = out, username: Box<str>, is_admin: i64 = out, disabled: i64 = out, created: i64 }
    visit_prep_items => VisitPrepItemRow { id: i64 = out, prep_id: Option<i64> = out, profile_id: i64 = out, private_to: Option<i64> = out, position: i64, body: Value, created_by: Option<i64> = other, created_name: Box<str>, created: i64, changed_by: Option<i64> = other, changed_name: Option<Box<str>>, changed: Option<i64> }
    visit_preps => VisitPrepRow { id: i64 = out, profile_id: i64 = out, body: Value, created_by: Option<i64> = other, created_name: Box<str>, created: i64, changed_by: Option<i64> = other, changed_name: Option<Box<str>>, changed: Option<i64> }
}

/// A value of a recording without its marks: `~float` for a number JSON can't hold, the `~` put before a key that
/// begins with one, and `~null` for a stored JSON `null`. A value is nested at most as deep as its reader takes.
pub fn unmarked(value: Value) -> Value {
    match value {
        Value::Array(items) => Value::Array(items.into_iter().map(unmarked).collect()),
        Value::Object(map) => {
            if map.len() == 1
                && let Some(Value::Str(said)) = map.get("~float")
                && let Some(number) = said.parse().ok().filter(|x: &f64| !x.is_finite())
            {
                return Value::Float(number);
            }
            let map: Map = map
                .into_iter()
                .map(|(key, item)| {
                    let key = match key.strip_prefix('~') {
                        Some(rest) if rest.starts_with('~') => rest.to_owned(),
                        _ => key.as_str().to_owned(),
                    };
                    (key, unmarked(item))
                })
                .collect();
            if map.len() == 1
                && matches!(map.get("~null"), Some(Value::Str(said)) if said == "json")
            {
                Value::Null
            } else {
                Value::Object(map)
            }
        }
        other => other,
    }
}

impl fmt::Debug for Rows {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Rows")
    }
}

impl Rows {
    /// The rows layer's value (tools/recorder/README.md), its marks taken off and its `files` passed over. Every table
    /// is there but the two only a phone's database has.
    pub fn read(layer: Value) -> Result<Rows, RowsError> {
        let Value::Object(layer) = layer else {
            return Err(RowsError::Shape);
        };
        let (mut tables, mut cycle_owed, mut odd) = (BTreeMap::new(), false, false);
        for (key, value) in layer {
            match key.as_str() {
                "files" => {}
                "cycle_owed" => {
                    // what says neither is taken as owed
                    cycle_owed = value != Value::Bool(false);
                    odd = !matches!(value, Value::Bool(_));
                }
                table => {
                    let (table, rows) = list(table, value)?;
                    tables.insert(table, rows);
                }
            }
        }
        let mut rows = Rows::from_tables(tables, cycle_owed)?;
        if odd {
            rows.unread.add("cycle_owed", "cycle_owed");
        }
        Ok(rows)
    }

    /// The rows of a profile from plain values, nothing in them a recording's mark. Every table is given at once, but
    /// the two only a phone's database has.
    pub fn from_tables(
        tables: BTreeMap<&str, Vec<Columns>>,
        cycle_owed: bool,
    ) -> Result<Rows, RowsError> {
        let mut rows = Rows {
            cycle_owed,
            ..Rows::default()
        };
        let missing = COLUMNS.iter().find(|(table, _)| {
            !matches!(*table, "meta" | "sqlite_sequence") && !tables.contains_key(table)
        });
        for (table, held) in tables {
            rows.table(table, held)?;
        }
        match missing {
            Some(&(table, _)) => Err(RowsError::MissingTable(Table(table))),
            None => Ok(rows),
        }
    }

    /// The bodies of events, results and series
    pub fn bodies(&self) -> Result<&Bodies, LogicError> {
        self.bodies.as_ref().ok_or(LogicError::Taken)
    }

    /// The bodies, no longer held here
    pub fn take_bodies(&mut self) -> Result<Bodies, LogicError> {
        self.bodies.take().ok_or(LogicError::Taken)
    }
}
