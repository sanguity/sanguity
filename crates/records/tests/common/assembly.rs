//! Rows made here, and a recording's rows put together

use pycompat::json::Value;
use records::LogicError;
use records::assemble::{Assembled, Mode, Rev, assemble};
use records::error::Table;
use records::snapshot::ctx::Ctx;
use records::snapshot::rows::{EventBody, EventRow, ImportRow, Rows};
use sha2::{Digest, Sha256};

use crate::common::recorded::{Case, World, case, parsed, rows, world};

/// A row's version, as long and as plain as the server's
pub fn rev(table: Table, id: i64) -> String {
    let hash = Sha256::digest(format!("{}:{id}", table.0).as_bytes());
    hash.iter().take(10).map(|b| format!("{b:02x}")).collect()
}

pub fn put_together(
    rows: &mut Rows,
    ctx: &Ctx,
    mode: Mode,
) -> Result<Option<Assembled>, LogicError> {
    let bodies = rows.take_bodies()?;
    let rev: &Rev = &rev;
    assemble(bodies, rows, ctx, mode, rev)
}

/// A recorded case's rows and what its rules are told; None where only the rows' hashes are recorded
pub fn held(case: &Case) -> Result<Option<(Rows, World)>, String> {
    let Some(rows) = rows(case)? else {
        return Ok(None);
    };
    Ok(Some((rows, world(case)?)))
}

/// The made-up person's world, which rows made here are read in
pub fn person() -> Result<(Rows, World), String> {
    let case = case("server/made/person");
    held(&case)?.ok_or_else(|| "no rows".to_owned())
}

pub fn json(text: &str) -> Value {
    // a text that reads as none shows in what is made of it
    parsed(text).unwrap_or_else(|e| Value::Str(format!("not JSON: {e}")))
}

pub fn import(rows: &mut Rows, id: i64, meta: Value) {
    rows.imports.push(ImportRow {
        id,
        profile_id: 1,
        at: 1_794_744_000 + id,
        origin: "upload".into(),
        format: "fhir".into(),
        meta,
        synced: None,
        connection_id: None,
        note: None,
        name: None,
        created_by: Some(1),
    });
}

pub fn event(
    rows: &mut Rows,
    id: i64,
    import: i64,
    body: &str,
    detail: Option<&str>,
    cost: Option<&str>,
) {
    rows.events.push(EventRow {
        id,
        profile_id: 1,
        import_id: import,
        cost_seq: cost.map(|_| id),
        key_hash: None,
    });
    if let Some(bodies) = rows.bodies.as_mut() {
        bodies.events.push(EventBody {
            body: json(body),
            detail: detail.map(json),
            cost: cost.map(json),
        });
    }
}

// as in `common`: a test program uses the helpers it needs
const _: fn() = || {
    let _ = (put_together, held, person, json, import, event);
};
