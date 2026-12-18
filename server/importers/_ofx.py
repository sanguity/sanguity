"""OFX and QFX bank and card statements, read safely (#1164, finance 4): what payments_ofx reads its rows from.

OFX is what a bank's, card's or HSA provider's website offers as "Download for Quicken, Money or other software".
OFX 1.x is SGML: a header of NAME:VALUE lines (OFXHEADER:100, DATA:OFXSGML, ENCODING, CHARSET...), then a body whose
leaf elements are never closed (<TRNAMT>-40.00). OFX 2.x is XML: an XML declaration and an <?OFX ...?> processing
instruction, every element closed. QFX is Quicken's OFX, 1.x or 2.x, with Intuit's own leaves (<INTU.BID>), which
nothing here reads; a .qbo is the same for QuickBooks.

Two readers, one collector (_Collector), which keeps only the fields a statement's payments are read from:
- SGML (read_sgml) is read by a tokenizer of its own, in one linear pass: from each "<" the next ">" ends the tag, a
  leaf's text runs to the next "<". No library, no DTD, no declaration read (a "<!..." or "<?..." tag is skipped),
  and no entity but OFX's five named ones and numeric character references (unescape); anything else stays as written.
  Fourteen aggregates (AGGREGATES) open and close; any other tag is a leaf. An aggregate opened while it's open closes
  the open one first, as an end tag left out would (no OFX aggregate holds itself), and a stray end is ignored.
- XML (read_xml) is refused when it declares a DOCTYPE or an entity (common.refuse_xml_decls, C-CDA's check), then
  read by ElementTree's XMLParser into a target (_Target) that builds no tree: aggregates' starts and ends go to the
  collector, every other element's end is a leaf with its text.

Limits, each before anything is read: MAX_BYTES a file, in XML MAX_ATTRIBUTES "=" in it (both of expat's passes build
one element's attributes whole: 3 M of them took 1 GB), MAX_TAGS "<" in it, MAX_DEPTH aggregates (and, in XML,
elements) open at once, MAX_LEAF characters of a leaf's text, and the rows the upload has room for (TooMany past it).

What's kept of a file: each bank statement (STMTRS) or card statement (CCSTMTRS) with rows, its BANKID, ACCTID and
ACCTTYPE ("CARD" for a card), its currency (CURDEF), and each transaction in its BANKTRANLIST (STMTTRN): TRNTYPE,
DTPOSTED, TRNAMT, FITID, NAME, MEMO, CHECKNUM, SIC, its PAYEE's NAME and its CURRENCY's CURSYM. Never: balances, the
bank's name (FI), the other side of a transfer (BANKACCTTO), an original currency, a payee's address, Intuit's
leaves, or anything in an investment, loan or bill-pay message. Standard library only; it contacts nothing.
"""
import re
import xml.etree.ElementTree as ET

from . import common

MAX_BYTES = 25 * 1024 ** 2   # far past any statement a bank offers: a year of a busy card is a few hundred KB
MAX_TAGS = 3_000_000          # as C-CDA's (#1186): counted as "<" in the file
MAX_ATTRIBUTES = 100_000      # OFX 2's, counted as "=" in the file (each has one); it has a few, in its declarations
MAX_DEPTH = 64
MAX_LEAF = 4096               # characters of a leaf's text kept; a payee's name or a memo is never near it
HEAD = 64 * 1024              # what detection reads of a file named .ofx, .qfx or .qbo
FIRST = 4096                  # ... and of any other file, and where a header's marks are looked for
PIECE = 64 * 1024             # what the XML parser is fed at a time
SUFFIXES = (".ofx", ".qfx", ".qbo")
STATEMENTS = ("STMTRS", "CCSTMTRS")
AGGREGATES = frozenset(("OFX", "BANKMSGSRSV1", "CREDITCARDMSGSRSV1", "STMTTRNRS", "CCSTMTTRNRS", "STMTRS", "CCSTMTRS",
                        "BANKACCTFROM", "CCACCTFROM", "BANKTRANLIST", "STMTTRN", "PAYEE", "CURRENCY", "ORIGCURRENCY"))
ROW = ("TRNTYPE", "DTPOSTED", "TRNAMT", "FITID", "NAME", "MEMO", "CHECKNUM", "SIC")

TOO_LARGE = "{rel} is larger than {mb} MB, too large for a bank or card statement, so it was not read."
DECLARED = ("{rel} contains a DOCTYPE or ENTITY declaration. Bank and card statements never need one, and it can be "
            "used to attack the server, so the file was not read.")
TOO_MANY_TAGS = "{rel} holds more than {n:,} tags, far more than a bank or card statement does, so it was not read."
TOO_MANY_ATTRIBUTES = ("{rel} holds more than {n:,} attributes, far more than a bank or card statement does, so it was "
                       "not read.")
TOO_DEEP = "{rel} nests its parts more than {n} deep, far more than a bank or card statement does, so it was not read."
NOT_WELL_FORMED = "{rel} isn't well-formed XML ({e}). It may be cut short or damaged; try downloading it again."
ERROR_MOST = 200   # characters of the XML parser's own words kept in NOT_WELL_FORMED (an entity's name is the file's)
UNREADABLE = "the encoding it names can't be read"   # NOT_WELL_FORMED's words for one expat can't read (review M2)

_TAG = re.compile(r"[A-Za-z][A-Za-z0-9._]{0,31}")
_ENTITY = re.compile(r"&(#[0-9]{1,7}|#[xX][0-9a-fA-F]{1,6}|amp|lt|gt|quot|apos);")
_HEADER = re.compile(r"([A-Z]+):([^\s<]*)")
_NAMED = {"amp": "&", "lt": "<", "gt": ">", "quot": '"', "apos": "'"}
_SPACE = bytes(b for b in range(256) if chr(b).isspace())   # what kind's lstrip takes off, as bytes


class TooMany(Exception):
    """More rows than the upload has room for: payments_ofx says so in words, with the upload's limit."""


class _TooDeep(ValueError):
    """TOO_DEEP's refusal, told apart in read_xml from the ValueError expat raises for an encoding it can't read."""


def kind(rel, head):
    """"sgml" or "xml" when `head` (a file's first bytes) is OFX, else None. OFX when its first FIRST characters hold
    "OFXHEADER:", "<?OFX" or "<OFX>", or, for a name ending .ofx, .qfx or .qbo, "<OFX>" is anywhere in it. XML when it
    starts, after a byte-order mark and whitespace, "<?xml" or "<?OFX"; any other OFX is SGML."""
    text = head.decode("utf-16", "replace") if head.startswith((b"\xff\xfe", b"\xfe\xff")) else head.decode("latin-1")
    first = text[:FIRST]
    if not ("OFXHEADER:" in first or "<?OFX" in first or "<OFX>" in first
            or (rel.lower().endswith(SUFFIXES) and "<OFX>" in text)):
        return None
    start = (text[3:] if text.startswith("\xef\xbb\xbf") else text).lstrip()
    return "xml" if start.startswith(("<?xml", "<?OFX")) else "sgml"


def text_of(raw):
    """An OFX 1 file's text: UTF-8 or UTF-16 by its byte-order mark; else by its header, ENCODING:UTF-8 (or UNICODE)
    UTF-8 and CHARSET:1252 Windows-1252; else Latin-1. A byte that can't be read is replaced, never refused."""
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8", "replace")
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", "replace")
    said = {}
    for line in raw[:FIRST].split(b"<", 1)[0].decode("latin-1").upper().splitlines():
        m = _HEADER.match(line.strip())
        if m:
            said.setdefault(m[1], m[2])
    encoding = ("utf-8" if said.get("ENCODING") in ("UTF-8", "UNICODE")
                else "cp1252" if said.get("CHARSET") == "1252" else "latin-1")
    return raw.decode(encoding, "replace")


def _entity(m):
    name = m[1]
    if name in _NAMED:
        return _NAMED[name]
    n = int(name[2:], 16) if name[1] in "xX" else int(name[1:])
    return chr(n) if 0 < n <= 0x10FFFF and not 0xD800 <= n <= 0xDFFF else ""


def unescape(text):
    """An SGML leaf's text with OFX's five named entities and numeric references decoded, in one pass; a reference
    to 0, a surrogate or past U+10FFFF dropped; anything else ("&nbsp;", a bare "&") as written."""
    return _ENTITY.sub(_entity, text) if "&" in text else text


class _Collector:
    """The statements one file holds, from the aggregates' starts and ends and the leaves' text, in file order."""

    def __init__(self, rel, room):
        self.rel, self.room, self.rows, self.open, self.out, self.stmt, self.row, self.deepest = rel, room, 0, [], [], None, None, 0

    def start(self, tag):
        if tag in self.open:   # opened again while open (an end tag left out): the open one ends first
            self.end(tag)
        if len(self.open) >= MAX_DEPTH:
            raise _TooDeep(TOO_DEEP.format(rel=self.rel, n=MAX_DEPTH))
        self.open.append(tag)
        self.deepest = max(self.deepest, len(self.open))
        if tag in STATEMENTS:
            self.stmt = {"bank": "", "acct": "", "type": "CARD" if tag == "CCSTMTRS" else "", "cur": "", "rows": []}
        elif tag == "STMTTRN":
            self.row = {}

    def end(self, tag):
        if tag not in self.open:   # a stray end, as SGML allows
            return
        while True:
            t = self.open.pop()
            if t == "STMTTRN":
                if self.row is not None and self.stmt is not None and "BANKTRANLIST" in self.open:
                    self.rows += 1
                    if self.rows > self.room:
                        raise TooMany
                    self.stmt["rows"].append(self.row)
                self.row = None
            elif t in STATEMENTS:
                if self.stmt and self.stmt["rows"]:
                    self.out.append(self.stmt)
                self.stmt = None
            if t == tag:
                return

    def leaf(self, tag, text):
        inner = self.open[-1] if self.open else None
        if inner == "STMTTRN" and tag in ROW:
            self.row.setdefault(tag, text)
        elif inner == "PAYEE" and tag == "NAME" and self.row is not None:
            self.row.setdefault("PAYEE", text)
        elif inner == "CURRENCY" and tag == "CURSYM" and self.row is not None:
            self.row.setdefault("CURSYM", text)
        elif inner == "BANKACCTFROM" and tag in ("BANKID", "ACCTID", "ACCTTYPE") and self.stmt is not None:
            k = {"BANKID": "bank", "ACCTID": "acct", "ACCTTYPE": "type"}[tag]
            self.stmt[k] = self.stmt[k] or text
        elif inner == "CCACCTFROM" and tag == "ACCTID" and self.stmt is not None:
            self.stmt["acct"] = self.stmt["acct"] or text
        elif inner in STATEMENTS and tag == "CURDEF" and self.stmt is not None:
            self.stmt["cur"] = self.stmt["cur"] or text

    def finish(self):
        while self.open:
            self.end(self.open[0])
        return self


def read_sgml(rel, text, room):
    """An OFX 1 (SGML) body read in one pass: "<" to the next ">" a tag, a leaf's text to the next "<"."""
    c, n, i = _Collector(rel, room), len(text), text.find("<")
    while i >= 0:
        j = text.find(">", i + 1)
        if j < 0:
            break
        k = text.find("<", j + 1)
        body = text[i + 1:j] if j - i <= 41 else ""
        name = body[1:] if body.startswith("/") else body
        if _TAG.fullmatch(name):
            name = name.upper()
            if body[0] == "/":
                c.end(name)
            elif name in AGGREGATES:
                c.start(name)
            else:
                c.leaf(name, unescape(text[j + 1:min(n if k < 0 else k, j + 1 + MAX_LEAF)].strip()))
        i = k
    return c.finish()


class _Target:
    """ElementTree's parser's target for OFX 2: no tree. Each element's tag without its namespace, upper-cased; its
    text kept to MAX_LEAF characters; depth counted, past MAX_DEPTH refused; aggregates' starts and ends passed to the
    collector, and every other element's end as a leaf."""

    def __init__(self, collector, rel):
        self.c, self.rel, self.depth, self.text, self.n = collector, rel, 0, [], 0

    @staticmethod
    def _name(tag):
        return tag.rsplit("}", 1)[-1].upper()

    def start(self, tag, attrib):
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise _TooDeep(TOO_DEEP.format(rel=self.rel, n=MAX_DEPTH))
        self.text, self.n = [], 0
        name = self._name(tag)
        if name in AGGREGATES:
            self.c.start(name)

    def data(self, s):
        if self.n < MAX_LEAF:
            s = s[:MAX_LEAF - self.n]
            self.text.append(s)
            self.n += len(s)

    def end(self, tag):
        self.depth -= 1
        name = self._name(tag)
        if name in AGGREGATES:
            self.c.end(name)
        else:
            self.c.leaf(name, "".join(self.text).strip())
        self.text, self.n = [], 0

    def close(self):
        return None


def read_xml(rel, raw, room):
    """An OFX 2 (XML) document read by ElementTree's parser into _Target, fed PIECE bytes at a time; one that isn't
    well-formed (an undefined entity, a file cut short), or whose declared encoding expat can't read (a LookupError, a
    UnicodeError or "multi-byte encodings are not supported"), refused in words."""
    c = _Collector(rel, room)
    p = ET.XMLParser(target=_Target(c, rel))
    try:
        for at in range(0, len(raw), PIECE):
            p.feed(raw[at:at + PIECE])
        p.close()
    except ET.ParseError as e:
        raise ValueError(NOT_WELL_FORMED.format(rel=rel, e=str(e)[:ERROR_MOST])) from None
    except _TooDeep:
        raise
    except (LookupError, UnicodeError, ValueError):
        raise ValueError(NOT_WELL_FORMED.format(rel=rel, e=UNREADABLE)) from None
    return c.finish()


def _from_declaration(raw):
    """An XML file's bytes without the spaces and blank lines some downloads put before <?xml, which kind() reads past
    and expat refuses (review M3): after UTF-8's byte-order mark too; UTF-16's are left as they are. Both of expat's
    passes then read the same bytes."""
    if raw.startswith(b"\xef\xbb\xbf"):
        return b"\xef\xbb\xbf" + raw[3:].lstrip(_SPACE)
    return raw if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else raw.lstrip(_SPACE)


def statements(rel, raw, how, room):
    """The statements with rows in one OFX file's bytes, read as `how` ("sgml" or "xml", kind's word): [{"bank",
    "acct", "type", "cur", "rows": [{field: text}]}]. Refused in words, in this order, before it's read: larger than
    MAX_BYTES; for XML, more than MAX_ATTRIBUTES "=", then a DOCTYPE or an entity declared; more than MAX_TAGS tags.
    XML is read from its declaration (_from_declaration). TooMany past `room` rows."""
    if len(raw) > MAX_BYTES:
        raise ValueError(TOO_LARGE.format(rel=rel, mb=MAX_BYTES // 1024 ** 2))
    if how == "xml":
        raw = _from_declaration(raw)
        if raw.count(b"=") > MAX_ATTRIBUTES:   # "=" is byte 0x3D in every encoding expat reads, UTF-16's too
            raise ValueError(TOO_MANY_ATTRIBUTES.format(rel=rel, n=MAX_ATTRIBUTES))
        common.refuse_xml_decls(raw, DECLARED.format(rel=rel))
    if raw.count(b"<") > MAX_TAGS:
        raise ValueError(TOO_MANY_TAGS.format(rel=rel, n=MAX_TAGS))
    return (read_xml(rel, raw, room) if how == "xml" else read_sgml(rel, text_of(raw), room)).out
