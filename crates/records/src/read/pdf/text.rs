//! A page's text, laid out and plain

use std::collections::HashMap;
use std::rc::Rc;

use super::content::small_blocks;
use super::document::Document;
use super::font::{Fault, Font};
use super::parse::{Dict, Id, Obj};
use super::{PdfError, layout, plain};
use crate::import::{Budget, Open, PdfLimits};

/// The most parts of a page's content
const MOST_PARTS: usize = 10_000;
const MOST_CONTENT: usize = 75_000_000;
/// The sizes of block kept while a file is open, by 16 bytes up to 2 KiB: 132 KiB in all, the same for every file
const SIZES_KEPT: usize = 128;

/// An opened file
pub struct Pdf {
    pub(super) doc: Document,
    pages: Vec<Rc<Dict>>,
    fonts: HashMap<Id, Rc<Font>>,
    /// Bytes held for the fonts that are kept
    kept_fonts: usize,
    pub(super) depth: u32,
    most_chars: usize,
    /// [`small_blocks`] kept while the file is open, for what is read between the content streams
    _blocks: Vec<Vec<u8>>,
}

/// A page's text, at most `limits.page_chars` characters of it
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct PageText {
    pub text: String,
    /// Whether the page has more than is given
    pub cut: bool,
}

impl Pdf {
    /// Opens a file with no password and finds its pages. Held to `limits.file_bytes`, `stream_bytes`, `depth` and
    /// `objects`; the caller holds [`Pdf::pages`] to its own number.
    pub fn open(file: &dyn Open, limits: &PdfLimits, b: &mut Budget) -> Result<Pdf, PdfError> {
        let held = b.held();
        let opened = Pdf::opened(file, limits, b);
        if opened.is_err() {
            b.give_back(held);
        }
        opened
    }

    fn opened(file: &dyn Open, limits: &PdfLimits, b: &mut Budget) -> Result<Pdf, PdfError> {
        let blocks = small_blocks(SIZES_KEPT);
        let mut doc = Document::open(file, limits, b)?;
        let pages = doc.pages(b)?;
        Ok(Pdf {
            doc,
            pages,
            fonts: HashMap::new(),
            kept_fonts: 0,
            depth: limits.depth,
            most_chars: usize::try_from(limits.page_chars).unwrap_or(usize::MAX),
            _blocks: blocks,
        })
    }

    pub fn pages(&self) -> usize {
        self.pages.len()
    }

    /// Gives back what is held for the file; the budget may then take another
    pub fn close(self, b: &mut Budget) {
        b.release(self.kept_fonts);
        self.doc.close(b);
    }

    pub(super) fn page(&self, page: usize) -> Result<Rc<Dict>, PdfError> {
        self.pages.get(page).cloned().ok_or(PdfError::Damaged)
    }

    /// Runs `work`, then gives back what it left held, however it ended: all but what is kept for the file
    pub(super) fn in_hand<T>(
        &mut self,
        b: &mut Budget,
        work: impl FnOnce(&mut Pdf, &mut Budget) -> T,
    ) -> T {
        let kept = |pdf: &Pdf| u64::try_from(pdf.doc.held + pdf.kept_fonts).unwrap_or(u64::MAX);
        let others = b.held().saturating_sub(kept(self));
        let out = work(self, b);
        b.give_back(others.saturating_add(kept(self)));
        out
    }

    /// The text of page `page`, from 0, as pypdf's layout mode has it: its first `limits.page_chars` characters
    pub fn layout_text(&mut self, page: usize, b: &mut Budget) -> Result<PageText, PdfError> {
        let page = self.page(page)?;
        self.in_hand(b, |pdf, b| pdf.laid_out(page, b))
    }

    fn laid_out(&mut self, page: Rc<Dict>, b: &mut Budget) -> Result<PageText, PdfError> {
        // the fonts of the page, then of each parent over them
        let mut fonts = HashMap::new();
        let mut node = page.clone();
        let mut seen: Vec<Id> = Vec::new();
        loop {
            let resources = self.doc.value(&node, "/Resources", b)?.unwrap_or_default();
            if let Some(resources) = resources.dict() {
                let listed = self.doc.value(resources, "/Font", b)?.unwrap_or_default();
                if let Some(listed) = listed.dict() {
                    for (name, value) in listed.entries(b)? {
                        let name = name.text(b)?.clone();
                        // here a font that can't be made fails the page, whatever the reason
                        if let Some(font) = self.font(value, b)? {
                            fonts.insert(name, font);
                        }
                    }
                }
            }
            let Some(parent) = node.get("/Parent").cloned() else {
                break;
            };
            if let Obj::Ref(id) = parent {
                if seen.contains(&id) || seen.len() > 100 {
                    break;
                }
                seen.push(id);
            }
            match self.doc.resolve(&parent, b)?.dict() {
                Some(parent) => node = parent.clone(),
                None => break,
            }
        }
        let data = match page.get("/Contents") {
            Some(value) => self.contents(value, b)?,
            None => None,
        };
        let Some(data) = data else {
            return Ok(PageText::default());
        };
        let text = layout::text(&data, &fonts, self.depth, self.most_chars, b);
        b.release(data.len());
        self.doc.recycle(data);
        text
    }

    /// The text of page `page`, from 0, as pypdf's plain mode has it: its first `limits.page_chars` characters
    pub fn plain_text(&mut self, page: usize, b: &mut Budget) -> Result<PageText, PdfError> {
        let page = self.page(page)?;
        let most = self.most_chars;
        self.in_hand(b, |pdf, b| plain::text(pdf, page, most, b))
    }

    /// The font `value` says; None where it is no dictionary
    pub(super) fn font(&mut self, value: &Obj, b: &mut Budget) -> Result<Option<Rc<Font>>, Fault> {
        let id = match value {
            Obj::Ref(id) => Some(*id),
            _ => None,
        };
        if let Some(found) = id.and_then(|id| self.fonts.get(&id)) {
            return Ok(Some(found.clone()));
        }
        let found = self.doc.resolve(value, b)?;
        let Some(dict) = found.dict() else {
            return Ok(None);
        };
        let font = Rc::new(Font::load(dict, &mut self.doc, b)?);
        // one written where it is listed is held for the page alone
        b.hold(font.bytes)?;
        if let Some(id) = id {
            self.kept_fonts = self.kept_fonts.saturating_add(font.bytes);
            self.fonts.insert(id, font.clone());
        }
        Ok(Some(font))
    }

    /// A page's content: one stream, or a list of them end to end; None for anything else. It stays held: the caller
    /// releases its length.
    pub(super) fn contents(
        &mut self,
        value: &Obj,
        b: &mut Budget,
    ) -> Result<Option<Vec<u8>>, PdfError> {
        match self.doc.resolve(value, b)? {
            Obj::Stream(s) => Ok(Some(self.doc.unpacked(&s, b)?)),
            Obj::Array(parts) => {
                if parts.len() > MOST_PARTS {
                    return Err(PdfError::TooMuch);
                }
                let mut data = Vec::new();
                for part in parts.items(b)? {
                    match self.doc.resolve(part, b)? {
                        Obj::Null => continue,
                        Obj::Stream(s) => {
                            let more = self.doc.unpacked(&s, b)?;
                            b.hold(more.len())?;
                            // and room for the line's end, so the list isn't moved again for it
                            data.reserve(more.len().saturating_add(1));
                            data.extend_from_slice(&more);
                            b.release(more.len());
                            self.doc.recycle(more);
                        }
                        _ => {}
                    }
                    if data.len() > MOST_CONTENT {
                        return Err(PdfError::TooMuch);
                    }
                    if data.last() != Some(&b'\n') {
                        b.hold(1)?;
                        data.push(b'\n');
                    }
                }
                Ok(Some(data))
            }
            _ => Ok(None),
        }
    }
}
