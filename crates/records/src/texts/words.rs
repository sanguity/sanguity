//! Words put plainly: a record's text, HTML among it, as the words in it, and the days and times of a sentence
//! (server/plainwords.py)

use pycompat::json::Value;

/// The most characters of HTML read for its words
pub const HTML_MOST: usize = 1_000_000;
pub const CUT_SAID: &str = "There's more of this than what's shown here.";

/// The words of some HTML: a line for each block, no tag, no address
pub fn read_html(_text: &str) -> String {
    String::new()
}

/// A text of the records as plain words; "" for what is neither text nor a number
pub fn plain(_value: &Value, _is_html: bool) -> String {
    String::new()
}

/// A title or a line under one, without what turns it round or can't be seen, its line breaks spaces
pub fn line(_text: &str) -> String {
    String::new()
}

/// A day of an ISO date or time, "Dec 23, 2026"; none for a text that starts with no date
pub fn day_said(_day: &str) -> Option<String> {
    None
}

/// Whether a start is the first day there is: none
pub fn no_start(_day: &str) -> bool {
    false
}

/// Whether an end is of the last year there is: none
pub fn no_end(_day: &str) -> bool {
    false
}

/// Whether a day, whole or in part, is one that means there is none
pub fn no_day(_day: &str) -> bool {
    false
}

/// "8:30 AM" of "08:30", its space one no line breaks at
pub fn time_said(_hm: &str) -> Option<String> {
    None
}

/// "Wed, Nov 18, 2026, 8:30 AM" of "2026-11-18 08:30"
pub fn moment_said(_at: &str) -> Option<String> {
    None
}

/// At most `most` characters, "…" the last where there were more
pub fn cut(_text: &str, _most: usize) -> String {
    String::new()
}
