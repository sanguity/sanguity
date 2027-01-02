#!/usr/bin/env python3
"""Which of the tests written for the app in their own process can ask a server that is a program of its own instead
(tests/serving.py), their bodies as they are and only the client swapped (tests/client.py), and the running of them.
The list is tests/serving_methods.txt, a method a line: its file, its class and name, and what it needs beside the server's
answers, in the test itself: http (nothing), accounts (server/'s own functions too, as to make an account), database (the
database read or written).

  python3 tests/serving_methods.py                 checks the list: 1 if a method on it patches the app or is gone; those
                                                   that could be on it and aren't are printed, and change nothing
  python3 tests/serving_methods.py --write         writes it again; refused while a method on it patches the app
  python3 tests/serving_methods.py --why FILE      each test of a file that asks the app, or may, and isn't on it, with
                                                   the reason
  python3 tests/serving_methods.py --run FILE...   runs the methods on it, each file's in a process of its own

The files are read, not run. A method is one that asks the app for something through a TestClient(main.app), itself or by a
function it calls: any request of a client (followed through the names and functions that hand one on), or one whose path
reads as one (c.get("/api/...")). It isn't on the list if it, its class's or file's set-up, or a function one of them calls changes
something a program of its own wouldn't see: a patch, a name of a server/ module set, an app or a route of the test's own, a
client at another address; or if it reads what only the app's own process has (its log, what it prints, its memory) or does
what the program's own workers would do at the same time."""
import ast, collections, functools, os, subprocess, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIST = os.path.join("tests", "serving_methods.txt")
VERBS = {"get", "post", "put", "patch", "delete", "request", "stream"}
FIXTURES = ("setUp", "tearDown", "setUpClass", "tearDownClass")
WORKERS = {"jobs", "notify", "sync", "ocr", "backup_jobs", "offsite_jobs", "updater", "demo_reset", "update"}   # main.background_workers
TURNS = {"run", "run_queued", "run_due", "step", "_turn"}   # what each does when it's its turn
KINDS = ("http", "accounts", "database")
UNJUDGED = "can't tell whether "
# What a set-up may clear of this process's memory, the program's left as it is: a test that relied on it could fail for
# what was left, never pass for it
HARMLESS = {
    "diagnostic.ERRORS.clear": "the errors noted; a listed test logs none in the program, and one left would fail a test that expects none",
    "offsite_jobs._stop.clear": "what stops this process's own worker; the program's was never set",
    "notify._tested.clear": "when each last sent a test message; one left refuses the next, which a test sees",
    "notify._refills_seen.clear": "the worker's mark of its last count of refills; a listed test takes no turn of the worker's",
}
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)


@functools.cache
def walk(node):
    """ast.walk's, kept: the same helpers are read for test after test."""
    return tuple(ast.walk(node))


def dotted(node):
    """a.b.c as written, or ""."""
    names = []
    while isinstance(node, ast.Attribute):
        names.append(node.attr)
        node = node.value
    return ".".join([node.id, *reversed(names)]) if isinstance(node, ast.Name) else ""


def root_of(node):
    while isinstance(node, (ast.Attribute, ast.Subscript, ast.Call)):
        node = node.func if isinstance(node, ast.Call) else node.value
    return node.id if isinstance(node, ast.Name) else None


class File:
    """A file of tests/: its functions and classes, and the names it gives server/'s modules."""
    def __init__(self, root, path):
        self.root, self.path = root, path
        with open(os.path.join(root, path), encoding="utf-8") as f:
            self.tree = ast.parse(f.read())
        self.defs = {n.name: n for n in self.tree.body if isinstance(n, FUNCTIONS + (ast.ClassDef,))}
        for n in self.tree.body:   # client = lambda: ...
            if isinstance(n, ast.Assign) and isinstance(n.value, ast.Lambda):
                self.defs.update({t.id: n.value for t in n.targets if isinstance(t, ast.Name)})
        self.server, self.theirs, self.modules, self.mocks = {}, {}, {}, {"mock"}
        for n in walk(self.tree):
            if isinstance(n, ast.ImportFrom) and not n.level:
                top = (n.module or "").split(".")[0]
                for a in n.names:
                    name = a.asname or a.name
                    if top == "server":
                        self.server[name] = f"{n.module}.{a.name}"
                    elif n.module == "unittest.mock":
                        self.mocks.add(name)
                    elif n.module == "tests":
                        self.modules[name] = a.name
                    else:
                        self.theirs[name] = (n.module.removeprefix("tests."), a.name)
            elif isinstance(n, ast.Import):
                for a in n.names:
                    if a.name.split(".")[0] == "server":
                        self.server[a.asname or "server"] = a.name
                    else:
                        self.modules[a.asname or a.name] = a.name
        self.outside = [n for n in self.tree.body if not isinstance(n, FUNCTIONS + (ast.ClassDef, ast.Import, ast.ImportFrom))
                        and not (isinstance(n, ast.If) and "__name__" in ast.unparse(n.test))]


@functools.cache
def file_of(root, path):
    return File(root, path)


@functools.cache
def found(file, name, of=None):
    """(file, node) of a function or class by its name in file, its own or another of tests/'s (of: that module's name
    there, as in given.settings); or None."""
    if of is None and name in file.defs:
        return file, file.defs[name]
    if of is None:
        module, real = file.theirs.get(name, (None, None))
    else:
        module, real = file.modules.get(of), name
    path = module and os.path.join("tests", module.replace(".", os.sep) + ".py")
    if path and os.path.isfile(os.path.join(file.root, path)):
        return found(file_of(file.root, path), real)
    return None


def methods_of(file, cls):
    """{name: (file, node)} of a class's methods, its bases' among them."""
    out = {}
    for b in reversed(cls.bases):
        at = found(file, b.id) if isinstance(b, ast.Name) else None
        if at and isinstance(at[1], ast.ClassDef):
            out.update(methods_of(*at))
    for n in cls.body:
        if isinstance(n, FUNCTIONS):
            out[n.name] = (file, n)
        elif isinstance(n, ast.Assign):
            value, at = n.value, None
            if isinstance(value, ast.Call) and dotted(value.func) == "staticmethod" and value.args:
                value = value.args[0]
            if isinstance(value, ast.Lambda):
                at = (file, value)
            elif isinstance(value, ast.Attribute) and isinstance(value.value, ast.Name):   # db = Notify.db
                theirs = found(file, value.value.id)
                if theirs and isinstance(theirs[1], ast.ClassDef) and theirs[1] is not cls:
                    at = methods_of(*theirs).get(value.attr)
            if at:
                out.update({t.id: at for t in n.targets if isinstance(t, ast.Name)})
    return out


def reach(starts, own):
    """The (file, node)s of starts and of every function and class of tests/ they call or name; own: the class's methods."""
    seen, todo = {}, list(starts)
    while todo:
        file, node = todo.pop()
        if id(node) in seen:
            continue
        seen[id(node)] = (file, node)
        for n in walk(node):
            at = None
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load):
                at = found(file, n.id)
                if at and isinstance(at[1], ast.ClassDef) and "TestCase" in " ".join(map(ast.unparse, at[1].bases)):
                    at = None
            elif isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name):
                at = own.get(n.attr) if n.value.id in ("self", "cls") else found(file, n.attr, n.value.id)
            if at:
                todo.append(at)
    return list(seen.values())


def targets(n):
    found = n.targets if isinstance(n, (ast.Assign, ast.Delete)) else [n.target] if isinstance(n, (ast.AugAssign, ast.AnnAssign)) else []
    return [y for t in found for y in (t.elts if isinstance(t, (ast.Tuple, ast.List)) else [t])]


def is_client(n):
    return isinstance(n, ast.Call) and dotted(n.func).split(".")[-1] == "TestClient"


@functools.cache
def changes(file, node):
    """Why a program of its own wouldn't see what this code does to the app, or None."""
    for n in walk(node):
        for t in targets(n):
            if not isinstance(t, ast.Name) and root_of(t) in file.server:
                return f"sets {ast.unparse(t)[:60]}"
            if isinstance(t, ast.Subscript) and dotted(t.value) == "os.environ" and node not in file.outside:
                return f"sets {ast.unparse(t)[:60]}"
        if isinstance(n, ast.Attribute) and n.attr == "dependency_overrides":
            return "overrides a dependency of the app"
        if not isinstance(n, ast.Call):
            continue
        name = dotted(n.func)
        first = name.split(".")[0]
        if (first in file.mocks or first == "unittest") and "patch" in name.split("."):
            return f"patches: {ast.unparse(n)[:70]}"
        if name == "setattr" and n.args and root_of(n.args[0]) in file.server:
            return f"sets a name: {ast.unparse(n)[:70]}"
        if is_client(n):
            if not n.args or ast.unparse(n.args[0]) not in {f"{k}.app" for k, v in file.server.items() if v == "server.main"} | {"server.main.app"}:
                return f"a client of another app: {ast.unparse(n)[:60]}"
            if any(k.arg in ("client", None) for k in n.keywords):
                return "a client at an address of its own"
    return None


def handlers(nodes):
    """The names (self.log, LOG) a logging handler is kept by, among nodes."""
    return {ast.unparse(n.args[0]).replace("cls.", "self.") for _, node in nodes for n in walk(node)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "addHandler" and n.args}


def reads(file, node, kept, set_up=False):
    """Why this code reads what only the app's own process has, or None. kept: the log's handlers. In a set-up, adding a
    handler reads nothing (the tests that then look at it are refused) and what HARMLESS names may be cleared."""
    forgets, quiet = set(), set()   # (the wrong tries forgotten: passed on, serving.stand_in)
    for n in walk(node):
        if isinstance(n, ast.Call):
            name = dotted(n.func)
            if name.split(".")[-2:] in (["throttle", "clear"], ["_fails", "clear"]) or set_up and name in HARMLESS:
                forgets.update(id(x) for x in walk(n))
            if set_up and (getattr(n.func, "attr", "") in ("addHandler", "removeHandler")
                           or any(name.startswith(k + ".") and name.endswith(".clear") for k in kept)):
                quiet.update(id(x) for x in walk(n))
        if set_up:
            quiet.update(id(t) for t in targets(n))
    for n in walk(node):
        if id(n) in quiet or id(n) in forgets:
            continue
        if isinstance(n, ast.Call):
            last = getattr(n.func, "attr", "") or dotted(n.func)
            if last in ("assertLogs", "assertNoLogs", "addHandler"):
                return "reads the app's log"
            at = dotted(n.func).split(".")
            kept_in = file.server.get(at[0], "").removeprefix("server.")
            if (last == "forget" and len(at) == 2 and kept_in not in ("", "server_settings")
                    or len(at) > 2 and kept_in and last in ("clear", "append", "add", "update", "pop")):
                return f"changes the app's memory: {dotted(n.func)}"   # (server_settings': passed on)
            if len(at) == 2 and kept_in.split(".")[-1] in WORKERS and last in TURNS:
                return f"takes a worker's turn itself, beside the program's own: {dotted(n.func)}"
            if last in ("redirect_stdout", "redirect_stderr") and n.args and not isinstance(n.args[0], ast.Call):
                return "reads what the app prints"
        if isinstance(n, (ast.Attribute, ast.Name)) and ast.unparse(n).replace("cls.", "self.") in kept:
            return "reads the app's log"
        if isinstance(n, ast.Attribute) and dotted(n).split(".")[0] in file.server:
            name = dotted(n)
            if name.split(".")[-1].startswith("_") and not _called(node, n):
                return f"reads the app's memory: {name}"
            if file.server[name.split(".")[0]] == "server.main" and name.endswith(".app") and not _for_a_client(node, n):
                return "asks the app itself, not over HTTP"
    return None


def _called(node, attribute):
    return any(isinstance(n, ast.Call) and n.func is attribute for n in walk(node))


def _for_a_client(node, attribute):
    return any(is_client(n) and n.args and n.args[0] is attribute for n in walk(node))


def path_like(a):
    """Whether an argument reads as a path: "/api/me", or one put together from such a start."""
    if isinstance(a, ast.JoinedStr):
        return bool(a.values) and (path_like(a.values[0]) or any(path_like(v) for v in a.values[1:2]))
    if isinstance(a, ast.BinOp):
        return path_like(a.left)
    return isinstance(a, ast.Constant) and isinstance(a.value, str) and a.value.startswith("/")


class Clients:
    """Which expressions of some code are clients: a TestClient, and whatever names, containers, functions and parameters
    one is handed on through. A name a function binds is that function's own."""
    def __init__(self, nodes):
        self.known, self.returning = set(), set()
        self.scopes = {}   # id of each node -> the names that are its own
        self.functions = collections.defaultdict(list)   # a function's name -> [(the node it is in, the function)]
        named = []
        for file, node in nodes:
            own = {n.id for n in walk(node) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
            own |= {n.arg for n in walk(node) if isinstance(n, ast.arg)}
            self.scopes[id(node)] = own - {x for n in walk(node) if isinstance(n, ast.Global) for x in n.names}
            named += [(name, node, node) for name, d in file.defs.items() if d is node and not isinstance(d, ast.ClassDef)]
            named += [(n.name, node, n) for n in walk(node) if isinstance(n, FUNCTIONS)]
        for name, node, function in named:
            self.functions[name].append((node, function))
        before = None
        while before != (len(self.known), len(self.returning)):
            before = len(self.known), len(self.returning)
            for _, node in nodes:
                self.pass_on(node)
            for name, node, function in named:
                if isinstance(function, ast.Lambda):
                    gives = [function.body]
                else:
                    gives = [n.value for n in walk(function) if isinstance(n, (ast.Return, ast.Yield)) and n.value]
                if any(self.client(g, node) for g in gives):
                    self.returning.add(name)

    def key(self, e, node):
        if isinstance(e, ast.Subscript):
            return self.key(e.value, node)
        name = dotted(e)
        if name.startswith("cls."):
            name = "self." + name[4:]
        first = name.split(".")[0]
        return (id(node) if first != "self" and first in self.scopes.get(id(node), ()) else 0, name)

    def client(self, e, node):
        """Whether e, in node, is a client or holds some."""
        one = lambda x: self.client(x, node)   # noqa: E731
        if isinstance(e, ast.Call):
            name = dotted(e.func)
            last = e.func.attr if isinstance(e.func, ast.Attribute) else name
            if is_client(e) or last in self.returning and name.split(".")[-1] not in VERBS:
                return True
            if isinstance(e.func, ast.Attribute) and last in ("__enter__", "values", "pop"):
                return one(e.func.value)
            return name in ("dict", "list", "tuple") and any(map(one, [*e.args, *(k.value for k in e.keywords)]))
        if isinstance(e, (ast.Name, ast.Attribute)):
            return self.key(e, node) in self.known
        if isinstance(e, ast.Subscript):
            return one(e.value)
        if isinstance(e, ast.Dict):
            return any(map(one, e.values))
        if isinstance(e, (ast.List, ast.Tuple, ast.Set)):
            return any(map(one, e.elts))
        if isinstance(e, (ast.ListComp, ast.SetComp, ast.GeneratorExp)):
            return one(e.elt)
        if isinstance(e, ast.DictComp):
            return one(e.value)
        if isinstance(e, ast.IfExp):
            return one(e.body) or one(e.orelse)
        if isinstance(e, ast.BoolOp):
            return any(map(one, e.values))
        return isinstance(e, (ast.Await, ast.NamedExpr, ast.Starred)) and one(e.value)

    def hold(self, target, node):
        for t in target.elts if isinstance(target, (ast.Tuple, ast.List)) else [target]:
            self.known.add(self.key(t, node))

    def pass_on(self, node):
        for n in walk(node):
            if isinstance(n, (ast.Assign, ast.AnnAssign, ast.NamedExpr)) and n.value and self.client(n.value, node):
                for t in n.targets if isinstance(n, ast.Assign) else [n.target]:
                    self.hold(t, node)
            elif isinstance(n, ast.withitem) and n.optional_vars and self.client(n.context_expr, node):
                self.hold(n.optional_vars, node)
            elif isinstance(n, (ast.For, ast.comprehension)) and self.client(n.iter, node):
                self.hold(n.target, node)
            elif isinstance(n, ast.Call):
                name = n.func.attr if isinstance(n.func, ast.Attribute) else dotted(n.func)
                for inside, function in self.functions.get(name, ()):
                    params = [a.arg for a in [*function.args.posonlyargs, *function.args.args]]
                    if params[:1] in (["self"], ["cls"]):
                        del params[0]
                    given = [*zip(params, n.args), *((k.arg, k.value) for k in n.keywords)]
                    self.known.update((id(inside), p) for p, value in given if p and self.client(value, node))

    def asks(self, nodes):
        """(whether any of nodes asks the app, a receiver that may be a client but can't be told to be one)."""
        unjudged = None
        for _, node in nodes:
            for n in walk(node):
                if not (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in VERBS):
                    continue
                if self.client(n.func.value, node) or any(map(path_like, n.args[:2])):
                    return True, None
                if not unjudged and n.args and not isinstance(n.args[0], ast.Constant):
                    unjudged = ast.unparse(n.func.value)[:60]
        return False, unjudged


def kind(nodes):
    def names(ns):
        return {file.server[x.id] for file, node in ns for x in walk(node) if isinstance(x, ast.Name) and x.id in file.server}
    def uses_db(ns):
        return any(isinstance(n, ast.Attribute) and n.attr in ("execute", "executemany", "executescript") for _, node in ns for n in walk(node))
    mine = names(nodes)
    if "server.db" in mine or uses_db(nodes):
        return "database"
    return "accounts" if mine - {"server.main"} else "http"


def tests_of(root, path):
    """{(class.method): (kind, None) or (None, why it isn't on the list)} of a file's tests that ask the app."""
    file, out = file_of(root, path), {}
    outside = [(file, n) for n in file.outside]
    wide = [(file, file.defs[n]) for n in ("setUpModule", "tearDownModule") if n in file.defs]
    for cls in file.defs.values():
        if not isinstance(cls, ast.ClassDef):
            continue
        own = methods_of(file, cls)
        fixtures = reach([own[n] for n in FIXTURES if n in own] + wide, own)
        kept = handlers(fixtures + outside)
        set_up = next((why for f, n in outside + fixtures if (why := changes(f, n) or reads(f, n, kept, set_up=True))), None)
        for name, at in own.items():
            if not name.startswith("test"):
                continue
            nodes = reach([at], own)
            if not any(is_client(x) for _, n in nodes + fixtures + outside for x in walk(n)):
                continue
            asking, unjudged = Clients(nodes + fixtures + outside).asks(nodes)
            if not asking:
                if unjudged:
                    out[f"{cls.name}.{name}"] = (None, f"{UNJUDGED}{unjudged} is a client")
                continue
            why = next((w for f, n in nodes if (w := changes(f, n) or reads(f, n, kept))), None) or (set_up and f"its set-up {set_up}")
            why = why or HELD.get((os.path.basename(path), f"{cls.name}.{name}")) or HELD.get((os.path.basename(path), cls.name))
            out[f"{cls.name}.{name}"] = (None, why) if why else (kind(nodes), None)
    return out


# A test that expects a 500 the app gives on purpose: its clients don't raise it (tests/client.py)
ANSWERS_500 = {
    ("test_api.py", "Api.test_c_bad_build_keeps_app_up"): "a build that isn't a data file, said in the answer",
}
# What reading the file doesn't show: a test, or a class of them, that holds something of the app's own process all the same
HELD = {
    ("test_milestones.py", "Milestones.test_a_moved_once_at_start_up"): "reads what the start printed",
    ("test_summary.py", "Summary.test_nothing_on_disk"): "reads every file of the data folder as the program closes its database: a -wal can be gone",
    ("test_server_settings.py", "RestartSettings.test_b_each_applies_after_a_restart"): "starts again in this process alone",
    ("test_diagnostic.py", "Route.test_errors_for_an_admin_who_asks"): "logs the error itself, in this process",
    ("test_diagnostic.py", "Route.test_newest_first_and_the_activity_says_so"): "logs the errors itself, in this process",
    ("test_directory.py", "Api.test_entry_and_return_addresses"): "sends X-Forwarded-Proto, which a program behind this machine's proxy believes",
    ("test_general_host.py", "Host.test_b_effects_said_first"): "sends X-Forwarded-Proto, which a program behind this machine's proxy believes",
    ("test_household.py", "Answer.test_whats_new_says_what_someone_else_brought"): "its get() calls household.build itself: nothing is asked of the program",
}


def files(root):
    return sorted(os.path.join("tests", n) for n in os.listdir(os.path.join(root, "tests")) if n.startswith("test_") and n.endswith(".py"))


def every(root):
    return {(path, name): got for path in files(root) if "TestClient" in read(root, path) for name, got in tests_of(root, path).items()}


def read(root, path):
    with open(os.path.join(root, path), encoding="utf-8") as f:
        return f.read()


def listed(root):
    """[(file, class.method, kind)] of the list."""
    with open(os.path.join(root, LIST), encoding="utf-8") as f:
        return [tuple(line.split()) for line in f if line.strip() and not line.startswith("#")]


def text(tests):
    on = sorted(f"{path} {name} {k}\n" for (path, name), (k, _) in tests.items() if k)
    return "# Written by tests/serving_methods.py --write, a method a line\n" + "".join(on)


def patched(root, tests):
    """What's on the list and changes the app, or reads its process: each said."""
    return [f"{path} {name}: {tests[path, name][1]}" for path, name, _ in listed(root) if tests.get((path, name), (None, None))[1]]


def there(root, path, name):
    """Whether the file still has that class and test."""
    if not os.path.isfile(os.path.join(root, path)):
        return False
    file, (cls, _, method) = file_of(root, path), name.partition(".")
    return isinstance(file.defs.get(cls), ast.ClassDef) and method in methods_of(file, file.defs[cls])


def check(root, write=False):
    tests = every(root)
    have = listed(root) if os.path.exists(os.path.join(root, LIST)) else []
    bad = patched(root, tests) if have else []
    if not write:
        bad += [f"{path} {name}: there is no such test" for path, name, _ in have if not there(root, path, name)]
    if bad:
        print(f"On the list, but gone, or no longer asking only what a program of its own can answer. Write the test another way, or take its line out of {LIST}:")
        print("\n".join(bad))
        return 1
    want = text(tests)
    if write:
        with open(os.path.join(root, LIST), "w", encoding="utf-8") as f:
            f.write(want)
        counts = collections.Counter(k for k, _ in tests.values() if k)
        print(f"{sum(counts.values())} tests: " + ", ".join(f"{counts[k]} {k}" for k in KINDS))
        return 0
    on = {(path, name) for path, name, _ in have}
    if new := sorted(f"{path} {name} {k}" for (path, name), (k, _) in tests.items() if k and (path, name) not in on):
        print("Could ask a program, and not on the list (python3 tests/serving_methods.py --write):")
        print("\n".join(new))
    return 0


# ---------------------------------------------------------------- running them

def run_one(path):
    """In this process: the file's listed tests, TestClient swapped before it is imported."""
    import importlib.util, unittest
    sys.path[:0] = [os.path.join(ROOT, "tests"), ROOT]   # as python3 tests/<file>.py has them
    from tests import client
    client.swap()
    spec = importlib.util.spec_from_file_location(os.path.basename(path)[:-3], os.path.join(ROOT, path))
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    names = {name for p, name, _ in listed(ROOT) if p == path}
    passed, beside = set(), []

    class Result(unittest.TextTestResult):
        """What the listed tests say. The others of their classes run in their places too, since a class's tests may use
        what an earlier one made (an account), and ask the app in this process, where their patches are; what they say
        isn't counted here: without the whole of the app's start-up some can't pass, and their file runs them as they're meant."""
        def startTest(self, test):
            name = ".".join(test.id().split(".")[-2:])
            client.HERE = name not in names
            client.ANSWERS_500 = (os.path.basename(path), name) in ANSWERS_500
            super().startTest(test)

        def stopTest(self, test):
            super().stopTest(test)
            client.HERE = client.ANSWERS_500 = False

        def ours(self, test, err, say):
            name = ".".join(getattr(test, "test_case", test).id().split(".")[-2:])
            if name in names or not hasattr(test, "_testMethodName"):   # (or a class's set-up)
                say(test, err)
                return
            beside.append(name)   # weakened: only for a test that isn't on the list, named at the end; its own file's run counts it

        def addSuccess(self, test):
            super().addSuccess(test)
            passed.add(".".join(test.id().split(".")[-2:]))

        def addError(self, test, err):
            self.ours(test, err, super().addError)

        def addFailure(self, test, err):
            self.ours(test, err, super().addFailure)

        def addSubTest(self, test, subtest, err):
            if err is not None:
                self.ours(test, err, lambda _, e: super(Result, self).addSubTest(test, subtest, e))
    classes = sorted({name.split(".")[0] for name in names})   # in unittest's own order
    suite = unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromTestCase(getattr(module, c)) for c in classes)
    got = unittest.TextTestRunner(verbosity=1, resultclass=Result).run(suite)
    if beside:
        print(f"not on the list, not counted, and not passed here: {', '.join(sorted(set(beside)))}")
    if missing := sorted(names - passed):
        print(f"on the list, and not passed: {', '.join(missing)}")
    if client._running.served is not None:
        client._running.stop()
    return 0 if got.wasSuccessful() and not missing else 1


def run(paths):
    on, failed = collections.Counter(p for p, _, _ in listed(ROOT)), []
    for path in paths:
        path = os.path.relpath(os.path.join(ROOT, path), ROOT)
        rest = sum(1 for k, why in tests_of(ROOT, path).values() if not k and not why.startswith(UNJUDGED))
        print(f"{path}: {on[path]} tests ask the program" + (f"; {rest} that ask the app don't, for what they do to its process (--why)" if rest else ""), flush=True)
        if on[path] and subprocess.run([sys.executable, os.path.abspath(__file__), "--in-this-process", path], cwd=ROOT).returncode:
            failed.append(path)
    if failed:
        print("failed: " + " ".join(failed))
    return 1 if failed else 0


def main(argv):
    root = ROOT
    if argv[:1] == ["--root"]:   # (the checking and the reasons, of another folder's tests: this file's own tests)
        root, argv = argv[1], argv[2:]
    if not argv or argv == ["--write"]:
        return check(root, bool(argv))
    if argv[0] == "--in-this-process" and len(argv) == 2:
        return run_one(argv[1])
    if argv[0] == "--why" and len(argv) == 2:
        for name, (k, why) in tests_of(root, argv[1]).items():
            if not k:
                print(f"{name}: {why}")
        return 0
    if argv[0] == "--run" and len(argv) > 1:
        return run(argv[1:])
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
