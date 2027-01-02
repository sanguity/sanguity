//! The records' tables. Rows come in the order they were made (by `rowid`, which is the id where the id is a number)

use rusqlite::params;

use super::{ProfileId, table};
use crate::error::StoreError;
use crate::sealed::{Kept, KeptSpaced, Sealed};
use crate::tx::Read;
use crate::undo::What;

table! {
    TABLES:

    /// What has a date: visits, messages, claims and the like
    events {
        key id: i64 = Option<i64>;
        profile profile_id: i64;
        cols {
            ImportId import_id: i64 => imports,
            Body body: Sealed<Kept>,
            Detail detail: Option<Sealed<Kept>>,
            Cost cost: Option<Sealed<Kept>>,
            CostSeq cost_seq: Option<i64>,
            KeyHash key_hash: Option<String>,
        }
    }

    /// A lab test followed over time
    series {
        key id: i64 = Option<i64>;
        profile profile_id: i64;
        cols {
            ImportId import_id: i64 => imports,
            Body body: Sealed<Kept>,
            KeyHash key_hash: Option<String>,
        }
    }

    /// One value of a series
    results {
        key id: i64 = Option<i64>;
        profile profile_id: i64;
        cols {
            ImportId import_id: i64 => imports,
            SeriesId series_id: i64 => series,
            Body body: Sealed<Kept>,
        }
    }

    /// What brought records in, as the history lists it
    imports {
        key id: i64 = Option<i64>;
        profile profile_id: i64;
        cols {
            At at: i64,
            Origin origin: String,
            Format format: String,
            Meta meta: Option<Sealed<Kept>>,
            Synced synced: Option<i64>,
            ConnectionId connection_id: Option<i64> => connections,
            Note note: Option<Sealed<Kept>>,
            Name name: Option<Sealed<String>>,
            CreatedBy created_by: Option<i64>,
        }
    }

    /// A file of the records
    documents {
        key id: String = String;
        profile profile_id: i64;
        cols {
            Path path: Sealed<String>,
            Ext ext: String,
            ImportId import_id: Option<i64> => imports,
            Sha sha: Option<String>,
            RulesRun rules_run: i64,
        }
    }

    /// The words read from a document
    document_text {
        key doc_id: String = String;
        through documents(doc_id);
        cols {
            State state: String,
            Source source: Option<String>,
            Why why: Option<String>,
            Pages pages: Option<i64>,
            Read read: Option<i64>,
            Capped capped: Option<String>,
            Langs langs: Option<String>,
            Tries tries: i64,
            At at: i64,
            Body body: Option<Sealed<String>>,
        }
    }

    /// What a person changed of the records
    edits {
        key id: i64 = Option<i64>;
        profile profile_id: i64;
        cols {
            Target target: String,
            TargetKey target_key: Sealed<String>,
            Action action: String,
            Other other: Option<String>,
            OtherKey other_key: Option<Sealed<String>>,
            Value value: Option<Sealed<Kept>>,
            CreatedBy created_by: Option<i64>,
            At at: i64,
        }
    }

    /// Whether two results are the same one
    same_results {
        key id: i64 = Option<i64>;
        profile profile_id: i64;
        cols {
            Pair pair: String,
            AKey a_key: Sealed<String>,
            BKey b_key: Sealed<String>,
            Same same: i64,
            Value value: Option<Sealed<Kept>>,
            CreatedBy created_by: Option<i64>,
            At at: i64,
        }
    }

    /// What a lab's name for a test stands for. A map of no profile is of older installs
    labmaps {
        key id: i64 = Option<i64>;
        profile profile_id: Option<i64>;
        cols {
            Lookup lookup: String,
            Importer importer: String,
            Source source: Sealed<KeptSpaced>,
            Target target: Option<Sealed<String>>,
            CreatedBy created_by: Option<i64>,
            CreatedName created_name: String,
            Created created: i64,
            ChangedBy changed_by: Option<i64>,
            ChangedName changed_name: Option<String>,
            Changed changed: Option<i64>,
            ImportId import_id: Option<i64> => imports,
            Used used: Option<i64>,
            Checked checked: Option<i64>,
        }
    }

    /// What a change of the lab maps moved, for its undo
    labmap_changes {
        key id: i64 = Option<i64>;
        profile profile_id: i64;
        cols {
            Series series: i64,
            Value value: Sealed<KeptSpaced>,
            CreatedBy created_by: Option<i64>,
            At at: i64,
        }
    }

    /// What a person said of a record a second look was asked at
    look_marks {
        key id: i64 = Option<i64>;
        profile profile_id: i64;
        cols {
            Kind kind: String,
            Target target: String,
            Value value: Sealed<Kept>,
            Created created: i64,
            CreatedBy created_by: Option<i64>,
        }
    }

    /// How the columns of a CSV file were read
    csv_maps {
        key id: i64 = Option<i64>;
        profile profile_id: i64;
        cols {
            Lookup lookup: String,
            Mapping mapping: Sealed<Kept>,
            ImportId import_id: Option<i64>,
            Used used: i64,
            Created created: i64,
            CreatedBy created_by: Option<i64>,
        }
    }

    /// How a test's two units are shown
    unit_choices {
        key id: i64 = Option<i64>;
        profile profile_id: i64;
        cols {
            Lookup lookup: String,
            Value value: Sealed<Kept>,
            ImportId import_id: Option<i64>,
            Used used: i64,
            Created created: i64,
            CreatedBy created_by: Option<i64>,
            Changed changed: Option<i64>,
            ChangedBy changed_by: Option<i64>,
        }
    }

    /// The newest import an account has seen of a profile
    latest_seen {
        key user_id: i64 = i64;
        profile profile_id: i64;
        cols {
            ImportId import_id: i64,
            At at: i64,
        }
    }

    /// What "remove the records of a kind" took out, for its undo
    sync_removed {
        key id: i64 = Option<i64>;
        through imports(import_id);
        cols {
            ImportId import_id: i64,
            HomeImport home_import: i64 => imports,
            What what: What,
            Row row: Sealed<Kept>,
        }
    }
}

/// [`edits_of_target`]'s statement
pub(crate) const EDITS_OF_TARGET: &str =
    "SELECT id FROM edits WHERE profile_id = ?1 AND target = ?2 ORDER BY id";

/// The numbers of the profile's corrections of the event whose key's hash is `target`, in order. They are found by the
/// index `edits_target`, without a look at the others
pub fn edits_of_target(
    of: &Read<'_>,
    profile: ProfileId,
    target: &str,
) -> Result<Vec<i64>, StoreError> {
    let mut statement = of.db.prepare_cached(EDITS_OF_TARGET)?;
    let ids = statement.query_map(params![profile.0, target], |row| row.get(0))?;
    Ok(ids.collect::<Result<_, _>>()?)
}

/// The numbers of the profile's corrections of one kind, in order, without what they hold
pub fn edits_of_action(
    of: &Read<'_>,
    profile: ProfileId,
    action: &str,
) -> Result<Vec<i64>, StoreError> {
    let sql = "SELECT id FROM edits WHERE profile_id = ?1 AND action = ?2 ORDER BY id";
    let mut statement = of.db.prepare_cached(sql)?;
    let ids = statement.query_map(params![profile.0, action], |row| row.get(0))?;
    Ok(ids.collect::<Result<_, _>>()?)
}

/// The highest number a correction has now, whichever profile's it is: one made next has a higher one
pub fn newest_edit(of: &Read<'_>) -> Result<Option<i64>, StoreError> {
    let newest = of
        .db
        .query_row("SELECT MAX(id) FROM edits", [], |row| row.get(0))?;
    Ok(newest)
}

/// How much a profile's records come from, counted without opening any
#[derive(Debug, Default, Clone, Copy, PartialEq, Eq)]
pub struct Sizes {
    /// The person's corrections
    pub corrections: u64,
    pub events: u64,
    pub results: u64,
    /// The length of what is stored of the events, series, results, imports' lists, what imports keep of the records
    /// they changed, and corrections
    pub bytes: u64,
    /// Of those, what is text of the records however it is sealed: at least this much is read when they are put
    /// together
    pub text: u64,
    /// The length of the longest one of the texts in `bytes`
    pub longest: u64,
}

/// The profile's [`Sizes`]
pub fn sizes(of: &Read<'_>, profile: ProfileId) -> Result<Sizes, StoreError> {
    let stored = [
        ("events", "body"),
        ("events", "detail"),
        ("events", "cost"),
        ("series", "body"),
        ("results", "body"),
        ("imports", "meta"),
        ("edits", "value"),
    ];
    let mut lengths: Vec<String> = stored
        .map(|(table, column)| {
            format!("SELECT length(\"{column}\") AS n FROM \"{table}\" WHERE profile_id = ?1")
        })
        .into();
    // what an import keeps of the records it changed is the profile's through the import
    lengths.push(
        "SELECT length(previous) AS n FROM sync_changes \
         WHERE import_id IN (SELECT id FROM imports WHERE profile_id = ?1)"
            .to_owned(),
    );
    // what sealing adds to a text is less than this
    let sql = format!(
        "SELECT (SELECT COUNT(*) FROM edits WHERE profile_id = ?1), \
         (SELECT COUNT(*) FROM events WHERE profile_id = ?1), \
         (SELECT COUNT(*) FROM results WHERE profile_id = ?1), \
         COALESCE(SUM(n), 0), COALESCE(SUM(max(n - 64, 0)), 0), COALESCE(MAX(n), 0) FROM ({})",
        lengths.join(" UNION ALL ")
    );
    let found = of.db.query_row(&sql, [profile.0], |row| {
        let number = |at| row.get::<_, i64>(at).map(i64::unsigned_abs);
        Ok(Sizes {
            corrections: number(0)?,
            events: number(1)?,
            results: number(2)?,
            bytes: number(3)?,
            text: number(4)?,
            longest: number(5)?,
        })
    })?;
    Ok(found)
}

/// The lab-name matches that a profile's own reviews made, whose number changes when they go
pub mod own_labmaps {
    use crate::error::StoreError;
    use crate::rows::ProfileId;
    use crate::tx::{Read, Write};

    /// How many there are
    pub fn count(of: &Read<'_>, profile: ProfileId) -> Result<usize, StoreError> {
        let there: i64 = of.db.query_row(
            "SELECT COUNT(*) FROM labmaps NOT INDEXED WHERE profile_id = ?1",
            [profile.0],
            |row| row.get(0),
        )?;
        Ok(usize::try_from(there).unwrap_or(usize::MAX))
    }

    /// Raises the matches' number, after some have gone with their profile or its rows (`labmap.forget_profile`)
    pub fn changed(into: &Write<'_>) -> Result<(), StoreError> {
        into.db()?.execute(
            "INSERT INTO meta(k, v) VALUES('labmaps_rev', '1')
                 ON CONFLICT(k) DO UPDATE SET v = CAST(v AS INTEGER) + 1",
            [],
        )?;
        Ok(())
    }
}
