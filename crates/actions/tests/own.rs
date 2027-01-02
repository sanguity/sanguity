//! What people write themselves: the journal with its photos, family history, follow-ups and records requests

mod common;

use std::io;
use std::path::Path;
use std::sync::atomic::Ordering;

use actions::own::{family, followups, journal, requests};
use actions::{ActionError, Call, Denied, Desk, Done, Kind, Said};
use pycompat::json::{Int, Object, Value};
use records::Edition;
use records::docs::links::{own_reference, rec_hash};
use store::rows::people::Role;
use store::tx::Read;
use vault::lookup::SourceKeys;
use vault::password::Pepper;

use common::Made;
use common::acts::own::{self as recorded, Gives, P, World};
use common::held::{self, parsed};
use common::replay::replay;

#[test]
fn what_0_4_2_recorded_is_done_the_same() -> Made<()> {
    let folder = Path::new(env!("CARGO_MANIFEST_DIR"));
    let folder = folder.join("../../tests/fixtures/recorded/acts/own");
    let ran = replay(&recorded::area(), &folder, Edition::Server, "own-replay")?;
    assert_eq!((ran.asked, ran.asked + ran.carried), (310, 608));
    Ok(())
}

// ------------------------------------------------------------ helpers

fn text(s: &str) -> Value {
    Value::Str(s.to_owned())
}

fn int(n: i64) -> Value {
    Value::Int(Int::Small(n))
}

fn object(json: &str) -> Made<Object> {
    match parsed(json)? {
        Value::Object(map) => Ok(map),
        _ => Err("an object was expected".into()),
    }
}

fn field<'a>(value: &'a Value, key: &str) -> &'a Value {
    match value {
        Value::Object(map) => map.get(key).unwrap_or(&Value::Null),
        _ => &Value::Null,
    }
}

fn nothing() -> Value {
    Value::Object(Object::new())
}

fn world(test: &str) -> Made<World> {
    World::new(test, Edition::Server, &nothing())
}

fn refusal<T>(done: Result<T, ActionError>) -> Made<(Kind, String)> {
    match done {
        Err(ActionError::Said(Said { kind, words, .. })) => Ok((kind, words.into_owned())),
        Err(other) => Err(format!("{other:?}").into()),
        Ok(_) => Err("it was done".into()),
    }
}

fn unread<T>(done: Result<T, ActionError>) -> bool {
    matches!(done, Err(ActionError::Unreadable))
}

const NOTE: &str = r#"{"kind": "note", "t": "2026-11-10", "note": "Made-up words"}"#;
const ACHE: &str = r#"{"kind": "symptom", "t": "2026-11-10", "title": "Made-up ache"}"#;
const MOTHER: &str = r#"{"relation": "Mother", "name": "Ann"}"#;
const CALL: &str = r#"{"text": "Ask about it", "due": "2026-12-01"}"#;
const ASK: &str = r#"{"to": "Made Clinic"}"#;

/// `of` with these photos, by their numbers and the spot each is of
fn with_photos(of: &str, photos: &[(i64, &str)]) -> Made<Object> {
    let mut fields = object(of)?;
    let one = |(id, spot): &(i64, &str)| {
        let photo = [("id", int(*id)), ("alt", text("")), ("spot", text(spot))];
        Value::Object(photo.into())
    };
    fields.insert("photos", Value::Array(photos.iter().map(one).collect()));
    Ok(fields)
}

/// The version the page shows of an entry
fn version(w: &World, id: i64) -> Made<String> {
    let listed = journal::entries(&w.desk, &w.call(2)?, P, Some(&[id]))?;
    match listed.first().map(|entry| field(entry, "rev")) {
        Some(Value::Str(rev)) => Ok(rev.clone()),
        _ => Err("no such entry".into()),
    }
}

// ------------------------------------------------------------ pictures

fn block(marker: u8, body: &[u8]) -> Vec<u8> {
    let length = u16::try_from(body.len() + 2).unwrap_or(u16::MAX);
    [&[0xff, marker], length.to_be_bytes().as_slice(), body].concat()
}

/// A JPEG that says where it was taken, by which camera, when, and shows a smaller picture of itself, in every place
/// one can say so
fn jpeg() -> Vec<u8> {
    let exif = [
        b"Exif\0\0II*\0\x08\0\0\0\x03\0".as_slice(),
        b"\x0f\x01\x02\0\x04\0\0\0Cam\0\x12\x01\x03\0\x01\0\0\0\x06\0\0\0\x25\x88\x04\0\x01\0\0\0\0\0\0\0\0\0\0\0",
        b"\xff\xd8thumbnail-in-exif\xff\xd9",
    ]
    .concat();
    let jfif = [
        b"JFIF\0\x01\x01\0\0\x01\0\x01\x02\x02".as_slice(),
        b"thumbnail-in\0",
    ]
    .concat();
    [
        b"\xff\xd8".to_vec(),
        block(0xe0, &jfif),
        block(0xe1, &exif),
        block(
            0xe1,
            b"http://ns.adobe.com/xap/1.0/\0<exif:GPSLatitude>12,3N",
        ),
        block(0xed, b"Photoshop 3.0\0made-up-place"),
        block(0xfe, b"made-up-comment"),
        block(0xdb, &[0; 65]),
        block(0xda, b"\x01\x01\0\0\x3f\0"),
        b"drawn\xff\xd9made-up-place-after-the-end".to_vec(),
    ]
    .concat()
}

fn chunk(kind: &[u8; 4], body: &[u8]) -> Vec<u8> {
    let length = u32::try_from(body.len()).unwrap_or(u32::MAX);
    // a chunk's checksum isn't looked at
    [length.to_be_bytes().as_slice(), kind, body, &[0; 4]].concat()
}

/// A PNG that draws `drawn`, with `more` beside it
fn png(drawn: &[u8], more: &[(&[u8; 4], &[u8])]) -> Vec<u8> {
    let more: Vec<u8> = more
        .iter()
        .flat_map(|(kind, body)| chunk(kind, body))
        .collect();
    [
        b"\x89PNG\r\n\x1a\n".to_vec(),
        chunk(b"IHDR", b"\0\0\0\x01\0\0\0\x01\x08\x02\0\0\0"),
        more,
        chunk(b"IDAT", drawn),
        chunk(b"IEND", b""),
    ]
    .concat()
}

fn webp() -> Vec<u8> {
    let part = |name: &[u8; 4], body: &[u8]| {
        let length = u32::try_from(body.len()).unwrap_or(u32::MAX);
        let even = vec![0; body.len() % 2];
        [name.as_slice(), &length.to_le_bytes(), body, &even].concat()
    };
    let body = [
        b"WEBP".to_vec(),
        part(b"VP8X", &[0x0c, 0, 0, 0, 0, 0, 0, 0, 0, 0]),
        part(b"VP8L", b"drawn"),
        part(
            b"EXIF",
            b"II*\0\x08\0\0\0\x01\0\x25\x88\x04\0\x01\0\0\0\0\0\0\0made-up-place",
        ),
        part(b"XMP ", b"<exif:GPSLatitude>12,3N"),
    ]
    .concat();
    let length = u32::try_from(body.len()).unwrap_or(u32::MAX);
    [b"RIFF".as_slice(), &length.to_le_bytes(), &body].concat()
}

fn contains(data: &[u8], what: &[u8]) -> bool {
    data.windows(what.len()).any(|at| at == what)
}

fn send(w: &World, data: &[u8]) -> Result<Done<journal::Photo>, ActionError> {
    let call = w.call(2).map_err(|_| ActionError::Unreadable)?;
    journal::add_photo(&w.desk, &call, P, None, &mut &*data)
}

/// `n` photos sent
fn sent(w: &World, n: usize) -> Made<()> {
    for _ in 0..n {
        send(w, &png(b"drawn", &[]))?;
    }
    Ok(())
}

#[test]
fn a_photo_comes_back_without_its_place() -> Made<()> {
    let w = world("own-place")?;
    let text_chunks = [
        (b"tEXt", b"GPS made-up-place".as_slice()),
        (
            b"iTXt",
            b"XML:com.adobe.xmp\0\0\0\0\0<exif:GPSLatitude>12,3N",
        ),
        (
            b"eXIf",
            b"II*\0\x08\0\0\0\x01\0\x25\x88\x04\0\x01\0\0\0\0\0\0\0",
        ),
    ];
    let place = "where it was taken (GPS location)";
    let pictures = [
        (jpeg(), "image/jpeg", true),
        (png(b"drawn", &text_chunks), "image/png", false),
        (webp(), "image/webp", false),
    ];
    for (n, (picture, media, camera)) in pictures.into_iter().enumerate() {
        let id = i64::try_from(n)? + 1;
        let photo = send(&w, &picture)?.value;
        assert_eq!(photo.id, id);
        assert!(photo.removed.contains(&place), "{media}");
        let said = "the camera or phone it was taken with";
        assert_eq!(photo.removed.contains(&said), camera, "{media}");
        let c = w.call(2)?;
        // it is no one's to see until an entry has it
        let (kind, words) = refusal(journal::photo(&w.desk, &c, P, id))?;
        assert_eq!((kind, &*words), (Kind::Gone, "That photo isn't here."));
        journal::add(&w.desk, &c, P, &with_photos(NOTE, &[(id, "")])?)?;
        let shown = journal::photo(&w.desk, &c, P, id)?;
        assert_eq!(shown.media, media);

        // the file there is sealed, and opened it is what is shown
        let row = w.rows("journal_photos")?.pop().ok_or("the row")?;
        let Value::Str(file) = field(&row, "file") else {
            return Err("a file's name".into());
        };
        let path = w.files()?;
        let path = path
            .iter()
            .find(|path| path.ends_with(file))
            .ok_or("the file")?;
        let stored = std::fs::read(path)?;
        assert!(!contains(&stored, b"drawn"));
        let opened = vault::stream::read_file(path, w.desk.store().keys(), 1 << 20)?;
        assert!(opened == shown.data && contains(&opened, b"drawn"));
        assert_eq!(*field(&row, "bytes"), int(i64::try_from(opened.len())?));
        for gone in [
            b"GPS".as_slice(),
            b"made-up",
            b"thumbnail",
            b"adobe",
            b"Cam",
            b"\x25\x88\x04\0",
        ] {
            assert!(contains(&picture, gone) || n > 0);
            assert!(!contains(&opened, gone), "{media}: {gone:?}");
        }
        // which way up it is stays, and only that
        let way = records::read::photo::orientation(&opened);
        assert_eq!(way, if n == 0 { 6 } else { 1 });
    }
    // a viewer sees it, and one who is no member has no such profile
    let viewer = w.desk.store().write(
        |_| Ok(()),
        |w| {
            let role = store::rows::people::memberships::Change::Role(Role::Viewer);
            store::rows::people::memberships::update(w, P, 3, &[role])
        },
    );
    assert!(viewer.map_err(|e: store::error::StoreError| e)?.changed);
    assert!(journal::photo(&w.desk, &w.call(3)?, P, 1).is_ok());
    let theirs = journal::photo(&w.desk, &w.call(5)?, P, 1);
    assert!(matches!(
        theirs,
        Err(ActionError::Denied(Denied::NoProfile))
    ));
    Ok(())
}

#[test]
fn a_helper_s_answer_is_checked_again() -> Made<()> {
    let not = "That file isn't a picture Sanguity can keep: attach a JPEG, PNG or WebP photo.";
    for (gives, kind, said) in [
        (Gives::TheOriginal, Kind::Unprocessable, None),
        (Gives::AnotherKind, Kind::Unprocessable, None),
        (Gives::AnotherPicture, Kind::Unprocessable, None),
        (Gives::AnotherAsSent, Kind::Unprocessable, None),
        (Gives::More, Kind::Unprocessable, None),
        (Gives::Pages, Kind::Unprocessable, None),
        (Gives::Nothing, Kind::Unprocessable, None),
        // never in words of the helper's own
        (Gives::Words, Kind::Wrong, Some(not)),
    ] {
        let w = World::with("own-helper", Edition::Server, &nothing(), gives)?;
        let before = w.all()?;
        let (refused, words) = refusal(send(&w, &jpeg()))?;
        assert_eq!(refused, kind);
        let refusal = records::wall::WallError::Refused.said(Edition::Server);
        assert_eq!(words, said.map_or(refusal, str::to_owned));
        assert_eq!(w.helper.asked.load(Ordering::SeqCst), 1);
        assert!(w.all()? == before);
    }
    // one that was sent clean may come back as it was sent
    let w = World::with(
        "own-helper",
        Edition::Server,
        &nothing(),
        Gives::TheOriginal,
    )?;
    send(&w, &png(b"drawn", &[]))?;
    // and what is no picture by its first bytes is never given to a helper
    let (_, words) = refusal(send(&w, b"%PDF-1.7 made up"))?;
    assert_eq!(words, not);
    assert_eq!(w.helper.asked.load(Ordering::SeqCst), 1);
    Ok(())
}

#[test]
fn a_photo_is_looked_at_before_the_write_lock_is_taken() -> Made<()> {
    let w = world("own-before-lock")?;
    let looked = std::cell::Cell::new(None);
    let still = |_: &Read<'_>| {
        // a write from inside one is refused at once
        let busy = w
            .desk
            .store()
            .write(|_| Ok(()), |_| Ok::<_, ActionError>(()));
        if busy.is_err() {
            looked.set(Some(w.helper.asked.load(Ordering::SeqCst)));
        }
        Ok(())
    };
    let c = Call {
        still: &still,
        ..w.call(2)?
    };
    journal::add_photo(&w.desk, &c, P, None, &mut &*jpeg())?;
    assert_eq!(looked.get(), Some(1));
    Ok(())
}

/// A picture that goes on for as long as it is read, and how much of it was
struct Endless {
    start: Vec<u8>,
    given: usize,
    most: usize,
}

impl io::Read for Endless {
    fn read(&mut self, into: &mut [u8]) -> io::Result<usize> {
        let room = into.len().min(self.most - self.given);
        for (n, to) in into.iter_mut().take(room).enumerate() {
            *to = self.start.get(self.given + n).copied().unwrap_or(1);
        }
        self.given += room;
        Ok(room)
    }
}

#[test]
fn a_photo_over_the_limit_stops_at_the_limit() -> Made<()> {
    const MOST: usize = 20 << 20;
    let w = world("own-limit")?;
    let c = w.call(2)?;
    let mut from = Endless {
        start: png(b"drawn", &[]),
        given: 0,
        most: usize::MAX,
    };
    let said = "That photo is too big: a photo can be at most 20 MB.";
    let (kind, words) = refusal(journal::add_photo(&w.desk, &c, P, None, &mut from))?;
    assert_eq!((kind, &*words), (Kind::TooBig, said));
    assert_eq!(from.given, MOST + 1);
    // one that says so beforehand isn't read at all
    from.given = 0;
    let over = Some(20 * 1024 * 1024 + 1);
    let (kind, words) = refusal(journal::add_photo(&w.desk, &c, P, over, &mut from))?;
    assert_eq!((kind, &*words, from.given), (Kind::TooBig, said, 0));
    // one that says less than it is stops there too
    let (kind, _) = refusal(journal::add_photo(&w.desk, &c, P, Some(5), &mut from))?;
    assert_eq!((kind, from.given), (Kind::TooBig, MOST + 1));
    assert_eq!(w.helper.asked.load(Ordering::SeqCst), 0);
    assert!(w.files()?.is_empty() && w.rows("journal_photos")?.is_empty());

    // and one of just the limit is taken, whole
    let frame = png(b"", &[]).len();
    let full = png(&vec![7; MOST - frame], &[]);
    assert_eq!(full.len(), MOST);
    let photo = send(&w, &full)?.value;
    assert_eq!(photo.bytes, i64::try_from(MOST)?);
    drop(full);

    // the limit is the one that is set, and never more than such a file is opened at
    w.desk.set_photo_most(1 << 20);
    let (_, words) = refusal(send(&w, &png(&vec![7; 1 << 20], &[])))?;
    assert_eq!(words, "That photo is too big: a photo can be at most 1 MB.");
    w.desk.set_photo_most(u64::MAX);
    assert_eq!(w.desk.photo_most(), store::files::MOST_PHOTO);
    Ok(())
}

/// A body that ends in an error
struct Broken(Vec<u8>, bool);

impl io::Read for Broken {
    fn read(&mut self, into: &mut [u8]) -> io::Result<usize> {
        if self.1 {
            return Err(io::Error::from(io::ErrorKind::ConnectionReset));
        }
        self.1 = true;
        self.0.as_slice().read(into)
    }
}

#[test]
fn a_photo_that_isn_t_saved_leaves_no_file() -> Made<()> {
    // no row can be made by an account that isn't there, which a phone isn't asked about
    let w = World::new("own-unsaved", Edition::Phone, &nothing())?;
    let c = w.call(77)?;
    let done = journal::add_photo(&w.desk, &c, P, None, &mut &*jpeg());
    assert!(matches!(done, Err(ActionError::Store(_))));
    assert!(w.files()?.is_empty() && w.rows("journal_photos")?.is_empty());
    // the same by one that is there is saved
    send(&w, &jpeg())?;
    assert_eq!(w.files()?.len(), 1);

    // one whose sending broke off is no photo, though what came is one
    let whole = png(b"drawn", &[]);
    let w = world("own-unsaved-read")?;
    let broken = journal::add_photo(&w.desk, &w.call(2)?, P, None, &mut Broken(whole, false));
    assert!(matches!(broken, Err(ActionError::Store(_))));
    assert!(w.files()?.is_empty() && w.rows("journal_photos")?.is_empty());
    Ok(())
}

#[test]
fn a_photo_waits_a_day_for_its_entry() -> Made<()> {
    let mut w = world("own-waits")?;
    sent(&w, 1)?;
    w.at += 86_400;
    sent(&w, 1)?;
    assert_eq!(w.rows("journal_photos")?.len(), 2);
    w.at += 1;
    sent(&w, 1)?;
    assert_eq!((w.rows("journal_photos")?.len(), w.files()?.len()), (2, 2));
    // where one can't be read none goes: it may be one that is saved
    w.damage("journal_photos", "bytes", 3)?;
    w.at += 200_000;
    sent(&w, 1)?;
    assert_eq!(w.stored("journal_photos")?.len(), 3);
    assert_eq!(w.files()?.len(), 3);
    Ok(())
}

#[test]
fn a_helper_that_has_no_turn_is_said_of_the_photo() -> Made<()> {
    let words = "Sanguity is busy with something else, so that photo couldn't be taken. Try again.";
    for gives in [
        Gives::Busy { imports: true },
        Gives::Busy { imports: false },
        Gives::GaveWay,
    ] {
        let w = World::with("own-busy", Edition::Server, &nothing(), gives)?;
        let (kind, said) = refusal(send(&w, &jpeg()))?;
        assert_eq!((kind, &*said), (Kind::Busy, words));
        assert!(w.files()?.is_empty() && w.rows("journal_photos")?.is_empty());
    }
    Ok(())
}

/// A JPEG with nothing to take out of it
fn bare_jpeg() -> Vec<u8> {
    [
        b"\xff\xd8".to_vec(),
        block(0xdb, &[0; 65]),
        block(0xda, b"\x01\x01\0\0\x3f\0"),
        b"drawn\xff\xd9".to_vec(),
    ]
    .concat()
}

#[test]
fn a_helper_s_answer_is_at_most_64_bytes_longer() -> Made<()> {
    for (by, taken) in [(64, true), (65, false)] {
        let w = World::with("own-longer", Edition::Server, &nothing(), Gives::Longer(by))?;
        let sent = send(&w, &bare_jpeg());
        match taken {
            true => assert_eq!(sent?.value.bytes, i64::try_from(bare_jpeg().len() + by)?),
            false => assert_eq!(refusal(sent)?.0, Kind::Unprocessable),
        }
    }
    Ok(())
}

#[test]
fn a_viewer_s_photo_is_refused_before_it_is_read() -> Made<()> {
    let w = world("own-viewer-photo")?;
    let role = w.desk.store().write(
        |_| Ok(()),
        |w| {
            let role = store::rows::people::memberships::Change::Role(Role::Viewer);
            store::rows::people::memberships::update(w, P, 3, &[role])
        },
    );
    assert!(role.map_err(|e: store::error::StoreError| e)?.changed);
    let mut from = Endless {
        start: png(b"drawn", &[]),
        given: 0,
        most: usize::MAX,
    };
    let refused = journal::add_photo(&w.desk, &w.call(3)?, P, None, &mut from);
    let needs = Denied::NeedsRole(Role::Editor);
    assert!(matches!(refused, Err(ActionError::Denied(said)) if said == needs));
    assert_eq!(from.given, 0);
    Ok(())
}

const GONE: &str = "A photo isn't here any more: attach it again.";

#[test]
fn a_waiting_photo_is_its_sender_s() -> Made<()> {
    let w = world("own-sender")?;
    let d = &w.desk;
    // photo 1 is the editor's
    sent(&w, 1)?;
    let other = journal::add(d, &w.call(3)?, P, &object(NOTE)?)?.value;
    let before = w.all()?;
    for user in [1, 3] {
        let c = w.call(user)?;
        for id in [1, 99] {
            let fields = with_photos(NOTE, &[(id, "")])?;
            let (kind, words) = refusal(journal::add(d, &c, P, &fields))?;
            assert_eq!((kind, &*words), (Kind::Wrong, GONE), "{user} {id}");
            let changed = journal::change(d, &c, P, other, &fields, None);
            assert_eq!(refusal(changed)?.1, GONE, "{user} {id}");
        }
    }
    assert!(w.all()? == before);
    // once it is saved it is the entry's, which any editor changes
    let fields = with_photos(NOTE, &[(1, "")])?;
    let id = journal::add(d, &w.call(2)?, P, &fields)?.value;
    journal::change(d, &w.call(3)?, P, id, &fields, None)?;

    // one whose sender no row says is nobody's: it is answered as a number that isn't there
    let w = world("own-sender-none")?;
    let d = &w.desk;
    sent(&w, 1)?;
    w.set("journal_photos", "created_by", 1, store::raw::Cell::Null)?;
    let before = w.all()?;
    for user in [1, 2] {
        let fields = with_photos(NOTE, &[(1, "")])?;
        let (kind, words) = refusal(journal::add(d, &w.call(user)?, P, &fields))?;
        assert_eq!((kind, &*words), (Kind::Wrong, GONE), "{user}");
    }
    // nor is it a program's, which has no account
    let c = Call {
        by: actions::By::Program(store::activity::System::CommandLine),
        ..w.call(2)?
    };
    let fields = with_photos(NOTE, &[(1, "")])?;
    assert_eq!(refusal(journal::add(d, &c, P, &fields))?.1, GONE);
    assert!(w.all()? == before);
    Ok(())
}

#[test]
fn a_photo_the_save_names_is_kept_however_long_it_waited() -> Made<()> {
    for changed in [false, true] {
        let mut w = world("own-named")?;
        let first = journal::add(&w.desk, &w.call(2)?, P, &object(NOTE)?)?.value;
        // photo 1 is named, and photo 2 is left
        sent(&w, 2)?;
        w.at += 200_000;
        let (d, c) = (&w.desk, w.call(2)?);
        let fields = with_photos(NOTE, &[(1, "Arm")])?;
        let id = match changed {
            true => journal::change(d, &c, P, first, &fields, None).map(|_| first)?,
            false => journal::add(d, &c, P, &fields)?.value,
        };
        let rows = w.rows("journal_photos")?;
        let [row] = rows.as_slice() else {
            return Err("the named one alone is left".into());
        };
        assert_eq!(
            (field(row, "id"), field(row, "entry_id")),
            (&int(1), &int(id))
        );
        assert_eq!(w.files()?.len(), 1);
        assert!(journal::photo(d, &c, P, 1).is_ok());
    }
    // one that is gone already is refused, and nothing written
    let mut w = world("own-named-gone")?;
    sent(&w, 1)?;
    w.at += 200_000;
    sent(&w, 1)?;
    let before = w.all()?;
    let fields = with_photos(NOTE, &[(2, ""), (1, "")])?;
    let (kind, words) = refusal(journal::add(&w.desk, &w.call(2)?, P, &fields))?;
    assert_eq!((kind, &*words), (Kind::Wrong, GONE));
    assert!(w.all()? == before);
    Ok(())
}

#[test]
fn a_year_ahead_counts_from_the_server_s_day() -> Made<()> {
    let w = world("own-ahead")?;
    // where the person is it is the next day already
    let zone = r#"{"settings": [{"id": 1, "key": "dates.timeZone", "profile_id": null, "user_id": 2,
        "value": "Pacific/Kiritimati", "sealed": null, "changed": 1794700000, "changed_by": null}]}"#;
    w.put(&parsed(zone)?)?;
    let (d, c) = (&w.desk, w.call(2)?);
    followups::add(
        d,
        &c,
        P,
        &object(r#"{"text": "x", "in_n": 1, "in_unit": "days"}"#)?,
        &[],
    )?;
    let row = w.rows("followups")?.pop().ok_or("the row")?;
    assert_eq!(*field(field(&row, "body"), "due"), text("2026-11-17"));
    let note = |t: &str| object(&format!(r#"{{"kind": "note", "t": "{t}", "note": "x"}}"#));
    journal::add(d, &c, P, &note("2027-11-16")?)?;
    let (_, words) = refusal(journal::add(d, &c, P, &note("2027-11-17")?))?;
    assert_eq!(
        words,
        "That date is more than a year ahead: check the year."
    );
    Ok(())
}

#[test]
fn an_entry_whose_photos_can_t_be_told_isn_t_saved_over() -> Made<()> {
    for photos in [
        r#"[{"id": "1"}]"#,
        r#"[{"id": 1.5}]"#,
        r#"[{"alt": "x"}]"#,
        r#"["x"]"#,
        r#""x""#,
        "5",
        r#"{"id": 1}"#,
    ] {
        let w = world("own-odd-photos")?;
        let row = format!(
            r#"{{"journal": [{{"id": 1, "profile_id": 1, "body": {{"kind": "note", "t": "2026-11-10",
            "note": "x", "photos": {photos}}}, "created_by": 2, "created_name": "editor", "created": 1794700000}}]}}"#
        );
        w.put(&parsed(&row)?)?;
        let (d, c) = (&w.desk, w.call(2)?);
        let before = w.all()?;
        let changed = journal::change(d, &c, P, 1, &object(NOTE)?, None);
        assert!(unread(changed), "{photos}");
        assert!(unread(journal::remove(d, &c, P, 1, None)), "{photos}");
        assert!(w.all()? == before);
    }
    Ok(())
}

#[test]
fn entries_of_some_numbers_are_those_of_the_whole_list() -> Made<()> {
    let w = world("own-some")?;
    let (d, c) = (&w.desk, w.call(2)?);
    sent(&w, 1)?;
    journal::add(d, &c, P, &with_photos(NOTE, &[(1, "Arm")])?)?;
    journal::add(d, &c, P, &object(ACHE)?)?;
    let earlier = r#"{"kind": "note", "t": "2026-11-01", "note": "x"}"#;
    journal::add(d, &c, P, &object(earlier)?)?;
    for damaged in [None, Some(("body", 2)), Some(("created", 3))] {
        if let Some((column, id)) = damaged {
            w.damage("journal", column, id)?;
        }
        let all = journal::entries(d, &c, P, None)?;
        assert_eq!(all.len(), 3);
        for ids in [&[][..], &[1], &[3, 1, 1, 99], &[2], &[3, 2, 1]] {
            let some = journal::entries(d, &c, P, Some(ids))?;
            let of = all.iter().filter(|entry| {
                matches!(field(entry, "id"), Value::Int(Int::Small(id)) if ids.contains(id))
            });
            assert!(of.eq(some.iter()), "{damaged:?} {ids:?}");
        }
    }
    Ok(())
}

// ------------------------------------------------------------ the journal

#[test]
fn a_second_mood_of_a_day() -> Made<()> {
    let mood = |t: &str| object(&format!(r#"{{"kind": "mood", "t": "{t}", "mood": 4}}"#));
    let there = "There's a mood entry for that day already: change that one instead.";
    let w = world("own-mood")?;
    let (d, c) = (&w.desk, w.call(2)?);
    let first = journal::add(d, &c, P, &mood("2026-11-10")?)?.value;
    let other = journal::add(d, &c, P, &mood("2026-11-11")?)?.value;
    let before = w.all()?;
    let (kind, words) = refusal(journal::add(d, &c, P, &mood("2026-11-10")?))?;
    assert_eq!((kind, &*words), (Kind::Wrong, there));
    // nor is another day's moved onto it, nor a note made one
    let moved = journal::change(d, &c, P, other, &mood("2026-11-10")?, None);
    assert_eq!(refusal(moved)?.1, there);
    assert!(w.all()? == before);
    // but it is changed on its own day
    journal::change(d, &c, P, first, &mood("2026-11-10")?, None)?;

    // two that are there already, as an older version could leave, are each changed
    let twin = r#"{"journal": [{"id": 9, "profile_id": 1, "body": {"kind": "mood", "t": "2026-11-10", "mood": 1,
        "energy": null, "note": ""}, "created_by": 2, "created_name": "editor", "created": 1794700000}]}"#;
    w.put(&parsed(twin)?)?;
    journal::change(d, &c, P, 9, &mood("2026-11-10")?, None)?;

    // one that can't be read may be that day's: no second is added beside it, and everything else is
    w.damage("journal", "body", other)?;
    assert!(unread(journal::add(d, &c, P, &mood("2026-11-12")?)));
    assert_eq!(
        refusal(journal::add(d, &c, P, &mood("2026-11-10")?))?.1,
        there
    );
    journal::change(d, &c, P, 9, &mood("2026-11-10")?, None)?;
    journal::add(d, &c, P, &object(NOTE)?)?;
    Ok(())
}

#[test]
fn removing_an_entry_takes_its_photos_after_the_commit() -> Made<()> {
    let w = world("own-remove")?;
    let (d, c) = (&w.desk, w.call(2)?);
    sent(&w, 3)?;
    let id = journal::add(d, &c, P, &with_photos(NOTE, &[(1, "Arm"), (2, "")])?)?.value;
    let other = journal::add(d, &c, P, &with_photos(NOTE, &[(3, "Leg")])?)?.value;
    assert_eq!(w.files()?.len(), 3);

    // a removal that fails once the photos' rows are gone keeps them, and their files
    let damaged = r#"{"doc_links": [{"id": 1, "profile_id": 1, "doc_hash": "made-up", "rec_hash": "made-up", "body": {},
        "state": "linked", "created_by": 2, "created": 1794700000}]}"#;
    w.put(&parsed(damaged)?)?;
    w.set("doc_links", "rec_hash", 1, store::raw::Cell::Blob(vec![1]))?;
    let before = w.all()?;
    assert!(unread(journal::remove(d, &c, P, id, None)));
    assert!(w.all()? == before);
    w.set(
        "doc_links",
        "rec_hash",
        1,
        store::raw::Cell::Text("x".to_owned()),
    )?;

    journal::remove(d, &c, P, id, Some(&version(&w, id)?))?;
    let left = w.rows("journal_photos")?;
    let [left] = left.as_slice() else {
        return Err("one photo is left".into());
    };
    assert_eq!(*field(left, "id"), int(3));
    let Value::Str(file) = field(left, "file") else {
        return Err("its file's name".into());
    };
    let files = w.files()?;
    assert!(files.len() == 1 && files.iter().all(|path| path.ends_with(file)));
    // the spot only its photo was of goes too
    let spots = w.rows("journal_spots")?;
    assert!(matches!(spots.as_slice(), [spot] if *field(spot, "name") == text("Leg")));

    // a file already gone is no reason to keep the entry
    for path in files {
        std::fs::remove_file(path)?;
    }
    let (kind, _) = refusal(journal::photo(d, &c, P, 3))?;
    assert_eq!(kind, Kind::Gone);
    journal::remove(d, &c, P, other, None)?;
    assert!(w.rows("journal")?.is_empty() && w.rows("journal_spots")?.is_empty());
    Ok(())
}

#[test]
fn a_link_to_it_goes_with_it() -> Made<()> {
    type Act = fn(&Desk, &Call<'_>, i64) -> Result<(), ActionError>;
    let kinds: &[(&str, Act)] = &[
        ("journal", |d, c, id| {
            journal::remove(d, c, P, id, None).map(drop)
        }),
        ("followup", |d, c, id| {
            followups::remove(d, c, P, id).map(drop)
        }),
        ("request", |d, c, id| {
            requests::remove(d, c, P, id).map(drop)
        }),
    ];
    let w = world("own-links")?;
    let (d, c) = (&w.desk, w.call(2)?);
    for _ in 0..2 {
        journal::add(d, &c, P, &object(NOTE)?)?;
        followups::add(d, &c, P, &object(CALL)?, &[])?;
        requests::add(d, &c, P, &object(ASK)?, &[])?;
    }
    // each of them linked to two documents
    let keys = SourceKeys::from(&Pepper::from_bytes([7; 32]));
    let mut rows = Vec::new();
    for &(kind, _) in kinds {
        for id in [1, 2] {
            let reference = own_reference(kind, &int(id));
            for doc in ["a", "b"] {
                let body = [("doc", text(doc)), ("rec", reference.clone())];
                let row = [
                    ("profile_id", int(1)),
                    ("doc_hash", text(doc)),
                    ("rec_hash", text(&rec_hash(&keys, &reference))),
                    ("body", Value::Object(body.into())),
                    ("state", text("linked")),
                    ("created_by", int(2)),
                    ("created", int(1_794_700_000)),
                ];
                rows.push(Value::Object(row.into()));
            }
        }
    }
    held::insert(d, &[("doc_links", &rows)])?;
    for (n, &(kind, remove)) in kinds.iter().enumerate() {
        remove(d, &c, 1).map_err(|e| format!("{kind}: {e:?}"))?;
        let left = w.rows("doc_links")?;
        assert_eq!(left.len(), rows.len() - 2 * (n + 1), "{kind}");
        let of = |row: &&Value| {
            let named = field(field(row, "body"), "rec");
            (field(named, "type"), field(named, "id")) == (&text(kind), &int(1))
        };
        assert_eq!(left.iter().filter(of).count(), 0, "{kind}");
    }
    Ok(())
}

#[test]
fn five_hundred_documents_are_named_at_once_and_no_more() -> Made<()> {
    let w = world("own-many-links")?;
    let (d, c) = (&w.desk, w.call(2)?);
    let links: Vec<String> = (0..501).map(|n| format!("gone-{n}")).collect();
    let before = w.all()?;
    for refused in [
        refusal(followups::add(d, &c, P, &object(CALL)?, &links))?,
        refusal(requests::add(d, &c, P, &object(ASK)?, &links))?,
    ] {
        let words = "At most 500 documents are linked at once.";
        assert_eq!((refused.0, &*refused.1), (Kind::Unprocessable, words));
    }
    assert!(w.all()? == before);
    // one that is no document any more is left out without a word
    followups::add(d, &c, P, &object(CALL)?, links.get(1..).unwrap_or_default())?;
    requests::add(d, &c, P, &object(ASK)?, links.get(1..).unwrap_or_default())?;
    assert!(w.rows("doc_links")?.is_empty());
    Ok(())
}

// ------------------------------------------------------------ what can't be read

#[test]
fn what_says_it_was_left_out_is_never_saved_as_removed() -> Made<()> {
    let w = world("own-left-out")?;
    let (d, c) = (&w.desk, w.call(2)?);
    sent(&w, 4)?;
    let first = journal::add(d, &c, P, &with_photos(ACHE, &[(1, "Arm"), (2, "")])?)?.value;
    let other = journal::add(d, &c, P, &with_photos(ACHE, &[(3, "Leg")])?)?.value;
    let listed = |id: i64| -> Made<usize> {
        let listed = journal::entries(d, &w.call(2)?, P, Some(&[id]))?;
        Ok(match listed.first().map(|entry| field(entry, "photos")) {
            Some(Value::Array(photos)) => photos.len(),
            _ => 0,
        })
    };

    // a photo's row isn't there, and another can't be read whole: that it was left out is all that can be said. It is
    // missing from the page, and what the page saves says nothing of it
    let key = vec![("id".to_owned(), store::raw::Cell::Int(2))];
    let table = "journal_photos".to_owned();
    store::raw::change(d.store(), &[store::raw::Change::Delete { table, key }])?;
    w.damage("journal_photos", "bytes", 4)?;
    assert_eq!(listed(first)?, 1);
    let (shown, before) = (version(&w, first)?, w.all()?);
    for photos in [&[(1, "Arm")][..], &[], &[(1, "Arm"), (2, "")]] {
        let fields = with_photos(ACHE, photos)?;
        let changed = journal::change(d, &c, P, first, &fields, Some(&shown));
        assert!(unread(changed));
    }
    let mood = object(r#"{"kind": "mood", "t": "2026-11-12", "mood": 4}"#)?;
    assert!(unread(journal::change(d, &c, P, first, &mood, None)));
    assert!(unread(journal::remove(d, &c, P, first, Some(&shown))));
    assert!(w.all()? == before);
    // another entry is changed as ever, and no spot or waiting photo goes while one photo can't be told
    journal::change(d, &c, P, other, &with_photos(ACHE, &[(3, "")])?, None)?;
    assert_eq!(w.rows("journal_spots")?.len(), 2);
    assert_eq!(w.files()?.len(), 4);
    // the one that can't be told is named as no photo of any other entry's
    let taken = with_photos(NOTE, &[(2, "")])?;
    assert!(unread(journal::add(d, &c, P, &taken)));
    assert!(unread(journal::untag(d, &c, P, 2)));

    // a spot whose name can't be read isn't shown: a save doesn't take the photo off it
    let w = world("own-left-out")?;
    let (d, c) = (&w.desk, w.call(2)?);
    sent(&w, 3)?;
    let first = journal::add(d, &c, P, &with_photos(ACHE, &[(1, "Arm")])?)?.value;
    let other = journal::add(d, &c, P, &with_photos(ACHE, &[(2, "Leg")])?)?.value;
    w.damage("journal_spots", "name", 1)?;
    let (shown, before) = (version(&w, first)?, w.all()?);
    let fields = with_photos(ACHE, &[(1, "")])?;
    assert!(unread(journal::change(
        d,
        &c,
        P,
        first,
        &fields,
        Some(&shown)
    )));
    // nor can it be told whether another is called the same
    let new = with_photos(NOTE, &[(3, "Knee")])?;
    assert!(unread(journal::add(d, &c, P, &new)));
    assert!(unread(journal::rename_spot(d, &c, P, 2, "Arm")));
    assert!(unread(journal::rename_spot(d, &c, P, 1, "Arm")));
    assert!(unread(journal::merge_spots(d, &c, P, 2, 1)));
    assert!(w.all()? == before);
    // one that is read is found by its name all the same
    journal::change(d, &c, P, other, &with_photos(ACHE, &[(2, "LEG")])?, None)?;
    assert_eq!(w.stored("journal_spots")?.len(), 2);

    // an entry that can't be read takes itself out alone
    let w = world("own-left-out")?;
    let (d, c) = (&w.desk, w.call(2)?);
    for _ in 0..2 {
        journal::add(d, &c, P, &object(NOTE)?)?;
    }
    w.damage("journal", "body", 1)?;
    let before = w.all()?;
    assert!(unread(journal::change(d, &c, P, 1, &object(NOTE)?, None)));
    assert!(unread(journal::remove(d, &c, P, 1, None)));
    assert!(w.all()? == before);
    journal::change(d, &c, P, 2, &object(NOTE)?, Some(&version(&w, 2)?))?;
    journal::remove(d, &c, P, 2, None)?;
    Ok(())
}

/// A table's damaged first row as it is stored
fn first_stored(w: &World, table: &str) -> Made<String> {
    let first = w.stored(table)?.into_iter().next();
    Ok(first.ok_or("a row")?)
}

#[test]
fn a_row_that_can_t_be_read_is_never_saved_over() -> Made<()> {
    let w = world("own-damaged")?;
    let (d, c) = (&w.desk, w.call(2)?);
    for _ in 0..2 {
        followups::add(d, &c, P, &object(CALL)?, &[])?;
        requests::add(d, &c, P, &object(ASK)?, &[])?;
    }
    let tables = ["followups", "records_requests"];
    for table in tables {
        w.damage(table, "body", 1)?;
    }
    let damaged = || tables.map(|table| first_stored(&w, table).ok());
    let (before, kept) = (w.all()?, damaged());
    assert!(kept.iter().all(Option::is_some));
    let (call, ask) = (object(CALL)?, object(ASK)?);
    // with the very version the page showed, too
    let was = w.version("followups", 1)?;
    assert!(was.is_some());
    let changed = followups::change(d, &c, P, 1, &call, was.as_deref());
    assert!(unread(changed));
    assert!(unread(followups::mark(d, &c, P, 1, true)));
    assert!(unread(followups::remove(d, &c, P, 1)));
    let was = w.version("records_requests", 1)?;
    assert!(unread(requests::change(d, &c, P, 1, &ask, was.as_deref())));
    assert!(unread(requests::link(d, &c, P, 1, None)));
    assert!(unread(requests::remove(d, &c, P, 1)));
    assert!(w.all()? == before);

    // the others are changed and removed as ever
    let was = w.version("followups", 2)?;
    followups::change(d, &c, P, 2, &call, was.as_deref())?;
    followups::remove(d, &c, P, 2)?;
    let was = w.version("records_requests", 2)?;
    requests::change(d, &c, P, 2, &ask, was.as_deref())?;
    requests::remove(d, &c, P, 2)?;
    assert!(damaged() == kept);
    Ok(())
}

#[test]
fn a_relative_that_can_t_be_read_is_never_saved_over() -> Made<()> {
    let w = world("own-damaged-relative")?;
    let (d, c, mother) = (&w.desk, w.call(2)?, object(MOTHER)?);
    for _ in 0..2 {
        family::add(d, &c, P, &mother, None)?;
    }
    w.damage("family_entries", "body", 1)?;
    let (before, kept) = (w.all()?, first_stored(&w, "family_entries")?);
    let was = w.version("family_entries", 1)?;
    assert!(was.is_some());
    assert!(unread(family::change(d, &c, P, 1, &mother, was.as_deref())));
    assert!(unread(family::remove(d, &c, P, 1)));
    // it may be the entry of that key, or the hiding of it
    let key = Some("own:00000000000000aa");
    assert!(unread(family::add(d, &c, P, &mother, key)));
    assert!(w.all()? == before);

    let was = w.version("family_entries", 2)?;
    family::change(d, &c, P, 2, &mother, was.as_deref())?;
    family::remove(d, &c, P, 2)?;
    family::add(d, &c, P, &mother, None)?;
    assert!(first_stored(&w, "family_entries")? == kept);
    Ok(())
}

#[test]
fn a_relative_that_can_t_be_read_doesn_t_hide_one_that_can() -> Made<()> {
    let w = imported("own-found")?;
    let (d, c, mother) = (&w.desk, w.call(2)?, object(MOTHER)?);
    let own = family::add(d, &c, P, &mother, None)?.value;
    let hidden = family::hide(d, &c, P, "made:father", true)?.value;
    w.damage("family_entries", "body", own.id)?;
    let kept = first_stored(&w, "family_entries")?;
    assert_eq!(family::hide(d, &c, P, "made:father", true)?.value, hidden);
    assert_eq!(family::hide(d, &c, P, "made:father", false)?.value, None);
    assert_eq!(w.stored("family_entries")?.len(), 1);
    // with the hiding gone, the one that can't be read may be it
    assert!(unread(family::hide(d, &c, P, "made:father", false)));
    assert!(unread(family::hide(d, &c, P, "made:father", true)));
    assert!(first_stored(&w, "family_entries")? == kept);

    // and one that is found by its key is said to be here
    let w = world("own-found-back")?;
    let (d, c) = (&w.desk, w.call(2)?);
    family::add(d, &c, P, &mother, None)?;
    let own = family::add(d, &c, P, &mother, None)?.value;
    w.damage("family_entries", "body", 1)?;
    let (_, words) = refusal(family::add(d, &c, P, &mother, Some(&own.key)))?;
    assert_eq!(words, "That entry is here already.");
    Ok(())
}

#[test]
fn a_version_that_can_t_be_told_matches_none() -> Made<()> {
    let w = world("own-untold")?;
    let (d, c) = (&w.desk, w.call(2)?);
    family::add(d, &c, P, &object(MOTHER)?, None)?;
    followups::add(d, &c, P, &object(CALL)?, &[])?;
    requests::add(d, &c, P, &object(ASK)?, &[])?;
    for was in [None, Some("")] {
        let (kind, _) = refusal(followups::change(d, &c, P, 1, &object(CALL)?, was))?;
        assert_eq!(kind, Kind::Stale);
        let (kind, _) = refusal(requests::change(d, &c, P, 1, &object(ASK)?, was))?;
        assert_eq!(kind, Kind::Stale);
        let (kind, _) = refusal(family::change(d, &c, P, 1, &object(MOTHER)?, was))?;
        assert_eq!(kind, Kind::Stale);
    }
    Ok(())
}

#[test]
fn an_entry_of_one_s_own_is_no_hiding() -> Made<()> {
    let w = imported("own-no-hiding")?;
    let (d, c) = (&w.desk, w.call(2)?);
    // one under a key of the records', which the app gives none
    let odd = r#"{"family_entries": [{"id": 1, "profile_id": 1, "body": {"key": "made:father", "own": true,
        "relation": "Father", "conditions": []}, "created_by": 2, "created_name": "editor", "created": 1794700000}]}"#;
    w.put(&parsed(odd)?)?;
    let before = w.rows("family_entries")?;
    assert_eq!(family::hide(d, &c, P, "made:father", false)?.value, None);
    assert!(w.rows("family_entries")? == before);
    assert_eq!(family::hide(d, &c, P, "made:father", true)?.value, Some(2));
    assert_eq!(family::hide(d, &c, P, "made:father", false)?.value, None);
    assert!(w.rows("family_entries")? == before);
    Ok(())
}

/// Records with a medication and a relative of theirs, the import's own words damaged where `damaged`
fn imported(test: &str) -> Made<World> {
    let rows = r#"{"imports": [{"id": 1, "profile_id": 1, "at": 1794700000, "origin": "upload", "format": "fhir",
        "meta": {"familyHistory": [{"key": "made:father", "relation": "Father", "conditions": []}]}}],
        "events": [{"id": 1, "profile_id": 1, "import_id": 1, "body": {"t": "2026-09-01", "k": "med", "title": "Examplol"},
        "detail": null, "cost": null, "cost_seq": null, "key_hash": ""},
        {"id": 2, "profile_id": 1, "import_id": 1, "body": {"t": "2026-09-01", "k": "med", "title": "Fictivam"},
        "detail": null, "cost": null, "cost_seq": null, "key_hash": ""}]}"#;
    World::new(test, Edition::Server, &parsed(rows)?)
}

#[test]
fn a_medication_isn_t_said_to_be_missing_where_one_can_t_be_read() -> Made<()> {
    let linked = |med: &str| -> Made<Object> {
        let mut fields = object(ACHE)?;
        fields.insert("med", text(med));
        Ok(fields)
    };
    let w = imported("own-doubt")?;
    let (d, c) = (&w.desk, w.call(2)?);
    let entry = journal::add(d, &c, P, &linked("Fictivam")?)?.value;
    assert_eq!(journal::medications(d, &c, P)?, ["Examplol", "Fictivam"]);
    assert!(refusal(journal::add(d, &c, P, &linked("Homemade")?)).is_ok());
    w.damage("events", "body", 2)?;
    // it may be the one that can't be read
    assert!(unread(journal::add(d, &c, P, &linked("Fictivam")?)));
    journal::add(d, &c, P, &linked("Examplol")?)?;
    // an entry keeps the one it has, listed or not
    journal::change(d, &c, P, entry, &linked("Fictivam")?, None)?;
    Ok(())
}

#[test]
fn a_relative_isn_t_said_to_be_missing_where_an_import_can_t_be_read() -> Made<()> {
    let w = imported("own-doubt-relative")?;
    let (d, c) = (&w.desk, w.call(2)?);
    assert!(refusal(family::hide(d, &c, P, "made:aunt", true)).is_ok());
    family::hide(d, &c, P, "made:father", true)?;
    w.damage("imports", "meta", 1)?;
    assert!(unread(family::hide(d, &c, P, "made:father", false)));
    // one's own is no entry of the records', whatever can be read of them
    let own = family::hide(d, &c, P, "own:00000000000000aa", true);
    assert_eq!(refusal(own)?.0, Kind::Gone);
    Ok(())
}

// ------------------------------------------------------------ who may, and what is said of it

type Act = fn(&Desk, &Call<'_>) -> Result<(), ActionError>;

fn sent_as(json: &str) -> Object {
    object(json).unwrap_or_default()
}

/// Every act, on the profile of [`ready`]
const ACTS: &[(&str, Act)] = &[
    ("entry", |d, c| {
        journal::add(d, c, P, &sent_as(NOTE)).map(drop)
    }),
    ("entry.change", |d, c| {
        journal::change(d, c, P, 1, &sent_as(ACHE), None).map(drop)
    }),
    ("entry.remove", |d, c| {
        journal::remove(d, c, P, 1, None).map(drop)
    }),
    ("group", |d, c| {
        let group =
            r#"{"group": "Made day", "t": "2026-11-10", "items": [{"title": "Made-up ache"}]}"#;
        journal::add_group(d, c, P, &sent_as(group)).map(drop)
    }),
    ("photo", |d, c| {
        journal::add_photo(d, c, P, None, &mut &*jpeg()).map(drop)
    }),
    ("spot.rename", |d, c| {
        journal::rename_spot(d, c, P, 1, "Knee").map(drop)
    }),
    ("spot.merge", |d, c| {
        journal::merge_spots(d, c, P, 1, 2).map(drop)
    }),
    ("spot.untag", |d, c| journal::untag(d, c, P, 1).map(drop)),
    ("relative", |d, c| {
        family::add(d, c, P, &sent_as(MOTHER), None).map(drop)
    }),
    ("relative.change", |d, c| {
        let was = d
            .store()
            .read(|r| store::rows::versions::of_row(r, P, "family_entries", 1))?;
        let was = was.of("family_entries", 1);
        family::change(d, c, P, 1, &sent_as(MOTHER), was).map(drop)
    }),
    ("relative.remove", |d, c| {
        family::remove(d, c, P, 1).map(drop)
    }),
    ("hide", |d, c| {
        family::hide(d, c, P, "made:father", true).map(drop)
    }),
    ("followup", |d, c| {
        followups::add(d, c, P, &sent_as(CALL), &[]).map(drop)
    }),
    ("followup.change", |d, c| {
        let was = d
            .store()
            .read(|r| store::rows::versions::of_row(r, P, "followups", 1))?;
        let was = was.of("followups", 1);
        followups::change(d, c, P, 1, &sent_as(CALL), was).map(drop)
    }),
    ("followup.mark", |d, c| {
        followups::mark(d, c, P, 1, true).map(drop)
    }),
    ("followup.remove", |d, c| {
        followups::remove(d, c, P, 1).map(drop)
    }),
    ("request", |d, c| {
        requests::add(d, c, P, &sent_as(ASK), &[]).map(drop)
    }),
    ("request.change", |d, c| {
        let was = d
            .store()
            .read(|r| store::rows::versions::of_row(r, P, "records_requests", 1))?;
        let was = was.of("records_requests", 1);
        requests::change(d, c, P, 1, &sent_as(ASK), was).map(drop)
    }),
    ("request.link", |d, c| {
        requests::link(d, c, P, 1, Some(1)).map(drop)
    }),
    ("request.remove", |d, c| {
        requests::remove(d, c, P, 1).map(drop)
    }),
];

/// A profile with one of everything
fn ready(test: &str) -> Made<World> {
    let w = imported(test)?;
    let (d, c) = (&w.desk, w.call(1)?);
    sent(&w, 2)?;
    let entry = with_photos(ACHE, &[(1, "Left arm"), (2, "Right arm")])?;
    // by the one who sent its photos
    journal::add(d, &w.call(2)?, P, &entry)?;
    family::add(d, &c, P, &object(MOTHER)?, None)?;
    followups::add(d, &c, P, &object(CALL)?, &[])?;
    requests::add(d, &c, P, &object(ASK)?, &[])?;
    Ok(w)
}

#[test]
fn whether_they_may_is_asked_where_it_is_written() -> Made<()> {
    use std::cell::Cell;
    for &(name, act) in ACTS {
        let w = ready("own-may")?;
        let (asked, allowed, under) = (Cell::new(0), Cell::new(i32::MAX), Cell::new(false));
        let still = |_: &Read<'_>| {
            asked.set(asked.get() + 1);
            // a write from inside one is refused at once
            let busy = w.desk.store();
            let busy = busy.write(|_| Ok(()), |_| Ok::<_, ActionError>(()));
            let inside = matches!(
                busy,
                Err(ActionError::Store(store::error::StoreError::Busy))
            );
            under.set(inside);
            match asked.get() > allowed.get() {
                true => Err(Denied::SignedOut.into()),
                false => Ok(()),
            }
        };
        let c = Call {
            still: &still,
            ..w.call(2)?
        };
        // whoever's access ends before the last time it is asked changes nothing
        let before = w.all()?;
        allowed.set(0);
        while !matches!(act(&w.desk, &c), Ok(())) {
            assert!(w.all()? == before, "{name}: {}", allowed.get());
            assert!(allowed.get() < 8, "{name}");
            asked.set(0);
            allowed.set(allowed.get() + 1);
            w.desk.forget_all();
        }
        assert!(under.get(), "{name}: asked last before the write lock");

        // a viewer is told so, and who is no member has no such profile
        let w = ready("own-may")?;
        let before = w.all()?;
        let nobody = act(&w.desk, &w.call(5)?);
        assert!(
            matches!(nobody, Err(ActionError::Denied(Denied::NoProfile))),
            "{name}"
        );
        let viewer = w.desk.store().write(
            |_| Ok(()),
            |w| {
                let role = store::rows::people::memberships::Change::Role(Role::Viewer);
                store::rows::people::memberships::update(w, P, 3, &[role])
            },
        );
        assert!(viewer.map_err(|e: store::error::StoreError| e)?.changed);
        let lacks = w.all()?;
        let refused = act(&w.desk, &w.call(3)?);
        let needs = Denied::NeedsRole(Role::Editor);
        assert!(
            matches!(refused, Err(ActionError::Denied(said)) if said == needs),
            "{name}"
        );
        assert!(w.all()? == lacks && lacks != before, "{name}");
    }
    Ok(())
}

#[test]
fn what_is_logged_says_nothing_of_what_was_written() -> Made<()> {
    for &(name, act) in ACTS {
        let w = ready("own-logged")?;
        let before = w.rows("activity")?.len();
        act(&w.desk, &w.call(2)?).map_err(|e| format!("{name}: {e:?}"))?;
        let lines = w.rows("activity")?;
        // a photo sent for an entry isn't one yet
        assert_eq!(lines.len() - before, usize::from(name != "photo"), "{name}");
        let said = format!(
            "{:?}",
            lines.last().map(|line| field(line, "detail").clone())
        );
        for word in [
            "Made", "ache", "Ask", "Mother", "Ann", "Father", "father", "arm", "Knee", "own:",
            "2026",
        ] {
            assert!(!said.contains(word), "{name}: {said}");
        }
    }
    Ok(())
}

#[test]
fn what_is_kept_is_made_again_after_each() -> Made<()> {
    for &(name, act) in ACTS {
        let w = ready("own-kept")?;
        let c = w.call(2)?;
        let page = || -> Made<Vec<u8>> {
            let records = w.desk.records(&c, P)?.ok_or("records")?;
            Ok(records.page().to_vec())
        };
        page()?;
        act(&w.desk, &c).map_err(|e| format!("{name}: {e:?}"))?;
        let kept = page()?;
        w.desk.forget_all();
        assert!(page()? == kept, "{name}");
    }
    Ok(())
}

#[test]
fn what_holds_what_was_written_prints_its_name_alone() -> Made<()> {
    let w = ready("own-debug")?;
    let (d, c) = (&w.desk, w.call(2)?);
    let gone = followups::remove(d, &c, P, 1)?.value;
    assert_eq!(format!("{gone:?}"), "Removed");
    let gone = requests::remove(d, &c, P, 1)?.value;
    assert_eq!(format!("{gone:?}"), "Removed");
    let own = family::add(d, &c, P, &object(MOTHER)?, None)?.value;
    assert_eq!(format!("{own:?}"), "Own");
    let gone = family::remove(d, &c, P, 1)?.value;
    assert_eq!(format!("{gone:?}"), "Gone");
    let sent = send(&w, &jpeg())?.value;
    assert_eq!(format!("{sent:?}"), "Photo");
    let shown = journal::photo(d, &c, P, 1)?;
    assert_eq!(format!("{shown:?}"), "Shown");
    Ok(())
}

// ------------------------------------------------------------ on a phone

/// A phone's database may say of a saved photo that it waits: nothing is cleared away by what it says
#[test]
fn a_phone_clears_nothing_away() -> Made<()> {
    for (edition, photos, spots) in [(Edition::Server, 2, 1), (Edition::Phone, 3, 2)] {
        let mut w = World::new("own-clears", edition, &nothing())?;
        sent(&w, 1)?;
        w.at += 86_401;
        sent(&w, 2)?;
        let (d, c) = (&w.desk, w.call(2)?);
        let both = with_photos(NOTE, &[(2, "Arm"), (3, "Leg")])?;
        let id = journal::add(d, &c, P, &both)?.value;
        let one = with_photos(NOTE, &[(2, "Arm"), (3, "Arm")])?;
        journal::change(d, &c, P, id, &one, None)?;
        assert_eq!(w.rows("journal_photos")?.len(), photos);
        assert_eq!(w.files()?.len(), photos);
        assert_eq!(w.rows("journal_spots")?.len(), spots);
        // what the person takes away goes there too
        journal::remove(d, &c, P, id, None)?;
        assert_eq!(w.rows("journal_photos")?.len(), photos - 2);
        assert_eq!(w.files()?.len(), photos - 2);
    }
    Ok(())
}
