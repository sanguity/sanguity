//! Text recognition: a picture measured and its pages, what Tesseract answers, how it is run and ended, and the language
//! files an admin adds. The tables are what 0.4.2's own functions say (tools/pycompat_tables/ocr_*.py). Tesseract is
//! stood in for by tests/fake_tesseract.py and by made-up scripts. Made-up data only.

use std::time::{Duration, Instant};

use pycompat::json::{self, Options, Value};
use server::ocr::picture::{
    Count, Has, MAX_PAGES, MAX_WORDS, Named, NotRead, Nothing, Page, Pages, Picture, WORD_CHARS,
    Words, dimensions,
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
            Some(picture) => Has::picture(picture, Named::Pbm, Some(200)),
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
    // what the document named it is kept
    assert_eq!(page.named(), Some(Named::Pbm));
    assert_eq!(Page::one(&b"P4\n9 2\n"[..], None).unwrap().named(), None);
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
    use std::os::unix::fs::{PermissionsExt, symlink};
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

    /// Limits for a stand-in of shell, which starts processes and writes files
    pub fn free() -> Limits {
        Limits {
            held: false,
            ..Limits::default()
        }
    }

    /// Writes a program of these lines of shell. By another process: one a test beside this one starts meanwhile would
    /// hold it open to write, and what is open to write can't be run
    fn write_program(program: &Path, script: &str) -> Made<()> {
        let wrote = Command::new("/bin/sh")
            .args([
                "-c",
                "printf '#!/bin/sh\\n%s\\n' \"$1\" > \"$2\" && chmod 755 \"$2\"",
                "sh",
            ])
            .arg(script)
            .arg(program)
            .status()?;
        if wrote.success() {
            Ok(())
        } else {
            Err("the program wasn't written".into())
        }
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
            write_program(&program, script)?;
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

        /// tests/fake_tesseract.py, told `control`; of its version it says nothing
        pub fn fake(test: &str, control: &str) -> Made<Stand> {
            let fake = repository().join("tests/fake_tesseract.py");
            let script = format!(
                "[ \"$1\" = --version ] && exit 0\nexec python3 -I '{}' \"$0.json\" \"$@\"",
                fake.display()
            );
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
            let tesseract = self.found(free())?;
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
            let tesseract = made.found(free()).unwrap();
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
        let tesseract = made.found(free()).unwrap();
        let read = tesseract.text(&page, ENGLISH, &minute(&ticks));
        assert_eq!(read.as_deref(), Ok("read\n"));
        assert!(fs::read(made.folder.join("tesseract.image")).unwrap() == large);
        let made = Stand::of("unread", "echo unread").unwrap();
        let tesseract = made.found(free()).unwrap();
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
                let tesseract = made.found(free()).unwrap();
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
        let tesseract = made.found(free()).unwrap();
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
        let tesseract = made.found(free()).unwrap();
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
        let tesseract = made.found(free()).unwrap();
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
            let tesseract = made.found(free()).unwrap();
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
        let tesseract = made.found(free()).unwrap();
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
            let text = made.text(free()).unwrap().unwrap();
            assert!(text == "\0".repeat(800_000), "{name}: {}", text.len());
            assert!(made.left().is_empty());
        }
        // it is cut inside a letter, and what isn't UTF-8 is marked
        let made = Stand::of(
            "answer_cut",
            "head -c 799998 /dev/zero; printf '\\377\\303\\251'",
        )
        .unwrap();
        let text = made.text(free()).unwrap().unwrap();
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
        assert_eq!(made.text(Limits::default()).unwrap(), Err(Failed::NotRun));
        made.places.own = SANGUITY.into();
        made.places.temporary = made.folder.join("nothing");
        assert_eq!(made.text(Limits::default()).unwrap(), Err(Failed::NoFolder));
    }

    #[test]
    fn one_that_could_not_be_run_is_told_apart() {
        for code in [126, 127] {
            let made = Stand::of(&format!("not_run_{code}"), &format!("exit {code}")).unwrap();
            let read = made.text(Limits::default()).unwrap();
            assert_eq!(read, Err(Failed::NotRun), "{code}");
            assert_eq!(made.layout().unwrap(), Err(Failed::NotRun), "{code}");
        }
        // no such interpreter
        let made = Stand::of("not_run_interpreter", "exit 0").unwrap();
        fs::write(&made.places.program, "#!/made/up\n").unwrap();
        assert_eq!(made.text(free()).unwrap(), Err(Failed::NotRun));
    }

    // -------------------------------------------------------------- a Tesseract with libarchive

    /// A stand-in that says `version` of itself, counting how often it is asked, and writes down what else it is given
    fn versioned(test: &str, version: &str) -> Made<Stand> {
        let script = format!(
            "if [ \"$1\" = --version ]; then echo asked >> \"$0.asked\"; {version}; exit; fi
printf '%s\\n' \"$@\" > \"$0.args\"; echo read"
        );
        Stand::of(test, &script)
    }

    /// The languages the last run was given
    fn given(made: &Stand) -> String {
        let args = made.beside("args");
        let mut args = args.lines().skip_while(|arg| *arg != "-l");
        args.nth(1).unwrap_or_default().to_owned()
    }

    fn read_with(made: &Stand, codes: &[&str]) -> Result<String, Failed> {
        let codes: Vec<Code> = codes.iter().filter_map(|code| Code::parse(code)).collect();
        let ticks = clock();
        let page = Page::one(PICTURE, None).map_err(|_| Failed::Unreadable)?;
        let tesseract = made.found(free()).map_err(|_| Failed::NotRun)?;
        tesseract.text(&page, &codes, &minute(&ticks))
    }

    #[test]
    fn with_libarchive_english_alone_is_read_with() {
        // Tesseract 4 says its version where it says its errors
        for (name, version) in [
            ("stdout", "echo ' Found libarchive/3.6.2 zlib/1.2.13'"),
            ("stderr", "echo ' Found libarchive 3.4.0' >&2"),
        ] {
            let made = versioned(&format!("archive_{name}"), version).unwrap();
            // English alone needs no asking
            assert_eq!(read_with(&made, &["eng"]).as_deref(), Ok("read\n"));
            assert_eq!(made.beside("asked"), "");
            for codes in [&["eng", "deu"][..], &["deu"], &["fra", "eng"]] {
                assert_eq!(read_with(&made, codes).as_deref(), Ok("read\n"));
                assert_eq!(given(&made), "eng", "{name} {codes:?}");
            }
            assert_eq!(made.beside("asked"), "asked\n");
        }
    }

    #[test]
    fn the_version_is_asked_once_of_each_program() {
        let made = versioned("asked_once", "echo tesseract 5.5.1").unwrap();
        for _ in 0..3 {
            assert_eq!(read_with(&made, &["eng", "deu"]).as_deref(), Ok("read\n"));
            assert_eq!(given(&made), "eng+deu");
        }
        assert_eq!(made.beside("asked"), "asked\n");
        // another in its place, of another size
        let script = fs::read_to_string(&made.places.program).unwrap();
        let lines = script.strip_prefix("#!/bin/sh\n").unwrap();
        let other = lines.replace("tesseract 5.5.1", "libarchive");
        write_program(Path::new(&made.places.program), &other).unwrap();
        assert_eq!(read_with(&made, &["eng", "deu"]).as_deref(), Ok("read\n"));
        assert_eq!(given(&made), "eng");
        assert_eq!(made.beside("asked"), "asked\nasked\n");
    }

    #[test]
    fn a_version_that_cannot_be_asked_is_asked_again() {
        let made = versioned("asked_failed", "exit 1").unwrap();
        for _ in 0..2 {
            assert_eq!(read_with(&made, &["eng", "deu"]), Err(Failed::NotRun));
        }
        assert_eq!(made.beside("asked"), "asked\nasked\n");
        assert_eq!(made.beside("args"), "");
        // it is ended as any run is
        let made = versioned("asked_for_ever", &format!("{STARTS}; wait")).unwrap();
        let ticks = made.later(Duration::from_secs(120));
        let page = Page::one(PICTURE, None).unwrap();
        let turn = Turn {
            until: Instant::now() + Duration::from_secs(600),
            ..minute(&ticks)
        };
        let tesseract = made.found(free()).unwrap();
        let codes = [Code::parse("deu").unwrap()];
        let read = tesseract.text(&page, &codes, &turn);
        assert_eq!(read, Err(Failed::OutOfTime));
        assert!(all_gone(&made));
    }

    // -------------------------------------------------------------- the check

    #[test]
    fn the_check_says_what_0_4_2_s_says() {
        let ticks = clock();
        let check = |made: &Stand, limits| Tesseract::check(made.places.clone(), limits, &ticks);
        let made = Stand::fake("check", "{\"text\": \" A Scanned Letter \"}").unwrap();
        assert_eq!(
            check(&made, Limits::default()),
            (true, "A Scanned Letter".to_owned())
        );
        let made = Stand::fake("check_other", "{\"text\": \"a scanned note\"}").unwrap();
        assert_eq!(
            check(&made, Limits::default()),
            (false, "a scanned note".to_owned())
        );
        let made = Stand::of("check_failed", "exit 1").unwrap();
        assert_eq!(
            check(&made, Limits::default()),
            (false, "_Unreadable".to_owned())
        );
        let made = Stand::of("check_slow", "while :; do :; done").unwrap();
        let limits = Limits {
            processor: 1,
            ..Limits::default()
        };
        assert_eq!(check(&made, limits), (false, "_OutOfTime".to_owned()));
        fs::remove_file(made.places.english.join("eng.traineddata")).unwrap();
        let none = format!(
            "no Tesseract, or no eng.traineddata in {}",
            made.places.english.display()
        );
        assert_eq!(check(&made, Limits::default()), (false, none));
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

    const MEMORY: &str = "1610612736";

    /// The number of this process, which starts the `limit` of these tests
    fn ours() -> String {
        std::process::id().to_string()
    }

    /// `limit` as the server gives it, for a program and its argument
    fn held_run(hold: &str, program: &str, argument: &str) -> Output {
        limit(&[MEMORY, "120", &ours(), hold, program, argument])
    }

    /// The value of this name in a process's status
    fn status(status: &[u8], name: &str) -> String {
        let status = String::from_utf8_lossy(status).into_owned();
        let line = status.lines().find_map(|line| line.strip_prefix(name));
        pycompat::text::strip(line.unwrap_or_default()).to_owned()
    }

    #[test]
    fn the_limits_hold_before_the_first_instruction() {
        // the program is `cat` itself: nothing of it ran before it was limited
        let run = held_run("held", "/bin/cat", "/proc/self/limits");
        assert!(run.status.success());
        assert_eq!(
            held(&run.stdout, "Max address space"),
            "1610612736 1610612736"
        );
        assert_eq!(held(&run.stdout, "Max cpu time"), "120 121");
        // no higher than what may be had at all
        let mine = fs::read("/proc/self/limits").unwrap();
        let core = held(&mine, "Max core file size");
        let core = if core.ends_with(" 0") { "0 0" } else { "1 1" };
        assert_eq!(held(&run.stdout, "Max core file size"), core);
        // and a dump would hold no memory
        let filter = held_run("held", "/bin/cat", "/proc/self/coredump_filter");
        assert_eq!(filter.stdout, b"00000000\n");
        assert_eq!(held(&run.stdout, "Max file size"), "0 0");
        assert_eq!(held(&run.stdout, "Max processes"), "0 0");
        let its = held_run("held", "/bin/cat", "/proc/self/status");
        assert_eq!(status(&its.stdout, "NoNewPrivs:"), "1");
        // as a page's run has them, which is held so unless a caller says otherwise
        assert!(Limits::default().held);
        let made = Stand::of("limits", "exec cat /proc/self/limits").unwrap();
        let text = made.text(Limits::default()).unwrap().unwrap();
        for name in [
            "Max address space",
            "Max cpu time",
            "Max core file size",
            "Max file size",
            "Max processes",
        ] {
            assert_eq!(held(text.as_bytes(), name), held(&run.stdout, name));
        }
        // a stand-in's may start processes and write files
        let free = held_run("free", "/bin/cat", "/proc/self/limits");
        for name in ["Max file size", "Max processes"] {
            assert_eq!(held(&free.stdout, name), held(&mine, name));
        }
        // what may be had at all is never raised
        let script = "ulimit -v 1000000; ulimit -t 60; exec \"$0\" limit 1610612736 120 $PPID held /bin/cat /proc/self/limits";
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
        let script = "\"$0\" limit 1610612736 120 $$ held /bin/sleep 300 & echo $!; wait";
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

    #[test]
    fn it_runs_nothing_for_another_than_the_one_that_started_it() {
        let run = limit(&[MEMORY, "120", "1", "held", "/bin/echo", "ran"]);
        assert_eq!((run.status.code(), run.stdout.len()), (Some(126), 0));
    }

    #[test]
    fn it_runs_nothing_with_more_open_than_its_first_three() {
        let script = "exec 7</dev/null; exec \"$0\" limit 1610612736 120 $PPID held /bin/echo ran";
        let run = Command::new("/bin/sh")
            .args(["-c", script, SANGUITY])
            .output()
            .unwrap();
        assert_eq!((run.status.code(), run.stdout.len()), (Some(126), 0));
    }

    /// The nineteenth field of a process's line: how low its priority is
    fn priority(stat: &str) -> Option<i32> {
        let (_, rest) = stat.rsplit_once(") ")?;
        rest.split(' ').nth(16)?.parse().ok()
    }

    #[test]
    fn it_runs_at_a_lower_priority() {
        let ours = priority(&fs::read_to_string("/proc/self/stat").unwrap()).unwrap();
        let run = held_run("held", "/bin/cat", "/proc/self/stat");
        let its = priority(&String::from_utf8_lossy(&run.stdout));
        assert_eq!(its, Some((ours + 10).min(19)));
    }

    #[test]
    fn the_word_limit_refuses_what_it_cannot_hold_to() {
        let ours = ours();
        let ours = ours.as_str();
        for (arguments, code) in [
            (&[][..], 126),
            (&[MEMORY, "120", ours, "held"], 126),
            (&["much", "120", ours, "held", "/bin/cat"], 126),
            (&[MEMORY, "-1", ours, "held", "/bin/cat"], 126),
            (&[MEMORY, "120", "us", "held", "/bin/cat"], 126),
            (&[MEMORY, "120", ours, "loose", "/bin/cat"], 126),
            (&[MEMORY, "120", ours, "held", "/made/up"], 127),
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
        let english = made.folder.join("tessdata/eng.traineddata");
        fs::set_permissions(&english, fs::Permissions::from_mode(0o600)).unwrap();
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

// ------------------------------------------------------------------ language files

#[cfg(not(target_arch = "arm"))]
mod language_files {
    use std::fs;
    use std::os::unix::fs::{PermissionsExt, symlink};
    use std::path::PathBuf;
    use std::process::Command;

    use std::time::SystemTime;

    use server::ocr::languages::{
        Code, Language, LanguageError, MAX_BYTES, NAMES, check, clear_leftovers, config_ok, list,
        put, remove,
    };
    use server::ocr::program::{Limits, Places};

    use super::runs::{Stand, free, real, repository, shaped};
    use super::*;

    const LANGUAGES: &str = include_str!("data/ocr_languages.tsv");

    fn scratch(test: &str) -> Made<PathBuf> {
        Ok(Stand::of(test, "exit 1")?.folder)
    }

    fn checked(bytes: &[u8]) -> Result<Vec<u8>, LanguageError> {
        let checked = check("deu.traineddata", bytes)?;
        let mut out = Vec::new();
        checked
            .write_to(&mut out)
            .map_err(|_| LanguageError::Disk)?;
        Ok(out)
    }

    #[test]
    fn a_files_name_is_held_to_0_4_2_s() {
        let rows = rows(LANGUAGES, "name");
        assert_eq!(rows.len(), 27);
        for (given, said) in rows {
            let Value::Str(name) = value(given) else {
                panic!("{given}");
            };
            let found = match check(&name, &shaped()) {
                Ok(checked) => format!("[\"{}\", null]", checked.code.as_str()),
                Err(why) => format!("[null, {}]", quoted(&why.to_string())),
            };
            assert_eq!(found, said, "{given}");
        }
    }

    #[test]
    fn a_file_is_checked_and_cleaned_as_0_4_2_does() {
        let file = scratch("checked").unwrap().join("made-up");
        let rows = rows(LANGUAGES, "file");
        assert!(rows.len() > 150, "{}", rows.len());
        for (given, said) in rows {
            let data = bytes(given);
            fs::write(&file, &data).unwrap();
            let kept = config_ok(&file);
            let found = match checked(&data) {
                Ok(clean) => {
                    fs::write(&file, &clean).unwrap();
                    // what is added may be used, where it has anything in it
                    assert!(config_ok(&file) || check("deu.traineddata", &clean).is_err());
                    let hex: String = clean.iter().map(|b| format!("{b:02x}")).collect();
                    format!("{{\"shape\": true, \"kept\": {kept}, \"clean\": \"{hex}\"}}")
                }
                Err(LanguageError::NotOne) => format!("{{\"shape\": false, \"kept\": {kept}}}"),
                Err(why) => why.to_string(),
            };
            assert_eq!(found, said, "{given}");
        }
    }

    /// A file with these settings and one part more
    fn with_config(config: &[u8]) -> Vec<u8> {
        let starts = [20, 20 + config.len()].map(|at| u64::try_from(at).unwrap_or_default());
        let head = [
            &2_i32.to_le_bytes()[..],
            &starts[0].to_le_bytes(),
            &starts[1].to_le_bytes(),
        ];
        [&head.concat(), config, b"made up"].concat()
    }

    #[test]
    fn a_language_files_config_is_held_to_the_lists() {
        let config = b"#Fixes a spacing issue\npreserve_interword_spaces 1\ndebug_file /made/up\n\
            tessedit_write_params_to_file /made/up\nclassify_debug_level 1\ntosp_old_to_method T\n\
            textord_debug_tabfind 1\nchop_enable /tmp/x\n";
        let kept = b"preserve_interword_spaces 1\ntosp_old_to_method T\n";
        assert_eq!(checked(&with_config(config)).unwrap(), with_config(kept));
        let folder = scratch("config").unwrap();
        let ok = |data: &[u8]| {
            fs::write(folder.join("made-up"), data).is_ok() && config_ok(&folder.join("made-up"))
        };
        assert!(ok(&with_config(kept)));
        assert!(!ok(&with_config(config)));
        assert!(!ok(b"made up"));
        // as long as a line may be with its newline, and one byte more
        let line =
            |length: usize| format!("chop_enable {}\n", "1".repeat(length - 13)).into_bytes();
        let long = line(4095);
        assert_eq!(checked(&with_config(&long)).unwrap(), with_config(&long));
        assert!(ok(&with_config(&long)));
        let longer = [&line(4096)[..], kept].concat();
        assert_eq!(checked(&with_config(&longer)).unwrap(), with_config(kept));
        assert!(!ok(&with_config(&longer)));
        // as long as the settings of one in use may be, and one byte more
        let settings = |last: usize| [long.repeat(16), line(last)].concat();
        assert_eq!(settings(16).len(), 65536);
        assert!(ok(&with_config(&settings(16))));
        assert!(checked(&with_config(&settings(16))).is_ok());
        assert!(!ok(&with_config(&settings(17))));
        let refused = checked(&with_config(&settings(17))).map_err(|why| why.to_string());
        assert_eq!(
            refused,
            Err("The file's settings are over 64 KB, so it wasn't added.".to_owned())
        );
        // no file, a folder, and what would be waited for
        assert!(!config_ok(&folder.join("nothing")));
        assert!(!config_ok(&folder));
        let pipe = folder.join("pipe");
        assert!(
            Command::new("mkfifo")
                .arg(&pipe)
                .status()
                .unwrap()
                .success()
        );
        assert!(!config_ok(&pipe));
    }

    #[test]
    fn settings_that_dont_follow_the_table_are_not_used() {
        let folder = scratch("after_the_table").unwrap();
        // two parts, the first of them `gap` bytes after the table
        let apart = |gap: &[u8], config: &[u8]| {
            let first = 20 + gap.len();
            let starts = [first, first + config.len()].map(|at| u64::try_from(at).unwrap());
            let head = [
                &2_i32.to_le_bytes()[..],
                &starts[0].to_le_bytes(),
                &starts[1].to_le_bytes(),
            ];
            [&head.concat(), gap, config, b"made up"].concat()
        };
        let ok = |data: &[u8]| {
            fs::write(folder.join("made-up"), data).is_ok() && config_ok(&folder.join("made-up"))
        };
        let kept = b"tosp_old_to_method T\n";
        assert!(ok(&apart(b"", kept)));
        assert!(!ok(&apart(b"chop_enable 1\n", kept)));
        assert!(!ok(&apart(b"x", kept)));
        // settings of no length are none, wherever they are said to be
        assert!(ok(&apart(b"x", b"")));
        // one that is added has them after its table
        assert_eq!(checked(&apart(b"x", kept)).unwrap(), with_config(kept));
    }

    #[test]
    fn a_file_of_64_mb_is_taken_and_one_of_a_byte_more_is_not() {
        let mut large = shaped();
        large.resize(64 << 20, 0);
        assert!(check("deu.traineddata", &large).is_ok());
        large.push(0);
        let refused = check("deu.traineddata", &large).map(|_| ());
        assert!(matches!(refused, Err(LanguageError::TooBig)));
        assert_eq!(MAX_BYTES, 64 << 20);
    }

    #[test]
    fn the_refusals_and_the_names_are_0_4_2_s() {
        let refusals = [
            LanguageError::TooBig,
            LanguageError::NotOne,
            LanguageError::NoTesseract,
            LanguageError::Unusable,
        ];
        let refused = rows(LANGUAGES, "refused");
        assert_eq!(refused.len(), refusals.len());
        for (why, (given, said)) in refusals.iter().zip(refused) {
            assert_eq!(quoted(&why.to_string()), said, "{given}");
        }
        let names = list_of_names();
        assert_eq!(rows(LANGUAGES, "names"), [("null", names.as_str())]);
        assert_eq!(Code::parse("deu").unwrap().name(), "German");
        assert_eq!(Code::parse("enm").unwrap().name(), "enm");
        assert_eq!(Code::ENGLISH.name(), "English");
    }

    fn list_of_names() -> String {
        let mut names = NAMES.to_vec();
        names.sort_unstable();
        let pairs = names
            .iter()
            .map(|(code, name)| [quoted(code), quoted(name)]);
        super::list(pairs.map(super::list))
    }

    fn codes(made: &Stand) -> Vec<String> {
        let there = list(&made.places.added).into_iter();
        there
            .map(|language| language.code.as_str().to_owned())
            .collect()
    }

    /// Every name in the folder of the languages
    fn there(made: &Stand) -> Vec<String> {
        let listed = fs::read_dir(&made.places.added)
            .into_iter()
            .flatten()
            .flatten();
        let mut names: Vec<String> = listed
            .map(|entry| entry.file_name().to_string_lossy().into_owned())
            .collect();
        names.sort();
        names
    }

    #[test]
    fn a_language_is_tried_moved_to_its_place_and_removed() {
        // it writes down what it was given to try, and what was in its place then
        let script = "readlink deu.traineddata > \"$0.tried\"; ls -A \"$(dirname \"$0\")/languages\" > \"$0.there\"
cat deu.traineddata > \"$0.data\"; printf '%s\\n' \"$@\" > \"$0.args\"; cat > \"$0.image\"";
        let made = Stand::of("added", script).unwrap();
        let ticks = clock();
        let tesseract = made.found(free()).unwrap();
        assert_eq!(codes(&made), ["eng"]);
        let data = with_config(b"tosp_old_to_method T\ndebug_file /made/up\n");
        let clean = with_config(b"tosp_old_to_method T\n");
        let added = put("deu.traineddata", &data, Some(&tesseract), &ticks).unwrap();
        let german = Language {
            code: Code::parse("deu").unwrap(),
            built_in: false,
            size: Some(clean.len() as u64),
        };
        assert_eq!(added, german);
        let tried = made.beside("tried");
        let beside = tried.strip_suffix(".tmp\n").unwrap();
        let random = beside.strip_prefix(made.places.added.join(".added-").to_str().unwrap());
        assert_eq!(random.map(str::len), Some(16), "{tried}");
        assert_eq!(
            made.beside("there").lines().count(),
            1,
            "not in its place before it is tried"
        );
        assert_eq!(made.beside("data").into_bytes(), clean);
        assert!(made.beside("args").contains("\n-l\ndeu\n"));
        let scan = fs::read(repository().join("tests/fixtures/ocr/scan.png")).unwrap();
        let image = fs::read(made.folder.join("tesseract.image")).unwrap();
        assert!(image.starts_with(b"\x89PNG") && image.len() == scan.len());

        let file = made.places.added.join("deu.traineddata");
        assert_eq!(fs::read(&file).unwrap(), clean);
        assert_eq!(
            fs::metadata(&file).unwrap().permissions().mode() & 0o777,
            0o600
        );
        assert_eq!(there(&made), ["deu.traineddata"]);
        let english = Language {
            code: Code::ENGLISH,
            built_in: true,
            size: None,
        };
        assert_eq!(list(&made.places.added), [english, german]);

        assert!(!remove(&made.places.added, "eng").unwrap());
        assert!(!remove(&made.places.added, "../languages/deu").unwrap());
        assert!(!remove(&made.places.added, "fra").unwrap());
        assert!(remove(&made.places.added, "deu").unwrap());
        assert!(!remove(&made.places.added, "deu").unwrap());
        assert_eq!(codes(&made), ["eng"]);
        // a name that can't be removed is an error, not none
        fs::create_dir(&file).unwrap();
        assert!(remove(&made.places.added, "deu").is_err());
    }

    #[test]
    fn one_that_cannot_be_used_changes_nothing() {
        let made = Stand::fake("broken", "{}").unwrap();
        let ticks = clock();
        let tesseract = made.found(Limits::default()).unwrap();
        let put = |data: &[u8], tesseract| {
            put("deu.traineddata", data, tesseract, &ticks).map_err(|why| why.to_string())
        };
        assert!(put(&shaped(), Some(&tesseract)).is_ok());
        let broken = [&shaped()[..], b"BROKEN"].concat();
        for (data, tesseract, why) in [
            (&broken, Some(&tesseract), LanguageError::Unusable),
            (&broken, None, LanguageError::NoTesseract),
            (&b"made up".to_vec(), None, LanguageError::NotOne),
        ] {
            assert_eq!(put(data, tesseract), Err(why.to_string()));
            assert_eq!(there(&made), ["deu.traineddata"]);
            let file = made.places.added.join("deu.traineddata");
            assert_eq!(fs::read(file).unwrap(), shaped());
        }
        assert!(made.left().is_empty());
        // no folder to try it in, and one that can't be made to keep it in
        let places = Places {
            temporary: made.folder.join("nothing"),
            ..made.places.clone()
        };
        let untried = server::ocr::program::Tesseract::found(places, Limits::default()).unwrap();
        assert_eq!(
            put(&shaped(), Some(&untried)),
            Err(LanguageError::Disk.to_string())
        );
        let places = Places {
            added: made.folder.join("tessdata/eng.traineddata/languages"),
            ..made.places.clone()
        };
        let elsewhere = server::ocr::program::Tesseract::found(places, Limits::default()).unwrap();
        assert_eq!(
            put(&shaped(), Some(&elsewhere)),
            Err(LanguageError::Disk.to_string())
        );
    }

    #[test]
    fn with_libarchive_no_language_is_added() {
        let script = "[ \"$1\" = --version ] && echo ' Found libarchive/3.6.2'; exit 0";
        let made = Stand::of("archive_added", script).unwrap();
        let ticks = clock();
        let tesseract = made.found(Limits::default()).unwrap();
        let added = put("deu.traineddata", &shaped(), Some(&tesseract), &ticks);
        assert_eq!(
            added.map_err(|why| why.to_string()),
            Err(
                "This server's Tesseract is built with libarchive, so only the built-in English \
                 is used with it and no language can be added."
                    .to_owned()
            )
        );
        assert!(there(&made).is_empty());
    }

    #[test]
    fn one_that_could_not_be_run_says_nothing_of_the_file() {
        for (name, script) in [
            ("untried", "[ \"$1\" = --version ] && exit 0; exit 127"),
            ("unasked", "exit 127"),
        ] {
            let made = Stand::of(name, script).unwrap();
            let ticks = clock();
            let tesseract = made.found(Limits::default()).unwrap();
            let added = put("deu.traineddata", &shaped(), Some(&tesseract), &ticks);
            assert_eq!(
                added.map_err(|why| why.to_string()),
                Err(LanguageError::NoTesseract.to_string()),
                "{name}"
            );
            assert!(there(&made).is_empty());
        }
    }

    #[test]
    fn what_was_left_is_cleared_at_a_start() {
        let folder = scratch("leftovers").unwrap();
        let (added, temporary) = (folder.join("languages"), folder.join("tmp"));
        fs::create_dir(&added).unwrap();
        let ours = [".added-0123456789abcdef.tmp", ".added-a_b1c2d3.tmp"];
        let others = [
            "deu.traineddata",
            ".added-.tmp",
            ".added-0123.txt",
            ".added-../x.tmp",
            ".added-A.tmp",
            "added-0123.tmp",
        ];
        for name in ours
            .iter()
            .chain(&others)
            .filter(|name| !name.contains('/'))
        {
            fs::write(added.join(name), name).unwrap();
        }
        let run = temporary.join("sanguity-ocr-0123456789abcdef");
        fs::create_dir(&run).unwrap();
        // what a run's folder points to stays
        symlink(added.join("deu.traineddata"), run.join("deu.traineddata")).unwrap();
        fs::create_dir(temporary.join("another")).unwrap();
        fs::write(temporary.join("sanguity-ocr-0000"), "a file").unwrap();
        symlink(&added, temporary.join("sanguity-ocr-1111")).unwrap();
        let names = |folder: &std::path::Path| {
            let mut names: Vec<String> = fs::read_dir(folder)
                .unwrap()
                .map(|entry| entry.unwrap().file_name().to_string_lossy().into_owned())
                .collect();
            names.sort();
            names
        };
        let all = (names(&added), names(&temporary));
        // none of it is older than a start before it was made
        clear_leftovers(&added, &temporary, SystemTime::UNIX_EPOCH);
        assert_eq!((names(&added), names(&temporary)), all);
        // a run's folder changed less than five minutes before the start may be in use
        let in_a_minute = SystemTime::now() + Duration::from_secs(60);
        clear_leftovers(&added, &temporary, in_a_minute);
        assert!(run.exists());
        assert!(ours.iter().all(|name| !added.join(name).exists()));
        clear_leftovers(
            &added,
            &temporary,
            SystemTime::now() + Duration::from_secs(360),
        );
        let mut kept: Vec<&str> = others
            .into_iter()
            .filter(|name| !name.contains('/'))
            .collect();
        kept.sort_unstable();
        assert_eq!(names(&added), kept);
        assert_eq!(
            names(&temporary),
            ["another", "sanguity-ocr-0000", "sanguity-ocr-1111"]
        );
        // folders that aren't there are nothing to clear
        clear_leftovers(
            &folder.join("none"),
            &folder.join("none"),
            SystemTime::now(),
        );
    }

    #[test]
    fn only_language_files_are_listed() {
        let made = Stand::of("listed", "exit 1").unwrap();
        let added = &made.places.added;
        fs::create_dir(added).unwrap();
        for name in [
            "fra.traineddata",
            "chi_sim.traineddata",
            "chi.traineddata",
            "eng.traineddata",
            "osd.traineddata",
            ".added-0.tmp",
            "Deu.traineddata",
            "note.txt",
        ] {
            fs::write(added.join(name), name).unwrap();
        }
        fs::create_dir(added.join("ita.traineddata")).unwrap();
        symlink(added.join("fra.traineddata"), added.join("spa.traineddata")).unwrap();
        assert_eq!(codes(&made), ["eng", "chi", "chi_sim", "fra"]);
        assert_eq!(list(added)[1].size, Some(15));
        // English is never one that was added, whatever is there
        assert!(!remove(added, "eng").unwrap());
        assert!(added.join("eng.traineddata").exists());
    }

    #[test]
    fn a_real_language_writes_no_file_where_tesseract_is_installed() {
        let Some(made) = real("real_language").unwrap() else {
            return;
        };
        let english = fs::read(made.places.english.join("eng.traineddata")).unwrap();
        let out = made.folder.join("written-by-a-language");
        let config = format!(
            "debug_file {0}\ntessedit_write_params_to_file {0}\n",
            out.display()
        );
        // its parts moved on by the length of the settings, which come first
        let shift = config.len() as i64;
        let (places, _) = english[4..196].as_chunks::<8>();
        let first = places
            .iter()
            .map(|p| i64::from_le_bytes(*p))
            .find(|&p| p != -1)
            .unwrap();
        let mut data = english[..4].to_vec();
        for (part, place) in places.iter().enumerate() {
            let place = match i64::from_le_bytes(*place) {
                _ if part == 0 => first,
                -1 => -1,
                place => place + shift,
            };
            data.extend(place.to_le_bytes());
        }
        data.extend(&english[196..first as usize]);
        data.extend(config.as_bytes());
        data.extend(&english[first as usize..]);
        let ticks = clock();
        let tesseract = made.found(Limits::default()).unwrap();
        if !tesseract.takes_added(&minute(&ticks)).unwrap() {
            let refused = put("enm.traineddata", &data, Some(&tesseract), &ticks);
            assert!(matches!(refused, Err(LanguageError::Archive)));
            return;
        }
        let added = put("enm.traineddata", &data, Some(&tesseract), &ticks).unwrap();
        assert_eq!(added.code.as_str(), "enm");
        assert!(!out.exists());
        assert!(put("enm.traineddata", &shaped(), Some(&tesseract), &ticks).is_err());
    }
}
