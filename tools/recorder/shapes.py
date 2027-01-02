#!/usr/bin/env python3
"""Each route's parameters and body, field by field, from pydantic's own core schema of what FastAPI reads them with;
scenes/README.md states the file.

  python3 -I -B tools/recorder/shapes.py --code ROOT --out FILE [--any-versions]

routes(app) and Node are what over_http.py makes the wrong forms from. A schema of a kind not known here raises, so
that nothing is left out. Exit 0: written; 2: nothing written."""
import argparse, dataclasses, json, os, shutil, subprocess, sys, tempfile, typing

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [p for p in (HERE, os.path.dirname(HERE)) if p not in sys.path]
import record   # noqa: E402

COLUMNS = ("method", "path", "in", "field", "type", "needed", "default", "limits")
LIMITS = ("strict", "ge", "gt", "le", "lt", "multiple_of", "min_length", "max_length", "pattern", "allow_inf_nan")
SCALARS = ("str", "int", "float", "bool", "any")


@dataclasses.dataclass
class Node:
    """One value a request holds: its kind ("str", "int", "float", "bool", "any", "literal", "list", "dict", "union",
    or a model's name, with fields), its limits, whether null is taken and whether it has to be there."""
    kind: str
    limits: dict = dataclasses.field(default_factory=dict)
    null: bool = False
    needed: bool = True
    default: str = ""
    fields: dict = None   # a model's: {name: Node}
    item: object = None   # a list's
    key: object = None    # a dict's
    value: object = None
    choices: list = None   # a union's
    expected: list = None   # a literal's


def node(schema, refs):
    """The Node of a pydantic core schema."""
    kind = schema["type"]
    if kind == "definitions":
        refs.update({one["ref"]: one for one in schema["definitions"]})
        return node(schema["schema"], refs)
    if kind == "definition-ref":
        return node(refs[schema["schema_ref"]], refs)
    if kind == "nullable":
        out = node(schema["schema"], refs)
        out.null = True
        return out
    if kind == "default":
        out = node(schema["schema"], refs)
        given = schema["default_factory"]() if "default_factory" in schema else schema.get("default")
        out.needed, out.default = False, json.dumps(given, separators=(",", ":"), default=str)
        return out
    if kind in ("function-after", "function-before", "function-wrap"):
        out = node(schema["schema"], refs)
        out.limits["validator"] = schema["function"]["function"].__qualname__
        return out
    if kind == "model":
        out = node(schema["schema"], refs)
        out.kind = schema["cls"].__name__
        if schema.get("config", {}).get("extra_fields_behavior") == "forbid":
            out.limits["extra"] = "forbid"
        return out
    limits = {name: schema[name] for name in LIMITS if name in schema}
    if kind == "model-fields":
        return Node("model", limits, fields={f["validation_alias"] if "validation_alias" in f else name:
                                             node(f["schema"], refs) for name, f in schema["fields"].items()})
    if kind in SCALARS:
        return Node(kind, limits)
    if kind == "literal":
        return Node(kind, expected=list(schema["expected"]))
    if kind == "list":
        return Node(kind, limits, item=node(schema.get("items_schema", {"type": "any"}), refs))
    if kind == "dict":
        return Node(kind, limits, key=node(schema.get("keys_schema", {"type": "any"}), refs),
                    value=node(schema.get("values_schema", {"type": "any"}), refs))
    if kind == "union":
        return Node(kind, limits, choices=[node(c[0] if isinstance(c, tuple) else c, refs) for c in schema["choices"]])
    raise ValueError(f"a schema of a kind not known: {kind}")


def read(annotation):
    """The Node of a type."""
    from pydantic import TypeAdapter
    return node(TypeAdapter(annotation).core_schema, {})


@dataclasses.dataclass
class Route:
    method: str
    path: str
    route: object   # its APIRoute
    params: list   # [("path" or "query", name, Node, the ModelField)]
    body: object   # the body's Node, or None


def _params(dependant):
    for inner in dependant.dependencies:
        yield from _params(inner)
    yield from (("path", p) for p in dependant.path_params)
    yield from (("query", p) for p in dependant.query_params)


def routes(app):
    """A Route for each method of each of the app's API routes, in routing order."""
    from server import route_policy
    out = []
    for r in route_policy.api_routes(app):
        params = {}
        for where, p in _params(r.dependant):
            info = p.field_info
            one = read(typing.Annotated[info.annotation, info])
            one.needed = info.is_required()
            one.default = "" if one.needed else json.dumps(info.default, separators=(",", ":"), default=str)
            params[where, p.alias] = (where, p.alias, one, p)
        body = None
        if r.body_field is not None:
            info = r.body_field.field_info
            body = read(info.annotation)
            body.needed = info.is_required()
        ordered = sorted(params.values(), key=lambda p: p[0] != "path")   # (a stable sort: the path's first)
        out += [Route(method, r.path, r, ordered, body) for method in sorted(r.methods)]
    return out


def below(field, one):
    """(field, Node) of one and of every value inside it: a model's field after a dot, a list's item as [], a dict's
    key as {key} and value as {}, a union's choice as |0, |1."""
    yield field, one
    for name, inner in (one.fields or {}).items():
        yield from below(f"{field}.{name}" if field else name, inner)
    if one.item is not None:
        yield from below(field + "[]", one.item)
    if one.key is not None:
        yield from below(field + "{key}", one.key)
        yield from below(field + "{}", one.value)
    for i, choice in enumerate(one.choices or ()):
        yield from below(f"{field}|{i}", choice)


def row(field, one):
    """(field, type, needed, default, limits) in words."""
    limits = [name if name == "strict" and value is True else f"{name}={value}" for name, value in one.limits.items()]
    if one.expected is not None:
        limits.append("expected=" + json.dumps(one.expected, separators=(",", ":")))
    return (field, one.kind + ("|null" if one.null else ""), "yes" if one.needed else "no", one.default,
            " ".join(limits))


def body_rows(route):
    return [row(*found) for found in below("", route.body)] if route.body else []


def table(app):
    """The file's lines: each route's parameters, then its body (the field "") and everything inside it."""
    lines = ["\t".join(COLUMNS)]
    for r in routes(app):
        rows = [(where, *row(*found)) for where, name, one, _ in r.params for found in below(name, one)]
        rows += [("body", *found) for found in body_rows(r)]
        lines += ["\t".join((r.method, r.path, *each)) for each in rows]
    return "".join(line + "\n" for line in lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Write each route's parameters and body.")
    parser.add_argument("--code", required=True)
    parser.add_argument("--fixtures", help="unused (in_image.sh gives it)")
    parser.add_argument("--out", required=True)
    parser.add_argument("--any-versions", action="store_true")
    parser.add_argument("--work", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    args.code, args.out = os.path.abspath(args.code), os.path.abspath(args.out)
    if not os.path.isdir(os.path.join(args.code, "server")):
        print("Not recording: --code has no server folder.", file=sys.stderr)
        return 2
    if not args.any_versions and (other := record.differing(args.code)):
        print(f"Not recording: the installed packages aren't the pinned ones: {', '.join(other)}.", file=sys.stderr)
        return 2
    if args.work:   # the server is imported with every folder of its own inside this one
        sys.path.insert(0, args.code)
        from server import main as app
        with open(args.out, "w", encoding="utf-8", newline="\n") as f:
            f.write(table(app.app))
        return 0
    work = os.path.realpath(tempfile.mkdtemp(prefix="sanguity-rec-"))
    try:
        os.mkdir(os.path.join(work, "tmp"))
        command = [sys.executable, "-s", "-P", "-B", os.path.abspath(__file__), "--code", args.code, "--out", args.out,
                   "--any-versions", "--work", work]
        return subprocess.run(command, env=record._env(work, "UTC"), cwd=work, stdin=subprocess.DEVNULL,
                              timeout=600).returncode
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
