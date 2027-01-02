//! Text recognition: a picture measured and its pages, and what Tesseract answers. The table is what 0.4.2's own functions
//! say (tools/pycompat_tables/ocr_pages.py). Made-up data only.

use std::time::{Duration, Instant};

use pycompat::json::{self, Value};
use server::ocr::picture::{
    Count, Has, MAX_PAGES, MAX_WORDS, NotRead, Nothing, Page, Pages, Picture, WORD_CHARS, Words,
    dimensions,
};
use server::ocr::program::{Ticks, Turn};

const PAGES: &str = include_str!("data/ocr_pages.tsv");

/// The lines of one kind in a table: what is given and what is said of it
fn rows(table: &'static str, kind: &str) -> Vec<(&'static str, &'static str)> {
    table
        .lines()
        .filter_map(|line| line.split_once('\t'))
        .filter(|(name, _)| *name == kind)
        .filter_map(|(_, rest)| rest.split_once('\t'))
        .collect()
}

/// The bytes of a cell that has them in hex
fn bytes(cell: &str) -> Vec<u8> {
    let (pairs, _) = cell.trim_matches('"').as_bytes().as_chunks::<2>();
    pairs
        .iter()
        .filter_map(|pair| std::str::from_utf8(pair).ok())
        .filter_map(|pair| u8::from_str_radix(pair, 16).ok())
        .collect()
}

/// A text as JSON, as Python writes it
fn quoted(text: &str) -> String {
    let style = json::Style {
        ascii: true,
        sort_keys: false,
        compact: false,
    };
    json::write(&Value::Str(text.to_owned()), style)
}

fn list(items: impl IntoIterator<Item = String>) -> String {
    format!("[{}]", items.into_iter().collect::<Vec<_>>().join(", "))
}

/// The time as it goes by
fn clock() -> Ticks {
    std::sync::Arc::new(Instant::now)
}

/// A turn of a minute that nobody gives up
fn minute(ticks: &Ticks) -> Turn<'_> {
    Turn {
        until: ticks() + Duration::from_secs(60),
        ticks,
        stop: &|| false,
    }
}

// ------------------------------------------------------------------ pictures and their pages

fn refused(why: NotRead) -> &'static str {
    match why {
        NotRead::Unreadable => "\"unreadable\"",
        NotRead::TooBig => "\"too_big\"",
    }
}

/// What the table says of a picture
fn about(data: &[u8]) -> String {
    let sizes = dimensions(data).map_or("null".to_owned(), |sizes| {
        list(sizes.iter().map(|(w, h)| format!("[{w}, {h}]")))
    });
    let one = match Page::one(data, None) {
        Ok(page) => {
            assert_eq!(page.image(), data);
            assert_eq!(dimensions(data), Some(vec![page.size()]));
            "\"read\""
        }
        Err(why) => refused(why),
    };
    let document = Picture::of(data).map_or_else(
        |why| refused(why).to_owned(),
        |mut picture| {
            let ticks = clock();
            let mut asked = Vec::new();
            while let Some(has) = picture.next(&minute(&ticks)) {
                let Has::Picture(page) = has else { break };
                assert_eq!(page.image(), data);
                let number = page.number().map(|n| n.to_string());
                asked.push(number.unwrap_or("null".to_owned()));
            }
            let (count, capped) = match picture.count() {
                // 0.4.2 counts a picture of one page as none
                Count::Of(1) => ("null".to_owned(), "null"),
                Count::Of(n) => (n.to_string(), "null"),
                Count::MoreThan(_) => ("null".to_owned(), "\"pages\""),
            };
            list([count, capped.to_owned(), list(asked)])
        },
    );
    format!("{{\"sizes\": {sizes}, \"one\": {one}, \"document\": {document}}}")
}

#[test]
fn dimensions_and_pages_are_0_4_2_s() {
    let rows = rows(PAGES, "picture");
    assert!(rows.len() > 100, "{}", rows.len());
    for (given, said) in rows {
        assert_eq!(about(&bytes(given)), said, "{given}");
    }
}

/// A picture too long for the table: a GIF of so many frames of one pixel
fn frames(count: usize) -> Vec<u8> {
    let mut gif = b"GIF89a\x01\0\x01\0\0\0\0".to_vec();
    let frame = b"\x2c\0\0\0\0\x01\0\x01\0\0\x02\0";
    gif.extend(frame.iter().copied().cycle().take(frame.len() * count));
    gif.push(b';');
    gif
}

#[test]
fn a_gif_is_walked_for_so_long_and_no_longer() {
    assert_eq!(dimensions(&frames(1_000_000)), Some(vec![(1, 1_000_000)]));
    assert_eq!(dimensions(&frames(1_000_001)), None);
}

#[test]
fn a_picture_cut_anywhere_or_with_any_byte_changed_is_measured_without_an_end_to_it() {
    let mut measured = 0;
    for (given, _) in rows(PAGES, "picture") {
        let whole = bytes(given);
        measured += u32::from(dimensions(&whole).is_some());
        for at in 0..whole.len().min(64) {
            let cut = dimensions(whole.get(..at).unwrap());
            assert!(cut.is_none_or(|sizes| sizes.len() <= 21));
            for byte in [0, 1, 0x7F, 0x80, 0xFF] {
                let mut changed = whole.clone();
                changed[at] = byte;
                let sizes = dimensions(&changed);
                assert!(sizes.is_none_or(|sizes| sizes.len() <= 21));
            }
        }
    }
    assert!(measured > 50, "{measured}");
}

fn tiff_of(pages: u32) -> Vec<u8> {
    let mut out = b"II*\0\x08\0\0\0".to_vec();
    for page in 1..=pages {
        out.extend(b"\x02\0\0\x01\x03\0\x01\0\0\0\x08\x02\0\0\x01\x01\x03\0\x01\0\0\0\x3c\0\0\0");
        let next = if page < pages { 8 + 30 * page } else { 0 };
        out.extend(next.to_le_bytes());
    }
    out
}

#[test]
fn pages_end_with_the_turn() {
    let data = tiff_of(3);
    let mut picture = Picture::of(&data).unwrap();
    let ticks = clock();
    let turn = minute(&ticks);
    assert!(matches!(picture.next(&turn), Some(Has::Picture(page)) if page.size() == (520, 60)));
    let given_up = Turn {
        stop: &|| true,
        ..turn
    };
    assert!(picture.next(&given_up).is_none());
    let late = Turn {
        until: ticks(),
        ..turn
    };
    assert!(picture.next(&late).is_none());
    assert!(picture.next(&turn).is_some());
    assert!(picture.next(&turn).is_some());
    assert!(picture.next(&turn).is_none());
    assert_eq!(picture.count(), Count::Of(3));
}

/// Pages as a reader of PDFs gives them
struct MadeUp(Vec<Option<Vec<u8>>>);

impl Pages for MadeUp {
    fn count(&self) -> Count {
        Count::MoreThan(MAX_PAGES)
    }

    fn next(&mut self, _turn: &Turn<'_>) -> Option<Has<'_>> {
        Some(match self.0.pop()? {
            Some(picture) => Has::picture(picture, Some(200)),
            None => Has::Text("text of its own".to_owned()),
        })
    }
}

#[test]
fn a_page_taken_out_of_a_document_is_measured_by_its_own_header() {
    let large = b"P4\n30000 30000\n".to_vec();
    let pages = [
        None,
        Some(b"P4\n9 2\n".to_vec()),
        Some(large),
        Some(tiff_of(2)),
    ];
    let mut made: Box<dyn Pages> = Box::new(MadeUp(pages.into_iter().rev().collect()));
    let ticks = clock();
    let turn = minute(&ticks);
    assert!(matches!(made.next(&turn), Some(Has::Text(text)) if text == "text of its own"));
    let Some(Has::Picture(page)) = made.next(&turn) else {
        panic!("a picture is read");
    };
    assert_eq!(
        (page.size(), page.dpi(), page.number()),
        ((9, 2), Some(200), None)
    );
    // one too large, and one of two pages
    for _ in 0..2 {
        let has = made.next(&turn);
        assert!(matches!(has, Some(Has::Nothing(Nothing::Unreadable))));
    }
    assert!(made.next(&turn).is_none());
    assert_eq!(Nothing::Unreadable.said(), "unreadable");
    // a resolution of nothing is none
    assert_eq!(Page::one(&b"P4\n9 2\n"[..], Some(0)).unwrap().dpi(), None);
}

// ------------------------------------------------------------------ what Tesseract answers

fn written(words: &Words) -> String {
    list(words.0.iter().map(|w| {
        let places = [w.left, w.top, w.width, w.height, w.conf.into()];
        list(
            [quoted(&w.text)]
                .into_iter()
                .chain(places.map(|n| n.to_string())),
        )
    }))
}

#[test]
fn the_words_of_an_answer_and_their_places_are_0_4_2_s() {
    let rows = rows(PAGES, "words");
    assert!(rows.len() > 100, "{}", rows.len());
    for (given, said) in rows {
        let words = Words::of(&bytes(given)).map(|words| written(&words));
        assert_eq!(words.as_deref(), Some(said), "{given}");
    }
}

#[test]
fn an_answer_of_more_words_than_a_page_has_is_none() {
    let row = "5\t1\t1\t1\t1\t1\t10\t20\t30\t12\t96\ta\n";
    let most = row.repeat(MAX_WORDS);
    assert_eq!(Words::of(most.as_bytes()).unwrap().0.len(), MAX_WORDS);
    // a row that is no word's doesn't count, one that is does
    let more = most.clone() + "5\t1\t1\n";
    assert!(Words::of(more.as_bytes()).is_some());
    assert_eq!(Words::of((most + row).as_bytes()), None);
    assert_eq!((MAX_WORDS, WORD_CHARS, MAX_PAGES), (20_000, 200, 20));
}
