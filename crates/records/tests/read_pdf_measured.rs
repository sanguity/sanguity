//! What reading a made-up PDF really takes, against what is counted for it.
//!
//! Memory: each file is read in a process of its own, whose peak as the system reports it may be at most a quarter over
//! the most that was held, and `SPARE` more. Only where that report can be read: Linux, 64 bit.
//!
//! Work, without a clock: twice the input costs at most about twice the cells.

#[path = "common/pdf_files.rs"]
mod pdf_files;

use std::sync::Arc;

use records::import::{Budget, Limits};
use records::read::pdf::{Pdf, PdfError};

use pdf_files::*;

// naming them keeps the helpers other test programs use from being reported as unused
const _: fn() = || {
    let _ = (content, open, PAGE);
};

/// Every page in one mode, under `limits`: each page's text or why there is none
fn outcome(data: &Arc<Vec<u8>>, plain: bool, limits: &Limits) -> Vec<Result<String, PdfError>> {
    let mut b = Budget::new(*limits);
    let mut pdf = match Pdf::open(&Held(data.clone()), &limits.pdf, &mut b) {
        Ok(pdf) => pdf,
        Err(e) => return vec![Err(e)],
    };
    (0..pdf.pages())
        .map(|page| {
            let read = if plain {
                pdf.plain_text(page, &mut b)
            } else {
                pdf.layout_text(page, &mut b)
            };
            read.map(|t| t.text)
        })
        .collect()
}

fn holding(bytes: u64) -> Limits {
    Limits {
        held_bytes: bytes,
        ..Limits::default()
    }
}

#[cfg(all(target_os = "linux", target_pointer_width = "64"))]
mod memory {
    use std::path::PathBuf;
    use std::process::Command;

    use super::*;

    const MIB_U64: u64 = MIB as u64;
    /// Beside what is held: the program's own pages, buffers of a fixed size, and what an allocator keeps
    const SPARE: u64 = 8 * MIB_U64;
    /// The file a child reads, the most it may hold, and whether in plain mode
    const FILE: &str = "SANGUITY_PDF_FILE";
    const HELD: &str = "SANGUITY_PDF_HELD";
    const PLAIN: &str = "SANGUITY_PDF_PLAIN";

    /// A line of `/proc/self/status`, in bytes
    fn status(what: &str) -> u64 {
        let all = std::fs::read_to_string("/proc/self/status").unwrap_or_default();
        let line = all.lines().find_map(|l| l.strip_prefix(what));
        let kib = line.and_then(|l| l.split_ascii_whitespace().next()?.parse::<u64>().ok());
        assert!(kib.is_some(), "no {what} in the process's status");
        kib.unwrap_or_default() * 1024
    }

    /// What the parent asks of a process of its own; nothing in an ordinary run
    #[test]
    fn a_child_reads_the_file_it_is_given() {
        let Ok(path) = std::env::var(FILE) else {
            return;
        };
        let data = Arc::new(std::fs::read(path).unwrap_or_default());
        assert!(!data.is_empty(), "the file");
        let held = std::env::var(HELD).ok().and_then(|h| h.parse().ok());
        let limits = holding(held.unwrap_or_default());
        let plain = std::env::var(PLAIN).is_ok_and(|p| p == "true");
        let before = status("VmRSS:");
        let read = outcome(&data, plain, &limits);
        let took = status("VmHWM:").saturating_sub(before);
        println!("\ntook {took}\npages read {}", read.len());
    }

    /// What a process of its own took to read `data`
    fn taken(path: &PathBuf, plain: bool, held: u64) -> u64 {
        let program = std::env::current_exe().unwrap_or_default();
        let ran = Command::new(program)
            .args(["--exact", "memory::a_child_reads_the_file_it_is_given"])
            .args(["--nocapture", "--test-threads", "1"])
            .env(FILE, path)
            .env(HELD, held.to_string())
            .env(PLAIN, plain.to_string())
            .output();
        let ran = ran.ok().filter(|ran| ran.status.success());
        assert!(ran.is_some(), "the process that reads the file ends badly");
        let said = ran.map(|ran| ran.stdout).unwrap_or_default();
        let said = String::from_utf8_lossy(&said).into_owned();
        let took = said
            .lines()
            .find_map(|l| l.strip_prefix("took ")?.parse().ok());
        assert!(took.is_some(), "{said}");
        // a file that gives no page to read measures nothing
        let pages = said.lines().find_map(|l| l.strip_prefix("pages read "));
        assert!(pages.is_some_and(|n| n != "0"), "{said}");
        took.unwrap_or_default()
    }

    /// Reading `data` with at most `most` MiB held takes at most a quarter more than was held, and [`SPARE`]
    fn within(name: &str, data: Vec<u8>, most: u64) {
        assert!(data.len() <= 2 * MIB, "{name}: {} bytes", data.len());
        let path = std::env::temp_dir().join(format!("pdf-{}-{name}", std::process::id()));
        let written = std::fs::write(&path, &data);
        assert!(written.is_ok(), "{name}: the file is written");
        let data = Arc::new(data);
        let most = most * MIB_U64;
        let mut wrong = Vec::new();
        for plain in [false, true] {
            let took = taken(&path, plain, most);
            // the most that was held is at most `most`; where the file is read, it may be shown to be far less
            let allowed = most + most / 4 + SPARE;
            if took > allowed {
                wrong.push(format!("plain {plain}: took {took}, allowed {allowed}"));
            } else if took > SPARE {
                let least = (took - SPARE) / 5 * 4;
                let whole = outcome(&data, plain, &holding(most));
                // a page refused for its work says nothing about what is held
                let refused = whole.contains(&Err(PdfError::TooMuch));
                if !refused && outcome(&data, plain, &holding(least)) == whole {
                    wrong.push(format!(
                        "plain {plain}: took {took} and holds under {least}"
                    ));
                }
            }
        }
        let removed = std::fs::remove_file(&path);
        assert!(removed.is_ok(), "{name}: the file is removed");
        assert!(wrong.is_empty(), "{name}: {wrong:?}");
    }

    /// One page that lists `count` fonts, each written where it is listed
    fn listing(count: usize, contents: Vec<u8>) -> Vec<u8> {
        let fonts: String = (0..count).map(|n| format!("/f{n}<<>>")).collect();
        let page = "<< /Type /Page /Parent 2 0 R /Contents 4 0 R /Resources 5 0 R >>";
        let resources = format!("<< /Font << {fonts} >> >>");
        file(
            &[
                CATALOG.into(),
                TREE.into(),
                page.into(),
                contents,
                resources.into_bytes(),
            ],
            "",
        )
    }

    fn lines(count: usize) -> Vec<u8> {
        let shown = packed(b"BT /F1 12 Tf 72 700 Td ", b"(a) '\n", count * 6, b"ET");
        flate("", &shown)
    }

    /// The room asked of the system, touched or not, stays near what is held: a process that may ask for an eighth more
    /// and 32 MiB beside reads the file
    #[test]
    fn fonts_of_many_widths_are_read_in_little_more_room_than_is_held() {
        let fonts: String = (0..250)
            .map(|n| format!("/f{n}<</Subtype/Type0/DescendantFonts[<</W[0 59999 500]>>]>>"))
            .collect();
        let page = "<< /Type /Page /Parent 2 0 R /Contents 4 0 R /Resources << /Font 5 0 R >> >>";
        let data = file(
            &[
                CATALOG.into(),
                TREE.into(),
                page.into(),
                stream("", HELLO),
                format!("<< {fonts} >>").into_bytes(),
            ],
            "",
        );
        let path = std::env::temp_dir().join(format!("pdf-{}-widths", std::process::id()));
        let written = std::fs::write(&path, &data);
        assert!(written.is_ok(), "the file is written");
        let most = 600 * MIB_U64;
        let room = (most + most / 8 + 32 * MIB_U64) / 1024;
        let program = std::env::current_exe().unwrap_or_default();
        for plain in [false, true] {
            let ran = Command::new("sh")
                .args(["-c", "ulimit -c 0 && ulimit -d \"$0\" && exec \"$@\""])
                .arg(room.to_string())
                .arg(&program)
                .args(["--exact", "memory::a_child_reads_the_file_it_is_given"])
                .args(["--nocapture", "--test-threads", "1"])
                .env(FILE, &path)
                .env(HELD, most.to_string())
                .env(PLAIN, plain.to_string())
                .output();
            let read = ran.is_ok_and(|ran| {
                ran.status.success()
                    && String::from_utf8_lossy(&ran.stdout).contains("pages read 1")
            });
            assert!(
                read,
                "plain {plain}: the process that reads the file ends badly"
            );
        }
        let removed = std::fs::remove_file(&path);
        assert!(removed.is_ok(), "the file is removed");
    }

    #[test]
    fn many_fonts_take_what_is_held_for_them() {
        within("fonts", listing(60_000, stream("", HELLO)), 768);
    }

    #[test]
    fn many_shown_strings_take_what_is_held_for_them() {
        within("lines", page(lines(300_000), FONT.into(), Vec::new()), 768);
    }

    #[test]
    fn many_fonts_and_many_shown_strings_take_what_is_held_for_them() {
        within("both", listing(20_000, lines(200_000)), 768);
    }

    #[test]
    fn forms_that_list_many_fonts_take_what_is_held_for_them() {
        let fonts: String = (0..8_000).map(|n| format!("/f{n}<<>>")).collect();
        let form = stream("/Subtype /Form /Resources 7 0 R", b"BT (f) Tj ET");
        let resources = format!("<< /Font << {fonts} >> >>").into_bytes();
        let page_object = "<< /Type /Page /Parent 2 0 R /Contents 4 0 R \
             /Resources << /Font 5 0 R /XObject << /X 6 0 R >> >> >>";
        let data = file(
            &[
                CATALOG.into(),
                TREE.into(),
                page_object.into(),
                stream("", &b"/X Do ".repeat(20)),
                format!("<< {fonts} >>").into_bytes(),
                form,
                resources,
            ],
            "",
        );
        within("forms", data, 768);
    }

    #[test]
    fn many_parts_of_a_page_take_what_is_held_for_them() {
        let part = flate("", &packed(b"BT (a) Tj ET", b" ", 0, b""));
        let parts: String = (0..3_000).map(|n| format!("{} 0 R ", 6 + n)).collect();
        let more = vec![part; 3_000];
        let data = page(format!("[{parts}]").into_bytes(), FONT.into(), more);
        within("parts", data, 768);
    }

    #[test]
    fn programs_of_many_fonts_take_what_is_held_for_them() {
        let fonts: String = (0..1_000)
            .map(|n| format!("/f{n} {} 0 R ", 7 + n))
            .collect();
        let program = [
            b"/Encoding 256 array\n".as_slice(),
            &b"dup 65 /A put\n".repeat(300),
        ]
        .concat();
        let page_object =
            "<< /Type /Page /Parent 2 0 R /Contents 4 0 R /Resources << /Font 5 0 R >> >>";
        let mut objects = vec![
            CATALOG.into(),
            TREE.into(),
            page_object.into(),
            stream("", HELLO),
            format!("<< {fonts} >>").into_bytes(),
            flate("", &packed(&program, b" ", 0, b"")),
        ];
        let font = "<< /Subtype /Type1 /BaseFont /Made /FontDescriptor << /FontFile 6 0 R >> >>";
        objects.extend(std::iter::repeat_n(font.as_bytes().to_vec(), 1_000));
        within("programs", file(&objects, ""), 768);
    }

    #[test]
    fn many_moves_in_a_text_array_take_what_is_held_for_them() {
        let numbers = "0 ".repeat(90_000);
        let head = format!("BT /F1 12 Tf [{numbers}] TJ ");
        let one = format!("[{numbers}] TJ ");
        let shown = packed(head.as_bytes(), one.as_bytes(), 12 * one.len(), b"ET");
        within(
            "moves",
            page(flate("", &shown), FONT.into(), Vec::new()),
            768,
        );
    }

    #[test]
    fn long_names_shown_take_what_is_held_for_them() {
        let name = format!("/{} Tj\n", "n".repeat(4000));
        let shown = packed(b"BT /F1 12 Tf ", name.as_bytes(), 3_000 * name.len(), b"ET");
        within(
            "names",
            page(flate("", &shown), FONT.into(), Vec::new()),
            768,
        );
    }

    #[test]
    fn the_strings_of_one_array_are_held_as_their_text_is_added() {
        // code 97 stands for 500 characters: each of five strings says 4 MB, and the array is one operator
        let font = "<< /Subtype /Type1 /BaseFont /Made /Encoding << /Differences [97 6 0 R] >> >>";
        let strings = format!("({}) ", "a".repeat(8_000)).repeat(5);
        let shown = format!("BT /F1 12 Tf 72 700 Td [{strings}] TJ ET");
        let data = page(
            flate("", &packed(shown.as_bytes(), b" ", 0, b"")),
            font.into(),
            vec![format!("({})", "y".repeat(500)).into_bytes()],
        );
        within("array", data, 4);
    }

    /// `data` as run-length literals
    fn run_length(data: &[u8]) -> Vec<u8> {
        let mut out: Vec<u8> = data
            .chunks(100)
            .flat_map(|run| {
                let count = u8::try_from(run.len() - 1).unwrap_or_default();
                std::iter::once(count).chain(run.iter().copied())
            })
            .collect();
        out.push(128);
        out
    }

    /// `data` as rows of one byte each under a PNG predictor, packed
    fn rows_packed(data: &[u8]) -> Vec<u8> {
        let rows: Vec<u8> = data.iter().flat_map(|&b| [0, b]).collect();
        packed(&rows, b" ", 0, b"")
    }

    /// A page that lists `count` fonts, which all name object 5 as their map of characters
    fn sharing_a_map(count: usize, map: Vec<u8>) -> Vec<u8> {
        let fonts: String = (0..count)
            .map(|n| format!("/f{n} {} 0 R ", 6 + n))
            .collect();
        let page_object = format!(
            "<< /Type /Page /Parent 2 0 R /Contents 4 0 R /Resources << /Font << {fonts} >> >> >>"
        );
        let mut objects = vec![
            CATALOG.into(),
            TREE.into(),
            page_object.into_bytes(),
            stream("", HELLO),
            map,
        ];
        let font = "<< /Subtype /Type1 /BaseFont /Made /ToUnicode 5 0 R >>";
        objects.extend(std::iter::repeat_n(font.as_bytes().to_vec(), count));
        file(&objects, "")
    }

    /// Small, so that what is kept of each font is little beside what reading it takes
    const MAP: &[u8] = b"beginbfchar\n<20> <0041>\nendbfchar";

    #[test]
    fn fonts_whose_map_goes_through_three_filters_take_what_is_held_for_them() {
        let mut data = rows_packed(&rows_packed(&run_length(MAP)));
        // and the first of them has a wrong checksum to get past
        if let Some(last) = data.last_mut() {
            *last ^= 1;
        }
        let parms = "<< /Predictor 12 /Columns 1 >>";
        let entries = format!(
            "/Filter [/FlateDecode /FlateDecode /RunLengthDecode] /DecodeParms [{parms} {parms} null]"
        );
        let map = stream(&entries, &data);
        within("filtered", sharing_a_map(6_000, map), 768);
    }

    #[test]
    fn fonts_whose_map_ends_in_a_wrong_checksum_take_what_is_held_for_them() {
        let mut data = packed(MAP, b" ", 0, b"");
        if let Some(last) = data.last_mut() {
            *last ^= 1;
        }
        within("checksum", sharing_a_map(6_000, flate("", &data)), 768);
    }

    #[test]
    fn a_long_text_for_every_code_takes_what_is_held_for_its_pieces() {
        let said = "y".repeat(1024);
        let font = format!(
            "<< /Subtype /Type1 /BaseFont /Made /Encoding << /Differences [0 {}] >> >>",
            "6 0 R ".repeat(256)
        );
        let shown = format!("BT /F1 12 Tf 72 700 Td ({}) Tj ET", "a".repeat(4_000));
        let data = page(
            flate("", &packed(shown.as_bytes(), b" ", 0, b"")),
            font.into(),
            vec![format!("({said})").into_bytes()],
        );
        // little enough that the list of the pieces doesn't fit: it is refused before it is made
        within("pieces", data, 32);
    }

    #[test]
    fn a_string_that_never_ends_takes_what_is_held_for_it() {
        let shown = packed(b"BT /F1 12 Tf (", b"x", 40 * MIB, b"");
        let data = page(flate("", &shown), FONT.into(), Vec::new());
        // the content fits and what reading the string takes beside it doesn't: refused before it is read
        within("unended", data, 48);
    }

    #[test]
    fn a_long_string_of_hex_digits_takes_what_is_held_for_it() {
        let shown = packed(b"BT /F1 12 Tf <", b"6", 40 * MIB, b"> Tj ET");
        let data = page(flate("", &shown), FONT.into(), Vec::new());
        within("hex", data, 48);
    }

    /// A page that draws a form, and 31 forms each drawn by the one before, all with `fonts`; each form's content is
    /// `body`
    fn nested(fonts: &str, body: &str) -> Vec<u8> {
        let page_object = "<< /Type /Page /Parent 2 0 R /Contents 4 0 R /Resources \
                           << /Font 5 0 R /XObject << /F0 6 0 R >> >> >>";
        let mut objects = vec![
            CATALOG.into(),
            TREE.into(),
            page_object.into(),
            stream("", b"/F0 Do"),
            format!("<< {fonts} >>").into_bytes(),
        ];
        for n in 1..=32 {
            let (inner, drawn) = match n {
                32 => (String::new(), String::new()),
                n => (
                    format!("/XObject << /F{n} {} 0 R >>", 6 + n),
                    format!(" /F{n} Do"),
                ),
            };
            let entries =
                format!("/Type /XObject /Subtype /Form /Resources << /Font 5 0 R {inner} >>");
            let content = format!("{body}{drawn}");
            objects.push(flate(&entries, &packed(content.as_bytes(), b" ", 0, b"")));
        }
        // object 38, for a name to stand for
        objects.push(FONT.into());
        file(&objects, "")
    }

    #[test]
    fn the_fonts_listed_for_forms_open_at_once_take_what_is_held_for_them() {
        let fonts: String = (0..99_000).map(|n| format!("/n{n} 38 0 R ")).collect();
        within("open-forms", nested(&fonts, "BT (a) Tj ET"), 768);
    }

    #[test]
    fn the_states_saved_in_forms_open_at_once_take_what_is_held_for_them() {
        let saved = format!("{}BT (a) Tj ET", "q ".repeat(9_999));
        within("saved", nested("", &saved), 768);
    }

    /// A file encrypted with an empty password, whose page holds `strings`
    fn encrypted(strings: &str) -> Vec<u8> {
        // revision 2: /U is the padding under the key that /O, /P and /ID give
        let encrypt = format!(
            "<< /Filter /Standard /V 1 /R 2 /P -4 /O <{}> /U <{}> >>",
            "11".repeat(32),
            "b3f1736f6153bcf281b18eddff1acd3c27bbb22553c364b49395867321f2dedf"
        );
        let page_object =
            format!("<< /Type /Page /Parent 2 0 R /Contents 4 0 R /Strings [{strings}] >>");
        file(
            &[
                CATALOG.into(),
                TREE.into(),
                page_object.into_bytes(),
                stream("", b""),
                encrypt.into_bytes(),
            ],
            "/Encrypt 5 0 R /ID [<00> <00>]",
        )
    }

    #[test]
    fn the_short_strings_of_an_encrypted_object_take_what_is_held_for_them() {
        let list = format!("[{}]", "(a)".repeat(99_000));
        within("encrypted-short", encrypted(&list.repeat(6)), 768);
    }

    #[test]
    fn a_large_map_of_characters_takes_what_is_held_for_it() {
        let filler = packed(b"beginbfchar\n<20> <0041>\n", b" ", 7 * MIB, b"\nendbfchar");
        let font = "<< /Subtype /Type1 /BaseFont /Helvetica /ToUnicode 6 0 R >>";
        let data = page(stream("", HELLO), font.into(), vec![flate("", &filler)]);
        within("map", data, 768);
    }
}

/// The cells counted for the first page in one mode: the least under which it is answered no differently
fn cells(data: &Arc<Vec<u8>>, plain: bool) -> u64 {
    let under = |cells: u64| {
        outcome(
            data,
            plain,
            &Limits {
                cells,
                ..Limits::default()
            },
        )
    };
    let whole = under(Limits::default().cells);
    let (mut low, mut high) = (0, Limits::default().cells);
    while low < high {
        let middle = low + (high - low) / 2;
        if under(middle) == whole {
            high = middle;
        } else {
            low = middle + 1;
        }
    }
    low
}

/// One page whose content is `pieces`, packed
fn shown(pieces: String) -> Vec<u8> {
    let data = packed(pieces.as_bytes(), b" ", 0, b"");
    page(flate("", &data), FONT.into(), Vec::new())
}

fn text_object(one: &str, n: usize) -> String {
    format!("BT /F1 12 Tf 72 700 Td {} ET", one.repeat(n))
}

/// A kind of file: its name, how one of a size is made, and the smaller size tried
type Kind = (&'static str, fn(usize) -> Vec<u8>, usize);

/// Each kind of content or file, made with `n` of what it is made of
fn kinds() -> Vec<Kind> {
    vec![
        ("strings", |n| shown(text_object("(ab) Tj ", n)), 2000),
        ("lines", |n| shown(text_object("(a) ' ", n)), 1000),
        ("moves", |n| shown(text_object("1 0 Td (a) Tj ", n)), 1000),
        (
            "states",
            |n| shown(text_object("q BT (a) Tj ET Q ", n)),
            1000,
        ),
        (
            "numbers after a long string",
            |n| {
                shown(text_object(
                    &format!("[({}) {}] TJ ", "a".repeat(n), "0 ".repeat(n)),
                    1,
                ))
            },
            4000,
        ),
        (
            "images ended by a space",
            |n| shown("BI /W 1 /H 1 ID x EI ".repeat(n)),
            500,
        ),
        (
            "images with hex data",
            |n| shown("BI /F /AHx ID 00> EI ".repeat(n)),
            500,
        ),
        (
            "images without their mark",
            |n| shown("BI /F /AHx ID  EI ".repeat(n)),
            500,
        ),
        (
            "run length images and a mark far off",
            |n| shown(format!("{}\u{80}", "BI /F /RL ID  EI ".repeat(n))),
            2000,
        ),
        (
            "base 85 images and a mark far off",
            |n| shown(format!("{}~> EI ", "BI /F /A85 ID  EI ".repeat(n))),
            2000,
        ),
        (
            "comments",
            |n| shown(format!("{}{}", "%\n".repeat(n), text_object("(a) Tj ", 1))),
            4000,
        ),
        (
            "parts of a page",
            |n| {
                let parts = format!("[{}]", "6 0 R ".repeat(n)).into_bytes();
                page(
                    parts,
                    FONT.into(),
                    vec![flate("", &packed(b"BT ET", b" ", 0, b""))],
                )
            },
            500,
        ),
        (
            "fonts",
            |n| {
                let fonts: String = (0..n).map(|i| format!("/f{i}<<>>")).collect();
                let page_object = format!(
                    "<< /Type /Page /Parent 2 0 R /Contents 4 0 R /Resources << /Font << {fonts} >> >> >>"
                );
                file(
                    &[
                        CATALOG.into(),
                        TREE.into(),
                        page_object.into_bytes(),
                        stream("", HELLO),
                    ],
                    "",
                )
            },
            500,
        ),
        (
            "rows of one byte under a predictor",
            |n| {
                let said = text_object("(a) Tj ", n);
                let rows: Vec<u8> = said.bytes().flat_map(|b| [0, b]).collect();
                let parms = "/DecodeParms << /Predictor 12 /Columns 1 >>";
                let data = packed(&rows, b" ", 0, b"");
                page(flate(parms, &data), FONT.into(), Vec::new())
            },
            1000,
        ),
        (
            "content in runs of one byte",
            |n| {
                let said = text_object("(a) Tj ", n);
                let mut runs: Vec<u8> = said.bytes().flat_map(|b| [0, b]).collect();
                runs.push(128);
                let data = stream("/Filter /RunLengthDecode", &runs);
                page(data, FONT.into(), Vec::new())
            },
            1000,
        ),
        (
            "content in hex digits",
            |n| {
                let said = text_object("(a) Tj ", n);
                let digits: String = said.bytes().map(|b| format!("{b:02x}")).collect();
                let data = stream("/Filter /ASCIIHexDecode", digits.as_bytes());
                page(data, FONT.into(), Vec::new())
            },
            1000,
        ),
        (
            "long strings shown",
            |n| {
                let string = format!("({}) Tj ", "a".repeat(2000));
                shown(text_object(&string, n))
            },
            20,
        ),
        (
            "empty strings",
            |n| shown(text_object("() Tj () ' ", n)),
            1000,
        ),
        ("rises", |n| shown(text_object("9 Ts (a) Tj ", n)), 1000),
        (
            "numbers of many figures, as numbers and as strings",
            |n| {
                // halfway between two floats, as near as their figures say
                let one = "(4.388900217535100719975E304) Tc \
                           0.000000000000000000000000000000000000004388900217535100102927 Tw (a) Tj ";
                shown(text_object(one, n))
            },
            500,
        ),
        (
            "matrices",
            |n| shown("q 1 0 0 1 0 0 cm BT /F1 12 Tf (a) Tj ET Q ".repeat(n)),
            1000,
        ),
        (
            "a text array shown again and again",
            |n| {
                let one = format!("[{}] TJ ", "() ".repeat(500));
                shown(text_object(&one, n))
            },
            20,
        ),
        (
            "marked content under names of high bytes",
            |n| shown("/\u{e9}\u{e9} BMC EMC ".repeat(n)),
            1000,
        ),
        (
            "dictionaries in one another",
            |n| {
                let one = format!("{}0{} x ", "<</a ".repeat(40), ">>".repeat(40));
                shown(one.repeat(n))
            },
            50,
        ),
    ]
}

#[test]
fn twice_the_input_costs_about_twice_the_cells() {
    let mut wrong = Vec::new();
    for (name, made, n) in kinds() {
        let (once, twice) = (Arc::new(made(n)), Arc::new(made(2 * n)));
        for plain in [false, true] {
            let (a, b) = (cells(&once, plain), cells(&twice, plain));
            if a == 0 || b > 2 * a + 1000 || a >= Limits::default().cells / 2 {
                wrong.push(format!("{name}, plain {plain}: {a} then {b}"));
            }
        }
    }
    assert!(wrong.is_empty(), "{wrong:#?}");
}
