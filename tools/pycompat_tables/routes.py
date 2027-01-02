"""routes: every API route of the Python server, with what it asks and what each mode makes of it, for the Rust server's
table of routes. From tests/test_security_refresh.py's ROUTES (gate and least role), server/route_policy.py (the
verdicts), server/https_guard.py (the caps) and the app itself (what takes a body, and which routes ask a fresh check
whatever was sent, some of them after checks of their own). Fields are separated by tabs:

  r  method  path  gate  role  fresh  demo  updating  sharing  body  head  connected
  q  method  path  name  needed  kind
  f  method  path  the route that takes it, or -

`head` is 1 where the route answers HEAD beside its method, `connected` where it is a route of connected sources
(main.connected). The `q` lines are each query parameter of a route. The `f` lines are the paths that more than one route's
pattern could take, and those around them."""
import ast, itertools, os, subprocess, sys, tempfile

CRATE = "server"

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def lines():
    # in a process of its own: the server reads its settings as it is imported
    with tempfile.TemporaryDirectory() as data:
        env = {k: v for k, v in os.environ.items() if not k.startswith(("SANGUITY_", "CONNECTED_"))}
        env.update(SANGUITY_DATA=data, SANGUITY_KEY_FILE=os.path.join(data, "keys", "data_key"),
                   SANGUITY_BACKUPS=os.path.join(data, "backups"), SANGUITY_RECORDS=os.path.join(data, "records"))
        made = subprocess.run([sys.executable, os.path.abspath(__file__)], env=env, cwd=ROOT, check=True,
                              capture_output=True, text=True, encoding="ascii")
    return made.stdout.splitlines()


def listed():
    """ROUTES as tests/test_security_refresh.py writes it, read without running the tests"""
    with open(os.path.join(ROOT, "tests", "test_security_refresh.py"), encoding="utf-8") as f:
        tree = ast.parse(f.read())
    names = {"NONE": "none", "ANY": "any", "SETTLED": "settled", "USER": "user", "ADMIN": "admin"}
    assigned = next(n for n in tree.body if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "ROUTES")
    return eval(compile(ast.Expression(assigned.value), "ROUTES", "eval"), dict(names))


def fresh_first(endpoint):
    """What the endpoint's fresh check is asked for, where its own body always comes to it"""
    import inspect, textwrap
    body = ast.parse(textwrap.dedent(inspect.getsource(endpoint))).body[0].body
    for statement in body:
        call = statement.value if isinstance(statement, ast.Expr) else None
        if isinstance(call, ast.Call) and getattr(call.func, "id", "") == "fresh" and isinstance(call.args[2], ast.Constant):
            return call.args[2].value
    return "-"


def filled(template):
    """A path the template takes"""
    example = {"{name}": "eng.traineddata", "{side}": "front", "{part:path}": "a/b"}
    return "/".join(example.get(s, "7" if s.startswith("{") else s) for s in template.split("/"))


def overlaps(templates):
    """The paths two templates could both take, one template with itself too"""
    for a, b in itertools.product(templates, repeat=2):
        one, two = a.split("/"), b.split("/")
        rest = one[-1] == "{part:path}"
        if rest:
            one = one[:-1]
        if len(two) != len(one) and not (rest and len(two) > len(one)):
            continue
        pairs = list(zip(one, two))
        if any(x != y and not x.startswith("{") and not y.startswith("{") for x, y in pairs):
            continue
        path = [y if x.startswith("{") else x for x, y in pairs]
        tail = two[len(one):] if a != b else ["a", "b"]
        path += tail if rest else []
        path = "/".join("7" if s.startswith("{") else s for s in path)
        yield path
        if rest:
            yield "/".join(path.split("/")[:len(one)]) + "/"


def dependencies(dependant):
    for one in dependant.dependencies:
        yield getattr(one.call, "__name__", "")
        yield from dependencies(one)


def queried(route):
    """(name, 1 where it must be sent, its kind) of each query parameter the route or what it depends on reads"""
    def fields(dependant):
        yield from dependant.query_params
        for one in dependant.dependencies:
            yield from fields(one)

    for field in {f.alias: f for f in fields(route.dependant)}.values():
        kind = field.field_info.annotation
        named = [k for k in getattr(kind, "__args__", ()) if k is not type(None)] or [kind]
        yield field.alias, str(int(field.field_info.is_required())), named[0].__name__


def made():
    sys.path.insert(0, ROOT)
    from server import https_guard, main, route_policy

    routes = listed()
    endpoints, order = {}, route_policy.api_routes(main.app)
    for r in order:
        for m in r.methods - {"HEAD"} or {"HEAD"}:
            endpoints[(m, r.path)] = r
    assert set(endpoints) == set(routes), "ROUTES and the app differ"
    for (method, path), (gate, role) in sorted(routes.items(), key=lambda kv: (kv[0][1], kv[0][0])):
        route = endpoints[(method, path)]
        head = method != "HEAD" and "HEAD" in route.methods
        verdicts = [route_policy.verdict(mode, method, path).value for mode in ("demo", "updating", "sharing")]
        if head:
            assert verdicts == [route_policy.verdict(mode, "HEAD", path).value for mode in ("demo", "updating", "sharing")]
        _, most = https_guard.rule(filled(path))
        # a route that reads its own bytes: above what is read whole, or under a cap of its own (the share link's page)
        own = route.body_field is None and method == "POST" and most < https_guard.WHOLE
        body = f"file:{most}" if most > https_guard.WHOLE or own else "json" if route.body_field is not None else "none"
        yield ["r", method, path, gate, role or "-", fresh_first(route.endpoint), *verdicts, body, str(int(head)),
               str(int("connected" in dependencies(route.dependant)))]
        for field in queried(route):
            yield ["q", method, path, *field]
    paths = sorted(set(overlaps(sorted({p for _, p in routes}))))
    for path, method in itertools.product(paths, ("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE")):
        taken = route_policy.route_of({"type": "http", "method": method, "path": path, "app": main.app, "headers": []})
        yield ["f", method, path, taken[1] if taken else "-"]


if __name__ == "__main__":
    for fields in made():
        print("\t".join(fields))
