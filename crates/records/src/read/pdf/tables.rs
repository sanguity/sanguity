//! What pypdf 7.4.1 knows of fonts: written by tools/pycompat_tables/pdf_fonts.py, not by hand
//!
//! The encodings are pypdf's (BSD-3-Clause, docker/licenses/pypdf-LICENSE.txt). The glyph names are from the
//! Adobe Glyph List (docker/licenses/adobe-glyph-list-LICENSE.txt). The widths are from Adobe's 14 core AFM
//! files as pypdf holds them, changed in form: only each character's whole width and each font's flags, as
//! Rust tables (docker/licenses/adobe-core14-afm-LICENSE.txt).

/// Each named encoding: what its 256 codes stand for
pub(crate) const ENCODINGS: &[(&str, [&str; 256])] = &[];

/// Each glyph name and what it stands for, sorted by name
pub(crate) const GLYPHS: &[(&str, &str)] = &[];

/// A standard font: its name, its flags and its widths by character
pub(crate) type CoreFont = (&'static str, u32, &'static [(char, u16)]);

/// The standard 14 fonts and the names they also go by
pub(crate) const CORE: &[CoreFont] = &[];
