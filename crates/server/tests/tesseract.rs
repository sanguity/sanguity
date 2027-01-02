//! Text recognition: a picture measured and its pages, what Tesseract answers, how it is run and ended. The tables are what 0.4.2's own functions say (tools/pycompat_tables/ocr_*.py). Tesseract is
//! stood in for by tests/fake_tesseract.py and by made-up scripts. Made-up data only.

use std::time::{Duration, Instant};

use pycompat::json::{self, Options, Value};
use server::ocr::picture::{
    Count, Has, MAX_PAGES, MAX_WORDS, NotRead, Nothing, Page, Pages, Picture, WORD_CHARS, Words,
    dimensions,
};
use server::ocr::program::{Ticks, Turn};

type Made<T> = Result<T, Box<dyn std::error::Error>>;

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

fn value(cell: &str) -> Value {
    let options = Options {
        max_depth: 8,
        keep_decimals: false,
    };
    json::read(cell, &options).map_or(Value::Null, |read| read.value)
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

// ------------------------------------------------------------------ Tesseract run

// the 32-bit ARM tests run under an emulator, which starts no program of its own kind
#[cfg(not(target_arch = "arm"))]
mod runs {
    use std::collections::BTreeMap;
    use std::ffi::OsString;
    use std::fs;
    use std::io::{BufRead, BufReader};
    use std::os::unix::fs::symlink;
    use std::panic::{AssertUnwindSafe, catch_unwind};
    use std::path::{Path, PathBuf};
    use std::process::{Command, Output, Stdio};
    use std::sync::Arc;

    use server::ocr::languages::Code;
    use server::ocr::program::{Failed, Limits, Places, Tesseract};

    use super::*;

    const RUNS: &str = include_str!("data/ocr_run.tsv");
    const SANGUITY: &str = env!("CARGO_BIN_EXE_sanguity");
    const ENGLISH: &[Code] = &[Code::ENGLISH];
    /// A picture of nothing, as far as anything here looks
    const PICTURE: &[u8] = b"P4\n8 1\n\xff";

    pub fn repository() -> PathBuf {
        Path::new(env!("CARGO_MANIFEST_DIR")).join("../..")
    }

    /// Made-up bytes of the shape of a language file: 24 parts, two of them there
    pub fn shaped() -> Vec<u8> {
        let starts = [[-1_i64; 22].as_slice(), &[196, 300]].concat();
        let mut out = 24_i32.to_le_bytes().to_vec();
        out.extend(starts.iter().flat_map(|start| start.to_le_bytes()));
        out.extend([0; 200]);
        out
    }

    /// A folder of the test's own, with English's file, and what stands in for Tesseract
    pub struct Stand {
        pub folder: PathBuf,
        pub places: Places,
    }

    impl Stand {
        /// A program of these lines of shell, in which `$0` names it
        pub fn of(test: &str, script: &str) -> Made<Stand> {
            let folder = Path::new(env!("CARGO_TARGET_TMPDIR"))
                .join("tesseract")
                .join(test);
            if folder.exists() {
                fs::remove_dir_all(&folder)?;
            }
            for name in ["tessdata", "tmp"] {
                fs::create_dir_all(folder.join(name))?;
            }
            fs::write(folder.join("tessdata/eng.traineddata"), shaped())?;
            let program = folder.join("tesseract");
            // written by another process: one a test beside this one starts meanwhile would hold it open to write, and
            // what is open to write can't be run
            let wrote = Command::new("/bin/sh")
                .args([
                    "-c",
                    "printf '#!/bin/sh\\n%s\\n' \"$1\" > \"$2\" && chmod 755 \"$2\"",
                    "sh",
                ])
                .arg(script)
                .arg(&program)
                .status()?;
            if !wrote.success() {
                return Err("the program wasn't written".into());
            }
            let places = Places {
                program: program.into(),
                path: std::env::var_os("PATH"),
                english: folder.join("tessdata"),
                added: folder.join("languages"),
                temporary: folder.join("tmp"),
                own: SANGUITY.into(),
            };
            Ok(Stand { folder, places })
        }

        /// tests/fake_tesseract.py, told `control`
        pub fn fake(test: &str, control: &str) -> Made<Stand> {
            let fake = repository().join("tests/fake_tesseract.py");
            let script = format!("exec python3 -I '{}' \"$0.json\" \"$@\"", fake.display());
            let made = Stand::of(test, &script)?;
            fs::write(made.folder.join("tesseract.json"), control)?;
            Ok(made)
        }

        pub fn found(&self, limits: Limits) -> Made<Tesseract> {
            Ok(Tesseract::found(self.places.clone(), limits).ok_or("it is there")?)
        }

        pub fn text(&self, limits: Limits) -> Made<Result<String, Failed>> {
            let ticks = clock();
            let page = Page::one(PICTURE, None).map_err(|_| "a picture")?;
            Ok(self.found(limits)?.text(&page, ENGLISH, &minute(&ticks)))
        }

        fn layout(&self) -> Made<Result<Words, Failed>> {
            let ticks = clock();
            let page = Page::one(PICTURE, None).map_err(|_| "a picture")?;
            let tesseract = self.found(Limits::default())?;
            Ok(tesseract.layout(&page, ENGLISH, &minute(&ticks)))
        }

        /// What the program wrote beside itself
        pub fn beside(&self, ending: &str) -> String {
            fs::read_to_string(self.folder.join(format!("tesseract.{ending}"))).unwrap_or_default()
        }

        /// The number of a process the program wrote down, once it has
        fn process(&self, ending: &str) -> Option<u32> {
            self.beside(ending).strip_suffix('\n')?.parse().ok()
        }

        /// What a run left of its own
        pub fn left(&self) -> Vec<OsString> {
            let listed = fs::read_dir(self.folder.join("tmp"));
            listed.map_or(vec!["no folder".into()], |listed| {
                listed.flatten().map(|entry| entry.file_name()).collect()
            })
        }

        /// The time as it goes by, until the program has started what it starts: then it is later by `more`
        fn later(&self, more: Duration) -> Ticks {
            let written = self.folder.join("tesseract.up");
            Arc::new(move || {
                let now = Instant::now();
                if written.exists() { now + more } else { now }
            })
        }
    }

    fn gone(process: u32) -> bool {
        let stat = fs::read_to_string(format!("/proc/{process}/stat")).unwrap_or_default();
        stat.rsplit_once(") ")
            .is_none_or(|(_, rest)| rest.starts_with(['Z', 'X']))
    }

    /// Whether the program and what it started are gone, soon
    fn all_gone(made: &Stand) -> bool {
        soon(|| {
            ["own", "child"]
                .iter()
                .all(|who| made.process(who).is_some_and(gone))
        })
    }

    /// Whether it comes true within ten seconds
    fn soon(is: impl Fn() -> bool) -> bool {
        let until = Instant::now() + Duration::from_secs(10);
        while !is() && Instant::now() < until {
            std::thread::sleep(Duration::from_millis(10));
        }
        is()
    }

    /// Starts a process that outlasts any test, and writes both their numbers down
    const STARTS: &str = "sleep 300 & echo $! > \"$0.child\"; echo $$ > \"$0.own\"; : > \"$0.up\"";

    fn texts(value: Option<&Value>) -> Vec<String> {
        let Some(Value::Array(held)) = value else {
            return Vec::new();
        };
        held.iter().map(json::py_str).collect()
    }

    fn number(value: Option<&Value>) -> Option<u32> {
        json::py_str(value?).parse().ok()
    }

    #[test]
    fn the_arguments_and_the_environment_are_0_4_2_s() {
        let writes =
            "printf '%s\\n' \"$@\" > \"$0.args\"; tr '\\0' '\\n' < /proc/$$/environ > \"$0.env\"
pwd -P > \"$0.in\"; stat -c %a . > \"$0.mode\"; cat > \"$0.image\"
for f in *; do printf '%s %s\\n' \"$f\" \"$(readlink \"$f\")\"; done > \"$0.links\"";
        let mut made = Stand::of("arguments", writes).unwrap();
        let rows = rows(RUNS, "run");
        assert_eq!(rows.len(), 37);
        for (asked, said) in rows {
            let (Value::Object(given), Value::Object(said)) = (value(asked), value(said)) else {
                panic!("{asked}");
            };
            made.places.path = match given.get("path") {
                Some(Value::Str(path)) => Some(path.into()),
                _ => None,
            };
            // the page a number names is of a picture of several
            let data = tiff_of(9);
            let mut picture = Picture::of(&data).unwrap();
            let ticks = clock();
            let turn = minute(&ticks);
            let page = match number(given.get("page")) {
                Some(n) => {
                    for _ in 0..n {
                        assert!(picture.next(&turn).is_some());
                    }
                    let Some(Has::Picture(page)) = picture.next(&turn) else {
                        panic!("page {n}");
                    };
                    page
                }
                None => Page::one(PICTURE, number(given.get("dpi"))).unwrap(),
            };
            if page.number().is_some() && number(given.get("dpi")).is_some_and(|dpi| dpi > 0) {
                // no page of a picture of several has a resolution of its own
                continue;
            }
            let codes: Vec<Code> = texts(given.get("codes"))
                .iter()
                .map(|code| Code::parse(code).unwrap())
                .collect();
            let tesseract = made.found(Limits::default()).unwrap();
            if given.get("tsv") == Some(&Value::Bool(true)) {
                assert_eq!(tesseract.layout(&page, &codes, &turn), Ok(Words::default()));
            } else {
                assert_eq!(tesseract.text(&page, &codes, &turn), Ok(String::new()));
            }

            let ran_in = made.beside("in");
            let folder = ran_in.strip_suffix('\n').unwrap();
            let name = Path::new(folder).file_name().unwrap().to_str().unwrap();
            assert!(name.starts_with("sanguity-ocr-"), "{name}");
            assert_eq!(made.beside("mode"), "700\n");
            let args = made.beside("args").replace(folder, "FOLDER");
            let args: Vec<&str> = ["TESSERACT"].into_iter().chain(args.lines()).collect();
            assert_eq!(args, texts(said.get("args")), "{asked}");
            let env = made.beside("env");
            let env: BTreeMap<&str, &str> = env.lines().filter_map(|l| l.split_once('=')).collect();
            let Some(Value::Object(of)) = said.get("env") else {
                panic!("{asked}");
            };
            let of: BTreeMap<&str, String> = of
                .iter()
                .map(|(name, value)| (name.as_str(), json::py_str(value)))
                .collect();
            let env: BTreeMap<&str, String> =
                env.into_iter().map(|(n, v)| (n, v.to_owned())).collect();
            assert_eq!(env, of, "{asked}");

            let image = fs::read(made.folder.join("tesseract.image")).unwrap();
            assert_eq!(image, page.image());
            let mut links: Vec<String> = codes
                .iter()
                .map(|code| {
                    let of = if *code == Code::ENGLISH {
                        "tessdata"
                    } else {
                        "languages"
                    };
                    let file = made.folder.join(of).join(code.file());
                    format!("{} {}", code.file(), file.display())
                })
                .collect();
            links.sort();
            assert_eq!(made.beside("links").lines().collect::<Vec<_>>(), links);
            assert!(made.left().is_empty());
        }
    }

    #[test]
    fn a_large_picture_goes_in_whole_and_may_be_left_unread() {
        let mut large = b"P4\n8 3000000\n".to_vec();
        large.extend((0..3_000_000_u32).map(|n| (n % 251) as u8));
        let page = Page::one(&large[..], None).unwrap();
        let ticks = clock();
        let made = Stand::of("large", "cat > \"$0.image\"; echo read").unwrap();
        let tesseract = made.found(Limits::default()).unwrap();
        let read = tesseract.text(&page, ENGLISH, &minute(&ticks));
        assert_eq!(read.as_deref(), Ok("read\n"));
        assert!(fs::read(made.folder.join("tesseract.image")).unwrap() == large);
        let made = Stand::of("unread", "echo unread").unwrap();
        let tesseract = made.found(Limits::default()).unwrap();
        let read = tesseract.text(&page, ENGLISH, &minute(&ticks));
        assert_eq!(read.as_deref(), Ok("unread\n"));
    }

    #[test]
    fn a_page_is_read_for_its_text_and_for_its_words_and_their_places() {
        let made = Stand::fake("fake", "{\"text\": \"a made-up letter\"}").unwrap();
        assert_eq!(
            made.text(Limits::default()).unwrap().as_deref(),
            Ok("a made-up letter\n")
        );
        let words = made.layout().unwrap().unwrap();
        assert_eq!(
            written(&words),
            "[[\"a\", 10, 10, 50, 20, 96], [\"made-up\", 70, 10, 50, 20, 96], [\"letter\", 130, 10, 50, 20, 96]]"
        );
        // a blank page, a language that isn't there, one that can't be used, and no picture at all
        let ticks = clock();
        let turn = minute(&ticks);
        let tesseract = made.found(Limits::default()).unwrap();
        let blank = Page::one(&b"P4\n8 1\n\0"[..], None).unwrap();
        assert_eq!(tesseract.text(&blank, ENGLISH, &turn).as_deref(), Ok(""));
        assert_eq!(
            tesseract.layout(&blank, ENGLISH, &turn),
            Ok(Words::default())
        );
        let codes = [Code::ENGLISH, Code::parse("deu").unwrap()];
        assert_eq!(
            tesseract.text(&blank, &codes, &turn),
            Err(Failed::Unreadable)
        );
        fs::create_dir(made.folder.join("languages")).unwrap();
        let deu = made.folder.join("languages/deu.traineddata");
        fs::write(&deu, [&shaped()[..], b"BROKEN"].concat()).unwrap();
        assert_eq!(
            tesseract.layout(&blank, &codes, &turn),
            Err(Failed::Unreadable)
        );
        fs::write(&deu, shaped()).unwrap();
        assert_eq!(tesseract.text(&blank, &codes, &turn).as_deref(), Ok(""));
        let p1 = Page::one(&b"P1\n8 1\n"[..], None).unwrap();
        assert_eq!(tesseract.text(&p1, ENGLISH, &turn), Err(Failed::Unreadable));
        assert!(made.left().is_empty());
    }

    #[test]
    fn a_run_past_its_time_ends_with_its_children() {
        let waits = format!("{STARTS}; wait");
        let silent = format!("{STARTS}; exec >&-; wait");
        // it ends well itself, and what it started holds its answer open
        let held = format!("{STARTS}; exit 0");
        for (name, script) in [("waits", waits), ("silent", silent), ("held", held)] {
            // its own two minutes, and the time of a caller with less
            for (until, later) in [(600, 120), (100, 100)] {
                let made = Stand::of(&format!("time_{name}_{until}"), &script).unwrap();
                let ticks = made.later(Duration::from_secs(later));
                let page = Page::one(PICTURE, None).unwrap();
                let turn = Turn {
                    until: Instant::now() + Duration::from_secs(until),
                    ..minute(&ticks)
                };
                let tesseract = made.found(Limits::default()).unwrap();
                let began = Instant::now();
                let read = tesseract.text(&page, ENGLISH, &turn);
                assert_eq!(read, Err(Failed::OutOfTime), "{name} {until}");
                // by the time it is given, not by this test's own
                assert!(began.elapsed() < Duration::from_secs(10), "{name} {until}");
                assert!(all_gone(&made), "{name} {until}");
                assert!(made.left().is_empty());
            }
        }
    }

    #[test]
    fn nothing_waits_for_one_that_left_the_group_with_the_picture() {
        let mut large = b"P4\n8 3000000\n".to_vec();
        large.resize(3_000_000, 0);
        let page = Page::one(&large[..], None).unwrap();
        let script = "exec 3<&0; setsid sh -c ': > \"$0.up\"; sleep 6' \"$0\" >/dev/null &
while [ ! -e \"$0.up\" ]; do :; done; echo read";
        let made = Stand::of("left_the_group", script).unwrap();
        let ticks = clock();
        let tesseract = made.found(Limits::default()).unwrap();
        let began = Instant::now();
        let read = tesseract.text(&page, ENGLISH, &minute(&ticks));
        assert_eq!(read.as_deref(), Ok("read\n"));
        assert!(began.elapsed() < Duration::from_secs(4));
    }

    #[test]
    fn a_run_is_given_its_two_minutes() {
        let script = format!("{STARTS}; sleep 0.3; echo in time");
        let made = Stand::of("in_time", &script.replace("300 &", "300 >&- &")).unwrap();
        let ticks = made.later(Duration::from_secs(118));
        let page = Page::one(PICTURE, None).unwrap();
        let turn = Turn {
            until: Instant::now() + Duration::from_secs(600),
            ..minute(&ticks)
        };
        let tesseract = made.found(Limits::default()).unwrap();
        let read = tesseract.text(&page, ENGLISH, &turn);
        assert_eq!(read.as_deref(), Ok("in time\n"));
        // what it started and left goes too
        assert!(all_gone(&made));
    }

    #[test]
    fn a_run_is_not_begun_with_less_than_a_second_left() {
        let made = Stand::of("no_time", ": > \"$0.up\"; echo read").unwrap();
        let now = Instant::now();
        let ticks: Ticks = Arc::new(move || now);
        let page = Page::one(PICTURE, None).unwrap();
        let tesseract = made.found(Limits::default()).unwrap();
        for (left, read) in [
            (0, Err(Failed::OutOfTime)),
            (999, Err(Failed::OutOfTime)),
            (1000, Ok("read\n".to_owned())),
        ] {
            assert!(!made.folder.join("tesseract.up").exists(), "{left}");
            let turn = Turn {
                until: now + Duration::from_millis(left),
                ..minute(&ticks)
            };
            assert_eq!(tesseract.text(&page, ENGLISH, &turn), read, "{left}");
        }
    }

    #[test]
    fn a_run_ends_with_its_children_when_the_caller_gives_up() {
        let page = Page::one(PICTURE, None).unwrap();
        for name in ["stops", "panics"] {
            let made = Stand::of(name, &format!("{STARTS}; wait")).unwrap();
            let ticks = clock();
            let up = || made.folder.join("tesseract.up").exists();
            let stop = || {
                assert!(name != "panics" || !up(), "made up");
                up()
            };
            let turn = Turn {
                stop: &stop,
                ..minute(&ticks)
            };
            let tesseract = made.found(Limits::default()).unwrap();
            let read = catch_unwind(AssertUnwindSafe(|| tesseract.text(&page, ENGLISH, &turn)));
            match name {
                "stops" => assert_eq!(read.unwrap(), Err(Failed::Stopped)),
                _ => assert!(read.is_err()),
            }
            assert!(all_gone(&made), "{name}");
            assert!(made.left().is_empty(), "{name}");
        }
        // for one that has given up already nothing is made or started
        let mut made = Stand::of("given_up", ": > \"$0.up\"").unwrap();
        made.places.temporary = made.folder.join("nothing");
        let ticks = clock();
        let turn = Turn {
            stop: &|| true,
            ..minute(&ticks)
        };
        let tesseract = made.found(Limits::default()).unwrap();
        assert_eq!(tesseract.text(&page, ENGLISH, &turn), Err(Failed::Stopped));
        assert!(!made.folder.join("tesseract.up").exists());
    }

    #[test]
    fn a_run_past_its_memory_ends() {
        let takes = "exec python3 -I -c 'x = bytearray(400 << 20); print(\"held\")'";
        let made = Stand::of("memory", takes).unwrap();
        let limits = Limits::default();
        assert_eq!(made.text(limits).unwrap().as_deref(), Ok("held\n"));
        let less = Limits {
            memory: 300 << 20,
            ..limits
        };
        assert_eq!(made.text(less).unwrap(), Err(Failed::Unreadable));
        assert!(made.left().is_empty());
    }

    #[test]
    fn a_run_past_its_processor_time_ends() {
        let made = Stand::of("processor", "while :; do :; done").unwrap();
        let limits = Limits {
            processor: 1,
            ..Limits::default()
        };
        assert_eq!(made.text(limits).unwrap(), Err(Failed::OutOfTime));
    }

    #[test]
    fn an_answer_of_8_mb_is_taken_and_one_of_a_byte_more_is_not() {
        for (name, script, words) in [
            ("most", "head -c 8388608 /dev/zero", Ok(Words::default())),
            ("past", "head -c 8388609 /dev/zero", Err(Failed::TooMuch)),
            ("endless", "exec cat /dev/zero", Err(Failed::TooMuch)),
        ] {
            let made = Stand::of(&format!("answer_{name}"), script).unwrap();
            assert_eq!(made.layout().unwrap(), words, "{name}");
            // a text is cut in any case
            let text = made.text(Limits::default()).unwrap().unwrap();
            assert!(text == "\0".repeat(800_000), "{name}: {}", text.len());
            assert!(made.left().is_empty());
        }
        // it is cut inside a letter, and what isn't UTF-8 is marked
        let made = Stand::of(
            "answer_cut",
            "head -c 799998 /dev/zero; printf '\\377\\303\\251'",
        )
        .unwrap();
        let text = made.text(Limits::default()).unwrap().unwrap();
        assert!(text.ends_with("\0\u{fffd}\u{fffd}"));
        assert_eq!(text.chars().count(), 800_000);
    }

    #[test]
    fn a_program_that_fails_reads_nothing() {
        for (name, script) in [
            ("failed", "echo a part; exit 1"),
            ("killed", "echo a part; kill -9 $$"),
        ] {
            let made = Stand::of(name, script).unwrap();
            assert_eq!(
                made.text(Limits::default()).unwrap(),
                Err(Failed::Unreadable),
                "{name}"
            );
            assert_eq!(made.layout().unwrap(), Err(Failed::Unreadable), "{name}");
        }
        let mut made = Stand::of("no_start", "echo read").unwrap();
        made.places.own = made.folder.join("nothing");
        assert_eq!(
            made.text(Limits::default()).unwrap(),
            Err(Failed::Unreadable)
        );
        made.places.own = SANGUITY.into();
        made.places.temporary = made.folder.join("nothing");
        assert_eq!(made.text(Limits::default()).unwrap(), Err(Failed::NoFolder));
    }

    // -------------------------------------------------------------- the word `limit`

    fn limit(arguments: &[&str]) -> Output {
        let run = Command::new(SANGUITY).arg("limit").args(arguments).output();
        run.unwrap_or_else(|_| Output {
            status: Default::default(),
            stdout: Vec::new(),
            stderr: Vec::new(),
        })
    }

    /// The soft and the hard limit of this name, as a process has them
    fn held(limits: &[u8], name: &str) -> String {
        let limits = String::from_utf8_lossy(limits).into_owned();
        let line = limits.lines().find_map(|line| line.strip_prefix(name));
        let words = line
            .unwrap_or_default()
            .split(' ')
            .filter(|w| !w.is_empty());
        words.take(2).collect::<Vec<_>>().join(" ")
    }

    #[test]
    fn the_limits_hold_before_the_first_instruction() {
        // the program is `cat` itself: nothing of it ran before it was limited
        let run = limit(&["1610612736", "120", "/bin/cat", "/proc/self/limits"]);
        assert!(run.status.success());
        assert_eq!(
            held(&run.stdout, "Max address space"),
            "1610612736 1610612736"
        );
        assert_eq!(held(&run.stdout, "Max cpu time"), "120 121");
        assert_eq!(held(&run.stdout, "Max core file size"), "0 0");
        // as a page's run has them
        let made = Stand::of("limits", "exec cat /proc/self/limits").unwrap();
        let text = made.text(Limits::default()).unwrap().unwrap();
        for name in ["Max address space", "Max cpu time", "Max core file size"] {
            assert_eq!(held(text.as_bytes(), name), held(&run.stdout, name));
        }
        // what may be had at all is never raised
        let script = "ulimit -v 1000000; ulimit -t 60; exec \"$0\" limit 1610612736 120 /bin/cat /proc/self/limits";
        let run = Command::new("/bin/sh")
            .args(["-c", script, SANGUITY])
            .output()
            .unwrap();
        assert_eq!(
            held(&run.stdout, "Max address space"),
            "1024000000 1024000000"
        );
        assert_eq!(held(&run.stdout, "Max cpu time"), "60 60");
    }

    #[test]
    fn it_ends_with_the_process_that_started_it() {
        let script = "\"$0\" limit 1610612736 120 /bin/sleep 300 & echo $!; wait";
        let mut parent = Command::new("/bin/sh")
            .args(["-c", script, SANGUITY])
            .stdout(Stdio::piped())
            .spawn()
            .unwrap();
        let mut line = String::new();
        let said = parent.stdout.take().unwrap();
        BufReader::new(said).read_line(&mut line).unwrap();
        let process: u32 = line.strip_suffix('\n').unwrap().parse().unwrap();
        // once it is the program, its limits and this are set
        let is_it = || {
            fs::read(format!("/proc/{process}/cmdline")).is_ok_and(|c| c.starts_with(b"/bin/sleep"))
        };
        assert!(soon(is_it));
        parent.kill().unwrap();
        parent.wait().unwrap();
        assert!(soon(|| gone(process)));
    }

    /// The nineteenth field of a process's line: how low its priority is
    fn priority(stat: &str) -> Option<i32> {
        let (_, rest) = stat.rsplit_once(") ")?;
        rest.split(' ').nth(16)?.parse().ok()
    }

    #[test]
    fn it_runs_at_a_lower_priority() {
        let ours = priority(&fs::read_to_string("/proc/self/stat").unwrap()).unwrap();
        let run = limit(&["1610612736", "120", "/bin/cat", "/proc/self/stat"]);
        let its = priority(&String::from_utf8_lossy(&run.stdout));
        assert_eq!(its, Some((ours + 10).min(19)));
    }

    #[test]
    fn the_word_limit_refuses_what_it_cannot_hold_to() {
        for (arguments, code) in [
            (&[][..], 2),
            (&["1610612736", "120"], 2),
            (&["much", "120", "/bin/cat"], 2),
            (&["1610612736", "-1", "/bin/cat"], 2),
            (&["1610612736", "120", "/made/up"], 127),
        ] {
            assert_eq!(limit(arguments).status.code(), Some(code), "{arguments:?}");
        }
    }

    // -------------------------------------------------------------- where it is

    #[test]
    fn the_program_is_looked_for_as_0_4_2_looks() {
        let made = Stand::of("found", "echo read").unwrap();
        let there = |program: &str, path: Option<&Path>| {
            let places = Places {
                program: program.into(),
                path: path.map(Into::into),
                ..made.places.clone()
            };
            Tesseract::found(places, Limits::default()).is_some()
        };
        let folder = made.folder.as_path();
        let path = made.places.program.to_str().unwrap();
        assert!(there(path, None));
        assert!(there(path, Some(Path::new(""))));
        assert!(there("tesseract", Some(folder)));
        let paths = format!("/made/up::{}", folder.display());
        assert!(there("tesseract", Some(Path::new(&paths))));
        // turned off, no name, nothing there, a folder, a file that can't be run
        fs::copy(path, folder.join("off")).unwrap();
        assert!(!there("off", Some(folder)));
        assert!(there(folder.join("off").to_str().unwrap(), None));
        assert!(!there("", Some(folder)));
        assert!(!there("tesseract", Some(Path::new("/made/up"))));
        assert!(!there("tesseract", Some(Path::new(""))));
        assert!(!there("tessdata", Some(folder)));
        assert!(!there("/made/up", Some(folder)));
        assert!(!there(
            made.folder
                .join("tessdata/eng.traineddata")
                .to_str()
                .unwrap(),
            None
        ));
        // without a PATH, the system's own
        assert!(there("sh", None));
        // without English
        fs::remove_file(made.folder.join("tessdata/eng.traineddata")).unwrap();
        assert!(!there(path, None));
        let english = made.folder.join("tessdata/eng.traineddata");
        symlink(made.folder.join("nothing"), &english).unwrap();
        assert!(!there(path, None));
        fs::remove_file(&english).unwrap();
        fs::create_dir(&english).unwrap();
        assert!(!there(path, None));
    }

    #[test]
    fn an_empty_path_names_no_folder_not_even_the_one_we_are_in() {
        const IN_ITS_FOLDER: &str = "MADE_UP_IN_ITS_FOLDER";
        if let Some(folder) = std::env::var_os(IN_ITS_FOLDER).map(PathBuf::from) {
            let there = |path: &str| {
                let places = Places {
                    program: "tesseract".into(),
                    path: Some(path.into()),
                    english: folder.join("tessdata"),
                    added: folder.join("languages"),
                    temporary: folder.join("tmp"),
                    own: SANGUITY.into(),
                };
                Tesseract::found(places, Limits::default()).is_some()
            };
            // one of a PATH of several is, as in any shell
            assert!(there("/made/up:"));
            assert!(!there(""));
            return;
        }
        // in a process of its own, as the folder it is in is the whole process's
        let made = Stand::of("in_its_folder", "echo read").unwrap();
        let name = "runs::an_empty_path_names_no_folder_not_even_the_one_we_are_in";
        let run = Command::new(std::env::current_exe().unwrap())
            .args(["--exact", name])
            .env(IN_ITS_FOLDER, &made.folder)
            .current_dir(&made.folder)
            .output()
            .unwrap();
        let said = String::from_utf8_lossy(&run.stdout);
        assert!(run.status.success() && said.contains("1 passed"), "{said}");
    }

    #[test]
    fn a_code_is_3_to_16_small_letters() {
        for good in ["deu", "chi_sim", "___", "aaaaaaaaaaaaaaaa"] {
            assert_eq!(
                Code::parse(good).map(|code| code.as_str().to_owned()),
                Some(good.to_owned())
            );
        }
        for bad in [
            "",
            "de",
            "Deu",
            "deu\n",
            "deu+eng",
            "../eng",
            "de1",
            "d\u{e9}u",
            "aaaaaaaaaaaaaaaaa",
        ] {
            assert_eq!(Code::parse(bad), None, "{bad:?}");
        }
        assert_eq!(Code::parse("eng"), Some(Code::ENGLISH));
    }

    /// The real one, where it is installed: what the tests of 0.4.2 name, or the system's
    pub fn real(test: &str) -> Made<Option<Stand>> {
        let mut made = Stand::of(test, "exit 1")?;
        let named = std::env::var_os("SANGUITY_TEST_TESSERACT");
        let asked_for = named.is_some();
        made.places.program = named.unwrap_or("tesseract".into());
        let folders = std::env::var_os("SANGUITY_TEST_TESSDATA").map(PathBuf::from);
        let folders = folders.into_iter().chain([
            "/usr/share/tessdata".into(),
            "/usr/share/tesseract-ocr/5/tessdata".into(),
        ]);
        for english in folders {
            made.places.english = english;
            if Tesseract::found(made.places.clone(), Limits::default()).is_some() {
                return Ok(Some(made));
            }
        }
        if asked_for {
            return Err("SANGUITY_TEST_TESSERACT names none that is found".into());
        }
        Ok(None)
    }

    #[test]
    fn the_real_one_reads_a_scan_where_it_is_installed() {
        let Some(made) = real("real").unwrap() else {
            return;
        };
        let scan = fs::read(repository().join("tests/fixtures/ocr/scan.png")).unwrap();
        let page = Page::one(scan, Some(200)).unwrap();
        let ticks = clock();
        let turn = minute(&ticks);
        let tesseract = made.found(Limits::default()).unwrap();
        let text = tesseract.text(&page, ENGLISH, &turn).unwrap();
        assert!(text.contains("zinnwaldite"), "{text}");
        let Words(words) = tesseract.layout(&page, ENGLISH, &turn).unwrap();
        let word = words
            .iter()
            .find(|word| word.text == "zinnwaldite")
            .unwrap();
        assert!(
            word.left + word.width <= 520 && word.top + word.height <= 60,
            "{word:?}"
        );
        assert!(made.left().is_empty());
    }
}
