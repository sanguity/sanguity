"""xml_expat: what expat gives for made-up XML, as Python calls it. The committed table is Python 3.12.16's with its
expat 2.9.0, which are the 0.4.2 image's too. A document is written as its bytes, one character each.

  doc    mode, document, {"events": [...], "end": ...}: the events with namespaces as ElementTree writes them, a start
         with the place of its "<", an end with the place after its ">", and each piece of text as it is handed over.
         Then "ok", expat's message, "declared" (a DOCTYPE in the mode "refuse", which is 0.4.2's
         common.refuse_xml_decls; an entity in the mode "subset"), "lookup" or "multibyte".
  codec  a name a declaration can give, and "lookup", "multibyte", "refused" or the number of its map
  map    its number, and what each byte from 0x80, and "~", is read as; null where it is no character
  names  "start" or "name", and the ranges past ASCII of what a name begins with or holds, in a document of UTF-8
"""
import encodings, pkgutil, random, re, warnings
from encodings.aliases import aliases
from xml.parsers import expat

from pycompat_tables import _labs

CRATE = "records"

XML = "http://www.w3.org/XML/1998/namespace"
XMLNS = "http://www.w3.org/2000/xmlns/"


class _Entity(Exception):
    pass


def _universal(name):
    return "{" + name if "}" in name else name


def _end_of(raw, at):
    """The place after an element, from the byte expat gives at its end: its end tag's "<", or already that place"""
    for less, slash, more in ((b"<", b"/", b">"), (b"<\0", b"/\0", b">\0"), (b"\0<", b"\0/", b"\0>")):
        if raw.startswith(less + slash, at):
            found = raw.find(more, at)
            while (found - at) % len(more):
                found = raw.find(more, found + 1)
            return found + len(more)
    return at


def parse(mode, raw):
    events = []

    def done(end):
        return {"events": events, "end": end}

    if mode == "refuse":
        common, _ = _labs.server()
        try:
            common.refuse_xml_decls(raw, "declared")
        except ValueError:
            return done("declared")
    p = expat.ParserCreate(None, "}")
    p.ordered_attributes = True

    def start(name, attrs):
        pairs = [[_universal(k), v] for k, v in zip(attrs[::2], attrs[1::2])]
        events.append(["S", _universal(name), pairs, p.CurrentByteIndex])

    def end(name):
        at = p.CurrentByteIndex
        # an element written <a/> has nothing between its start and its end
        empty = events[-1][0] == "S" and any(raw[:at].endswith(e) for e in (b"/>", b"/\0>\0", b"\0/\0>"))
        events.append(["E", _universal(name), at if empty else _end_of(raw, at)])

    def entity(*_):
        raise _Entity

    p.StartElementHandler, p.EndElementHandler = start, end
    p.CharacterDataHandler = lambda text: events.append(["T", text, p.CurrentByteIndex])
    p.EntityDeclHandler = entity
    try:
        p.Parse(raw, True)
    except _Entity:
        return done("declared")
    except expat.ExpatError as e:
        return done(str(e))
    except LookupError:
        return done("lookup")
    except UnicodeError:
        return done("lookup")
    except ValueError as e:
        assert "multi-byte" in str(e), e
        return done("multibyte")
    return done("ok")


HAND = [
    b"", b" ", b"\n", b"<a/>", b"<a></a>", b"<a ></a >", b"<a><b></a>", b"<a></b>", b"<a/><b/>", b"<a/>x", b"x<a/>", b"x",
    b"1", b"=", b'"x"', b"'x", b"#a", b")", b"]", b"]]>", b"%a;", b"% ", b",", b"|", b"[", b">", b"(", b"<", b"<a", b"<a ",
    b'<a x="', b'<a x="1"', b"<a x=1/>", b'<a x="1"y="2"/>', b"<a//>", b"<a/ >", b"<1/>", b'<a 1="2"/>', b"</a>", b"<!x><a/>",
    b"<a><!x></a>", b"<a><!-x></a>", b"<a><![CDATAx></a>", b"<a><!DOCTYPE a></a>", b"<a>", b"<a>x", b"<a>\n", b"<a>\r",
    b"<a>\r\r", b"<a>x\r", b"<a>]", b"<a>]]", b"<a>x]", b"<a>x]]", b"<a>]x", b"<a>]]x", b"<a>]]]></a>", b"<a>]]></a>",
    b"<a>x]]>y</a>", b"<a>]]]</a>", b"<a>a]b]]c</a>", b"<a>></a>", b"<a>\r\n</a>", b"\n\n<a>\r\n\r</a>",
    b"<a>a\tb\nc\rd\r\ne</a>", b"<a>a]b<![CDATA[a]b]]c\r\nd]]></a>", b"<a><![CDATA[]]></a>", b"<a><![CDATA[]]]></a>",
    b"<a><![CDATA[<&>]]></a>", b"<a><![CDATA[x", b"<a><![CDATA[x]", b"<a><![CDATA[x]]", b"<a><![CDATA[x\r",
    b"<a><![CDATA[]", b"<a><![CDATA[", b"<a><![CDAT", b"<a><![CDATA[x\xc3", b"<a><![CDATA[x\x01]]></a>",
    b"<a>&lt;&gt;&amp;&apos;&quot;&#65;&#x41;&#x10000;</a>", b"<a>&nbsp;</a>", b"<a>&amp</a>", b"<a>& </a>", b"<a>&;</a>",
    b"<a>&#;</a>", b"<a>&#x;</a>", b"<a>&#xZ;</a>", b"<a>&#0;</a>", b"<a>&#8;</a>", b"<a>&#xD800;</a>", b"<a>&#xFFFE;</a>",
    b"<a>&#x110000;</a>", b"<a>&#99999999999;</a>", b"<a>&a:b;</a>", b"<a>&", b"<a>&#1", b"&amp;<a/>",
    b'<a x="&lt;&#10;&#13;&#9; \t\r\n\r\n."/>', b'<a x = "\r\n\t&#10;&#13;&#9;"/>', b"<a x='\"' y=\"'\"/>", b'<a x="&#0;"/>',
    b'<a x="&#xZ;"/>', b'<a x="&nbsp;"/>', b'<a b="1" x="y&zz;"/>', b'<a x="<"/>', b'<a x=">]]>"/>', b'<a x="1" x="2"/>',
    b'<a x="1" y="2" x="&z;"/>', b'<a x="&z;" y="1" y="2"/>', b'<a a="" b="" c="" d="" e="" f="" g="" h="" i="" c=""/>',
    b"<a\r\n\r\n  x=\"1\"\r></b>", b"<a></a", b"<a></", b"<a><", b"<a><?p", b"<a><!", b"<a><!--x", b"<a\xc3", b'<a x="\xc3',
    b"<a><!--\xc3", b"<a>x\xc3", b"<a/>\xc3", b"<a>\xc3", b"<a>\xc3</a>", b"<a>\xff</a>", b"<a>x\xff", b"<a>x\x01</a>",
    b"<a>\x00</a>", b"<a>\x0b</a>", b"<a>\x7f\xc2\x85</a>", b"<a>\xed\xa0\x80</a>", b"<a>\xef\xbf\xbe</a>",
    b"<a>x\xef\xbf\xbf</a>", b"<a>\xef\xbc\xa1\xef\xbb\xbf</a>", b'<a x="\xef\xbf\xbe"/>', b"<!--\x01--><a/>",
    b"<a><?p \x01?></a>", b"<a>\xc3\xa9\xe2\x82\xac\xf0\x9f\x92\x8a</a>", b"<\xc3\xa9 \xc3\xa9='\xc3\xa9'></\xc3\xa9>",
    b"<\xf0\x90\x80\x80/>", b"<a>\xf0\x90\x80\x80<\xf0\x90\x80\x80/></a>", b"<a\xc2\xb7/>", b"<\xc2\xb7/>", b"<a\xc3\x97/>",
    b"<a>\xc3\xa9\r\n\xc3\xa9</b>",
    b"<a><!----></a>", b"<a><!-- - --></a>", b"<a><!-- -- --></a>", b"<a><!---></a>", b"<a><!--a---></a>",
    b"<!--x-->\n<a/>\n<!--y--><?p z?>\n", b"<a><?p?></a>", b"<a><?p x ? > ??></a>", b"<a><?p/?></a>", b"<a><? p?></a>",
    b"<a><?a:b?></a>", b"<a><?xml ?></a>", b'<a><?xml version="1.0"?></a>', b"<a><?XmL ?></a>", b"<a><?xml-x ?></a>",
    b"<?pi?><a/>", b"<a/><?xml ?>", b"<a/> ", b"<a/> <", b"<a/><!--", b"<a/><?p ?>  ", b"<a/><![CDATA[x]]>", b"<a/></a>",
    b"<a/>&amp;", b'<a/>"x"', b"<a/>\x01", b"<a/>\x00", b"<a/><!DOCTYPE a>", b"<a/>]]>", b"<a/>(", b"<a/>yz",
    # namespaces
    b'<a xmlns="u"><b x="1"/><c xmlns=""><d/></c></a>', b'<p:a xmlns:p="u" p:x="1" x="2"><p:b/></p:a>',
    b'<a xmlns:p="u"><b xmlns:p="v"><p:c/></b><p:d/></a>', b'<a><b xmlns:p="u"/><p:c/></a>', b"<p:a/>", b'<a a:b="1"/>',
    b'<a xmlns:p=""/>', b'<a xmlns=""/>', b'<a xmlns:p="u" xmlns:q="u" p:x="1" q:x="2"/>',
    b'<a xmlns:p="u" xmlns:q="v" p:x="1" q:x="2"/>', b'<a xmlns="u" xmlns="v"/>', b'<a xmlns:p="u" xmlns:p="u"/>',
    b"<a:b:c xmlns:a=\"u\"/>", b"<:a/>", b"<a:/>", b"<a:1/>", b'<a :x="1"/>', b'<a x:="1"/>', b'<a xmlns="u}v"/>',
    b'<a xmlns:p="u}v"/>', b'<a b="1" xmlns:xmlns="u"/>', b'<a xmlns:xml="u"/>', b'<a xmlns:xml=""/>',
    f'<a xmlns:xml="{XML}" xml:lang="en"/>'.encode(), f'<a xmlns:p="{XML}"/>'.encode(), f'<a xmlns="{XML}"/>'.encode(),
    f'<a xmlns="{XMLNS}"/>'.encode(), f'<a xmlns:p="{XMLNS}"/>'.encode(), b'<xml:a xml:space="default"/>', b"<xmlns:a/>",
    b'<a xmlns:p=" u\n"><p:b/></a>', b'<p:a xmlns:p="u"></q:a>', b'<p:a xmlns:p="u" xmlns:q="u"></q:a>',
    b'<a p:x="&z;" xmlns:p="u"/>', b'<q:a p:x="1"/>',
    # DOCTYPE
    b"<!DOCTYPE", b"<!DOCTYPE ", b"<!DOCTYPE>", b"<!DOCTYPE a", b"<!DOCTYPE a>", b"<!DOCTYPE a [", b"<!DOCTYPE a []",
    b"<!DOCTYPE a><a/>", b"<!DOCTYPE a []><a/>", b"<!DOCTYPE a [] >\n<a/>", b"<!DOCTYPE a [] ><!DOCTYPE a><a/>",
    b"<!DOCTYPE a []x><a/>", b"<!DOCTYPE a SYSTEM><a/>", b'<!DOCTYPE a SYSTEM "x"><a/>', b'<!DOCTYPE a SYSTEM "x" []><a/>',
    b'<!DOCTYPE a PUBLIC "x"><a/>', b'<!DOCTYPE a PUBLIC "x" "y"><a/>', b'<!DOCTYPE a PUBLIC "{" "x"><a/>',
    b'<!DOCTYPE a PUBLIC "ab\tc" "x"><a/>', b"<!DOCTYPE a x><a/>", b"<!DOCTYPE a:b><a/>", b"<!DOCTYPE 1><a/>",
    b"<!doctype a><a/>", b"<!ELEMENT a ANY><a/>", b"<![x<a/>", b"<!DOCTYPE a><!DOCTYPE a><a/>", b"<a/><!ELEMENT>",
    b"<!-- c --><!DOCTYPE a><a/>", b"\n<?p?><!DOCTYPE a [ ]><a/>", b"<!DOCTYPE a [<!ELEMENT a ANY>]><a/>",
    b"<!DOCTYPE a [<!ELEMENT a EMPTY >\n<!ELEMENT b (#PCDATA)><!ELEMENT c (#PCDATA|a|b)*><!ELEMENT d (a,(b|c)*,d?)+>]><a/>",
    b"<!DOCTYPE a [<!ELEMENT a (#PCDATA)*>]><a/>", b"<!DOCTYPE a [<!ELEMENT a (#PCDATA|b)>]><a/>",
    b"<!DOCTYPE a [<!ELEMENT a (b,c|d)>]><a/>", b"<!DOCTYPE a [<!ELEMENT a ()>]><a/>", b"<!DOCTYPE a [<!ELEMENT a b>]><a/>",
    b"<!DOCTYPE a [<!ELEMENT a (b)) >]><a/>", b"<!DOCTYPE a [<!ELEMENT>]><a/>", b"<!DOCTYPE a [<!FOO>]><a/>",
    b"<!DOCTYPE a [<!FOO x>]><a/>", b"<!DOCTYPE a [x]><a/>", b"<!DOCTYPE a [<a/>]><a/>", b"<!DOCTYPE a [<![INCLUDE[]]>]><a/>",
    b'<!DOCTYPE a [<!ATTLIST a x CDATA #IMPLIED y (b|c|1) #REQUIRED z NOTATION (n|m) #IMPLIED w ID #IMPLIED><!ATTLIST z w CDATA #FIXED "v">]><a/>',
    b"<!DOCTYPE a [<!ATTLIST a>\n<!ATTLIST b x NMTOKENS #IMPLIED>]><a/>", b"<!DOCTYPE a [<!ATTLIST a x BAD #IMPLIED>]><a/>",
    b"<!DOCTYPE a [<!ATTLIST a x CDATA>]><a/>", b'<!DOCTYPE a [<!ATTLIST a x CDATA "&z;">]><a/>',
    b'<!DOCTYPE a [<!ATTLIST a x CDATA "<">]><a/>', b'<!DOCTYPE a [<!ATTLIST a x CDATA "&">]><a/>',
    b'<!DOCTYPE a [<!NOTATION n SYSTEM "x"><!NOTATION m PUBLIC "p"><!NOTATION o PUBLIC "p" "s" >]><a/>',
    b"<!DOCTYPE a [<!NOTATION n>]><a/>", b"<!DOCTYPE a [<!-- <!ENTITY> --><?p ?>]><a/>",
    b'<!DOCTYPE a [<!ENTITY e "x">]><a>&e;</a>', b'<!DOCTYPE a [<!ENTITY % p "x">]><a/>',
    b'<!DOCTYPE a [<!ENTITY x SYSTEM "file:///nowhere">]><a>&x;</a>', b'<!DOCTYPE a SYSTEM "x"><a/>',
    b'<!DOCTYPE l [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;&a;"><!ENTITY c "&b;&b;&b;&b;&b;">]><l>&c;</l>',
    # the XML declaration and encodings
    b'<?xml version="1.0"?><a/>', b"<?xml version='1.1' encoding='UTF-8' standalone='yes' ?>\n<a/>",
    b'<?xml version="1.0" standalone="no"?><a/>', b'<?xml version="1.0"?>', b'<?xml version="1.0"?>x',
    b' <?xml version="1.0"?><a/>', b'<!-- x --><?xml version="1.0"?><a/>', b'<?xml version="1.0"?><?xml version="1.0"?><a/>',
    b"<?xml bad?><a/>", b"<?xml?><a/>", b"<?xml ?><a/>", b"<?XML version='1.0'?><a/>", b'<?xml encoding="utf-8"?><a/>',
    b'<?xml version="1.0"encoding="utf-8"?><a/>', b'<?xml version="1.0" encoding=""?><a/>',
    b'<?xml version="1.0" encoding="1x"?><a/>', b'<?xml version="1.0" encoding="a b"?><a/>',
    b'<?xml version="1.0" standalone="maybe"?><a/>', b'<?xml version="1.0" encoding="utf-8" x="1"?><a/>',
    b'<?xml version="1.0" standalone="yes" x="1"?><a/>', b'<?xml version = "1.0" ?><a/>', b'<?xml version="1.0?><a/>',
    b"<?xml version=1.0?><a/>", b'<?xml version="1.0" ??><a/>', b'<?xml version="a>b"?><a/>',
    b'<?xml version="1.0" encoding="utf-16"?><a/>', b'<?xml version="1.0" encoding="UTF-16LE"?><a/>',
    b'<?xml version="1.0" encoding="nope"?><a/>', b'<?xml version="1.0" encoding="cp037"?><a/>',
    b'<?xml version="1.0" encoding="euc-jp"?><a/>', b'<?xml version="1.0" encoding="utf8"?><a>\xc3\xa9</a>',
    b'<?xml version="1.0" encoding="us-ascii"?><a>\xe9</a>', b'<?xml version="1.0" encoding="ISO-8859-1"?><a>\xe9\x85\r\n</a>',
    b'\xef\xbb\xbf<?xml version="1.0" encoding="iso-8859-1"?><a>\xe9</a>',
    b'\xef\xbb\xbf<?xml version="1.0" encoding="utf-16"?><a/>',
    b'<?xml version="1.0" encoding="windows-1252"?><a x="\x80">\x93q\x94</a>',
    b'<?xml version="1.0" encoding="windows-1252"?><a>\x81</a>', b'<?xml version="1.0" encoding="windows-1252"?><\xc9/>',
    # where only an ASCII character will do, half a character is no character
    b"<a x=\xc3", b"<!DO\xc3", b'<r x="1"\xc3', b"<a><!-\xc3", b"<a><!--!--\xc3", b"<a/\xc3", b'<a x="&\xc3', b"<a>&\xc3",
    b"<a ></a\xc3", b"<a/><\xc3", b"<\xc3]", b"<a/><\xc3]", b"<!DOCTYPE r [<\xc3]", b'"x"\xc3', b"<a><![CD\xffAT",
    b"<a><![C]", b"<a><![Ca/DATA[x]", b"<a></a:>", b"<a></q:>", b"<a></a::b>",
    # the ends of the prolog's tokens, and colons in it
    b"]]", b"<a/>]]", b"]\x00", b"<a/>]\x00", b"<!OCTYPE%\x00a>", b":?p", b"<a/>:?p", b"-->:\n<a/>", b"<!DOCTYPE a:",
    b"<!DOCTYPE a:><a/>", b"<!DOCTYPE a:b:c []><a/>", b"<!DOCTYPE :a x><a/>", b"<!DOCTYPE a: [<!ELEMENT a ANY>]><a/>",
    b"<!DOCTYPE a [<!ELEMENT :a ANY>]><a/>", b'<!DOCTYPE a [<!NOTATION p:n PUBLIC "p">]><a/>',
    # byte order marks and the first bytes
    b"\xef\xbb\xbf", b"\xef\xbb\xbfx", b"\xef\xbb\xbf<a/>", b"\xef\xbb\xbf<a></b>", b"\xef\xbb\xbf ", b"\xef\xbb", b"\xef",
    b"\xff", b"\xfe", b"\xff\xfe", b"\xfe\xff", b"\x00", b"\x00<", b"<\x00", b"\x00\x00", b"a\x00", b"\xc3",
]

BASES = [
    b'<?xml version="1.0" encoding="UTF-8"?>\n<!-- made up -->\n<r xmlns="urn:x" xmlns:q="urn:q">\r\n'
    b'  <q:a q:b="1&amp;2" c=\'&#xE9;\'>t\xc3\xa9xt]]<![CDATA[<k>]]]></q:a><?p d?>\n  <e/>&lt;\n</r>\n<!--z-->\n',
    b'<!DOCTYPE r [<!ELEMENT r (a|b)*><!ATTLIST a x CDATA #IMPLIED><!NOTATION n PUBLIC "p">]>\n<r><a x="1">y</a></r>',
    b'<!DOCTYPE r PUBLIC "-//x//y" "r.dtd" [ <!-- c --> ]><r>\n</r>',
]


def _wide(doc, codec, mark):
    return mark + doc.decode("utf-8").encode(codec)


# asked after the others: what is cut out of HAND and changed at random stays as it is
MORE = [
    # an encoding declared on the first line, its end tag's column, with a byte order mark and without
    *[mark + b'<?xml version="1.0" encoding="%s"?><a></b>' % name for mark in (b"", b"\xef\xbb\xbf")
      for name in (b"us-ascii", b"ascii", b"utf-8", b"utf8", b"iso-8859-1", b"windows-1252")],
    # `<` and a character past ASCII that begins no name
    *[before + c for before in (b"<", b"<a><", b"<a/><", b"<!DOCTYPE a [<") for c in
      (b"\xef\xbf\xbe", b"\xef\xbf\xbf", b"\xc3\x97", b"\xed\xa0\x80")],
]


def documents():
    docs = list(HAND)
    marks = (("utf-16-le", b"\xff\xfe"), ("utf-16-be", b"\xfe\xff"), ("utf-16-le", b""), ("utf-16-be", b""))
    small = [d for d in HAND[::7] if _decodes(d)]
    for codec, mark in marks:
        docs += [_wide(d, codec, mark) for d in small]
        docs += [_wide(b'<?xml version="1.0" encoding="%s"?><a>\xc3\xa9</a>' % name, codec, mark) for name in
                 (b"utf-16", b"UTF-16LE", b"UTF-16BE", b"utf-8", b"iso-8859-1", b"us-ascii", b"windows-1252", b"nope",
                  b"cp037", b"euc-jp", b"utf_16")]
    for tail in (b"x", b"\x00", b"\x00\xd8", b"\x00\xdc", b"\x00\xd8<\x00", b"\x00\xd8\x00", b"\x01\x00", b"\xfe\xff"):
        docs.append(b"\xff\xfe<\x00a\x00>\x00" + tail)
        docs.append(b"\xff\xfe<\x00a\x00/\x00>\x00" + tail)
    # half a UTF-16 unit at the end
    for cut in ("<!DOCTYPE r ", "<!DOCTYPE r PUBLIC ", "<!DOCTYPE r PUBLIC", "<!DOCTYPE r [", "<!DOCTYPE r", "<a><![CDATA[x",
                "<a>x]", "<a>\r", "-", "<a/> "):
        docs.append(b"\xff\xfe" + cut.encode("utf-16-le") + b"x")
    # text converted from another encoding comes in pieces
    for codec in ("utf-8", "us-ascii", "iso-8859-1", "windows-1252"):
        head = b'<?xml version="1.0" encoding="%s"?>' % codec.encode()
        body = "x" * 1500 if codec in ("utf-8", "us-ascii") else "é" * 700 + "x" * 1500 + "é"
        docs.append(head + ("<a>" + body + "<![CDATA[" + body + "]]></a>").encode(codec))
    docs.append(_wide(("<a>" + "x" * 1021 + "€" + "\U0001f48a" * 300 + "</a>").encode(), "utf-16-le", b"\xff\xfe"))
    for base in BASES:
        docs += [base[:n] for n in range(len(base))]
        docs.append(base)
    rng = random.Random(3)
    changes = b"<>&;/=\"'?![]-#%:. \r\n\tax1{}()|,*+\x00\x01\xc3\xa9\xff"
    every = BASES + [_wide(BASES[0], "utf-16-le", b"\xff\xfe")]
    for _ in range(700):
        doc = bytearray(rng.choice(every))
        at = rng.randrange(len(doc))
        kind = rng.randrange(3)
        doc[at:at + (kind != 1)] = b"" if kind == 2 else bytes([rng.choice(changes)])
        docs.append(bytes(doc))
    return docs + MORE


def _decodes(doc):
    try:
        doc.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return not doc.startswith((b"\xef\xbb\xbf", b"<?xml"))


def _rows():
    seen = set()
    for raw in documents():
        for mode in ("refuse", "subset"):
            # the Rust refuses a parameter entity's reference, and a DOCTYPE outside it is read alike in both
            if mode == "subset" and (b"<!DOCTYPE" not in raw or re.search(rb"%[a-z]", raw)):
                continue
            if (mode, raw) in seen:
                continue
            seen.add((mode, raw))
            yield _labs.line("doc", mode, [raw.decode("latin-1"), parse(mode, raw)])


def _codec_names():
    modules = [m.name for m in pkgutil.iter_modules(encodings.__path__) if m.name != "aliases"]
    names = set(modules) | set(aliases)
    names |= {n.replace("_", "-") for n in names} | {n.upper() for n in names}
    names |= {"UTF-8", "Utf-16", "ISO-8859-1", "Us-Ascii", "Windows-1252", "cp-1252", "latin.1", "iso8859.1", "utf8",
              "mbcs", "no-such-codec", "x", "aliases", "iso--8859--2", "ISO_8859-15"}
    return sorted(n for n in names if re.fullmatch(r"[A-Za-z][A-Za-z0-9._-]*", n))


def _byte(name, byte):
    got = parse("refuse", b'<?xml version="1.0" encoding="%s"?><a>%c</a>' % (name.encode(), byte))
    return "".join(e[1] for e in got["events"] if e[0] == "T") if got["end"] == "ok" else None


def _codecs():
    maps = []
    for name in _codec_names():
        end = parse("refuse", b'<?xml version="1.0" encoding="%s"?><a/>' % name.encode())["end"]
        if name.lower() in ("utf-16", "utf-16le", "utf-16be"):
            said = "utf-16"
        elif end == "ok":
            read = [_byte(name, b) for b in [ord("~"), *range(128, 256)]]
            if read not in maps:
                maps.append(read)
            said = maps.index(read)
        else:
            said = "refused" if end.startswith("unknown encoding") else end
        yield _labs.line("codec", name, said)
    for number, read in enumerate(maps):
        yield _labs.line("map", number, read)


def _names():
    for kind, before in (("start", ""), ("name", "a")):
        ranges = []
        for c in range(128, 0x11000):
            if 0xD800 <= c < 0xE000:
                continue
            p = expat.ParserCreate()
            try:
                p.Parse(f"<{before}{chr(c)}/>".encode(), True)
            except expat.ExpatError:
                continue
            if ranges and ranges[-1][1] == c - 1:
                ranges[-1][1] = c
            else:
                ranges.append([c, c])
        yield _labs.line("names", kind, ranges)


def lines():
    with warnings.catch_warnings():
        # a codec of Python's escapes warns about bytes that are no escape
        warnings.simplefilter("ignore", DeprecationWarning)
        return [*_rows(), *_codecs(), *_names()]
