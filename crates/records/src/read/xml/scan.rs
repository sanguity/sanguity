//! Where each piece of markup ends, as the parser's tokenizer finds it

use super::Expat;
use crate::read::xml_names::{is_name, is_name_start};

/// Why a piece of markup can't be taken as it stands
#[derive(Clone, Copy)]
pub(super) enum Halt {
    /// The text ends inside it
    More,
    /// It ends where only an ASCII character will do, this far in
    Wants(usize),
    /// No character of XML, or one that can't stand here, this far in
    Bad(usize),
    /// What the parser says, and how far in it points
    Fail(Expat, usize),
}

pub(super) fn is_space(c: char) -> bool {
    matches!(c, ' ' | '\t' | '\r' | '\n')
}

/// Whether XML text can hold it
pub(super) fn is_char(c: char) -> bool {
    matches!(c, '\t' | '\n' | '\r' | '\u{20}'..='\u{FFFD}' | '\u{10000}'..)
}

/// A place in the text that begins with the piece being read
pub(super) struct Cursor<'a> {
    pub(super) s: &'a str,
    pub(super) at: usize,
}

impl<'a> Cursor<'a> {
    pub(super) fn new(s: &'a str) -> Cursor<'a> {
        Cursor { s, at: 0 }
    }

    fn rest(&self) -> &'a str {
        self.s.get(self.at..).unwrap_or_default()
    }

    /// The next character, if there is one
    pub(super) fn peek(&self) -> Option<char> {
        match self.s.as_bytes().get(self.at) {
            Some(&b) if b.is_ascii() => Some(char::from(b)),
            _ => self.rest().chars().next(),
        }
    }

    /// The next character, which has to be there and be one of XML
    pub(super) fn need(&self) -> Result<char, Halt> {
        match self.peek() {
            None => Err(Halt::More),
            Some(c) if is_char(c) => Ok(c),
            Some(_) => Err(Halt::Bad(self.at)),
        }
    }

    pub(super) fn bump(&mut self, c: char) {
        self.at += c.len_utf8();
    }

    pub(super) fn take(&mut self) -> Result<char, Halt> {
        let c = self.need()?;
        self.bump(c);
        Ok(c)
    }

    /// [`Cursor::need`] where only an ASCII character will do
    pub(super) fn ascii(&self) -> Result<char, Halt> {
        self.need().map_err(|halt| match halt {
            Halt::More => Halt::Wants(self.at),
            other => other,
        })
    }

    /// Takes the ASCII character `c` if it is next
    pub(super) fn eat(&mut self, c: char) -> Result<bool, Halt> {
        let found = self.ascii()? == c;
        if found {
            self.bump(c);
        }
        Ok(found)
    }

    /// `word` has to come next
    pub(super) fn word(&mut self, word: &str) -> Result<(), Halt> {
        for w in word.chars() {
            if !self.eat(w)? {
                return Err(Halt::Bad(self.at));
            }
        }
        Ok(())
    }

    /// Takes the spaces there are, and says whether there were any
    pub(super) fn spaces(&mut self) -> bool {
        let from = self.at;
        while let Some(c) = self.peek().filter(|&c| is_space(c)) {
            self.bump(c);
        }
        self.at > from
    }

    pub(super) fn name_start(&mut self) -> Result<(), Halt> {
        let c = self.need()?;
        if !is_name_start(c) {
            return Err(Halt::Bad(self.at));
        }
        self.bump(c);
        Ok(())
    }

    pub(super) fn name_rest(&mut self) {
        while let Some(c) = self.peek().filter(|&c| is_name(c)) {
            self.bump(c);
        }
    }

    /// A name without a colon
    pub(super) fn plain_name(&mut self) -> Result<(), Halt> {
        self.name_start()?;
        self.name_rest();
        self.need().map(|_| ())
    }

    /// A name, with one colon at most: where the name ends, and where the colon stands
    pub(super) fn name(&mut self) -> Result<(usize, Option<usize>), Halt> {
        self.plain_name()?;
        let mut colon = None;
        if self.peek() == Some(':') {
            colon = Some(self.at);
            self.at += 1;
            self.plain_name()?;
        }
        Ok((self.at, colon))
    }

    /// A name where there are no namespaces: a colon is a letter like any other. Where it ends
    pub(super) fn written_name(&mut self) -> Result<usize, Halt> {
        if !self.eat(':')? {
            self.name_start()?;
        }
        loop {
            self.name_rest();
            if self.need()? != ':' {
                return Ok(self.at);
            }
            self.bump(':');
        }
    }

    /// From after `<!--` to after `-->`
    pub(super) fn comment(&mut self) -> Result<(), Halt> {
        loop {
            if self.take()? == '-' && self.need()? == '-' {
                self.at += 1;
                if self.eat('>')? {
                    return Ok(());
                }
                return Err(Halt::Bad(self.at));
            }
        }
    }

    /// From after `<?`: whether it is the XML declaration's name
    pub(super) fn instruction(&mut self, as_written: bool) -> Result<bool, Halt> {
        let from = self.at;
        if as_written {
            self.written_name()?;
        } else {
            self.plain_name()?;
        }
        let target = self.s.get(from..self.at).unwrap_or_default();
        let declaration = target == "xml";
        let c = self.need()?;
        if !is_space(c) && c != '?' {
            return Err(Halt::Bad(self.at));
        }
        if !declaration && target.eq_ignore_ascii_case("xml") {
            return Err(Halt::Bad(self.at));
        }
        if c == '?' {
            self.at += 1;
            if self.eat('>')? {
                return Ok(declaration);
            }
            return Err(Halt::Bad(self.at));
        }
        loop {
            if self.take()? == '?' {
                while self.need()? == '?' {
                    self.at += 1;
                }
                if self.need()? == '>' {
                    self.at += 1;
                    return Ok(declaration);
                }
            }
        }
    }

    /// From after `&` to after `;`: the name, or `#` and the number
    pub(super) fn reference(&mut self) -> Result<&'a str, Halt> {
        let from = self.at;
        if self.need()? == '#' {
            self.at += 1;
            let radix = if self.eat('x')? { 16 } else { 10 };
            let mut digits = 0;
            while self.ascii()?.is_digit(radix) {
                self.at += 1;
                digits += 1;
            }
            if digits == 0 {
                return Err(Halt::Bad(self.at));
            }
        } else {
            self.plain_name()?;
        }
        let name = self.s.get(from..self.at).unwrap_or_default();
        if !self.eat(';')? {
            return Err(Halt::Bad(self.at));
        }
        Ok(name)
    }
}

/// What a reference stands for: `name` is what is between `&` and `;`, which was `at` in the text
pub(super) fn referred(name: &str, at: usize, undefined_at: usize) -> Result<char, Halt> {
    if let Some(number) = name.strip_prefix('#') {
        let (digits, radix) = match number.strip_prefix('x') {
            Some(hex) => (hex, 16),
            None => (number, 10),
        };
        return u32::from_str_radix(digits, radix)
            .ok()
            .and_then(char::from_u32)
            .filter(|&c| is_char(c))
            .ok_or(Halt::Fail(Expat::BadCharRef, at));
    }
    match name {
        "lt" => Ok('<'),
        "gt" => Ok('>'),
        "amp" => Ok('&'),
        "apos" => Ok('\''),
        "quot" => Ok('"'),
        _ => Err(Halt::Fail(Expat::UndefinedEntity, undefined_at)),
    }
}

/// Adds an attribute's value to `out` with its references replaced and each space, tab or line end made a space.
/// `value` was scanned, and stands `at` in the text; an unknown entity is said at `undefined_at`, or else where it stands.
pub(super) fn normalize(
    value: &str,
    at: usize,
    undefined_at: Option<usize>,
    out: &mut String,
) -> Result<(), Halt> {
    let mut c = Cursor::new(value);
    let mut after_cr = false;
    while let Some(next) = c.peek() {
        let from = c.at;
        c.bump(next);
        match next {
            '&' => {
                let name = c.reference()?;
                let here = at + from;
                out.push(referred(name, here, undefined_at.unwrap_or(here))?);
            }
            '\n' if after_cr => {}
            '\t' | '\n' | '\r' => out.push(' '),
            '<' => return Err(Halt::Bad(at + from)),
            _ => out.push(next),
        }
        after_cr = next == '\r';
    }
    Ok(())
}
