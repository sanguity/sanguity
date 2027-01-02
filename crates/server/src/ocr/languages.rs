//! Tesseract's languages: English, which comes with the program, and the files an admin adds
//!
//! A language file is a stranger's. Tesseract applies its own settings, its part 0, each time it starts, and a setting
//! can name a file it then writes: only settings of recognition that name no path are kept, before it is first tried.

use std::borrow::Cow;
use std::fmt;
use std::fs::{self, File};
use std::io::{self, ErrorKind, Read, Seek, SeekFrom, Write};
use std::path::{Path, PathBuf};
use std::time::Duration;

use pycompat::text::{is_space, strip};
use store::files::{make_folders, new_private};
use vault::base::decode_strict;

use super::picture::Page;
use super::program::{Failed, Places, Tesseract, Ticks, Turn};

/// The most bytes of a language file: tessdata_fast's are 1 to 13 MB, tessdata's largest about 50
pub const MAX_BYTES: usize = 64 << 20;
/// The most bytes of the settings a language file in use has
const MAX_CONFIG: u64 = 65536;
/// The most parts a language file has
const MAX_PARTS: usize = 64;
/// What a language file is first tried with is given this long
const TRIAL: Duration = Duration::from_secs(60);
const ENDING: &str = ".traineddata";

/// "Scanned letter about zinnwaldite", a line of text as a PNG, in base64: what a language is first tried on
const SAMPLE: &str = concat!(
    "iVBORw0KGgoAAAANSUhEUgAAAggAAAA8AQAAAAAr839cAAACfUlEQVRIx+3VPW7bMBQA4CczMDMYYscOgomiF3A3D0IItBdxe4Jk",
    "01BUChSYS4FciY6A6hoUdAGNGgS9PlKJIykBMgToUEhcLJP8ZL4fGfC9FyzCIizCIvzvQiZH9zXq5xv98lOn+n06E3oQ7xb4XBBi",
    "vK+aC0k6FTqZvy2UIyF+IajibQFHgmrnQvpuQdWNMOKShpX2M2oTAzNXH9DyjLe8aLLUBCVNh1JoiK9W8WEbzAS/FmgYbhjqbAMs",
    "CwENy1jDHgWaXm/FEaIY4kME6UQQbi0HRvt4RgKQAIMQ2OBJYLDa8hCiPQkfZwJgXnDNClbwnOd4FFyEYs3p21t7skVDcchLNx3y",
    "zTbaJXFynahZRelalLzghaCBR6lFKI8CdZ03ReMF7adJUNGuI6FT06rmusLS7Za1E1QpQvWHSr3WT4Lw0xsu0Qs3/VRo2T323C2B",
    "lazxCHQKWJPAdFu230joB+H3SrbRJ6qoa5gKGFAsnfAAQMIdMLEhCy0J2gud9MLdVwleOIAcCy2eBMIrQnYWWvUoxK8LaSUwcEse",
    "ZO8EhWKjehLqs5B6IfsRcy98n9YkCffVcFCJLg4khE7QFMmydZFshkCbQ6yiLyTcvBC0HQ46zqZEcc6mfRTsPn0tm5066Qfa5fe7",
    "ijoLRU71VNgKT09C8muoqJmwYrd56LPJ6MLjmrK5pmxqlp2MOZkKMx+mwjY/99FuR8JuVpPUTxD4UA19IRj1BUUSXF9YsOmzABfU",
    "F8msLxAE9aYXjPC9KRnLthINuN60l2ehanq4oN5MIpi+q41qpfGvkUY19PNsmueWHmKvO9GJVjajBzKNjAqMLf96i7AIi/BPhL85",
    "jx5ryL0YWwAAAABJRU5ErkJggg==",
);

/// tessdata_fast's languages offered for download, by the name people know them by, as 0.4.2 lists them
pub const NAMES: &[(&str, &str)] = &[
    ("afr", "Afrikaans"),
    ("ara", "Arabic"),
    ("aze", "Azerbaijani"),
    ("bel", "Belarusian"),
    ("ben", "Bengali"),
    ("bos", "Bosnian"),
    ("bul", "Bulgarian"),
    ("cat", "Catalan"),
    ("ces", "Czech"),
    ("chi_sim", "Chinese (simplified)"),
    ("chi_tra", "Chinese (traditional)"),
    ("cym", "Welsh"),
    ("dan", "Danish"),
    ("deu", "German"),
    ("ell", "Greek"),
    ("epo", "Esperanto"),
    ("est", "Estonian"),
    ("eus", "Basque"),
    ("fas", "Persian"),
    ("fil", "Filipino"),
    ("fin", "Finnish"),
    ("fra", "French"),
    ("gle", "Irish"),
    ("glg", "Galician"),
    ("guj", "Gujarati"),
    ("hat", "Haitian Creole"),
    ("heb", "Hebrew"),
    ("hin", "Hindi"),
    ("hrv", "Croatian"),
    ("hun", "Hungarian"),
    ("hye", "Armenian"),
    ("ind", "Indonesian"),
    ("isl", "Icelandic"),
    ("ita", "Italian"),
    ("jpn", "Japanese"),
    ("kan", "Kannada"),
    ("kat", "Georgian"),
    ("kaz", "Kazakh"),
    ("khm", "Khmer"),
    ("kor", "Korean"),
    ("lao", "Lao"),
    ("lat", "Latin"),
    ("lav", "Latvian"),
    ("lit", "Lithuanian"),
    ("mal", "Malayalam"),
    ("mar", "Marathi"),
    ("mkd", "Macedonian"),
    ("mlt", "Maltese"),
    ("msa", "Malay"),
    ("mya", "Burmese"),
    ("nep", "Nepali"),
    ("nld", "Dutch"),
    ("nor", "Norwegian"),
    ("pan", "Punjabi"),
    ("pol", "Polish"),
    ("por", "Portuguese"),
    ("pus", "Pashto"),
    ("ron", "Romanian"),
    ("rus", "Russian"),
    ("sin", "Sinhala"),
    ("slk", "Slovak"),
    ("slv", "Slovenian"),
    ("spa", "Spanish"),
    ("sqi", "Albanian"),
    ("srp", "Serbian (Cyrillic)"),
    ("srp_latn", "Serbian (Latin)"),
    ("swa", "Swahili"),
    ("swe", "Swedish"),
    ("tam", "Tamil"),
    ("tel", "Telugu"),
    ("tgk", "Tajik"),
    ("tha", "Thai"),
    ("tir", "Tigrinya"),
    ("tur", "Turkish"),
    ("uig", "Uyghur"),
    ("ukr", "Ukrainian"),
    ("urd", "Urdu"),
    ("uzb", "Uzbek"),
    ("vie", "Vietnamese"),
    ("yid", "Yiddish"),
    ("yor", "Yoruba"),
];

/// A language file's name without its ending: 3 to 16 small letters or `_`
#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub struct Code(Cow<'static, str>);

impl Code {
    pub const ENGLISH: Code = Code(Cow::Borrowed("eng"));

    pub fn parse(text: &str) -> Option<Code> {
        let fits =
            (3..=16).contains(&text.len()) && text.bytes().all(|b| matches!(b, b'a'..=b'z' | b'_'));
        fits.then(|| Code(text.to_owned().into()))
    }

    pub fn as_str(&self) -> &str {
        &self.0
    }

    /// Its file's name
    pub fn file(&self) -> String {
        format!("{}{ENDING}", self.0)
    }

    /// The name people know it by, or the code itself
    pub fn name(&self) -> &str {
        if *self == Code::ENGLISH {
            return "English";
        }
        NAMES
            .iter()
            .find(|(code, _)| *code == self.0)
            .map_or(&self.0, |(_, name)| name)
    }
}

/// Where a language's file is
pub fn file_of(places: &Places, code: &Code) -> PathBuf {
    let folder = if *code == Code::ENGLISH {
        &places.english
    } else {
        &places.added
    };
    folder.join(code.file())
}

/// A language there is
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Language {
    pub code: Code,
    pub built_in: bool,
    /// Its file's bytes; None for the one that is built in
    pub size: Option<u64>,
}

/// Why a language file wasn't added
#[derive(Debug)]
pub enum LanguageError {
    Name,
    English,
    Orientation,
    TooBig,
    NotOne,
    NoTesseract,
    Unusable,
    /// The file couldn't be written: no answer of 0.4.2's, which fails there
    Disk,
}

/// In 0.4.2's words
impl fmt::Display for LanguageError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(match self {
            LanguageError::Name => {
                "A language file is named for its language's code, then .traineddata (deu.traineddata, \
                 chi_sim.traineddata): 3 to 16 small letters or _."
            }
            LanguageError::English => "English is built in already.",
            LanguageError::Orientation => {
                "osd.traineddata finds a page's orientation, not a language's words, so it isn't used here."
            }
            LanguageError::TooBig => "A language file can be at most 64 MB.",
            LanguageError::NotOne => {
                "That isn't a Tesseract language file (.traineddata), so it wasn't added."
            }
            LanguageError::NoTesseract => {
                "This server has no Tesseract to try it with, so it wasn't added."
            }
            LanguageError::Unusable => {
                "Tesseract couldn't use it as a language file, so it wasn't added."
            }
            LanguageError::Disk => "The file couldn't be written, so it wasn't added.",
        })
    }
}

impl std::error::Error for LanguageError {}

/// The language code a file's name gives
fn code_of(name: &str) -> Result<Code, LanguageError> {
    let code = name.strip_suffix(ENDING).and_then(Code::parse);
    match code.ok_or(LanguageError::Name)? {
        code if code == Code::ENGLISH => Err(LanguageError::English),
        code if code.as_str() == "osd" => Err(LanguageError::Orientation),
        code => Ok(code),
    }
}

/// English, then each language file an admin added, by its name
pub fn list(added: &Path) -> Vec<Language> {
    let mut found = vec![Language {
        code: Code::ENGLISH,
        built_in: true,
        size: None,
    }];
    let Ok(listed) = fs::read_dir(added) else {
        return found;
    };
    let mut there: Vec<Language> = listed
        .filter_map(Result::ok)
        .filter_map(|entry| {
            let code = code_of(entry.file_name().to_str()?).ok()?; // weakened: a file that is no language's isn't listed
            // of the name itself: a link is not followed, nor listed
            let about = entry.metadata().ok()?; // weakened: one that went meanwhile isn't listed
            about.is_file().then_some(Language {
                code,
                built_in: false,
                size: Some(about.len()),
            })
        })
        .collect();
    there.sort_by(|a, b| a.code.cmp(&b.code));
    found.append(&mut there);
    found
}

/// Where each part of a language file starts, as its head says: a count, then a place for each, -1 for one that isn't
/// there. None where it isn't shaped as a language file is. `head` has as much of the file as there is, up to
/// [`HEAD`]
fn starts(head: &[u8], size: u64) -> Option<Vec<Option<u64>>> {
    let (count, rest) = head.split_first_chunk::<4>()?;
    let count = usize::try_from(i32::from_le_bytes(*count)).ok()?; // weakened: a count below 0 is no language file's
    let (places, _) = rest.as_chunks::<8>();
    // no more of them than a head holds
    let places = places.get(..count)?;
    let first = u64::try_from(4 + 8 * count).ok()?; // weakened: 516 at most, so it always fits
    let mut last = first;
    let mut starts = Vec::with_capacity(count);
    for place in places {
        let place = i64::from_le_bytes(*place);
        if place == -1 {
            starts.push(None);
            continue;
        }
        // inside the file, and none before the last
        let place = u64::try_from(place)
            .ok()
            .filter(|p| (last..size).contains(p))?;
        last = place;
        starts.push(Some(place));
    }
    starts.iter().any(Option::is_some).then_some(starts)
}

/// The longest head a language file has
const HEAD: usize = 4 + 8 * MAX_PARTS;

/// What sets off a path in a setting's value, or the line from the next
fn in_no_value(c: char) -> bool {
    matches!(c, '/' | '\\' | '\0'..='\x1f' | '\x7f')
}

/// Whether a setting is one of recognition, and not one that writes or shows anything
fn is_kept(setting: &str) -> bool {
    const KEPT: [&str; 7] = [
        "preserve_interword_spaces",
        "tessedit_ocr_engine_mode",
        "tessedit_char_blacklist",
        "tessedit_char_whitelist",
        "pageseg_devanagari_split_strategy",
        "segment_nonalphabetic_script",
        "merge_fragments_in_matrix",
    ];
    const KINDS: [&str; 9] = [
        "tosp",
        "classify",
        "textord",
        "language_model",
        "chop",
        "wordrec",
        "segsearch",
        "edges",
        "lstm",
    ];
    const NEVER: [&str; 12] = [
        "file", "debug", "write", "dir", "path", "output", "print", "display", "show", "save",
        "dump", "log",
    ];
    let of_a_kind = KINDS.iter().any(|kind| {
        setting
            .strip_prefix(kind)
            .and_then(|rest| rest.strip_prefix('_'))
            .is_some_and(|rest| {
                !rest.is_empty()
                    && rest
                        .bytes()
                        .all(|b| matches!(b, b'a'..=b'z' | b'0'..=b'9' | b'_'))
            })
    });
    (KEPT.contains(&setting) || of_a_kind) && !NEVER.iter().any(|never| setting.contains(never))
}

/// Of a language file's settings those that are kept, each on a line of its own
fn safe_config(raw: &[u8]) -> Vec<u8> {
    // where Python's `splitlines` ends a line
    let ends = |c| {
        matches!(
            c,
            '\n'..='\r' | '\x1c'..='\x1e' | '\u{85}' | '\u{2028}' | '\u{2029}'
        )
    };
    let mut kept = String::new();
    for line in String::from_utf8_lossy(raw).split(ends) {
        let Some((setting, value)) = strip(line).split_once(is_space) else {
            continue;
        };
        let value = strip(value);
        if is_kept(setting) && !value.contains(in_no_value) {
            kept.extend([setting, " ", value, "\n"]);
        }
    }
    kept.into_bytes()
}

/// Whether the language file there has no settings, or only those that are kept. One put in the folder some other way
/// isn't used until it is added
pub fn config_ok(file: &Path) -> bool {
    // one that can't be read isn't used
    only_kept(file).unwrap_or(false)
}

fn only_kept(path: &Path) -> io::Result<bool> {
    let about = fs::metadata(path)?;
    if !about.is_file() {
        return Ok(false);
    }
    let mut file = File::open(path)?;
    let mut head = Vec::new();
    (&file)
        .take(u64::try_from(HEAD).unwrap_or(u64::MAX))
        .read_to_end(&mut head)?;
    let Some(starts) = starts(&head, about.len()) else {
        return Ok(false);
    };
    let Some(&Some(start)) = starts.first() else {
        return Ok(true);
    };
    let end = starts.iter().skip(1).flatten().next().copied();
    let length = end.unwrap_or(about.len()).saturating_sub(start);
    if length > MAX_CONFIG {
        return Ok(false);
    }
    let mut config = Vec::new();
    file.seek(SeekFrom::Start(start))?;
    file.take(length).read_to_end(&mut config)?;
    Ok(safe_config(&config) == config)
}

/// A language file that may be tried: its name and shape are right, and its settings are those that are kept
pub struct Checked<'a> {
    pub code: Code,
    /// Its head, and its settings where the file had any
    head: Vec<u8>,
    /// The rest of it, as it came
    rest: &'a [u8],
}

impl Checked<'_> {
    pub fn write_to(&self, to: &mut impl Write) -> io::Result<()> {
        to.write_all(&self.head)?;
        to.write_all(self.rest)
    }
}

/// Holds a language file of this name to what is taken
pub fn check<'a>(name: &str, bytes: &'a [u8]) -> Result<Checked<'a>, LanguageError> {
    let code = code_of(name)?;
    if bytes.len() > MAX_BYTES {
        return Err(LanguageError::TooBig);
    }
    let (head, rest) = cleaned(bytes).ok_or(LanguageError::NotOne)?;
    Ok(Checked { code, head, rest })
}

/// A language file with only the settings that are kept, in two pieces; None where it isn't shaped as one
fn cleaned(bytes: &[u8]) -> Option<(Vec<u8>, &[u8])> {
    let size = u64::try_from(bytes.len()).ok()?; // weakened: a length always fits
    let starts = starts(bytes.get(..HEAD).unwrap_or(bytes), size)?;
    let Some(&Some(config)) = starts.first() else {
        return Some((Vec::new(), bytes));
    };
    // the parts are in their order, so its settings come first, and the others stay as they are, side by side
    let after = starts
        .iter()
        .skip(1)
        .flatten()
        .next()
        .copied()
        .unwrap_or(size);
    let place = |at: u64| usize::try_from(at).ok(); // weakened: a place inside the bytes always fits
    let kept = safe_config(bytes.get(place(config)?..place(after)?)?);
    let rest = bytes.get(place(after)?..)?;

    let table = 4 + 8 * starts.len();
    let mut head = Vec::with_capacity(table + kept.len());
    head.extend(i32::try_from(starts.len()).ok()?.to_le_bytes());
    let first = i64::try_from(table + kept.len()).ok()?;
    for (part, start) in starts.iter().enumerate() {
        let start = match start {
            Some(_) if part == 0 && kept.is_empty() => -1,
            Some(_) if part == 0 => i64::try_from(table).ok()?,
            Some(start) => first + i64::try_from(start.checked_sub(after)?).ok()?,
            None => -1,
        };
        head.extend(start.to_le_bytes());
    }
    head.extend(kept);
    Some((head, rest))
}

/// A file being added, beside its place. It goes as this is dropped, unless it was moved there
struct Temporary(PathBuf);

impl Drop for Temporary {
    fn drop(&mut self) {
        if fs::remove_file(&self.0).is_err() {
            // it was moved to its place
        }
    }
}

/// Adds a language file of this name: it is checked, its settings cut to those that are kept, written beside its place,
/// tried by `tesseract` on a line of text, and moved there. What was there by that name is replaced, and stays where
/// anything fails
pub fn put(
    name: &str,
    bytes: &[u8],
    tesseract: Option<&Tesseract>,
    ticks: &Ticks,
) -> Result<Language, LanguageError> {
    let checked = check(name, bytes)?;
    let tesseract = tesseract.ok_or(LanguageError::NoTesseract)?;
    let added = &tesseract.places().added;
    make_folders(added).map_err(|_| LanguageError::Disk)?;
    let mut random = [0; 8];
    getrandom::fill(&mut random).map_err(|_| LanguageError::Disk)?;
    let beside = added.join(format!(".added-{:016x}.tmp", u64::from_ne_bytes(random)));
    let mut file = new_private(&beside).map_err(|_| LanguageError::Disk)?;
    let beside = Temporary(beside);
    let written = checked.write_to(&mut file).and_then(|()| file.sync_all());
    let size = written
        .and_then(|()| file.metadata())
        .map(|about| about.len());
    let size = size.map_err(|_| LanguageError::Disk)?;
    drop(file);
    tried(tesseract, &checked.code, &beside.0, ticks)?;
    fs::rename(&beside.0, added.join(checked.code.file())).map_err(|_| LanguageError::Disk)?;
    Ok(Language {
        code: checked.code,
        built_in: false,
        size: Some(size),
    })
}

/// Tesseract reads the file once, on the sample: one it can't use isn't kept
fn tried(
    tesseract: &Tesseract,
    code: &Code,
    file: &Path,
    ticks: &Ticks,
) -> Result<(), LanguageError> {
    let sample = decode_strict(SAMPLE.as_bytes()).ok_or(LanguageError::Unusable)?;
    let page = Page::one(sample, None).map_err(|_| LanguageError::Unusable)?;
    let turn = Turn {
        until: ticks().checked_add(TRIAL).ok_or(LanguageError::Unusable)?,
        ticks,
        stop: &|| false,
    };
    match tesseract.text_with(&page, &[(code, file.to_owned())], &turn) {
        Ok(_) => Ok(()),
        Err(Failed::NoFolder) => Err(LanguageError::Disk),
        Err(Failed::OutOfTime | Failed::Unreadable | Failed::TooMuch | Failed::Stopped) => {
            Err(LanguageError::Unusable)
        }
    }
}

/// Removes an added language. False where there was none; the caller takes it out of those in use
pub fn remove(added: &Path, code: &str) -> io::Result<bool> {
    let Some(code) = Code::parse(code).filter(|code| *code != Code::ENGLISH) else {
        return Ok(false);
    };
    match fs::remove_file(added.join(code.file())) {
        Ok(()) => Ok(true),
        Err(error) if error.kind() == ErrorKind::NotFound => Ok(false),
        Err(error) => Err(error),
    }
}
