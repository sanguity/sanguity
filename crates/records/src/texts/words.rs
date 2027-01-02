//! Words put plainly: a record's text, HTML among it, as the words in it, and the days and times of a sentence
//! (server/plainwords.py)

use pycompat::date::{Date, DateTime};
use pycompat::json::Value;
use pycompat::number::format_fixed;
use pycompat::text::{first, is_space, join_words, lower, strip};

use crate::read::html::unescape;

/// The most characters of HTML read for its words
pub const HTML_MOST: usize = 1_000_000;
pub const CUT_SAID: &str = "There's more of this than what's shown here.";

/// HTML's spaces: what ends a tag's name and stands between its attributes
fn html_space(c: char) -> bool {
    matches!(c, '\t' | '\n' | '\r' | '\u{c}' | ' ')
}

/// How many bytes of `text` from its start fit
fn run(text: &str, fits: impl Fn(char) -> bool) -> usize {
    text.find(|c| !fits(c)).unwrap_or(text.len())
}

fn after(text: &str, at: usize) -> &str {
    text.get(at..).unwrap_or_default()
}

/// An attribute's `=` and value, where one follows its name: the bytes they take. A quoted value that is never closed
/// is none, and what follows its `=` is read as the next attribute.
fn value_end(rest: &str) -> Option<usize> {
    let equals = run(rest, html_space);
    after(rest, equals).strip_prefix('=')?;
    let from = equals + 1 + run(after(rest, equals + 1), html_space);
    let value = after(rest, from);
    match value.chars().next() {
        Some(quote @ ('\'' | '"')) => match after(value, 1).find(quote) {
            Some(end) => Some(from + end + 2),
            // one space after the "=" is given back, and the value is empty
            None => (from > equals + 1).then(|| from - 1),
        },
        _ => Some(from + run(value, |c| c != '>' && !html_space(c))),
    }
}

/// What a tag holds after its name, as `attrfind_tolerant` and `locatetagend` read it: attributes one after another,
/// each starting only after a quote, a space or a "/"; `stop_before_close`: a "/" before ">" is not passed over. The
/// bytes of `tag` up to where no more is read.
fn attributes(tag: &str, mut at: usize, stop_before_close: bool) -> usize {
    loop {
        let before = tag.get(..at).and_then(|t| t.chars().next_back());
        if !before.is_some_and(|c| matches!(c, '\'' | '"' | '/') || html_space(c)) {
            return at;
        }
        let rest = after(tag, at);
        let Some(opens) = rest
            .chars()
            .next()
            .filter(|&c| !matches!(c, '/' | '>') && !html_space(c))
        else {
            return at;
        };
        let more = after(rest, opens.len_utf8());
        at += opens.len_utf8() + run(more, |c| !matches!(c, '/' | '=' | '>') && !html_space(c));
        at += value_end(after(tag, at)).unwrap_or(0);
        loop {
            match after(tag, at).chars().next() {
                Some(c) if html_space(c) => at += 1,
                Some('/') if !(stop_before_close && after(tag, at + 1).starts_with('>')) => at += 1,
                _ => break,
            }
        }
    }
}

/// A tag's name, and the spaces and lone "/"s after it: its lower-case name and where its attributes start
fn tag_name(tag: &str, mut at: usize) -> (String, usize) {
    let name = after(tag, at);
    let length = run(name, |c| !matches!(c, '/' | '>') && !html_space(c));
    let name = lower(name.get(..length).unwrap_or_default());
    at += length;
    loop {
        match after(tag, at).chars().next() {
            Some(c) if html_space(c) => at += 1,
            Some('/') if !after(tag, at + 1).starts_with('>') => at += 1,
            _ => return (name, at),
        }
    }
}

/// Where a tag that starts at `from` ends, after its ">"; none where it has none
fn tag_end(tag: &str, from: usize) -> Option<usize> {
    let name = run(after(tag, from), |c| {
        !matches!(c, '/' | '>') && !html_space(c)
    });
    let mut at = from + name;
    at += run(after(tag, at), |c| c == '/' || html_space(c));
    at = attributes(tag, at, false);
    after(tag, at).starts_with('>').then_some(at + 1)
}

const BLOCKS: &str = "address article aside blockquote br dd div dl dt fieldset footer form h1 h2 h3 h4 h5 h6 header \
                      hr li main nav ol p pre section table tr ul";
/// What is inside these isn't said (one left open hides what follows in a browser too: no other tag may)
const UNSAID: [&str; 4] = ["script", "style", "template", "title"];
const RAW: [&str; 7] = [
    "script",
    "style",
    "xmp",
    "iframe",
    "noembed",
    "noframes",
    "plaintext",
];

fn is_block(tag: &str) -> bool {
    BLOCKS.split(' ').any(|block| block == tag)
}

/// The words of some HTML as its parser comes on them
#[derive(Default)]
struct Reader {
    out: String,
    off: usize,
}

impl Reader {
    fn data(&mut self, data: &str) {
        if self.off == 0 {
            self.out
                .extend(data.chars().map(|c| if is_space(c) { ' ' } else { c }));
        }
    }

    fn start(&mut self, tag: &str) {
        if UNSAID.contains(&tag) {
            self.off += 1;
        } else if is_block(tag) {
            self.out.push('\n');
        } else if tag == "td" || tag == "th" {
            self.out.push(' ');
        }
    }

    fn end(&mut self, tag: &str) {
        if UNSAID.contains(&tag) {
            self.off = self.off.saturating_sub(1);
        } else if is_block(tag) {
            self.out.push('\n');
        }
    }
}

/// An element whose content is text: where its end tag starts, and whether references in it are read
struct Content {
    element: String,
    references: bool,
}

impl Content {
    fn end(&self, html: &str, from: usize) -> usize {
        if self.element == "plaintext" {
            return html.len();
        }
        let mut at = from;
        while let Some(found) = after(html, at).find("</") {
            at += found;
            let name = after(html, at + 2);
            let same = name
                .get(..self.element.len())
                .is_some_and(|n| n.eq_ignore_ascii_case(&self.element));
            let closed = after(name, self.element.len())
                .starts_with(|c| matches!(c, '/' | '>') || html_space(c));
            if same && closed {
                return at;
            }
            at += 2;
        }
        html.len()
    }
}

/// Where the construct at `at`, a "<", ends; none where it is never closed, which ends the reading
fn construct(
    html: &str,
    at: usize,
    reader: &mut Reader,
    content: &mut Option<Content>,
) -> Option<usize> {
    let rest = after(html, at);
    let found = |from: usize, end: &str| {
        let found = after(rest, from).find(end)?;
        Some(at + from + found + end.len())
    };
    let letter = |n| after(rest, n).starts_with(|c: char| c.is_ascii_alphabetic());
    if letter(1) {
        let end = tag_end(rest, 1)?;
        let tag = rest.get(..end).unwrap_or_default();
        let (name, from) = tag_name(tag, 1);
        let read = attributes(tag, from, true);
        match strip(after(tag, read)) {
            ">" => {
                reader.start(&name);
                let references = matches!(name.as_str(), "textarea" | "title");
                if references || RAW.contains(&name.as_str()) {
                    *content = Some(Content {
                        element: name,
                        references,
                    });
                }
            }
            "/>" => {
                if is_block(&name) {
                    reader.out.push('\n');
                }
            }
            _ => reader.data(tag),
        }
        return Some(at + end);
    }
    if rest.starts_with("</") {
        rest.find('>')?;
        if !letter(2) {
            // "</>" is nothing, and any other such a comment
            return found(2, ">");
        }
        let end = tag_end(rest, 2)?;
        reader.end(&tag_name(rest, 2).0);
        *content = None;
        return Some(at + end);
    }
    if rest.starts_with("<!--") {
        // the first "-->" or "--!>", whatever "-" stands before it
        let closed = after(rest, 4).match_indices('-').find_map(|(n, _)| {
            let close = after(rest, 4 + n).strip_prefix("--")?;
            let close = close.strip_prefix('!').unwrap_or(close);
            close.starts_with('>').then(|| rest.len() - close.len() + 1)
        });
        return closed
            .or_else(|| {
                // "<!-->" and "<!--->" close at once
                let end = after(rest, 4);
                let close = end.strip_prefix('-').unwrap_or(end);
                close.starts_with('>').then(|| rest.len() - close.len() + 1)
            })
            .map(|end| at + end);
    }
    if rest.starts_with("<?") {
        return found(2, ">");
    }
    if rest.starts_with("<![CDATA[") {
        return found(9, "]]>");
    }
    if rest
        .get(..9)
        .is_some_and(|d| d.eq_ignore_ascii_case("<!doctype"))
    {
        return found(9, ">");
    }
    if rest.starts_with("<![") {
        return found(3, ">");
    }
    if rest.starts_with("<!") {
        return found(2, ">");
    }
    reader.data("<");
    Some(at + 1)
}

/// `html.parser.HTMLParser`, given the whole text and closed, as the image's Python (3.12.16) runs it: each byte is
/// passed once
fn parse(html: &str, reader: &mut Reader) {
    let mut content: Option<Content> = None;
    let mut at = 0;
    while at < html.len() {
        let next = match &content {
            Some(content) => content.end(html, at),
            None => after(html, at).find('<').map_or(html.len(), |n| at + n),
        };
        if content.is_some() && next == html.len() {
            break;
        }
        if at < next {
            let data = html.get(at..next).unwrap_or_default();
            match &content {
                Some(content) if !content.references => reader.data(data),
                _ => reader.data(&unescape(data)),
            }
        }
        at = next;
        if at == html.len() {
            break;
        }
        match construct(html, at, reader, &mut content) {
            Some(end) => at = end,
            None => {
                // "</" alone at the end is said
                if after(html, at) == "</" {
                    reader.data("</");
                }
                at = html.len();
            }
        }
    }
    if at < html.len() {
        let data = after(html, at);
        match &content {
            Some(content) if !content.references => reader.data(data),
            _ => reader.data(&unescape(data)),
        }
    }
}

/// A picture or a file kept in the HTML itself, from its quote to the same one: the bytes it takes, where one starts
fn kept(text: &str) -> Option<usize> {
    let quote = text.chars().next()?;
    let mut rest = after(text, 1);
    rest = rest
        .get(..5)
        .filter(|data| data.eq_ignore_ascii_case("data:"))
        .and_then(|_| rest.get(5..))?;
    let kind = |c: char| pycompat::text::is_word(c) || matches!(c, '.' | '+' | '-');
    let first = run(rest, kind);
    rest = after(rest, first).strip_prefix('/').filter(|_| first > 0)?;
    let second = run(rest, kind);
    rest = after(rest, second)
        .strip_prefix([';', ','])
        .filter(|_| second > 0)?;
    rest = after(rest, run(rest, |c| !matches!(c, '"' | '\'' | '<' | '>')));
    let rest = rest.strip_prefix(quote)?;
    Some(text.len() - rest.len())
}

/// The text with each kept picture or file left empty
fn emptied(text: &str) -> String {
    let mut out = String::new();
    let mut copied = 0;
    let mut from = 0;
    while let Some(found) = after(text, from).find(['"', '\'']) {
        let at = from + found;
        match kept(after(text, at)) {
            Some(length) => {
                out.push_str(text.get(copied..at).unwrap_or_default());
                out.push_str("\"\"");
                (copied, from) = (at + length, at + length);
            }
            None => from = at + 1,
        }
    }
    out.push_str(after(text, copied));
    out
}

/// The words of some HTML: a line for each block, no tag, no address
pub fn read_html(text: &str) -> String {
    let long = |text: &str| text.chars().nth(HTML_MOST).is_some();
    let text = if long(text) {
        emptied(text).into()
    } else {
        std::borrow::Cow::Borrowed(text)
    };
    let mut reader = Reader::default();
    parse(first(&text, HTML_MOST), &mut reader);
    let lines = reader.out.split('\n').map(join_words);
    let mut lines: Vec<String> = lines.filter(|line| !line.is_empty()).collect();
    if long(&text) {
        lines.push(CUT_SAID.to_owned());
    }
    lines.join("\n")
}

/// A character as a pattern that ignores case takes an ASCII letter for it
fn folded(c: char) -> char {
    match c {
        '\u{130}' | '\u{131}' => 'i',
        '\u{17f}' => 's',
        '\u{212a}' => 'k',
        c => c.to_ascii_lowercase(),
    }
}

const TAGS: &str = "a abbr b big body center code em font head html i img input label meta q s small span strike strong \
                    style script sub sup tbody td tfoot th thead title tt u";

/// Where a tag HTML has, with nothing in it but attributes, ends, where one starts at the "<" `text` starts with
fn html_tag(text: &str) -> Option<usize> {
    let mut rest = after(text, 1);
    rest = rest.strip_prefix('/').unwrap_or(rest);
    let letter = |c: char| folded(c).is_ascii_lowercase();
    let length = run(rest, |c| letter(c) || c.is_ascii_digit());
    let name: String = rest.get(..length)?.chars().map(folded).collect();
    if !TAGS
        .split(' ')
        .chain(BLOCKS.split(' '))
        .any(|tag| tag == name)
    {
        return None;
    }
    rest = after(rest, length);
    let spaces = run(rest, is_space);
    let more = after(rest, spaces);
    let attribute = run(more, |c| letter(c) || c == ':' || c == '-');
    let value = after(more, attribute);
    let value = after(value, run(value, is_space)).strip_prefix('=');
    let end = match value.filter(|_| spaces > 0 && attribute > 0) {
        // "<" and ">" are not among a value's characters
        Some(value) => after(value, run(value, |c| !matches!(c, '<' | '>'))),
        None => more.strip_prefix('/').unwrap_or(more),
    };
    let end = end.strip_prefix('>')?;
    Some(text.len() - end.len())
}

/// The text read as HTML, where it holds a tag: only its tags are any, and another "<" is a word's
fn tagged(text: &str) -> Option<String> {
    let mut out = String::new();
    let (mut copied, mut from, mut any) = (0, 0, false);
    let words = |out: &mut String, words: &str| out.push_str(&words.replace('<', "&lt;"));
    while let Some(found) = after(text, from).find('<') {
        let at = from + found;
        match html_tag(after(text, at)) {
            Some(length) => {
                words(&mut out, text.get(copied..at).unwrap_or_default());
                out.push_str(text.get(at..at + length).unwrap_or_default());
                (copied, from, any) = (at + length, at + length, true);
            }
            None => from = at + 1,
        }
    }
    words(&mut out, after(text, copied));
    any.then_some(out)
}

/// `summary.fmt_num`: whole from 100, one place from 10, else two; a small one to its first figure
fn number(v: f64) -> String {
    let size = v.abs();
    if 0.0 < size && size < 0.01 {
        // two places would leave a digit, or none
        let places = 1.0 - libm::floor(libm::log10(size));
        let places =
            (0..400_usize).find(|&p| u32::try_from(p).map_or(true, |p| f64::from(p) >= places));
        let shown = format!("{v:.*}", places.unwrap_or(400));
        return shown.trim_end_matches('0').to_owned();
    }
    if size >= 100.0 {
        return format_fixed(v, 0);
    }
    let shown = format_fixed(v, if size >= 10.0 { 1 } else { 2 });
    match shown.contains('.') {
        true => shown.trim_end_matches('0').trim_end_matches('.').to_owned(),
        false => shown,
    }
}

/// A direction control (`bidi.CONTROLS`)
fn control(c: char) -> bool {
    matches!(c, '\u{61c}' | '\u{200e}' | '\u{200f}' | '\u{202a}'..='\u{202e}' | '\u{2066}'..='\u{2069}')
}

/// A text of the records as plain words; "" for what is neither text nor a number
pub fn plain(value: &Value, is_html: bool) -> String {
    let text = match value {
        Value::Int(n) => {
            return n
                .to_f64()
                .filter(|v| v.is_finite())
                .map_or_else(String::new, number);
        }
        Value::Float(v) | Value::Decimal(v, _) => {
            return Some(*v)
                .filter(|v| v.is_finite())
                .map_or_else(String::new, number);
        }
        Value::Str(text) => text,
        _ => return String::new(),
    };
    let read = if is_html {
        read_html(text)
    } else {
        tagged(text).map_or_else(|| text.clone(), |html| read_html(&html))
    };
    let read: String = read.chars().filter(|&c| !control(c)).collect();
    strip(&read.replace("\r\n", "\n")).to_owned()
}

/// A character nobody sees, with no width or a blank one (Hangul's fillers)
fn unseen(c: char) -> bool {
    matches!(
        c,
        '\u{ad}' | '\u{34f}' | '\u{115f}' | '\u{1160}' | '\u{180e}' | '\u{200b}' | '\u{2060}'..='\u{2064}'
            | '\u{206a}'..='\u{206f}' | '\u{3164}' | '\u{feff}' | '\u{ffa0}' | '\u{e0001}'
    )
}

/// A character Python's `splitlines` ends a line at
fn line_break(c: char) -> bool {
    matches!(c, '\n'..='\r' | '\u{1c}'..='\u{1e}' | '\u{85}' | '\u{2028}' | '\u{2029}')
}

/// A title or a line under one, without what turns it round or can't be seen, its line breaks spaces
pub fn line(text: &str) -> String {
    let text: Vec<char> = text.chars().filter(|&c| !control(c)).collect();
    // one that joins two letters or parts them goes only where a letter beside it is Latin: another script's words need
    // theirs, and emoji
    let latin = |c: Option<&char>| c.is_none_or(|&c| c <= '\u{24f}');
    let kept: String = text
        .iter()
        .enumerate()
        .filter(|&(at, &c)| {
            let joins = matches!(c, '\u{200c}' | '\u{200d}');
            let before = at.checked_sub(1).and_then(|at| text.get(at));
            !unseen(c) && !(joins && (latin(before) || latin(text.get(at + 1))))
        })
        .map(|(_, &c)| c)
        .collect();
    let kept = strip(&kept);
    if !kept.contains(line_break) {
        return kept.to_owned();
    }
    let lines = kept.split(line_break).map(strip);
    let lines: Vec<&str> = lines.filter(|line| !line.is_empty()).collect();
    lines.join(" ")
}

const DAYS: [&str; 7] = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const MONTHS: [&str; 12] = [
    "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
];

fn of_date(date: Date) -> Option<String> {
    let month = MONTHS.get(usize::from(date.month).checked_sub(1)?)?;
    Some(format!("{month} {}, {}", date.day, date.year))
}

/// A day of an ISO date or time, "Dec 23, 2026"; none for a text that starts with no date
pub fn day_said(day: &str) -> Option<String> {
    of_date(DateTime::parse(day)?.date)
}

/// Whether a start is the first day there is: none
pub fn no_start(day: &str) -> bool {
    day.starts_with("0001-")
}

/// Whether an end is of the last year there is: none
pub fn no_end(day: &str) -> bool {
    day.starts_with("9999-")
}

/// Whether a day, whole or in part, is one that means there is none
pub fn no_day(day: &str) -> bool {
    ["0001", "9999"].iter().any(|year| {
        day.strip_prefix(year)
            .is_some_and(|rest| rest.is_empty() || rest.starts_with('-'))
    })
}

/// "8:30 AM" of "08:30", its space one no line breaks at
pub fn time_said(hm: &str) -> Option<String> {
    let hour: u32 = strip(first(hm, 2)).parse().ok()?;
    let minute: String = hm.chars().skip(3).take(2).collect();
    let shown = match hour % 12 {
        0 => 12,
        hour => hour,
    };
    let half = if hour < 12 { "AM" } else { "PM" };
    Some(format!("{shown}:{minute}\u{a0}{half}"))
}

/// "Wed, Nov 18, 2026, 8:30 AM" of "2026-11-18 08:30"
pub fn moment_said(at: &str) -> Option<String> {
    let date = Date::parse(first(at, 10))?;
    let day = DAYS.get(usize::from(date.weekday()))?;
    let time: String = at.chars().skip(11).take(5).collect();
    Some(format!("{day}, {}, {}", of_date(date)?, time_said(&time)?))
}

/// At most `most` characters, "…" the last where there were more
pub fn cut(text: &str, most: usize) -> String {
    if text.chars().nth(most).is_none() {
        return text.to_owned();
    }
    let kept = first(text, most.saturating_sub(1));
    format!("{}…", kept.trim_end_matches(is_space))
}
