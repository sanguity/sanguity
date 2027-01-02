"""The canonical form everything the reference recorder writes is in. README.md beside this file states every rule: a
second writer works from it, so a change here is a change there, and a new FORMAT.

Standard library only; pypdf, which the server already uses, is imported when a PDF is taken apart."""
import hashlib, io, json, math, re, zipfile
from json.encoder import encode_basestring_ascii

FORMAT = 1

# two surrogates side by side, which JSON's escapes can't tell from the one character above U+FFFF
_PAIR = re.compile("[\ud800-\udbff][\udc00-\udfff]")
_RUN = re.compile(r"[A-Za-z0-9_-]{8,}")   # where a random value (hex or URL-safe base64) can be


class Randoms:
    """Finds a case's random values in text: what a comparison renames, and what a summary's hashes leave out. One
    shorter than 8 characters or all digits is ordinary text too, so it is never taken for one."""

    def __init__(self, values):
        self.values = {v for v in values if len(v) >= 8 and not v.isdigit()}
        self.lengths = sorted({len(v) for v in self.values}, reverse=True)

    def split(self, text):
        """[text, random value, text, …, text]: at each place the longest that is there."""
        out, done = [], 0
        shortest = self.lengths[-1] if self.values else 0
        for run in _RUN.finditer(text) if self.values else ():
            i = run.start()
            if run.end() - i < shortest:   # none fits
                continue
            while i < run.end():
                for n in self.lengths:
                    if i + n <= run.end() and text[i:i + n] in self.values:
                        out += [text[done:i], text[i:i + n]]
                        i = done = i + n
                        break
                else:
                    i += 1
        out.append(text[done:])
        return out

    def numbered(self, text):
        """(text with each random value as its number by first appearance, between two U+0001, which canonical text
        never holds; the values in that order)."""
        parts, numbers = self.split(text), {}
        for i in range(1, len(parts), 2):
            parts[i] = f"\x01{numbers.setdefault(parts[i], len(numbers) + 1)}\x01"
        return "".join(parts), list(numbers)


class Num:
    """A number read back, as it was written."""
    __slots__ = ("text",)

    def __init__(self, text):
        self.text = text

    def __eq__(self, other):
        return isinstance(other, Num) and self.text == other.text

    def __hash__(self):
        return hash(self.text)

    def __repr__(self):
        return f"Num({self.text!r})"


class Obj(list):
    """An object read back: its (key, value) pairs in order, the keys as written. Never equal to an array."""
    __hash__ = None

    def __eq__(self, other):
        return isinstance(other, Obj) and list.__eq__(self, other)

    def __ne__(self, other):
        return not self == other


class Refused:
    """What raised instead of giving a value: the exception type's name and its words."""
    __slots__ = ("kind", "words")

    def __init__(self, kind, words):
        self.kind, self.words = kind, words


class _Written:
    """A value's text already made, as if it stood alone."""
    __slots__ = ("text",)

    def __init__(self, text):
        self.text = text


def loads(text):
    def constant(name):
        raise ValueError(f"{name} isn't in the canonical form")
    return json.loads(text, parse_int=Num, parse_float=Num, parse_constant=constant, object_pairs_hook=Obj)


def dumps(value):
    """value in the canonical form, with the newline that ends a file. TypeError or ValueError naming the path (never a
    value) for what the form can't hold."""
    out = []
    _write(value, "", 0, out)
    out.append("\n")
    return "".join(out)


def tight(text):
    """A file of the canonical form without its spacing, a list's entries (a case's steps) each on a line of its own: the
    form of the acts' files, too many for the room otherwise."""
    value = json.loads(text)
    one = lambda v: json.dumps(v, sort_keys=False, separators=(",", ":"))   # noqa: E731
    return "[\n" + ",\n".join(map(one, value)) + "\n]\n" if isinstance(value, list) else one(value) + "\n"


def _at(path):
    return path or "value"


def _string(s, path):
    if _PAIR.search(s):
        raise ValueError(f"{_at(path)}: two surrogates side by side, which would read back as one character")
    return encode_basestring_ascii(s)


def _int(v, path):
    try:
        return int.__repr__(v)
    except ValueError:   # Python's own limit on an integer's text
        raise ValueError(f"{_at(path)}: an integer of more than 4,300 digits") from None


def _is(v, module, name):
    """Whether v is exactly the server's class of that name (known by name: canon.py doesn't import the server)."""
    return type(v).__module__ == module and type(v).__qualname__ == name


def _decimal(v):
    """A FHIR number kept as written (its .text)."""
    return _is(v, "server.importers.fhir", "Decimal")


# A plain type is taken only as itself: a subclass can carry what its plain form would drop. The subclasses written on
# purpose are named here, each with what it carries.

def _key(key, path):
    kind = type(key)
    if kind is str:
        return "~" + key if key.startswith("~") else key
    if key is None or kind is bool:
        return {None: "null", True: "true", False: "false"}[key]
    if kind is int:
        return _int(key, path)
    if kind is float:
        return float.__repr__(key)
    if _decimal(key):
        return key.text
    raise TypeError(f"{_at(path)}: a {kind.__name__} as a key")


def _write(v, path, depth, out):
    kind = type(v)
    if v is None:
        out.append("null")
    elif kind is bool:
        out.append("true" if v else "false")
    elif kind is str:
        out.append(_string(v, path))
    elif kind is int:
        out.append(_int(v, path))
    elif kind is float:
        if math.isfinite(v):
            out.append(float.__repr__(v))
        else:
            _object([("~float", float.__repr__(v))], path, depth, out)
    elif _decimal(v):
        _object([("~decimal", v.text)], path, depth, out)
    elif _is(v, "server.importers.common", "Check"):
        _object([("~check", str.__str__(v))], path, depth, out)
    elif _is(v, "server.importers.common", "NotRead"):
        _object([("~notread", [str.__str__(v), v.file, v.why])], path, depth, out)
    elif kind is Refused:
        _object([("~refused", [v.kind, v.words])], path, depth, out)
    elif kind is Num:
        out.append(v.text)
    elif kind is _Written:   # its lines moved in to where it stands (a string never holds a newline)
        out.append(v.text.replace("\n", "\n" + " " * depth))
    elif kind is Obj:
        _object(v, path, depth, out)
    elif kind is list or kind is tuple:
        _array(v, path, depth, out)
    elif kind is dict:
        pairs = {}
        for key, item in v.items():
            name = _key(key, path)
            if name in pairs:
                raise ValueError(f"{_at(path)}: two keys are written the same")
            pairs[name] = item
        _object(pairs.items(), path, depth, out)
    elif kind is set or kind is frozenset:
        def alone(item):
            text = []
            _write(item, path + "{}", 0, text)
            return "".join(text)
        # each item written once: sorting by the text and then writing it again doubles at every set inside a set
        _object([("~set", [_Written(t) for t in sorted(map(alone, v))])], path, depth, out)
    elif kind is bytes or kind is bytearray:
        _object([("~bytes", [len(v), hashlib.sha256(v).hexdigest()])], path, depth, out)
    else:
        raise TypeError(f"{_at(path)}: a {kind.__name__}, which has no canonical form")


def _array(items, path, depth, out):
    if not items:
        out.append("[]")
        return
    pad = "\n" + " " * (depth + 1)
    for i, item in enumerate(items):
        out.append(("," if i else "[") + pad)
        _write(item, f"{path}[{i}]", depth + 1, out)
    out.append("\n" + " " * depth + "]")


def _object(pairs, path, depth, out):
    """pairs: keys as they're written."""
    if not pairs:
        out.append("{}")
        return
    pad = "\n" + " " * (depth + 1)
    for i, (key, item) in enumerate(pairs):
        out.append(("," if i else "{") + pad + _string(key, path) + ": ")
        _write(item, f"{path}.{key}" if path else key, depth + 1, out)
    out.append("\n" + " " * depth + "}")


# ---------------------------------------------------------------- files whose packed bytes depend on zlib

def pdf(data):
    """What a PDF's pages show, unpacked, with its title, author, producer and language. ValueError for one that draws something
    the form doesn't cover, so that it is never left out."""
    import pypdf
    reader = pypdf.PdfReader(io.BytesIO(data))
    numbers = {page.indirect_reference.idnum: i for i, page in enumerate(reader.pages)}
    out = {}
    for name, holder, key in (("title", reader.metadata, "/Title"), ("author", reader.metadata, "/Author"),
                              ("producer", reader.metadata, "/Producer"), ("language", reader.root_object, "/Lang")):
        if holder is not None and key in holder:
            out[name] = _plain(holder[key], numbers)
    out["pages"] = [_page(page, reader, numbers) for page in reader.pages]
    return out


def _page(page, reader, numbers):
    import pypdf
    contents = page["/Contents"] if "/Contents" in page else []
    streams = contents if isinstance(contents, list) else [contents]
    resources = page["/Resources"] if "/Resources" in page else {}
    fonts = resources["/Font"] if "/Font" in resources else {}
    xobjects = resources["/XObject"] if "/XObject" in resources else {}
    drawn = {}
    for operands, operator in pypdf.generic.ContentStream(contents, reader).operations if streams else []:
        if operator != b"Do":
            continue
        name = str.__str__(operands[0])
        if name not in xobjects or xobjects[name]["/Subtype"] != "/Image":
            raise ValueError("a page draws something other than a picture of its own resources")
        drawn[name] = _image(xobjects[name], numbers)
    links = []
    for ref in page["/Annots"] if "/Annots" in page else []:
        note = ref.get_object()
        if note.get("/Subtype") == "/Link":
            links.append({"box": _plain(note["/Rect"], numbers),
                          "target": {k: _plain(note.raw_get(k), numbers) for k in ("/A", "/Dest") if k in note}})
    return {"size": [_plain(n, numbers) for n in page.mediabox], "rotate": int(page.rotation),
            # latin-1: every byte is one character, U+0000 to U+00FF
            "content": [s.get_object().get_data().decode("latin-1") for s in streams],
            "fonts": {str.__str__(k): {name: _plain(fonts[k].get(key), numbers) for name, key in
                                       (("subtype", "/Subtype"), ("baseFont", "/BaseFont"), ("encoding", "/Encoding"))}
                      for k in fonts},
            "images": drawn, "links": links}


# the filters pypdf undoes to the bytes a second reader gets too; a JPEG or JPEG 2000 is left as it is
_FILTERS = {"/FlateDecode", "/LZWDecode", "/ASCII85Decode", "/ASCIIHexDecode", "/RunLengthDecode", "/DCTDecode", "/JPXDecode"}


def _image(image, numbers):
    packed = _plain(image["/Filter"], numbers) if "/Filter" in image else []
    if not set(packed if isinstance(packed, list) else [packed]) <= _FILTERS:
        raise ValueError("a picture packed in a way the form doesn't cover")

    def get(key):
        return _plain(image.raw_get(key), numbers) if key in image else None
    out = {"width": get("/Width"), "height": get("/Height"), "bits": get("/BitsPerComponent"),
           "colorSpace": get("/ColorSpace")}
    for name, key in (("imageMask", "/ImageMask"), ("decode", "/Decode")):
        if key in image:
            out[name] = get(key)
    for name, key in (("softMask", "/SMask"), ("mask", "/Mask")):
        if key in image:
            mask = image[key]
            out[name] = _image(mask, numbers) if hasattr(mask, "get_data") else get(key)
    out["data"] = image.get_data()
    return out


def _plain(v, numbers):
    """A PDF's object as plain values: names keep their "/" (a string that begins with "/" or "\\" gets a "\\" in front,
    so it is never taken for one), a reference to a page is its number, and a stream is its
    dictionary without what says how it is packed, and its unpacked bytes."""
    from pypdf import generic
    if isinstance(v, generic.IndirectObject):
        if v.idnum in numbers:
            return {"page": numbers[v.idnum]}
        v = v.get_object()
    if v is None or isinstance(v, generic.NullObject):
        return None
    if isinstance(v, generic.BooleanObject):
        return v.value
    if isinstance(v, int):
        return int(v)
    if isinstance(v, float):
        return float(v)
    if isinstance(v, generic.NameObject):
        return str.__str__(v)
    if isinstance(v, str):
        s = str.__str__(v)
        return "\\" + s if s.startswith(("/", "\\")) else s
    if isinstance(v, bytes):
        return bytes(v)
    if isinstance(v, list):
        return [_plain(item, numbers) for item in v]
    if isinstance(v, dict):
        stream = isinstance(v, generic.StreamObject)
        out = {str.__str__(k): _plain(v.raw_get(k), numbers) for k in v
               if not (stream and k in ("/Length", "/Filter", "/DecodeParms"))}
        if stream:
            out["data"] = v.get_data()
        return out
    raise ValueError(f"a {type(v).__name__} in a PDF")


def zipped(data, *, as_given=None):
    """The entries as [name, content, permissions, date] in the order of the zip's directory. as_given(name) says an
    entry is a file the user gave: its content is its bytes, however it is packed. permissions: the Unix mode in octal,
    at least four digits; date: the entry's own, to the even second a zip holds."""
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        return {"entries": [[i.filename, zf.read(i) if as_given and as_given(i.filename) else _entry(zf.read(i)),
                             format(i.external_attr >> 16, "04o"), "%04d-%02d-%02dT%02d:%02d:%02d" % i.date_time]
                            for i in zf.infolist()]}


def _entry(data):
    """A PDF or zip with something packed by zlib is taken apart; else text where it's UTF-8, or the bytes."""
    try:
        if data.startswith(b"%PDF-") and b"/FlateDecode" in data:
            return {"pdf": pdf(data)}
        if data.startswith(b"PK\x03\x04"):
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                deflated = any(i.compress_type != zipfile.ZIP_STORED for i in zf.infolist())
            if deflated:
                return {"zip": zipped(data)}
    except Exception:   # one that can't be read is its bytes, which differ whenever the file does
        pass
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data
