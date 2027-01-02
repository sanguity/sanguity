//! What the child and its parent send each other
//!
//! The parent sends the job, as its length in four bytes and its JSON, and then the files' descriptors, a byte with each
//! batch. The child answers in frames: the length of the body in four bytes, one byte for the kind, and the body.
//!
//! Between the job and the descriptors the parent says how each file comes, nine bytes each ([`Way`]). A file that isn't
//! handed over as a copy is asked for in parts, over a socket whose descriptor comes after the copies'. A question is
//! the file's number in four bytes, the place in eight and the length in four; its answer is one byte (0, or 1 where the
//! part can't be read), the length in four, and the bytes. One is answered before the next is read.

use crate::import::OpenError;

/// The most bytes of one frame's body
pub const MAX_BODY: usize = 1 << 20;
/// A frame's length and kind
pub const HEAD: usize = 5;
/// The most descriptors one message may carry
pub(super) const BATCH: usize = 253;
/// The most characters of a recording's key
pub(super) const MAX_KEY: usize = 200;

/// The bytes of one way a file comes
pub(super) const WAY: usize = 9;
/// The bytes of a question for a part
pub(super) const QUESTION: usize = 16;
/// The bytes of an answer before the part itself
pub(super) const ANSWER: usize = 5;

/// How a file of the job comes to the child
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(super) enum Way {
    /// As a descriptor of a sealed copy
    Copied,
    /// In parts as they are asked for; its size, or why it has none
    Parts(Result<u64, OpenError>),
}

impl Way {
    pub(super) fn bytes(self) -> [u8; WAY] {
        let (tag, size) = match self {
            Way::Copied => (0, 0),
            Way::Parts(Ok(size)) => (1, size),
            Way::Parts(Err(OpenError::Missing)) => (2, 0),
            Way::Parts(Err(OpenError::Unreadable)) => (3, 0),
        };
        let [a, b, c, d, e, f, g, h] = size.to_be_bytes();
        [tag, a, b, c, d, e, f, g, h]
    }

    pub(super) fn read(bytes: [u8; WAY]) -> Option<Way> {
        let [tag, size @ ..] = bytes;
        Some(match tag {
            0 => Way::Copied,
            1 => Way::Parts(Ok(u64::from_be_bytes(size))),
            2 => Way::Parts(Err(OpenError::Missing)),
            3 => Way::Parts(Err(OpenError::Unreadable)),
            _ => return None,
        })
    }
}

pub(super) fn question(file: u32, at: u64, length: u32) -> [u8; QUESTION] {
    let mut out = [0; QUESTION];
    let bytes = file.to_be_bytes().into_iter().chain(at.to_be_bytes());
    let bytes = bytes.chain(length.to_be_bytes());
    out.iter_mut()
        .zip(bytes)
        .for_each(|(out, byte)| *out = byte);
    out
}

/// The file, the place and the length a question asks for
pub(super) fn asked_for(question: [u8; QUESTION]) -> (u32, u64, u32) {
    let [a, b, c, d, e, f, g, h, i, j, k, l, m, n, o, p] = question;
    (
        u32::from_be_bytes([a, b, c, d]),
        u64::from_be_bytes([e, f, g, h, i, j, k, l]),
        u32::from_be_bytes([m, n, o, p]),
    )
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Kind {
    /// The reader has its limits and its files
    Up,
    /// The importer's name
    Found,
    /// A recording begins: its packed length in four bytes, its key's length in two, and its key
    Wave,
    /// More of the recording
    WavePiece,
    /// More of the answer, or of a refusal's words
    Text,
    /// The text sent is the answer
    Answer,
    /// The text sent is a refusal's words
    Refused,
    /// The read went past a limit
    Over,
    /// The reader failed; the body says where
    Crashed,
    /// A file of a zip begins; the body is its path
    Begin,
    /// The next bytes of a file, a copy or a picture
    Data,
    /// The text sent is a refusal's words, of something larger than is taken
    TooBig,
}

const KINDS: [Kind; 12] = [
    Kind::Up,
    Kind::Found,
    Kind::Wave,
    Kind::WavePiece,
    Kind::Text,
    Kind::Answer,
    Kind::Refused,
    Kind::Over,
    Kind::Crashed,
    Kind::Begin,
    Kind::Data,
    Kind::TooBig,
];

impl Kind {
    pub fn byte(self) -> u8 {
        match self {
            Kind::Up => 1,
            Kind::Found => 2,
            Kind::Wave => 3,
            Kind::WavePiece => 4,
            Kind::Text => 5,
            Kind::Answer => 6,
            Kind::Refused => 7,
            Kind::Over => 8,
            Kind::Crashed => 9,
            Kind::Begin => 11,
            Kind::Data => 12,
            Kind::TooBig => 13,
        }
    }
}

/// The start of a frame whose body is `length` bytes; a length past four bytes is one no reader takes
pub fn head(kind: Kind, length: usize) -> [u8; HEAD] {
    let [a, b, c, d] = u32::try_from(length).unwrap_or(u32::MAX).to_be_bytes();
    [a, b, c, d, kind.byte()]
}

/// The kind and the body's length; none for a kind there isn't or a body longer than [`MAX_BODY`]
pub fn parse_head(head: [u8; HEAD]) -> Option<(Kind, usize)> {
    let [a, b, c, d, byte] = head;
    let kind = KINDS.into_iter().find(|kind| kind.byte() == byte)?;
    let length = usize::try_from(u32::from_be_bytes([a, b, c, d])).ok()?;
    (length <= MAX_BODY).then_some((kind, length))
}
