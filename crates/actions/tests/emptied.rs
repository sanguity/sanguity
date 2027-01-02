//! A cell that was emptied, where a record or a correction should be, is one that can't be read

use std::error::Error;
use std::fs;
use std::path::Path;

use pycompat::date::Date;
use pycompat::zone::Zone;
use records::snapshot::load::load;
use store::error::StoreError;
use store::gate::enter;
use store::open::{Options, Store};
use store::raw::{self, Cell, Change};
use store::schema::Version;
use vault::key::Keyring;

type Made<T> = Result<T, Box<dyn Error>>;

fn row(table: &str, cells: &[(&str, Cell)]) -> Change {
    let cells = cells
        .iter()
        .map(|(name, cell)| ((*name).to_owned(), cell.clone()));
    Change::Insert {
        table: table.to_owned(),
        cells: cells.collect(),
    }
}

fn text(s: &str) -> Cell {
    Cell::Text(s.to_owned())
}

#[test]
fn an_emptied_record_or_correction_is_counted_as_unread() -> Made<()> {
    let data = Path::new(env!("CARGO_TARGET_TMPDIR")).join("emptied");
    if data.exists() {
        fs::remove_dir_all(&data)?;
    }
    fs::create_dir_all(&data)?;
    let key = Path::new(env!("CARGO_MANIFEST_DIR")).join("../store/tests/data/recorded/key");
    let ring = Keyring::parse(&fs::read(&key)?)?;
    let passed = enter(&data, None).map_err(StoreError::from)?;
    let options = Options::server(0, Version::FIRST);
    let store = Store::open(passed, Keyring::parse(&fs::read(&key)?)?, options)?;
    let one = Cell::Int(1);
    let edited = vault::seal::seal_field(ring.current(), "made-up")?;
    let empty = vault::seal::seal_field(ring.current(), "{}")?;
    let event = |id: i64, body: Cell, detail: Cell| {
        row(
            "events",
            &[
                ("id", Cell::Int(id)),
                ("profile_id", one.clone()),
                ("import_id", one.clone()),
                ("body", body),
                ("detail", detail),
                ("cost", text("")),
                ("key_hash", text("")),
            ],
        )
    };
    raw::change(
        &store,
        &[
            row(
                "profiles",
                &[
                    ("id", one.clone()),
                    ("name", text("Made Up")),
                    ("created", one.clone()),
                ],
            ),
            row(
                "imports",
                &[
                    ("id", one.clone()),
                    ("profile_id", one.clone()),
                    ("at", one.clone()),
                    ("origin", text("upload")),
                    ("format", text("sanguity-data")),
                ],
            ),
            event(1, text(""), Cell::Null),
            event(2, text(&empty), text("")),
            event(3, text(&empty), Cell::Null),
            row(
                "edits",
                &[
                    ("id", one.clone()),
                    ("profile_id", one.clone()),
                    ("target", text("made-up")),
                    ("target_key", text(&edited)),
                    ("action", text("rename")),
                    ("value", text("")),
                    ("at", one.clone()),
                ],
            ),
        ],
    )?;
    let today = Date::from_ordinal(739_000).ok_or("a day")?;
    let found = store.read(|read| load(read, &ring, 1, today, &Zone::utc()))?;
    let (_, rows) = found.ok_or("the profile")?;
    let unread = |table, column| rows.unread.of(table, column);
    assert_eq!(unread("events", "body"), 1);
    // nothing at all is none, not one that can't be read
    assert_eq!(unread("events", "detail"), 1);
    assert_eq!(unread("events", "cost"), 0);
    assert_eq!(unread("edits", "value"), 1);
    Ok(())
}
