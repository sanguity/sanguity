"""shape_values: requests drawn for each type a route's values have, and what 0.4.2 makes of them: FastAPI and its own
pydantic read them, and server/main.py's not_as_asked answers. Fields are separated by tabs:

  b  type  content type  body  answer
  q  type  text  answer
  p  text  answer

`type` is a name below, which the Rust test has a shape for. A content type and a body are JSON strings, each character
one byte; the content type is - where there is no such header. `q` is a query's value `v`, `p` a path's whole number.
An answer is the value as json.dumps writes it, or `!`, the status and the answer as json.dumps writes that. `?` is a
value with a lone surrogate that pydantic took: 0.4.2 refuses it only where it is saved.

No body here has a comma before a closing bracket, or ends with a \\u escape: Python 3.13 says another place for either
than the 3.12 that 0.4.2 runs on."""
import json, os, random, re, sys

CRATE = "server"
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
GZIP = True   # some bodies are numbers of thousands of digits
DRAWN = 90   # bodies drawn for each type
BY_VERSION = re.compile(r",[ \t\n\r]*[\]}]|\\u[0-9a-fA-F]{4}$")

INF = float("inf")
TEXTS = ["", "a", "5", " 5 ", "5.0", "5.10", "5.", "+5", "-5", "-0", "0-5", "0-05", "-0-5", "+-5", "--5", "1_000", "0_1",
         "1__0", "_1", "1_", "0_", "0_.0", "1_0.0", "007", "00.0", "1e3", "0x1", "12a", "+", "-", " ", "\xa05", "\x1c5",
         "5\x1f", "\u20035", "5\n", "5\x00", "\u0665", "9223372036854775807", "9223372036854775808", "-9223372036854775808",
         "-9223372036854775809", "9" * 4300, "9" * 4301, "-" + "9" * 4300, "-" + "9" * 4301, "0" * 4301 + "7",
         "1" * 4300 + ".0", "1" * 4301 + ".0", " " + "1" * 4300, " " + "1" * 4301, "+" + "1" * 4301, "1" * 4301 + "x",
         ".5", "1e5", "1e400", "-1e400", "1e-400", "1_0.5", "1_e5", " 1_0 ", "nan", "NaN", "inf", "-Infinity", "+inf",
         "infinit", "1,5", "yes", "No", "ON", "oFF", "t", "F", "y", "n", "true", "FALSE", "1", "0", " yes", "1.0", "\u017f",
         "auto", "one", "one ", "two", "three", "it's", "2020-01-31", "2020-1-31", "2020-01-31\n", " 2020-01-31", "2020-01-311",
         "\u0662\u0660\u0662\u0660-01-01", "\U0001d7ce" * 4 + "-01-01", "2020\u221201-31", "ab", "abc", "\xe9" * 2,
         "\U0001f600" * 2, "\U0001f600" * 3, "\ud800", "a\udfffb", "\ud800\ud800\ud800", "\ufffd", "\U000f0000"]
VALUES = [None, True, False, 0, 1, -1, 2, 3, 5, 6, 10, 2 ** 63 - 1, 2 ** 63, -2 ** 63, -2 ** 63 - 1, 10 ** 30, 10 ** 400,
          -10 ** 400, 2 ** 53 + 1, 0.0, -0.0, 1.0, 1.5, -2.0, 2.0, 1e18, 9.2233720368547e18, 2.0 ** 63, -2.0 ** 63, 1e300, INF,
          -INF, float("nan"), 0.5, [], {}, [1], ["a"], [[]], {"a": 1}, {"a": "b"}, [None], "a" * 5, "a" * 6, {"abc": 1, "a": 1, "b": 2, "c": 3}, {"abc": 1, "a": "x", "b": 2, "c": 3}]
RAW = [   # bodies as their characters, for the type `any`, and for one with fields
    "", " ", "null", "1 2", "[1", "[1 ", '["a', '["a\\', '["a\\u12"]', '["a\\u12', '["\\u0041', '["\\ud800\\udc0"]', '["\\ud800\\u',
    '["\\ud800', '["\\x"]', '["a\tb"]', '["a\n', "['a']", '{"a" 1}', '{"a"', '{"a":', "{a:1}", '{1:2}', '{"a":1 "b":2}', "nul", "NaN",
    "-Infinity", "-", "01", "1.", "1.e5", "+1", "\u2028", "[1]]", '"a"b', '{"a":1,"a":2}', '{"a":1,"b":2,"a":"x"}', '"\\ud83d\\ude00"',
    '"\\ud83d \\ude00"', '"\\udc00\\udc00 "', '"\\ud83d\\\\ude00"', '{"\\ud800":1}', '{"\\ud800":1,"a":1}', '{"a":"\\ud800"}', '{"a":1,"c":"\\ud800"}',
    '{"a":1,"c":["\\ud800"]}', '{"a":1,"\\ud800":{"\\udc00":"\\ud801"}}', "9" * 4300, "9" * 4301, "-" + "9" * 4301, "[1, " + "9" * 4301,
    "[x, " + "9" * 4301 + "]", "1." + "0" * 9998, "1." + "0" * 9999, "[1." + "0" * 12000 + "5 , x]", "[1." + "0" * 12000 + "e, 1]",
    "1" * 12000 + "e-11990", "-" + "1" * 12000 + "e1", '["1.' + "0" * 12000 + '"]', '{"a":' + "0." + "0" * 12000 + "1}",
    "[" * 100 + "]" * 100, "[" * 101 + "]" * 101, "[" * 101, "]" + "[" * 101, '["' + "[" * 200 + '"]', '["\\"' + "[" * 200 + '"]',
    '"' + "[" * 101, '{"a":' * 100 + "1" + "}" * 100, '{"a":' * 101 + "1" + "}" * 101, "[" * 90 + "]" * 90 + "[" * 20]
ENCODINGS = ["utf-8-sig", "utf-16", "utf-16-le", "utf-16-be", "utf-32", "utf-32-le", "utf-32-be"]
ENCODED = ["1", "12", '"a"', '{"a":1}', '{"a":1,"c":"\xe9\U0001f600"}', '{"a":"\ud800"}', '["\udc00\ud800"]', '["\\\ud800"]', "[\ud800", "", " ", "x"]
BYTES = [b"\xff", b"\xfe\xff\x00", b"\xff\xfe1", b"\xff\xfe\x00\x00\x31", b"\x00\x00\xfe\xff\x00\x11\x00\x00", b"\x31\x00\x00", b"\x00",
         b'"\xc3"', b'"\xed\xa0"', b'"\xed\xa0\x80"', b'"\xed\x9f\xbf"', b'"\xed\xb0\x80\xed\xa0\x80"', b'"\xf4\x90\x80\x80"', b'"\xc0\x80"',
         b"\xef\xbb\xbf", b"\xef\xbb\xbf\xef\xbb\xbf1", b"\xef\xbb1", b'["\xff", ' + b"[" * 101, b"\x00\x00\x00\x31\x00", b'{"a":1}\xff']
KINDS = [None, "", "application/json", "application/json; charset=latin-1", "APPLICATION/Json", " application/json\t", "application/json;",
         "application/problem+json", "application/+json", "application/jsonx", "application/json/x", "application/a/b+json", "application /json", "application/ json",
         "application/json\xa0", "application/json\x85;a", "application", "text/json", "text/plain", "multipart/form-data", ";application/json",
         "application/x-www-form-urlencoded", "application/json, text/plain", "application/JSON+json"]


def lines():
    from . import _app
    return _app.asked(__file__)


def types():
    from typing import Annotated, Any, Dict, List, Literal, Optional, Union
    from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictFloat, StrictInt, StringConstraints

    def words(**limits):
        return Annotated[str, StringConstraints(**limits)]

    class Inside(BaseModel):
        n: int
        s: Optional[words(max_length=2)] = None

    class Fields(BaseModel):
        a: int
        b: Optional[str] = None
        c: Any = None
        d: List[Inside] = []
        from_: words(max_length=3) = Field("x", alias="from")
        e: Optional[Inside] = None
        f: bool = True

    class Exact(Fields):
        model_config = ConfigDict(extra="forbid")

    amount = Union[float, str]
    return {
        "any": Any, "text": str, "to 2": words(max_length=2), "to 1": words(max_length=1), "1 to 2": words(min_length=1, max_length=2),
        "2 to 3": words(min_length=2, max_length=3), "day": words(pattern=r"^\d{4}-\d{2}-\d{2}$"),
        "int": int, "int 1 to 5": Annotated[int, Field(ge=1, le=5)], "int from 1": Annotated[int, Field(ge=1, le=2 ** 63 - 1)],
        "int at least 0": Annotated[int, Field(ge=0)], "strict int": StrictInt, "float": float, "strict float": StrictFloat,
        "bool": bool, "strict bool": StrictBool, "one of 1": Literal["auto"], "one of 2": Literal["one", "it's"],
        "one of 3": Literal["one", "two", "three"], "true": Literal[True], "false": Literal[False],
        "ints": List[int], "ints 1 to 2": Annotated[List[int], Field(min_length=1, max_length=2)],
        "texts 2 to 9": Annotated[List[str], Field(min_length=2, max_length=9)], "texts to 1": Annotated[List[words(max_length=1)], Field(max_length=1)],
        "dict": dict, "dict of ints": Dict[str, int], "dict of texts": Dict[words(max_length=2), words(max_length=2)],
        "dict to 2": Annotated[Dict[words(max_length=2), int], Field(max_length=2)], "dict to 1": Annotated[Dict[str, Any], Field(max_length=1)],
        "dicts": Dict[str, Dict[str, str]],
        "amount": amount, "amount or null": Optional[amount], "how many": Union[StrictInt, StrictFloat],
        "same": Union[Literal["auto"], bool], "bool or int": Union[bool, int], "undo": Union[StrictInt, words(max_length=2)],
        "typed": Dict[words(max_length=2), Union[words(max_length=3), Annotated[Dict[words(max_length=2), words(max_length=3)], Field(max_length=2)]]],
        "fields": Fields, "exact": Exact, "fields or none": Optional[Fields], "exact or none": Optional[Exact],
        "list of fields": List[Fields],
    }


def drawn(rng, depth=0):
    """A value of any kind"""
    kind = rng.randrange(8 if depth < 3 else 5)
    if kind < 2:
        return rng.choice(TEXTS[:40] + TEXTS[55:])
    if kind < 5:
        return rng.choice(VALUES)
    if kind == 5:
        return [drawn(rng, depth + 1) for _ in range(rng.randrange(4))]
    names = ["a", "b", "c", "d", "e", "f", "from", "n", "s", "zz", "ab", "abc", "", "\xe9", "\ud800", "\ud800b"]
    return {rng.choice(names): drawn(rng, depth + 1) for _ in range(rng.randrange(6))}


def near(rng, name):
    """A value near what the type takes"""
    if name.startswith("ints"):
        return [rng.choice([1, "2", 3.0, 4, "x", 2.5, None]) for _ in range(rng.randrange(4))]
    if name.startswith("texts"):
        return [rng.choice(["a", "b", "ab", 5, "\ud800"]) for _ in range(rng.randrange(4))]
    if name in ("dicts", "typed"):
        names = ["a", "ab", "abc", "b", "\ud800"]
        inner = lambda: {rng.choice(names): rng.choice(["a", "abc", "abcd", 5, "\ud800"]) for _ in range(rng.randrange(4))}   # noqa: E731
        return {rng.choice(names): rng.choice([inner(), inner(), "abc", "abcd", 5]) for _ in range(rng.randrange(4))}
    if name.startswith("dict"):
        return {rng.choice(["a", "b", "c", "ab", "abc", "\ud800"]): rng.choice([1, "2", "ab", "abc", 5, "x", None]) for _ in range(rng.randrange(5))}
    inside = lambda: {k: rng.choice([1, "2", "x", "abc", "ab", None]) for k in ("n", "s", "zz") if rng.randrange(4)}   # noqa: E731
    fields = {"a": [1, 1, 1, "2", "x", None], "b": ["t", None, 5, "\ud800"], "c": ["t", [1.5], {"\ud800": 1}, None], "d": [[], [inside()], [inside(), 5]],
              "from": ["abc", "abcd", ""], "from_": ["abc"], "e": [inside(), None, [], "\ud800"], "f": [True, "no", 2], "zz": [1, "\ud800"],
              "\ud800": [1]}
    some = [(k, rng.choice(v)) for k, v in fields.items() if rng.randrange(8) < (7 if k == "a" else 1 if k > "y" else 3)]
    rng.shuffle(some)
    return [dict(some)] if name == "list of fields" else dict(some)


def bodies(name):
    """(content type, body) of a type"""
    rng = random.Random("shape_values " + name)
    plain = not name.startswith(("ints", "texts", "dict", "typed", "fields", "exact", "list"))
    values = VALUES + (TEXTS if plain and name not in ("any", "text") else TEXTS[:6] + TEXTS[-9:])
    values += [near(rng, name) for _ in range(0 if plain else DRAWN)]
    values += [drawn(rng) for _ in range(15 if plain else DRAWN // 2)]
    for value in values:
        yield "application/json", json.dumps(value, ensure_ascii=rng.randrange(3) > 0).encode("utf-8", "surrogatepass")
    yield None, b""
    if not plain:   # (a body that isn't JSON is bytes, which no route's type takes)
        yield "text/plain", b'{"a":1}'
    if name in ("any", "exact"):
        for text in RAW:
            yield "application/json", text.encode("utf-8", "surrogatepass")
    if name == "any":
        for text in ENCODED:
            for encoding in ENCODINGS:
                yield "application/json", text.encode(encoding, "surrogatepass")
        for raw in BYTES:
            yield "application/json", raw
    if name == "fields or none":
        for kind in KINDS:
            for raw in (b"", b'{"a":"5"}', b"[", b"[" * 101):
                yield kind, raw


def made():
    import asyncio
    sys.path.insert(0, ROOT)
    from fastapi import Body, FastAPI, Query, Response
    from fastapi.exceptions import RequestValidationError
    from pydantic import BaseModel
    from typing import Annotated, Any, Optional
    from server import main, nesting

    app = FastAPI(openapi_url=None)
    app.add_exception_handler(RequestValidationError, main.not_as_asked)

    def plain(value):
        if isinstance(value, BaseModel):
            return value.model_dump(by_alias=True)
        return {k: plain(v) for k, v in value.items()} if isinstance(value, dict) else [plain(v) for v in value] if isinstance(value, list) else value

    def held(value):
        return Response(json.dumps(plain(value), separators=(",", ":")), media_type="x/held")

    def takes(kind, **absent):
        def route(v):
            return held(v)
        route.__annotations__ = {"v": kind}
        if absent:
            route.__defaults__ = (absent["absent"],)
        return route

    kinds = types()
    for n, (name, kind) in enumerate(kinds.items()):
        absent = {"absent": None} if name.endswith("or none") else {}
        app.add_api_route(f"/b/{n}", takes(Annotated[kind, Body()], **absent), methods=["POST"], response_model=None)
    queries = {"int": int, "int or null": Optional[int], "int 0 to 1": Annotated[int, Query(ge=0, le=1)], "bool": bool, "text": str,
               "to 2": Annotated[str, Query(max_length=2)]}
    for n, (name, kind) in enumerate(queries.items()):
        app.add_api_route(f"/q/{n}", takes(kind, **({"absent": None} if "null" in name else {})), methods=["GET"], response_model=None)
    app.add_api_route("/p/{v}", takes(int), methods=["GET"], response_model=None)
    loop = asyncio.new_event_loop()

    def answer(method, path, kind=None, body=b"", query=b""):
        if nesting.too_deep(body):   # as main._body_refused asks it, before anything reads the body
            return "!400 " + json.dumps({"detail": "That request is nested too deeply to be read."}, separators=(",", ":"))
        came, out = [{"type": "http.request", "body": body, "more_body": False}], []

        async def receive():
            return came.pop() if came else {"type": "http.disconnect"}

        async def send(message):
            out.append(message)
        headers = [] if kind is None else [(b"content-type", kind.encode("latin-1"))]
        loop.run_until_complete(app({
            "type": "http", "http_version": "1.1", "method": method, "path": path, "root_path": "", "scheme": "http", "query_string": query,
            "headers": headers, "client": ("127.0.0.1", 1), "server": ("127.0.0.1", 80)}, receive, send))
        said = b"".join(m.get("body", b"") for m in out[1:])
        if dict(out[0]["headers"]).get(b"content-type") != b"x/held":
            return f"!{out[0]['status']} " + json.dumps(json.loads(said), separators=(",", ":"))
        try:
            json.dumps(json.loads(said), ensure_ascii=False).encode()
        except UnicodeEncodeError:
            return "?"
        return said.decode("ascii")

    for n, name in enumerate(kinds):
        for kind, body in dict.fromkeys(bodies(name)):
            if not BY_VERSION.search(body.decode("utf-8", "replace")):
                yield ["b", name, "-" if kind is None else json.dumps(kind), json.dumps(body.decode("latin-1")),
                       answer("POST", f"/b/{n}", kind, body)]
    import urllib.parse
    texts = [t for t in TEXTS if not re.search("[\ud800-\udfff]", t)]
    for n, name in enumerate(queries):
        for text in texts:
            yield ["q", name, json.dumps(text), answer("GET", f"/q/{n}", query=b"v=" + urllib.parse.quote(text).encode())]
    for text in texts:
        if text and "\n" not in text:
            yield ["p", json.dumps(text), answer("GET", f"/p/{text}")]


if __name__ == "__main__":
    for fields in made():
        print("\t".join(fields))
